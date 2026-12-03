"""Compact attachment draft controls; caller owns sending and draft switching."""
from __future__ import annotations

from tkinter import filedialog, ttk
import uuid

from traodoi_attachments import AttachmentError, import_bytes, import_files, validate_attachments


class AttachmentControls:
    def __init__(self, parent, text_widget, home, *, on_error, disabled_paste_message=None):
        self.home = home
        self.text_widget = text_widget
        self.on_error = on_error
        self._disabled_paste_message = disabled_paste_message
        self._records = []
        self._enabled = True
        self.frame = ttk.Frame(parent)
        self.frame.columnconfigure(2, weight=1)
        self.choose_button = ttk.Button(
            self.frame, text='Thêm tệp…', command=self.add_files)
        self.choose_button.grid(row=0, column=0, padx=(0, 4))
        self.paste_button = ttk.Button(
            self.frame, text='Dán ảnh', command=lambda: self.paste())
        self.paste_button.grid(row=0, column=1, padx=(0, 4))
        self.pending = ttk.Combobox(self.frame, state='readonly', width=30)
        self.pending.grid(row=0, column=2, sticky='ew')
        self.remove_button = ttk.Button(
            self.frame, text='Bỏ tệp', command=self.remove_selected)
        self.remove_button.grid(row=0, column=3, padx=(4, 0))
        # Tk maps physical Ctrl+V to this virtual event. Binding both would
        # risk importing twice and would bypass normal text/Unicode paste.
        self.text_widget.bind('<<Paste>>', self.paste, add='+')
        self._render()

    def records(self):
        return [dict(record) for record in self._records]

    def restore(self, records):
        # Draft switches copy metadata only. Stored bytes are checked on add/send.
        self._records = [dict(record) for record in records]
        self._render()

    def clear(self):
        self._records = []
        self._render()

    def set_enabled(self, enabled):
        self._enabled = bool(enabled)
        state = 'normal' if self._enabled else 'disabled'
        self.choose_button.configure(state=state)
        self.paste_button.configure(state=state)
        self.pending.configure(state='readonly' if self._enabled else 'disabled')
        self._render(self.pending.current())

    def _render(self, selected=0):
        count = len(self._records)
        values = [f'[{index + 1}/{count}] ' + ''.join(
            char if char.isprintable() else ' ' for char in record['name'])
                  for index, record in enumerate(self._records)]
        self.pending.configure(values=values)
        if values:
            self.pending.current(min(max(0, selected), count - 1))
        else:
            self.pending.set('Chưa có tệp')
        self.remove_button.configure(
            state='normal' if count and self._enabled else 'disabled')

    def add_files(self, paths=None):
        if not self._enabled:
            return
        if paths is None:
            paths = filedialog.askopenfilenames(
                parent=self.frame.winfo_toplevel(), title='Chọn tệp đính kèm')
        if not paths:
            return
        try:
            merged = validate_attachments(
                self.home, self.records() + import_files(self.home, paths))
        except (AttachmentError, OSError) as exc:
            self.on_error(str(exc))
            return
        self._records = merged
        self._render(len(merged) - 1)

    def remove_selected(self):
        if not self._enabled:
            return
        index = self.pending.current()
        if 0 <= index < len(self._records):
            del self._records[index]
            self._render(index)

    def paste(self, event=None):
        if not self._enabled:
            if self._disabled_paste_message:
                self.on_error(self._disabled_paste_message)
            return 'break'
        from traodoi_clipboard import ClipboardError, clipboard_payload
        try:
            payload = clipboard_payload(owner_hwnd=self.text_widget.winfo_id())
            if payload is None:
                return None
            kind, data = payload
            if kind == 'files':
                self.add_files(data)
            elif kind == 'image':
                record = import_bytes(self.home, f'anh-dan-{uuid.uuid4().hex}.png', data)
                merged = validate_attachments(self.home, self.records() + [record])
                self._records = merged
                self._render(len(merged) - 1)
        except (ClipboardError, AttachmentError, OSError) as exc:
            self.on_error(str(exc))
        # Image/files content (including a refused batch) must not also land
        # in the text widget through Tk's class paste handler.
        return 'break'
