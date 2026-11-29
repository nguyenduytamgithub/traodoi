"""Regression tests for Claude hook project resolution across --add-dir workspaces and Bash cwd drift."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import traodoi
import traodoi_bridge as bridge
from traodoi_owner import OwnerActions
from test_hook_payload import human_payload


class ClaudeHookProjectResolutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="td-claude-cwd-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "bus"
        self.paths = bridge.RuntimePaths(self.home)
        self.prev_bus = traodoi.BUS
        self.addCleanup(traodoi._set_bus, self.prev_bus)
        traodoi._set_bus(self.home)

        # Two sibling non-Git folders simulating a multi-folder desktop workspace.
        self.sibling = self.root / "workspace-main"
        self.bound_proj = self.root / "workspace-handoff"
        self.sibling.mkdir()
        self.bound_proj.mkdir()

        self.session = "sess-main-claude"
        self.thread_id = "remote-javis-test"
        self.thread_path = self.home / "threads" / f"{self.thread_id}.jsonl"
        self.thread_path.parent.mkdir(parents=True, exist_ok=True)
        self.thread_path.write_text(
            json.dumps({
                "kind": "meta",
                "id": self.thread_id,
                "title": "Handoff Thread",
                "project": bridge.canonical_project(self.bound_proj),
                "decider": "user",
                "max_rounds": 3,
                "discussion": True,
                "participants": ["claude", "codex", "antigravity"],
            }) + "\n",
            encoding="utf-8",
        )
        self.append_message("codex", "Codex reply needing Claude check")
        bridge.touch_app(self.paths, self.bound_proj, self.thread_id, pid=os.getpid())
        bridge.bind_session(self.paths, "claude", self.bound_proj, self.session)

    def append_message(self, sender="codex", text="Message body"):
        with self.thread_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({
                "kind": "message",
                "from": sender,
                "text": text,
                "reply_protocol": 2,
                "discussion": True,
            }) + "\n")

    def run_hook(self, event, cwd, *, session=None, active=False, source="resume", extra=None):
        payload = {
            "hook_event_name": event,
            "cwd": str(cwd),
            "session_id": session or self.session,
            "stop_hook_active": active,
        }
        if event == "SessionStart":
            payload["source"] = source
        if extra:
            payload.update(extra)
        payload = human_payload(payload, self.root)
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            code = traodoi.main(["--home", str(self.home), "hook", "--timeout", "0"])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_extract_claude_add_dirs_from_argv_variants_and_session_guard(self):
        ext = bridge._extract_claude_add_dirs_from_argv
        self.assertEqual(
            ("/proj/a", "/proj/with space"),
            ext([
                r"C:\Program Files\Claude\claude.exe",
                "--resume=s-1",
                "--add-dir=/proj/a",
                "--add-dir", "/proj/with space",
                "--add-dir=/proj/a",
            ], "s-1"),
        )
        self.assertEqual(
            ("/proj/b",),
            ext(["node", "/opt/lib/claude-code/cli.js", "--resume", "s-1", "--add-dir", "/proj/b"], "s-1"),
        )
        self.assertEqual(
            ("/proj/no-resume",),
            ext(["claude", "--add-dir=/proj/no-resume"], "s-any"),
        )
        self.assertEqual(
            (),
            ext(["claude.exe", "--resume=other-session", "--add-dir=/proj/a"], "s-1"),
        )
        self.assertIsNone(ext(["python.exe", "-c", "print(1)"], "s-1"))
        self.assertIsNone(ext(["node", "server.js", "--add-dir=/proj/a"], "s-1"))
        self.assertIsNone(ext([], "s-1"))

    def test_claude_transcript_initial_cwd_bounded_and_session_exact(self):
        fn = bridge._claude_transcript_initial_cwd
        tx = self.root / "transcript.jsonl"
        tx.write_text(
            "".join([
                json.dumps({"type": "queue-operation", "sessionId": self.session}) + "\n",
                json.dumps({"type": "attachment", "sessionId": "wrong-session", "cwd": str(self.sibling)}) + "\n",
                json.dumps({"type": "attachment", "sessionId": self.session, "cwd": str(self.root / "missing")}) + "\n",
                json.dumps({"type": "attachment", "sessionId": self.session, "cwd": str(self.bound_proj)}) + "\n",
                json.dumps({"type": "assistant", "sessionId": self.session, "cwd": str(self.sibling)}) + "\n",
            ]),
            encoding="utf-8",
        )
        self.assertEqual(str(self.bound_proj), fn(str(tx), self.session))
        self.assertIsNone(fn(str(tx), "other-session"))

        # Large file (>256 KB) where header is early still resolves quickly.
        big_tx = self.root / "big-transcript.jsonl"
        with big_tx.open("wb") as stream:
            stream.write((json.dumps({"type": "user", "sessionId": self.session, "cwd": str(self.bound_proj)}) + "\n").encode("utf-8"))
            stream.write(b"x" * (300 * 1024) + b"\n")
            stream.write((json.dumps({"type": "user", "sessionId": "late-sess", "cwd": str(self.sibling)}) + "\n").encode("utf-8"))
        self.assertEqual(str(self.bound_proj), fn(str(big_tx), self.session))
        self.assertIsNone(fn(str(big_tx), "late-sess"))

    def test_multifolder_add_dir_wakes_bound_project_from_sibling_cwd_on_stop(self):
        # Parent is claude.exe with --add-dir covering both sibling and bound_proj, NO transcript needed.
        parent_argv = [
            "claude.exe" if os.name == "nt" else "claude",
            "--resume=" + self.session,
            "--add-dir=" + str(self.sibling),
            "--add-dir=" + str(self.bound_proj),
        ]
        with patch.object(bridge, "_read_process_argv_and_ppid", return_value=(parent_argv, 1)):
            code, out, err = self.run_hook("Stop", self.sibling)
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("[TRAODOI_WAKE]", err)
        if os.name == "nt":
            self.assertIn(f'--project "{bridge.canonical_project(self.bound_proj)}"', err)
        else:
            cmd = next(line.split("Run: ", 1)[1] for line in err.splitlines() if "Run: " in line)
            words = shlex.split(cmd)
            self.assertEqual(bridge.canonical_project(self.bound_proj), words[words.index("--project") + 1])

    def test_multifolder_session_start_user_prompt_deferred_pretool_and_launch_due(self):
        tx = self.root / "desktop-tx.jsonl"
        tx.write_text(
            json.dumps({"type": "attachment", "sessionId": self.session, "cwd": str(self.bound_proj)}) + "\n",
            encoding="utf-8",
        )
        parent_argv = [
            "claude",
            f"--resume={self.session}",
            f"--add-dir={self.sibling}",
            f"--add-dir={self.bound_proj}",
        ]
        with patch.object(bridge, "_read_process_argv_and_ppid", return_value=(parent_argv, 1)):
            # 1. SessionStart detects unread messages for bound_proj even when cwd=sibling.
            code, out, err = self.run_hook("SessionStart", self.sibling, extra={"transcript_path": str(tx)})
            self.assertEqual((0, ""), (code, err))
            ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("CHƯA ĐỌC", ctx)
            self.assertIn(bridge.canonical_project(self.bound_proj), ctx)

            # 2. Immediate human UserPromptSubmit resolves bound_proj and previews thread (no prompt_no_channel).
            code, out, err = self.run_hook("UserPromptSubmit", self.sibling, extra={"prompt": "check status"})
            self.assertEqual((0, ""), (code, err))
            ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("TRAODOI_JOIN_COMMAND=", ctx)
            self.assertIn("Handoff Thread", ctx)

            # 3. Deferred human turn (UserPromptSubmit unknown -> PreToolUse human via prompt_handover).
            new_sess = "sess-new-human"
            pid = "prompt-defer-1"
            dtx = self.root / "defer-tx.jsonl"
            dtx.write_text(
                json.dumps({"type": "attachment", "sessionId": new_sess, "cwd": str(self.bound_proj)}) + "\n",
                encoding="utf-8",
            )
            parent_new = ["claude", f"--resume={new_sess}", f"--add-dir={self.sibling}", f"--add-dir={self.bound_proj}"]
            with patch.object(bridge, "_read_process_argv_and_ppid", return_value=(parent_new, 1)):
                code1, out1, err1 = self.run_hook(
                    "UserPromptSubmit", self.sibling, session=new_sess,
                    extra={"prompt": "go", "prompt_id": pid, "transcript_path": str(dtx)},
                )
                self.assertEqual((0, ""), (code1, err1))
                self.assertIn("chưa xác minh", out1)
                with dtx.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({
                        "type": "user", "sessionId": new_sess, "promptId": pid,
                        "turnOrigin": "human", "origin": {"kind": "human"},
                        "message": {"role": "user", "content": "go"},
                    }) + "\n")
                code2, out2, err2 = self.run_hook(
                    "PreToolUse", self.sibling, session=new_sess,
                    extra={"tool_name": "Bash", "tool_input": {"command": "pwd"}, "prompt_id": pid, "transcript_path": str(dtx)},
                )
                self.assertEqual((0, ""), (code2, err2))
                ctx2 = json.loads(out2)["hookSpecificOutput"]["additionalContext"]
                self.assertIn("TRAODOI_CONNECTION=", ctx2)
                self.assertIn("Handoff Thread", ctx2)
                self.assertEqual(self.thread_id, bridge.bound_channel(self.paths, "claude", self.bound_proj, new_sess))

                # 4. PreToolUse launch-due reminder resolves bound_proj when cwd=sibling.
                owner = OwnerActions(traodoi)
                req = owner.prepare(str(self.bound_proj), None, "new", body="Launch check", launch_mode="both")
                self.assertEqual("preparing", owner.execute(req, confirmation=req["confirmation"])["status"])
                code3, out3, err3 = self.run_hook(
                    "PreToolUse", self.sibling, session=new_sess,
                    extra={"tool_name": "Bash", "tool_input": {"command": "ls"}, "transcript_path": str(dtx)},
                )
                self.assertEqual((0, ""), (code3, err3))
                self.assertIn("TRAODOI_DESKTOP_LAUNCH_DUE:", out3)

    def test_single_folder_bash_cd_recovers_via_transcript_initial_cwd_on_stop(self):
        # Simulate non-desktop CLI session: NO --add-dir on parent argv, Bash cd'd to external sibling.
        tx = self.root / "bash-drift.jsonl"
        tx.write_text(
            "\n".join([
                json.dumps({"type": "queue-operation", "sessionId": self.session}),
                json.dumps({"type": "user", "sessionId": self.session, "cwd": str(self.bound_proj)}),
                json.dumps({"type": "assistant", "sessionId": self.session, "cwd": str(self.sibling)}),
            ]) + "\n",
            encoding="utf-8",
        )
        with patch.object(bridge, "_read_process_argv_and_ppid", return_value=(["claude", f"--resume={self.session}"], 1)):
            code, out, err = self.run_hook("Stop", self.sibling, extra={"transcript_path": str(tx)})
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("[TRAODOI_WAKE]", err)
        self.assertIn(bridge.canonical_project(self.bound_proj), err)

    def test_ambiguity_and_isolation_fail_closed_and_scheduled_blocks(self):
        # 1. Two live apps across --add-dir with external cwd -> bind fails closed without mutating bindings.
        second = self.root / "workspace-second"
        second.mkdir()
        second_thread = "remote-second"
        (self.home / "threads" / f"{second_thread}.jsonl").write_text(
            json.dumps({"kind": "meta", "id": second_thread, "title": "Second", "project": bridge.canonical_project(second), "decider": "user"}) + "\n",
            encoding="utf-8",
        )
        bridge.touch_app(self.paths, second, second_thread, pid=os.getpid())
        before_bindings = self.paths.bindings_file.read_bytes()
        parent_two = ["claude", f"--add-dir={self.bound_proj}", f"--add-dir={second}"]
        with patch.object(bridge, "_read_process_argv_and_ppid", return_value=(parent_two, 1)):
            c_amb, out_amb, err_amb = self.run_hook(
                "UserPromptSubmit", self.sibling, session="fresh-unowned", extra={"prompt": "hi"},
            )
            self.assertEqual((0, "", ""), (c_amb, out_amb, err_amb))
            self.assertEqual(before_bindings, self.paths.bindings_file.read_bytes())

            # 2. Exact live cwd wins over --add-dir even when sibling is also live.
            bridge.bind_session(self.paths, "claude", second, "sess-on-second")
            c_exact, _, err_exact = self.run_hook("Stop", second, session="sess-on-second")
            self.assertEqual((0, ""), (c_exact, err_exact))
            self.append_message("codex", "Second message")
            c_wake_exact, out_wake_exact, err_wake_exact = self.run_hook("Stop", second, session=self.session)
            self.assertEqual((0, "", ""), (c_wake_exact, out_wake_exact, err_wake_exact))

        # 3. Known offline cwd (bound to another session) fails closed on for_bind=True,
        #    while owned Stop still wakes the live owned sibling.
        bridge.touch_app(self.paths, self.sibling, "sibling-work", pid=os.getpid())
        self.assertEqual("sibling-work", bridge.bind_session(self.paths, "claude", self.sibling, "other-session"))
        bridge.touch_app(self.paths, self.sibling, "sibling-work", now=1)
        self.assertEqual(
            "other-session",
            bridge.read_mapping(self.paths.bindings_file)["projects"][bridge.canonical_project(self.sibling)]["claude_session"],
        )
        with patch.object(bridge, "_read_process_argv_and_ppid", return_value=(["claude", f"--add-dir={self.bound_proj}"], 1)):
            c_bind, out_bind, err_bind = self.run_hook(
                "UserPromptSubmit", self.sibling, session="fresh-s", extra={"prompt": "hi"},
            )
            self.assertEqual((0, "", ""), (c_bind, out_bind, err_bind))
            c_stop, out_stop, err_stop = self.run_hook("Stop", self.sibling, session=self.session)
            self.assertEqual((2, ""), (c_stop, out_stop))
            self.assertIn("[TRAODOI_WAKE]", err_stop)

        # 4. Scheduled marker on resolved project blocks SessionStart, UserPromptSubmit, and Stop.
        marker = traodoi._scheduled_session_marker(self.paths, self.bound_proj, self.session)
        traodoi._remember_scheduled_session(self.paths, self.bound_proj, self.session)
        with patch.object(bridge, "_read_process_argv_and_ppid", return_value=(["claude", f"--add-dir={self.bound_proj}"], 1)):
            c_ss, out_ss, err_ss = self.run_hook("SessionStart", self.sibling)
            self.assertEqual((0, ""), (c_ss, err_ss))
            self.assertNotIn("CHƯA ĐỌC", out_ss)
            c_up, out_up, err_up = self.run_hook("UserPromptSubmit", self.sibling, extra={"prompt": "hi"})
            self.assertEqual((0, "", ""), (c_up, out_up, err_up))
            c_st, out_st, err_st = self.run_hook("Stop", self.sibling)
            self.assertEqual((0, "", ""), (c_st, out_st, err_st))
        marker.unlink()

    def test_extract_claude_add_dirs_session_id_fork_and_short_resume(self):
        ext = bridge._extract_claude_add_dirs_from_argv
        # --session-id must match the hook session.
        self.assertEqual(("/p/a",), ext(["claude", "--session-id", "s-1", "--add-dir", "/p/a"], "s-1"))
        self.assertEqual((), ext(["claude", "--session-id=other", "--add-dir=/p/a"], "s-1"))
        # --fork-session gives the child a new id, so a different --resume value is not a mismatch.
        self.assertEqual(
            ("/p/a",),
            ext(["claude", "--resume", "parent", "--fork-session", "--add-dir", "/p/a"], "s-child"),
        )
        # Short -r forms keep the session guard.
        self.assertEqual((), ext(["claude", "-r", "other", "--add-dir", "/p/a"], "s-1"))
        self.assertEqual((), ext(["claude", "-r=other", "--add-dir", "/p/a"], "s-1"))
        self.assertEqual(("/p/a",), ext(["claude", "-r", "s-1", "--add-dir", "/p/a"], "s-1"))
        # -r without a value (interactive picker) does not swallow the next flag.
        self.assertEqual(("/p/a",), ext(["claude", "-r", "--add-dir", "/p/a"], "s-1"))
        # Variadic --add-dir stops at the next flag and de-duplicates.
        self.assertEqual(
            ("/p/a", "/p/b", "/p/c"),
            ext(["claude", "--add-dir", "/p/a", "/p/b", "--verbose", "--add-dir=/p/c", "--add-dir", "/p/a"], "s-1"),
        )

    def test_claude_parent_add_dirs_walks_four_wrapper_hops_with_loop_guard(self):
        target = str(self.bound_proj)
        chain = {
            101: (["-zsh"], 102),
            102: (["/usr/bin/env", "node"], 103),
            103: (["arch", "-arm64", "node"], 104),
            104: (["/opt/homebrew/bin/claude", "--add-dir", target], 1),
        }

        def walk(table, start):
            with patch.object(bridge, "_read_process_argv_and_ppid",
                              side_effect=lambda pid: table.get(pid, (None, None))):
                return bridge._claude_parent_add_dirs(self.session, start_pid=start)

        # Login shell, env and arch wrappers are crossed within four hops.
        self.assertEqual((target,), walk(chain, 101))
        # A fifth hop is out of range.
        self.assertEqual((), walk({200: (["sh"], 101), **chain}, 200))
        # A parent cycle stops instead of looping.
        self.assertEqual((), walk({301: (["bash"], 302), 302: (["sh"], 301)}, 301))
        # A non-wrapper parent stops the walk.
        self.assertEqual((), walk({401: (["python3", "x.py"], 104), **chain}, 401))

    def test_live_read_process_argv_and_ppid_reads_self_process(self):
        argv, ppid = bridge._read_process_argv_and_ppid(os.getpid())
        self.assertIsInstance(argv, list)
        self.assertGreaterEqual(len(argv), 1)
        self.assertIn("python", Path(argv[0]).name.lower())
        self.assertEqual(os.getppid(), ppid)


if __name__ == "__main__":
    unittest.main()
