"""Real Windows EXE join failures, isolated home only; no ACL or live binding changes."""
import argparse
from contextlib import redirect_stdout
import ctypes
from ctypes import wintypes
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile

import traodoi
import traodoi_bridge as bridge
from traodoi_exe import verify_runtime
from traodoi_version import VERSION


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, type=Path)
    parser.add_argument('--previous-exe', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    assert os.name == 'nt'
    current = verify_runtime(args.exe.parent)
    previous = verify_runtime(args.previous_exe.parent)
    assert current['version'] == VERSION
    assert previous['version'] == '2.0.2'
    args.output.mkdir(parents=True, exist_ok=False)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    runs = []
    old_bus = traodoi.BUS
    try:
        with tempfile.TemporaryDirectory(prefix='traodoi-join-exe-') as root:
            root = Path(root)
            project = root / 'project'
            project.mkdir()
            paths = bridge.RuntimePaths(root / 'bus')
            traodoi._set_bus(str(paths.home))
            with redirect_stdout(io.StringIO()):
                traodoi.cmd_new(argparse.Namespace(title='Isolated join check', sender='user',
                    id='fixture', max_rounds=3, decider='user', debate=False,
                    text='Fixture only', file=None, project=str(project), from_gui=True))
            bridge.touch_app(paths, project, 'fixture')
            bridge.bind_session(paths, 'codex', project, 'old-session')
            before = paths.bindings_file.read_bytes()

            def run(exe, label, bind=True, session='new-session'):
                command = [str(exe.resolve()), '--home', str(paths.home), 'join', '--as',
                    'codex', '--project', str(project), '--session', session]
                if bind:
                    command.append('--bind')
                result = subprocess.run(command, capture_output=True, timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                (args.output / (label + '.stdout')).write_bytes(result.stdout)
                (args.output / (label + '.stderr')).write_bytes(result.stderr)
                runs.append({'label': label, 'exit': result.returncode})
                return result

            # Allow readers; deny deletion/replacement of just this temporary file.
            # No ACL, registry, service, or Windows protection is modified.
            handle = kernel.CreateFileW(str(paths.bindings_file), 0x80000000, 0x1,
                                        None, 3, 0x80, None)
            if handle == wintypes.HANDLE(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                for exe, label, expected in ((args.previous_exe, 'old-denied', 0),
                                             (args.exe, 'new-denied', 2)):
                    bridge.touch_app(paths, project, 'fixture')
                    result = run(exe, label)
                    assert result.returncode == expected, (label, result.stderr)
                    assert result.stdout == b'', (label, result.stdout)
                    if expected:
                        assert b'TRAODOI_JOIN_ERROR=' in result.stderr
                        assert b'PermissionError' in result.stderr
                    else:
                        assert result.stderr == b''
                    assert paths.bindings_file.read_bytes() == before
                    assert bridge.read_mapping(paths.app_file(project))['codex_session'] == 'old-session'
                    assert not (paths.home / 'cursors' / 'codex.json').exists()
            finally:
                assert kernel.CloseHandle(handle)

            bridge.touch_app(paths, project, 'fixture')
            result = run(args.exe, 'new-success')
            # Compiled join deliberately delivers channel output on stderr.
            assert result.returncode == 0 and result.stdout == b''
            assert b'TRAODOI_JOIN_ERROR=' not in result.stderr
            assert b'USER_REPLY_DUE=YES' in result.stderr
            assert b'TRAODOI_POST_COMMAND=' in result.stderr
            assert bridge.active_channel(paths, 'codex', project, 'new-session') == 'fixture'
            assert bridge.read_mapping(paths.bindings_file)['projects'][bridge.canonical_project(project)]['codex_session'] == 'new-session'
            old = run(args.exe, 'old-session-cannot-read', bind=False, session='old-session')
            assert old.returncode == 0 and old.stdout == old.stderr == b''
            assert bridge.read_mapping(paths.home / 'cursors' / 'codex.json') == {'fixture': 1}
            receipt = {'status': 'pass', 'version': current['version'], 'build_id': current['build_id'],
                'previous_build': previous['build_id'], 'runs': runs,
                'binding_before_sha256': hashlib.sha256(before).hexdigest(),
                'limits': 'Real EXEs with temporary Windows file-sharing denial; no sandbox ACL bypass or live agent round-trip.'}
            (args.output / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
            print(json.dumps(receipt))
    finally:
        traodoi._set_bus(old_bus)


if __name__ == '__main__':
    main()
