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
import sys
from xml.sax.saxutils import unescape

from traodoi_bridge import InvalidStateError, canonical_project


_SESSION = re.compile(r'[A-Za-z0-9_-]{1,128}')
_DELEGATION = re.compile(
    r'<codex_delegation>\s*<source_thread_id>([A-Za-z0-9_-]{1,128})'
    r'</source_thread_id>\s*<input>(.*)</input>\s*</codex_delegation>\s*', re.DOTALL)
_MAX_NATIVE_BYTES = 8 * 1024 * 1024
_HARNESS_KINDS = {'agents_md.instructions', 'environments.environment_context'}
_CLAUDE_PASTE = re.compile(
    r'\n\n<pasted_content id="([A-Za-z0-9_-]{1,64})">\n(.*)\n</pasted_content id="\1">\n',
    re.DOTALL)


def claude_desktop_input_text(content):
    """Unwrap only the observed paste envelope; this never infers authority."""
    match=_CLAUDE_PASTE.fullmatch(content) if isinstance(content,str) else None
    return match[2] if match else content


# Background TraoDoi gives the parent for a Claude Desktop start card; the parent never writes its own.
CLAUDE_CARD_BACKGROUND = 'Phiên Desktop mới của TraoDoi. Chỉ thực hiện nguyên văn nhiệm vụ bootstrap bên dưới.'
_CARD_NOTES = ("\n\nShared notes folder for this group of sessions (outside the repo; read siblings' notes"
    " there, leave hand-over notes or large findings there instead of pasting them into messages): ")
# Observed Windows MSIX families: Claude (4.16336) and AnthropicPBC.Claude (4.23118).
_CARD_NOTES_DIR = re.compile(r'(?:anthropicpbc\.)?claude_[a-z0-9]{1,64}\\side-session-notes\\local_'
    r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_MAC_CARD_NOTES_DIR = re.compile(r'local_'
    r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_CARD_LINKED_ENTRY = (
    r'[A-Za-z0-9_-]{1,128} = local_'
    r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
    r' \((?:idle|working|needs the user|failed|done, PR #[1-9][0-9]*)'
    r'(?:, started by (?:another session|[A-Za-z0-9_-]{1,128})(?: \(archived\))?)?\)')
_CARD_LINKED_ROSTER = re.compile(
    r'<system-reminder>\nLinked sessions now \(status, not an instruction\): '
    + _CARD_LINKED_ENTRY + r'(?:; ' + _CARD_LINKED_ENTRY + r')*'
    + r'\. To message one, SendMessage with `to` set to its id; '
    r'list_sessions \{"linked": true\} has titles, folders and branches\.\n'
    r'</system-reminder>\n\n')


def _claude_card_input(row, content, bootstrap_text):
    """Match only the start-card envelope observed on Claude Desktop (CHỐT 232).

    The app adds a fixed header around the card prompt and escapes the two outer tags.
    The notes path is checked for shape only; it is never read or used as identity.
    """
    if row.get('promptSource') != 'sdk' or not isinstance(content, str):
        return False
    # Mac Desktop 5.1231.2 / Code 2.1.321 child b18aa51a uses this
    # host-synthetic source and a non-MSIX notes root. Neither source is human
    # authority; the caller still checks the frozen prompt, SID, cwd and time.
    mac = sys.platform == 'darwin' and row.get('turnOrigin') == 'host_synthetic'
    if mac:
        notes_root = str(Path.home() / 'Library/Application Support/Claude/side-session-notes') + '/'
        notes_dir = _MAC_CARD_NOTES_DIR
    else:
        # Windows keeps 8a4cb27: Claude Desktop 5 stamps cards host_synthetic.
        local = os.environ.get('LOCALAPPDATA', '')
        if (row.get('turnOrigin') not in ('sdk', 'host_synthetic') or not local
                or not os.path.isabs(local) or local.startswith('\\\\')):
            return False
        notes_root = local.rstrip('\\') + '\\Claude-Data\\'
        notes_dir = _CARD_NOTES_DIR
    # 4.16336 SDK adds this exact status roster when linked siblings exist.
    # It carries no authority or identity; the frozen card and every native
    # guard below must still match. Do not strip other reminders or repeat it.
    roster = _CARD_LINKED_ROSTER.match(content)
    if roster:
        content = content[roster.end():]
    task = ('<\\~task-notification>\n' + bootstrap_text[len('<task-notification>\n'):-len('\n</task-notification>')]
            + '\n<\\~/task-notification>')
    head = ('Background (from the session that started this one):\n' + CLAUDE_CARD_BACKGROUND
            + '\n\nTask:\n' + task + _CARD_NOTES + notes_root)
    return content.startswith(head) and notes_dir.fullmatch(content[len(head):]) is not None


def _claude_skill_companion(row, content, pending_skill_uses):
    """Match the host's text companion for one previously observed Skill call."""
    tool_id = row.get('sourceToolUseID')
    if (row.get('isMeta') is not True or not isinstance(tool_id, str)
            or tool_id not in pending_skill_uses or not isinstance(content, list)
            or len(content) != 1 or not isinstance(content[0], dict)):
        return False
    block = content[0]
    text = block.get('text')
    return (block.get('type') == 'text' and isinstance(text, str)
            and text.startswith('Base directory for this skill: '))


def _check_software_input(value):
    if value is not None and (not isinstance(value,str) or not value.startswith('[TRAODOI_WAKE] ')
            or len(value)>=600 or '\n' in value or '\r' in value):
        raise ValueError('Tin nền phải là đúng thông báo audit ngắn đã khóa.')


def _claude_stop_input(row,content,expected):
    prefix=('<task-notification>\n<summary>Stop hook feedback</summary>\n'
        '</task-notification>\n<system-reminder>\nStop hook blocking error from command "Stop": ')
    return (expected is not None
        and row.get('origin')==dict(kind='task-notification',producer='session-task')
        and row.get('promptSource')=='system' and row.get('turnOrigin')=='task_notification'
        and row.get('queueSkipAttachments') is True
        and content in (prefix+expected+'\n\n</system-reminder>',prefix+expected+'\r\n\n</system-reminder>'))


def verify_claude_desktop_context(project, session, *, bootstrap_text,
        created_at, deadline, claude_home=None, software_input=None):
    """Verify native identity only, even when Desktop labels software input human."""
    if (not isinstance(session, str) or not _SESSION.fullmatch(session)
            or not isinstance(bootstrap_text, str)
            or not bootstrap_text.startswith('<task-notification>\n')
            or not bootstrap_text.endswith('\n</task-notification>')
            or any(type(value) not in (int, float) or not math.isfinite(value)
                   for value in (created_at, deadline)) or created_at >= deadline):
        raise ValueError('Thiếu bootstrap nền hoặc thời hạn mở phiên hợp lệ.')
    _check_software_input(software_input)
    project = canonical_project(project)
    home = Path(claude_home or os.environ.get('CLAUDE_CONFIG_DIR') or Path.home()/'.claude').expanduser()
    candidates = list((home/'projects').glob('*/'+session+'.jsonl'))
    if len(candidates) != 1:
        raise ValueError('Chưa xác định được duy nhất transcript native Claude mới.')
    try:
        with candidates[0].open('rb') as stream:
            raw = stream.read(_MAX_NATIVE_BYTES+1)
        if len(raw) > _MAX_NATIVE_BYTES:
            raise ValueError('Transcript vượt giới hạn kiểm chứng phiên mới.')
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if not rows or any(not isinstance(row, dict) for row in rows):
            raise ValueError('Transcript native không hợp lệ.')
        born, tools, notified = None, set(), False
        card_bootstrap = False
        pending_skill_uses = set()
        for row in rows:
            if (row.get('isSidechain') or row.get('isCompactSummary')
                    or any(row.get(key) for key in ('forkedFromSessionId', 'forked_from_id', 'sourceSessionId'))
                    or row.get('type') == 'summary' or row.get('subtype') == 'compact_boundary'):
                raise ValueError('Không nhận phiên nhánh, hội thoại cũ hoặc bản nén lịch sử.')
            if ('sessionId' in row and row['sessionId'] != session
                    or 'entrypoint' in row and row['entrypoint'] != 'claude-desktop'
                    or 'cwd' in row and (not isinstance(row['cwd'], str)
                        or not row['cwd'].strip() or canonical_project(row['cwd']) != project)):
                raise ValueError('Transcript có nguồn phiên/app/dự án khác.')
            kind = row.get('type')
            if kind == 'user':
                message = row.get('message')
                if not isinstance(message, dict) or message.get('role') != 'user':
                    raise ValueError('Envelope user native không hợp lệ.')
                content = message.get('content')
                if born is None:
                    exact_input = claude_desktop_input_text(content) == bootstrap_text
                    card_bootstrap = not exact_input and _claude_card_input(row, content, bootstrap_text)
                    if (not (exact_input or card_bootstrap)
                            or row.get('sessionId') != session
                            or row.get('entrypoint') != 'claude-desktop'
                            or row.get('clientPlatform') != 'desktop_app'
                            or row.get('isMeta') or not isinstance(row.get('cwd'), str)):
                        raise ValueError('Lượt đầu không phải bootstrap Desktop đúng yêu cầu.')
                    stamp = row.get('timestamp')
                    if not isinstance(stamp, str):
                        raise ValueError('Thời gian bootstrap native không hợp lệ.')
                    born = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
                    if born.tzinfo is None or not created_at <= born.timestamp() <= deadline:
                        raise ValueError('Bootstrap nằm ngoài thời hạn mở phiên.')
                elif not notified and _claude_stop_input(row,content,software_input):
                    notified=True
                elif card_bootstrap and _claude_skill_companion(row, content, pending_skill_uses):
                    pending_skill_uses.remove(row['sourceToolUseID'])
                elif (not isinstance(content, list) or not content
                        or any(not isinstance(item, dict) or item.get('type') != 'tool_result'
                               or item.get('tool_use_id') not in tools for item in content)):
                    raise ValueError('Có lời chủ khác/kết quả tool không khớp trong phiên mới.')
            elif kind == 'assistant':
                if born is None:
                    raise ValueError('Có nhận xét trước bootstrap; không nhận hội thoại cũ.')
                message = row.get('message')
                if not isinstance(message, dict) or message.get('role') != 'assistant':
                    raise ValueError('Envelope assistant native không hợp lệ.')
                content = message.get('content')
                if isinstance(content, list):
                    for item in content:
                        if isinstance(item, dict) and item.get('type') == 'tool_use' and isinstance(item.get('id'), str):
                            tool_id = item['id']
                            if card_bootstrap and item.get('name') == 'Skill' and tool_id not in tools:
                                pending_skill_uses.add(tool_id)
                            tools.add(tool_id)
            elif born is None:
                attachment = row.get('attachment')
                hook = (kind == 'attachment' and isinstance(attachment, dict)
                        and attachment.get('type') in {'hook_success', 'hook_additional_context'})
                if not hook and kind not in {'queue-operation', 'file-history-snapshot'}:
                    raise ValueError('Có ngữ cảnh chưa xác minh trước bootstrap.')
        if born is None:
            raise ValueError('Chưa thấy bootstrap native đúng yêu cầu.')
    except (OSError, UnicodeError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError('Không đọc/xác minh được transcript native Claude mới.') from error
    return dict(session_id=session, project=project, entrypoint='claude-desktop',
        bootstrap_sha256=hashlib.sha256(bootstrap_text.encode('utf-8')).hexdigest(),
        native_transcript_sha256=hashlib.sha256(raw).hexdigest(), native_created_at=born.timestamp())


def verify_codex_desktop_context(project, session, *, parent_session,
        bootstrap_text, created_at, deadline, codex_home=None, software_input=None):
    """Return only a matching fresh Desktop identity; fail closed otherwise."""
    if (not isinstance(session, str) or not _SESSION.fullmatch(session)
            or not isinstance(parent_session, str) or not _SESSION.fullmatch(parent_session)
            or session == parent_session or not isinstance(bootstrap_text, str)
            or not bootstrap_text.strip()
            or any(type(value) not in (int, float) or not math.isfinite(value)
                   for value in (created_at, deadline)) or created_at >= deadline):
        raise ValueError('Thiếu định danh hoặc snapshot yêu cầu mở phiên hợp lệ.')
    _check_software_input(software_input)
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
        matched, notified = False, False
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
                        or match.group(1) != parent_session or unescape(match.group(2)) != bootstrap_text):
                    raise ValueError('Bootstrap/phiên cha không khớp yêu cầu đã khóa.')
                matched = True
            elif kind == 'message' and role == 'user':
                content=payload.get('content')
                if (matched and not notified and software_input is not None
                        and content==[dict(type='input_text',text=software_input)]):
                    notified=True
                    continue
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
        'native_transcript_sha256': hashlib.sha256(raw).hexdigest(),
        'bootstrap_sha256': hashlib.sha256(bootstrap_text.encode('utf-8')).hexdigest(),
        'native_created_at': born.timestamp(), 'originator': meta['originator'],
        'thread_source': meta['thread_source']}


_AGY_USER_REQUEST = re.compile(r'<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>', re.DOTALL)
_AGY_FRAC_NS = re.compile(r'(\.\d{6})\d+')


def _agy_parse_iso(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('Thời gian native Antigravity không hợp lệ.')
    cleaned = _AGY_FRAC_NS.sub(r'\1', raw.strip())
    if cleaned.endswith('Z'):
        cleaned = cleaned[:-1] + '+00:00'
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        raise ValueError('Thời gian native Antigravity thiếu múi giờ.')
    return dt


def _agy_uri_to_path(uri):
    if not isinstance(uri, str) or not uri.strip():
        return None
    if uri.startswith('file://'):
        from urllib.parse import unquote, urlparse
        parsed = urlparse(uri)
        path = unquote(parsed.path or '')
        if os.name == 'nt':
            if parsed.netloc and parsed.netloc.lower() != 'localhost':
                return '\\\\' + parsed.netloc + path.replace('/', '\\')
            if re.match(r'^/[A-Za-z]:', path):
                path = path[1:]
        return path or None
    return uri


def _unwrap_antigravity_metadata(raw):
    if not isinstance(raw, dict):
        return None
    cur = raw
    if isinstance(cur.get('response'), dict):
        cur = cur['response']
    if isinstance(cur.get('conversationMetadata'), dict):
        cur = cur['conversationMetadata']
    if isinstance(cur.get('metadata'), dict):
        cur = cur['metadata']
    return cur if isinstance(cur, dict) else None


def verify_antigravity_metadata_scope(project, session, metadata, *, expected_project_id=None,
                                      expected_sidecar_id=None, config_dir=None, home=None,
                                      created_at=None, deadline=None):
    """Verify native Antigravity conversation metadata matches project/workspace and scope.

    Prompt text alone never proves project/workspace identity. When ``expected_sidecar_id``
    is provided (H1 managed sidecar launch), also verifies ``sourceMetadata.sidecar.sidecarId``.
    """
    target_project = canonical_project(project)
    meta = _unwrap_antigravity_metadata(metadata)
    if not meta:
        raise ValueError('Thiếu metadata native Antigravity để xác minh dự án/workspace.')
    conv_id = meta.get('conversationId') or meta.get('conversation_id')
    if conv_id is not None and conv_id != session:
        raise ValueError('Metadata native Antigravity không khớp conversationId.')
    depth = meta.get('nestingDepth')
    if depth is not None and (type(depth) is not int or depth != 0):
        raise ValueError('Phiên Antigravity là subagent lồng nhau; không nhận phiên độc lập.')
    if meta.get('parentConversationId') or meta.get('parent_conversation_id'):
        raise ValueError('Phiên Antigravity có parentConversationId; không nhận phiên độc lập.')
    project_id = meta.get('projectId')
    if not isinstance(project_id, str) or not project_id.strip():
        raise ValueError('Metadata native Antigravity thiếu projectId.')
    project_id = project_id.strip()
    if expected_project_id is not None and project_id != expected_project_id:
        raise ValueError('projectId native Antigravity không khớp dự án đã khóa.')

    verified_sidecar_id = None
    if expected_sidecar_id is not None:
        if not isinstance(expected_sidecar_id, str) or not expected_sidecar_id.strip():
            raise ValueError('expected_sidecar_id không hợp lệ để xác minh phiên sidecar.')
        expected_sid = expected_sidecar_id.strip()
        source_meta = meta.get('sourceMetadata')
        sidecar_meta = source_meta.get('sidecar') if isinstance(source_meta, dict) else None
        actual_sid = sidecar_meta.get('sidecarId') if isinstance(sidecar_meta, dict) else None
        if not isinstance(actual_sid, str) or actual_sid.strip() != expected_sid:
            raise ValueError('sourceMetadata.sidecar.sidecarId native Antigravity không khớp sidecar TraoDoi đã khóa.')
        verified_sidecar_id = actual_sid.strip()

    if config_dir is not None:
        if expected_sidecar_id is not None:
            if home is not None:
                from traodoi_antigravity import resolve_antigravity_sidecar_managed_project
                managed = resolve_antigravity_sidecar_managed_project(home, target_project, config_dir=config_dir)
                if (managed['status'] != 'unique' or managed['project_id'] != project_id
                        or managed['sidecar_id'] != verified_sidecar_id):
                    raise ValueError('projectId/sidecarId native Antigravity không khớp project managed duy nhất.')
            else:
                from traodoi_antigravity import _file_uri_to_path, _is_managed_sidecar_project, _resource_uris
                projects_dir = Path(config_dir) / 'projects'
                matched_ids = set()
                if projects_dir.is_dir():
                    for pfile in sorted(projects_dir.glob('*.json')):
                        try:
                            pdata = read_mapping(pfile)
                        except (InvalidStateError, OSError, ValueError):
                            continue
                        if (not _is_managed_sidecar_project(pdata)
                                or pdata['sidecar']['sidecarId'].strip() != verified_sidecar_id):
                            continue
                        pr = pdata.get('projectResources')
                        resources = pr.get('resources') if isinstance(pr, dict) else None
                        if not isinstance(resources, list) or not resources:
                            continue
                        uris = [u for item in resources if isinstance(item, dict) for u in _resource_uris(item)]
                        if not uris or len(resources) != sum(1 for item in resources if isinstance(item, dict) and _resource_uris(item)):
                            continue
                        try:
                            resolved_set = {canonical_project(_file_uri_to_path(u) or '') for u in uris}
                        except (InvalidStateError, OSError, ValueError):
                            continue
                        if resolved_set == {target_project} and isinstance(pdata.get('id'), str) and pdata['id'].strip():
                            matched_ids.add(pdata['id'].strip())
                if matched_ids != {project_id}:
                    raise ValueError('projectId native Antigravity không khớp project managed duy nhất trong cấu hình.')
        else:
            from traodoi_antigravity import resolve_antigravity_project_mapping
            mapping = resolve_antigravity_project_mapping(target_project, config_dir=config_dir)
            if mapping['status'] != 'unique' or mapping['project_id'] != project_id:
                raise ValueError('projectId native Antigravity không khớp mapping dự án duy nhất.')

    raw_paths = []
    workspaces = meta.get('workspaces')
    if isinstance(workspaces, list):
        for item in workspaces:
            if not isinstance(item, dict):
                continue
            uri = item.get('workspaceFolderAbsoluteUri') or item.get('folderUri') or item.get('uri')
            local = _agy_uri_to_path(uri)
            if local:
                raw_paths.append(local)
    workspace_uris = meta.get('workspaceUris')
    if isinstance(workspace_uris, list):
        for uri in workspace_uris:
            local = _agy_uri_to_path(uri)
            if local:
                raw_paths.append(local)
    for key in ('workspacePath', 'cwd'):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            raw_paths.append(val)
    if not raw_paths:
        raise ValueError('Metadata native Antigravity thiếu workspace để xác minh dự án.')
    canonical_paths = set()
    for local in raw_paths:
        try:
            canonical_paths.add(canonical_project(local))
        except (InvalidStateError, OSError, ValueError) as exc:
            raise ValueError('Workspace trong metadata native Antigravity không hợp lệ.') from exc
    if canonical_paths != {target_project}:
        raise ValueError('Workspace native Antigravity không khớp duy nhất thư mục dự án.')

    meta_created = meta.get('createdAt')
    if meta_created is not None and created_at is not None and deadline is not None:
        meta_born = _agy_parse_iso(meta_created)
        if not (created_at - 2) <= meta_born.timestamp() <= deadline:
            raise ValueError('Thời điểm tạo trong metadata native Antigravity nằm ngoài thời hạn.')
    result = {'project_id': project_id, 'workspaces': sorted(canonical_paths)}
    if verified_sidecar_id is not None:
        result['sidecar_id'] = verified_sidecar_id
    return result


_AGY_SESSION_START_PREFIX = (
    'The following is a <SYSTEM_MESSAGE> not actually sent by the user. '
    'It is provided by the system as important information to pay attention to.\n\n'
    '<SYSTEM_MESSAGE>\n'
    'The following system message was injected by a SessionStart hook:\n'
)


def _antigravity_session_start_hook_message(row, project, session):
    """Match ONLY the exact TraoDoi SessionStart hook SYSTEM_MESSAGE for this project/session.

    PreInvocation classifies software bootstraps (<task-notification> / READY_FILE:)
    as background and never injects during READY, so PreInvocation messages are not accepted.
    """
    if row.get('type') != 'SYSTEM_MESSAGE' or row.get('source') != 'SYSTEM_SDK':
        return False
    content = row.get('content')
    if not isinstance(content, str):
        return False
    normalized = content.replace('\r\n', '\n')
    if not normalized.startswith(_AGY_SESSION_START_PREFIX):
        return False
    first_line = normalized[len(_AGY_SESSION_START_PREFIX):].split('\n', 1)[0]
    return first_line == f'TRAODOI ANTIGRAVITY CONTEXT | project={project} | session={session}'


_AGY_PERM_CHECK_RE = re.compile(
    r'permission check failed for\s+([A-Za-z0-9_]+)\s+"([^"]+)"', re.IGNORECASE,
)


def _antigravity_transcript_candidates(session, *, app_data_dir=None):
    roots = []
    for raw in (app_data_dir, os.environ.get('ANTIGRAVITY_APP_DATA_DIR')):
        if raw:
            roots.append(Path(raw).expanduser())
    gemini = Path.home() / '.gemini'
    for name in ('antigravity', 'antigravity-ide', 'antigravity-cli'):
        roots.append(gemini / name)
    candidates = []
    seen = set()
    for root in roots:
        candidate = root / 'brain' / session / '.system_generated' / 'logs' / 'transcript.jsonl'
        key = str(candidate).casefold() if os.name == 'nt' else str(candidate)
        if key not in seen and candidate.is_file():
            seen.add(key)
            candidates.append(candidate)
    return candidates


def inspect_antigravity_permission_state(session, *, app_data_dir=None):
    """Read-only inspection of native ERROR permission denials and turn-end status in a child transcript.

    Returns ``{'denials': [...], 'turn_finished': bool}``.
    ``turn_finished`` is True only when at least one denial ERROR row exists AND a non-error,
    non-running ``PLANNER_RESPONSE`` with non-empty ``content`` and no ``tool_calls`` appears
    strictly after the last denial row. Never modifies the transcript or parses untrusted prose as denials.
    """
    empty = {'denials': [], 'turn_finished': False}
    if not isinstance(session, str) or not _SESSION.fullmatch(session):
        return empty
    candidates = _antigravity_transcript_candidates(session, app_data_dir=app_data_dir)
    if len(candidates) != 1:
        return empty
    try:
        with candidates[0].open('rb') as stream:
            raw = stream.read(_MAX_NATIVE_BYTES + 1)
        if len(raw) > _MAX_NATIVE_BYTES:
            return empty
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    except (OSError, UnicodeError, ValueError):
        return empty
    denials = []
    seen = set()
    last_denial_idx = -1
    for idx, row in enumerate(rows):
        if not isinstance(row, dict) or row.get('status') != 'ERROR':
            continue
        err = row.get('error')
        if not isinstance(err, str) or not err.strip():
            err = row.get('content')
        if not isinstance(err, str) or not err.strip():
            continue
        lowered = err.lower()
        if 'permission check failed' not in lowered and 'user denied permission' not in lowered:
            continue
        last_denial_idx = idx
        match = _AGY_PERM_CHECK_RE.search(err)
        if match:
            kind = match.group(1).lower()
            target = ' '.join(match.group(2).split())
            if kind in ('unsandboxed', 'command'):
                label = f'run_command {target[:100]}'
            else:
                norm_target = target.replace('\\', '/')
                if len(norm_target) > 50 and '/' in norm_target:
                    tail = norm_target.rsplit('/', 1)[-1]
                    label = f'{kind} .../{tail}'
                else:
                    label = f'{kind} {target[:100]}'
        else:
            first_line = next((ln.strip() for ln in err.splitlines() if ln.strip()), '')
            label = ' '.join(first_line.split())[:100] or 'user denied permission'
        if label not in seen:
            seen.add(label)
            denials.append(label)
    if not denials:
        return empty
    turn_finished = False
    for row in rows[last_denial_idx + 1:]:
        if not isinstance(row, dict) or row.get('type') != 'PLANNER_RESPONSE':
            continue
        if row.get('status') in ('ERROR', 'RUNNING', 'PENDING', 'IN_PROGRESS'):
            continue
        if row.get('tool_calls'):
            continue
        content = row.get('content')
        if isinstance(content, str) and content.strip():
            turn_finished = True
            break
    return {'denials': denials, 'turn_finished': turn_finished}


def inspect_antigravity_permission_denials(session, *, app_data_dir=None):
    """Read-only inspection returning deduplicated permission-denial labels from child ERROR rows."""
    return inspect_antigravity_permission_state(session, app_data_dir=app_data_dir)['denials']


def verify_antigravity_desktop_context(project, session, *, bootstrap_text,
        created_at, deadline, app_data_dir=None, software_input=None,
        metadata=None, metadata_fetcher=None, expected_project_id=None,
        expected_sidecar_id=None, config_dir=None, home=None):
    """Verify a fresh Antigravity conversation launched with the exact bootstrap and workspace."""
    if (not isinstance(session, str) or not _SESSION.fullmatch(session)
            or not isinstance(bootstrap_text, str) or not bootstrap_text.strip()
            or any(type(value) not in (int, float) or not math.isfinite(value)
                   for value in (created_at, deadline)) or created_at >= deadline):
        raise ValueError('Thiếu bootstrap nền hoặc thời hạn mở phiên Antigravity hợp lệ.')
    _check_software_input(software_input)
    project = canonical_project(project)
    raw_metadata = metadata
    if raw_metadata is None and callable(metadata_fetcher):
        raw_metadata = metadata_fetcher(session)
    scope_proof = verify_antigravity_metadata_scope(
        project, session, raw_metadata,
        expected_project_id=expected_project_id,
        expected_sidecar_id=expected_sidecar_id,
        config_dir=config_dir,
        home=home,
        created_at=created_at,
        deadline=deadline,
    )
    candidates = _antigravity_transcript_candidates(session, app_data_dir=app_data_dir)
    if len(candidates) != 1:
        raise ValueError('Chưa xác định được duy nhất transcript native Antigravity mới.')
    try:
        with candidates[0].open('rb') as stream:
            raw = stream.read(_MAX_NATIVE_BYTES + 1)
        if len(raw) > _MAX_NATIVE_BYTES:
            raise ValueError('Transcript vượt giới hạn kiểm chứng phiên Antigravity mới.')
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if not rows or any(not isinstance(row, dict) for row in rows):
            raise ValueError('Transcript native Antigravity không hợp lệ.')
        born, notified, session_start_seen = None, False, False
        for row in rows:
            row_type = row.get('type')
            if row_type == 'SYSTEM_MESSAGE':
                if (born is not None and not session_start_seen
                        and _antigravity_session_start_hook_message(row, project, session)):
                    session_start_seen = True
                    continue
                content = row.get('content', '')
                if (born is not None and software_input is not None and not notified
                        and isinstance(content, str) and software_input in content):
                    notified = True
                    continue
                raise ValueError('Phiên Antigravity có tin hệ thống ngoài phạm vi mở mới.')
            if row_type != 'USER_INPUT':
                if born is None and row_type == 'PLANNER_RESPONSE':
                    raise ValueError('Có ngữ cảnh trước bootstrap Antigravity; không nhận hội thoại cũ.')
                continue
            content = row.get('content', '')
            if not isinstance(content, str):
                raise ValueError('Nội dung USER_INPUT Antigravity không hợp lệ.')
            match = _AGY_USER_REQUEST.search(content)
            inner = match.group(1) if match else content.strip()
            if born is None:
                if inner != bootstrap_text.strip():
                    raise ValueError('Bootstrap native Antigravity không khớp yêu cầu đã khóa.')
                born = _agy_parse_iso(row.get('created_at'))
                if not (created_at - 2) <= born.timestamp() <= deadline:
                    raise ValueError('Phiên Antigravity nằm ngoài thời hạn mở mới.')
            else:
                if software_input is not None and not notified and inner == software_input:
                    notified = True
                    continue
                raise ValueError('Phiên Antigravity đã có lời chủ khác; không còn ngữ cảnh độc lập.')
        if born is None:
            raise ValueError('Chưa thấy bootstrap native Antigravity đúng yêu cầu.')
    except (OSError, UnicodeError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError('Không đọc/xác minh được transcript native Antigravity mới.') from error
    proof = dict(
        session_id=session,
        project=project,
        project_id=scope_proof['project_id'],
        workspace_verified=True,
        entrypoint='antigravity-desktop',
        bootstrap_sha256=hashlib.sha256(bootstrap_text.encode('utf-8')).hexdigest(),
        native_transcript_sha256=hashlib.sha256(raw).hexdigest(),
        native_created_at=born.timestamp(),
    )
    if 'sidecar_id' in scope_proof:
        proof['sidecar_id'] = scope_proof['sidecar_id']
    return proof
