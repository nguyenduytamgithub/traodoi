"""Mac background resume after a successful queue; never a delivery receipt.

Keep the real CLI child and its exit status. The completion observer is outside
the GUI and never retries. Sidecar failures do not block a new queue; an existing
attempt intent remains evidence against replay, never a read/delivery receipt.
"""
import hashlib
import json
import os
import plistlib
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from xml.parsers.expat import ExpatError

from traodoi_bridge import write_mapping_atomic


# Earlier parsers can interpret the wake path as ordinary navigation. Later
# staged Desktop updates retain this handler; compare numeric version parts.
MIN_DESKTOP_VERSION = (26, 1016, 62342)


def _running_desktop():
    result = subprocess.run(['/bin/ps', '-x', '-o', 'pid=,comm='],
                            capture_output=True, text=True, timeout=5, check=False)
    if result.returncode:
        return None, 'process_check_failed'
    candidates = []
    for line in result.stdout.splitlines():
        fields = line.strip().split(None, 1)
        if len(fields) != 2 or not fields[0].isdigit():
            continue
        binary = Path(fields[1])
        if binary.parent.name != 'MacOS' or binary.parent.parent.name != 'Contents':
            continue
        bundle = binary.parent.parent.parent
        try:
            info = plistlib.loads((bundle / 'Contents/Info.plist').read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException, ExpatError):
            continue
        if (info.get('CFBundleIdentifier') == 'com.openai.codex'
                and info.get('CFBundleExecutable') == binary.name):
            candidates.append(dict(pid=int(fields[0]), bundle=str(bundle),
                                   version=info.get('CFBundleShortVersionString')))
    if len(candidates) != 1:
        return None, 'desktop_absent' if not candidates else 'desktop_ambiguous'
    candidate = candidates[0]
    version = candidate['version']
    if (not isinstance(version, str) or not re.fullmatch(r'[0-9]+(?:\.[0-9]+){2,3}', version)
            or tuple(map(int, version.split('.'))) < MIN_DESKTOP_VERSION):
        return None, 'desktop_version_unverified'
    return candidate, ''


def _save(path, state, **changes):
    state.update(changes, updated_at=time.time())
    write_mapping_atomic(path, state)


def request_background_wake(session, path, state):
    """One native protocol action, called only after the caller observed queue0."""
    if sys.platform != 'darwin':
        return
    if (state.get('queue_state') != 'finished' or type(state.get('queue_exit_code')) is not int
            or state['queue_exit_code'] != 0 or state.get('native_state') != 'pending'):
        return
    try:
        if str(uuid.UUID(session)) != session:
            raise ValueError('noncanonical UUID')
    except (ValueError, TypeError, AttributeError):
        _save(path, state, native_state='skipped', reason='invalid_session')
        return
    desktop, reason = _running_desktop()
    if desktop is None:
        _save(path, state, native_state='skipped', reason=reason)
        return
    command = ['/usr/bin/open', '-g', '-a', desktop['bundle'],
               'codex://threads/wake/' + session]
    # A persisted intent is not proof open ran. Never replay it after a crash.
    _save(path, state, native_state='intent', desktop=desktop, native_command=command)
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        _save(path, state, native_state='unknown', reason=str(error)[:500])
        return
    _save(path, state, native_state='finished' if result.returncode == 0 else 'failed',
          native_exit_code=result.returncode, reason=result.stderr[:500])


def _observe_queue(child, session, path, state):
    try:
        code = child.wait(timeout=30)
        if type(code) is not int:
            _save(path, state, queue_state='unknown', native_state='skipped',
                  reason='unknown_queue_exit')
            return
        _save(path, state, queue_state='finished' if code == 0 else 'failed', queue_exit_code=code)
        if code == 0:
            request_background_wake(session, path, state)
        else:
            _save(path, state, native_state='skipped', reason='queue_failed')
    except subprocess.TimeoutExpired:
        try:
            _save(path, state, queue_state='unknown', native_state='skipped', reason='queue_timeout')
        except (OSError, ValueError):
            pass
    except Exception as error:
        # The actual child still belongs to the caller. Observer failure must
        # neither relabel its exit code nor cause another queue/open attempt.
        try:
            _save(path, state, native_state='unknown', observer_error=str(error)[:500])
        except (OSError, ValueError):
            pass


def start_codex_queue(command, *, home, attempt, runner=subprocess.Popen, **options):
    """Return the original CLI child; Windows retains its original call exactly."""
    if sys.platform != 'darwin':
        return runner(command, **options)
    identity = json.dumps(attempt, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    path = Path(home) / 'codex_native_wakes' / (hashlib.sha256(identity.encode()).hexdigest() + '.json')
    state = dict(version=1, attempt=attempt, queue_state='pending', native_state='pending',
                 queue_executable=str(command[0]), created_at=time.time())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return runner(command, **options)  # Optional diagnostics must not lose queue.
    try:
        # A prior intent for this exact attempt may already have queued input.
        # Losing the primary cache is not permission to repeat that input.
        with path.open('x', encoding='utf-8') as handle:
            json.dump(state, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as error:
        raise FileExistsError('Đã có ý định cho lần wake này; không gửi lại khi chưa rõ kết quả.') from error
    except OSError:
        return runner(command, **options)
    try:
        child = runner(command, **options)
    except OSError as error:
        _save(path, state, queue_state='spawn_failed', native_state='skipped', reason=str(error)[:500])
        raise
    if not callable(getattr(child, 'wait', None)):
        try:
            _save(path, state, queue_state='unknown', native_state='skipped',
                  observer_error='Queue process has no completion handle')
        except (OSError, ValueError):
            pass
        return child
    try:
        observer = threading.Thread(target=_observe_queue,
            args=(child, command[command.index('--thread') + 1], path, state),
            name='traodoi-codex-wake', daemon=True)
        observer.start()
    except Exception as error:
        # Queue has already been invoked: do not report it as an unsent spawn.
        try:
            _save(path, state, native_state='skipped', observer_error=str(error)[:500])
        except (OSError, ValueError):
            pass
    return child
