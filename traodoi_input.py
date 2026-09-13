"""Preserve Unicode input at the Windows Tk chat widget boundary."""
import os


def preserve_unicode_wm_char(widget):
    """Keep Latin-1 WM_CHAR values Unicode instead of decoding them as CP1258.

    Tk 8.6 treats standalone WM_CHAR values below 256 as legacy bytes, even
    for Unicode windows. UniKey can deliver these messages to the toplevel,
    which Tk then routes to the focused Text. Filter only when this composer
    has focus; all controls, larger Unicode values and other widgets pass on.
    """
    if os.name != 'nt':
        return False
    if getattr(widget, '_unicode_char_guard', None) is not None:
        return True
    import ctypes
    from ctypes import wintypes
    import tkinter as tk
    import weakref

    user32 = ctypes.WinDLL('user32', use_last_error=True)
    common = ctypes.WinDLL('comctl32', use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
        wintypes.LPARAM, ctypes.c_size_t, ctypes.c_size_t,
    )
    common.SetWindowSubclass.argtypes = [wintypes.HWND,callback_type,ctypes.c_size_t,ctypes.c_size_t]
    common.SetWindowSubclass.restype = wintypes.BOOL
    common.RemoveWindowSubclass.argtypes = [wintypes.HWND,callback_type,ctypes.c_size_t]
    common.RemoveWindowSubclass.restype = wintypes.BOOL
    common.DefSubclassProc.argtypes = [wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
    common.DefSubclassProc.restype = ctypes.c_ssize_t
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.IsWindowUnicode.argtypes = [wintypes.HWND]
    user32.IsWindowUnicode.restype = wintypes.BOOL

    top = widget.winfo_toplevel()
    top_id = top.winfo_id()
    handles = tuple(dict.fromkeys((widget.winfo_id(), top_id, user32.GetParent(top_id))))
    target = weakref.ref(widget)
    installed = []
    subclass_id = id(widget)

    @callback_type
    def receive(hwnd, message, wparam, lparam, unused_id, unused_data):
        if message == 0x102 and 0x80 <= wparam <= 0xff:  # WM_CHAR Latin-1
            current = target()
            try:
                if current is not None and current.focus_get() is current:
                    message = 0x109  # WM_UNICHAR: bypass Tk's legacy byte decoder
            except (tk.TclError, KeyError):
                pass
        return common.DefSubclassProc(hwnd,message,wparam,lparam)

    def detach(event=None):
        if event is not None and event.widget is not target():
            return
        for handle in installed:
            common.RemoveWindowSubclass(handle,receive,subclass_id)
        installed.clear()

    try:
        for handle in handles:
            if handle and user32.IsWindowUnicode(handle):
                if not common.SetWindowSubclass(handle,receive,subclass_id,0):
                    raise ctypes.WinError(ctypes.get_last_error())
                installed.append(handle)
        if not installed:
            return False
        # Windows does not own a Python reference to this callback.
        widget._unicode_char_guard = (receive, detach, common, user32)
        widget.bind('<Destroy>',detach,add='+')
    except Exception:
        detach()
        raise
    return True
