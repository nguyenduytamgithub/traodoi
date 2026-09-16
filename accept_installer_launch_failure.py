"""Compile the real NSIS bootstrap with an invalid child; never install the app."""
import argparse
import json
import os
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--makensis', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    payload = root / 'payload'
    payload.mkdir()
    # Intentionally invalid executable: Windows rejects it before any app code runs.
    (payload / 'TraoDoi.exe').write_bytes(b'Not a PE executable; installer launch-failure fixture.\n')
    scratch = root / 'temp'
    scratch.mkdir()
    setup = root / 'Setup-launch-failure.exe'
    repo = Path(__file__).resolve().parent
    command = [str(args.makensis), '/V2', '/WX', '/INPUTCHARSET', 'UTF8',
        '/DVERSION=9.9.9', '/DWINDOWS_VERSION=9.9.9.0', '/DRELEASE_LABEL=TEST',
        '/DDISPLAY_NAME=Installer diagnostic fixture', '/DPUBLISHER=TEST',
        '/DCOPYRIGHT=Internal acceptance fixture', '/DRUNTIME_DIR=' + str(payload),
        '/DOUTPUT_FILE=' + str(setup), str(repo / 'TraoDoi.nsi')]
    build = subprocess.run(command, capture_output=True, timeout=60)
    (root / 'compiler.stdout').write_bytes(build.stdout)
    (root / 'compiler.stderr').write_bytes(build.stderr)
    assert build.returncode == 0, 'NSIS fixture compilation failed; inspect compiler logs'
    env = dict(os.environ, TEMP=str(scratch), TMP=str(scratch))
    result = subprocess.run([str(setup), '/S'], env=env, capture_output=True,
                            timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 1, f'Launch failure must return 1, got {result.returncode}'
    log = scratch / 'ClaudeGPT-Setup-9.9.9-error.log'
    assert log.is_file(), 'Launch failure must preserve a diagnostic without launching Python'
    body = log.read_text(encoding='utf-16-le')
    assert 'result=error' in body, body
    assert 'Không khởi chạy được thành phần cài đặt' in body, body
    assert 'Smart App Control' in body, body
    assert 'đóng các phiên' not in body.casefold(), body
    report = dict(status='pass', installer_exit=result.returncode, diagnostic=str(log),
                  limitation='Native silent launch-failure fixture only; not SAC compatibility or live UI acceptance.')
    (root / 'acceptance.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
