"""Tkinter UI for TraoDoi Sync Hub (background worker, aged cache, progress/recovery, read-only history).

Strictly stdlib Tkinter. Implements SPEC r4.4 Section 1:
- All network/Hub/storage I/O runs in background daemon worker threads.
- Tk widgets are ONLY touched on the main thread via queue.Queue + win.after().
- Scope/untracked/thread prompts are asked on main thread BEFORE launching workers.
- Strictly 1 concurrent write operation per project_id.
- Shows live progress, errors, aged catalog cache (with stale warning), and recovery state.
- Destroyed-widget guard prevents late worker results from touching closed windows.
"""
from __future__ import annotations

import inspect
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Callable

import traodoi_sync as sync_mod
import traodoi_sync_hub_v2 as hub_v2


def _open_folder(path: Path) -> None:
    if not path.is_dir():
        return
    if os.name == "nt":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _format_bytes(num_bytes: int) -> str:
    val = float(max(0, int(num_bytes)))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if val < 1024.0 or unit == "TiB":
            return f"{int(val)} {unit}" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{num_bytes} B"


def _call_with_optional_progress(fn: Callable[..., Any], *args, progress_cb=None, **kwargs):
    """Pass progress_cb only if fn accepts it (or **kwargs), preserving r4.3 compatibility."""
    if progress_cb is not None:
        try:
            sig = inspect.signature(fn)
            params = sig.parameters
            accepts_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            if "progress_cb" in params or accepts_kw:
                kwargs["progress_cb"] = progress_cb
        except (TypeError, ValueError):
            pass
    return fn(*args, **kwargs)


class SyncBackgroundController:
    """Thread-safe background job coordinator marshalling worker events to Tk via queue.Queue."""

    def __init__(self) -> None:
        self.queue: queue.Queue[dict] = queue.Queue()
        self._lock = threading.Lock()
        self._active_writes: dict[str, str] = {}
        self._refresh_in_flight = False
        self._closed = False
        self._threads: list[threading.Thread] = []

    def is_closed(self) -> bool:
        with self._lock:
            return self._closed

    def mark_closed(self) -> None:
        with self._lock:
            self._closed = True

    def active_write_for(self, project_id: str) -> str | None:
        with self._lock:
            return self._active_writes.get(project_id)

    def active_writes_snapshot(self) -> dict[str, str]:
        with self._lock:
            return dict(self._active_writes)

    def is_refreshing(self) -> bool:
        with self._lock:
            return self._refresh_in_flight

    def _enqueue(self, event: dict) -> None:
        with self._lock:
            if self._closed:
                return
        self.queue.put(event)

    def _prune_finished_threads(self) -> None:
        self._threads = [t for t in self._threads if t.is_alive()]

    def start_refresh(
        self,
        worker_fn: Callable[[], Any],
        *,
        on_done: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> bool:
        with self._lock:
            if self._closed or self._refresh_in_flight:
                return False
            self._refresh_in_flight = True
            self._prune_finished_threads()

        def _run() -> None:
            try:
                res = worker_fn()
                self._enqueue({"kind": "refresh_done", "result": res, "on_done": on_done})
            except Exception as exc:
                self._enqueue({"kind": "refresh_error", "error": exc, "on_error": on_error})
            finally:
                with self._lock:
                    self._refresh_in_flight = False

        t = threading.Thread(target=_run, name="traodoi-sync-refresh", daemon=True)
        with self._lock:
            self._threads.append(t)
        t.start()
        return True

    def start_project_write(
        self,
        project_id: str,
        op_label: str,
        worker_fn: Callable[[Callable[[dict], None]], Any],
        *,
        on_progress: Callable[[str, str, dict], None] | None = None,
        on_done: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> tuple[bool, str]:
        with self._lock:
            if self._closed:
                return False, "Cửa sổ đồng bộ đã đóng."
            existing = self._active_writes.get(project_id)
            if existing is not None:
                return (
                    False,
                    f"Dự án {project_id} đang chạy thao tác '{existing}'; mỗi dự án chỉ chạy một thao tác ghi tại một thời điểm.",
                )
            self._active_writes[project_id] = op_label
            self._prune_finished_threads()

        def _progress(ev: dict) -> None:
            self._enqueue(
                {
                    "kind": "progress",
                    "project_id": project_id,
                    "op": op_label,
                    "event": dict(ev) if isinstance(ev, dict) else {"message": str(ev)},
                    "on_progress": on_progress,
                }
            )

        def _run() -> None:
            try:
                res = worker_fn(_progress)
                self._enqueue(
                    {
                        "kind": "write_done",
                        "project_id": project_id,
                        "op": op_label,
                        "result": res,
                        "on_done": on_done,
                    }
                )
            except Exception as exc:
                self._enqueue(
                    {
                        "kind": "write_error",
                        "project_id": project_id,
                        "op": op_label,
                        "error": exc,
                        "on_error": on_error,
                    }
                )
            finally:
                with self._lock:
                    if self._active_writes.get(project_id) == op_label:
                        self._active_writes.pop(project_id, None)

        t = threading.Thread(target=_run, name=f"traodoi-sync-{project_id}", daemon=True)
        with self._lock:
            self._threads.append(t)
        t.start()
        return True, ""

    def drain(self, widget_alive_fn: Callable[[], bool]) -> int:
        """Process queued worker events on main Tk thread; drop all late events if window is closed."""
        processed = 0
        while True:
            try:
                ev = self.queue.get_nowait()
            except queue.Empty:
                break
            if self.is_closed():
                continue
            try:
                alive = bool(widget_alive_fn())
            except tk.TclError:
                alive = False
            if not alive:
                self.mark_closed()
                continue
            kind = ev.get("kind")
            try:
                if kind == "progress":
                    cb = ev.get("on_progress")
                    if callable(cb):
                        cb(ev["project_id"], ev["op"], ev["event"])
                elif kind in ("refresh_done", "write_done"):
                    cb = ev.get("on_done")
                    if callable(cb):
                        cb(ev["result"])
                elif kind in ("refresh_error", "write_error"):
                    cb = ev.get("on_error")
                    if callable(cb):
                        cb(ev["error"])
            except tk.TclError:
                # Widget disappeared while handling callback; mark closed cleanly.
                self.mark_closed()
                continue
            processed += 1
        return processed

    def wait_all_threads(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._lock:
            threads = list(self._threads)
        for t in threads:
            remaining = max(0.0, deadline - time.monotonic())
            t.join(timeout=remaining)
        return all(not t.is_alive() for t in threads)


def _ask_untracked_selection(parent, untracked_files: list[str]) -> list[str] | None:
    """Modal dialog letting owner explicitly choose which untracked files enter WIP commit."""
    win = tk.Toplevel(parent)
    win.title("Chọn tệp mới (untracked) đưa vào commit WIP")
    win.geometry("560x360")
    win.transient(parent)
    win.grab_set()
    result: dict[str, list[str] | None] = {"chosen": None}

    tk.Label(
        win,
        text="Các tệp mới chưa track (không tự thêm mù). Chọn tệp muốn đưa vào commit WIP:",
        anchor="w",
        justify="left",
        wraplength=530,
    ).pack(fill="x", padx=12, pady=(10, 6))

    frame = tk.Frame(win)
    frame.pack(fill="both", expand=True, padx=12, pady=4)
    canvas = tk.Canvas(frame, highlightthickness=0)
    vsb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
    inner = tk.Frame(canvas)
    inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.configure(yscrollcommand=vsb.set)
    canvas.pack(side="left", fill="both", expand=True)
    vsb.pack(side="right", fill="y")

    vars_map: list[tuple[str, tk.BooleanVar]] = []
    for rel in untracked_files:
        var = tk.BooleanVar(value=False)
        tk.Checkbutton(inner, text=rel, variable=var, anchor="w").pack(fill="x", anchor="w")
        vars_map.append((rel, var))

    btns = tk.Frame(win)
    btns.pack(fill="x", padx=12, pady=10)

    def select_all(val: bool):
        for _, v in vars_map:
            v.set(val)

    def confirm():
        result["chosen"] = [rel for rel, v in vars_map if v.get()]
        win.destroy()

    tk.Button(btns, text="Chọn hết", command=lambda: select_all(True)).pack(side="left", padx=(0, 6))
    tk.Button(btns, text="Bỏ chọn hết", command=lambda: select_all(False)).pack(side="left")
    tk.Button(btns, text="Hủy", command=win.destroy).pack(side="right")
    tk.Button(btns, text="Xác nhận & Gửi", command=confirm).pack(side="right", padx=(0, 6))

    parent.wait_window(win)
    return result["chosen"]


def _ask_thread_selection(parent, thread_ids: list[str]) -> list[str] | None:
    """Modal dialog letting owner explicitly choose which project threads enter handoff (default: none selected)."""
    win = tk.Toplevel(parent)
    win.title("Chọn thread lịch sử bàn giao (mặc định không chọn)")
    win.geometry("560x360")
    win.transient(parent)
    win.grab_set()
    result: dict[str, list[str] | None] = {"chosen": None}

    tk.Label(
        win,
        text="Chọn rõ các thread thuộc dự án này muốn đóng gói lịch sử chỉ đọc (mặc định bỏ chọn hết):",
        anchor="w",
        justify="left",
        wraplength=530,
    ).pack(fill="x", padx=12, pady=(10, 6))

    frame = tk.Frame(win)
    frame.pack(fill="both", expand=True, padx=12, pady=4)
    canvas = tk.Canvas(frame, highlightthickness=0)
    vsb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
    inner = tk.Frame(canvas)
    inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.configure(yscrollcommand=vsb.set)
    canvas.pack(side="left", fill="both", expand=True)
    vsb.pack(side="right", fill="y")

    vars_map: list[tuple[str, tk.BooleanVar]] = []
    for tid in thread_ids:
        var = tk.BooleanVar(value=False)
        tk.Checkbutton(inner, text=tid, variable=var, anchor="w").pack(fill="x", anchor="w")
        vars_map.append((tid, var))

    btns = tk.Frame(win)
    btns.pack(fill="x", padx=12, pady=10)

    def select_all(val: bool):
        for _, v in vars_map:
            v.set(val)

    def confirm():
        result["chosen"] = [tid for tid, v in vars_map if v.get()]
        win.destroy()

    tk.Button(btns, text="Chọn hết", command=lambda: select_all(True)).pack(side="left", padx=(0, 6))
    tk.Button(btns, text="Bỏ chọn hết", command=lambda: select_all(False)).pack(side="left")
    tk.Button(btns, text="Hủy", command=win.destroy).pack(side="right")
    tk.Button(btns, text="Xác nhận", command=confirm).pack(side="right", padx=(0, 6))

    parent.wait_window(win)
    return result["chosen"]


def _confirm_send_scope_preview(parent, project_id: str, preview: dict) -> bool:
    """Confirm delete/rename/change summary BEFORE launching a background send worker."""
    added = preview.get("added", [])
    modified = preview.get("modified", [])
    deleted = preview.get("deleted", [])
    renamed = preview.get("renamed", [])
    selected = preview.get("selected")
    if not deleted and not renamed and selected is None:
        return True
    lines = [
        f"Phạm vi gửi bàn giao cho dự án {project_id}:",
        f"- Tệp thêm mới: {len(added)}",
        f"- Tệp sửa đổi: {len(modified)}",
        f"- Tệp đổi tên: {len(renamed)}",
        f"- Tệp xóa (tombstone): {len(deleted)}",
    ]
    if selected is not None:
        lines.insert(1, f"- Tổng số tệp trong phạm vi đã lưu: {selected}")
    if renamed:
        lines.append("\nMẫu đổi tên:")
        for item in renamed[:8]:
            if isinstance(item, dict):
                lines.append(f"  {item.get('from', '?')} -> {item.get('to', '?')}")
            else:
                lines.append(f"  {item}")
        if len(renamed) > 8:
            lines.append(f"  ... và {len(renamed) - 8} mục nữa")
    if deleted:
        lines.append("\nMẫu tệp xóa (máy nhận sẽ đưa vào vùng khôi phục, không xóa vật lý):")
        for item in deleted[:8]:
            lines.append(f"  - {item}")
        if len(deleted) > 8:
            lines.append(f"  ... và {len(deleted) - 8} mục nữa")
    lines.append("\nXác nhận tiếp tục gửi bàn giao?")
    return bool(messagebox.askyesno("Xác nhận phạm vi xóa/đổi tên", "\n".join(lines), parent=parent, default="no"))


def render_readonly_history_text(history: dict) -> str:
    """Format read-only synced history snapshot for display in GUI (pure read-only)."""
    if not history.get("exists") or not history.get("manifest"):
        return "Chưa có bản chụp lịch sử bàn giao nào cho dự án này trên máy."
    m = history["manifest"]
    if m.get("schema") == 2:
        proj = m.get("project_id") or history.get("project_id") or "(không rõ)"
        base_cp = (m.get("base_checkpoint_hash") or "")[:12] or "(bản đầu)"
        kind = m.get("kind") or "unknown"
        if kind == "docs":
            doc_count = len(m.get("doc_files") or [])
            rem_count = len(m.get("removed_files") or [])
            exc_count = len(m.get("excluded_items") or [])
            summary_lines = [
                f"Dự án: {proj}  |  Đồng bộ external_blob v2 (tài liệu)",
                f"Số tệp tài liệu: {doc_count}  |  Đã xóa: {rem_count}  |  Bỏ qua: {exc_count}  |  Mốc gốc: {base_cp}",
            ]
        else:
            branch = m.get("branch") or "(không rõ)"
            commit = (m.get("commit_sha") or "")[:12] or "(không rõ)"
            tree = (m.get("tree_sha") or "")[:12] or "(không rõ)"
            summary_lines = [
                f"Dự án: {proj}  |  Đồng bộ external_blob v2 ({kind})",
                f"Nhánh: {branch}  |  Commit: {commit}  |  Tree: {tree}  |  Mốc gốc: {base_cp}",
            ]
        lines = [
            *summary_lines,
            "CHẾ ĐỘ CHỈ ĐỌC: bản chụp tách hoàn toàn khỏi ~/.traodoi/threads, không cấp lại CHỐT/REWORK cũ.",
            "",
        ]
    else:
        lines = [
            f"Dự án: {m.get('project_id')}  |  Mốc rev {m.get('rev')}  |  Máy gửi: {m.get('machine')}  |  Lúc: {m.get('at')}",
            f"Nhánh: {m.get('branch')}  |  Commit: {m.get('commit_sha', '')[:12]}  |  Tree: {m.get('tree_sha', '')[:12]}",
            f"Tóm tắt: {m.get('summary') or '(không có)'}",
            "CHẾ ĐỘ CHỈ ĐỌC: bản chụp tách hoàn toàn khỏi ~/.traodoi/threads, không cấp lại CHỐT/REWORK cũ.",
            "",
        ]
    open_items = history.get("open_items") or []
    lines.append(f"=== VIỆC CÒN MỞ TẠI THỜI ĐIỂM BÀN GIAO ({len(open_items)}) ===")
    if not open_items:
        lines.append("  (Không có việc đang mở)")
    else:
        for item in open_items:
            lines.append(
                f"  - [{item.get('status')}] {item.get('thread_id')}: {item.get('title')} "
                f"(máy giữ quyền: {item.get('owner_machine')})"
            )
            if item.get("note"):
                lines.append(f"    Ghi chú: {item['note']}")
    lines.append("")
    lines.append(f"=== LỊCH SỬ THREAD ĐÃ ĐỒNG BỘ ({len(history.get('threads', []))}) ===")
    for t in history.get("threads", []):
        badge = "SHA256 OK" if t.get("sha256_ok") else "CẢNH BÁO LỆCH SHA256"
        lines.append(f"\n--- Thread: {t['thread_id']} [{badge}] ---")
        for ev in t.get("events", []):
            kind = ev.get("kind", "")
            sender = ev.get("from", "")
            at = ev.get("at", "")
            text = ev.get("text") or ev.get("title") or ev.get("reason") or ""
            if kind in ("meta", "meta_update"):
                lines.append(f"  [{kind}] {text}")
            elif text:
                lines.append(f"  [{at}] {sender} ({kind}):")
                for ln in str(text).splitlines()[:25]:
                    lines.append("    " + ln)
    atts = history.get("attachments") or []
    lines.append(f"\n=== ĐÍNH KÈM THAM CHIẾU ({len(atts)}) ===")
    if not atts:
        lines.append("  (Không có đính kèm)")
    else:
        for att in atts:
            badge = "SHA256 OK" if att.get("sha256_ok") else "LỆCH SHA256"
            lines.append(f"  - {att.get('name')} ({att.get('size')} B) [{badge}] sha256={att.get('sha256', '')[:16]}…")
    return "\n".join(lines)


def open_sync_dialog(
    parent,
    *,
    bus_home: str | Path,
    current_project: str | None = None,
    transport: sync_mod.HubTransport | None = None,
    on_open_project=None,
    cache_stale_seconds: float = hub_v2.DEFAULT_CACHE_STALE_SECONDS,
    poll_interval_ms: int = 50,
) -> tk.Toplevel:
    home = Path(bus_home)
    win = tk.Toplevel(parent)
    win.title("TraoDoi — Đồng bộ dự án & Lịch sử bàn giao")
    win.geometry("960x680")
    win.transient(parent)

    controller = SyncBackgroundController()
    state_box: dict[str, Any] = {
        "projects": [],
        "selected_id": None,
        "cache_epoch": None,
        "last_hub_error": "",
        "recovery_map": {},
        "after_poll_id": None,
        "after_age_id": None,
    }

    def _widget_alive() -> bool:
        try:
            return not controller.is_closed() and bool(win.winfo_exists())
        except tk.TclError:
            return False

    def get_transport() -> sync_mod.HubTransport:
        return transport if transport is not None else sync_mod.transport_from_config(home)

    # Top status / config bar
    top = tk.Frame(win)
    top.pack(fill="x", padx=10, pady=(8, 4))
    cfg = sync_mod.load_machine_config(home)
    cfg_var = tk.StringVar(
        value=f"Máy: {cfg['machine_id']}  |  Gốc workspace: {cfg['workspace_root']}  |  Hub: {cfg['ssh_target']}"
    )
    tk.Label(top, textvariable=cfg_var, anchor="w").pack(side="left", fill="x", expand=True)

    cache_var = tk.StringVar(value="Đang tải danh mục từ Hub...")
    cache_lbl = tk.Label(top, textvariable=cache_var, anchor="e", fg="#555555")
    cache_lbl.pack(side="right", padx=(6, 6))

    status_var = tk.StringVar(value="Sẵn sàng.")
    progress_var = tk.StringVar(value="")

    def configure_machine():
        c = sync_mod.load_machine_config(home)
        mid = simpledialog.askstring("Cấu hình máy", "Mã máy (machine_id):", initialvalue=c["machine_id"], parent=win)
        if not mid:
            return
        ssh_t = simpledialog.askstring("Cấu hình máy", "Đích SSH Hub (vd user@host):", initialvalue=c.get("ssh_target", ""), parent=win)
        if ssh_t is None:
            return
        ws = filedialog.askdirectory(title="Chọn thư mục gốc workspace", initialdir=c["workspace_root"], parent=win)
        if ws:
            c["workspace_root"] = ws
        c["machine_id"] = mid.strip()
        c["ssh_target"] = ssh_t.strip()
        sync_mod.save_machine_config(home, c)
        cfg_var.set(f"Máy: {c['machine_id']}  |  Gốc workspace: {c['workspace_root']}  |  Hub: {c['ssh_target']}")
        status_var.set("Đã lưu cấu hình máy cục bộ.")

    tk.Button(top, text="Cấu hình máy", command=configure_machine).pack(side="right", padx=(6, 0))

    # Project table (keep exact 6 column IDs for backward compatibility)
    cols = ("project_id", "sync", "active_host", "revision", "local", "checkpoint")
    tree = ttk.Treeview(win, columns=cols, show="headings", height=9)
    headings = {
        "project_id": ("Mã dự án", 150),
        "sync": ("Đồng bộ", 105),
        "active_host": ("Máy giữ quyền", 145),
        "revision": ("Rev", 55),
        "local": ("Trên máy này / Phục hồi", 195),
        "checkpoint": ("Mốc bàn giao", 280),
    }
    for col, (label, width) in headings.items():
        tree.heading(col, text=label)
        tree.column(col, width=width, anchor="w")
    tree.pack(fill="x", padx=10, pady=4)

    # Action bar
    actions = tk.Frame(win)
    actions.pack(fill="x", padx=10, pady=4)

    # Progress & recovery bar
    prog_row = tk.Frame(win)
    prog_row.pack(fill="x", padx=10, pady=(0, 4))
    pbar = ttk.Progressbar(prog_row, mode="determinate", maximum=100, length=200)
    pbar.pack(side="left", padx=(0, 8))
    prog_lbl = tk.Label(prog_row, textvariable=progress_var, anchor="w", fg="#1f4e79")
    prog_lbl.pack(side="left", fill="x", expand=True)

    # Read-only history pane
    hist_frame = ttk.LabelFrame(win, text="Lịch sử bàn giao (chỉ đọc — ~/.traodoi/synced_history/<project_id>)")
    hist_frame.pack(fill="both", expand=True, padx=10, pady=(4, 6))
    hist_text = tk.Text(hist_frame, wrap="word", state="disabled")
    hist_sb = ttk.Scrollbar(hist_frame, orient="vertical", command=hist_text.yview)
    hist_text.configure(yscrollcommand=hist_sb.set)
    hist_text.pack(side="left", fill="both", expand=True)
    hist_sb.pack(side="right", fill="y")

    def _update_cache_badge():
        if not _widget_alive():
            return
        age_text, is_stale = hub_v2.format_cache_age(
            state_box["cache_epoch"],
            stale_after_seconds=cache_stale_seconds,
        )
        if state_box["last_hub_error"]:
            cache_var.set(f"{age_text} · Lỗi Hub")
            cache_lbl.configure(fg="#b00020")
        elif is_stale:
            cache_var.set(age_text)
            cache_lbl.configure(fg="#9c5700")
        else:
            cache_var.set(age_text)
            cache_lbl.configure(fg="#1b5e20")

    def _set_progress_idle(msg: str = ""):
        if not _widget_alive():
            return
        try:
            pbar.stop()
        except tk.TclError:
            pass
        pbar.configure(mode="determinate", value=0)
        progress_var.set(msg)

    def _set_progress_busy(label: str, *, event: dict | None = None):
        if not _widget_alive():
            return
        if event is None:
            pbar.configure(mode="indeterminate")
            pbar.start(15)
            progress_var.set(label)
            return
        phase = str(event.get("phase") or label)
        done = event.get("done")
        total = event.get("total")
        b_done = event.get("bytes_done")
        b_total = event.get("bytes_total")
        msg = str(event.get("message") or "")
        pct = None
        if isinstance(total, (int, float)) and total > 0 and isinstance(done, (int, float)):
            pct = max(0.0, min(100.0, (float(done) / float(total)) * 100.0))
        elif isinstance(b_total, (int, float)) and b_total > 0 and isinstance(b_done, (int, float)):
            pct = max(0.0, min(100.0, (float(b_done) / float(b_total)) * 100.0))
        if pct is not None:
            try:
                pbar.stop()
            except tk.TclError:
                pass
            pbar.configure(mode="determinate", value=pct)
        else:
            if str(pbar.cget("mode")) != "indeterminate":
                pbar.configure(mode="indeterminate")
                pbar.start(15)
        parts = [phase]
        if isinstance(done, int) and isinstance(total, int) and total > 0:
            parts.append(f"{done}/{total}")
        if isinstance(b_done, int) and isinstance(b_total, int) and b_total > 0:
            parts.append(f"{_format_bytes(b_done)}/{_format_bytes(b_total)}")
        elif isinstance(b_done, int) and b_done > 0:
            parts.append(_format_bytes(b_done))
        if msg:
            parts.append(msg)
        progress_var.set(" · ".join(parts))

    def show_history(pid: str | None):
        if not _widget_alive():
            return
        hist_text.configure(state="normal")
        hist_text.delete("1.0", "end")
        if pid:
            rec_info = state_box["recovery_map"].get(pid)
            if rec_info and rec_info.get("in_recovery"):
                hist_text.insert(
                    "1.0",
                    f"[CẢNH BÁO PHỤC HỒI] {rec_info.get('message')}\n"
                    f"Đường dẫn phục hồi: {rec_info.get('recovery_path')}\n"
                    "Chặn mở thư mục và chặn gửi bàn giao cho đến khi khôi phục xong.\n\n",
                )
            hist = sync_mod.load_synced_history(home, pid)
            hist_text.insert("end", render_readonly_history_text(hist))
        else:
            hist_text.insert("1.0", "Chọn một dự án ở danh sách phía trên để xem lịch sử bàn giao chỉ đọc.")
        hist_text.configure(state="disabled")

    def selected_project() -> dict | None:
        if not _widget_alive():
            return None
        sel = tree.selection()
        if not sel:
            return None
        pid = sel[0]
        for p in state_box["projects"]:
            if p["project_id"] == pid:
                return p
        return None

    recover_btn: tk.Button | None = None

    def _update_action_states():
        if not _widget_alive():
            return
        p = selected_project()
        pid = p["project_id"] if p else None
        rec = state_box["recovery_map"].get(pid) if pid else None
        if recover_btn is not None:
            recover_btn.configure(state="normal" if (rec and rec.get("in_recovery")) else "disabled")

    def _render_projects(projects: list[dict]):
        if not _widget_alive():
            return
        state_box["projects"] = projects
        active_writes = controller.active_writes_snapshot()
        rec_map: dict[str, dict] = {}
        tree.delete(*tree.get_children())
        for p in projects:
            pid = p["project_id"]
            rec = hub_v2.read_local_recovery_status(home, pid)
            if rec and rec.get("in_recovery"):
                rec_map[pid] = rec
            mode_tag = " [Drive]" if p.get("storage_mode") == "external_blob" else ""
            if p.get("protected_production"):
                sync_lbl = "PRODUCTION"
            else:
                sync_lbl = ("BẬT" if p.get("sync_enabled") else "TẮT") + mode_tag

            active_op = active_writes.get(pid)
            if active_op:
                local_lbl = f"Đang {active_op}..."
            elif rec and rec.get("in_recovery"):
                local_lbl = f"Cần phục hồi ({rec.get('phase', 'journal')})"
            elif p.get("local_exists"):
                local_lbl = "Có (chưa bàn giao)" if p.get("pending_offline_handoff") else "Đã ánh xạ"
            else:
                local_lbl = "Chưa có bản cục bộ"

            cp = p.get("published_checkpoint")
            if not cp:
                cp_lbl = "Chưa có checkpoint"
            else:
                cp_lbl = f"rev {cp['rev']} · {cp['branch']}@{str(cp.get('commit_sha', ''))[:8]}"
                if cp.get("file_count"):
                    cp_lbl += f" ({cp['file_count']} tệp)"
            tree.insert(
                "",
                "end",
                iid=pid,
                values=(pid, sync_lbl, p.get("active_host", ""), p.get("revision", 0), local_lbl, cp_lbl),
            )
        state_box["recovery_map"] = rec_map
        if state_box["selected_id"] and tree.exists(state_box["selected_id"]):
            tree.selection_set(state_box["selected_id"])
            show_history(state_box["selected_id"])
        elif current_project:
            cur_pid = sync_mod.find_project_id_for_local_path(home, current_project)
            if cur_pid and tree.exists(cur_pid):
                tree.selection_set(cur_pid)
                state_box["selected_id"] = cur_pid
                show_history(cur_pid)
        _update_action_states()

    def on_select(_event=None):
        p = selected_project()
        state_box["selected_id"] = p["project_id"] if p else None
        show_history(state_box["selected_id"])
        _update_action_states()

    tree.bind("<<TreeviewSelect>>", on_select)

    def refresh():
        if not _widget_alive():
            return
        tr = get_transport()

        def _work():
            return sync_mod.list_hub_projects(home, tr)

        def _on_done(projects: list[dict]):
            now_ep = time.time()
            state_box["cache_epoch"] = now_ep
            state_box["last_hub_error"] = ""
            try:
                hub_v2.save_catalog_cache(home, projects, machine_id=tr.machine_id, fetched_epoch=now_ep)
            except OSError:
                pass
            _render_projects(projects)
            _update_cache_badge()
            status_var.set(f"Đã tải {len(projects)} dự án từ Hub.")
            if not controller.active_writes_snapshot():
                _set_progress_idle()

        def _on_error(exc: Exception):
            msg = exc.message if isinstance(exc, sync_mod.SyncError) else str(exc)
            state_box["last_hub_error"] = msg
            _update_cache_badge()
            status_var.set(f"Lỗi tải danh mục (đang giữ cache cũ nếu có): {msg}")
            if not controller.active_writes_snapshot():
                _set_progress_idle()

        started = controller.start_refresh(_work, on_done=_on_done, on_error=_on_error)
        if started:
            status_var.set("Đang làm mới danh mục từ Hub...")
            if not controller.active_writes_snapshot():
                _set_progress_busy("Đang đọc Hub...")

    def _on_worker_progress(pid: str, op_label: str, ev: dict):
        _set_progress_busy(f"{pid}: {op_label}", event=ev)
        msg = ev.get("message")
        if msg:
            status_var.set(f"[{pid}] {msg}")

    def do_register():
        folder = filedialog.askdirectory(
            title="Chọn thư mục dự án để đăng ký lên Hub",
            initialdir=current_project or cfg["workspace_root"],
            parent=win,
        )
        if not folder:
            return
        folder_p = Path(folder)
        default_pid = sync_mod.re.sub(r"[^a-z0-9_-]+", "-", folder_p.name.lower()).strip("-_") or "du-an"
        pid_raw = simpledialog.askstring(
            "Đăng ký dự án",
            "Mã project_id (chữ thường, số, -, _):",
            initialvalue=default_pid,
            parent=win,
        )
        if not pid_raw:
            return
        pid = pid_raw.strip()
        kind = "git" if (folder_p / ".git").exists() else "docs"
        hook_spec = None
        if kind == "git" and (folder_p / ".githooks").is_dir():
            if messagebox.askyesno(
                "Phê duyệt hook repo?",
                f"Phát hiện .githooks trong {folder_p.name}. Phê duyệt hook này cho dự án pilot?",
                parent=win,
                default="no",
            ):
                hook_spec = sync_mod.compute_approved_hook_spec(folder_p, ".githooks")

        tr = get_transport()

        def _work(progress_cb):
            progress_cb({"phase": "Đăng ký", "message": f"Đang đăng ký {pid} lên Hub..."})
            return sync_mod.register_project(
                home,
                tr,
                project_id=pid,
                local_path=folder_p,
                kind=kind,
                approved_hook=hook_spec,
            )

        def _done(_proj):
            _set_progress_idle()
            status_var.set(f"Đã đăng ký {pid} ở revision 0 (chưa có checkpoint).")
            refresh()

        def _err(exc: Exception):
            _set_progress_idle()
            msg = exc.message if isinstance(exc, sync_mod.SyncError) else str(exc)
            status_var.set(f"Không đăng ký được {pid}: {msg}")
            messagebox.showerror("Không đăng ký được", msg, parent=win)
            refresh()

        ok, busy_msg = controller.start_project_write(
            pid,
            "đăng ký",
            _work,
            on_progress=_on_worker_progress,
            on_done=_done,
            on_error=_err,
        )
        if not ok:
            status_var.set(busy_msg)
            messagebox.showwarning("Đang bận", busy_msg, parent=win)
        else:
            status_var.set(f"Đang đăng ký dự án {pid}...")
            _set_progress_busy(f"{pid}: Đăng ký")
            _render_projects(state_box["projects"])

    def do_toggle():
        p = selected_project()
        if not p:
            messagebox.showinfo("Đồng bộ", "Hãy chọn một dự án trước.", parent=win)
            return
        pid = p["project_id"]
        want = not bool(p.get("sync_enabled"))
        tr = get_transport()

        def _work(progress_cb):
            progress_cb({"phase": "Công tắc", "message": f"Đang {'BẬT' if want else 'TẮT'} đồng bộ {pid}..."})
            return hub_v2.toggle_project_sync_v2(home, tr, project_id=pid, enabled=want)

        def _done(res: dict):
            _set_progress_idle()
            rec = res.get("reconcile", {})
            msg = f"Đã {'BẬT' if want else 'TẮT'} đồng bộ dự án {pid} (rev {res['project']['revision']})."
            if want and rec.get("differences"):
                msg += "\n\nĐối chiếu cục bộ (chưa tự ghi đè):\n- " + "\n- ".join(rec["differences"])
            status_var.set(f"Đã cập nhật công tắc {pid} (rev {res['project']['revision']}).")
            messagebox.showinfo("Công tắc đồng bộ", msg, parent=win)
            refresh()

        def _err(exc: Exception):
            _set_progress_idle()
            msg = exc.message if isinstance(exc, sync_mod.SyncError) else str(exc)
            status_var.set(f"Lỗi bật/tắt đồng bộ {pid}: {msg}")
            messagebox.showerror("Lỗi bật/tắt đồng bộ", msg, parent=win)
            refresh()

        ok, busy_msg = controller.start_project_write(
            pid,
            "bật/tắt",
            _work,
            on_progress=_on_worker_progress,
            on_done=_done,
            on_error=_err,
        )
        if not ok:
            status_var.set(busy_msg)
            messagebox.showwarning("Đang bận", busy_msg, parent=win)
        else:
            status_var.set(f"Đang đổi trạng thái đồng bộ {pid}...")
            _set_progress_busy(f"{pid}: Công tắc")
            _render_projects(state_box["projects"])

    def _launch_send_worker(
        pid: str,
        summary: str,
        chosen_threads: list[str],
        chosen_untracked: list[str] | None,
    ):
        tr = get_transport()

        def _work(progress_cb):
            progress_cb({"phase": "Gửi bàn giao", "message": f"Đang chuẩn bị và gửi {pid}..."})
            kwargs: dict[str, Any] = {
                "project_id": pid,
                "summary": summary,
                "selected_thread_ids": chosen_threads,
            }
            if chosen_untracked is not None:
                kwargs["selected_untracked"] = chosen_untracked
            return _call_with_optional_progress(sync_mod.handoff_send, home, tr, progress_cb=progress_cb, **kwargs)

        def _done(res: dict):
            _set_progress_idle()
            proj = res["project"]
            cp = proj["published_checkpoint"]
            status_var.set(f"Đã gửi bàn giao {pid} (rev {proj['revision']}).")
            messagebox.showinfo(
                "Đã gửi bàn giao",
                f"Dự án: {proj['project_id']}\nRevision: {proj['revision']}\n"
                f"Nhánh: {cp['branch']} @ {str(cp.get('commit_sha', ''))[:12]}\nHash: {str(cp.get('checkpoint_hash', ''))[:16]}…",
                parent=win,
            )
            refresh()

        def _err(exc: Exception):
            _set_progress_idle()
            if isinstance(exc, sync_mod.UntrackedSelectionRequired):
                picked_untracked = _ask_untracked_selection(win, exc.untracked_files)
                if picked_untracked is None:
                    status_var.set("Đã hủy gửi bàn giao.")
                    refresh()
                    return
                _launch_send_worker(pid, summary, chosen_threads, picked_untracked)
                return
            msg = exc.message if isinstance(exc, sync_mod.SyncError) else str(exc)
            status_var.set(f"Gửi bàn giao {pid} bị chặn: {msg}")
            messagebox.showerror("Gửi bàn giao bị chặn", msg, parent=win)
            refresh()

        ok, busy_msg = controller.start_project_write(
            pid,
            "gửi bàn giao",
            _work,
            on_progress=_on_worker_progress,
            on_done=_done,
            on_error=_err,
        )
        if not ok:
            status_var.set(busy_msg)
            messagebox.showwarning("Đang bận", busy_msg, parent=win)
        else:
            status_var.set(f"Đang gửi bàn giao {pid} ở luồng nền...")
            _set_progress_busy(f"{pid}: Đang gửi...")
            _render_projects(state_box["projects"])

    def do_send():
        p = selected_project()
        if not p:
            messagebox.showinfo("Gửi bàn giao", "Hãy chọn một dự án trước.", parent=win)
            return
        pid = p["project_id"]
        active_op = controller.active_write_for(pid)
        if active_op:
            msg = f"Dự án {pid} đang chạy thao tác '{active_op}'; vui lòng chờ hoàn tất."
            status_var.set(msg)
            messagebox.showwarning("Đang bận", msg, parent=win)
            return
        rec = hub_v2.read_local_recovery_status(home, pid)
        if rec and rec.get("blocks_send"):
            msg = f"Chặn gửi bàn giao {pid}: {rec.get('message')} (phục hồi tại: {rec.get('recovery_path')})."
            status_var.set(msg)
            messagebox.showerror("Đang cần phục hồi", msg, parent=win)
            return

        # Ask ALL scope/thread/untracked prompts on main thread BEFORE launching background worker.
        summary = simpledialog.askstring("Gửi bàn giao", f"Tóm tắt bàn giao cho {pid}:", parent=win)
        if summary is None:
            return
        chosen_threads: list[str] = []
        chosen_untracked: list[str] | None = None
        lpath = sync_mod.get_local_project_path(home, pid)
        if lpath is not None and lpath.is_dir():
            avail_threads = sync_mod._iter_project_threads(home, lpath)
            if avail_threads:
                picked = _ask_thread_selection(win, avail_threads)
                if picked is None:
                    status_var.set("Đã hủy gửi bàn giao.")
                    return
                chosen_threads = picked
            if p.get("kind") == "git" and (lpath / ".git").exists():
                try:
                    wt = sync_mod.inspect_working_tree(lpath)
                    if wt.get("untracked_files"):
                        picked_u = _ask_untracked_selection(win, wt["untracked_files"])
                        if picked_u is None:
                            status_var.set("Đã hủy gửi bàn giao.")
                            return
                        chosen_untracked = picked_u
                except sync_mod.SyncError:
                    pass
            else:
                preview_fn = getattr(sync_mod, "preview_handoff_send", None)
                if callable(preview_fn):
                    try:
                        preview = preview_fn(home, pid)
                        if isinstance(preview, dict) and not _confirm_send_scope_preview(win, pid, preview):
                            status_var.set("Đã hủy gửi bàn giao.")
                            return
                    except sync_mod.SyncError as exc:
                        messagebox.showerror("Lỗi xem trước phạm vi", exc.message, parent=win)
                        return

        _launch_send_worker(pid, summary, chosen_threads, chosen_untracked)

    def do_receive():
        p = selected_project()
        if not p:
            messagebox.showinfo("Nhận tiếp nối", "Hãy chọn một dự án trước.", parent=win)
            return
        pid = p["project_id"]
        tr = get_transport()

        def _work(progress_cb):
            progress_cb({"phase": "Nhận tiếp nối", "message": f"Đang tải và xác minh {pid}..."})
            return _call_with_optional_progress(
                sync_mod.handoff_receive,
                home,
                tr,
                progress_cb=progress_cb,
                project_id=pid,
            )

        def _done(res: dict):
            _set_progress_idle()
            notice = ("\n\nLưu ý: " + res["offline_source_notice"]) if res.get("offline_source_notice") else ""
            status_var.set(f"Đã nhận tiếp nối {pid} (rev {res['project']['revision']}).")
            messagebox.showinfo(
                "Đã nhận tiếp nối",
                f"Dự án: {pid}\nThư mục: {res['local_path']}\n"
                f"Revision mới: {res['project']['revision']}{notice}",
                parent=win,
            )
            refresh()

        def _err(exc: Exception):
            _set_progress_idle()
            if isinstance(exc, sync_mod.SyncError) and exc.code in (
                "dirty_checkout",
                "diverged_checkout",
                "diverged_branch",
            ) and exc.details.get("bundle_path"):
                if messagebox.askyesno(
                    "Checkout cục bộ bẩn/phân nhánh",
                    exc.message + "\n\nBạn có muốn mở mốc bàn giao ở một thư mục worktree riêng (giữ nguyên thư mục cũ)?",
                    parent=win,
                    default="yes",
                ):
                    wt_dir = filedialog.askdirectory(title="Chọn thư mục cha để tạo worktree riêng", parent=win)
                    if wt_dir:
                        dest_wt = Path(wt_dir) / f"{pid}-handoff-{exc.details['commit_sha'][:8]}"
                        lpath = sync_mod.get_local_project_path(home, pid)
                        bundle_p = exc.details["bundle_path"]
                        csha = exc.details["commit_sha"]

                        def _wt_work(progress_cb):
                            progress_cb({"phase": "Worktree", "message": f"Đang tạo worktree tại {dest_wt}..."})
                            return sync_mod.open_handoff_worktree(lpath, bundle_p, csha, dest_wt)

                        def _wt_done(created):
                            _set_progress_idle()
                            status_var.set(f"Đã tạo worktree riêng tại {created}.")
                            messagebox.showinfo("Đã mở worktree riêng", f"Đã tạo worktree tách biệt tại:\n{created}", parent=win)
                            refresh()

                        def _wt_err(wexc: Exception):
                            _set_progress_idle()
                            wmsg = wexc.message if isinstance(wexc, sync_mod.SyncError) else str(wexc)
                            messagebox.showerror("Không tạo được worktree", wmsg, parent=win)
                            refresh()

                        controller.start_project_write(
                            pid,
                            "tạo worktree",
                            _wt_work,
                            on_progress=_on_worker_progress,
                            on_done=_wt_done,
                            on_error=_wt_err,
                        )
                        return
            else:
                msg = exc.message if isinstance(exc, sync_mod.SyncError) else str(exc)
                status_var.set(f"Chưa tiếp nối {pid}: {msg}")
                messagebox.showerror("Chưa tiếp nối", msg, parent=win)
            refresh()

        ok, busy_msg = controller.start_project_write(
            pid,
            "nhận tiếp nối",
            _work,
            on_progress=_on_worker_progress,
            on_done=_done,
            on_error=_err,
        )
        if not ok:
            status_var.set(busy_msg)
            messagebox.showwarning("Đang bận", busy_msg, parent=win)
        else:
            status_var.set(f"Đang nhận tiếp nối {pid} ở luồng nền...")
            _set_progress_busy(f"{pid}: Đang nhận...")
            _render_projects(state_box["projects"])

    def do_recover():
        p = selected_project()
        if not p:
            return
        pid = p["project_id"]
        rec = hub_v2.read_local_recovery_status(home, pid)
        if not rec or not rec.get("in_recovery"):
            messagebox.showinfo("Phục hồi", f"Dự án {pid} hiện không có giao dịch dở cần phục hồi.", parent=win)
            refresh()
            return
        recover_fn = getattr(sync_mod, "recover_project", None)
        if not callable(recover_fn):
            messagebox.showwarning(
                "Trạng thái phục hồi",
                f"Dự án {pid}: {rec.get('message')}\nĐường dẫn vùng tạm/journal: {rec.get('recovery_path')}",
                parent=win,
            )
            return
        tr = get_transport()

        def _work(progress_cb):
            progress_cb({"phase": "Phục hồi", "message": f"Đang khôi phục giao dịch cho {pid}..."})
            return _call_with_optional_progress(recover_fn, home, tr, progress_cb=progress_cb, project_id=pid)

        def _done(res):
            _set_progress_idle()
            summary = res.get("message") if isinstance(res, dict) and res.get("message") else f"Đã hoàn tất phục hồi cho {pid}."
            status_var.set(summary)
            messagebox.showinfo("Phục hồi", summary, parent=win)
            refresh()

        def _err(exc: Exception):
            _set_progress_idle()
            msg = exc.message if isinstance(exc, sync_mod.SyncError) else str(exc)
            status_var.set(f"Phục hồi {pid} chưa xong: {msg}")
            messagebox.showerror("Chưa khôi phục được", msg, parent=win)
            refresh()

        ok, busy_msg = controller.start_project_write(
            pid,
            "phục hồi",
            _work,
            on_progress=_on_worker_progress,
            on_done=_done,
            on_error=_err,
        )
        if not ok:
            status_var.set(busy_msg)
            messagebox.showwarning("Đang bận", busy_msg, parent=win)
        else:
            status_var.set(f"Đang phục hồi {pid}...")
            _set_progress_busy(f"{pid}: Đang phục hồi...")
            _render_projects(state_box["projects"])

    def do_open_local():
        p = selected_project()
        if not p or not p.get("local_path"):
            messagebox.showinfo("Mở dự án", "Dự án chưa có thư mục cục bộ trên máy này. Bấm Nhận tiếp nối trước.", parent=win)
            return
        pid = p["project_id"]
        rec = hub_v2.read_local_recovery_status(home, pid)
        if rec and rec.get("blocks_open"):
            msg = f"Chặn mở {pid} vì đang có giao dịch áp dụng/phục hồi chưa xong:\n{rec.get('message')}\nĐường dẫn: {rec.get('recovery_path')}"
            status_var.set(f"Chặn mở {pid} (cần phục hồi).")
            messagebox.showerror("Đang áp dụng / phục hồi", msg, parent=win)
            return
        lp = Path(p["local_path"])
        if on_open_project is not None:
            on_open_project(str(lp))
        else:
            _open_folder(lp)

    tk.Button(actions, text="Làm mới", command=refresh).pack(side="left", padx=(0, 6))
    tk.Button(actions, text="Đăng ký dự án", command=do_register).pack(side="left", padx=(0, 6))
    tk.Button(actions, text="Bật / Tắt đồng bộ", command=do_toggle).pack(side="left", padx=(0, 6))
    tk.Button(actions, text="Gửi bàn giao", command=do_send).pack(side="left", padx=(0, 6))
    tk.Button(actions, text="Nhận tiếp nối", command=do_receive).pack(side="left", padx=(0, 6))
    tk.Button(actions, text="Mở thư mục dự án", command=do_open_local).pack(side="left", padx=(0, 6))
    recover_btn = tk.Button(actions, text="Phục hồi", command=do_recover, state="disabled")
    recover_btn.pack(side="left")

    tk.Label(win, textvariable=status_var, anchor="w", fg="#333333").pack(fill="x", padx=10, pady=(0, 8))

    def _poll_queue():
        if not _widget_alive():
            return
        controller.drain(_widget_alive)
        if _widget_alive():
            try:
                state_box["after_poll_id"] = win.after(max(10, int(poll_interval_ms)), _poll_queue)
            except tk.TclError:
                controller.mark_closed()

    def _tick_cache_age():
        if not _widget_alive():
            return
        _update_cache_badge()
        if _widget_alive():
            try:
                state_box["after_age_id"] = win.after(5000, _tick_cache_age)
            except tk.TclError:
                controller.mark_closed()

    def _on_destroy(event):
        if event.widget is not win:
            return
        controller.mark_closed()
        for aid_key in ("after_poll_id", "after_age_id"):
            aid = state_box.get(aid_key)
            if aid is not None:
                try:
                    win.after_cancel(aid)
                except tk.TclError:
                    pass
                state_box[aid_key] = None

    win.bind("<Destroy>", _on_destroy)

    # Expose controller & test hooks cleanly without changing public signature.
    win._sync_controller = controller  # type: ignore[attr-defined]
    win._sync_state_box = state_box  # type: ignore[attr-defined]
    win._sync_tree = tree  # type: ignore[attr-defined]
    win._sync_status_var = status_var  # type: ignore[attr-defined]
    win._sync_cache_var = cache_var  # type: ignore[attr-defined]
    win._sync_progress_var = progress_var  # type: ignore[attr-defined]
    win._sync_refresh = refresh  # type: ignore[attr-defined]

    # Render aged cache immediately (0ms UI block), then refresh from Hub in background.
    cached = hub_v2.load_catalog_cache(home)
    if cached is not None:
        state_box["cache_epoch"] = cached.get("fetched_epoch")
        _render_projects(cached["projects"])
        _update_cache_badge()
        status_var.set(f"Hiển thị {len(cached['projects'])} dự án từ cache; đang làm mới từ Hub...")
    else:
        _update_cache_badge()

    state_box["after_poll_id"] = win.after(max(10, int(poll_interval_ms)), _poll_queue)
    state_box["after_age_id"] = win.after(5000, _tick_cache_age)
    refresh()
    return win
