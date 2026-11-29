"""Journalled same-volume document apply for external checkpoints."""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from traodoi_sync_drive import (
    DriveSyncError,
    _is_link_or_reparse,
    _portable_fold,
    checked_local_path,
    file_fingerprint,
    validate_fingerprint,
    validate_path_set,
)


def _key(path: str) -> tuple[str, ...]:
    return tuple(_portable_fold(part) for part in path.split("/"))


def _parents(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:index]) for index in range(1, len(parts))]


def _directories(paths) -> set[str]:
    return {parent for path in paths for parent in _parents(path)}


def _manifest_entries(entries) -> dict[str, dict]:
    entries = list(entries)
    validate_path_set(row["path"] for row in entries)
    for row in entries:
        validate_fingerprint(row)
    return {row["path"]: dict(row) for row in entries}


def _present(path: Path) -> bool:
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def _matches(path: Path, entry: dict) -> bool:
    try:
        value = file_fingerprint(path)
    except FileNotFoundError:
        return False
    return value["size"] == entry["size"] and value["sha256"] == entry["sha256"]


def _verify_tree(root: Path, files: dict[str, dict], code: str) -> None:
    for relative, entry in files.items():
        path = checked_local_path(root, relative)
        if not _matches(path, entry):
            raise DriveSyncError(code, f"Tệp không khớp mốc đã kiểm: {relative}")


def _index_tree(root: Path) -> dict[tuple[str, ...], tuple[str, bool]]:
    result = {}
    if not _present(root):
        return result
    info = root.lstat()
    if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
        raise DriveSyncError("invalid_target", f"Đích tài liệu không phải thư mục thật: {root}")

    def fail(error):
        raise error

    for directory, folders, files in os.walk(root, onerror=fail, followlinks=False):
        parent = Path(directory)
        for name in [*folders, *files]:
            path = parent / name
            relative = path.relative_to(root).as_posix()
            info = path.lstat()
            inside = stat.S_ISDIR(info.st_mode) and not _is_link_or_reparse(info)
            if name in folders and not inside:
                folders.remove(name)
            normalized = _key(relative)
            if normalized in result:
                raise DriveSyncError("path_collision", f"Cây cục bộ có tên không tương thích: {relative}")
            result[normalized] = relative, inside
    return result


def _check_overlaps(root: Path, before: dict, after: dict) -> None:
    if not after:
        return
    existing = _index_tree(root)
    old_dirs = _directories(before)
    removable = before.keys() - after.keys()
    old_dirs_to_remove = old_dirs - _directories(after)

    def mergeable_old_directory(relative: str) -> bool:
        if relative not in old_dirs_to_remove:
            return False
        prefix = _key(relative)
        return all(
            name in (old_dirs_to_remove if folder else removable)
            for key, (name, folder) in existing.items()
            if len(key) > len(prefix) and key[:len(prefix)] == prefix
        )

    for relative in after:
        for parent in _parents(relative):
            row = existing.get(_key(parent))
            if row is None:
                break
            old_name, folder = row
            if folder and old_name == parent:
                continue
            if (folder and mergeable_old_directory(old_name)) or (not folder and old_name in removable):
                break
            raise DriveSyncError("local_path_conflict", f"Đường dẫn cục bộ đang dùng chỗ của {parent}.")
        row = existing.get(_key(relative))
        if row is None:
            continue
        old_name, folder = row
        if (folder and mergeable_old_directory(old_name)) or (not folder and old_name in before):
            continue
        raise DriveSyncError("local_path_conflict", f"Tệp ngoài manifest đang dùng chỗ của {relative}.")


@dataclass
class DocumentDelta:
    previous: dict[str, dict]
    current: dict[str, dict]
    removed: dict[str, dict]
    changed: dict[str, dict]
    retained: dict[str, dict]
    renamed_from: dict[str, str]

    @property
    def required_blobs(self) -> dict[str, dict]:
        return {
            row["sha256"]: row for path, row in self.changed.items()
            if path not in self.renamed_from
        }


def _delta(previous, current, tombstones) -> DocumentDelta:
    before = _manifest_entries(previous)
    after = _manifest_entries(current)
    removed = _manifest_entries(tombstones)
    if removed.keys() != before.keys() - after.keys() or any(
        row["sha256"] != before[path]["sha256"] for path, row in removed.items()
    ):
        raise DriveSyncError("unconfirmed_removal", "Tệp bỏ khỏi cây thiếu chỉ thị xóa/đổi tên đúng mốc.")
    changed = {path: row for path, row in after.items()
               if path not in before or row["sha256"] != before[path]["sha256"]}
    retained = {path: row for path, row in before.items() if path in removed or path in changed}
    candidates = {}
    for path, row in sorted(removed.items()):
        candidates.setdefault(row["sha256"], []).append(path)
    renamed = {}
    for path, row in sorted(changed.items()):
        sources = candidates.get(row["sha256"], [])
        if sources:
            renamed[path] = sources.pop()
    return DocumentDelta(before, after, removed, changed, retained, renamed)


def plan_document_delta(target: Path, previous, current, tombstones) -> DocumentDelta:
    plan = _delta(previous, current, tombstones)
    _verify_tree(Path(target), plan.previous, "dirty_managed_tree")
    _check_overlaps(Path(target), plan.previous, plan.current)
    return plan


def _check_closed_mac_tree(target: Path) -> None:
    if sys.platform != "darwin":
        return
    result = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-t", "+D", str(target)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True,
    )
    active = {word for word in result.stdout.split() if word.isdecimal() and int(word) != os.getpid()}
    if active:
        raise DriveSyncError("project_in_use", "Hãy đóng ứng dụng Mac đang mở tệp trong dự án rồi nhận lại.")
    if result.returncode not in (0, 1) or result.stderr.strip():
        raise DriveSyncError("lock_check_failed", "Chưa xác minh được tệp mở trong thư mục trên Mac.")


def _move_without_replace(source: Path, dest: Path) -> None:
    if sys.platform == "darwin":
        rename = ctypes.CDLL(None, use_errno=True).renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        # Darwin's RENAME_EXCL refuses an existing destination.
        if rename(os.fsencode(source), os.fsencode(dest), 0x00000004):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(dest))
    elif sys.platform == "linux":
        rename = ctypes.CDLL(None, use_errno=True).renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        if rename(-100, os.fsencode(source), -100, os.fsencode(dest), 1):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(dest))
    else:
        if _present(dest):
            raise FileExistsError(str(dest))
        # Windows os.rename refuses an existing target, including an empty directory.
        os.rename(source, dest)


def _write_journal(path: Path, value: dict) -> None:
    fd, name = tempfile.mkstemp(prefix="journal-", suffix=".tmp", dir=path.parent)
    scratch = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(scratch, path)
        if os.name != "nt":
            dirfd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dirfd)
            finally:
                os.close(dirfd)
    finally:
        scratch.unlink(missing_ok=True)


class DocumentApply:
    """Retain the original bytes, apply only while parked, and promote after verification."""

    def __init__(self, target: Path, workspace: Path, journal: dict, plan: DocumentDelta):
        self.target = target
        self.workspace = workspace
        self.working_root = workspace / "parked"
        self.retained_root = workspace / "retained"
        self.journal_path = workspace / "apply.json"
        self.journal = journal
        self.plan = plan
        self.blobs = {digest: checked_local_path(workspace, loc) for digest, loc in journal["blobs"].items()}
        # Last use consumes a downloaded blob by rename. Extra paths get independent copies.
        self.last_use = {
            row["sha256"]: path for path, row in sorted(plan.changed.items())
            if path not in plan.renamed_from
        }

    @classmethod
    def prepare(
        cls, target: Path, workspace: Path, plan: DocumentDelta, blobs: dict[str, Path],
        *, reserve_bytes: int = 0,
    ) -> DocumentApply:
        target = Path(target).absolute()
        workspace = Path(workspace).absolute()
        if (
            _is_link_or_reparse(workspace.lstat())
            or target == workspace
            or target in workspace.parents
            or workspace in target.parents
            or workspace.stat().st_dev != target.parent.stat().st_dev
            or (_present(target) and workspace.stat().st_dev != target.stat().st_dev)
        ):
            raise DriveSyncError("different_volume", "Vùng nhận và đích phải tách riêng trên cùng ổ đĩa.")
        if any(_present(workspace / path) for path in ("parked", "retained", "apply.json", "discarded")):
            raise DriveSyncError("apply_pending", "Đã có giao dịch nhận cần khôi phục.")
        _verify_tree(target, plan.previous, "dirty_managed_tree")
        _check_overlaps(target, plan.previous, plan.current)
        required = plan.required_blobs
        locations = {}
        for digest, row in required.items():
            if digest not in blobs:
                raise DriveSyncError("blob_missing", f"Vùng tải chưa có SHA-256 {digest}.")
            logical = Path(blobs[digest]).absolute().relative_to(workspace).as_posix()
            if not _matches(checked_local_path(workspace, logical), row):
                raise DriveSyncError("blob_hash_mismatch", f"Vùng tải sai SHA-256 {digest}.")
            locations[digest] = logical
        total = sum(row["size"] for path, row in plan.changed.items() if path not in plan.renamed_from)
        physical = sum(row["size"] for row in required.values())
        if shutil.disk_usage(workspace).free < total - physical + reserve_bytes:
            raise DriveSyncError("disk_full", "Không đủ chỗ áp dụng các bản sao cùng nội dung.")
        data = {
            "schema": 1,
            "target": str(target),
            "had_target": _present(target),
            "phase": "ready",
            "previous": list(plan.previous.values()),
            "current": list(plan.current.values()),
            "removed": list(plan.removed.values()),
            "blobs": locations,
        }
        result = cls(target, workspace, data, plan)
        result._phase("ready")
        return result

    @classmethod
    def load(cls, target: Path, workspace: Path) -> DocumentApply:
        target = Path(target).absolute()
        workspace = Path(workspace).absolute()
        path = checked_local_path(workspace, "apply.json")
        journal = json.loads(path.read_text(encoding="utf-8"))
        if journal["schema"] != 1 or journal["target"] != str(target):
            raise DriveSyncError("invalid_apply_journal", "Journal không thuộc thư mục đích.")
        plan = _delta(journal["previous"], journal["current"], journal["removed"])
        return cls(target, workspace, journal, plan)

    def _phase(self, phase: str) -> None:
        journal = dict(self.journal, phase=phase)
        _write_journal(self.journal_path, journal)
        self.journal = journal

    def _park(self) -> None:
        if not _present(self.working_root):
            _verify_tree(self.target, self.plan.previous, "dirty_managed_tree")
            _check_overlaps(self.target, self.plan.previous, self.plan.current)
            if self.journal["had_target"]:
                _check_closed_mac_tree(self.target)
                _move_without_replace(self.target, self.working_root)
            else:
                if _present(self.target):
                    raise DriveSyncError("local_path_conflict", "Thư mục đích xuất hiện trong lúc nhận.")
                self.working_root.mkdir()
        if _present(self.target):
            raise DriveSyncError("local_path_conflict", "Đường dẫn chuẩn đã được sử dụng trong lúc nhận.")
        self._phase("retaining")

    def _retain(self) -> None:
        for relative, item in sorted(self.plan.retained.items()):
            source = checked_local_path(self.working_root, relative)
            dest = checked_local_path(self.retained_root, relative)
            if _matches(dest, item) and not _present(source):
                continue
            if not _matches(source, item) or _present(dest):
                raise DriveSyncError("local_path_conflict", f"Bản cũ thay đổi trong lúc áp dụng: {relative}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            _move_without_replace(source, dest)
        old_dirs = _directories(self.plan.previous) - _directories(self.plan.current)
        for name in sorted(old_dirs, key=lambda value: (-value.count("/"), value)):
            path = checked_local_path(self.working_root, name)
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()
        self._phase("applying")

    def _materialize(self) -> None:
        for relative, item in sorted(self.plan.changed.items()):
            dest = checked_local_path(self.working_root, relative)
            if _matches(dest, item):
                continue
            if _present(dest):
                raise DriveSyncError("local_path_conflict", f"Đích có tệp không khớp: {relative}")
            renamed_from = self.plan.renamed_from.get(relative)
            if renamed_from:
                source = checked_local_path(self.retained_root, renamed_from)
            else:
                source = self.blobs[item["sha256"]]
            if not _matches(source, item):
                raise DriveSyncError("blob_hash_mismatch", f"Tệp nguồn áp dụng thay đổi: {relative}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if renamed_from or self.last_use[item["sha256"]] == relative:
                _move_without_replace(source, dest)
            else:
                fd, name = tempfile.mkstemp(prefix="materialize-", dir=self.workspace)
                os.close(fd)
                try:
                    shutil.copy2(source, name)
                    _move_without_replace(Path(name), dest)
                finally:
                    Path(name).unlink(missing_ok=True)
        self._phase("verifying")

    def _verify_current(self, root: Path) -> None:
        _verify_tree(root, self.plan.current, "apply_verification_failed")
        expected_names = {_key(name) for name in self.plan.current}
        expected_dirs = {_key(name) for name in _directories(self.plan.current)}
        actual = _index_tree(root)
        for removed in self.plan.removed:
            key = _key(removed)
            if key in actual and key not in expected_names and key not in expected_dirs:
                raise DriveSyncError("apply_verification_failed", f"Tệp đã xóa vẫn còn: {removed}")

    def _promote(self) -> None:
        if _present(self.working_root):
            if _present(self.target):
                raise DriveSyncError("local_path_conflict", "Đích mới xuất hiện, giữ cả hai cây.")
            self._verify_current(self.working_root)
            _move_without_replace(self.working_root, self.target)
        else:
            if not _present(self.target):
                raise DriveSyncError("apply_recovery_required", "Cả đích và cây chờ nhận đều không tồn tại.")
            self._verify_current(self.target)
        self._phase("applied")

    def apply(self) -> None:
        if self.journal["phase"].startswith("rollback_"):
            self.rollback()
        if self.journal["phase"] == "rolled_back":
            raise DriveSyncError("apply_rolled_back", "Đã đưa cây cũ về đường dẫn chuẩn. Mốc mới chưa được áp dụng.")
        try:
            if self.journal["phase"] == "ready":
                self._park()
            if self.journal["phase"] == "retaining":
                self._retain()
            if self.journal["phase"] == "applying":
                self._materialize()
            if self.journal["phase"] == "verifying":
                self._promote()
            if self.journal["phase"] != "applied":
                raise DriveSyncError("apply_recovery_required", "Journal không ở pha nhận hợp lệ.")
        except (OSError, DriveSyncError):
            if _present(self.working_root) and not _present(self.target):
                self.rollback()
            raise

    def rollback(self) -> None:
        phase = self.journal["phase"]
        if phase == "rolled_back":
            return
        if phase == "rollback_restoring" and not _present(self.working_root):
            if self.journal["had_target"] and _present(self.target):
                _verify_tree(self.target, self.plan.previous, "apply_recovery_required")
                self._phase("rolled_back")
                return
        if not _present(self.working_root) or _present(self.target):
            raise DriveSyncError("apply_recovery_required", "Không thể trả cây cũ mà giữ nguyên đường dẫn xung đột.")
        if phase in ("applying", "verifying"):
            self._phase("rollback_discarding")
        elif phase not in ("rollback_discarding", "rollback_restoring"):
            self._phase("rollback_restoring")
        if self.journal["phase"] == "rollback_discarding":
            for relative, item in sorted(self.plan.changed.items(), reverse=True):
                path = checked_local_path(self.working_root, relative)
                renamed_from = self.plan.renamed_from.get(relative)
                if renamed_from:
                    saved = checked_local_path(self.retained_root, renamed_from)
                else:
                    saved = checked_local_path(self.workspace / "discarded", relative)
                if _present(path):
                    if not _matches(path, item):
                        raise DriveSyncError("apply_recovery_required", f"Tệp khi phục hồi đã bị sửa: {relative}")
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    _move_without_replace(path, saved)
            new_dirs = _directories(self.plan.current) - _directories(self.plan.previous)
            for name in sorted(new_dirs, key=lambda value: (-value.count("/"), value)):
                path = checked_local_path(self.working_root, name)
                if path.is_dir() and not any(path.iterdir()):
                    path.rmdir()
            self._phase("rollback_restoring")
        for relative, item in sorted(self.plan.retained.items()):
            saved = checked_local_path(self.retained_root, relative)
            dest = checked_local_path(self.working_root, relative)
            if _matches(saved, item):
                dest.parent.mkdir(parents=True, exist_ok=True)
                _move_without_replace(saved, dest)
            elif not _matches(dest, item):
                raise DriveSyncError("apply_recovery_required", f"Thiếu tệp cũ khi phục hồi: {relative}")
        _verify_tree(self.working_root, self.plan.previous, "apply_recovery_required")
        if self.journal["had_target"]:
            _move_without_replace(self.working_root, self.target)
        self._phase("rolled_back")
