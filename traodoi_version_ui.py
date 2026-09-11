"""Small version header and support-information dialog, independent of chat state."""
from traodoi_version import VERSION, release_info, support_text


def copy_support_info(window, text):
    window.clipboard_clear()
    window.clipboard_append(text)


def show_version_info(root):
    import tkinter as tk
    from tkinter import ttk

    dialog = tk.Toplevel(root)
    dialog.title("Thông tin phiên bản TraoDoi")
    dialog.transient(root)
    dialog.geometry("650x410")
    dialog.minsize(480, 330)
    tk.Label(dialog, text=f"TraoDoi v{VERSION}", font=("Segoe UI", 22, "bold"),
             fg="#0b5cab", anchor="w").pack(fill="x", padx=16, pady=(12, 6))
    controls = ttk.Frame(dialog)
    controls.pack(side="bottom", fill="x", padx=16, pady=12)
    body = support_text(release_info())
    text = tk.Text(dialog, wrap="word", font=("Segoe UI", 11), height=10,
                   borderwidth=0, padx=4, pady=4)
    text.pack(fill="both", expand=True, padx=12)
    text.insert("1.0", body)
    text.configure(state="disabled")
    status = tk.StringVar()

    def copy():
        copy_support_info(dialog, body)
        status.set("Đã sao chép")

    ttk.Button(controls, text="Sao chép thông tin hỗ trợ", command=copy).pack(side="left")
    ttk.Label(controls, textvariable=status).pack(side="left", padx=10)
    ttk.Button(controls, text="Đóng", command=dialog.destroy).pack(side="right")
    return dialog


def add_version_header(root):
    import tkinter as tk
    from tkinter import ttk

    header = ttk.Frame(root, padding=(8, 4))
    header.pack(fill="x")
    ttk.Label(header, text="TraoDoi", font=("Segoe UI", 20, "bold")).pack(side="left")
    tk.Label(header, text=f"v{VERSION}", font=("Segoe UI", 22, "bold"),
             fg="#0b5cab").pack(side="left", padx=(12, 0))
    ttk.Button(header, text="Thông tin phiên bản", command=lambda: show_version_info(root)).pack(side="right")
    return header
