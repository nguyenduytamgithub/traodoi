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


def validate_submission(submission, *, agent, role, status, verdict=None,
                        executions=None, attachments=()):
    """Return event fields after validating this report's artifact contract.

    The caller owns cycle/decision authority and attachment byte validation.
    Failure/blocked reviews identify the same expected map but may report that
    its files/checkout are no longer available; only PASS revalidates bytes.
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
        if verdict == 'pass':
            _require_evidence(attachments)
            artifacts = {key: verify_artifact(value) for key, value in artifacts.items()}
    level = submission.get('verification_level', 'nguon' if role == 'execution' or verdict != 'pass' else None)
    level_label(level)
    return {'artifacts': artifacts, 'artifact_digest': artifact_digest(artifacts),
            'verification_level': level}


def level_label(level):
    try:
        return _LABELS[level]
    except (KeyError, TypeError) as exc:
        raise ReviewContractError('Unsupported verification level') from exc
