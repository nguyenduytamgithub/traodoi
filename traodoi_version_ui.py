"""Small version header and support-information dialog, independent of chat state."""
from traodoi_version import DISPLAY_VERSION, release_info, support_text
from traodoi_brand import (DISPLAY_NAME, PUBLISHER_LINE, COPYRIGHT, PURPOSE,
                          CONTACT_LABEL, CONTACT_URL)


def copy_support_info(window, text):
    window.clipboard_clear()
    window.clipboard_append(text)


def show_version_info(root):
    import tkinter as tk
    from tkinter import ttk

    dialog = tk.Toplevel(root)
    dialog.title("Giới thiệu — " + DISPLAY_NAME)
    dialog.transient(root)
    dialog.geometry("760x550")
    dialog.minsize(520, 430)
    dialog.bind('<Escape>', lambda event: dialog.destroy())
    heading = tk.Label(dialog, text=f"{DISPLAY_NAME}\n{DISPLAY_VERSION}",
                       font=("Segoe UI", 20, "bold"), fg="#0b5cab",
                       anchor="w", justify="left", wraplength=700)
    heading.pack(fill="x", padx=16, pady=(12, 6))
    heading.bind('<Configure>', lambda event: heading.configure(wraplength=max(200, event.width)))
    controls = ttk.Frame(dialog)
    controls.pack(side="bottom", fill="x", padx=16, pady=12)
    body = (f'{PURPOSE}\n{PUBLISHER_LINE}\n{COPYRIGHT}\n{CONTACT_LABEL}\n\n'
            + support_text(release_info())
            + '\n\nThông tin thư viện: THIRD-PARTY-NOTICES.txt trong thư mục ứng dụng.')
    text = tk.Text(dialog, wrap="word", font=("Segoe UI", 11), height=10,
                   borderwidth=0, padx=4, pady=4)
    text.pack(fill="both", expand=True, padx=12)
    text.insert("1.0", body)
    text.configure(state="disabled")
    status = tk.StringVar()

    def copy():
        try:
            copy_support_info(dialog, body)
            status.set("Đã sao chép")
        except tk.TclError:
            status.set("Không sao chép được; hãy chọn nội dung trong ô thông tin.")

    def contact():
        import webbrowser
        try:
            opened = webbrowser.open(CONTACT_URL)
        except Exception:
            opened = False
        status.set('' if opened else 'Không mở được trình duyệt. Liên hệ ' + CONTACT_LABEL)

    ttk.Button(controls, text="Sao chép thông tin hỗ trợ", command=copy).pack(side="left")
    ttk.Button(controls, text="Đóng", command=dialog.destroy).pack(side="right")
    ttk.Button(controls, text=CONTACT_LABEL, command=contact).pack(side='left', padx=8)
    ttk.Label(dialog, textvariable=status, wraplength=480).pack(side='bottom', fill='x', padx=16)
    return dialog


def show_help(root):
    import tkinter as tk
    from tkinter import ttk
    from tkinter.scrolledtext import ScrolledText
    from traodoi_help import HELP_TEXT

    dialog = tk.Toplevel(root)
    dialog.title('Hướng dẫn — ' + DISPLAY_NAME)
    dialog.transient(root)
    dialog.geometry('800x620')
    dialog.minsize(480, 360)
    dialog.bind('<Escape>', lambda event: dialog.destroy())
    ttk.Button(dialog, text='Đóng', command=dialog.destroy).pack(side='bottom', anchor='e', padx=12, pady=10)
    text = ScrolledText(dialog, wrap='word', font=('Segoe UI', 11), padx=10, pady=8)
    text.pack(fill='both', expand=True, padx=12, pady=(12, 0))
    text.insert('1.0', HELP_TEXT)
    text.configure(state='disabled')
    return dialog


def trial_banner_text(status):
    """Format a snapshot without doing I/O or granting a trial."""
    if status.mode == 'unavailable':
        return (DISPLAY_VERSION + ' · Không đọc hoặc lưu được thời gian dùng thử.', '#b00020')
    if status.mode == 'expired':
        return DISPLAY_VERSION + ' · Đã hết thời gian dùng thử', '#b00020'
    if status.mode == 'not_started':
        return DISPLAY_VERSION + ' · 48 giờ dùng thử khi mở dự án', '#157a3a'
    remaining = max(0, status.remaining_ms or 0)
    if remaining < 60000:
        duration = 'dưới 1 phút'
    else:
        minutes = (remaining + 59999) // 60000
        duration = f'{minutes // 60} giờ {minutes % 60} phút'
    color = '#8a5a00' if remaining < 7200000 else '#157a3a'
    return f'{DISPLAY_VERSION} · Còn {duration} dùng thử', color


def trial_support_text(status):
    def minutes(value):
        return 'không xác định' if value is None else str(value // 60000)
    return '\n'.join((
        DISPLAY_NAME, DISPLAY_VERSION,
        'Mã build: ' + str(release_info().get('build_id', 'không xác định')),
        'Đợt: ' + status.edition, 'Trạng thái: ' + status.mode,
        'Phút đã dùng: ' + minutes(status.used_ms),
        'Phút còn lại: ' + minutes(status.remaining_ms),
        'Mã hỗ trợ máy: ' + (status.device_code or 'không xác định'),
        'Mã lỗi: ' + (status.error_code or 'không'),
    ))


def show_trial_expired(root, status):
    """Nonmodal information only: history remains in the existing root."""
    import tkinter as tk
    from tkinter import ttk

    dialog = tk.Toplevel(root)
    dialog.title('Dùng thử — ' + DISPLAY_NAME)
    dialog.transient(root)
    dialog.geometry('680x330')
    dialog.minsize(540, 300)
    dialog.bind('<Escape>', lambda event: dialog.destroy())
    if status.mode == 'expired':
        body = (f'Bạn đã dùng hết 48 giờ trải nghiệm {DISPLAY_VERSION}.\n\n'
                f'Cảm ơn bạn đã trải nghiệm {DISPLAY_NAME}.\n'
                'Vui lòng liên hệ NDT để nhận bản chính thức 1.x và tiếp tục sử dụng.\n\n'
                'Lịch sử công việc của bạn vẫn được giữ nguyên.')
    elif status.mode == 'unavailable':
        body = ('Không đọc hoặc lưu được thời gian dùng thử.\n\n'
                'Lịch sử vẫn được giữ. Vui lòng liên hệ NDT.\n\n'
                'Mã lỗi: ' + (status.error_code or 'không xác định'))
    else:
        body = trial_banner_text(status)[0] + '\n\nChỉ tính khi ứng dụng mở và máy đang thức.'
    label = ttk.Label(dialog, text=body, font=('Segoe UI', 12), wraplength=620,
                      justify='left', anchor='w')
    label.pack(fill='both', expand=True, padx=18, pady=14)
    label.bind('<Configure>', lambda event: label.configure(wraplength=max(200, event.width)))
    feedback = tk.StringVar()
    ttk.Label(dialog, textvariable=feedback, wraplength=600).pack(fill='x', padx=18)
    controls = ttk.Frame(dialog)
    controls.pack(fill='x', padx=18, pady=14)

    def contact():
        import webbrowser
        try:
            opened = webbrowser.open(CONTACT_URL)
        except Exception:
            opened = False
        feedback.set('' if opened else 'Không mở được trình duyệt. Liên hệ ' + CONTACT_LABEL)

    def copy():
        try:
            copy_support_info(dialog, trial_support_text(status))
            feedback.set('Đã sao chép mã hỗ trợ')
        except tk.TclError:
            feedback.set('Không sao chép được; vui lòng liên hệ ' + CONTACT_LABEL)

    ttk.Button(controls, text='Liên hệ NDT', command=contact).pack(side='left')
    ttk.Button(controls, text='Sao chép mã hỗ trợ', command=copy).pack(side='left', padx=8)
    ttk.Button(controls, text='Xem lịch sử', command=dialog.destroy).pack(side='right')
    return dialog


def add_version_header(root, *, trial_status_provider=None):
    import tkinter as tk
    from tkinter import ttk

    header = ttk.Frame(root, padding=(8, 4))
    header.pack(fill="x")
    title_row = ttk.Frame(header)
    title_row.pack(fill='x')
    version = tk.Label(title_row, text=DISPLAY_VERSION, font=("Segoe UI", 22, "bold"), fg="#0b5cab")
    version.pack(side='right', padx=(12, 0))
    name = ttk.Label(title_row, text=DISPLAY_NAME, font=("Segoe UI", 18, "bold"),
                     anchor='w', justify='left', wraplength=650)
    name.pack(side='left', fill='x', expand=True)
    title_row.bind('<Configure>', lambda event: name.configure(
        wraplength=max(200, event.width-version.winfo_reqwidth()-20)))
    if trial_status_provider is not None:
        trial_label = tk.Label(header, anchor='w', justify='left', wraplength=850,
                              font=('Segoe UI', 10, 'bold'), cursor='hand2')
        trial_label.pack(fill='x', pady=(2, 0))
        trial_label.bind('<Configure>', lambda event: trial_label.configure(
            wraplength=max(200, event.width)))
        ttk.Label(header, text='Chỉ tính khi ứng dụng mở và máy đang thức.').pack(fill='x')
        current_status = [trial_status_provider()]

        def update_trial_banner(status):
            current_status[0] = status
            text, color = trial_banner_text(status)
            if str(trial_label.cget('text')) != text or trial_label.cget('fg') != color:
                trial_label.configure(text=text, fg=color)

        trial_label.bind('<Button-1>', lambda event: show_trial_expired(root, current_status[0]))
        update_trial_banner(current_status[0])
    else:
        def update_trial_banner(status):
            pass
    actions = ttk.Frame(header)
    actions.pack(fill='x', pady=(4, 0))
    ttk.Button(actions, text='GIỚI THIỆU', command=lambda: show_version_info(root)).pack(side='left')
    ttk.Button(actions, text='HƯỚNG DẪN', command=lambda: show_help(root)).pack(side='left', padx=8)
    actions.update_trial_banner = update_trial_banner
    return actions
