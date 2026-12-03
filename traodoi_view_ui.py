"""Reading helpers for the project window: message blocks, folding, headers,
font sizes, palettes and their saved preferences (GĐ2)."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

from traodoi_agents import ALL_REPORT_KINDS, DECISION_KINDS

READ_DEFAULT, COMPOSE_DEFAULT = 14, 13
SIZE_MIN, SIZE_MAX = 10, 28
FOLD_OVER, FOLD_KEEP = 30, 12
THEMES = ('system', 'light', 'dark')
ROLE_LABELS = {'claude': 'CLAUDE', 'codex': 'CODEX', 'antigravity': 'ANTIGRAVITY', 'user': 'BẠN'}

_PALETTES = {
    'light': {
        'bg': '#ffffff', 'fg': '#1f2328', 'panel': '#f3f5f7', 'muted': '#59636e',
        'border': '#c9d1d9', 'focus': '#1a6fb5', 'select': '#cce5ff',
        'claude': '#1a5fa8', 'codex': '#a8540f', 'antigravity': '#7b3fe4', 'user': '#157a3a', 'other': '#59636e',
        'warn': '#b00020', 'code_bg': '#f2f4f7', 'code_fg': '#1f2328', 'link': '#0b62c4',
        'badge_fg': '#ffffff', 'new_bg': '#1a6fb5',
    },
    'dark': {
        'bg': '#16181d', 'fg': '#e6e8eb', 'panel': '#1f2329', 'muted': '#9aa4af',
        'border': '#3a414b', 'focus': '#5aa2f0', 'select': '#26476b',
        'claude': '#6cb0ff', 'codex': '#f0a35e', 'antigravity': '#b589ff', 'user': '#5fd08a', 'other': '#9aa4af',
        'warn': '#ff6b7f', 'code_bg': '#22262d', 'code_fg': '#e6e8eb', 'link': '#7fb8ff',
        'badge_fg': '#0d0f12', 'new_bg': '#3d8be0',
    },
}


def split_message_blocks(text):
    """Split ``` fenced code from prose. Code keeps its exact lines (no fences);
    whitespace-only prose between blocks is dropped; an unclosed fence runs to the end."""
    blocks, buffer, in_code = [], [], False
    for line in str(text).split('\n'):
        if line.lstrip().startswith('```'):
            if in_code:
                blocks.append(('code', '\n'.join(buffer)))
            elif '\n'.join(buffer).strip():
                blocks.append(('text', '\n'.join(buffer).strip('\n')))
            buffer, in_code = [], not in_code
            continue
        buffer.append(line)
    if in_code:
        blocks.append(('code', '\n'.join(buffer)))
    elif '\n'.join(buffer).strip():
        blocks.append(('text', '\n'.join(buffer).strip('\n')))
    return blocks


def fold_point(text):
    """(lines kept visible, total lines) for a long message, else None."""
    total = str(text).count('\n') + 1
    return (FOLD_KEEP, total) if total > FOLD_OVER else None


def _time_label(value, now=None):
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    now = now or datetime.now(moment.tzinfo)
    if moment.tzinfo and now.tzinfo:
        moment = moment.astimezone(now.tzinfo)
    if moment.date() == now.date():
        return moment.strftime('%H:%M:%S')
    return moment.strftime('%d/%m %H:%M')


def header_parts(event, *, now=None, report_label=None):
    """(role key, role label, time label, message type) for one timeline event."""
    sender = str(event.get('from') or '?')
    role = sender if sender in ROLE_LABELS else 'other'
    label = ROLE_LABELS.get(sender, sender.upper())
    if event.get('kind') == 'blind_commit_v1':
        return role, label, _time_label(event.get('at'), now), '🔒 NỘP KÍN (RÀ MÙ)'
    if event.get('kind') == 'blind_reveal_v1':
        return 'other', 'RÀ MÙ', _time_label(event.get('at'), now), '🔓 MỞ NIÊM PHONG ĐỒNG LOẠT'
    if event.get('kind') in ALL_REPORT_KINDS:
        result = report_label(event) if report_label else ''
        kind = 'REVIEW' if event.get('report_type') == 'review' else 'BÁO CÁO'
        kind = f"{kind} {result}".strip() + f" · CHỐT #{event.get('decision_index')}"
        if 'cycle' in event:
            kind += f" · VÒNG {event['cycle']}"
    elif event.get('kind') in DECISION_KINDS:
        kind = 'CHỐT'
    elif event.get('agree'):
        kind = 'ĐỒNG Ý'
    else:
        kind = f"lượt {event.get('round')}"
    return role, label, _time_label(event.get('at'), now), kind


def _clamp(value, default):
    try:
        return max(SIZE_MIN, min(SIZE_MAX, int(value)))
    except (TypeError, ValueError):
        return default


def _prefs_path(home):
    return Path(home) / 'preferences' / 'view.json'


def _normalized(prefs):
    prefs = prefs if isinstance(prefs, dict) else {}
    theme = prefs.get('theme')
    return {'read': _clamp(prefs.get('read'), READ_DEFAULT),
            'compose': _clamp(prefs.get('compose'), COMPOSE_DEFAULT),
            'theme': theme if theme in THEMES else 'system'}


def load_view_prefs(home):
    try:
        return _normalized(json.loads(_prefs_path(home).read_text(encoding='utf-8')))
    except (OSError, ValueError):
        return _normalized({})


def save_view_prefs(home, prefs):
    from traodoi_bridge import write_mapping_atomic
    path = _prefs_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    value = _normalized(prefs)
    write_mapping_atomic(path, value)
    return value


def zoomed(prefs, delta):
    """One zoom step (+1/-1) for both reading and composing; 0 restores defaults."""
    prefs = _normalized(prefs)
    if delta == 0:
        return {**prefs, 'read': READ_DEFAULT, 'compose': COMPOSE_DEFAULT}
    step = 1 if delta > 0 else -1
    if not SIZE_MIN <= prefs['read'] + step <= SIZE_MAX:
        return prefs  # At a bound the step does nothing, keeping the read/compose gap.
    return {**prefs, 'read': prefs['read'] + step,
            'compose': _clamp(prefs['compose'] + step, COMPOSE_DEFAULT)}


def _font_families(tkfont):
    if os.name == 'nt':
        return 'Segoe UI', 'Consolas'
    ui = tkfont.nametofont('TkDefaultFont').actual('family')
    mono = 'Menlo' if sys.platform == 'darwin' else tkfont.nametofont('TkFixedFont').actual('family')
    return ui, mono


def _font_specs(prefs):
    read, compose = prefs['read'], prefs['compose']
    return {
        'read': ('TraoDoiRead', dict(size=read)),
        'read_bold': ('TraoDoiReadBold', dict(size=read, weight='bold')),
        'head': ('TraoDoiHead', dict(size=read + 2, weight='bold')),
        'meta': ('TraoDoiMeta', dict(size=max(SIZE_MIN - 1, read - 3))),
        'mono': ('TraoDoiMono', dict(size=max(SIZE_MIN - 1, read - 1))),
        'compose': ('TraoDoiCompose', dict(size=compose)),
    }


def make_fonts(root, prefs):
    """Named fonts for reading/composing; later size changes reflow every user."""
    import tkinter
    from tkinter import font as tkfont
    prefs = _normalized(prefs)
    ui, mono = _font_families(tkfont)
    fonts = {}
    for key, (name, options) in _font_specs(prefs).items():
        family = mono if key == 'mono' else ui
        try:
            fonts[key] = tkfont.Font(root=root, name=name, exists=True)
            fonts[key].configure(family=family, **options)
        except tkinter.TclError:
            fonts[key] = tkfont.Font(root=root, name=name, family=family, **options)
    return fonts


def apply_font_sizes(fonts, prefs):
    for key, (_name, options) in _font_specs(_normalized(prefs)).items():
        fonts[key].configure(size=options['size'])


def bind_zoom(root, widgets, callback):
    """Ctrl(+Command on Mac) + wheel / = / - / 0 call callback(+1 / -1 / 0).

    Wheel bindings sit on the given widgets too and return 'break', so zooming
    over the reading pane does not also scroll it.
    """
    modifiers = ['Control'] + (['Command'] if sys.platform == 'darwin' else [])

    def wheel(event):
        callback(1 if event.delta > 0 else -1)
        return 'break'

    def step(delta):
        return lambda _event: (callback(delta), 'break')[1]

    for modifier in modifiers:
        for widget in widgets:
            widget.bind(f'<{modifier}-MouseWheel>', wheel)
        root.bind_all(f'<{modifier}-MouseWheel>', wheel)
        for key in ('plus', 'equal', 'KP_Add'):
            root.bind_all(f'<{modifier}-{key}>', step(1))
        for key in ('minus', 'KP_Subtract'):
            root.bind_all(f'<{modifier}-{key}>', step(-1))
        for key in ('Key-0', 'KP_0'):
            root.bind_all(f'<{modifier}-{key}>', step(0))


def apply_theme(root, colors, *, ttk_base, dark):
    """Recolour classic Tk widgets under root; ttk uses clam for dark, the OS theme for light."""
    import tkinter
    from tkinter import ttk
    style = ttk.Style(root)
    try:
        style.theme_use('clam' if dark else ttk_base)
    except tkinter.TclError:
        pass
    if dark:
        style.configure('.', background=colors['panel'], foreground=colors['fg'],
                        fieldbackground=colors['bg'], bordercolor=colors['border'])
        style.map('TCombobox', fieldbackground=[('readonly', colors['bg'])],
                  foreground=[('readonly', colors['fg'])])
    groups = {
        ('Frame', 'Panedwindow', 'Tk', 'Toplevel'): dict(background=colors['panel']),
        ('Labelframe',): dict(background=colors['panel'], foreground=colors['fg']),
        ('Label',): dict(background=colors['panel'], foreground=colors['fg']),
        ('Button',): dict(background=colors['panel'], foreground=colors['fg'],
                          activebackground=colors['select'], activeforeground=colors['fg'],
                          highlightbackground=colors['panel']),
        ('Radiobutton', 'Checkbutton'): dict(background=colors['panel'], foreground=colors['fg'],
                                             activebackground=colors['select'],
                                             activeforeground=colors['fg'],
                                             selectcolor=colors['select']),
        ('Text',): dict(background=colors['bg'], foreground=colors['fg'],
                        insertbackground=colors['fg']),
        ('Listbox',): dict(background=colors['bg'], foreground=colors['fg'],
                           selectbackground=colors['select'], selectforeground=colors['fg']),
    }

    def walk(widget):
        cls = widget.winfo_class()
        for classes, options in groups.items():
            if cls in classes:
                for name, value in options.items():
                    try:
                        widget.configure(**{name: value})
                    except tkinter.TclError:
                        pass
        for child in widget.winfo_children():
            walk(child)

    walk(root)


def initial_geometry(screen_w, screen_h, *, work_area=None, frame_h=0):
    """Window size, position and minimum that fit the usable desktop.

    work_area is (left, top, right, bottom) in Tk's (logical) units, without the
    taskbar; frame_h is the title bar plus borders the window manager adds
    outside the Tk client height. Without a work area the earlier formula is kept.
    Returns (win_w, win_h, x, y, min_w, min_h).
    """
    if not work_area:
        min_w, min_h = min(900, screen_w - 20), min(600, screen_h - 60)
        win_w = min(1280, max(min_w, screen_w - 80))
        win_h = min(900, max(min_h, screen_h - 120))
        return win_w, win_h, max(0, (screen_w - win_w) // 2), 0 if screen_h < 700 else 20, min_w, min_h
    left, top, right, bottom = work_area
    avail_w, avail_h = right - left, bottom - top - frame_h
    min_w, min_h = min(900, avail_w - 20), min(600, avail_h)
    win_w = min(1280, max(min_w, avail_w - 80))
    win_h = min(900, max(min_h, avail_h - 40))
    return (win_w, win_h, left + max(0, (avail_w - win_w) // 2),
            top + max(0, min(20, avail_h - win_h)), min_w, min_h)


def desktop_work_area():
    """((left, top, right, bottom), frame_h) of the Windows work area, else None.

    The GUI process is DPI-unaware, so Windows reports these in the same
    logical units as Tk.
    """
    if os.name != 'nt':
        return None
    try:
        import ctypes
        from ctypes import wintypes
        rect = wintypes.RECT()
        user32 = ctypes.windll.user32
        if not user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return None
        metric = user32.GetSystemMetrics
        frame_h = metric(4) + 2 * (metric(33) + metric(92))  # caption + 2 x (sizing frame + padding)
        if rect.right - rect.left <= 0 or rect.bottom - rect.top <= frame_h:
            return None
        return (rect.left, rect.top, rect.right, rect.bottom), frame_h
    except (AttributeError, OSError, ValueError):
        return None


def system_prefers_dark():
    """Best effort OS appearance; any failure means light."""
    try:
        if os.name == 'nt':
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
                return winreg.QueryValueEx(key, 'AppsUseLightTheme')[0] == 0
        if sys.platform == 'darwin':
            result = subprocess.run(['/usr/bin/defaults', 'read', '-g', 'AppleInterfaceStyle'],
                                    capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL)
            return result.stdout.strip().lower() == 'dark'
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return False


def resolve_theme(theme, *, system_dark):
    if theme in ('light', 'dark'):
        return theme
    return 'dark' if system_dark else 'light'


def palette(name):
    return dict(_PALETTES['dark' if name == 'dark' else 'light'])
