"""Portable manifest and integrity checks for the r4.4 Drive transport."""
from __future__ import annotations

import configparser
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
from collections.abc import Iterable, Mapping
from pathlib import Path


_BAD_NAME = re.compile(r'[<>:"\\|?*\x00-\x1f]')
_DEVICE_NAME = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])", re.I)
_FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_MD5 = re.compile(r"[0-9a-f]{32}")
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class DriveSyncError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _portable_parts(relative: str) -> tuple[str, ...]:
    if not isinstance(relative, str):
        raise DriveSyncError("invalid_path", "Đường dẫn tài liệu phải là văn bản.")
    parts = tuple(relative.split("/"))
    for part in parts:
        stem = part.split(".", 1)[0].rstrip(" ")
        if (
            not part
            or part in (".", "..")
            or len(part.encode("utf-16-le", "surrogatepass")) > 256
            or part.endswith((" ", "."))
            or _BAD_NAME.search(part)
            or _DEVICE_NAME.fullmatch(stem)
            or part.casefold() == ".git"
            or part.casefold().startswith(".traodoi")
        ):
            raise DriveSyncError("invalid_path", f"Đường dẫn không dùng được trên cả hai máy: {relative!r}")
    return parts


def _portable_fold(part: str) -> str:
    return unicodedata.normalize("NFC", part).casefold()


def validate_path_set(paths: Iterable[str]) -> list[str]:
    names: dict[tuple[str, ...], tuple[str, ...]] = {}
    file_keys: set[tuple[str, ...]] = set()
    directory_keys: set[tuple[str, ...]] = set()
    validated: list[str] = []
    for relative in paths:
        pieces = _portable_parts(relative)
        key = tuple(map(_portable_fold, pieces))
        if key in file_keys or key in directory_keys:
            raise DriveSyncError("path_collision", f"Đường dẫn tài liệu trùng: {relative!r}")
        for count in range(1, len(pieces) + 1):
            prefix = key[:count]
            original = pieces[:count]
            if names.setdefault(prefix, original) != original or prefix in file_keys:
                raise DriveSyncError("path_collision", f"Đường dẫn trùng giữa Windows và Mac: {relative!r}")
            if count < len(pieces):
                directory_keys.add(prefix)
        file_keys.add(key)
        validated.append(relative)
    return sorted(validated)


def _is_link_or_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
    )


def checked_local_path(root: Path, relative: str) -> Path:
    """Return a portable path after checking its existing namespace for aliases."""
    pieces = _portable_parts(relative)
    current = Path(root)
    for index, component in enumerate((None, *pieces)):
        if component is not None:
            current /= component
        try:
            info = current.lstat()
        except FileNotFoundError:
            return current.joinpath(*pieces[index:])
        if _is_link_or_reparse(info):
            raise DriveSyncError("symlink_forbidden", f"Không dùng symlink hoặc junction: {current}")
        if index < len(pieces) and not stat.S_ISDIR(info.st_mode):
            raise DriveSyncError("path_collision", f"Thành phần cha không phải thư mục: {current}")
    return current


def _file_state(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def file_fingerprint(path: Path) -> dict:
    """Read both checksums in one pass and fail if the file changed while open."""
    sha256 = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)
    path = Path(path)
    before = path.lstat()
    if _is_link_or_reparse(before) or not stat.S_ISREG(before.st_mode):
        raise DriveSyncError("invalid_file", f"Đường dẫn không phải tệp thường: {path}")
    size = 0
    with path.open("rb") as stream:
        opened = _file_state(os.fstat(stream.fileno()))
        # Windows reports path ctime and handle ctime differently. Compare
        # stable identity across APIs, and detect mutations within each API.
        if opened[:-1] != _file_state(before)[:-1]:
            raise DriveSyncError("source_changed", f"Tệp đã đổi trước khi đọc: {path}")
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            sha256.update(chunk)
            md5.update(chunk)
        if _file_state(os.fstat(stream.fileno())) != opened:
            raise DriveSyncError("source_changed", f"Tệp đổi trong lúc đọc: {path}")
    if size != before.st_size or _file_state(path.lstat()) != _file_state(before):
        raise DriveSyncError("source_changed", f"Tệp đổi trong lúc băm: {path}")
    return {"size": size, "sha256": sha256.hexdigest(), "md5": md5.hexdigest()}


def validate_fingerprint(expected: Mapping) -> None:
    size, sha256, md5 = (expected.get(key) for key in ("size", "sha256", "md5"))
    if (
        type(size) is not int
        or size < 0
        or not isinstance(sha256, str)
        or not _SHA256.fullmatch(sha256)
        or not isinstance(md5, str)
        or not _MD5.fullmatch(md5)
    ):
        raise DriveSyncError("invalid_fingerprint", "Manifest thiếu kích thước, SHA-256 hoặc MD5 hợp lệ.")


def verified_drive_metadata(expected: Mapping, metadata: Mapping) -> dict:
    """Check bytes by Drive metadata. Only an absent SHA-256 permits MD5."""
    validate_fingerprint(expected)
    file_id = metadata.get("ID")
    expected_id = expected.get("drive_file_id")
    if (
        not isinstance(file_id, str)
        or not _FILE_ID.fullmatch(file_id)
        or (expected_id is not None and expected_id != file_id)
        or type(metadata.get("Size")) is not int
        or metadata["Size"] != expected["size"]
        or metadata.get("IsDir")
    ):
        raise DriveSyncError("drive_identity_mismatch", "ID, loại hoặc kích thước đối tượng Drive sai.")
    hashes = metadata.get("Hashes")
    if not isinstance(hashes, dict):
        raise DriveSyncError("drive_checksum_missing", "Drive không trả checksum cho đối tượng.")
    for kind in ("sha256", "md5"):
        checksum = hashes.get(kind)
        if checksum is None or checksum == "":
            continue
        if not isinstance(checksum, str) or checksum.lower() != expected[kind]:
            raise DriveSyncError("drive_checksum_mismatch", f"Checksum {kind} trên Drive khác manifest.")
        return {"drive_file_id": file_id, "verification": kind}
    raise DriveSyncError("drive_checksum_missing", "Drive thiếu cả SHA-256 và MD5.")


def blob_relative_path(fingerprint: Mapping) -> str:
    validate_fingerprint(fingerprint)
    digest = fingerprint["sha256"]
    return f"{digest[:2]}/{digest}"



class RcloneDriveStore:
    """Use a local credential file and one private, pinned Drive folder."""

    def __init__(
        self,
        executable: Path,
        config: Path,
        remote: str,
        folder_id: str,
        project_id: str,
        *,
        prefix: str | None = None,
    ):
        self.executable = Path(executable)
        self.config = Path(config)
        if not self.executable.is_absolute() or not self.executable.is_file():
            raise DriveSyncError("rclone_missing", "Chưa cài rclone tại đường dẫn đã cấu hình.")
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", remote)
            or not _FILE_ID.fullmatch(folder_id)
            or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", project_id)
        ):
            raise DriveSyncError("invalid_drive_config", "Tên remote, project hoặc ID thư mục Drive sai.")
        try:
            info = self.config.lstat()
            if (
                not self.config.is_absolute()
                or _is_link_or_reparse(info)
                or not stat.S_ISREG(info.st_mode)
                or (os.name != "nt" and info.st_mode & 0o077)
            ):
                raise ValueError("Config is not private")
            sections = configparser.ConfigParser(interpolation=None)
            with self.config.open(encoding="utf-8") as file:
                sections.read_file(file)
            account = sections[remote]
            if (
                account.get("type") != "drive"
                or account.get("scope") != "drive.file"
                or not all(account.get(field) for field in ("client_id", "client_secret", "token"))
            ):
                raise ValueError("Incomplete account")
        except (OSError, ValueError, configparser.Error, KeyError):
            raise DriveSyncError(
                "invalid_drive_config", "Cần cấu hình rclone cục bộ đã cấp quyền drive.file.",
            ) from None
        self.folder_id = folder_id
        self.prefix = prefix if prefix is not None else f"{project_id}/objects"
        _portable_parts(self.prefix)
        self.objects = f"{remote}:{self.prefix}"

    def locator(self, entry: Mapping, observed: Mapping) -> dict:
        return {
            **{key: entry[key] for key in ("size", "sha256", "md5")},
            "drive_file_id": observed["drive_file_id"],
            "verify_kind": "sha256" if observed["verification"] == "sha256" else "md5_only",
            "remote_path": f"{self.prefix}/{blob_relative_path(entry)}",
        }

    def require_locator(self, entry: Mapping) -> None:
        if (
            entry.get("remote_path") != f"{self.prefix}/{blob_relative_path(entry)}"
            or not isinstance(entry.get("drive_file_id"), str)
            or not _FILE_ID.fullmatch(entry["drive_file_id"])
            or entry.get("verify_kind") not in ("sha256", "md5_only")
        ):
            raise DriveSyncError("invalid_drive_locator", "Locator không thuộc đường dẫn hash đã ghim.")

    def _run(self, command: str, *args: str, missing_directory_ok: bool = False) -> str:
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("RCLONE_")}
        try:
            run = subprocess.run(
                [
                    str(self.executable), command, *map(str, args),
                    "--config", str(self.config),
                    "--drive-root-folder-id", self.folder_id,
                    "--drive-skip-shortcuts",
                    "--tpslimit", "4", "--tpslimit-burst", "4",
                    "--transfers", "4", "--checkers", "4",
                ],
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                encoding="utf-8", errors="replace", env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise DriveSyncError("rclone_unavailable", "Không chạy được bản rclone đã cấu hình.") from exc
        if missing_directory_ok and run.returncode == 3:
            return "[]"
        if run.returncode:
            raise DriveSyncError(
                "rclone_failed", f"rclone {command} dừng với mã {run.returncode}. Kiểm quyền, mạng và quota Drive.",
            )
        return run.stdout

    def _metadata(
        self, expected: Mapping[str, Mapping], *, allow_missing: bool = False,
    ) -> dict[str, dict]:
        checked = {}
        for shard in sorted({digest[:2] for digest in expected}):
            output = self._run(
                "lsjson", f"{self.objects}/{shard}", "--files-only", "--hash",
                missing_directory_ok=allow_missing,
            )
            try:
                entries = json.loads(output)
                if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
                    raise ValueError("Expected a list of objects")
            except ValueError:
                raise DriveSyncError("invalid_drive_metadata", "rclone trả metadata không hợp lệ.") from None
            for item in entries:
                digest = item.get("Name")
                if not isinstance(digest, str) or digest[:2] != shard or digest not in expected:
                    continue
                if digest in checked:
                    raise DriveSyncError("duplicate_drive_blob", f"Trùng tên đối tượng Drive: {digest}")
                checked[digest] = verified_drive_metadata(expected[digest], item)
        if not allow_missing and checked.keys() != expected.keys():
            raise DriveSyncError("blob_missing", "Drive chưa có đủ đối tượng theo manifest.")
        return checked

    def upload(
        self,
        files: Iterable[tuple[Path, Mapping]],
        workspace: Path,
        *,
        check_writable=None,
    ) -> dict[str, dict]:
        """Reuse verified objects. Transfer only missing blobs in one immutable batch."""
        sources: dict[str, Path] = {}
        expected: dict[str, Mapping] = {}
        for source, entry in files:
            validate_fingerprint(entry)
            digest = entry["sha256"]
            if digest in expected and any(entry[key] != expected[digest][key] for key in ("size", "md5")):
                raise DriveSyncError("invalid_fingerprint", "Hai tệp cùng SHA-256 có kích thước hoặc MD5 khác.")
            sources.setdefault(digest, Path(source))
            expected.setdefault(digest, entry)
        present = self._metadata(expected, allow_missing=True)
        missing = expected.keys() - present.keys()
        if not missing:
            return present

        with tempfile.TemporaryDirectory(prefix="drive-upload-", dir=workspace) as tmp:
            stage = Path(tmp)
            for digest in sorted(missing):
                source = sources[digest]
                info = source.lstat()
                if _is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode):
                    raise DriveSyncError("invalid_file", f"Nguồn gửi không phải tệp thường: {source}")
                if info.st_size != expected[digest]["size"]:
                    raise DriveSyncError("source_changed", f"Kích thước nguồn đã đổi: {source}")
                dest = stage / blob_relative_path(expected[digest])
                dest.parent.mkdir(exist_ok=True)
                try:
                    os.link(source, dest)
                except OSError:
                    if shutil.disk_usage(stage).free < info.st_size:
                        raise DriveSyncError("disk_full", "Không đủ chỗ cho lô upload cục bộ.") from None
                    shutil.copy2(source, dest, follow_symlinks=False)
                    if file_fingerprint(dest)["sha256"] != digest:
                        raise DriveSyncError("source_changed", f"Nguồn đổi trong khi tạo lô gửi: {source}")
            if check_writable is not None:
                check_writable()
            self._run("copy", str(stage), self.objects, "--immutable", "--checksum")
        # Recheck even the reused objects with pinned IDs. An exit code does not
        # establish which bytes and which file IDs now belong to the checkpoint.
        pinned = {digest: dict(entry, **present.get(digest, {})) for digest, entry in expected.items()}
        return self._metadata(pinned)

    def download(
        self,
        entries: Iterable[Mapping],
        cache: Path,
        *,
        reserve_bytes: int = 0,
    ) -> dict[str, Path]:
        """Retrieve missing blobs, retaining and re-verifying safely reusable bytes."""
        cache = Path(cache)
        cache.mkdir(parents=True, exist_ok=True)
        paths: dict[str, Path] = {}
        needed: dict[str, Mapping] = {}
        seen: dict[str, Mapping] = {}
        for entry in entries:
            name = blob_relative_path(entry)
            digest = entry["sha256"]
            file_id = entry.get("drive_file_id")
            if (
                not isinstance(file_id, str)
                or not _FILE_ID.fullmatch(file_id)
                or (
                    digest in seen
                    and any(entry[key] != seen[digest][key] for key in ("drive_file_id", "size", "md5"))
                )
            ):
                raise DriveSyncError("invalid_fingerprint", "Định danh đối tượng nhận thiếu hoặc mâu thuẫn.")
            if digest in seen:
                continue
            seen[digest] = entry
            paths[digest] = checked_local_path(cache, name)
            if not self._verified_local(paths[digest], entry):
                needed[digest] = entry
        if not needed:
            return paths

        if shutil.disk_usage(cache).free < sum(row["size"] for row in needed.values()) + reserve_bytes:
            raise DriveSyncError("disk_full", "Không đủ chỗ để tải các tệp còn thiếu.")
        self._metadata(needed)
        with tempfile.TemporaryDirectory(prefix="drive-download-", dir=cache) as tmp:
            list_path = Path(tmp) / "paths.txt"
            list_path.write_text(
                "".join(f"{blob_relative_path(row)}\n" for row in needed.values()), encoding="utf-8",
            )
            self._run(
                "copy", self.objects, str(cache),
                "--files-from-raw", str(list_path), "--ignore-times",
            )
        for digest, entry in needed.items():
            path = checked_local_path(cache, blob_relative_path(entry))
            if not self._verified_local(path, entry):
                raise DriveSyncError("blob_hash_mismatch", f"Tệp tải về không khớp SHA-256: {digest}")
        return paths

    @staticmethod
    def _verified_local(path: Path, entry: Mapping) -> bool:
        try:
            fingerprint = file_fingerprint(path)
        except FileNotFoundError:
            return False
        return fingerprint["size"] == entry["size"] and fingerprint["sha256"] == entry["sha256"]
