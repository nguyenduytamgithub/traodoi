import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import install


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name) / "user home with spaces"
        self.repo = Path(self.temp_dir.name) / "repo with spaces"
        self.repo.mkdir(parents=True)
        self.python = str(Path(self.temp_dir.name) / "Python With Spaces" / "python.exe")
        self.settings_path = self.home / ".claude" / "settings.json"
        self.agents_path = self.home / ".codex" / "AGENTS.md"

    def prepare_existing(self):
        self.settings_path.parent.mkdir(parents=True)
        self.settings_path.write_text(
            json.dumps(
                {
                    "theme": "dark",
                    "hooks": {
                        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "other"}]}],
                        "SessionStart": [{"hooks": [{"type": "command", "command": "keep"}]}],
                    },
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        self.agents_path.parent.mkdir(parents=True)
        self.agents_path.write_text("# Personal rules\n\nKeep this.\n", encoding="utf-8")

    def run_prepare(self, **kwargs):
        return install.prepare_user_install(
            home=self.home,
            repo_root=self.repo,
            python_executable=self.python,
            now="20260904-120000",
            **kwargs,
        )

    def test_install_preserves_unrelated_content_and_uses_exact_exec_form_paths(self):
        self.prepare_existing()

        report = self.run_prepare()

        settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
        self.assertEqual("dark", settings["theme"])
        self.assertIn("PreToolUse", settings["hooks"])
        self.assertEqual("keep", settings["hooks"]["SessionStart"][0]["hooks"][0]["command"])
        session = settings["hooks"]["SessionStart"][-1]["hooks"][0]
        stop = settings["hooks"]["Stop"][-1]["hooks"][0]
        self.assertEqual(
            {
                "type": "command",
                "command": self.python,
                "args": [
                    str((self.repo / "hooks" / "claude_session_start.py").resolve()),
                    install.TRAODOI_HOOK_SIGNATURE,
                    "SessionStart",
                ],
                "timeout": 10,
            },
            session,
        )
        self.assertEqual(self.python, stop["command"])
        self.assertEqual(
            [
                str((self.repo / "hooks" / "claude_stop.py").resolve()),
                install.TRAODOI_HOOK_SIGNATURE,
                "Stop",
            ],
            stop["args"],
        )
        self.assertEqual(32_400, stop["timeout"])
        self.assertIs(stop["asyncRewake"], True)
        agents = self.agents_path.read_text(encoding="utf-8")
        self.assertIn("Keep this.", agents)
        self.assertEqual(1, agents.count("TRAODOI_CONNECT_START"))
        self.assertEqual(1, agents.count("TRAODOI_CONNECT_END"))
        self.assertIn("CODEX_THREAD_ID", agents)
        self.assertIn("[TRAODOI_WAKE]", agents)
        self.assertIn('--project "<current cwd>"', agents)
        self.assertIn('--wake-id "<wake_id>"', agents)
        self.assertNotIn("schedule", agents.lower())
        self.assertEqual(2, len(report["backups"]))
        for backup in report["backups"]:
            self.assertTrue(Path(backup).exists())

    def test_second_install_is_byte_identical_and_creates_no_backup(self):
        self.prepare_existing()
        self.run_prepare()
        settings_bytes = self.settings_path.read_bytes()
        agents_bytes = self.agents_path.read_bytes()

        report = self.run_prepare()

        self.assertFalse(report["changed"])
        self.assertEqual([], report["backups"])
        self.assertEqual(settings_bytes, self.settings_path.read_bytes())
        self.assertEqual(agents_bytes, self.agents_path.read_bytes())

    def test_reinstall_with_new_python_replaces_instead_of_duplicating_hooks(self):
        self.prepare_existing()
        self.run_prepare()

        new_python = str(Path(self.temp_dir.name) / "New Python" / "python.exe")
        install.prepare_user_install(
            home=self.home,
            repo_root=self.repo,
            python_executable=new_python,
            now="20260904-120001",
        )

        settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
        own_session = [
            command
            for entry in settings["hooks"]["SessionStart"]
            for command in entry["hooks"]
            if command.get("args") == [
                str((self.repo / "hooks" / "claude_session_start.py").resolve()),
                install.TRAODOI_HOOK_SIGNATURE,
                "SessionStart",
            ]
        ]
        self.assertEqual(1, len(own_session))
        self.assertEqual(new_python, own_session[0]["command"])

    def test_reinstall_from_moved_checkout_replaces_stale_managed_hooks(self):
        self.prepare_existing()
        old_repo = Path(self.temp_dir.name) / "old checkout"
        new_repo = Path(self.temp_dir.name) / "new checkout"
        old_repo.mkdir()
        new_repo.mkdir()
        install.prepare_user_install(
            home=self.home,
            repo_root=old_repo,
            python_executable=self.python,
            now="20260904-120001",
        )

        install.prepare_user_install(
            home=self.home,
            repo_root=new_repo,
            python_executable=self.python,
            now="20260904-120002",
        )

        settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
        expected_scripts = {
            "SessionStart": "claude_session_start.py",
            "Stop": "claude_stop.py",
        }
        for event_name, script_name in expected_scripts.items():
            commands = [
                command
                for entry in settings["hooks"][event_name]
                for command in entry["hooks"]
                if isinstance(command.get("args"), list)
                and command["args"]
                and Path(command["args"][0]).name == script_name
            ]
            with self.subTest(event_name=event_name):
                self.assertEqual(1, len(commands))
                self.assertEqual(
                    str((new_repo / "hooks" / script_name).resolve()),
                    commands[0]["args"][0],
                )
                self.assertEqual(
                    [install.TRAODOI_HOOK_SIGNATURE, event_name],
                    commands[0]["args"][1:],
                )
        self.assertEqual(
            "keep",
            settings["hooks"]["SessionStart"][0]["hooks"][0]["command"],
        )

    def test_second_write_failure_rolls_back_both_files_to_exact_bytes(self):
        self.prepare_existing()
        original_settings = self.settings_path.read_bytes()
        original_agents = self.agents_path.read_bytes()
        real_write = install._write_locked_bytes

        def fail_second_write(target, content):
            if target.path == self.agents_path and content != original_agents:
                raise OSError("injected second write failure")
            return real_write(target, content)

        with patch.object(
            install,
            "_write_locked_bytes",
            side_effect=fail_second_write,
        ):
            with self.assertRaisesRegex(OSError, "injected second write failure"):
                self.run_prepare()

        self.assertEqual(original_settings, self.settings_path.read_bytes())
        self.assertEqual(original_agents, self.agents_path.read_bytes())
        self.assertTrue(
            self.settings_path.with_name(
                "settings.json.traodoi-backup-20260904-120000"
            ).exists()
        )
        self.assertTrue(
            self.agents_path.with_name(
                "AGENTS.md.traodoi-backup-20260904-120000"
            ).exists()
        )

    def test_second_write_failure_removes_transaction_created_targets(self):
        real_write = install._write_locked_bytes

        def fail_agents_forward(target, content):
            if target.path == self.agents_path and content:
                raise OSError("injected absent-target failure")
            return real_write(target, content)

        with patch.object(
            install, "_write_locked_bytes", side_effect=fail_agents_forward
        ):
            with self.assertRaisesRegex(OSError, "absent-target failure"):
                self.run_prepare()

        self.assertFalse(self.settings_path.exists())
        self.assertFalse(self.agents_path.exists())

    def test_write_and_rollback_failures_are_both_reported(self):
        self.prepare_existing()
        original_agents = self.agents_path.read_bytes()
        real_write = install._write_locked_bytes

        def fail_second_write(target, content):
            if target.path == self.agents_path and content != original_agents:
                raise OSError("write failure")
            return real_write(target, content)

        with (
            patch.object(
                install,
                "_write_locked_bytes",
                side_effect=fail_second_write,
            ),
            patch.object(
                install,
                "_restore_locked_snapshot",
                side_effect=OSError("rollback failure"),
            ),
        ):
            with self.assertRaisesRegex(
                RuntimeError, "write failure.*rollback partial/failed.*rollback failure"
            ):
                self.run_prepare()

    def test_mandatory_guard_rejects_external_edit_before_rollback(self):
        self.prepare_existing()
        original_settings = self.settings_path.read_bytes()
        original_agents = self.agents_path.read_bytes()
        real_write = install._write_locked_bytes
        edit_rejected = []

        def edit_first_then_fail_second(target, content):
            if target.path == self.agents_path and content != original_agents:
                with self.assertRaises(OSError):
                    self.settings_path.write_bytes(b"external concurrent settings\n")
                edit_rejected.append(True)
                raise OSError("second write failed")
            return real_write(target, content)

        with patch.object(
            install,
            "_write_locked_bytes",
            side_effect=edit_first_then_fail_second,
        ):
            with self.assertRaisesRegex(OSError, "second write failed"):
                self.run_prepare()

        self.assertEqual([True], edit_rejected)
        self.assertEqual(original_settings, self.settings_path.read_bytes())
        self.assertEqual(original_agents, self.agents_path.read_bytes())

    def test_mandatory_guard_rejects_external_edit_before_second_write(self):
        self.prepare_existing()
        real_write = install._write_locked_bytes
        edit_rejected = []

        def edit_second_after_first_write(target, content):
            result = real_write(target, content)
            if target.path == self.settings_path:
                with self.assertRaises(OSError):
                    self.agents_path.write_bytes(b"external concurrent agents\n")
                edit_rejected.append(True)
            return result

        with patch.object(
            install,
            "_write_locked_bytes",
            side_effect=edit_second_after_first_write,
        ):
            self.run_prepare()

        self.assertEqual([True], edit_rejected)
        self.assertNotEqual(b"external concurrent agents\n", self.agents_path.read_bytes())

    @unittest.skipUnless(os.name == "nt", "Windows mandatory target lock contract")
    def test_target_guard_rejects_edit_in_compare_to_replace_gap(self):
        self.prepare_existing()
        real_write = install._write_locked_bytes
        attempted = []

        def inject_late_edit(target, content):
            if target.path == self.agents_path:
                with self.assertRaises(OSError):
                    self.agents_path.write_bytes(b"late external edit\n")
                attempted.append(target.path)
            return real_write(target, content)

        with patch.object(
            install, "_write_locked_bytes", side_effect=inject_late_edit
        ):
            self.run_prepare()

        self.assertEqual([self.agents_path], attempted)
        self.assertNotEqual(b"late external edit\n", self.agents_path.read_bytes())

    @unittest.skipUnless(os.name == "nt", "Windows mandatory target lock contract")
    def test_target_guard_rejects_late_edit_during_rollback(self):
        self.prepare_existing()
        original_settings = self.settings_path.read_bytes()
        original_agents = self.agents_path.read_bytes()
        real_write = install._write_locked_bytes
        real_restore = install._restore_locked_snapshot
        rejected = []

        def fail_second_write(target, content):
            if target.path == self.agents_path and content != original_agents:
                with self.assertRaises(OSError):
                    self.settings_path.write_bytes(b"late forward edit\n")
                rejected.append("forward")
                raise OSError("second write failed")
            return real_write(target, content)

        def inject_rollback_edit(target):
            if target.path == self.settings_path:
                with self.assertRaises(OSError):
                    self.settings_path.write_bytes(b"late rollback edit\n")
                rejected.append("rollback")
            return real_restore(target)

        with (
            patch.object(
                install, "_write_locked_bytes", side_effect=fail_second_write
            ),
            patch.object(
                install, "_restore_locked_snapshot", side_effect=inject_rollback_edit
            ),
        ):
            with self.assertRaisesRegex(OSError, "second write failed"):
                self.run_prepare()

        self.assertEqual(["forward", "rollback"], rejected)
        self.assertEqual(original_settings, self.settings_path.read_bytes())
        self.assertEqual(original_agents, self.agents_path.read_bytes())

    def test_cooperative_install_calls_are_serialized_by_dedicated_lock(self):
        self.prepare_existing()
        first_write_entered = threading.Event()
        release_first = threading.Event()
        second_finished = threading.Event()
        failures = []
        real_write = install._write_locked_bytes
        owner = {"thread": None}

        def blocking_write(target, content):
            if owner["thread"] == threading.get_ident() and not first_write_entered.is_set():
                first_write_entered.set()
                if not release_first.wait(timeout=5):
                    raise TimeoutError("test did not release first install")
            return real_write(target, content)

        def first_install():
            owner["thread"] = threading.get_ident()
            try:
                self.run_prepare()
            except BaseException as exc:
                failures.append(exc)

        def second_install():
            try:
                self.run_prepare()
            except BaseException as exc:
                failures.append(exc)
            finally:
                second_finished.set()

        with patch.object(install, "_write_locked_bytes", side_effect=blocking_write):
            first = threading.Thread(target=first_install)
            second = threading.Thread(target=second_install)
            first.start()
            self.assertTrue(first_write_entered.wait(timeout=5))
            second.start()
            time.sleep(0.2)
            self.assertFalse(second_finished.is_set())
            release_first.set()
            first.join(timeout=5)
            second.join(timeout=5)

        self.assertEqual([], failures)
        self.assertTrue(second_finished.is_set())
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())

    def test_uninstall_removes_only_traodoi_entries_and_marker_block(self):
        self.prepare_existing()
        self.run_prepare()

        report = self.run_prepare(uninstall=True)

        settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
        self.assertEqual("dark", settings["theme"])
        self.assertIn("PreToolUse", settings["hooks"])
        self.assertEqual(1, len(settings["hooks"]["SessionStart"]))
        self.assertNotIn("Stop", settings["hooks"])
        agents = self.agents_path.read_text(encoding="utf-8")
        self.assertEqual("# Personal rules\n\nKeep this.\n", agents)
        self.assertTrue(report["changed"])
        self.assertEqual(2, len(report["backups"]))

    def test_malformed_claude_json_is_refused_without_mutation(self):
        self.settings_path.parent.mkdir(parents=True)
        original = b"{not-json}\n"
        self.settings_path.write_bytes(original)

        with self.assertRaisesRegex(ValueError, "malformed"):
            self.run_prepare()

        self.assertEqual(original, self.settings_path.read_bytes())
        self.assertFalse(self.agents_path.exists())

    def test_dry_run_reports_change_without_writes_or_backups(self):
        report = self.run_prepare(dry_run=True)

        self.assertTrue(report["changed"])
        self.assertTrue(report["dry_run"])
        self.assertEqual([], report["backups"])
        self.assertFalse(self.settings_path.exists())
        self.assertFalse(self.agents_path.exists())

    def test_uninstall_is_a_noop_when_user_files_do_not_exist(self):
        report = self.run_prepare(uninstall=True)

        self.assertFalse(report["changed"])
        self.assertEqual([], report["backups"])
        self.assertFalse(self.settings_path.exists())
        self.assertFalse(self.agents_path.exists())


if __name__ == "__main__":
    unittest.main()
