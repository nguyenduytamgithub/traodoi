"""Two independent optional requirement suffixes, using only stdlib and Tk."""
import json
import hashlib
from pathlib import Path
import re
import time

from traodoi_bridge import RuntimePaths, session_lock, write_mapping_atomic


def append_suffix(body, text, *, enabled=True):
    if not enabled or not text.strip():
        return body
    # Match whole blocks, never delete short custom words embedded in prose.
    block = r'\r?\n'.join(re.escape(part) for part in text.replace('\r\n', '\n').split('\n'))
    pattern = re.compile(r'(?:(?:\r?\n){1,2}|\A)' + block + r'(?=\r?\n|\Z)')
    body = pattern.sub('', body)
    return body + '\n\n' + text


def setting_path(home, kind):
    if kind not in ('discussion', 'decision'):
        raise ValueError('Loại hậu tố không hợp lệ')
    return Path(home) / 'preferences' / ('suffix-' + kind + '.json')


def _validate(value):
    if (not isinstance(value, dict) or set(value) != {'enabled', 'text'}
            or type(value['enabled']) is not bool or not isinstance(value['text'], str)):
        raise ValueError('Thiết lập hậu tố không hợp lệ')
    return value


def load_setting(home, kind, default):
    try:
        value = json.loads(setting_path(home, kind).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'enabled': True, 'text': default}
    return _validate(value)


def setting_revision(value):
    return hashlib.sha256(json.dumps(_validate(value), ensure_ascii=False,
                                    sort_keys=True).encode('utf-8')).hexdigest()


def save_setting(home, kind, value, *, expected=None, default=''):
    path = setting_path(home, kind)
    _validate(value)
    deadline = time.monotonic() + 3
    while True:
        holder = session_lock(RuntimePaths(Path(home)), 'suffix:' + kind)
        if holder is not None:
            break
        if time.monotonic() >= deadline:
            raise OSError('Thiết lập hậu tố đang bận; bản nháp được giữ lại.')
        time.sleep(.025)
    try:
        if expected is not None and setting_revision(load_setting(home, kind, default)) != expected:
            raise ValueError('Hậu tố đã được sửa ở nơi khác; giữ bản nháp, mở lại để đối chiếu trước khi lưu.')
        write_mapping_atomic(path, value)
    finally:
        holder.close()


class SuffixControls:
    def __init__(self, parent, home, kind, default):
        import tkinter as tk
        from tkinter import ttk
        self.home, self.kind, self.default = home, kind, default
        self.label = 'Thảo luận' if kind == 'discussion' else 'Chốt'
        error = ''
        try:
            value = load_setting(home, kind, default)
        except (OSError, ValueError) as exc:
            value = {'enabled': False, 'text': default}
            error = f'Không đọc được hậu tố; đang tắt. Bấm Sửa… để lưu lại. ({exc})'
        self.text = value['text']
        self.saved_enabled = value['enabled']
        self.revision = setting_revision(value)
        self.frame = ttk.Frame(parent)
        self.frame.pack(fill='x', padx=6, pady=(2, 2))
        self.enabled = tk.BooleanVar(master=self.frame, value=value['enabled'])
        self.checkbox = ttk.Checkbutton(self.frame, text=f'Thêm yêu cầu khi {self.label.upper()}',
                                        variable=self.enabled, command=self.toggle)
        self.checkbox.pack(side='left')
        ttk.Button(self.frame, text='Sửa…', command=self.edit).pack(side='left', padx=6)
        self.status = tk.StringVar(master=self.frame, value=error)
        ttk.Label(self.frame, textvariable=self.status, wraplength=450).pack(side='left', fill='x', expand=True)
        self.dialog = None

    def refresh(self):
        """Refresh saved controls only, never overwrite an open editor's draft."""
        try:
            value = load_setting(self.home, self.kind, self.default)
            revision = setting_revision(value)
        except (OSError, ValueError) as exc:
            self.status.set(f'Chưa đọc được thiết lập: {exc}')
            return
        if revision != self.revision:
            self.text = value['text']
            self.saved_enabled = value['enabled']
            self.enabled.set(value['enabled'])
            self.revision = revision
            self.status.set('Đã cập nhật thiết lập từ giao diện khác')

    def toggle(self):
        try:
            value = {'enabled': self.enabled.get(), 'text': self.text}
            save_setting(self.home, self.kind, value, expected=self.revision, default=self.default)
        except (OSError, ValueError) as exc:
            self.enabled.set(self.saved_enabled)
            self.status.set(f'Chưa lưu được: {exc}')
            return
        self.saved_enabled = self.enabled.get()
        self.revision = setting_revision(value)
        self.status.set('Đã lưu')

    def edit(self):
        import tkinter as tk
        from tkinter import ttk
        from traodoi_input import preserve_unicode_wm_char
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift()
            return self.dialog
        dialog = self.dialog = tk.Toplevel(self.frame)
        dialog.title('Sửa yêu cầu — ' + self.label)
        dialog.transient(self.frame.winfo_toplevel())
        dialog.geometry('760x540')
        dialog.minsize(480, 320)
        ttk.Label(dialog, text=f'Nội dung này được thêm cuối phần {self.label} khi bật ô tick.\n'
                  'Thiết lập riêng; không đổi hậu tố của phần còn lại.').pack(fill='x', padx=12, pady=10)
        actions = ttk.Frame(dialog)
        actions.pack(side='bottom', fill='x', padx=12, pady=10)
        error = tk.StringVar(master=dialog)
        ttk.Label(dialog, textvariable=error, foreground='#b00020', wraplength=700).pack(side='bottom', fill='x', padx=12)
        holder = ttk.Frame(dialog)
        holder.pack(fill='both', expand=True, padx=12)
        editor = tk.Text(holder, wrap='word', undo=True, font=('Segoe UI', 12))
        scrollbar = ttk.Scrollbar(holder, command=editor.yview)
        editor.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        editor.pack(fill='both', expand=True)
        preserve_unicode_wm_char(editor)
        editor.insert('1.0', self.text)
        editor_revision = self.revision

        def save():
            text = editor.get('1.0', 'end-1c')
            try:
                value = {'enabled': self.enabled.get(), 'text': text}
                save_setting(self.home, self.kind, value, expected=editor_revision, default=self.default)
            except (OSError, ValueError) as exc:
                error.set(f'Chưa lưu được; nội dung vẫn còn trong ô: {exc}')
                return
            self.text = text
            self.saved_enabled = self.enabled.get()
            self.revision = setting_revision(value)
            self.status.set('Đã lưu')
            dialog.destroy()

        def reset():
            editor.delete('1.0', 'end')
            editor.insert('1.0', self.default)

        ttk.Button(actions, text='Mẫu mặc định', command=reset).pack(side='left')
        ttk.Button(actions, text='Hủy', command=dialog.destroy).pack(side='right')
        ttk.Button(actions, text='Lưu', command=save).pack(side='right', padx=8)
        dialog.bind('<Escape>', lambda event: dialog.destroy())
        editor.focus_set()
        return dialog
