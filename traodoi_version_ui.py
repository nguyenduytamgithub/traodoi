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


def add_version_header(root):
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
    actions = ttk.Frame(header)
    actions.pack(fill='x', pady=(4, 0))
    ttk.Button(actions, text='GIỚI THIỆU', command=lambda: show_version_info(root)).pack(side='left')
    ttk.Button(actions, text='HƯỚNG DẪN', command=lambda: show_help(root)).pack(side='left', padx=8)
    return actions
