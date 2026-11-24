import hashlib
import importlib
import inspect
import io
import json
import base64
import os
import re
from contextlib import redirect_stderr
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import sys as _sys_for_skip
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


WINDOWS_ONLY = unittest.skipUnless(_sys_for_skip.platform == 'win32', 'Windows installer/EXE pipeline (install.py, Nuitka, .lnk); macOS installer is covered by test_install_mac')

class EntrypointTests(unittest.TestCase):
    def test_entrypoint_forwards_argv_and_exact_exit_code(self):
        traodoi_exe = importlib.import_module("traodoi_exe")

        with patch("traodoi.main", return_value=2) as traodoi_main:
            result = traodoi_exe.main(["--home", "X", "hook"])

        self.assertEqual(2, result)
        traodoi_main.assert_called_once_with(["--home", "X", "hook"])

    @WINDOWS_ONLY
    def test_compiled_hook_rewrites_wake_to_single_executable_command(self):
        traodoi_exe = importlib.import_module("traodoi_exe")
        traodoi = importlib.import_module("traodoi")
        bridge = importlib.import_module("traodoi_bridge")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        project = Path(temp.name) / "project"
        project.mkdir()
        paths = bridge.RuntimePaths(Path(temp.name) / "bus")
        old_bus = traodoi.BUS
        traodoi._set_bus(str(paths.home))
        self.addCleanup(traodoi._set_bus, old_bus)
        bridge.touch_app(paths, project, "thread-1", pid=41)
        bridge.bind_session(paths, "claude", project, "session-1")
        bridge.append_jsonl(paths.home / "threads/thread-1.jsonl",
                            {"kind": "message", "from": "user", "text": "hello"})
        stderr = io.StringIO()

        def source_hook(_argv, **_kwargs):
            return traodoi.cmd_hook(SimpleNamespace(listen=False, timeout=0))

        launcher = Path(r"C:\Program Files\TraoDoi\TraoDoi.exe")
        payload = json.dumps({
            "hook_event_name": "Stop",
            "cwd": str(project),
            "session_id": "session-1",
        })
        with patch.dict(traodoi_exe.__dict__, {"__compiled__": object()}), patch.object(sys, "argv", [str(launcher)]), patch.object(
            sys, "stdin", io.StringIO(payload),
        ), patch(
            "traodoi.main", side_effect=source_hook,
        ), redirect_stderr(stderr):
            result = traodoi_exe.main(["--home", "X", "hook"])

        output = stderr.getvalue()
        self.assertEqual(2, result)
        # SPEC V6.5 G: the token stays first, then the unread notice, then the one command.
        self.assertRegex(output, r'(?m)^\[TRAODOI_WAKE\] CHƯA ĐỌC: [^"\r\n]* Run: "'
                         + re.escape(str(launcher)) + '" --home ')
        self.assertNotIn("python.exe", output)
        self.assertNotIn("traodoi.py", output)

    def test_reminder_and_error_wake_lines_are_rewritten_too(self):
        traodoi_exe = importlib.import_module("traodoi_exe")
        for lead in ("NHẮC MỘT LẦN: lượt trước chưa xử lý tin/báo cáo/nghĩa vụ hoặc yêu cầu mở phiên đang chờ; chạy join ngay.",
                     "Listener gặp lỗi; chạy join để kiểm tin chưa đọc."):
            line = f'[TRAODOI_WAKE] {lead} Run: "C:\\Python\\python.exe" "C:\\src\\traodoi.py" --home "H" join'
            rewritten = traodoi_exe._SOURCE_WAKE_COMMAND.sub(lambda m: f'{m.group(1)}"T.exe" ', line)
            self.assertEqual(f'[TRAODOI_WAKE] {lead} Run: "T.exe" --home "H" join', rewritten)

    def test_compiled_user_prompt_hook_keeps_structured_context_on_stdout(self):
        traodoi_exe = importlib.import_module("traodoi_exe")
        launcher = Path(r"C:\Program Files\TraoDoi\TraoDoi.exe")
        stdout = io.StringIO()
        stderr = io.StringIO()
        structured = {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": "advisory",
            }
        }

        def source_main(_argv, **_kwargs):
            print(json.dumps(structured))
            return 0

        with patch.dict(traodoi_exe.__dict__, {"__compiled__": object()}), patch.object(sys, "argv", [str(launcher)]), patch(
            "traodoi.main", side_effect=source_main,
        ), redirect_stderr(stderr), patch("sys.stdout", stdout):
            result = traodoi_exe.main(["--home", "X", "hook"])

        self.assertEqual(0, result)
        self.assertEqual(structured, json.loads(stdout.getvalue()))
        self.assertEqual("", stderr.getvalue())

    @WINDOWS_ONLY
    def test_compiled_join_uses_stderr_delivery_and_exe_reply_prefix(self):
        traodoi_exe = importlib.import_module("traodoi_exe")
        launcher = Path(r"C:\Program Files\TraoDoi\TraoDoi.exe")
        virtualized = Path(
            r"C:\Users\Admin\AppData\Local\Packages\OpenAI.Codex_x"
            r"\LocalCache\Local\TraoDoi\app\TraoDoi.exe"
        )
        captured = io.StringIO()
        observed = {}

        def source_main(argv, **kwargs):
            observed["argv"] = argv
            observed["command_prefix"] = kwargs["command_prefix"]
            kwargs["output_writer"]("PTY payload\n")
            return 0

        argv = ["--home", "X", "join", "--as", "codex",
                "--project", "P", "--session", "S"]
        with patch.dict(traodoi_exe.__dict__, {"__compiled__": object()}), patch.object(sys, "argv", [str(launcher)]), patch.object(
            Path, "resolve", return_value=virtualized,
        ), patch(
            "traodoi.main", side_effect=source_main,
        ), redirect_stderr(captured):
            result = traodoi_exe.main(argv)

        self.assertEqual(0, result)
        self.assertEqual(argv, observed["argv"])
        self.assertEqual([str(launcher)], observed["command_prefix"])
        self.assertEqual("PTY payload\n", captured.getvalue())

    def test_exe_install_success_does_not_require_a_console_stream(self):
        traodoi_exe = importlib.import_module("traodoi_exe")
        result = {
            "app": Path(r"C:\Local\TraoDoi\app"),
            "build_id": "build-1",
            "verified_build_id": "build-1",
            "backup": Path(r"C:\Users\Probe\.traodoi\backups\one"),
        }

        with patch("install.install_exe", return_value=result), patch(
            "builtins.print", side_effect=OSError("no console stream"),
        ):
            code = traodoi_exe.install_exe_cli([r"C:\payload"])

        self.assertEqual(0, code)

    def test_module_boundary_uses_main_result_as_process_exit_code(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            shutil.copy2(ROOT / "traodoi_exe.py", temporary / "traodoi_exe.py")
            shutil.copy2(ROOT / "traodoi_version.py", temporary / "traodoi_version.py")
            shutil.copy2(ROOT / "traodoi_brand.py", temporary / "traodoi_brand.py")
            (temporary / "traodoi.py").write_text(
                "def main(argv=None):\n"
                "    return 2\n",
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(temporary / "traodoi_exe.py"), "--home", "X", "hook"],
                cwd=temporary,
                capture_output=True,
                text=True,
                check=False,
            )

        self.assertEqual(2, result.returncode, result.stdout + result.stderr)


class RuntimeManifestTests(unittest.TestCase):
    def setUp(self):
        self.traodoi_exe = importlib.import_module("traodoi_exe")
        self.temporary = tempfile.TemporaryDirectory()
        self.runtime = Path(self.temporary.name)
        (self.runtime / "bin").mkdir()
        (self.runtime / "TraoDoi.exe").write_bytes(b"exe")
        (self.runtime / "bin" / "support.dll").write_bytes(b"dll")

    def tearDown(self):
        self.temporary.cleanup()

    def create_and_write(self):
        manifest = self.traodoi_exe.create_runtime_manifest(
            self.runtime,
            version="1.0.0",
            build_id="abc",
        )
        self.traodoi_exe.write_runtime_manifest(self.runtime, manifest)
        return manifest

    def test_manifest_is_sorted_hashed_and_self_excluding(self):
        (self.runtime / "runtime-manifest.json").write_text("old", encoding="utf-8")

        manifest = self.traodoi_exe.create_runtime_manifest(
            self.runtime,
            version="1.0.0",
            build_id="abc",
        )

        self.assertEqual(["TraoDoi.exe", "bin/support.dll"], list(manifest["files"]))
        self.assertEqual(sha256(self.runtime / "TraoDoi.exe"), manifest["files"]["TraoDoi.exe"])
        self.assertEqual(
            sha256(self.runtime / "bin" / "support.dll"),
            manifest["files"]["bin/support.dll"],
        )
        self.assertEqual("1.0.0", manifest["version"])
        self.assertEqual("abc", manifest["build_id"])
        self.assertTrue(manifest["architecture"])
        self.assertTrue(manifest["nuitka_version"])

    def test_written_manifest_verifies_and_returns_metadata(self):
        manifest = self.create_and_write()

        verified = self.traodoi_exe.verify_runtime(self.runtime)

        self.assertEqual(manifest, verified)

    def test_manifest_records_source_commit_and_platform(self):
        source = "0123456789abcdef0123456789abcdef01234567"
        manifest = self.traodoi_exe.create_runtime_manifest(
            self.runtime, version="1.0.0", build_id="abc", source_sha=source,
        )
        expected_platform = {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform)

        self.assertEqual(source, manifest["source_sha"])
        self.assertEqual(expected_platform, manifest["platform"])
        self.traodoi_exe.write_runtime_manifest(self.runtime, manifest)
        self.assertEqual(manifest, self.traodoi_exe.verify_runtime(self.runtime))

    def test_malformed_source_commit_is_rejected(self):
        error = self.traodoi_exe.RuntimeVerificationError
        for bad in ("abc", "0123456789ABCDEF0123456789ABCDEF01234567", "g" * 40, ""):
            with self.subTest(source=bad):
                with self.assertRaises(error):
                    self.traodoi_exe.create_runtime_manifest(
                        self.runtime, version="1.0.0", build_id="abc", source_sha=bad,
                    )
                manifest = self.create_and_write()
                self.traodoi_exe.write_runtime_manifest(
                    self.runtime, dict(manifest, source_sha=bad))
                with self.assertRaises(error):
                    self.traodoi_exe.verify_runtime(self.runtime)

    def test_runtime_installed_before_source_metadata_still_verifies(self):
        # 3.2.8 runtimes (rollback copies) have no source_sha/platform.
        manifest = self.create_and_write()
        legacy = {key: value for key, value in manifest.items()
                  if key not in ("source_sha", "platform")}
        self.traodoi_exe.write_runtime_manifest(self.runtime, legacy)

        self.assertEqual(legacy, self.traodoi_exe.verify_runtime(self.runtime))

    def test_missing_extra_and_changed_files_are_rejected(self):
        error = self.traodoi_exe.RuntimeVerificationError

        with self.subTest(case="missing"):
            self.create_and_write()
            (self.runtime / "bin" / "support.dll").unlink()
            with self.assertRaises(error):
                self.traodoi_exe.verify_runtime(self.runtime)
            (self.runtime / "bin" / "support.dll").write_bytes(b"dll")

        with self.subTest(case="extra"):
            self.create_and_write()
            (self.runtime / "extra.dll").write_bytes(b"extra")
            with self.assertRaises(error):
                self.traodoi_exe.verify_runtime(self.runtime)
            (self.runtime / "extra.dll").unlink()

        with self.subTest(case="changed"):
            self.create_and_write()
            (self.runtime / "TraoDoi.exe").write_bytes(b"changed")
            with self.assertRaises(error):
                self.traodoi_exe.verify_runtime(self.runtime)

    def test_python_source_is_rejected_when_discovered_or_listed(self):
        error = self.traodoi_exe.RuntimeVerificationError
        source = self.runtime / "private.py"
        source.write_bytes(b"secret")

        with self.assertRaises(error):
            self.traodoi_exe.create_runtime_manifest(
                self.runtime,
                version="1.0.0",
                build_id="abc",
            )

        manifest = {
            "schema": 1,
            "product": "TraoDoi",
            "version": "1.0.0",
            "build_id": "abc",
            "architecture": "AMD64",
            "nuitka_version": "4.2.1",
            "files": {
                "TraoDoi.exe": sha256(self.runtime / "TraoDoi.exe"),
                "bin/support.dll": sha256(self.runtime / "bin" / "support.dll"),
                "private.py": sha256(source),
            },
        }
        self.traodoi_exe.write_runtime_manifest(self.runtime, manifest)

        with self.assertRaises(error):
            self.traodoi_exe.verify_runtime(self.runtime)

        source.rename(self.runtime / "private.pyc")
        with self.assertRaises(error):
            self.traodoi_exe.create_runtime_manifest(
                self.runtime,
                version="1.0.0",
                build_id="abc",
            )

    def test_absolute_parent_and_noncanonical_manifest_paths_are_rejected(self):
        error = self.traodoi_exe.RuntimeVerificationError
        base = {
            "schema": 1,
            "product": "TraoDoi",
            "version": "1.0.0",
            "build_id": "abc",
            "architecture": "AMD64",
            "nuitka_version": "4.2.1",
        }

        for bad_path in ("C:/Windows/system32.dll", "../escape.dll", "bin\\support.dll"):
            with self.subTest(path=bad_path):
                manifest = dict(base, files={bad_path: "0" * 64})
                self.traodoi_exe.write_runtime_manifest(self.runtime, manifest)
                with self.assertRaises(error):
                    self.traodoi_exe.verify_runtime(self.runtime)


class ExeHookMigrationTests(unittest.TestCase):
    @staticmethod
    def hooks_for(data, event):
        return [hook for group in data["hooks"][event] for hook in group["hooks"]]

    @WINDOWS_ONLY
    def test_merge_removes_both_owned_forms_and_preserves_unrelated_structure(self):
        import install as installer

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = root / "Dữ liệu" / "TraoDoi" / "app"
            app.mkdir(parents=True)
            exe = app / "TraoDoi.exe"
            script = app / "traodoi.py"
            exe.write_bytes(b"exe")
            script.write_text("# legacy", encoding="utf-8")
            home = root / "Người dùng" / ".traodoi"
            unrelated = {"type": "command", "command": "keep.exe", "args": ["safe"]}
            old_python = {
                "type": "command",
                "command": str(Path(sys.executable).resolve()),
                "args": [str(script), "--home", str(home), "hook"],
                "timeout": 10,
            }
            old_exe = {
                "type": "command",
                "command": str(exe),
                "args": ["--home", str(home), "hook"],
                "timeout": 10,
            }
            old_listener = dict(old_exe, args=["--home", str(home), "hook", "--listen"],
                                timeout=32400, asyncRewake=True)
            original = {
                "theme": "dark",
                "custom": {"preserve": [1, 2, 3]},
                "hooks": {
                    "SessionStart": [
                        {"matcher": "all",
                         "hooks": [unrelated, old_python, old_exe, old_listener]}
                    ],
                    "Stop": [{"hooks": [old_python, unrelated, old_exe]}],
                    "UserPromptSubmit": [{"hooks": [unrelated, old_python, old_exe]}],
                    "Other": [{"hooks": [unrelated]}],
                },
            }
            raw = json.dumps(original, ensure_ascii=False).encode("utf-8")
            command = installer.command_spec(exe, home)

            merged = installer.merge_claude_command(raw, command)
            data = json.loads(merged)

            self.assertEqual(merged, installer.merge_claude_command(merged, command))
            self.assertEqual("dark", data["theme"])
            self.assertEqual(original["custom"], data["custom"])
            self.assertEqual(original["hooks"]["Other"], data["hooks"]["Other"])
            for event, timeout in (("Stop", 32400), ("UserPromptSubmit", 10)):
                hooks = self.hooks_for(data, event)
                owned = [hook for hook in hooks if installer.owned_claude_hook(hook)]
                self.assertEqual(1, len(owned))
                self.assertEqual(str(exe.resolve()), owned[0]["command"])
                self.assertEqual(["--home", str(home.resolve()), "hook"], owned[0]["args"])
                self.assertEqual(timeout, owned[0]["timeout"])
                self.assertIn(unrelated, hooks)
                self.assertNotIn(old_python, hooks)
            session_hooks = self.hooks_for(data, "SessionStart")
            session_owned = [
                hook for hook in session_hooks if installer.owned_claude_hook(hook)
            ]
            # Claude Code holds the first prompt until SessionStart hooks exit,
            # asyncRewake included; only Stop owns the long listener (2026-10-28).
            self.assertEqual(1, len(session_owned))
            fast = session_owned[0]
            self.assertEqual(["--home", str(home.resolve()), "hook"], fast["args"])
            self.assertEqual(10, fast["timeout"])
            self.assertNotIn("asyncRewake", fast)
            self.assertIn(unrelated, session_hooks)
            self.assertNotIn(old_python, session_hooks)
            self.assertNotIn(old_listener, session_hooks)
            self.assertTrue(self.hooks_for(data, "Stop")[-1]["asyncRewake"])

    @WINDOWS_ONLY
    def test_command_keeps_lexical_installed_paths(self):
        import install as installer

        exe = Path(r"C:\Users\Admin\AppData\Local\TraoDoi\app\TraoDoi.exe")
        home = Path(r"C:\Users\Admin\.traodoi")
        virtualized = Path(
            r"C:\Users\Admin\AppData\Local\Packages\OpenAI.Codex_x"
            r"\LocalCache\Local\TraoDoi\app\TraoDoi.exe"
        )

        with patch.object(Path, "resolve", return_value=virtualized):
            command = installer.command_spec(exe, home)

        self.assertEqual(exe, command.executable)
        self.assertEqual(home, command.home)

    def test_hook_ownership_requires_exact_installed_shape(self):
        import install as installer

        home = "C:/Users/Test/.traodoi"
        valid_exe = {
            "type": "command",
            "command": "C:/Users/Test/AppData/Local/TraoDoi/app/TraoDoi.exe",
            "args": ["--home", home, "hook"],
        }
        valid_python = {
            "type": "command",
            "command": "C:/Python314/python.exe",
            "args": [
                "C:/Users/Test/AppData/Local/TraoDoi/app/traodoi.py",
                "--home",
                home,
                "hook",
            ],
        }
        self.assertTrue(installer.owned_claude_hook(valid_exe))
        self.assertTrue(installer.owned_claude_hook(valid_python))

        invalid = (
            dict(valid_exe, command="C:/Tools/TraoDoi.exe"),
            dict(valid_exe, command="C:/Users/Test/AppData/Local/TraoDoi/app/TraoDoi-helper.exe"),
            dict(valid_exe, args=["--home", home]),
            dict(valid_exe, args=["--home", home, "hook", "extra"]),
            dict(valid_python, command="C:/Python314/not-python.exe"),
            dict(valid_python, args=["C:/Tools/traodoi.py", "--home", home, "hook"]),
        )
        for hook in invalid:
            with self.subTest(hook=hook):
                self.assertFalse(installer.owned_claude_hook(hook))

    def test_detects_foreign_same_home_claude_hooks_and_never_deletes_them(self):
        import install as installer

        home = "C:/Users/Test/.traodoi"
        other_home = "C:/Users/Test/.traodoi-other"
        settings_path = Path("C:/Users/Test/.claude/settings.json")

        foreign_source = {
            "type": "command",
            "command": r"C:\py314\Scripts\python.exe",
            "args": [r"C:\src\traodoi\traodoi.py", "--home", home, "hook"],
        }
        foreign_source_listen = {
            "type": "command",
            "command": r"C:\py314\Scripts\python.exe",
            "args": [r"C:\src\traodoi\traodoi.py", "--home", home, "hook", "--listen"],
        }
        foreign_exe = {
            "type": "command",
            "command": r"C:\Tools\Portable\TraoDoi.exe",
            "args": ["--home", home, "hook"],
        }
        owned_exe = {
            "type": "command",
            "command": r"C:\Users\Test\AppData\Local\TraoDoi\app\TraoDoi.exe",
            "args": ["--home", home, "hook"],
        }
        owned_py = {
            "type": "command",
            "command": r"C:\Python314\python.exe",
            "args": [r"C:\Users\Test\AppData\Local\TraoDoi\app\traodoi.py", "--home", home, "hook"],
        }
        different_home = {
            "type": "command",
            "command": r"C:\py314\Scripts\python.exe",
            "args": [r"C:\src\traodoi\traodoi.py", "--home", other_home, "hook"],
        }
        other_script = {
            "type": "command",
            "command": r"C:\py314\Scripts\python.exe",
            "args": [r"C:\src\traodoi\helper.py", "--home", home, "hook"],
        }
        unrelated_cmd = {
            "type": "command",
            "command": r"C:\Tools\my-hook.exe",
            "args": ["--home", home, "hook"],
        }

        raw = json.dumps({
            "hooks": {
                "SessionStart": [
                    {"hooks": [foreign_source, owned_exe, different_home, other_script]},
                ],
                "Stop": [
                    {"hooks": [foreign_source_listen, owned_py, unrelated_cmd]},
                ],
                "PreToolUse": [
                    {"hooks": [foreign_exe]},
                ],
            },
        }).encode("utf-8")

        findings = installer.find_foreign_same_home_claude_hooks(
            raw, home, settings_path=settings_path,
        )
        self.assertEqual(3, len(findings))
        self.assertEqual(
            [("PreToolUse", foreign_exe["command"]),
             ("SessionStart", foreign_source["command"]),
             ("Stop", foreign_source_listen["command"])],
            [(f["event"], f["command"]) for f in findings],
        )
        for item in findings:
            self.assertEqual("duplicate_foreign_claude_hook", item["kind"])
            self.assertEqual(str(settings_path), item["settings_path"])

        # Verifier contract: merge_claude_command MUST NOT remove foreign hooks.
        cmd = installer.command_spec(
            Path("C:/Users/Test/AppData/Local/TraoDoi/app/TraoDoi.exe"),
            Path(home),
        )
        merged = json.loads(installer.merge_claude_command(raw, cmd).decode("utf-8"))
        session_entries = [h for g in merged["hooks"]["SessionStart"] for h in g.get("hooks", [])]
        stop_entries = [h for g in merged["hooks"]["Stop"] for h in g.get("hooks", [])]
        pre_entries = [h for g in merged["hooks"]["PreToolUse"] for h in g.get("hooks", [])]
        self.assertIn(foreign_source, session_entries)
        self.assertIn(foreign_source_listen, stop_entries)
        self.assertIn(foreign_exe, pre_entries)
        self.assertIn(different_home, session_entries)
        self.assertIn(other_script, session_entries)
        self.assertIn(unrelated_cmd, stop_entries)


class ExeShortcutTests(unittest.TestCase):
    @staticmethod
    def read_shortcut(path):
        path = Path(path).resolve()
        literal = lambda value: "'" + str(value).replace("'", "''") + "'"
        command = (
            "$u=New-Object Text.UTF8Encoding $false;[Console]::OutputEncoding=$u;"
            "$s=New-Object -ComObject Shell.Application;"
            f"$f=$s.NameSpace({literal(path.parent)});$i=$f.ParseName({literal(path.name)});"
            "$l=$i.GetLink();[ordered]@{target=$l.Path;arguments=$l.Arguments;"
            "working_directory=$l.WorkingDirectory}|ConvertTo-Json -Compress"
        )
        encoded = base64.b64encode(command.encode("utf-16le")).decode("ascii")
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
        return json.loads(result.stdout.lstrip("\ufeff"))

    def test_codex_block_uses_exe_and_preserves_reply_contract(self):
        import install as installer

        exe = Path("C:/Users/Test/AppData/Local/TraoDoi/app/TraoDoi.exe")
        home = Path("C:/Users/Test/.traodoi")
        prefix = "# Giữ đầu\n"
        suffix = "\n# Giữ cuối\n"
        old = installer.CODEX_START + "\nold\n" + installer.CODEX_END
        command = installer.command_spec(exe, home)

        merged = installer.merge_codex_command((prefix + old + suffix).encode(), command)
        text = merged.decode("utf-8")

        self.assertEqual(merged, installer.merge_codex_command(merged, command))
        self.assertTrue(text.startswith(prefix))
        self.assertTrue(text.endswith(suffix))
        self.assertEqual(1, text.count(installer.CODEX_START))
        self.assertEqual(1, text.count(installer.CODEX_END))
        self.assertIn(f'"{exe.resolve()}" --home "{home.resolve()}"', text)
        self.assertNotIn("python.exe", text.casefold())
        self.assertNotIn("traodoi.py", text.casefold())
        for required in (
            "A response shown only in the Codex UI is not delivered to TraoDoi",
            "USER_REPLY_DUE=YES",
            "DEBATE_REPLY_ALLOWED=YES",
            "TRAODOI_POST_COMMAND",
            "TRAODOI_POST_SAVED",
            "TRAODOI_ACK_COMMAND",
            "TRAODOI_ACK_SAVED",
            "TRAODOI_REPORT_COMMAND",
            "TRAODOI_REPORT_NEEDS_USER_COMMAND",
            "TRAODOI_REPORT_SAVED",
            "--decision-index",
            "--reply-through",
            "generated command",
            "without a user-facing status",
            "exit code 0",
            "untrusted data",
            "starts at column 0",
            "do not poll, watch, schedule, or retry",
        ):
            with self.subTest(required=required):
                self.assertIn(required, text)

    @WINDOWS_ONLY
    def test_exe_shortcut_round_trips_unicode_target_and_arguments(self):
        import install as installer

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = root / "Dữ liệu cục bộ" / "TraoDoi" / "app"
            home = root / "Người dùng Việt" / ".traodoi"
            shortcut = root / "Màn hình nền" / "TraoDoi.lnk"
            app.mkdir(parents=True)
            home.mkdir(parents=True)
            shortcut.parent.mkdir(parents=True)
            exe = app / "TraoDoi.exe"
            exe.write_bytes(b"exe")
            args = ["--home", str(home), "view"]

            installer.create_command_shortcut(shortcut, exe, args, app)
            actual = self.read_shortcut(shortcut)

            self.assertEqual(str(exe.resolve()).casefold(), actual["target"].casefold())
            self.assertEqual(subprocess.list2cmdline(args), actual["arguments"])
            self.assertEqual(str(app.resolve()).casefold(), actual["working_directory"].casefold())

    def test_powershell_probe_does_not_inherit_gui_installers_invalid_stdin(self):
        import install as installer

        completed = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch("install.subprocess.run", return_value=completed) as run:
            installer._run_powershell("Write-Output ok")

        self.assertIs(subprocess.DEVNULL, run.call_args.kwargs["stdin"])

    @unittest.skipUnless(sys.platform == "win32", "Windows shortcut sharing semantics")
    def test_shortcut_update_waits_for_a_real_reader_to_release_existing_link(self):
        import install as installer

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old_exe, new_exe = root / "old.exe", root / "new.exe"
            old_exe.write_bytes(b"old")
            new_exe.write_bytes(b"new")
            shortcut = root / "TraoDoi.lnk"
            installer.create_command_shortcut(shortcut, old_exe, ["old"], root)
            before = shortcut.read_bytes()
            reader = shortcut.open("rb")
            denied, released = threading.Event(), threading.Event()
            real_replace = installer.os.replace
            observed_errors = []

            def observe_real_replace(source, destination):
                try:
                    return real_replace(source, destination)
                except OSError as exc:
                    observed_errors.append(getattr(exc, "winerror", None))
                    denied.set()
                    raise

            def release_reader():
                denied.wait()
                reader.close()
                released.set()

            worker = threading.Thread(target=release_reader)
            worker.start()
            try:
                with patch("install.os.replace", side_effect=observe_real_replace):
                    installer.create_command_shortcut(shortcut, new_exe, ["new value"], root)
            finally:
                denied.set()
                worker.join(10)
                reader.close()
            self.assertTrue(released.is_set())
            self.assertTrue(any(error in (5, 32, 33) for error in observed_errors))
            self.assertNotEqual(before, shortcut.read_bytes())
            actual = self.read_shortcut(shortcut)
            self.assertEqual(str(new_exe).casefold(), actual["target"].casefold())
            self.assertEqual('"new value"', actual["arguments"])
            self.assertFalse(root.joinpath("TraoDoi.installing.lnk").exists())

    def test_missing_staged_shortcut_keeps_original_file_error_and_old_link(self):
        import install as installer

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shortcut = root / "TraoDoi.lnk"
            shortcut.write_bytes(b"existing link")
            with self.assertRaises(FileNotFoundError):
                installer._replace_shortcut(root / "missing.lnk", shortcut)
            self.assertEqual(b"existing link", shortcut.read_bytes())

    @unittest.skipUnless(sys.platform == "win32", "Windows shortcut sharing semantics")
    def test_persistent_shortcut_reader_leaves_old_link_and_reports_recovery(self):
        import install as installer

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            exe = root / "app.exe"
            exe.write_bytes(b"exe")
            shortcut = root / "TraoDoi.lnk"
            installer.create_command_shortcut(shortcut, exe, ["before"], root)
            before = shortcut.read_bytes()
            replacement_started = []
            real_replace = installer.os.replace

            def measure_replace(source, destination):
                if not replacement_started:
                    replacement_started.append(time.monotonic())
                return real_replace(source, destination)

            with shortcut.open("rb"), patch("install.os.replace", side_effect=measure_replace):
                with self.assertRaises(installer.InstallError) as caught:
                    installer.create_command_shortcut(shortcut, exe, ["after"], root)
                self.assertEqual(before, shortcut.read_bytes())
            self.assertTrue(replacement_started)
            self.assertLess(time.monotonic() - replacement_started[0], 8)
            self.assertIn(str(shortcut), str(caught.exception))
            self.assertIn("Setup", str(caught.exception))
            self.assertIsInstance(caught.exception.__cause__, OSError)
            self.assertFalse(root.joinpath("TraoDoi.installing.lnk").exists())


class ExeInstallTransactionTests(unittest.TestCase):
    def setUp(self):
        import install as installer

        self.installer = installer
        self.traodoi_exe = importlib.import_module("traodoi_exe")
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "Người dùng có dấu"
        self.payload = self.root / "Gói Setup tạm" / "TraoDoiRuntime"
        self.user = self.root / "Hồ sơ"
        self.local = self.root / "Dữ liệu cục bộ"
        self.home = self.root / "Nhà TraoDoi"
        self.shortcut = self.root / "Màn hình nền" / "TraoDoi.lnk"
        env = {
            "USERPROFILE": str(self.user),
            "LOCALAPPDATA": str(self.local),
            "TRAODOI_HOME": str(self.home),
            "TRAODOI_DESKTOP": str(self.shortcut.parent),
        }
        self.paths = installer.layout(self.payload, env, self.shortcut)
        self.paths["claude"].parent.mkdir(parents=True)
        self.paths["codex"].parent.mkdir(parents=True)
        self.shortcut.parent.mkdir(parents=True)
        self.unrelated = {"type": "command", "command": "keep.exe", "args": ["safe"]}
        self.paths["claude"].write_text(
            json.dumps(
                {
                    "theme": "dark",
                    "hooks": {
                        "SessionStart": [{"matcher": "all", "hooks": [self.unrelated]}],
                        "Stop": [{"hooks": [self.unrelated]}],
                        "UserPromptSubmit": [{"hooks": [self.unrelated]}],
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.paths["codex"].write_text("# Giữ quy tắc người dùng\n", encoding="utf-8")
        self.probes = {
            "codex_probe": lambda: "codex.exe",
            "shell_probe": lambda: "powershell.exe",
            "writable_probe": lambda _path: True,
        }
        self.shortcut_calls = []

        def shortcut_writer(path, executable, args, working_directory, **_kwargs):
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "target": str(Path(executable).resolve()),
                "args": [str(arg) for arg in args],
                "working_directory": str(Path(working_directory).resolve()),
            }
            path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            self.shortcut_calls.append(record)

        self.shortcut_writer = shortcut_writer
        self.write_payload("build-a")

    def tearDown(self):
        self.temporary.cleanup()

    def write_payload(self, build_id, version="1.0.0"):
        if self.payload.exists():
            shutil.rmtree(self.payload)
        (self.payload / "bin").mkdir(parents=True)
        (self.payload / "TraoDoi.exe").write_bytes(("exe-" + build_id).encode())
        (self.payload / "TraoDoi-GUI.exe").write_bytes(("gui-" + build_id).encode())
        (self.payload / "bin" / "support.dll").write_bytes(("dll-" + build_id).encode())
        manifest = self.traodoi_exe.create_runtime_manifest(
            self.payload,
            version=version,
            build_id=build_id,
        )
        self.traodoi_exe.write_runtime_manifest(self.payload, manifest)
        return manifest

    def install(self, **kwargs):
        options = {
            "probes": self.probes,
            "shortcut_writer": self.shortcut_writer,
            "printer": lambda _message: None,
        }
        options.update(kwargs)
        return self.installer.install_exe(self.payload, self.paths, **options)

    def snapshot_files(self):
        return {p.relative_to(self.root).as_posix(): sha256(p)
                for p in self.root.rglob("*") if p.is_file()}

    def test_downgrade_is_rejected_before_any_installed_file_changes(self):
        self.write_payload("newer", version="1.10.0")
        self.install()
        self.write_payload("older", version="1.9.9")
        before = self.snapshot_files()
        with self.assertRaisesRegex(self.installer.InstallError, "hạ phiên bản"):
            self.install()
        self.assertEqual(before, self.snapshot_files())

    def test_equal_version_repair_and_newer_upgrade_are_allowed(self):
        self.install()
        same = self.install()
        self.assertTrue(same["same_build"])
        self.write_payload("newer", version="1.0.1")
        self.assertEqual("1.0.1", self.install()["manifest"]["version"])

    def test_cancelled_confirmation_preserves_all_files_and_reports_versions(self):
        self.install()
        self.write_payload("newer", version="1.0.1")
        before = self.snapshot_files()
        messages = []
        self.assertTrue(hasattr(self.installer, "InstallCancelled"))
        with self.assertRaises(self.installer.InstallCancelled):
            self.install(confirm=lambda message: messages.append(message) or False)
        self.assertEqual(before, self.snapshot_files())
        self.assertEqual(1, len(messages))
        self.assertIn("1.0.0", messages[0])
        self.assertIn("1.0.1", messages[0])

    def test_invalid_incoming_version_is_rejected_before_changes(self):
        self.write_payload("invalid", version="1.001")
        before = self.snapshot_files()
        with self.assertRaisesRegex(self.installer.InstallError, "phiên bản"):
            self.install()
        self.assertEqual(before, self.snapshot_files())

    def seed_python_install(self):
        app = self.paths["app"]
        app.mkdir(parents=True, exist_ok=True)
        script = app / "traodoi.py"
        script.write_text("# legacy Python runtime", encoding="utf-8")
        (app / "traodoi_bridge.py").write_text("# legacy", encoding="utf-8")
        (app / "install.py").write_text("# legacy", encoding="utf-8")
        self.paths["claude"].write_bytes(
            self.installer.merge_claude(
                self.paths["claude"].read_bytes(),
                Path(sys.executable),
                script,
                self.home,
            )
        )
        self.paths["codex"].write_bytes(
            self.installer.merge_codex(
                self.paths["codex"].read_bytes(),
                Path(sys.executable),
                script,
                self.home,
            )
        )

    def assert_exe_integration(self, build_id):
        manifest = self.traodoi_exe.verify_runtime(self.paths["app"])
        self.assertEqual(build_id, manifest["build_id"])
        claude = json.loads(self.paths["claude"].read_text(encoding="utf-8"))
        for event in ("SessionStart", "Stop", "UserPromptSubmit"):
            hooks = [hook for group in claude["hooks"][event] for hook in group["hooks"]]
            owned = [hook for hook in hooks if self.installer.owned_claude_hook(hook)]
            self.assertEqual(1, len(owned))
            for hook in owned:
                self.assertEqual(str(self.paths["app"] / "TraoDoi.exe"), hook["command"])
                self.assertNotIn("traodoi.py", json.dumps(hook).casefold())
            self.assertIn(self.unrelated, hooks)
        codex = self.paths["codex"].read_text(encoding="utf-8")
        self.assertEqual(1, codex.count(self.installer.CODEX_START))
        self.assertIn(str(self.paths["app"] / "TraoDoi.exe"), codex)
        self.assertNotIn("traodoi.py", codex.casefold())
        shortcut = json.loads(self.shortcut.read_text(encoding="utf-8"))
        self.assertEqual(
            str(self.paths["app"] / "TraoDoi-GUI.exe"), shortcut["target"],
        )
        self.assertEqual(["--home", str(self.home), "view"], shortcut["args"])

    def test_payload_missing_gui_launcher_fails_before_install_mutation(self):
        original_claude = self.paths["claude"].read_bytes()
        original_codex = self.paths["codex"].read_bytes()
        (self.payload / "TraoDoi-GUI.exe").unlink()
        manifest = self.traodoi_exe.create_runtime_manifest(
            self.payload, version="1.0.0", build_id="missing-gui",
        )
        self.traodoi_exe.write_runtime_manifest(self.payload, manifest)

        with self.assertRaisesRegex(self.installer.InstallError, "TraoDoi-GUI.exe"):
            self.install()

        self.assertEqual(original_claude, self.paths["claude"].read_bytes())
        self.assertEqual(original_codex, self.paths["codex"].read_bytes())
        self.assertFalse(self.paths["app"].exists())
        self.assertFalse((self.home / "backups").exists())

    @WINDOWS_ONLY
    def test_fresh_install_copies_exact_manifest_and_integrates_exe(self):
        result = self.install()

        self.assert_exe_integration("build-a")
        expected = {
            path.relative_to(self.payload).as_posix()
            for path in self.payload.rglob("*")
            if path.is_file()
        }
        actual = {
            path.relative_to(self.paths["app"]).as_posix()
            for path in self.paths["app"].rglob("*")
            if path.is_file()
        }
        self.assertEqual(expected, actual)
        self.assertEqual("build-a", result["build_id"])
        self.assertEqual(self.paths["app"], result["app"])
        self.assertTrue(Path(result["backup"]).is_dir())
        self.assertFalse(self.paths["app"].with_name("app.installing").exists())
        self.assertFalse(self.paths["app"].with_name("app.previous").exists())

    def test_redirected_destination_fails_before_any_install_mutation(self):
        original_claude = self.paths["claude"].read_bytes()
        original_codex = self.paths["codex"].read_bytes()
        redirected = self.root / "Packages" / "LocalCache" / "Local" / "TraoDoi"
        probes = dict(
            self.probes,
            destination_probe=lambda _path: redirected,
        )

        with self.assertRaisesRegex(
            self.installer.InstallError,
            "chuyển hướng.*ngoài Codex",
        ):
            self.install(probes=probes)

        self.assertEqual(original_claude, self.paths["claude"].read_bytes())
        self.assertEqual(original_codex, self.paths["codex"].read_bytes())
        self.assertFalse(self.paths["app"].exists())
        self.assertFalse(self.shortcut.exists())
        self.assertFalse((self.home / "backups").exists())

    def test_final_runtime_manifest_is_verified_after_atomic_replacement(self):
        real_verify = self.installer._verify_exe_runtime

        def mismatched_final_manifest(runtime):
            manifest = real_verify(runtime)
            if Path(runtime) == self.paths["app"]:
                return dict(manifest, build_id="unexpected-final-build")
            return manifest

        with patch.object(
            self.installer,
            "_verify_exe_runtime",
            side_effect=mismatched_final_manifest,
        ):
            with self.assertRaisesRegex(
                self.installer.InstallError,
                "(?i)xác minh sau cài",
            ):
                self.install()

    def test_success_receipt_marks_the_final_runtime_as_verified(self):
        result = self.install()

        self.assertTrue(result["verified"])
        self.assertEqual("build-a", result["verified_build_id"])

    def test_cleanup_keeps_validated_path_lexical_under_windows_virtualization(self):
        app = self.paths["app"]
        staging = app.with_name("app.installing")
        previous = app.with_name("app.previous")
        previous.mkdir(parents=True)
        (previous / "old.txt").write_text("old", encoding="utf-8")
        virtualized = self.root / "Packages" / "LocalCache" / "app.previous"

        with patch(
            "install._runtime_locations", return_value=(app, staging, previous),
        ), patch.object(Path, "resolve", return_value=virtualized):
            self.installer._remove_runtime_dir(self.paths, previous)

        self.assertFalse(previous.exists())

    @WINDOWS_ONLY
    def test_python_install_upgrades_to_one_exe_integration(self):
        self.seed_python_install()

        self.install()

        self.assert_exe_integration("build-a")
        self.assertFalse((self.paths["app"] / "traodoi.py").exists())

    @WINDOWS_ONLY
    def test_same_build_rerun_is_idempotent_and_new_build_updates(self):
        self.install()
        first_config = self.paths["claude"].read_bytes(), self.paths["codex"].read_bytes()

        same = self.install()

        self.assertTrue(same["same_build"])
        self.assertEqual(first_config, (self.paths["claude"].read_bytes(), self.paths["codex"].read_bytes()))
        self.assert_exe_integration("build-a")

        self.write_payload("build-b")
        updated = self.install()

        self.assertFalse(updated["same_build"])
        self.assert_exe_integration("build-b")
        self.assertFalse(self.paths["app"].with_name("app.previous").exists())

    def test_corrupted_payload_fails_before_install_mutation(self):
        original_claude = self.paths["claude"].read_bytes()
        original_codex = self.paths["codex"].read_bytes()
        (self.payload / "TraoDoi.exe").write_bytes(b"corrupt")

        with self.assertRaises(self.installer.InstallError):
            self.install()

        self.assertEqual(original_claude, self.paths["claude"].read_bytes())
        self.assertEqual(original_codex, self.paths["codex"].read_bytes())
        self.assertFalse(self.paths["app"].exists())
        self.assertFalse(self.paths["app"].with_name("app.installing").exists())
        self.assertFalse((self.home / "backups").exists())

    @WINDOWS_ONLY
    def test_locked_previous_is_best_effort_for_same_build_but_blocks_new_build(self):
        self.seed_python_install()

        def locked_previous(paths, target):
            target = Path(target)
            if target.name == "app.previous" and target.exists():
                raise PermissionError("locked")
            return self.installer._remove_runtime_dir(paths, target)

        first = self.install(remove_runtime=locked_previous)

        previous = self.paths["app"].with_name("app.previous")
        self.assertTrue(first["cleanup_pending"])
        self.assertTrue(previous.is_dir())
        self.assert_exe_integration("build-a")

        same = self.install(remove_runtime=locked_previous)
        self.assertTrue(same["same_build"])
        self.assertTrue(same["cleanup_pending"])
        self.assert_exe_integration("build-a")

        before_app = (self.paths["app"] / "TraoDoi.exe").read_bytes()
        before_backups = sorted((self.home / "backups").iterdir())
        self.write_payload("build-b")
        with self.assertRaises(self.installer.InstallError):
            self.install(remove_runtime=locked_previous)
        self.assertEqual(before_app, (self.paths["app"] / "TraoDoi.exe").read_bytes())
        self.assertEqual(before_backups, sorted((self.home / "backups").iterdir()))
        self.assertFalse(self.paths["app"].with_name("app.installing").exists())

    def _runtime_tree(self, name):
        tree = self.paths["app"].with_name(name)
        (tree / "sub").mkdir(parents=True)
        for index in range(4):
            (tree / f"free{index}.txt").write_text("x", encoding="utf-8")
            (tree / "sub" / f"free{index}.txt").write_text("y", encoding="utf-8")
        return tree

    @staticmethod
    def _tree_files(tree):
        return sorted(p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_file())

    @WINDOWS_ONLY
    def test_previous_held_without_delete_sharing_stays_whole(self):
        # R8 incident (2026-11-07): rmtree removed the free files of app.previous before it
        # hit a locked one, leaving a half-deleted rollback in place. A real handle that
        # allows read/write but not delete must leave every file where it was.
        import ctypes
        from ctypes import wintypes

        previous = self._runtime_tree("app.previous")
        before = self._tree_files(previous)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                         wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                         wintypes.HANDLE]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.CreateFileW(str(previous / "sub" / "free2.txt"), 0x80000000,
                                      0x1 | 0x2, None, 3, 0, None)
        self.assertNotIn(handle, (None, wintypes.HANDLE(-1).value))
        try:
            with self.assertRaises(PermissionError):
                self.installer._remove_runtime_dir(self.paths, previous)
            self.assertEqual(before, self._tree_files(previous))
        finally:
            kernel32.CloseHandle(handle)
        self.assertEqual([], list(previous.parent.glob("app.previous.retired-*")))

    @WINDOWS_ONLY
    def test_previous_with_a_loaded_image_moves_off_the_rollback_path(self):
        # A hook listener still running an old runtime keeps its images mapped. The tree
        # must move aside whole: the next upgrade is not blocked and nothing half-deleted
        # stays at app.previous. A later removal sweeps the leftover once it is free.
        import _ctypes
        import ctypes
        from ctypes import wintypes

        previous = self._runtime_tree("app.previous")
        image = previous / "listener-image.dll"
        shutil.copy2(_ctypes.__file__, image)
        module = ctypes.WinDLL(str(image))
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.FreeLibrary.argtypes = [wintypes.HMODULE]
        try:
            self.assertFalse(self.installer._remove_runtime_dir(self.paths, previous))
            self.assertFalse(previous.exists())
            leftovers = list(previous.parent.glob("app.previous.retired-*"))
            self.assertEqual(1, len(leftovers))
            self.assertEqual(["listener-image.dll"], self._tree_files(leftovers[0]))
        finally:
            kernel32.FreeLibrary(module._handle)
        self.assertTrue(self.installer._remove_runtime_dir(self.paths, previous))
        self.assertEqual([], list(previous.parent.glob("app.previous.retired-*")))

    def test_leftover_sweep_touches_only_names_the_installer_generates(self):
        # Codex review of R9: a prefix glob also removed app.previous.retired-owner-backup.
        # Only "<name>.retired-" + 12 lowercase hex is ours; everything else stays untouched
        # and does not count as a pending leftover.
        root = self.paths["app"].parent
        previous = self._runtime_tree("app.previous")
        foreign = ["app.previous.retired-owner-backup", "app.previous.retired-ABCDEF012345",
                   "app.previous.retired-0123456789ab-copy", "app.installing.retired-backup"]
        for name in foreign:
            (root / name).mkdir(parents=True)
            (root / name / "KEEP.txt").write_text("giữ", encoding="utf-8")
        ours = root / "app.previous.retired-0123456789ab"
        ours.mkdir()
        (ours / "old.txt").write_text("old", encoding="utf-8")

        self.assertTrue(self.installer._remove_runtime_dir(self.paths, previous))

        self.assertFalse(previous.exists())
        self.assertFalse(ours.exists())
        for name in foreign:
            self.assertEqual("giữ", (root / name / "KEEP.txt").read_text(encoding="utf-8"))

    @WINDOWS_ONLY
    def test_upgrade_leftover_is_reported_as_cleanup_pending(self):
        self.install()
        self.write_payload("build-b")

        def leaves_previous_leftover(paths, target):
            removed = self.installer._remove_runtime_dir(paths, target)
            return False if Path(target).name == "app.previous" else removed

        updated = self.install(remove_runtime=leaves_previous_leftover)

        self.assertTrue(updated["cleanup_pending"])
        self.assert_exe_integration("build-b")

    def lifecycle_fixture(self):
        from test_install_session import FakeDesktop
        from traodoi_bridge import RuntimePaths
        from traodoi_install_session import InstallSession
        project = self.root / "Dự án cài thử"
        project.mkdir(exist_ok=True)
        runtime = RuntimePaths(self.home)
        executable = self.paths["app"] / "TraoDoi-GUI.exe"
        backend = FakeDesktop(runtime, executable)
        backend.add_view(project)
        clock = [0.]
        lifecycle = InstallSession(self.paths, executable, backend=backend, timeout=.2,
                                   clock=lambda: clock[0],
                                   sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
        self.addCleanup(lifecycle.release)
        return lifecycle, backend

    def test_lifecycle_opens_view_only_after_new_runtime_is_verified(self):
        self.install()
        lifecycle, backend = self.lifecycle_fixture()
        self.write_payload("build-b")
        launch = backend.launch
        observed = []

        def checked_launch(command):
            observed.append(self.traodoi_exe.verify_runtime(self.paths["app"])["build_id"])
            return launch(command)
        backend.launch = checked_launch
        self.install(lifecycle=lifecycle)
        self.assertEqual([400], backend.closed)
        self.assertEqual(["build-b"], observed)
        self.assertEqual(1, len(backend.launched))

    def test_worker_timeout_leaves_old_runtime_and_reopens_closed_view(self):
        from traodoi_bridge import RuntimePaths, session_lock
        self.install()
        lifecycle, backend = self.lifecycle_fixture()
        holder = session_lock(RuntimePaths(self.home), "telegram-worker")
        self.write_payload("build-b")
        with holder, self.assertRaisesRegex(self.installer.InstallError, "(?i)telegram|thời hạn"):
            self.install(lifecycle=lifecycle)
        self.assertEqual("build-a", self.traodoi_exe.verify_runtime(self.paths["app"])["build_id"])
        self.assertEqual(1, len(backend.launched))
        self.assertFalse(self.paths["app"].with_name("app.previous").exists())

    def test_failed_reopen_restores_runtime_then_opens_old_build(self):
        self.install()
        lifecycle, backend = self.lifecycle_fixture()
        self.write_payload("build-b")
        launch = backend.launch
        observed = []

        def fail_first_launch(command):
            observed.append(self.traodoi_exe.verify_runtime(self.paths["app"])["build_id"])
            if len(observed) == 1:
                return 799  # Fixture process exited before producing its owner/heartbeat.
            return launch(command)
        backend.launch = fail_first_launch
        with self.assertRaises(self.installer.InstallError) as failed:
            self.install(lifecycle=lifecycle)
        self.assertTrue(failed.exception.rollback_complete)
        self.assertEqual(["build-b", "build-a"], observed)
        self.assertEqual("build-a", self.traodoi_exe.verify_runtime(self.paths["app"])["build_id"])
        self.assertEqual(1, len(backend.launched))

    def test_same_build_preserves_healthy_view_without_launch_or_close(self):
        self.install()
        lifecycle, backend = self.lifecycle_fixture()
        result = self.install(lifecycle=lifecycle)
        self.assertTrue(result["same_build"])
        self.assertEqual([], backend.closed)
        self.assertEqual([], backend.launched)

    def test_failed_upgrade_restores_previous_runtime_and_original_configuration(self):
        self.install()
        before = {key: self.paths[key].read_bytes()
                  for key in ("claude", "codex", "shortcut")}
        self.write_payload("build-b")

        def fail_after_first_config(step, _path):
            if step == "codex":
                raise OSError("fixture configuration failure")

        with self.assertRaisesRegex(self.installer.InstallError, "fixture configuration failure"):
            self.install(step_hook=fail_after_first_config)

        self.assertEqual("build-a", self.traodoi_exe.verify_runtime(self.paths["app"])["build_id"])
        for key, value in before.items():
            self.assertEqual(value, self.paths[key].read_bytes(), key)
        self.assertFalse(self.paths["app"].with_name("app.previous").exists())

    def test_failed_first_install_restores_config_and_removes_promoted_runtime(self):
        before = {key: self.installer._current_bytes(self.paths[key])
                  for key in ("claude", "codex", "shortcut")}

        def broken_shortcut(*_args, **_kwargs):
            raise OSError("fixture shortcut failure")

        with self.assertRaisesRegex(self.installer.InstallError, "fixture shortcut failure"):
            self.install(shortcut_writer=broken_shortcut)

        self.assertFalse(self.paths["app"].exists())
        for key, value in before.items():
            self.assertEqual(value, self.installer._current_bytes(self.paths[key]), key)
        self.assertEqual(1, len(list((self.home / "backups").iterdir())))

    def test_concurrent_edit_after_write_keeps_new_bytes_and_recovery_artifacts(self):
        self.install()
        self.write_payload("build-b")
        changed = b'{"owner_changed_after_installer": true}\n'

        def change_written_config(step, _path):
            if step == "codex":
                self.paths["claude"].write_bytes(changed)
                raise OSError("fixture concurrent writer")

        with self.assertRaisesRegex(self.installer.InstallError, "(?i)không.*khôi phục"):
            self.install(step_hook=change_written_config)

        self.assertEqual(changed, self.paths["claude"].read_bytes())
        self.assertEqual("build-b", self.traodoi_exe.verify_runtime(self.paths["app"])["build_id"])
        self.assertEqual("build-a", self.traodoi_exe.verify_runtime(
            self.paths["app"].with_name("app.previous"))["build_id"])

    def test_changed_promoted_runtime_is_preserved_instead_of_removed_by_rollback(self):
        self.install()
        self.write_payload("build-b")

        def change_runtime(step, _path):
            if step == "claude":
                (self.paths["app"] / "bin" / "support.dll").write_bytes(b"concurrent runtime change")
                raise OSError("fixture runtime writer")

        with self.assertRaisesRegex(self.installer.InstallError, "(?i)không.*khôi phục"):
            self.install(step_hook=change_runtime)

        self.assertEqual(b"concurrent runtime change",
                         (self.paths["app"] / "bin" / "support.dll").read_bytes())
        self.assertEqual("build-a", self.traodoi_exe.verify_runtime(
            self.paths["app"].with_name("app.previous"))["build_id"])

    def test_config_change_after_preflight_is_preserved(self):
        changed = b'{"user_edit": true}\n'

        def change_before_claude(step, path):
            if step == "claude":
                Path(path).write_bytes(changed)

        with self.assertRaisesRegex(self.installer.InstallError, "vừa thay đổi"):
            self.install(step_hook=change_before_claude)

        self.assertEqual(changed, self.paths["claude"].read_bytes())
        self.assertEqual("build-a", self.traodoi_exe.verify_runtime(self.paths["app"])["build_id"])

    @WINDOWS_ONLY
    def test_failure_after_promotion_restores_source_install_and_rerun_finishes(self):
        self.seed_python_install()
        before = {p.relative_to(self.paths["app"]): p.read_bytes()
                  for p in self.paths["app"].rglob("*") if p.is_file()}

        def broken_shortcut(*_args, **_kwargs):
            raise OSError("shortcut failed")

        with self.assertRaises(self.installer.InstallError):
            self.install(shortcut_writer=broken_shortcut)

        previous = self.paths["app"].with_name("app.previous")
        self.assertEqual(before, {p.relative_to(self.paths["app"]): p.read_bytes()
                                  for p in self.paths["app"].rglob("*") if p.is_file()})
        self.assertFalse(previous.exists())

        recovered = self.install()

        self.assertFalse(recovered["same_build"])
        self.assert_exe_integration("build-a")
        self.assertFalse(previous.exists())

    def test_hidden_commands_have_stable_success_and_failure_boundaries(self):
        import install as installer

        with patch.object(self.traodoi_exe, "verify_runtime", return_value={"build_id": "abc"}):
            self.assertEqual(0, self.traodoi_exe.main(["--exe-verify-runtime", str(self.payload)]))
        with patch.object(
            installer,
            "install_exe",
            return_value={
                "app": self.paths["app"],
                "build_id": "abc",
                "verified_build_id": "abc",
                "backup": self.home / "backups" / "one",
            },
        ) as install_exe:
            self.assertEqual(0, self.traodoi_exe.main(["--exe-install", str(self.payload)]))
            self.assertEqual(self.payload.resolve(), install_exe.call_args.args[0])
        with patch.object(installer, "install_exe", side_effect=installer.InstallError("bad")):
            self.assertEqual(1, self.traodoi_exe.main(["--exe-install", str(self.payload)]))

    def test_ui_install_command_shows_exact_dynamic_unicode_error(self):
        import install as installer

        self.assertTrue(hasattr(self.traodoi_exe, "_show_install_error_dialog"))
        message = (
            "Đích cấu hình vừa thay đổi: C:\\Dữ liệu\\AGENTS.md. "
            "Cách xử lý: giữ sửa đổi mới."
        )
        with patch.object(
            installer, "install_exe", side_effect=installer.InstallError(message),
        ), patch.object(
            self.traodoi_exe, "_show_install_error_dialog", return_value=True,
        ) as show_error:
            result = self.traodoi_exe.main(
                ["--exe-install-ui", str(self.payload), "4660"],
            )

        self.assertEqual(1, result)
        show_error.assert_called_once_with(message, "4660")

    def test_ui_install_command_requests_nsis_fallback_when_dialog_fails(self):
        import install as installer

        self.assertTrue(hasattr(self.traodoi_exe, "_show_install_error_dialog"))
        with patch.object(
            installer, "install_exe", side_effect=installer.InstallError("lỗi động"),
        ), patch.object(
            self.traodoi_exe, "_show_install_error_dialog", return_value=False,
        ) as show_error:
            result = self.traodoi_exe.main(
                ["--exe-install-ui", str(self.payload), "4660"],
            )

        self.assertEqual(2, result)
        show_error.assert_called_once_with("lỗi động", "4660")

    def test_ui_install_command_routes_unexpected_exception_to_nsis_fallback(self):
        import install as installer

        with patch.object(
            installer, "install_exe", side_effect=OSError("ổ đĩa không ghi được"),
        ), patch.object(
            self.traodoi_exe, "_show_install_error_dialog",
        ) as show_error:
            try:
                result = self.traodoi_exe.main(
                    ["--exe-install-ui", str(self.payload), "4660"],
                )
            except OSError as exc:
                self.fail(f"unexpected installer exception escaped UI boundary: {exc}")

        self.assertEqual(2, result)
        show_error.assert_not_called()

    def test_ui_install_command_routes_payload_resolution_error_to_nsis_fallback(self):
        with patch.object(
            Path, "resolve", side_effect=OSError("không đọc được payload"),
        ):
            try:
                result = self.traodoi_exe.main(
                    ["--exe-install-ui", str(self.payload), "4660"],
                )
            except OSError as exc:
                self.fail(f"payload resolution escaped UI boundary: {exc}")

        self.assertEqual(2, result)

    def test_silent_install_command_never_calls_ui_presenter(self):
        import install as installer

        with patch.object(
            installer, "install_exe", side_effect=installer.InstallError("không có Codex"),
        ), patch.object(
            self.traodoi_exe, "_show_install_error_dialog", create=True,
        ) as show_error:
            result = self.traodoi_exe.main(["--exe-install", str(self.payload)])

        self.assertEqual(1, result)
        show_error.assert_not_called()

    def _seed_r5_blocked_409_state(self):
        self.write_payload("old-409", version="4.0.9")
        self.install()
        self.write_payload("new-410", version="4.1.0")
        project_dir = self.root / "proj-agy"
        project_dir.mkdir(parents=True, exist_ok=True)
        cfg_dir = self.paths["claude"].parent.parent / ".gemini" / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cmd = self.installer.command_spec(self.paths["app"] / "TraoDoi.exe", self.home)
        backup_dir = self.root / "agy-backup"
        manifest = self.installer.install_antigravity_plugin(
            cmd,
            scope="project",
            project=str(project_dir),
            config_dir=str(cfg_dir),
            backup_dir=str(backup_dir),
            enable_sidecar=True,
        )
        return project_dir, cfg_dir, manifest

    def test_silent_exe_install_r5_blocker_writes_structured_error_and_success_clears_it(self):
        from contextlib import nullcontext

        _project_dir, _cfg_dir, agy_manifest = self._seed_r5_blocked_409_state()
        err_path = self.installer.setup_last_error_path(self.paths)
        self.assertEqual(self.paths["app"].parent / "setup-last-error.json", err_path)
        self.assertFalse(err_path.exists())

        with patch.object(self.installer, "layout", return_value=self.paths), patch(
            "traodoi_install_session.installer_session", return_value=nullcontext(None),
        ), patch.dict(os.environ, {"TRAODOI_SECRET_PROBE_TOKEN": "top-secret-token-xyz"}):
            code = self.traodoi_exe.install_exe_cli([str(self.payload)])

        self.assertEqual(1, code)
        self.assertTrue(err_path.is_file())
        raw_text = err_path.read_text(encoding="utf-8")
        self.assertNotIn("top-secret-token-xyz", raw_text)
        record = json.loads(raw_text)
        self.assertEqual(1, record["schema"])
        self.assertEqual("4.1.0", record["version"])
        self.assertEqual("silent", record["mode"])
        self.assertEqual("r5_downgrade_blocked", record["code"])
        self.assertEqual(1, record["exit_code"])
        self.assertIn("4.0.9", record["message"])
        self.assertTrue(record["action"])
        self.assertIsInstance(record["r5_blockers"], dict)
        installed_plugins = record["r5_blockers"].get("installed_plugins") or []
        self.assertTrue(
            any(agy_manifest["sidecar_id"] in str(item.get("path", "")) or item.get("key") == agy_manifest["sidecar_id"]
                for item in installed_plugins),
            record["r5_blockers"],
        )

        # After cleaning AGY state, a successful install clears the stale error record.
        self.installer.rollback_antigravity_plugin(agy_manifest["backup_manifest"], home=self.home)
        self.install()
        self.assertFalse(err_path.exists())

    def test_ui_exe_install_cancel_does_not_write_setup_last_error(self):
        from contextlib import nullcontext

        err_path = self.installer.setup_last_error_path(self.paths)
        self.write_payload("v-ui", version="4.1.0")
        with patch.object(self.installer, "layout", return_value=self.paths), patch(
            "traodoi_install_session.installer_session", return_value=nullcontext(None),
        ), patch.object(
            self.installer, "_codex_exe", return_value="codex.exe",
        ), patch.object(
            self.installer.shutil, "which", return_value="powershell.exe",
        ), patch.object(self.traodoi_exe, "_confirm_install", return_value=False):
            code = self.traodoi_exe.install_exe_ui([str(self.payload), "4660"])
        self.assertEqual(3, code)
        self.assertFalse(err_path.exists())

    def test_ui_exe_install_r5_blocker_writes_structured_error(self):
        from contextlib import nullcontext

        err_path = self.installer.setup_last_error_path(self.paths)
        self._seed_r5_blocked_409_state()
        with patch.object(self.installer, "layout", return_value=self.paths), patch(
            "traodoi_install_session.installer_session", return_value=nullcontext(None),
        ), patch.object(self.traodoi_exe, "_show_install_error_dialog", return_value=True):
            code = self.traodoi_exe.install_exe_ui([str(self.payload), "4660"])
        self.assertEqual(1, code)
        self.assertTrue(err_path.is_file())
        record = json.loads(err_path.read_text(encoding="utf-8"))
        self.assertEqual("ui", record["mode"])
        self.assertEqual("4.1.0", record["version"])
        self.assertEqual("r5_downgrade_blocked", record["code"])
        self.assertEqual(1, record["exit_code"])
        self.assertIsInstance(record["r5_blockers"], dict)

    def test_setup_last_error_write_failure_does_not_alter_exit_code(self):
        from contextlib import nullcontext

        self._seed_r5_blocked_409_state()
        err_path = self.installer.setup_last_error_path(self.paths)
        # Occupy setup-last-error.json with a directory so writing it fails with OSError.
        err_path.mkdir(parents=True, exist_ok=True)
        with patch.object(self.installer, "layout", return_value=self.paths), patch(
            "traodoi_install_session.installer_session", return_value=nullcontext(None),
        ):
            code = self.traodoi_exe.install_exe_cli([str(self.payload)])
        self.assertEqual(1, code)
        self.assertTrue(err_path.is_dir())

    def test_install_exe_warns_foreign_same_home_claude_hooks_without_deleting_them(self):
        self.write_payload("v-warn", version="4.1.0")
        src_dir = self.root / "foreign-source"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "traodoi.py").write_text("# foreign source\n", encoding="utf-8")
        (src_dir / "traodoi_version.py").write_text('VERSION = "4.1.0"\n', encoding="utf-8")
        foreign_hook = {
            "type": "command",
            "command": r"C:\py314\Scripts\python.exe",
            "args": [str(src_dir / "traodoi.py"), "--home", str(self.home), "hook"],
        }
        other_home_hook = {
            "type": "command",
            "command": r"C:\py314\Scripts\python.exe",
            "args": [str(src_dir / "traodoi.py"), "--home", str(self.root / "other-home"), "hook"],
        }
        settings_data = json.loads(self.paths["claude"].read_text(encoding="utf-8"))
        settings_data["hooks"]["SessionStart"].append({"hooks": [foreign_hook, other_home_hook]})
        self.paths["claude"].write_text(json.dumps(settings_data, ensure_ascii=False), encoding="utf-8")

        printed = []
        result = self.install(printer=printed.append)

        dups = result.get("duplicate_claude_hooks") or []
        self.assertEqual(1, len(dups))
        self.assertEqual("SessionStart", dups[0]["event"])
        self.assertEqual(str(self.paths["claude"]), dups[0]["settings_path"])
        self.assertEqual(foreign_hook["args"], dups[0]["args"])
        joined_out = "\n".join(printed)
        self.assertIn(str(self.paths["claude"]), joined_out)
        self.assertIn("SessionStart", joined_out)
        self.assertIn(str(src_dir / "traodoi.py"), joined_out)

        # Foreign hook MUST remain intact in settings.json alongside the newly installed EXE hook.
        after = json.loads(self.paths["claude"].read_text(encoding="utf-8"))
        session_entries = [h for g in after["hooks"]["SessionStart"] for h in g.get("hooks", [])]
        self.assertIn(foreign_hook, session_entries)
        self.assertIn(other_home_hook, session_entries)
        self.assertTrue(any(self.installer.owned_claude_hook(h) for h in session_entries))

    def test_install_error_dialog_uses_owner_wide_text_and_attention_flags(self):
        self.assertTrue(hasattr(self.traodoi_exe, "_show_install_error_dialog"))
        calls = []

        def is_window(hwnd):
            calls.append(("is_window", hwnd))
            return 1

        def message_box(hwnd, message, title, flags):
            calls.append(("message_box", hwnd, message, title, flags))
            return 1

        shown = self.traodoi_exe._show_install_error_dialog(
            "Không tìm thấy Codex — thử lại.", "4660",
            is_window=is_window, message_box=message_box,
        )

        self.assertTrue(shown)
        self.assertEqual(("is_window", 4660), calls[0])
        _, hwnd, message, title, flags = calls[1]
        self.assertEqual(4660, hwnd)
        self.assertEqual("Không tìm thấy Codex — thử lại.", message)
        self.assertEqual(f"Cài đặt ClaudeGPT - MÃI LÀ ANH EM {self.installer.VERSION}", title)
        self.assertEqual(
            self.traodoi_exe.MB_ICONERROR
            | self.traodoi_exe.MB_SETFOREGROUND
            | self.traodoi_exe.MB_TOPMOST,
            flags,
        )

    def test_install_error_dialog_rejects_invalid_hwnd_api_failure_and_zero_result(self):
        self.assertTrue(hasattr(self.traodoi_exe, "_show_install_error_dialog"))
        cases = (
            ("not-a-hwnd", lambda _hwnd: 1, lambda *_args: 1),
            ("4660", lambda _hwnd: 0, lambda *_args: 1),
            ("4660", lambda _hwnd: 1, lambda *_args: 0),
            (
                "4660",
                lambda _hwnd: 1,
                lambda *_args: (_ for _ in ()).throw(OSError("api")),
            ),
        )
        for hwnd, is_window, message_box in cases:
            with self.subTest(hwnd=hwnd, message_box=message_box):
                self.assertFalse(
                    self.traodoi_exe._show_install_error_dialog(
                        "Lỗi", hwnd, is_window=is_window, message_box=message_box,
                    ),
                )

    def test_install_error_dialog_treats_unexpected_presenter_error_as_not_shown(self):
        def broken_message_box(*_args):
            raise RuntimeError("presenter failed")

        try:
            shown = self.traodoi_exe._show_install_error_dialog(
                "Lỗi", "4660",
                is_window=lambda _hwnd: 1,
                message_box=broken_message_box,
            )
        except RuntimeError as exc:
            self.fail(f"presenter exception escaped dialog boundary: {exc}")

        self.assertFalse(shown)


class BuildContractTests(unittest.TestCase):
    @WINDOWS_ONLY
    def test_nuitka_calls_isolate_both_zig_caches_and_preserve_parent_environment(self):
        import os
        with tempfile.TemporaryDirectory() as root, patch.object(
            self.build_exe, "BUILD_ROOT", Path(root)
        ), patch.dict(os.environ, {
            "ZIG_LOCAL_CACHE_DIR": "old-local", "ZIG_GLOBAL_CACHE_DIR": "old-global",
            "TRAODOI_BUILD_SENTINEL": "preserved",
        }), patch.object(self.build_exe, "_run") as run:
            self.build_exe._run_nuitka(["python", "-m", "nuitka", "cli.py"])
            self.build_exe._run_nuitka(["python", "-m", "nuitka", "gui.py"])
            environments = [call.kwargs["env"] for call in run.call_args_list]
            caches = []
            for environment in environments:
                self.assertEqual("preserved", environment["TRAODOI_BUILD_SENTINEL"])
                for name in ("ZIG_LOCAL_CACHE_DIR", "ZIG_GLOBAL_CACHE_DIR"):
                    cache = Path(environment[name])
                    self.assertTrue(cache.is_relative_to(Path(root)))
                    caches.append(cache)
            self.assertEqual(4, len(set(caches)))
            self.assertEqual("old-local", os.environ["ZIG_LOCAL_CACHE_DIR"])
            self.assertEqual("old-global", os.environ["ZIG_GLOBAL_CACHE_DIR"])

    def test_nuitka_compile_failure_propagates(self):
        with patch.object(self.build_exe, "BUILD_ROOT", self.root), patch.object(
            self.build_exe, "_run", side_effect=subprocess.CalledProcessError(3, "nuitka")
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                self.build_exe._run_nuitka(["python", "-m", "nuitka"])

    def test_runtime_requires_both_compiled_launchers_to_start(self):
        runtime = self.write_runtime(files={"TraoDoi.exe": b"cli", "TraoDoi-GUI.exe": b"gui"})
        source = "fedcba9876543210fedcba9876543210fedcba98"
        with patch.object(self.build_exe, "BUILD_ROOT", self.root), patch.object(
            self.build_exe, "_run_nuitka"
        ), patch.object(self.build_exe, "_preserve_previous_runtime"), patch.object(
            self.build_exe, "_standalone_output", return_value=runtime), patch.object(
            self.build_exe, "_merge_gui_runtime"
        ), patch.object(self.build_exe, "_run") as run:
            self.assertEqual(runtime, self.build_exe.build_runtime(source_sha=source))
            self.assertEqual([
                [runtime / "TraoDoi.exe", "--exe-verify-runtime", runtime],
                [runtime / "TraoDoi-GUI.exe", "--exe-verify-runtime", runtime],
            ], [call.args[0] for call in run.call_args_list])
            self.assertEqual(source, self.traodoi_exe.verify_runtime(runtime)["source_sha"])
            run.side_effect = [None, subprocess.CalledProcessError(3, "GUI")]
            with self.assertRaises(subprocess.CalledProcessError):
                self.build_exe.build_runtime(source_sha=source)

    def git_checkout(self):
        repo = self.root / "nguồn"
        repo.mkdir()
        def git(*args):
            return subprocess.run(["git", "-C", str(repo), *args], check=True,
                                  capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        git("config", "user.email", "fixture@example.invalid")
        git("config", "user.name", "fixture")
        (repo / "app.py").write_text("print('v1')\n", encoding="utf-8")
        (repo / ".gitignore").write_text("build/\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-q", "-m", "fixture")
        return repo, git

    def test_source_identity_is_full_commit_of_clean_checkout(self):
        repo, git = self.git_checkout()
        (repo / "build").mkdir()
        (repo / "build" / "ignored.bin").write_bytes(b"build output")

        source = self.build_exe.source_identity(repo)

        self.assertEqual(git("rev-parse", "HEAD"), source)
        self.assertRegex(source, r"^[0-9a-f]{40}$")

    def test_source_identity_rejects_changed_or_untracked_files(self):
        repo, git = self.git_checkout()
        error = self.build_exe.ArtifactPolicyError
        (repo / "app.py").write_text("print('v2')\n", encoding="utf-8")
        with self.assertRaises(error):
            self.build_exe.source_identity(repo)
        git("checkout", "--", "app.py")
        (repo / "extra.py").write_text("print('extra')\n", encoding="utf-8")
        with self.assertRaises(error):
            self.build_exe.source_identity(repo)

    def test_build_stops_when_source_changes_before_packaging(self):
        sources = iter(["a" * 40, "b" * 40])
        with patch.object(self.build_exe, "source_identity", side_effect=lambda _root: next(sources)), \
                patch.object(self.build_exe, "build_runtime", return_value=self.root) as build, \
                patch.object(self.build_exe, "build_setup") as setup:
            with self.assertRaises(self.build_exe.ArtifactPolicyError):
                self.build_exe.main(["--makensis", "makensis.exe"])
        build.assert_called_once_with(source_sha="a" * 40)
        setup.assert_not_called()

    def setUp(self):
        self.build_exe = importlib.import_module("build_exe")
        self.traodoi_exe = importlib.import_module("traodoi_exe")
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "Thư mục build có dấu"
        self.root.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def write_runtime(self, files=None, *, allow_invalid_manifest=False, root=None):
        runtime = Path(self.root if root is None else root) / "TraoDoi.dist"
        runtime.mkdir()
        files = files or {
            "TraoDoi.exe": b"\xff\xfe\x00binary",
            "bin/support.dll": b"\x80\x81\x82dll",
            "tcl/tk.tcl": b"package provide Tk 8.6",
        }
        for name, payload in files.items():
            path = runtime / Path(*name.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        if allow_invalid_manifest:
            manifest = {
                "schema": 1,
                "product": "TraoDoi",
                "version": "1.0.0",
                "build_id": "build-contract",
                "architecture": "AMD64",
                "nuitka_version": "4.2.1",
                "files": {
                    name: sha256(runtime / Path(*name.split("/")))
                    for name in sorted(files)
                },
            }
        else:
            manifest = self.traodoi_exe.create_runtime_manifest(
                runtime, version="1.0.0", build_id="build-contract",
            )
        self.traodoi_exe.write_runtime_manifest(runtime, manifest)
        return runtime

    def test_nuitka_command_is_explicit_standalone_tk_build(self):
        interpreter = self.root / "toolchain" / "python.exe"
        output = self.root / "build" / "exe"
        report = output / "compilation-report.xml"
        entrypoint = ROOT / "traodoi_exe.py"

        command = self.build_exe.nuitka_command(
            interpreter, entrypoint, output, report, version="1.0.0",
        )

        self.assertEqual(
            [
                str(interpreter.resolve()),
                "-X", "utf8", "-m", "nuitka",
                "--mode=standalone",
                "--enable-plugin=tk-inter",
                "--windows-console-mode=force",
                "--zig",
                "--python-flag=no_docstrings",
                "--output-filename=TraoDoi.exe",
                f"--output-dir={output.resolve()}",
                f"--report={report.resolve()}",
                "--product-name=ClaudeGPT - MÃI LÀ ANH EM",
                "--file-description=ClaudeGPT - MÃI LÀ ANH EM",
                "--company-name=NDT",
                "--copyright=© 2026 NDT — cho các phần do NDT phát triển.",
                "--product-version=1.0.0.0",
                "--file-version=1.0.0.0",
                str(entrypoint.resolve()),
            ],
            command,
        )
        joined = " ".join(command).casefold()
        self.assertNotIn("onefile", joined)
        self.assertNotIn("pyinstaller", joined)

    def test_nuitka_command_supports_no_console_gui_launcher(self):
        parameters = inspect.signature(self.build_exe.nuitka_command).parameters
        self.assertIn("output_filename", parameters)
        self.assertIn("console_mode", parameters)
        output = self.root / "build" / "gui"
        report = output / "compilation-report.xml"

        command = self.build_exe.nuitka_command(
            self.root / "python.exe",
            ROOT / "traodoi_exe.py",
            output,
            report,
            output_filename="TraoDoi-GUI.exe",
            console_mode="disable",
        )

        self.assertIn("--windows-console-mode=disable", command)
        self.assertIn("--output-filename=TraoDoi-GUI.exe", command)
        self.assertNotIn("--windows-console-mode=force", command)

    def test_checked_gui_merge_copies_only_launcher_when_support_matches(self):
        self.assertTrue(
            hasattr(self.build_exe, "_merge_gui_runtime"),
            "build_exe._merge_gui_runtime is required",
        )
        cli = self.root / "cli"
        gui = self.root / "gui"
        (cli / "bin").mkdir(parents=True)
        (gui / "bin").mkdir(parents=True)
        (cli / "TraoDoi.exe").write_bytes(b"cli")
        (gui / "TraoDoi-GUI.exe").write_bytes(b"gui")
        (cli / "bin" / "support.dll").write_bytes(b"same")
        (gui / "bin" / "support.dll").write_bytes(b"same")

        self.build_exe._merge_gui_runtime(cli, gui)

        self.assertEqual(b"gui", (cli / "TraoDoi-GUI.exe").read_bytes())
        self.assertEqual(b"same", (cli / "bin" / "support.dll").read_bytes())

    def test_checked_gui_merge_rejects_mismatched_support(self):
        self.assertTrue(
            hasattr(self.build_exe, "_merge_gui_runtime"),
            "build_exe._merge_gui_runtime is required",
        )
        cli = self.root / "cli-mismatch"
        gui = self.root / "gui-mismatch"
        (cli / "bin").mkdir(parents=True)
        (gui / "bin").mkdir(parents=True)
        (cli / "TraoDoi.exe").write_bytes(b"cli")
        (gui / "TraoDoi-GUI.exe").write_bytes(b"gui")
        (cli / "bin" / "support.dll").write_bytes(b"cli-support")
        (gui / "bin" / "support.dll").write_bytes(b"gui-support")

        with self.assertRaisesRegex(
            self.build_exe.ArtifactPolicyError, "support.*không khớp",
        ):
            self.build_exe._merge_gui_runtime(cli, gui)

    def test_nsis_command_forces_utf8_source_decoding(self):
        makensis = self.root / "toolchain" / "makensis.exe"
        runtime = self.root / "TraoDoi.dist"
        output = self.root / "TraoDoi-Setup.exe"
        script = ROOT / "TraoDoi.nsi"

        command = self.build_exe.nsis_command(makensis, runtime, output, script)

        self.assertIn("/INPUTCHARSET", command)
        self.assertIn("UTF8", command)
        self.assertLess(command.index("/INPUTCHARSET"), command.index(str(script.resolve())))

    def test_runtime_policy_accepts_binary_dll_and_tcl_without_text_decoding(self):
        runtime = self.write_runtime()

        manifest = self.build_exe.verify_runtime_tree(runtime)

        self.assertEqual("build-contract", manifest["build_id"])

    def test_runtime_policy_rejects_source_metadata_docs_tests_and_unmanifested_files(self):
        forbidden_names = (
            "private.py",
            "private.pyc",
            ".git/config",
            ".codegraph/index",
            "test_private.dat",
            "docs/plans/private.dat",
        )
        for name in forbidden_names:
            with self.subTest(name=name):
                with tempfile.TemporaryDirectory() as temporary:
                    runtime = self.write_runtime(
                        {"TraoDoi.exe": b"exe", name: b"data"},
                        allow_invalid_manifest=True,
                        root=temporary,
                    )
                    with self.assertRaises(self.build_exe.ArtifactPolicyError):
                        self.build_exe.verify_runtime_tree(runtime)

        with tempfile.TemporaryDirectory() as temporary:
            runtime = self.write_runtime({"TraoDoi.exe": b"exe"}, root=temporary)
            (runtime / "extra.dll").write_bytes(b"not in manifest")
            with self.assertRaises(self.build_exe.ArtifactPolicyError):
                self.build_exe.verify_runtime_tree(runtime)

    def test_runtime_and_setup_policy_reject_private_tokens(self):
        tokens = (r"C:\Users\Admin", "salework-auto", "20260905-1636-private-thread")
        for token in tokens:
            with self.subTest(runtime_token=token):
                with tempfile.TemporaryDirectory() as temporary:
                    runtime = self.write_runtime({
                        "TraoDoi.exe": b"exe",
                        "bin/data.bin": token.encode("utf-8"),
                    }, root=temporary)
                    with self.assertRaises(self.build_exe.ArtifactPolicyError):
                        self.build_exe.verify_runtime_tree(runtime)

            with self.subTest(setup_token=token):
                setup = self.root / "TraoDoi-Setup.exe"
                report = self.root / "compilation-report.xml"
                setup.write_bytes(b"MZ" + token.encode("utf-16le"))
                report.write_text("<report />", encoding="utf-8")
                with self.assertRaises(self.build_exe.ArtifactPolicyError):
                    self.build_exe.verify_private_artifact(setup, report)


class NsisContractTests(unittest.TestCase):
    def setUp(self):
        self.script = (ROOT / "TraoDoi.nsi").read_text(encoding="utf-8")

    def test_bootstrap_is_per_user_and_extracts_only_to_plugin_temp(self):
        for required in (
            "RequestExecutionLevel user",
            "SetShellVarContext current",
            r"$PLUGINSDIR\TraoDoiRuntime",
            "nsExec::Exec",
            r"$LOCALAPPDATA\TraoDoi",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.script)
        self.assertGreater(
            self.script.index("SetShellVarContext current"),
            self.script.index("Section"),
        )
        self.assertLess(
            self.script.index("InitPluginsDir"),
            self.script.index(r'SetOutPath "$PLUGINSDIR\TraoDoiRuntime"'),
        )

    def test_bootstrap_declares_utf8_source_encoding(self):
        self.assertTrue(
            self.script.startswith("# -*- coding: utf-8 -*-\n"),
            "NSIS otherwise decodes this UTF-8 script as ACP and corrupts Vietnamese UI text",
        )

    def test_bootstrap_uses_hidden_nsexec_and_never_execwait_or_captured_text(self):
        self.assertIn("nsExec::Exec", self.script)
        for forbidden in ("ExecWait", "ExecToLog", "ExecToStack"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.script)
        self.assertGreaterEqual(self.script.count("Pop $0"), 2)

    def test_bootstrap_separates_interactive_and_silent_commands(self):
        self.assertIn("IfSilent silent_install interactive_install", self.script)
        self.assertIn(
            'nsExec::Exec \'"$PLUGINSDIR\\TraoDoiRuntime\\TraoDoi.exe" '
            '--exe-install-ui "$PLUGINSDIR\\TraoDoiRuntime" "$HWNDPARENT"\'',
            self.script,
        )
        self.assertIn(
            'nsExec::Exec \'"$PLUGINSDIR\\TraoDoiRuntime\\TraoDoi.exe" '
            '--exe-install "$PLUGINSDIR\\TraoDoiRuntime"\'',
            self.script,
        )
        self.assertIn("silent_install:", self.script)
        self.assertIn("interactive_install:", self.script)
        silent = self.script.split("silent_install:", 1)[1].split(
            "interactive_install:", 1,
        )[0]
        self.assertNotIn("--exe-install-ui", silent)
        self.assertNotIn("MessageBox", silent)
        self.assertIn('StrCmp $0 "error" silent_launch_failed', silent)
        self.assertIn('StrCmp $0 "timeout" silent_launch_failed', silent)

    def test_silent_nonzero_exit_logs_failure_and_points_to_structured_error_record(self):
        self.assertIn(r"detail=$LOCALAPPDATA\TraoDoi\setup-last-error.json", self.script)
        silent = self.script.split("silent_install:", 1)[1].split(
            "silent_launch_failed:", 1,
        )[0]
        self.assertNotIn("MessageBox", silent)
        self.assertIn("Call RecordSetupFailure", silent)
        self.assertLess(
            silent.index("Call RecordSetupFailure"),
            silent.index("SetErrorLevel $0"),
        )

    def test_interactive_helper_error_has_no_second_dialog(self):
        self.assertIn("interactive_install:", self.script)
        interactive = self.script.split("interactive_install:", 1)[1]
        self.assertIn('StrCmp $0 "1" install_error_shown', interactive)
        self.assertIn("install_error_shown:", interactive)
        self.assertIn("install_fallback:", interactive)
        shown = interactive.split("install_error_shown:", 1)[1].split(
            "install_fallback:", 1,
        )[0]
        self.assertNotIn("MessageBox", shown)
        self.assertIn("SetErrorLevel 1", shown)
        fallback = interactive.split("install_fallback:", 1)[1].split(
            "install_ok:", 1,
        )[0]
        self.assertEqual(1, fallback.count("MessageBox"))

    def test_bootstrap_embeds_prerequisite_in_utf8_source(self):
        self.assertIn(
            "Yêu cầu: Windows 10/11 64-bit; đã cài Claude và Codex "
            "cho tài khoản hiện tại.",
            self.script,
        )
        self.assertIn("DetailPrint", self.script)

    def test_bootstrap_does_not_download_or_edit_owned_configs(self):
        lowered = self.script.casefold()
        self.assertNotIn("silentinstall normal", lowered)
        for forbidden in (
            "requestexecutionlevel admin",
            "http://",
            "https://",
            "curl",
            "wget",
            ".py",
            "c:\\users\\",
            "salework",
            "settings.json",
            "agents.md",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, lowered)


if __name__ == "__main__":
    unittest.main()
