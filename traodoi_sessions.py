"""Cross-platform, strictly read-only native session discovery for Claude, Codex, and Antigravity.

Helps the owner unambiguously identify which chat session to lock without guessing raw UUIDs:
- Claude: Desktop ``local_*.json`` (macOS + Windows) + bounded CLI ``~/.claude/projects/*/*.jsonl``
  + live listener verification (``claude_listeners``).
- Codex: read-only ``state_*.sqlite`` (dynamic column probing for forward compatibility)
  + ``session_index.jsonl`` + bounded ``sessions/*/*/*/rollout-*.jsonl`` fallback.
- Antigravity: read-only ``conversation_summaries.db`` (excluding subagents)
  + bounded ``brain/<id>/.system_generated/logs/transcript.jsonl`` fallback.

Never writes to or locks any agent database/file; excludes subagents and TraoDoi audit
secondary recipients so they cannot be accidentally pinned as primary sessions.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from urllib.parse import unquote, urlparse

from traodoi_agents import AI_AGENTS
from traodoi_bridge import (
    InvalidStateError,
    RuntimePaths,
    _process_birth,
    _read_antigravity_binding,
    _read_app,
    _read_bindings,
    canonical_project,
    read_mapping,
)
from traodoi_session_lock import locked_entry, short_session_id

_HEAD_BYTES = 32 * 1024
_TAIL_BYTES = 64 * 1024
_MAX_DESKTOP_JSON_BYTES = 4 * 1024 * 1024
_MAX_DESKTOP_FILES = 4096
_SQLITE_TIMEOUT = 0.35

_AGY_USER_REQUEST = re.compile(r'<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>', re.DOTALL)
_AGY_FRAC_NS = re.compile(r'(\.\d{6})\d+')
_NOISE_PREFIXES = (
    '[TRAODOI_WAKE]',
    '[TRAODOI_LAUNCH]',
    '[TRAODOI_AUDIT]',
    '<scheduled-task ',
    '<task-notification>',
    '<external_',
    '<environment_context>',
    '# AGENTS.md instructions',
    '<subagent',
    '<agent_notification',
    'READY_FILE:',
)


def _clean_snippet(text, *, max_len: int = 120) -> str:
    if not isinstance(text, str):
        return ''
    cleaned = ' '.join(text.split()).strip()
    if not cleaned:
        return ''
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + '…'


def _is_noise_prompt(text: str) -> bool:
    stripped = text.lstrip()
    return not stripped or stripped.startswith(_NOISE_PREFIXES)


def _safe_canonical(path_value) -> str | None:
    if not isinstance(path_value, str) or not path_value.strip():
        return None
    try:
        return canonical_project(path_value.strip())
    except (InvalidStateError, OSError, ValueError):
        return None


def _file_uri_to_local(uri: str) -> str | None:
    if not isinstance(uri, str) or not uri.strip():
        return None
    if not uri.startswith('file://'):
        return uri.strip()
    parsed = urlparse(uri)
    path = unquote(parsed.path or '')
    if os.name == 'nt':
        if parsed.netloc and parsed.netloc.lower() != 'localhost':
            return '\\\\' + parsed.netloc + path.replace('/', '\\')
        if re.match(r'^/[A-Za-z]:', path):
            path = path[1:]
    return path or None


def _parse_timestamp(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        val = float(value)
        if val <= 0:
            return None
        # Convert millisecond or nanosecond epochs to seconds.
        if val > 1e15:
            return val / 1e9
        if val > 1e12:
            return val / 1e3
        return val
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            num = float(raw)
            return _parse_timestamp(num)
        except ValueError:
            pass
        cleaned = _AGY_FRAC_NS.sub(r'\1', raw)
        if cleaned.endswith('Z'):
            cleaned = cleaned[:-1] + '+00:00'
        try:
            dt = datetime.fromisoformat(cleaned)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return None
    return None


def format_relative_time(ts: float | None, *, now: float | None = None) -> str:
    if ts is None or ts <= 0:
        return 'Không rõ thời gian'
    ref = time.time() if now is None else float(now)
    diff = max(0.0, ref - ts)
    local_str = datetime.fromtimestamp(ts).strftime('%H:%M %d/%m')
    if diff < 60:
        return f'vừa xong · {local_str}'
    if diff < 3600:
        return f'{int(diff // 60)} phút trước · {local_str}'
    if diff < 86400:
        return f'{int(diff // 3600)} giờ trước · {local_str}'
    return f'{int(diff // 86400)} ngày trước · {local_str}'


def _read_head_tail_lines(path: Path, *, head_bytes: int = _HEAD_BYTES, tail_bytes: int = _TAIL_BYTES) -> tuple[list[bytes], list[bytes]]:
    try:
        with path.open('rb') as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            if size <= head_bytes + tail_bytes:
                stream.seek(0)
                lines = stream.read().splitlines()
                return lines, lines
            stream.seek(0)
            head_raw = stream.read(head_bytes)
            head_lines = head_raw.splitlines()
            if head_lines and not head_raw.endswith((b'\n', b'\r')):
                head_lines = head_lines[:-1]
            stream.seek(max(0, size - tail_bytes))
            tail_raw = stream.read()
            tail_lines = tail_raw.splitlines()
            if tail_lines:
                tail_lines = tail_lines[1:]
            return head_lines, tail_lines
    except OSError:
        return [], []


def _claude_listener_live(paths: RuntimePaths | None, project: str, session_id: str) -> bool | None:
    if paths is None or not session_id:
        return None
    try:
        record = read_mapping(paths.claude_listener_file(project, session_id))
        if not record:
            return False
        pid = record.get('pid')
        birth = record.get('birth')
        if (
            record.get('version') != 1
            or record.get('project') != project
            or record.get('session') != session_id
            or record.get('phase') != 'waiting'
            or type(pid) is not int
            or not 0 < pid <= 0xFFFFFFFF
            or not isinstance(birth, str)
            or not birth
        ):
            return False
        return _process_birth(pid) == birth
    except (InvalidStateError, OSError, ValueError):
        return False


def _is_audit_session(paths: RuntimePaths | None, project: str, agent: str, session_id: str, *, core=None) -> bool:
    if paths is None or not session_id:
        return False
    if core is None:
        try:
            import traodoi as core_mod
            core = core_mod
        except Exception:
            core = None
    if core is None:
        return False
    try:
        from traodoi_audit_dispatch import AuditDispatcher
        if AuditDispatcher(paths, core=core).route(project, agent, session_id):
            return True
    except Exception:
        pass
    if agent == 'claude' and hasattr(core, '_audit_recipient_state'):
        try:
            if core._audit_recipient_state(paths, project, session_id):
                return True
        except Exception:
            pass
    return False


def _claude_desktop_roots(*, env=None, home=None) -> list[Path]:
    env_map = os.environ if env is None else env
    user_home = Path(home) if home is not None else Path.home()
    roots: list[Path] = []
    if sys.platform == 'darwin':
        roots.append(user_home / 'Library' / 'Application Support' / 'Claude' / 'claude-code-sessions')
    elif os.name == 'nt':
        local_app = env_map.get('LOCALAPPDATA')
        if local_app:
            claude_data = Path(local_app) / 'Claude-Data'
            if claude_data.is_dir():
                for child in claude_data.iterdir():
                    cand = child / 'claude-code-sessions'
                    if cand.is_dir():
                        roots.append(cand)
        roaming = env_map.get('APPDATA')
        if roaming:
            roots.append(Path(roaming) / 'Claude' / 'claude-code-sessions')
    else:
        roots.append(user_home / '.config' / 'Claude' / 'claude-code-sessions')
    return [r for r in roots if r.is_dir()]


def _claude_text_from_content(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get('type') == 'text' and isinstance(item.get('text'), str):
                parts.append(item['text'])
        return '\n'.join(parts)
    return ''


def _inspect_claude_jsonl(path: Path) -> dict:
    head_lines, tail_lines = _read_head_tail_lines(path)
    cwd = None
    entrypoint = None
    custom_title = None
    first_prompt = ''
    last_prompt = ''
    is_sidechain = False
    created_at = None
    updated_at = None

    for raw in head_lines:
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(row, dict):
            continue
        if row.get('isSidechain') is True:
            is_sidechain = True
        if not cwd and isinstance(row.get('cwd'), str) and row['cwd'].strip():
            cwd = row['cwd'].strip()
        if not entrypoint and isinstance(row.get('entrypoint'), str):
            entrypoint = row['entrypoint']
        if created_at is None and row.get('timestamp'):
            created_at = _parse_timestamp(row.get('timestamp'))
        t = row.get('type')
        if t == 'custom-title' and isinstance(row.get('customTitle'), str) and row['customTitle'].strip():
            custom_title = row['customTitle'].strip()
        elif t == 'user' and not first_prompt and not row.get('isMeta'):
            msg = row.get('message')
            content = msg.get('content') if isinstance(msg, dict) else None
            txt = _claude_text_from_content(content)
            if txt and not _is_noise_prompt(txt):
                first_prompt = _clean_snippet(txt)

    for raw in reversed(tail_lines):
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(row, dict):
            continue
        if updated_at is None and row.get('timestamp'):
            updated_at = _parse_timestamp(row.get('timestamp'))
        t = row.get('type')
        if not custom_title and t == 'custom-title' and isinstance(row.get('customTitle'), str) and row['customTitle'].strip():
            custom_title = row['customTitle'].strip()
        if not last_prompt and t == 'last-prompt':
            for key in ('lastPrompt', 'prompt', 'text'):
                val = row.get(key)
                if isinstance(val, str) and not _is_noise_prompt(val):
                    last_prompt = _clean_snippet(val)
                    break
        if not last_prompt and t == 'user' and not row.get('isMeta'):
            msg = row.get('message')
            content = msg.get('content') if isinstance(msg, dict) else None
            txt = _claude_text_from_content(content)
            if txt and not _is_noise_prompt(txt):
                last_prompt = _clean_snippet(txt)

    try:
        st = path.stat()
        if updated_at is None:
            updated_at = st.st_mtime
        if created_at is None:
            created_at = st.st_mtime
    except OSError:
        pass

    return {
        'cwd': cwd,
        'entrypoint': entrypoint,
        'title': custom_title or '',
        'first_prompt': first_prompt,
        'last_prompt': last_prompt or first_prompt,
        'is_sidechain': is_sidechain,
        'created_at': created_at,
        'updated_at': updated_at,
    }


def _find_claude_jsonl(session_id: str, *, claude_home: Path | None = None) -> Path | None:
    base = claude_home or Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude').expanduser()
    projects_dir = base / 'projects'
    if not projects_dir.is_dir():
        return None
    matches = list(projects_dir.glob('*/' + session_id + '.jsonl'))
    return matches[0] if len(matches) == 1 else None


def discover_claude_sessions(
    project,
    *,
    paths: RuntimePaths | None = None,
    include_archived: bool = False,
    limit: int = 30,
    claude_home: Path | None = None,
    desktop_roots: list[Path] | None = None,
    core=None,
) -> list[dict]:
    target = canonical_project(project)
    by_sid: dict[str, dict] = {}
    base_claude = claude_home or Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude').expanduser()

    # 1. Claude Desktop session metadata files (macOS & Windows)
    roots = desktop_roots if desktop_roots is not None else _claude_desktop_roots()
    seen_files = 0
    for root in roots:
        if not root.is_dir():
            continue
        try:
            files = list(root.glob('*/*/local_*.json'))
        except OSError:
            continue
        for path in files:
            seen_files += 1
            if seen_files > _MAX_DESKTOP_FILES:
                break
            try:
                if path.stat().st_size > _MAX_DESKTOP_JSON_BYTES:
                    continue
                row = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if not isinstance(row, dict):
                continue
            sid = row.get('cliSessionId')
            if not isinstance(sid, str) or not sid.strip():
                continue
            archived = bool(row.get('isArchived'))
            if archived and not include_archived:
                continue
            cwd_canon = _safe_canonical(row.get('cwd'))
            origin_canon = _safe_canonical(row.get('originCwd'))
            extras = set()
            for key in ('additionalDirectories', 'additionalWorkingDirectories', 'workspaceFolders'):
                items = row.get(key)
                if isinstance(items, list):
                    for item in items:
                        c = _safe_canonical(item)
                        if c:
                            extras.add(c)
            if target not in {cwd_canon, origin_canon} and target not in extras:
                continue
            title = _clean_snippet(row.get('title') or '', max_len=120)
            updated = _parse_timestamp(row.get('lastActivityAt') or row.get('lastFocusedAt') or row.get('createdAt'))
            created = _parse_timestamp(row.get('createdAt'))
            item = {
                'agent': 'claude',
                'session_id': sid,
                'title': title,
                'first_prompt': '',
                'last_prompt': '',
                'updated_at': updated,
                'created_at': created,
                'cwd': cwd_canon or origin_canon or target,
                'source': 'Claude Desktop',
                'archived': archived,
                'step_count': None,
                'run_status': None,
                'listener_live': _claude_listener_live(paths, target, sid),
                'local_id': row.get('sessionId') if isinstance(row.get('sessionId'), str) else None,
            }
            prev = by_sid.get(sid)
            if prev is None or (updated or 0.0) > (prev.get('updated_at') or 0.0):
                by_sid[sid] = item

    # 2. Enrich desktop entries & add Claude CLI sessions from ~/.claude/projects/*/*.jsonl
    projects_dir = base_claude / 'projects'
    if projects_dir.is_dir():
        jsonl_files: list[Path] = []
        try:
            for proj_dir in projects_dir.iterdir():
                if not proj_dir.is_dir():
                    continue
                for jf in proj_dir.glob('*.jsonl'):
                    jsonl_files.append(jf)
        except OSError:
            jsonl_files = []
        # Sort by mtime desc and bound scan to keep UI snappy.
        jsonl_files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
        for jf in jsonl_files[:150]:
            sid = jf.stem
            if not sid:
                continue
            if sid in by_sid:
                meta = _inspect_claude_jsonl(jf)
                if not by_sid[sid]['title'] and meta['title']:
                    by_sid[sid]['title'] = _clean_snippet(meta['title'])
                if meta['first_prompt']:
                    by_sid[sid]['first_prompt'] = meta['first_prompt']
                if meta['last_prompt']:
                    by_sid[sid]['last_prompt'] = meta['last_prompt']
                if meta['updated_at'] and (by_sid[sid]['updated_at'] or 0.0) < meta['updated_at']:
                    by_sid[sid]['updated_at'] = meta['updated_at']
                continue
            meta = _inspect_claude_jsonl(jf)
            if meta['is_sidechain']:
                continue
            if _safe_canonical(meta['cwd']) != target:
                continue
            by_sid[sid] = {
                'agent': 'claude',
                'session_id': sid,
                'title': _clean_snippet(meta['title'] or meta['first_prompt'] or f'Phiên Claude {short_session_id(sid)}'),
                'first_prompt': meta['first_prompt'],
                'last_prompt': meta['last_prompt'],
                'updated_at': meta['updated_at'],
                'created_at': meta['created_at'],
                'cwd': target,
                'source': 'Claude Desktop' if meta['entrypoint'] == 'claude-desktop' else 'Claude CLI',
                'archived': False,
                'step_count': None,
                'run_status': None,
                'listener_live': _claude_listener_live(paths, target, sid),
                'local_id': None,
            }

        # Ensure matched Claude Desktop sessions of THIS project always get prompt previews
        # even when global transcript count across all projects exceeds 150.
        enriched = 0
        for sid, item in by_sid.items():
            if enriched >= 25:
                break
            if item.get('first_prompt'):
                continue
            jf = _find_claude_jsonl(sid, claude_home=base_claude)
            if jf:
                enriched += 1
                meta = _inspect_claude_jsonl(jf)
                if not item['title'] and meta['title']:
                    item['title'] = _clean_snippet(meta['title'])
                if meta['first_prompt']:
                    item['first_prompt'] = meta['first_prompt']
                if meta['last_prompt']:
                    item['last_prompt'] = meta['last_prompt']
                if meta['updated_at'] and (item['updated_at'] or 0.0) < meta['updated_at']:
                    item['updated_at'] = meta['updated_at']

    return _finalize_discovered('claude', target, by_sid, paths=paths, limit=limit, core=core)


def _codex_sqlite_files(codex_home: Path) -> list[Path]:
    files = list(codex_home.glob('state_*.sqlite'))
    def _ver(p: Path) -> int:
        m = re.search(r'state_(\d+)\.sqlite$', p.name)
        return int(m.group(1)) if m else 0
    files.sort(key=_ver, reverse=True)
    return files


def _inspect_codex_rollout(path: Path) -> dict | None:
    head_lines, tail_lines = _read_head_tail_lines(path)
    if not head_lines:
        return None
    try:
        header = json.loads(head_lines[0])
    except (ValueError, UnicodeError):
        return None
    meta = header.get('payload') if isinstance(header, dict) else None
    if not isinstance(meta, dict) or header.get('type') != 'session_meta':
        return None
    sid = meta.get('id') or meta.get('session_id')
    if not isinstance(sid, str) or not sid:
        return None
    thread_source = meta.get('thread_source')
    if thread_source and thread_source not in ('user',):
        return None
    cwd = _safe_canonical(meta.get('cwd'))
    originator = meta.get('originator') or 'Codex'
    created_at = _parse_timestamp(meta.get('timestamp'))
    first_prompt = ''
    last_prompt = ''
    updated_at = created_at

    def _extract_user_text(row: dict) -> str:
        p = row.get('payload')
        if row.get('type') != 'response_item' or not isinstance(p, dict):
            return ''
        if p.get('type') != 'message' or p.get('role') != 'user':
            return ''
        content = p.get('content')
        if not isinstance(content, list):
            return ''
        txt = '\n'.join(
            item.get('text', '')
            for item in content
            if isinstance(item, dict) and item.get('type') in ('input_text', 'text')
        )
        return '' if _is_noise_prompt(txt) else _clean_snippet(txt)

    for raw in head_lines[1:]:
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeError):
            continue
        if isinstance(row, dict):
            txt = _extract_user_text(row)
            if txt:
                first_prompt = txt
                break

    for raw in reversed(tail_lines):
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(row, dict):
            continue
        if updated_at is None and row.get('timestamp'):
            updated_at = _parse_timestamp(row.get('timestamp'))
        txt = _extract_user_text(row)
        if txt:
            last_prompt = txt
            ts = _parse_timestamp(row.get('timestamp'))
            if ts:
                updated_at = max(updated_at or 0.0, ts)
            break

    try:
        mtime = path.stat().st_mtime
        if updated_at is None or mtime > updated_at:
            updated_at = mtime
    except OSError:
        pass

    return {
        'session_id': sid,
        'cwd': cwd,
        'originator': originator,
        'first_prompt': first_prompt,
        'last_prompt': last_prompt or first_prompt,
        'created_at': created_at,
        'updated_at': updated_at,
    }


def discover_codex_sessions(
    project,
    *,
    paths: RuntimePaths | None = None,
    include_archived: bool = False,
    limit: int = 30,
    codex_home: Path | None = None,
    core=None,
) -> list[dict]:
    target = canonical_project(project)
    base = codex_home or Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex').expanduser()
    by_sid: dict[str, dict] = {}

    # 1. Read session_index.jsonl for custom thread_name mapping (fast, small).
    index_names: dict[str, tuple[str, float | None]] = {}
    idx_path = base / 'session_index.jsonl'
    if idx_path.is_file():
        try:
            for line in idx_path.read_text(encoding='utf-8', errors='replace').splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                if isinstance(rec, dict) and isinstance(rec.get('id'), str):
                    name = _clean_snippet(rec.get('thread_name') or '', max_len=120)
                    ts = _parse_timestamp(rec.get('updated_at'))
                    index_names[rec['id']] = (name, ts)
        except (OSError, ValueError):
            pass

    # 2. Primary: read-only SQLite snapshot from state_*.sqlite
    sqlite_ok = False
    for db_path in _codex_sqlite_files(base):
        con = None
        try:
            con = sqlite3.connect(f'{db_path.resolve().as_uri()}?mode=ro', uri=True, timeout=_SQLITE_TIMEOUT)
            con.execute('PRAGMA query_only = ON')
            cols = {r[1] for r in con.execute('PRAGMA table_info(threads)').fetchall()}
            if not {'id', 'cwd'}.issubset(cols):
                continue
            wanted = [
                c for c in (
                    'id', 'cwd', 'name', 'title', 'first_user_message', 'preview',
                    'updated_at', 'updated_at_ms', 'created_at', 'created_at_ms',
                    'archived', 'thread_source', 'originator', 'rollout_path',
                )
                if c in cols
            ]
            where_parts = []
            if 'archived' in cols and not include_archived:
                where_parts.append('(archived IS NULL OR archived = 0)')
            if 'thread_source' in cols:
                where_parts.append("(thread_source IS NULL OR thread_source = '' OR thread_source = 'user')")
            where_sql = (' WHERE ' + ' AND '.join(where_parts)) if where_parts else ''
            order_col = 'updated_at_ms' if 'updated_at_ms' in cols else ('updated_at' if 'updated_at' in cols else 'rowid')
            rows = con.execute(f'SELECT {", ".join(wanted)} FROM threads{where_sql} ORDER BY {order_col} DESC LIMIT 2000').fetchall()
            sqlite_ok = True
            for raw_row in rows:
                rec = dict(zip(wanted, raw_row))
                sid = rec.get('id')
                if not isinstance(sid, str) or not sid:
                    continue
                tsrc = rec.get('thread_source')
                if isinstance(tsrc, str) and tsrc and tsrc != 'user':
                    continue
                archived = bool(rec.get('archived'))
                if archived and not include_archived:
                    continue
                if _safe_canonical(rec.get('cwd')) != target:
                    continue
                idx_name, idx_ts = index_names.get(sid, ('', None))
                title = _clean_snippet(
                    rec.get('name') or idx_name or rec.get('title') or rec.get('first_user_message') or rec.get('preview') or '',
                    max_len=120,
                )
                first_prompt = _clean_snippet(rec.get('first_user_message') or rec.get('title') or rec.get('preview') or '')
                updated = _parse_timestamp(rec.get('updated_at_ms') or rec.get('updated_at') or idx_ts)
                created = _parse_timestamp(rec.get('created_at_ms') or rec.get('created_at'))
                originator = rec.get('originator') or 'Codex'
                by_sid[sid] = {
                    'agent': 'codex',
                    'session_id': sid,
                    'title': title or f'Phiên Codex {short_session_id(sid)}',
                    'first_prompt': first_prompt,
                    'last_prompt': first_prompt,
                    'updated_at': updated,
                    'created_at': created,
                    'cwd': target,
                    'source': str(originator),
                    'archived': archived,
                    'step_count': None,
                    'run_status': None,
                    'listener_live': None,
                    'local_id': None,
                    '_rollout_path': rec.get('rollout_path') if isinstance(rec.get('rollout_path'), str) else None,
                }
            break
        except (sqlite3.Error, OSError):
            continue
        finally:
            if con is not None:
                try:
                    con.close()
                except sqlite3.Error:
                    pass

    # 3. Fallback when SQLite unavailable: scan recent rollout-*.jsonl files.
    if not sqlite_ok:
        sessions_dir = base / 'sessions'
        if sessions_dir.is_dir():
            rollouts = list(sessions_dir.glob('*/*/*/rollout-*.jsonl'))
            rollouts.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
            for rf in rollouts[:100]:
                info = _inspect_codex_rollout(rf)
                if not info or info['cwd'] != target:
                    continue
                sid = info['session_id']
                idx_name, _ = index_names.get(sid, ('', None))
                by_sid[sid] = {
                    'agent': 'codex',
                    'session_id': sid,
                    'title': idx_name or info['first_prompt'] or f'Phiên Codex {short_session_id(sid)}',
                    'first_prompt': info['first_prompt'],
                    'last_prompt': info['last_prompt'],
                    'updated_at': info['updated_at'],
                    'created_at': info['created_at'],
                    'cwd': target,
                    'source': str(info['originator']),
                    'archived': False,
                    'step_count': None,
                    'run_status': None,
                    'listener_live': None,
                    'local_id': None,
                }

    return _finalize_discovered('codex', target, by_sid, paths=paths, limit=limit, core=core)


def _antigravity_data_roots(*, app_data_dir: Path | str | None = None) -> list[Path]:
    roots: list[Path] = []
    for raw in (app_data_dir, os.environ.get('ANTIGRAVITY_APP_DATA_DIR')):
        if raw:
            roots.append(Path(raw).expanduser())
    gemini = Path.home() / '.gemini'
    for name in ('antigravity', 'antigravity-ide', 'antigravity-cli'):
        roots.append(gemini / name)
    seen, found = set(), []
    for r in roots:
        key = str(r).casefold() if os.name == 'nt' else str(r)
        if key not in seen and r.is_dir():
            seen.add(key)
            found.append(r)
    return found


def _inspect_antigravity_transcript(path: Path) -> dict:
    head_lines, tail_lines = _read_head_tail_lines(path)
    first_prompt = ''
    last_prompt = ''
    created_at = None
    updated_at = None

    def _extract_user_input(row: dict) -> str:
        if row.get('type') != 'USER_INPUT' or row.get('source') != 'USER_EXPLICIT':
            return ''
        content = row.get('content')
        if not isinstance(content, str):
            return ''
        m = _AGY_USER_REQUEST.search(content)
        inner = m.group(1) if m else content
        return '' if _is_noise_prompt(inner) else _clean_snippet(inner)

    for raw in head_lines:
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeError):
            continue
        if isinstance(row, dict):
            txt = _extract_user_input(row)
            if txt:
                first_prompt = txt
                created_at = _parse_timestamp(row.get('created_at'))
                break

    for raw in reversed(tail_lines):
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeError):
            continue
        if isinstance(row, dict):
            txt = _extract_user_input(row)
            if txt:
                last_prompt = txt
                updated_at = _parse_timestamp(row.get('created_at'))
                break

    try:
        mtime = path.stat().st_mtime
        if updated_at is None:
            updated_at = mtime
        if created_at is None:
            created_at = mtime
    except OSError:
        pass

    return {
        'first_prompt': first_prompt,
        'last_prompt': last_prompt or first_prompt,
        'created_at': created_at,
        'updated_at': updated_at,
    }


def _agy_run_status_label(raw) -> str | None:
    if not isinstance(raw, str) or not raw:
        return None
    if 'RUNNING' in raw:
        return 'ĐANG CHẠY'
    if 'IDLE' in raw:
        return 'Rảnh'
    return raw


def discover_antigravity_sessions(
    project,
    *,
    paths: RuntimePaths | None = None,
    include_archived: bool = False,
    limit: int = 30,
    app_data_dir: Path | str | None = None,
    core=None,
) -> list[dict]:
    target = canonical_project(project)
    by_sid: dict[str, dict] = {}
    roots = _antigravity_data_roots(app_data_dir=app_data_dir)

    for root in roots:
        db_path = root / 'conversation_summaries.db'
        if not db_path.is_file():
            continue
        con = None
        try:
            con = sqlite3.connect(f'{db_path.resolve().as_uri()}?mode=ro', uri=True, timeout=_SQLITE_TIMEOUT)
            con.execute('PRAGMA query_only = ON')
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if 'conversation_summaries' not in tables:
                continue
            cols = {r[1] for r in con.execute('PRAGMA table_info(conversation_summaries)').fetchall()}
            if 'conversation_id' not in cols:
                continue
            wanted = [
                c for c in (
                    'conversation_id', 'title', 'preview', 'step_count',
                    'last_modified_time', 'last_user_input_time', 'workspace_uris',
                    'status', 'parent_conversation_id', 'nesting_depth', 'killed',
                )
                if c in cols
            ]
            where_parts = []
            if 'parent_conversation_id' in cols:
                where_parts.append("(parent_conversation_id IS NULL OR parent_conversation_id = '')")
            if 'nesting_depth' in cols:
                where_parts.append('(nesting_depth IS NULL OR nesting_depth = 0)')
            if 'killed' in cols and not include_archived:
                where_parts.append('(killed IS NULL OR killed = 0)')
            where_sql = (' WHERE ' + ' AND '.join(where_parts)) if where_parts else ''
            order_col = 'last_modified_time' if 'last_modified_time' in cols else 'rowid'
            rows = con.execute(
                f'SELECT {", ".join(wanted)} FROM conversation_summaries{where_sql} ORDER BY {order_col} DESC LIMIT 1500'
            ).fetchall()

            archived_map: dict[str, bool] = {}
            user_body_map: dict[str, str] = {}
            if 'conversations_fts' in tables:
                try:
                    fts_cols = {r[1] for r in con.execute('PRAGMA table_info(conversations_fts)').fetchall()}
                    if {'conversation_id', 'archived'}.issubset(fts_cols):
                        for cid, arch in con.execute(
                            'SELECT conversation_id, MAX(archived) FROM conversations_fts GROUP BY conversation_id'
                        ).fetchall():
                            if isinstance(cid, str):
                                archived_map[cid] = bool(arch)
                    if {'conversation_id', 'chunk_index', 'user_body'}.issubset(fts_cols):
                        for cid, body in con.execute(
                            'SELECT conversation_id, user_body FROM conversations_fts WHERE chunk_index = 0'
                        ).fetchall():
                            if isinstance(cid, str) and isinstance(body, str) and not _is_noise_prompt(body):
                                user_body_map[cid] = _clean_snippet(body)
                except sqlite3.Error:
                    pass

            for raw_row in rows:
                rec = dict(zip(wanted, raw_row))
                cid = rec.get('conversation_id')
                if not isinstance(cid, str) or not cid:
                    continue
                # Exclude subagents / nested conversations.
                parent_id = rec.get('parent_conversation_id')
                if isinstance(parent_id, str) and parent_id.strip():
                    continue
                depth = rec.get('nesting_depth')
                if isinstance(depth, int) and depth > 0:
                    continue
                killed = bool(rec.get('killed'))
                archived = killed or archived_map.get(cid, False)
                if archived and not include_archived:
                    continue

                raw_uris = rec.get('workspace_uris')
                uri_list = []
                if isinstance(raw_uris, str) and raw_uris.strip():
                    try:
                        parsed = json.loads(raw_uris)
                        if isinstance(parsed, list):
                            uri_list = [u for u in parsed if isinstance(u, str)]
                    except ValueError:
                        pass
                matched = False
                for uri in uri_list:
                    local = _file_uri_to_local(uri)
                    if _safe_canonical(local) == target:
                        matched = True
                        break
                if not matched:
                    continue

                title = _clean_snippet(rec.get('title') or rec.get('preview') or '', max_len=120)
                updated = _parse_timestamp(rec.get('last_user_input_time') or rec.get('last_modified_time'))
                snippet = user_body_map.get(cid, '')
                if not snippet:
                    tpath = root / 'brain' / cid / '.system_generated' / 'logs' / 'transcript.jsonl'
                    if tpath.is_file():
                        tmeta = _inspect_antigravity_transcript(tpath)
                        snippet = tmeta['first_prompt']
                        last_p = tmeta['last_prompt']
                    else:
                        last_p = ''
                else:
                    last_p = snippet
                item = {
                    'agent': 'antigravity',
                    'session_id': cid,
                    'title': title or snippet or f'Phiên Antigravity {short_session_id(cid)}',
                    'first_prompt': snippet,
                    'last_prompt': last_p or snippet,
                    'updated_at': updated,
                    'created_at': None,
                    'cwd': target,
                    'source': 'Antigravity IDE',
                    'archived': archived,
                    'step_count': int(rec['step_count']) if isinstance(rec.get('step_count'), int) else None,
                    'run_status': _agy_run_status_label(rec.get('status')),
                    'listener_live': None,
                    'local_id': None,
                }
                prev = by_sid.get(cid)
                if prev is None or (updated or 0.0) > (prev.get('updated_at') or 0.0):
                    by_sid[cid] = item
        except (sqlite3.Error, OSError):
            continue
        finally:
            if con is not None:
                try:
                    con.close()
                except sqlite3.Error:
                    pass

    return _finalize_discovered('antigravity', target, by_sid, paths=paths, limit=limit, core=core)


def _bound_and_locked_ids(paths: RuntimePaths | None, project: str, agent: str) -> tuple[str | None, str | None, str]:
    if paths is None:
        return None, None, ''
    bound = None
    try:
        app = _read_app(paths, project)
        if app:
            bound = app.get(f'{agent}_session')
        elif agent == 'antigravity':
            bound = _read_antigravity_binding(paths, project).get('antigravity_session')
        else:
            bound = _read_bindings(paths)['projects'].get(project, {}).get(f'{agent}_session')
    except (InvalidStateError, OSError, ValueError):
        bound = None
    locked_sid = None
    locked_lbl = ''
    try:
        entry = locked_entry(paths, project, agent)
        if entry:
            locked_sid = entry['session']
            locked_lbl = entry.get('label') or ''
    except (InvalidStateError, OSError, ValueError):
        pass
    return bound, locked_sid, locked_lbl


def _finalize_discovered(
    agent: str,
    target: str,
    by_sid: dict[str, dict],
    *,
    paths: RuntimePaths | None,
    limit: int,
    core=None,
) -> list[dict]:
    bound_sid, locked_sid, locked_lbl = _bound_and_locked_ids(paths, target, agent)

    # Always include currently bound/locked sessions even if native metadata is missing on disk.
    for special_sid in (locked_sid, bound_sid):
        if special_sid and special_sid not in by_sid:
            by_sid[special_sid] = {
                'agent': agent,
                'session_id': special_sid,
                'title': locked_lbl if (special_sid == locked_sid and locked_lbl) else f'(Chưa thấy metadata đĩa · {short_session_id(special_sid)})',
                'first_prompt': '',
                'last_prompt': '',
                'updated_at': None,
                'created_at': None,
                'cwd': target,
                'source': 'TraoDoi (đang nhớ)',
                'archived': False,
                'step_count': None,
                'run_status': None,
                'listener_live': _claude_listener_live(paths, target, special_sid) if agent == 'claude' else None,
                'local_id': None,
            }

    results: list[dict] = []
    for sid, item in by_sid.items():
        if _is_audit_session(paths, target, agent, sid, core=core) and sid not in (bound_sid, locked_sid):
            continue
        item = dict(item)
        item['is_bound'] = bool(bound_sid and sid == bound_sid)
        item['is_locked'] = bool(locked_sid and sid == locked_sid)
        item['is_audit'] = False
        results.append(item)

    results.sort(
        key=lambda x: (
            1 if x['is_locked'] else 0,
            1 if x['is_bound'] else 0,
            x.get('updated_at') or 0.0,
        ),
        reverse=True,
    )
    trimmed = results[: max(1, int(limit))]
    # Best-effort tail enrichment for top results so two sessions with identical opening greetings stay distinguishable.
    for item in trimmed[:15]:
        rollout_raw = item.pop('_rollout_path', None)
        if agent == 'codex' and isinstance(rollout_raw, str) and rollout_raw:
            rp = Path(rollout_raw)
            if rp.is_file():
                meta = _inspect_codex_rollout(rp)
                if meta and meta.get('last_prompt'):
                    item['last_prompt'] = meta['last_prompt']
        elif agent == 'antigravity':
            for root in _antigravity_data_roots():
                tp = root / 'brain' / item['session_id'] / '.system_generated' / 'logs' / 'transcript.jsonl'
                if tp.is_file():
                    tmeta = _inspect_antigravity_transcript(tp)
                    if tmeta.get('last_prompt'):
                        item['last_prompt'] = tmeta['last_prompt']
                    if not item.get('first_prompt') and tmeta.get('first_prompt'):
                        item['first_prompt'] = tmeta['first_prompt']
                    break
    for item in trimmed[15:]:
        item.pop('_rollout_path', None)
    return trimmed


def discover_sessions(
    project,
    agent: str,
    *,
    paths: RuntimePaths | None = None,
    include_archived: bool = False,
    limit: int = 30,
    core=None,
) -> list[dict]:
    if agent == 'claude':
        return discover_claude_sessions(project, paths=paths, include_archived=include_archived, limit=limit, core=core)
    if agent == 'codex':
        return discover_codex_sessions(project, paths=paths, include_archived=include_archived, limit=limit, core=core)
    if agent == 'antigravity':
        return discover_antigravity_sessions(project, paths=paths, include_archived=include_archived, limit=limit, core=core)
    raise ValueError(f'Mô hình không hợp lệ: {agent!r}')


def lookup_session_info(
    project,
    agent: str,
    session_id: str | None,
    *,
    paths: RuntimePaths | None = None,
    core=None,
) -> dict | None:
    """Fast targeted metadata lookup for one known session ID."""
    if not session_id or agent not in AI_AGENTS:
        return None
    target = canonical_project(project)
    if agent == 'claude':
        for root in _claude_desktop_roots():
            try:
                for path in root.glob('*/*/local_*.json'):
                    try:
                        if path.stat().st_size > _MAX_DESKTOP_JSON_BYTES:
                            continue
                        row = json.loads(path.read_text(encoding='utf-8'))
                    except (OSError, ValueError):
                        continue
                    if isinstance(row, dict) and row.get('cliSessionId') == session_id:
                        jf = _find_claude_jsonl(session_id)
                        jmeta = _inspect_claude_jsonl(jf) if jf else {}
                        return {
                            'agent': 'claude',
                            'session_id': session_id,
                            'title': _clean_snippet(row.get('title') or jmeta.get('title') or '', max_len=120),
                            'first_prompt': jmeta.get('first_prompt', ''),
                            'last_prompt': jmeta.get('last_prompt', ''),
                            'updated_at': _parse_timestamp(row.get('lastActivityAt') or jmeta.get('updated_at')),
                            'source': 'Claude Desktop',
                            'listener_live': _claude_listener_live(paths, target, session_id),
                            'local_id': row.get('sessionId') if isinstance(row.get('sessionId'), str) else None,
                        }
            except OSError:
                continue
        jf = _find_claude_jsonl(session_id)
        if jf:
            jmeta = _inspect_claude_jsonl(jf)
            return {
                'agent': 'claude',
                'session_id': session_id,
                'title': _clean_snippet(jmeta['title'] or jmeta['first_prompt'] or '', max_len=120),
                'first_prompt': jmeta['first_prompt'],
                'last_prompt': jmeta['last_prompt'],
                'updated_at': jmeta['updated_at'],
                'source': 'Claude Desktop' if jmeta['entrypoint'] == 'claude-desktop' else 'Claude CLI',
                'listener_live': _claude_listener_live(paths, target, session_id),
                'local_id': None,
            }
        return None

    if agent == 'codex':
        base = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex').expanduser()
        for db_path in _codex_sqlite_files(base):
            con = None
            try:
                con = sqlite3.connect(f'{db_path.resolve().as_uri()}?mode=ro', uri=True, timeout=_SQLITE_TIMEOUT)
                con.execute('PRAGMA query_only = ON')
                cols = {r[1] for r in con.execute('PRAGMA table_info(threads)').fetchall()}
                if 'id' not in cols:
                    continue
                wanted = [c for c in ('id', 'name', 'title', 'first_user_message', 'preview', 'updated_at', 'updated_at_ms', 'originator') if c in cols]
                row = con.execute(f'SELECT {", ".join(wanted)} FROM threads WHERE id = ? LIMIT 1', (session_id,)).fetchone()
                if row:
                    rec = dict(zip(wanted, row))
                    title = _clean_snippet(rec.get('name') or rec.get('title') or rec.get('first_user_message') or '', max_len=120)
                    first_p = _clean_snippet(rec.get('first_user_message') or rec.get('title') or rec.get('preview') or '')
                    return {
                        'agent': 'codex',
                        'session_id': session_id,
                        'title': title,
                        'first_prompt': first_p,
                        'last_prompt': first_p,
                        'updated_at': _parse_timestamp(rec.get('updated_at_ms') or rec.get('updated_at')),
                        'source': str(rec.get('originator') or 'Codex'),
                        'listener_live': None,
                        'local_id': None,
                    }
            except (sqlite3.Error, OSError):
                continue
            finally:
                if con is not None:
                    try:
                        con.close()
                    except sqlite3.Error:
                        pass
        rollouts = list((base / 'sessions').glob('*/*/*/rollout-*' + session_id + '.jsonl'))
        if len(rollouts) == 1:
            info = _inspect_codex_rollout(rollouts[0])
            if info:
                return {
                    'agent': 'codex',
                    'session_id': session_id,
                    'title': info['first_prompt'],
                    'first_prompt': info['first_prompt'],
                    'last_prompt': info['last_prompt'],
                    'updated_at': info['updated_at'],
                    'source': str(info['originator']),
                    'listener_live': None,
                    'local_id': None,
                }
        return None

    if agent == 'antigravity':
        for root in _antigravity_data_roots():
            db_path = root / 'conversation_summaries.db'
            if db_path.is_file():
                con = None
                try:
                    con = sqlite3.connect(f'{db_path.resolve().as_uri()}?mode=ro', uri=True, timeout=_SQLITE_TIMEOUT)
                    con.execute('PRAGMA query_only = ON')
                    cols = {r[1] for r in con.execute('PRAGMA table_info(conversation_summaries)').fetchall()}
                    if 'conversation_id' in cols:
                        wanted = [c for c in ('conversation_id', 'title', 'preview', 'step_count', 'last_modified_time', 'last_user_input_time', 'status') if c in cols]
                        row = con.execute(
                            f'SELECT {", ".join(wanted)} FROM conversation_summaries WHERE conversation_id = ? LIMIT 1',
                            (session_id,),
                        ).fetchone()
                        if row:
                            rec = dict(zip(wanted, row))
                            tpath = root / 'brain' / session_id / '.system_generated' / 'logs' / 'transcript.jsonl'
                            tmeta = _inspect_antigravity_transcript(tpath) if tpath.is_file() else {}
                            return {
                                'agent': 'antigravity',
                                'session_id': session_id,
                                'title': _clean_snippet(rec.get('title') or rec.get('preview') or tmeta.get('first_prompt', ''), max_len=120),
                                'first_prompt': tmeta.get('first_prompt', ''),
                                'last_prompt': tmeta.get('last_prompt', ''),
                                'updated_at': _parse_timestamp(rec.get('last_user_input_time') or rec.get('last_modified_time') or tmeta.get('updated_at')),
                                'source': 'Antigravity IDE',
                                'step_count': int(rec['step_count']) if isinstance(rec.get('step_count'), int) else None,
                                'run_status': _agy_run_status_label(rec.get('status')),
                                'listener_live': None,
                                'local_id': None,
                            }
                except (sqlite3.Error, OSError):
                    pass
                finally:
                    if con is not None:
                        try:
                            con.close()
                        except sqlite3.Error:
                            pass
            tpath = root / 'brain' / session_id / '.system_generated' / 'logs' / 'transcript.jsonl'
            if tpath.is_file():
                tmeta = _inspect_antigravity_transcript(tpath)
                return {
                    'agent': 'antigravity',
                    'session_id': session_id,
                    'title': tmeta['first_prompt'],
                    'first_prompt': tmeta['first_prompt'],
                    'last_prompt': tmeta['last_prompt'],
                    'updated_at': tmeta['updated_at'],
                    'source': 'Antigravity IDE',
                    'step_count': None,
                    'run_status': None,
                    'listener_live': None,
                    'local_id': None,
                }
        return None
    return None
