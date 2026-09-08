"""Tk-owned lifetime: one lease, a five-second checkpoint, and offline dialogs."""
from traodoi_brand import EXPIRED_MESSAGE, STATE_UNAVAILABLE_MESSAGE
from traodoi_license import TRIAL_MS


def _unknown():
    return dict(device_id=None, used_ms=None, trial_expired=False,
                activation_expires=None, activation_active=None,
                error=STATE_UNAVAILABLE_MESSAGE)


class GuiLicenseSession:
    def __init__(self, root, runtime_provider, on_change):
        self.root, self.provider, self.on_change = root, runtime_provider, on_change
        self.runtime = None
        self.opened = False
        self.closed = False
        self.timer = None
        self.state = _unknown()
        self.active = False
        self.message = STATE_UNAVAILABLE_MESSAGE
        root.bind('<Destroy>', self._destroyed, add='+')
        self._checkpoint()

    def refresh_status(self):
        if self.closed:
            return _unknown()
        try:
            if self.runtime is None:
                self.runtime = self.provider()
            if not self.opened:
                self.runtime.open()
                self.opened = True
            state = self.runtime.status()  # Settles the same ledger, once per tick.
        except Exception:
            state = _unknown()
        self.state = state if type(state) is dict else _unknown()
        used = self.state.get('used_ms')
        known = (self.state.get('error') is None
                 and type(self.state.get('trial_expired')) is bool
                 and type(self.state.get('activation_active')) is bool
                 and type(used) is int and 0 <= used <= TRIAL_MS)
        self.active = known and (not self.state['trial_expired']
                                 or self.state['activation_active'])
        if not known:
            self.message = STATE_UNAVAILABLE_MESSAGE
        elif self.state['activation_active']:
            self.message = 'Đã kích hoạt — xem ngày hết hạn trong Giới thiệu / Kích hoạt.'
        elif self.state['trial_expired']:
            self.message = EXPIRED_MESSAGE
        else:
            seconds = (TRIAL_MS - used) // 1000
            self.message = f'Dùng thử còn {seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}'
        try:
            self.on_change(self)
        except Exception:
            # History/widget refresh is observational. It cannot undo a saved
            # activation or stop the independent lifetime checkpoint schedule.
            pass
        return dict(self.state)

    def _checkpoint(self):
        self.timer = None
        if self.closed:
            return
        try:
            self.refresh_status()
        finally:
            if not self.closed:
                self.timer = self.root.after(5000, self._checkpoint)

    def activate_key(self, data):
        if self.closed:
            raise RuntimeError(STATE_UNAVAILABLE_MESSAGE)
        if self.runtime is None:
            self.runtime = self.provider()
        result = self.runtime.activate_key(data)
        self.refresh_status()
        return result

    def _destroyed(self, event):
        if event.widget is self.root:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed, self.active = True, False
        if self.timer is not None:
            try:
                self.root.after_cancel(self.timer)
            except Exception:
                pass
            self.timer = None
        if self.opened:
            self.opened = False
            try:
                self.runtime.close()
            except Exception:
                # Meter.close releases its lease in finally. Keep the last
                # durable checkpoint and let the history window close normally.
                pass


def attach_license_ui(root, top, runtime_provider, *, version, on_change=None):
    import tkinter as tk

    row = tk.Frame(root)
    row.pack(fill='x', padx=8, pady=(0, 5), after=top)
    label = tk.Label(row, name='license_status', anchor='w', justify='left',
                     font=('Segoe UI', 10))
    label.pack(side='left', fill='x', expand=True)
    row.bind('<Configure>', lambda event: label.configure(
        wraplength=max(200, event.width - 320)))

    def changed(session):
        label.configure(text=session.message, fg='#157a3a' if session.active else '#b00020')
        if on_change is not None:
            on_change(session)

    session = GuiLicenseSession(root, runtime_provider, changed)
    def about():
        from traodoi_dialogs import show_about
        return show_about(root, version=version, status_provider=session.refresh_status,
                          activate_key=session.activate_key)
    def help_window():
        from traodoi_dialogs import show_help
        return show_help(root)
    tk.Button(row, name='about', text='GIỚI THIỆU / KÍCH HOẠT',
              command=about).pack(side='right', padx=(6, 0))
    tk.Button(row, name='help', text='HƯỚNG DẪN', command=help_window).pack(side='right')
    return session
