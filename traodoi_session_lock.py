"""Per-project, per-agent session lock (Option A extension, strictly machine-local).

Keeps legacy schemas (``bindings.json``, ``apps/<hash>.json``,
``antigravity_bindings/<hash>.json``) byte-identical so older 4.0.9–4.2.2 readers
keep functioning unchanged. All mutations execute under
``_project_state_transaction(paths, canonical)`` and fail closed on corrupted lock
files so a disk error can never silently unlock and allow session hijacking.
"""
from __future__ import annotations

import math
import os
import re
import secrets
import time
from pathlib import Path

from traodoi_agents import AGENT_DISPLAY, AI_AGENTS
from traodoi_bridge import (
    InvalidStateError,
    RuntimePaths,
    _app_live,
    _project,
    _project_state_transaction,
    _read_antigravity_binding,
    _read_app,
    _read_bindings,
    _remember_binding,
    _write_antigravity_binding,
    _write_app_file,
    canonical_project,
    read_mapping,
    write_mapping_atomic,
)

_LOCK_FILE_FIELDS = {
    'version',
    'project',
    'lock_revision',
    'locks',
    'pending_capture',
    'pending_context',
    'updated_at',
}
_LOCK_ENTRY_FIELDS = {'session', 'locked_at', 'label'}
_CAPTURE_FIELDS = {'agent', 'nonce', 'started_at', 'started_ns', 'expires_at'}
_CONTEXT_FIELDS = {'session', 'binding_revision', 'created_at'}
_NONCE_RE = re.compile(r'^[0-9a-f]{32}$')

DEFAULT_CAPTURE_TIMEOUT = 90.0
MIN_CAPTURE_TIMEOUT = 15.0
MAX_CAPTURE_TIMEOUT = 300.0


def _now_ts(now=None) -> float:
    value = time.time() if now is None else float(now)
    if not math.isfinite(value):
        raise ValueError('Mốc thời gian không hợp lệ.')
    return value


def _valid_session_id(value) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and len(value) <= 256
        and value.strip() == value
        and not any(ord(ch) < 32 for ch in value)
    )


def _clean_label(value) -> str:
    if not isinstance(value, str):
        return ''
    text = ' '.join(value.split())
    return text[:200]


def short_session_id(session: str | None) -> str:
    if not isinstance(session, str) or not session:
        return ''
    return f'...{session[-8:]}' if len(session) > 10 else session


def session_lock_file(paths: RuntimePaths, project) -> Path:
    canonical = str(_project(project))
    if hasattr(paths, 'session_lock_file'):
        return paths.session_lock_file(canonical)
    import hashlib
    key = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
    return paths.home / 'session_locks' / f'{key}.json'


def _empty_state(canonical: str) -> dict:
    return {
        'version': 1,
        'project': canonical,
        'lock_revision': 0,
        'locks': {},
        'pending_capture': None,
        'pending_context': {},
        'updated_at': 0.0,
    }


def _validate_state(data, canonical: str, path: Path) -> dict:
    if not isinstance(data, dict):
        raise InvalidStateError(f'Invalid session lock file: {path}')
    if (
        set(data) != _LOCK_FILE_FIELDS
        or data.get('version') != 1
        or isinstance(data.get('version'), bool)
        or not isinstance(data.get('project'), str)
        or str(_project(data.get('project'))) != canonical
        or type(data.get('lock_revision')) is not int
        or data['lock_revision'] < 0
        or isinstance(data.get('updated_at'), bool)
        or not isinstance(data.get('updated_at'), (int, float))
        or not math.isfinite(data['updated_at'])
    ):
        raise InvalidStateError(f'Invalid session lock schema: {path}')

    raw_locks = data.get('locks')
    if not isinstance(raw_locks, dict):
        raise InvalidStateError(f'Invalid session locks mapping: {path}')
    locks: dict[str, dict] = {}
    for agent, entry in raw_locks.items():
        if (
            agent not in AI_AGENTS
            or not isinstance(entry, dict)
            or set(entry) != _LOCK_ENTRY_FIELDS
            or not _valid_session_id(entry.get('session'))
            or isinstance(entry.get('locked_at'), bool)
            or not isinstance(entry.get('locked_at'), (int, float))
            or not math.isfinite(entry['locked_at'])
            or not isinstance(entry.get('label'), str)
            or len(entry['label']) > 200
        ):
            raise InvalidStateError(f'Invalid session lock entry for {agent!r}: {path}')
        locks[agent] = {
            'session': entry['session'],
            'locked_at': float(entry['locked_at']),
            'label': entry['label'],
        }

    raw_capture = data.get('pending_capture')
    capture = None
    if raw_capture is not None:
        if (
            not isinstance(raw_capture, dict)
            or set(raw_capture) != _CAPTURE_FIELDS
            or raw_capture.get('agent') not in AI_AGENTS
            or not isinstance(raw_capture.get('nonce'), str)
            or not _NONCE_RE.fullmatch(raw_capture['nonce'])
            or isinstance(raw_capture.get('started_at'), bool)
            or not isinstance(raw_capture.get('started_at'), (int, float))
            or not math.isfinite(raw_capture['started_at'])
            or type(raw_capture.get('started_ns')) is not int
            or raw_capture['started_ns'] <= 0
            or isinstance(raw_capture.get('expires_at'), bool)
            or not isinstance(raw_capture.get('expires_at'), (int, float))
            or not math.isfinite(raw_capture['expires_at'])
            or raw_capture['expires_at'] <= raw_capture['started_at']
        ):
            raise InvalidStateError(f'Invalid pending_capture in session lock: {path}')
        capture = dict(raw_capture)

    raw_ctx = data.get('pending_context')
    pending_context: dict[str, dict] = {}
    if not isinstance(raw_ctx, dict):
        raise InvalidStateError(f'Invalid pending_context in session lock: {path}')
    for agent, item in raw_ctx.items():
        if (
            agent not in AI_AGENTS
            or not isinstance(item, dict)
            or set(item) != _CONTEXT_FIELDS
            or not _valid_session_id(item.get('session'))
            or type(item.get('binding_revision')) is not int
            or item['binding_revision'] < 0
            or isinstance(item.get('created_at'), bool)
            or not isinstance(item.get('created_at'), (int, float))
            or not math.isfinite(item['created_at'])
        ):
            raise InvalidStateError(f'Invalid pending_context entry for {agent!r}: {path}')
        pending_context[agent] = {
            'session': item['session'],
            'binding_revision': item['binding_revision'],
            'created_at': float(item['created_at']),
        }

    return {
        'version': 1,
        'project': canonical,
        'lock_revision': data['lock_revision'],
        'locks': locks,
        'pending_capture': capture,
        'pending_context': pending_context,
        'updated_at': float(data['updated_at']),
    }


def read_session_locks(paths: RuntimePaths, project) -> dict:
    """Read validated per-project session lock state. Fail closed on corruption."""
    canonical = str(_project(project))
    path = session_lock_file(paths, canonical)
    if not path.exists():
        return _empty_state(canonical)
    try:
        data = read_mapping(path)
    except InvalidStateError:
        raise
    except (OSError, ValueError) as exc:
        raise InvalidStateError(f'Cannot read session lock file: {path}') from exc
    if not data:
        raise InvalidStateError(f'Empty/corrupted session lock file: {path}')
    return _validate_state(data, canonical, path)


def _write_state(paths: RuntimePaths, canonical: str, state: dict, *, now=None) -> dict:
    stamp = _now_ts(now)
    capture = state.get('pending_capture')
    if isinstance(capture, dict) and stamp >= capture['expires_at']:
        capture = None
    payload = {
        'version': 1,
        'project': canonical,
        'lock_revision': int(state['lock_revision']),
        'locks': state.get('locks') or {},
        'pending_capture': capture,
        'pending_context': state.get('pending_context') or {},
        'updated_at': stamp,
    }
    path = session_lock_file(paths, canonical)
    _validate_state(payload, canonical, path)
    write_mapping_atomic(path, payload)
    return payload


def locked_entry(paths: RuntimePaths, project, agent: str) -> dict | None:
    if agent not in AI_AGENTS:
        return None
    state = read_session_locks(paths, project)
    entry = state['locks'].get(agent)
    return dict(entry) if entry else None


def locked_session(paths: RuntimePaths, project, agent: str) -> str | None:
    entry = locked_entry(paths, project, agent)
    return entry['session'] if entry else None


def active_capture(paths: RuntimePaths, project, *, agent: str | None = None, now=None) -> dict | None:
    state = read_session_locks(paths, project)
    capture = state.get('pending_capture')
    if not isinstance(capture, dict):
        return None
    stamp = _now_ts(now)
    if stamp >= capture['expires_at']:
        return None
    if agent is not None and capture['agent'] != agent:
        return None
    return dict(capture)


def is_bind_blocked_by_lock(
    paths: RuntimePaths,
    project,
    agent: str,
    session: str,
    *,
    now=None,
    submitted_ns: int | None = None,
    allow_capture: bool = False,
) -> tuple[bool, str | None]:
    """Check whether ``(project, agent, session)`` may bind.

    Returns ``(blocked, detail)``:
    - ``(False, 'capture')`` when an active Capture-then-Lock matches this turn.
    - ``(False, None)`` when unlocked or ``session`` equals the locked session.
    - ``(True, locked_sid)`` when blocked by a lock on another session.
    """
    if agent not in AI_AGENTS or not _valid_session_id(session):
        return False, None
    state = read_session_locks(paths, project)
    stamp = _now_ts(now)
    capture = state.get('pending_capture')
    if (
        allow_capture
        and isinstance(capture, dict)
        and capture['agent'] == agent
        and stamp < capture['expires_at']
    ):
        # For hooks with verified human turn timestamps (Claude / Antigravity),
        # reject turns submitted BEFORE Capture was armed so delayed hooks cannot hijack.
        # Antigravity transcripts record whole-second ISO timestamps (subsecond truncated
        # to 0), so compare against the whole-second floor of started_ns for Antigravity.
        min_ns = capture['started_ns']
        if agent == 'antigravity':
            min_ns = (min_ns // 1_000_000_000) * 1_000_000_000
        if submitted_ns is None or (type(submitted_ns) is int and submitted_ns >= min_ns):
            return False, 'capture'
    entry = state['locks'].get(agent)
    if entry is None:
        return False, None
    if entry['session'] == session:
        return False, None
    return True, entry['session']


def _write_manual_handover_fence(paths: RuntimePaths, canonical: str, agent: str, session: str | None) -> None:
    """Fence older delayed Claude/Antigravity hooks from hijacking after an owner lock/unlock/switch."""
    if not session:
        return
    if agent == 'claude':
        handover_file = paths.home / 'prompt_handovers' / paths.app_file(canonical).name
        write_mapping_atomic(
            handover_file,
            {'session': session, 'submitted_ns': time.time_ns(), 'kind': 'manual'},
        )
    elif agent == 'antigravity':
        write_mapping_atomic(
            paths.antigravity_handover_file(canonical),
            {'session': session, 'submitted_ns': time.time_ns(), 'kind': 'manual', 'turn_id': None},
        )


def _current_bound_session(paths: RuntimePaths, canonical: str, agent: str, app: dict | None = None) -> str | None:
    state = _read_app(paths, canonical) if app is None else app
    if state:
        return state.get(f'{agent}_session')
    if agent == 'antigravity':
        ext = _read_antigravity_binding(paths, canonical)
        return ext.get('antigravity_session')
    remembered = _read_bindings(paths)['projects'].get(canonical, {})
    return remembered.get(f'{agent}_session')


def _ensure_not_audit_recipient(paths: RuntimePaths, canonical: str, agent: str, session: str, *, core=None) -> None:
    if core is None:
        import traodoi as core_mod
        core = core_mod
    try:
        from traodoi_audit_dispatch import AuditDispatcher
        if AuditDispatcher(paths, core=core).route(canonical, agent, session):
            raise ValueError(
                'Không thể khóa phiên phụ Rà độc lập (audit) làm phiên nhận tin chính.'
            )
    except ValueError:
        raise
    except (InvalidStateError, OSError, KeyError, TypeError):
        # Fail closed when audit state is unreadable while explicitly attempting to pin.
        raise ValueError('Không xác minh được trạng thái rà độc lập cho phiên này; chưa khóa để đảm bảo an toàn.')

    if agent == 'claude' and hasattr(core, '_audit_recipient_state'):
        state = core._audit_recipient_state(paths, canonical, session)
        if state:
            raise ValueError(
                'Không thể khóa phiên phụ Rà độc lập Claude làm phiên nhận tin chính.'
            )


def _auto_label_for_session(paths: RuntimePaths, canonical: str, agent: str, session: str) -> str:
    try:
        from traodoi_sessions import lookup_session_info
        info = lookup_session_info(canonical, agent, session, paths=paths)
        if info and info.get('title'):
            return _clean_label(info['title'])
    except Exception:
        pass
    return ''


def lock_agent_session(
    paths: RuntimePaths,
    project,
    agent: str,
    session: str | None = None,
    *,
    label: str | None = None,
    now=None,
    allow_switch: bool = True,
    core=None,
) -> dict:
    """Lock ``agent`` for ``project`` to ``session`` (or current bound session if None).

    If ``session`` differs from the currently bound session (and ``allow_switch=True``),
    atomically switches the binding, bumps revision, fences delayed hooks, and schedules
    a one-shot full bounded context delivery on the new session's first ``join``.
    """
    if agent not in AI_AGENTS:
        raise ValueError(f'Mô hình không hợp lệ: {agent!r}. Chọn claude, codex hoặc antigravity.')
    canonical = str(_project(project))
    stamp = _now_ts(now)
    from traodoi_launch import binding_reserved

    # Resolve display label outside the project lock so hook transactions never stall on SQLite/disk scans.
    pre_label = _clean_label(label) if label is not None else ''
    if not pre_label:
        try:
            probe_sid = session if session is not None else _current_bound_session(paths, canonical, agent)
            if probe_sid and _valid_session_id(probe_sid):
                pre_label = _auto_label_for_session(paths, canonical, agent, probe_sid)
        except (InvalidStateError, OSError, ValueError):
            pre_label = ''

    with _project_state_transaction(paths, canonical):
        if binding_reserved(paths, canonical):
            raise ValueError('Đang mở phiên mới cho dự án; hãy hoàn tất hoặc hủy trước khi khóa/đổi phiên.')
        app = _read_app(paths, canonical)
        current_bound = _current_bound_session(paths, canonical, agent, app=app)
        target = current_bound if session is None else session
        if not target:
            raise ValueError(
                f'{AGENT_DISPLAY[agent]} hiện chưa có phiên đang nối để khóa. '
                'Hãy chọn phiên từ danh sách hoặc dùng "Bắt phiên bằng chat".'
            )
        if not _valid_session_id(target):
            raise ValueError('Định danh phiên (session ID) không hợp lệ.')

        # Prevent assigning the same session ID to two different agents in one project.
        for other_agent in AI_AGENTS:
            if other_agent == agent:
                continue
            other_sid = _current_bound_session(paths, canonical, other_agent, app=app)
            if other_sid and other_sid == target:
                raise ValueError(
                    f'Phiên {short_session_id(target)} đang được gắn cho {AGENT_DISPLAY[other_agent]}; '
                    'không thể gán trùng hai mô hình.'
                )

        _ensure_not_audit_recipient(paths, canonical, agent, target, core=core)

        switched = target != current_bound
        if switched and not allow_switch:
            raise ValueError(
                f'{AGENT_DISPLAY[agent]} đang nối phiên khác; bật allow_switch để chuyển phiên khi khóa.'
            )

        lock_state = read_session_locks(paths, canonical)
        clean_lbl = pre_label
        if not clean_lbl:
            existing_entry = lock_state['locks'].get(agent)
            if existing_entry and existing_entry['session'] == target and existing_entry.get('label'):
                clean_lbl = existing_entry['label']

        new_rev = app.get('binding_revision', 0) if app else 0
        if switched:
            session_field = f'{agent}_session'
            bindings = _read_bindings(paths)['projects'].get(canonical, {})
            next_claude = app.get('claude_session', bindings.get('claude_session')) if app else bindings.get('claude_session')
            next_codex = app.get('codex_session', bindings.get('codex_session')) if app else bindings.get('codex_session')
            if agent == 'claude':
                next_claude = target
            elif agent == 'codex':
                next_codex = target
            elif agent == 'antigravity':
                prev_agy_rev = (
                    app.get('antigravity_binding_revision', 0)
                    if app and 'antigravity_binding_revision' in app
                    else _read_antigravity_binding(paths, canonical).get('antigravity_binding_revision', 0)
                )
                _write_antigravity_binding(paths, canonical, target, prev_agy_rev + 1, now=stamp)

            _remember_binding(paths, canonical, next_claude, next_codex, select=False)
            if app:
                new_rev = app.get('binding_revision', 0) + 1
                updated_app = dict(app)
                updated_app['project'] = canonical
                updated_app[session_field] = target
                updated_app['binding_revision'] = new_rev
                _write_app_file(paths, canonical, updated_app)

            _write_manual_handover_fence(paths, canonical, agent, target)
            lock_state['pending_context'][agent] = {
                'session': target,
                'binding_revision': new_rev,
                'created_at': stamp,
            }
        else:
            # Even when locking the already-bound session, fence stale delayed hooks from other chats.
            _write_manual_handover_fence(paths, canonical, agent, target)

        lock_state['locks'][agent] = {
            'session': target,
            'locked_at': stamp,
            'label': clean_lbl,
        }
        if isinstance(lock_state.get('pending_capture'), dict) and lock_state['pending_capture']['agent'] == agent:
            lock_state['pending_capture'] = None
        lock_state['lock_revision'] += 1
        persisted = _write_state(paths, canonical, lock_state, now=stamp)

    return {
        'agent': agent,
        'session': target,
        'previous_session': current_bound,
        'switched': switched,
        'label': clean_lbl,
        'state': persisted,
    }


def unlock_agent_session(paths: RuntimePaths, project, agent: str, *, now=None) -> dict:
    """Unlock ``agent`` for ``project`` without clearing its currently bound session."""
    if agent not in AI_AGENTS:
        raise ValueError(f'Mô hình không hợp lệ: {agent!r}.')
    canonical = str(_project(project))
    stamp = _now_ts(now)
    from traodoi_launch import binding_reserved

    with _project_state_transaction(paths, canonical):
        if binding_reserved(paths, canonical):
            raise ValueError('Đang mở phiên mới cho dự án; hãy hoàn tất hoặc hủy trước khi mở khóa.')
        lock_state = read_session_locks(paths, canonical)
        prev_entry = lock_state['locks'].pop(agent, None)
        cancelled_capture = False
        if isinstance(lock_state.get('pending_capture'), dict) and lock_state['pending_capture']['agent'] == agent:
            lock_state['pending_capture'] = None
            cancelled_capture = True

        # Fence delayed hooks fired while locked so unlocking never lets an old side-chat turn hijack.
        current_bound = _current_bound_session(paths, canonical, agent)
        _write_manual_handover_fence(paths, canonical, agent, current_bound)

        if prev_entry is not None or cancelled_capture:
            lock_state['lock_revision'] += 1
            persisted = _write_state(paths, canonical, lock_state, now=stamp)
        else:
            persisted = lock_state

    return {
        'agent': agent,
        'was_locked': prev_entry is not None,
        'previous_locked_session': prev_entry['session'] if prev_entry else None,
        'current_session': current_bound,
        'state': persisted,
    }


def start_capture(
    paths: RuntimePaths,
    project,
    agent: str,
    *,
    timeout: float = DEFAULT_CAPTURE_TIMEOUT,
    now=None,
) -> dict:
    """Arm one-shot Capture-then-Lock mode for ``agent`` (default 90s TTL)."""
    if agent not in AI_AGENTS:
        raise ValueError(f'Mô hình không hợp lệ: {agent!r}.')
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or not MIN_CAPTURE_TIMEOUT <= float(timeout) <= MAX_CAPTURE_TIMEOUT
    ):
        raise ValueError(f'Thời gian bắt phiên phải từ {int(MIN_CAPTURE_TIMEOUT)} đến {int(MAX_CAPTURE_TIMEOUT)} giây.')
    canonical = str(_project(project))
    stamp = _now_ts(now)
    from traodoi_launch import binding_reserved

    with _project_state_transaction(paths, canonical):
        if binding_reserved(paths, canonical):
            raise ValueError('Đang mở phiên mới cho dự án; hãy hoàn tất hoặc hủy trước khi bắt phiên.')
        app = _read_app(paths, canonical)
        if not _app_live(app, stamp):
            raise ValueError('Cửa sổ TraoDoi của dự án chưa sẵn sàng; hãy mở cửa sổ dự án trước khi bắt phiên.')
        lock_state = read_session_locks(paths, canonical)
        capture = {
            'agent': agent,
            'nonce': secrets.token_hex(16),
            'started_at': stamp,
            'started_ns': time.time_ns(),
            'expires_at': stamp + float(timeout),
        }
        lock_state['pending_capture'] = capture
        lock_state['lock_revision'] += 1
        _write_state(paths, canonical, lock_state, now=stamp)
    return dict(capture)


def cancel_capture(paths: RuntimePaths, project, *, agent: str | None = None, now=None) -> bool:
    canonical = str(_project(project))
    stamp = _now_ts(now)
    with _project_state_transaction(paths, canonical):
        lock_state = read_session_locks(paths, canonical)
        cap = lock_state.get('pending_capture')
        if not isinstance(cap, dict):
            return False
        if agent is not None and cap['agent'] != agent:
            return False
        lock_state['pending_capture'] = None
        lock_state['lock_revision'] += 1
        _write_state(paths, canonical, lock_state, now=stamp)
        return True


def complete_capture_locked(
    paths: RuntimePaths,
    canonical: str,
    agent: str,
    session: str,
    *,
    label: str | None = None,
    now=None,
) -> dict | None:
    """Atomically finalize Capture-then-Lock. Caller MUST already hold project transaction."""
    lock_state = read_session_locks(paths, canonical)
    stamp = _now_ts(now)
    cap = lock_state.get('pending_capture')
    if not isinstance(cap, dict) or cap['agent'] != agent or stamp >= cap['expires_at']:
        return None
    clean_lbl = _clean_label(label) if label is not None else ''
    lock_state['locks'][agent] = {
        'session': session,
        'locked_at': stamp,
        'label': clean_lbl,
    }
    lock_state['pending_capture'] = None
    lock_state['lock_revision'] += 1
    return _write_state(paths, canonical, lock_state, now=stamp)


def needs_pending_context(paths: RuntimePaths, project, agent: str, session: str) -> int | None:
    """Return binding_revision if ``session`` was manually switched-to and still needs initial full history."""
    if agent not in AI_AGENTS or not _valid_session_id(session):
        return None
    canonical = str(_project(project))
    try:
        lock_state = read_session_locks(paths, canonical)
    except (InvalidStateError, OSError, ValueError):
        return None
    item = lock_state['pending_context'].get(agent)
    if not isinstance(item, dict) or item.get('session') != session:
        return None
    app = _read_app(paths, canonical)
    if not app or app.get(f'{agent}_session') != session:
        return None
    if app.get('binding_revision', 0) != item.get('binding_revision'):
        return None
    return item['binding_revision']


def clear_pending_context(
    paths: RuntimePaths,
    project,
    agent: str,
    session: str,
    binding_revision: int,
    *,
    now=None,
) -> bool:
    canonical = str(_project(project))
    stamp = _now_ts(now)
    with _project_state_transaction(paths, canonical):
        lock_state = read_session_locks(paths, canonical)
        item = lock_state['pending_context'].get(agent)
        if not isinstance(item, dict):
            return False
        if item.get('session') != session or item.get('binding_revision') != binding_revision:
            return False
        lock_state['pending_context'].pop(agent, None)
        _write_state(paths, canonical, lock_state, now=stamp)
        return True


def check_launch_allowed(paths: RuntimePaths, project, agents) -> None:
    """Block New-Work fresh session launches for any agent currently session-locked."""
    canonical = str(_project(project))
    state = read_session_locks(paths, canonical)
    locks = state.get('locks') or {}
    blocked = []
    for agent in agents or ():
        entry = locks.get(agent)
        if entry:
            name = AGENT_DISPLAY.get(agent, agent)
            hint = entry.get('label') or short_session_id(entry['session'])
            blocked.append(f'{name} ({hint})')
    if blocked:
        joined = ', '.join(blocked)
        raise ValueError(
            f'Không thể mở phiên mới vì đang KHÓA phiên cho: {joined}. '
            'Hãy chọn "Phiên hiện tại" hoặc mở khóa phiên trước khi tạo phiên mới.'
        )


def verify_codex_capture_turn(paths: RuntimePaths, project, session: str, capture: dict) -> bool:
    """Verify a Codex capture turn is fresh and human when native Codex transcript is available."""
    started_at = float(capture['started_at'])
    # When running inside real Codex (CODEX_THREAD_ID matches), require a verified human turn
    # strictly after Capture was started (with small 2s clock tolerance) if rollout exists.
    if os.environ.get('CODEX_THREAD_ID') == session:
        try:
            from datetime import datetime
            from traodoi_prompt import codex_owner_turn
            turn = codex_owner_turn(project, session, paths=paths)
            if turn and isinstance(turn.get('at'), str):
                turn_ts = datetime.fromisoformat(turn['at']).timestamp()
                return turn_ts >= started_at - 2.0
            # Check whether a native rollout file exists: if it does and codex_owner_turn returned None,
            # the latest turn was likely a background wake or non-user thread -> refuse capture.
            home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
            candidates = list((home / 'sessions').glob('*/*/*/rollout-*' + session + '.jsonl'))
            if candidates:
                return False
        except Exception:
            return False
    return True


def reset_corrupted_session_locks(paths: RuntimePaths, project) -> Path | None:
    """Owner recovery: archive an unreadable lock file so the project can unlock cleanly."""
    canonical = str(_project(project))
    with _project_state_transaction(paths, canonical):
        path = session_lock_file(paths, canonical)
        if not path.exists():
            return None
        backup = path.with_name(f'{path.name}.corrupt.{int(time.time())}')
        path.replace(backup)
        return backup


def update_lock_label_if_empty(
    paths: RuntimePaths,
    project,
    agent: str,
    session: str,
    *,
    label: str | None = None,
    now=None,
) -> str:
    """Populate cached display label outside hot hook locks (e.g. right after Capture-then-Lock)."""
    if agent not in AI_AGENTS or not _valid_session_id(session):
        return ''
    canonical = str(_project(project))
    resolved = _clean_label(label) if label is not None else _auto_label_for_session(paths, canonical, agent, session)
    if not resolved:
        return ''
    stamp = _now_ts(now)
    try:
        with _project_state_transaction(paths, canonical):
            lock_state = read_session_locks(paths, canonical)
            entry = lock_state['locks'].get(agent)
            if not entry or entry['session'] != session or entry.get('label'):
                return entry.get('label', '') if entry else ''
            entry['label'] = resolved
            _write_state(paths, canonical, lock_state, now=stamp)
            return resolved
    except (InvalidStateError, OSError, ValueError):
        return ''


def format_lock_summary_tag(
    paths: RuntimePaths,
    project,
    agent: str,
    *,
    max_label: int = 24,
    lock_state: dict | None = None,
) -> str:
    """Short display prefix for GUI status bar and Telegram /status (read-only)."""
    try:
        if lock_state is not None:
            entry = (lock_state.get('locks') or {}).get(agent)
        else:
            entry = locked_entry(paths, project, agent)
    except (InvalidStateError, OSError, ValueError):
        return '🔒 [LỖI KHÓA] '
    if not entry:
        return ''
    label = (entry.get('label') or '').strip()
    if label:
        short = label if len(label) <= max_label else label[: max_label - 1].rstrip() + '…'
        return f'🔒[{short}] '
    return f'🔒[{short_session_id(entry["session"])}] '
