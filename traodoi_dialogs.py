"""Offline Tk dialogs with injected display/activation callbacks only.

show_about's status_provider returns device_id (str|None), used_ms (int|None),
trial_expired (bool), activation_expires (display str|None),
activation_active (bool|None), error (str|None). Only activation_active=True
means the caller verified the signature, device and current validity interval.
Unknown values remain unknown. activate_key(bytes) returns normally on success
or raises on rejection; its return value is unused. It alone owns verification
and persistence. Both entry points return a Toplevel without another event loop.
"""
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText
import webbrowser

from traodoi_brand import (CONTACT_LABEL, CONTACT_URL, COPYRIGHT, DISPLAY_NAME,
                           EXPIRED_MESSAGE, PUBLISHER_LINE, STATE_UNAVAILABLE_MESSAGE)
from traodoi_help import HELP_TEXT


_FONT = ('Segoe UI', 10)
_MAX_KEY_BYTES = 16 * 1024
_TRIAL_MS = 48 * 60 * 60 * 1000
_DEVICE = re.compile(r'[0-9a-f]{64}\Z')


def _window(parent, title, geometry, minimum):
    window = tk.Toplevel(parent)
    window.title(title)
    window.geometry(geometry)
    window.minsize(*minimum)
    window.resizable(True, True)
    window.transient(parent)
    window.protocol('WM_DELETE_WINDOW', window.destroy)
    window.bind('<Escape>', lambda event: window.destroy())
    return window


def _readonly_text(parent, name, text, **options):
    body = ScrolledText(parent, name=name, wrap='word', font=_FONT,
                        padx=10, pady=8, **options)
    body.insert('1.0', text)
    body.configure(state='disabled')
    return body


def show_help(parent):
    """Open local help without acquiring a modal grab or touching app lifetime."""
    window = _window(parent, 'Hướng dẫn — ' + DISPLAY_NAME, '800x620', (480, 360))
    frame = ttk.Frame(window, padding=12)
    frame.pack(fill='both', expand=True)
    body = _readonly_text(frame, 'help_text', HELP_TEXT)
    body.pack(fill='both', expand=True)
    ttk.Button(frame, name='close', text='Đóng', command=window.destroy).pack(anchor='e', pady=(10, 0))
    return window


def _duration(milliseconds):
    seconds = milliseconds // 1000
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}'


def show_about(parent, *, version, status_provider, activate_key):
    """Show publisher and license details; import only on an explicit button click."""
    window = _window(parent, 'Giới thiệu / Kích hoạt', '720x740', (520, 660))
    frame = ttk.Frame(window, padding=14)
    frame.pack(fill='both', expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(1, weight=1)
    frame.rowconfigure(7, weight=1)
    heading = ttk.Label(frame, name='heading', text=DISPLAY_NAME,
                        font=('Segoe UI', 15, 'bold'), wraplength=650)
    heading.grid(sticky='ew')
    about = _readonly_text(frame, 'about_text',
        f'{PUBLISHER_LINE}\nPhiên bản: {version}\n{COPYRIGHT}\n'
        'Các thư viện đi kèm giữ giấy phép riêng. Xem THIRD-PARTY-NOTICES trong bộ cài.',
        height=4)
    about.grid(row=1, sticky='nsew', pady=(8, 10))
    usage = ttk.Label(frame, name='usage', font=_FONT, justify='left')
    usage.grid(row=2, sticky='ew')
    license_status = ttk.Label(frame, name='license_status', font=_FONT, justify='left')
    license_status.grid(row=3, sticky='ew', pady=(6, 8))
    device_frame = ttk.Frame(frame)
    device_frame.grid(row=4, sticky='ew')
    device_frame.columnconfigure(1, weight=1)
    ttk.Label(device_frame, text='Mã máy:', font=_FONT).grid(row=0, column=0, padx=(0, 8))
    device_value = tk.StringVar(window)
    ttk.Entry(device_frame, name='device_id', textvariable=device_value,
              state='readonly', font=_FONT).grid(row=0, column=1, sticky='ew')
    feedback = ttk.Label(frame, name='feedback', font=_FONT, justify='left')
    current_device = None

    def refresh():
        nonlocal current_device
        try:
            status = status_provider()
        except Exception:
            # Display failure never changes licensing state or escapes a Tk callback.
            status = {}
        if type(status) is not dict:
            status = {}
        candidate = status.get('device_id')
        current_device = candidate if type(candidate) is str and _DEVICE.fullmatch(candidate) else None
        device_value.set(current_device or 'Chưa xác minh')
        copy_button.configure(state='normal' if current_device else 'disabled')
        used = status.get('used_ms')
        if type(used) is int and 0 <= used <= _TRIAL_MS:
            usage.configure(text=f'Đã dùng: {_duration(used)} / 48:00:00\n'
                                 f'Còn lại: {_duration(_TRIAL_MS - used)} (giờ:phút:giây)')
        else:
            usage.configure(text='Thời gian dùng thử: Chưa xác minh')
        expires = status.get('activation_expires')
        expiry_text = (f'Key đã nhập — ngày hết hạn: {expires}'
                       if type(expires) is str and 0 < len(expires) <= 160 else '')
        if (not status or status.get('error') is not None
                or type(status.get('trial_expired')) is not bool
                or type(status.get('activation_active')) is not bool):
            message = STATE_UNAVAILABLE_MESSAGE
        elif status['activation_active']:
            message = 'Đã kích hoạt.'
        elif status['trial_expired']:
            message = EXPIRED_MESSAGE
        else:
            message = 'Dùng thử cộng dồn khi ứng dụng mở và máy thức.'
        license_status.configure(text='\n'.join(part for part in (message, expiry_text) if part))

    def copy_device():
        if current_device is None:
            return
        try:
            window.clipboard_clear()
            window.clipboard_append(current_device)
        except tk.TclError:
            feedback.configure(text='Không sao chép được mã máy. Hãy chọn và sao chép mã trong ô trên.')
        else:
            feedback.configure(text='Đã sao chép mã máy.')

    copy_button = ttk.Button(device_frame, name='copy_device', text='Sao chép', command=copy_device)
    copy_button.grid(row=0, column=2, padx=(8, 0))
    controls = ttk.Frame(frame)
    controls.grid(row=5, sticky='ew', pady=(8, 10))
    ttk.Button(controls, name='refresh', text='Cập nhật trạng thái', command=refresh).pack(side='left')

    def contact():
        try:
            opened = webbrowser.open(CONTACT_URL)
        except Exception:
            opened = False
        if not opened:
            feedback.configure(text='Không mở được trình duyệt. Liên hệ ' + CONTACT_LABEL + '.')

    ttk.Button(controls, name='contact', text=CONTACT_LABEL, command=contact).pack(side='right')
    ttk.Label(frame, text='Dán key NDT cấp hoặc chọn file, rồi bấm Kích hoạt.',
              font=_FONT).grid(row=6, sticky='w')
    key_text = ScrolledText(frame, name='key_text', height=4, wrap='word', font=_FONT, undo=False)
    key_text.grid(row=7, sticky='nsew', pady=(6, 8))
    key_controls = ttk.Frame(frame)
    key_controls.grid(row=8, sticky='ew')

    def load_file():
        try:
            selected = filedialog.askopenfilename(parent=window, title='Chọn key NDT cấp',
                filetypes=(('Key JSON', '*.json'), ('Tất cả file', '*.*')))
            if not selected:
                return
            with Path(selected).open('rb') as stream:
                data = stream.read(_MAX_KEY_BYTES + 1)
            if not data or len(data) > _MAX_KEY_BYTES:
                raise ValueError('size')
            text = data.decode('utf-8')
            if not text.strip():
                raise ValueError('empty')
        except (OSError, UnicodeError, ValueError, tk.TclError):
            feedback.configure(text='Không đọc được key. Chọn file UTF-8 có nội dung, tối đa 16 KiB.')
            return
        key_text.delete('1.0', 'end')
        key_text.insert('1.0', text)
        feedback.configure(text='Đã nạp nội dung. Bấm Kích hoạt để xác minh và lưu key.')

    def activate():
        try:
            end = key_text.index('end-1c')  # Exclude Tk's compulsory trailing newline.
            if key_text.compare(end, '>', f'1.0 + {_MAX_KEY_BYTES} chars'):
                raise ValueError('size')
            text = key_text.get('1.0', end)
            data = text.encode('utf-8')
            if not text.strip() or len(data) > _MAX_KEY_BYTES:
                raise ValueError('size')
        except (UnicodeError, ValueError):
            feedback.configure(text='Key cần có nội dung UTF-8, tối đa 16 KiB.')
            return
        activate_button.configure(state='disabled')
        try:
            activate_key(data)
        except Exception:
            message = ('Không kích hoạt được key. Kiểm tra key đúng máy, còn hạn và quyền lưu; '
                       'liên hệ NDT nếu cần hỗ trợ.')
        else:
            message = 'Đã xác minh và lưu key. Trạng thái mới được hiển thị phía trên.'
        finally:
            activate_button.configure(state='normal')
        refresh()
        feedback.configure(text=message)

    ttk.Button(key_controls, name='load_file', text='Chọn file key…', command=load_file).pack(side='left')
    activate_button = ttk.Button(key_controls, name='activate', text='Kích hoạt', command=activate)
    activate_button.pack(side='right')
    feedback.grid(row=9, sticky='ew', pady=(10, 8))
    ttk.Button(frame, name='close', text='Đóng', command=window.destroy).grid(row=10, sticky='e')

    def wrap_labels(event):
        for label in (heading, usage, license_status, feedback):
            label.configure(wraplength=max(200, event.width - 28))

    frame.bind('<Configure>', wrap_labels)
    refresh()
    return window
