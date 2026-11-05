"""Read-only identity proof for a request-scoped native Desktop context.

This does not create human/decision authority or transfer project ownership.
Expected parent/bootstrap/time bounds must come from the frozen launch request.
"""
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re

from traodoi_bridge import canonical_project


_SESSION = re.compile(r'[A-Za-z0-9_-]{1,128}')
_DELEGATION = re.compile(
    r'<codex_delegation>\s*<source_thread_id>([A-Za-z0-9_-]{1,128})'
    r'</source_thread_id>\s*<input>(.*)</input>\s*</codex_delegation>\s*', re.DOTALL)
_MAX_NATIVE_BYTES = 8 * 1024 * 1024
_HARNESS_KINDS = {'agents_md.instructions', 'environments.environment_context'}


def verify_codex_desktop_context(project, session, *, parent_session,
        bootstrap_text, created_at, deadline, codex_home=None):
    """Return only a matching fresh Desktop identity; fail closed otherwise."""
    if (not isinstance(session, str) or not _SESSION.fullmatch(session)
            or not isinstance(parent_session, str) or not _SESSION.fullmatch(parent_session)
            or session == parent_session or not isinstance(bootstrap_text, str)
            or not bootstrap_text.strip()
            or any(type(value) not in (int, float) or not math.isfinite(value)
                   for value in (created_at, deadline)) or created_at >= deadline):
        raise ValueError('Thiếu định danh hoặc snapshot yêu cầu mở phiên hợp lệ.')
    project = canonical_project(project)
    home = Path(codex_home or os.environ.get('CODEX_HOME') or Path.home() / '.codex').expanduser()
    candidates = list((home / 'sessions').glob('*/*/*/rollout-*' + session + '.jsonl'))
    if len(candidates) != 1:
        raise ValueError('Chưa xác định được duy nhất transcript native của phiên mới.')
    try:
        with candidates[0].open('rb') as stream:
            raw = stream.read(_MAX_NATIVE_BYTES + 1)
        if len(raw) > _MAX_NATIVE_BYTES:
            raise ValueError('Transcript vượt giới hạn kiểm chứng phiên mới.')
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if not rows or any(not isinstance(row, dict) for row in rows):
            raise ValueError('Transcript native không hợp lệ.')
        header = rows[0]
        meta = header.get('payload')
        if (header.get('type') != 'session_meta' or not isinstance(meta, dict)
                or meta.get('id') != session or meta.get('session_id') != session
                or meta.get('originator') != 'Codex Desktop' or meta.get('source') != 'vscode'
                or meta.get('thread_source') != 'agent_created_thread'
                or any(meta.get(key) for key in ('forked_from_id', 'forkedFromId', 'fork_parent_id'))
                or canonical_project(meta.get('cwd', '')) != project):
            raise ValueError('Phiên không phải Desktop mới đúng dự án/yêu cầu.')
        timestamp = meta.get('timestamp')
        if not isinstance(timestamp, str):
            raise ValueError('Thời gian tạo phiên native không hợp lệ.')
        born = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
        if born.tzinfo is None or not created_at <= born.timestamp() <= deadline:
            raise ValueError('Phiên nằm ngoài thời hạn của yêu cầu mở mới.')
        matched = False
        for row in rows[1:]:
            if row.get('type') == 'session_meta':
                raise ValueError('Transcript có nhiều nguồn phiên; chưa xác minh.')
            if row.get('type') != 'response_item':
                continue
            payload = row.get('payload')
            if not isinstance(payload, dict):
                raise ValueError('Envelope native không hợp lệ.')
            kind, role = payload.get('type'), payload.get('role')
            if kind == 'function_call_output' and payload.get('name') == 'create_thread':
                output = payload.get('output')
                match = _DELEGATION.fullmatch(output) if isinstance(output, str) else None
                if (matched or payload.get('namespace') != 'codex_app' or not match
                        or match.group(1) != parent_session or match.group(2) != bootstrap_text):
                    raise ValueError('Bootstrap/phiên cha không khớp yêu cầu đã khóa.')
                matched = True
            elif kind == 'message' and role == 'user':
                envelope = payload.get('internal_chat_message_metadata_passthrough')
                kinds = envelope.get('content_item_kinds') if isinstance(envelope, dict) else None
                if (not isinstance(kinds, list) or not kinds
                        or any(not isinstance(value, str) or value not in _HARNESS_KINDS for value in kinds)):
                    raise ValueError('Phiên đã có lời chủ khác; không còn ngữ cảnh mở mới độc lập.')
            elif not matched and (kind in ('reasoning', 'function_call')
                    or kind == 'message' and role == 'assistant'):
                raise ValueError('Có nội dung trước bootstrap; không nhận hội thoại cũ/fork.')
        if not matched:
            raise ValueError('Chưa thấy bootstrap native đúng công cụ tạo chat.')
    except (OSError, UnicodeError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError('Không đọc/xác minh được transcript native của phiên mới.') from error
    return {'session_id': session, 'project': project, 'parent_session_id': parent_session,
        'bootstrap_sha256': hashlib.sha256(bootstrap_text.encode('utf-8')).hexdigest(),
        'native_created_at': born.timestamp(), 'originator': meta['originator'],
        'thread_source': meta['thread_source']}
