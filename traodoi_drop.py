"""Native file drop for the project window through the vendored tkdnd 2.10.3 (GĐ2).

Only two pinned builds ship: Windows x64 for Tk 8.6 (the Windows EXE) and macOS
arm64 for Tk 9 (the Mac source install). A drop only adds files to the current
draft through the caller's handler; it never sends anything.
"""
from __future__ import annotations

import hashlib
import platform
import sys
from pathlib import Path

VENDOR = Path(__file__).resolve().parent / 'vendor' / 'tkdnd'
TKDND_VERSION = '2.10.3'
# Bytes taken from tkinterdnd2 0.7.0 (PyPI wheel sha256 f93d4f5a…a717), unchanged.
PINNED_SHA256 = {
    'osx-arm64-tcl9/libtcl9tkdnd2.10.3.dylib': '6629cce146235817a19b0bfb2ecad8b12d307f56576d39b7b1f5b753073e20a9',
    'osx-arm64-tcl9/pkgIndex.tcl': '878e0450094e5c9ae10f30adea1719f891b9cd7410299d9b3cfb87b1a60ed9b7',
    'osx-arm64-tcl9/tkdnd.tcl': 'd47acfd2e2d5426c40e8f5c11646c49a7ecdadc92c73f9c3f47eb0ea6fbba4b7',
    'osx-arm64-tcl9/tkdnd_compat.tcl': '58b0aebd287df1d2cfe16231847b786ac9a3a2d18fff2a8a37955510221d10f5',
    'osx-arm64-tcl9/tkdnd_generic.tcl': '100d8b4199809f387b06cad1736f82536238c74ddbf7c6a87abbc1aa62cbbdf5',
    'osx-arm64-tcl9/tkdnd_macosx.tcl': '8df2832dd834cd5347f42ef62a9fd8c14b6b473e2a9f8007db6c31a606ca4ab9',
    'osx-arm64-tcl9/tkdnd_unix.tcl': 'a314a90863eef53db04203eaf637dff9324f0178d63c680b5bff7c4467a125f9',
    'osx-arm64-tcl9/tkdnd_utils.tcl': 'fff7b046dfa50992dd3151c74291558c13a675efcaa758ce53d4d4a6ebebbb43',
    'osx-arm64-tcl9/tkdnd_windows.tcl': '991f878a7a45c83cb5403ad82a768211b12640bf2b8b0cbceb8385b293d10809',
    'win-x64/libtkdnd2.10.3.dll': 'd04d033efb45cf683b04ebe23b383bf2ea743891e2a6474a957b41da9b496f30',
    'win-x64/pkgIndex.tcl': '74937780012f60c3aea8830f318a05e9bb0a116bff1b0040ca2c772a958659f7',
    'win-x64/tkdnd.tcl': '0d857154d6a11a0a94a6ea7c480172fe81a3d6538acb821260fdc38f48b8ba44',
    'win-x64/tkdnd_compat.tcl': '87ce43002f60fb7c22c8ca6c17ed13151d21e48175048254c448ac774937b580',
    'win-x64/tkdnd_generic.tcl': '78a606df6864e72f1ff19aacbcee2c2559983f1a2aacad5cf21cce51ba7ec5db',
    'win-x64/tkdnd_macosx.tcl': 'a102102f7fc23f8c401efad0c2877f1654b74365d11c3512721a79119b1071c2',
    'win-x64/tkdnd_unix.tcl': 'cb30c5e4db20b2fc57e33b1fb02902ccde8136a28ed16017f7ff66ab7ad76f3f',
    'win-x64/tkdnd_utils.tcl': '5269a7682f3a9c4a78410844d614277b21e63ac69cd30d18d666ddc7191c74c7',
    'win-x64/tkdnd_windows.tcl': '5774188ca4b626a8ba243e860b04b198c12bbb61efa1896bfcf4eddc07399fe4',
}


def platform_dir(sys_platform, machine, tk_major):
    """Pinned tkdnd build for this interpreter, or None when none fits."""
    if sys_platform == 'win32' and str(machine).upper() in ('AMD64', 'X86_64') and tk_major == 8:
        return 'win-x64'
    if sys_platform == 'darwin' and str(machine).lower() == 'arm64' and tk_major == 9:
        return 'osx-arm64-tcl9'
    return None


def verify_vendor(root=VENDOR, names=None):
    """Names whose bytes are missing or differ from the pinned hashes."""
    bad = []
    for name, expected in PINNED_SHA256.items():
        if names is not None and name.split('/', 1)[0] not in names:
            continue
        path = Path(root) / name
        try:
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                bad.append(name)
        except OSError:
            bad.append(name)
    return bad


def parse_drop_paths(tk, data):
    """Paths from a tkdnd DND_Files payload (a Tcl list; names may hold spaces)."""
    return [str(item) for item in tk.splitlist(data) if str(item)]


def enable_file_drop(root, widgets, on_paths):
    """Register widgets as file drop targets. Returns (ok, detail); never raises.

    on_paths receives the dropped paths. The Tcl handler answers 'copy' so the
    source keeps its files.
    """
    import tkinter
    try:
        tk_major = int(str(root.tk.call('info', 'patchlevel')).split('.')[0])
        folder = platform_dir(sys.platform, platform.machine(), tk_major)
        if folder is None:
            return False, (f'Kéo thả tệp chưa hỗ trợ trên {sys.platform}/{platform.machine()} '
                           f'Tk {tk_major}; vẫn dùng nút Thêm tệp…')
        bad = verify_vendor(names={folder})
        if bad:
            return False, 'Thiếu hoặc sai tệp kéo thả đóng gói: ' + ', '.join(bad)
        root.tk.call('lappend', 'auto_path', (VENDOR / folder).as_posix())
        version = str(root.tk.eval('package require tkdnd'))

        def handle(data):
            try:
                on_paths(parse_drop_paths(root.tk, data))
            except Exception:  # A drop must never break the window.
                import traceback
                traceback.print_exc()
            return 'copy'

        command = root.register(handle)
        for widget in widgets:
            root.tk.call('tkdnd::drop_target', 'register', widget._w, 'DND_Files')
            root.tk.call('bind', widget._w, '<<Drop:DND_Files>>', command + ' %D')
        return True, f'tkdnd {version}'
    except Exception as exc:  # Any Tk/loader failure only disables drop, visibly.
        return False, f'Không nạp được kéo thả tệp: {exc}'
