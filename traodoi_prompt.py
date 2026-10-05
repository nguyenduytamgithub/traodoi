"""Classify a Claude prompt by its local transcript envelope, never its text."""
import json
from contextlib import contextmanager
import hashlib
from pathlib import Path
import time

from traodoi_bridge import (_read_app, canonical_project, read_mapping, session_lock,
                            session_project, write_mapping_atomic)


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
                and not prompt.lstrip().startswith(('<scheduled-task ', '<task-notification>', '[TRAODOI_WAKE]'))
                and all(isinstance(payload.get(key), str) and payload[key]
                    for key in ('cwd', 'session_id', 'prompt_id', 'transcript_path')))
            if valid:
                project = session_project(paths, 'claude', payload['cwd'], session, for_bind=True)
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
        project = session_project(paths, 'claude', payload['cwd'], session, for_bind=True)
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
                if (row.get('isMeta') is True or row.get('promptSource') == 'system'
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
