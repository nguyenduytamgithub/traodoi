"""Offline V2 package/upgrade/rollback acceptance in a new, explicitly isolated directory.

No bot, network requests, production installation, GUI control or agent sessions.
The previous runtime argument is read-only and copied before any executable runs.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socketserver
import subprocess
import threading
import time

from install import layout
from traodoi_exe import verify_runtime
from traodoi_telegram_state import TelegramStore
from traodoi_version import VERSION, version_tuple


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('runtime', 'setup', 'previous-runtime', 'output'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    current = verify_runtime(args.runtime)
    previous = verify_runtime(args.previous_runtime)
    assert current['version'] == VERSION
    assert version_tuple(current['version']) > version_tuple(previous['version'])
    assert version_tuple(previous['version'])[0] >= 1
    previous_copy = root / 'previous-runtime'
    shutil.copytree(args.previous_runtime, previous_copy)
    assert verify_runtime(previous_copy) == previous
    runs = []

    def run(command, env, label, *, success=True):
        result = subprocess.run([str(p) for p in command], env=env, capture_output=True,
                                timeout=180, creationflags=subprocess.CREATE_NO_WINDOW)
        (root / (label + '.stdout')).write_bytes(result.stdout)
        (root / (label + '.stderr')).write_bytes(result.stderr)
        runs.append({'label': label, 'exit': result.returncode})
        assert (result.returncode == 0) == success, (label, result.returncode, result.stderr[-600:])
        return result

    def fixture(name):
        base = root / name
        base.mkdir()
        user, local, home = base / 'User', base / 'Local', base / 'Data'
        desktop, project = base / 'Desktop', base / 'Project'
        scratch = base / 'Temp'
        for path in (user, local, home, desktop, project, scratch):
            path.mkdir()
        env = dict(os.environ, USERPROFILE=str(user), LOCALAPPDATA=str(local),
                   TRAODOI_HOME=str(home), TRAODOI_DESKTOP=str(desktop),
                   TEMP=str(scratch), TMP=str(scratch), PYTHONIOENCODING='utf-8')
        paths = layout(env=env)
        for key in ('app', 'home', 'claude', 'codex', 'shortcut', 'local'):
            assert paths[key].resolve().is_relative_to(base.resolve()), (key, paths[key])
        paths['claude'].parent.mkdir()
        paths['claude'].write_text('{"fixture_unchanged": true}\n', encoding='utf-8')
        paths['codex'].parent.mkdir()
        paths['codex'].write_text('# Fixture instructions must survive\n', encoding='utf-8')
        return env, paths, project

    fresh_env, fresh, fresh_project = fixture('fresh')
    run([args.setup.resolve(), '/S'], fresh_env, 'fresh-setup')
    assert verify_runtime(fresh['app']) == current
    assert fresh['shortcut'].is_file()
    run([fresh['app'] / 'TraoDoi.exe', '--home', fresh['home'], 'telegram-worker'], fresh_env, 'worker-disabled')
    assert not (fresh['home'] / 'telegram' / 'secret.json').exists()

    # Exercise the actual compiled GUI -> compiled child launch. A local rejecting
    # proxy prevents every HTTP request from reaching Telegram; token is a fixture.
    gui_env, gui_paths, gui_project = fixture('compiled-gui')
    store = TelegramStore(gui_paths['home'])
    store.set_token('123456:' + 'A' * 35)
    store.begin_pairing()
    # Persisted successful runs must not exhaust the failed-launch budget.
    old_launch = time.time() - 120
    store.write('worker-launch', {'at': old_launch, 'attempts': 3})
    store.write('worker-status', {'pid': 1, 'at': old_launch + 10, 'state': 'running'})
    requests = []

    class RejectProxy(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.settimeout(3)
            self.request.recv(8192)
            requests.append(True)
            self.request.sendall(b'HTTP/1.1 503 Offline fixture\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')

    with socketserver.ThreadingTCPServer(('127.0.0.1', 0), RejectProxy) as proxy:
        proxy.daemon_threads = True
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        proxy_url = 'http://127.0.0.1:' + str(proxy.server_address[1])
        gui_env.update(HTTPS_PROXY=proxy_url, HTTP_PROXY=proxy_url, ALL_PROXY=proxy_url,
                       https_proxy=proxy_url, http_proxy=proxy_url, all_proxy=proxy_url,
                       NO_PROXY='', no_proxy='')
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        gui = subprocess.Popen([str(fresh['app'] / 'TraoDoi-GUI.exe'), '--home',
            str(gui_paths['home']), 'view', '--project', str(gui_project)], env=gui_env,
            startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 25
            status = {}
            while time.monotonic() < deadline:
                status = store.read('worker-status')
                if status.get('state') == 'error' and requests:
                    break
                assert gui.poll() is None, 'Compiled fixture GUI exited before worker launch'
                time.sleep(.2)
            assert status.get('state') == 'error' and requests, 'No compiled worker/proxy evidence'
            assert status['pid'] != gui.pid and type(status['pid']) is int
            assert list(store.records('view-')), 'Compiled GUI did not publish its isolated view'
            query = "Get-CimInstance Win32_Process -Filter 'ProcessId=" + str(status['pid']) + "' | Select-Object ProcessId,ParentProcessId,ExecutablePath | ConvertTo-Json -Compress"
            proof = run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', query],
                        gui_env, 'compiled-worker-process')
            process = json.loads(proof.stdout.decode('utf-8-sig'))
            assert process['ParentProcessId'] == gui.pid
            assert Path(process['ExecutablePath']).resolve() == (fresh['app'] / 'TraoDoi-GUI.exe').resolve()
            runs.append({'label': 'compiled-gui-launches-worker-offline', 'exit': 0})
        finally:
            store.cancel_pairing()
            # Only this freshly spawned fixture process tree is terminated.
            if gui.poll() is None:
                subprocess.run(['taskkill.exe', '/PID', str(gui.pid), '/T', '/F'],
                               capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
                gui.wait(timeout=15)
            proxy.shutdown()
            thread.join(timeout=5)

    env, paths, project = fixture('upgrade')
    run([previous_copy / 'TraoDoi.exe', '--exe-install', previous_copy], env, 'install-previous')
    assert verify_runtime(paths['app']) == previous
    history = paths['home'] / 'threads' / 'offline-check.jsonl'
    history.parent.mkdir(parents=True)
    history.write_text(json.dumps(dict(kind='meta', id='offline-check', title='Kiểm nâng cấp',
        project=os.path.normcase(str(project.resolve())), max_rounds=3, decider='user', opener='user'),
        ensure_ascii=False) + '\n', encoding='utf-8')
    run([paths['app'] / 'TraoDoi.exe', '--home', paths['home'], 'post', 'offline-check',
         '--from', 'user', '--text', 'Giữ lịch sử 🙂'], env, 'seed-history')
    history_before = history.read_bytes()
    # Preserve an already-paired V2 owner's encrypted token/settings across upgrade.
    # Fixture only: the offline profile never starts a connected Telegram worker.
    telegram = TelegramStore(paths['home'])
    telegram.set_token('123456:' + 'B' * 35)
    telegram.write('settings', {**telegram.settings(), 'enabled': True,
        'bot_id': 123456, 'owner_user_id': 111, 'chat_id': 111,
        'projects': [os.path.normcase(str(project.resolve()))]})
    telegram_before = {name: (telegram.directory / (name + '.json')).read_bytes()
                       for name in ('secret', 'settings')}
    globals_before = {k: paths[k].read_bytes() for k in ('claude', 'codex', 'shortcut')}
    run([args.setup.resolve(), '/S'], env, 'upgrade-setup')
    assert verify_runtime(paths['app']) == current
    assert history.read_bytes() == history_before
    assert json.loads(paths['claude'].read_text(encoding='utf-8'))['fixture_unchanged'] is True
    assert paths['codex'].read_text(encoding='utf-8').startswith('# Fixture instructions must survive')
    run([args.setup.resolve(), '/S'], env, 'reinstall-setup')
    assert history.read_bytes() == history_before
    assert all((telegram.directory / (name + '.json')).read_bytes() == value
               for name, value in telegram_before.items())
    # The old installer must refuse downgrade without mutating current history/config.
    before_refusal = {k: paths[k].read_bytes() for k in ('claude', 'codex', 'shortcut')}
    run([previous_copy / 'TraoDoi.exe', '--exe-install', previous_copy], env, 'downgrade-refused', success=False)
    assert verify_runtime(paths['app']) == current
    assert history.read_bytes() == history_before
    assert all(paths[k].read_bytes() == value for k, value in before_refusal.items())
    # Explicit recovery, not a hidden bypass in the installer. No running fixture app.
    staged = paths['app'].with_name('previous-restore-verified')
    retained = paths['app'].with_name('v2-retained-for-review')
    assert staged.resolve().is_relative_to(root) and retained.resolve().is_relative_to(root)
    shutil.copytree(previous_copy, staged)
    assert verify_runtime(staged) == previous
    paths['app'].rename(retained)
    staged.rename(paths['app'])
    for key, content in globals_before.items():
        paths[key].write_bytes(content)
    assert verify_runtime(paths['app']) == previous
    assert verify_runtime(retained) == current
    assert history.read_bytes() == history_before
    readback = run([paths['app'] / 'TraoDoi.exe', '--home', paths['home'], 'show', 'offline-check'], env, 'restored-readback')
    assert b'offline-check' in readback.stdout + readback.stderr
    receipt = dict(status='pass', current=current['version'], build=current['build_id'],
        setup_sha256=hashlib.sha256(args.setup.read_bytes()).hexdigest(), previous=previous['version'],
        history_sha256=hashlib.sha256(history_before).hexdigest(), runs=runs,
        limits='Offline Setup, compiled GUI child launch through rejecting loopback proxy, history and explicit runtime restore only. No live Telegram or agent dialogue; no production install.')
    (root / 'receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt, ensure_ascii=False))


if __name__ == '__main__':
    main()
