import copy
from contextlib import redirect_stdout, redirect_stderr
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock


class WindowsStateProbeContractTests(unittest.TestCase):
    def probe(self):
        self.assertIsNotNone(importlib.util.find_spec("tools.windows_state_probe"),
                             "A1 needs a guarded, repeatable two-account probe")
        return importlib.import_module("tools.windows_state_probe")

    def initial(self):
        return {"schema": 1, "probe": "TraoDoi-A1", "stage": "A-created",
                "a": "a" * 64, "b": None, "hours": 10}

    def test_cross_account_updates_are_seen_again_by_a(self):
        p = self.probe()
        state = p.next_stage(self.initial(), "B", "b" * 64)
        self.assertEqual(state["hours"], 30)
        state = p.next_stage(state, "A", "a" * 64)
        self.assertEqual(state["hours"], 32)
        state = p.next_stage(state, "B-verify", "b" * 64)
        self.assertEqual(state["stage"], "A-B-A-B-verified")
        self.assertEqual(state["hours"], 32)

    def test_same_account_cannot_impersonate_cross_account_success(self):
        p = self.probe()
        original = self.initial()
        with self.assertRaisesRegex(ValueError, "different Windows account"):
            p.next_stage(original, "B", "a" * 64)
        self.assertEqual(original, self.initial())

    def test_bad_state_is_never_a_new_probe(self):
        p = self.probe()
        for change in ({"hours": True}, {"hours": 0}, {"schema": False},
                       {"probe": "TraoDoi"}, {"stage": "done"}, {"a": ""}):
            state = self.initial() | change
            with self.subTest(change=change), self.assertRaises(ValueError):
                p.next_stage(state, "B", "b" * 64)
        with self.assertRaises(ValueError):
            p.next_stage([], "B", "b" * 64)

    def test_out_of_order_or_other_account_does_not_change_state(self):
        p = self.probe()
        state = p.next_stage(self.initial(), "B", "b" * 64)
        before = copy.deepcopy(state)
        for role, actor in (("B", "b" * 64), ("A", "c" * 64),
                            ("B-verify", "b" * 64)):
            with self.subTest(role=role), self.assertRaises(ValueError):
                p.next_stage(state, role, actor)
            self.assertEqual(state, before)

    def test_only_new_acceptance_leaf_under_selected_parent_is_allowed(self):
        p = self.probe()
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            good = base / ("TraoDoi-Acceptance-" + "1" * 32)
            self.assertEqual(p.validate_root(good, base), good)
            for bad in (base, base / "NDT" / "TraoDoi", base / "TraoDoi",
                        base / "TraoDoi-Acceptance-../escape"):
                with self.subTest(path=bad), self.assertRaises(ValueError):
                    p.validate_root(bad, base)


@unittest.skipUnless(os.name == "nt", "Uses real Windows APIs in temporary test directories")
class WindowsStateProbeApiTests(unittest.TestCase):
    def api(self, name):
        p = importlib.import_module("tools.windows_state_probe")
        self.assertTrue(callable(getattr(p, name, None)), f"Missing tested Windows probe API: {name}")
        return p

    def test_machine_dpapi_roundtrip_in_a_separate_process(self):
        p = self.api("protect")
        encrypted = p.protect(b"public acceptance fixture", machine=True)
        self.assertNotEqual(encrypted, b"public acceptance fixture")
        import base64
        code = ("import base64,sys; from tools.windows_state_probe import unprotect; "
                "assert unprotect(base64.b64decode(sys.argv[1])) == b'public acceptance fixture'")
        result = subprocess.run([sys.executable, "-X", "utf8", "-c", code,
                                 base64.b64encode(encrypted).decode("ascii")],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_dpapi_never_decodes_as_empty_new_state(self):
        p = self.api("unprotect")
        with self.assertRaises(OSError):
            p.unprotect(b"not a Windows protected blob")

    def test_failed_atomic_replace_preserves_original_and_removes_only_own_temp(self):
        p = self.api("atomic_write")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "state.bin"
            target.write_bytes(b"old")
            with mock.patch.object(p.os, "replace", side_effect=PermissionError("denied")):
                with self.assertRaises(PermissionError):
                    p.atomic_write(target, b"new")
            self.assertEqual(target.read_bytes(), b"old")
            self.assertEqual([x.name for x in Path(folder).iterdir()], ["state.bin"])
            p.atomic_write(target, b"new")
            self.assertEqual(target.read_bytes(), b"new")

    def test_unbiased_clock_advances_while_windows_is_awake(self):
        p = self.api("awake_ms")
        before = p.awake_ms()
        time.sleep(0.08)
        self.assertGreaterEqual(p.awake_ms() - before, 30)

    def test_shared_lock_excludes_another_process_and_releases_on_close(self):
        p = self.api("file_lock")
        code = ("import sys; from pathlib import Path; "
                "from tools.windows_state_probe import file_lock\n"
                "try:\n with file_lock(Path(sys.argv[1])): pass\n"
                "except BlockingIOError:\n sys.exit(23)\n")
        with tempfile.TemporaryDirectory() as folder:
            lock = Path(folder) / "state.lock"
            lock.write_bytes(b"0")
            with p.file_lock(lock):
                result = subprocess.run([sys.executable, "-c", code, str(lock)],
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 23, result.stderr)
            result = subprocess.run([sys.executable, "-c", code, str(lock)],
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_cli_initializes_only_a_dedicated_probe_and_refuses_same_user_b(self):
        self.api("main")
        import json
        script = str(Path(__file__).parent / "tools" / "windows_state_probe.py")
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, script, "init", "--parent", folder],
                                    capture_output=True, text=True, encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            evidence = json.loads(result.stdout)
            root = Path(evidence["root"])
            self.assertEqual(root.parent, Path(folder).resolve())
            before = (root / "state.bin").read_bytes()
            result = subprocess.run([sys.executable, script, "B", "--parent", folder,
                                     "--root", str(root)], capture_output=True, text=True,
                                    encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("different Windows account", result.stderr)
            self.assertEqual((root / "state.bin").read_bytes(), before)

    def test_cli_cannot_initialize_over_existing_non_probe_directory(self):
        self.api("main")
        script = str(Path(__file__).parent / "tools" / "windows_state_probe.py")
        with tempfile.TemporaryDirectory() as folder:
            protected = Path(folder) / "TraoDoi"
            protected.mkdir()
            sentinel = protected / "keep.txt"
            sentinel.write_text("existing app data", encoding="utf-8")
            result = subprocess.run([sys.executable, script, "init", "--parent", folder,
                                     "--root", str(protected)], capture_output=True, text=True,
                                    encoding="utf-8", timeout=20)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "existing app data")
            self.assertEqual(len(list(Path(folder).iterdir())), 1)

    def test_cli_never_reinitializes_even_an_existing_correctly_named_probe(self):
        self.api("main")
        script = str(Path(__file__).parent / "tools" / "windows_state_probe.py")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / ("TraoDoi-Acceptance-" + "f" * 32)
            root.mkdir()
            sentinel = root / "state.bin"
            sentinel.write_bytes(b"existing evidence")
            result = subprocess.run([sys.executable, script, "init", "--parent", folder,
                                     "--root", str(root)], capture_output=True, text=True,
                                    encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(sentinel.read_bytes(), b"existing evidence")
            self.assertEqual([x.name for x in root.iterdir()], ["state.bin"])

    def test_cli_lock_check_requires_real_contention(self):
        p = self.api("main")
        import json
        script = str(Path(__file__).parent / "tools" / "windows_state_probe.py")
        with tempfile.TemporaryDirectory() as folder:
            initialized = subprocess.run([sys.executable, script, "init", "--parent", folder],
                                         capture_output=True, text=True, encoding="utf-8", timeout=20)
            self.assertEqual(initialized.returncode, 0, initialized.stderr)
            root = Path(json.loads(initialized.stdout)["root"])
            command = [sys.executable, script, "lock-check", "--parent", folder, "--root", str(root)]
            with p.file_lock(root / "probe.lock"):
                result = subprocess.run(command + ["--expect-held"], capture_output=True,
                                        text=True, encoding="utf-8", timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(json.loads(result.stdout)["held"])
            result = subprocess.run(command + ["--expect-held"], capture_output=True,
                                    text=True, encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            result = subprocess.run(command, capture_output=True,
                                    text=True, encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(json.loads(result.stdout)["held"])

    def _b_fault_fixture(self, p, folder):
        root = Path(folder) / ("TraoDoi-Acceptance-" + "e" * 32)
        root.mkdir()
        (root / "probe.lock").write_bytes(b"0")
        state = {"schema": 1, "probe": "TraoDoi-A1", "stage": "A-created",
                 "a": "a" * 64, "b": None, "hours": 10}
        (root / "state.bin").write_bytes(p.protect(json.dumps(state).encode(), machine=True))
        (root / "user-control.bin").write_bytes(p.protect(b"control", machine=False))
        return root

    def test_negative_control_read_error_is_not_a_successful_decryption_rejection(self):
        p = self.api("main")
        with tempfile.TemporaryDirectory() as folder:
            root = self._b_fault_fixture(p, folder)
            before = (root / "state.bin").read_bytes()
            original_read = Path.read_bytes

            def read(path):
                if path == root / "user-control.bin":
                    raise PermissionError("cannot read control file")
                return original_read(path)

            with mock.patch.object(p, "_actor_digest", return_value="b" * 64), \
                    mock.patch.object(Path, "read_bytes", read), \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                result = p.main(["B", "--parent", folder, "--root", str(root)])
            self.assertEqual(result, 2)
            self.assertEqual((root / "state.bin").read_bytes(), before)

    def test_clock_error_does_not_consume_the_current_step(self):
        p = self.api("main")
        with tempfile.TemporaryDirectory() as folder:
            root = self._b_fault_fixture(p, folder)
            before = (root / "state.bin").read_bytes()
            control = (root / "user-control.bin").read_bytes()
            original_unprotect = p.unprotect

            def unprotect(data):
                if data == control:
                    raise OSError("simulated B cannot decrypt A user control")
                return original_unprotect(data)

            with mock.patch.object(p, "_actor_digest", return_value="b" * 64), \
                    mock.patch.object(p, "unprotect", side_effect=unprotect), \
                    mock.patch.object(p, "awake_ms", side_effect=OSError("clock unavailable")), \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                result = p.main(["B", "--parent", folder, "--root", str(root)])
            self.assertEqual(result, 2)
            self.assertEqual((root / "state.bin").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
