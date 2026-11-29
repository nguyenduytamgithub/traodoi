"""Tkinter UI for TraoDoi Sync Hub (project catalog, BẬT/TẮT toggle, handoff, read-only history).

Strictly stdlib Tkinter. Passes real local project paths to existing TraoDoi
windows without altering canonical_project, bindings, cursors, or live threads.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import traodoi_sync as sync_mod


def _open_folder(path: Path) -> None:
    if not path.is_dir():
        return
    if os.name == "nt":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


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


def render_readonly_history_text(history: dict) -> str:
    """Format read-only synced history snapshot for display in GUI (pure read-only)."""
    if not history.get("exists") or not history.get("manifest"):
        return "Chưa có bản chụp lịch sử bàn giao nào cho dự án này trên máy."
    m = history["manifest"]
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
) -> tk.Toplevel:
    home = Path(bus_home)
    win = tk.Toplevel(parent)
    win.title("TraoDoi — Đồng bộ dự án & Lịch sử bàn giao")
    win.geometry("920x640")
    win.transient(parent)

    state_box: dict = {"projects": [], "selected_id": None}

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

    status_var = tk.StringVar(value="Sẵn sàng.")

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

    # Project table
    cols = ("project_id", "sync", "active_host", "revision", "local", "checkpoint")
    tree = ttk.Treeview(win, columns=cols, show="headings", height=9)
    headings = {
        "project_id": ("Mã dự án", 145),
        "sync": ("Đồng bộ", 85),
        "active_host": ("Máy giữ quyền", 145),
        "revision": ("Rev", 55),
        "local": ("Trên máy này", 160),
        "checkpoint": ("Mốc bàn giao", 280),
    }
    for col, (label, width) in headings.items():
        tree.heading(col, text=label)
        tree.column(col, width=width, anchor="w")
    tree.pack(fill="x", padx=10, pady=4)

    # Action bar
    actions = tk.Frame(win)
    actions.pack(fill="x", padx=10, pady=4)

    # Read-only history pane
    hist_frame = ttk.LabelFrame(win, text="Lịch sử bàn giao (chỉ đọc — ~/.traodoi/synced_history/<project_id>)")
    hist_frame.pack(fill="both", expand=True, padx=10, pady=(4, 6))
    hist_text = tk.Text(hist_frame, wrap="word", state="disabled")
    hist_sb = ttk.Scrollbar(hist_frame, orient="vertical", command=hist_text.yview)
    hist_text.configure(yscrollcommand=hist_sb.set)
    hist_text.pack(side="left", fill="both", expand=True)
    hist_sb.pack(side="right", fill="y")

    def show_history(pid: str | None):
        hist_text.configure(state="normal")
        hist_text.delete("1.0", "end")
        if pid:
            hist = sync_mod.load_synced_history(home, pid)
            hist_text.insert("1.0", render_readonly_history_text(hist))
        else:
            hist_text.insert("1.0", "Chọn một dự án ở danh sách phía trên để xem lịch sử bàn giao chỉ đọc.")
        hist_text.configure(state="disabled")

    def selected_project() -> dict | None:
        sel = tree.selection()
        if not sel:
            return None
        pid = sel[0]
        for p in state_box["projects"]:
            if p["project_id"] == pid:
                return p
        return None

    def on_select(_event=None):
        p = selected_project()
        state_box["selected_id"] = p["project_id"] if p else None
        show_history(state_box["selected_id"])

    tree.bind("<<TreeviewSelect>>", on_select)

    def refresh():
        try:
            projects = sync_mod.list_hub_projects(home, get_transport())
            state_box["projects"] = projects
            tree.delete(*tree.get_children())
            for p in projects:
                pid = p["project_id"]
                sync_lbl = "PRODUCTION" if p.get("protected_production") else ("BẬT" if p.get("sync_enabled") else "TẮT")
                local_lbl = "Chưa có bản cục bộ"
                if p.get("local_exists"):
                    local_lbl = "Có (chưa bàn giao)" if p.get("pending_offline_handoff") else "Đã ánh xạ"
                cp = p.get("published_checkpoint")
                cp_lbl = "Chưa có checkpoint" if not cp else f"rev {cp['rev']} · {cp['branch']}@{cp['commit_sha'][:8]}"
                tree.insert("", "end", iid=pid, values=(pid, sync_lbl, p.get("active_host", ""), p.get("revision", 0), local_lbl, cp_lbl))
            status_var.set(f"Đã tải {len(projects)} dự án từ Hub.")
            if state_box["selected_id"] and tree.exists(state_box["selected_id"]):
                tree.selection_set(state_box["selected_id"])
                show_history(state_box["selected_id"])
            elif current_project:
                cur_pid = sync_mod.find_project_id_for_local_path(home, current_project)
                if cur_pid and tree.exists(cur_pid):
                    tree.selection_set(cur_pid)
                    show_history(cur_pid)
        except sync_mod.SyncError as exc:
            status_var.set(f"Lỗi tải danh mục: {exc.message}")

    def do_register():
        folder = filedialog.askdirectory(title="Chọn thư mục dự án để đăng ký lên Hub", initialdir=current_project or cfg["workspace_root"], parent=win)
        if not folder:
            return
        folder_p = Path(folder)
        default_pid = sync_mod.re.sub(r"[^a-z0-9_-]+", "-", folder_p.name.lower()).strip("-_") or "du-an"
        pid = simpledialog.askstring("Đăng ký dự án", "Mã project_id (chữ thường, số, -, _):", initialvalue=default_pid, parent=win)
        if not pid:
            return
        kind = "git" if (folder_p / ".git").exists() else "docs"
        hook_spec = None
        if kind == "git" and (folder_p / ".githooks").is_dir():
            if messagebox.askyesno("Phê duyệt hook repo?", f"Phát hiện .githooks trong {folder_p.name}. Phê duyệt hook này cho dự án pilot?", parent=win, default="no"):
                hook_spec = sync_mod.compute_approved_hook_spec(folder_p, ".githooks")
        try:
            sync_mod.register_project(home, get_transport(), project_id=pid.strip(), local_path=folder_p, kind=kind, approved_hook=hook_spec)
            status_var.set(f"Đã đăng ký {pid} ở revision 0 (chưa có checkpoint).")
            refresh()
        except sync_mod.SyncError as exc:
            messagebox.showerror("Không đăng ký được", exc.message, parent=win)

    def do_toggle():
        p = selected_project()
        if not p:
            messagebox.showinfo("Đồng bộ", "Hãy chọn một dự án trước.", parent=win)
            return
        want = not bool(p.get("sync_enabled"))
        try:
            res = sync_mod.toggle_project_sync(home, get_transport(), project_id=p["project_id"], enabled=want)
            rec = res.get("reconcile", {})
            msg = f"Đã {'BẬT' if want else 'TẮT'} đồng bộ dự án {p['project_id']} (rev {res['project']['revision']})."
            if want and rec.get("differences"):
                msg += "\n\nĐối chiếu cục bộ (chưa tự ghi đè):\n- " + "\n- ".join(rec["differences"])
            messagebox.showinfo("Công tắc đồng bộ", msg, parent=win)
            refresh()
        except sync_mod.SyncError as exc:
            messagebox.showerror("Lỗi bật/tắt đồng bộ", exc.message, parent=win)

    def do_send():
        p = selected_project()
        if not p:
            messagebox.showinfo("Gửi bàn giao", "Hãy chọn một dự án trước.", parent=win)
            return
        summary = simpledialog.askstring("Gửi bàn giao", f"Tóm tắt bàn giao cho {p['project_id']}:", parent=win)
        if summary is None:
            return
        chosen_threads: list[str] = []
        lpath = sync_mod.get_local_project_path(home, p["project_id"])
        if lpath is not None and lpath.is_dir():
            avail_threads = sync_mod._iter_project_threads(home, lpath)
            if avail_threads:
                picked = _ask_thread_selection(win, avail_threads)
                if picked is None:
                    status_var.set("Đã hủy gửi bàn giao.")
                    return
                chosen_threads = picked
        chosen_untracked = None
        try:
            try:
                res = sync_mod.handoff_send(
                    home,
                    get_transport(),
                    project_id=p["project_id"],
                    summary=summary,
                    selected_thread_ids=chosen_threads,
                )
            except sync_mod.UntrackedSelectionRequired as req:
                chosen_untracked = _ask_untracked_selection(win, req.untracked_files)
                if chosen_untracked is None:
                    status_var.set("Đã hủy gửi bàn giao.")
                    return
                res = sync_mod.handoff_send(
                    home,
                    get_transport(),
                    project_id=p["project_id"],
                    summary=summary,
                    selected_untracked=chosen_untracked,
                    selected_thread_ids=chosen_threads,
                )
            proj = res["project"]
            cp = proj["published_checkpoint"]
            messagebox.showinfo(
                "Đã gửi bàn giao",
                f"Dự án: {proj['project_id']}\nRevision: {proj['revision']}\n"
                f"Nhánh: {cp['branch']} @ {cp['commit_sha'][:12]}\nHash: {cp['checkpoint_hash'][:16]}…",
                parent=win,
            )
            refresh()
        except sync_mod.SyncError as exc:
            messagebox.showerror("Gửi bàn giao bị chặn", exc.message, parent=win)
            refresh()

    def do_receive():
        p = selected_project()
        if not p:
            messagebox.showinfo("Nhận tiếp nối", "Hãy chọn một dự án trước.", parent=win)
            return
        try:
            res = sync_mod.handoff_receive(home, get_transport(), project_id=p["project_id"])
            notice = ("\n\nLưu ý: " + res["offline_source_notice"]) if res.get("offline_source_notice") else ""
            messagebox.showinfo(
                "Đã nhận tiếp nối",
                f"Dự án: {p['project_id']}\nThư mục: {res['local_path']}\n"
                f"Revision mới: {res['project']['revision']}{notice}",
                parent=win,
            )
            refresh()
        except sync_mod.SyncError as exc:
            if exc.code in ("dirty_checkout", "diverged_checkout", "diverged_branch") and exc.details.get("bundle_path"):
                if messagebox.askyesno(
                    "Checkout cục bộ bẩn/phân nhánh",
                    exc.message + "\n\nBạn có muốn mở mốc bàn giao ở một thư mục worktree riêng (giữ nguyên thư mục cũ)?",
                    parent=win,
                    default="yes",
                ):
                    wt_dir = filedialog.askdirectory(title="Chọn thư mục cha để tạo worktree riêng", parent=win)
                    if wt_dir:
                        dest_wt = Path(wt_dir) / f"{p['project_id']}-handoff-{exc.details['commit_sha'][:8]}"
                        try:
                            lpath = sync_mod.get_local_project_path(home, p["project_id"])
                            created = sync_mod.open_handoff_worktree(lpath, exc.details["bundle_path"], exc.details["commit_sha"], dest_wt)
                            messagebox.showinfo("Đã mở worktree riêng", f"Đã tạo worktree tách biệt tại:\n{created}", parent=win)
                        except sync_mod.SyncError as wexc:
                            messagebox.showerror("Không tạo được worktree", wexc.message, parent=win)
            else:
                messagebox.showerror("Chưa tiếp nối", exc.message, parent=win)
            refresh()

    def do_open_local():
        p = selected_project()
        if not p or not p.get("local_path"):
            messagebox.showinfo("Mở dự án", "Dự án chưa có thư mục cục bộ trên máy này. Bấm Nhận tiếp nối trước.", parent=win)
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
    tk.Button(actions, text="Mở thư mục dự án", command=do_open_local).pack(side="left")

    tk.Label(win, textvariable=status_var, anchor="w", fg="#333333").pack(fill="x", padx=10, pady=(0, 8))
    refresh()
    return win
