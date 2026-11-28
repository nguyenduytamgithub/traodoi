"""Install a complete signed app, retaining old bundles and source listeners."""
from contextlib import nullcontext
import json
import os
from pathlib import Path, PurePosixPath
import platform
import plistlib
from xml.parsers.expat import ExpatError
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time

import install as core
from install import InstallError, InstallCancelled
import install_mac as legacy
from traodoi_mac_bundle import (BUNDLE_ID, BUNDLE_NAME, BUILD_INFO, EXECUTABLE,
                                BundleError, copy_bundle, current_bundle, inspect_bundle, inventory, sha256)
from traodoi_mac_install_session import MacBackend, installer_session
from traodoi_version import VERSION, version_tuple


def layout(source, *, user=None):
    user = Path(user or Path.home())
    local = user / 'Library/Application Support/TraoDoi'
    return dict(source=Path(source), target=user/'Applications'/BUNDLE_NAME,
                home=Path(os.environ.get('TRAODOI_HOME') or user/'.traodoi'),
                claude=user/'.claude/settings.json', codex=user/'.codex/AGENTS.md',
                desktop=user/'Desktop'/BUNDLE_NAME, metadata=local/'install-manifest.json',
                legacy_app=local/'app', retired=local/'retired.noindex')


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode('utf-8')


def _unredirected(path):
    for part in [Path(path), *Path(path).parents]:
        if part.is_symlink() or part.is_junction():
            raise InstallError('Đường cài/cấu hình là liên kết; giữ nguyên: ' + str(part))


def _link_state(path):
    if path.is_symlink():
        return {'link': os.readlink(path)}
    if not path.exists():
        return None
    # A foreign desktop file/directory is never changed by this installer.
    return {'foreign': True}


def _tree(path):
    return inventory(path) if path.exists() or path.is_symlink() else None


def bundle_in_use(path):
    """Include mapped libraries and open files, not just executable paths.

    Unknown or partial lsof results retain the bundle. No process is stopped.
    """
    try:
        result = subprocess.run(['/usr/sbin/lsof', '-n', '-P', '-Fpn', '+D', str(path)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if any(line.startswith('p') and line[1:].isdigit() for line in result.stdout.splitlines()):
        return True
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip():
        return False
    return None


def cleanup_retired(root):
    """Collect only unchanged, recorded, idle bundles from earlier transactions."""
    _unredirected(root)
    root = root.resolve()
    result = []
    entries = []
    for folder in root.iterdir():
        if not re.fullmatch(r'\d{8}-\d{6}-[0-9a-f]{8}', folder.name):
            continue
        marker = folder/'retirement.json'
        try:
            _unredirected(marker)
            entries.append((marker.stat().st_mtime_ns, folder))
        except (OSError, InstallError):
            continue
    inspected = 0
    for _, folder in sorted(entries):
        try:
            if not re.fullmatch(r'\d{8}-\d{6}-[0-9a-f]{8}', folder.name):
                continue
            if not (folder/'retirement.json').exists():
                continue
            _unredirected(folder/'retirement.json')
            data = json.loads((folder/'retirement.json').read_text('utf-8'))
            if data.get('schema') != 1 or not isinstance(data.get('bundles'), dict):
                continue
            if inspected >= 3:
                break
            inspected += 1
            for name, expected in list(data['bundles'].items()):
                if name not in ('previous.app', 'failed.app'):
                    continue
                path = folder/name
                _unredirected(path)
                if not path.resolve().is_relative_to(root) or _tree(path) != expected:
                    continue
                if bundle_in_use(path) is not False or _tree(path) != expected:
                    result.append(dict(path=str(path), status='retained'))
                    continue
                # The tree and all parents are real, confined and unchanged.
                shutil.rmtree(path)
                data['bundles'].pop(name)
                core._atomic_write(folder/'retirement.json', _json_bytes(data))
                result.append(dict(path=str(path), status='removed'))
            if not data['bundles']:
                (folder/'retirement.json').unlink()
                folder.rmdir()  # Refuses any unrelated content added to the folder.
            else:
                # Rotate retained entries so three long-lived readers cannot
                # indefinitely prevent checking a later idle bundle.
                _unredirected(folder/'retirement.json')
                os.utime(folder/'retirement.json', None, follow_symlinks=False)
        except (OSError, ValueError, TypeError, InstallError, BundleError) as error:
            result.append(dict(path=str(folder), status='retained', reason=str(error)))
    return result


def _record_retirement(transaction, original):
    bundles = {}
    previous, failed, staged = (Path(transaction[key]) for key in ('previous', 'failed', 'staged'))
    # An unpromoted complete stage is also retained outside Applications.
    if (staged.exists() and not failed.exists() and not failed.is_symlink()
            and _tree(staged) == transaction['incoming']):
        staged.rename(failed)
    for path, expected in ((previous, original), (failed, transaction['incoming'])):
        if expected is not None and _tree(path) == expected:
            bundles[path.name] = expected
    if bundles:
        core._atomic_write(previous.parent/'retirement.json', _json_bytes(dict(schema=1, bundles=bundles)))
    else:
        previous.parent.rmdir()  # Only remove this transaction's empty directory.


def _legacy_current(paths):
    target, app = paths['target'], paths['legacy_app']
    try:
        _unredirected(app)
        metadata = json.loads((app/'install-manifest.json').read_text('utf-8'))
        if version_tuple(metadata['version']) > version_tuple(VERSION):
            raise ValueError('source version')
        files = metadata['files']
        if not isinstance(files, dict) or 'traodoi.py' not in files or not files:
            raise ValueError('source manifest')
        for name, expected in files.items():
            rel = PurePosixPath(name)
            if (rel.is_absolute() or '..' in rel.parts or rel.as_posix() != name
                    or not re.fullmatch('[0-9a-f]{64}', expected)):
                raise ValueError('source manifest entry')
            _unredirected(app/name)
            if sha256(app/name) != expected:
                raise ValueError('source hash')
        plist = plistlib.loads((target/'Contents/Info.plist').read_bytes())
        script = app/'traodoi.py'
        launcher = (target/EXECUTABLE).read_text('utf-8')
        if (plist.get('CFBundleIdentifier') != BUNDLE_ID
                or plist.get('CFBundleExecutable') != 'TraoDoi'
                or launcher not in [legacy.launcher_script(legacy.PYTHON, script, paths['home'], arm64=arm)
                                   for arm in (False, True)]):
            raise ValueError('legacy launcher')
        image = legacy.PYTHON.parent.parent/'Resources/Python.app/Contents/MacOS/Python'
        if not image.is_file():
            raise ValueError('legacy Python image')
        return dict(python=legacy.PYTHON, image=image, script=script, source_manifest=metadata)
    except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException, ExpatError) as error:
        raise InstallError('Ứng dụng hiện có không phải bundle hoặc launcher nguồn đã xác minh') from error


def owned_hook(hook):
    if legacy.owned_mac_hook(hook):
        return True
    if not isinstance(hook, dict) or hook.get('type') != 'command':
        return False
    try:
        app = current_bundle(hook['command'])
        args = hook['args']
        return (app.name == BUNDLE_NAME and isinstance(args, list) and len(args) in (3, 4)
                and all(isinstance(arg, str) for arg in args) and args[0] == '--home'
                and PurePosixPath(args[1]).is_absolute() and args[2] == 'hook'
                and args[3:] in ([], ['--listen']))
    except (BundleError, KeyError, TypeError):
        return False


def dependencies():
    from traodoi_bridge import resolve_codex_executable
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise InstallError('Gói này dành cho Mac Apple Silicon (M1 trở lên)')
    if not resolve_codex_executable():
        raise InstallError('Cần cài và đăng nhập ChatGPT/Codex trước khi cài TraoDoi')
    if not any((path/'Contents/Info.plist').is_file() for path in
               (Path('/Applications/Claude.app'), Path.home()/'Applications/Claude.app')):
        raise InstallError('Cần cài và đăng nhập Claude Desktop trước khi cài TraoDoi')


def verify_native(target):
    result = subprocess.run([str(target/EXECUTABLE), '--mac-verify-bundle', str(target)],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise InstallError('Executable vừa cài không qua tự kiểm: ' + result.stderr[-400:])
    answer = json.loads(result.stdout)
    if answer.get('version') != VERSION or not answer.get('tk'):
        raise InstallError('Tự kiểm runtime trả sai phiên bản/Tk')


def preflight(paths, *, verify_bundle=inspect_bundle, dependencies=dependencies):
    for key in ('source', 'target', 'home', 'claude', 'codex', 'metadata', 'retired'):
        _unredirected(paths[key])
    manifest = verify_bundle(paths['source'])
    if manifest['version'] != VERSION:
        raise InstallError('Nguồn và phiên bản executable không khớp')
    dependencies()
    if sys.platform == 'darwin':
        version = lambda value: tuple(map(int, value.split('.'))) + (0,)*(3-len(value.split('.')))
        if version(platform.mac_ver()[0]) < version(manifest['minimum_os']):
            raise InstallError('Gói yêu cầu macOS ' + manifest['minimum_os'] + ' trở lên')
    current, old_source = None, None
    if paths['target'].exists():
        if (paths['target']/BUILD_INFO).is_file():
            current = verify_bundle(paths['target'])
            if current['signing_certificate_sha1'].lower() != manifest['signing_certificate_sha1'].lower():
                raise InstallError('Danh tính ký khác bản đang dùng; chưa thay ứng dụng')
            if version_tuple(current['version']) > version_tuple(manifest['version']):
                raise InstallError('Không tự hạ phiên bản ứng dụng đang dùng')
        else:
            old_source = _legacy_current(paths)
    raw = {key: core._current_bytes(paths[key]) for key in ('claude', 'codex', 'metadata')}
    from traodoi_autonomy import claude_hooks_runtime_version, runtime_version_for_path
    existing_ver = (
        version_tuple(current['version']) if current is not None
        else (runtime_version_for_path(paths['legacy_app']) if old_source is not None else None)
    )
    core._require_safe_downgrade_target(
        paths['home'], existing_ver,
        config_dir=core._antigravity_config_dir(paths),
        action_label='nâng cấp bundle có khả năng rollback',
    )
    core._require_safe_downgrade_target(
        paths['home'], claude_hooks_runtime_version(raw['claude'], paths['home']),
        config_dir=core._antigravity_config_dir(paths),
        action_label='nâng cấp bundle có khả năng khôi phục hook Claude cũ',
    )
    command = core.command_spec(paths['target']/EXECUTABLE, paths['home'])
    payloads = dict(claude=core.merge_claude_command(raw['claude'], command, owned=owned_hook),
                    codex=core.merge_codex_command(raw['codex'], command, command_note=legacy.POSIX_COMMAND_NOTE),
                    metadata=_json_bytes(manifest))
    return dict(manifest=manifest, current=current, legacy=old_source,
                original=_tree(paths['target']), raw=raw, payloads=payloads,
                desktop=_link_state(paths['desktop']))


def _rollback(paths, checks, transaction, written):
    target, failed, previous = (Path(transaction[key]) for key in ('target', 'failed', 'previous'))
    for key, before in checks['raw'].items():
        _unredirected(paths[key])
        if core._current_bytes(paths[key]) != written.get(key, before):
            raise InstallError('Cấu hình vừa đổi; giữ sửa đổi mới: ' + str(paths[key]))
    expected_link = {'link': str(target)} if transaction['link_created'] else checks['desktop']
    if _link_state(paths['desktop']) != expected_link:
        raise InstallError('Liên kết Desktop vừa đổi; giữ thay đổi mới')
    expected = transaction['incoming'] if transaction['promoted'] else (
        None if transaction['old_moved'] else checks['original'])
    if _tree(target) != expected:
        raise InstallError('Bundle hiện tại vừa đổi ngoài lần cài này')
    if transaction['old_moved'] and _tree(previous) != checks['original']:
        raise InstallError('Bundle trước vừa đổi; không khôi phục đè')
    if transaction['promoted']:
        from traodoi_autonomy import runtime_version_for_path
        prev_ver = None
        if transaction['old_moved'] and previous.exists():
            prev_ver = runtime_version_for_path(previous)
            if prev_ver is None and checks.get('legacy'):
                try:
                    prev_ver = version_tuple(checks['legacy']['source_manifest']['version'])
                except (KeyError, TypeError, ValueError):
                    prev_ver = None
        core._require_safe_downgrade_target(
            paths['home'], prev_ver,
            config_dir=core._antigravity_config_dir(paths),
            action_label='rollback bundle macOS',
        )
    if 'claude' in written:
        from traodoi_autonomy import claude_hooks_runtime_version
        core._require_safe_downgrade_target(
            paths['home'], claude_hooks_runtime_version(checks['raw']['claude'], paths['home']),
            config_dir=core._antigravity_config_dir(paths),
            action_label='rollback hook Claude macOS',
        )
    if transaction['promoted']:
        if failed.exists() or failed.is_symlink():
            raise InstallError('Đường giữ bundle lỗi đã được dùng')
        target.rename(failed)  # Retain: a newly started hook could still use these bytes.
    if transaction['old_moved']:
        previous.rename(target)
    for key, after in written.items():
        if core._current_bytes(paths[key]) != after:
            raise InstallError('Cấu hình đổi trong khi rollback: ' + str(paths[key]))
        if checks['raw'][key] is None:
            paths[key].unlink()
        elif checks['raw'][key] != after:
            core._atomic_write(paths[key], checks['raw'][key])
    if transaction['link_created']:
        if _link_state(paths['desktop']) != expected_link:
            raise InstallError('Liên kết Desktop đổi trong khi rollback')
        paths['desktop'].unlink()
    if _tree(target) != checks['original'] or any(
            core._current_bytes(paths[key]) != before for key, before in checks['raw'].items()):
        raise InstallError('Không xác minh được byte sau rollback')


def install(paths, *, verify_bundle=inspect_bundle, dependencies=dependencies,
            verify_native=verify_native, session=None, confirm=None, progress=lambda message: None,
            confirmed_at=None):
    started = time.time() if confirmed_at is None else confirmed_at
    checks = preflight(paths, verify_bundle=verify_bundle, dependencies=dependencies)
    old_executable = checks['legacy']['image'] if checks['legacy'] else paths['target']/EXECUTABLE
    backend = None if session is not None else MacBackend(paths['home'], legacy=checks['legacy'])
    context = nullcontext(session) if session is not None else installer_session(paths, old_executable, backend=backend)
    with context as session:
        # Lock and preflight cover the same snapshot; recheck again before promotion.
        if confirm is not None and not confirm(
                f'Cài {BUNDLE_NAME} v{VERSION}\n\nGiữ lịch sử, kết nối và cấu hình khác.\n'
                'Cửa sổ TraoDoi sẽ đóng rồi mở lại. Claude/Codex vẫn tiếp tục chạy.'):
            raise InstallCancelled('Đã hủy; bản đang dùng được giữ nguyên')
        if confirm is not None:
            started = time.time()
        token = time.strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(4)
        backup = paths['home']/'backups'/('mac-app-' + token)
        backup.mkdir(parents=True)
        for key, raw in checks['raw'].items():
            if raw is not None:
                (backup/(key + '.before')).write_bytes(raw)
        target = paths['target']
        target.parent.mkdir(parents=True, exist_ok=True)
        paths['retired'].mkdir(parents=True, exist_ok=True)
        if target.parent.stat().st_dev != paths['retired'].stat().st_dev:
            raise InstallError('Nơi giữ bundle cũ khác volume; chưa đóng hay thay ứng dụng')
        cleanup = cleanup_retired(paths['retired'])
        retired = paths['retired']/token
        retired.mkdir()
        staged = target.with_name('.TraoDoi.installing-' + token + '.app')
        previous, failed = retired/'previous.app', retired/'failed.app'
        transaction = dict(target=str(target), staged=str(staged), previous=str(previous), failed=str(failed),
                           cleanup=cleanup,
                           promoted=False, old_moved=False, link_created=False,
                           incoming={key: checks['manifest'][key] for key in ('files', 'symlinks')})
        same = checks['current'] == checks['manifest']
        written, completed = {}, False
        def record():
            core._atomic_write(backup/'transaction.json', _json_bytes(transaction))
        record()
        try:
            progress('Đang kiểm và chuẩn bị ứng dụng…')
            if not same:
                target.parent.mkdir(parents=True, exist_ok=True)
                copy_bundle(paths['source'], staged)
                verify_bundle(staged, expected=checks['manifest'])
            session.capture()
            if not same:
                progress('Đang chờ cửa sổ TraoDoi đóng bình thường…' if checks['legacy'] else
                         'Đang đóng cửa sổ TraoDoi và chờ tác vụ nền hoàn tất…')
                session.close_and_drain()
                session.assert_quiet()
            for key, expected in checks['raw'].items():
                _unredirected(paths[key])
                if core._current_bytes(paths[key]) != expected:
                    raise InstallError('Cấu hình thay đổi sau kiểm tra; giữ thay đổi mới')
            if _tree(target) != checks['original'] or _link_state(paths['desktop']) != checks['desktop']:
                raise InstallError('Ứng dụng hoặc Desktop vừa thay đổi; chưa thay bản cài')
            if not same:
                verify_bundle(staged, expected=checks['manifest'])
                if previous.exists() or previous.is_symlink():
                    raise InstallError('Đường giữ bản cũ đã được dùng')
                if target.exists():
                    target.rename(previous)
                    transaction['old_moved'] = True
                    record()
                staged.rename(target)
                transaction['promoted'] = True
                session.promoted_at = time.time()
                record()
            progress('Đang xác minh bản mới và cập nhật kết nối…')
            for key, after in checks['payloads'].items():
                if after != checks['raw'][key]:
                    try:
                        core._write_if_unchanged(paths[key], checks['raw'][key], after)
                    finally:
                        if core._current_bytes(paths[key]) == after:
                            written[key] = after
            if checks['desktop'] is None:
                paths['desktop'].parent.mkdir(parents=True, exist_ok=True)
                os.symlink(target, paths['desktop'])
                transaction['link_created'] = True
                record()
            verify_bundle(target, expected=checks['manifest'])
            verify_native(target)
            progress('Đang mở lại cửa sổ TraoDoi…')
            session.reopen(target/EXECUTABLE, fresh=not session.views)
            completed = True
        except Exception as error:
            rollback = False
            detail = ''
            try:
                if session.attempts:
                    session.close_reopened()
                _rollback(paths, checks, transaction, written)
                session.restore_closed(old_executable)
                rollback = True
            except Exception as recovery:
                detail = '; chưa thể khôi phục an toàn: ' + str(recovery)
            failure = InstallError(str(error) + detail + '; bằng chứng: ' + str(backup))
            failure.rollback_complete, failure.backup = rollback, str(backup)
            raise failure from error
        finally:
            try:
                _record_retirement(transaction, checks['original'])
            except (OSError, ValueError, TypeError, BundleError) as error:
                transaction['retirement_warning'] = str(error)
            transaction.update(completed=completed, started_at=started, finished_at=time.time(),
                               same_build=same, retained_previous=transaction['old_moved'])
            record()
            session.save_evidence(backup/'view-lifecycle.json')
        return dict(completed=True, manifest=checks['manifest'], same_build=same,
                    backup=str(backup), previous_bundle=str(previous) if transaction['old_moved'] else None,
                    seconds=time.time()-started)


def run_ui(source):
    import tkinter as tk
    from tkinter import messagebox, ttk
    root = tk.Tk()
    root.title('Cài đặt ' + BUNDLE_NAME[:-4])
    root.geometry('540x240')
    root.resizable(False, False)
    paths = layout(source)
    ttk.Label(root, text=f'{BUNDLE_NAME[:-4]} v{VERSION}', font=('', 17, 'bold')).pack(pady=(22, 10))
    ttk.Label(root, text='Cài cho tài khoản hiện tại. Giữ lịch sử và kết nối đang có.\n'
                        'Cửa sổ TraoDoi sẽ đóng rồi mở lại; Claude/Codex tiếp tục chạy.',
              justify='center').pack()
    status = tk.StringVar(value='Sẵn sàng cài đặt')
    ttk.Label(root, textvariable=status, wraplength=500).pack(pady=14)
    messages, busy, result_code = queue.Queue(), [False], [1]
    def worker(stamp):
        try:
            result = install(paths, progress=lambda message: messages.put(('progress', message)),
                             confirmed_at=stamp)
            messages.put(('done', result))
        except Exception as error:
            messages.put(('error', str(error)))
    def start():
        if busy[0]: return
        busy[0] = True
        button.config(state='disabled')
        threading.Thread(target=worker, args=(time.time(),), daemon=False).start()
    button = ttk.Button(root, text='Cài đặt', command=start)
    button.pack()
    def poll():
        while not messages.empty():
            kind, value = messages.get_nowait()
            if kind == 'progress': status.set(value)
            elif kind == 'done':
                result_code[0] = 0
                root.destroy()
                return
            else:
                busy[0] = False
                status.set('Chưa hoàn tất. Giữ cửa sổ này để xem lý do.')
                messagebox.showerror('Chưa cài được', value, parent=root)
        root.after(100, poll)
    def close():
        if not busy[0]: root.destroy()
    root.protocol('WM_DELETE_WINDOW', close)
    root.createcommand('tk::mac::Quit', close)
    root.after(100, poll)
    root.mainloop()
    return result_code[0]
