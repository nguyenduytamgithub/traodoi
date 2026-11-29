#!/usr/bin/env python3
"""TraoDoi Sync Hub controller (VPS, stdlib-only, no daemon, no sudo).

Invoked over SSH forced-command:
  command="/usr/bin/python3 /home/<user>/traodoi-hub/traodoi_hub_ctl.py --machine <machine_id>",
  no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty

Protocol: reads one UTF-8 JSON request from stdin, writes one UTF-8 JSON response
to stdout. Binary payloads (git bundles, threads, attachments, doc files) travel
in base64 chunks via stage_write / download_chunk so Windows OpenSSH and macOS
SSH behave identically without rsync.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:  # Windows local test fallback only; Linux VPS & macOS use fcntl.
    fcntl = None
    import msvcrt

DEFAULT_HUB_ROOT = Path.home() / "traodoi-hub"
DEFAULT_MAX_HUB_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MiB
DEFAULT_MIN_FREE_BYTES = 5 * 1024 * 1024 * 1024  # 5 GiB
STAGING_TTL_SECONDS = 24 * 3600
MAX_RETAINED_CHECKPOINTS = 3  # published + 2 previous

HUB_RELEASE = "r4.4"
HUB_PROTOCOL_VERSION = 2
HUB_SUPPORTED_PROTOCOLS = (1, 2)
STORAGE_MODE_LEGACY = "hub_legacy"
STORAGE_MODE_EXTERNAL = "external_blob"
VALID_STORAGE_MODES = (STORAGE_MODE_LEGACY, STORAGE_MODE_EXTERNAL)
VALID_EXTERNAL_BACKENDS = ("rclone_gdrive",)
VALID_VERIFY_KINDS = ("sha256", "md5_only")
MAX_RECENT_RECEIPTS = 20

_MACHINE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_THREAD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MD5_RE = re.compile(r"^[0-9a-f]{32}$")
_SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
_STAGING_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_NONCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,127}$")
_DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
_FORBIDDEN_SECRET_KEY_RE = re.compile(
    r"(?i)(token|secret|password|passwd|credential|private_key|cookie|auth_header|authorization)"
)


class HubError(RuntimeError):
    def __init__(self, code: str, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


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


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
        if value < 0:
            raise ValueError
        return value
    except ValueError as exc:
        raise HubError("invalid_config", f"Biến cấu hình {name} không hợp lệ.") from exc


def _limits() -> tuple[int, int, int]:
    return (
        _env_int("TRAODOI_HUB_MAX_BYTES", DEFAULT_MAX_HUB_BYTES),
        _env_int("TRAODOI_HUB_MAX_FILE_BYTES", DEFAULT_MAX_FILE_BYTES),
        _env_int("TRAODOI_HUB_MIN_FREE_BYTES", DEFAULT_MIN_FREE_BYTES),
    )


def _validate_machine_id(value: str) -> str:
    if not isinstance(value, str) or not _MACHINE_RE.fullmatch(value):
        raise HubError("invalid_machine_id", f"machine_id không hợp lệ: {value!r}")
    return value


def _validate_project_id(value: str) -> str:
    if not isinstance(value, str) or not _PROJECT_RE.fullmatch(value):
        raise HubError("invalid_project_id", f"project_id không hợp lệ: {value!r}")
    return value


def _validate_thread_id(value: str) -> str:
    if not isinstance(value, str) or not _THREAD_RE.fullmatch(value):
        raise HubError("invalid_thread_id", f"thread_id không hợp lệ: {value!r}")
    return value


def _validate_sha256(value: str, label: str = "sha256") -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise HubError("invalid_sha256", f"{label} không hợp lệ: {value!r}")
    return value


def _validate_sha1(value: str, label: str = "commit_sha") -> str:
    if not isinstance(value, str) or not _SHA1_RE.fullmatch(value):
        raise HubError("invalid_git_sha", f"{label} không hợp lệ: {value!r}")
    return value


def _validate_staging_id(value: str) -> str:
    if not isinstance(value, str) or not _STAGING_RE.fullmatch(value):
        raise HubError("invalid_staging_id", f"staging_id không hợp lệ: {value!r}")
    return value


def _validate_branch(value: str) -> str:
    if (
        not isinstance(value, str)
        or not _BRANCH_RE.fullmatch(value)
        or ".." in value
        or value.endswith("/")
        or value.endswith(".lock")
        or "//" in value
    ):
        raise HubError("invalid_branch", f"Tên nhánh không hợp lệ: {value!r}")
    return value


def _validate_relpath(value: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value or value.startswith("/"):
        raise HubError("invalid_path", f"Đường dẫn tương đối không hợp lệ: {value!r}")
    if "\x00" in value:
        raise HubError("invalid_path", "Đường dẫn chứa byte NUL.")
    posix = PurePosixPath(value)
    if posix.is_absolute() or not posix.parts:
        raise HubError("invalid_path", f"Đường dẫn không hợp lệ: {value!r}")
    for part in posix.parts:
        if part in ("", ".", "..", ".git") or len(part) > 128:
            raise HubError("invalid_path", f"Thành phần đường dẫn bị chặn: {part!r}")
    normalized = posix.as_posix()
    if normalized != value:
        raise HubError("invalid_path", f"Đường dẫn chưa chuẩn hóa: {value!r}")
    return normalized


def _validate_md5(value: str, label: str = "md5") -> str:
    if not isinstance(value, str) or not _MD5_RE.fullmatch(value):
        raise HubError("invalid_md5", f"{label} không hợp lệ: {value!r}")
    return value


def _validate_nonce(value: str, label: str = "nonce") -> str:
    if not isinstance(value, str) or not _NONCE_RE.fullmatch(value):
        raise HubError("invalid_nonce", f"{label} không hợp lệ: {value!r}")
    return value


def _validate_drive_id(value: str, label: str = "drive_file_id") -> str:
    if not isinstance(value, str) or not _DRIVE_ID_RE.fullmatch(value):
        raise HubError("invalid_drive_id", f"{label} không hợp lệ: {value!r}")
    return value


def _reject_secret_keys(obj: object, *, label: str = "payload", depth: int = 0) -> None:
    if depth > 8:
        raise HubError("invalid_payload", f"{label} lồng nhau quá sâu.")
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise HubError("invalid_payload", f"Khóa không hợp lệ trong {label}.")
            if _FORBIDDEN_SECRET_KEY_RE.search(k):
                raise HubError("secret_key_forbidden", f"Không cho phép lưu khóa bí mật ({k!r}) vào Hub ({label}).")
            _reject_secret_keys(v, label=f"{label}.{k}", depth=depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _reject_secret_keys(item, label=label, depth=depth + 1)


def _validate_protocol_version(value: object) -> int:
    if value is None:
        return 1
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise HubError("invalid_protocol_version", f"protocol_version không hợp lệ: {value!r}")
    if value not in HUB_SUPPORTED_PROTOCOLS:
        raise HubError(
            "unsupported_protocol_version",
            f"Hub chỉ hỗ trợ giao thức {HUB_SUPPORTED_PROTOCOLS}, nhận {value}.",
            details={"supported_protocols": list(HUB_SUPPORTED_PROTOCOLS), "client_protocol_version": value},
        )
    return value


def _state_storage_mode(state: dict) -> str:
    mode = state.get("storage_mode")
    if isinstance(mode, str) and mode in VALID_STORAGE_MODES:
        return mode
    return STORAGE_MODE_LEGACY


def _state_min_protocol(state: dict) -> int:
    raw = state.get("min_protocol_version")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
        return raw
    return 2 if _state_storage_mode(state) == STORAGE_MODE_EXTERNAL else 1


def _require_project_protocol(state: dict, req: dict, *, op_name: str) -> int:
    """Fail closed with protocol_upgrade_required before any state mutation or payload transfer."""
    client_proto = _validate_protocol_version(req.get("protocol_version"))
    min_proto = _state_min_protocol(state)
    if client_proto < min_proto:
        raise HubError(
            "protocol_upgrade_required",
            f"Dự án {state.get('project_id')} dùng kho ngoài Hub (yêu cầu giao thức v{min_proto}); "
            f"client v{client_proto} phải nâng cấp trước khi thực hiện {op_name}.",
            details={
                "project_id": state.get("project_id"),
                "op": op_name,
                "storage_mode": _state_storage_mode(state),
                "required_protocol_version": min_proto,
                "client_protocol_version": client_proto,
            },
        )
    return client_proto


def _validate_external_store(raw: object, project_id: str) -> dict:
    if not isinstance(raw, dict):
        raise HubError("invalid_external_store", "external_store phải là JSON object.")
    _reject_secret_keys(raw, label="external_store")
    backend = str(raw.get("backend") or "").strip()
    if backend not in VALID_EXTERNAL_BACKENDS:
        raise HubError("invalid_external_store", f"backend kho ngoài không hỗ trợ: {backend!r}")
    folder_id = _validate_drive_id(str(raw.get("folder_id") or "").strip(), "folder_id")
    object_prefix = _validate_relpath(str(raw.get("object_prefix") or f"{project_id}/objects").strip())
    manifest_prefix = _validate_relpath(str(raw.get("manifest_prefix") or f"{project_id}/manifests").strip())
    return {
        "backend": backend,
        "folder_id": folder_id,
        "object_prefix": object_prefix,
        "manifest_prefix": manifest_prefix,
    }


def _validate_external_locator(raw: object, *, label: str = "manifest_locator") -> dict:
    if not isinstance(raw, dict):
        raise HubError("invalid_locator", f"{label} phải là JSON object.")
    _reject_secret_keys(raw, label=label)
    sha256 = _validate_sha256(str(raw.get("sha256", "")), f"{label}.sha256")
    raw_md5 = raw.get("md5")
    md5 = _validate_md5(str(raw_md5), f"{label}.md5") if raw_md5 not in (None, "") else ""
    size = raw.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise HubError("invalid_locator", f"{label}.size không hợp lệ.")
    drive_file_id = _validate_drive_id(str(raw.get("drive_file_id", "")), f"{label}.drive_file_id")
    remote_path = _validate_relpath(str(raw.get("remote_path", "")))
    verify_kind = str(raw.get("verify_kind") or "").strip()
    if verify_kind not in VALID_VERIFY_KINDS:
        raise HubError(
            "unverified_locator",
            f"{label}.verify_kind phải là một trong {VALID_VERIFY_KINDS}, nhận {verify_kind!r}.",
        )
    if verify_kind == "md5_only" and not md5:
        raise HubError("unverified_locator", f"{label} khai verify_kind=md5_only nhưng thiếu md5.")
    out = {
        "sha256": sha256,
        "md5": md5,
        "size": size,
        "drive_file_id": drive_file_id,
        "remote_path": remote_path,
        "verify_kind": verify_kind,
    }
    if raw.get("bundle_ref") is not None:
        bref = str(raw["bundle_ref"])
        if not bref.startswith("refs/heads/") or ".." in bref or "\x00" in bref:
            raise HubError("invalid_branch", f"{label}.bundle_ref không hợp lệ: {bref!r}")
        out["bundle_ref"] = bref
    return out


def _find_receipt(state: dict, *, op: str | None, nonce: str) -> dict | None:
    receipts = state.get("recent_receipts")
    if not isinstance(receipts, list):
        return None
    for rec in reversed(receipts):
        if not isinstance(rec, dict):
            continue
        if rec.get("nonce") != nonce:
            continue
        if op is not None and rec.get("op") != op:
            continue
        return rec
    return None


def _record_receipt(state: dict, receipt: dict) -> None:
    receipts = [r for r in state.get("recent_receipts", []) if isinstance(r, dict)]
    receipts.append(receipt)
    state["recent_receipts"] = receipts[-MAX_RECENT_RECEIPTS:]


def _ensure_no_symlink_escape(root: Path, target: Path) -> Path:
    root_resolved = root.resolve()
    # Check every existing prefix component for symlinks.
    current = root_resolved
    try:
        rel_parts = target.relative_to(root).parts
    except ValueError as exc:
        raise HubError("path_traversal", f"Đường dẫn thoát khỏi thư mục gốc: {target}") from exc
    for part in rel_parts:
        if part in ("", ".", ".."):
            raise HubError("path_traversal", f"Đường dẫn chứa thành phần cấm: {part!r}")
        current = current / part
        if current.is_symlink():
            raise HubError("symlink_forbidden", f"Không cho phép symlink trong Hub: {current}")
    resolved = target.resolve(strict=False)
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise HubError("path_traversal", f"Đường dẫn thoát khỏi Hub: {target}") from exc
    return target


def _safe_child(root: Path, *parts: str) -> Path:
    target = root
    for part in parts:
        if not isinstance(part, str) or not part or part in (".", "..") or "/" in part or "\\" in part:
            raise HubError("path_traversal", f"Tên mục không an toàn: {part!r}")
        target = target / part
    return _ensure_no_symlink_escape(root, target)


def _safe_rel_target(root: Path, relpath: str) -> Path:
    clean = _validate_relpath(relpath)
    target = root.joinpath(*PurePosixPath(clean).parts)
    return _ensure_no_symlink_escape(root, target)


@contextmanager
def _exclusive_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if lock_path.is_symlink():
        raise HubError("symlink_forbidden", f"Lock file là symlink: {lock_path}")
    fh = lock_path.open("a+b")
    try:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        else:
            deadline = time.monotonic() + 30.0
            while True:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)
        yield
    finally:
        try:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            else:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            fh.close()


def _project_dir(hub_root: Path, project_id: str) -> Path:
    pid = _validate_project_id(project_id)
    return _safe_child(hub_root, "projects", pid)


def _project_lock_path(hub_root: Path, project_id: str) -> Path:
    return _safe_child(_project_dir(hub_root, project_id), "lock")


def _quota_lock_path(hub_root: Path) -> Path:
    return _safe_child(hub_root, ".quota.lock")


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise HubError("symlink_forbidden", f"Đích ghi là symlink: {path}")
    payload = (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise HubError("not_found", f"Không tìm thấy tệp trạng thái: {path.name}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise HubError("corrupt_state", f"Tệp JSON hỏng: {path.name}") from exc
    if not isinstance(data, dict):
        raise HubError("corrupt_state", f"Tệp JSON không phải object: {path.name}")
    return data


def _hub_used_bytes(hub_root: Path) -> int:
    total = 0
    if not hub_root.exists():
        return 0
    for root, dirs, files in os.walk(hub_root, followlinks=False):
        root_p = Path(root)
        # Never follow symlinks when calculating size.
        dirs[:] = [d for d in dirs if not (root_p / d).is_symlink()]
        for fn in files:
            if fn in ("lock", ".quota.lock", ".quota_reservations.json"):
                continue
            fp = root_p / fn
            if fp.is_symlink():
                continue
            try:
                total += fp.stat().st_size
            except OSError:
                continue
    return total


def _free_disk_bytes(hub_root: Path) -> int:
    fake = os.environ.get("TRAODOI_HUB_FAKE_FREE_BYTES")
    if fake is not None and fake != "":
        return _env_int("TRAODOI_HUB_FAKE_FREE_BYTES", DEFAULT_MIN_FREE_BYTES)
    hub_root.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(hub_root).free


def _reservations_path(hub_root: Path) -> Path:
    return _safe_child(hub_root, ".quota_reservations.json")


def _load_reservations(hub_root: Path) -> dict:
    p = _reservations_path(hub_root)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    now = time.time()
    cleaned = {}
    changed = False
    for key, rec in data.items():
        if not isinstance(rec, dict):
            changed = True
            continue
        created = float(rec.get("created_at_epoch", 0))
        if now - created > STAGING_TTL_SECONDS:
            # Also remove expired staging dir if present.
            pid = rec.get("project_id")
            sid = rec.get("staging_id")
            if isinstance(pid, str) and isinstance(sid, str):
                try:
                    sdir = _safe_child(_project_dir(hub_root, pid), "staging", _validate_staging_id(sid))
                    if sdir.exists():
                        shutil.rmtree(sdir, ignore_errors=True)
                except HubError:
                    pass
            changed = True
            continue
        cleaned[key] = rec
    if changed:
        _atomic_write_json(p, cleaned)
    return cleaned


def _save_reservations(hub_root: Path, reservations: dict) -> None:
    _atomic_write_json(_reservations_path(hub_root), reservations)


def _reservation_key(project_id: str, staging_id: str) -> str:
    return f"{project_id}:{staging_id}"


def _remaining_reserved_bytes(reservations: dict, *, exclude_key: str | None = None) -> int:
    total = 0
    for key, rec in reservations.items():
        if key == exclude_key:
            continue
        reserved = max(0, int(rec.get("reserved_bytes", 0)))
        written = max(0, int(rec.get("written_bytes", 0)))
        total += max(0, reserved - written)
    return total


def _check_budget(hub_root: Path, reservations: dict, additional_bytes: int, *, exclude_key: str | None = None) -> tuple[int, int]:
    max_hub, _, min_free = _limits()
    used = _hub_used_bytes(hub_root)
    pending = _remaining_reserved_bytes(reservations, exclude_key=exclude_key)
    free = _free_disk_bytes(hub_root)
    if used + pending + additional_bytes > max_hub:
        raise HubError(
            "hub_quota_exceeded",
            f"Vượt trần dung lượng Hub ({used + pending + additional_bytes} > {max_hub} byte).",
            details={"used": used, "pending": pending, "additional": additional_bytes, "max_hub": max_hub},
        )
    if free - pending - additional_bytes < min_free:
        raise HubError(
            "vps_low_disk",
            f"Dung lượng trống VPS dưới ngưỡng an toàn ({free - pending - additional_bytes} < {min_free} byte).",
            details={"free": free, "pending": pending, "additional": additional_bytes, "min_free": min_free},
        )
    return used, free


def _run_git(args: list[str], *, cwd: Path | None = None) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd is not None else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise HubError("git_failed", f"Lệnh git thất bại ({' '.join(args[:3])}): {(proc.stderr or proc.stdout).strip()}")
    return proc.stdout.strip()


def _canonical_checkpoint_hash(*, commit_sha: str, tree_sha: str, branch: str, manifest_sha256: str) -> str:
    payload = json.dumps(
        {
            "branch": branch,
            "commit_sha": commit_sha,
            "manifest_sha256": manifest_sha256,
            "tree_sha": tree_sha,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return _sha256_bytes(payload)


def _handle_remove_readonly(func, path, _exc_info) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        pass


def _rmtree_force(path: Path) -> None:
    if not path.exists():
        return
    try:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_handle_remove_readonly)
        else:
            shutil.rmtree(path, onerror=_handle_remove_readonly)
    except OSError:
        pass


def _prune_old_staging(hub_root: Path, project_id: str, reservations: dict, *, remove_staging_id: str | None = None) -> None:
    pdir = _project_dir(hub_root, project_id)
    sroot = pdir / "staging"
    now = time.time()
    changed = False
    if remove_staging_id is not None:
        rkey = _reservation_key(project_id, remove_staging_id)
        if rkey in reservations:
            reservations.pop(rkey, None)
            changed = True
        target = _safe_child(pdir, "staging", _validate_staging_id(remove_staging_id))
        if target.exists():
            _rmtree_force(target)
    if sroot.is_dir():
        for child in list(sroot.iterdir()):
            if child.is_symlink():
                child.unlink(missing_ok=True)
                continue
            try:
                age = now - child.stat().st_mtime
            except OSError:
                continue
            if age > STAGING_TTL_SECONDS:
                _rmtree_force(child)
                rkey = _reservation_key(project_id, child.name)
                if rkey in reservations:
                    reservations.pop(rkey, None)
                    changed = True
    if changed:
        _save_reservations(hub_root, reservations)


def _prune_project_retention(hub_root: Path, project_id: str, state: dict) -> list[int]:
    """Keep published checkpoint + up to 2 previous checkpoints; prune dirs, internal refs, orphan attachments."""
    pdir = _project_dir(hub_root, project_id)
    published = state.get("published_checkpoint")
    if not isinstance(published, dict):
        return []
    pub_rev = int(published["rev"])
    raw_retained = [int(r) for r in state.get("retained_checkpoints", []) if isinstance(r, int)]
    if pub_rev not in raw_retained:
        raw_retained.append(pub_rev)
    # Deduplicate while preserving chronological order; always include published rev.
    ordered = sorted(set(raw_retained))
    keep = ordered[-MAX_RETAINED_CHECKPOINTS:]
    if pub_rev not in keep:
        keep = sorted(set(keep[-(MAX_RETAINED_CHECKPOINTS - 1):] + [pub_rev]))
    keep_names = {f"rev-{r}" for r in keep}

    # 1. Remove checkpoint directories outside keep set (including any abandoned unpublished dirs).
    croot = pdir / "checkpoints"
    if croot.is_dir():
        for child in list(croot.iterdir()):
            if child.name in keep_names:
                continue
            if child.is_symlink():
                child.unlink(missing_ok=True)
            elif child.is_dir():
                _rmtree_force(child)
            else:
                child.unlink(missing_ok=True)

    # 2. Remove internal Git refs outside keep set while preserving closure of retained commits.
    if state.get("kind") == "git" and _state_storage_mode(state) == STORAGE_MODE_LEGACY:
        bare = _safe_child(pdir, "repo.git")
        if bare.is_dir():
            refs_out = _run_git(
                ["for-each-ref", "--format=%(refname)", "refs/traodoi/checkpoints/"],
                cwd=bare,
            )
            keep_refs = {f"refs/traodoi/checkpoints/rev-{r}" for r in keep}
            for ref in refs_out.splitlines():
                ref = ref.strip()
                if ref and ref not in keep_refs:
                    _run_git(["update-ref", "-d", ref], cwd=bare)

    # 3. Collect all attachment SHA256 referenced by retained checkpoints; delete orphan attachments.
    referenced_attachments: set[str] = set()
    for r in keep:
        for meta_name in ("manifest.json", "checkpoint_meta.json"):
            mpath = croot / f"rev-{r}" / meta_name
            if mpath.is_file():
                try:
                    manifest = _read_json(mpath)
                    for att in manifest.get("attachments", []):
                        sha = att.get("sha256")
                        if isinstance(sha, str) and _SHA256_RE.fullmatch(sha):
                            referenced_attachments.add(sha)
                except HubError:
                    pass
    aroot = pdir / "attachments"
    if aroot.is_dir():
        for child in list(aroot.iterdir()):
            if child.name not in referenced_attachments:
                if child.is_dir() and not child.is_symlink():
                    _rmtree_force(child)
                else:
                    child.unlink(missing_ok=True)

    return keep


def _op_ping(hub_root: Path, machine: str, _req: dict) -> dict:
    max_hub, max_file, min_free = _limits()
    hub_root.mkdir(parents=True, exist_ok=True)
    return {
        "ok": True,
        "machine": machine,
        "hub_release": HUB_RELEASE,
        "protocol_versions": list(HUB_SUPPORTED_PROTOCOLS),
        "hub_root": str(hub_root),
        "hub_bytes": _hub_used_bytes(hub_root),
        "free_bytes": _free_disk_bytes(hub_root),
        "max_hub_bytes": max_hub,
        "max_file_bytes": max_file,
        "min_free_bytes": min_free,
    }


def _op_list_projects(hub_root: Path, machine: str, _req: dict) -> dict:
    proot = hub_root / "projects"
    projects = []
    if proot.is_dir():
        for child in sorted(proot.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.is_symlink():
                continue
            if not _PROJECT_RE.fullmatch(child.name):
                continue
            sp = child / "state.json"
            if sp.is_file() and not sp.is_symlink():
                try:
                    projects.append(_read_json(sp))
                except HubError:
                    continue
    return {"ok": True, "machine": machine, "projects": projects}


def _op_get_project(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    sp = _safe_child(_project_dir(hub_root, pid), "state.json")
    return {"ok": True, "machine": machine, "project": _read_json(sp)}


def _op_init_project(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    name = str(req.get("name") or pid).strip()
    if not name or len(name) > 120:
        raise HubError("invalid_name", "Tên dự án không hợp lệ.")
    kind = req.get("kind", "git")
    if kind not in ("git", "docs"):
        raise HubError("invalid_kind", f"Loại dự án không hỗ trợ: {kind!r}")
    storage_mode = str(req.get("storage_mode") or STORAGE_MODE_LEGACY).strip()
    if storage_mode not in VALID_STORAGE_MODES:
        raise HubError("invalid_storage_mode", f"storage_mode không hỗ trợ: {storage_mode!r}")
    client_proto = _validate_protocol_version(req.get("protocol_version"))
    min_proto = 2 if storage_mode == STORAGE_MODE_EXTERNAL else 1
    if client_proto < min_proto:
        raise HubError(
            "protocol_upgrade_required",
            f"Khởi tạo dự án kho ngoài Hub ({storage_mode}) yêu cầu giao thức v{min_proto}.",
            details={
                "project_id": pid,
                "op": "init_project",
                "storage_mode": storage_mode,
                "required_protocol_version": min_proto,
                "client_protocol_version": client_proto,
            },
        )
    external_store = None
    if storage_mode == STORAGE_MODE_EXTERNAL:
        external_store = _validate_external_store(req.get("external_store"), pid)
    default_branch = _validate_branch(req.get("default_branch", "main")) if kind == "git" else "docs"
    approved_origin = str(req.get("approved_origin") or "").strip()
    if "\n" in approved_origin or "\r" in approved_origin:
        raise HubError("invalid_origin", "approved_origin không hợp lệ.")
    approved_hook = req.get("approved_hook")
    if approved_hook is not None:
        if not isinstance(approved_hook, dict):
            raise HubError("invalid_hook", "approved_hook phải là dict.")
        hp = _validate_relpath(str(approved_hook.get("hooks_path", "")))
        files_map = approved_hook.get("hook_files_sha256", {})
        if not isinstance(files_map, dict) or not files_map:
            raise HubError("invalid_hook", "approved_hook phải khai báo hook_files_sha256.")
        clean_map = {}
        for fk, fv in files_map.items():
            clean_map[_validate_relpath(str(fk))] = _validate_sha256(str(fv), "hook_sha256")
        approved_hook = {
            "hooks_path": hp,
            "hook_files_sha256": clean_map,
            "approved_commit": _validate_sha1(str(approved_hook["approved_commit"]))
            if approved_hook.get("approved_commit")
            else None,
        }
    protected_production = bool(req.get("protected_production", False))
    sync_enabled = False if protected_production else bool(req.get("sync_enabled", True))

    pdir = _project_dir(hub_root, pid)
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        with _exclusive_lock(_quota_lock_path(hub_root)):
            reservations = _load_reservations(hub_root)
            _check_budget(hub_root, reservations, 0)
            sp = _safe_child(pdir, "state.json")
            if sp.exists():
                raise HubError("already_exists", f"Dự án {pid} đã tồn tại trên Hub.")
            pdir.mkdir(parents=True, exist_ok=True)
            (pdir / "staging").mkdir(exist_ok=True)
            (pdir / "checkpoints").mkdir(exist_ok=True)
            (pdir / "attachments").mkdir(exist_ok=True)
            if kind == "git" and storage_mode == STORAGE_MODE_LEGACY:
                bare = _safe_child(pdir, "repo.git")
                _run_git(["init", "--bare", str(bare)])
            now = _now_iso()
            state = {
                "schema": 1,
                "project_id": pid,
                "name": name,
                "kind": kind,
                "storage_mode": storage_mode,
                "min_protocol_version": min_proto,
                "external_store": external_store,
                "default_branch": default_branch,
                "approved_origin": approved_origin,
                "approved_hook": approved_hook,
                "protected_production": protected_production,
                "sync_enabled": sync_enabled,
                "revision": 0,
                "active_host": machine,
                "published_checkpoint": None,
                "retained_checkpoints": [],
                "recent_receipts": [],
                "created_at": now,
                "updated_at": now,
            }
            _atomic_write_json(sp, state)
            return {"ok": True, "machine": machine, "project": state}


def _op_toggle_sync(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    enabled = bool(req.get("enabled"))
    expected_rev = req.get("expected_revision")
    if not isinstance(expected_rev, int) or isinstance(expected_rev, bool):
        raise HubError("invalid_revision", "expected_revision phải là số nguyên.")
    pdir = _project_dir(hub_root, pid)
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        sp = _safe_child(pdir, "state.json")
        state = _read_json(sp)
        _require_project_protocol(state, req, op_name="toggle_sync")
        if state["revision"] != expected_rev:
            raise HubError(
                "revision_mismatch",
                f"Revision lệch: kỳ vọng {expected_rev}, hiện hành {state['revision']}.",
                details={"current_revision": state["revision"]},
            )
        if enabled and state.get("protected_production"):
            raise HubError("protected_production", "Không được bật đồng bộ tự động cho dự án production.")
        state["sync_enabled"] = enabled
        state["revision"] = state["revision"] + 1
        state["updated_at"] = _now_iso()
        state["last_toggle_by"] = machine
        _atomic_write_json(sp, state)
        return {"ok": True, "machine": machine, "project": state}


def _op_stage_begin(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    sid = _validate_staging_id(req.get("staging_id", ""))
    expected_rev = req.get("expected_revision")
    expected_bytes = req.get("expected_bytes")
    if not isinstance(expected_rev, int) or isinstance(expected_rev, bool):
        raise HubError("invalid_revision", "expected_revision phải là số nguyên.")
    if not isinstance(expected_bytes, int) or isinstance(expected_bytes, bool) or expected_bytes < 0:
        raise HubError("invalid_size", "expected_bytes không hợp lệ.")
    pdir = _project_dir(hub_root, pid)
    # Strict fixed lock order: project.lock -> .quota.lock.
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        sp = _safe_child(pdir, "state.json")
        state = _read_json(sp)
        _require_project_protocol(state, req, op_name="stage_begin")
        if state.get("protected_production"):
            raise HubError("protected_production", "Dự án production bị chặn đồng bộ.")
        if not state.get("sync_enabled"):
            raise HubError("sync_disabled", "Dự án đang tắt đồng bộ.")
        if state.get("active_host") != machine:
            raise HubError(
                "not_active_host",
                f"Máy {machine} không giữ quyền ghi (hiện tại: {state.get('active_host')}).",
            )
        if state.get("revision") != expected_rev:
            raise HubError(
                "revision_mismatch",
                f"Revision lệch khi mở staging: kỳ vọng {expected_rev}, hiện tại {state.get('revision')}.",
                details={"current_revision": state.get("revision")},
            )
        with _exclusive_lock(_quota_lock_path(hub_root)):
            reservations = _load_reservations(hub_root)
            rkey = _reservation_key(pid, sid)
            if rkey in reservations:
                raise HubError("staging_exists", f"staging_id đã tồn tại: {sid}")
            _check_budget(hub_root, reservations, expected_bytes)
            sdir = _safe_child(pdir, "staging", sid)
            if sdir.exists():
                raise HubError("staging_exists", f"Thư mục staging đã tồn tại: {sid}")
            sdir.mkdir(parents=True, exist_ok=False)
            (sdir / "threads").mkdir()
            (sdir / "attachments").mkdir()
            (sdir / "docs").mkdir()
            reservations[rkey] = {
                "project_id": pid,
                "staging_id": sid,
                "machine": machine,
                "expected_revision": expected_rev,
                "reserved_bytes": expected_bytes,
                "written_bytes": 0,
                "created_at_epoch": time.time(),
            }
            _save_reservations(hub_root, reservations)
            return {"ok": True, "machine": machine, "staging_id": sid, "reserved_bytes": expected_bytes}


def _resolve_stage_target(sdir: Path, role: str, item_id: str) -> Path:
    if role == "bundle":
        return _safe_child(sdir, "repo.bundle")
    if role == "manifest":
        return _safe_child(sdir, "manifest.json")
    if role == "thread":
        tid = _validate_thread_id(item_id)
        return _safe_child(sdir, "threads", f"{tid}.jsonl")
    if role == "attachment":
        sha = _validate_sha256(item_id, "attachment_sha256")
        return _safe_child(sdir, "attachments", sha)
    if role == "doc_file":
        return _safe_rel_target(sdir / "docs", item_id)
    raise HubError("invalid_role", f"Loại tệp staging không hợp lệ: {role!r}")


def _op_stage_write(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    sid = _validate_staging_id(req.get("staging_id", ""))
    role = str(req.get("role", ""))
    item_id = str(req.get("item_id", ""))
    offset = req.get("offset", 0)
    data_b64 = req.get("data_b64", "")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise HubError("invalid_offset", "offset phải là số nguyên không âm.")
    if not isinstance(data_b64, str):
        raise HubError("invalid_payload", "data_b64 không hợp lệ.")
    try:
        chunk = base64.b64decode(data_b64.encode("ascii"), validate=True)
    except Exception as exc:
        raise HubError("invalid_payload", "Giải mã base64 thất bại.") from exc

    _, max_file, _ = _limits()
    pdir = _project_dir(hub_root, pid)
    rkey = _reservation_key(pid, sid)

    # Strict fixed lock order: project.lock -> .quota.lock.
    # Re-verify current project state (protocol, sync_enabled, active_host, revision) on EVERY chunk write!
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        sp = _safe_child(pdir, "state.json")
        state = _read_json(sp)
        _require_project_protocol(state, req, op_name="stage_write")
        if _state_storage_mode(state) == STORAGE_MODE_EXTERNAL and role not in ("thread", "attachment"):
            raise HubError(
                "external_blob_disallows_hub_payload",
                f"Dự án kho ngoài Hub không cho ghi tệp loại {role!r} qua VPS Hub; chỉ cho phép thread/attachment.",
                details={"project_id": pid, "role": role, "storage_mode": STORAGE_MODE_EXTERNAL},
            )
        if state.get("protected_production"):
            raise HubError("protected_production", "Dự án production bị chặn đồng bộ.")
        if not state.get("sync_enabled"):
            raise HubError("sync_disabled", "Dự án đang tắt đồng bộ; chặn ghi chunk vào staging.")
        if state.get("active_host") != machine:
            raise HubError(
                "not_active_host",
                f"Máy {machine} không còn giữ quyền ghi (hiện tại: {state.get('active_host')}).",
            )
        with _exclusive_lock(_quota_lock_path(hub_root)):
            reservations = _load_reservations(hub_root)
            rec = reservations.get(rkey)
            if not isinstance(rec, dict) or rec.get("machine") != machine:
                raise HubError("staging_missing", f"Không tìm thấy phiên staging hợp lệ: {sid}")
            rec_rev = rec.get("expected_revision")
            if not isinstance(rec_rev, int) or state.get("revision") != rec_rev:
                raise HubError(
                    "revision_mismatch",
                    f"Revision dự án đã đổi sau khi mở staging ({rec_rev} != {state.get('revision')}); chặn ghi chunk.",
                    details={"expected_revision": rec_rev, "current_revision": state.get("revision")},
                )
            sdir = _safe_child(pdir, "staging", sid)
            if not sdir.is_dir():
                raise HubError("staging_missing", f"Thư mục staging không tồn tại: {sid}")
            target = _resolve_stage_target(sdir, role, item_id)
            current_file_size = target.stat().st_size if target.is_file() else 0
            if offset != current_file_size:
                raise HubError(
                    "invalid_offset",
                    f"Offset không khớp kích thước hiện tại ({offset} != {current_file_size}).",
                )
            new_file_size = current_file_size + len(chunk)
            if new_file_size > max_file:
                raise HubError(
                    "file_too_large",
                    f"Tệp vượt trần {max_file} byte ({new_file_size} byte).",
                    details={"size": new_file_size, "max_file": max_file},
                )
            new_written = int(rec.get("written_bytes", 0)) + len(chunk)
            if new_written > int(rec.get("reserved_bytes", 0)):
                raise HubError(
                    "reservation_exceeded",
                    f"Dữ liệu ghi vượt ngân sách đã cấp ({new_written} > {rec.get('reserved_bytes')} byte).",
                )
            _check_budget(hub_root, reservations, len(chunk), exclude_key=rkey)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("ab") as fh:
                fh.write(chunk)
                fh.flush()
            rec["written_bytes"] = new_written
            _save_reservations(hub_root, reservations)
            return {"ok": True, "machine": machine, "size": new_file_size, "written_bytes": new_written}


def _op_stage_abort(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    sid = _validate_staging_id(req.get("staging_id", ""))
    pdir = _project_dir(hub_root, pid)
    # Strict fixed lock order: project.lock -> .quota.lock.
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        sp = _safe_child(pdir, "state.json")
        if sp.is_file():
            state = _read_json(sp)
            _require_project_protocol(state, req, op_name="stage_abort")
        with _exclusive_lock(_quota_lock_path(hub_root)):
            reservations = _load_reservations(hub_root)
            rkey = _reservation_key(pid, sid)
            rec = reservations.get(rkey)
            if isinstance(rec, dict) and rec.get("machine") not in (None, machine):
                raise HubError("not_staging_owner", f"Máy {machine} không sở hữu phiên staging {sid}.")
            _prune_old_staging(hub_root, pid, reservations, remove_staging_id=sid)
    return {"ok": True, "machine": machine, "aborted": sid}


def _op_publish(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    sid = _validate_staging_id(req.get("staging_id", ""))
    expected_rev = req.get("expected_revision")
    if not isinstance(expected_rev, int) or isinstance(expected_rev, bool):
        raise HubError("invalid_revision", "expected_revision phải là số nguyên.")
    raw_nonce = req.get("publish_nonce")
    publish_nonce = _validate_nonce(str(raw_nonce), "publish_nonce") if raw_nonce not in (None, "") else None
    _, max_file, _ = _limits()
    pdir = _project_dir(hub_root, pid)

    # Strict fixed lock order: project.lock -> .quota.lock.
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        sp = _safe_child(pdir, "state.json")
        state = _read_json(sp)
        _require_project_protocol(state, req, op_name="publish")
        if _state_storage_mode(state) == STORAGE_MODE_EXTERNAL:
            raise HubError(
                "use_ext_publish",
                f"Dự án {pid} dùng kho ngoài Hub; phải công bố bằng lệnh ext_publish.",
                details={"project_id": pid, "storage_mode": STORAGE_MODE_EXTERNAL},
            )
        with _exclusive_lock(_quota_lock_path(hub_root)):
            reservations = _load_reservations(hub_root)
            try:
                if publish_nonce is not None:
                    existing_rec = _find_receipt(state, op="publish", nonce=publish_nonce)
                    if existing_rec is not None:
                        if existing_rec.get("machine") != machine:
                            raise HubError("nonce_conflict", f"publish_nonce đã được máy khác sử dụng: {publish_nonce}")
                        return {
                            "ok": True,
                            "machine": machine,
                            "idempotent_replay": True,
                            "receipt": existing_rec,
                            "project": state,
                        }
                if state.get("protected_production"):
                    raise HubError("protected_production", "Dự án production bị chặn đồng bộ.")
                if not state.get("sync_enabled"):
                    raise HubError("sync_disabled", "Dự án đang tắt đồng bộ.")
                if state.get("active_host") != machine:
                    raise HubError(
                        "not_active_host",
                        f"Máy {machine} không giữ quyền ghi (hiện tại: {state.get('active_host')}).",
                    )
                if state.get("revision") != expected_rev:
                    raise HubError(
                        "revision_mismatch",
                        f"Revision lệch khi công bố: kỳ vọng {expected_rev}, hiện tại {state.get('revision')}.",
                        details={"current_revision": state.get("revision")},
                    )
                sdir = _safe_child(pdir, "staging", sid)
                if not sdir.is_dir():
                    raise HubError("staging_missing", f"Không tìm thấy thư mục staging: {sid}")
                mpath = _safe_child(sdir, "manifest.json")
                manifest = _read_json(mpath)
                if manifest.get("project_id") != pid:
                    raise HubError("manifest_mismatch", "project_id trong manifest không khớp.")
                kind = state["kind"]
                if manifest.get("kind") != kind:
                    raise HubError("manifest_mismatch", "kind trong manifest không khớp.")

                # Verify threads
                verified_threads = []
                for t_item in manifest.get("threads", []):
                    tid = _validate_thread_id(str(t_item.get("thread_id", "")))
                    t_sha = _validate_sha256(str(t_item.get("sha256", "")), "thread_sha256")
                    t_file = _safe_child(sdir, "threads", f"{tid}.jsonl")
                    if not t_file.is_file():
                        raise HubError("missing_staged_file", f"Thiếu thread đã khai báo: {tid}")
                    if t_file.stat().st_size > max_file:
                        raise HubError("file_too_large", f"Thread vượt trần {max_file} byte: {tid}")
                    if _sha256_file(t_file) != t_sha:
                        raise HubError("sha_mismatch", f"SHA thread không khớp: {tid}")
                    verified_threads.append({"thread_id": tid, "sha256": t_sha, "size": t_file.stat().st_size})

                # Verify attachments (either staged now or already present in project attachments/)
                verified_attachments = []
                for a_item in manifest.get("attachments", []):
                    a_sha = _validate_sha256(str(a_item.get("sha256", "")), "attachment_sha256")
                    staged_att = _safe_child(sdir, "attachments", a_sha)
                    existing_att = _safe_child(pdir, "attachments", a_sha)
                    if staged_att.is_file():
                        if staged_att.stat().st_size > max_file:
                            raise HubError("file_too_large", f"Đính kèm vượt trần {max_file} byte: {a_sha}")
                        if _sha256_file(staged_att) != a_sha:
                            raise HubError("sha_mismatch", f"SHA đính kèm không khớp: {a_sha}")
                        att_size = staged_att.stat().st_size
                    elif existing_att.is_file() and _sha256_file(existing_att) == a_sha:
                        att_size = existing_att.stat().st_size
                    else:
                        raise HubError("missing_staged_file", f"Thiếu đính kèm đã khai báo: {a_sha}")
                    verified_attachments.append(
                        {
                            "sha256": a_sha,
                            "size": att_size,
                            "name": str(a_item.get("name", a_sha))[:180],
                        }
                    )

                new_rev = state["revision"] + 1
                branch = _validate_branch(str(manifest.get("branch", state["default_branch"]))) if kind == "git" else "docs"
                commit_sha = ""
                tree_sha = ""
                bundle_sha = ""
                verified_docs = []

                _check_budget(hub_root, reservations, 0, exclude_key=_reservation_key(pid, sid))

                if kind == "git":
                    commit_sha = _validate_sha1(str(manifest.get("commit_sha", "")), "commit_sha")
                    tree_sha = _validate_sha1(str(manifest.get("tree_sha", "")), "tree_sha")
                    bundle_sha = _validate_sha256(str(manifest.get("bundle_sha256", "")), "bundle_sha256")
                    bundle_ref = str(manifest.get("bundle_ref", f"refs/heads/{branch}"))
                    if not bundle_ref.startswith("refs/heads/") or ".." in bundle_ref or "\x00" in bundle_ref:
                        raise HubError("invalid_branch", f"bundle_ref không hợp lệ: {bundle_ref!r}")
                    bfile = _safe_child(sdir, "repo.bundle")
                    if not bfile.is_file():
                        raise HubError("missing_staged_file", "Thiếu repo.bundle trong staging.")
                    if bfile.stat().st_size > max_file:
                        raise HubError("file_too_large", f"repo.bundle vượt trần {max_file} byte.")
                    if _sha256_file(bfile) != bundle_sha:
                        raise HubError("sha_mismatch", "SHA repo.bundle không khớp manifest.")

                    # Import bundle objects into bare repo under immutable internal checkpoint ref.
                    bare = _safe_child(pdir, "repo.git")
                    internal_ref = f"refs/traodoi/checkpoints/rev-{new_rev}"
                    _run_git(["fetch", str(bfile), f"+{bundle_ref}:{internal_ref}"], cwd=bare)
                    got_commit = _run_git(["rev-parse", "--verify", f"{internal_ref}^{{commit}}"], cwd=bare)
                    if got_commit != commit_sha:
                        raise HubError("commit_mismatch", f"Commit trong bundle ({got_commit}) != manifest ({commit_sha}).")
                    got_tree = _run_git(["rev-parse", "--verify", f"{internal_ref}^{{tree}}"], cwd=bare)
                    if got_tree != tree_sha:
                        raise HubError("tree_mismatch", f"Tree SHA trong bundle ({got_tree}) != manifest ({tree_sha}).")
                    # Verify complete Git object closure of commit_sha.
                    _run_git(["rev-list", "--objects", commit_sha], cwd=bare)
                else:
                    for d_item in manifest.get("doc_files", []):
                        rel = _validate_relpath(str(d_item.get("path", "")))
                        d_sha = _validate_sha256(str(d_item.get("sha256", "")), "doc_sha256")
                        d_file = _safe_rel_target(sdir / "docs", rel)
                        if not d_file.is_file():
                            raise HubError("missing_staged_file", f"Thiếu tệp tài liệu: {rel}")
                        if d_file.stat().st_size > max_file:
                            raise HubError("file_too_large", f"Tệp tài liệu vượt trần {max_file} byte: {rel}")
                        if _sha256_file(d_file) != d_sha:
                            raise HubError("sha_mismatch", f"SHA tệp tài liệu không khớp: {rel}")
                        verified_docs.append({"path": rel, "sha256": d_sha, "size": d_file.stat().st_size})
                    tree_digest = _sha256_bytes(
                        json.dumps(sorted(verified_docs, key=lambda x: x["path"]), sort_keys=True).encode("utf-8")
                    )
                    commit_sha = tree_digest[:40]
                    tree_sha = tree_digest[:40]

                # Re-check budget AFTER Git object import before staging immutable checkpoint copy.
                _check_budget(hub_root, reservations, 0, exclude_key=_reservation_key(pid, sid))

                # Persist deduped attachments first (content-addressed, safe before state.json replace).
                for a_item in verified_attachments:
                    a_sha = a_item["sha256"]
                    staged_att = _safe_child(sdir, "attachments", a_sha)
                    dest_att = _safe_child(pdir, "attachments", a_sha)
                    if staged_att.is_file() and not dest_att.exists():
                        shutil.copy2(staged_att, dest_att)

                # Build immutable checkpoint directory in temp sibling, then swap into checkpoints/rev-<new_rev>.
                croot = _safe_child(pdir, "checkpoints")
                croot.mkdir(exist_ok=True)
                final_cp_dir = _safe_child(croot, f"rev-{new_rev}")
                if final_cp_dir.exists():
                    # Safe: state.json does not point to new_rev (possible leftover from prior crash).
                    _rmtree_force(final_cp_dir)
                tmp_cp_dir = Path(tempfile.mkdtemp(prefix=f".tmp-rev-{new_rev}-", dir=str(croot)))
                try:
                    (tmp_cp_dir / "threads").mkdir()
                    for t_item in verified_threads:
                        tid = t_item["thread_id"]
                        shutil.copy2(_safe_child(sdir, "threads", f"{tid}.jsonl"), tmp_cp_dir / "threads" / f"{tid}.jsonl")
                    if kind == "git":
                        shutil.copy2(_safe_child(sdir, "repo.bundle"), tmp_cp_dir / "repo.bundle")
                    else:
                        (tmp_cp_dir / "docs").mkdir()
                        for d_item in verified_docs:
                            src = _safe_rel_target(sdir / "docs", d_item["path"])
                            dst = _safe_rel_target(tmp_cp_dir / "docs", d_item["path"])
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(src, dst)

                    canonical_manifest = {
                        "schema": 1,
                        "project_id": pid,
                        "kind": kind,
                        "rev": new_rev,
                        "machine": machine,
                        "at": _now_iso(),
                        "branch": branch,
                        "commit_sha": commit_sha,
                        "tree_sha": tree_sha,
                        "bundle_sha256": bundle_sha,
                        "summary": str(manifest.get("summary", ""))[:2000],
                        "open_items": manifest.get("open_items", []) if isinstance(manifest.get("open_items"), list) else [],
                        "excluded_items": manifest.get("excluded_items", [])
                        if isinstance(manifest.get("excluded_items"), list)
                        else [],
                        "threads": sorted(verified_threads, key=lambda x: x["thread_id"]),
                        "attachments": sorted(verified_attachments, key=lambda x: x["sha256"]),
                        "doc_files": sorted(verified_docs, key=lambda x: x["path"]),
                    }
                    manifest_bytes = (
                        json.dumps(canonical_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
                    ).encode("utf-8")
                    (tmp_cp_dir / "manifest.json").write_bytes(manifest_bytes)
                    manifest_sha256 = _sha256_bytes(manifest_bytes)
                    checkpoint_hash = _canonical_checkpoint_hash(
                        commit_sha=commit_sha,
                        tree_sha=tree_sha,
                        branch=branch,
                        manifest_sha256=manifest_sha256,
                    )
                    os.replace(tmp_cp_dir, final_cp_dir)
                except Exception:
                    _rmtree_force(tmp_cp_dir)
                    raise

                # Re-verify budget after creating checkpoint dir (accounting for staging about to be deleted).
                staging_bytes = _hub_used_bytes(sdir)
                try:
                    _check_budget(hub_root, reservations, -staging_bytes, exclude_key=_reservation_key(pid, sid))
                except Exception:
                    _rmtree_force(final_cp_dir)
                    if kind == "git":
                        bare = _safe_child(pdir, "repo.git")
                        try:
                            _run_git(["update-ref", "-d", f"refs/traodoi/checkpoints/rev-{new_rev}"], cwd=bare)
                        except HubError:
                            pass
                    raise

                # T3(e) isolated crash-boundary test hook: fail AFTER Git import & checkpoint prep, BEFORE state.json replace.
                if os.environ.get("TRAODOI_HUB_FAIL_BEFORE_STATE_REPLACE") == "1":
                    raise HubError("simulated_crash_before_state_replace", "Mô phỏng dừng lỗi ngay trước khi thay state.json.")

                # Single atomic source of truth: fsync + os.replace(state.json).
                published_cp = {
                    "rev": new_rev,
                    "checkpoint_hash": checkpoint_hash,
                    "commit_sha": commit_sha,
                    "tree_sha": tree_sha,
                    "branch": branch,
                    "bundle_sha256": bundle_sha,
                    "manifest_sha256": manifest_sha256,
                    "machine": machine,
                    "at": canonical_manifest["at"],
                    "summary": canonical_manifest["summary"],
                    "open_items": canonical_manifest["open_items"],
                    "thread_count": len(verified_threads),
                    "attachment_count": len(verified_attachments),
                }
                receipt = None
                if publish_nonce is not None:
                    published_cp["publish_nonce"] = publish_nonce
                    receipt = {
                        "op": "publish",
                        "nonce": publish_nonce,
                        "machine": machine,
                        "rev": new_rev,
                        "checkpoint_hash": checkpoint_hash,
                        "manifest_sha256": manifest_sha256,
                        "at": canonical_manifest["at"],
                    }
                    _record_receipt(state, receipt)
                state["revision"] = new_rev
                state["published_checkpoint"] = published_cp
                retained_list = [int(r) for r in state.get("retained_checkpoints", []) if isinstance(r, int)]
                retained_list.append(new_rev)
                state["retained_checkpoints"] = sorted(set(retained_list))
                state["updated_at"] = canonical_manifest["at"]
                _atomic_write_json(sp, state)

                # Inline retention prune under same lock (max 3 checkpoints, internal refs, orphan attachments).
                kept = _prune_project_retention(hub_root, pid, state)
                if kept != state["retained_checkpoints"]:
                    state["retained_checkpoints"] = kept
                    _atomic_write_json(sp, state)

                out = {"ok": True, "machine": machine, "project": state}
                if receipt is not None:
                    out["receipt"] = receipt
                    out["idempotent_replay"] = False
                return out
            finally:
                # Always delete staging for this publish attempt (success or failure) + stale >24h staging.
                _prune_old_staging(hub_root, pid, reservations, remove_staging_id=sid)


def _op_ext_publish(hub_root: Path, machine: str, req: dict) -> dict:
    """Protocol v2 atomic metadata/locator publish for external-blob projects (r4.4)."""
    pid = _validate_project_id(req.get("project_id", ""))
    expected_rev = req.get("expected_revision")
    if not isinstance(expected_rev, int) or isinstance(expected_rev, bool):
        raise HubError("invalid_revision", "expected_revision phải là số nguyên.")
    publish_nonce = _validate_nonce(str(req.get("publish_nonce", "")), "publish_nonce")
    req_store = _validate_external_store(req.get("external_store"), pid)
    manifest_locator = _validate_external_locator(req.get("manifest_locator"), label="manifest_locator")

    cp_raw = req.get("checkpoint")
    if not isinstance(cp_raw, dict):
        raise HubError("invalid_checkpoint", "checkpoint phải là JSON object.")
    _reject_secret_keys(cp_raw, label="checkpoint")

    raw_sid = req.get("staging_id")
    sid = _validate_staging_id(str(raw_sid)) if raw_sid not in (None, "") else None
    _, max_file, _ = _limits()
    pdir = _project_dir(hub_root, pid)

    # Strict fixed lock order: project.lock -> .quota.lock.
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        sp = _safe_child(pdir, "state.json")
        state = _read_json(sp)
        _require_project_protocol(state, req, op_name="ext_publish")
        if _state_storage_mode(state) != STORAGE_MODE_EXTERNAL:
            raise HubError(
                "not_external_blob_project",
                f"Dự án {pid} dùng kho legacy; không áp dụng ext_publish.",
                details={"project_id": pid, "storage_mode": _state_storage_mode(state)},
            )
        pinned_store = state.get("external_store")
        if not isinstance(pinned_store, dict):
            raise HubError("corrupt_state", f"Dự án {pid} thiếu cấu hình external_store trên Hub.")
        if (
            req_store["backend"] != pinned_store.get("backend")
            or req_store["folder_id"] != pinned_store.get("folder_id")
        ):
            raise HubError(
                "external_store_mismatch",
                "Kho đích external_store không khớp folder_id/backend đã ghim trên Hub.",
                details={"expected": pinned_store, "got": req_store},
            )

        kind = state["kind"]
        if kind == "git":
            branch = _validate_branch(str(cp_raw.get("branch", state.get("default_branch", "main"))))
            commit_sha = _validate_sha1(str(cp_raw.get("commit_sha", "")), "commit_sha")
            tree_sha = _validate_sha1(str(cp_raw.get("tree_sha", "")), "tree_sha")
            git_source = str(cp_raw.get("git_source") or "remote").strip()
            if git_source not in ("remote", "external_bundle"):
                raise HubError("invalid_git_source", f"git_source không hợp lệ: {git_source!r}")
            git_bundle_locator = None
            if git_source == "external_bundle":
                git_bundle_locator = _validate_external_locator(
                    cp_raw.get("git_bundle_locator"),
                    label="git_bundle_locator",
                )
            elif not str(state.get("approved_origin") or "").strip():
                raise HubError(
                    "missing_approved_origin",
                    "Dự án Git dùng git_source=remote phải có approved_origin trên Hub hoặc dùng external_bundle.",
                )
        else:
            branch = "docs"
            raw_tree = str(cp_raw.get("tree_sha") or manifest_locator["sha256"][:40])
            if not (_SHA1_RE.fullmatch(raw_tree) or _SHA256_RE.fullmatch(raw_tree)):
                raise HubError("invalid_tree_sha", f"tree_sha không hợp lệ: {raw_tree!r}")
            tree_sha = raw_tree[:40]
            raw_commit = str(cp_raw.get("commit_sha") or tree_sha)
            commit_sha = _validate_sha1(raw_commit, "commit_sha")
            git_source = ""
            git_bundle_locator = None

        checkpoint_hash = _canonical_checkpoint_hash(
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            branch=branch,
            manifest_sha256=manifest_locator["sha256"],
        )

        file_count = cp_raw.get("file_count", 0)
        total_bytes = cp_raw.get("total_bytes", 0)
        deleted_count = cp_raw.get("deleted_count", 0)
        renamed_count = cp_raw.get("renamed_count", 0)
        for lbl, val in (
            ("file_count", file_count),
            ("total_bytes", total_bytes),
            ("deleted_count", deleted_count),
            ("renamed_count", renamed_count),
        ):
            if not isinstance(val, int) or isinstance(val, bool) or val < 0:
                raise HubError("invalid_checkpoint", f"{lbl} phải là số nguyên không âm.")
        verified_summary = cp_raw.get("verified_summary", {})
        if not isinstance(verified_summary, dict):
            raise HubError("invalid_checkpoint", "verified_summary phải là dict.")
        base_cp_hash = cp_raw.get("base_checkpoint_hash")
        if base_cp_hash not in (None, ""):
            base_cp_hash = _validate_sha256(str(base_cp_hash), "base_checkpoint_hash")
        else:
            base_cp_hash = ""

        # Idempotent replay check BEFORE revision/OFF guards (for lost SSH replies).
        existing_rec = _find_receipt(state, op="ext_publish", nonce=publish_nonce)
        if existing_rec is not None:
            if (
                existing_rec.get("machine") == machine
                and existing_rec.get("manifest_sha256") == manifest_locator["sha256"]
                and existing_rec.get("checkpoint_hash") == checkpoint_hash
            ):
                if sid is not None:
                    with _exclusive_lock(_quota_lock_path(hub_root)):
                        reservations = _load_reservations(hub_root)
                        rec = reservations.get(_reservation_key(pid, sid))
                        if not isinstance(rec, dict) or rec.get("machine") == machine:
                            _prune_old_staging(hub_root, pid, reservations, remove_staging_id=sid)
                return {
                    "ok": True,
                    "machine": machine,
                    "idempotent_replay": True,
                    "receipt": existing_rec,
                    "project": state,
                }
            raise HubError(
                "nonce_conflict",
                f"publish_nonce đã được dùng cho một mốc công bố khác: {publish_nonce}",
                details={"existing_receipt": existing_rec},
            )

        # Strict lease & OFF/OFF->ON/ownership guards.
        if state.get("protected_production"):
            raise HubError("protected_production", "Dự án production bị chặn đồng bộ.")
        if not state.get("sync_enabled"):
            raise HubError("sync_disabled", "Dự án đang TẮT đồng bộ; chặn công bố mốc mới.")
        if state.get("active_host") != machine:
            raise HubError(
                "not_active_host",
                f"Máy {machine} không còn giữ quyền ghi (hiện tại: {state.get('active_host')}).",
            )
        if state.get("revision") != expected_rev:
            raise HubError(
                "revision_mismatch",
                f"Revision đã đổi trước khi công bố (kỳ vọng {expected_rev}, hiện tại {state.get('revision')}).",
                details={"current_revision": state.get("revision")},
            )

        with _exclusive_lock(_quota_lock_path(hub_root)):
            reservations = _load_reservations(hub_root)
            sdir = None
            owns_sid = False
            try:
                if sid is not None:
                    rkey = _reservation_key(pid, sid)
                    rec = reservations.get(rkey)
                    if not isinstance(rec, dict) or rec.get("machine") != machine:
                        raise HubError("staging_missing", f"Không tìm thấy phiên staging hợp lệ: {sid}")
                    owns_sid = True
                    sdir = _safe_child(pdir, "staging", sid)
                    if not sdir.is_dir():
                        raise HubError("staging_missing", f"Thư mục staging không tồn tại: {sid}")

                verified_threads = []
                for t_item in req.get("threads", []) if isinstance(req.get("threads"), list) else []:
                    if sdir is None:
                        raise HubError("staging_missing", "Có threads nhưng không cung cấp staging_id.")
                    tid = _validate_thread_id(str(t_item.get("thread_id", "")))
                    t_sha = _validate_sha256(str(t_item.get("sha256", "")), "thread_sha256")
                    t_file = _safe_child(sdir, "threads", f"{tid}.jsonl")
                    if not t_file.is_file():
                        raise HubError("missing_staged_file", f"Thiếu thread đã khai báo: {tid}")
                    if t_file.stat().st_size > max_file:
                        raise HubError("file_too_large", f"Thread vượt trần {max_file} byte: {tid}")
                    if _sha256_file(t_file) != t_sha:
                        raise HubError("sha_mismatch", f"SHA thread không khớp: {tid}")
                    verified_threads.append({"thread_id": tid, "sha256": t_sha, "size": t_file.stat().st_size})

                verified_attachments = []
                for a_item in req.get("attachments", []) if isinstance(req.get("attachments"), list) else []:
                    a_sha = _validate_sha256(str(a_item.get("sha256", "")), "attachment_sha256")
                    staged_att = _safe_child(sdir, "attachments", a_sha) if sdir is not None else None
                    existing_att = _safe_child(pdir, "attachments", a_sha)
                    if staged_att is not None and staged_att.is_file():
                        if staged_att.stat().st_size > max_file:
                            raise HubError("file_too_large", f"Đính kèm vượt trần {max_file} byte: {a_sha}")
                        if _sha256_file(staged_att) != a_sha:
                            raise HubError("sha_mismatch", f"SHA đính kèm không khớp: {a_sha}")
                        att_size = staged_att.stat().st_size
                    elif existing_att.is_file() and _sha256_file(existing_att) == a_sha:
                        att_size = existing_att.stat().st_size
                    else:
                        raise HubError("missing_staged_file", f"Thiếu đính kèm đã khai báo: {a_sha}")
                    verified_attachments.append(
                        {
                            "sha256": a_sha,
                            "size": att_size,
                            "name": str(a_item.get("name", a_sha))[:180],
                        }
                    )

                exclude_key = _reservation_key(pid, sid) if sid is not None else None
                _check_budget(hub_root, reservations, 0, exclude_key=exclude_key)

                if sdir is not None:
                    for a_item in verified_attachments:
                        a_sha = a_item["sha256"]
                        staged_att = _safe_child(sdir, "attachments", a_sha)
                        dest_att = _safe_child(pdir, "attachments", a_sha)
                        if staged_att.is_file() and not dest_att.exists():
                            shutil.copy2(staged_att, dest_att)

                new_rev = state["revision"] + 1
                now = _now_iso()
                croot = _safe_child(pdir, "checkpoints")
                croot.mkdir(exist_ok=True)
                final_cp_dir = _safe_child(croot, f"rev-{new_rev}")
                if final_cp_dir.exists():
                    _rmtree_force(final_cp_dir)
                tmp_cp_dir = Path(tempfile.mkdtemp(prefix=f".tmp-rev-{new_rev}-", dir=str(croot)))
                try:
                    (tmp_cp_dir / "threads").mkdir()
                    for t_item in verified_threads:
                        tid = t_item["thread_id"]
                        assert sdir is not None
                        shutil.copy2(_safe_child(sdir, "threads", f"{tid}.jsonl"), tmp_cp_dir / "threads" / f"{tid}.jsonl")

                    open_items = cp_raw.get("open_items", []) if isinstance(cp_raw.get("open_items"), list) else []
                    excluded_items = cp_raw.get("excluded_items", []) if isinstance(cp_raw.get("excluded_items"), list) else []
                    summary = str(cp_raw.get("summary", ""))[:2000]
                    checkpoint_meta = {
                        "schema": 2,
                        "project_id": pid,
                        "kind": kind,
                        "storage_mode": STORAGE_MODE_EXTERNAL,
                        "rev": new_rev,
                        "machine": machine,
                        "at": now,
                        "publish_nonce": publish_nonce,
                        "branch": branch,
                        "commit_sha": commit_sha,
                        "tree_sha": tree_sha,
                        "checkpoint_hash": checkpoint_hash,
                        "base_checkpoint_hash": base_cp_hash,
                        "external_store": pinned_store,
                        "manifest_locator": manifest_locator,
                        "git_source": git_source,
                        "git_bundle_locator": git_bundle_locator,
                        "file_count": file_count,
                        "total_bytes": total_bytes,
                        "deleted_count": deleted_count,
                        "renamed_count": renamed_count,
                        "verified_summary": verified_summary,
                        "summary": summary,
                        "open_items": open_items,
                        "excluded_items": excluded_items,
                        "threads": sorted(verified_threads, key=lambda x: x["thread_id"]),
                        "attachments": sorted(verified_attachments, key=lambda x: x["sha256"]),
                    }
                    meta_bytes = (
                        json.dumps(checkpoint_meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
                    ).encode("utf-8")
                    (tmp_cp_dir / "checkpoint_meta.json").write_bytes(meta_bytes)
                    receipt = {
                        "op": "ext_publish",
                        "nonce": publish_nonce,
                        "machine": machine,
                        "rev": new_rev,
                        "checkpoint_hash": checkpoint_hash,
                        "manifest_sha256": manifest_locator["sha256"],
                        "drive_file_id": manifest_locator["drive_file_id"],
                        "at": now,
                    }
                    (tmp_cp_dir / "receipt.json").write_bytes(
                        (json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
                    )
                    os.replace(tmp_cp_dir, final_cp_dir)
                except Exception:
                    _rmtree_force(tmp_cp_dir)
                    raise

                staging_bytes = _hub_used_bytes(sdir) if sdir is not None else 0
                try:
                    _check_budget(hub_root, reservations, -staging_bytes, exclude_key=exclude_key)
                except Exception:
                    _rmtree_force(final_cp_dir)
                    raise

                if os.environ.get("TRAODOI_HUB_FAIL_BEFORE_STATE_REPLACE") == "1":
                    raise HubError("simulated_crash_before_state_replace", "Mô phỏng dừng lỗi ngay trước khi thay state.json.")

                published_cp = {
                    "rev": new_rev,
                    "checkpoint_hash": checkpoint_hash,
                    "commit_sha": commit_sha,
                    "tree_sha": tree_sha,
                    "branch": branch,
                    "bundle_sha256": git_bundle_locator["sha256"] if git_bundle_locator else "",
                    "manifest_sha256": manifest_locator["sha256"],
                    "machine": machine,
                    "at": now,
                    "summary": checkpoint_meta["summary"],
                    "open_items": checkpoint_meta["open_items"],
                    "thread_count": len(verified_threads),
                    "attachment_count": len(verified_attachments),
                    "storage_mode": STORAGE_MODE_EXTERNAL,
                    "publish_nonce": publish_nonce,
                    "manifest_locator": manifest_locator,
                    "git_source": git_source,
                    "git_bundle_locator": git_bundle_locator,
                    "file_count": file_count,
                    "total_bytes": total_bytes,
                    "deleted_count": deleted_count,
                    "renamed_count": renamed_count,
                    "verified_summary": verified_summary,
                    "base_checkpoint_hash": base_cp_hash,
                }
                state["revision"] = new_rev
                state["published_checkpoint"] = published_cp
                retained_list = [int(r) for r in state.get("retained_checkpoints", []) if isinstance(r, int)]
                retained_list.append(new_rev)
                state["retained_checkpoints"] = sorted(set(retained_list))
                _record_receipt(state, receipt)
                state["updated_at"] = now
                _atomic_write_json(sp, state)

                kept = _prune_project_retention(hub_root, pid, state)
                if kept != state["retained_checkpoints"]:
                    state["retained_checkpoints"] = kept
                    _atomic_write_json(sp, state)

                return {
                    "ok": True,
                    "machine": machine,
                    "idempotent_replay": False,
                    "receipt": receipt,
                    "project": state,
                }
            finally:
                if owns_sid and sid is not None:
                    _prune_old_staging(hub_root, pid, reservations, remove_staging_id=sid)


def _build_ext_checkpoint_response(pdir: Path, machine: str, state: dict) -> dict:
    pub = state.get("published_checkpoint")
    if not isinstance(pub, dict):
        raise HubError("no_checkpoint", "Dự án chưa có checkpoint nào được công bố.")
    cp_dir = _safe_child(pdir, "checkpoints", f"rev-{int(pub['rev'])}")
    meta_path = _safe_child(cp_dir, "checkpoint_meta.json")
    meta = _read_json(meta_path)
    loc = meta.get("manifest_locator")
    if not isinstance(loc, dict) or loc.get("sha256") != pub.get("manifest_sha256"):
        raise HubError("corrupt_checkpoint", "manifest_locator trong checkpoint_meta.json không khớp state.json.")
    if meta.get("checkpoint_hash") != pub.get("checkpoint_hash"):
        raise HubError("corrupt_checkpoint", "checkpoint_hash trong checkpoint_meta.json không khớp state.json.")
    return {
        "ok": True,
        "machine": machine,
        "project": state,
        "checkpoint_meta": meta,
        "manifest_locator": loc,
        "manifest_sha256": pub["manifest_sha256"],
        "threads": meta.get("threads", []),
        "attachments": meta.get("attachments", []),
    }


def _op_ext_get_checkpoint(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    pdir = _project_dir(hub_root, pid)
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        state = _read_json(_safe_child(pdir, "state.json"))
        _require_project_protocol(state, req, op_name="ext_get_checkpoint")
        if _state_storage_mode(state) != STORAGE_MODE_EXTERNAL:
            raise HubError("not_external_blob_project", f"Dự án {pid} không dùng kho ngoài Hub.")
        return _build_ext_checkpoint_response(pdir, machine, state)


def _op_get_receipt(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    nonce = _validate_nonce(str(req.get("nonce", "")), "nonce")
    raw_op = req.get("receipt_op")
    op_filter = str(raw_op) if raw_op not in (None, "") else None
    pdir = _project_dir(hub_root, pid)
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        state = _read_json(_safe_child(pdir, "state.json"))
        rec = _find_receipt(state, op=op_filter, nonce=nonce)
        return {
            "ok": True,
            "machine": machine,
            "found": rec is not None,
            "receipt": rec,
            "project": state,
        }


def _op_download_manifest(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    pdir = _project_dir(hub_root, pid)
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        state = _read_json(_safe_child(pdir, "state.json"))
        _require_project_protocol(state, req, op_name="download_manifest")
        if _state_storage_mode(state) == STORAGE_MODE_EXTERNAL:
            return _build_ext_checkpoint_response(pdir, machine, state)
        pub = state.get("published_checkpoint")
        if not isinstance(pub, dict):
            raise HubError("no_checkpoint", "Dự án chưa có checkpoint nào được công bố.")
        cp_dir = _safe_child(pdir, "checkpoints", f"rev-{int(pub['rev'])}")
        mpath = _safe_child(cp_dir, "manifest.json")
        mbytes = mpath.read_bytes()
        if _sha256_bytes(mbytes) != pub["manifest_sha256"]:
            raise HubError("corrupt_checkpoint", "SHA manifest của checkpoint không khớp state.json.")
        return {
            "ok": True,
            "machine": machine,
            "project": state,
            "manifest": json.loads(mbytes.decode("utf-8")),
            "manifest_sha256": pub["manifest_sha256"],
        }


def _op_download_chunk(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    rev = req.get("rev")
    checkpoint_hash = _validate_sha256(str(req.get("checkpoint_hash", "")), "checkpoint_hash")
    role = str(req.get("role", ""))
    item_id = str(req.get("item_id", ""))
    offset = req.get("offset", 0)
    length = req.get("length", 512 * 1024)
    if not isinstance(rev, int) or isinstance(rev, bool) or rev < 1:
        raise HubError("invalid_revision", "rev không hợp lệ.")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise HubError("invalid_offset", "offset không hợp lệ.")
    if not isinstance(length, int) or isinstance(length, bool) or length <= 0 or length > 2 * 1024 * 1024:
        raise HubError("invalid_length", "length không hợp lệ.")

    pdir = _project_dir(hub_root, pid)
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        state = _read_json(_safe_child(pdir, "state.json"))
        _require_project_protocol(state, req, op_name="download_chunk")
        if _state_storage_mode(state) == STORAGE_MODE_EXTERNAL and role not in ("thread", "attachment", "checkpoint_meta"):
            raise HubError(
                "external_blob_disallows_hub_payload",
                f"Dự án kho ngoài Hub không tải payload loại {role!r} qua VPS Hub; phải tải từ kho ngoài.",
                details={"project_id": pid, "role": role, "storage_mode": STORAGE_MODE_EXTERNAL},
            )
        pub = state.get("published_checkpoint")
        if not isinstance(pub, dict) or int(pub["rev"]) != rev or pub["checkpoint_hash"] != checkpoint_hash:
            raise HubError(
                "checkpoint_changed",
                "Mốc công bố đã thay đổi trong lúc tải.",
                details={"current_revision": state.get("revision")},
            )
        cp_dir = _safe_child(pdir, "checkpoints", f"rev-{rev}")
        if role == "bundle":
            src = _safe_child(cp_dir, "repo.bundle")
        elif role == "manifest":
            src = _safe_child(cp_dir, "manifest.json")
        elif role == "checkpoint_meta":
            src = _safe_child(cp_dir, "checkpoint_meta.json")
        elif role == "thread":
            src = _safe_child(cp_dir, "threads", f"{_validate_thread_id(item_id)}.jsonl")
        elif role == "attachment":
            src = _safe_child(pdir, "attachments", _validate_sha256(item_id, "attachment_sha256"))
        elif role == "doc_file":
            src = _safe_rel_target(cp_dir / "docs", item_id)
        else:
            raise HubError("invalid_role", f"role tải không hợp lệ: {role!r}")
        if not src.is_file():
            raise HubError("not_found", f"Không tìm thấy tệp trong checkpoint: {role}/{item_id}")
        total_size = src.stat().st_size
        with src.open("rb") as fh:
            fh.seek(offset)
            chunk = fh.read(length)
        return {
            "ok": True,
            "machine": machine,
            "offset": offset,
            "total_size": total_size,
            "eof": offset + len(chunk) >= total_size,
            "data_b64": base64.b64encode(chunk).decode("ascii"),
        }


def _op_claim(hub_root: Path, machine: str, req: dict) -> dict:
    pid = _validate_project_id(req.get("project_id", ""))
    expected_rev = req.get("expected_revision")
    expected_hash = _validate_sha256(str(req.get("expected_checkpoint_hash", "")), "expected_checkpoint_hash")
    if not isinstance(expected_rev, int) or isinstance(expected_rev, bool):
        raise HubError("invalid_revision", "expected_revision phải là số nguyên.")
    raw_nonce = req.get("claim_nonce")
    claim_nonce = _validate_nonce(str(raw_nonce), "claim_nonce") if raw_nonce not in (None, "") else None
    pdir = _project_dir(hub_root, pid)
    with _exclusive_lock(_project_lock_path(hub_root, pid)):
        sp = _safe_child(pdir, "state.json")
        state = _read_json(sp)
        _require_project_protocol(state, req, op_name="claim")
        if claim_nonce is not None:
            existing_rec = _find_receipt(state, op="claim", nonce=claim_nonce)
            if existing_rec is not None:
                if existing_rec.get("machine") == machine and existing_rec.get("checkpoint_hash") == expected_hash:
                    return {
                        "ok": True,
                        "machine": machine,
                        "idempotent_replay": True,
                        "receipt": existing_rec,
                        "project": state,
                    }
                raise HubError(
                    "nonce_conflict",
                    f"claim_nonce đã được dùng cho lượt nhận quyền khác: {claim_nonce}",
                    details={"existing_receipt": existing_rec},
                )
        if state.get("protected_production"):
            raise HubError("protected_production", "Dự án production bị chặn đồng bộ.")
        if not state.get("sync_enabled"):
            raise HubError("sync_disabled", "Dự án đang tắt đồng bộ; từ chối chuyển quyền.")
        if state.get("revision") != expected_rev:
            raise HubError(
                "claim_rejected_revision",
                f"Revision đã đổi trước khi Nhận tiếp nối (kỳ vọng {expected_rev}, hiện tại {state.get('revision')}).",
                details={"current_revision": state.get("revision")},
            )
        pub = state.get("published_checkpoint")
        if not isinstance(pub, dict) or pub.get("checkpoint_hash") != expected_hash:
            raise HubError(
                "claim_rejected_hash",
                "checkpoint_hash không khớp bản công bố hiện hành; từ chối chuyển quyền.",
            )
        previous_host = state.get("active_host")
        now = _now_iso()
        new_rev = state["revision"] + 1
        state["active_host"] = machine
        state["revision"] = new_rev
        state["updated_at"] = now
        state["last_claim"] = {"from": previous_host, "to": machine, "at": now, "checkpoint_rev": pub["rev"]}
        receipt = None
        if claim_nonce is not None:
            state["last_claim"]["claim_nonce"] = claim_nonce
            receipt = {
                "op": "claim",
                "nonce": claim_nonce,
                "machine": machine,
                "rev": new_rev,
                "checkpoint_rev": pub["rev"],
                "checkpoint_hash": expected_hash,
                "at": now,
            }
            _record_receipt(state, receipt)
        _atomic_write_json(sp, state)
        out = {"ok": True, "machine": machine, "project": state}
        if receipt is not None:
            out["receipt"] = receipt
            out["idempotent_replay"] = False
        return out


OPS = {
    "ping": _op_ping,
    "list_projects": _op_list_projects,
    "get_project": _op_get_project,
    "init_project": _op_init_project,
    "toggle_sync": _op_toggle_sync,
    "stage_begin": _op_stage_begin,
    "stage_write": _op_stage_write,
    "stage_abort": _op_stage_abort,
    "publish": _op_publish,
    "ext_publish": _op_ext_publish,
    "ext_get_checkpoint": _op_ext_get_checkpoint,
    "get_receipt": _op_get_receipt,
    "download_manifest": _op_download_manifest,
    "download_chunk": _op_download_chunk,
    "claim": _op_claim,
}


def dispatch_request(hub_root: Path, machine: str, req: dict) -> dict:
    try:
        machine_clean = _validate_machine_id(machine)
        if not isinstance(req, dict):
            raise HubError("invalid_request", "Yêu cầu phải là JSON object.")
        op = req.get("op")
        handler = OPS.get(op)
        if handler is None:
            raise HubError("unknown_op", f"Thao tác không hỗ trợ: {op!r}")
        hub_root.mkdir(parents=True, exist_ok=True)
        return handler(hub_root, machine_clean, req)
    except HubError as exc:
        return {"ok": False, "code": exc.code, "error": exc.message, "details": exc.details}
    except Exception as exc:
        return {"ok": False, "code": "internal_error", "error": str(exc), "details": {}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TraoDoi Sync Hub controller (SSH forced-command).")
    parser.add_argument("--machine", required=True, help="Machine ID pinned by SSH authorized_keys forced-command.")
    parser.add_argument("--hub-root", default=os.environ.get("TRAODOI_HUB_ROOT", str(DEFAULT_HUB_ROOT)))
    args = parser.parse_args(argv)
    raw = sys.stdin.buffer.read()
    try:
        req = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        resp = {"ok": False, "code": "invalid_json", "error": f"JSON đầu vào lỗi: {exc}", "details": {}}
    else:
        resp = dispatch_request(Path(args.hub_root), args.machine, req)
    out = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
    sys.stdout.buffer.write(out)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
