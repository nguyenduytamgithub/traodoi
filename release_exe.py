"""Publish tested Setup files to immutable releases and one current directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from traodoi_version import VERSION, version_tuple

SETUP_NAME = "TraoDoi-Setup.exe"
RECORD_NAME = "release.json"
RELEASE_FILES = {SETUP_NAME, RECORD_NAME}


class ReleaseError(RuntimeError):
    pass


def _sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _directory(path):
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ReleaseError(f"Không dùng thư mục phát hành chuyển hướng: {path}")


def _read_release(folder):
    _directory(folder)
    try:
        if {p.name for p in folder.iterdir()} != RELEASE_FILES:
            raise ReleaseError(f"Thư mục có file thiếu hoặc ngoài quản lý; giữ nguyên: {folder}")
        if any(not (folder/name).is_file() or (folder/name).is_symlink() for name in RELEASE_FILES):
            raise ReleaseError(f"File phát hành không hợp lệ: {folder}")
        record = json.loads((folder/RECORD_NAME).read_text(encoding="utf-8"))
        version_tuple(record["version"])
        if (record["product"] != "TraoDoi" or record["sha256"] != _sha256(folder/SETUP_NAME)
                or record["size"] != (folder/SETUP_NAME).stat().st_size):
            raise ReleaseError(f"Mã kiểm tra bộ cài không khớp: {folder}")
        return record
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ReleaseError(f"Không xác minh được bản phát hành: {folder}: {exc}") from exc


def _remove_owned_stage(folder, root):
    # Only our two known files; never recursively delete a release root or user data.
    if not folder.exists():
        return
    _directory(folder)
    if not folder.resolve().is_relative_to(root) or folder.resolve() == root:
        raise ReleaseError(f"Thư mục tạm ngoài phạm vi: {folder}")
    children = list(folder.iterdir())
    if any(p.name not in RELEASE_FILES or not p.is_file() or p.is_symlink() for p in children):
        raise ReleaseError(f"Giữ thư mục có dữ liệu ngoài quản lý: {folder}")
    for child in children:
        child.unlink()
    folder.rmdir()


def _stage(setup, record, root):
    folder = Path(tempfile.mkdtemp(prefix=".publish-", dir=root))
    try:
        shutil.copy2(setup, folder/SETUP_NAME)
        (folder/RECORD_NAME).write_text(json.dumps(record, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
        if _read_release(folder) != record:
            raise ReleaseError("Bản sao bộ cài không khớp nguồn")
        return folder
    except Exception:
        _remove_owned_stage(folder, root)
        raise


def publish_release(setup, manifest, release_root):
    setup = Path(setup).resolve(strict=True)
    version = manifest["version"]
    version_tuple(version)
    if manifest.get("product") != "TraoDoi" or not manifest.get("build_id"):
        raise ReleaseError("Thiếu danh tính runtime TraoDoi")
    record = {"schema": 1, "product": "TraoDoi", "version": version,
              "build_id": manifest["build_id"], "sha256": _sha256(setup),
              "size": setup.stat().st_size, "release_date": manifest.get("release_date", ""),
              "release_notes": manifest.get("release_notes", [])}
    root = Path(release_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    lock = root/".publish.lock"
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise ReleaseError(f"Có lần phát hành đang chạy hoặc chưa hoàn tất; giữ nguyên {lock}") from exc
    try:
        current, previous, versions = root/"current", root/".current.previous", root/"versions"
        for folder in (current, previous, versions):
            _directory(folder)
        if previous.exists():
            raise ReleaseError(f"Còn bản phục hồi từ lần trước; kiểm tra trước khi phát hành: {previous}")
        if versions.exists():
            for stored in versions.iterdir():
                stored_record = _read_release(stored)
                if stored.name != stored_record['version']:
                    raise ReleaseError(f"Tên bản lưu không khớp phiên bản: {stored}")
                if (version_tuple(stored_record['version'])[0] == 0) != (version_tuple(version)[0] == 0):
                    raise ReleaseError("Khác kênh DEMO/CHÍNH THỨC với bản lưu; hãy dùng thư mục phát hành riêng")
        old = _read_release(current) if current.exists() else None
        if old and (version_tuple(old['version'])[0] == 0) != (version_tuple(version)[0] == 0):
            raise ReleaseError("Khác kênh DEMO/CHÍNH THỨC; hãy dùng thư mục phát hành riêng")
        if old and version_tuple(old["version"]) > version_tuple(version):
            raise ReleaseError(f"Không hạ bản hiện hành {old['version']} xuống {version}")
        archive = versions/version
        _directory(archive)
        archived = _read_release(archive) if archive.exists() else None
        if archived is not None and archived != record:
            raise ReleaseError(f"Phiên bản {version} đã phát hành với nội dung khác; hãy tăng số phiên bản")
        if old:
            old_archive = versions/old["version"]
            if not old_archive.exists() or _read_release(old_archive) != old:
                raise ReleaseError("Bản hiện hành chưa có bản lưu khớp; giữ nguyên để kiểm tra")
        if old == record:
            return record
        versions.mkdir(exist_ok=True)
        if archived is None:
            staged_archive = _stage(setup, record, root)
            try:
                os.replace(staged_archive, archive)
            finally:
                _remove_owned_stage(staged_archive, root)
        staged_current = _stage(archive/SETUP_NAME, record, root)
        moved_old = False
        try:
            if current.exists():
                os.replace(current, previous)
                moved_old = True
            try:
                os.replace(staged_current, current)
            except OSError:
                if moved_old:
                    os.replace(previous, current)
                raise
        finally:
            _remove_owned_stage(staged_current, root)
        if moved_old:
            try:
                _remove_owned_stage(previous, root)
            except OSError:
                # New current is verified; retain the old copy for recovery if still open.
                pass
        return record
    except OSError as exc:
        raise ReleaseError(f"Chưa hoàn tất phát hành; giữ các bản phục hồi và chạy lại khi hết khóa: {exc}") from exc
    finally:
        lock.rmdir()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--root", required=True)
    args = parser.parse_args(argv)
    import build_exe
    try:
        manifest = build_exe.verify_runtime_tree(args.runtime)
        if manifest["version"] != VERSION:
            raise ReleaseError("Runtime không thuộc phiên bản nguồn hiện tại")
        artifact = build_exe.verify_private_artifact(args.setup, args.report)
        receipt = json.loads(Path(args.setup).with_suffix(".build.json").read_text(encoding="utf-8"))
        if "source_sha" not in manifest:
            raise ReleaseError("Runtime không ghi commit nguồn; hãy dùng đúng gói vừa build")
        expected = build_exe.setup_receipt(
            artifact, manifest, _sha256(Path(args.runtime)/"runtime-manifest.json"),
            _sha256(args.report))
        if receipt != expected:
            raise ReleaseError("Biên nhận build không khớp Setup và runtime; hãy dùng đúng gói vừa build")
        record = publish_release(args.setup, manifest, args.root)
    except (ReleaseError, ValueError, OSError, build_exe.ArtifactPolicyError) as exc:
        parser.exit(1, f"[LỖI] {exc}\n")
    print(json.dumps(record, ensure_ascii=False, indent=2))
    print(f"Bộ cài hiện hành: {Path(args.root).resolve()/'current'/SETUP_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
