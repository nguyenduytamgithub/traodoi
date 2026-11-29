"""Fault and integrity checks for same-volume document apply."""
import ctypes
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch

import traodoi_sync_apply as apply_module
from traodoi_sync_apply import DocumentApply, plan_document_delta
from traodoi_sync_drive import DriveSyncError


def entry(name, data):
    return {
        "path": name,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "md5": hashlib.md5(data, usedforsecurity=False).hexdigest(),
    }


class DocumentApplyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = temp.name
        self.base = Path(self.temp)
        self.target = self.base / "project"
        self.work = self.base / "receive"
        self.target.mkdir()
        self.work.mkdir()

    def write_target(self, name, data):
        path = self.target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return entry(name, data)

    def write_incoming(self, name, data):
        item = entry(name, data)
        path = self.work / item["sha256"]
        path.write_bytes(data)
        return item, {item["sha256"]: path}

    def test_explicit_delete_rename_and_replace_preserve_untracked(self):
        old = [
            self.write_target("A/photo.jpg", b"same"),
            self.write_target("obsolete.txt", b"gone"),
            self.write_target("price.txt", b"old"),
        ]
        self.write_target("private-note.txt", b"keep")
        price, staged = self.write_incoming("price.txt", b"new")
        incoming = [entry("B/photo.jpg", b"same"), price]
        plan = plan_document_delta(self.target, old, incoming, old[:2])
        self.assertEqual({price["sha256"]}, set(plan.required_blobs))
        operation = DocumentApply.prepare(self.target, self.work, plan, staged)
        operation.apply()
        self.assertEqual(b"same", (self.target / "B/photo.jpg").read_bytes())
        self.assertEqual(b"new", (self.target / "price.txt").read_bytes())
        self.assertEqual(b"keep", (self.target / "private-note.txt").read_bytes())
        self.assertFalse((self.target / "A").exists())
        self.assertFalse((self.target / "obsolete.txt").exists())
        self.assertEqual(b"gone", (operation.retained_root / "obsolete.txt").read_bytes())
        self.assertEqual(b"old", (operation.retained_root / "price.txt").read_bytes())

    def test_path_missing_without_tombstone_cannot_delete(self):
        old = self.write_target("old.txt", b"old")
        with self.assertRaises(DriveSyncError) as error:
            plan_document_delta(self.target, [old], [], [])
        self.assertEqual("unconfirmed_removal", error.exception.code)
        self.assertEqual(b"old", (self.target / "old.txt").read_bytes())

    def test_dirty_managed_file_fails_before_any_tree_changes(self):
        old = self.write_target("work.txt", b"old")
        self.write_target("work.txt", b"local changes")
        with self.assertRaises(DriveSyncError) as error:
            plan_document_delta(self.target, [old], [old], [])
        self.assertEqual("dirty_managed_tree", error.exception.code)
        self.assertEqual(b"local changes", (self.target / "work.txt").read_bytes())

    def test_failure_after_parking_rolls_back_original_tree(self):
        old = self.write_target("notes.txt", b"old")
        item, staged = self.write_incoming("notes.txt", b"new")
        plan = plan_document_delta(self.target, [old], [item], [])
        operation = DocumentApply.prepare(self.target, self.work, plan, staged)

        def lose_io():
            self.assertFalse(self.target.exists())
            raise OSError("fixture I/O failure")

        with patch.object(operation, "_materialize", side_effect=lose_io):
            with self.assertRaises(OSError):
                operation.apply()
        self.assertEqual(b"old", (self.target / "notes.txt").read_bytes())

    def test_recovery_after_process_exit_keeps_tree_hidden_until_verify(self):
        old = self.write_target("notes.txt", b"old")
        item, staged = self.write_incoming("notes.txt", b"new")
        plan = plan_document_delta(self.target, [old], [item], [])
        operation = DocumentApply.prepare(self.target, self.work, plan, staged)
        with patch.object(operation, "_materialize", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                operation.apply()
        self.assertFalse(self.target.exists())
        resumed = DocumentApply.load(self.target, self.work)
        resumed.apply()
        self.assertEqual(b"new", (self.target / "notes.txt").read_bytes())
        self.assertEqual(b"old", (resumed.retained_root / "notes.txt").read_bytes())

    def test_external_path_created_while_tree_hidden_is_preserved(self):
        old = self.write_target("notes.txt", b"old")
        item, staged = self.write_incoming("notes.txt", b"new")
        plan = plan_document_delta(self.target, [old], [item], [])
        operation = DocumentApply.prepare(self.target, self.work, plan, staged)
        promote = operation._promote

        def new_directory():
            self.write_target("visitor.txt", b"external")
            promote()

        with patch.object(operation, "_promote", side_effect=new_directory):
            with self.assertRaises(DriveSyncError):
                operation.apply()
        self.assertEqual(b"external", (self.target / "visitor.txt").read_bytes())
        self.assertTrue(operation.working_root.is_dir())
        self.assertEqual(b"old", (operation.retained_root / "notes.txt").read_bytes())


    @unittest.skipUnless(os.name == "nt", "NTFS share-delete behavior")
    def test_ntfs_lock_keeps_old_path_and_second_attempt_applies(self):
        old = self.write_target("photo.pdf", b"old PDF content")
        item, staged = self.write_incoming("photo.pdf", b"new PDF content")
        plan = plan_document_delta(self.target, [old], [item], [])
        operation = DocumentApply.prepare(self.target, self.work, plan, staged)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        open_file = kernel.CreateFileW
        open_file.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        open_file.restype = wintypes.HANDLE
        close_file = kernel.CloseHandle
        close_file.argtypes = [wintypes.HANDLE]
        close_file.restype = wintypes.BOOL
        handle = open_file(str(self.target / "photo.pdf"), 0x80000000, 1, None, 3, 0, None)
        self.assertNotEqual(ctypes.c_void_p(-1).value, handle)
        try:
            with self.assertRaises(OSError) as error:
                operation.apply()
            self.assertIn(error.exception.winerror, (5, 32))
            self.assertEqual(b"old PDF content", (self.target / "photo.pdf").read_bytes())
            self.assertFalse(operation.working_root.exists())
        finally:
            close_file(handle)
        operation.apply()
        self.assertEqual(b"new PDF content", (self.target / "photo.pdf").read_bytes())

    def test_crash_during_rollback_resumes_old_tree_instead_of_losing_it(self):
        old = self.write_target("notes.txt", b"old")
        item, staged = self.write_incoming("notes.txt", b"new")
        operation = DocumentApply.prepare(
            self.target, self.work, plan_document_delta(self.target, [old], [item], []), staged,
        )
        move = apply_module._move_without_replace

        def fail_promotion_and_stop_at_old_restore(source, dest):
            if source == operation.working_root:
                raise OSError("fixture final promotion failed")
            move(source, dest)
            if source == operation.retained_root / "notes.txt":
                raise KeyboardInterrupt

        with patch.object(apply_module, "_move_without_replace", side_effect=fail_promotion_and_stop_at_old_restore):
            with self.assertRaises(KeyboardInterrupt):
                operation.apply()
        self.assertFalse(self.target.exists())
        recovery = DocumentApply.load(self.target, self.work)
        recovery.rollback()
        self.assertEqual(b"old", (self.target / "notes.txt").read_bytes())

    @unittest.skipUnless(sys.platform == "darwin", "macOS open-file behavior")
    def test_mac_rejects_a_file_open_in_another_process(self):
        old = self.write_target("photo.pdf", b"old PDF")
        new, staged = self.write_incoming("photo.pdf", b"new PDF")
        operation = DocumentApply.prepare(
            self.target, self.work, plan_document_delta(self.target, [old], [new], []), staged,
        )
        with subprocess.Popen(
            [sys.executable, "-c", "import sys; h=open(sys.argv[1],'rb'); print('ready',flush=True); sys.stdin.read()",
             str(self.target / "photo.pdf")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ) as child:
            try:
                self.assertEqual("ready", child.stdout.readline().strip())
                with self.assertRaises(DriveSyncError) as error:
                    operation.apply()
                self.assertEqual("project_in_use", error.exception.code)
                self.assertEqual(b"old PDF", (self.target / "photo.pdf").read_bytes())
            finally:
                child.stdin.close()
        operation.apply()
        self.assertEqual(b"new PDF", (self.target / "photo.pdf").read_bytes())

    def test_case_only_rename_has_no_transfer_and_exact_case_at_target(self):
        old = self.write_target("Templates/Photo.JPEG", b"image")
        newer = entry("templates/photo.jpeg", b"image")
        plan = plan_document_delta(self.target, [old], [newer], [old])
        self.assertFalse(plan.required_blobs)
        operation = DocumentApply.prepare(self.target, self.work, plan, {})
        operation.apply()
        self.assertEqual(["templates"], [p.name for p in self.target.iterdir()])
        self.assertEqual(["photo.jpeg"], [p.name for p in (self.target / "templates").iterdir()])


if __name__ == "__main__":
    unittest.main()
