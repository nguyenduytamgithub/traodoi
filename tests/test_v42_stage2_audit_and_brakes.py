"""Tests for TraoDoi 4.2.0 Stage 2: 3 Anti-Spiral Brakes + GĐ 3 N-round Blind Audit."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import traodoi
from traodoi_audit import audit_state, audit_task, package_digest
from traodoi_audit_ui import _awaited, audit_progress
from traodoi_blind import (
    blind_state,
    is_blind_read_blocked,
    make_blind_id,
)
from traodoi_owner import OwnerActions
from traodoi_review import iterative_pending, iterative_state
from traodoi_review_contract import (
    ReviewContractError,
    measure_cycle_diff_churn,
    validate_convergence_gate,
)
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


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _run_capture(fn, *args, **kwargs) -> str:
    buf = io.StringIO()
    with redirect_stdout(buf):
        fn(*args, **kwargs)
    return buf.getvalue()


class _BusTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.project = self.tmp / "proj"
        self.head1 = _init_git_repo(self.project)
        self.log_file = self.tmp / "evidence.log"
        self.log_file.write_text("pytest: 10 passed, 0 failed (exit code 0)\n", encoding="utf-8")
        self._old_bus = traodoi.BUS
        traodoi._set_bus(str(self.home))

    def tearDown(self):
        traodoi._set_bus(self._old_bus)
        self._tmp.cleanup()

    def _new_thread(self, participants="all") -> str:
        tid = "t-v42"
        _run_capture(
            traodoi.cmd_new,
            argparse.Namespace(
                title="V42 test",
                sender="user",
                id=tid,
                project=str(self.project),
                max_rounds=None,
                decider=None,
                debate=False,
                discussion=False,
                from_gui=True,
                participants=participants,
                blind_mode="off",
                text="Mở việc kiểm thử 4.2.0",
                file=None,
                attach=[],
            ),
        )
        return tid

    def _write_exec_report(self, tid: str, sender: str, decision_index: int, cycle: int, commit: str, *, check_only=False) -> str:
        sub_path = self.tmp / f"exec_{sender}_c{cycle}.json"
        body_path = self.tmp / f"exec_{sender}_c{cycle}.txt"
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
                check_only=check_only,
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
        body_path: Path | None = None,
        sub_path: Path | None = None,
        audit_kwargs: dict | None = None,
        blind: bool = False,
    ) -> str:
        bp = body_path or (self.tmp / f"rev_{sender}_c{cycle}_{verdict}.txt")
        sp = sub_path or Path(str(bp) + ".json")
        bp.parent.mkdir(parents=True, exist_ok=True)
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


class AntiSpiralBrakesTests(_BusTestCase):
    def test_version_is_4_2_0(self):
        self.assertGreaterEqual(tuple(int(x) for x in VERSION.split(".")), (4, 2, 0))

    def test_brake1_cycle_cap_pauses_and_owner_extends_or_accepts(self):
        tid = self._new_thread(participants="claude+codex")
        # Legacy Option A: without max_auto_cycles, key is omitted
        _run_capture(
            traodoi.cmd_decide,
            argparse.Namespace(
                thread=tid, by="user", assignee="codex", review_until_done=True,
                review_contract="evidence_v1", text="CHỐT cũ không trần", file=None, attach=[],
            ),
        )
        ev_legacy = [e for e in traodoi._read_events(tid) if e.get("kind") == "decision"][-1]
        self.assertNotIn("max_auto_cycles", ev_legacy)
        self.assertNotIn("convergence_gate", ev_legacy)

        # Capped CHỐT with max_auto_cycles=2
        _run_capture(
            traodoi.cmd_decide,
            argparse.Namespace(
                thread=tid, by="user", assignee="codex", review_until_done=True,
                review_contract="evidence_v1", max_auto_cycles=2,
                text="CHỐT mới có trần 2 vòng", file=None, attach=[],
            ),
        )
        events = traodoi._read_events(tid)
        wf = iterative_state(events)
        didx = wf["decision_index"]
        self.assertEqual(wf["max_auto_cycles"], 2)
        self.assertTrue(wf["decision"].get("convergence_gate"))

        # Cycle 1: codex executes -> claude requests changes -> cycle 2
        self._write_exec_report(tid, "codex", didx, 1, self.head1)
        self._write_review_report(
            tid, "claude", didx, 1, "codex", self.head1, "changes_requested",
            "[BLOCKER P0] Thiếu kiểm tra đầu vào ở app.py:1-2.",
        )
        wf = iterative_state(traodoi._read_events(tid))
        self.assertEqual(wf["cycle"], 2)
        self.assertEqual(wf["phase"], "execution")

        # Cycle 2: codex executes -> claude requests changes -> hits cap (2/2) -> pauses needs_user
        head2 = _commit_change(self.project, "app.py", "def hello():\n    return 'v2'\n", "fix c2")
        self._write_exec_report(tid, "codex", didx, 2, head2)
        self._write_review_report(
            tid, "claude", didx, 2, "codex", head2, "changes_requested",
            "[BLOCKER P1] Vẫn còn lỗi vòng trước ở app.py:1-2.",
        )
        wf = iterative_state(traodoi._read_events(tid))
        self.assertEqual(wf["phase"], "needs_user")
        self.assertTrue(wf["cycle_limit_reached"])
        self.assertIn("2", wf["cycle_limit_note"])

        # Owner extends +2 cycles via OwnerActions
        owner = OwnerActions(traodoi)
        req = owner.prepare(str(self.project), tid, "review_cycles_extend", add_cycles=2)
        ans = owner.execute(req, confirmation=req["confirmation"])
        self.assertEqual(ans["status"], "saved")
        wf = iterative_state(traodoi._read_events(tid))
        self.assertEqual(wf["phase"], "execution")
        self.assertEqual(wf["cycle"], 3)
        self.assertEqual(wf["max_auto_cycles"], 4)
        self.assertFalse(wf["cycle_limit_reached"])

        # Confirm _iterative_task_output emits TRAODOI_REWORK when triggered by review_cycles_extend
        state = traodoi.fold(traodoi._read_events(tid))
        task = iterative_pending(state["events"], "codex")
        out = _run_capture(
            traodoi._iterative_task_output,
            argparse.Namespace(agent="codex", peek=False, session="s-codex", project=str(self.project)),
            tid, state, task, {},
        )
        self.assertIn(f"TRAODOI_REWORK={tid}:{didx}:3", out)

        # Owner chooses accept_stop -> phase becomes complete
        req2 = owner.prepare(str(self.project), tid, "review_cycles_extend", accept_stop=True)
        ans2 = owner.execute(req2, confirmation=req2["confirmation"])
        self.assertEqual(ans2["status"], "saved")
        wf = iterative_state(traodoi._read_events(tid))
        self.assertEqual(wf["phase"], "complete")
        self.assertTrue(wf["accepted_by_owner"])

    def test_brake2_convergence_gate_and_pinned_cycle2_header(self):
        # Unit checks on validate_convergence_gate
        with self.assertRaises(ReviewContractError):
            validate_convergence_gate(
                "KẾT QUẢ\nOk\n\nCÒN VƯỚNG\n[NON-BLOCKING] Đổi tên biến cho đẹp.\n[NIT] Thêm docstring.\n",
                verdict="changes_requested", cycle=1, convergence_gate=False,
            )
        # Cycle 2 with convergence_gate=True rejects unlabeled changes_requested
        with self.assertRaises(ReviewContractError):
            validate_convergence_gate(
                "KẾT QUẢ\nOk\n\nCÒN VƯỚNG\nNên tách hàm này ra cho gọn.\n",
                verdict="changes_requested", cycle=2, convergence_gate=True,
            )
        # Cycle 2 with [BLOCKER P1] succeeds
        validate_convergence_gate(
            "KẾT QUẢ\nOk\n\nCÒN VƯỚNG\n[BLOCKER P1] Hồi quy crash ở app.py:2.\n[NIT] Format.\n",
            verdict="changes_requested", cycle=2, convergence_gate=True,
        )
        # PASS with [NIT] always succeeds
        validate_convergence_gate(
            "KẾT QUẢ\nOk\n\nCÒN VƯỚNG\n[NON-BLOCKING / NIT] Có thể tối ưu sau.\n",
            verdict="pass", cycle=2, convergence_gate=True,
        )

        # End-to-end: cycle 2 review offer prints pinned convergence header
        tid = self._new_thread(participants="claude+codex")
        _run_capture(
            traodoi.cmd_decide,
            argparse.Namespace(
                thread=tid, by="user", assignee="codex", review_until_done=True,
                review_contract="evidence_v1", max_auto_cycles=3,
                text="CHỐT hội tụ", file=None, attach=[],
            ),
        )
        didx = iterative_state(traodoi._read_events(tid))["decision_index"]
        self._write_exec_report(tid, "codex", didx, 1, self.head1)
        self._write_review_report(
            tid, "claude", didx, 1, "codex", self.head1, "changes_requested",
            "[BLOCKER P0] Sai giá trị trả về ở app.py:2.",
        )
        head2 = _commit_change(self.project, "app.py", "def hello():\n    return 'fixed'\n", "fix")
        self._write_exec_report(tid, "codex", didx, 2, head2)

        state = traodoi.fold(traodoi._read_events(tid))
        rev_task = iterative_pending(state["events"], "claude")
        out = _run_capture(
            traodoi._iterative_task_output,
            argparse.Namespace(agent="claude", peek=False, session="s-claude", project=str(self.project)),
            tid, state, rev_task, {},
        )
        self.assertIn("KHÓA PHẠM VI HỘI TỤ VÒNG 2 (trần tự động: 2/3)", out)
        self.assertIn("DANH SÁCH CÒN VƯỚNG VÒNG TRƯỚC ĐÃ GHIM:", out)
        self.assertIn("[BLOCKER P0] Sai giá trị trả về", out)

        # Submitting unlabeled changes_requested on cycle 2 is rejected
        with self.assertRaises(SystemExit) as ctx:
            self._write_review_report(
                tid, "claude", didx, 2, "codex", head2, "changes_requested",
                "Đổi tên hàm cho đẹp hơn.",
            )
        self.assertIn("BLOCKER", str(ctx.exception))

        # Submitting PASS with [NIT] note succeeds
        self._write_review_report(
            tid, "claude", didx, 2, "codex", head2, "pass",
            "[NON-BLOCKING / NIT] Đã kiểm đủ, giữ ghi chú tối ưu nhẹ.",
        )
        self.assertEqual(iterative_state(traodoi._read_events(tid))["phase"], "complete")

    def test_brake3_churn_guard_pauses_and_clear_churn_starts_blind_review(self):
        # Unit check on measure_cycle_diff_churn (separate scratch git repo)
        unit_repo = self.tmp / "unit_churn_repo"
        u_h1 = _init_git_repo(unit_repo)
        u_small = _commit_change(unit_repo, "app.py", "def hello():\n    return 'v2'\n", "small fix")
        prev_art = {"codex": {"type": "git", "path": str(unit_repo.resolve()), "commit": u_h1, "clean": True}}
        small_art = {"codex": {"type": "git", "path": str(unit_repo.resolve()), "commit": u_small, "clean": True}}
        self.assertIsNone(measure_cycle_diff_churn(prev_art, small_art))

        # Adding >200 lines triggers CHURN_WARNING
        big_body = "\n".join(f"x_{i} = {i}" for i in range(220)) + "\n"
        u_big = _commit_change(unit_repo, "app.py", big_body, "big bloat")
        big_art = {"codex": {"type": "git", "path": str(unit_repo.resolve()), "commit": u_big, "clean": True}}
        warn = measure_cycle_diff_churn(prev_art, big_art)
        self.assertIsNotNone(warn)
        self.assertGreater(warn["added"], 200)
        self.assertIn("CHURN_WARNING", warn["warning"])

        # Adding a brand-new file triggers CHURN_WARNING even with 1 line
        u_newfile = _commit_change(unit_repo, "extra_module.py", "A = 1\n", "new file")
        newf_art = {"codex": {"type": "git", "path": str(unit_repo.resolve()), "commit": u_newfile, "clean": True}}
        warn2 = measure_cycle_diff_churn(big_art, newf_art)
        self.assertIsNotNone(warn2)
        self.assertIn("extra_module.py", warn2["new_files"])

        # End-to-end: Blind + capped CHỐT hits churn at cycle 3 -> pauses BEFORE blind collecting starts
        tid = self._new_thread(participants="all")
        _run_capture(
            traodoi.cmd_decide,
            argparse.Namespace(
                thread=tid, by="user", assignee="antigravity", review_until_done=True,
                review_contract="evidence_v1", blind_mode="peer_blind",
                blind_auto_fresh_cycle=2, max_auto_cycles=5,
                text="CHỐT 3 agent rà mù có churn guard", file=None, attach=[],
            ),
        )
        didx = iterative_state(traodoi._read_events(tid))["decision_index"]

        # Cycle 1 -> changes_requested from both reviewers
        self._write_exec_report(tid, "antigravity", didx, 1, self.head1)
        self._write_review_report(tid, "claude", didx, 1, "antigravity", self.head1, "changes_requested", "[BLOCKER P0] Lỗi 1", blind=True)
        self._write_review_report(tid, "codex", didx, 1, "antigravity", self.head1, "changes_requested", "[BLOCKER P0] Lỗi 1", blind=True)
        # Cycle 2 -> small commit -> verify Auto-Fresh recommended at cycle 2!
        head_small = _commit_change(self.project, "app.py", "def hello():\n    return 'v2'\n", "small fix c2")
        self._write_exec_report(tid, "antigravity", didx, 2, head_small)
        b_c2 = blind_state(traodoi._read_events(tid))["review"]
        self.assertIsNotNone(b_c2)
        self.assertEqual(b_c2["phase"], "collecting")
        self.assertTrue(b_c2["fresh_context_recommended"])
        self._write_review_report(tid, "claude", didx, 2, "antigravity", head_small, "changes_requested", "[BLOCKER P1] Lỗi 2", blind=True)
        self._write_review_report(tid, "codex", didx, 2, "antigravity", head_small, "changes_requested", "[BLOCKER P1] Lỗi 2", blind=True)

        # Cycle 3 -> big commit (>200 lines) -> triggers CHURN_WARNING and pauses BEFORE blind collecting
        head_big = _commit_change(self.project, "app.py", big_body, "big bloat c3")
        out_c3 = self._write_exec_report(tid, "antigravity", didx, 3, head_big)
        self.assertIn("TRAODOI_CHURN_WARNING=", out_c3)
        events_c3 = traodoi._read_events(tid)
        wf_c3 = iterative_state(events_c3)
        self.assertEqual(wf_c3["phase"], "needs_user")
        self.assertTrue(wf_c3["churn_paused"])
        # Blind state MUST NOT be collecting yet while churn_paused!
        b_c3 = blind_state(events_c3)
        self.assertIsNone(b_c3["active"])

        # Owner clicks "Tiếp tục review" (--clear-churn) -> transitions to review AND opens blind collecting!
        _run_capture(
            traodoi.cmd_review_extend,
            argparse.Namespace(thread=tid, by="user", add_cycles=None, accept=False, clear_churn=True),
        )
        events_resumed = traodoi._read_events(tid)
        wf_resumed = iterative_state(events_resumed)
        self.assertEqual(wf_resumed["phase"], "review")
        self.assertFalse(wf_resumed["churn_paused"])
        b_resumed = blind_state(events_resumed)["active"]
        self.assertIsNotNone(b_resumed)
        self.assertEqual(b_resumed["phase"], "collecting")
        self.assertEqual(b_resumed["cycle"], 3)


class NRoundBlindAuditTests(_BusTestCase):
    def _append_audit_round(self, tid: str, scope: str, round_num: int, attempt_id: str, sessions: dict[str, str]):
        events = traodoi._read_events(tid)
        st = audit_state(events, scope)
        self.assertIsNotNone(st)
        pkg = {
            "request": st["request"],
            "spec": st["request"],
            "artifacts": st["artifacts"],
        }
        digest = package_digest(pkg)
        contexts = {
            agent: {
                "session_id": sid,
                "bootstrap_sha256": _sha256_text(f"boot:{agent}:{sid}"),
                "native_transcript_sha256": _sha256_text(f"trans:{agent}:{sid}"),
            }
            for agent, sid in sessions.items()
        }
        traodoi._append(
            traodoi._thread_path(tid),
            {
                "kind": "audit_round",
                "from": "app",
                "at": traodoi._now(),
                "origin": st["origin"],
                "audit_round": round_num,
                "attempt_id": attempt_id,
                "cycle": st["cycle"],
                "input_digest": digest,
                "package": pkg,
                "contexts": contexts,
            },
        )
        return audit_state(traodoi._read_events(tid), scope)

    def test_n_round_blind_discussion_commit_reveal_and_pretool_guard(self):
        tid = self._new_thread(participants="claude+codex")
        owner = OwnerActions(traodoi)
        req = owner.prepare(
            str(self.project), tid, "discussion",
            body="Thảo luận mù 2 đợt về thiết kế",
            audit_level=2, auto_start=False, blind_mode="peer_blind",
        )
        ans = owner.execute(req, confirmation=req["confirmation"])
        self.assertEqual(ans["status"], "saved")

        sessions = {"claude": "disc-claude-r1", "codex": "disc-codex-r1"}
        st = self._append_audit_round(tid, "discussion", 1, "att-disc-r1", sessions)
        self.assertEqual(st["blind_mode"], "peer_blind")

        # Read both child packets via cmd_audit_read -> prints TRAODOI_BLIND_ID & marks blind active
        tasks = {}
        for agent, sid in sessions.items():
            t = audit_task(st, agent, sid)
            tasks[agent] = t
            out = _run_capture(
                traodoi.cmd_audit_read,
                argparse.Namespace(
                    thread=tid, agent=agent, project=str(self.project),
                    scope="discussion", session=sid, task_key=t["task_key"],
                ),
            )
            self.assertIn("TRAODOI_BLIND_MODE=peer_blind", out)
            self.assertIn("TRAODOI_BLIND_ID=", out)

        # PreToolUse blocks child session from reading thread jsonl while collecting
        blocked, _reason = is_blind_read_blocked(
            str(self.home), "disc-claude-r1", tool_name="Read",
            tool_input={"file_path": str(traodoi._thread_path(tid))},
        )
        self.assertTrue(blocked)

        # Claude submits sealed findings -> NOT plaintext in jsonl, excluded from audit_task & _awaited
        c_body = self.tmp / "disc_c.txt"
        c_sub = self.tmp / "disc_c.json"
        c_body.write_text("KẾT QUẢ\nSECRET_CLAUDE_FINDING_123\n\nBẰNG CHỨNG\nLog thật\n\nCÒN VƯỚNG\nKhông có\n", encoding="utf-8")
        c_sub.write_text(json.dumps({"attach": []}), encoding="utf-8")
        out_c = _run_capture(
            traodoi.cmd_audit_discussion,
            argparse.Namespace(
                thread=tid, agent="claude", project=str(self.project),
                session="disc-claude-r1", task_key=tasks["claude"]["task_key"],
                operation="findings", choice="clean",
                file=str(c_body), submission_file=str(c_sub), candidate_file=None, check_only=False,
            ),
        )
        self.assertIn("TRAODOI_BLIND_COMMITTED", out_c)
        raw_jsonl = Path(traodoi._thread_path(tid)).read_text(encoding="utf-8")
        self.assertNotIn("SECRET_CLAUDE_FINDING_123", raw_jsonl)

        st_mid = audit_state(traodoi._read_events(tid), "discussion")
        self.assertIsNone(audit_task(st_mid, "claude", "disc-claude-r1"))
        self.assertIsNotNone(audit_task(st_mid, "codex", "disc-codex-r1"))
        self.assertEqual(_awaited(st_mid), "Codex")

        # Codex submits -> atomic reveal -> both findings visible & phase becomes comparing
        x_body = self.tmp / "disc_x.txt"
        x_sub = self.tmp / "disc_x.json"
        x_body.write_text("KẾT QUẢ\nSECRET_CODEX_FINDING_456\n\nBẰNG CHỨNG\nLog thật\n\nCÒN VƯỚNG\nKhông có\n", encoding="utf-8")
        x_sub.write_text(json.dumps({"attach": []}), encoding="utf-8")
        out_x = _run_capture(
            traodoi.cmd_audit_discussion,
            argparse.Namespace(
                thread=tid, agent="codex", project=str(self.project),
                session="disc-codex-r1", task_key=tasks["codex"]["task_key"],
                operation="findings", choice="clean",
                file=str(x_body), submission_file=str(x_sub), candidate_file=None, check_only=False,
            ),
        )
        self.assertIn("TRAODOI_BLIND_REVEALED", out_x)
        raw_after = Path(traodoi._thread_path(tid)).read_text(encoding="utf-8")
        self.assertIn("SECRET_CLAUDE_FINDING_123", raw_after)
        self.assertIn("SECRET_CODEX_FINDING_456", raw_after)
        st_after = audit_state(traodoi._read_events(tid), "discussion")
        self.assertEqual(st_after["phase"], "comparing")
        # PreToolUse allows reading now that round is revealed
        blocked_after, _ = is_blind_read_blocked(
            str(self.home), "disc-claude-r1", tool_name="Read",
            tool_input={"file_path": str(traodoi._thread_path(tid))},
        )
        self.assertFalse(blocked_after)

    def test_n_round_blind_review_disagreement_compare_and_reconcile(self):
        tid = self._new_thread(participants="all")
        owner = OwnerActions(traodoi)
        req = owner.prepare(
            str(self.project), tid, "decision",
            body="CHỐT 2 đợt rà mù giao Antigravity",
            plan="Codex", assignee="Antigravity",
            audit_level=2, auto_start=False,
            blind_mode="peer_blind", blind_auto_fresh_cycle=2,
            max_auto_cycles=3,
        )
        ans = owner.execute(req, confirmation=req["confirmation"])
        self.assertEqual(ans["status"], "saved")

        wf = iterative_state(traodoi._read_events(tid))
        didx = wf["decision_index"]
        self._write_exec_report(tid, "antigravity", didx, 1, self.head1)

        sessions = {"claude": "rev-claude-r1", "codex": "rev-codex-r1"}
        st = self._append_audit_round(tid, "review", 1, "att-rev-r1", sessions)
        self.assertEqual(st["blind_mode"], "peer_blind")
        self.assertEqual(st["max_auto_cycles"], 3)

        # Audit read for both reviewers
        tasks = {}
        for agent, sid in sessions.items():
            t = audit_task(st, agent, sid)
            tasks[agent] = t
            out = _run_capture(
                traodoi.cmd_audit_read,
                argparse.Namespace(
                    thread=tid, agent=agent, project=str(self.project),
                    scope="review", session=sid, task_key=t["task_key"],
                ),
            )
            self.assertIn("TRAODOI_BLIND_MODE=peer_blind", out)

        # Reviewers disagree: Claude=pass, Codex=changes_requested
        bid = make_blind_id(
            "review", st["origin"]["owner_index"], st["origin"]["owner_action_id"],
            cycle=1, round_num=1, attempt_id="att-rev-r1",
        )
        for agent, verdict, cv in (
            ("claude", "pass", "Không có."),
            ("codex", "changes_requested", "[BLOCKER P1] Thiếu test edge case ở app.py:1-2."),
        ):
            t = tasks[agent]
            audit_kw = dict(
                audit_round=t["audit_round"],
                audit_attempt=t["attempt_id"],
                audit_origin=t["origin"]["owner_digest"],
                audit_input_digest=t["input_digest"],
                session=t["session_id"],
            )
            self._write_review_report(
                tid, agent, didx, 1, "antigravity", self.head1, verdict, cv,
                audit_kwargs=audit_kw, blind=True,
            )

        # Disagreement transitions N-round blind review to comparing with disagreement_matrix!
        st_cmp = audit_state(traodoi._read_events(tid), "review")
        self.assertEqual(st_cmp["phase"], "comparing")
        self.assertTrue(st_cmp["disagreement_matrix"]["has_disagreement"])
        prog = audit_progress(st_cmp)
        self.assertIn("🔒 Ẩn nhau", prog["summary"])
        self.assertIn(st_cmp["disagreement_matrix"]["summary"], prog["summary"])

        # Both reviewers read comparing packet and reconcile to PASS via cmd_audit_review_confirm
        for agent, sid in sessions.items():
            t_cmp = audit_task(st_cmp, agent, sid)
            self.assertEqual(t_cmp["role"], "compare")
            self.assertIn("disagreement_matrix", t_cmp["input"])
            out_cmp = _run_capture(
                traodoi.cmd_audit_read,
                argparse.Namespace(
                    thread=tid, agent=agent, project=str(self.project),
                    scope="review", session=sid, task_key=t_cmp["task_key"],
                ),
            )
            self.assertIn("TRAODOI_AUDIT_REVIEW_CONFIRM_PASS_COMMAND=", out_cmp)
            cfile = self.tmp / f"confirm_{agent}.txt"
            cfile.write_text(
                "KẾT QUẢ\nSau đối chiếu, đồng ý PASS.\n\nBẰNG CHỨNG\nĐã xem peer_findings.\n\nCÒN VƯỚNG\n[NON-BLOCKING / NIT] Không có blocker.\n",
                encoding="utf-8",
            )
            out_ok = _run_capture(
                traodoi.cmd_audit_review_confirm,
                argparse.Namespace(
                    thread=tid, agent=agent, project=str(self.project),
                    session=sid, task_key=t_cmp["task_key"],
                    verdict="pass", file=str(cfile), check_only=False,
                ),
            )
            self.assertIn("TRAODOI_AUDIT_SAVED=", out_ok)

        # Round 1 now recorded as PASS -> preparing round 2
        st_r2 = audit_state(traodoi._read_events(tid), "review")
        self.assertEqual(st_r2["phase"], "preparing")
        self.assertEqual(len(st_r2["history"]), 1)
        self.assertEqual(st_r2["history"][0]["result"], "pass")

        # Round 2: unanimous PASS skips comparing straight to complete!
        sessions_r2 = {"claude": "rev-claude-r2", "codex": "rev-codex-r2"}
        st_r2s = self._append_audit_round(tid, "review", 2, "att-rev-r2", sessions_r2)
        for agent, sid in sessions_r2.items():
            t2 = audit_task(st_r2s, agent, sid)
            _run_capture(
                traodoi.cmd_audit_read,
                argparse.Namespace(
                    thread=tid, agent=agent, project=str(self.project),
                    scope="review", session=sid, task_key=t2["task_key"],
                ),
            )
            self._write_review_report(
                tid, agent, didx, 1, "antigravity", self.head1, "pass", "Không có.",
                audit_kwargs=dict(
                    audit_round=t2["audit_round"], audit_attempt=t2["attempt_id"],
                    audit_origin=t2["origin"]["owner_digest"], audit_input_digest=t2["input_digest"],
                    session=t2["session_id"],
                ),
                blind=True,
            )
        st_done = audit_state(traodoi._read_events(tid), "review")
        self.assertEqual(st_done["phase"], "complete")
        self.assertEqual(len(st_done["history"]), 2)


if __name__ == "__main__":
    unittest.main()
