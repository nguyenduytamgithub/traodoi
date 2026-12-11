"""Tkinter UI for per-project, per-agent Session Lock (Claude, Codex, Antigravity).

Provides 3 anti-misbinding workflows:
1. One-click "Khóa phiên đang nối" (lock the currently connected session).
2. "Bắt phiên bằng chat" (90s Capture-then-Lock: click Capture, type one message in the
   exact chat window you want, TraoDoi captures & locks that verified human turn).
3. "Chọn từ danh sách..." (read-only project session picker showing sidebar titles,
   first/last prompt previews, timestamps, live listener status, and "Mở đúng chat Claude").
"""
from __future__ import annotations

from pathlib import Path
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from traodoi_agents import AGENT_DISPLAY, AI_AGENTS
from traodoi_bridge import (
    InvalidStateError,
    RuntimePaths,
    _read_antigravity_binding,
    _read_app,
    _read_bindings,
    canonical_project,
    claude_listener_observation,
)
from traodoi_session_lock import (
    DEFAULT_CAPTURE_TIMEOUT,
    active_capture,
    cancel_capture,
    lock_agent_session,
    read_session_locks,
    reset_corrupted_session_locks,
    short_session_id,
    start_capture,
    unlock_agent_session,
    update_lock_label_if_empty,
)
from traodoi_sessions import (
    discover_sessions,
    format_relative_time,
    lookup_session_info,
)


def _current_session_for(paths: RuntimePaths, project: str, agent: str) -> str | None:
    try:
        app = _read_app(paths, project)
        if app:
            return app.get(f'{agent}_session')
        if agent == 'antigravity':
            return _read_antigravity_binding(paths, project).get('antigravity_session')
        return _read_bindings(paths)['projects'].get(project, {}).get(f'{agent}_session')
    except (InvalidStateError, OSError, ValueError):
        return None


def open_claude_chat_preview(project: str, session_id: str) -> dict:
    """Bring the exact Claude Desktop chat to view for visual verification (never types/sends)."""
    if not session_id:
        return {'status': 'manual', 'reason': 'Thiếu mã phiên Claude.'}
    canonical = canonical_project(project)
    if sys.platform == 'darwin':
        from traodoi_mac_autostart import parent_context, run_helper
        ctx = parent_context(session_id, canonical)
        if ctx is None:
            return {
                'status': 'manual',
                'reason': 'Không khớp duy nhất thẻ Claude Desktop (cần đúng thư mục dự án gốc, tắt Worktree và tiêu đề không trùng).',
            }
        return run_helper({
            'mode': 'open',
            'parent_title': ctx['title'],
            'parent_local_id': ctx['local_id'],
            'parent_group': ctx['group'],
            'intent_file': '',
        })
    if sys.platform == 'win32':
        from traodoi_autostart import MIN_IDLE, _run_helper, parent_group, parent_title
        title = parent_title(session_id)
        if not title:
            return {
                'status': 'manual',
                'reason': 'Không tìm thấy tiêu đề duy nhất của phiên Claude Desktop trên Windows.',
            }
        return _run_helper({
            'mode': 'open',
            'card_title': '',
            'parent_title': title,
            'parent_group': parent_group(session_id, canonical),
            'allow_nav': False,
            'intent_file': '',
            'min_idle': MIN_IDLE,
            'request_id': '',
            'attempt_id': '',
        })
    return {'status': 'manual', 'reason': 'Chức năng mở đúng chat Claude chỉ hỗ trợ macOS và Windows.'}


def open_session_lock_dialog(
    parent,
    paths: RuntimePaths,
    project: str,
    *,
    colors: dict | None = None,
    on_changed=None,
    copy_callback=None,
    core=None,
):
    """Open (or focus existing) Session Lock manager dialog for ``project``."""
    canonical = canonical_project(project)
    palette = colors or {
        'bg': '#ffffff', 'fg': '#1f2328', 'panel': '#f3f5f7', 'muted': '#59636e',
        'border': '#c9d1d9', 'focus': '#1a6fb5', 'select': '#cce5ff',
        'claude': '#1a5fa8', 'codex': '#a8540f', 'antigravity': '#7b3fe4',
        'user': '#157a3a', 'warn': '#b00020',
    }

    existing = getattr(parent, '_traodoi_session_lock_win', None)
    if existing is not None:
        try:
            if existing.winfo_exists() and getattr(existing, '_traodoi_project', None) == canonical:
                existing.deiconify()
                existing.lift()
                existing.focus_force()
                return existing
            if existing.winfo_exists():
                existing.destroy()
        except tk.TclError:
            pass

    win = tk.Toplevel(parent)
    win._traodoi_project = canonical
    parent._traodoi_session_lock_win = win
    win.title(f'Khóa phiên nhận tin — {Path(canonical).name}')
    win.geometry('760x640')
    win.minsize(640, 520)
    win.configure(bg=palette['bg'])
    try:
        win.transient(parent)
    except tk.TclError:
        pass

    state_box = {
        'closed': False,
        'poll_after': None,
        'meta_cache': {},
        'meta_loading': False,
        'last_capture_seen': None,
        'last_lock_rev': None,
    }

    def _copy(text: str):
        if not text:
            return
        if callable(copy_callback):
            copy_callback(text)
        else:
            try:
                win.clipboard_clear()
                win.clipboard_append(text)
            except tk.TclError:
                pass
        banner_label.configure(fg=palette['user'])
        banner_var.set(f'Đã sao chép mã phiên: {text}')

    def _notify_changed():
        if callable(on_changed):
            try:
                on_changed()
            except Exception:
                pass

    header = tk.Frame(win, bg=palette['panel'], bd=1, relief='solid')
    header.pack(fill='x', padx=10, pady=(10, 6))
    tk.Label(
        header,
        text='KHÓA PHIÊN NHẬN TIN CHÍNH (ĐỘC LẬP THEO TỪNG MÔ HÌNH)',
        font=('Segoe UI', 11, 'bold'),
        bg=palette['panel'], fg=palette['fg'], anchor='w',
    ).pack(fill='x', padx=10, pady=(8, 2))
    tk.Label(
        header,
        text=(
            'Khi KHÓA một mô hình vào phiên đã chọn, các luồng chat mới mở thêm cùng dự án sẽ KHÔNG tự dành lượt vào TraoDoi.\n'
            'Tắt khóa (Mở khóa) để quay về chế độ tự động nhận phiên như cũ. Phiên Rà độc lập Mức 2/3/N vẫn hoạt động bình thường.'
        ),
        font=('Segoe UI', 9),
        bg=palette['panel'], fg=palette['muted'], anchor='w', justify='left', wraplength=710,
    ).pack(fill='x', padx=10, pady=(0, 8))

    banner_var = tk.StringVar(value='')
    banner_frame = tk.Frame(win, bg=palette['bg'])
    banner_frame.pack(fill='x', padx=10, pady=(0, 4))
    banner_label = tk.Label(
        banner_frame, textvariable=banner_var, font=('Segoe UI', 9, 'bold'),
        bg=palette['bg'], fg=palette['user'], anchor='w', justify='left', wraplength=620,
    )
    banner_label.pack(side='left', fill='x', expand=True)
    recover_btn = tk.Button(
        banner_frame, text='Đặt lại tệp khóa bị hỏng',
        command=lambda: _do_reset_corrupt(),
    )

    cards_holder = tk.Frame(win, bg=palette['bg'])
    cards_holder.pack(fill='both', expand=True, padx=10, pady=4)

    widgets: dict[str, dict] = {}

    def _run_claude_open(sid: str):
        banner_label.configure(fg=palette['focus'])
        banner_var.set(f'Đang mở đúng cửa sổ chat Claude ({short_session_id(sid)}) để bạn kiểm tra bằng mắt...')

        def worker():
            try:
                ans = open_claude_chat_preview(canonical, sid)
            except Exception as exc:
                ans = {'status': 'error', 'reason': str(exc)}

            def done():
                if state_box['closed'] or not win.winfo_exists():
                    return
                if ans.get('status') == 'opened':
                    banner_label.configure(fg=palette['user'])
                    banner_var.set('Đã đưa đúng cửa sổ chat Claude lên màn hình để bạn đối chiếu.')
                else:
                    banner_label.configure(fg=palette['warn'])
                    banner_var.set('Chưa mở được chat Claude: ' + str(ans.get('reason') or ans.get('status')))
            if state_box['closed']:
                return
            try:
                win.after(0, done)
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _do_reset_corrupt():
        if not messagebox.askyesno(
            'Đặt lại tệp khóa lỗi',
            'Tệp khóa phiên của dự án đang bị hỏng định dạng.\n'
            'Sao lưu tệp hỏng và đặt lại về trạng thái Mở khóa (tự động)?',
            parent=win,
        ):
            return
        try:
            backup = reset_corrupted_session_locks(paths, canonical)
            banner_label.configure(fg=palette['user'])
            banner_var.set(f'Đã đặt lại tệp khóa (sao lưu: {backup.name if backup else "không có"}).')
            _notify_changed()
            refresh_cards(reload_meta=True)
        except Exception as exc:
            banner_label.configure(fg=palette['warn'])
            banner_var.set(f'LỖI: {exc}')

    def _do_lock_current(agent: str):
        try:
            res = lock_agent_session(paths, canonical, agent, session=None, core=core)
            lbl = res.get('label') or short_session_id(res['session'])
            banner_label.configure(fg=palette['user'])
            banner_var.set(f'Đã KHÓA {AGENT_DISPLAY[agent]} vào phiên: {lbl} ({short_session_id(res["session"])}).')
            _notify_changed()
            refresh_cards(reload_meta=True)
        except Exception as exc:
            banner_label.configure(fg=palette['warn'])
            banner_var.set(f'LỖI khóa {AGENT_DISPLAY[agent]}: {exc}')

    def _do_unlock(agent: str):
        try:
            res = unlock_agent_session(paths, canonical, agent)
            banner_label.configure(fg=palette['user'])
            if res['was_locked']:
                banner_var.set(f'Đã MỞ KHÓA {AGENT_DISPLAY[agent]} (giữ nguyên phiên đang nối, quay về chế độ tự động như cũ).')
            else:
                banner_var.set(f'{AGENT_DISPLAY[agent]} đã ở chế độ tự động.')
            _notify_changed()
            refresh_cards(reload_meta=False)
        except Exception as exc:
            banner_label.configure(fg=palette['warn'])
            banner_var.set(f'LỖI mở khóa {AGENT_DISPLAY[agent]}: {exc}')

    def _do_start_capture(agent: str):
        try:
            cap = start_capture(paths, canonical, agent, timeout=DEFAULT_CAPTURE_TIMEOUT)
            state_box['last_capture_seen'] = (agent, cap['nonce'])
            banner_label.configure(fg=palette['focus'])
            banner_var.set(
                f'🎯 ĐANG BẮT PHIÊN {AGENT_DISPLAY[agent].upper()}: Hãy chuyển sang đúng cửa sổ chat '
                f'{AGENT_DISPLAY[agent]} bạn muốn khóa và gõ 1 câu bất kỳ (vd: "khóa phiên này").'
            )
            _notify_changed()
            refresh_cards(reload_meta=False)
        except Exception as exc:
            banner_label.configure(fg=palette['warn'])
            banner_var.set(f'LỖI bắt phiên {AGENT_DISPLAY[agent]}: {exc}')

    def _do_cancel_capture(agent: str):
        try:
            cancel_capture(paths, canonical, agent=agent)
            state_box['last_capture_seen'] = None
            banner_label.configure(fg=palette['muted'])
            banner_var.set(f'Đã hủy chế độ bắt phiên {AGENT_DISPLAY[agent]}.')
            _notify_changed()
            refresh_cards(reload_meta=False)
        except Exception as exc:
            banner_label.configure(fg=palette['warn'])
            banner_var.set(f'LỖI hủy bắt phiên: {exc}')

    def _open_picker(agent: str):
        picker = tk.Toplevel(win)
        picker.title(f'Chọn phiên {AGENT_DISPLAY[agent]} — {Path(canonical).name}')
        picker.geometry('760x540')
        picker.minsize(620, 440)
        picker.configure(bg=palette['bg'])
        try:
            picker.transient(win)
        except tk.TclError:
            pass

        p_state = {'items': [], 'filtered': [], 'loading': False, 'closed': False}

        top_bar = tk.Frame(picker, bg=palette['bg'])
        top_bar.pack(fill='x', padx=10, pady=(10, 4))
        tk.Label(
            top_bar, text=f'Danh sách phiên {AGENT_DISPLAY[agent]} của dự án:',
            font=('Segoe UI', 10, 'bold'), bg=palette['bg'], fg=palette['fg'],
        ).pack(side='left')
        arch_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            top_bar, text='Hiện cả phiên đã lưu trữ', variable=arch_var,
            bg=palette['bg'], fg=palette['fg'], selectcolor=palette['panel'],
            command=lambda: _load_sessions(),
        ).pack(side='right', padx=(8, 0))
        tk.Button(top_bar, text='Làm mới', command=lambda: _load_sessions()).pack(side='right')

        search_row = tk.Frame(picker, bg=palette['bg'])
        search_row.pack(fill='x', padx=10, pady=(0, 6))
        tk.Label(search_row, text='Lọc nhanh:', bg=palette['bg'], fg=palette['muted']).pack(side='left')
        search_var = tk.StringVar(value='')
        search_entry = tk.Entry(
            search_row, textvariable=search_var,
            bg=palette['panel'], fg=palette['fg'], insertbackground=palette['fg'],
        )
        search_entry.pack(side='left', fill='x', expand=True, padx=(6, 0))

        list_frame = tk.Frame(picker, bg=palette['bg'])
        list_frame.pack(fill='both', expand=True, padx=10, pady=(0, 6))
        scrollbar = tk.Scrollbar(list_frame)
        scrollbar.pack(side='right', fill='y')
        lb = tk.Listbox(
            list_frame, yscrollcommand=scrollbar.set, exportselection=False,
            font=('Segoe UI', 10), bg=palette['panel'], fg=palette['fg'],
            selectbackground=palette['select'], selectforeground=palette['fg'],
            activestyle='none',
        )
        lb.pack(side='left', fill='both', expand=True)
        scrollbar.configure(command=lb.yview)

        preview_frame = tk.LabelFrame(
            picker, text='Chi tiết phiên đang chọn (đối chiếu kỹ trước khi khóa)',
            bg=palette['bg'], fg=palette['fg'], font=('Segoe UI', 9, 'bold'),
        )
        preview_frame.pack(fill='x', padx=10, pady=(0, 6))
        preview_text = tk.Text(
            preview_frame, height=6, wrap='word', state='disabled',
            bg=palette['panel'], fg=palette['fg'], font=('Segoe UI', 9), bd=0,
        )
        preview_text.pack(fill='x', padx=6, pady=6)

        p_msg_var = tk.StringVar(value='Đang đọc danh sách phiên native...')
        tk.Label(
            picker, textvariable=p_msg_var, anchor='w', justify='left',
            bg=palette['bg'], fg=palette['muted'], font=('Segoe UI', 9),
        ).pack(fill='x', padx=10, pady=(0, 4))

        btn_row = tk.Frame(picker, bg=palette['bg'])
        btn_row.pack(fill='x', padx=10, pady=(0, 10))

        def _selected_item():
            sel = lb.curselection()
            if not sel:
                return None
            idx = sel[0]
            if 0 <= idx < len(p_state['filtered']):
                return p_state['filtered'][idx]
            return None

        def _render_preview(_event=None):
            item = _selected_item()
            preview_text.configure(state='normal')
            preview_text.delete('1.0', 'end')
            if not item:
                preview_text.insert('end', 'Chọn một phiên ở danh sách trên để xem đầy đủ tiêu đề, câu đầu/cuối và mã phiên.')
                pin_btn.configure(state='disabled')
                copy_id_btn.configure(state='disabled')
                if open_claude_btn is not None:
                    open_claude_btn.configure(state='disabled')
            else:
                tags = []
                if item.get('is_locked'):
                    tags.append('🔒 ĐANG KHÓA')
                if item.get('is_bound'):
                    tags.append('🔗 ĐANG NỐI')
                if agent == 'claude':
                    tags.append('🟢 Đang nghe' if item.get('listener_live') else '⚪ Chưa có listener')
                if item.get('run_status'):
                    tags.append(str(item['run_status']))
                if item.get('step_count') is not None:
                    tags.append(f'{item["step_count"]} bước')
                lines = [
                    f'Tiêu đề: {item.get("title") or "(Chưa có tiêu đề)"}',
                    f'Trạng thái: {" · ".join(tags) if tags else "Sẵn sàng"}   |   Nguồn: {item.get("source") or agent}   |   Hoạt động: {format_relative_time(item.get("updated_at"))}',
                    f'Mã phiên đầy đủ: {item["session_id"]}',
                ]
                if item.get('first_prompt'):
                    lines.append(f'Câu nhắn đầu: {item["first_prompt"]}')
                if item.get('last_prompt') and item.get('last_prompt') != item.get('first_prompt'):
                    lines.append(f'Câu nhắn gần nhất: {item["last_prompt"]}')
                if agent == 'claude' and not item.get('listener_live'):
                    lines.append('⚠ Lưu ý Claude: Phiên này hiện chưa có listener; sau khi Gán & Khóa, hãy gõ 1 câu ngắn (vd: "tiếp") trong đúng chat đó 1 lần để kích hoạt nghe tin.')
                preview_text.insert('end', '\n'.join(lines))
                pin_btn.configure(state='normal')
                copy_id_btn.configure(state='normal')
                if open_claude_btn is not None:
                    open_claude_btn.configure(state='normal')
            preview_text.configure(state='disabled')

        def _apply_filter(*_args):
            q = search_var.get().strip().casefold()
            items = p_state['items']
            if q:
                filtered = [
                    it for it in items
                    if q in (it.get('title') or '').casefold()
                    or q in (it.get('first_prompt') or '').casefold()
                    or q in (it.get('last_prompt') or '').casefold()
                    or q in (it.get('session_id') or '').casefold()
                ]
            else:
                filtered = list(items)
            p_state['filtered'] = filtered
            lb.delete(0, 'end')
            for it in filtered:
                prefix = []
                if it.get('is_locked'):
                    prefix.append('🔒KHÓA')
                if it.get('is_bound'):
                    prefix.append('ĐANG NỐI')
                if agent == 'claude' and it.get('listener_live'):
                    prefix.append('🟢NGHE')
                badge = f'[{" · ".join(prefix)}] ' if prefix else ''
                title = it.get('title') or '(Không tiêu đề)'
                when = format_relative_time(it.get('updated_at'))
                snippet = it.get('last_prompt') or it.get('first_prompt') or ''
                snip_part = f' — "{snippet[:55]}"' if snippet and snippet.casefold() != title.casefold() else ''
                lb.insert('end', f'{badge}{title}{snip_part}  ({when} · {short_session_id(it["session_id"])})')
            if filtered:
                lb.selection_set(0)
            _render_preview()

        search_var.trace_add('write', _apply_filter)
        lb.bind('<<ListboxSelect>>', _render_preview)

        def _pin_selected():
            item = _selected_item()
            if not item:
                return
            sid = item['session_id']
            title = item.get('title') or short_session_id(sid)
            try:
                res = lock_agent_session(paths, canonical, agent, session=sid, label=title, core=core)
                note = f'Đã GÁN & KHÓA {AGENT_DISPLAY[agent]} vào: {title} ({short_session_id(sid)}).'
                if agent == 'claude' and res['switched'] and not item.get('listener_live'):
                    note += ' Hãy gõ 1 câu ngắn ("tiếp") trong đúng chat Claude đó để kích hoạt listener.'
                banner_label.configure(fg=palette['user'])
                banner_var.set(note)
                _notify_changed()
                refresh_cards(reload_meta=True)
                p_state['closed'] = True
                picker.destroy()
            except Exception as exc:
                messagebox.showerror('Không thể khóa phiên', str(exc), parent=picker)

        pin_btn = tk.Button(btn_row, text='🔒 Gán & Khóa phiên này', command=_pin_selected, state='disabled')
        pin_btn.pack(side='left', padx=(0, 6))
        copy_id_btn = tk.Button(
            btn_row, text='Copy mã phiên',
            command=lambda: _copy((_selected_item() or {}).get('session_id', '')),
            state='disabled',
        )
        copy_id_btn.pack(side='left', padx=(0, 6))
        open_claude_btn = None
        if agent == 'claude':
            open_claude_btn = tk.Button(
                btn_row, text='Mở đúng chat Claude',
                command=lambda: _run_claude_open((_selected_item() or {}).get('session_id', '')),
                state='disabled',
            )
            open_claude_btn.pack(side='left', padx=(0, 6))
        tk.Button(btn_row, text='Đóng', command=lambda: (p_state.__setitem__('closed', True), picker.destroy())).pack(side='right')

        def _load_sessions():
            if p_state['loading']:
                return
            p_state['loading'] = True
            p_msg_var.set('Đang quét danh sách phiên của dự án...')
            want_arch = bool(arch_var.get())

            def worker():
                try:
                    found = discover_sessions(
                        canonical, agent, paths=paths, include_archived=want_arch, limit=40, core=core,
                    )
                    err = None
                except Exception as exc:
                    found, err = [], exc

                def done():
                    p_state['loading'] = False
                    if p_state['closed'] or not picker.winfo_exists():
                        return
                    if err is not None:
                        p_msg_var.set(f'LỖI đọc danh sách phiên: {err}')
                        return
                    p_state['items'] = found
                    p_msg_var.set(
                        f'Tìm thấy {len(found)} phiên hợp lệ (đã tự động ẩn subagent và phiên rà độc lập).'
                        if found else
                        'Chưa thấy phiên nào của dự án này trên đĩa. Bạn có thể dùng "Bắt phiên bằng chat"!'
                    )
                    _apply_filter()
                if p_state['closed']:
                    return
                try:
                    picker.after(0, done)
                except (tk.TclError, RuntimeError):
                    pass

            threading.Thread(target=worker, daemon=True).start()

        picker.protocol('WM_DELETE_WINDOW', lambda: (p_state.__setitem__('closed', True), picker.destroy()))
        _load_sessions()

    for agent in AI_AGENTS:
        card = tk.LabelFrame(
            cards_holder,
            text=f'  {AGENT_DISPLAY[agent].upper()}  ',
            font=('Segoe UI', 10, 'bold'),
            bg=palette['panel'], fg=palette.get(agent, palette['fg']),
            bd=1, relief='groove',
        )
        card.pack(fill='x', pady=5)

        row_top = tk.Frame(card, bg=palette['panel'])
        row_top.pack(fill='x', padx=8, pady=(6, 2))
        badge_var = tk.StringVar(value='🔓 Tự động')
        badge_lbl = tk.Label(
            row_top, textvariable=badge_var, font=('Segoe UI', 9, 'bold'),
            bg=palette['panel'], fg=palette['muted'], anchor='w',
        )
        badge_lbl.pack(side='left')
        live_var = tk.StringVar(value='')
        live_lbl = tk.Label(
            row_top, textvariable=live_var, font=('Segoe UI', 9),
            bg=palette['panel'], fg=palette['muted'], anchor='e',
        )
        live_lbl.pack(side='right')

        info_var = tk.StringVar(value='Đang kiểm tra...')
        info_lbl = tk.Label(
            card, textvariable=info_var, font=('Segoe UI', 9),
            bg=palette['panel'], fg=palette['fg'], anchor='w', justify='left', wraplength=700,
        )
        info_lbl.pack(fill='x', padx=8, pady=(0, 4))

        cap_var = tk.StringVar(value='')
        cap_lbl = tk.Label(
            card, textvariable=cap_var, font=('Segoe UI', 9, 'bold'),
            bg=palette['panel'], fg=palette['focus'], anchor='w', justify='left', wraplength=700,
        )

        row_btns = tk.Frame(card, bg=palette['panel'])
        row_btns.pack(fill='x', padx=8, pady=(2, 8))
        lock_btn = tk.Button(row_btns, text='🔒 Khóa phiên đang nối', command=lambda a=agent: _do_lock_current(a))
        lock_btn.pack(side='left', padx=(0, 6))
        unlock_btn = tk.Button(row_btns, text='🔓 Mở khóa', command=lambda a=agent: _do_unlock(a))
        unlock_btn.pack(side='left', padx=(0, 6))
        cap_btn = tk.Button(row_btns, text='🎯 Bắt phiên bằng chat', command=lambda a=agent: _do_start_capture(a))
        cap_btn.pack(side='left', padx=(0, 6))
        cancel_cap_btn = tk.Button(row_btns, text='Hủy bắt', command=lambda a=agent: _do_cancel_capture(a))
        pick_btn = tk.Button(row_btns, text='📋 Chọn từ danh sách...', command=lambda a=agent: _open_picker(a))
        pick_btn.pack(side='left', padx=(0, 6))
        copy_btn = tk.Button(row_btns, text='Copy ID')
        copy_btn.pack(side='right')
        open_btn = None
        if agent == 'claude':
            open_btn = tk.Button(row_btns, text='Mở đúng chat')
            open_btn.pack(side='right', padx=(0, 6))

        widgets[agent] = {
            'badge_var': badge_var, 'badge_lbl': badge_lbl,
            'live_var': live_var, 'live_lbl': live_lbl,
            'info_var': info_var, 'cap_var': cap_var, 'cap_lbl': cap_lbl,
            'lock_btn': lock_btn, 'unlock_btn': unlock_btn,
            'cap_btn': cap_btn, 'cancel_cap_btn': cancel_cap_btn,
            'pick_btn': pick_btn, 'copy_btn': copy_btn, 'open_btn': open_btn,
            'row_btns': row_btns,
        }

    def _load_meta_async(sessions_map: dict[str, str | None]):
        if state_box['meta_loading']:
            return
        state_box['meta_loading'] = True

        def worker():
            found = {}
            for agent, sid in sessions_map.items():
                if sid:
                    try:
                        info = lookup_session_info(canonical, agent, sid, paths=paths, core=core)
                        found[(agent, sid)] = info
                        if info and info.get('title'):
                            update_lock_label_if_empty(paths, canonical, agent, sid, label=info['title'])
                    except Exception:
                        found[(agent, sid)] = None

            def done():
                state_box['meta_loading'] = False
                if state_box['closed'] or not win.winfo_exists():
                    return
                state_box['meta_cache'].update(found)
                refresh_cards(reload_meta=False)
            if state_box['closed']:
                return
            try:
                win.after(0, done)
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, daemon=True).start()

    def refresh_cards(*, reload_meta: bool = False):
        if state_box['closed'] or not win.winfo_exists():
            return
        try:
            lock_state = read_session_locks(paths, canonical)
            if recover_btn.winfo_manager():
                recover_btn.pack_forget()
        except InvalidStateError as exc:
            banner_label.configure(fg=palette['warn'])
            banner_var.set(f'⚠ Tệp khóa phiên bị hỏng (đang khóa an toàn fail-closed): {exc}')
            if not recover_btn.winfo_manager():
                recover_btn.pack(side='right', padx=(8, 0))
            return

        locks = lock_state['locks']
        cap = active_capture(paths, canonical)
        if cap is not None:
            state_box['last_capture_seen'] = (cap['agent'], cap['nonce'])

        # Detect capture completion automatically during polling!
        if state_box['last_capture_seen'] and cap is None:
            cap_agent, _cap_nonce = state_box['last_capture_seen']
            prev_rev = state_box['last_lock_rev']
            if prev_rev is not None and lock_state['lock_revision'] > prev_rev and cap_agent in locks:
                entry = locks[cap_agent]
                info = state_box['meta_cache'].get((cap_agent, entry['session']))
                lbl = (info or {}).get('title') or entry.get('label') or short_session_id(entry['session'])
                banner_label.configure(fg=palette['user'])
                banner_var.set(
                    f'✅ Đã BẮT & KHÓA thành công {AGENT_DISPLAY[cap_agent]} vào phiên: {lbl} ({short_session_id(entry["session"])})'
                )
                reload_meta = True
                _notify_changed()
            else:
                banner_label.configure(fg=palette['muted'])
                banner_var.set(f'Hết thời gian bắt phiên {AGENT_DISPLAY[cap_agent]} (giữ nguyên trạng thái khóa cũ).')
            state_box['last_capture_seen'] = None
        state_box['last_lock_rev'] = lock_state['lock_revision']

        need_meta: dict[str, str | None] = {}
        claude_obs = claude_listener_observation(paths, canonical)
        for agent in AI_AGENTS:
            w = widgets[agent]
            bound_sid = _current_session_for(paths, canonical, agent)
            entry = locks.get(agent)
            target_sid = entry['session'] if entry else bound_sid
            if target_sid and (reload_meta or (agent, target_sid) not in state_box['meta_cache']):
                need_meta[agent] = target_sid
            meta = state_box['meta_cache'].get((agent, target_sid)) if target_sid else None

            if entry:
                w['badge_var'].set('🔒 ĐANG KHÓA CỨNG (chặn phiên mới cướp lượt)')
                w['badge_lbl'].configure(fg=palette['user'])
                w['lock_btn'].configure(state='disabled')
                w['unlock_btn'].configure(state='normal')
            else:
                w['badge_var'].set('🔓 Tự động (mở chat mới sẽ tự nối như cũ)')
                w['badge_lbl'].configure(fg=palette['muted'])
                w['lock_btn'].configure(state='normal' if bound_sid else 'disabled')
                w['unlock_btn'].configure(state='disabled')

            if agent == 'claude':
                if not target_sid:
                    w['live_var'].set('Chưa nối phiên')
                    w['live_lbl'].configure(fg=palette['muted'])
                elif claude_obs == 'ĐANG NGHE':
                    w['live_var'].set('🟢 Listener: ĐANG NGHE')
                    w['live_lbl'].configure(fg=palette['user'])
                else:
                    w['live_var'].set(f'⚠ Listener: {claude_obs}')
                    w['live_lbl'].configure(fg=palette['warn'])
            else:
                w['live_var'].set('Đang nối' if bound_sid else 'Chưa nối phiên')
                w['live_lbl'].configure(fg=palette['user'] if bound_sid else palette['muted'])

            if not target_sid:
                w['info_var'].set('Chưa có phiên nào được gắn cho dự án này. Hãy chọn từ danh sách hoặc dùng "Bắt phiên bằng chat".')
                w['copy_btn'].configure(state='disabled')
                if w['open_btn'] is not None:
                    w['open_btn'].configure(state='disabled')
            else:
                title = (meta or {}).get('title') or (entry.get('label') if entry else '') or '(Đang đọc tiêu đề...)'
                first_p = (meta or {}).get('first_prompt') or ''
                last_p = (meta or {}).get('last_prompt') or ''
                when = format_relative_time((meta or {}).get('updated_at')) if meta and meta.get('updated_at') else ''
                parts = [f'Phiên: {title}   [{short_session_id(target_sid)}]']
                if when:
                    parts[0] += f' · {when}'
                if last_p and last_p.casefold() != title.casefold():
                    parts.append(f'Gần nhất: "{last_p[:90]}"')
                elif first_p and first_p.casefold() != title.casefold():
                    parts.append(f'Câu đầu: "{first_p[:90]}"')
                if entry and bound_sid != entry['session']:
                    parts.append(f'⚠ Phiên nhớ khác phiên khóa ({short_session_id(bound_sid)}).')
                w['info_var'].set('\n'.join(parts))
                w['copy_btn'].configure(state='normal', command=lambda s=target_sid: _copy(s))
                if w['open_btn'] is not None:
                    w['open_btn'].configure(state='normal', command=lambda s=target_sid: _run_claude_open(s))

            if cap and cap['agent'] == agent:
                remain = max(0, int(cap['expires_at'] - time.time()))
                w['cap_var'].set(
                    f'🎯 Đang chờ bạn gõ 1 câu vào đúng cửa sổ {AGENT_DISPLAY[agent]} để bắt & khóa (còn {remain}s)...'
                )
                if not w['cap_lbl'].winfo_manager():
                    w['cap_lbl'].pack(fill='x', padx=8, pady=(0, 4), before=w['row_btns'])
                if not w['cancel_cap_btn'].winfo_manager():
                    w['cancel_cap_btn'].pack(side='left', padx=(0, 6), after=w['cap_btn'])
                w['cap_btn'].configure(state='disabled')
            else:
                if w['cap_lbl'].winfo_manager():
                    w['cap_lbl'].pack_forget()
                if w['cancel_cap_btn'].winfo_manager():
                    w['cancel_cap_btn'].pack_forget()
                w['cap_btn'].configure(state='normal')

        if need_meta:
            _load_meta_async(need_meta)

    def _lock_all():
        locked_names = []
        errors = []
        for agent in AI_AGENTS:
            sid = _current_session_for(paths, canonical, agent)
            if not sid:
                continue
            try:
                lock_agent_session(paths, canonical, agent, session=None, core=core)
                locked_names.append(AGENT_DISPLAY[agent])
            except Exception as exc:
                errors.append(f'{AGENT_DISPLAY[agent]}: {exc}')
        if locked_names:
            banner_label.configure(fg=palette['user'])
            banner_var.set(f'Đã KHÓA tất cả phiên đang nối: {", ".join(locked_names)}.')
        elif errors:
            banner_label.configure(fg=palette['warn'])
            banner_var.set('LỖI: ' + ' | '.join(errors))
        else:
            banner_label.configure(fg=palette['muted'])
            banner_var.set('Chưa có mô hình nào đang nối phiên để khóa.')
        _notify_changed()
        refresh_cards(reload_meta=True)

    def _unlock_all():
        unlocked_names = []
        errors = []
        for agent in AI_AGENTS:
            try:
                res = unlock_agent_session(paths, canonical, agent)
                if res['was_locked']:
                    unlocked_names.append(AGENT_DISPLAY[agent])
            except Exception as exc:
                errors.append(f'{AGENT_DISPLAY[agent]}: {exc}')
        if errors:
            banner_label.configure(fg=palette['warn'])
            banner_var.set('LỖI: ' + ' | '.join(errors))
        elif unlocked_names:
            banner_label.configure(fg=palette['user'])
            banner_var.set(f'Đã MỞ KHÓA tất cả ({", ".join(unlocked_names)}); quay về chế độ tự động như cũ.')
        else:
            banner_label.configure(fg=palette['muted'])
            banner_var.set('Tất cả các mô hình đã ở chế độ tự động.')
        _notify_changed()
        refresh_cards(reload_meta=False)

    footer = tk.Frame(win, bg=palette['bg'])
    footer.pack(fill='x', padx=10, pady=(4, 10))
    tk.Button(footer, text='🔒 Khóa tất cả đang nối', command=_lock_all).pack(side='left', padx=(0, 6))
    tk.Button(footer, text='🔓 Mở khóa tất cả', command=_unlock_all).pack(side='left', padx=(0, 6))
    tk.Button(footer, text='Làm mới', command=lambda: refresh_cards(reload_meta=True)).pack(side='left')
    tk.Button(footer, text='Đóng', command=lambda: _close()).pack(side='right')

    def _poll():
        if state_box['closed'] or not win.winfo_exists():
            return
        refresh_cards(reload_meta=False)
        state_box['poll_after'] = win.after(1000, _poll)

    def _close(_event=None):
        state_box['closed'] = True
        if state_box['poll_after'] is not None:
            try:
                win.after_cancel(state_box['poll_after'])
            except tk.TclError:
                pass
            state_box['poll_after'] = None
        if getattr(parent, '_traodoi_session_lock_win', None) is win:
            parent._traodoi_session_lock_win = None
        try:
            win.destroy()
        except tk.TclError:
            pass

    win.protocol('WM_DELETE_WINDOW', _close)
    win.bind('<Escape>', _close)
    refresh_cards(reload_meta=True)
    state_box['poll_after'] = win.after(1000, _poll)
    return win
