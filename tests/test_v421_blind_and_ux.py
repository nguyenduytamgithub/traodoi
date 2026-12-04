"""Regression tests for TraoDoi 4.2.1 patch (CHỐT #11: 5 blind/brake fixes + 3 Desktop UX fixes)."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import gc
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import install as installer
import traodoi
import traodoi_antigravity as agy_mod
from traodoi_audit import audit_state, audit_task, package_digest
from traodoi_blind import (
    blind_active_sessions_path,
    blind_state,
    cleanup_sealed_round,
    is_blind_read_blocked,
    make_blind_id,
    sealed_submissions_dir,
)
import traodoi_bridge as bridge_mod
from traodoi_owner import OwnerActions
from traodoi_review import iterative_pending, iterative_state
from traodoi_version import VERSION


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "app.py").write_text("def hello():\n    return 'v1'\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return _git(repo, "rev-parse", "HEAD")


def _commit_change(repo: Path, filename: str, content: str, message: str) -> str:
    (repo / filename).write_text(content, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _run_capture(fn, *args, **kwargs) -> str:
    buf = io.StringIO()
    with redirect_stdout(buf):
        fn(*args, **kwargs)
    return buf.getvalue()


def _folder_uri(folder: Path) -> str:
    u = folder.resolve().as_uri()
    if os.name == "nt" and len(u) >= 10 and u[9] == ":":
        u = u[:8] + u[8].lower() + "%3A" + u[10:]
    return u


def _setup_ready_antigravity_config(home: Path, project: Path, cfg_dir: Path, *, managed_id: str = "managed-v421") -> str:
    """Create a complete ready standalone sidecar + managed project under ``cfg_dir`` (read-only testable)."""
    (cfg_dir / "projects").mkdir(parents=True, exist_ok=True)
    (cfg_dir / "sidecars").mkdir(parents=True, exist_ok=True)
    cmd = installer.command_spec(Path(sys.executable), home, ROOT / "traodoi.py")
    spec = installer.antigravity_sidecar_spec(
        cmd, project=project,
        include_full_loop_permissions=False,
        include_full_access_permissions=False,
    )
    sid = installer.standalone_sidecar_id(home, project)
    sdir = cfg_dir / "sidecars" / sid
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "sidecar.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    ap = spec["agent_permissions"]
    (cfg_dir / "config.json").write_text(
        json.dumps({
            "sidecars": {
                sid: {
                    "enabled": True,
                    "projectId": managed_id,
                    "schemaVersion": 1,
                    "resolvedPermissions": {
                        "workspaceUris": list(ap["workspace_uris"]),
                        "accessGrants": list(ap["access_grants"]),
                    },
                },
            },
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    (cfg_dir / "projects" / f"{managed_id}.json").write_text(
        json.dumps({
            "id": managed_id,
            "name": sid,
            "projectResources": {"resources": [{"folderUri": _folder_uri(project)}]},
            "sidecar": {"sidecarId": sid},
            "permissionGrants": {
                "permissionGrants": {
                    "allow": list(ap["access_grants"]),
                },
            },
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    return sid


class _V421BaseCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.project = self.tmp / "proj"
        self.head1 = _init_git_repo(self.project)
        self.log_file = self.tmp / "evidence.log"
        self.log_file.write_text("unittest: 10 passed, 0 failed (exit code 0)\n", encoding="utf-8")
        self._old_bus = traodoi.BUS
        self._old_cfg = getattr(traodoi, "ANTIGRAVITY_CONFIG_DIR", None)
        traodoi._set_bus(str(self.home))

    def tearDown(self):
        traodoi._set_bus(self._old_bus)
        if self._old_cfg is None:
            if hasattr(traodoi, "ANTIGRAVITY_CONFIG_DIR"):
                delattr(traodoi, "ANTIGRAVITY_CONFIG_DIR")
        else:
            traodoi.ANTIGRAVITY_CONFIG_DIR = self._old_cfg
        self._tmp.cleanup()

    def _new_thread(self, tid: str = "t-v421", participants: str = "all", project: Path | None = None) -> str:
        _run_capture(
            traodoi.cmd_new,
            argparse.Namespace(
                title="V421 test",
                sender="user",
                id=tid,
                project=str(project or self.project),
                max_rounds=None,
                decider=None,
                debate=False,
                discussion=False,
                from_gui=True,
                participants=participants,
                blind_mode="off",
                text="Mở việc kiểm thử 4.2.1",
                file=None,
                attach=[],
            ),
        )
        return tid

    def _bind_all_and_touch_app(self, tid: str) -> bridge_mod.RuntimePaths:
        paths = bridge_mod.RuntimePaths(self.home)
        bridge_mod.touch_app(paths, self.project, tid, pid=os.getpid())
        bridge_mod.bind_session(paths, "claude", self.project, "sess-claude")
        bridge_mod.bind_session(paths, "codex", self.project, "sess-codex")
        bridge_mod.bind_session(paths, "antigravity", self.project, "sess-agy")
        agy_mod.touch_antigravity_listener(paths, self.project, "sess-agy")
        return paths

    def _write_exec_report(self, tid: str, sender: str, decision_index: int, cycle: int, commit: str) -> str:
        sub_path = self.tmp / f"exec_{tid}_{sender}_c{cycle}.json"
        body_path = self.tmp / f"exec_{tid}_{sender}_c{cycle}.txt"
        sub_path.write_text(
            json.dumps({
                "artifacts": {
                    sender: {"type": "git", "path": str(self.project.resolve()), "commit": commit, "clean": True}
                },
                "verification_level": "nguon",
                "attach": [str(self.log_file)],
            }),
            encoding="utf-8",
        )
        body_path.write_text(
            f"KẾT QUẢ\nHoàn thành vòng {cycle} tại {commit[:8]}.\n\n"
            f"BẰNG CHỨNG\nChạy unittest ok (exit code 0).\n\n"
            f"CÒN VƯỚNG\nKhông có.\n",
            encoding="utf-8",
        )
        return _run_capture(
            traodoi.cmd_report,
            argparse.Namespace(
                thread=tid,
                sender=sender,
                decision_index=decision_index,
                status="done",
                review=False,
                check_only=False,
                submission_file=str(sub_path),
                artifact_digest=None,
                cycle=cycle,
                verdict=None,
                text=None,
                file=str(body_path),
                attach=[],
            ),
        )

    def _write_review_report(
        self,
        tid: str,
        sender: str,
        decision_index: int,
        cycle: int,
        executor: str,
        commit: str,
        verdict: str,
        con_vuong: str,
        *,
        audit_kwargs: dict | None = None,
        blind: bool = False,
    ) -> str:
        bp = self.tmp / f"rev_{tid}_{sender}_c{cycle}_{verdict}.txt"
        sp = Path(str(bp) + ".json")
        payload = {
            "artifacts": {
                executor: {"type": "git", "path": str(self.project.resolve()), "commit": commit, "clean": True}
            },
            "verification_level": "nguon",
            "attach": [str(self.log_file)],
        }
        if blind and verdict == "pass":
            payload["independent_verification"] = {
                "commands": ["python3 -m unittest test_app.py"],
                "observed": "Ran 10 tests in 0.1s OK (exit code 0)",
                "files_checked": ["app.py:1-2"],
            }
        sp.write_text(json.dumps(payload), encoding="utf-8")
        bp.write_text(
            f"KẾT QUẢ\nReview vòng {cycle}: {verdict}.\n\n"
            f"BẰNG CHỨNG\nĐã chạy python3 -m unittest app.py -> Ran 10 tests OK (exit code 0) trên app.py:1-2.\n\n"
            f"CÒN VƯỚNG\n{con_vuong}\n\n"
            f"TỰ KIỂM\nĐã kiểm trực tiếp commit {commit[:12]} và log đính kèm.\n\n"
            f"PHẢN VÍ DỤ\nĐã kiểm trường hợp biên trên app.py:1-2.\n\n"
            f"CHƯA CHỨNG MINH\nKhông nằm trong phạm vi ngoài repo.\n",
            encoding="utf-8",
        )
        ns_dict = dict(
            thread=tid,
            sender=sender,
            decision_index=decision_index,
            status="done" if verdict != "needs_user" else "needs_user",
            review=True,
            check_only=False,
            submission_file=str(sp),
            artifact_digest=None,
            cycle=cycle,
            verdict=verdict,
            text=None,
            file=str(bp),
            attach=[],
        )
        if audit_kwargs:
            ns_dict.update(audit_kwargs)
        return _run_capture(traodoi.cmd_report, argparse.Namespace(**ns_dict))

    def _append_audit_round(self, tid: str, scope: str, round_num: int, attempt_id: str, sessions: dict[str, str]):
        events = traodoi._read_events(tid)
        st = audit_state(events, scope)
        self.assertIsNotNone(st)
        self.assertEqual(st["phase"], "preparing")
        pkg = {
            "request": st["request"],
            "spec": st["request"],
            "artifacts": dict(st.get("artifacts") or {}),
        }
        digest = package_digest(pkg)
        contexts = {
            agent: {
                "session_id": sid,
                "bootstrap_sha256": hashlib.sha256(f"boot:{agent}:{sid}".encode("utf-8")).hexdigest(),
                "native_transcript_sha256": hashlib.sha256(f"trans:{agent}:{sid}".encode("utf-8")).hexdigest(),
            }
            for agent, sid in sessions.items()
        }
        traodoi._append(
            traodoi._thread_path(tid),
            {
                "kind": "audit_round",
                "from": "app",
                "at": traodoi._now(),
                "origin": dict(st["origin"]),
                "audit_round": round_num,
                "attempt_id": attempt_id,
                "cycle": st["cycle"],
                "package": pkg,
                "input_digest": digest,
                "contexts": contexts,
            },
        )
        return audit_state(traodoi._read_events(tid), scope)

    def _drive_n_round_blind_review_to_comparing(self, tid: str = "t-cmp"):
        self._new_thread(tid=tid, participants="all")
        owner = OwnerActions(traodoi)
        req = owner.prepare(
            str(self.project), tid, "decision",
            body="CHỐT 2 đợt rà mù giao Antigravity",
            plan="Codex", assignee="Antigravity",
            audit_level=2, auto_start=False,
            blind_mode="peer_blind", blind_auto_fresh_cycle=2,
            max_auto_cycles=3,
        )
        self.assertEqual("saved", owner.execute(req, confirmation=req["confirmation"])["status"])
        wf = iterative_state(traodoi._read_events(tid))
        didx = wf["decision_index"]
        self._write_exec_report(tid, "antigravity", didx, 1, self.head1)
        sessions = {"claude": f"{tid}-claude-r1", "codex": f"{tid}-codex-r1"}
        st = self._append_audit_round(tid, "review", 1, f"{tid}-att-r1", sessions)
        tasks = {}
        for agent, sid in sessions.items():
            t = audit_task(st, agent, sid)
            tasks[agent] = t
            _run_capture(
                traodoi.cmd_audit_read,
                argparse.Namespace(
                    thread=tid, agent=agent, project=str(self.project),
                    scope="review", session=sid, task_key=t["task_key"],
                ),
            )
        for agent, verdict, cv in (
            ("claude", "pass", "Không có."),
            ("codex", "changes_requested", "[BLOCKER P1] Thiếu test biên tại app.py:1-2."),
        ):
            t = tasks[agent]
            self._write_review_report(
                tid, agent, didx, 1, "antigravity", self.head1, verdict, cv,
                audit_kwargs=dict(
                    audit_round=t["audit_round"],
                    audit_attempt=t["attempt_id"],
                    audit_origin=t["origin"]["owner_digest"],
                    audit_input_digest=t["input_digest"],
                    session=t["session_id"],
                ),
                blind=True,
            )
        st_cmp = audit_state(traodoi._read_events(tid), "review")
        self.assertEqual("comparing", st_cmp["phase"])
        return tid, didx, sessions, st_cmp


class TestItem1WakeAfterReviewCyclesExtend(_V421BaseCase):
    """Mục 1: Wake sau review_cycles_extend (+N vòng, --clear-churn, --accept)."""

    def _run_to_cycle_cap(self, tid: str, assignee: str):
        self._new_thread(tid=tid, participants="all")
        paths = self._bind_all_and_touch_app(tid)
        _run_capture(
            traodoi.cmd_decide,
            argparse.Namespace(
                thread=tid, by="user", text=f"CHỐT giao {assignee}", file=None,
                review_until_done=True, review_contract="evidence_v1",
                assignee=assignee, participants=["claude", "codex", "antigravity"],
                max_auto_cycles=1, convergence_gate=True,
            ),
        )
        wf = iterative_state(traodoi._read_events(tid))
        didx = wf["decision_index"]
        # Mark initial messages consumed by everyone so wake tests isolate the extend event.
        for agent, sid in (("claude", "sess-claude"), ("codex", "sess-codex"), ("antigravity", "sess-agy")):
            _run_capture(
                traodoi.cmd_join,
                argparse.Namespace(agent=agent, project=str(self.project), session=sid, bind=False, auto_bind=False),
            )
        self._write_exec_report(tid, assignee, didx, 1, self.head1)
        reviewers = [a for a in ("claude", "codex", "antigravity") if a != assignee]
        for rev in reviewers:
            self._write_review_report(
                tid, rev, didx, 1, assignee, self.head1,
                "changes_requested", "[BLOCKER P1] Lỗi biên app.py:1-2.",
            )
        wf_cap = iterative_state(traodoi._read_events(tid))
        self.assertEqual("needs_user", wf_cap["phase"])
        self.assertTrue(wf_cap["cycle_limit_reached"])
        # Mark all cycle-1 messages/reports consumed by everyone so wake tests isolate the extend event.
        for agent, sid in (("claude", "sess-claude"), ("codex", "sess-codex"), ("antigravity", "sess-agy")):
            _run_capture(
                traodoi.cmd_join,
                argparse.Namespace(agent=agent, project=str(self.project), session=sid, bind=False, auto_bind=False),
            )
        return paths, didx, reviewers

    def test_1a_add_cycles_wakes_antigravity_codex_claude_once_and_stops_after_join(self):
        # 1) Executor = Antigravity
        paths, didx, reviewers = self._run_to_cycle_cap("t-ext-agy", "antigravity")
        rev_before = bridge_mod.channel_message_count(paths, "t-ext-agy")
        _run_capture(
            traodoi.cmd_review_extend,
            argparse.Namespace(thread="t-ext-agy", by="user", add_cycles=2, accept=False, clear_churn=False),
        )
        self.assertGreater(bridge_mod.channel_message_count(paths, "t-ext-agy"), rev_before)
        upto_agy = bridge_mod._unread_upto(paths, "antigravity", "t-ext-agy")
        self.assertGreater(upto_agy, rev_before)
        for rev in reviewers:
            self.assertEqual(0, bridge_mod._unread_upto(paths, rev, "t-ext-agy"))

        q1 = agy_mod.queue_antigravity_once(paths, self.project, after=rev_before, attempted=rev_before)
        self.assertEqual("QUEUED", q1.status)
        self.assertEqual(upto_agy, q1.queued)
        q2 = agy_mod.queue_antigravity_once(paths, self.project, after=q1.queued, attempted=q1.attempted)
        self.assertEqual("IDLE", q2.status)

        out1 = _run_capture(
            traodoi.cmd_join,
            argparse.Namespace(agent="antigravity", project=str(self.project), session="sess-agy", bind=False, auto_bind=False),
        )
        self.assertIn(f"TRAODOI_REWORK=t-ext-agy:{didx}:2", out1)
        # Immediately after join, rework cursor suppresses repeat wake & reminder!
        self.assertEqual(0, bridge_mod._unread_upto(paths, "antigravity", "t-ext-agy"))
        out2 = _run_capture(
            traodoi.cmd_join,
            argparse.Namespace(agent="antigravity", project=str(self.project), session="sess-agy", bind=False, auto_bind=False),
        )
        self.assertNotIn(f"TRAODOI_REWORK=t-ext-agy:{didx}:2", out2)

        # 2) Executor = Codex
        _run_capture(traodoi.cmd_close, argparse.Namespace(thread="t-ext-agy", by="user"))
        paths_x, didx_x, _ = self._run_to_cycle_cap("t-ext-cx", "codex")
        rev_before_x = bridge_mod.channel_message_count(paths_x, "t-ext-cx")
        _run_capture(
            traodoi.cmd_review_extend,
            argparse.Namespace(thread="t-ext-cx", by="user", add_cycles=2, accept=False, clear_churn=False),
        )
        codex_calls = []

        class _FakeProc:
            def poll(self):
                return 0

        def _fake_runner(cmd, **_kw):
            codex_calls.append(cmd)
            return _FakeProc()

        cx1 = bridge_mod.queue_codex_once(
            paths_x, self.project, after=rev_before_x, attempted=rev_before_x,
            executable="fake-codex", runner=_fake_runner,
        )
        self.assertEqual("QUEUED", cx1.status)
        self.assertEqual(1, len(codex_calls))
        cx2 = bridge_mod.queue_codex_once(
            paths_x, self.project, after=cx1.queued, attempted=cx1.attempted,
            executable="fake-codex", runner=_fake_runner,
        )
        self.assertEqual("IDLE", cx2.status)
        self.assertEqual(1, len(codex_calls))
        _run_capture(
            traodoi.cmd_join,
            argparse.Namespace(agent="codex", project=str(self.project), session="sess-codex", bind=False, auto_bind=False),
        )
        self.assertEqual(0, bridge_mod._unread_upto(paths_x, "codex", "t-ext-cx"))

        # 3) Executor = Claude
        _run_capture(traodoi.cmd_close, argparse.Namespace(thread="t-ext-cx", by="user"))
        paths_c, didx_c, _ = self._run_to_cycle_cap("t-ext-cl", "claude")
        rev_before_c = bridge_mod.channel_message_count(paths_c, "t-ext-cl")
        _run_capture(
            traodoi.cmd_review_extend,
            argparse.Namespace(thread="t-ext-cl", by="user", add_cycles=2, accept=False, clear_churn=False),
        )
        wake = bridge_mod.wait_for_unread(
            paths_c, self.project, "sess-claude",
            timeout=0, interval=0.01, after=rev_before_c, channel="t-ext-cl",
        )
        self.assertIsInstance(wake, bridge_mod.ClaudeWake)
        self.assertGreater(wake.upto, rev_before_c)
        # Second wait after saving wake receipt does not re-wake.
        bridge_mod.save_claude_wake(paths_c, self.project, "sess-claude", wake)
        wake2 = bridge_mod.wait_for_unread(
            paths_c, self.project, "sess-claude",
            timeout=0, interval=0.01, after=wake.upto, channel="t-ext-cl",
        )
        self.assertFalse(wake2)
        # Even if reminder flag existed, after join claude_reminded drops to False!
        bridge_mod.write_mapping_atomic(
            paths_c.claude_reminder_file(self.project),
            {"project": bridge_mod.canonical_project(self.project), "session": "sess-claude",
             "channel": "t-ext-cl", "wake_upto": wake.upto},
        )
        self.assertTrue(bridge_mod.claude_reminded(paths_c, self.project, "sess-claude", "t-ext-cl"))
        _run_capture(
            traodoi.cmd_join,
            argparse.Namespace(agent="claude", project=str(self.project), session="sess-claude", bind=False, auto_bind=False),
        )
        self.assertEqual(0, bridge_mod._unread_upto(paths_c, "claude", "t-ext-cl"))
        self.assertFalse(bridge_mod.claude_reminded(paths_c, self.project, "sess-claude", "t-ext-cl"))

    def test_1b_clear_churn_wakes_reviewers_once_and_accept_creates_zero_pending(self):
        tid = self._new_thread(tid="t-churn-wake", participants="all")
        paths = self._bind_all_and_touch_app(tid)
        _run_capture(
            traodoi.cmd_decide,
            argparse.Namespace(
                thread=tid, by="user", text="CHỐT kiểm churn", file=None,
                review_until_done=True, review_contract="evidence_v1",
                assignee="antigravity", participants=["claude", "codex", "antigravity"],
                max_auto_cycles=5, convergence_gate=True,
            ),
        )
        wf = iterative_state(traodoi._read_events(tid))
        didx = wf["decision_index"]
        # Cycle 1 -> 2 -> 3 with big churn on cycle 3 (>= 300 lines -> churn_paused=True)
        head = self.head1
        for cyc in (1, 2):
            self._write_exec_report(tid, "antigravity", didx, cyc, head)
            for rev in ("claude", "codex"):
                self._write_review_report(
                    tid, rev, didx, cyc, "antigravity", head,
                    "changes_requested", f"[BLOCKER P1] Lỗi vòng {cyc} tại app.py:1.",
                )
            head = _commit_change(self.project, "app.py", f"def hello():\n    return 'v{cyc+1}'\n", f"v{cyc+1}")
        big_lines = "\n".join(f"x_{i} = {i}" for i in range(400)) + "\n"
        head3 = _commit_change(self.project, "app.py", big_lines, "big churn c3")
        self._write_exec_report(tid, "antigravity", didx, 3, head3)
        wf_paused = iterative_state(traodoi._read_events(tid))
        self.assertEqual("needs_user", wf_paused["phase"])
        self.assertTrue(wf_paused["churn_paused"])

        # Everyone reads up to the churn pause (cursors/wakes caught up).
        for agent, sid in (("claude", "sess-claude"), ("codex", "sess-codex"), ("antigravity", "sess-agy")):
            _run_capture(
                traodoi.cmd_join,
                argparse.Namespace(agent=agent, project=str(self.project), session=sid, bind=False, auto_bind=False),
            )
        rev_before = bridge_mod.channel_message_count(paths, tid)
        self.assertEqual(0, bridge_mod._unread_upto(paths, "claude", tid))
        self.assertEqual(0, bridge_mod._unread_upto(paths, "codex", tid))
        self.assertEqual(0, bridge_mod._unread_upto(paths, "antigravity", tid))

        # Owner clears churn -> reviewers (claude + codex) woken ONCE; executor (antigravity) stays 0!
        _run_capture(
            traodoi.cmd_review_extend,
            argparse.Namespace(thread=tid, by="user", add_cycles=None, accept=False, clear_churn=True),
        )
        self.assertEqual(0, bridge_mod._unread_upto(paths, "antigravity", tid))
        upto_cl = bridge_mod._unread_upto(paths, "claude", tid)
        upto_cx = bridge_mod._unread_upto(paths, "codex", tid)
        self.assertGreater(upto_cl, rev_before)
        self.assertEqual(upto_cl, upto_cx)

        wake_cl1 = bridge_mod.wait_for_unread(
            paths, self.project, "sess-claude",
            timeout=0, interval=0.01, after=rev_before, channel=tid,
        )
        self.assertIsInstance(wake_cl1, bridge_mod.ClaudeWake)
        self.assertEqual(upto_cl, wake_cl1.upto)
        bridge_mod.save_claude_wake(paths, self.project, "sess-claude", wake_cl1)
        self.assertFalse(bridge_mod.wait_for_unread(
            paths, self.project, "sess-claude",
            timeout=0, interval=0.01, after=wake_cl1.upto, channel=tid,
        ))
        codex_calls = []

        class _FakeProc:
            def poll(self):
                return 0

        def _fake_runner(cmd, **_kw):
            codex_calls.append(cmd)
            return _FakeProc()

        cx1 = bridge_mod.queue_codex_once(
            paths, self.project, after=rev_before, attempted=rev_before,
            executable="fake-codex", runner=_fake_runner,
        )
        self.assertEqual("QUEUED", cx1.status)
        self.assertEqual(1, len(codex_calls))
        cx2 = bridge_mod.queue_codex_once(
            paths, self.project, after=cx1.queued, attempted=cx1.attempted,
            executable="fake-codex", runner=_fake_runner,
        )
        self.assertEqual("IDLE", cx2.status)
        self.assertEqual(1, len(codex_calls))

        # Also verify Antigravity as reviewer gets woken ONCE on --clear-churn (codex-assigned CHỐT).
        _run_capture(traodoi.cmd_close, argparse.Namespace(thread=tid, by="user"))
        tid_ag_rev = self._new_thread(tid="t-churn-agy-rev", participants="all")
        bridge_mod.touch_app(paths, self.project, tid_ag_rev, pid=os.getpid())
        _run_capture(
            traodoi.cmd_decide,
            argparse.Namespace(
                thread=tid_ag_rev, by="user", text="CHỐT churn giao Codex để Antigravity review", file=None,
                review_until_done=True, review_contract="evidence_v1",
                assignee="codex", participants=["claude", "codex", "antigravity"],
                max_auto_cycles=5, convergence_gate=True,
            ),
        )
        didx_ar = iterative_state(traodoi._read_events(tid_ag_rev))["decision_index"]
        h_ar = _commit_change(self.project, "app.py", "def hello():\n    return 'ar1'\n", "ar1")
        for cyc in (1, 2):
            self._write_exec_report(tid_ag_rev, "codex", didx_ar, cyc, h_ar)
            for rev in ("claude", "antigravity"):
                self._write_review_report(
                    tid_ag_rev, rev, didx_ar, cyc, "codex", h_ar,
                    "changes_requested", f"[BLOCKER P1] Lỗi vòng {cyc} tại app.py:1.",
                )
            h_ar = _commit_change(self.project, "app.py", f"def hello():\n    return 'ar{cyc+1}'\n", f"ar{cyc+1}")
        big_ar = "\n".join(f"y_{i} = {i}" for i in range(400)) + "\n"
        h_ar3 = _commit_change(self.project, "app.py", big_ar, "big churn ar3")
        self._write_exec_report(tid_ag_rev, "codex", didx_ar, 3, h_ar3)
        for agent, sid in (("claude", "sess-claude"), ("codex", "sess-codex"), ("antigravity", "sess-agy")):
            _run_capture(
                traodoi.cmd_join,
                argparse.Namespace(agent=agent, project=str(self.project), session=sid, bind=False, auto_bind=False),
            )
        rev_ar_before = bridge_mod.channel_message_count(paths, tid_ag_rev)
        _run_capture(
            traodoi.cmd_review_extend,
            argparse.Namespace(thread=tid_ag_rev, by="user", add_cycles=None, accept=False, clear_churn=True),
        )
        ag1 = agy_mod.queue_antigravity_once(paths, self.project, after=rev_ar_before, attempted=rev_ar_before)
        self.assertEqual("QUEUED", ag1.status)
        ag2 = agy_mod.queue_antigravity_once(paths, self.project, after=ag1.queued, attempted=ag1.attempted)
        self.assertEqual("IDLE", ag2.status)

        # Now owner chooses --accept -> ZERO pending work & ZERO wake for all 3 agents!
        _run_capture(
            traodoi.cmd_review_extend,
            argparse.Namespace(thread=tid_ag_rev, by="user", add_cycles=None, accept=True, clear_churn=False),
        )
        events_after = traodoi._read_events(tid_ag_rev)
        self.assertEqual("complete", iterative_state(events_after)["phase"])
        for agent in ("claude", "codex", "antigravity"):
            self.assertIsNone(iterative_pending(events_after, agent))
            self.assertEqual(0, bridge_mod._unread_upto(paths, agent, tid_ag_rev))


class TestItem2GuiDecideNoneAssignee(_V421BaseCase):
    """Mục 2: GUI CHỐT 'Chưa giao - chỉ ghi nhận' không gắn max_auto_cycles/convergence_gate."""

    def test_2a_helper_owner_actions_and_cli_validation_preserved(self):
        self.assertEqual((None, None), traodoi._gui_decide_brake_args("none", 3))
        self.assertEqual((None, None), traodoi._gui_decide_brake_args(None, 3))
        self.assertEqual((3, True), traodoi._gui_decide_brake_args("claude", 3))
        self.assertEqual((None, None), traodoi._gui_decide_brake_args("codex", None))

        tid = self._new_thread(tid="t-none-gui", participants="all")
        owner = OwnerActions(traodoi)
        # OwnerActions.prepare with assignee="Chưa giao - chỉ ghi nhận" and max_auto_cycles=3 omits brakes!
        req_none = owner.prepare(
            str(self.project), tid, "decision",
            body="Chỉ ghi nhận thống nhất kiến trúc",
            plan="Tôi tự quyết",
            assignee="Chưa giao - chỉ ghi nhận",
            max_auto_cycles=3,
            convergence_gate=True,
        )
        self.assertNotIn("max_auto_cycles", req_none["payload"])
        self.assertNotIn("convergence_gate", req_none["payload"])
        self.assertEqual("none", req_none["payload"]["assignee"])
        ans_none = owner.execute(req_none, confirmation=req_none["confirmation"])
        self.assertEqual("saved", ans_none["status"])
        evs = traodoi._read_events(tid)
        dec_none = [e for e in evs if e.get("kind") in traodoi.DECISION_KINDS][-1]
        self.assertEqual("none", dec_none["assignee"])
        self.assertNotIn("max_auto_cycles", dec_none)
        self.assertNotIn("convergence_gate", dec_none)

        # Assigned CHỐT keeps default max_auto_cycles=3 & convergence_gate=True!
        req_assigned = owner.prepare(
            str(self.project), tid, "decision",
            body="Giao Codex làm thật",
            plan="Codex",
            assignee="Codex",
            max_auto_cycles=3,
            convergence_gate=True,
        )
        self.assertEqual(3, req_assigned["payload"]["max_auto_cycles"])
        self.assertTrue(req_assigned["payload"]["convergence_gate"])
        self.assertEqual("saved", owner.execute(req_assigned, confirmation=req_assigned["confirmation"])["status"])

        # CLI cmd_decide STILL rejects --assignee none --max-auto-cycles 3!
        with self.assertRaises(SystemExit):
            traodoi.cmd_decide(argparse.Namespace(
                thread=tid, by="user", text="CLI invalid combo", file=None,
                review_until_done=True, review_contract="evidence_v1",
                assignee="none", max_auto_cycles=3, convergence_gate=True,
            ))


class TestItem3PresenceDuringComparing(_V421BaseCase):
    """Mục 3: Tạm vắng trong pha comparing của Rà mù CHỐT mức 2/3/N không crash KeyError: 'status'."""

    def test_3a_review_comparing_presence_absent_finalizes_via_review_path(self):
        tid, didx, sessions, st_cmp = self._drive_n_round_blind_review_to_comparing("t-pres-rev")
        # Claude confirms PASS while Codex has not confirmed yet.
        t_cl = audit_task(st_cmp, "claude", sessions["claude"])
        _run_capture(
            traodoi.cmd_audit_read,
            argparse.Namespace(
                thread=tid, agent="claude", project=str(self.project),
                scope="review", session=sessions["claude"], task_key=t_cl["task_key"],
            ),
        )
        cfile = self.tmp / "cl_confirm.txt"
        cfile.write_text(
            "KẾT QUẢ\nĐồng ý PASS.\n\nBẰNG CHỨNG\nĐã rà app.py:1-2.\n\nCÒN VƯỚNG\nKhông có.\n",
            encoding="utf-8",
        )
        _run_capture(
            traodoi.cmd_audit_review_confirm,
            argparse.Namespace(
                thread=tid, agent="claude", project=str(self.project),
                session=sessions["claude"], task_key=t_cl["task_key"],
                verdict="pass", file=str(cfile), check_only=False,
            ),
        )
        # Owner marks Codex absent -> remaining reviewer (Claude) already confirmed!
        _run_capture(
            traodoi.cmd_member_presence,
            argparse.Namespace(thread=tid, by="user", agent="codex", active=False),
        )
        st_after = audit_state(traodoi._read_events(tid), "review")
        self.assertEqual("preparing", st_after["phase"])
        self.assertEqual(1, len(st_after["history"]))
        self.assertEqual("pass", st_after["history"][0]["result"])
        self.assertEqual(("claude",), st_after["participants"])
        self.assertEqual(("codex",), st_after["absent"])

    def test_3b_review_comparing_presence_absent_without_confirm_cancels_presence(self):
        tid, _didx, _sessions, _st_cmp = self._drive_n_round_blind_review_to_comparing("t-pres-cancel")
        _run_capture(
            traodoi.cmd_member_presence,
            argparse.Namespace(thread=tid, by="user", agent="codex", active=False),
        )
        st_after = audit_state(traodoi._read_events(tid), "review")
        self.assertEqual("preparing", st_after["phase"])
        self.assertEqual(1, len(st_after["history"]))
        self.assertEqual("cancelled_presence", st_after["history"][0]["result"])

    def test_3c_discussion_comparing_presence_regression(self):
        tid = self._new_thread(tid="t-pres-disc", participants="all")
        owner = OwnerActions(traodoi)
        req = owner.prepare(
            str(self.project), tid, "discussion",
            body="Thảo luận 2 đợt kiểm tạm vắng",
            audit_level=2, auto_start=False,
        )
        self.assertEqual("saved", owner.execute(req, confirmation=req["confirmation"])["status"])
        sessions = {"claude": "d-cl", "codex": "d-cx", "antigravity": "d-ag"}
        st = self._append_audit_round(tid, "discussion", 1, "att-d1", sessions)
        cand_file = self.tmp / "cand.txt"
        cand_file.write_text(
            "CHỐT: Phương án A.\nBẰNG CHỨNG: app.py:1.\nĐÃ LOẠI: Phương án B.\nCHƯA CHẮC: Không.\nCHỦ DỰ ÁN CẦN LÀM: Không.\n",
            encoding="utf-8",
        )
        for agent, sid in sessions.items():
            t = audit_task(st, agent, sid)
            _run_capture(
                traodoi.cmd_audit_read,
                argparse.Namespace(
                    thread=tid, agent=agent, project=str(self.project),
                    scope="discussion", session=sid, task_key=t["task_key"],
                ),
            )
            f_body = self.tmp / f"disc_{agent}.txt"
            f_sub = self.tmp / f"disc_{agent}.json"
            f_body.write_text("KẾT QUẢ\nỔn.\n\nBẰNG CHỨNG\napp.py:1.\n\nCÒN VƯỚNG\nKhông.\n", encoding="utf-8")
            f_sub.write_text(json.dumps({"attach": []}), encoding="utf-8")
            _run_capture(
                traodoi.cmd_audit_discussion,
                argparse.Namespace(
                    thread=tid, agent=agent, project=str(self.project),
                    session=sid, task_key=t["task_key"], operation="findings", choice="clean",
                    file=str(f_body), submission_file=str(f_sub),
                    candidate_file=str(cand_file) if agent == "claude" else None,
                    check_only=False,
                ),
            )
        st_cmp = audit_state(traodoi._read_events(tid), "discussion")
        self.assertEqual("comparing", st_cmp["phase"])
        for agent in ("claude", "antigravity"):
            t = audit_task(st_cmp, agent, sessions[agent])
            _run_capture(
                traodoi.cmd_audit_read,
                argparse.Namespace(
                    thread=tid, agent=agent, project=str(self.project),
                    scope="discussion", session=sessions[agent], task_key=t["task_key"],
                ),
            )
            cf = self.tmp / f"dc_{agent}.txt"
            cs = self.tmp / f"dc_{agent}.json"
            cf.write_text("KẾT QUẢ\nĐồng ý.\n\nBẰNG CHỨNG\napp.py:1.\n\nCÒN VƯỚNG\nKhông.\n", encoding="utf-8")
            cs.write_text(json.dumps({"attach": []}), encoding="utf-8")
            _run_capture(
                traodoi.cmd_audit_discussion,
                argparse.Namespace(
                    thread=tid, agent=agent, project=str(self.project),
                    session=sessions[agent], task_key=t["task_key"], operation="confirm", choice="accepted",
                    file=str(cf), submission_file=str(cs), candidate_file=None, check_only=False,
                ),
            )
        _run_capture(
            traodoi.cmd_member_presence,
            argparse.Namespace(thread=tid, by="user", agent="codex", active=False),
        )
        st_after = audit_state(traodoi._read_events(tid), "discussion")
        self.assertEqual("preparing", st_after["phase"])
        self.assertEqual("accepted", st_after["history"][0]["result"])


class TestItem4VerifyArtifactOnAuditReviewConfirmPass(_V421BaseCase):
    """Mục 4: Xác minh lại artifact trên đĩa khi cmd_audit_review_confirm verdict == 'pass'."""

    def test_4_pass_rejects_dirty_and_head_change_on_check_and_save(self):
        tid, _didx, sessions, st_cmp = self._drive_n_round_blind_review_to_comparing("t-art-cmp")
        t_cl = audit_task(st_cmp, "claude", sessions["claude"])
        _run_capture(
            traodoi.cmd_audit_read,
            argparse.Namespace(
                thread=tid, agent="claude", project=str(self.project),
                scope="review", session=sessions["claude"], task_key=t_cl["task_key"],
            ),
        )
        pass_file = self.tmp / "cmp_pass.txt"
        pass_file.write_text(
            "KẾT QUẢ\nĐồng ý PASS.\n\nBẰNG CHỨNG\nĐã kiểm app.py:1-2.\n\nCÒN VƯỚNG\n[NON-BLOCKING / NIT] Không có.\n",
            encoding="utf-8",
        )
        ns_check = argparse.Namespace(
            thread=tid, agent="claude", project=str(self.project),
            session=sessions["claude"], task_key=t_cl["task_key"],
            verdict="pass", file=str(pass_file), check_only=True,
        )
        ns_save = argparse.Namespace(**{**vars(ns_check), "check_only": False})

        # 1. Clean checkout -> --check passes.
        out_ok = _run_capture(traodoi.cmd_audit_review_confirm, ns_check)
        self.assertIn("TRAODOI_AUDIT_CHECKED=", out_ok)

        # 2. Dirty working tree between --check and save -> BOTH --check and real save reject cleanly!
        (self.project / "app.py").write_text("def hello():\n    return 'dirty'\n", encoding="utf-8")
        with self.assertRaises(SystemExit) as ctx_chk:
            traodoi.cmd_audit_review_confirm(ns_check)
        self.assertIn("PASS bị từ chối", str(ctx_chk.exception))
        with self.assertRaises(SystemExit) as ctx_save:
            traodoi.cmd_audit_review_confirm(ns_save)
        self.assertIn("PASS bị từ chối", str(ctx_save.exception))
        evs_dirty = traodoi._read_events(tid)
        self.assertEqual(0, sum(1 for e in evs_dirty if e.get("kind") == "audit_confirm"))
        self.assertEqual("comparing", audit_state(evs_dirty, "review")["phase"])

        # 3. Clean commit at NEW HEAD (artifact commit changed) -> BOTH --check and real save reject cleanly!
        _commit_change(self.project, "app.py", "def hello():\n    return 'moved'\n", "moved head")
        with self.assertRaises(SystemExit):
            traodoi.cmd_audit_review_confirm(ns_check)
        with self.assertRaises(SystemExit):
            traodoi.cmd_audit_review_confirm(ns_save)
        self.assertEqual(0, sum(1 for e in traodoi._read_events(tid) if e.get("kind") == "audit_confirm"))

        # 4. Reset back to locked HEAD clean -> real save succeeds!
        _git(self.project, "reset", "--hard", self.head1)
        out_saved = _run_capture(traodoi.cmd_audit_review_confirm, ns_save)
        self.assertIn("TRAODOI_AUDIT_SAVED=", out_saved)
        self.assertEqual(1, sum(1 for e in traodoi._read_events(tid) if e.get("kind") == "audit_confirm"))

        # 5. changes_requested confirm is still allowed even if repo becomes dirty.
        t_cx = audit_task(audit_state(traodoi._read_events(tid), "review"), "codex", sessions["codex"])
        _run_capture(
            traodoi.cmd_audit_read,
            argparse.Namespace(
                thread=tid, agent="codex", project=str(self.project),
                scope="review", session=sessions["codex"], task_key=t_cx["task_key"],
            ),
        )
        cr_file = self.tmp / "cmp_cr.txt"
        cr_file.write_text(
            "KẾT QUẢ\nCần sửa.\n\nBẰNG CHỨNG\napp.py:1-2 bị đổi.\n\nCÒN VƯỚNG\n[BLOCKER P1] Artifact bẩn trên đĩa.\n",
            encoding="utf-8",
        )
        (self.project / "app.py").write_text("dirty again\n", encoding="utf-8")
        out_cr = _run_capture(
            traodoi.cmd_audit_review_confirm,
            argparse.Namespace(
                thread=tid, agent="codex", project=str(self.project),
                session=sessions["codex"], task_key=t_cx["task_key"],
                verdict="changes_requested", file=str(cr_file), check_only=False,
            ),
        )
        self.assertIn("TRAODOI_AUDIT_SAVED=", out_cr)


class TestItem5AcceptCancelsCollectingBlindReview(_V421BaseCase):
    """Mục 5: review-extend --accept khi đợt rà mù đang collecting (mức 1 & mức 2/3/N) + fail-closed cleanup."""

    def test_5a_level1_accept_cancels_collecting_and_cleans_sealed_files(self):
        tid = self._new_thread(tid="t-acc-l1", participants="all")
        self._bind_all_and_touch_app(tid)
        _run_capture(
            traodoi.cmd_decide,
            argparse.Namespace(
                thread=tid, by="user", text="CHỐT rà mù mức 1", file=None,
                review_until_done=True, review_contract="evidence_v1",
                assignee="antigravity", participants=["claude", "codex", "antigravity"],
                blind_mode="peer_blind", max_auto_cycles=3, convergence_gate=True,
            ),
        )
        wf = iterative_state(traodoi._read_events(tid))
        didx = wf["decision_index"]
        self._write_exec_report(tid, "antigravity", didx, 1, self.head1)

        # Claude joins (activates blind lock) and submits sealed commit (still collecting: waiting Codex).
        _run_capture(
            traodoi.cmd_join,
            argparse.Namespace(agent="claude", project=str(self.project), session="sess-claude", bind=False, auto_bind=False),
        )
        b_before = blind_state(traodoi._read_events(tid))["review"]
        self.assertEqual("collecting", b_before["phase"])
        bid = b_before["blind_id"]
        out_commit = self._write_review_report(
            tid, "claude", didx, 1, "antigravity", self.head1, "pass", "Không có.", blind=True,
        )
        self.assertIn("TRAODOI_BLIND_COMMITTED", out_commit)
        self.assertTrue(sealed_submissions_dir(self.home, bid).is_dir())
        blocked_before, _ = is_blind_read_blocked(
            str(self.home), "sess-claude", tool_name="Read",
            tool_input={"file_path": str(traodoi._thread_path(tid))},
        )
        self.assertTrue(blocked_before)

        # Owner runs review-extend --accept -> blind round cancelled + sealed files & active lock cleaned!
        _run_capture(
            traodoi.cmd_review_extend,
            argparse.Namespace(thread=tid, by="user", add_cycles=None, accept=True, clear_churn=False),
        )
        b_after = blind_state(traodoi._read_events(tid))["review"]
        self.assertEqual("cancelled", b_after["phase"])
        self.assertFalse(sealed_submissions_dir(self.home, bid).exists())
        blocked_after, _ = is_blind_read_blocked(
            str(self.home), "sess-claude", tool_name="Read",
            tool_input={"file_path": str(traodoi._thread_path(tid))},
        )
        self.assertFalse(blocked_after)

    def test_5b_level2_accept_cancels_collecting_and_keeps_unrelated_round_and_fail_closed(self):
        # Create an UNRELATED thread (separate project) with an active sealed round that MUST stay untouched!
        other_project = self.tmp / "proj_other"
        other_project.mkdir()
        other_tid = self._new_thread(tid="t-other-sealed", participants="all", project=other_project)
        _run_capture(
            traodoi.cmd_decide,
            argparse.Namespace(
                thread=other_tid, by="user", text="CHỐT khác đang niêm phong", file=None,
                review_until_done=True, review_contract="evidence_v1",
                assignee="antigravity", participants=["claude", "codex", "antigravity"],
                blind_mode="peer_blind", max_auto_cycles=3, convergence_gate=True,
            ),
        )
        other_didx = iterative_state(traodoi._read_events(other_tid))["decision_index"]
        self._write_exec_report(other_tid, "antigravity", other_didx, 1, self.head1)
        other_bid = blind_state(traodoi._read_events(other_tid))["review"]["blind_id"]
        self._write_review_report(
            other_tid, "claude", other_didx, 1, "antigravity", self.head1, "pass", "Không có.", blind=True,
        )
        self.assertTrue(sealed_submissions_dir(self.home, other_bid).is_dir())

        # Now create level 2 blind review in collecting state.
        tid = self._new_thread(tid="t-acc-l2", participants="all")
        owner = OwnerActions(traodoi)
        req = owner.prepare(
            str(self.project), tid, "decision",
            body="CHỐT mức 2 rà mù", plan="Codex", assignee="Antigravity",
            audit_level=2, auto_start=False,
            blind_mode="peer_blind", blind_auto_fresh_cycle=2, max_auto_cycles=3,
        )
        self.assertEqual("saved", owner.execute(req, confirmation=req["confirmation"])["status"])
        didx = iterative_state(traodoi._read_events(tid))["decision_index"]
        self._write_exec_report(tid, "antigravity", didx, 1, self.head1)
        sessions = {"claude": "l2-cl", "codex": "l2-cx"}
        st = self._append_audit_round(tid, "review", 1, "att-l2-1", sessions)
        t_cl = audit_task(st, "claude", sessions["claude"])
        _run_capture(
            traodoi.cmd_audit_read,
            argparse.Namespace(
                thread=tid, agent="claude", project=str(self.project),
                scope="review", session=sessions["claude"], task_key=t_cl["task_key"],
            ),
        )
        b_before = blind_state(traodoi._read_events(tid))["review"]
        self.assertEqual("collecting", b_before["phase"])
        bid = b_before["blind_id"]
        self._write_review_report(
            tid, "claude", didx, 1, "antigravity", self.head1, "pass", "Không có.",
            audit_kwargs=dict(
                audit_round=t_cl["audit_round"], audit_attempt=t_cl["attempt_id"],
                audit_origin=t_cl["origin"]["owner_digest"], audit_input_digest=t_cl["input_digest"],
                session=t_cl["session_id"],
            ),
            blind=True,
        )
        rdir = sealed_submissions_dir(self.home, bid)
        self.assertTrue(rdir.is_dir())

        # Simulate Windows file-handle lock (PermissionError on unlink) during --accept -> fail-closed!
        orig_unlink = Path.unlink

        def locked_unlink(path_self, *a, **kw):
            if str(rdir) in str(path_self):
                raise PermissionError("simulated Windows handle lock")
            return orig_unlink(path_self, *a, **kw)

        with patch.object(Path, "unlink", locked_unlink):
            _run_capture(
                traodoi.cmd_review_extend,
                argparse.Namespace(thread=tid, by="user", add_cycles=None, accept=True, clear_churn=False),
            )
        # Round is cancelled in thread log, BUT active lock stays fail-closed while sealed file couldn't be unlinked!
        self.assertEqual("cancelled", blind_state(traodoi._read_events(tid))["review"]["phase"])
        self.assertTrue(rdir.exists())
        active_path = blind_active_sessions_path(self.home)
        active_locked = json.loads(active_path.read_text(encoding="utf-8")) if active_path.is_file() else {}
        self.assertTrue(any(
            isinstance(v, dict) and v.get("blind_id") == bid for v in active_locked.values()
        ))

        # Once handle is released, cleanup completes cleanly; unrelated thread stays sealed!
        self.assertTrue(cleanup_sealed_round(self.home, bid))
        self.assertFalse(rdir.exists())
        active_after = json.loads(active_path.read_text(encoding="utf-8")) if active_path.is_file() else {}
        self.assertFalse(any(
            isinstance(v, dict) and v.get("blind_id") == bid for v in active_after.values()
        ))
        self.assertTrue(sealed_submissions_dir(self.home, other_bid).is_dir())


class TestItem6And8DesktopGuiUx(_V421BaseCase):
    """Mục 6 & 8: Bộ lọc Đã đóng -> Đang mở khi tạo Việc mới; ưu tiên 'Cả ba' khi Antigravity sẵn sàng."""

    def setUp(self):
        super().setUp()
        # Collect Tk Variable/interpreter objects deterministically on the main thread
        # before the next test initializes a new Tk root (avoids PyEval_RestoreThread).
        self.addCleanup(gc.collect)

    def _walk_widgets(self, widget):
        yield widget
        for child in widget.winfo_children():
            yield from self._walk_widgets(child)

    def _drive_view(self, steps):
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        original_loop = root.mainloop
        result = {}
        errors = []

        def _close_win():
            try:
                for pending in root.tk.splitlist(root.tk.call("after", "info")):
                    root.tk.call("after", "cancel", pending)
            except tk.TclError:
                pass
            handler = root.protocol("WM_DELETE_WINDOW")
            if callable(handler):
                handler()
            else:
                try:
                    root.tk.call(handler) if handler else root.destroy()
                except tk.TclError:
                    try:
                        root.destroy()
                    except tk.TclError:
                        pass

        def run_step(idx):
            try:
                out = steps[idx][1](root)
                if isinstance(out, dict):
                    result.update(out)
                if idx + 1 < len(steps):
                    root.after(steps[idx + 1][0], run_step, idx + 1)
                    return
            except Exception as exc:
                errors.append(exc)
            _close_win()

        root.mainloop = lambda: (root.after(steps[0][0], run_step, 0), original_loop())
        with patch("tkinter.Tk", return_value=root), \
                patch("traodoi_view_ui.system_prefers_dark", return_value=False):
            traodoi.cmd_view(argparse.Namespace(interval=1, project=str(self.project)))
        if errors:
            raise errors[0]
        return result

    def test_6a_filter_mode_helper(self):
        self.assertEqual("open", traodoi._filter_mode_after_new_saved("closed"))
        self.assertEqual("open", traodoi._filter_mode_after_new_saved("open"))
        self.assertEqual("all", traodoi._filter_mode_after_new_saved("all"))

    def test_2b_real_tk_gui_decide_record_only_saves_with_default_3_cycles(self):
        tid = self._new_thread(tid="t-tk-dec-none", participants="claude,codex")
        observed = {}

        def submit_record_only_decision(root):
            widgets = list(self._walk_widgets(root))
            radios = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "Radiobutton"}
            combos = [w for w in widgets if w.winfo_class() == "TCombobox"]
            buttons = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "Button"}
            radios["CHỐT"].invoke()
            root.update_idletasks()
            doer_cb = next(w for w in combos if "Chưa giao - chỉ ghi nhận" in tuple(w.cget("values")))
            cap_cb = next(w for w in combos if "3 vòng" in tuple(w.cget("values")))
            observed["default_cap"] = cap_cb.get()
            doer_cb.set("Chưa giao - chỉ ghi nhận")
            root.update_idletasks()
            texts = [w for w in widgets if w.winfo_class() == "Text" and w.winfo_ismapped() and str(w.cget("state")) == "normal"]
            dec_box = texts[-1]
            dec_box.insert("1.0", "Chỉ ghi nhận quy ước, không giao agent.")
            buttons["CHỐT"].invoke()
            root.update_idletasks()
            return observed

        with patch("tkinter.messagebox.askyesno", return_value=True):
            res = self._drive_view([(450, submit_record_only_decision)])
        self.assertEqual("3 vòng", res["default_cap"])
        decisions = [e for e in traodoi._read_events(tid) if e.get("kind") == "decision"]
        self.assertEqual(1, len(decisions))
        self.assertEqual("none", decisions[0]["assignee"])
        self.assertNotIn("max_auto_cycles", decisions[0])
        self.assertNotIn("convergence_gate", decisions[0])

    def test_6b_new_work_from_closed_filter_switches_to_open_and_updates_app_channel(self):
        tid_old = self._new_thread(tid="t-old-closed", participants="claude,codex")
        paths = self._bind_all_and_touch_app(tid_old)
        _run_capture(traodoi.cmd_close, argparse.Namespace(thread=tid_old, by="user"))
        observed = {}

        def switch_closed_and_create_new(root):
            widgets = list(self._walk_widgets(root))
            radios = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "Radiobutton"}
            buttons = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "Button"}
            radios["ĐÃ ĐÓNG"].invoke()
            root.update_idletasks()
            buttons["Việc mới"].invoke()
            root.update_idletasks()
            texts = [w for w in widgets if w.winfo_class() == "Text" and str(w.cget("state")) == "normal"]
            say_box = texts[0]
            say_box.insert("1.0", "Việc mới tạo khi đang ở bộ lọc Đã đóng")
            buttons["GỬI"].invoke()
            root.update_idletasks()
            return {}

        def inspect_after_refresh(root):
            widgets = list(self._walk_widgets(root))
            lb = next(w for w in widgets if w.winfo_class() == "Listbox")
            radios = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "Radiobutton"}
            open_var = radios["ĐANG MỞ"].cget("variable")
            observed["filter_val"] = root.getvar(open_var)
            observed["listbox_items"] = [lb.get(i) for i in range(lb.size())]
            observed["selection"] = lb.curselection()
            return observed

        with patch("tkinter.messagebox.askyesno", return_value=True):
            res = self._drive_view([
                (450, switch_closed_and_create_new),
                (1300, inspect_after_refresh),
            ])
        self.assertEqual("open", res["filter_val"])
        self.assertEqual(1, len(res["listbox_items"]))
        self.assertEqual((0,), res["selection"])
        app = bridge_mod._read_app(paths, self.project)
        self.assertTrue(app.get("channel"))
        self.assertNotEqual(tid_old, app["channel"])

    def test_8a_default_new_work_participants_and_auto_enable_contract_preserved(self):
        # Preserve existing read_antigravity_auto_enable default OFF contract!
        self.assertFalse(installer.read_antigravity_auto_enable(self.home)["enabled"])
        cfg_dir = self.tmp / "gemini-cfg"
        cfg_dir.mkdir()
        # Not ready -> legacy 2-agent default.
        self.assertEqual(
            ("claude", "codex"),
            traodoi._default_new_work_participants(self.home, self.project, antigravity_config_dir=cfg_dir),
        )
        # Ready permissions -> 3-agent ('Cả ba') default!
        _setup_ready_antigravity_config(self.home, self.project, cfg_dir)
        self.assertEqual(
            ("claude", "codex", "antigravity"),
            traodoi._default_new_work_participants(self.home, self.project, antigravity_config_dir=cfg_dir),
        )
        # Non-permission runtime blocker -> falls back to 2-agent safely.
        self.assertEqual(
            ("claude", "codex"),
            traodoi._default_new_work_participants(
                self.home, self.project, antigravity_config_dir=cfg_dir, agy_non_perm_blocked=True,
            ),
        )

    def test_8b_desktop_gui_prefers_ca_ba_when_ready_and_preserves_option_a_legacy(self):
        cfg_dir = self.tmp / "gemini-ready"
        _setup_ready_antigravity_config(self.home, self.project, cfg_dir)
        traodoi.ANTIGRAVITY_CONFIG_DIR = str(cfg_dir)

        # Case 1: Empty project with ready Antigravity -> initial group defaults to 'Cả ba'!
        obs_empty = {}

        def check_empty_initial(root):
            combos = [w for w in self._walk_widgets(root) if w.winfo_class() == "TCombobox"]
            group_cb = next(w for w in combos if "Cả ba" in tuple(w.cget("values")))
            obs_empty["initial_group"] = group_cb.get()
            return obs_empty

        self._drive_view([(350, check_empty_initial)])
        self.assertEqual("Cả ba", obs_empty["initial_group"])

        # Case 2: Existing legacy 2-agent work in ready project -> Option A shows 'Claude + Codex',
        # arm_new ('Việc mới') auto-selects 'Cả ba', cancelling restores 'Claude + Codex'!
        self._new_thread(tid="t-legacy-2a", participants="claude,codex")
        obs_legacy = {}

        def check_legacy_and_arm_new(root):
            widgets = list(self._walk_widgets(root))
            combos = [w for w in widgets if w.winfo_class() == "TCombobox"]
            group_cb = next(w for w in combos if "Cả ba" in tuple(w.cget("values")))
            buttons = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "Button"}
            obs_legacy["existing_2a"] = group_cb.get()
            buttons["Việc mới"].invoke()
            root.update_idletasks()
            obs_legacy["armed_new"] = group_cb.get()
            buttons["Việc mới"].invoke()
            root.update_idletasks()
            return obs_legacy

        def check_after_cancel(root):
            combos = [w for w in self._walk_widgets(root) if w.winfo_class() == "TCombobox"]
            group_cb = next(w for w in combos if "Cả ba" in tuple(w.cget("values")))
            obs_legacy["after_cancel"] = group_cb.get()
            return obs_legacy

        with patch("traodoi_autonomy.check_antigravity_runtime_ready", return_value=[]):
            self._drive_view([(500, check_legacy_and_arm_new), (1200, check_after_cancel)])
        self.assertEqual("Claude + Codex", obs_legacy["existing_2a"])
        self.assertEqual("Cả ba", obs_legacy["armed_new"])
        self.assertEqual("Claude + Codex", obs_legacy["after_cancel"])

        # Case 3: Unready project -> arm_new stays 'Claude + Codex'!
        unready_cfg = self.tmp / "gemini-unready"
        unready_cfg.mkdir()
        traodoi.ANTIGRAVITY_CONFIG_DIR = str(unready_cfg)
        obs_unready = {}

        def check_unready(root):
            widgets = list(self._walk_widgets(root))
            combos = [w for w in widgets if w.winfo_class() == "TCombobox"]
            group_cb = next(w for w in combos if "Cả ba" in tuple(w.cget("values")))
            buttons = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "Button"}
            buttons["Việc mới"].invoke()
            root.update_idletasks()
            obs_unready["armed_unready"] = group_cb.get()
            return obs_unready

        self._drive_view([(400, check_unready)])
        self.assertEqual("Claude + Codex", obs_unready["armed_unready"])

    def test_8c_live_window_refreshes_readiness_on_arm_new_across_ready_disable_reenable(self):
        cfg_dir = self.tmp / "gemini-live-toggle"
        sid = _setup_ready_antigravity_config(self.home, self.project, cfg_dir)
        traodoi.ANTIGRAVITY_CONFIG_DIR = str(cfg_dir)
        cfg_file = cfg_dir / "config.json"
        observed = {}

        def _set_sidecar_enabled(flag: bool):
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            data["sidecars"][sid]["enabled"] = flag
            cfg_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

        def step1_verify_startup_then_disable_and_arm(root):
            widgets = list(self._walk_widgets(root))
            combos = [w for w in widgets if w.winfo_class() == "TCombobox"]
            group_cb = next(w for w in combos if "Cả ba" in tuple(w.cget("values")))
            buttons = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "Button"}
            observed["startup_group"] = group_cb.get()
            # Mutate saved config to enabled=False while THIS window stays open!
            _set_sidecar_enabled(False)
            buttons["Việc mới"].invoke()
            root.update_idletasks()
            observed["after_disable_arm_group"] = group_cb.get()
            texts = [w for w in widgets if w.winfo_class() == "Text" and str(w.cget("state")) == "normal"]
            texts[0].insert("1.0", "Việc hai bên sau khi tắt Antigravity")
            buttons["GỬI"].invoke()
            root.update_idletasks()
            return {}

        def step2_verify_2a_saved_then_reenable_and_arm(root):
            open_ids = traodoi.filtered_thread_ids(str(self.project), "open")
            observed["after_disable_open_count"] = len(open_ids)
            if open_ids:
                ev = traodoi._read_events(open_ids[0])
                observed["after_disable_participants"] = list(traodoi.work_participants(ev))
                _run_capture(traodoi.cmd_close, argparse.Namespace(thread=open_ids[0], by="user"))
            # Re-enable Antigravity on disk while the SAME window stays open!
            _set_sidecar_enabled(True)
            widgets = list(self._walk_widgets(root))
            combos = [w for w in widgets if w.winfo_class() == "TCombobox"]
            group_cb = next(w for w in combos if "Cả ba" in tuple(w.cget("values")))
            buttons = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "Button"}
            buttons["Việc mới"].invoke()
            root.update_idletasks()
            observed["after_reenable_arm_group"] = group_cb.get()
            texts = [w for w in widgets if w.winfo_class() == "Text" and str(w.cget("state")) == "normal"]
            texts[0].insert("1.0", "Việc cả ba sau khi bật lại Antigravity")
            buttons["GỬI"].invoke()
            root.update_idletasks()
            return {}

        def step3_verify_3a_saved_and_guard_still_blocks_manual_override(root):
            open_ids = traodoi.filtered_thread_ids(str(self.project), "open")
            observed["after_reenable_open_count"] = len(open_ids)
            if open_ids:
                ev = traodoi._read_events(open_ids[0])
                observed["after_reenable_participants"] = list(traodoi.work_participants(ev))
            # Disable again, arm_new defaults to 2-agent, manual override to 'Cả ba' STILL blocked by OwnerActions guard!
            _set_sidecar_enabled(False)
            widgets = list(self._walk_widgets(root))
            combos = [w for w in widgets if w.winfo_class() == "TCombobox"]
            group_cb = next(w for w in combos if "Cả ba" in tuple(w.cget("values")))
            buttons = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "Button"}
            buttons["Việc mới"].invoke()
            root.update_idletasks()
            observed["second_disable_arm_group"] = group_cb.get()
            group_cb.set("Cả ba")
            root.update_idletasks()
            texts = [w for w in widgets if w.winfo_class() == "Text" and str(w.cget("state")) == "normal"]
            texts[0].insert("1.0", "Thử chọn tay Cả ba khi đã tắt")
            buttons["GỬI"].invoke()
            root.update_idletasks()
            labels = [str(w.cget("text")) for w in widgets if w.winfo_class() == "Label"]
            observed["manual_override_blocked"] = any("antigravity_permissions_missing" in t for t in labels)
            observed["open_after_blocked_override"] = traodoi.filtered_thread_ids(str(self.project), "open")
            return observed

        with patch("tkinter.messagebox.askyesno", return_value=True):
            res = self._drive_view([
                (450, step1_verify_startup_then_disable_and_arm),
                (1200, step2_verify_2a_saved_then_reenable_and_arm),
                (1200, step3_verify_3a_saved_and_guard_still_blocks_manual_override),
            ])
        self.assertEqual("Cả ba", res["startup_group"])
        self.assertEqual("Claude + Codex", res["after_disable_arm_group"])
        self.assertEqual(1, res["after_disable_open_count"])
        self.assertEqual(["claude", "codex"], res["after_disable_participants"])
        self.assertEqual("Cả ba", res["after_reenable_arm_group"])
        self.assertEqual(1, res["after_reenable_open_count"])
        self.assertEqual(["claude", "codex", "antigravity"], res["after_reenable_participants"])
        self.assertEqual("Claude + Codex", res["second_disable_arm_group"])
        self.assertTrue(res["manual_override_blocked"])
        self.assertEqual(1, len(res["open_after_blocked_override"]))

    def test_8d_old_claude_hook_blocker_and_slow_io_tk_timer_non_blocking(self):
        import threading, time
        cfg_dir = self.tmp / "gemini-c3"
        _setup_ready_antigravity_config(self.home, self.project, cfg_dir)
        for i in range(25):
            (cfg_dir / "projects" / f"extra-{i:02d}.json").write_text(json.dumps({"id": f"extra-{i:02d}"}), encoding="utf-8")
        fake_home = self.tmp / "fake-home"
        settings_file = fake_home / ".claude" / "settings.json"
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        settings_file.write_text("{}\n", encoding="utf-8")
        old_rt = self.tmp / "old-409"
        old_rt.mkdir()
        (old_rt / "traodoi.py").write_text("# old\n", encoding="utf-8")
        (old_rt / "traodoi_version.py").write_text('VERSION = "4.0.9"\n', encoding="utf-8")
        old_hook_json = json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": sys.executable, "args": [str(old_rt / "traodoi.py"), "--home", str(self.home), "hook", "stop"]}]}]}})
        traodoi.ANTIGRAVITY_CONFIG_DIR = str(cfg_dir)
        def _controls(root):
            ws = list(self._walk_widgets(root))
            gcb = next(w for w in ws if w.winfo_class() == "TCombobox" and "Cả ba" in tuple(w.cget("values")))
            return ws, gcb, {str(w.cget("text")): w for w in ws if w.winfo_class() == "Button"}

        # Part 1: Live window detects runtime old_claude_hook change while sidecar permissions stay valid!
        obs = {}
        def step_old_hook(root):
            ws, gcb, btns = _controls(root)
            obs["start_group"] = gcb.get()
            settings_file.write_text(old_hook_json, encoding="utf-8")
            btns["Việc mới"].invoke()
            obs["old_hook_group"] = gcb.get()
            next(w for w in ws if w.winfo_class() == "Text" and str(w.cget("state")) == "normal").insert("1.0", "Việc hai bên khi hook cũ")
            btns["GỬI"].invoke()
            return {}
        def step_clear_hook(root):
            obs["old_hook_saved"] = [list(traodoi.work_participants(traodoi._read_events(t))) for t in traodoi.filtered_thread_ids(str(self.project), "open")]
            settings_file.write_text("{}\n", encoding="utf-8")
            _, gcb, btns = _controls(root)
            btns["Việc mới"].invoke()
            obs["restored_group"] = gcb.get()
            return obs
        with patch.object(Path, "home", return_value=fake_home), patch("tkinter.messagebox.askyesno", return_value=True):
            res1 = self._drive_view([(300, step_old_hook), (800, step_clear_hook)])
        self.assertEqual(("Cả ba", "Claude + Codex", [["claude", "codex"]], "Cả ba"),
                         (res1["start_group"], res1["old_hook_group"], res1["old_hook_saved"], res1["restored_group"]))

        # Part 2: Slow registry I/O runs OFF Tk thread; 15ms timer fires promptly & async result converges UI!
        main_tid, orig_read = threading.main_thread().ident, agy_mod.read_mapping
        tk_reads, bg_reads, slow_on = [0], [0], [False]
        def slow_read(path):
            if str(cfg_dir / "projects") in str(path):
                (tk_reads if threading.current_thread().ident == main_tid else bg_reads)[0] += 1
                if slow_on[0]:
                    time.sleep(0.015)
            return orig_read(path)
        obs2 = {"fired": []}
        def step_slow_timer(root):
            _, _, btns = _controls(root)
            slow_on[0] = True
            settings_file.write_text(old_hook_json, encoding="utf-8")
            t0 = time.monotonic()
            root.after(15, lambda: obs2["fired"].append((time.monotonic() - t0) * 1000))
            btns["Việc mới"].invoke()
            obs2["arm_ms"] = (time.monotonic() - t0) * 1000
            return {}
        def step_after_slow(root):
            _, gcb, _ = _controls(root)
            obs2["after_slow_group"] = gcb.get()
            return obs2
        with patch.object(Path, "home", return_value=fake_home), patch.object(agy_mod, "read_mapping", side_effect=slow_read):
            self._drive_view([(250, step_slow_timer), (700, step_after_slow)])
        self.assertEqual(0, tk_reads[0])
        self.assertGreater(bg_reads[0], 0)
        self.assertTrue(obs2["fired"] and obs2["arm_ms"] < 250.0 and obs2["fired"][0] < 200.0)
        self.assertEqual("Claude + Codex", obs2["after_slow_group"])

    def test_8e_pending_probe_locks_send_and_enter_without_saving_provisional_group(self):
        import threading, time
        import traodoi_autonomy as auto_mod
        self.assertTrue(traodoi._new_work_readiness_pending({"pending_new": True, "group_user_picked": False, "_agy_arm_probe_gen": 2, "_agy_probe_applied_gen": 1}))
        self.assertFalse(traodoi._new_work_readiness_pending({"pending_new": True, "group_user_picked": False, "_agy_arm_probe_gen": 2, "_agy_probe_applied_gen": 3}))
        self.assertFalse(traodoi._new_work_readiness_pending({"pending_new": True, "group_user_picked": True, "_agy_arm_probe_gen": 2, "_agy_probe_applied_gen": 0}))
        cfg_dir = self.tmp / "gemini-c4"
        _setup_ready_antigravity_config(self.home, self.project, cfg_dir)
        fake_home = self.tmp / "fake-home-c4"
        (fake_home / ".claude").mkdir(parents=True)
        (fake_home / ".claude" / "settings.json").write_text("{}\n", encoding="utf-8")
        traodoi.ANTIGRAVITY_CONFIG_DIR = str(cfg_dir)
        orig_ready = auto_mod.check_antigravity_runtime_ready
        gate, delay_s = threading.Event(), [0.35]
        gate.set()
        def slow_ready(*a, **kw):
            if not gate.is_set():
                gate.wait(3.0)
            elif delay_s[0] > 0:
                time.sleep(delay_s[0])
            return orig_ready(*a, **kw)
        def _ui(root):
            ws = list(self._walk_widgets(root))
            gcb = next(w for w in ws if w.winfo_class() == "TCombobox" and "Cả ba" in tuple(w.cget("values")))
            btns = {str(w.cget("text")): w for w in ws if w.winfo_class() == "Button"}
            say = next((w for w in ws if w.winfo_class() == "Text" and str(w.cget("state")) == "normal"), None)
            lbls = [str(w.cget("text")) for w in ws if w.winfo_class() == "Label"]
            return gcb, btns, say, lbls

        # Case 1 (F1 + superseding force=True probe): GỬI/THẢO LUẬN/Enter while pending save 0 works & keep draft; force probe >= arm_gen unlocks & saves Cả ba!
        obs1 = {"fired": []}
        def c1_early_send(root):
            _, btns, _, _ = _ui(root)
            t0 = time.monotonic()
            root.after(15, lambda: obs1["fired"].append((time.monotonic() - t0) * 1000))
            btns["Việc mới"].invoke()
            obs1["arm_ms"] = (time.monotonic() - t0) * 1000
            _, btns, say, _ = _ui(root)
            obs1["send_pending"], obs1["disc_pending"] = str(btns["GỬI"].cget("state")), str(btns["THẢO LUẬN"].cget("state"))
            say.insert("1.0", "Nháp chờ dò")
            btns["GỬI"].invoke(); btns["THẢO LUẬN"].invoke()
            say.focus_force(); say.event_generate("<Return>"); root.update()
            obs1["draft_kept"] = say.get("1.0", "end-1c")
            obs1["open_pending"] = traodoi.filtered_thread_ids(str(self.project), "open")
            # Superseding force=True probe mid-flight via Antigravity setup dialog (closes dialog right away).
            if "Bật Antigravity" in btns:
                btns["Bật Antigravity"].invoke()
                for child in list(root.winfo_children()):
                    if child.winfo_class() == "Toplevel":
                        child.destroy()
            return {}
        def c1_after_probe(root):
            gcb, btns, _, _ = _ui(root)
            obs1["group_ready"], obs1["send_ready"] = gcb.get(), str(btns["GỬI"].cget("state"))
            btns["GỬI"].invoke()
            return {}
        def c1_verify(root):
            obs1["saved"] = [list(traodoi.work_participants(traodoi._read_events(t))) for t in traodoi.filtered_thread_ids(str(self.project), "open")]
            return obs1
        with patch.object(Path, "home", return_value=fake_home), patch.object(auto_mod, "check_antigravity_runtime_ready", side_effect=slow_ready), patch("tkinter.messagebox.askyesno", return_value=True):
            self._drive_view([(40, c1_early_send), (1100, c1_after_probe), (300, c1_verify)])
        self.assertEqual(("disabled", "disabled", "Nháp chờ dò", [], "Cả ba", "normal", [["claude", "codex", "antigravity"]]),
                         (obs1["send_pending"], obs1["disc_pending"], obs1["draft_kept"], obs1["open_pending"], obs1["group_ready"], obs1["send_ready"], obs1["saved"]))
        self.assertTrue(obs1["fired"] and obs1["fired"][0] < 200.0 and obs1["arm_ms"] < 250.0)

        # Case 2: Cancel while stalled returns immediately to Option A unlocked & sends 2-agent; slow warn stays locked until manual pick unlocks & saves 2-agent!
        for tid in traodoi.filtered_thread_ids(str(self.project), "open"):
            _run_capture(traodoi.cmd_close, argparse.Namespace(thread=tid, by="user", reason="c1"))
        opt_a = self._new_thread(tid="t-optA-c4", participants="claude+codex")
        obs2 = {}
        def c2_cancel_and_opt_a(root):
            gate.clear()
            gcb, btns, _, _ = _ui(root)
            btns["Việc mới"].invoke()
            obs2["locked_0"] = str(btns["GỬI"].cget("state"))
            btns["Việc mới"].invoke()
            gcb, btns, say, _ = _ui(root)
            obs2["unlocked_cancel"], obs2["opt_a_group"] = str(btns["GỬI"].cget("state")), gcb.get()
            say.insert("1.0", "Tin vào việc cũ Option A")
            btns["GỬI"].invoke()
            obs2["opt_a_msgs"] = len([e for e in traodoi._read_events(opt_a) if e.get("from") == "user"])
            obs2["opt_a_parts"] = list(traodoi.work_participants(traodoi._read_events(opt_a)))
            btns["Việc mới"].invoke()
            return {}
        def c2_slow_then_manual(root):
            gcb, btns, say, lbls = _ui(root)
            obs2["locked_slow"] = str(btns["GỬI"].cget("state"))
            obs2["slow_warn"] = any("quá lâu" in s for s in lbls)
            gcb.set("Claude + Codex"); gcb.event_generate("<<ComboboxSelected>>")
            obs2["unlocked_manual"] = str(btns["GỬI"].cget("state"))
            say.insert("1.0", "Chủ chọn tay hai bên")
            btns["GỬI"].invoke()
            return {}
        def c2_verify(root):
            obs2["manual_saved"] = [list(traodoi.work_participants(traodoi._read_events(t))) for t in traodoi.filtered_thread_ids(str(self.project), "open")]
            gate.set()
            return obs2
        with patch.object(Path, "home", return_value=fake_home), patch.object(auto_mod, "check_antigravity_runtime_ready", side_effect=slow_ready), patch.object(traodoi, "_NEW_WORK_PROBE_SLOW_WARN_SEC", 0.12), patch("tkinter.messagebox.askyesno", return_value=True):
            self._drive_view([(150, c2_cancel_and_opt_a), (300, c2_slow_then_manual), (300, c2_verify)])
        self.assertEqual(("disabled", "normal", "Claude + Codex", ["claude", "codex"], "disabled", True, "normal", [["claude", "codex"]]),
                         (obs2["locked_0"], obs2["unlocked_cancel"], obs2["opt_a_group"], obs2["opt_a_parts"], obs2["locked_slow"], obs2["slow_warn"], obs2["unlocked_manual"], obs2["manual_saved"]))
        self.assertGreaterEqual(obs2["opt_a_msgs"], 2)


class TestItem7OrphanedProjectIdSelfHeal(_V421BaseCase):
    """Mục 7: Tự chữa projectId mồ côi khi bật standalone Sidecar Antigravity."""

    def test_7a_merge_antigravity_config_prunes_only_orphaned_project_id(self):
        cfg_dir = self.tmp / "gemini-cfg-7a"
        (cfg_dir / "projects").mkdir(parents=True)
        valid_pid = "valid-managed-1111"
        human_pid = "human-workspace-2222"
        orphan_pid = "orphan-deleted-9999"
        (cfg_dir / "projects" / f"{valid_pid}.json").write_text('{"id":"valid-managed-1111"}\n', encoding="utf-8")
        (cfg_dir / "projects" / f"{human_pid}.json").write_text('{"id":"human-workspace-2222"}\n', encoding="utf-8")
        projects_before = sorted(p.name for p in (cfg_dir / "projects").iterdir())

        sid_p = installer.standalone_sidecar_id(self.home, self.project)
        sid_other = "traodoi-bridge-aaaaaaaaaaaa"
        raw_orphan = json.dumps({
            "sidecars": {
                "swarm/swarm_board": {"enabled": True, "projectId": "keep-swarm-even-missing"},
                sid_other: {"enabled": True, "projectId": "other-proj-keep"},
                sid_p: {"enabled": True, "projectId": orphan_pid, "schemaVersion": 1},
            },
            "userSettings": {"theme": "dark"},
        }).encode("utf-8")

        # Orphaned projectId is deleted (NOT overwritten with human_pid!), foreign entries untouched!
        out_orphan = json.loads(
            installer.merge_antigravity_config(
                raw_orphan, remove=False, enable_sidecar=True,
                sidecar_key=sid_p, touch_plugin=False,
                sidecar_project_id=human_pid, config_dir=cfg_dir,
            ).decode("utf-8")
        )
        self.assertEqual({"enabled": True, "schemaVersion": 1}, out_orphan["sidecars"][sid_p])
        self.assertNotIn("projectId", out_orphan["sidecars"][sid_p])
        self.assertEqual({"enabled": True, "projectId": "keep-swarm-even-missing"}, out_orphan["sidecars"]["swarm/swarm_board"])
        self.assertEqual({"enabled": True, "projectId": "other-proj-keep"}, out_orphan["sidecars"][sid_other])
        self.assertEqual({"theme": "dark"}, out_orphan["userSettings"])
        self.assertEqual(projects_before, sorted(p.name for p in (cfg_dir / "projects").iterdir()))

        # Valid existing projectId file on disk MUST be preserved!
        raw_valid = json.dumps({
            "sidecars": {
                sid_p: {"enabled": True, "projectId": valid_pid, "schemaVersion": 1},
            },
        }).encode("utf-8")
        out_valid = json.loads(
            installer.merge_antigravity_config(
                raw_valid, remove=False, enable_sidecar=True,
                sidecar_key=sid_p, touch_plugin=False,
                sidecar_project_id=human_pid, config_dir=cfg_dir,
            ).decode("utf-8")
        )
        self.assertEqual({"enabled": True, "projectId": valid_pid, "schemaVersion": 1}, out_valid["sidecars"][sid_p])

    def test_7b_enable_antigravity_for_project_heals_orphan_and_preserves_backup_and_projects_dir(self):
        cfg_dir = self.tmp / "gemini-cfg-7b"
        (cfg_dir / "projects").mkdir(parents=True)
        human_pid = "human-proj-7b"
        human_file = cfg_dir / "projects" / f"{human_pid}.json"
        human_file.write_text(
            json.dumps({
                "id": human_pid,
                "name": "Proj",
                "projectResources": {"resources": [{"folderUri": _folder_uri(self.project)}]},
            }),
            encoding="utf-8",
        )
        human_bytes = human_file.read_bytes()

        sid_p = installer.standalone_sidecar_id(self.home, self.project)
        cfg_file = cfg_dir / "config.json"
        cfg_file.write_text(
            json.dumps({
                "sidecars": {
                    "swarm/swarm_board": {"projectId": "swarm-keep", "schemaVersion": 1},
                    sid_p: {"enabled": True, "projectId": "dead-managed-7b", "schemaVersion": 1},
                },
            }, indent=2) + "\n",
            encoding="utf-8",
        )
        cmd = installer.command_spec(Path(sys.executable), self.home, ROOT / "traodoi.py")
        res = installer.enable_antigravity_for_project(
            cmd, self.project, config_dir=cfg_dir,
            wait_timeout=0.0, readiness_fn=lambda: [],
        )
        self.assertTrue(res["installed"])
        self.assertTrue(res["ready"])
        self.assertTrue(Path(res["backup_manifest"]).is_file())
        after = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertNotIn("projectId", after["sidecars"][sid_p])
        self.assertTrue(after["sidecars"][sid_p]["enabled"])
        self.assertEqual(1, after["sidecars"][sid_p]["schemaVersion"])
        self.assertEqual({"projectId": "swarm-keep", "schemaVersion": 1}, after["sidecars"]["swarm/swarm_board"])
        # projects/ untouched — never created/edited any file under projects/!
        self.assertEqual([f"{human_pid}.json"], sorted(p.name for p in (cfg_dir / "projects").iterdir()))
        self.assertEqual(human_bytes, human_file.read_bytes())

        # Also works when projects/ directory itself is missing on disk!
        cfg_no_proj = self.tmp / "gemini-cfg-7c"
        cfg_no_proj.mkdir()
        (cfg_no_proj / "config.json").write_text(
            json.dumps({
                "sidecars": {
                    sid_p: {"enabled": True, "projectId": "ghost-no-projects-dir"},
                },
            }, indent=2) + "\n",
            encoding="utf-8",
        )
        res2 = installer.enable_antigravity_for_project(
            cmd, self.project, config_dir=cfg_no_proj,
            wait_timeout=0.0, readiness_fn=lambda: [],
        )
        self.assertTrue(res2["installed"])
        after2 = json.loads((cfg_no_proj / "config.json").read_text(encoding="utf-8"))
        self.assertNotIn("projectId", after2["sidecars"][sid_p])
        self.assertFalse((cfg_no_proj / "projects").exists())

    def test_7c_cli_agy_plugin_enable_sidecar_prunes_orphan_with_or_without_projects_dir(self):
        sid_p = installer.standalone_sidecar_id(self.home, self.project)
        foreign_entry = {"enabled": True, "projectId": "foreign-keep", "schemaVersion": 1}

        # Case 1: CLI agy-plugin --enable-sidecar when projects/ directory is MISSING -> prunes orphan, never creates projects/!
        cfg_missing = self.tmp / "gemini-cli-missing"
        cfg_missing.mkdir()
        (cfg_missing / "config.json").write_text(
            json.dumps({
                "sidecars": {
                    "swarm/swarm_board": foreign_entry,
                    sid_p: {"enabled": True, "projectId": "orphan-cli-missing", "schemaVersion": 1},
                },
            }, indent=2) + "\n",
            encoding="utf-8",
        )
        bdir1 = self.tmp / "bk-cli-1"
        out1 = io.StringIO()
        with redirect_stdout(out1):
            rc1 = traodoi.main([
                "--home", str(self.home), "agy-plugin",
                "--scope", "project", "--project", str(self.project),
                "--config-dir", str(cfg_missing), "--backup-dir", str(bdir1),
                "--enable-sidecar",
            ])
        self.assertEqual(0, rc1)
        res1 = json.loads(out1.getvalue())
        self.assertTrue(Path(res1["backup_manifest"]).is_file())
        after1 = json.loads((cfg_missing / "config.json").read_text(encoding="utf-8"))
        self.assertNotIn("projectId", after1["sidecars"][sid_p])
        self.assertEqual(1, after1["sidecars"][sid_p]["schemaVersion"])
        self.assertEqual(foreign_entry, after1["sidecars"]["swarm/swarm_board"])
        self.assertFalse((cfg_missing / "projects").exists())

        # Case 2: CLI agy-plugin --enable-sidecar when projects/ EXISTS but target file is missing -> prunes orphan!
        cfg_present = self.tmp / "gemini-cli-present"
        (cfg_present / "projects").mkdir(parents=True)
        other_pf = cfg_present / "projects" / "other-project.json"
        other_pf.write_text('{"id":"other-project"}\n', encoding="utf-8")
        other_bytes = other_pf.read_bytes()
        (cfg_present / "config.json").write_text(
            json.dumps({
                "sidecars": {
                    "swarm/swarm_board": foreign_entry,
                    sid_p: {"enabled": True, "projectId": "orphan-cli-present", "schemaVersion": 1},
                },
            }, indent=2) + "\n",
            encoding="utf-8",
        )
        bdir2 = self.tmp / "bk-cli-2"
        out2 = io.StringIO()
        with redirect_stdout(out2):
            rc2 = traodoi.main([
                "--home", str(self.home), "agy-plugin",
                "--scope", "project", "--project", str(self.project),
                "--config-dir", str(cfg_present), "--backup-dir", str(bdir2),
                "--enable-sidecar",
            ])
        self.assertEqual(0, rc2)
        res2 = json.loads(out2.getvalue())
        self.assertTrue(Path(res2["backup_manifest"]).is_file())
        after2 = json.loads((cfg_present / "config.json").read_text(encoding="utf-8"))
        self.assertNotIn("projectId", after2["sidecars"][sid_p])
        self.assertEqual(foreign_entry, after2["sidecars"]["swarm/swarm_board"])
        self.assertEqual(["other-project.json"], sorted(p.name for p in (cfg_present / "projects").iterdir()))
        self.assertEqual(other_bytes, other_pf.read_bytes())

        # Case 3: CLI agy-plugin --enable-sidecar when valid managed project file EXISTS -> preserves projectId!
        valid_pid = "valid-cli-managed"
        valid_pf = cfg_present / "projects" / f"{valid_pid}.json"
        valid_pf.write_text(json.dumps({"id": valid_pid, "sidecar": {"sidecarId": sid_p}}) + "\n", encoding="utf-8")
        valid_bytes = valid_pf.read_bytes()
        after2["sidecars"][sid_p]["projectId"] = valid_pid
        (cfg_present / "config.json").write_text(json.dumps(after2, indent=2) + "\n", encoding="utf-8")
        bdir3 = self.tmp / "bk-cli-3"
        out3 = io.StringIO()
        with redirect_stdout(out3):
            rc3 = traodoi.main([
                "--home", str(self.home), "agy-plugin",
                "--scope", "project", "--project", str(self.project),
                "--config-dir", str(cfg_present), "--backup-dir", str(bdir3),
                "--enable-sidecar",
            ])
        self.assertEqual(0, rc3)
        res3 = json.loads(out3.getvalue())
        self.assertTrue(Path(res3["backup_manifest"]).is_file())
        after3 = json.loads((cfg_present / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(valid_pid, after3["sidecars"][sid_p]["projectId"])
        self.assertEqual(foreign_entry, after3["sidecars"]["swarm/swarm_board"])
        self.assertEqual(valid_bytes, valid_pf.read_bytes())


class TestHygieneAndPrivacy(unittest.TestCase):
    """Kiểm tra VERSION chưa đổi và không có chuỗi riêng tư trong mã nguồn runtime .py."""

    def test_version_unchanged_and_no_private_strings_in_runtime_py(self):
        self.assertGreaterEqual(tuple(int(x) for x in VERSION.split(".")), (4, 2, 1))
        forbidden = ("c:\\users\\", "salework-")
        hits = []
        for path in sorted(ROOT.glob("*.py")):
            if path.name.startswith("test_"):
                continue
            low = path.read_text(encoding="utf-8", errors="ignore").lower()
            for needle in forbidden:
                if needle in low:
                    hits.append((path.name, needle))
        self.assertEqual([], hits, f"Found forbidden private strings in runtime .py: {hits}")


if __name__ == "__main__":
    unittest.main()
