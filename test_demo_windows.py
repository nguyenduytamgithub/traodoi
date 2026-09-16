import contextlib
import hashlib
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import traodoi_demo_windows as windows
from traodoi_demo_windows import TrialStorageError, WindowsTrialIO


class WindowsTrialIOTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "fixture-state"
        self.registry_key = rf"Software\NDT\TraoDoiDemoTests\{uuid.uuid4()}"
        self.io = WindowsTrialIO(root=self.root, registry_key=self.registry_key)

    def assertStorageCode(self, expected, operation):
        with self.assertRaises(TrialStorageError) as caught:
            operation()
        self.assertEqual(expected, caught.exception.code)

    def test_missing_file_is_not_started(self):
        self.assertIsNone(self.io.read_file())

    def test_file_access_denied_is_not_missing(self):
        with patch("pathlib.Path.open", side_effect=PermissionError(13, "denied")):
            self.assertStorageCode("file_read", self.io.read_file)

    def test_oversized_file_is_rejected(self):
        self.root.mkdir(parents=True)
        self.io.state_path.write_bytes(b"x" * (windows.MAX_BLOB_BYTES + 1))
        self.assertStorageCode("file_size", self.io.read_file)

    def test_atomic_file_write_replaces_from_same_directory(self):
        self.io.write_file(b"first")
        with patch("traodoi_demo_windows.os.replace", wraps=os.replace) as replace:
            self.io.write_file(b"second")
        self.assertEqual(b"second", self.io.read_file())
        source, destination = map(Path, replace.call_args.args)
        self.assertEqual(self.root, source.parent)
        self.assertEqual(self.io.state_path, destination)
        self.assertFalse(source.exists())

    def test_atomic_replace_failure_keeps_old_file_and_cleans_own_temp(self):
        self.io.write_file(b"old")
        with patch("traodoi_demo_windows.os.replace", side_effect=OSError("replace")):
            self.assertStorageCode("file_write", lambda: self.io.write_file(b"new"))
        self.assertEqual(b"old", self.io.read_file())
        self.assertEqual([self.io.state_path], list(self.root.iterdir()))

    def test_reparse_state_directory_is_rejected(self):
        self.root.mkdir(parents=True)
        with patch("traodoi_demo_windows._is_reparse_point", return_value=True):
            self.assertStorageCode("unsafe_path", lambda: self.io.write_file(b"data"))

    def test_existing_owned_parent_reparse_is_rejected_before_root_creation(self):
        owned_parent = self.root.parent
        with patch(
            "traodoi_demo_windows._is_reparse_point",
            side_effect=lambda path: Path(path) == owned_parent,
        ):
            self.assertStorageCode("unsafe_path", lambda: self.io.write_file(b"data"))
        self.assertFalse(self.root.exists())

    def test_reparse_state_file_is_rejected_before_read(self):
        self.root.mkdir(parents=True)
        self.io.state_path.write_bytes(b"data")
        with patch(
            "traodoi_demo_windows._is_reparse_point",
            side_effect=lambda path: Path(path) == self.io.state_path,
        ):
            self.assertStorageCode("unsafe_path", self.io.read_file)

    def test_owned_parent_reparse_is_rejected_before_file_read(self):
        self.root.mkdir(parents=True)
        self.io.state_path.write_bytes(b"data")
        with patch(
            "traodoi_demo_windows._is_reparse_point",
            side_effect=lambda path: Path(path) == self.root.parent,
        ):
            self.assertStorageCode("unsafe_path", self.io.read_file)

    def test_missing_registry_value_is_not_started(self):
        missing = FileNotFoundError(2, "missing")
        with patch("traodoi_demo_windows.winreg.OpenKey", side_effect=missing):
            self.assertIsNone(self.io.read_registry())

    def test_registry_access_denied_is_not_missing(self):
        with patch(
            "traodoi_demo_windows.winreg.OpenKey",
            side_effect=PermissionError(13, "denied"),
        ):
            self.assertStorageCode("registry_read", self.io.read_registry)

    def test_registry_wrong_type_is_rejected(self):
        key = MagicMock()
        with patch("traodoi_demo_windows.winreg.OpenKey", return_value=key), patch(
            "traodoi_demo_windows.winreg.QueryValueEx",
            return_value=("not bytes", windows.winreg.REG_SZ),
        ):
            self.assertStorageCode("registry_type", self.io.read_registry)

    def test_registry_write_uses_binary_and_64_bit_view(self):
        key = MagicMock()
        with patch("traodoi_demo_windows.winreg.CreateKeyEx", return_value=key) as create, patch(
            "traodoi_demo_windows.winreg.SetValueEx"
        ) as set_value:
            self.io.write_registry(b"payload")
        self.assertEqual(
            windows.winreg.KEY_SET_VALUE | windows.winreg.KEY_WOW64_64KEY,
            create.call_args.args[3],
        )
        self.assertEqual(
            (key.__enter__(), windows.REGISTRY_VALUE, 0, windows.winreg.REG_BINARY, b"payload"),
            set_value.call_args.args,
        )

    def test_unprotect_failure_has_stable_error_code(self):
        with patch("traodoi_demo_windows._crypt_unprotect", side_effect=OSError("bad")):
            self.assertStorageCode("dpapi_unprotect", lambda: self.io.unprotect(b"bad"))

    def test_device_digest_normalizes_machine_guid_without_exposing_it(self):
        key = MagicMock()
        raw = " {ABC-123} \n"
        expected = hashlib.sha256(b"TraoDoiDemo\0{abc-123}").hexdigest()
        with patch("traodoi_demo_windows.winreg.OpenKey", return_value=key), patch(
            "traodoi_demo_windows.winreg.QueryValueEx",
            return_value=(raw, windows.winreg.REG_SZ),
        ):
            self.assertEqual(expected, self.io.device_digest())

    def test_production_paths_ignore_environment_overrides(self):
        fixed = Path(self.temporary.name) / "known-folder"
        with patch.dict(
            os.environ,
            {"TRAODOI_HOME": "X:/attacker", "LOCALAPPDATA": "Y:/attacker"},
            clear=True,
        ), patch("traodoi_demo_windows._known_local_app_data", return_value=fixed):
            io = WindowsTrialIO()
        self.assertEqual(fixed / "NDT" / "TraoDoiDemo", io.root)
        self.assertEqual(windows.PRODUCTION_REGISTRY_KEY, io.registry_key)

    def test_awake_clock_converts_100ns_units_to_ms(self):
        with patch("traodoi_demo_windows._query_unbiased_interrupt_time", return_value=123456):
            self.assertEqual(12, self.io.awake_ms())

    def test_transaction_contention_times_out_as_busy(self):
        with patch.object(self.io, "_try_lock", return_value=(None, "contended")), patch(
            "traodoi_demo_windows.time.monotonic", side_effect=[1.0, 1.3]
        ):
            self.assertStorageCode(
                "transaction_busy",
                lambda: contextlib.ExitStack().enter_context(self.io.transaction(250)),
            )

    def test_transaction_unknown_lock_error_is_not_reported_as_busy(self):
        with patch.object(self.io, "_try_lock", return_value=(None, "unknown")):
            self.assertStorageCode(
                "transaction_lock",
                lambda: contextlib.ExitStack().enter_context(self.io.transaction(250)),
            )

    def test_lockfile_boundary_never_uses_blocking_mode(self):
        kernel = MagicMock()
        kernel.CreateFileW.return_value = 123
        kernel.LockFileEx.return_value = 1
        with patch("traodoi_demo_windows._is_reparse_point", return_value=False), patch(
            "traodoi_demo_windows._kernel32", return_value=kernel
        ):
            handle, state = self.io._try_lock(self.root / windows.TRANSACTION_FILE)
            try:
                self.assertIsNone(state)
                flags = kernel.LockFileEx.call_args.args[1]
                self.assertEqual(
                    windows._LOCKFILE_EXCLUSIVE_LOCK
                    | windows._LOCKFILE_FAIL_IMMEDIATELY,
                    flags,
                )
            finally:
                if handle is not None:
                    handle.close()

    def test_lock_failure_closes_handle_with_explicit_ctypes_signature(self):
        kernel = MagicMock()
        kernel.CreateFileW.return_value = 123
        kernel.LockFileEx.return_value = 0
        with patch("traodoi_demo_windows._is_reparse_point", return_value=False), patch(
            "traodoi_demo_windows._kernel32", return_value=kernel
        ), patch("traodoi_demo_windows.ctypes.get_last_error", return_value=33):
            handle, state = self.io._try_lock(self.root / windows.TRANSACTION_FILE)
        self.assertIsNone(handle)
        self.assertEqual("contended", state)
        self.assertEqual([windows.wintypes.HANDLE], kernel.CloseHandle.argtypes)
        self.assertIs(windows.wintypes.BOOL, kernel.CloseHandle.restype)

    def test_observe_lease_distinguishes_live_dead_and_unknown(self):
        with patch.object(self.io, "_try_lock", return_value=(None, "contended")):
            self.assertEqual("alive", self.io.observe_lease("a" * 32))
        handle = MagicMock()
        with patch.object(self.io, "_try_lock", return_value=(handle, None)):
            self.assertEqual("dead", self.io.observe_lease("b" * 32))
            handle.close.assert_called_once_with()
        with patch.object(self.io, "_try_lock", return_value=(None, "unknown")):
            self.assertEqual("unknown", self.io.observe_lease("c" * 32))

    def test_invalid_nonce_never_becomes_a_path(self):
        self.assertStorageCode("invalid_nonce", lambda: self.io.acquire_lease("../escape"))

    def test_reparse_lock_destination_is_rejected_before_open(self):
        self.root.mkdir(parents=True)
        path = self.root / windows.TRANSACTION_FILE
        path.write_bytes(b"")
        with patch(
            "traodoi_demo_windows._is_reparse_point",
            side_effect=lambda candidate: Path(candidate) == path,
        ):
            def try_lock_and_close_if_buggy():
                handle, state = self.io._try_lock(path)
                if handle is not None:
                    handle.close()
                return handle, state

            self.assertStorageCode("unsafe_path", try_lock_and_close_if_buggy)

    def test_dangling_reparse_owned_paths_are_rejected_before_io(self):
        lock_path = self.root / windows.TRANSACTION_FILE
        for destination in (self.root.parent, self.root, self.io.state_path, lock_path):
            with self.subTest(destination=destination):
                kernel = MagicMock()
                kernel.GetFileAttributesW.side_effect = lambda candidate: (
                    windows._FILE_ATTRIBUTE_REPARSE_POINT
                    if Path(candidate) == destination
                    else windows._FILE_ATTRIBUTE_NORMAL
                )
                kernel.CreateFileW.return_value = 123
                kernel.LockFileEx.return_value = 1
                with patch("pathlib.Path.exists", return_value=False), patch(
                    "traodoi_demo_windows._kernel32", return_value=kernel
                ), patch("pathlib.Path.mkdir") as mkdir, patch("pathlib.Path.open") as opened:
                    opened.return_value.__enter__.return_value.read.return_value = b"data"

                    def operation():
                        if destination == self.io.state_path:
                            return self.io.read_file()
                        if destination == lock_path:
                            handle, state = self.io._try_lock(lock_path)
                            if handle is not None:
                                handle.close()
                            return handle, state
                        return self.io._prepare_root()

                    self.assertStorageCode("unsafe_path", operation)
                    if destination != lock_path:
                        mkdir.assert_not_called()
                    opened.assert_not_called()
                    kernel.CreateFileW.assert_not_called()

    def test_reparse_attribute_errors_other_than_absence_fail_closed(self):
        for error_code in (0, 5, 32, 87, 123, 4390):
            with self.subTest(error_code=error_code):
                kernel = MagicMock()
                kernel.GetFileAttributesW.return_value = windows._INVALID_FILE_ATTRIBUTES
                with patch("pathlib.Path.exists", return_value=False), patch(
                    "traodoi_demo_windows._kernel32", return_value=kernel
                ), patch("traodoi_demo_windows.ctypes.get_last_error", return_value=error_code):
                    with self.assertRaises(OSError) as caught:
                        windows._is_reparse_point(self.io.state_path)
                self.assertEqual(error_code, caught.exception.winerror)

    def test_confirmed_absence_and_regular_paths_are_not_reparse_points(self):
        for attributes, error_code in (
            (windows._INVALID_FILE_ATTRIBUTES, 2),
            (windows._INVALID_FILE_ATTRIBUTES, 3),
            (windows._FILE_ATTRIBUTE_NORMAL, 0),
        ):
            with self.subTest(attributes=attributes, error_code=error_code):
                kernel = MagicMock()
                kernel.GetFileAttributesW.return_value = attributes
                with patch("pathlib.Path.exists", return_value=False), patch(
                    "traodoi_demo_windows._kernel32", return_value=kernel
                ), patch("traodoi_demo_windows.ctypes.get_last_error", return_value=error_code):
                    self.assertFalse(windows._is_reparse_point(self.io.state_path))


if __name__ == "__main__":
    unittest.main()
