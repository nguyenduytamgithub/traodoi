"""Boundary tests for verified external blobs."""
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from traodoi_sync_drive import (
    DriveSyncError,
    RcloneDriveStore,
    checked_local_path,
    file_fingerprint,
    verified_drive_metadata,
    validate_path_set,
)


class DriveManifestTests(unittest.TestCase):
    def test_hashes_and_size_are_derived_from_the_same_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "data.bin"
            raw = b"drive-blob\0" * (200 * 1024)
            path.write_bytes(raw)
            self.assertEqual(file_fingerprint(path), {
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "md5": hashlib.md5(raw, usedforsecurity=False).hexdigest(),
            })

    def test_cloud_hash_fallback_never_masks_a_wrong_sha256(self):
        expected = {"size": 6, "sha256": "1" * 64, "md5": "2" * 32}
        metadata = {"ID": "object_id", "Size": 6, "Hashes": {"sha256": "1" * 64}}
        self.assertEqual(verified_drive_metadata(expected, metadata),
                         {"drive_file_id": "object_id", "verification": "sha256"})
        metadata["Hashes"] = {"md5": "2" * 32}
        self.assertEqual(verified_drive_metadata(expected, metadata),
                         {"drive_file_id": "object_id", "verification": "md5"})
        metadata["Hashes"]["sha256"] = "3" * 64
        with self.assertRaises(DriveSyncError):
            verified_drive_metadata(expected, metadata)
        metadata["Hashes"] = {}
        with self.assertRaises(DriveSyncError):
            verified_drive_metadata(expected, metadata)

    def test_cloud_metadata_requires_same_id_and_size(self):
        expected = {"size": 6, "sha256": "1" * 64, "md5": "2" * 32,
                    "drive_file_id": "original"}
        for item in (
            {"Size": 6, "Hashes": {"sha256": "1" * 64}},
            {"ID": "other", "Size": 6, "Hashes": {"sha256": "1" * 64}},
            {"ID": "original", "Size": 7, "Hashes": {"sha256": "1" * 64}},
        ):
            with self.subTest(item=item), self.assertRaises(DriveSyncError):
                verified_drive_metadata(expected, item)

    def test_unsafe_portable_names_and_namespace_collisions_are_refused(self):
        for paths in (
            ["relative/../escape"], ["D:drive.txt"], ["CON.png"],
            ["file.txt:stream"], [".GiT/config"], ["dir./inside"],
            ["É.jpg", "E\u0301.jpg"], ["Part/a", "part/b"], ["a", "a/b"],
        ):
            with self.subTest(paths=paths), self.assertRaises(DriveSyncError):
                validate_path_set(paths)
        self.assertEqual(validate_path_set(["Mẫu/Hộp.pdf", "Mẫu/Tem.png"]),
                         ["Mẫu/Hộp.pdf", "Mẫu/Tem.png"])

    def test_unsafe_prefix_cannot_read_outside_of_project(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)
            root = parent / "project"
            root.mkdir()
            outside = parent / "outside"
            outside.mkdir()
            (outside / "data.txt").write_text("fixture", encoding="utf-8")
            alias = root / "alias"
            if os.name == "nt":
                result = subprocess.run(
                    ["cmd.exe", "/d", "/c", "mklink", "/J", str(alias), str(outside)],
                    capture_output=True,
                )
                self.assertEqual(0, result.returncode, result.stderr)
                self.addCleanup(lambda: alias.rmdir() if alias.exists() else None)
            else:
                os.symlink(outside, alias, target_is_directory=True)
            with self.assertRaises(DriveSyncError):
                checked_local_path(root, "alias/data.txt")
            self.assertEqual("fixture", (outside / "data.txt").read_text(encoding="utf-8"))


class RcloneStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = temp.name
        self.root = Path(self.temp)
        config = self.root / "rclone.conf"
        config.write_text(
            "[pilot]\ntype = drive\nscope = drive.file\nclient_id = fixture\n"
            "client_secret = fixture\ntoken = {}\n", encoding="utf-8",
        )
        config.chmod(0o600)
        fake_exe = self.root / "rclone.exe"
        fake_exe.touch()
        self.store = RcloneDriveStore(fake_exe, config, "pilot", "folder_id", "tet")
        self.source = self.root / "source.bin"
        self.source.write_bytes(b"new content")
        self.expected = file_fingerprint(self.source)
        self.digest = self.expected["sha256"]
        self.shard_path = f"{self.digest[:2]}/{self.digest}"
        self.cloud = {
            "Name": self.digest, "ID": "drive_id", "Size": self.expected["size"],
            "Hashes": {"sha256": self.digest},
        }

    def test_upload_only_missing_blobs_uses_one_immutable_copy(self):
        state = {"entries": []}

        def fake_run(command, *args, **kwargs):
            if command == "lsjson":
                return json.dumps(state["entries"])
            self.assertEqual("copy", command)
            self.assertIn("--immutable", args)
            self.assertEqual("pilot:tet/objects", args[1])
            self.assertEqual(b"new content", (Path(args[0]) / self.shard_path).read_bytes())
            state["entries"] = [self.cloud]
            return ""

        with patch.object(self.store, "_run", side_effect=fake_run) as run:
            result = self.store.upload([(self.source, self.expected)], self.root)
            self.assertEqual("drive_id", result[self.digest]["drive_file_id"])
            self.assertEqual(1, sum(call.args[0] == "copy" for call in run.call_args_list))
            run.reset_mock()
            self.store.upload([(self.source, self.expected)], self.root)
            self.assertEqual(["lsjson"], [call.args[0] for call in run.call_args_list])

    def test_upload_refuses_ambiguous_existing_name(self):
        records = [self.cloud, dict(self.cloud, ID="another_object")]
        with patch.object(self.store, "_run", return_value=json.dumps(records)) as run:
            with self.assertRaises(DriveSyncError) as error:
                self.store.upload([(self.source, self.expected)], self.root)
        self.assertEqual("duplicate_drive_blob", error.exception.code)
        self.assertEqual(["lsjson"], [call.args[0] for call in run.call_args_list])

    def test_download_does_not_accept_wrong_bytes_or_refetch_verified_cache(self):
        cache = self.root / "staging"
        expected = dict(self.expected, drive_file_id="drive_id")

        def fake_run(command, *args, **kwargs):
            if command == "lsjson":
                return json.dumps([self.cloud])
            self.assertEqual("copy", command)
            file_list = Path(args[args.index("--files-from-raw") + 1])
            self.assertEqual([self.shard_path], file_list.read_text(encoding="utf-8").splitlines())
            received = Path(args[1]) / self.shard_path
            received.parent.mkdir(parents=True, exist_ok=True)
            received.write_bytes(b"bad content")
            return ""

        with patch.object(self.store, "_run", side_effect=fake_run):
            with self.assertRaises(DriveSyncError):
                self.store.download([expected], cache)
        (cache / self.shard_path).write_bytes(self.source.read_bytes())
        with patch.object(self.store, "_run") as run:
            self.assertEqual({self.digest: cache / self.shard_path},
                             self.store.download([expected], cache))
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
