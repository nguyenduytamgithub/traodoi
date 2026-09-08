"""Adapter contract tests. Native tests use only fresh, guarded acceptance leaves."""
from contextlib import contextmanager, nullcontext
import importlib
import importlib.util
import os
from pathlib import Path
import threading
import unittest
from unittest import mock
import uuid


ROOT = "C:\\ProgramData\\TraoDoi-Acceptance-" + "a" * 32


class FakeBackend:
    def __init__(self):
        self.calls = []
        self.shared = None
        self.mirror = None
        self.failures = {}
        self.replace_readback = None
        self.clock = 1234
        self.uuid = "00000000-0000-0000-0000-000000000000"
        self.machine_guid = None

    def call(self, name, *args):
        self.calls.append((name, *args))
        if name in self.failures:
            raise self.failures[name]

    @contextmanager
    def transaction_lock(self, paths, timeout):
        self.call("lock", paths, timeout)
        try:
            yield
        finally:
            self.call("unlock")

    def read_shared(self, paths, limit):
        self.call("read_shared", paths, limit)
        return self.shared

    def read_mirror(self, paths, limit):
        self.call("read_mirror", paths, limit)
        return self.mirror

    def write_shared_atomic(self, paths, data):
        self.call("write_shared_atomic", paths, data)
        self.shared = data if self.replace_readback is None else self.replace_readback

    def write_mirror(self, paths, data):
        self.call("write_mirror", paths, data)
        self.mirror = (data, 3)

    def flush_mirror(self, paths):
        self.call("flush_mirror", paths)

    def protect(self, data):
        self.call("protect", data)
        return b"protected:" + data

    def unprotect(self, data):
        self.call("unprotect", data)
        return data.removeprefix(b"protected:")

    def awake_ms(self):
        self.call("awake_ms")
        return self.clock

    def smbios_uuid(self):
        self.call("smbios_uuid")
        return self.uuid

    def machine_guid_value(self):
        self.call("machine_guid")
        return self.machine_guid


class WindowsAdapterContractTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("traodoi_windows"),
                             "B1 needs a policy-free Windows I/O adapter")
        self.w = importlib.import_module("traodoi_windows")
        self.backend = FakeBackend()
        self.adapter = self.w.fixture_factory(ROOT, backend=self.backend)

    def test_fixture_constructor_has_no_io_and_fixed_technical_names(self):
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(str(self.adapter.paths.shared), ROOT + "\\usage-state.bin")
        self.assertEqual(str(self.adapter.paths.lock), ROOT + "\\usage-state.lock")
        self.assertEqual(self.adapter.paths.mirror_key,
                         "Software\\NDT\\TraoDoi-Acceptance-" + "a" * 32)
        self.assertEqual(self.w.MIRROR_KEY, "Software\\NDT\\TraoDoi")
        self.assertEqual(self.w.MIRROR_VALUE, "UsageState")
        self.assertEqual(self.w.SHARED_RELATIVE, "NDT\\TraoDoi\\usage-state.bin")

    def test_native_constructor_and_module_body_do_not_invoke_os_bindings(self):
        # Loading definitions and choosing fixture paths must be harmless on startup.
        with mock.patch.object(self.w.ctypes, "WinDLL", create=True, side_effect=AssertionError("native call")), \
                mock.patch.object(self.w.subprocess, "run", side_effect=AssertionError("process")), \
                mock.patch("builtins.open", side_effect=AssertionError("file open")):
            module = importlib.reload(self.w)
            module.fixture_factory(ROOT)

    def test_storage_paths_cannot_mix_fixture_and_production_registry(self):
        with self.assertRaises(self.w.PathRejectedError):
            self.w.StoragePaths(ROOT, self.w.MIRROR_KEY, True)
        with self.assertRaises(self.w.PathRejectedError):
            self.w.WindowsIOAdapter({"root": ROOT})

    def test_fixture_rejects_other_paths_before_io(self):
        for path in ("C:\\ProgramData\\NDT\\TraoDoi", ROOT + "\\child", ROOT + "\\..",
                     ROOT + ":stream", ROOT + " ", ROOT.replace("C:", "D:"),
                     "\\\\server\\ProgramData\\" + ROOT.split("\\")[-1],
                     "relative", ROOT.replace("a" * 32, "A" * 32)):
            with self.subTest(path=path), self.assertRaises(self.w.PathRejectedError):
                self.w.fixture_factory(path, backend=self.backend)
        self.assertEqual(self.backend.calls, [])

    def test_storage_requires_transaction_on_current_thread(self):
        operations = (self.adapter.read_shared, self.adapter.read_mirror,
                      lambda: self.adapter.write_shared_atomic(b"x"),
                      lambda: self.adapter.write_mirror(b"x"), self.adapter.flush_mirror)
        for operation in operations:
            with self.assertRaises(self.w.TransactionError):
                operation()
        self.assertEqual(self.backend.calls, [])
        errors = []
        with self.adapter.transaction_lock():
            worker = threading.Thread(target=lambda: self._capture(self.adapter.read_shared, errors))
            worker.start()
            worker.join()
        self.assertIsInstance(errors[0], self.w.TransactionError)

    @staticmethod
    def _capture(operation, errors):
        try:
            operation()
        except Exception as error:
            errors.append(error)

    def test_nested_transaction_and_invalid_timeout_rejected(self):
        for timeout in (True, 0, -1, 31, float("nan"), "5"):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                with self.adapter.transaction_lock(timeout=timeout):
                    pass
        with self.adapter.transaction_lock():
            with self.assertRaises(self.w.TransactionError):
                with self.adapter.transaction_lock():
                    pass
        self.assertEqual([c[0] for c in self.backend.calls], ["lock", "unlock"])

    def test_exception_releases_transaction_without_hiding_error(self):
        with self.assertRaisesRegex(RuntimeError, "caller"):
            with self.adapter.transaction_lock():
                raise RuntimeError("caller")
        with self.assertRaises(self.w.TransactionError):
            self.adapter.read_shared()
        self.assertEqual(self.backend.calls[-1], ("unlock",))

    def test_only_missing_is_none_and_empty_bytes_remain_evidence(self):
        with self.adapter.transaction_lock():
            self.assertIsNone(self.adapter.read_shared())
            self.assertIsNone(self.adapter.read_mirror())
            self.backend.shared, self.backend.mirror = b"", (b"", 3)
            self.assertEqual(self.adapter.read_shared(), b"")
            self.assertEqual(self.adapter.read_mirror(), b"")
            for name in ("read_shared", "read_mirror"):
                for error in (PermissionError(13, "denied"), OSError(5, "I/O")):
                    self.backend.failures[name] = error
                    with self.subTest(name=name, error=error), self.assertRaises(self.w.StorageReadError):
                        getattr(self.adapter, name)()
                del self.backend.failures[name]

    def test_registry_type_and_oversized_or_nonbytes_reads_fail_closed(self):
        with self.adapter.transaction_lock():
            self.backend.mirror = ("text", 1)
            with self.assertRaises(self.w.RegistryTypeError):
                self.adapter.read_mirror()
            for data in (False, bytearray(b"x"), "", b"x" * (self.w.MAX_BLOB_BYTES + 1)):
                self.backend.shared = data
                self.backend.mirror = (data, 3)
                for operation in (self.adapter.read_shared, self.adapter.read_mirror):
                    with self.subTest(data=type(data)), self.assertRaises(self.w.PayloadError):
                        operation()

    def test_writes_reject_nonbytes_or_oversize_before_backend_write(self):
        with self.adapter.transaction_lock():
            for data in (None, False, "x", bytearray(b"x"), b"x" * (self.w.MAX_BLOB_BYTES + 1)):
                for operation in (self.adapter.write_shared_atomic, self.adapter.write_mirror):
                    with self.subTest(data=type(data)), self.assertRaises(self.w.PayloadError):
                        operation(data)
        self.assertEqual([c[0] for c in self.backend.calls], ["lock", "unlock"])

    def test_writes_read_back_exact_bytes_and_do_not_flush_by_default(self):
        with self.adapter.transaction_lock():
            self.assertEqual(self.adapter.write_shared_atomic(b"receipt"), b"receipt")
            self.assertEqual(self.adapter.write_mirror(b"receipt"), b"receipt")
        self.assertEqual([c[0] for c in self.backend.calls],
                         ["lock", "write_shared_atomic", "read_shared", "write_mirror", "read_mirror", "unlock"])

    def test_shared_readback_mismatch_or_error_is_uncertain_not_retried(self):
        with self.adapter.transaction_lock():
            self.backend.replace_readback = b"other"
            with self.assertRaises(self.w.CommitUncertainError) as raised:
                self.adapter.write_shared_atomic(b"receipt")
            self.assertEqual((raised.exception.store, raised.exception.stage), ("shared", "readback"))
            self.backend.failures["read_shared"] = PermissionError("denied after replace")
            with self.assertRaises(self.w.CommitUncertainError):
                self.adapter.write_shared_atomic(b"receipt")
        self.assertEqual(sum(c[0] == "write_shared_atomic" for c in self.backend.calls), 2)

    def test_possible_write_failure_and_flush_failure_are_uncertain(self):
        with self.adapter.transaction_lock():
            for name, operation in (("write_shared_atomic", self.adapter.write_shared_atomic),
                                    ("write_mirror", self.adapter.write_mirror)):
                self.backend.failures[name] = OSError("response lost")
                with self.assertRaises(self.w.CommitUncertainError):
                    operation(b"receipt")
                del self.backend.failures[name]
            self.backend.failures["flush_mirror"] = OSError("flush failed")
            with self.assertRaises(self.w.CommitUncertainError) as raised:
                self.adapter.write_mirror(b"receipt", flush=True)
            self.assertEqual(raised.exception.stage, "flush")
            self.assertEqual(self.backend.mirror, (b"receipt", 3))

    def test_known_precommit_failure_preserves_class_and_does_not_readback(self):
        self.backend.failures["write_shared_atomic"] = self.w.StorageWriteError("before replace")
        with self.adapter.transaction_lock():
            with self.assertRaises(self.w.StorageWriteError):
                self.adapter.write_shared_atomic(b"new")
        self.assertFalse(any(c[0] == "read_shared" for c in self.backend.calls))

    def test_mirror_readback_failure_keeps_shared_receipt_and_marks_uncertain(self):
        with self.adapter.transaction_lock():
            self.adapter.write_shared_atomic(b"new receipt")
            self.backend.failures["read_mirror"] = PermissionError("readback lost")
            with self.assertRaises(self.w.CommitUncertainError) as raised:
                self.adapter.write_mirror(b"new receipt")
            self.assertEqual((raised.exception.store, raised.exception.stage), ("mirror", "readback"))
            self.assertEqual(self.adapter.read_shared(), b"new receipt")
            self.assertEqual(self.backend.mirror, (b"new receipt", 3))

    def test_native_registry_read_classifies_missing_denied_and_io_errors(self):
        if os.name != "nt":
            self.skipTest("winreg module")
        import winreg
        native = self.w.NativeWindowsBackend()
        with mock.patch.object(winreg, "OpenKey", side_effect=FileNotFoundError(2, "missing")):
            self.assertIsNone(native.read_mirror(self.adapter.paths, 100))
            self.assertIsNone(native.machine_guid_value())
        for error in (PermissionError(13, "denied"), OSError(5, "I/O")):
            with mock.patch.object(winreg, "OpenKey", side_effect=error):
                with self.assertRaises(OSError):
                    native.read_mirror(self.adapter.paths, 100)
                with self.assertRaises(OSError):
                    native.machine_guid_value()

    def test_native_smbios_query_has_fixed_absolute_executable_and_timeout(self):
        native = self.w.NativeWindowsBackend()
        completed = type("Result", (), {"stdout": b'{"value":"00000000-0000-0000-0000-000000000000"}'})()
        with mock.patch.object(native, "_system_directory", return_value=Path("C:/Windows/System32")), \
                mock.patch.object(self.w.subprocess, "run", return_value=completed) as run:
            self.assertEqual(native.smbios_uuid(), "00000000-0000-0000-0000-000000000000")
        self.assertEqual(str(run.call_args.args[0][0]).replace("/", "\\"),
                         "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe")
        self.assertEqual(run.call_args.kwargs["timeout"], 5)
        self.assertNotIn("shell", run.call_args.kwargs)

    def test_native_smbios_preserves_null_and_empty_and_rejects_malformed_evidence(self):
        native = self.w.NativeWindowsBackend()
        for raw, expected in ((b'{"value":null}', None), (b'{"value":""}', "")):
            completed = type("Result", (), {"stdout": raw})()
            with mock.patch.object(native, "_system_directory", return_value=Path("C:/Windows/System32")), \
                    mock.patch.object(self.w.subprocess, "run", return_value=completed):
                self.assertEqual(native.smbios_uuid(), expected)
        for raw in (b"", b"{}", b'{"value":false}', b'{"value":0}', b'{"value":null,"extra":1}',
                    b'{"value":null,"value":"duplicate"}', b"x" * 1025):
            completed = type("Result", (), {"stdout": raw})()
            with mock.patch.object(native, "_system_directory", return_value=Path("C:/Windows/System32")), \
                    mock.patch.object(self.w.subprocess, "run", return_value=completed), \
                    self.assertRaises(self.w.IdentityReadError):
                native.smbios_uuid()

    def test_native_shared_read_classifies_missing_denied_and_io_errors(self):
        native = self.w.NativeWindowsBackend()
        with mock.patch("builtins.open", side_effect=FileNotFoundError(2, "missing")), \
                mock.patch.object(self.w.Path, "lstat", side_effect=FileNotFoundError(2, "absent path")):
            self.assertIsNone(native.read_shared(self.adapter.paths, 100))
        for error in (PermissionError(13, "denied"), OSError(5, "I/O")):
            with mock.patch("builtins.open", side_effect=error), self.assertRaises(OSError):
                native.read_shared(self.adapter.paths, 100)

    def test_unopenable_existing_shared_path_is_not_missing_or_replaced(self):
        native = self.w.NativeWindowsBackend()
        # A dangling reparse point makes open raise ENOENT while lstat still sees
        # its directory entry. Recovery must preserve that invalid entry.
        with mock.patch("builtins.open", side_effect=FileNotFoundError(2, "dangling target")), \
                mock.patch.object(self.w.Path, "lstat", return_value=object()), \
                mock.patch.object(self.w.os, "replace") as replace:
            with self.assertRaises(self.w.PathRejectedError):
                native.read_shared(self.adapter.paths, 100)
            with self.assertRaises(self.w.StorageWriteError):
                native.write_shared_atomic(self.adapter.paths, b"recovery")
            replace.assert_not_called()

    def test_missing_open_with_denied_path_inspection_is_not_missing(self):
        native = self.w.NativeWindowsBackend()
        with mock.patch("builtins.open", side_effect=FileNotFoundError(2, "missing target")), \
                mock.patch.object(self.w.Path, "lstat", side_effect=PermissionError(13, "cannot inspect")), \
                self.assertRaises(PermissionError):
            native.read_shared(self.adapter.paths, 100)

    @unittest.skipUnless(os.name == "nt", "Windows lock backend")
    def test_existing_redirected_or_hardlinked_lock_rejected_before_create_open(self):
        native = self.w.NativeWindowsBackend()
        for attributes, links in ((0x400, 1), (0, 2)):
            entry = type("FileInfo", (), {"st_mode": 0o100600,
                                         "st_file_attributes": attributes, "st_nlink": links})()
            with mock.patch.object(native, "_pin_directory", return_value=nullcontext()), \
                    mock.patch.object(native, "_create_leaf"), \
                    mock.patch.object(self.w.Path, "lstat", return_value=entry), \
                    mock.patch("builtins.open", side_effect=AssertionError("create-capable open reached")) as opened:
                with self.assertRaises(self.w.PathRejectedError):
                    with native.transaction_lock(self.adapter.paths, 0.1):
                        self.fail("invalid lock admitted")
                opened.assert_not_called()

    def test_explicit_flush_and_flush_argument_are_strict(self):
        with self.adapter.transaction_lock():
            with self.assertRaises(TypeError):
                self.adapter.write_mirror(b"x", flush=1)
            self.adapter.write_mirror(b"receipt", flush=True)
            self.adapter.flush_mirror()
        self.assertEqual([c[0] for c in self.backend.calls],
                         ["lock", "write_mirror", "read_mirror", "flush_mirror", "flush_mirror", "unlock"])

    def test_dpapi_errors_and_payloads_are_typed_without_scope_option(self):
        self.assertEqual(self.adapter.unprotect(self.adapter.protect(b"plain")), b"plain")
        for operation in (self.adapter.protect, self.adapter.unprotect):
            for value in (b"", None, "x", b"x" * (self.w.MAX_BLOB_BYTES + 1)):
                with self.assertRaises(self.w.PayloadError):
                    operation(value)
        self.backend.failures["unprotect"] = OSError("invalid protected blob")
        with self.assertRaises(self.w.CryptoError):
            self.adapter.unprotect(b"invalid")

    def test_unbiased_clock_rejects_invalid_api_values_and_has_no_identity_io(self):
        self.assertEqual(self.adapter.awake_ms(), 1234)
        for value in (True, -1, 1.2, None):
            self.backend.clock = value
            with self.assertRaises(self.w.ClockError):
                self.adapter.awake_ms()
        self.backend.failures["awake_ms"] = OSError("clock failed")
        with self.assertRaises(self.w.ClockError):
            self.adapter.awake_ms()
        self.assertTrue(all(c[0] == "awake_ms" for c in self.backend.calls))

    def test_startup_identity_is_cached_independent_and_does_not_select_fallback(self):
        first = self.adapter.startup_identity()
        self.assertEqual(first.smbios_uuid.value, self.backend.uuid)
        self.assertIsNone(first.smbios_uuid.error)
        self.assertIsNone(first.machine_guid.value)
        self.assertIsNone(first.machine_guid.error)
        self.assertIs(self.adapter.startup_identity(), first)
        self.assertEqual([c[0] for c in self.backend.calls], ["smbios_uuid", "machine_guid"])

    def test_identity_denial_timeout_and_wrong_type_remain_errors_and_are_cached(self):
        for failure in (PermissionError("denied"), TimeoutError("timeout")):
            backend = FakeBackend()
            backend.failures["smbios_uuid"] = failure
            backend.machine_guid = "independent"
            adapter = self.w.fixture_factory(ROOT, backend=backend)
            observed = adapter.startup_identity()
            self.assertIsInstance(observed.smbios_uuid.error, self.w.IdentityReadError)
            self.assertIsNone(observed.smbios_uuid.value)
            self.assertEqual(observed.machine_guid.value, "independent")
            self.assertIs(adapter.startup_identity(), observed)
        self.backend.machine_guid = False
        self.assertIsInstance(self.adapter.startup_identity().machine_guid.error, self.w.IdentityReadError)


@unittest.skipUnless(os.name == "nt", "Windows fixture APIs only")
class WindowsAdapterNativeFixtureTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("traodoi_windows"))
        self.w = importlib.import_module("traodoi_windows")
        self.root = Path("C:/ProgramData") / ("TraoDoi-Acceptance-" + uuid.uuid4().hex)
        self.adapter = self.w.fixture_factory(str(self.root))
        self.addCleanup(self.cleanup_fixture)

    def cleanup_fixture(self):
        # No recursive cleanup or production key. Only exact files created by these tests.
        import winreg
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, self.adapter.paths.mirror_key)
        except FileNotFoundError:
            pass
        if self.root.exists():
            for path in (self.adapter.paths.shared, self.adapter.paths.lock):
                Path(path).unlink(missing_ok=True)
            self.root.rmdir()

    def test_machine_dpapi_roundtrip_invalid_ciphertext_and_unbiased_clock(self):
        payload = b"acceptance-only DPAPI bytes"
        protected = self.adapter.protect(payload)
        self.assertNotEqual(protected, payload)
        self.assertEqual(self.adapter.unprotect(protected), payload)
        with self.assertRaises(self.w.CryptoError):
            self.adapter.unprotect(b"invalid ciphertext")
        before = self.adapter.awake_ms()
        self.assertGreaterEqual(self.adapter.awake_ms(), before)

    def test_atomic_shared_mirror_and_stable_lock_only_in_fresh_fixture(self):
        with self.adapter.transaction_lock():
            self.assertIsNone(self.adapter.read_shared())
            self.assertIsNone(self.adapter.read_mirror())
            lock_identity = Path(self.adapter.paths.lock).stat().st_ino
            self.adapter.write_shared_atomic(b"first")
            self.adapter.write_mirror(b"first")
            self.adapter.write_shared_atomic(b"second")
            self.assertEqual(Path(self.adapter.paths.lock).stat().st_ino, lock_identity)
            self.assertEqual(self.adapter.read_shared(), b"second")
            self.assertEqual(self.adapter.read_mirror(), b"first")
        with self.adapter.transaction_lock():
            self.assertEqual(self.adapter.read_shared(), b"second")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["usage-state.bin", "usage-state.lock"])

    def test_second_adapter_lock_times_out_then_recovers(self):
        other = self.w.fixture_factory(str(self.root))
        with self.adapter.transaction_lock():
            with self.assertRaises(self.w.LockTimeoutError):
                with other.transaction_lock(timeout=0.05):
                    self.fail("contending adapter acquired the same file lock")
        with other.transaction_lock(timeout=0.05):
            self.assertIsNone(other.read_shared())

    def test_failed_replace_keeps_old_bytes_and_cleans_owned_temporary(self):
        with self.adapter.transaction_lock():
            self.adapter.write_shared_atomic(b"old")
            with mock.patch.object(self.w.os, "replace", side_effect=PermissionError("fixture injection")):
                with self.assertRaises(self.w.CommitUncertainError):
                    self.adapter.write_shared_atomic(b"new")
            self.assertEqual(self.adapter.read_shared(), b"old")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["usage-state.bin", "usage-state.lock"])

    def test_failed_fsync_does_not_attempt_replace_or_change_old_bytes(self):
        with self.adapter.transaction_lock():
            self.adapter.write_shared_atomic(b"old")
            with mock.patch.object(self.w.os, "fsync", side_effect=OSError("fixture injection")), \
                    mock.patch.object(self.w.os, "replace") as replace:
                with self.assertRaises(self.w.StorageWriteError):
                    self.adapter.write_shared_atomic(b"new")
                replace.assert_not_called()
            self.assertEqual(self.adapter.read_shared(), b"old")

    def test_hardlinked_shared_file_is_rejected_without_modifying_either_name(self):
        alias = self.root / "fixture-alias.bin"
        with self.adapter.transaction_lock():
            self.adapter.write_shared_atomic(b"old")
            os.link(self.adapter.paths.shared, alias)
            try:
                with self.assertRaises(self.w.PathRejectedError):
                    self.adapter.read_shared()
                with self.assertRaises(self.w.StorageWriteError):
                    self.adapter.write_shared_atomic(b"new")
                self.assertEqual(alias.read_bytes(), b"old")
            finally:
                alias.unlink()

    def test_wrong_native_registry_type_is_not_missing_or_overwritten_by_read(self):
        import winreg
        with self.adapter.transaction_lock():
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.adapter.paths.mirror_key) as key:
                winreg.SetValueEx(key, self.w.MIRROR_VALUE, 0, winreg.REG_SZ, "fixture wrong type")
            with self.assertRaises(self.w.RegistryTypeError):
                self.adapter.read_mirror()
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.adapter.paths.mirror_key) as key:
                self.assertEqual(winreg.QueryValueEx(key, self.w.MIRROR_VALUE), ("fixture wrong type", winreg.REG_SZ))


if __name__ == "__main__":
    unittest.main()
