"""Pure report contracts plus local, read-only artifact identity checks.

``attachments`` must be the stored records returned by
``traodoi_attachments.validate_attachments(home, records)`` in the caller's
transaction. This helper has no home and cannot establish attachment storage
integrity itself. Verification levels describe the evidence supplied by the
reporter; artifact checks alone do not prove runtime or installation success.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess

from traodoi_agents import AI_AGENTS
from traodoi_attachments import AttachmentError, MAX_ATTACHMENTS, MAX_TOTAL_BYTES, _record


class ReviewContractError(ValueError):
    """A report does not identify the expected artifacts or evidence."""


LEVELS = ('nguon', 'co_lap', 'runtime', 'da_cai')
_AGENTS = frozenset(AI_AGENTS)
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')
_COMMIT = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')
_LABELS = dict(zip(LEVELS, ('nguồn', 'cô lập', 'runtime', 'đã cài')))


def _absolute(value):
    if not isinstance(value, str) or not value or '\x00' in value:
        raise ReviewContractError('Artifact path must be an absolute path')
    try:
        path = Path(value)
        if not path.is_absolute():
            raise ReviewContractError('Artifact path must be an absolute path')
        return str(path.resolve())
    except (OSError, RuntimeError, ValueError) as exc:
        raise ReviewContractError('Invalid artifact path') from exc


def normalize_artifact(value):
    """Normalize one explicitly scoped git checkout or file manifest."""
    if not isinstance(value, dict):
        raise ReviewContractError('Artifact must be an object')
    if value.get('type') == 'git':
        if set(value) != {'type', 'path', 'commit', 'clean'}:
            raise ReviewContractError('Git artifact requires type, path, commit, clean')
        commit = value['commit']
        if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
            raise ReviewContractError('Git artifact requires a full commit hash')
        if value['clean'] is not True:
            raise ReviewContractError('Dirty work must use an explicit file manifest')
        return {'type': 'git', 'path': _absolute(value['path']), 'commit': commit, 'clean': True}
    if value.get('type') != 'files' or set(value) != {'type', 'files'}:
        raise ReviewContractError('Artifact type must be git or files')
    files = value['files']
    if not isinstance(files, list) or not files:
        raise ReviewContractError('File artifact requires a nonempty files list')
    normalized, seen = [], set()
    for item in files:
        if not isinstance(item, dict) or set(item) != {'path', 'sha256'}:
            raise ReviewContractError('Each file requires path and sha256')
        path, digest = _absolute(item['path']), item['sha256']
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ReviewContractError('File artifact requires a SHA-256 hash')
        key = path.casefold() if os.name == 'nt' else path
        if key in seen:
            raise ReviewContractError('File artifact contains a duplicate path')
        seen.add(key)
        normalized.append({'path': path, 'sha256': digest})
    return {'type': 'files', 'files': sorted(normalized, key=lambda item: item['path'])}


def _git(path, *arguments):
    try:
        result = subprocess.run(['git', '--no-optional-locks', '-C', path, *arguments],
                                capture_output=True, text=True, encoding='utf-8',
                                errors='replace', timeout=30, check=False,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReviewContractError('Cannot inspect git artifact') from exc
    if result.returncode:
        raise ReviewContractError('Cannot inspect git artifact')
    return result.stdout.strip()


def verify_artifact(value):
    """Recheck the exact local bytes/HEAD and clean state; never use network."""
    artifact = normalize_artifact(value)
    if artifact['type'] == 'git':
        path = artifact['path']
        if _absolute(_git(path, 'rev-parse', '--show-toplevel')) != path:
            raise ReviewContractError('Git artifact path must identify the checkout root')
        if _git(path, 'rev-parse', '--verify', 'HEAD') != artifact['commit']:
            raise ReviewContractError('Git artifact HEAD changed')
        # Porcelain trusts these index flags and can hide changed tracked bytes.
        # Inspect NUL-delimited tags without refreshing or changing the index;
        # such checkouts must use an explicit file manifest instead.
        entries = _git(path, 'ls-files', '-v', '-z').split('\x00')
        if any(entry and (entry[0] == 'S' or entry[0].islower()) for entry in entries):
            raise ReviewContractError('Git artifact has assume-unchanged or skip-worktree entries')
        if _git(path, 'status', '--porcelain=v1', '--untracked-files=all', '--ignore-submodules=none'):
            raise ReviewContractError('Git artifact is dirty')
    else:
        for item in artifact['files']:
            try:
                digest = hashlib.sha256()
                with Path(item['path']).open('rb') as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(block)
            except OSError as exc:
                raise ReviewContractError('Artifact file is missing or inaccessible') from exc
            if digest.hexdigest() != item['sha256']:
                raise ReviewContractError('Artifact file SHA-256 changed')
    return artifact


def _artifacts(value, *, allow_empty=False):
    if not isinstance(value, dict) or (not value and not allow_empty):
        raise ReviewContractError('Artifacts must be a nonempty executor map')
    if any(agent not in _AGENTS for agent in value):
        raise ReviewContractError('Artifact executor must be claude, codex or antigravity')
    return {agent: normalize_artifact(value[agent]) for agent in sorted(value)}


def artifact_digest(artifacts):
    """Hash the canonical normalized executor map, including executor identity."""
    clean = _artifacts(artifacts, allow_empty=True)
    data = json.dumps(clean, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def expected_artifacts(executions):
    """Read exact artifacts from completed reports in the caller's current cycle."""
    if not isinstance(executions, dict) or not executions or set(executions) - _AGENTS:
        raise ReviewContractError('Current-cycle execution reports are required')
    expected = {}
    for agent, execution in executions.items():
        if not isinstance(execution, dict) or execution.get('status') != 'done':
            raise ReviewContractError('Every current-cycle executor must be done')
        artifacts = _artifacts(execution.get('artifacts'))
        if set(artifacts) != {agent}:
            raise ReviewContractError('Execution must identify exactly its own artifact')
        expected.update(artifacts)
    return {agent: expected[agent] for agent in sorted(expected)}


def _require_evidence(attachments):
    if not isinstance(attachments, (list, tuple)) or not 1 <= len(attachments) <= MAX_ATTACHMENTS:
        raise ReviewContractError('Review PASS requires validated attachment evidence')
    try:
        records = [_record(record) for record in attachments]
        if sum(record['size'] for record in records) > MAX_TOTAL_BYTES:
            raise AttachmentError('Attachment batch exceeds the total byte limit')
        for record in records:
            path = record['path']
            if (not isinstance(path, str) or '\\' in path or ':' in path
                    or not path.startswith('attachments/')
                    or any(part in ('', '.', '..') for part in path.split('/'))
                    or PurePosixPath(path).is_absolute()):
                raise AttachmentError('Invalid stored attachment path')
    except AttachmentError as exc:
        raise ReviewContractError('Review PASS requires validated attachment evidence') from exc


_RUBBER_STAMP_RE = re.compile(
    r"^\s*(?:ok|lgtm|pass|đạt|dat|ổn|on|thấy ổn|thay on|đồng ý|dong y|nhất trí|nhat tri|"
    r"nhìn ổn|nhin on|thấy đúng|thay dung|đã xem báo cáo|da xem bao cao|xem code|"
    r"xác nhận đạt|xac nhan dat|không có lỗi|khong co loi)[\s.!?:,-]*$",
    re.IGNORECASE,
)
_REAL_CMD_CALL_RE = re.compile(
    r"(?:"
    r"\b(?:python3?(?:\.\d+)?|py)\s+(?:-[A-Za-z]|[^\s]+\.py\b)"
    r"|\b(?:pytest|unittest|npm\s+test|npx\s+\S+|node\s+\S+|go\s+test|cargo\s+test|"
    r"git\s+(?:diff|status|show|log|rev-parse|archive|ls-tree)|"
    r"sha256sum|shasum|Get-FileHash|curl|rg|grep|findstr|bash|powershell|pwsh)\b"
    r"|\b[A-Za-z0-9_.-]+\.(?:py|sh|ps1|exe)\b"
    r")",
    re.IGNORECASE,
)
_CONCRETE_OUTCOME_RE = re.compile(
    r"(?:"
    r"\b(?:exit(?:\s+code)?\s*[:=]?\s*\d+|rc\s*[:=]?\s*\d+|ran\s+\d+\s+tests?|"
    r"\d+/\d+\s*(?:pass|ok|đạt|tests?)|\d+\s+(?:passed|failed|errors?|ok|tests?)\b|"
    r"ok\s*\(\d+|0\s+errors?|0\s+failures?)\b"
    r"|\bsha-?256\s*[:=]?\s*[0-9a-f]{12,64}\b"
    r"|(?:==|!=|->|=>)\s*[^\s]{2,}"
    r")",
    re.IGNORECASE,
)
_FILE_LINE_RANGE_RE = re.compile(
    r"\b[A-Za-z0-9_./\\-]+\.(?:py|js|ts|tsx|jsx|json|md|txt|sh|ps1|yaml|yml|toml|cfg|ini|c|h|cpp|go|rs|java|html|css):\d+-\d+\b",
    re.IGNORECASE,
)
_FILE_LINE_CITE_RE = re.compile(
    r"\b[A-Za-z0-9_./\\-]+\.(?:py|js|ts|tsx|jsx|json|md|txt|sh|ps1|yaml|yml|toml|cfg|ini|c|h|cpp|go|rs|java|html|css):\d+(?:-\d+)?\b",
    re.IGNORECASE,
)
_FLUFF_REVIEW_RE = re.compile(
    r"(?:khớp mô tả của executor|khop mo ta cua executor|kiểm tra nhanh|kiem tra nhanh)",
    re.IGNORECASE,
)
_REAL_FILE_PATH_RE = re.compile(
    r"(?:"
    r"[A-Za-z0-9_.-]+\.(?:py|js|ts|tsx|jsx|json|md|txt|log|sh|ps1|yaml|yml|toml|cfg|ini|c|h|cpp|go|rs|java|html|css)(?::\d+(?:-\d+)?)?\b"
    r"|[A-Za-z0-9_.-]+[/\\][A-Za-z0-9_.-]+"
    r")",
    re.IGNORECASE,
)
_HEX_DIGEST_RE = re.compile(r"\b[0-9a-f]{12,64}\b", re.IGNORECASE)
_CONCRETE_EVIDENCE_RE = re.compile(
    r"(?:"
    r"\b(?:exit(?:\s+code)?\s*[:=]?\s*\d+|rc\s*[:=]?\s*\d+|ran\s+\d+\s+tests?|\d+/\d+\s+(?:pass|ok|đạt)|\d+\s+(?:passed|failed))\b"
    r"|\bsha-?256\s*[:=]?\s*[0-9a-f]{12,64}\b"
    r")",
    re.IGNORECASE,
)


def _extract_body_section(body: str, heading_name: str) -> str:
    if not isinstance(body, str) or not body.strip():
        return ""
    lines = body.splitlines()
    collecting = False
    out = []
    target_re = re.compile(rf"^(?:#{{1,6}}\s+)?{re.escape(heading_name)}\s*(?::\s*(.*))?$")
    any_heading_re = re.compile(
        r"^(?:#{1,6}}\s+)?(?:KẾT QUẢ|BẰNG CHỨNG|CÒN VƯỚNG|TỰ KIỂM|PHẢN VÍ DỤ|CHƯA CHỨNG MINH)\s*(?::.*)?$"
    )
    for line in lines:
        stripped = line.strip()
        m = target_re.match(stripped)
        if m:
            collecting = True
            if m.group(1) and m.group(1).strip():
                out.append(m.group(1).strip())
            continue
        if collecting and any_heading_re.match(stripped):
            break
        if collecting and stripped:
            out.append(stripped)
    return "\n".join(out).strip()


def _is_valid_cmd_entry(value: str) -> bool:
    s = value.strip()
    return len(s) >= 4 and not _RUBBER_STAMP_RE.fullmatch(s) and bool(_REAL_CMD_CALL_RE.search(s))


def _is_valid_observed_entry(value: str) -> bool:
    s = value.strip()
    return len(s) >= 4 and not _RUBBER_STAMP_RE.fullmatch(s) and bool(_CONCRETE_OUTCOME_RE.search(s))


def _is_valid_file_or_hash_entry(value: str) -> bool:
    s = value.strip()
    if len(s) < 4 or _RUBBER_STAMP_RE.fullmatch(s):
        return False
    return bool(_REAL_FILE_PATH_RE.search(s) or _HEX_DIGEST_RE.search(s))


def _has_independent_verification(submission: dict, body: str) -> bool:
    """Verify concrete independent verification evidence for blind PASS (Invariant I3)."""
    iv = submission.get('independent_verification')
    if iv is not None:
        if isinstance(iv, dict):
            cmds = iv.get('commands') if 'commands' in iv else iv.get('command')
            observed = iv.get('observed') or iv.get('result') or iv.get('output')
            hashes = iv.get('hashes')
            files_checked = iv.get('files_checked')
            has_cmd = (
                (isinstance(cmds, str) and _is_valid_cmd_entry(cmds))
                or (isinstance(cmds, list) and any(isinstance(c, str) and _is_valid_cmd_entry(c) for c in cmds))
            )
            has_obs = isinstance(observed, str) and _is_valid_observed_entry(observed)
            has_hash = (
                (isinstance(hashes, dict) and any(isinstance(k, str) and isinstance(v, str) and _HEX_DIGEST_RE.search(v) for k, v in hashes.items()))
                or (isinstance(hashes, list) and any(isinstance(h, str) and _HEX_DIGEST_RE.search(h) for h in hashes))
            )
            has_files = (
                isinstance(files_checked, list)
                and any(isinstance(f, str) and _is_valid_file_or_hash_entry(f) for f in files_checked)
            )
            if (has_cmd and has_obs) or has_hash or has_files:
                return True
        elif isinstance(iv, list):
            joined = " ".join(str(x).strip() for x in iv if isinstance(x, str) and x.strip())
            if len(joined) >= 12 and not _RUBBER_STAMP_RE.fullmatch(joined) and (
                (_REAL_CMD_CALL_RE.search(joined) and _CONCRETE_OUTCOME_RE.search(joined))
                or _FILE_LINE_CITE_RE.search(joined)
            ):
                return True
        elif isinstance(iv, str):
            text = iv.strip()
            if len(text) >= 12 and not _RUBBER_STAMP_RE.fullmatch(text) and (
                (_REAL_CMD_CALL_RE.search(text) and _CONCRETE_OUTCOME_RE.search(text))
                or _FILE_LINE_CITE_RE.search(text)
            ):
                return True
        return False

    # Fallback: inspect TỰ KIỂM section of the review body when supplied.
    tu_kiem = _extract_body_section(body, 'TỰ KIỂM')
    if not tu_kiem or len(tu_kiem) < 20 or _RUBBER_STAMP_RE.fullmatch(tu_kiem):
        return False
    if _REAL_CMD_CALL_RE.search(tu_kiem) and _CONCRETE_OUTCOME_RE.search(tu_kiem):
        return True
    if not _FLUFF_REVIEW_RE.search(tu_kiem):
        if _FILE_LINE_RANGE_RE.search(tu_kiem) or len(set(_FILE_LINE_CITE_RE.findall(tu_kiem))) >= 2:
            return True
    return bool(_CONCRETE_EVIDENCE_RE.search(tu_kiem))


def _check_no_copied_executor_prose(body: str, hidden_executor_texts) -> None:
    """Reject strict-blind reviews that copy substantial hidden Executor prose verbatim."""
    if not body or not hidden_executor_texts:
        return
    body_norm = re.sub(r"\s+", " ", body).strip().lower()
    if len(body_norm) < 80:
        return
    for raw in hidden_executor_texts:
        if not isinstance(raw, str):
            continue
        for para in raw.splitlines():
            clean = re.sub(r"\s+", " ", para).strip().lower()
            if len(clean) >= 80 and clean in body_norm:
                raise ReviewContractError(
                    'Strict blind review cannot copy hidden Executor prose verbatim; '
                    'write independent verification findings from source/artifacts'
                )


def _check_not_in_workspace(file_path, project_root) -> None:
    if not file_path or not project_root:
        return
    try:
        fp = Path(file_path).resolve(strict=False)
        root = Path(project_root).resolve(strict=False)
        fp_s = str(fp).replace('\\', '/')
        root_s = str(root).replace('\\', '/').rstrip('/')
        if os.name == 'nt':
            fp_s, root_s = fp_s.casefold(), root_s.casefold()
        if fp_s == root_s or fp_s.startswith(root_s + '/'):
            raise ReviewContractError(
                'Blind review draft/submission must be stored outside the project workspace '
                '(use TRAODOI_HOME/sealed_drafts)'
            )
    except ReviewContractError:
        raise
    except (OSError, RuntimeError, ValueError):
        return


_BLOCKER_TAG_RE = re.compile(r"\[(?:BLOCKER(?:\s+P[01])?|P0|P1)\b", re.IGNORECASE)
_NON_BLOCKING_TAG_RE = re.compile(r"\[(?:NON-BLOCKING(?:\s*/\s*NIT)?|NIT)\b", re.IGNORECASE)


def has_blocker_finding(body: str) -> bool:
    """Return True if ``CÒN VƯỚNG`` (or full body fallback) declares a ``[BLOCKER]`` / ``[P0]`` / ``[P1]`` finding."""
    section = _extract_body_section(body, 'CÒN VƯỚNG') or (body if isinstance(body, str) else '')
    return bool(_BLOCKER_TAG_RE.search(section))


def has_only_non_blocking_findings(body: str) -> bool:
    """Return True if ``CÒN VƯỚNG`` explicitly tags ``[NON-BLOCKING]``/``[NIT]`` with zero ``[BLOCKER]``/``[P0]``/``[P1]``."""
    section = _extract_body_section(body, 'CÒN VƯỚNG')
    if not section:
        return False
    return bool(_NON_BLOCKING_TAG_RE.search(section)) and not bool(_BLOCKER_TAG_RE.search(section))


def validate_convergence_gate(body: str, *, verdict: str | None, cycle: int = 1, convergence_gate: bool = False) -> None:
    """Enforce Brake 2: reject nit-only ``changes_requested`` and scope-lock ``cycle >= 2`` when enabled."""
    if verdict != 'changes_requested':
        return
    if has_only_non_blocking_findings(body):
        raise ReviewContractError(
            'CẦN SỬA chỉ chứa mục [NON-BLOCKING/NIT], không có [BLOCKER P0/P1] — '
            'hãy chuyển sang verdict=pass và giữ ghi chú ở mục không chặn.'
        )
    if convergence_gate and isinstance(cycle, int) and cycle >= 2 and not has_blocker_finding(body):
        raise ReviewContractError(
            'Từ vòng 2 trở đi (khóa phạm vi hội tụ), CẦN SỬA bắt buộc nêu ít nhất 1 mục [BLOCKER P0/P1] '
            'gắn lỗi vòng trước hoặc hồi quy trực tiếp từ diff; ghi chú nhỏ/ngoài threat model gắn [NON-BLOCKING/NIT] và chọn pass.'
        )


def measure_cycle_diff_churn(
    prev_artifacts: dict | None,
    curr_artifacts: dict | None,
    *,
    line_threshold: int = 200,
) -> dict | None:
    """Measure late-cycle git diff bloat (added lines or new files) between cycle N-1 and cycle N.

    Returns a warning dict iff ``added > line_threshold`` or any new file was added; else None.
    Read-only and fail-safe (returns None if git inspection is unavailable).
    """
    if not isinstance(prev_artifacts, dict) or not isinstance(curr_artifacts, dict):
        return None
    for agent, curr in curr_artifacts.items():
        prev = prev_artifacts.get(agent)
        if not (isinstance(prev, dict) and isinstance(curr, dict)):
            continue
        if prev.get('type') != 'git' or curr.get('type') != 'git':
            continue
        prev_sha = prev.get('commit')
        curr_sha = curr.get('commit')
        repo_path = curr.get('path')
        if not (prev_sha and curr_sha and repo_path and prev_sha != curr_sha):
            continue
        if prev.get('path') and prev.get('path') != repo_path:
            continue
        try:
            numstat = _git(repo_path, 'diff', '--numstat', f'{prev_sha}..{curr_sha}')
            added_names = _git(repo_path, 'diff', '--name-only', '--diff-filter=A', f'{prev_sha}..{curr_sha}')
        except ReviewContractError:
            continue
        added = 0
        deleted = 0
        files_changed = 0
        for line in numstat.splitlines():
            parts = line.split('\t')
            if len(parts) < 3:
                continue
            files_changed += 1
            if parts[0].isdigit():
                added += int(parts[0])
            if parts[1].isdigit():
                deleted += int(parts[1])
        new_files = [ln.strip() for ln in added_names.splitlines() if ln.strip()]
        if added > line_threshold or new_files:
            reasons = []
            if added > line_threshold:
                reasons.append(f'+{added} dòng (> ngưỡng {line_threshold})')
            if new_files:
                reasons.append(f'{len(new_files)} tệp mới ({", ".join(new_files[:3])})')
            return {
                'agent': agent,
                'prev_commit': prev_sha,
                'curr_commit': curr_sha,
                'added': added,
                'deleted': deleted,
                'files_changed': files_changed,
                'new_files': new_files,
                'threshold': line_threshold,
                'warning': f'CHURN_WARNING: bản sửa vòng muộn phình độ phức tạp ({"; ".join(reasons)}).',
            }
    return None


def validate_submission(submission, *, agent, role, status, verdict=None,
                        executions=None, attachments=(),
                        blind_mode='off', body='', hidden_executor_texts=(),
                        project_root=None, report_file_path=None, submission_file_path=None,
                        cycle=1, convergence_gate=False):
    """Return event fields after validating this report's artifact contract.

    The caller owns cycle/decision authority and attachment byte validation.
    Failure/blocked reviews identify the same expected map but may report that
    its files/checkout are no longer available; only PASS revalidates bytes.
    In blind modes (``peer_blind`` / ``strict_blind``), PASS additionally
    requires concrete independent verification evidence (anti-rubber-stamp),
    draft/submission files must stay outside ``project_root``, and
    ``strict_blind`` forbids copying hidden Executor prose verbatim.
    """
    if not isinstance(submission, dict):
        raise ReviewContractError('Report submission must be an object')
    if not isinstance(agent, str) or agent not in _AGENTS or role not in ('execution', 'review'):
        raise ReviewContractError('Invalid report agent or role')
    if status not in ('done', 'needs_user'):
        raise ReviewContractError('Invalid report status')
    if role == 'execution':
        if verdict is not None:
            raise ReviewContractError('Execution cannot supply a review verdict')
        artifacts = _artifacts(submission.get('artifacts', {}), allow_empty=status == 'needs_user')
        if set(artifacts) != {agent} and (status != 'needs_user' or artifacts):
            raise ReviewContractError('Execution must identify exactly its own artifact')
        if status == 'done':
            artifacts = {key: verify_artifact(value) for key, value in artifacts.items()}
    else:
        if ((status == 'done' and verdict not in ('pass', 'changes_requested'))
                or (status == 'needs_user' and verdict != 'needs_user')):
            raise ReviewContractError('Invalid review status and verdict')
        artifacts = _artifacts(submission.get('artifacts'))
        if artifacts != expected_artifacts(executions):
            raise ReviewContractError('Review must identify the complete current-cycle artifact map')
        if blind_mode in ('peer_blind', 'strict_blind'):
            _check_not_in_workspace(report_file_path, project_root)
            _check_not_in_workspace(submission_file_path, project_root)
            if blind_mode == 'strict_blind':
                _check_no_copied_executor_prose(body, hidden_executor_texts)
        if verdict == 'changes_requested':
            validate_convergence_gate(body, verdict=verdict, cycle=cycle, convergence_gate=convergence_gate)
        if verdict == 'pass':
            _require_evidence(attachments)
            if blind_mode in ('peer_blind', 'strict_blind'):
                if not _has_independent_verification(submission, body):
                    raise ReviewContractError(
                        'Blind review PASS requires concrete independent_verification '
                        '(real command + observed output or verified file/hash check; rubber-stamp PASS rejected)'
                    )
            artifacts = {key: verify_artifact(value) for key, value in artifacts.items()}
    level = submission.get('verification_level', 'nguon' if role == 'execution' or verdict != 'pass' else None)
    level_label(level)
    result = {'artifacts': artifacts, 'artifact_digest': artifact_digest(artifacts),
              'verification_level': level}
    if role == 'review' and blind_mode in ('peer_blind', 'strict_blind') and 'independent_verification' in submission:
        result['independent_verification'] = submission['independent_verification']
    return result


def level_label(level):
    try:
        return _LABELS[level]
    except (KeyError, TypeError) as exc:
        raise ReviewContractError('Unsupported verification level') from exc
