"""Classify a Claude prompt by its local transcript envelope, never its text."""
import json
from contextlib import contextmanager
import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
import time

from traodoi_bridge import (InvalidStateError, _read_app, canonical_project, read_mapping,
                            resolve_claude_hook_project, session_lock, session_project,
                            write_mapping_atomic)
from traodoi_launch_native import claude_desktop_input_text


def _background_prompt(content):
    text=claude_desktop_input_text(content)
    return isinstance(text,str) and text.lstrip().startswith(
        ('<scheduled-task ', '<task-notification>', '[TRAODOI_WAKE]'))


def codex_owner_turn(project, session, *, paths=None):
    """Read the latest native user envelope, never a claimed turn in channel text.

    Missing/ambiguous transcripts, background turns and child sessions grant
    nothing. Only identities are returned; prompt contents are never persisted.
    """
    if (os.environ.get('CODEX_THREAD_ID') != session
            or not isinstance(session, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', session)):
        return None
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    candidates = list((home / 'sessions').glob('*/*/*/rollout-*' + session + '.jsonl'))
    if len(candidates) != 1:
        return None
    try:
        with candidates[0].open('rb') as stream:
            header = json.loads(stream.readline())
            meta = header.get('payload', {})
            if (header.get('type') != 'session_meta' or meta.get('id') != session
                    or meta.get('thread_source') != 'user'):
                return None
            native_project = canonical_project(meta.get('cwd', ''))
            target_project = canonical_project(project)
            if native_project != target_project and (paths is None or
                    session_project(paths, 'codex', native_project, session,
                                    for_diagnostic=True) != target_project):
                return None
            stream.seek(0, 2)
            start = max(0, stream.tell() - 2 * 1024 * 1024)
            stream.seek(start)
            if start:
                stream.readline()
            lines = stream.read().splitlines()
        for line in reversed(lines):
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(row, dict) or not isinstance(row.get('payload'), dict):
                continue
            p = row.get('payload', {})
            if (row.get('type') != 'response_item' or p.get('type') != 'message'
                    or p.get('role') != 'user'):
                continue
            envelope = p.get('internal_chat_message_metadata_passthrough', {})
            if not isinstance(envelope, dict):
                return None
            identity = envelope.get('turn_id')
            content = p.get('content')
            if (not isinstance(identity, str) or not identity or not isinstance(content, list)
                    or not isinstance(envelope.get('content_item_kinds'), list)
                    or not envelope['content_item_kinds']
                    or any(k not in ('user.text', 'user.image', 'user.audio')
                           for k in envelope['content_item_kinds'])):
                return None
            origin = row.get('origin')
            if 'origin' in row and (not isinstance(origin, dict) or origin.get('kind') != 'human'):
                return None
            if (row.get('isMeta') is True or row.get('promptSource') == 'system'
                    or isinstance(origin, dict) and origin.get('kind') not in (None, 'human')
                    or row.get('turnOrigin') not in (None, 'human')):
                return None
            text = '\n'.join(item.get('text', '') for item in content
                             if isinstance(item, dict) and item.get('type') in ('input_text', 'text'))
            if (not text.strip() or text.lstrip().startswith((
                    '[TRAODOI_WAKE]', '<scheduled-task ', '<task-notification>',
                    '<external_', '<environment_context>', '# AGENTS.md instructions',
                    '<subagent', '<agent_notification'))):
                return None  # Never look behind a newer background user envelope.
            created = datetime.fromisoformat(row['timestamp'].replace('Z', '+00:00'))
            if not -5 <= (datetime.now(timezone.utc) - created).total_seconds() <= 3600:
                return None
            return {'id': identity, 'at': created.isoformat()}
    except (InvalidStateError, OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return None


@contextmanager
def _prompt_lock(paths, session):
    deadline = time.monotonic() + 2
    holder = session_lock(paths, 'prompt-origin:' + session)
    while holder is None:
        if time.monotonic() >= deadline:
            raise TimeoutError('Prompt identity is busy')
        time.sleep(0.01)
        holder = session_lock(paths, 'prompt-origin:' + session)
    try:
        yield
    finally:
        holder.close()


@contextmanager
def prompt_handover(paths, payload):
    """A pending identity grants nothing; verify the exact later envelope once.

    Snapshot ownership before transcript reads. Never hold the identity lock
    during those reads: newer submissions must be able to supersede this turn.
    Recheck the pending record under that lock through the eventual bind.
    """
    event, session = payload.get('hook_event_name'), payload.get('session_id')
    if (event not in {'UserPromptSubmit', 'PreToolUse', 'Stop'}
            or not isinstance(session, str) or not session or payload.get('agent_id')):
        yield None
        return
    path = paths.home / 'pending_prompts' / (hashlib.sha256(session.encode()).hexdigest() + '.json')
    if event != 'UserPromptSubmit' and not path.exists():
        yield None
        return
    with _prompt_lock(paths, session):
        if event == 'UserPromptSubmit':
            path.unlink(missing_ok=True)
            prompt = payload.get('prompt')
            valid = (isinstance(prompt, str) and prompt.strip()
                and not _background_prompt(prompt)
                and all(isinstance(payload.get(key), str) and payload[key]
                    for key in ('cwd', 'session_id', 'prompt_id', 'transcript_path')))
            if valid:
                project = resolve_claude_hook_project(paths, payload, session, for_bind=True)
                record = {'version': 1, 'created_at': time.time(), 'submitted_ns': time.time_ns(), 'project': project,
                    'expected_owner': _read_app(paths, project).get('claude_session'),
                    **{key: payload[key] for key in ('cwd', 'session_id', 'prompt_id', 'transcript_path')}}
                write_mapping_atomic(path, record)
            else:
                record = {}
        else:
            record = read_mapping(path)
    if not record:
        yield None
        return
    created = record.get('created_at')
    if (record.get('version') != 1 or type(created) not in (int, float)
            or not 0 <= time.time() - created <= 3600
            or any(not isinstance(payload.get(key), str) or not payload[key]
                or record.get(key) != payload[key]
                for key in ('session_id', 'prompt_id', 'transcript_path'))
            or canonical_project(record.get('cwd', '')) != canonical_project(payload.get('cwd', ''))):
        yield None
        return
    origin = claude_prompt_origin(record)
    if origin == 'unknown':
        yield {'origin': origin, 'deferred': False} if event == 'UserPromptSubmit' else None
        return
    with _prompt_lock(paths, session):
        if read_mapping(path) != record:
            yield None
            return
        path.unlink(missing_ok=True)  # Consume once; failed binds are never replayed.
        project = resolve_claude_hook_project(paths, payload, session, for_bind=True)
        if project != record['project']:
            yield None
            return
        yield dict(record, origin=origin, deferred=event != 'UserPromptSubmit')


def claude_prompt_origin(payload):
    """Return human/background/unknown for this exact session and prompt.

    Claude writes transcripts asynchronously. Retry briefly, read a bounded tail,
    and refuse an automatic handover if the current envelope is unavailable.
    A historical human row, tool result or quoted JSON cannot authorize a bind.
    """
    session, prompt_id = payload.get('session_id'), payload.get('prompt_id')
    filename = payload.get('transcript_path')
    if not all(isinstance(value, str) and value for value in (session, prompt_id, filename)):
        return 'unknown'
    for attempt in range(6):
        try:
            with Path(filename).open('rb') as stream:
                stream.seek(0, 2)
                start = max(0, stream.tell() - 1024 * 1024)
                stream.seek(start)
                if start:
                    stream.readline()  # discard a possibly partial first record
                lines = stream.read().splitlines()
            for line in reversed(lines):
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if (not isinstance(row, dict) or row.get('type') != 'user'
                        or row.get('sessionId') != session or row.get('promptId') != prompt_id):
                    continue
                message = row.get('message')
                content = message.get('content') if isinstance(message, dict) else None
                if (isinstance(content, list) and content
                        and all(isinstance(item, dict) and item.get('type') == 'tool_result'
                                for item in content)):
                    continue  # tool responses reuse promptId, but are not submitted prompts
                origin = row.get('origin')
                kind = origin.get('kind') if isinstance(origin, dict) else None
                turn = row.get('turnOrigin')
                if (_background_prompt(content) or row.get('isMeta') is True or row.get('promptSource') == 'system'
                        or any(value not in (None, 'human') for value in (kind, turn))):
                    return 'background'
                if 'human' in (kind, turn):
                    return 'human'
                return 'unknown'
        except (OSError, ValueError):
            pass
        if attempt < 5:
            time.sleep(0.1)
    return 'unknown'


_AGY_USER_REQUEST = re.compile(r'<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>', re.DOTALL)
_AGY_FRAC_NS = re.compile(r'(\.\d{6})\d+')
_AGY_SESSION_RE = re.compile(r'[A-Za-z0-9_-]{1,128}')
_AGY_BACKGROUND_PREFIXES = (
    '<scheduled-task ',
    '<task-notification>',
    '[TRAODOI_WAKE]',
    '[TRAODOI_LAUNCH]',
    '[TRAODOI_AUDIT]',
    'READY_FILE:',
    '<external_',
    '<environment_context>',
    '<subagent',
    '<agent_notification',
)
_EPOCH_UTC = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _antigravity_request_text(content):
    if not isinstance(content, str):
        return ''
    match = _AGY_USER_REQUEST.search(content)
    return match.group(1) if match else content


def _antigravity_background_text(text):
    if not isinstance(text, str):
        return True
    stripped = text.lstrip()
    return (not stripped or stripped.startswith(_AGY_BACKGROUND_PREFIXES)
            or 'READY_FILE:' in stripped[:512])


def _parse_antigravity_timestamp(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    cleaned = _AGY_FRAC_NS.sub(r'\1', raw.strip())
    if cleaned.endswith('Z'):
        cleaned = cleaned[:-1] + '+00:00'
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _datetime_to_ns(dt):
    delta = dt.astimezone(timezone.utc) - _EPOCH_UTC
    return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000


def _antigravity_transcript_matches_session(filename, session):
    path = Path(filename)
    if (path.name == 'transcript.jsonl'
            and path.parent.name == 'logs'
            and path.parent.parent.name == '.system_generated'):
        return path.parent.parent.parent.name == session
    return True


def _antigravity_transcript_candidates(session, *, app_data_dir=None):
    if not isinstance(session, str) or not _AGY_SESSION_RE.fullmatch(session):
        return []
    roots = []
    for raw in (app_data_dir, os.environ.get('ANTIGRAVITY_APP_DATA_DIR')):
        if raw:
            roots.append(Path(raw).expanduser())
    home = Path.home() / '.gemini'
    for name in ('antigravity', 'antigravity-ide', 'antigravity-cli'):
        roots.append(home / name)
    seen, found = set(), []
    for root in roots:
        candidate = root / 'brain' / session / '.system_generated' / 'logs' / 'transcript.jsonl'
        key = str(candidate).casefold() if os.name == 'nt' else str(candidate)
        if key not in seen and candidate.is_file():
            seen.add(key)
            found.append(candidate)
    return found


def antigravity_prompt_origin(payload):
    """Classify an Antigravity PreInvocation prompt from its local transcript.

    Returns ``(origin, turn)`` where origin is ``'human'``, ``'background'``,
    or ``'unknown'``. Only a latest input row that is ``USER_INPUT`` with
    ``source == 'USER_EXPLICIT'`` (not preceded by a newer ``SYSTEM_MESSAGE``
    wake) and valid ``step_index`` + ``created_at`` qualifies as a direct human
    turn. ``turn`` carries ``submitted_ns`` derived from the original turn
    timestamp so delayed hooks cannot hijack newer bindings.
    """
    if not isinstance(payload, dict):
        return 'unknown', None
    session = payload.get('conversationId') or payload.get('session_id')
    filename = payload.get('transcriptPath') or payload.get('transcript_path')
    if not isinstance(session, str) or not _AGY_SESSION_RE.fullmatch(session):
        return 'unknown', None
    if payload.get('parentConversationId') or payload.get('parent_conversation_id'):
        return 'background', None
    last_input = payload.get('lastUserInput')
    if isinstance(last_input, str) and _antigravity_background_text(_antigravity_request_text(last_input)):
        return 'background', None
    if isinstance(filename, str) and filename:
        if not _antigravity_transcript_matches_session(filename, session):
            return 'unknown', None
    else:
        candidates = _antigravity_transcript_candidates(session)
        filename = str(candidates[0]) if len(candidates) == 1 else ''
    if not filename:
        return 'unknown', None
    for attempt in range(4):
        try:
            with Path(filename).open('rb') as stream:
                stream.seek(0, 2)
                start = max(0, stream.tell() - 1024 * 1024)
                stream.seek(start)
                if start:
                    stream.readline()
                lines = stream.read().splitlines()
            for line in reversed(lines):
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(row, dict):
                    continue
                row_type = row.get('type')
                # agentapi send-message wakes write SYSTEM_MESSAGE rows; never look behind them
                # to an older USER_INPUT row.
                if row_type == 'SYSTEM_MESSAGE' or (row.get('source') == 'SYSTEM' and row_type != 'PLANNER_RESPONSE'):
                    return 'background', None
                if row_type != 'USER_INPUT':
                    continue
                source = row.get('source')
                text = _antigravity_request_text(row.get('content', ''))
                if source != 'USER_EXPLICIT' or _antigravity_background_text(text):
                    return 'background', None
                if (isinstance(last_input, str) and last_input.strip()
                        and text.strip() != _antigravity_request_text(last_input).strip()):
                    # Transcript may still be flushing the newer turn; retry rather than trusting an older row.
                    break
                created_raw = row.get('created_at')
                step_index = row.get('step_index')
                if not isinstance(created_raw, str) or type(step_index) is not int or step_index < 0:
                    return 'unknown', None
                created = _parse_antigravity_timestamp(created_raw)
                if created is None:
                    return 'unknown', None
                age = (datetime.now(timezone.utc) - created).total_seconds()
                if not -5 <= age <= 3600:
                    return 'unknown', None
                return 'human', {
                    'id': f'step:{step_index}:{created_raw}',
                    'at': created.isoformat(),
                    'submitted_ns': _datetime_to_ns(created),
                    'step_index': step_index,
                }
        except (OSError, ValueError):
            pass
        if attempt < 3:
            time.sleep(0.05)
    return 'unknown', None


def antigravity_owner_turn(project, session, *, paths=None, app_data_dir=None,
                           metadata=None, metadata_fetcher=None):
    """Read the latest verified direct human turn for Antigravity compose renewal."""
    env_session = os.environ.get('ANTIGRAVITY_CONVERSATION_ID')
    if env_session and env_session != session:
        return None
    if metadata is not None or metadata_fetcher is not None:
        from traodoi_launch_native import verify_antigravity_metadata_scope
        try:
            raw_meta = metadata_fetcher(session) if metadata is None else metadata
            verify_antigravity_metadata_scope(project, session, raw_meta)
        except (InvalidStateError, OSError, ValueError):
            return None
    candidates = _antigravity_transcript_candidates(session, app_data_dir=app_data_dir)
    if len(candidates) != 1:
        return None
    origin, turn = antigravity_prompt_origin({
        'conversationId': session,
        'transcriptPath': str(candidates[0]),
    })
    return turn if origin == 'human' else None
