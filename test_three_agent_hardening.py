"""Comprehensive regression suite for TraoDoi 4.1.1 three-agent hardening fixes.

Covers all 14 audit scenarios across consensus gating, snapshot freshness, debt re-printing,
Claude channel switches / listener recovery, member_presence_v2 rework & audit transitions,
cmd_allow wakes, Antigravity Deep Audit & Sidecar state, cmd_compose incidents, retired
launches_v2 children, Telegram 3-agent sync, and CLI/GUI participant filtering.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import traodoi
import traodoi_agents as agents_mod
import traodoi_antigravity as agy_mod
import traodoi_audit as audit_mod
import traodoi_audit_dispatch as audit_disp_mod
import traodoi_audit_ui as audit_ui_mod
import traodoi_autonomy as autonomy_mod
import traodoi_bridge as bridge_mod
import traodoi_launch as launch_mod
import traodoi_owner as owner_mod
import traodoi_telegram as telegram_mod
import traodoi_telegram_state as telegram_state_mod
import traodoi_view_ui as view_ui_mod
import telegram_test_secrets  # noqa: F401


CONSENSUS_BODY = "\n".join(
    [
        "Giải thích xác minh độc lập.",
        "CHỐT: Giữ đúng phạm vi đã kiểm.",
        "BẰNG CHỨNG: Test đơn vị và lịch sử .jsonl khớp.",
        "ĐÃ LOẠI: Sửa lan man ngoài phạm vi.",
        "CHƯA CHẮC: Chưa chạy bản đóng gói trên máy khác.",
        "CHỦ DỰ ÁN CẦN LÀM: Duyệt phương án để triển khai.",
    ]
)


def _meta_dict(text: str) -> dict[str, str]:
    result = {}
    for line in text.splitlines():
        if line.startswith(("TRAODOI_", "USER_REPLY_DUE=", "DEBATE_REPLY_ALLOWED=")) and "=" in line:
            k, v = line.split("=", 1)
            result[k] = v
    return result


class ThreeAgentHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="traodoi-hardening-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.project = self.root / "repo"
        self.project.mkdir(parents=True)
        self.canonical = bridge_mod.canonical_project(self.project)
        self.paths = bridge_mod.RuntimePaths(self.home)

        old_bus = traodoi.BUS
        traodoi._set_bus(str(self.home))
        self.addCleanup(traodoi._set_bus, old_bus)
        traodoi._EVENTS_CACHE.clear()
        self.addCleanup(traodoi._EVENTS_CACHE.clear)

        # Prevent touching live ~/.gemini/config in unit tests.
        self.ready_patch = patch.object(autonomy_mod, "require_antigravity_runtime_ready", return_value=None)
        self.ready_patch.start()
        self.addCleanup(self.ready_patch.stop)

    def cli(self, *args, expect_exit: bool = False) -> str:
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = traodoi.main(["--home", str(self.home), *args]) or 0
            except SystemExit as exc:
                if not expect_exit:
                    self.fail(f"CLI {args} exited unexpectedly: {exc}\nSTDOUT={out.getvalue()}\nSTDERR={err.getvalue()}")
                return f"{out.getvalue()}{err.getvalue()}{exc}"
        combined = out.getvalue() + err.getvalue()
        if expect_exit:
            self.assertNotEqual(0, code, f"Expected non-zero exit for {args}: {combined}")
        else:
            self.assertEqual(0, code, combined)
        return combined

    def new_work(self, tid: str, *, participants: str = "all", discussion: bool = True,
                 text: str = "Kiểm chứng cô lập.") -> str:
        traodoi.cmd_new(argparse.Namespace(
            id=tid,
            title=f"Work {tid}",
            text=text,
            max_rounds=None,
            decider="user",
            debate=False,
            project=str(self.project),
            sender="user",
            from_gui=True,
            discussion=discussion,
            file=None,
            attachments=[],
            participants=participants,
        ))
        return tid

    def bind_all(self, channel: str = "work", *, agy: bool = True) -> None:
        bridge_mod.touch_app(self.paths, self.project, channel, pid=os.getpid())
        bridge_mod.bind_session(self.paths, "claude", self.project, "claude-1")
        bridge_mod.bind_session(self.paths, "codex", self.project, "codex-1")
        if agy:
            bridge_mod.bind_session(self.paths, "antigravity", self.project, "agy-1")

    def events(self, tid: str) -> list[dict]:
        return list(traodoi._read_events(tid) or ())

    def test_01_three_agent_consensus_partial_complete_and_substantive_reset(self):
        tid = self.new_work("t01", participants="all", discussion=True)
        self.bind_all(tid)
        # All 3 speak initially (#2 claude, #3 codex, #4 antigravity)
        self.cli("post", tid, "--from", "claude", "--reply-through", "1", "--session", "claude-1", "--text", "Ý kiến Claude.")
        self.cli("post", tid, "--from", "codex", "--reply-through", "2", "--session", "codex-1", "--text", "Ý kiến Codex.")
        self.cli("post", tid, "--from", "antigravity", "--reply-through", "3", "--session", "agy-1", "--text", "Ý kiến AGY.")

        # 1/3 agree
        p1 = _meta_dict(self.cli("post", tid, "--from", "claude", "--reply-through", "4", "--session", "claude-1", "--agree", "--text", CONSENSUS_BODY))
        ps1 = json.loads(p1["TRAODOI_POST_STATE"])
        self.assertEqual(["claude"], ps1["consensus_agreed"])
        self.assertEqual(["codex", "antigravity"], ps1["consensus_missing"])
        self.assertFalse(ps1["consensus_complete"])
        st1 = traodoi.fold(self.events(tid))
        cs1 = traodoi.consensus_state(st1)
        self.assertFalse(cs1["complete"])
        self.assertIn("1/3", traodoi.context_banner(st1, agent="codex"))

        # 2/3 agree
        p2 = _meta_dict(self.cli("post", tid, "--from", "codex", "--reply-through", "5", "--session", "codex-1", "--agree", "--text", CONSENSUS_BODY))
        ps2 = json.loads(p2["TRAODOI_POST_STATE"])
        self.assertEqual(["claude", "codex"], ps2["consensus_agreed"])
        self.assertEqual(["antigravity"], ps2["consensus_missing"])
        self.assertFalse(ps2["consensus_complete"])

        # Remaining agent sees partial-consensus non-ACK warning and gets TRAODOI_CONSENSUS_COMMAND
        agy_join = self.cli("join", "--as", "antigravity", "--project", str(self.project), "--session", "agy-1")
        self.assertIn("ĐỒNG THUẬN CHƯA ĐỦ (2/3)", agy_join)
        self.assertIn("Không dùng ACK im lặng", agy_join)
        self.assertIn("TRAODOI_CONSENSUS_COMMAND=", agy_join)

        # 3/3 agree completes consensus
        p3 = _meta_dict(self.cli("post", tid, "--from", "antigravity", "--reply-through", "6", "--session", "agy-1", "--agree", "--text", CONSENSUS_BODY))
        ps3 = json.loads(p3["TRAODOI_POST_STATE"])
        self.assertEqual(["claude", "codex", "antigravity"], ps3["consensus_agreed"])
        self.assertEqual([], ps3["consensus_missing"])
        self.assertTrue(ps3["consensus_complete"])
        st3 = traodoi.fold(self.events(tid))
        self.assertIn("ĐỦ 3/3 (Claude, Codex, Antigravity)", traodoi.context_banner(st3, agent="claude"))

        # Any substantive non-agree post resets consensus epoch
        self.cli("post", tid, "--from", "codex", "--reply-through", "7", "--session", "codex-1", "--text", "Phản biện phát hiện lỗ hổng mới.")
        st4 = traodoi.fold(self.events(tid))
        cs4 = traodoi.consensus_state(st4)
        self.assertFalse(cs4["complete"])
        self.assertEqual((), cs4["agreed_active"])
        self.assertEqual(0, cs4["latest_agree_index"])

    def test_02_absent_third_member_allows_2_of_2_and_return_invalidates_until_confirm(self):
        tid = self.new_work("t02", participants="all", discussion=True)
        self.bind_all(tid)
        self.cli("post", tid, "--from", "claude", "--reply-through", "1", "--session", "claude-1", "--text", "Phân tích A.")
        self.cli("post", tid, "--from", "codex", "--reply-through", "2", "--session", "codex-1", "--text", "Phân tích B.")

        # Mark antigravity absent
        traodoi.cmd_member_presence(argparse.Namespace(thread=tid, by="user", agent="antigravity", active=False))

        # 2/2 active agree -> complete
        self.cli("post", tid, "--from", "claude", "--reply-through", "3", "--session", "claude-1", "--agree", "--text", CONSENSUS_BODY)
        self.cli("post", tid, "--from", "codex", "--reply-through", "4", "--session", "codex-1", "--agree", "--text", CONSENSUS_BODY)
        cs_absent = traodoi.consensus_state(traodoi.fold(self.events(tid)))
        self.assertTrue(cs_absent["complete"])
        self.assertEqual(("claude", "codex"), cs_absent["participants"])
        self.assertEqual(("claude", "codex"), cs_absent["agreed_active"])

        # Antigravity returns -> consensus becomes incomplete again until antigravity confirms
        traodoi.cmd_member_presence(argparse.Namespace(thread=tid, by="user", agent="antigravity", active=True))
        cs_returned = traodoi.consensus_state(traodoi.fold(self.events(tid)))
        self.assertFalse(cs_returned["complete"])
        self.assertEqual(("antigravity",), cs_returned["missing_agree"])

        # Antigravity confirms -> 3/3 complete
        self.cli("post", tid, "--from", "antigravity", "--reply-through", "5", "--session", "agy-1", "--agree", "--text", CONSENSUS_BODY)
        cs_final = traodoi.consensus_state(traodoi.fold(self.events(tid)))
        self.assertTrue(cs_final["complete"])
        self.assertEqual(("claude", "codex", "antigravity"), cs_final["agreed_active"])

    def test_03_stale_snapshot_agree_rejected_while_normal_post_allowed(self):
        tid = self.new_work("t03", participants="claude+codex", discussion=True)
        self.bind_all(tid, agy=False)
        self.cli("post", tid, "--from", "claude", "--reply-through", "1", "--session", "claude-1", "--text", "Ý kiến C.")
        self.cli("post", tid, "--from", "codex", "--reply-through", "2", "--session", "codex-1", "--text", "Ý kiến X.")
        self.cli("join", "--as", "codex", "--project", str(self.project), "--session", "codex-1")
        # Claude posts #4 after Codex's snapshot 3
        self.cli("post", tid, "--from", "claude", "--reply-through", "3", "--session", "claude-1", "--text", "Phản ví dụ #4.")

        before = self.events(tid)
        denied = self.cli("post", tid, "--from", "codex", "--reply-through", "3", "--session", "codex-1", "--agree", "--text", CONSENSUS_BODY, expect_exit=True)
        self.assertIn("snapshot", denied.lower())
        self.assertEqual(before, self.events(tid))

        # Ordinary non-agree concurrent post on snapshot 3 still succeeds
        saved = self.cli("post", tid, "--from", "codex", "--reply-through", "3", "--session", "codex-1", "--text", "Trao đổi trên snapshot 3.")
        self.assertIn("TRAODOI_POST_SAVED", saved)

    def test_04_early_agree_rejected_and_consensus_command_gated(self):
        tid = self.new_work("t04", participants="claude+codex", discussion=True)
        self.bind_all(tid, agy=False)
        # Before anyone speaks, Codex cannot agree and TRAODOI_CONSENSUS_COMMAND is omitted
        c_early = self.cli("join", "--as", "codex", "--project", str(self.project), "--session", "codex-1")
        self.assertNotIn("TRAODOI_CONSENSUS_COMMAND=", c_early)
        self.assertIn("CHƯA MỞ LỆNH ĐỒNG THUẬN", c_early)

        # Claude speaks (#2); Codex is still silent in current epoch -> Claude cannot agree
        self.cli("post", tid, "--from", "claude", "--reply-through", "1", "--session", "claude-1", "--text", "Phân tích đầu tiên.")
        denied = self.cli("post", tid, "--from", "claude", "--reply-through", "2", "--session", "claude-1", "--agree", "--text", CONSENSUS_BODY, expect_exit=True)
        self.assertIn("thiếu ý kiến", denied.lower())

        # In a new epoch where Claude already spoke (and owes nothing), compose MUST omit TRAODOI_CONSENSUS_COMMAND until Codex speaks
        self.cli("post", tid, "--from", "user", "--discussion", "--text", "Yêu cầu đợt mới.")
        self.cli("post", tid, "--from", "claude", "--reply-through", "3", "--session", "claude-1", "--text", "Claude phản biện đợt 2.")
        self.cli("join", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        comp_early = self.cli("compose", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        self.assertIn("TRAODOI_POST_COMMAND=", comp_early)
        self.assertNotIn("TRAODOI_CONSENSUS_COMMAND=", comp_early)

        # Once Codex speaks, join unlocks TRAODOI_CONSENSUS_COMMAND for Claude
        self.cli("post", tid, "--from", "codex", "--reply-through", "4", "--session", "codex-1", "--text", "Codex phản biện đợt 2.")
        j_ok = self.cli("join", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        self.assertIn("TRAODOI_CONSENSUS_COMMAND=", j_ok)

    def test_05_debt_reprinting_without_authority_replay_and_decision_boundary(self):
        tid = self.new_work("t05", participants="claude+codex", discussion=True, text="Câu hỏi thảo luận cần giữ.")
        self.bind_all(tid, agy=False)
        first = self.cli("join", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        self.assertRegex(first, r"(?m)^TRAODOI_DISCUSSION=t05:1$")
        self.assertIn("Câu hỏi thảo luận cần giữ.", first)

        # Re-read without answering (#1 already consumed): re-prints body, NO authority replay, NO history window banner
        second = self.cli("join", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        self.assertIn("Câu hỏi thảo luận cần giữ.", second)
        self.assertIn("USER_REPLY_DUE=YES", second)
        self.assertNotRegex(second, r"(?m)^TRAODOI_DISCUSSION=")
        self.assertNotRegex(second, r"(?m)^TRAODOI_DECISION=")
        self.assertNotIn("LỊCH SỬ TỰ ĐỘNG", second)

        # Check decision_boundary in _reply_debt_messages
        self.cli("decide", tid, "--by", "user", "--assignee", "codex", "--text", "Chốt giao Codex.")
        self.cli("post", tid, "--from", "user", "--text", "Hỏi sau CHỐT.")
        state = traodoi.fold(self.events(tid))
        debt = traodoi._reply_debt_messages(state, "claude", len(state["messages"]), "user")
        texts = [m["text"] for m in debt]
        self.assertEqual(["Hỏi sau CHỐT."], texts)

    def test_06_claude_channel_switch_and_hook_wait_recovery(self):
        t1 = self.new_work("t06a", participants="claude+codex", discussion=False, text="Việc 1")
        self.bind_all(t1, agy=False)
        self.cli("close", t1, "--by", "user")
        t2 = self.new_work("t06b", participants="claude+codex", discussion=False, text="Việc 2 chưa đọc")
        self.bind_all(t1, agy=False)

        bridge_mod.save_claude_rearm(self.paths, self.project, "claude-1", t1, 1, 3)
        bridge_mod.touch_app(self.paths, self.project, t2, pid=os.getpid())

        rearmed = bridge_mod.take_claude_rearm(self.paths, self.project, "claude-1", t2)
        self.assertIsNotNone(rearmed)
        self.assertTrue(rearmed.get("channel_changed"))
        self.assertEqual(0, rearmed["after"])
        self.assertEqual(1, rearmed["generation"])
        bridge_mod.save_claude_wake(self.paths, self.project, "claude-1", bridge_mod.ClaudeWake(channel=t1, upto=1))
        self.assertTrue(traodoi._claude_switched_to_unread_channel(self.paths, self.project, "claude-1", t2))

        # Test cmd_hook Stop wait recovery across channel switch & transient stale heartbeat
        bridge_mod.touch_app(self.paths, self.project, t1, pid=os.getpid())
        call_count = {"n": 0}
        def fake_wait(*args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                # App switches channel during wait
                bridge_mod.touch_app(self.paths, self.project, t2, pid=os.getpid())
                return bridge_mod.ClaudeWake(channel=t1, upto=1)
            return bridge_mod.ClaudeWake(channel=t2, upto=1)

        payload = json.dumps({"hook_event_name": "Stop", "cwd": str(self.project), "session_id": "claude-1", "stop_hook_active": False})
        out, err = io.StringIO(), io.StringIO()
        with patch.object(traodoi, "wait_for_unread", side_effect=fake_wait), \
                patch.object(sys, "stdin", io.StringIO(payload)), \
                redirect_stdout(out), redirect_stderr(err):
            code = traodoi.cmd_hook(argparse.Namespace(timeout=5, listen=False))
        self.assertEqual(2, code, err.getvalue())
        self.assertEqual(2, call_count["n"])
        self.assertIn("[TRAODOI_WAKE]", err.getvalue())

        # Transient stale heartbeat also re-waits when still_owned and remaining > 0
        bridge_mod.touch_app(self.paths, self.project, t2, pid=os.getpid())
        call_stale = {"n": 0}
        def fake_wait_stale(*args, **kwargs):
            call_stale["n"] += 1
            if call_stale["n"] == 1:
                bridge_mod.touch_app(self.paths, self.project, t2, pid=os.getpid(), now=1.0)
                return bridge_mod.ClaudeWake(channel=t2, upto=1)
            bridge_mod.touch_app(self.paths, self.project, t2, pid=os.getpid())
            return bridge_mod.ClaudeWake(channel=t2, upto=1)

        err2 = io.StringIO()
        with patch.object(traodoi, "wait_for_unread", side_effect=fake_wait_stale), \
                patch.object(sys, "stdin", io.StringIO(payload)), \
                redirect_stdout(io.StringIO()), redirect_stderr(err2):
            code2 = traodoi.cmd_hook(argparse.Namespace(timeout=5, listen=False))
        self.assertEqual(2, code2, err2.getvalue())
        self.assertEqual(2, call_stale["n"])

    def test_07_member_presence_v2_rework_wakes_and_audit_transitions(self):
        # Owner marks Antigravity absent -> iterative transitions directly into rework for cycle 2!
        tid2 = self.new_work("t07", participants="all", discussion=False)
        self.bind_all(tid2)
        self.cli("decide", tid2, "--by", "user", "--assignee", "claude", "--participants", "all",
                 "--review-until-done", "--text", "Giao Claude thực hiện b.")
        self.cli("join", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        self.cli("report", tid2, "--from", "claude", "--decision-index", "2", "--cycle", "1",
                 "--status", "done", "--text", "KẾT QUẢ: Xong\nBẰNG CHỨNG: OK\nCÒN VƯỚNG: Không")
        self.cli("join", "--as", "codex", "--project", str(self.project), "--session", "codex-1")
        self.cli("report", tid2, "--from", "codex", "--decision-index", "2", "--cycle", "1",
                 "--review", "--status", "done", "--verdict", "changes_requested",
                 "--text", "KẾT QUẢ: Cần sửa\nBẰNG CHỨNG: Thiếu\nCÒN VƯỚNG: Sửa")
        # Claude catches up so unread_upto == 0 while review awaits Antigravity
        self.cli("join", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        self.assertEqual(0, bridge_mod._unread_upto(self.paths, "claude", tid2))
        self.assertEqual(0, bridge_mod._unread_upto(self.paths, "codex", tid2))

        # Owner marks Antigravity absent -> iterative transitions directly into rework for cycle 2!
        traodoi.cmd_member_presence(argparse.Namespace(thread=tid2, by="user", agent="antigravity", active=False))
        self.assertGreater(bridge_mod._unread_upto(self.paths, "claude", tid2), 0)
        join_out = self.cli("join", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        self.assertIn("TRAODOI_REWORK=t07:2:2", join_out)
        # Consumed one-shot rework does not replay
        join_again = self.cli("join", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        self.assertFalse(join_again.startswith("TRAODOI_REWORK=") or "\nTRAODOI_REWORK=" in join_again)
        self.assertEqual(0, bridge_mod._unread_upto(self.paths, "claude", tid2))

        # Test traodoi_audit next_absent, execution trigger preservation, and audit_stopped -> 'stopped'
        owner_disc = {"kind": "message_v2", "from": "user", "owner_intent": "discussion", "audit_level": 2,
                      "discussion_policy": "exchange_v2", "owner_action_id": "act1", "participants": ["claude", "codex", "antigravity"], "text": "Disc"}
        meta_ev = {"kind": "meta", "id": "aud1", "participants": ["claude", "codex", "antigravity"], "debate_allowed": False, "debate_allowed_v2": False}
        pres_off = {"kind": "member_presence_v2", "from": "user", "agent": "antigravity", "active": False, "owner_action_id": "p1"}
        pres_on = {"kind": "member_presence_v2", "from": "user", "agent": "antigravity", "active": True, "owner_action_id": "p2"}
        pkg = {"request": "Disc", "spec": "Disc", "artifacts": {}}
        dig = audit_mod.package_digest(pkg)
        ctxs = {a: {"session_id": f"{a}-s1", "bootstrap_sha256": "a" * 64, "native_transcript_sha256": "b" * 64} for a in ("claude", "codex")}
        rnd = {"kind": "audit_round", "from": "app", "origin": audit_mod.audit_state([meta_ev, owner_disc, pres_off], "discussion")["origin"],
               "audit_round": 1, "cycle": 1, "attempt_id": "att1", "package": pkg, "input_digest": dig, "contexts": ctxs}
        rep_c = {"kind": "audit_report_v2", "from": "claude", "origin": rnd["origin"], "audit_round": 1, "cycle": 1, "attempt_id": "att1", "session_id": "claude-s1", "input_digest": dig, "verdict": "clean", "text": "ok"}
        rep_x = dict(rep_c, **{"from": "codex", "session_id": "codex-s1"})
        st_scan = audit_mod.audit_state([meta_ev, owner_disc, pres_off, rnd, rep_c, rep_x, pres_on], "discussion")
        # Deferred return preserves absent=() -> ('antigravity',) during active 2/3 comparing round
        self.assertEqual("comparing", st_scan["phase"])
        self.assertEqual(("antigravity",), st_scan["absent"])
        self.assertEqual((), st_scan["next_absent"])
        # Confirm 2/2 -> finishes round and transitions to preparing with next_absent applied!
        conf_c = {"kind": "audit_confirm", "from": "claude", "origin": rnd["origin"], "audit_round": 1, "attempt_id": "att1", "session_id": "claude-s1", "candidate_digest": dig, "exchange_revision": 1, "status": "accepted", "text": "ok"}
        conf_x = dict(conf_c, **{"from": "codex", "session_id": "codex-s1"})
        st_done1 = audit_mod.audit_state([meta_ev, owner_disc, pres_off, rnd, rep_c, rep_x, pres_on, conf_c, conf_x], "discussion")
        self.assertEqual("preparing", st_done1["phase"])
        self.assertEqual((), st_done1["absent"])
        self.assertEqual(("claude", "codex", "antigravity"), st_done1["participants"])
        # audit_stopped + cancelled_presence -> 'stopped' (not 'preparing')
        stop_ev = {"kind": "audit_stop", "from": "user", "origin": rnd["origin"]}
        st_stopped = audit_mod.audit_state([meta_ev, owner_disc, stop_ev], "discussion")
        self.assertEqual("stopped", st_stopped["phase"])
        meta2 = {"kind": "decision_v2", "from": "user", "assignee": "claude", "review_policy": "iterative_v2",
                 "review_contract": "evidence_v1", "audit_level": 2, "owner_action_id": "d1",
                 "participants": ["claude", "codex", "antigravity"], "assignees": ["claude"], "reviewers": ["codex", "antigravity"], "text": "Exec"}
        st_exec = audit_mod.audit_state([meta_ev, meta2, pres_off], "review")
        self.assertEqual("execution", st_exec["phase"])
        self.assertEqual(meta2, st_exec["trigger"])  # Preserved during execution
        exec_rep = {"kind": "report_v2", "from": "claude", "report_type": "execution", "decision_index": 1,
                    "cycle": 1, "status": "done", "artifacts": {"claude": {"path": "a.py", "sha256": "e" * 64}}, "text": "done"}
        r_origin = audit_mod.audit_state([meta_ev, meta2], "review")["origin"]
        r_pkg = {"request": "Exec", "spec": "Exec", "artifacts": {"claude": {"path": "a.py", "sha256": "e" * 64}}}
        r_dig = audit_mod.package_digest(r_pkg)
        r_rnd = {"kind": "audit_round", "from": "app", "origin": r_origin, "audit_round": 1, "cycle": 1,
                 "attempt_id": "att-r", "package": r_pkg, "input_digest": r_dig,
                 "contexts": {a: {"session_id": f"{a}-r1", "bootstrap_sha256": "a" * 64, "native_transcript_sha256": "b" * 64}
                              for a in ("claude", "codex", "antigravity")}}
        r_stop = {"kind": "audit_stop", "from": "user", "origin": r_origin}
        st_r_stopped = audit_mod.audit_state([meta_ev, meta2, exec_rep, r_rnd, r_stop, pres_off], "review")
        self.assertEqual("stopped", st_r_stopped["phase"])

    def test_08_cmd_allow_on_wakes_2_and_3_agents_and_owner_receipt(self):
        for group, tid in (("claude+codex", "t08a"), ("all", "t08b")):
            with self.subTest(group=group):
                self.new_work(tid, participants=group, discussion=False)
                try:
                    self.bind_all(tid, agy=group == "all")
                    for a in ("claude", "codex", *(["antigravity"] if group == "all" else [])):
                        self.cli("join", "--as", a, "--project", str(self.project), "--session", "agy-1" if a == "antigravity" else f"{a}-1")
                        self.cli("post", tid, "--from", a, "--reply-through", "1",
                                 "--session", "agy-1" if a == "antigravity" else f"{a}-1", "--text", f"Trả lời {a}")
                    # Catch up every agent so unread == 0
                    for a in ("claude", "codex", *(["antigravity"] if group == "all" else [])):
                        self.cli("join", "--as", a, "--project", str(self.project), "--session", "agy-1" if a == "antigravity" else f"{a}-1")
                        self.assertEqual(0, bridge_mod._unread_upto(self.paths, a, tid))

                    # Allow ON without any new message must wake active agents
                    owner = owner_mod.OwnerActions(traodoi)
                    req = owner.prepare(self.project, tid, "allow", on=True)
                    res = owner.execute(req, confirmation=req["confirmation"])
                    self.assertEqual("saved", res["status"])
                    for a in ("claude", "codex", *(["antigravity"] if group == "all" else [])):
                        self.assertGreater(bridge_mod._unread_upto(self.paths, a, tid), 0)
                        out = self.cli("join", "--as", a, "--project", str(self.project), "--session", "agy-1" if a == "antigravity" else f"{a}-1")
                        self.assertIn("DEBATE_REPLY_ALLOWED=YES", out)
                        self.assertEqual(0, bridge_mod._unread_upto(self.paths, a, tid))
                finally:
                    try:
                        self.cli("close", tid, "--by", "user")
                    except SystemExit:
                        pass

    def test_09_antigravity_audit_wake_peer_refresh_and_ui_error_surfacing(self):
        for phase in ("scanning", "comparing"):
            with self.subTest(phase=phase):
                sub = self.root / f"p9-{phase}"
                old = traodoi.BUS
                traodoi._set_bus(str(sub))
                try:
                    paths = bridge_mod.RuntimePaths(sub)
                    bridge_mod.touch_app(paths, self.project, "", pid=os.getpid())
                    bridge_mod.bind_session(paths, "claude", self.project, "c-prim")
                    bridge_mod.bind_session(paths, "antigravity", self.project, "a-prim")
                    tid = f"t9-{phase}"
                    traodoi.cmd_new(argparse.Namespace(
                        id=tid, title="Audit", text="Seed", max_rounds=None, decider="user",
                        debate=False, project=str(self.project), sender="user", from_gui=True,
                        discussion=False, file=None, attachments=[], participants=["claude", "antigravity"],
                    ))
                    bridge_mod.touch_app(paths, self.project, tid, pid=os.getpid())
                    owner = owner_mod.OwnerActions(traodoi)
                    req = owner.prepare(self.project, tid, "discussion", body="Audit scope", audit_level=2,
                                        participants=("claude", "antigravity"))
                    owner.execute(req, confirmation=req["confirmation"])
                    st = audit_mod.audit_state(traodoi._read_events(tid), "discussion")
                    pkg = {"request": st["request"], "spec": st["request"], "artifacts": {}}
                    dig = audit_mod.package_digest(pkg)
                    ctxs = {
                        "claude": {"session_id": "c-child-1", "bootstrap_sha256": "a" * 64, "native_transcript_sha256": "b" * 64},
                        "antigravity": {"session_id": "a-child-1", "bootstrap_sha256": "c" * 64, "native_transcript_sha256": "d" * 64},
                    }
                    traodoi._append(traodoi._thread_path(tid), {
                        "kind": "audit_round", "from": "app", "origin": st["origin"],
                        "audit_round": 1, "cycle": 1, "attempt_id": "att-p9",
                        "package": pkg, "input_digest": dig, "contexts": ctxs,
                    })
                    if phase == "comparing":
                        for member, sid in (("claude", "c-child-1"), ("antigravity", "a-child-1")):
                            traodoi._append(traodoi._thread_path(tid), {
                                "kind": "audit_report_v2", "from": member, "origin": st["origin"],
                                "audit_round": 1, "cycle": 1, "attempt_id": "att-p9",
                                "session_id": sid, "input_digest": dig, "verdict": "clean", "text": f"{member} ok",
                            })
                    st_live = audit_mod.audit_state(traodoi._read_events(tid), "discussion")
                    task = audit_mod.audit_task(st_live, "antigravity", "a-child-1")
                    scope = {"origin": st["origin"], "audit_round": 1, "cycle": 1, "input_digest": dig}
                    agy_mod.queue_antigravity_audit_wake(paths, self.project, tid, "a-child-1", task["task_key"], "[TRAODOI_WAKE] p9", scope=scope, attempt_id="att-p9")

                    # Peer same-SID human refresh bumps global binding_revision ONLY
                    ch, changed = bridge_mod.bind_session(
                        paths, "claude", self.project, "c-prim",
                        return_changed=True, expected_owner="c-prim", submitted_ns=time.time_ns(),
                    )
                    self.assertEqual(tid, ch)
                    self.assertFalse(changed)

                    fake_exe = self.root / "ag.exe"
                    fake_exe.write_bytes(b"")
                    sent = []
                    def runner(cmd, **kw):
                        sent.append(cmd)
                        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
                    stats = agy_mod.process_sidecar_once(paths, runner=runner, env={"ANTIGRAVITY_AGENTAPI_EXE": str(fake_exe)})
                    self.assertEqual(1, len(sent))
                    self.assertEqual(1, stats["audits_sent"])
                finally:
                    traodoi._set_bus(old)

        # Surface failed Sidecar audit wake via audit_wake_status, _notification_problem, and wake_stages
        tid_ui = "t9-ui"
        self.new_work(tid_ui, participants="all", discussion=False)
        self.bind_all(tid_ui)
        owner = owner_mod.OwnerActions(traodoi)
        req = owner.prepare(self.project, tid_ui, "discussion", body="Surface err", audit_level=2,
                            participants=("claude", "codex", "antigravity"))
        owner.execute(req, confirmation=req["confirmation"])
        st = audit_mod.audit_state(self.events(tid_ui), "discussion")
        pkg = {"request": st["request"], "spec": st["request"], "artifacts": {}}
        dig = audit_mod.package_digest(pkg)
        ctxs = {a: {"session_id": f"{a}-child", "bootstrap_sha256": "a" * 64, "native_transcript_sha256": "b" * 64}
                for a in ("claude", "codex", "antigravity")}
        traodoi._append(traodoi._thread_path(tid_ui), {
            "kind": "audit_round", "from": "app", "origin": st["origin"],
            "audit_round": 1, "cycle": 1, "attempt_id": "att-ui", "package": pkg, "input_digest": dig, "contexts": ctxs,
        })
        st_live = audit_mod.audit_state(self.events(tid_ui), "discussion")
        task = audit_mod.audit_task(st_live, "antigravity", "antigravity-child")
        wpath = agy_mod._audit_wake_file(self.paths, self.project, "antigravity-child", task["task_key"])
        bridge_mod.write_mapping_atomic(wpath, {
            "version": 1, "project": self.canonical, "thread": tid_ui, "session": "antigravity-child",
            "task_key": task["task_key"], "state": "failed", "error": "Sidecar fail test", "exit_code": None,
        })
        st_res = agy_mod.audit_wake_status(self.paths, self.project, "antigravity-child", task["task_key"])
        self.assertEqual("failed", st_res["state"])
        self.assertEqual("Sidecar fail test", st_res["error"])
        notify = traodoi._audit_read_file(tid_ui, task).with_suffix(".notify.json")
        bridge_mod.write_mapping_atomic(notify, {"identity": {}, "at": time.time(), "bubble": "x"})
        stages = audit_ui_mod.wake_stages(traodoi, tid_ui, st_live, project=str(self.project))
        self.assertIn("Sidecar fail test", stages["antigravity"])
        fake_rec = {
            "purpose": "audit", "work_id": tid_ui, "project": self.canonical,
            "audit_scope": {"origin": st["origin"], "cycle": 1, "audit_round": 1},
            "agents": {"codex": {"session": "codex-child"}, "antigravity": {"session": "antigravity-child"}},
        }
        self.assertEqual("Sidecar fail test", audit_ui_mod._notification_problem(st_live, fake_rec, core=traodoi))

    def test_10_sidecar_cancelled_primary_wake_and_manual_catchup_clears_error(self):
        tid = self.new_work("t10", participants="all", discussion=False)
        self.bind_all(tid)
        fake_exe = self.root / "ag.exe"
        fake_exe.write_bytes(b"")
        agy_mod.touch_sidecar(self.paths, project=self.project, agentapi_ready=True)
        q1 = agy_mod.queue_antigravity_once(self.paths, self.project, join_command="traodoi join")
        self.assertEqual("QUEUED", q1.status)

        # Mark thread closed before Sidecar processes wake -> state='cancelled', no WAKE_ERROR
        self.cli("close", tid, "--by", "user")
        agy_mod.process_sidecar_once(self.paths, runner=lambda *a, **k: None, env={"ANTIGRAVITY_AGENTAPI_EXE": str(fake_exe)})
        self.assertEqual("", agy_mod.antigravity_queue_error(self.paths, self.project))
        wake_data = agy_mod._read_wake(self.paths, self.project)
        self.assertEqual("cancelled", wake_data["queue_result"]["state"])

        # Reopen thread -> queue_antigravity_once must re-wake immediately even with same upto & attempted
        self.cli("reopen", tid, "--by", "user")
        q2 = agy_mod.queue_antigravity_once(
            self.paths, self.project, after=q1.queued, attempted=q1.attempted, join_command="traodoi join",
        )
        self.assertEqual("QUEUED", q2.status)

        # Simulate failed cached wake + manual join clearing _unread_upto == 0 -> IDLE clears WAKE_ERROR
        agy_mod._complete_wake(self.paths, self.project, {"channel": tid, "session": "agy-1", "upto": q2.queued},
                               {"state": "failed", "exit_code": None, "error": "Boom"})
        self.assertEqual("WAKE_ERROR", agy_mod.queue_antigravity_once(self.paths, self.project, join_command="j").status)
        self.cli("join", "--as", "antigravity", "--project", str(self.project), "--session", "agy-1")
        q_caught = agy_mod.queue_antigravity_once(self.paths, self.project, join_command="j")
        self.assertEqual("IDLE", q_caught.status)

    def test_11_cmd_compose_three_agent_incident_and_nonparticipant_guard(self):
        # Project with all 3 bound -> incident created with Option A fields + v2 policy synced
        self.bind_all("", agy=True)
        autonomy_mod.set_enabled(self.home, self.project, True)
        comp_ok = self.cli("compose", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        self.assertIn("TRAODOI_POST_COMMAND=", comp_ok)
        ids = traodoi.active_thread_ids(self.project)
        self.assertEqual(1, len(ids))
        inc_meta = self.events(ids[0])[0]
        self.assertEqual(["claude", "codex", "antigravity"], inc_meta.get("participants"))
        self.assertFalse(inc_meta.get("debate_allowed"))
        self.assertIs(False, inc_meta.get("debate_allowed_v2"))
        self.assertIs(autonomy_mod._read_legacy_or_guard(self.home, self.canonical), autonomy_mod._GUARD_PRESENT)
        self.assertTrue(autonomy_mod._policy_v2_path(self.home, self.canonical).is_file())

        # Project with only Claude+Codex bound -> Antigravity compose refused BEFORE creating incident or touching app channel
        p2 = self.root / "repo2"
        p2.mkdir()
        bridge_mod.touch_app(self.paths, p2, "", pid=os.getpid())
        bridge_mod.bind_session(self.paths, "claude", p2, "c2")
        bridge_mod.bind_session(self.paths, "codex", p2, "x2")
        autonomy_mod.set_enabled(self.home, p2, True)
        denied = self.cli("compose", "--as", "antigravity", "--project", str(p2), "--session", "agy-stranger", expect_exit=True)
        self.assertIn("nhóm", denied.lower())
        self.assertEqual([], traodoi.active_thread_ids(p2))
        self.assertEqual("", bridge_mod._read_app(self.paths, p2)["channel"])

    def test_12_retired_launches_v2_child_cannot_hijack_primary(self):
        tid = self.new_work("t12", participants="all", discussion=False)
        self.bind_all(tid)
        self.cli("decide", tid, "--by", "user", "--assignee", "claude", "--participants", "all",
                 "--review-until-done", "--text", "Giao.")
        owner = owner_mod.OwnerActions(traodoi)
        req = owner.prepare(self.project, tid, "discussion", body="Audit retired", audit_level=2,
                            participants=("claude", "codex", "antigravity"))
        owner.execute(req, confirmation=req["confirmation"])
        dispatch = audit_disp_mod.AuditDispatcher(self.paths, core=traodoi)
        rec = dispatch.prepare(self.project, tid, "discussion")
        # Claim antigravity child SID into v2 bucket and record session then cancel preparation
        claim = dispatch.claim(self.project, rec["request_id"], "antigravity", rec["agents"]["antigravity"]["attempt_id"], "agy-1")
        req_path = dispatch.manager._request_file_in(self.project, rec["request_id"], v2=True)
        self.assertTrue(req_path.is_file())
        raw = bridge_mod.read_mapping(req_path)
        for member, child_sid in (("claude", "c-child-retired"), ("codex", "x-child-retired"), ("antigravity", "a-child-retired")):
            raw["agents"][member].update(status="ready", session=child_sid)
        raw["status"] = "ready"
        bridge_mod.write_mapping_atomic(req_path, raw)
        dispatch.manager.cancel(self.project, rec["request_id"])

        routed = dispatch.route(self.project, "antigravity", "a-child-retired")
        self.assertIsNotNone(routed)
        self.assertEqual(tid, routed["thread"])
        self.assertTrue(traodoi._audit_sid_evidence(self.paths, self.project, "a-child-retired"))

    def test_13_telegram_launch_participant_sync_and_status_alignment(self):
        tid = self.new_work("t13", participants="all", discussion=True)
        self.bind_all(tid, agy=True)
        self.cli("post", tid, "--from", "claude", "--reply-through", "1", "--session", "claude-1", "--text", "Ý kiến C.")
        self.cli("post", tid, "--from", "codex", "--reply-through", "2", "--session", "codex-1", "--text", "Ý kiến X.")
        self.cli("post", tid, "--from", "antigravity", "--reply-through", "3", "--session", "agy-1", "--text", "Ý kiến A.")
        self.cli("post", tid, "--from", "claude", "--reply-through", "4", "--session", "claude-1", "--agree", "--text", CONSENSUS_BODY)
        self.cli("post", tid, "--from", "codex", "--reply-through", "5", "--session", "codex-1", "--agree", "--text", CONSENSUS_BODY)
        # Disconnect Antigravity binding on disk while keeping Antigravity in work_participants
        self.paths.antigravity_binding_file(self.project).unlink(missing_ok=True)

        store = telegram_state_mod.TelegramStore(self.home)
        store.write("settings", dict(enabled=True, bot_id=1, owner_user_id=9, chat_id=9, projects=[str(self.project)]))
        view_name = "view-" + telegram_mod.project_key(str(self.project))
        ctx = dict(project=self.canonical, thread=tid, instance_id="w", selection="sel")
        store.write(view_name, dict(pid=1, at=100, **ctx))

        class DummyAPI:
            def request(self, *a, **k): return {}
        ctrl = telegram_mod.TelegramController(traodoi, store, DummyAPI())
        store.write("session", dict(context=ctx, intent_revision=0,
                                    draft=dict(kind="new", parts=["Việc mới"], context=ctx, participants=["claude", "codex"])))
        seq = {"n": 0}
        def send_text(txt):
            seq["n"] += 1
            ctrl.handle_update({"update_id": seq["n"], "message": {"from": {"id": 9, "is_bot": False},
                                "chat": {"id": 9, "type": "private"}, "date": 100, "text": txt}}, now=100)
        def click(label):
            rows = store.records("out-")
            choices = [(r.get("order", 0), b) for _, r in rows
                       for row in r.get("parameters", {}).get("reply_markup", {}).get("inline_keyboard", [])
                       for b in row if b["text"] == label]
            self.assertTrue(choices, f"Missing button {label}")
            data = max(choices, key=lambda p: p[0])[1]["callback_data"]
            seq["n"] += 1
            ctrl.handle_update({"update_id": seq["n"],
                                "callback_query": {"id": f"cb-{seq['n']}", "from": {"id": 9, "is_bot": False},
                                                   "message": {"chat": {"id": 9, "type": "private"}}, "data": data}}, now=100)

        send_text("/status")
        out_texts = [v["parameters"].get("text", "") for _, v in store.records("out-")]
        status_text = "\n".join(out_texts)
        self.assertIn("Antigravity: CHƯA KẾT NỐI", status_text)
        self.assertIn("Đồng thuận mức 1: 2/3", status_text)

        # Test new_session_mode + participant_group reset using real Telegram draft preview flow
        store.write("session", dict(context=ctx, intent_revision=0))
        send_text("Việc mới")
        send_text("Việc test đồng bộ")
        click("Xem trước")
        click("Chọn phiên")
        click("Cả ba mới")
        draft_after_mode = store.read("session")["draft"]
        self.assertEqual(["claude", "codex", "antigravity"], draft_after_mode.get("participants"))
        click("Thảo luận")
        click("Đổi nhóm")
        click("Claude + Antigravity")
        draft_after_group = store.read("session")["draft"]
        self.assertEqual(["claude", "antigravity"], draft_after_group.get("participants"))
        self.assertEqual("current", draft_after_group.get("launch_mode"))
        self.assertIsNone(draft_after_group.get("launch_auto_start"))

    def test_14_cli_pending_next_watch_show_list_and_view_ui_v2(self):
        tid = self.new_work("t14", participants="all", discussion=False)
        self.bind_all(tid)
        traodoi.cmd_member_presence(argparse.Namespace(thread=tid, by="user", agent="antigravity", active=False))

        # Absent Antigravity must NOT see pending work in pending_for, join other-threads summary, next, or watch
        other_path = Path(traodoi._thread_path("t14_other"))
        other_path.write_text(
            json.dumps({"kind": "meta", "id": "t14_other", "title": "Other", "project": self.canonical,
                        "opener": "user", "decider": "user", "debate_allowed": False,
                        "participants": ["claude", "codex", "antigravity"], "debate_allowed_v2": False}) + "\n"
            + json.dumps({"kind": "message_v2", "from": "user", "at": traodoi._now(), "text": "Tin mở ở việc khác", "reply_protocol": 2}) + "\n"
            + json.dumps({"kind": "member_presence_v2", "from": "user", "agent": "antigravity", "active": False}) + "\n",
            encoding="utf-8",
        )
        # Re-enable Antigravity on t14 briefly so join binds/renders t14 without listing absent t14_other in summary
        traodoi.cmd_member_presence(argparse.Namespace(thread=tid, by="user", agent="antigravity", active=True))
        j_bind = self.cli("join", "--as", "antigravity", "--project", str(self.project), "--session", "agy-1", "--bind")
        self.assertNotIn("t14_other:", j_bind)
        traodoi.cmd_member_presence(argparse.Namespace(thread=tid, by="user", agent="antigravity", active=False))
        self.assertEqual((0, 0), traodoi.pending_for("antigravity", self.project))
        self.assertIn("khong co viec moi cho 'antigravity'", self.cli("next", "--for", "antigravity", "--project", str(self.project), "--session", "agy-1", "--timeout", "1"))
        self.assertEqual("", self.cli("watch", "--for", "antigravity", "--project", str(self.project), "--once").replace(
            "[traodoi] dang lang nghe cho 'antigravity'... (Ctrl+C de dung)\n", ""))

        # Active Claude still sees report_v2 in cmd_next, cmd_show, and traodoi_view_ui.header_parts
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "decision_v2", "from": "user", "at": traodoi._now(),
            "text": "Giao Codex", "assignee": "scoped:codex", "participants": ["claude", "codex", "antigravity"],
            "assignees": ["codex"], "reviewers": ["claude"], "review_policy": "iterative_v2",
        })
        self.cli("join", "--as", "claude", "--project", str(self.project), "--session", "claude-1")
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "report_v2", "from": "codex", "at": traodoi._now(),
            "decision_index": 2, "status": "done", "text": "KẾT QUẢ: Done\nBẰNG CHỨNG: OK\nCÒN VƯỚNG: Không",
        })
        nxt = self.cli("next", "--for", "claude", "--project", str(self.project), "--session", "claude-1", "--timeout", "1")
        self.assertIn("BÁO CÁO MỚI", nxt)

        shown = self.cli("show", tid)
        self.assertIn("BÁO CÁO: HOÀN TẤT (CHỐT #2)", shown)
        listed = self.cli("list", "--project", str(self.project))
        self.assertIn("LƯỢT (nhóm)", listed)
        self.assertIn("c:0/c:0/a:0", listed)

        role, label, _, kind = view_ui_mod.header_parts({
            "kind": "report_v2", "from": "codex", "at": traodoi._now(),
            "decision_index": 2, "status": "done",
        }, report_label=lambda r: "HOÀN TẤT")
        self.assertEqual(("codex", "CODEX", "BÁO CÁO HOÀN TẤT · CHỐT #2"), (role, label, kind))


if __name__ == "__main__":
    unittest.main()
