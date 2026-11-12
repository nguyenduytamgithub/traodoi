"""Bounded own-session resume wake transport; never grants owner authority.

Socket credentials are inherited from the session's hook environment only.
They are not serialized to argv, lease state, diagnostics or result objects.
"""
import json
import hashlib
import math
import os
from pathlib import Path
import re
import secrets
import select
import socket
import stat
import subprocess
import sys
import time

from traodoi_bridge import (InvalidStateError, _project_state_transaction, _read_app,
    bound_channel, canonical_project, owned_channel, read_mapping, session_lock,
    write_mapping_atomic)


def _alive(pid):
    if type(pid) is not int or not 0 < pid <= 0xffffffff:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (OSError, OverflowError, ValueError):
        return False


def _lease_path(paths, project, session):
    key = hashlib.sha256((canonical_project(project) + '\0' + session).encode()).hexdigest()
    return paths.home / 'claude_resume' / (key + '.json')


def _lease(paths, project, session):
    value = read_mapping(_lease_path(paths, project, session))
    if not value:
        return None
    if (set(value) != {'version', 'project', 'session', 'nonce', 'parent_pid', 'pid',
                      'created_at', 'scope', 'channel', 'handoff'}
            or type(value.get('version')) is not int or value['version'] != 1
            or value.get('project') != canonical_project(project)
            or value.get('session') != session or not isinstance(value.get('nonce'), str)
            or not re.fullmatch(r'[0-9a-f]{32}', value['nonce'])
            or type(value.get('pid')) is not int or value['pid'] < 0
            or type(value.get('parent_pid')) is not int or value['parent_pid'] <= 0
            or type(value.get('created_at')) not in (int, float)
            or not math.isfinite(value['created_at']) or type(value.get('handoff')) is not bool
            or not isinstance(value.get('channel'), str) or not isinstance(value.get('scope'), dict)
            or set(value['scope']) != {'app_pid', 'binding_revision', 'policy_revision'}
            or any(type(item) is not int or item < 0 for item in value['scope'].values())
            or value['scope']['app_pid'] <= 0):
        raise InvalidStateError('Invalid Claude resume lease')
    return value


def _scope(paths, project, session):
    from traodoi_autonomy import read_policy
    channel = bound_channel(paths, 'claude', project, session)
    if channel is None or owned_channel(paths, 'claude', project, session) != channel:
        return None
    policy = read_policy(paths.home, project)
    if not policy['enabled'] or policy['blocked']:
        return None
    app = _read_app(paths, project)
    scope = dict(app_pid=app['pid'], binding_revision=app.get('binding_revision', 0),
                 policy_revision=policy['revision'])
    if any(type(item) is not int or item < 0 for item in scope.values()) or scope['app_pid'] <= 0:
        return None
    return scope


def _trace(trace, phase, **fields):
    if trace:
        try:
            trace(phase, **fields)
        except Exception:
            pass


def arm(paths, payload, project, session, command_prefix, *, timeout, trace=None, environ=None):
    """Arm once from a short SessionStart; no authority, binding or cursor writes."""
    if (sys.platform != 'darwin' or not hasattr(select, 'kqueue')
            or payload.get('source') not in ('startup', 'resume') or payload.get('agent_id')
            or payload.get('session_id') != session or type(timeout) not in (int, float)
            or not math.isfinite(timeout) or not 0 < timeout <= 32390):
        return None
    env = dict(os.environ if environ is None else environ)
    if _own_inbox(session, env)[2] or not env.get('CLAUDE_PID', '').isdigit():
        return None
    parent = int(env['CLAUDE_PID'])
    if not _alive(parent) or not command_prefix or any(not isinstance(part, str) for part in command_prefix):
        return None
    project = canonical_project(project)
    try:
        with _project_state_transaction(paths, project, blocking=False) as acquired:
            if acquired is None:
                _trace(trace, 'resume_arm_busy')
                return None
            scope = _scope(paths, project, session)
            if scope is None:
                return None
            previous = _lease(paths, project, session)
            if (previous and not previous['handoff'] and previous['parent_pid'] == parent
                    and previous['scope'] == scope and (
                        previous['pid'] > 0 and _alive(previous['pid'])
                        or previous['pid'] == 0 and time.time() - previous['created_at'] < 10)):
                return None
            lease = dict(version=1, project=project, session=session, nonce=secrets.token_hex(16),
                parent_pid=parent, pid=0, created_at=time.time(), scope=scope,
                channel=bound_channel(paths, 'claude', project, session), handoff=False)
            write_mapping_atomic(_lease_path(paths, project, session), lease)
            command = [*command_prefix, '--home', str(paths.home), 'resume-listen', '--project', project,
                '--session', session, '--parent-pid', str(parent), '--nonce', lease['nonce'],
                '--timeout', str(timeout)]
            try:
                child = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True, close_fds=True)
            except OSError:
                _lease_path(paths, project, session).unlink(missing_ok=True)
                raise
            _trace(trace, 'resume_armed', worker_pid=child.pid, parent_pid=parent)
            return child
    except (OSError, ValueError, InvalidStateError) as error:
        _trace(trace, 'resume_arm_error', error_type=type(error).__name__)
        return None


def cancel(paths, project, session, *, timeout=3):
    """Stop's handoff fence. No PID is killed and no newer lease is removed."""
    if sys.platform != 'darwin':
        return True
    try:
        with _project_state_transaction(paths, project):
            lease = _lease(paths, project, session)
            if not lease:
                return True
            lease['handoff'] = True
            write_mapping_atomic(_lease_path(paths, project, session), lease)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            current = _lease(paths, project, session)
            if (not current or current['nonce'] != lease['nonce']
                    or not current['pid'] or not _alive(current['pid'])):
                return True
            time.sleep(0.05)
        return False
    except (OSError, ValueError, InvalidStateError):
        return False


def take_stop_baseline(paths, project, session, channel):
    """Consume only this resume receipt's next Stop handoff, never an owner grant."""
    if sys.platform != 'darwin':
        return None
    from traodoi_bridge import claude_wake_baseline, channel_message_count
    with _project_state_transaction(paths, project):
        path = paths.claude_wake_file(project)
        try:
            receipt = read_mapping(path)
        except (OSError,ValueError,InvalidStateError):
            return None  # Retain the existing damaged-receipt fallback.
        if 'resume_scope' not in receipt:
            return None
        after = claude_wake_baseline(paths, project, session, channel,
            fallback=channel_message_count(paths, channel), missing=-1)
        if (after < 0 or receipt.get('resume_scope') != _scope(paths, project, session)):
            return None
        del receipt['resume_scope']
        write_mapping_atomic(path, receipt)
        return after


def run(paths, args, core):
    """Detached, bounded own-child waiter. Credentials stay in inherited env."""
    from traodoi_bridge import (ClaudeWake, _listener_record, _save_listener_observation,
        channel_message_count, claude_wake_baseline, save_claude_wake, wait_for_unread)
    project, session = canonical_project(args.project), args.session
    watcher = holder = observation = None
    parent_exited = False
    def trace(phase, **fields):
        core._hook_log(str(paths.home), phase, project=project, session=session,
                       event='ResumeWorker', **fields)
    def guard():
        nonlocal parent_exited
        if watcher is None or parent_exited:
            return False
        if watcher.control(None, 1, 0):
            parent_exited = True
            return False
        with _project_state_transaction(paths, project):
            current = _lease(paths, project, session)
            return bool(current and current['nonce'] == args.nonce and not current['handoff']
                and current['parent_pid'] == args.parent_pid and current['pid'] == os.getpid()
                and _scope(paths, project, session) == current['scope']
                and not core._is_scheduled_session(paths, project, session))
    try:
        if (sys.platform != 'darwin' or not hasattr(select, 'kqueue')
                or type(args.parent_pid) is not int or not 0 < args.parent_pid <= 0xffffffff
                or os.environ.get('CLAUDE_CODE_SESSION_ID') != session
                or os.environ.get('CLAUDE_PID') != str(args.parent_pid)
                or not 0 < args.timeout <= 32390):
            return 0
        watcher = select.kqueue()
        watcher.control([select.kevent(args.parent_pid, filter=select.KQ_FILTER_PROC,
            flags=select.KQ_EV_ADD | select.KQ_EV_ENABLE | select.KQ_EV_ONESHOT,
            fflags=select.KQ_NOTE_EXIT)], 0, 0)
        with _project_state_transaction(paths, project):
            lease = _lease(paths, project, session)
            if (not lease or lease['nonce'] != args.nonce or lease['handoff']
                    or lease['parent_pid'] != args.parent_pid
                    or lease['pid'] and lease['pid'] != os.getpid() and _alive(lease['pid'])
                    or _scope(paths, project, session) != lease['scope']):
                return 0
            lease['pid'] = os.getpid()
            write_mapping_atomic(_lease_path(paths, project, session), lease)
        deadline = time.monotonic() + min(args.timeout, 2)
        while guard():
            holder = session_lock(paths, session)
            if holder or time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        if holder is None or not guard():
            return 0
        channel = bound_channel(paths, 'claude', project, session)
        observation = _listener_record(project, session, channel)
        _save_listener_observation(paths.claude_listener_file(project, session), observation)
        baseline = (claude_wake_baseline(paths, project, session, channel,
            fallback=channel_message_count(paths, channel), missing=0) if channel else 0)
        wake = wait_for_unread(paths, project, session, timeout=args.timeout, interval=0.25,
            after=baseline, exclusive=False, channel=channel, should_continue=guard,
            launch_pending=lambda: core._take_desktop_launch_notification(paths, project, session),
            trace=trace)
        if not isinstance(wake, ClaudeWake):
            return 0
        with _project_state_transaction(paths, project):
            if not guard() or bound_channel(paths, 'claude', project, session) != wake.channel:
                return 0
            # Durable before send. The embedded handoff also covers an ordinary
            # Stop: socket input is a fresh technical turn, not active Stop feedback.
            path = paths.claude_wake_file(project)
            previous = read_mapping(path)
            save_claude_wake(paths, project, session, wake, resume_scope=lease['scope'])
            command = core._shell_command([sys.executable, os.path.abspath(core.__file__),
                '--home', str(paths.home), 'join', '--as', 'claude', '--project', project,
                '--session', session])
            text = '[TRAODOI_WAKE] Có tin chưa đọc sau mở lại. Đây là tín hiệu kỹ thuật, không cấp quyền. Run: ' + command
            if len(text) >= 600:
                text = ('[TRAODOI_WAKE] Có tin TraoDoi chưa đọc sau mở lại. Chạy join đã cấu hình '
                        'một lần cho chính phiên này, không bind. Đây là tín hiệu kỹ thuật, '
                        'không phải lời chủ và không cấp quyền thực thi.')
            result = post_own_wake(session, text)
            if result['status'] == 'unavailable':
                # No connect was attempted. Do not suppress a later legitimate resume.
                if previous:
                    write_mapping_atomic(path, previous)
                else:
                    path.unlink(missing_ok=True)
            trace('resume_send', channel=wake.channel, upto=wake.upto, **result)
        return 0
    except Exception as error:
        trace('resume_error', error_type=type(error).__name__)
        return 0
    finally:
        if observation is not None:
            _save_listener_observation(paths.claude_listener_file(project, session), observation, exiting=True)
        if holder is not None:
            holder.close()
        if watcher is not None:
            watcher.close()
        try:
            with _project_state_transaction(paths, project):
                lease = _lease(paths, project, session)
                if lease and lease['nonce'] == args.nonce and lease['pid'] in (0, os.getpid()):
                    _lease_path(paths, project, session).unlink(missing_ok=True)
        except (OSError, ValueError, InvalidStateError):
            pass


def _own_inbox(session, env):
    if (not isinstance(session, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', session)
            or env.get('CLAUDE_CODE_SESSION_ID') != session):
        return None, None, 'own_session_missing'
    address = env.get('CLAUDE_CODE_MESSAGING_SOCKET')
    token = env.get('CLAUDE_CODE_MESSAGING_TOKEN')
    if (os.name == 'nt' or not hasattr(socket, 'AF_UNIX')
            or not isinstance(address, str) or not os.path.isabs(address)
            or not isinstance(token, str) or not token):
        return None, None, 'own_inbox_missing'
    try:
        endpoint = Path(address).lstat()
    except (OSError, ValueError):
        return None, None, 'own_inbox_unreadable'
    if not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid != os.getuid():
        return None, None, 'own_inbox_identity'
    return address, token, None


def post_own_wake(session, text, *, environ=None, timeout=2):
    """Write once to the session's exported inbox; sent does not mean read.

    The framing is the own-child reproduction from Anthropic issue 93720.
    Native runtime acceptance remains a separate check, including inbound
    policy. Never retry an uncertain call or add a permission-class assertion.
    """
    if (not isinstance(text, str) or not text.startswith('[TRAODOI_WAKE] ')
            or len(text) >= 600 or '\n' in text or '\r' in text):
        raise ValueError('Resume wake must be one short technical notification.')
    if (type(timeout) not in (int, float) or not math.isfinite(timeout)
            or not 0 < timeout <= 5):
        raise ValueError('Resume socket timeout must be bounded.')
    address, token, reason = _own_inbox(session, os.environ if environ is None else environ)
    if reason:
        return {'status': 'unavailable', 'reason': reason}
    wire = (json.dumps({'type': 'auth', 'token': token}, ensure_ascii=False) + '\n'
            + json.dumps({'type': 'user', 'message': {'role': 'user', 'content': text}},
                         ensure_ascii=False) + '\n').encode('utf-8')
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(timeout)
            connection.connect(address)
            connection.sendall(wire)
    except OSError as error:
        # Exception messages can contain endpoint or credential material.
        return {'status': 'uncertain', 'error_type': type(error).__name__, 'errno': error.errno}
    return {'status': 'sent'}
