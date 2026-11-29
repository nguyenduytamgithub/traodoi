#!/usr/bin/env python3
"""TraoDoi Sync client engine (stdlib-only, Windows + macOS, Git + SSH).

Implements SPEC r4.3 without modifying canonical_project, bindings, worktree,
cursors, or live ~/.traodoi/threads/:
- Local machine mapping:  ~/.traodoi/machine_projects.json (never synced)
- Read-only history store: ~/.traodoi/synced_history/<project_id>/
- Local pending staging:   ~/.traodoi/sync_staging/<project_id>/
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time

_LOCAL_CONFIG_LOCK = threading.Lock()

from traodoi_bridge import canonical_project
import traodoi_hub_ctl as hub_ctl

DEFAULT_CHUNK_BYTES = 512 * 1024
DEFAULT_MAX_FILE_BYTES = hub_ctl.DEFAULT_MAX_FILE_BYTES
DEFAULT_SSH_TIMEOUT = 60

# Secret/PII patterns matching javis-os-ho-so/tools/quet_noi_dung.py + explicit test markers.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("meta_token", re.compile(r"\bEAA[A-Za-z0-9]{30,}")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_key", re.compile(r"\bAIza[A-Za-z0-9_-]{30,}")),
    ("telegram_bot_token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("password_assign", re.compile(r"(?i)\b(?:password|passwd|mat_khau|app_secret|api_key|access_token)\s*[=:]\s*['\"]?[^\s'\"…]{8,}")),
    ("phone_vn", re.compile(r"(?<![\w.])(?:\+?84|0)[ .-]?[35789]\d(?:[ .-]?\d){7}(?![\w])")),
    ("phone_vn_fixed", re.compile(r"(?<![\w.])(?:\+?84[ .-]?|0)2\d(?:[ .-]?\d){8}(?![\w])")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")),
    ("money", re.compile(r"\b\d{1,3}(?:[.,]\d{3}){2,}\s*(?:đ|₫|vnd|VND|VNĐ|vnđ|đồng)\b")),
    ("secret_marker", re.compile(r"\bTRAODOI_SECRET_MARKER_[A-Za-z0-9_-]+\b")),
)
ALLOWED_EMAILS = {"noreply@anthropic.com", "noreply@github.com"}
RESERVED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "localhost"}
RESERVED_EMAIL_SUFFIXES = (
    ".example.com",
    ".example.org",
    ".example.net",
    ".example",
    ".test",
    ".invalid",
    ".localhost",
)
_GIT_TRAILER_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*:\s+\S")
_GIT_STRUCTURED_IDENTITY_TRAILER_RE = re.compile(
    r"^(?:Co-Authored-By|Signed-off-by):\s+[^<>@\r\n]+?\s*"
    r"<(?P<email>[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})>\s*$",
    re.IGNORECASE,
)
_ALLOWED_BINARY_GIT_MODES = frozenset({"100644", "100755"})
_GIT_SCAN_ALLOWLIST_APPROVED_PATTERNS = frozenset({"email", "phone_vn", "password_assign", "secret_marker"})
_APPROVED_GIT_SCAN_ALLOWLIST_SHA256: dict[str, str] = {
    "traodoi": "057db5b2b375408ac023e04b71f95f66f7c5a03dd8b0d09bab1a1153c3be58d1",
}


class SyncError(RuntimeError):
    def __init__(self, code: str, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class SyncOfflineError(SyncError):
    pass


class UntrackedSelectionRequired(SyncError):
    def __init__(self, untracked_files: list[str]):
        super().__init__(
            "untracked_selection_required",
            f"Có {len(untracked_files)} tệp mới chưa track cần xác nhận trước khi đưa vào commit WIP.",
            details={"untracked_files": untracked_files},
        )
        self.untracked_files = untracked_files


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_lf_normalized(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(10):
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.02)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _handle_remove_readonly(func, path, _exc_info) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        pass


def _rmtree_force(path: Path, *, ignore_errors: bool = False) -> None:
    if not path.exists():
        return
    try:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_handle_remove_readonly)
        else:
            shutil.rmtree(path, onerror=_handle_remove_readonly)
    except OSError:
        if not ignore_errors:
            raise


def default_workspace_root() -> Path:
    if os.name == "nt":
        return Path.home() / "Desktop" / "CODE"
    return Path.home() / "Desktop" / "WORKSPACE"


def default_machine_id() -> str:
    raw = platform.node() or os.environ.get("COMPUTERNAME") or "machine"
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", raw.strip().lower()).strip(".-_")
    return (clean or "machine")[:64]


def machine_projects_path(home: Path) -> Path:
    return Path(home) / "machine_projects.json"


def synced_history_root(home: Path, project_id: str) -> Path:
    pid = hub_ctl._validate_project_id(project_id)
    return Path(home) / "synced_history" / pid


def local_staging_root(home: Path, project_id: str) -> Path:
    pid = hub_ctl._validate_project_id(project_id)
    return Path(home) / "sync_staging" / pid


def load_machine_config(home: Path) -> dict:
    p = machine_projects_path(home)
    cfg = {
        "schema": 1,
        "machine_id": default_machine_id(),
        "workspace_root": str(default_workspace_root()),
        "ssh_target": "",
        "ssh_key": str(Path(home) / "sync_id_ed25519"),
        "ssh_known_hosts": str(Path.home() / ".ssh" / "known_hosts"),
        "projects": {},
    }
    if p.is_file():
        try:
            stored = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                cfg.update(stored)
                if not isinstance(cfg.get("projects"), dict):
                    cfg["projects"] = {}
        except (OSError, json.JSONDecodeError):
            pass
    return cfg


def save_machine_config(home: Path, cfg: dict) -> dict:
    _atomic_write_json(machine_projects_path(home), cfg)
    return cfg


def get_local_project_path(home: Path, project_id: str) -> Path | None:
    cfg = load_machine_config(home)
    rec = cfg["projects"].get(project_id)
    if not isinstance(rec, dict) or not rec.get("local_path"):
        return None
    return Path(rec["local_path"])


def set_local_project_entry(
    home: Path,
    project_id: str,
    local_path: Path,
    *,
    last_revision: int | None = None,
    last_checkpoint_hash: str | None = None,
    pending_offline_handoff: bool | None = None,
) -> dict:
    with _LOCAL_CONFIG_LOCK:
        cfg = load_machine_config(home)
        rec = dict(cfg["projects"].get(project_id, {}))
        rec["local_path"] = canonical_project(str(local_path)) if Path(local_path).is_dir() else str(Path(local_path).resolve(strict=False))
        if last_revision is not None:
            rec["last_revision"] = int(last_revision)
        if last_checkpoint_hash is not None:
            rec["last_checkpoint_hash"] = last_checkpoint_hash
        if pending_offline_handoff is not None:
            rec["pending_offline_handoff"] = bool(pending_offline_handoff)
        rec["updated_at"] = _now_iso()
        cfg["projects"][project_id] = rec
        save_machine_config(home, cfg)
        return rec


def find_project_id_for_local_path(home: Path, path: str | Path) -> str | None:
    try:
        target = canonical_project(str(path))
    except Exception:
        target = os.path.normcase(str(Path(path).expanduser().resolve(strict=False)))
    cfg = load_machine_config(home)
    for pid, rec in cfg.get("projects", {}).items():
        if not isinstance(rec, dict) or not rec.get("local_path"):
            continue
        lp = rec["local_path"]
        try:
            cand = canonical_project(lp) if Path(lp).is_dir() else os.path.normcase(str(Path(lp).resolve(strict=False)))
        except Exception:
            cand = os.path.normcase(lp)
        if cand == target:
            return pid
    return None


# ---------------------------------------------------------------------------
# Transports (SSH forced-command & isolated local subprocess)
# ---------------------------------------------------------------------------

class HubTransport:
    machine_id: str

    def call(self, payload: dict) -> dict:
        raise NotImplementedError


class SshHubTransport(HubTransport):
    def __init__(
        self,
        *,
        machine_id: str,
        ssh_target: str,
        ssh_key: str | Path,
        ssh_known_hosts: str | Path | None = None,
        timeout: int = DEFAULT_SSH_TIMEOUT,
    ):
        self.machine_id = hub_ctl._validate_machine_id(machine_id)
        self.ssh_target = ssh_target
        self.ssh_key = Path(ssh_key)
        self.ssh_known_hosts = Path(ssh_known_hosts) if ssh_known_hosts else None
        self.timeout = timeout

    def call(self, payload: dict) -> dict:
        if not self.ssh_target:
            raise SyncError(
                "missing_ssh_target",
                "Chưa cấu hình đích SSH Hub trong machine_projects.json (chạy traodoi sync config --ssh-target <user@host> hoặc Cấu hình máy).",
            )
        if not self.ssh_key.is_file():
            raise SyncOfflineError("missing_ssh_key", f"Thiếu khóa SSH sync: {self.ssh_key}")
        cmd = [
            "ssh",
            "-F", "none",
            "-o", "BatchMode=yes",
            "-o", "IdentitiesOnly=yes",
            "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=10",
            "-T",
            "-i", str(self.ssh_key),
        ]
        if self.ssh_known_hosts:
            cmd.extend(["-o", f"UserKnownHostsFile={self.ssh_known_hosts}"])
        cmd.append(self.ssh_target)
        raw_in = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            proc = subprocess.run(cmd, input=raw_in, capture_output=True, timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SyncOfflineError("ssh_offline", f"Không kết nối được Hub qua SSH: {exc}") from exc
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            if proc.returncode == 255 or not proc.stdout.strip():
                raise SyncOfflineError("ssh_offline", f"Lỗi kết nối SSH tới Hub (rc={proc.returncode}): {stderr}")
            raise SyncError("hub_transport_error", f"Hub trả lỗi (rc={proc.returncode}): {stderr}")
        try:
            resp = json.loads(proc.stdout.decode("utf-8"))
        except Exception as exc:
            raise SyncError("invalid_hub_response", f"Phản hồi Hub không phải JSON hợp lệ: {exc}") from exc
        if not isinstance(resp, dict):
            raise SyncError("invalid_hub_response", "Phản hồi Hub không phải JSON object.")
        if not resp.get("ok"):
            raise SyncError(
                str(resp.get("code", "hub_error")),
                str(resp.get("error", "Hub từ chối yêu cầu.")),
                details=resp.get("details") if isinstance(resp.get("details"), dict) else {},
            )
        return resp


class LocalHubTransport(HubTransport):
    """Subprocess transport invoking local traodoi_hub_ctl.py for isolated T1-T6 tests."""

    def __init__(
        self,
        *,
        hub_root: str | Path,
        machine_id: str,
        env_overrides: dict[str, str] | None = None,
        hub_ctl_path: str | Path | None = None,
        offline: bool = False,
    ):
        self.hub_root = Path(hub_root)
        self.machine_id = hub_ctl._validate_machine_id(machine_id)
        self.env_overrides = dict(env_overrides or {})
        self.hub_ctl_path = Path(hub_ctl_path) if hub_ctl_path else Path(hub_ctl.__file__).resolve()
        self.offline = offline

    def call(self, payload: dict) -> dict:
        if self.offline:
            raise SyncOfflineError("simulated_offline", "Đang mất mạng (chế độ mô phỏng offline).")
        if not self.hub_ctl_path.is_file():
            # Compiled standalone binary fallback (Nuitka): dispatch in-process cleanly.
            saved = {k: os.environ.get(k) for k in self.env_overrides}
            os.environ.update(self.env_overrides)
            try:
                resp = hub_ctl.dispatch_request(self.hub_root, self.machine_id, payload)
            finally:
                for k, old_v in saved.items():
                    if old_v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = old_v
        else:
            env = dict(os.environ)
            env.update(self.env_overrides)
            raw_in = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", str(self.hub_ctl_path), "--machine", self.machine_id, "--hub-root", str(self.hub_root)],
                input=raw_in,
                capture_output=True,
                env=env,
                timeout=DEFAULT_SSH_TIMEOUT,
            )
            if proc.returncode != 0:
                raise SyncError("hub_process_failed", proc.stderr.decode("utf-8", errors="replace").strip())
            resp = json.loads(proc.stdout.decode("utf-8"))
        if not resp.get("ok"):
            raise SyncError(
                str(resp.get("code", "hub_error")),
                str(resp.get("error", "Hub từ chối yêu cầu.")),
                details=resp.get("details") if isinstance(resp.get("details"), dict) else {},
            )
        return resp


def transport_from_config(home: Path) -> SshHubTransport:
    cfg = load_machine_config(home)
    return SshHubTransport(
        machine_id=cfg["machine_id"],
        ssh_target=cfg["ssh_target"],
        ssh_key=cfg["ssh_key"],
        ssh_known_hosts=cfg.get("ssh_known_hosts"),
    )


# ---------------------------------------------------------------------------
# Secret / PII scanning (working tree, reachable Git history, threads)
# ---------------------------------------------------------------------------

def _is_allowed_email(addr: str) -> bool:
    low = addr.lower()
    if low in ALLOWED_EMAILS:
        return True
    domain = low.rsplit("@", 1)[-1]
    return domain in RESERVED_EMAIL_DOMAINS or domain.endswith(RESERVED_EMAIL_SUFFIXES)


def scan_text_for_secrets(text: str) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for name, pattern in SECRET_PATTERNS:
            for m in pattern.finditer(line):
                if name == "email" and _is_allowed_email(m.group(0)):
                    continue
                hits.append((lineno, name))
                break
    return hits


def scan_bytes_for_secrets(data: bytes, *, allow_binary: bool = False) -> list[tuple[int, str]]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        if allow_binary:
            return []
        return [(0, "khong_phai_utf8")]
    return scan_text_for_secrets(text)


def _run_git(repo: Path, args: list[str], *, check: bool = True, binary: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=not binary,
        encoding=None if binary else "utf-8",
        errors=None if binary else "replace",
    )
    if check and proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace") if binary else proc.stderr
        out = proc.stdout.decode("utf-8", errors="replace") if binary else proc.stdout
        raise SyncError("git_failed", f"Lệnh git thất bại ({' '.join(args[:3])}): {(err or out).strip()}")
    return proc


def check_git_identity(repo: Path) -> tuple[str, str]:
    name = _run_git(repo, ["config", "--get", "user.name"], check=False).stdout.strip()
    email = _run_git(repo, ["config", "--get", "user.email"], check=False).stdout.strip()
    if not name or not email:
        raise SyncError(
            "git_identity_missing",
            "Máy này chưa cấu hình đầy đủ định danh Git (user.name / user.email). Hãy cấu hình trước khi tạo commit WIP.",
            details={"user_name": bool(name), "user_email": bool(email)},
        )
    return name, email


def inspect_working_tree(repo: Path) -> dict:
    branch = _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    head_sha = _run_git(repo, ["rev-parse", "--verify", "HEAD"]).stdout.strip()
    tree_sha = _run_git(repo, ["rev-parse", "--verify", "HEAD^{tree}"]).stdout.strip()
    raw = _run_git(repo, ["status", "--porcelain=v1", "-z", "-uall"], binary=True).stdout
    tracked_dirty: list[str] = []
    untracked: list[str] = []
    entries = raw.split(b"\0")
    i = 0
    while i < len(entries):
        item = entries[i]
        i += 1
        if not item:
            continue
        code = item[:2].decode("ascii", errors="replace")
        rel = item[3:].decode("utf-8", errors="surrogateescape")
        if code == "??":
            untracked.append(rel)
        else:
            tracked_dirty.append(rel)
            if code[0] in ("R", "C") or code[1] in ("R", "C"):
                i += 1  # skip rename/copy source path
    return {
        "branch": branch,
        "head_sha": head_sha,
        "tree_sha": tree_sha,
        "tracked_dirty": tracked_dirty,
        "untracked_files": untracked,
        "clean": not tracked_dirty and not untracked,
    }


def _scan_text_non_email(text: str) -> list[tuple[int, str]]:
    """Scan commit/tag header lines for secrets without flagging git author/committer email headers."""
    hits: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for name, pattern in SECRET_PATTERNS:
            if name == "email":
                continue
            if pattern.search(line):
                hits.append((lineno, name))
    return hits


def _resolve_branch_sha(repo: Path, branch_name: str) -> str | None:
    proc = _run_git(
        repo,
        ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}^{{commit}}"],
        check=False,
    )
    if proc.returncode != 0:
        return None
    val = proc.stdout.strip()
    return val or None


def _read_git_objects(repo: Path, obj_entries, max_file_bytes):
    # Read one object at a time so the repository's total history size is not a RAM limit.
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(
            ["git", "cat-file", "--batch"], cwd=str(repo),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
        ) as batch:
            try:
                for sha, path_str in obj_entries:
                    batch.stdin.write(f"{sha}\n".encode("ascii"))
                    batch.stdin.flush()
                    header = batch.stdout.readline().decode("ascii", errors="replace").strip().split(" ")
                    if len(header) == 2 and header == [sha, "missing"]:
                        yield sha, path_str, "missing", 0, b""
                        continue
                    if len(header) != 3 or header[0] != sha or not header[2].isdigit():
                        raise SyncError("git_scan_failed", f"Không đọc được đối tượng Git: {sha}")
                    kind, size = header[1], int(header[2])
                    if kind == "tree" or kind == "blob" and size > max_file_bytes:
                        remaining = size
                        while remaining:
                            part = batch.stdout.read(min(remaining, 1024 * 1024))
                            if not part:
                                raise SyncError("git_scan_failed", f"Đọc dở đối tượng Git: {sha}")
                            remaining -= len(part)
                        data = b""
                    else:
                        data = batch.stdout.read(size)
                        if len(data) != size:
                            raise SyncError("git_scan_failed", f"Đọc dở đối tượng Git: {sha}")
                    if batch.stdout.read(1) != b"\n":
                        raise SyncError("git_scan_failed", f"Luồng đối tượng Git lỗi tại {sha}")
                    yield sha, path_str, kind, size, data
            finally:
                batch.stdin.close()
                batch.stdout.close()
            if batch.wait():
                errors.seek(0)
                raise SyncError("git_scan_failed", errors.read(4096).decode("utf-8", errors="replace"))


def _scan_commit_message(msg_part: str) -> list[tuple[int, str]]:
    """Scan commit/tag body; skip ONLY the exact <email> span of a valid structured Co-Authored-By/Signed-off-by trailer in the final Git trailer block."""
    lines = msg_part.splitlines()
    end = len(lines)
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    start = end
    while start > 0 and lines[start - 1].strip():
        start -= 1
    para = lines[start:end]
    is_valid_trailer_block = bool(para) and all(_GIT_TRAILER_LINE_RE.match(ln) for ln in para)
    hits: list[tuple[int, str]] = []
    for lineno, line in enumerate(lines, 1):
        id_match = (
            _GIT_STRUCTURED_IDENTITY_TRAILER_RE.fullmatch(line)
            if (is_valid_trailer_block and start < lineno <= end)
            else None
        )
        exempt_span = (id_match.start("email"), id_match.end("email")) if id_match else None
        for name, pattern in SECRET_PATTERNS:
            for m in pattern.finditer(line):
                if name == "email":
                    if _is_allowed_email(m.group(0)):
                        continue
                    if exempt_span is not None and (m.start(), m.end()) == exempt_span:
                        continue
                hits.append((lineno, name))
                break
    return hits


def _canonical_git_scan_allowlist_sha256(normalized: dict) -> str:
    canonical_obj = {
        "schema": 1,
        "project_id": normalized["project_id"],
        "text_findings": sorted(
            normalized["text_findings"],
            key=lambda r: (r["blob_sha"], r["path"], r["line"], r["pattern"]),
        ),
        "binary_blobs": sorted(
            normalized["binary_blobs"],
            key=lambda r: (r["blob_sha"], r["path"], r["mode"]),
        ),
    }
    raw = json.dumps(canonical_obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return _sha256_bytes(raw)


def validate_git_scan_allowlist(data: dict, *, expected_project_id: str | None = None) -> dict:
    """Validate reviewed, project-locked, blob-SHA-pinned scan allowlist without storing secret values."""
    if not isinstance(data, dict):
        raise SyncError("invalid_git_scan_allowlist", "Danh sách miễn quét Git phải là đối tượng JSON.")
    allowed_top = {"schema", "project_id", "text_findings", "binary_blobs"}
    extra_top = set(data.keys()) - allowed_top
    if extra_top:
        raise SyncError("invalid_git_scan_allowlist", f"Danh sách miễn quét Git chứa trường không hợp lệ: {sorted(extra_top)}")
    if data.get("schema") != 1:
        raise SyncError("invalid_git_scan_allowlist", "Danh sách miễn quét Git phải có schema=1.")
    pid = hub_ctl._validate_project_id(str(data.get("project_id") or ""))
    if expected_project_id is not None:
        exp_pid = hub_ctl._validate_project_id(expected_project_id)
        if exp_pid not in _APPROVED_GIT_SCAN_ALLOWLIST_SHA256:
            raise SyncError(
                "git_scan_allowlist_project_not_approved",
                f"Dự án {exp_pid} không thuộc chính sách miễn quét Git đã duyệt.",
            )
        if pid != exp_pid:
            raise SyncError(
                "git_scan_allowlist_project_mismatch",
                f"Danh sách miễn quét của dự án {pid} không được áp cho dự án {exp_pid}.",
            )
    if pid not in _APPROVED_GIT_SCAN_ALLOWLIST_SHA256:
        raise SyncError(
            "git_scan_allowlist_project_not_approved",
            f"Dự án {pid} không thuộc chính sách miễn quét Git đã duyệt.",
        )
    raw_text = data.get("text_findings", [])
    raw_bin = data.get("binary_blobs", [])
    if not isinstance(raw_text, list) or not isinstance(raw_bin, list):
        raise SyncError("invalid_git_scan_allowlist", "text_findings và binary_blobs phải là mảng.")
    text_rows: list[dict] = []
    for item in raw_text:
        if not isinstance(item, dict) or set(item.keys()) != {"blob_sha", "path", "line", "pattern"}:
            raise SyncError("invalid_git_scan_allowlist", "Mục text_findings chỉ được chứa đúng blob_sha, path, line, pattern.")
        bsha = hub_ctl._validate_sha1(str(item["blob_sha"]))
        rel = hub_ctl._validate_relpath(str(item["path"]))
        line = item["line"]
        if isinstance(line, bool) or not isinstance(line, int) or line < 1:
            raise SyncError("invalid_git_scan_allowlist", f"Số dòng không hợp lệ trong text_findings: {line!r}")
        pat = str(item["pattern"])
        if pat not in _GIT_SCAN_ALLOWLIST_APPROVED_PATTERNS:
            raise SyncError("invalid_git_scan_allowlist", f"Mẫu pattern không được phép miễn trong text_findings: {pat!r}")
        text_rows.append({"blob_sha": bsha, "path": rel, "line": line, "pattern": pat})
    bin_rows: list[dict] = []
    for item in raw_bin:
        if not isinstance(item, dict) or set(item.keys()) != {"blob_sha", "path", "mode"}:
            raise SyncError("invalid_git_scan_allowlist", "Mục binary_blobs chỉ được chứa đúng blob_sha, path, mode.")
        bsha = hub_ctl._validate_sha1(str(item["blob_sha"]))
        rel = hub_ctl._validate_relpath(str(item["path"]))
        mode = str(item["mode"])
        if mode not in _ALLOWED_BINARY_GIT_MODES:
            raise SyncError("invalid_git_scan_allowlist", f"Chế độ tệp Git không được phép trong binary_blobs: {mode!r}")
        bin_rows.append({"blob_sha": bsha, "path": rel, "mode": mode})
    normalized = {"schema": 1, "project_id": pid, "text_findings": text_rows, "binary_blobs": bin_rows}
    actual_digest = _canonical_git_scan_allowlist_sha256(normalized)
    expected_digest = _APPROVED_GIT_SCAN_ALLOWLIST_SHA256[pid]
    if actual_digest != expected_digest:
        raise SyncError(
            "git_scan_allowlist_unapproved_digest",
            f"Danh sách miễn quét của {pid} không khớp SHA-256 bản đã thẩm định ({actual_digest[:12]} != {expected_digest[:12]}).",
        )
    return normalized


def _parse_git_tree(data: bytes) -> list[tuple[str, str, str]]:
    entries: list[tuple[str, str, str]] = []
    i = 0
    n = len(data)
    while i < n:
        sp = data.index(b" ", i)
        mode = data[i:sp].decode("ascii")
        nul = data.index(b"\x00", sp + 1)
        name = data[sp + 1:nul].decode("utf-8", errors="replace")
        sha_hex = data[nul + 1:nul + 21].hex()
        entries.append((mode, name, sha_hex))
        i = nul + 21
    return entries


def _collect_blob_tree_occurrences(repo: Path, ref: str, target_blob_shas: set[str]) -> dict[str, set[tuple[str, str]]]:
    """Return every reachable (path, 6-char mode) occurrence for each blob SHA in target_blob_shas."""
    if not target_blob_shas:
        return {}
    root_trees = sorted(set(_run_git(repo, ["log", "--format=%T", ref]).stdout.splitlines()))
    if not root_trees:
        return {}
    raw_objs = _run_git(repo, ["rev-list", "--objects", ref], binary=True).stdout
    tree_candidates: list[str] = []
    seen: set[str] = set()
    for line in raw_objs.splitlines():
        if not line:
            continue
        sha = line.split(b" ", 1)[0].decode("ascii", errors="replace").strip()
        if sha and sha not in seen:
            seen.add(sha)
            tree_candidates.append(sha)
    parsed_trees: dict[str, list[tuple[str, str, str]]] = {}
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(
            ["git", "cat-file", "--batch"], cwd=str(repo),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
        ) as batch:
            try:
                for sha in tree_candidates:
                    batch.stdin.write(f"{sha}\n".encode("ascii"))
                    batch.stdin.flush()
                    header = batch.stdout.readline().decode("ascii", errors="replace").strip().split(" ")
                    if len(header) == 2 and header == [sha, "missing"]:
                        continue
                    if len(header) != 3 or header[0] != sha or not header[2].isdigit():
                        raise SyncError("git_scan_failed", f"Không đọc được cây Git: {sha}")
                    kind, size = header[1], int(header[2])
                    if kind == "tree":
                        raw = batch.stdout.read(size)
                        if len(raw) != size:
                            raise SyncError("git_scan_failed", f"Đọc dở cây Git: {sha}")
                        parsed_trees[sha] = _parse_git_tree(raw)
                    else:
                        remaining = size
                        while remaining:
                            part = batch.stdout.read(min(remaining, 1024 * 1024))
                            if not part:
                                raise SyncError("git_scan_failed", f"Đọc dở đối tượng Git: {sha}")
                            remaining -= len(part)
                    if batch.stdout.read(1) != b"\n":
                        raise SyncError("git_scan_failed", f"Luồng đối tượng cây Git lỗi tại {sha}")
            finally:
                batch.stdin.close()
                batch.stdout.close()
            if batch.wait():
                errors.seek(0)
                raise SyncError("git_scan_failed", errors.read(4096).decode("utf-8", errors="replace"))
    occurrences: dict[str, set[tuple[str, str]]] = {}
    visited: set[tuple[str, str]] = set()

    def _walk(tsha: str, prefix: str) -> None:
        key = (tsha, prefix)
        if key in visited:
            return
        visited.add(key)
        for mode, name, sha_hex in parsed_trees.get(tsha, []):
            full = f"{prefix}/{name}" if prefix else name
            if mode in ("40000", "040000"):
                _walk(sha_hex, full)
            elif sha_hex in target_blob_shas:
                occurrences.setdefault(sha_hex, set()).add((full, mode.zfill(6)))

    for rt in root_trees:
        if rt:
            _walk(rt, "")
    return occurrences


def scan_git_reachable_history(
    repo: Path,
    ref: str = "HEAD",
    *,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    allow_binary: bool = False,
    project_id: str | None = None,
    scan_allowlist: dict | None = None,
) -> list[dict]:
    """Scan EVERY reachable Git object (commits, tags, blobs) from ref before upload.

    - Scans commit & tag message bodies (all secret/PII patterns; email skipped only on Co-Authored-By/Signed-off-by
      lines inside a valid final Git trailer block) and headers (non-email patterns).
    - Scans every blob; blocks non-UTF-8/opaque blobs by default (allow_binary=False).
    - Optional project-scoped, blob-SHA-pinned scan_allowlist only exempts exact (blob_sha, path, line, pattern)
      text findings or exact (blob_sha, path, mode) binary blobs across ALL reachable tree occurrences.
    - Treats any missing or unreadable object as a hard violation.
    """
    allowed_text: set[tuple[str, str, int, str]] = set()
    allowed_binary: set[tuple[str, str, str]] = set()
    blob_occurrences: dict[str, set[tuple[str, str]]] = {}
    if scan_allowlist is not None:
        if not project_id:
            raise SyncError("git_scan_allowlist_project_mismatch", "Cần chỉ rõ project_id khi áp danh sách miễn quét Git.")
        validated = validate_git_scan_allowlist(scan_allowlist, expected_project_id=project_id)
        allowed_text = {
            (row["blob_sha"], row["path"], row["line"], row["pattern"])
            for row in validated["text_findings"]
        }
        allowed_binary = {
            (row["blob_sha"], row["path"], row["mode"])
            for row in validated["binary_blobs"]
        }
        pinned_shas = {r[0] for r in allowed_text} | {r[0] for r in allowed_binary}
        if pinned_shas:
            blob_occurrences = _collect_blob_tree_occurrences(repo, ref, pinned_shas)
    raw_objs = _run_git(repo, ["rev-list", "--objects", ref], binary=True).stdout
    obj_entries: list[tuple[str, str]] = []
    seen_shas: set[str] = set()
    for line in raw_objs.splitlines():
        if not line:
            continue
        parts = line.split(b" ", 1)
        sha = parts[0].decode("ascii", errors="replace").strip()
        if not sha or sha in seen_shas:
            continue
        seen_shas.add(sha)
        path_str = parts[1].decode("utf-8", errors="replace") if len(parts) == 2 else ""
        obj_entries.append((sha, path_str))
    if not obj_entries:
        return []
    violations: list[dict] = []
    for sha, path_str, obj_type, obj_size, data in _read_git_objects(repo, obj_entries, max_file_bytes):
        if obj_type == "missing":
            violations.append({
                "object_sha": sha, "object_type": "missing", "path": path_str or sha,
                "line": 0, "pattern": "missing_git_object",
            })
            continue
        if obj_type == "tree":
            continue
        if obj_type in ("commit", "tag"):
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                violations.append(
                    {
                        "object_sha": sha,
                        "object_type": obj_type,
                        "path": f"{obj_type}:{sha[:12]}",
                        "line": 0,
                        "pattern": "khong_phai_utf8",
                    }
                )
                continue
            if "\n\n" in text:
                hdr_part, msg_part = text.split("\n\n", 1)
                hdr_lines = len(hdr_part.splitlines()) + 1
            else:
                hdr_part, msg_part = text, ""
                hdr_lines = 0
            for lineno, pat in _scan_text_non_email(hdr_part):
                violations.append(
                    {
                        "object_sha": sha,
                        "object_type": obj_type,
                        "path": f"{obj_type}:{sha[:12]}",
                        "line": lineno,
                        "pattern": pat,
                    }
                )
            for lineno, pat in _scan_commit_message(msg_part):
                violations.append(
                    {
                        "object_sha": sha,
                        "object_type": obj_type,
                        "path": f"{obj_type}:{sha[:12]}",
                        "line": hdr_lines + lineno,
                        "pattern": pat,
                    }
                )
            continue
        if obj_type != "blob":
            violations.append(
                {
                    "object_sha": sha,
                    "object_type": obj_type,
                    "path": path_str or f"{obj_type}:{sha[:12]}",
                    "line": 0,
                    "pattern": "unsupported_git_object",
                }
            )
            continue
        if obj_size > max_file_bytes:
            violations.append({"blob_sha": sha, "path": path_str, "line": 0, "pattern": "file_too_large", "size": obj_size})
            continue
        for lineno, pat in scan_bytes_for_secrets(data, allow_binary=allow_binary):
            if pat == "khong_phai_utf8" and allowed_binary:
                occs = blob_occurrences.get(sha)
                if occs and all((sha, occ_path, occ_mode) in allowed_binary for occ_path, occ_mode in occs):
                    continue
            elif allowed_text:
                occs = blob_occurrences.get(sha)
                if occs and all((sha, occ_path, lineno, pat) in allowed_text for occ_path, _ in occs):
                    continue
            violations.append({"blob_sha": sha, "path": path_str, "line": lineno, "pattern": pat})
    return violations


def compute_approved_hook_spec(repo: Path, hooks_path: str = ".githooks") -> dict:
    clean_hp = hub_ctl._validate_relpath(hooks_path)
    hdir = repo / PurePosixPath(clean_hp)
    if not hdir.is_dir():
        raise SyncError("hook_dir_missing", f"Không thấy thư mục hook: {hdir}")
    head_sha = _run_git(repo, ["rev-parse", "--verify", "HEAD"]).stdout.strip()
    files_sha: dict[str, str] = {}
    for item in sorted(hdir.rglob("*")):
        if not item.is_file() or item.is_symlink():
            continue
        rel = item.relative_to(repo).as_posix()
        files_sha[rel] = _sha256_lf_normalized(item.read_bytes())
    if not files_sha:
        raise SyncError("hook_empty", f"Thư mục hook rỗng: {hdir}")
    return {"hooks_path": clean_hp, "hook_files_sha256": files_sha, "approved_commit": head_sha}


def verify_and_apply_approved_hook(repo: Path, approved_hook: dict | None, *, apply_config: bool = False) -> None:
    """Only configure/verify hooks explicitly approved in Hub project metadata (never auto-enable untrusted .githooks)."""
    if not approved_hook:
        return
    hp = hub_ctl._validate_relpath(str(approved_hook["hooks_path"]))
    expected_map = approved_hook.get("hook_files_sha256", {})
    if not isinstance(expected_map, dict) or not expected_map:
        raise SyncError("invalid_approved_hook", "Cấu hình approved_hook thiếu hook_files_sha256.")
    for rel, expected_sha in expected_map.items():
        clean_rel = hub_ctl._validate_relpath(str(rel))
        fpath = repo.joinpath(*PurePosixPath(clean_rel).parts)
        if fpath.is_symlink() or not fpath.is_file():
            raise SyncError("approved_hook_missing", f"Thiếu tệp hook đã phê duyệt: {clean_rel}")
        actual_sha = _sha256_lf_normalized(fpath.read_bytes())
        if actual_sha != expected_sha:
            raise SyncError(
                "approved_hook_mismatch",
                f"SHA hook đã phê duyệt không khớp ({clean_rel}): {actual_sha} != {expected_sha}",
            )
        if os.name != "nt":
            try:
                mode = fpath.stat().st_mode
                if not (mode & stat.S_IXUSR):
                    os.chmod(fpath, mode | stat.S_IXUSR)
            except OSError:
                pass
    if apply_config:
        _run_git(repo, ["config", "--local", "core.hooksPath", hp])
    configured = _run_git(repo, ["config", "--local", "--get", "core.hooksPath"], check=False).stdout.strip()
    if configured != hp:
        raise SyncError(
            "approved_hook_inactive",
            f"Hook đã phê duyệt chưa có hiệu lực trên repo (core.hooksPath={configured!r}, kỳ vọng {hp!r}).",
        )


# ---------------------------------------------------------------------------
# Thread / attachment selection & read-only synced history store
# ---------------------------------------------------------------------------

def _iter_project_threads(home: Path, local_path: Path) -> list[str]:
    tdir = Path(home) / "threads"
    if not tdir.is_dir():
        return []
    try:
        target = canonical_project(str(local_path))
    except Exception:
        target = os.path.normcase(str(local_path.resolve(strict=False)))
    matched = []
    for fp in sorted(tdir.glob("*.jsonl")):
        if not fp.is_file() or fp.is_symlink():
            continue
        proj = None
        try:
            with fp.open("r", encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        ev = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if ev.get("kind") in ("meta", "meta_update") and ev.get("project"):
                        proj = ev["project"]
        except OSError:
            continue
        if proj and os.path.normcase(proj) == os.path.normcase(target):
            matched.append(fp.stem)
    return matched


def _extract_thread_summary_and_attachments(jsonl_bytes: bytes, thread_id: str, machine_id: str) -> tuple[dict | None, list[dict]]:
    title = thread_id
    status = "open"
    open_decisions = 0
    latest_decision = None
    attachments: list[dict] = []
    seen_att: set[str] = set()
    for raw in jsonl_bytes.decode("utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            continue
        kind = ev.get("kind")
        if kind == "meta":
            title = str(ev.get("title") or thread_id)[:180]
        elif kind == "meta_update" and ev.get("status"):
            status = str(ev["status"])
        elif kind in ("decision", "decision_v2") and ev.get("from") == "user":
            open_decisions += 1
            latest_decision = {
                "at": ev.get("at", ""),
                "assignee": ev.get("assignee", ""),
                "review_policy": ev.get("review_policy", ""),
            }
        for att in ev.get("attachments", []) if isinstance(ev.get("attachments"), list) else []:
            if not isinstance(att, dict):
                continue
            sha = att.get("sha256")
            if isinstance(sha, str) and hub_ctl._SHA256_RE.fullmatch(sha) and sha not in seen_att:
                seen_att.add(sha)
                attachments.append({"sha256": sha, "name": str(att.get("name") or sha)[:180]})
    open_item = None
    if status != "closed":
        open_item = {
            "thread_id": thread_id,
            "title": title,
            "status": status,
            "owner_machine": machine_id,
            "decision_count": open_decisions,
            "latest_decision": latest_decision,
            "note": "Lịch sử chỉ đọc; hoàn tất việc đang mở trên máy giữ quyền hoặc tạo việc/CHỐT mới trên máy đích.",
        }
    return open_item, attachments


def prepare_threads_for_sync(
    home: Path,
    local_path: Path,
    machine_id: str,
    *,
    selected_thread_ids: list[str] | None = None,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    strict_scan: bool = True,
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Scan & validate explicitly selected threads belonging to local_path BEFORE uploading byte 1.

    Default when selected_thread_ids is None: export ZERO threads (explicit opt-in required).
    Always enforces canonical_project(local_path) membership even for explicitly passed IDs.
    """
    allowed_project_tids = set(_iter_project_threads(home, local_path))
    tids = list(selected_thread_ids) if selected_thread_ids is not None else []
    approved_threads: list[dict] = []
    approved_attachments: dict[str, dict] = {}
    open_items: list[dict] = []
    excluded_items: list[dict] = []
    tdir = Path(home) / "threads"
    adir = Path(home) / "attachments"

    seen_tids: set[str] = set()
    for tid in tids:
        tid_clean = hub_ctl._validate_thread_id(tid)
        if tid_clean in seen_tids:
            continue
        seen_tids.add(tid_clean)
        if tid_clean not in allowed_project_tids:
            excluded_items.append({"type": "thread", "id": tid_clean, "reason": "thread_not_in_project"})
            continue
        tpath = tdir / f"{tid_clean}.jsonl"
        if not tpath.is_file() or tpath.is_symlink():
            excluded_items.append({"type": "thread", "id": tid_clean, "reason": "not_found"})
            continue
        raw = tpath.read_bytes()
        if len(raw) > max_file_bytes:
            if strict_scan:
                raise SyncError("file_too_large", f"Thread {tid_clean} vượt trần {max_file_bytes} byte ({len(raw)} byte).")
            excluded_items.append({"type": "thread", "id": tid_clean, "reason": "file_too_large"})
            continue
        hits = scan_bytes_for_secrets(raw, allow_binary=False)
        if hits:
            if strict_scan:
                raise SyncError(
                    "secret_detected_in_thread",
                    f"Phát hiện mẫu bí mật/PII trong thread {tid_clean} (dòng {hits[0][0]}: {hits[0][1]}); chặn trước khi tải lên VPS.",
                    details={"thread_id": tid_clean, "hits": hits[:10]},
                )
            excluded_items.append({"type": "thread", "id": tid_clean, "reason": f"secret:{hits[0][1]}"})
            continue
        open_item, att_refs = _extract_thread_summary_and_attachments(raw, tid_clean, machine_id)
        if open_item:
            open_items.append(open_item)
        approved_threads.append({"thread_id": tid_clean, "path": tpath, "sha256": _sha256_bytes(raw), "size": len(raw)})
        for att in att_refs:
            sha = att["sha256"]
            if sha in approved_attachments:
                continue
            apath = _find_local_attachment(adir, sha)
            if apath is None:
                excluded_items.append({"type": "attachment", "id": sha, "reason": "missing_local_file"})
                continue
            asize = apath.stat().st_size
            if asize > max_file_bytes:
                if strict_scan:
                    raise SyncError("file_too_large", f"Đính kèm {sha} vượt trần {max_file_bytes} byte.")
                excluded_items.append({"type": "attachment", "id": sha, "reason": "file_too_large"})
                continue
            if _sha256_file(apath) != sha:
                excluded_items.append({"type": "attachment", "id": sha, "reason": "sha_mismatch"})
                continue
            approved_attachments[sha] = {"sha256": sha, "name": att["name"], "path": apath, "size": asize}

    return approved_threads, list(approved_attachments.values()), open_items, excluded_items


def _find_local_attachment(adir: Path, sha256_hex: str) -> Path | None:
    if not adir.is_dir():
        return None
    direct = adir / sha256_hex
    if direct.is_file() and not direct.is_symlink():
        return direct
    for candidate in adir.rglob(f"{sha256_hex}*"):
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return None


def install_synced_history_readonly(home: Path, project_id: str, staging_dir: Path, manifest: dict) -> Path:
    """Atomically replace ~/.traodoi/synced_history/<project_id>/ WITHOUT touching live threads/ or cursors/."""
    dest = synced_history_root(home, project_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".hist-{project_id}-", dir=str(dest.parent)))
    try:
        (tmp_dir / "threads").mkdir()
        (tmp_dir / "attachments").mkdir()
        shutil.copy2(staging_dir / "manifest.json", tmp_dir / "manifest.json")
        for t_item in manifest.get("threads", []):
            tid = hub_ctl._validate_thread_id(str(t_item["thread_id"]))
            src = staging_dir / "threads" / f"{tid}.jsonl"
            if _sha256_file(src) != t_item["sha256"]:
                raise SyncError("sha_mismatch", f"SHA thread {tid} lệch khi nhập kho lịch sử.")
            shutil.copy2(src, tmp_dir / "threads" / f"{tid}.jsonl")
        for a_item in manifest.get("attachments", []):
            sha = hub_ctl._validate_sha256(str(a_item["sha256"]))
            src = staging_dir / "attachments" / sha
            if _sha256_file(src) != sha:
                raise SyncError("sha_mismatch", f"SHA đính kèm {sha} lệch khi nhập kho lịch sử.")
            shutil.copy2(src, tmp_dir / "attachments" / sha)
        backup = None
        if dest.exists():
            backup = Path(tempfile.mkdtemp(prefix=f".hist-old-{project_id}-", dir=str(dest.parent)))
            backup.rmdir()
            os.replace(dest, backup)
        try:
            os.replace(tmp_dir, dest)
        except Exception:
            if backup and backup.exists():
                os.replace(backup, dest)
            raise
        if backup and backup.exists():
            _rmtree_force(backup, ignore_errors=True)
        return dest
    except Exception:
        _rmtree_force(tmp_dir, ignore_errors=True)
        raise


def load_synced_history(home: Path, project_id: str) -> dict:
    """Read-only loader for ~/.traodoi/synced_history/<project_id>/ verifying raw JSONL & attachment SHA256."""
    root = synced_history_root(home, project_id)
    mpath = root / "manifest.json"
    if not mpath.is_file():
        return {"exists": False, "project_id": project_id, "manifest": None, "threads": [], "attachments": [], "open_items": []}
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    threads = []
    for t_item in manifest.get("threads", []):
        tid = t_item["thread_id"]
        tpath = root / "threads" / f"{tid}.jsonl"
        sha_ok = tpath.is_file() and _sha256_file(tpath) == t_item["sha256"]
        events = []
        if tpath.is_file():
            for raw in tpath.read_text(encoding="utf-8", errors="replace").splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    events.append(json.loads(raw))
                except json.JSONDecodeError:
                    continue
        threads.append(
            {
                "thread_id": tid,
                "sha256": t_item["sha256"],
                "sha256_ok": sha_ok,
                "path": str(tpath),
                "events": events,
            }
        )
    attachments = []
    for a_item in manifest.get("attachments", []):
        sha = a_item["sha256"]
        apath = root / "attachments" / sha
        attachments.append(
            {
                "sha256": sha,
                "name": a_item.get("name", sha),
                "size": a_item.get("size", 0),
                "path": str(apath),
                "sha256_ok": apath.is_file() and _sha256_file(apath) == sha,
            }
        )
    return {
        "exists": True,
        "project_id": project_id,
        "manifest": manifest,
        "threads": threads,
        "attachments": attachments,
        "open_items": manifest.get("open_items", []),
    }


# ---------------------------------------------------------------------------
# Hub high-level protocol helpers
# ---------------------------------------------------------------------------

def _upload_file_to_staging(
    transport: HubTransport,
    *,
    project_id: str,
    staging_id: str,
    role: str,
    item_id: str,
    file_path: Path,
    chunk_size: int = DEFAULT_CHUNK_BYTES,
) -> None:
    offset = 0
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk and offset > 0:
                break
            transport.call(
                {
                    "op": "stage_write",
                    "project_id": project_id,
                    "staging_id": staging_id,
                    "role": role,
                    "item_id": item_id,
                    "offset": offset,
                    "data_b64": base64.b64encode(chunk).decode("ascii"),
                }
            )
            offset += len(chunk)
            if not chunk:
                break


def _download_file_from_checkpoint(
    transport: HubTransport,
    *,
    project_id: str,
    rev: int,
    checkpoint_hash: str,
    role: str,
    item_id: str,
    dest_path: Path,
    expected_sha256: str,
    chunk_size: int = DEFAULT_CHUNK_BYTES,
) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    offset = 0
    with dest_path.open("wb") as fh:
        while True:
            resp = transport.call(
                {
                    "op": "download_chunk",
                    "project_id": project_id,
                    "rev": rev,
                    "checkpoint_hash": checkpoint_hash,
                    "role": role,
                    "item_id": item_id,
                    "offset": offset,
                    "length": chunk_size,
                }
            )
            chunk = base64.b64decode(resp["data_b64"].encode("ascii"))
            fh.write(chunk)
            offset += len(chunk)
            if resp.get("eof"):
                break
    actual = _sha256_file(dest_path)
    if actual != expected_sha256:
        raise SyncError("download_sha_mismatch", f"SHA tệp tải về không khớp ({role}/{item_id}): {actual} != {expected_sha256}")


# ---------------------------------------------------------------------------
# Public Sync API
# ---------------------------------------------------------------------------

def list_hub_projects(home: Path, transport: HubTransport) -> list[dict]:
    resp = transport.call({"op": "list_projects"})
    cfg = load_machine_config(home)
    out = []
    for proj in resp.get("projects", []):
        pid = proj["project_id"]
        local_rec = cfg.get("projects", {}).get(pid, {})
        lpath = Path(local_rec["local_path"]) if local_rec.get("local_path") else None
        status_text = "Chưa có checkpoint" if proj.get("published_checkpoint") is None else f"rev {proj['revision']} ({proj['active_host']})"
        out.append(
            {
                **proj,
                "local_path": str(lpath) if lpath else "",
                "local_exists": bool(lpath and lpath.is_dir()),
                "pending_offline_handoff": bool(local_rec.get("pending_offline_handoff", False)),
                "status_text": status_text,
            }
        )
    return out


def register_project(
    home: Path,
    transport: HubTransport,
    *,
    project_id: str,
    local_path: str | Path,
    name: str | None = None,
    kind: str = "git",
    default_branch: str = "main",
    approved_origin: str = "",
    approved_hook: dict | None = None,
    protected_production: bool = False,
) -> dict:
    pid = hub_ctl._validate_project_id(project_id)
    lpath = Path(local_path).expanduser().resolve()
    if not lpath.is_dir():
        raise SyncError("local_path_missing", f"Thư mục dự án không tồn tại: {lpath}")
    if kind == "git" and not (lpath / ".git").exists():
        raise SyncError("not_a_git_repo", f"Thư mục không phải repo Git: {lpath}")
    resp = transport.call(
        {
            "op": "init_project",
            "project_id": pid,
            "name": name or pid,
            "kind": kind,
            "default_branch": default_branch,
            "approved_origin": approved_origin,
            "approved_hook": approved_hook,
            "protected_production": protected_production,
            "sync_enabled": not protected_production,
        }
    )
    set_local_project_entry(home, pid, lpath, last_revision=0, pending_offline_handoff=False)
    return resp["project"]


def handoff_send(
    home: Path,
    transport: HubTransport,
    *,
    project_id: str,
    summary: str = "",
    selected_untracked: list[str] | None = None,
    selected_thread_ids: list[str] | None = None,
    strict_thread_scan: bool = True,
    allow_binary: bool = False,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    doc_allowlist: list[str] | None = None,
    on_before_publish=None,
    doc_removed_paths: list[str] | None = None,
    progress_cb=None,
) -> dict:
    """Gửi bàn giao: preflight, optional WIP commit (no --no-verify), deep scan, 2-phase publish."""
    pid = hub_ctl._validate_project_id(project_id)
    lpath = get_local_project_path(home, pid)
    if lpath is None or not lpath.is_dir():
        raise SyncError("local_not_mapped", f"Dự án {pid} chưa được ánh xạ thư mục cục bộ trên máy này.")

    # Step 1: Preflight check against Hub (if offline -> keep local WIP & mark pending_offline_handoff).
    try:
        state = transport.call({"op": "get_project", "project_id": pid})["project"]
    except SyncOfflineError:
        set_local_project_entry(home, pid, lpath, pending_offline_handoff=True)
        raise

    if state.get("protected_production"):
        raise SyncError("protected_production", "Dự án production bị loại khỏi đồng bộ tự động.")
    if not state.get("sync_enabled"):
        raise SyncError("sync_disabled", "Dự án đang TẮT đồng bộ.")
    if state.get("active_host") != transport.machine_id:
        raise SyncError(
            "not_active_host",
            f"Máy này ({transport.machine_id}) không giữ quyền ghi dự án {pid} (hiện tại: {state.get('active_host')}).",
        )
    external_store = state.get("storage_mode") == hub_ctl.STORAGE_MODE_EXTERNAL
    if external_store and state["kind"] == "docs":
        from traodoi_sync_drive import DriveSyncError
        from traodoi_sync_external import send_docs

        try:
            return send_docs(
                home, transport, state, lpath, summary=summary,
                selected_thread_ids=selected_thread_ids, strict_thread_scan=strict_thread_scan,
                allow_binary=allow_binary, max_file_bytes=max_file_bytes, doc_allowlist=doc_allowlist,
                doc_removed_paths=doc_removed_paths, progress_cb=progress_cb,
                on_before_publish=on_before_publish,
            )
        except DriveSyncError as exc:
            raise SyncError(exc.code, str(exc)) from exc

    expected_rev = int(state["revision"])
    kind = state["kind"]

    # Step 2: Prepare Git or Docs payload and scan ALL outgoing bytes BEFORE contacting staging.
    tmp_parent = None
    if external_store:
        from traodoi_sync_external import _read_file, _status_file, _workspace

        if _read_file(_status_file(home, pid)).get("status") not in (None, "completed"):
            raise SyncError("apply_pending", "Còn giao dịch cần phục hồi trước khi gửi Git.")
        tmp_parent = _workspace(lpath, pid, "outgoing")
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"traodoi-send-{pid}-", dir=tmp_parent))
    staging_id = f"st-{int(time.time())}-{secrets.token_hex(6)}"
    staging_opened = False
    try:
        branch = state.get("default_branch", "main")
        commit_sha = ""
        tree_sha = ""
        bundle_path: Path | None = None
        bundle_sha = ""
        bundle_ref = ""
        doc_files_meta: list[dict] = []
        doc_files_src: list[tuple[str, Path]] = []

        # Validate selected threads BEFORE mutating Git working tree or contacting staging!
        approved_threads, approved_attachments, open_items, excluded_items = prepare_threads_for_sync(
            home,
            lpath,
            transport.machine_id,
            selected_thread_ids=selected_thread_ids,
            max_file_bytes=max_file_bytes,
            strict_scan=strict_thread_scan,
        )
        foreign_excluded = [item["id"] for item in excluded_items if item.get("reason") == "thread_not_in_project"]
        if foreign_excluded and strict_thread_scan:
            raise SyncError(
                "thread_not_in_project",
                f"Thread không thuộc dự án {pid} ({', '.join(foreign_excluded)}); chặn trước khi gửi.",
                details={"foreign_thread_ids": foreign_excluded},
            )

        if kind == "git":
            check_git_identity(lpath)
            if state.get("approved_hook"):
                verify_and_apply_approved_hook(lpath, state["approved_hook"], apply_config=False)
            wt = inspect_working_tree(lpath)
            branch = wt["branch"]
            if wt["untracked_files"] and selected_untracked is None:
                raise UntrackedSelectionRequired(wt["untracked_files"])
            chosen_untracked = [p for p in (selected_untracked or []) if p in wt["untracked_files"]]

            # Check size & secrets on all files about to be committed, AND protect diverged wip/<pid> ref!
            if wt["tracked_dirty"] or chosen_untracked:
                commit_msg = f"WIP handoff ({transport.machine_id}): {summary or 'bàn giao'}"
                msg_hits = scan_text_for_secrets(commit_msg)
                if msg_hits:
                    raise SyncError(
                        "secret_detected_in_git_history",
                        f"Phát hiện mẫu bí mật/PII trong tóm tắt commit WIP ({msg_hits[0][1]}); chặn trước khi commit.",
                        details={"hits": msg_hits[:10]},
                    )
                for rel in list(wt["tracked_dirty"]) + list(chosen_untracked):
                    fp = lpath / rel
                    if fp.is_symlink():
                        raise SyncError("symlink_forbidden", f"Không cho phép symlink trong WIP: {rel}")
                    if fp.is_file():
                        if fp.stat().st_size > max_file_bytes:
                            raise SyncError("file_too_large", f"Tệp vượt trần {max_file_bytes} byte: {rel}")
                        hits = scan_bytes_for_secrets(fp.read_bytes(), allow_binary=allow_binary)
                        if hits:
                            raise SyncError(
                                "secret_detected_in_working_tree",
                                f"Phát hiện mẫu bí mật/PII tại {rel}:{hits[0][0]} ({hits[0][1]}); chặn trước commit WIP.",
                                details={"path": rel, "hits": hits[:10]},
                            )
                wip_branch = f"wip/{pid}"
                if branch != wip_branch:
                    wip_ref = _resolve_branch_sha(lpath, wip_branch)
                    if wip_ref is not None:
                        if wip_ref != wt["head_sha"] and not _is_ancestor(lpath, wip_ref, wt["head_sha"]):
                            raise SyncError(
                                "diverged_wip_branch",
                                f"Nhánh {wip_branch} ({wip_ref[:10]}) đã có commit phân nhánh so với HEAD ({wt['head_sha'][:10]}); dừng để không ghi đè ref cũ.",
                                details={"wip_branch": wip_branch, "wip_ref": wip_ref, "head_sha": wt["head_sha"]},
                            )
                        # Safe: wip_ref equals HEAD or is a proven ancestor of HEAD -> fast-forward only!
                        if wip_ref != wt["head_sha"]:
                            _run_git(lpath, ["branch", "-f", wip_branch, wt["head_sha"]])
                        _run_git(lpath, ["checkout", wip_branch])
                    else:
                        _run_git(lpath, ["checkout", "-b", wip_branch])
                    branch = wip_branch
                if wt["tracked_dirty"]:
                    _run_git(lpath, ["add", "-u"])
                if chosen_untracked:
                    _run_git(lpath, ["add", "--", *chosen_untracked])
                # NEVER pass --no-verify: repository hooks (e.g. .githooks/pre-commit) MUST run!
                _run_git(lpath, ["commit", "-m", commit_msg])

            wt_after = inspect_working_tree(lpath)
            branch = wt_after["branch"]
            if branch == "HEAD":
                raise SyncError("detached_head", "Repo đang ở detached HEAD; hãy chuyển sang một nhánh trước khi bàn giao.")
            commit_sha = wt_after["head_sha"]
            tree_sha = wt_after["tree_sha"]

            # Scan EVERY reachable object (commits, tags, blobs, missing) BEFORE bundling/uploading byte 1 (T6(b)).
            local_proj_cfg = load_machine_config(home).get("projects", {}).get(pid, {})
            git_scan_allowlist = local_proj_cfg.get("git_scan_allowlist") if isinstance(local_proj_cfg, dict) else None
            history_violations = scan_git_reachable_history(
                lpath,
                branch,
                max_file_bytes=max_file_bytes,
                allow_binary=allow_binary,
                project_id=pid,
                scan_allowlist=git_scan_allowlist,
            )
            if history_violations:
                first = history_violations[0]
                raise SyncError(
                    "secret_detected_in_git_history",
                    f"Phát hiện mẫu bí mật/PII hoặc tệp quá lớn trong lịch sử Git ({first['path']}:{first['line']} {first['pattern']}); chặn trước khi gửi lên VPS.",
                    details={"violations": history_violations[:10]},
                )

            if external_store:
                from traodoi_sync_drive import DriveSyncError
                from traodoi_sync_external import send_git

                try:
                    return send_git(
                        home, transport, state, lpath, tmp_dir, branch=branch, commit_sha=commit_sha,
                        tree_sha=tree_sha, summary=summary, threads=approved_threads,
                        attachments=approved_attachments, open_items=open_items, excluded=excluded_items,
                        on_before_publish=on_before_publish, progress_cb=progress_cb,
                    )
                except DriveSyncError as exc:
                    raise SyncError(exc.code, str(exc)) from exc

            bundle_path = tmp_dir / "repo.bundle"
            bundle_ref = f"refs/heads/{branch}"
            _run_git(lpath, ["bundle", "create", str(bundle_path), bundle_ref])
            if bundle_path.stat().st_size > max_file_bytes:
                raise SyncError("file_too_large", f"repo.bundle vượt trần {max_file_bytes} byte.")
            bundle_sha = _sha256_file(bundle_path)
        else:
            # Non-Git docs allowlist snapshot
            rel_paths = doc_allowlist
            if rel_paths is None:
                rel_paths = [
                    p.relative_to(lpath).as_posix()
                    for p in sorted(lpath.rglob("*"))
                    if p.is_file() and not p.is_symlink() and ".git" not in p.relative_to(lpath).parts
                ]
            for rel in sorted(set(rel_paths)):
                clean_rel = hub_ctl._validate_relpath(rel)
                src = lpath.joinpath(*PurePosixPath(clean_rel).parts)
                if src.is_symlink():
                    raise SyncError("symlink_forbidden", f"Không cho phép symlink: {clean_rel}")
                if not src.is_file():
                    continue
                raw = src.read_bytes()
                if len(raw) > max_file_bytes:
                    raise SyncError("file_too_large", f"Tệp tài liệu vượt trần {max_file_bytes} byte: {clean_rel}")
                hits = scan_bytes_for_secrets(raw, allow_binary=False)
                if hits:
                    raise SyncError(
                        "secret_detected_in_docs",
                        f"Phát hiện mẫu bí mật/PII tại {clean_rel}:{hits[0][0]} ({hits[0][1]}); chặn trước khi gửi lên VPS.",
                        details={"path": clean_rel, "hits": hits[:10]},
                    )
                doc_files_meta.append({"path": clean_rel, "sha256": _sha256_bytes(raw), "size": len(raw)})
                doc_files_src.append((clean_rel, src))

        # Threads already validated & scanned before Git mutation / staging.
        manifest = {
            "schema": 1,
            "project_id": pid,
            "kind": kind,
            "branch": branch,
            "commit_sha": commit_sha,
            "tree_sha": tree_sha,
            "bundle_sha256": bundle_sha,
            "bundle_ref": bundle_ref,
            "summary": summary,
            "open_items": open_items,
            "excluded_items": excluded_items,
            "threads": [{"thread_id": t["thread_id"], "sha256": t["sha256"], "size": t["size"]} for t in approved_threads],
            "attachments": [{"sha256": a["sha256"], "name": a["name"], "size": a["size"]} for a in approved_attachments],
            "doc_files": doc_files_meta,
        }
        manifest_path = tmp_dir / "manifest.json"
        manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
        manifest_path.write_bytes(manifest_bytes)

        expected_bytes = (
            len(manifest_bytes)
            + (bundle_path.stat().st_size if bundle_path else 0)
            + sum(t["size"] for t in approved_threads)
            + sum(a["size"] for a in approved_attachments)
            + sum(d["size"] for d in doc_files_meta)
        )

        # Step 4: Phase 1 staging -> Phase 2 atomic publish under lock.
        try:
            transport.call(
                {
                    "op": "stage_begin",
                    "project_id": pid,
                    "staging_id": staging_id,
                    "expected_revision": expected_rev,
                    "expected_bytes": expected_bytes,
                }
            )
            staging_opened = True
            if bundle_path:
                _upload_file_to_staging(transport, project_id=pid, staging_id=staging_id, role="bundle", item_id="repo.bundle", file_path=bundle_path)
            for rel, src in doc_files_src:
                _upload_file_to_staging(transport, project_id=pid, staging_id=staging_id, role="doc_file", item_id=rel, file_path=src)
            for t in approved_threads:
                _upload_file_to_staging(transport, project_id=pid, staging_id=staging_id, role="thread", item_id=t["thread_id"], file_path=t["path"])
            for a in approved_attachments:
                _upload_file_to_staging(transport, project_id=pid, staging_id=staging_id, role="attachment", item_id=a["sha256"], file_path=a["path"])
            _upload_file_to_staging(transport, project_id=pid, staging_id=staging_id, role="manifest", item_id="manifest.json", file_path=manifest_path)

            if on_before_publish is not None:
                on_before_publish(state, staging_id)

            pub_resp = transport.call(
                {
                    "op": "publish",
                    "project_id": pid,
                    "staging_id": staging_id,
                    "expected_revision": expected_rev,
                }
            )
            staging_opened = False
            updated = pub_resp["project"]
            # Readback verification on Hub
            readback = transport.call({"op": "get_project", "project_id": pid})["project"]
            if readback["revision"] != updated["revision"] or readback["published_checkpoint"]["checkpoint_hash"] != updated["published_checkpoint"]["checkpoint_hash"]:
                raise SyncError("readback_mismatch", "Đọc lại mốc công bố từ VPS không khớp.")
            set_local_project_entry(
                home,
                pid,
                lpath,
                last_revision=updated["revision"],
                last_checkpoint_hash=updated["published_checkpoint"]["checkpoint_hash"],
                pending_offline_handoff=False,
            )
            return {"project": updated, "excluded_items": excluded_items}
        except SyncOfflineError:
            set_local_project_entry(home, pid, lpath, pending_offline_handoff=True)
            raise
        except Exception:
            if staging_opened:
                try:
                    transport.call({"op": "stage_abort", "project_id": pid, "staging_id": staging_id})
                except Exception:
                    pass
            raise
    finally:
        _rmtree_force(tmp_dir, ignore_errors=True)


def _dir_is_empty_or_missing(path: Path) -> bool:
    if not path.exists():
        return True
    if not path.is_dir():
        return False
    return not any(path.iterdir())


def _is_ancestor(repo: Path, older: str, newer: str) -> bool:
    proc = _run_git(repo, ["merge-base", "--is-ancestor", older, newer], check=False)
    return proc.returncode == 0


def handoff_receive(
    home: Path,
    transport: HubTransport,
    *,
    project_id: str,
    target_dir: str | Path | None = None,
    workspace_root: str | Path | None = None,
    on_before_claim=None,
    on_after_claim_before_apply=None,
    progress_cb=None,
) -> dict:
    """Nhận tiếp nối: download to local staging -> preflight/clone in temp -> CAS claim -> apply."""
    pid = hub_ctl._validate_project_id(project_id)
    project = transport.call({"op": "get_project", "project_id": pid})["project"]
    if project.get("storage_mode") == hub_ctl.STORAGE_MODE_EXTERNAL:
        from traodoi_sync_drive import DriveSyncError
        from traodoi_sync_external import receive_external

        try:
            return receive_external(
                home, transport, pid, target_dir=target_dir, workspace_root=workspace_root,
                on_before_claim=on_before_claim, on_after_claim_before_apply=on_after_claim_before_apply,
                progress_cb=progress_cb,
            )
        except DriveSyncError as exc:
            raise SyncError(exc.code, str(exc)) from exc
    dl_meta = transport.call({"op": "download_manifest", "project_id": pid})
    state = dl_meta["project"]
    manifest = dl_meta["manifest"]
    pub = state.get("published_checkpoint")
    if not state.get("sync_enabled"):
        raise SyncError("sync_disabled", "Dự án đang TẮT đồng bộ.")
    if not isinstance(pub, dict):
        raise SyncError("no_checkpoint", "Dự án chưa có checkpoint nào để nhận.")
    expected_rev = int(state["revision"])
    cp_rev = int(pub["rev"])
    cp_hash = str(pub["checkpoint_hash"])
    kind = state["kind"]

    offline_source_notice = ""
    if state.get("active_host") and state["active_host"] != transport.machine_id:
        offline_source_notice = (
            f"Nhận từ mốc đã công bố rev {cp_rev}; nếu máy nguồn ({state['active_host']}) đang tắt/ngoại tuyến, "
            "mọi thay đổi WIP ngoài mốc công bố vẫn nằm trên máy nguồn."
        )

    # Download all checkpoint payloads to persistent local staging dir (kept if claim fails!).
    stage_dir = local_staging_root(home, pid) / f"rev-{cp_rev}-{cp_hash[:12]}"
    if stage_dir.exists():
        _rmtree_force(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)
    (stage_dir / "threads").mkdir()
    (stage_dir / "attachments").mkdir()
    (stage_dir / "docs").mkdir()

    _download_file_from_checkpoint(
        transport,
        project_id=pid,
        rev=cp_rev,
        checkpoint_hash=cp_hash,
        role="manifest",
        item_id="manifest.json",
        dest_path=stage_dir / "manifest.json",
        expected_sha256=pub["manifest_sha256"],
    )
    computed_hash = hub_ctl._canonical_checkpoint_hash(
        commit_sha=pub["commit_sha"],
        tree_sha=pub["tree_sha"],
        branch=pub["branch"],
        manifest_sha256=pub["manifest_sha256"],
    )
    if computed_hash != cp_hash:
        raise SyncError("checkpoint_hash_mismatch", "checkpoint_hash tính lại không khớp bản công bố.")

    staged_bundle = stage_dir / "repo.bundle"
    if kind == "git":
        _download_file_from_checkpoint(
            transport,
            project_id=pid,
            rev=cp_rev,
            checkpoint_hash=cp_hash,
            role="bundle",
            item_id="repo.bundle",
            dest_path=staged_bundle,
            expected_sha256=pub["bundle_sha256"],
        )
    else:
        for d_item in manifest.get("doc_files", []):
            rel = hub_ctl._validate_relpath(str(d_item["path"]))
            dst = stage_dir / "docs" / PurePosixPath(rel)
            _download_file_from_checkpoint(
                transport,
                project_id=pid,
                rev=cp_rev,
                checkpoint_hash=cp_hash,
                role="doc_file",
                item_id=rel,
                dest_path=dst,
                expected_sha256=d_item["sha256"],
            )

    for t_item in manifest.get("threads", []):
        tid = hub_ctl._validate_thread_id(str(t_item["thread_id"]))
        _download_file_from_checkpoint(
            transport,
            project_id=pid,
            rev=cp_rev,
            checkpoint_hash=cp_hash,
            role="thread",
            item_id=tid,
            dest_path=stage_dir / "threads" / f"{tid}.jsonl",
            expected_sha256=t_item["sha256"],
        )
    for a_item in manifest.get("attachments", []):
        sha = hub_ctl._validate_sha256(str(a_item["sha256"]))
        _download_file_from_checkpoint(
            transport,
            project_id=pid,
            rev=cp_rev,
            checkpoint_hash=cp_hash,
            role="attachment",
            item_id=sha,
            dest_path=stage_dir / "attachments" / sha,
            expected_sha256=sha,
        )

    # Determine fresh creation vs existing local checkout BEFORE claim!
    cfg = load_machine_config(home)
    mapped_path = get_local_project_path(home, pid)
    is_fresh = mapped_path is None or not mapped_path.is_dir()
    if is_fresh:
        ws_root = Path(workspace_root) if workspace_root else Path(cfg["workspace_root"])
        dest_path = Path(target_dir).expanduser().resolve(strict=False) if target_dir else (ws_root / pid).resolve(strict=False)
        if not _dir_is_empty_or_missing(dest_path):
            raise SyncError(
                "target_dir_not_empty",
                f"Thư mục đích đã tồn tại và không rỗng ({dest_path}); dừng trước claim, 0 byte bị ghi đè.",
                details={"target_dir": str(dest_path), "staging_dir": str(stage_dir)},
            )
    else:
        dest_path = mapped_path

    prepared_clone_dir: Path | None = None
    if kind == "git":
        if is_fresh:
            # Prepare clone in temp staging and verify commit/tree SHA BEFORE claim (Codex r4.3 fix!).
            prepared_clone_dir = stage_dir / "prepared_clone"
            _run_git(stage_dir, ["clone", str(staged_bundle), str(prepared_clone_dir)])
            _run_git(prepared_clone_dir, ["checkout", "-B", pub["branch"], pub["commit_sha"]])
            got_commit = _run_git(prepared_clone_dir, ["rev-parse", "--verify", "HEAD"]).stdout.strip()
            got_tree = _run_git(prepared_clone_dir, ["rev-parse", "--verify", "HEAD^{tree}"]).stdout.strip()
            if got_commit != pub["commit_sha"] or got_tree != pub["tree_sha"]:
                raise SyncError("clone_sha_mismatch", f"Clone tạm không khớp commit/tree SHA ({got_commit}/{got_tree}).")
            # Fix origin immediately so it NEVER points to the temp bundle path!
            approved_origin = str(state.get("approved_origin") or "").strip()
            if approved_origin:
                _run_git(prepared_clone_dir, ["remote", "set-url", "origin", approved_origin])
            else:
                _run_git(prepared_clone_dir, ["remote", "remove", "origin"])
            # Apply & verify ONLY explicitly approved hooks declared in project metadata!
            if state.get("approved_hook"):
                verify_and_apply_approved_hook(prepared_clone_dir, state["approved_hook"], apply_config=True)
        else:
            # Existing checkout: MUST be clean and non-diverged BEFORE claim!
            wt = inspect_working_tree(dest_path)
            if not wt["clean"]:
                raise SyncError(
                    "dirty_checkout",
                    "Checkout cục bộ đang có thay đổi chưa commit; dừng để không ghi đè (0 byte bị sửa). Có thể mở worktree riêng.",
                    details={"tracked_dirty": wt["tracked_dirty"], "untracked_files": wt["untracked_files"], "staging_dir": str(stage_dir), "bundle_path": str(staged_bundle), "commit_sha": pub["commit_sha"]},
                )
            # Check divergence against incoming bundle commit using temp fetch into FETCH_HEAD (non-mutating to branches).
            _run_git(dest_path, ["fetch", str(staged_bundle), f"refs/heads/{pub['branch']}"])
            fetched_sha = _run_git(dest_path, ["rev-parse", "--verify", "FETCH_HEAD"]).stdout.strip()
            if fetched_sha != pub["commit_sha"]:
                raise SyncError("bundle_commit_mismatch", f"FETCH_HEAD ({fetched_sha}) != commit_sha ({pub['commit_sha']}).")
            if wt["head_sha"] != pub["commit_sha"] and not _is_ancestor(dest_path, wt["head_sha"], pub["commit_sha"]):
                raise SyncError(
                    "diverged_checkout",
                    f"Nhánh cục bộ ({wt['head_sha'][:10]}) đã phân nhánh so với mốc bàn giao ({pub['commit_sha'][:10]}); dừng để không ghi đè. Có thể mở worktree riêng.",
                    details={"local_head": wt["head_sha"], "incoming_head": pub["commit_sha"], "staging_dir": str(stage_dir), "bundle_path": str(staged_bundle), "commit_sha": pub["commit_sha"]},
                )
            # Also check target branch ref refs/heads/<branch> (even if HEAD is on clean main!).
            target_ref_sha = _resolve_branch_sha(dest_path, pub["branch"])
            if target_ref_sha is not None and target_ref_sha != pub["commit_sha"] and not _is_ancestor(dest_path, target_ref_sha, pub["commit_sha"]):
                raise SyncError(
                    "diverged_branch",
                    f"Ref nhánh đích {pub['branch']} ({target_ref_sha[:10]}) đã phân nhánh so với mốc bàn giao ({pub['commit_sha'][:10]}); dừng trước claim để không ghi đè. Có thể mở worktree riêng.",
                    details={
                        "branch": pub["branch"],
                        "local_ref": target_ref_sha,
                        "local_head": wt["head_sha"],
                        "incoming_head": pub["commit_sha"],
                        "staging_dir": str(stage_dir),
                        "bundle_path": str(staged_bundle),
                        "commit_sha": pub["commit_sha"],
                    },
                )

    if on_before_claim is not None:
        on_before_claim(state, stage_dir)

    # CAS Claim under project.lock on VPS (verifies sync_enabled, expected_revision, expected_checkpoint_hash).
    try:
        claim_resp = transport.call(
            {
                "op": "claim",
                "project_id": pid,
                "expected_revision": expected_rev,
                "expected_checkpoint_hash": cp_hash,
            }
        )
    except SyncError as exc:
        # Leave downloaded payload in stage_dir; do NOT touch working tree or synced_history!
        raise SyncError(
            exc.code,
            f"Chưa tiếp nối: {exc.message}",
            details={**exc.details, "staging_dir": str(stage_dir), "applied": False},
        ) from exc

    claimed_state = claim_resp["project"]

    if on_after_claim_before_apply is not None:
        on_after_claim_before_apply(claimed_state, dest_path, stage_dir)

    # Re-check destination readiness RIGHT BEFORE applying (Codex r4.3 fix!).
    if is_fresh:
        if not _dir_is_empty_or_missing(dest_path):
            raise SyncError(
                "target_changed_before_apply",
                f"Chưa tiếp nối: thư mục đích đã thay đổi sau khi tải ({dest_path}); dữ liệu giữ nguyên ở vùng tạm, 0 byte bị ghi đè.",
                details={"target_dir": str(dest_path), "staging_dir": str(stage_dir), "applied": False, "claimed_revision": claimed_state["revision"]},
            )
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        if dest_path.exists() and dest_path.is_dir():
            dest_path.rmdir()
        if kind == "git":
            assert prepared_clone_dir is not None
            shutil.move(str(prepared_clone_dir), str(dest_path))
        else:
            shutil.copytree(stage_dir / "docs", dest_path)
    else:
        if kind == "git":
            wt_now = inspect_working_tree(dest_path)
            if not wt_now["clean"]:
                raise SyncError(
                    "target_changed_before_apply",
                    "Chưa tiếp nối: checkout cục bộ vừa bị bẩn ngay trước khi áp dụng; 0 byte bị ghi đè.",
                    details={"staging_dir": str(stage_dir), "applied": False},
                )
            if wt_now["head_sha"] != pub["commit_sha"] and not _is_ancestor(dest_path, wt_now["head_sha"], pub["commit_sha"]):
                raise SyncError(
                    "target_changed_before_apply",
                    "Chưa tiếp nối: HEAD cục bộ vừa phân nhánh ngay trước khi áp dụng; 0 ref bị ghi đè.",
                    details={"staging_dir": str(stage_dir), "applied": False},
                )
            ref_now = _resolve_branch_sha(dest_path, pub["branch"])
            if ref_now is not None and ref_now != pub["commit_sha"] and not _is_ancestor(dest_path, ref_now, pub["commit_sha"]):
                raise SyncError(
                    "target_changed_before_apply",
                    f"Chưa tiếp nối: ref nhánh {pub['branch']} vừa phân nhánh ngay trước khi áp dụng; 0 ref bị ghi đè.",
                    details={"staging_dir": str(stage_dir), "applied": False},
                )
            # Non-destructive apply ONLY (never force-reset via checkout -B!).
            if ref_now is None:
                _run_git(dest_path, ["checkout", "-b", pub["branch"], pub["commit_sha"]])
            elif ref_now == pub["commit_sha"]:
                _run_git(dest_path, ["checkout", pub["branch"]])
            else:
                _run_git(dest_path, ["checkout", pub["branch"]])
                _run_git(dest_path, ["merge", "--ff-only", pub["commit_sha"]])
            got_commit = _run_git(dest_path, ["rev-parse", "--verify", "HEAD"]).stdout.strip()
            got_tree = _run_git(dest_path, ["rev-parse", "--verify", "HEAD^{tree}"]).stdout.strip()
            if got_commit != pub["commit_sha"] or got_tree != pub["tree_sha"]:
                raise SyncError("apply_sha_mismatch", "SHA sau khi áp dụng không khớp mốc bàn giao.")
            if claimed_state.get("approved_hook"):
                verify_and_apply_approved_hook(dest_path, claimed_state["approved_hook"], apply_config=False)
        else:
            for d_item in manifest.get("doc_files", []):
                rel = hub_ctl._validate_relpath(str(d_item["path"]))
                src = stage_dir / "docs" / PurePosixPath(rel)
                dst = dest_path.joinpath(*PurePosixPath(rel).parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

    # Save local machine mapping & install read-only synced history OUTSIDE live threads/.
    set_local_project_entry(
        home,
        pid,
        dest_path,
        last_revision=claimed_state["revision"],
        last_checkpoint_hash=cp_hash,
        pending_offline_handoff=False,
    )
    history_dir = install_synced_history_readonly(home, pid, stage_dir, manifest)
    _rmtree_force(stage_dir, ignore_errors=True)

    return {
        "applied": True,
        "fresh_clone": is_fresh,
        "project": claimed_state,
        "local_path": str(dest_path),
        "history_dir": str(history_dir),
        "offline_source_notice": offline_source_notice,
        "open_items": manifest.get("open_items", []),
    }


def preview_handoff_send(home: Path, project_id: str) -> dict | None:
    from traodoi_sync_external import _base_file, _read_file

    pid = hub_ctl._validate_project_id(project_id)
    scope = load_machine_config(home)["projects"].get(pid, {})
    selected = scope.get("doc_allowlist")
    if not isinstance(selected, list):
        return None
    old = {row["path"] for row in _read_file(_base_file(home, pid)).get("doc_files", [])}
    return {"added": sorted(set(selected) - old), "deleted": scope.get("doc_removed_paths", []),
            "selected": len(selected)}


def set_document_scope(home: Path, project_id: str, path: Path) -> dict:
    from traodoi_sync_drive import DriveSyncError, validate_path_set

    pid = hub_ctl._validate_project_id(project_id)
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(body, dict) or not isinstance(body.get("include"), list) or not isinstance(body.get("remove", []), list):
            raise ValueError("Scope must list relative paths")
        include = validate_path_set(body["include"])
        remove = validate_path_set(body.get("remove", []))
        if set(include) & set(remove):
            raise ValueError("Selected path is also removed")
    except (OSError, ValueError, DriveSyncError) as exc:
        raise SyncError("invalid_doc_scope", f"Phạm vi tài liệu không hợp lệ: {exc}") from exc
    with _LOCAL_CONFIG_LOCK:
        cfg = load_machine_config(home)
        row = cfg["projects"].get(pid)
        if not isinstance(row, dict):
            raise SyncError("local_not_mapped", "Đăng ký hoặc nhận dự án trước khi lưu phạm vi gửi.")
        row.update(doc_allowlist=include, doc_removed_paths=remove, doc_allow_binary=body.get("allow_binary") is True)
        save_machine_config(home, cfg)
    return {"project_id": pid, "included": len(include), "removed": len(remove)}


def set_git_scan_allowlist(home: Path, project_id: str, path: Path) -> dict:
    pid = hub_ctl._validate_project_id(project_id)
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        validated = validate_git_scan_allowlist(body, expected_project_id=pid)
    except (OSError, ValueError) as exc:
        raise SyncError("invalid_git_scan_allowlist", f"Danh sách miễn quét Git không hợp lệ: {exc}") from exc
    with _LOCAL_CONFIG_LOCK:
        cfg = load_machine_config(home)
        row = cfg["projects"].get(pid)
        if not isinstance(row, dict):
            raise SyncError("local_not_mapped", "Đăng ký hoặc nhận dự án trước khi lưu danh sách miễn quét Git.")
        row["git_scan_allowlist"] = validated
        save_machine_config(home, cfg)
    return {
        "project_id": pid,
        "text_findings": len(validated["text_findings"]),
        "binary_blobs": len(validated["binary_blobs"]),
    }


def recover_project(home: Path, transport: HubTransport, *, project_id: str, progress_cb=None) -> dict:
    from traodoi_sync_drive import DriveSyncError
    from traodoi_sync_external import recover

    try:
        return recover(home, transport, hub_ctl._validate_project_id(project_id), progress_cb=progress_cb)
    except DriveSyncError as exc:
        raise SyncError(exc.code, str(exc)) from exc


def open_handoff_worktree(
    repo_path: str | Path,
    bundle_path: str | Path,
    commit_sha: str,
    dest_worktree_path: str | Path,
) -> Path:
    """Safely open a detached worktree for a handoff checkpoint when current checkout is dirty/diverged."""
    repo = Path(repo_path).resolve()
    bundle = Path(bundle_path).resolve()
    dest = Path(dest_worktree_path).resolve(strict=False)
    sha = hub_ctl._validate_sha1(commit_sha)
    if not _dir_is_empty_or_missing(dest):
        raise SyncError("worktree_dest_not_empty", f"Thư mục worktree đích không rỗng: {dest}")
    _run_git(repo, ["fetch", str(bundle), "refs/heads/*:refs/traodoi/incoming/*"])
    _run_git(repo, ["worktree", "add", "--detach", str(dest), sha])
    return dest


def toggle_project_sync(
    home: Path,
    transport: HubTransport,
    *,
    project_id: str,
    enabled: bool,
) -> dict:
    """Toggle sync OFF/ON using unified revision; on ON, compare against local without auto-overwriting."""
    pid = hub_ctl._validate_project_id(project_id)
    current = transport.call({"op": "get_project", "project_id": pid})["project"]
    updated = transport.call(
        {
            "op": "toggle_sync",
            **({"protocol_version": hub_ctl.HUB_PROTOCOL_VERSION}
               if current.get("storage_mode") == hub_ctl.STORAGE_MODE_EXTERNAL else {}),
            "project_id": pid,
            "enabled": bool(enabled),
            "expected_revision": int(current["revision"]),
        }
    )["project"]
    reconcile = {"status": "disabled", "differences": []}
    if enabled:
        reconcile = inspect_reconcile_state(home, updated)
    return {"project": updated, "reconcile": reconcile}


def inspect_reconcile_state(home: Path, hub_state: dict) -> dict:
    """Compare local checkout against Hub published_checkpoint without mutating either side."""
    pid = hub_state["project_id"]
    pub = hub_state.get("published_checkpoint")
    lpath = get_local_project_path(home, pid)
    if not isinstance(pub, dict):
        return {"status": "no_checkpoint", "differences": ["Dự án chưa có checkpoint công bố trên server."]}
    if lpath is None or not lpath.is_dir():
        return {"status": "local_missing", "differences": ["Máy này chưa có bản cục bộ; có thể bấm Nhận tiếp nối để tạo mới."]}
    if hub_state.get("kind") != "git":
        return {"status": "manual_review", "differences": ["Kiểm tra đối chiếu tệp tài liệu cục bộ trước khi chọn bản."]}
    wt = inspect_working_tree(lpath)
    diffs = []
    if not wt["clean"]:
        diffs.append(f"Cây làm việc cục bộ bẩn ({len(wt['tracked_dirty'])} sửa, {len(wt['untracked_files'])} chưa track).")
    if wt["head_sha"] != pub["commit_sha"]:
        diffs.append(f"HEAD cục bộ ({wt['head_sha'][:10]}) khác mốc server ({pub['commit_sha'][:10]}).")
    if not diffs:
        return {"status": "in_sync", "differences": []}
    return {"status": "diverged", "differences": diffs, "auto_push_blocked": True}


# ---------------------------------------------------------------------------
# CLI subcommand handler (traodoi.py sync ...)
# ---------------------------------------------------------------------------

def cmd_sync(args, *, bus_home: str) -> int:
    home = Path(bus_home)
    if getattr(args, "hub_root", None):
        transport: HubTransport = LocalHubTransport(
            hub_root=args.hub_root,
            machine_id=getattr(args, "machine", None) or load_machine_config(home)["machine_id"],
        )
    else:
        cfg = load_machine_config(home)
        if getattr(args, "machine", None):
            cfg["machine_id"] = args.machine
        transport = SshHubTransport(
            machine_id=cfg["machine_id"],
            ssh_target=getattr(args, "ssh_target", None) or cfg["ssh_target"],
            ssh_key=getattr(args, "ssh_key", None) or cfg["ssh_key"],
            ssh_known_hosts=cfg.get("ssh_known_hosts"),
        )
    action = args.sync_action
    try:
        if action == "config":
            cfg = load_machine_config(home)
            if args.machine:
                cfg["machine_id"] = hub_ctl._validate_machine_id(args.machine)
            if args.workspace_root:
                cfg["workspace_root"] = str(Path(args.workspace_root).expanduser())
            if args.ssh_target:
                cfg["ssh_target"] = args.ssh_target
            if args.ssh_key:
                cfg["ssh_key"] = str(Path(args.ssh_key).expanduser())
            if args.ssh_known_hosts:
                cfg["ssh_known_hosts"] = str(Path(args.ssh_known_hosts).expanduser())
            values = getattr(args, "rclone_executable", None), getattr(args, "rclone_config", None), getattr(args, "rclone_remote", None)
            if any(values):
                if not all(values):
                    raise SyncError("drive_config_incomplete", "Cần đủ đường dẫn rclone, tệp config và tên remote.")
                executable, rclone_config, remote_name = values
                cfg["rclone"] = {
                    "executable": str(Path(executable).expanduser().absolute()),
                    "config": str(Path(rclone_config).expanduser().absolute()),
                    "remote": remote_name,
                }
            save_machine_config(home, cfg)
            print(json.dumps(cfg, ensure_ascii=False, indent=2))
            return 0
        if action == "ping":
            print(json.dumps(transport.call({"op": "ping"}), ensure_ascii=False, indent=2))
            return 0
        if action == "list":
            print(json.dumps(list_hub_projects(home, transport), ensure_ascii=False, indent=2))
            return 0
        if action == "scope":
            print(json.dumps(set_document_scope(home, args.project_id, Path(args.file)), ensure_ascii=False))
            return 0
        if action == "scan-allowlist":
            print(json.dumps(set_git_scan_allowlist(home, args.project_id, Path(args.file)), ensure_ascii=False))
            return 0
        if action == "recover":
            print(json.dumps(recover_project(home, transport, project_id=args.project_id), ensure_ascii=False))
            return 0
        if action == "init":
            hook_spec = compute_approved_hook_spec(Path(args.path), args.approved_hook) if args.approved_hook else None
            register = register_project
            extra = {}
            if getattr(args, "drive_folder_id", None):
                from traodoi_sync_hub_v2 import register_external_project

                register = register_external_project
                extra["external_store"] = {"backend": "rclone_gdrive", "folder_id": args.drive_folder_id}
            res = register(
                home,
                transport,
                project_id=args.project_id,
                local_path=args.path,
                name=args.name,
                kind=args.kind,
                default_branch=args.branch,
                approved_origin=args.approved_origin or "",
                approved_hook=hook_spec,
                protected_production=args.protected_production,
                **extra,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        if action == "toggle":
            res = toggle_project_sync(home, transport, project_id=args.project_id, enabled=(args.state == "on"))
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        if action == "send":
            untracked = list(args.include_untracked) if args.include_untracked is not None else ([] if args.no_untracked else None)
            tids = list(args.threads) if args.threads is not None else None
            res = handoff_send(
                home,
                transport,
                project_id=args.project_id,
                summary=args.summary or "",
                selected_untracked=untracked,
                selected_thread_ids=tids,
                allow_binary=getattr(args, "allow_binary", False),
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        if action == "receive":
            res = handoff_receive(
                home,
                transport,
                project_id=args.project_id,
                target_dir=args.target_dir,
                workspace_root=args.workspace_root,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        if action == "history":
            res = load_synced_history(home, args.project_id)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        raise SyncError("unknown_action", f"Lệnh sync không hợp lệ: {action}")
    except SyncError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "error": exc.message, "details": exc.details}, ensure_ascii=False), file=sys.stderr)
        return 1
