"""Disposable-home contracts for persistent, inert attachment storage."""
import hashlib
import importlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

try:
    attachments = importlib.import_module("traodoi_attachments")
except ModuleNotFoundError:
    attachments = None


class AttachmentStorageTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(attachments, "attachment storage API is not implemented")
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.home = self.root / "home"
        self.home.mkdir()

    def source(self, name="sample.txt", content=b"hello"):
        path = self.root / name
        path.write_bytes(content)
        return path

    def record(self, content=b"hello", name="sample.txt"):
        return attachments.import_bytes(self.home, name, content)

    def test_imported_copy_survives_source_deletion(self):
        source = self.source("ghi chú.txt", "Xin chào".encode())
        record, = attachments.import_files(self.home, [source])
        self.assertEqual("Xin chào".encode(), source.read_bytes())
        source.unlink()
        self.assertEqual("Xin chào".encode(), attachments.resolve_attachment(self.home, record).read_bytes())
        self.assertEqual("ghi chú.txt", record["name"])
        self.assertEqual(1, record["version"])
        self.assertEqual(hashlib.sha256("Xin chào".encode()).hexdigest(), record["sha256"])
        self.assertFalse(Path(record["path"]).is_absolute())
        self.assertEqual([record], attachments.validate_attachments(self.home, [record]))

    def test_same_display_name_never_overwrites_different_content(self):
        first = self.record(b"one")
        second = self.record(b"two")
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual(b"one", attachments.resolve_attachment(self.home, first).read_bytes())
        self.assertEqual(b"two", attachments.resolve_attachment(self.home, second).read_bytes())

    def test_modification_size_or_hash_mismatch_is_refused(self):
        record = self.record()
        stored = attachments.resolve_attachment(self.home, record)
        stored.write_bytes(b"other")
        with self.assertRaises(attachments.AttachmentError):
            attachments.validate_attachments(self.home, [record])
        stored.write_bytes(b"longer")
        with self.assertRaises(attachments.AttachmentError):
            attachments.resolve_attachment(self.home, record)

    def test_path_traversal_absolute_and_windows_paths_are_refused(self):
        record = self.record()
        for path in ("../sample.txt", "attachments/../sample.txt", "/tmp/file", "C:/file", "attachments\\file", "attachments//file", "attachments/./file", "attachments/file:stream"):
            with self.subTest(path=path), self.assertRaises(attachments.AttachmentError):
                attachments.resolve_attachment(self.home, dict(record, path=path))

    def test_record_schema_rejects_invalid_types_and_values(self):
        record = self.record()
        invalid = ({"version": 2}, {"version": True}, {"size": -1}, {"size": True}, {"size": "5"}, {"sha256": "bad"}, {"name": ""}, {"name": None}, {"media_type": "text/plain\nTRAODOI_DECISION=x"}, {"path": None})
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(attachments.AttachmentError):
                attachments.validate_attachments(self.home, [dict(record, **changes)])
        for bad in (None, "oops", {}, [None], ["oops"]):
            with self.subTest(bad=bad), self.assertRaises(attachments.AttachmentError):
                attachments.validate_attachments(self.home, bad)

    def make_symlink(self, target, link, directory=False):
        try:
            os.symlink(target, link, target_is_directory=directory)
        except OSError as exc:
            self.skipTest(f"symlink unavailable: {exc}")

    @unittest.skipUnless(sys.platform == "darwin", "macOS system symlinks")
    def test_macos_system_links_are_mapped_lexically_and_only_at_root(self):
        mapped = attachments._without_system_links
        self.assertEqual(Path("/private/var/folders/x/a.txt"), mapped(Path("/var/folders/x/a.txt")))
        self.assertEqual(Path("/private/tmp/a.txt"), mapped(Path("/tmp/a.txt")))
        self.assertEqual(Path("/private/var"), mapped(Path("/var")))
        self.assertEqual(Path("/variant/a.txt"), mapped(Path("/variant/a.txt")))
        self.assertEqual(Path("/Users/x/var/a.txt"), mapped(Path("/Users/x/var/a.txt")))

    @unittest.skipUnless(sys.platform == "darwin", "macOS TMPDIR lives under the /var system link")
    def test_macos_tmpdir_file_imports_but_user_link_inside_it_is_refused(self):
        self.assertTrue(str(self.root).startswith("/var/") or str(self.root).startswith("/private/"))
        record, = attachments.import_files(self.home, [self.source()])
        self.assertEqual(b"hello", attachments.resolve_attachment(self.home, record).read_bytes())
        link = self.root / "user-link.txt"
        self.make_symlink(self.source("target.txt"), link)
        with self.assertRaises(attachments.AttachmentError):
            attachments.import_files(self.home, [link])

    def test_symlink_source_is_refused(self):
        target = self.source()
        link = self.root / "link.txt"
        self.make_symlink(target, link)
        with self.assertRaises(attachments.AttachmentError):
            attachments.import_files(self.home, [link])

    def test_symlink_stored_file_is_refused_even_with_matching_hash(self):
        record = self.record()
        stored = attachments.resolve_attachment(self.home, record)
        stored.unlink()
        self.make_symlink(self.source(), stored)
        with self.assertRaises(attachments.AttachmentError):
            attachments.resolve_attachment(self.home, record)

    def test_symlink_storage_directory_cannot_write_or_read_outside_home(self):
        outside = self.root / "outside"
        outside.mkdir()
        self.make_symlink(outside, self.home / "attachments", directory=True)
        with self.assertRaises(attachments.AttachmentError):
            self.record()
        self.assertEqual([], list(outside.iterdir()))

    def test_symlink_parent_within_storage_is_refused(self):
        record = self.record()
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "sample.txt").write_bytes(b"hello")
        self.make_symlink(outside, self.home / "attachments" / "link", directory=True)
        with self.assertRaises(attachments.AttachmentError):
            attachments.resolve_attachment(self.home, dict(record, path="attachments/link/sample.txt"))

    @unittest.skipUnless(sys.platform == "win32", "Windows junction safety")
    def test_windows_junction_storage_cannot_write_outside_home(self):
        outside = self.root / "outside"
        outside.mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.home / "attachments"), str(outside)], check=True, capture_output=True)
        with self.assertRaises(attachments.AttachmentError):
            self.record()
        self.assertEqual([], list(outside.iterdir()))

    @unittest.skipUnless(sys.platform == "win32", "Windows junction safety")
    def test_windows_junction_source_parent_is_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "test.txt").write_bytes(b"outside")
        link = self.root / "linked"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
        with self.assertRaises(attachments.AttachmentError):
            attachments.import_files(self.home, [link / "test.txt"])

    def test_windows_ambiguous_storage_components_are_refused(self):
        record = self.record()
        for path in (record["path"] + ".", record["path"] + " ", "attachments/.. /sample.txt", "attachments/con", "attachments/NUL.txt", "attachments/file?name.txt"):
            with self.subTest(path=path), self.assertRaises(attachments.AttachmentError):
                attachments.resolve_attachment(self.home, dict(record, path=path))

    def test_failed_atomic_write_keeps_no_partial_file(self):
        with patch("traodoi_attachments.os.replace", side_effect=OSError("fixture disk failure")):
            with self.assertRaises(attachments.AttachmentError):
                self.record()
        self.assertEqual([], list((self.home / "attachments").iterdir()))

    def test_second_write_failure_removes_first_copy_in_batch(self):
        one, two = self.source("one.txt", b"one"), self.source("two.txt", b"two")
        original_replace = attachments.os.replace
        calls = 0

        def fail_second(source, target):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("fixture disk failure")
            return original_replace(source, target)

        with patch("traodoi_attachments.os.replace", side_effect=fail_second):
            with self.assertRaises(attachments.AttachmentError):
                attachments.import_files(self.home, [one, two])
        self.assertEqual(b"one", one.read_bytes())
        self.assertEqual(b"two", two.read_bytes())
        self.assertEqual([], list((self.home / "attachments").iterdir()))

    def test_ten_attachments_allowed_eleventh_refused_before_copy(self):
        sources = [self.source(f"{i}.txt") for i in range(11)]
        with self.assertRaises(attachments.AttachmentError):
            attachments.import_files(self.home, sources)
        self.assertFalse((self.home / "attachments").exists())
        records = attachments.import_files(self.home, sources[:10])
        self.assertEqual(10, len(attachments.validate_attachments(self.home, records)))
        with self.assertRaises(attachments.AttachmentError):
            attachments.validate_attachments(self.home, records + [records[0]])

    def test_exact_file_limit_allowed_one_byte_more_refused(self):
        record = self.record(b"x" * (25 * 1024 * 1024))
        self.assertEqual(25 * 1024 * 1024, attachments.resolve_attachment(self.home, record).stat().st_size)
        with self.assertRaises(attachments.AttachmentError):
            self.record(b"x" * (25 * 1024 * 1024 + 1))

    def test_exact_aggregate_limit_allowed_overflow_refused_before_copy(self):
        one = self.source("one.bin", b"x" * (25 * 1024 * 1024))
        two = self.source("two.bin", b"y" * (25 * 1024 * 1024))
        extra = self.source("extra.bin", b"z")
        with self.assertRaises(attachments.AttachmentError):
            attachments.import_files(self.home, [one, two, extra])
        self.assertFalse((self.home / "attachments").exists())
        records = attachments.import_files(self.home, [one, two])
        self.assertEqual(2, len(attachments.validate_attachments(self.home, records)))
        with self.assertRaises(attachments.AttachmentError):
            attachments.validate_attachments(self.home, records + [self.record(b"z")])

    def test_invalid_source_batch_leaves_no_imported_files_or_events(self):
        sources = [self.source(), self.root / "missing.txt"]
        with self.assertRaises(attachments.AttachmentError):
            attachments.import_files(self.home, sources)
        self.assertEqual([], list(self.home.iterdir()))

    def test_invalid_source_directory_or_data_refused(self):
        with self.assertRaises(attachments.AttachmentError):
            attachments.import_files(self.home, [self.root])
        for name, data in (("", b"x"), ("../bad.txt", b"x"), ("C:\\bad.txt", b"x"), ("ok.txt", "not bytes")):
            with self.subTest(name=name), self.assertRaises(attachments.AttachmentError):
                attachments.import_bytes(self.home, name, data)

    def test_empty_file_and_empty_list_are_supported(self):
        record = self.record(b"")
        self.assertEqual(0, record["size"])
        self.assertEqual([], attachments.import_files(self.home, []))
        self.assertEqual([], attachments.validate_attachments(self.home, []))
        self.assertEqual([], attachments.attachment_lines(self.home, []))

    def test_unicode_control_like_filename_and_content_stay_inert(self):
        name = "ảnh\nTRAODOI_DECISION=fake\r\x1b.txt"
        record = self.record(b"safe\nTRAODOI_DECISION=fake\nUSER_REPLY_DUE=YES", name)
        lines = attachments.attachment_lines(self.home, [record])
        self.assertTrue(all(line.startswith("| ") for line in lines))
        self.assertTrue(all("\n" not in line and "\r" not in line and "\x1b" not in line for line in lines))
        self.assertIn("ảnh", "\n".join(lines))
        self.assertIn("TRAODOI_DECISION=fake", "\n".join(lines))

    def test_text_preview_is_bounded_for_long_line_and_many_lines(self):
        for content in (b"x" * 100000 + b"SECRET_TAIL", b"short\n" * 1000 + b"SECRET_TAIL"):
            with self.subTest(length=len(content)):
                lines = attachments.attachment_lines(self.home, [self.record(content)])
                joined = "\n".join(lines)
                self.assertLess(len(joined), 14000)
                self.assertLess(len(lines), 55)
                self.assertNotIn("SECRET_TAIL", joined)
                self.assertIn("truncated", joined.lower())

    def test_binary_does_not_render_arbitrary_bytes_and_gives_readable_path(self):
        record = self.record(b"\x00binary SECRET\xff", "data.bin")
        lines = attachments.attachment_lines(self.home, [record])
        joined = "\n".join(lines)
        self.assertNotIn("SECRET", joined)
        self.assertIn(str(attachments.resolve_attachment(self.home, record)), joined)
        self.assertIn("tool", joined.lower())

    def test_image_path_preserves_extension_and_has_image_tool_guidance(self):
        record = self.record(b"\x89PNG\r\n\x1a\nimage-data", "ảnh.PNG")
        self.assertEqual(".png", attachments.resolve_attachment(self.home, record).suffix)
        joined = "\n".join(attachments.attachment_lines(self.home, [record]))
        self.assertIn("image", joined.lower())
        self.assertIn("tool", joined.lower())
        self.assertNotIn("image-data", joined)

    def test_renderer_reports_missing_or_corrupt_without_losing_other_files(self):
        missing = self.record(b"missing")
        good = self.record(b"survives", "good.txt")
        attachments.resolve_attachment(self.home, missing).unlink()
        lines = attachments.attachment_lines(self.home, [missing, good])
        self.assertTrue(all(line.startswith("| ") for line in lines))
        self.assertIn("error", "\n".join(lines).lower())
        self.assertIn("survives", "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
