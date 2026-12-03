"""Gates 1, 2, and 3 verification suite for TraoDoi v4.2 Blind Commit-Reveal.

- Gate 1: Pure state machine, sealed storage, anti-duplicate, SHA-256 tamper
  detection, crash recovery, owner early reveal, member_presence_v2 auto-reveal,
  2-agent & 3-agent groups, Cycle 2 auto-fresh, disagreement matrix, Option A
  backwards compatibility, anti-rubber-stamp contract, CHỐT UX fix.
- Gate 2: Zero-Leak byte-by-byte audit across threads/<id>.jsonl, real Tk GUI
  ConversationView rendering, strict_blind Reviewer join stdout, and Telegram
  FakeAPI mirror & blind callbacks.
- Gate 3: Hard-Isolation PreToolUse hook tests via real CLI subprocesses for
  both Claude (`traodoi.py hook`) and Antigravity (`traodoi.py agy-hook`),
  verifying 100% deny during blind_active and 100% allow after blind_reveal_v1.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import install as installer
import traodoi as core
import traodoi_antigravity as agy
import traodoi_blind as blind
from traodoi_bridge import RuntimePaths, bind_session, touch_app
from traodoi_owner import OwnerActions
from traodoi_review import iterative_pending, iterative_state
from traodoi_review_contract import ReviewContractError, validate_submission
from traodoi_telegram import TelegramController
from traodoi_telegram_state import TelegramStore


def _patch_home(home: Path):
    return patch.multiple(
        core,
        BUS=str(home),
        THREADS=str(home / "threads"),
        CURSORS=str(home / "cursors"),
        PRESENCE=str(home / "presence"),
        EVENTS=str(home / "events.log"),
    )


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", check=True, env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return proc.stdout.strip()


def _make_clean_git_repo(path: Path, filename: str = "app.py", content: str = "def f(x):\n    return x + 1\n") -> str:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "TraoDoi Test")
    _git(path, "config", "user.email", "test@example.invalid")
    (path / filename).write_text(content, encoding="utf-8")
    _git(path, "add", filename)
    _git(path, "commit", "-m", "initial commit")
    return _git(path, "rev-parse", "HEAD")


def _write_events(path: Path, events: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for ev in events:
            handle.write(json.dumps(ev, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _append_jsonl(path: Path, record: dict) -> None:
    with Path(path).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _append_batch_jsonl(path: Path, records: list[dict]) -> None:
    with Path(path).open("a", encoding="utf-8", newline="\n") as handle:
        for rec in records:
            handle.write(json.dumps(rec, ensure_ascii=False) + "\n")


class FakeTelegramAPI:
    def __init__(self):
        self.sent: list[dict] = []

    def request(self, method: str, parameters: dict | None = None):
        self.sent.append({"method": method, "parameters": dict(parameters or {})})
        return {"message_id": len(self.sent)}


class Gate1BlindCoreTests(unittest.TestCase):
    """Gate 1: >= 30 pure unit & integration tests covering I1-I4 and Option A."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / "threads").mkdir()
        self.project = self.root / "proj"
        self.project.mkdir()

    # 1
    def test_01_normalize_blind_mode_discussion_and_review(self):
        self.assertEqual("off", blind.normalize_blind_mode(None, scope="discussion"))
        self.assertEqual("off", blind.normalize_blind_mode("off", scope="discussion"))
        self.assertEqual("peer_blind", blind.normalize_blind_mode("peer_blind", scope="discussion"))
        with self.assertRaises(blind.BlindError):
            blind.normalize_blind_mode("strict_blind", scope="discussion")
        self.assertEqual("strict_blind", blind.normalize_blind_mode("strict_blind", scope="review"))
        with self.assertRaises(blind.BlindError):
            blind.normalize_blind_mode("invalid_mode", scope="review")

    # 2
    def test_02_normalize_auto_fresh_cycle_validation(self):
        self.assertEqual(2, blind.normalize_auto_fresh_cycle(None))
        self.assertEqual(1, blind.normalize_auto_fresh_cycle(1))
        self.assertEqual(3, blind.normalize_auto_fresh_cycle(3))
        for bad in (0, -1, True, False, "2", 1.5):
            with self.assertRaises(blind.BlindError):
                blind.normalize_auto_fresh_cycle(bad)

    # 3
    def test_03_option_a_backwards_compat_legacy_411_thread(self):
        legacy_events = [
            {"kind": "meta", "id": "t-legacy", "title": "Old 4.1.1", "project": str(self.project), "debate_allowed": False},
            {"kind": "message", "from": "user", "at": "2026-11-29T10:00:00+07:00", "round": 1, "text": "Hello", "owner_intent": "discussion"},
            {"kind": "message", "from": "claude", "at": "2026-11-29T10:01:00+07:00", "round": 0, "text": "Reply"},
            {"kind": "decision", "from": "user", "at": "2026-11-29T10:02:00+07:00", "text": "Do X", "assignee": "codex", "review_policy": "iterative_v1"},
        ]
        st = blind.blind_state(legacy_events)
        self.assertIsNone(st["discussion"])
        self.assertIsNone(st["review"])
        self.assertIsNone(st["active"])
        self.assertEqual([], st["history"])
        folded = core.fold(legacy_events)
        self.assertEqual(st, folded["blind"])
        self.assertEqual(3, len(folded["messages"]))

    # 4
    def test_04_discussion_peer_blind_two_agent_commit_then_reveal(self):
        tpath = self.home / "threads" / "t1.jsonl"
        events = [
            {"kind": "meta", "id": "t1", "title": "Blind Disc", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nSoi kiến trúc", "owner_intent": "discussion",
             "blind_mode": "peer_blind", "owner_action_id": "act-1"},
        ]
        _write_events(tpath, events)
        st0 = blind.blind_state(events)
        active = st0["active"]
        self.assertIsNotNone(active)
        self.assertEqual("collecting", active["phase"])
        self.assertEqual(["claude", "codex"], active["expected_agents"])

        p1 = {"kind": "message", "from": "claude", "at": "2026-12-01T18:01:00+07:00", "text": "Ý kiến độc lập Claude"}
        c1, all_done = blind.seal_submission(self.home, tpath, events, active, "claude", p1, append_fn=_append_jsonl)
        self.assertFalse(all_done)
        self.assertEqual("blind_commit_v1", c1["kind"])
        self.assertNotIn("text", c1)

        events1 = _read_jsonl(tpath)
        st1 = blind.blind_state(events1)
        self.assertEqual(["claude"], st1["active"]["committed_agents"])
        self.assertEqual(["codex"], st1["active"]["waiting_agents"])

        p2 = {"kind": "message", "from": "codex", "at": "2026-12-01T18:02:00+07:00", "text": "Ý kiến độc lập Codex"}
        c2, all_done2 = blind.seal_submission(self.home, tpath, events1, st1["active"], "codex", p2, append_fn=_append_jsonl)
        self.assertTrue(all_done2)

        events2 = _read_jsonl(tpath)
        st2 = blind.blind_state(events2)
        rev, payloads = blind.reveal_batch(
            self.home, tpath, events2, st2["active"],
            trigger="all_committed", append_batch_fn=_append_batch_jsonl,
        )
        self.assertEqual("blind_reveal_v1", rev["kind"])
        self.assertEqual(["claude", "codex"], rev["revealed_agents"])
        self.assertEqual(2, len(payloads))
        final_events = _read_jsonl(tpath)
        st_final = blind.blind_state(final_events)
        self.assertEqual("revealed", st_final["discussion"]["phase"])
        self.assertIsNone(st_final["active"])
        # Plaintext sealed dir & index cleaned after durable reveal
        self.assertFalse(blind.sealed_submissions_dir(self.home, active["blind_id"]).exists())
        self.assertFalse(blind.sealed_index_path(self.home, active["blind_id"]).exists())

    # 5
    def test_05_discussion_peer_blind_three_agent_group(self):
        tpath = self.home / "threads" / "t3.jsonl"
        events = [
            {"kind": "meta", "id": "t3", "title": "3 AI Blind", "project": str(self.project),
             "participants": ["claude", "codex", "antigravity"]},
            {"kind": "message_v2", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nBàn 3 bên", "owner_intent": "discussion",
             "participants": ["claude", "codex", "antigravity"], "blind_mode": "peer_blind", "owner_action_id": "act-3"},
        ]
        _write_events(tpath, events)
        for idx, agent in enumerate(("claude", "codex", "antigravity"), 1):
            cur = _read_jsonl(tpath)
            ab = blind.active_blind(cur, "discussion")
            _, all_done = blind.seal_submission(
                self.home, tpath, cur, ab, agent,
                {"kind": "message_v2", "from": agent, "text": f"Phân tích {agent}"},
                append_fn=_append_jsonl,
            )
            self.assertEqual(idx == 3, all_done)
        cur = _read_jsonl(tpath)
        rev, payloads = blind.reveal_batch(
            self.home, tpath, cur, blind.active_blind(cur, "discussion"),
            trigger="all_committed", append_batch_fn=_append_batch_jsonl,
        )
        self.assertEqual(["claude", "codex", "antigravity"], rev["revealed_agents"])
        self.assertEqual(3, len(payloads))

    # 6
    def test_06_duplicate_commit_rejected(self):
        tpath = self.home / "threads" / "tdup.jsonl"
        events = [
            {"kind": "meta", "id": "tdup", "title": "Dup", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nTest dup", "owner_intent": "discussion", "blind_mode": "peer_blind"},
        ]
        _write_events(tpath, events)
        ab = blind.active_blind(events, "discussion")
        blind.seal_submission(self.home, tpath, events, ab, "claude", {"kind": "message", "from": "claude", "text": "Lần 1"}, append_fn=_append_jsonl)
        events2 = _read_jsonl(tpath)
        ab2 = blind.active_blind(events2, "discussion")
        with self.assertRaises(blind.BlindDuplicateCommitError):
            blind.seal_submission(self.home, tpath, events2, ab2, "claude", {"kind": "message", "from": "claude", "text": "Lần 2"}, append_fn=_append_jsonl)

    # 7
    def test_07_sealed_filename_is_random_32hex_not_agent_or_thread(self):
        tpath = self.home / "threads" / "tsecret.jsonl"
        events = [
            {"kind": "meta", "id": "tsecret", "title": "Name Check", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nCheck", "owner_intent": "discussion", "blind_mode": "peer_blind"},
        ]
        _write_events(tpath, events)
        ab = blind.active_blind(events, "discussion")
        blind.seal_submission(self.home, tpath, events, ab, "claude", {"kind": "message", "from": "claude", "text": "Hidden"}, append_fn=_append_jsonl)
        files = list(blind.sealed_submissions_dir(self.home, ab["blind_id"]).iterdir())
        self.assertEqual(1, len(files))
        self.assertRegex(files[0].name, r"^[0-9a-f]{32}\.json$")
        self.assertNotIn("claude", files[0].name.lower())
        self.assertNotIn("tsecret", files[0].name.lower())

    # 8
    def test_08_sha256_tamper_detection_fails_closed(self):
        tpath = self.home / "threads" / "ttamper.jsonl"
        events = [
            {"kind": "meta", "id": "ttamper", "title": "Tamper", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nCheck", "owner_intent": "discussion", "blind_mode": "peer_blind"},
        ]
        _write_events(tpath, events)
        for ag in ("claude", "codex"):
            cur = _read_jsonl(tpath)
            blind.seal_submission(
                self.home, tpath, cur, blind.active_blind(cur, "discussion"),
                ag, {"kind": "message", "from": ag, "text": f"Original {ag}"}, append_fn=_append_jsonl,
            )
        cur = _read_jsonl(tpath)
        ab = blind.active_blind(cur, "discussion")
        # Tamper 1 byte in claude's sealed payload
        idx = json.loads(blind.sealed_index_path(self.home, ab["blind_id"]).read_text(encoding="utf-8"))
        spath = blind.sealed_submissions_dir(self.home, ab["blind_id"]) / idx["claude"]["file"]
        rec = json.loads(spath.read_text(encoding="utf-8"))
        rec["event_payload"]["text"] = "TAMPERED BY ATTACKER"
        spath.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")

        before_len = len(_read_jsonl(tpath))
        with self.assertRaises(blind.BlindIntegrityError):
            blind.reveal_batch(self.home, tpath, cur, ab, trigger="all_committed", append_batch_fn=_append_batch_jsonl)
        # Fail-closed: thread JSONL untouched!
        self.assertEqual(before_len, len(_read_jsonl(tpath)))
        self.assertNotIn("TAMPERED BY ATTACKER", tpath.read_text(encoding="utf-8"))

    # 9
    def test_09_missing_sealed_file_or_path_traversal_fails_closed(self):
        tpath = self.home / "threads" / "tmiss.jsonl"
        events = [
            {"kind": "meta", "id": "tmiss", "title": "Missing", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nCheck", "owner_intent": "discussion", "blind_mode": "peer_blind"},
        ]
        _write_events(tpath, events)
        for ag in ("claude", "codex"):
            cur = _read_jsonl(tpath)
            blind.seal_submission(
                self.home, tpath, cur, blind.active_blind(cur, "discussion"),
                ag, {"kind": "message", "from": ag, "text": f"Msg {ag}"}, append_fn=_append_jsonl,
            )
        cur = _read_jsonl(tpath)
        ab = blind.active_blind(cur, "discussion")
        idx_path = blind.sealed_index_path(self.home, ab["blind_id"])
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        idx["codex"]["file"] = "../escape.json"
        idx_path.write_text(json.dumps(idx), encoding="utf-8")
        with self.assertRaises(blind.BlindIntegrityError):
            blind.verify_sealed_integrity(self.home, ab)

    # 10
    def test_10_crash_recovery_after_all_commits_before_reveal(self):
        tpath = self.home / "threads" / "tcrash1.jsonl"
        events = [
            {"kind": "meta", "id": "tcrash1", "title": "Crash1", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nCrash test", "owner_intent": "discussion", "blind_mode": "peer_blind"},
        ]
        _write_events(tpath, events)
        for ag in ("claude", "codex"):
            cur = _read_jsonl(tpath)
            blind.seal_submission(
                self.home, tpath, cur, blind.active_blind(cur, "discussion"),
                ag, {"kind": "message", "from": ag, "text": f"Survived {ag}"}, append_fn=_append_jsonl,
            )
        # Simulate crash before reveal_batch ran
        st_crashed = blind.blind_state(_read_jsonl(tpath))
        self.assertTrue(st_crashed["active"]["ready_to_reveal"])
        self.assertEqual("all_committed", st_crashed["active"]["reveal_trigger"])

        revealed = blind.reconcile_blind_reveal(
            self.home, tpath,
            read_events_fn=lambda: _read_jsonl(tpath),
            append_batch_fn=_append_batch_jsonl,
        )
        self.assertEqual(1, len(revealed))
        # Calling reconcile again is idempotent (0 duplicate reveals)
        again = blind.reconcile_blind_reveal(
            self.home, tpath,
            read_events_fn=lambda: _read_jsonl(tpath),
            append_batch_fn=_append_batch_jsonl,
        )
        self.assertEqual([], again)
        final_events = _read_jsonl(tpath)
        self.assertEqual(1, sum(1 for e in final_events if e.get("kind") == "blind_reveal_v1"))

    # 11
    def test_11_crash_recovery_after_reveal_before_cleanup_is_idempotent(self):
        tpath = self.home / "threads" / "tcrash2.jsonl"
        events = [
            {"kind": "meta", "id": "tcrash2", "title": "Crash2", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nCrash cleanup", "owner_intent": "discussion", "blind_mode": "peer_blind"},
        ]
        _write_events(tpath, events)
        ab = blind.active_blind(events, "discussion")
        bid = ab["blind_id"]
        blind.mark_blind_active(self.home, "sid-c", project=str(self.project), thread="tcrash2", blind_id=bid, agent="claude", scope="discussion")
        for ag in ("claude", "codex"):
            cur = _read_jsonl(tpath)
            blind.seal_submission(
                self.home, tpath, cur, blind.active_blind(cur, "discussion"),
                ag, {"kind": "message", "from": ag, "text": f"Msg {ag}"}, append_fn=_append_jsonl,
            )
        cur = _read_jsonl(tpath)
        blind.reveal_batch(self.home, tpath, cur, blind.active_blind(cur, "discussion"), trigger="all_committed", append_batch_fn=_append_batch_jsonl)
        # Re-plant stale sealed file and active lock to simulate crash right after JSONL write
        blind.mark_blind_active(self.home, "sid-c", project=str(self.project), thread="tcrash2", blind_id=bid, agent="claude", scope="discussion")
        blind.reconcile_blind_reveal(self.home, tpath, read_events_fn=lambda: _read_jsonl(tpath), append_batch_fn=_append_batch_jsonl)
        self.assertIsNone(blind.active_blind_session(self.home, "sid-c"))
        self.assertEqual(1, sum(1 for e in _read_jsonl(tpath) if e.get("kind") == "blind_reveal_v1"))

    # 12
    def test_12_owner_early_reveal_partial_and_empty(self):
        tpath = self.home / "threads" / "tearly.jsonl"
        events = [
            {"kind": "meta", "id": "tearly", "title": "Early", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nEarly reveal", "owner_intent": "discussion", "blind_mode": "peer_blind"},
        ]
        _write_events(tpath, events)
        ab = blind.active_blind(events, "discussion")
        blind.seal_submission(self.home, tpath, events, ab, "claude", {"kind": "message", "from": "claude", "text": "Only Claude"}, append_fn=_append_jsonl)
        cur = _read_jsonl(tpath)
        rev, payloads = blind.reveal_batch(
            self.home, tpath, cur, blind.active_blind(cur, "discussion"),
            trigger="owner_early_reveal", append_batch_fn=_append_batch_jsonl,
        )
        self.assertEqual("owner_early_reveal", rev["trigger"])
        self.assertEqual(["claude"], rev["revealed_agents"])
        self.assertEqual(1, len(payloads))

        # Empty early reveal (0 committed)
        tpath2 = self.home / "threads" / "tearly0.jsonl"
        events0 = [
            {"kind": "meta", "id": "tearly0", "title": "Early0", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nEmpty early", "owner_intent": "discussion", "blind_mode": "peer_blind"},
        ]
        _write_events(tpath2, events0)
        rev0, payloads0 = blind.reveal_batch(
            self.home, tpath2, events0, blind.active_blind(events0, "discussion"),
            trigger="owner_early_reveal", append_batch_fn=_append_batch_jsonl,
        )
        self.assertEqual([], rev0["revealed_agents"])
        self.assertEqual([], payloads0)
        self.assertIsNone(blind.active_blind(_read_jsonl(tpath2)))

    # 13
    def test_13_member_presence_absent_triggers_auto_reveal(self):
        tpath = self.home / "threads" / "tabsent.jsonl"
        events = [
            {"kind": "meta", "id": "tabsent", "title": "Absent", "project": str(self.project),
             "participants": ["claude", "codex", "antigravity"]},
            {"kind": "message_v2", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\n3 AI", "owner_intent": "discussion",
             "participants": ["claude", "codex", "antigravity"], "blind_mode": "peer_blind"},
        ]
        _write_events(tpath, events)
        for ag in ("claude", "codex"):
            cur = _read_jsonl(tpath)
            blind.seal_submission(
                self.home, tpath, cur, blind.active_blind(cur, "discussion"),
                ag, {"kind": "message_v2", "from": ag, "text": f"Opinion {ag}"}, append_fn=_append_jsonl,
            )
        # Mark antigravity absent via member_presence_v2
        _append_jsonl(tpath, {
            "kind": "member_presence_v2", "from": "user", "at": "2026-12-01T18:05:00+07:00",
            "agent": "antigravity", "active": False, "text": "Tạm vắng",
        })
        st = blind.blind_state(_read_jsonl(tpath))
        self.assertTrue(st["active"]["ready_to_reveal"])
        self.assertEqual("member_absent", st["active"]["reveal_trigger"])
        revealed = blind.reconcile_blind_reveal(
            self.home, tpath, read_events_fn=lambda: _read_jsonl(tpath), append_batch_fn=_append_batch_jsonl,
        )
        self.assertEqual(1, len(revealed))
        self.assertEqual("member_absent", revealed[0]["trigger"])
        self.assertEqual(["claude", "codex"], revealed[0]["revealed_agents"])

    # 14
    def test_14_cmd_member_presence_auto_reveals_live(self):
        tpath = self.home / "threads" / "tpres.jsonl"
        events = [
            {"kind": "meta", "id": "tpres", "title": "Pres Live", "project": str(self.project),
             "participants": ["claude", "codex", "antigravity"]},
            {"kind": "message_v2", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nLive presence", "owner_intent": "discussion",
             "participants": ["claude", "codex", "antigravity"], "blind_mode": "peer_blind"},
        ]
        _write_events(tpath, events)
        for ag in ("claude", "antigravity"):
            cur = _read_jsonl(tpath)
            blind.seal_submission(
                self.home, tpath, cur, blind.active_blind(cur, "discussion"),
                ag, {"kind": "message_v2", "from": ag, "text": f"Live {ag}"}, append_fn=_append_jsonl,
            )
        with _patch_home(self.home), redirect_stdout(io.StringIO()):
            core.cmd_member_presence(argparse.Namespace(thread="tpres", by="user", agent="codex", active=False))
        final = _read_jsonl(tpath)
        revs = [e for e in final if e.get("kind") == "blind_reveal_v1"]
        self.assertEqual(1, len(revs))
        self.assertEqual("member_absent", revs[0]["trigger"])
        self.assertEqual(["claude", "antigravity"], revs[0]["revealed_agents"])

    # 15
    def test_15_review_blind_lifecycle_and_cycle2_auto_fresh(self):
        events = [
            {"kind": "meta", "id": "trev", "title": "Blind Review", "project": str(self.project),
             "participants": ["claude", "codex", "antigravity"]},
            {"kind": "decision_v2", "from": "user", "at": "2026-12-01T18:00:00+07:00",
             "text": "Implement X", "assignee": "antigravity",
             "participants": ["claude", "codex", "antigravity"],
             "assignees": ["antigravity"], "reviewers": ["claude", "codex"],
             "review_policy": "iterative_v2", "review_contract": "evidence_v1",
             "blind_mode": "strict_blind", "blind_auto_fresh_cycle": 2, "owner_action_id": "dec-1"},
        ]
        # Before execution finishes: not collecting yet
        self.assertIsNone(blind.active_blind(events, "review"))

        # Cycle 1 execution done -> enters collecting
        events.append({
            "kind": "report_v2", "from": "antigravity", "at": "2026-12-01T18:05:00+07:00",
            "report_type": "execution", "decision_index": 1, "cycle": 1, "status": "done",
            "text": "KẾT QUẢ: Xong\nBẰNG CHỨNG: ok\nCÒN VƯỚNG: không",
        })
        ab1 = blind.active_blind(events, "review")
        self.assertIsNotNone(ab1)
        self.assertEqual("collecting", ab1["phase"])
        self.assertEqual("strict_blind", ab1["blind_mode"])
        self.assertEqual(1, ab1["cycle"])
        self.assertFalse(ab1["fresh_context_recommended"])
        self.assertEqual(["claude", "codex"], ab1["expected_agents"])

        # Cycle 1 reveal with changes_requested -> advances to Cycle 2 execution
        events.append({
            "kind": "blind_reveal_v1", "blind_id": ab1["blind_id"], "scope": "review",
            "origin": ab1["origin"], "cycle": 1, "round": 1, "trigger": "all_committed",
            "revealed_agents": ["claude", "codex"], "commit_digests": {}, "at": "2026-12-01T18:10:00+07:00",
        })
        events.append({
            "kind": "report_v2", "from": "claude", "at": "2026-12-01T18:10:00+07:00",
            "report_type": "review", "decision_index": 1, "cycle": 1, "status": "done", "verdict": "pass",
            "text": "pass",
        })
        events.append({
            "kind": "report_v2", "from": "codex", "at": "2026-12-01T18:10:00+07:00",
            "report_type": "review", "decision_index": 1, "cycle": 1, "status": "done", "verdict": "changes_requested",
            "text": "fix bug",
        })
        # Cycle 2 execution done -> Cycle 2 blind round recommends fresh context (I4)!
        events.append({
            "kind": "report_v2", "from": "antigravity", "at": "2026-12-01T18:15:00+07:00",
            "report_type": "execution", "decision_index": 1, "cycle": 2, "status": "done",
            "text": "Fixed",
        })
        ab2 = blind.active_blind(events, "review")
        self.assertIsNotNone(ab2)
        self.assertEqual(2, ab2["cycle"])
        self.assertTrue(ab2["fresh_context_recommended"])
        self.assertNotEqual(ab1["blind_id"], ab2["blind_id"])

    # 16
    def test_16_disagreement_matrix_review_verdict_mismatch(self):
        dm = blind.build_disagreement_matrix("review", [
            ("claude", "a" * 64, {"verdict": "pass", "text": "KẾT QUẢ: OK\nCÒN VƯỚNG: Không có."}),
            ("antigravity", "b" * 64, {"verdict": "changes_requested", "text": "KẾT QUẢ: Lỗi\nCÒN VƯỚNG: Race condition ở line 42"}),
        ])
        self.assertTrue(dm["has_disagreement"])
        self.assertEqual({"claude": "pass", "antigravity": "changes_requested"}, dm["verdicts"])
        self.assertIn("Lệch phán quyết", dm["summary"])
        self.assertIn("CLAUDE=ĐẠT", dm["summary"])
        self.assertIn("ANTIGRAVITY=CẦN SỬA", dm["summary"])

    # 17
    def test_17_disagreement_matrix_review_same_verdict_one_sided_finding(self):
        dm = blind.build_disagreement_matrix("review", [
            ("claude", "a" * 64, {"verdict": "pass", "text": "KẾT QUẢ: Đạt\nCÒN VƯỚNG: Không có"}),
            ("codex", "b" * 64, {"verdict": "pass", "text": "KẾT QUẢ: Đạt\nCÒN VƯỚNG: Cảnh báo hiệu năng truy vấn lặp O(n^2)"}),
        ])
        self.assertTrue(dm["has_disagreement"])
        self.assertIn("CODEX", dm["summary"])

    # 18
    def test_18_disagreement_matrix_review_unanimous_clean(self):
        dm = blind.build_disagreement_matrix("review", [
            ("claude", "a" * 64, {"verdict": "pass", "text": "KẾT QUẢ: Đạt\nCÒN VƯỚNG: Không có."}),
            ("codex", "b" * 64, {"verdict": "pass", "text": "KẾT QUẢ: Đạt\nCÒN VƯỚNG: None"}),
        ])
        self.assertFalse(dm["has_disagreement"])
        self.assertIn("Đồng thuận phán quyết", dm["summary"])

    # 19
    def test_19_disagreement_matrix_discussion_divergent_and_aligned(self):
        div = blind.build_disagreement_matrix("discussion", [
            ("claude", "a" * 64, {"text": "CHỐT: Chọn phương án SQLite"}),
            ("codex", "b" * 64, {"text": "CHỐT: Giữ nguyên JSONL append-only"}),
        ])
        self.assertTrue(div["has_disagreement"])
        same = blind.build_disagreement_matrix("discussion", [
            ("claude", "a" * 64, {"text": "CHỐT: Giữ nguyên JSONL"}),
            ("codex", "b" * 64, {"text": "CHỐT: Giữ nguyên JSONL"}),
        ])
        self.assertFalse(same["has_disagreement"])

    # 20
    def test_20_anti_rubber_stamp_rejects_empty_or_fluff_blind_pass(self):
        repo = self.root / "repo_i3"
        commit = _make_clean_git_repo(repo)
        artifact = {"type": "git", "path": str(repo.resolve()), "commit": commit, "clean": True}
        executions = {"antigravity": {"status": "done", "artifacts": {"antigravity": artifact}}}
        att = [{"version": 1, "name": "log.txt", "path": "attachments/a.txt", "sha256": "1" * 64, "size": 10, "media_type": "text/plain"}]

        # No independent_verification + fluff TỰ KIỂM -> REJECTED in blind mode
        sub = {"artifacts": {"antigravity": artifact}, "verification_level": "co_lap"}
        fluff_body = "KẾT QUẢ: Đạt\nBẰNG CHỨNG: Nhìn ổn\nCÒN VƯỚNG: Không\nTỰ KIỂM: OK LGTM\nPHẢN VÍ DỤ: Không\nCHƯA CHỨNG MINH: Không"
        with self.assertRaises(ReviewContractError):
            validate_submission(
                sub, agent="claude", role="review", status="done", verdict="pass",
                executions=executions, attachments=att, blind_mode="strict_blind", body=fluff_body,
            )

        # Same submission in blind_mode='off' remains backwards-compatible
        ok_off = validate_submission(
            sub, agent="claude", role="review", status="done", verdict="pass",
            executions=executions, attachments=att, blind_mode="off", body=fluff_body,
        )
        self.assertEqual("co_lap", ok_off["verification_level"])

    # 21
    def test_21_anti_rubber_stamp_accepts_concrete_independent_verification(self):
        repo = self.root / "repo_i3_ok"
        commit = _make_clean_git_repo(repo)
        artifact = {"type": "git", "path": str(repo.resolve()), "commit": commit, "clean": True}
        executions = {"antigravity": {"status": "done", "artifacts": {"antigravity": artifact}}}
        att = [{"version": 1, "name": "log.txt", "path": "attachments/a.txt", "sha256": "1" * 64, "size": 10, "media_type": "text/plain"}]

        sub = {
            "artifacts": {"antigravity": artifact},
            "verification_level": "co_lap",
            "independent_verification": {
                "commands": ["python -B -m unittest discover -s tests"],
                "observed": "Ran 35 tests in 0.4s — OK (exit=0)",
            },
        }
        res = validate_submission(
            sub, agent="claude", role="review", status="done", verdict="pass",
            executions=executions, attachments=att, blind_mode="strict_blind",
        )
        self.assertIn("independent_verification", res)

    # 22
    def test_22_strict_blind_rejects_verbatim_copied_executor_prose(self):
        repo = self.root / "repo_copy"
        commit = _make_clean_git_repo(repo)
        artifact = {"type": "git", "path": str(repo.resolve()), "commit": commit, "clean": True}
        executions = {"antigravity": {"status": "done", "artifacts": {"antigravity": artifact}}}
        att = [{"version": 1, "name": "log.txt", "path": "attachments/a.txt", "sha256": "1" * 64, "size": 10, "media_type": "text/plain"}]
        exec_prose = (
            "Toi da trien khai day du thuat toan xu ly chiet khau luong tinh tong don hang va "
            "kiem tra ky toan bo cac bien so am lan bien so khong trong moi truong gia lap."
        )
        sub = {
            "artifacts": {"antigravity": artifact},
            "verification_level": "co_lap",
            "independent_verification": {"commands": ["pytest -q"], "observed": "5 passed"},
        }
        copied_body = f"KẾT QUẢ: {exec_prose}\nTỰ KIỂM: Ran pytest -q exit=0"
        with self.assertRaises(ReviewContractError):
            validate_submission(
                sub, agent="claude", role="review", status="done", verdict="pass",
                executions=executions, attachments=att, blind_mode="strict_blind",
                body=copied_body, hidden_executor_texts=(exec_prose,),
            )

    # 23
    def test_23_blind_review_rejects_draft_inside_project_workspace(self):
        repo = self.root / "repo_ws"
        commit = _make_clean_git_repo(repo)
        artifact = {"type": "git", "path": str(repo.resolve()), "commit": commit, "clean": True}
        executions = {"antigravity": {"status": "done", "artifacts": {"antigravity": artifact}}}
        att = [{"version": 1, "name": "log.txt", "path": "attachments/a.txt", "sha256": "1" * 64, "size": 10, "media_type": "text/plain"}]
        sub = {
            "artifacts": {"antigravity": artifact},
            "verification_level": "co_lap",
            "independent_verification": {"commands": ["pytest"], "observed": "1 passed"},
        }
        # Placing draft inside project workspace MUST fail
        with self.assertRaises(ReviewContractError):
            validate_submission(
                sub, agent="claude", role="review", status="done", verdict="pass",
                executions=executions, attachments=att, blind_mode="peer_blind",
                project_root=str(repo), report_file_path=str(repo / "review-draft.txt"),
            )
        # Placing draft inside TRAODOI_HOME/sealed_drafts passes
        safe_draft = blind.sealed_draft_file(self.home, "a" * 16, "claude", "review")
        ok = validate_submission(
            sub, agent="claude", role="review", status="done", verdict="pass",
            executions=executions, attachments=att, blind_mode="peer_blind",
            project_root=str(repo), report_file_path=str(safe_draft),
        )
        self.assertEqual("co_lap", ok["verification_level"])

    # 24
    def test_24_owner_actions_prepare_execute_blind_and_option_a_omission(self):
        with _patch_home(self.home):
            owner = OwnerActions(core)
            # blind_mode='off' omits blind keys completely (Option A)
            req_off = owner.prepare(str(self.project), None, "new", body="Thảo luận thường", discussion=True, blind_mode="off")
            self.assertNotIn("blind_mode", req_off["payload"])
            ans_off = owner.execute(req_off, confirmation=req_off["confirmation"])
            self.assertEqual("saved", ans_off["status"])
            ev_off = core._read_events(req_off["thread"])
            self.assertTrue(all("blind_mode" not in e for e in ev_off))

            # blind_mode='peer_blind' stamps ONLY on user discussion message, NEVER on meta
            req_b = owner.prepare(str(self.project), None, "new", body="Thảo luận mù", discussion=True, blind_mode="peer_blind")
            self.assertEqual("peer_blind", req_b["payload"]["blind_mode"])
            ans_b = owner.execute(req_b, confirmation=req_b["confirmation"])
            self.assertEqual("saved", ans_b["status"])
            ev_b = core._read_events(req_b["thread"])
            self.assertNotIn("blind_mode", ev_b[0])  # meta clean
            self.assertEqual("peer_blind", ev_b[1]["blind_mode"])

            # Owner early reveal via OwnerActions
            req_early = owner.prepare(str(self.project), req_b["thread"], "blind_reveal_early")
            self.assertTrue(req_early["requires_confirmation"])
            ans_early = owner.execute(req_early, confirmation=req_early["confirmation"])
            self.assertEqual("saved", ans_early["status"])
            self.assertIsNone(blind.active_blind(core._read_events(req_b["thread"])))

    # 25
    def test_25_close_thread_cancels_collecting_blind_round(self):
        events = [
            {"kind": "meta", "id": "tclose", "title": "Close", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nClose me", "owner_intent": "discussion", "blind_mode": "peer_blind"},
            {"kind": "meta_update", "at": "2026-12-01T18:05:00+07:00", "status": "closed"},
        ]
        st = blind.blind_state(events)
        self.assertEqual("cancelled", st["discussion"]["phase"])
        self.assertIsNone(st["active"])

    # 26
    def test_26_reply_status_and_iterative_pending_prevent_double_prompt_after_commit(self):
        tpath = self.home / "threads" / "tprompt.jsonl"
        events = [
            {"kind": "meta", "id": "tprompt", "title": "Prompt", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nPrompt test", "owner_intent": "discussion", "reply_protocol": 2, "blind_mode": "peer_blind"},
        ]
        _write_events(tpath, events)
        st_before = core.fold(events)
        self.assertTrue(core.reply_status(st_before, "claude")["user_reply_due"])
        self.assertTrue(core.reply_status(st_before, "codex")["user_reply_due"])

        blind.seal_submission(self.home, tpath, events, st_before["blind"]["active"], "claude", {"kind": "message", "from": "claude", "text": "A"}, append_fn=_append_jsonl)
        st_after = core.fold(_read_jsonl(tpath))
        self.assertFalse(core.reply_status(st_after, "claude")["user_reply_due"])
        self.assertTrue(core.reply_status(st_after, "codex")["user_reply_due"])

        # Same check for iterative_pending in blind review
        rev_events = [
            {"kind": "meta", "id": "trp", "title": "RP", "project": str(self.project),
             "participants": ["claude", "codex", "antigravity"]},
            {"kind": "decision_v2", "from": "user", "at": "2026-12-01T18:00:00+07:00",
             "text": "Do Y", "assignee": "antigravity",
             "participants": ["claude", "codex", "antigravity"],
             "assignees": ["antigravity"], "reviewers": ["claude", "codex"],
             "review_policy": "iterative_v2", "review_contract": "evidence_v1", "blind_mode": "peer_blind"},
            {"kind": "report_v2", "from": "antigravity", "at": "2026-12-01T18:01:00+07:00",
             "report_type": "execution", "decision_index": 1, "cycle": 1, "status": "done", "text": "Done"},
        ]
        tpath2 = self.home / "threads" / "trp.jsonl"
        _write_events(tpath2, rev_events)
        self.assertEqual("review", iterative_pending(rev_events, "claude")["role"])
        self.assertEqual("review", iterative_pending(rev_events, "codex")["role"])
        blind.seal_submission(self.home, tpath2, rev_events, blind.active_blind(rev_events, "review"), "claude",
                              {"kind": "report_v2", "from": "claude", "report_type": "review", "decision_index": 1, "cycle": 1, "status": "done", "verdict": "pass", "text": "ok"},
                              append_fn=_append_jsonl)
        rev_events2 = _read_jsonl(tpath2)
        self.assertIsNone(iterative_pending(rev_events2, "claude"))
        self.assertEqual("review", iterative_pending(rev_events2, "codex")["role"])

    # 27
    def test_27_cmd_post_forbids_agree_during_collecting_blind_discussion(self):
        with _patch_home(self.home):
            paths = RuntimePaths(self.home)
            owner = OwnerActions(core)
            req = owner.prepare(str(self.project), None, "new", body="Soi phương án", discussion=True, blind_mode="peer_blind")
            owner.execute(req, confirmation=req["confirmation"])
            tid = req["thread"]
            touch_app(paths, str(self.project), tid, pid=os.getpid())
            bind_session(paths, "claude", str(self.project), "sid-claude-1")
            agree_body = "CHỐT: A\nBẰNG CHỨNG: B\nĐÃ LOẠI: C\nCHƯA CHẮC: D\nCHỦ DỰ ÁN CẦN LÀM: E"
            with self.assertRaises(SystemExit) as cm:
                core.cmd_post(argparse.Namespace(
                    thread=tid, sender="claude", agree=True, text=agree_body,
                    file=None, reply_through=1, session="sid-claude-1", discussion=False,
                ))
            self.assertIn("Rà Mù", str(cm.exception))

    # 28
    def test_28_runtime_files_and_antigravity_hooks_json_template(self):
        self.assertIn("traodoi_blind.py", installer.RUNTIME_FILES)
        cmd = installer.CommandSpec(
            executable=Path(sys.executable),
            prefix_args=(str(ROOT / "traodoi.py"),),
            home=self.home,
        )
        files = installer.antigravity_plugin_files(cmd, project=self.project, include_sidecar=False)
        hj = json.loads(files["hooks.json"].decode("utf-8"))
        traodoi_hooks = hj["traodoi"]
        self.assertIn("PreToolUse", traodoi_hooks)
        pretool_group = traodoi_hooks["PreToolUse"][0]
        self.assertIn("matcher", pretool_group)
        self.assertIn("hooks", pretool_group)
        self.assertEqual(5, pretool_group["hooks"][0]["timeout"])
        matcher_re = re.compile(pretool_group["matcher"])
        for tool in ("view_file", "grep_search", "list_directory", "run_command", "shell_exec"):
            self.assertIsNotNone(matcher_re.search(tool))
        # Verify inspect_antigravity_plugin_dir recognizes ownership cleanly
        pdir = self.root / "plugin_check"
        pdir.mkdir()
        (pdir / "plugin.json").write_bytes(files["plugin.json"])
        (pdir / "hooks.json").write_bytes(files["hooks.json"])
        info = installer.inspect_antigravity_plugin_dir(pdir)
        self.assertTrue(info["owned"], info)

    # 29
    def test_29_chot_ux_fix_disabled_paste_emits_clear_message(self):
        import tkinter as tk
        from traodoi_attachment_ui import AttachmentControls
        self.assertFalse(core.work_item_controls(None)["decide"])
        self.assertFalse(core.work_item_controls(None, pending_new=True)["decide"])
        errors = []
        root = tk.Tk()
        try:
            root.withdraw()
            txt = tk.Text(root)
            msg = "Chưa có Việc nào đang mở — hãy bấm GỬI ở tab Thảo luận để tạo Việc mới trước khi CHỐT"
            ctrl = AttachmentControls(root, txt, str(self.home), on_error=errors.append, disabled_paste_message=msg)
            ctrl.set_enabled(False)
            res = ctrl.paste()
            self.assertEqual("break", res)
            self.assertEqual([msg], errors)
        finally:
            root.destroy()

    # 30
    def test_30_strict_blind_package_never_includes_executor_prose(self):
        repo = self.root / "repo_pkg"
        commit = _make_clean_git_repo(repo, "calc.py", "def add(a, b):\n    return a + b\n")
        exec_canary = "EXECUTOR_SELF_PRAISE_CANARY_8842_EVERYTHING_IS_PERFECT"
        dec = {"text": "CHỐT gốc: tính tổng đúng"}
        execs = {
            "antigravity": {
                "text": exec_canary,
                "artifacts": {"antigravity": {"type": "git", "path": str(repo.resolve()), "commit": commit, "clean": True}},
            }
        }
        pkg = blind.render_strict_blind_package(dec, execs)
        self.assertNotIn(exec_canary, pkg)
        self.assertIn(commit, pkg)
        self.assertIn("calc.py", pkg)

    # 31
    def test_31_end_to_end_cli_blind_discussion_and_strict_blind_review(self):
        repo = self.root / "repo_e2e"
        commit = _make_clean_git_repo(repo, "mod.py", "def val():\n    return 42\n")
        ev_log = self.root / "verify.log"
        ev_log.write_text("python -B -m unittest: Ran 1 test OK\n", encoding="utf-8")

        with _patch_home(self.home):
            paths = RuntimePaths(self.home)
            owner = OwnerActions(core)
            req = owner.prepare(str(self.project), None, "new", body="Bắt đầu việc", discussion=True, blind_mode="peer_blind")
            owner.execute(req, confirmation=req["confirmation"])
            tid = req["thread"]
            touch_app(paths, str(self.project), tid, pid=os.getpid())
            bind_session(paths, "claude", str(self.project), "sid-cl")
            bind_session(paths, "codex", str(self.project), "sid-cx")

            # Both join & commit sealed discussion
            out_cl = io.StringIO()
            with redirect_stdout(out_cl):
                core.cmd_join(argparse.Namespace(agent="claude", project=str(self.project), session="sid-cl", bind=False))
            self.assertIn("🔒 RÀ MÙ (peer_blind", out_cl.getvalue())
            self.assertIsNotNone(blind.active_blind_session(self.home, "sid-cl"))

            with redirect_stdout(io.StringIO()):
                core.cmd_post(argparse.Namespace(thread=tid, sender="claude", agree=False, text="Claude blind disc", file=None, reply_through=1, session="sid-cl", discussion=False))
                core.cmd_post(argparse.Namespace(thread=tid, sender="codex", agree=False, text="Codex blind disc", file=None, reply_through=1, session="sid-cx", discussion=False))
            # Reveal happened automatically & cleared active lock
            self.assertIsNone(blind.active_blind_session(self.home, "sid-cl"))

            # Now owner issues strict_blind CHỐT assigned to codex -> claude reviews
            dec_req = owner.prepare(
                str(self.project), tid, "decision", body="Kiểm tra hàm val()",
                plan="Codex", assignee="Codex", blind_mode="strict_blind", blind_auto_fresh_cycle=2,
            )
            dec_ans = owner.execute(dec_req, confirmation=dec_req["confirmation"])
            self.assertEqual("saved", dec_ans["status"])
            st = core.fold(core._read_events(tid))
            dec_idx = len(st["messages"])

            # Codex submits execution done with convincing prose
            exec_sub = self.root / "exec.json"
            exec_sub.write_text(json.dumps({
                "artifacts": {"codex": {"type": "git", "path": str(repo.resolve()), "commit": commit, "clean": True}},
                "verification_level": "co_lap",
            }), encoding="utf-8")
            exec_body = "KẾT QUẢ: EXEC_PROSE_SECRET_7733 hoàn hảo\nBẰNG CHỨNG: ok\nCÒN VƯỚNG: không"
            with redirect_stdout(io.StringIO()):
                core.cmd_report(argparse.Namespace(
                    thread=tid, sender="codex", decision_index=dec_idx, status="done",
                    review=False, cycle=1, verdict=None, text=exec_body, file=None,
                    submission_file=str(exec_sub), check_only=False,
                ))

            # Claude joins -> strict_blind hides EXEC_PROSE_SECRET_7733!
            rev_join = io.StringIO()
            with redirect_stdout(rev_join):
                core.cmd_join(argparse.Namespace(agent="claude", project=str(self.project), session="sid-cl", bind=False))
            rev_txt = rev_join.getvalue()
            self.assertIn("TRAODOI_BLIND_MODE=strict_blind", rev_txt)
            self.assertIn(commit, rev_txt)
            self.assertNotIn("EXEC_PROSE_SECRET_7733", rev_txt)

            # Claude submits blind review PASS with concrete independent verification
            rev_draft = blind.sealed_draft_file(self.home, blind.active_blind(core._read_events(tid), "review")["blind_id"], "claude", "rev")
            rev_sub = Path(str(rev_draft) + ".json")
            rev_sub.write_text(json.dumps({
                "artifacts": {"codex": {"type": "git", "path": str(repo.resolve()), "commit": commit, "clean": True}},
                "verification_level": "co_lap",
                "attach": [str(ev_log)],
                "independent_verification": {"commands": ["python -B -c \"import mod; assert mod.val()==42\""], "observed": "exit=0"},
            }), encoding="utf-8")
            rev_body = (
                "KẾT QUẢ: Đạt.\nBẰNG CHỨNG: Đính kèm verify.log.\nCÒN VƯỚNG: Không có.\n"
                "TỰ KIỂM: Chạy python -B -c 'import mod; assert mod.val()==42' trả exit=0 trên commit " + commit + ".\n"
                "PHẢN VÍ DỤ: Không có dữ liệu cũ.\nCHƯA CHỨNG MINH: Không ngoài phạm vi."
            )
            rev_draft.write_text(rev_body, encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                core.cmd_report(argparse.Namespace(
                    thread=tid, sender="claude", decision_index=dec_idx, status="done",
                    review=True, cycle=1, verdict="pass", text=None, file=str(rev_draft),
                    submission_file=str(rev_sub), check_only=False,
                ))
            final_ev = core._read_events(tid)
            self.assertEqual(2, sum(1 for e in final_ev if e.get("kind") == "blind_reveal_v1"))
            self.assertEqual("complete", iterative_state(final_ev)["phase"])


class Gate2ZeroLeakAuditTests(unittest.TestCase):
    """Gate 2: Byte-by-byte zero-leak verification across JSONL, Tk GUI, and Telegram FakeAPI."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / "threads").mkdir()
        self.project = self.root / "proj_zl"
        self.project.mkdir()

    def test_32_zero_leak_jsonl_gui_and_telegram_during_collecting_and_clean_reveal(self):
        import tkinter as tk
        from traodoi_conversation import ConversationView
        import traodoi_view_ui as view_ui

        canary_claude = "SECRET_CANARY_CLAUDE_TEXT_998123"
        canary_verdict = "SECRET_CANARY_CODEX_FINDING_445566"

        with _patch_home(self.home):
            paths = RuntimePaths(self.home)
            owner = OwnerActions(core)
            req = owner.prepare(str(self.project), None, "new", body="Đợt rà mù zero-leak", discussion=True, blind_mode="peer_blind")
            owner.execute(req, confirmation=req["confirmation"])
            tid = req["thread"]
            touch_app(paths, str(self.project), tid, pid=os.getpid())
            bind_session(paths, "claude", str(self.project), "sid-zl-cl")
            bind_session(paths, "codex", str(self.project), "sid-zl-cx")

            # Setup Telegram controller + FakeAPI mirroring this project
            from traodoi_bridge import canonical_project
            from traodoi_telegram import project_key
            store = TelegramStore(self.home)
            store.write("settings", {
                "enabled": True, "bot_id": 1001, "owner_user_id": 777, "chat_id": 777,
                "projects": [str(self.project)],
            })
            store.write("view-" + project_key(str(self.project)), {
                "project": canonical_project(self.project), "thread": tid, "instance_id": "gui-1",
                "selection": "sel-1", "at": 10**12,
            })
            api = FakeTelegramAPI()
            tg = TelegramController(core, store, api)
            clock = [10**12]

            def drain():
                tg.now = clock[0]
                while tg.flush_outbox(now=clock[0]):
                    clock[0] += 2
                    tg.now = clock[0]

            tg.now = clock[0]
            # Prime mirror checkpoint at thread start
            tg._mirror()
            drain()
            api.sent.clear()

            # Claude commits sealed (collecting phase: 1/2 committed, codex still pending)
            with redirect_stdout(io.StringIO()):
                core.cmd_post(argparse.Namespace(
                    thread=tid, sender="claude", agree=False, text=canary_claude,
                    file=None, reply_through=1, session="sid-zl-cl", discussion=False,
                ))

            # 1) Byte-by-byte JSONL check: ZERO occurrences of canary_claude!
            raw_jsonl = (self.home / "threads" / f"{tid}.jsonl").read_text(encoding="utf-8")
            self.assertEqual(0, raw_jsonl.count(canary_claude))
            self.assertIn('"blind_commit_v1"', raw_jsonl)

            # 2) Real Tk GUI ConversationView render check: ZERO occurrences of canary_claude!
            tk_root = tk.Tk()
            try:
                tk_root.withdraw()
                txt = tk.Text(tk_root)
                fonts = {
                    "read": ("Segoe UI", 11), "read_bold": ("Segoe UI", 11, "bold"),
                    "head": ("Segoe UI", 12, "bold"), "meta": ("Segoe UI", 9),
                    "mono": ("Consolas", 10),
                }
                conv = ConversationView(txt, fonts, view_ui._PALETTES["light"], copy=lambda _v: None)
                st_collecting = core.fold(core._read_events(tid))
                conv.render(tid, ["Header"], st_collecting["timeline"], [])
                gui_rendered = txt.get("1.0", "end")
                self.assertEqual(0, gui_rendered.count(canary_claude))
                self.assertIn("đã nộp kín", gui_rendered)
            finally:
                tk_root.destroy()

            # 3) Telegram FakeAPI mirror check: ZERO occurrences of canary_claude!
            tg._mirrored_signature = None
            tg._mirror()
            drain()
            tg_texts_collecting = "\n".join(m["parameters"].get("text", "") for m in api.sent)
            self.assertEqual(0, tg_texts_collecting.count(canary_claude))
            self.assertIn("🔒 Claude đã nộp kín (1/2)", tg_texts_collecting)

            # Now Codex submits -> simultaneous reveal!
            api.sent.clear()
            with redirect_stdout(io.StringIO()):
                core.cmd_post(argparse.Namespace(
                    thread=tid, sender="codex", agree=False, text=canary_verdict,
                    file=None, reply_through=1, session="sid-zl-cx", discussion=False,
                ))
            raw_after = (self.home / "threads" / f"{tid}.jsonl").read_text(encoding="utf-8")
            self.assertIn('"blind_reveal_v1"', raw_after)
            self.assertIn(canary_claude, raw_after)
            self.assertIn(canary_verdict, raw_after)

            tg._mirrored_signature = None
            tg._mirror()
            drain()
            tg_texts_after = "\n".join(m["parameters"].get("text", "") for m in api.sent)
            self.assertIn("🔓 ĐÃ MỞ NIÊM PHONG ĐỒNG LOẠT", tg_texts_after)
            self.assertIn(canary_claude, tg_texts_after)
            self.assertIn(canary_verdict, tg_texts_after)

    def test_33_telegram_blind_mode_and_early_reveal_callbacks(self):
        with _patch_home(self.home):
            owner = OwnerActions(core)
            req = owner.prepare(str(self.project), None, "new", body="TG blind cb", discussion=True, blind_mode="peer_blind")
            owner.execute(req, confirmation=req["confirmation"])
            tid = req["thread"]

            from traodoi_bridge import canonical_project
            from traodoi_telegram import project_key
            store = TelegramStore(self.home)
            store.write("settings", {
                "enabled": True, "bot_id": 1002, "owner_user_id": 888, "chat_id": 888,
                "projects": [str(self.project)],
            })
            view_key = "view-" + project_key(str(self.project))
            ctx = {"project": canonical_project(self.project), "thread": tid, "instance_id": "gui-2", "selection": "sel-2"}
            store.write(view_key, {**ctx, "at": 10**12})

            api = FakeTelegramAPI()
            tg = TelegramController(core, store, api)
            clock = [10**12]
            upd_seq = [100]

            def drain():
                tg.now = clock[0]
                while tg.flush_outbox(now=clock[0]):
                    clock[0] += 2
                    tg.now = clock[0]
                    store.write(view_key, {**ctx, "at": clock[0]})

            def buttons_by_label(sent_list):
                found = {}
                for m in sent_list:
                    for row in (m["parameters"].get("reply_markup", {}).get("inline_keyboard") or []):
                        for btn in row:
                            found[btn["text"]] = btn.get("callback_data")
                return found

            def click(cb_data):
                upd_seq[0] += 1
                store.write(view_key, {**ctx, "at": clock[0]})
                tg.handle_update({
                    "update_id": upd_seq[0],
                    "callback_query": {
                        "id": f"cb-{upd_seq[0]}",
                        "from": {"id": 888, "is_bot": False},
                        "message": {"chat": {"id": 888, "type": "private"}},
                        "data": cb_data,
                    },
                }, now=clock[0])
                drain()

            tg.now = clock[0]
            store.write("session", {"context": ctx, "intent_revision": 1, "draft": {"kind": "discussion", "context": ctx, "parts": ["Bàn kín"], "attachments": []}})

            # Draft preview includes Rà mù + Đổi rà mù button
            tg._draft_preview()
            drain()
            all_sent = "\n".join(m["parameters"].get("text", "") for m in api.sent)
            self.assertIn("Rà mù: Tắt", all_sent)
            btns = buttons_by_label(api.sent)
            self.assertIn("Đổi rà mù", btns)

            # Click "Đổi rà mù" -> pick "Ẩn nhau" -> preview updates!
            api.sent.clear()
            click(btns["Đổi rà mù"])
            mode_btns = buttons_by_label(api.sent)
            self.assertIn("Ẩn nhau", mode_btns)
            api.sent.clear()
            click(mode_btns["Ẩn nhau"])
            updated_text = "\n".join(m["parameters"].get("text", "") for m in api.sent)
            self.assertIn("Rà mù: Ẩn nhau", updated_text)
            self.assertEqual("peer_blind", store.read("session")["draft"]["blind_mode"])

            # Config menu includes Mở niêm phong sớm while collecting -> click -> confirm -> owner job executes!
            api.sent.clear()
            tg._config()
            drain()
            cfg_btns = buttons_by_label(api.sent)
            self.assertIn("Mở niêm phong sớm", cfg_btns)
            api.sent.clear()
            click(cfg_btns["Mở niêm phong sớm"])
            confirm_btns = buttons_by_label(api.sent)
            self.assertIn("Xác nhận mở sớm", confirm_btns)
            api.sent.clear()
            click(confirm_btns["Xác nhận mở sớm"])
            # Execute the queued owner job as desktop worker does
            jobs = [p for p in store.directory.glob("job-*.json")]
            self.assertTrue(jobs)
            job = json.loads(jobs[0].read_text(encoding="utf-8"))
            self.assertEqual("owner", job["op"])
            ans = owner.execute(job["payload"]["request"], confirmation=job["payload"]["confirmation"])
            self.assertEqual("saved", ans["status"])
            self.assertIsNone(blind.active_blind(core._read_events(tid)))


class Gate3HardIsolationPreToolUseTests(unittest.TestCase):
    """Gate 3: Real CLI PreToolUse hook isolation for Claude & Antigravity."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / "threads").mkdir()
        (self.home / "sealed_submissions" / ("a" * 16)).mkdir(parents=True)
        (self.home / "sealed_index").mkdir()
        (self.home / "audit_replies").mkdir()
        (self.home / "antigravity_drafts").mkdir()
        self.project = self.root / "proj_iso"
        self.project.mkdir()
        (self.project / "main.py").write_text("print('ok')\n", encoding="utf-8")

        self.tid = "t-iso-1"
        self.bid = "a" * 16
        self.tpath = self.home / "threads" / f"{self.tid}.jsonl"
        _write_events(self.tpath, [
            {"kind": "meta", "id": self.tid, "title": "Iso", "project": str(self.project)},
            {"kind": "message", "from": "user", "at": "2026-12-01T18:00:00+07:00", "round": 1,
             "text": "[THẢO LUẬN]\nIso", "owner_intent": "discussion", "blind_mode": "peer_blind"},
        ])
        (self.home / "sealed_submissions" / self.bid / ("b" * 32 + ".json")).write_text("{}", encoding="utf-8")
        (self.home / "sealed_index" / f"{self.bid}.json").write_text("{}", encoding="utf-8")
        (self.home / "audit_replies" / "peer.txt").write_text("secret", encoding="utf-8")
        (self.home / "antigravity_drafts" / "peer-reply.txt").write_text("secret", encoding="utf-8")

    def _run_hook(self, subcmd: str, payload: dict) -> dict:
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "traodoi.py"), "--home", str(self.home), subcmd],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True, text=True, encoding="utf-8", timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(0, proc.returncode, f"stderr={proc.stderr!r} stdout={proc.stdout!r}")
        return json.loads(proc.stdout) if proc.stdout.strip() else {}

    def test_34_claude_pretooluse_denies_all_protected_paths_then_allows_after_reveal(self):
        sid = "claude-sid-iso-1"
        blind.mark_blind_active(
            self.home, sid, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="discussion",
        )
        blocked_cases = [
            ("Read", {"file_path": str(self.tpath)}),
            ("Read", {"file_path": str(self.home / "sealed_submissions" / self.bid / ("b" * 32 + ".json"))}),
            ("Read", {"file_path": str(self.home / "sealed_index" / f"{self.bid}.json")}),
            ("Read", {"file_path": str(self.home / "audit_replies" / "peer.txt")}),
            ("Read", {"file_path": str(self.home / "antigravity_drafts" / "peer-reply.txt")}),
            ("Bash", {"command": f'cat "{self.tpath}"'}),
            ("Bash", {"command": f'python -c "open(r\'{self.home}\\sealed_submissions\\{self.bid}\\x\')"'}),
            ("Bash", {"command": f'python traodoi.py --home "{self.home}" show {self.tid}'}),
            ("Grep", {"path": str(self.home / "threads"), "pattern": "secret"}),
        ]
        for tool_name, tool_input in blocked_cases:
            with self.subTest(tool=tool_name, tool_input=tool_input):
                out = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse",
                    "cwd": str(self.project),
                    "session_id": sid,
                    "tool_name": tool_name,
                    "tool_input": tool_input,
                })
                hso = out.get("hookSpecificOutput") or {}
                self.assertEqual("deny", hso.get("permissionDecision"), out)
                self.assertIn("TRAODOI_BLIND_ISOLATION", hso.get("permissionDecisionReason", ""))

        # Subagent sharing session_id MUST ALSO be denied!
        sub_out = self._run_hook("hook", {
            "hook_event_name": "PreToolUse",
            "cwd": str(self.project),
            "session_id": sid,
            "agent_id": "subagent-99",
            "tool_name": "Read",
            "tool_input": {"file_path": str(self.tpath)},
        })
        self.assertEqual("deny", (sub_out.get("hookSpecificOutput") or {}).get("permissionDecision"))

        # Normal workspace file read MUST be allowed during blind_active!
        ok_ws = self._run_hook("hook", {
            "hook_event_name": "PreToolUse",
            "cwd": str(self.project),
            "session_id": sid,
            "tool_name": "Read",
            "tool_input": {"file_path": str(self.project / "main.py")},
        })
        self.assertNotEqual("deny", (ok_ws.get("hookSpecificOutput") or {}).get("permissionDecision"))

        # Immediately after blind_reveal_v1 is recorded -> 100% ALLOWED!
        _append_jsonl(self.tpath, {
            "kind": "blind_reveal_v1", "blind_id": self.bid, "scope": "discussion",
            "origin": {"kind": "discussion", "owner_index": 1, "owner_action_id": ""},
            "cycle": 1, "round": 1, "trigger": "all_committed",
            "revealed_agents": ["claude", "codex"], "commit_digests": {}, "at": "2026-12-01T18:10:00+07:00",
        })
        for tool_name, tool_input in blocked_cases[:5]:
            after = self._run_hook("hook", {
                "hook_event_name": "PreToolUse",
                "cwd": str(self.project),
                "session_id": sid,
                "tool_name": tool_name,
                "tool_input": tool_input,
            })
            self.assertNotEqual("deny", (after.get("hookSpecificOutput") or {}).get("permissionDecision"), after)

    def test_35_antigravity_pretooluse_denies_all_protected_paths_then_allows_after_reveal(self):
        sid = "agy-conv-iso-1"
        blind.mark_blind_active(
            self.home, sid, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="review",
        )
        # Real Antigravity language_server.exe PreToolUse contract (toolCall.name / toolCall.args)
        real_blocked_cases = [
            ("view_file", {"AbsolutePath": str(self.tpath)}),
            ("view_file", {"Path": str(self.home / "sealed_submissions" / self.bid / ("b" * 32 + ".json"))}),
            ("view_file", {"TargetFile": str(self.home / "sealed_index" / f"{self.bid}.json")}),
            ("view_file", {"AbsolutePath": str(self.home / "audit_replies" / "peer.txt")}),
            ("view_file", {"AbsolutePath": str(self.home / "attachments" / ("e" * 32 + ".log"))}),
            ("grep_search", {"SearchPath": str(self.home / "threads"), "Query": "secret"}),
            ("grep_search", {"SearchPath": str(self.home), "Query": "secret"}),
            ("list_directory", {"DirectoryPath": str(self.home)}),
            ("run_command", {"CommandLine": f'Get-Content "{self.tpath}"', "Cwd": str(self.project)}),
            ("shell_exec", {"CommandLine": f'dir "{self.home}\\sealed_submissions"'}),
        ]
        for idx, (tool_name, args) in enumerate(real_blocked_cases, 1):
            with self.subTest(contract="toolCall", tool=tool_name, args=args):
                out = self._run_hook("agy-hook", {
                    "hookEventName": "PreToolUse",
                    "conversationId": sid,
                    "workspacePaths": [str(self.project)],
                    "cwd": str(self.project),
                    "modelName": "auto",
                    "stepIdx": idx,
                    "toolCall": {"id": f"toolu_{idx:02d}", "name": tool_name, "args": args},
                })
                self.assertEqual("deny", out.get("decision"), out)
                self.assertIn("TRAODOI_BLIND_ISOLATION", out.get("reason", ""))

        # Backward-compatible flat shape remains denied as well
        flat_out = self._run_hook("agy-hook", {
            "hookEventName": "PreToolUse",
            "conversationId": sid,
            "cwd": str(self.project),
            "toolName": "read_file",
            "toolInput": {"Path": str(self.tpath)},
        })
        self.assertEqual("deny", flat_out.get("decision"), flat_out)

        # Verify install.py emits grouped PreToolUse schema matching Antigravity contract
        cmd_spec = installer.CommandSpec(
            executable=Path(sys.executable),
            prefix_args=(str(ROOT / "traodoi.py"),),
            home=self.home,
        )
        plugin_files = installer.antigravity_plugin_files(cmd_spec, project=self.project, include_sidecar=False)
        hooks_doc = json.loads(plugin_files["hooks.json"].decode("utf-8"))["traodoi"]
        pretool_groups = hooks_doc["PreToolUse"]
        self.assertIsInstance(pretool_groups, list)
        self.assertEqual(1, len(pretool_groups))
        group = pretool_groups[0]
        self.assertIn("matcher", group)
        self.assertIn("hooks", group)
        self.assertIsInstance(group["hooks"], list)
        matcher_re = re.compile(group["matcher"])
        for real_tool in (
            "view_file", "view_file_outline", "view_code_item", "view_content_chunk",
            "grep_search", "list_directory", "find", "code_search", "read_terminal",
            "run_command", "shell_exec",
        ):
            self.assertIsNotNone(matcher_re.search(real_tool), f"matcher missed {real_tool}")

        # Child subagent inherits parent's blind isolation
        child_out = self._run_hook("agy-hook", {
            "hookEventName": "PreToolUse",
            "conversationId": "agy-child-99",
            "parentConversationId": sid,
            "cwd": str(self.project),
            "toolCall": {"id": "toolu_child", "name": "view_file", "args": {"AbsolutePath": str(self.tpath)}},
        })
        self.assertEqual("deny", child_out.get("decision"), child_out)

        # Normal workspace file read allowed with explicit required schema field decision='allow'
        ws_out = self._run_hook("agy-hook", {
            "hookEventName": "PreToolUse",
            "conversationId": sid,
            "cwd": str(self.project),
            "toolCall": {"id": "toolu_ws", "name": "view_file", "args": {"AbsolutePath": str(self.project / "main.py")}},
        })
        self.assertEqual({"decision": "allow"}, ws_out)

        # After blind_reveal_v1 -> 100% ALLOWED with decision='allow'!
        _append_jsonl(self.tpath, {
            "kind": "blind_reveal_v1", "blind_id": self.bid, "scope": "review",
            "origin": {"kind": "review", "owner_index": 1, "owner_action_id": ""},
            "cycle": 1, "round": 1, "trigger": "all_committed",
            "revealed_agents": ["antigravity"], "commit_digests": {}, "at": "2026-12-01T18:10:00+07:00",
        })
        for idx, (tool_name, args) in enumerate(real_blocked_cases, 1):
            after = self._run_hook("agy-hook", {
                "hookEventName": "PreToolUse",
                "conversationId": sid,
                "cwd": str(self.project),
                "toolCall": {"id": f"toolu_after_{idx}", "name": tool_name, "args": args},
            })
            self.assertEqual({"decision": "allow"}, after, after)

    def test_36_claude_pretooluse_blocks_recursive_home_search_extended_paths_attachments_and_allows_diag(self):
        sid = "claude-c04-c14"
        blind.mark_blind_active(
            self.home, sid, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
        )
        deny_cases = [
            ("Grep", {"pattern": "CANARY", "path": str(self.home), "output_mode": "content"}),
            ("Grep", {"pattern": "CANARY", "path": str(self.home.parent)}),
            ("Bash", {"command": f'grep -rn CANARY "{self.home}"'}),
            ("PowerShell", {"command": f"Get-ChildItem -Recurse '{self.home}' | Select-String CANARY"}),
            ("mcp__Desktop_Commander__start_search", {"path": str(self.home), "pattern": "CANARY"}),
            ("Read", {"file_path": "\\\\?\\" + str(self.tpath)}),
            ("Read", {"file_path": str(self.home / "attachments" / ("e" * 32 + ".log"))}),
        ]
        for tool_name, tool_input in deny_cases:
            with self.subTest(tool=tool_name, tool_input=tool_input):
                out = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse",
                    "cwd": str(self.project),
                    "session_id": sid,
                    "tool_name": tool_name,
                    "tool_input": tool_input,
                })
                self.assertEqual("deny", (out.get("hookSpecificOutput") or {}).get("permissionDecision"), out)

        # Safe non-recursive read of hook-diagnostics.jsonl must NOT false-positive
        diag_path = self.home / "hook-diagnostics.jsonl"
        for tool_name, tool_input in (
            ("Read", {"file_path": str(diag_path)}),
            ("Bash", {"command": f'tail -n 20 "{diag_path}"'}),
        ):
            ok_diag = self._run_hook("hook", {
                "hook_event_name": "PreToolUse",
                "cwd": str(self.project),
                "session_id": sid,
                "tool_name": tool_name,
                "tool_input": tool_input,
            })
            self.assertNotEqual("deny", (ok_diag.get("hookSpecificOutput") or {}).get("permissionDecision"), ok_diag)

    def test_37_pretooluse_persists_past_ttl_while_collecting_and_fails_closed_on_corrupt_sessions(self):
        # Create sealed_index on disk to represent an active collecting round
        idx_path = blind.sealed_index_path(self.home, self.bid)
        idx_path.parent.mkdir(parents=True, exist_ok=True)
        idx_path.write_text("{}", encoding="utf-8")

        sid = "claude-ttl-expired-but-collecting"
        blind.mark_blind_active(
            self.home, sid, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
            now=time.time() - (blind.DEFAULT_SESSION_TTL_SECONDS + 100),
        )
        out = self._run_hook("hook", {
            "hook_event_name": "PreToolUse",
            "cwd": str(self.project),
            "session_id": sid,
            "tool_name": "Read",
            "tool_input": {"file_path": str(self.tpath)},
        })
        self.assertEqual("deny", (out.get("hookSpecificOutput") or {}).get("permissionDecision"), out)

        # Corrupt blind_active_sessions.json while sealed_index exists -> fail closed!
        blind.blind_active_sessions_path(self.home).write_text("{corrupt json", encoding="utf-8")
        out_corrupt = self._run_hook("hook", {
            "hook_event_name": "PreToolUse",
            "cwd": str(self.project),
            "session_id": "any-session",
            "tool_name": "Read",
            "tool_input": {"file_path": str(self.tpath)},
        })
        self.assertEqual("deny", (out_corrupt.get("hookSpecificOutput") or {}).get("permissionDecision"), out_corrupt)

    def test_38_crash_after_sealed_index_before_commit_receipt_recovers_without_duplicate(self):
        tid = "crash-after-index"
        tpath = self.home / "threads" / f"{tid}.jsonl"
        _append_jsonl(tpath, {"kind": "meta", "id": tid, "title": "Crash commit", "project": str(self.project)})
        _append_jsonl(tpath, {
            "kind": "message", "from": "user", "text": "Topic",
            "owner_intent": "discussion", "blind_mode": "peer_blind", "owner_action_id": "act-c38",
        })
        payload = {"kind": "message", "from": "claude", "text": "Sealed payload C38"}

        def interrupted(_p, _ev):
            raise OSError("simulated crash before blind_commit_v1")

        events = [json.loads(l) for l in tpath.read_text(encoding="utf-8").splitlines() if l.strip()]
        with self.assertRaises(OSError):
            blind.seal_submission(
                self.home, tpath, events, blind.active_blind(events), "claude", payload,
                append_fn=interrupted,
            )

        # Retry with same payload succeeds cleanly without BlindDuplicateCommitError
        events_after_crash = [json.loads(l) for l in tpath.read_text(encoding="utf-8").splitlines() if l.strip()]
        commit_ev, _ = blind.seal_submission(
            self.home, tpath, events_after_crash, blind.active_blind(events_after_crash), "claude", payload,
            append_fn=_append_jsonl,
        )
        self.assertEqual("blind_commit_v1", commit_ev["kind"])
        final_events = [json.loads(l) for l in tpath.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(1, sum(e.get("kind") == "blind_commit_v1" and e.get("from") == "claude" for e in final_events))

        # Now test direct reconcile_blind_reveal recovery without manual retry (codex)
        payload2 = {"kind": "message", "from": "codex", "text": "Sealed payload C38 codex"}
        with self.assertRaises(OSError):
            blind.seal_submission(
                self.home, tpath, final_events, blind.active_blind(final_events), "codex", payload2,
                append_fn=interrupted,
            )
        recovered = blind.reconcile_blind_reveal(
            self.home, tpath,
            read_events_fn=lambda: [json.loads(l) for l in tpath.read_text(encoding="utf-8").splitlines() if l.strip()],
            append_batch_fn=lambda p, recs: [_append_jsonl(p, r) for r in recs],
        )
        self.assertGreaterEqual(len(recovered), 1)
        all_ev = [json.loads(l) for l in tpath.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(2, sum(e.get("kind") == "blind_commit_v1" for e in all_ev))
        self.assertEqual(1, sum(e.get("kind") == "blind_reveal_v1" for e in all_ev))
        self.assertEqual(2, sum("blind_commit_sha256" in e for e in all_ev))

    def test_39_crash_mid_reveal_batch_recovers_missing_payloads_before_cleanup(self):
        tid = "crash-mid-reveal"
        tpath = self.home / "threads" / f"{tid}.jsonl"
        _append_jsonl(tpath, {"kind": "meta", "id": tid, "title": "Crash reveal", "project": str(self.project)})
        _append_jsonl(tpath, {
            "kind": "message", "from": "user", "text": "Topic",
            "owner_intent": "discussion", "blind_mode": "peer_blind", "owner_action_id": "act-c39",
        })
        def read_ev():
            return [json.loads(l) for l in tpath.read_text(encoding="utf-8").splitlines() if l.strip()]

        for ag in ("claude", "codex"):
            cur = read_ev()
            blind.seal_submission(
                self.home, tpath, cur, blind.active_blind(cur), ag,
                {"kind": "message", "from": ag, "text": f"Opinion from {ag}"},
                append_fn=_append_jsonl,
            )
        bid = blind.active_blind(read_ev())["blind_id"]
        # Create a sealed draft to verify cleanup_sealed_round removes sealed_drafts too
        draft_p = blind.sealed_draft_file(self.home, bid, "claude", "post", session="s-39")
        draft_p.write_text("secret draft", encoding="utf-8")

        def persisted_prefix(path, records):
            _append_jsonl(path, records[0])
            raise OSError("simulated crash right after blind_reveal_v1 marker")

        with self.assertRaises(OSError):
            blind.reconcile_blind_reveal(
                self.home, tpath, read_events_fn=read_ev, append_batch_fn=persisted_prefix,
            )
        # Sealed index must STILL exist and folded phase must be 'revealing' (NOT 'revealed')
        self.assertTrue(blind.sealed_index_path(self.home, bid).is_file())
        self.assertEqual("revealing", blind.blind_state(read_ev())["discussion"]["phase"])

        # Reconcile recovers BOTH payloads without duplicating blind_reveal_v1, then cleans up
        recovered = blind.reconcile_blind_reveal(
            self.home, tpath, read_events_fn=read_ev,
            append_batch_fn=lambda p, recs: [_append_jsonl(p, r) for r in recs],
        )
        self.assertEqual(1, len(recovered))
        cur = read_ev()
        self.assertEqual(2, sum(e.get("kind") == "blind_commit_v1" for e in cur))
        self.assertEqual(1, sum(e.get("kind") == "blind_reveal_v1" for e in cur))
        self.assertEqual(2, sum("blind_commit_sha256" in e for e in cur))
        self.assertEqual("revealed", blind.blind_state(cur)["discussion"]["phase"])
        self.assertFalse(blind.sealed_index_path(self.home, bid).exists())
        self.assertFalse(draft_p.exists())

    def test_40_member_absent_after_sealed_changes_requested_preserves_rework_verdict(self):
        from traodoi_review import iterative_state
        tid = "presence-after-seal-test"
        tpath = self.home / "threads" / f"{tid}.jsonl"
        _append_jsonl(tpath, {
            "kind": "meta", "id": tid, "title": "Presence after seal", "project": str(self.project),
            "participants": ["claude", "codex", "antigravity"],
        })
        _append_jsonl(tpath, {
            "kind": "decision_v2", "from": "user", "text": "Spec",
            "assignee": "antigravity", "participants": ["claude", "codex", "antigravity"],
            "assignees": ["antigravity"], "reviewers": ["claude", "codex"],
            "review_policy": "iterative_v2", "review_contract": "evidence_v1",
            "blind_mode": "strict_blind", "owner_action_id": "act-c40",
        })
        _append_jsonl(tpath, {
            "kind": "report_v2", "from": "antigravity", "report_type": "execution",
            "decision_index": 1, "cycle": 1, "status": "done", "text": "Done",
        })
        def read_ev():
            return [json.loads(l) for l in tpath.read_text(encoding="utf-8").splitlines() if l.strip()]

        # Claude seals changes_requested BEFORE going absent
        blind.seal_submission(
            self.home, tpath, read_ev(), blind.active_blind(read_ev()), "claude",
            {"kind": "report_v2", "from": "claude", "report_type": "review",
             "decision_index": 1, "cycle": 1, "status": "done", "verdict": "changes_requested",
             "text": "KẾT QUẢ: CẦN SỬA\nCÒN VƯỚNG: Lỗi thật ở module A"},
            append_fn=_append_jsonl,
        )
        # User marks Claude absent
        _append_jsonl(tpath, {
            "kind": "member_presence_v2", "from": "user", "agent": "claude", "active": False,
            "at": "2026-12-02T12:00:00+07:00",
        })
        # Codex seals pass -> reveal triggers
        blind.seal_submission(
            self.home, tpath, read_ev(), blind.active_blind(read_ev()), "codex",
            {"kind": "report_v2", "from": "codex", "report_type": "review",
             "decision_index": 1, "cycle": 1, "status": "done", "verdict": "pass",
             "text": "KẾT QUẢ: ĐẠT\nTỰ KIỂM: python -m unittest -> Ran 10 tests OK exit 0"},
            append_fn=_append_jsonl,
        )
        blind.reconcile_blind_reveal(
            self.home, tpath, read_events_fn=read_ev,
            append_batch_fn=lambda p, recs: [_append_jsonl(p, r) for r in recs],
        )
        folded = iterative_state(read_ev())
        self.assertEqual("execution", folded["phase"])
        self.assertEqual(2, folded["cycle"])
        self.assertEqual(("codex",), folded["reviewers"])
        self.assertEqual(1, len(folded["feedback"]))
        self.assertEqual("claude", folded["feedback"][0]["from"])

    def test_41_i3_rejects_weak_rubber_stamp_fallback_phrases(self):
        from traodoi_review_contract import _has_independent_verification
        weak_bodies = [
            "TỰ KIỂM:\nĐã xem qua git diff của executor thấy hoàn toàn ổn và đúng yêu cầu.",
            "TỰ KIỂM:\nĐã mở đọc `traodoi_blind.py` thấy logic rất hợp lý không có lỗi.",
            "TỰ KIỂM:\nKiểm tra nhanh file traodoi.py:120 thấy khớp mô tả của executor.",
        ]
        for body in weak_bodies:
            with self.subTest(body=body):
                self.assertFalse(_has_independent_verification({}, body))
        strong_body = "TỰ KIỂM:\nChạy độc lập python -B -m unittest tests.test_blind_commit_reveal -> Ran 41 tests OK, exit code 0."
        self.assertTrue(_has_independent_verification({}, strong_body))

    def test_42_torn_commit_receipt_mid_json_and_mid_utf8_recovers_on_first_pass(self):
        import traodoi as core
        with _patch_home(self.home):
            for label, prefix in (
                ("mid_json", b'{"kind":"blind_commit_v1",'),
                ("mid_utf8", b'{"kind":"blind_commit_v1","note":"ti\xc3'),
            ):
                with self.subTest(case=label):
                    tid = f"t42-commit-{label}"
                    tpath = self.home / "threads" / f"{tid}.jsonl"
                    core._append(tpath, {"kind": "meta", "id": tid, "title": "T42", "project": str(self.home)})
                    core._append(tpath, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                         "text": "Fixture", "blind_mode": "peer_blind", "owner_action_id": tid})
                    bid = blind.active_blind(core._read_events(tid))["blind_id"]

                    def torn_append(p, _rec):
                        with Path(p).open("ab") as fh:
                            fh.write(prefix)
                            fh.flush()
                            os.fsync(fh.fileno())
                        raise OSError("simulated torn commit write")

                    with self.assertRaises(OSError):
                        blind.seal_submission(
                            self.home, tpath, core._read_events(tid), blind.active_blind(core._read_events(tid)),
                            "claude", {"kind": "message", "from": "claude", "text": "Bài nộp é"},
                            append_fn=torn_append,
                        )

                    rec1 = blind.reconcile_blind_reveal(
                        self.home, tpath,
                        read_events_fn=lambda: core._read_events(tid),
                        append_batch_fn=core._append_batch,
                    )
                    self.assertEqual(["blind_commit_v1"], [e["kind"] for e in rec1])
                    evs1 = core._read_events(tid)
                    self.assertEqual(1, sum(e.get("kind") == "blind_commit_v1" for e in evs1))
                    self.assertEqual(0, sum(not _is_valid_jsonl_bytes(ln) for ln in tpath.read_bytes().splitlines()))

                    rec2 = blind.reconcile_blind_reveal(
                        self.home, tpath,
                        read_events_fn=lambda: core._read_events(tid),
                        append_batch_fn=core._append_batch,
                    )
                    self.assertEqual([], rec2)
                    self.assertEqual(1, sum(e.get("kind") == "blind_commit_v1" for e in core._read_events(tid)))
                    self.assertTrue(blind.sealed_index_path(self.home, bid).exists())

    def test_43_torn_reveal_payload_after_marker_mid_json_and_mid_utf8(self):
        import traodoi as core
        with _patch_home(self.home):
            for label, prefix in (
                ("mid_json", b'{"kind":"message","from":"claude","text":"Synthetic'),
                ("mid_utf8", b'{"kind":"message","from":"claude","text":"Ti\xc3'),
            ):
                with self.subTest(case=label):
                    tid = f"t43-reveal-{label}"
                    tpath = self.home / "threads" / f"{tid}.jsonl"
                    core._append(tpath, {"kind": "meta", "id": tid, "title": "T43", "project": str(self.home)})
                    core._append(tpath, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                         "text": "Fixture", "blind_mode": "peer_blind", "owner_action_id": tid})
                    for ag in ("claude", "codex"):
                        evs = core._read_events(tid)
                        blind.seal_submission(
                            self.home, tpath, evs, blind.active_blind(evs), ag,
                            {"kind": "message", "from": ag, "text": f"Bài của {ag} é"},
                            append_fn=core._append,
                        )
                    bid = blind.active_blind(core._read_events(tid))["blind_id"]

                    def torn_after_marker(p, recs):
                        core._append(p, recs[0])  # blind_reveal_v1 marker landed
                        with Path(p).open("ab") as fh:
                            fh.write(prefix)
                            fh.flush()
                            os.fsync(fh.fileno())
                        raise OSError("simulated torn payload after marker")

                    with self.assertRaises(OSError):
                        blind.reconcile_blind_reveal(
                            self.home, tpath,
                            read_events_fn=lambda: core._read_events(tid),
                            append_batch_fn=torn_after_marker,
                        )
                    self.assertTrue(blind.sealed_index_path(self.home, bid).exists())

                    rec = blind.reconcile_blind_reveal(
                        self.home, tpath,
                        read_events_fn=lambda: core._read_events(tid),
                        append_batch_fn=core._append_batch,
                    )
                    self.assertEqual(["blind_reveal_v1"], [e["kind"] for e in rec])
                    evs_after = core._read_events(tid)
                    st = blind.blind_state(evs_after)["discussion"]
                    self.assertEqual("revealed", st["phase"])
                    self.assertEqual([], st.get("missing_payload_agents", []))
                    self.assertEqual(1, sum(e.get("kind") == "blind_reveal_v1" for e in evs_after))
                    self.assertEqual(["claude", "codex"], sorted(e["from"] for e in evs_after if e.get("blind_commit_sha256")))
                    self.assertFalse(blind.sealed_index_path(self.home, bid).exists())
                    self.assertEqual(0, sum(not _is_valid_jsonl_bytes(ln) for ln in tpath.read_bytes().splitlines()))
                    self.assertEqual([], blind.reconcile_blind_reveal(
                        self.home, tpath,
                        read_events_fn=lambda: core._read_events(tid),
                        append_batch_fn=core._append_batch,
                    ))

    def test_44_torn_before_marker_and_torn_second_payload_mid_json_and_utf8(self):
        import traodoi as core
        with _patch_home(self.home):
            for label, mode, prefix in (
                ("before_marker_json", "before_marker", b'{"kind":"blind_reveal_v1","blind_id":'),
                ("before_marker_utf8", "before_marker", b'{"kind":"blind_reveal_v1","note":"\xc3'),
                ("second_payload_json", "after_first_payload", b'{"kind":"message","from":"codex","text":"cut'),
                ("second_payload_utf8", "after_first_payload", b'{"kind":"message","from":"codex","text":"ti\xc3'),
            ):
                with self.subTest(case=label):
                    tid = f"t44-{label}"
                    tpath = self.home / "threads" / f"{tid}.jsonl"
                    core._append(tpath, {"kind": "meta", "id": tid, "title": "T44", "project": str(self.home)})
                    core._append(tpath, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                         "text": "Fixture", "blind_mode": "peer_blind", "owner_action_id": tid})
                    for ag in ("claude", "codex"):
                        evs = core._read_events(tid)
                        blind.seal_submission(
                            self.home, tpath, evs, blind.active_blind(evs), ag,
                            {"kind": "message", "from": ag, "text": f"Payload {ag} tiếng Việt"},
                            append_fn=core._append,
                        )
                    bid = blind.active_blind(core._read_events(tid))["blind_id"]

                    def torn_batch(p, recs):
                        if mode == "after_first_payload":
                            core._append(p, recs[0])
                            core._append(p, recs[1])
                        with Path(p).open("ab") as fh:
                            fh.write(prefix)
                            fh.flush()
                            os.fsync(fh.fileno())
                        raise OSError("simulated torn write")

                    with self.assertRaises(OSError):
                        blind.reconcile_blind_reveal(
                            self.home, tpath,
                            read_events_fn=lambda: core._read_events(tid),
                            append_batch_fn=torn_batch,
                        )
                    self.assertTrue(blind.sealed_index_path(self.home, bid).exists())

                    blind.reconcile_blind_reveal(
                        self.home, tpath,
                        read_events_fn=lambda: core._read_events(tid),
                        append_batch_fn=core._append_batch,
                    )
                    evs = core._read_events(tid)
                    st = blind.blind_state(evs)["discussion"]
                    self.assertEqual("revealed", st["phase"])
                    self.assertEqual(1, sum(e.get("kind") == "blind_reveal_v1" for e in evs))
                    self.assertEqual(["claude", "codex"], sorted(e["from"] for e in evs if e.get("blind_commit_sha256")))
                    self.assertFalse(blind.sealed_index_path(self.home, bid).exists())
                    self.assertEqual(0, sum(not _is_valid_jsonl_bytes(ln) for ln in tpath.read_bytes().splitlines()))

    def test_45_reveal_preserves_sealed_source_if_readback_misses_payload(self):
        import traodoi as core
        with _patch_home(self.home):
            tid = "t45-preserve-sealed"
            tpath = self.home / "threads" / f"{tid}.jsonl"
            core._append(tpath, {"kind": "meta", "id": tid, "title": "T45", "project": str(self.home)})
            core._append(tpath, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                 "text": "Fixture", "blind_mode": "peer_blind", "owner_action_id": tid})
            for ag in ("claude", "codex"):
                evs = core._read_events(tid)
                blind.seal_submission(
                    self.home, tpath, evs, blind.active_blind(evs), ag,
                    {"kind": "message", "from": ag, "text": f"Preserve {ag}"},
                    append_fn=core._append,
                )
            bid = blind.active_blind(core._read_events(tid))["blind_id"]

            def silent_partial_append(p, recs):
                # Silently drops codex payload without raising!
                core._append(p, recs[0])
                core._append(p, recs[1])

            with self.assertRaises(blind.BlindIntegrityError):
                blind.reconcile_blind_reveal(
                    self.home, tpath,
                    read_events_fn=lambda: core._read_events(tid),
                    append_batch_fn=silent_partial_append,
                )
            # Sealed source MUST remain intact so a clean reconcile can still recover!
            self.assertTrue(blind.sealed_index_path(self.home, bid).exists())
            blind.reconcile_blind_reveal(
                self.home, tpath,
                read_events_fn=lambda: core._read_events(tid),
                append_batch_fn=core._append_batch,
            )
            evs = core._read_events(tid)
            self.assertEqual(["claude", "codex"], sorted(e["from"] for e in evs if e.get("blind_commit_sha256")))
            self.assertFalse(blind.sealed_index_path(self.home, bid).exists())

    def test_46_clean_generated_traodoi_cli_commands_allowed_during_blind_while_show_and_chaining_denied(self):
        import shlex
        cl_sid = "claude-cli-c3"
        ag_sid = "agy-cli-c3"
        blind.mark_blind_active(
            self.home, cl_sid, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
        )
        blind.mark_blind_active(
            self.home, ag_sid, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="review",
        )
        exe = r"C:\Users\Admin\AppData\Local\TraoDoi\app\TraoDoi.exe"
        reply = self.home / "reply-0123456789abcdef0123456789abcdef.txt"
        report_tail = [
            "report", self.tid, "--from", "antigravity", "--decision-index", "155", "--cycle", "3",
            "--review", "--verdict", "pass", "--file", str(reply), "--submission-file", str(reply) + ".json",
        ]
        agy_allowed = [
            core._antigravity_cli_command([exe, "--home", str(self.home), *report_tail], platform_name="nt"),
            core._antigravity_cli_command([exe, "--home", str(self.home), "join", "--as", "antigravity", "--project", str(self.project)], platform_name="nt"),
            core._antigravity_cli_command(["/Applications/TraoDoi.app/Contents/MacOS/TraoDoi", "--home", str(self.home), *report_tail], platform_name="posix"),
        ]
        for idx, cmd_str in enumerate(agy_allowed, 1):
            with self.subTest(agy_allowed=idx, cmd=cmd_str):
                out = self._run_hook("agy-hook", {
                    "hookEventName": "PreToolUse", "conversationId": ag_sid, "cwd": str(self.project),
                    "toolCall": {"id": f"c46_a{idx}", "name": "run_command", "args": {"CommandLine": cmd_str, "Cwd": str(self.project)}},
                })
                self.assertEqual({"decision": "allow"}, out, out)

        claude_allowed = [
            shlex.join(["/Applications/TraoDoi.app/Contents/MacOS/TraoDoi", "--home", str(self.home), "join", "--as", "claude", "--project", str(self.project), "--session", cl_sid]),
            core._shell_command([exe, "--home", str(self.home), "join", "--as", "claude", "--project", str(self.project), "--session", cl_sid]),
            f'python -B "{ROOT / "traodoi.py"}" --home "{self.home}" join --as claude --project "{self.project}" --session {cl_sid}',
        ]
        for idx, cmd_str in enumerate(claude_allowed, 1):
            with self.subTest(claude_allowed=idx):
                out = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project), "session_id": cl_sid,
                    "tool_name": "Bash", "tool_input": {"command": cmd_str},
                })
                self.assertNotEqual("deny", (out.get("hookSpecificOutput") or {}).get("permissionDecision"), out)

        # Unsafe TraoDoi CLI calls MUST remain denied!
        unsafe_cmds = [
            f'/Applications/TraoDoi.app/Contents/MacOS/TraoDoi --home "{self.home}" show {self.tid}',
            f'"{exe}" --home "{self.home}" join && cat "{self.tpath}"',
            f'"{exe}" --home "{self.home}" report {self.tid} --from antigravity --file "{self.tpath}"',
        ]
        for cmd_str in unsafe_cmds:
            with self.subTest(unsafe=cmd_str):
                out = self._run_hook("agy-hook", {
                    "hookEventName": "PreToolUse", "conversationId": ag_sid, "cwd": str(self.project),
                    "toolCall": {"id": "c46_bad", "name": "run_command", "args": {"CommandLine": cmd_str, "Cwd": str(self.project)}},
                })
                self.assertEqual("deny", out.get("decision"), out)

    def test_47_recursive_shell_search_from_parent_of_home_denied_while_project_allowed(self):
        cl_sid = "claude-parent-c3"
        ag_sid = "agy-parent-c3"
        blind.mark_blind_active(
            self.home, cl_sid, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
        )
        blind.mark_blind_active(
            self.home, ag_sid, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="review",
        )
        parent = self.home.parent
        for tool, cmd_str in (
            ("Bash", f'grep -rn CANARY "{parent}"'),
            ("PowerShell", f"Get-ChildItem -Recurse '{parent}' | Select-String CANARY"),
            ("Bash", f'findstr /s /i CANARY "{parent}\\*"'),
            ("Bash", f'rg CANARY "{parent}"'),
        ):
            with self.subTest(tool=tool, cmd=cmd_str):
                out = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project), "session_id": cl_sid,
                    "tool_name": tool, "tool_input": {"command": cmd_str},
                })
                self.assertEqual("deny", (out.get("hookSpecificOutput") or {}).get("permissionDecision"), out)

        ag_parent = self._run_hook("agy-hook", {
            "hookEventName": "PreToolUse", "conversationId": ag_sid, "cwd": str(self.project),
            "toolCall": {"id": "p05", "name": "run_command", "args": {
                "CommandLine": f"Get-ChildItem -Recurse '{parent}' | Select-String CANARY", "Cwd": str(self.project),
            }},
        })
        self.assertEqual("deny", ag_parent.get("decision"), ag_parent)

        # Project-scoped recursive search & git diff remain allowed
        for cmd_str in (f'git -C "{self.project}" diff --stat', f'grep -rn ok "{self.project}"'):
            out = self._run_hook("hook", {
                "hook_event_name": "PreToolUse", "cwd": str(self.project), "session_id": cl_sid,
                "tool_name": "Bash", "tool_input": {"command": cmd_str},
            })
            self.assertNotEqual("deny", (out.get("hookSpecificOutput") or {}).get("permissionDecision"), out)

    def test_48_antigravity_matcher_covers_all_read_shell_mcp_url_tools_and_blocks_file_uris(self):
        ag_sid = "agy-tools-c3"
        blind.mark_blind_active(
            self.home, ag_sid, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="review",
        )
        cmd_spec = installer.CommandSpec(
            executable=Path(sys.executable),
            prefix_args=(str(ROOT / "traodoi.py"),),
            home=self.home,
        )
        plugin_files = installer.antigravity_plugin_files(cmd_spec, project=self.project, include_sidecar=False)
        matcher = json.loads(plugin_files["hooks.json"].decode("utf-8"))["traodoi"]["PreToolUse"][0]["matcher"]
        rx = re.compile(matcher)
        for step_type in (
            "view_file", "view_file_outline", "view_code_item", "view_content_chunk", "grep_search",
            "list_directory", "find", "code_search", "read_terminal", "run_command", "shell_exec",
            "send_command_input", "mcp_tool", "read_url_content", "read_notebook", "read_resource",
            "open_browser_url", "read_browser_page", "find_all_references", "command_status",
        ):
            self.assertIsNotNone(rx.fullmatch(step_type), f"matcher missed fullmatch for {step_type}")

        for name, args in (
            ("send_command_input", {"CommandId": "cmd-1", "Input": f"Get-Content '{self.tpath}'"}),
            ("mcp_tool", {"ServerName": "dc", "ToolName": "read_file", "Arguments": {"path": str(self.tpath)}}),
            ("read_url_content", {"Url": self.tpath.as_uri()}),
        ):
            with self.subTest(tool=name):
                out = self._run_hook("agy-hook", {
                    "hookEventName": "PreToolUse", "conversationId": ag_sid, "cwd": str(self.project),
                    "toolCall": {"id": name, "name": name, "args": args},
                })
                self.assertEqual("deny", out.get("decision"), out)

    def test_49_i3_tighter_structured_and_fallback_verification_cases(self):
        from traodoi_review_contract import _has_independent_verification
        sha = "99c0ad34fc7910745acd9b99ce111c4f03103b18"
        def mk(tk):
            return f"KẾT QUẢ: Đạt.\nBẰNG CHỨNG: ok.\nCÒN VƯỚNG: Không.\nTỰ KIỂM: {tk}\nPHẢN VÍ DỤ: không.\nCHƯA CHỨNG MINH: không."
        self.assertFalse(_has_independent_verification({}, mk(f"Đã xem commit {sha} đúng như artifact.")))
        self.assertFalse(_has_independent_verification({}, mk("Đã chạy python kiểm tra, passed.")))
        self.assertFalse(_has_independent_verification({"independent_verification": {"files_checked": ["toàn bộ mã nguồn"]}}, mk("Xem independent_verification.")))
        self.assertFalse(_has_independent_verification({"independent_verification": {"command": "xem code", "observed": "thấy ổn"}}, mk("Xem independent_verification.")))
        self.assertTrue(_has_independent_verification({}, mk("Đọc traodoi_blind.py:1077-1151 và install.py:1149-1167, đối chiếu từng nhánh.")))
        self.assertTrue(_has_independent_verification(
            {"independent_verification": {"commands": ["python -B -m unittest tests.test_blind_commit_reveal"], "observed": "Ran 49 tests in 30.0s OK"}},
            mk("Xem independent_verification."),
        ))

    def test_50_reveal_readback_recomputes_canonical_sha256_and_preserves_sealed_on_bitflip(self):
        import traodoi as core
        with _patch_home(self.home):
            tid = "t50-bitflip"
            tpath = self.home / "threads" / f"{tid}.jsonl"
            core._append(tpath, {"kind": "meta", "id": tid, "title": "T50", "project": str(self.home)})
            core._append(tpath, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                 "text": "Fixture", "blind_mode": "peer_blind", "owner_action_id": tid})
            for ag in ("claude", "codex"):
                evs = core._read_events(tid)
                blind.seal_submission(
                    self.home, tpath, evs, blind.active_blind(evs), ag,
                    {"kind": "message", "from": ag, "text": "Meeting at 14:00."},
                    append_fn=core._append,
                )
            bid = blind.active_blind(core._read_events(tid))["blind_id"]

            def bitflip_append(p, recs):
                rows = [dict(r) for r in recs]
                rows[1]["text"] = rows[1]["text"].replace("14:00", "15:00", 1)
                core._append_batch(p, rows)

            with self.assertRaises(blind.BlindIntegrityError):
                blind.reconcile_blind_reveal(
                    self.home, tpath,
                    read_events_fn=lambda: core._read_events(tid),
                    append_batch_fn=bitflip_append,
                )
            self.assertTrue(blind.sealed_index_path(self.home, bid).is_file())
            st = blind.blind_state(core._read_events(tid))["discussion"]
            self.assertEqual("revealing", st["phase"])
            self.assertFalse(st["reveal_complete"])
            self.assertIn("claude", st["invalid_payload_agents"])

    def test_51_reveal_readback_rejects_duplicate_payload_rows_and_preserves_sealed(self):
        import traodoi as core
        with _patch_home(self.home):
            tid = "t51-duplicate"
            tpath = self.home / "threads" / f"{tid}.jsonl"
            core._append(tpath, {"kind": "meta", "id": tid, "title": "T51", "project": str(self.home)})
            core._append(tpath, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                 "text": "Fixture", "blind_mode": "peer_blind", "owner_action_id": tid})
            for ag in ("claude", "codex"):
                evs = core._read_events(tid)
                blind.seal_submission(
                    self.home, tpath, evs, blind.active_blind(evs), ag,
                    {"kind": "message", "from": ag, "text": "Meeting at 14:00."},
                    append_fn=core._append,
                )
            bid = blind.active_blind(core._read_events(tid))["blind_id"]

            def duplicate_append(p, recs):
                rows = [dict(r) for r in recs]
                rows.insert(2, dict(rows[1]))
                core._append_batch(p, rows)

            with self.assertRaises(blind.BlindIntegrityError):
                blind.reconcile_blind_reveal(
                    self.home, tpath,
                    read_events_fn=lambda: core._read_events(tid),
                    append_batch_fn=duplicate_append,
                )
            self.assertTrue(blind.sealed_index_path(self.home, bid).is_file())
            st = blind.blind_state(core._read_events(tid))["discussion"]
            self.assertEqual("revealing", st["phase"])
            self.assertFalse(st["reveal_complete"])
            self.assertIn("claude", st["duplicate_payload_agents"])

    def test_52_blind_active_denies_owner_blind_reveal_early_and_by_user_cli(self):
        sid_cl = "t52-claude"
        sid_ag = "t52-agy"
        blind.mark_blind_active(
            self.home, sid_cl, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
        )
        blind.mark_blind_active(
            self.home, sid_ag, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="review",
        )
        script = str(Path(blind.__file__).resolve().parent / "traodoi.py")
        reveal_cmd = f'"{sys.executable}" "{script}" --home "{self.home}" blind-reveal-early {self.tid} --by user'
        from_user_cmd = f'"{sys.executable}" "{script}" --home "{self.home}" post {self.tid} --from user --text fake'

        # Claude and Antigravity PreToolUse must DENY blind-reveal-early --by user and --from user
        for cmd in (reveal_cmd, from_user_cmd):
            out_cl = self._run_hook("hook", {
                "hook_event_name": "PreToolUse",
                "cwd": str(self.project),
                "session_id": sid_cl,
                "tool_name": "Bash",
                "tool_input": {"command": cmd},
            })
            self.assertEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), (cmd, out_cl))

            out_ag = self._run_hook("agy-hook", {
                "hook_event_name": "PreToolUse",
                "cwd": str(self.project),
                "session_id": sid_ag,
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            })
            self.assertEqual("deny", out_ag.get("decision"), (cmd, out_ag))

        # Clean agent join/report CLI commands remain allowed
        clean_join = f'"{sys.executable}" "{script}" --home "{self.home}" join --as antigravity --project "{self.project}" --session {sid_ag}'
        out_ok = self._run_hook("agy-hook", {
            "hook_event_name": "PreToolUse",
            "cwd": str(self.project),
            "session_id": sid_ag,
            "toolCall": {"name": "run_command", "args": {"CommandLine": clean_join}},
        })
        self.assertEqual("allow", out_ok.get("decision"), out_ok)

    def test_53_blind_active_denies_owner_cli_without_home_and_cross_agent_join(self):
        sid_cl = "t53-claude"
        blind.mark_blind_active(
            self.home, sid_cl, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
        )
        script = str(Path(blind.__file__).resolve().parent / "traodoi.py")
        blocked_cmds = (
            f'"{sys.executable}" "{script}" blind-reveal-early {self.tid} --by user',
            f'"{sys.executable}" "{script}" member-presence {self.tid} --agent codex --status absent --by user',
            f'"{sys.executable}" "{script}" --home "{self.home}" join --as codex --project "{self.project}"',
            f'"{sys.executable}" "{script}" join --as antigravity --project "{self.project}"',
        )
        for cmd in blocked_cmds:
            out_cl = self._run_hook("hook", {
                "hook_event_name": "PreToolUse",
                "cwd": str(self.project),
                "session_id": sid_cl,
                "tool_name": "Bash",
                "tool_input": {"command": cmd},
            })
            self.assertEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), (cmd, out_cl))

        own_join = f'"{sys.executable}" "{script}" --home "{self.home}" join --as claude --project "{self.project}" --session {sid_cl}'
        out_ok = self._run_hook("hook", {
            "hook_event_name": "PreToolUse",
            "cwd": str(self.project),
            "session_id": sid_cl,
            "tool_name": "Bash",
            "tool_input": {"command": own_join},
        })
        self.assertEqual("allow", (out_ok.get("hookSpecificOutput") or {}).get("permissionDecision") or "allow", out_ok)

    def test_54_reveal_readback_catches_corrupt_sha_field_and_duplicate_marker(self):
        import traodoi as core
        with _patch_home(self.home):
            # Case A: corrupted blind_commit_sha256 field on a duplicate row must NOT be skipped
            tid_a = "t54-corrupt-sha"
            tpath_a = self.home / "threads" / f"{tid_a}.jsonl"
            core._append(tpath_a, {"kind": "meta", "id": tid_a, "title": "T54A", "project": str(self.home)})
            core._append(tpath_a, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                   "text": "Fixture", "blind_mode": "peer_blind", "owner_action_id": tid_a})
            for ag in ("claude", "codex"):
                evs = core._read_events(tid_a)
                blind.seal_submission(
                    self.home, tpath_a, evs, blind.active_blind(evs), ag,
                    {"kind": "message", "from": ag, "text": "Meeting at 14:00."},
                    append_fn=core._append,
                )
            bid_a = blind.active_blind(core._read_events(tid_a))["blind_id"]

            def corrupt_extra_row(p, recs):
                rows = [dict(r) for r in recs]
                extra = dict(rows[1])
                extra["blind_commit_sha256"] = "not-a-valid-sha"
                rows.append(extra)
                core._append_batch(p, rows)

            with self.assertRaises(blind.BlindIntegrityError):
                blind.reconcile_blind_reveal(
                    self.home, tpath_a,
                    read_events_fn=lambda: core._read_events(tid_a),
                    append_batch_fn=corrupt_extra_row,
                )
            self.assertTrue(blind.sealed_index_path(self.home, bid_a).is_file())
            st_a = blind.blind_state(core._read_events(tid_a))["discussion"]
            self.assertEqual("revealing", st_a["phase"])
            self.assertFalse(st_a["reveal_complete"])

            # Case B: duplicate blind_reveal_v1 markers fail closed in both fold and reconcile
            tid_b = "t54-dup-marker"
            tpath_b = self.home / "threads" / f"{tid_b}.jsonl"
            core._append(tpath_b, {"kind": "meta", "id": tid_b, "title": "T54B", "project": str(self.home)})
            core._append(tpath_b, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                   "text": "Fixture", "blind_mode": "peer_blind", "owner_action_id": tid_b})
            for ag in ("claude", "codex"):
                evs = core._read_events(tid_b)
                blind.seal_submission(
                    self.home, tpath_b, evs, blind.active_blind(evs), ag,
                    {"kind": "message", "from": ag, "text": "Meeting at 14:00."},
                    append_fn=core._append,
                )
            bid_b = blind.active_blind(core._read_events(tid_b))["blind_id"]

            def dup_marker_append(p, recs):
                rows = [dict(r) for r in recs]
                rows.insert(1, dict(rows[0]))
                core._append_batch(p, rows)

            with self.assertRaises(blind.BlindIntegrityError):
                blind.reconcile_blind_reveal(
                    self.home, tpath_b,
                    read_events_fn=lambda: core._read_events(tid_b),
                    append_batch_fn=dup_marker_append,
                )
            self.assertTrue(blind.sealed_index_path(self.home, bid_b).is_file())
            st_b = blind.blind_state(core._read_events(tid_b))["discussion"]
            self.assertEqual("revealing", st_b["phase"])
            self.assertFalse(st_b["reveal_complete"])

    def test_55_corrupt_reveal_blocks_workflow_complete_rework_and_join_grant(self):
        import traodoi as core
        from traodoi_review import iterative_pending, iterative_state
        with _patch_home(self.home):
            for case_name, verdicts, corrupt in (
                ("corrupt_both_pass", {"claude": "pass", "codex": "pass"}, True),
                ("corrupt_changes_requested", {"claude": "changes_requested", "codex": "pass"}, True),
                ("intact_both_pass", {"claude": "pass", "codex": "pass"}, False),
                ("intact_changes_requested", {"claude": "changes_requested", "codex": "pass"}, False),
            ):
                with self.subTest(case=case_name):
                    tid = f"t55-{case_name}"
                    tpath = self.home / "threads" / f"{tid}.jsonl"
                    proj = self.root / f"proj_{case_name}"
                    proj.mkdir(exist_ok=True)
                    core._append(tpath, {
                        "kind": "meta", "id": tid, "title": case_name, "status": "open",
                        "project": str(proj), "participants": ["claude", "codex", "antigravity"],
                    })
                    core._append(tpath, {
                        "kind": "decision_v2", "from": "user", "text": "Scope",
                        "assignee": "antigravity", "assignees": ["antigravity"],
                        "reviewers": ["claude", "codex"], "participants": ["claude", "codex", "antigravity"],
                        "review_policy": "iterative_v2", "review_contract": "evidence_v1",
                        "blind_mode": "strict_blind", "owner_action_id": f"oa-{tid}",
                    })
                    core._append(tpath, {
                        "kind": "report_v2", "from": "antigravity", "report_type": "execution",
                        "decision_index": 1, "cycle": 1, "status": "done", "text": "Done",
                    })
                    for ag in ("claude", "codex"):
                        evs = core._read_events(tid)
                        blind.seal_submission(
                            self.home, tpath, evs, blind.active_blind(evs), ag,
                            {"kind": "report_v2", "from": ag, "report_type": "review",
                             "decision_index": 1, "cycle": 1, "status": "done",
                             "verdict": verdicts[ag], "text": f"Review by {ag} v1"},
                            append_fn=core._append,
                        )
                    bid = blind.active_blind(core._read_events(tid))["blind_id"]
                    if corrupt:
                        def flip_append(p, recs):
                            rows = [dict(r) for r in recs]
                            rows[1]["text"] = rows[1]["text"].replace("v1", "v2")
                            core._append_batch(p, rows)
                        with self.assertRaises(blind.BlindIntegrityError):
                            blind.reconcile_blind_reveal(
                                self.home, tpath,
                                read_events_fn=lambda: core._read_events(tid),
                                append_batch_fn=flip_append,
                            )
                        evs = core._read_events(tid)
                        wf = iterative_state(evs)
                        self.assertEqual("review", wf["phase"])
                        self.assertEqual(1, wf["cycle"])
                        self.assertEqual({}, wf["reviews"])
                        self.assertIsNone(iterative_pending(evs, "antigravity"))
                        self.assertIsNone(iterative_pending(evs, "claude"))
                        self.assertIsNone(iterative_pending(evs, "codex"))
                        self.assertTrue(blind.sealed_index_path(self.home, bid).is_file())
                        # Verify real cmd_join does NOT emit TRAODOI_REWORK or execution grant
                        paths = RuntimePaths(self.home)
                        touch_app(paths, str(proj), tid, pid=os.getpid())
                        bind_session(paths, "antigravity", str(proj), f"sid-ag-{case_name}")
                        buf = io.StringIO()
                        with redirect_stdout(buf):
                            core.cmd_join(argparse.Namespace(
                                agent="antigravity", project=str(proj), session=f"sid-ag-{case_name}", bind=False,
                            ))
                        self.assertNotIn("TRAODOI_REWORK=", buf.getvalue())
                        self.assertNotIn(":2:execution", buf.getvalue())
                    else:
                        blind.reconcile_blind_reveal(
                            self.home, tpath,
                            read_events_fn=lambda: core._read_events(tid),
                            append_batch_fn=core._append_batch,
                        )
                        evs = core._read_events(tid)
                        wf = iterative_state(evs)
                        if verdicts["claude"] == "changes_requested":
                            self.assertEqual("execution", wf["phase"])
                            self.assertEqual(2, wf["cycle"])
                            self.assertIsNotNone(iterative_pending(evs, "antigravity"))
                        else:
                            self.assertEqual("complete", wf["phase"])
                        self.assertFalse(blind.sealed_index_path(self.home, bid).is_file())

    def test_56_abbreviated_cli_flags_denied_by_hooks_and_rejected_by_argparse(self):
        import traodoi as core
        sid_cl = "t56-claude"
        sid_ag = "t56-agy"
        blind.mark_blind_active(
            self.home, sid_cl, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
        )
        blind.mark_blind_active(
            self.home, sid_ag, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="review",
        )
        script = str(Path(blind.__file__).resolve().parent / "traodoi.py")
        abbrevs = [
            f'"{sys.executable}" "{script}" --home "{self.home}" ack {self.tid} --fro codex --through 1',
            f'"{sys.executable}" "{script}" --home "{self.home}" post {self.tid} --fro user --text fake',
            f'"{sys.executable}" "{script}" --home "{self.home}" post {self.tid} --fr=user --text fake',
            f'"{sys.executable}" "{script}" --home "{self.home}" compose --a codex --project "{self.project}" --session s1',
            f'"{sys.executable}" "{script}" --home "{self.home}" audit-read {self.tid} --a codex',
            f'"{sys.executable}" "{script}" --home "{self.home}" report {self.tid} --fro codex --decision-index 1 --status done --check',
            f'"{sys.executable}" "{script}" --home "{self.home}" blind-reveal-early {self.tid} --b user',
        ]
        for cmd in abbrevs:
            with self.subTest(cmd=cmd):
                out_cl = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project),
                    "session_id": sid_cl, "tool_name": "Bash", "tool_input": {"command": cmd},
                })
                self.assertEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), out_cl)
                out_ag = self._run_hook("agy-hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project),
                    "session_id": sid_ag, "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                self.assertEqual("deny", out_ag.get("decision"), out_ag)

        # argparse allow_abbrev=False must also reject abbreviated flags at CLI parser layer
        from contextlib import redirect_stderr
        parser = core.build_parser()
        for argv in (
            ["post", "t1", "--fro", "user", "--text", "hi"],
            ["ack", "t1", "--fro", "codex", "--through", "1"],
            ["compose", "--a", "codex", "--project", ".", "--session", "s1"],
            ["blind-reveal-early", "t1", "--b", "user"],
        ):
            with self.assertRaises(SystemExit):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    parser.parse_args(argv)

    def test_57_cancelled_blind_discussion_and_review_cleanup_sealed_plaintext_immediately(self):
        import traodoi as core
        with _patch_home(self.home):
            # Case A: owner chat message during peer_blind discussion cancels & deletes sealed plaintext
            tid_d = "t57-cancel-disc"
            tpath_d = self.home / "threads" / f"{tid_d}.jsonl"
            core._append(tpath_d, {"kind": "meta", "id": tid_d, "title": "CancelDisc", "status": "open", "project": str(self.project)})
            core._append(tpath_d, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                   "text": "Blind disc", "blind_mode": "peer_blind", "owner_action_id": "oa-d"})
            evs = core._read_events(tid_d)
            bid_d = blind.active_blind(evs)["blind_id"]
            blind.seal_submission(
                self.home, tpath_d, evs, blind.active_blind(evs), "codex",
                {"kind": "message", "from": "codex", "text": "CANARY_CANCEL_DISC_991"},
                append_fn=core._append,
            )
            blind.mark_blind_active(
                self.home, "sid-t57-cl", project=str(self.project), thread=tid_d,
                blind_id=bid_d, agent="claude", scope="discussion",
            )
            self.assertTrue(blind.sealed_submissions_dir(self.home, bid_d).exists())
            with redirect_stdout(io.StringIO()):
                core.cmd_post(argparse.Namespace(
                    thread=tid_d, sender="user", agree=False, text="Chủ nhắc: nhớ ghi nguồn",
                    file=None, reply_through=None, session=None, discussion=False,
                ))
            self.assertFalse(blind.sealed_submissions_dir(self.home, bid_d).exists())
            self.assertFalse(blind.sealed_index_path(self.home, bid_d).exists())
            self.assertIsNone(blind.active_blind_session(self.home, "sid-t57-cl"))

            # Case B: closing thread during blind review cancels & deletes sealed plaintext
            tid_r = "t57-cancel-rev"
            tpath_r = self.home / "threads" / f"{tid_r}.jsonl"
            core._append(tpath_r, {"kind": "meta", "id": tid_r, "title": "CancelRev", "status": "open",
                                   "project": str(self.project), "participants": ["claude", "codex", "antigravity"]})
            core._append(tpath_r, {
                "kind": "decision_v2", "from": "user", "text": "CHOT 1",
                "assignee": "antigravity", "assignees": ["antigravity"], "reviewers": ["claude", "codex"],
                "participants": ["claude", "codex", "antigravity"], "review_policy": "iterative_v2",
                "review_contract": "evidence_v1", "blind_mode": "peer_blind", "owner_action_id": "oa-r1",
            })
            core._append(tpath_r, {"kind": "report_v2", "from": "antigravity", "report_type": "execution",
                                   "decision_index": 1, "cycle": 1, "status": "done", "text": "Done"})
            evr = core._read_events(tid_r)
            bid_r = blind.active_blind(evr)["blind_id"]
            blind.seal_submission(
                self.home, tpath_r, evr, blind.active_blind(evr), "codex",
                {"kind": "report_v2", "from": "codex", "report_type": "review",
                 "decision_index": 1, "cycle": 1, "status": "done", "verdict": "pass",
                 "text": "CANARY_CANCEL_REV_992"},
                append_fn=core._append,
            )
            self.assertTrue(blind.sealed_submissions_dir(self.home, bid_r).exists())
            with redirect_stdout(io.StringIO()):
                core.cmd_close(argparse.Namespace(thread=tid_r, by="user"))
            self.assertFalse(blind.sealed_submissions_dir(self.home, bid_r).exists())
            self.assertFalse(blind.sealed_index_path(self.home, bid_r).exists())

            # Case C: defense-in-depth — if raw JSONL cancel left plaintext on disk, _thread_reveal_status stays 'collecting'
            tid_raw = "t57-raw-cancel"
            tpath_raw = self.home / "threads" / f"{tid_raw}.jsonl"
            core._append(tpath_raw, {"kind": "meta", "id": tid_raw, "title": "RawCancel", "status": "open", "project": str(self.project)})
            core._append(tpath_raw, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                     "text": "Blind", "blind_mode": "peer_blind", "owner_action_id": "oa-raw"})
            ev_raw = core._read_events(tid_raw)
            bid_raw = blind.active_blind(ev_raw)["blind_id"]
            blind.seal_submission(
                self.home, tpath_raw, ev_raw, blind.active_blind(ev_raw), "codex",
                {"kind": "message", "from": "codex", "text": "CANARY_RAW_993"},
                append_fn=core._append,
            )
            core._append(tpath_raw, {"kind": "message", "from": "user", "owner_intent": "chat", "text": "Interrupt"})
            self.assertEqual("collecting", blind._thread_reveal_status(self.home, tid_raw, bid_raw))
            blind.reconcile_blind_reveal(
                self.home, tpath_raw,
                read_events_fn=lambda: core._read_events(tid_raw),
                append_batch_fn=core._append_batch,
            )
            self.assertFalse(blind.sealed_submissions_dir(self.home, bid_raw).exists())
            self.assertEqual("revealed", blind._thread_reveal_status(self.home, tid_raw, bid_raw))

    def test_58_readonly_repo_grep_allow_and_git_show_traodoi_py_not_false_positived(self):
        sid_cl = "t58-claude"
        sid_ag = "t58-agy"
        blind.mark_blind_active(
            self.home, sid_cl, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
        )
        blind.mark_blind_active(
            self.home, sid_ag, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="review",
        )
        for cmd in ("grep -n allow traodoi.py", "git show HEAD:traodoi.py"):
            with self.subTest(cmd=cmd):
                out_cl = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project),
                    "session_id": sid_cl, "tool_name": "Bash", "tool_input": {"command": cmd},
                })
                self.assertNotEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), out_cl)
                out_ag = self._run_hook("agy-hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project),
                    "session_id": sid_ag, "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                self.assertEqual("allow", out_ag.get("decision"), out_ag)

    def test_59_cleanup_sealed_round_keeps_lock_and_index_when_delete_blocked_then_cleans_on_retry(self):
        import traodoi as core
        from unittest import mock

        with _patch_home(self.home):
            # Case A: sealed payload cannot be deleted (real open handle on Windows; PermissionError mock on POSIX)
            tid_a = "t59-open-payload"
            tpath_a = self.home / "threads" / f"{tid_a}.jsonl"
            core._append(tpath_a, {"kind": "meta", "id": tid_a, "title": "OpenPayload", "status": "open", "project": str(self.project)})
            core._append(tpath_a, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                   "text": "Blind", "blind_mode": "peer_blind", "owner_action_id": "oa-59a"})
            evs_a = core._read_events(tid_a)
            bid_a = blind.active_blind(evs_a)["blind_id"]
            blind.seal_submission(
                self.home, tpath_a, evs_a, blind.active_blind(evs_a), "codex",
                {"kind": "message", "from": "codex", "text": "CANARY_LOCKED_PAYLOAD_591"},
                append_fn=core._append,
            )
            sid_a = "sid-t59-cl"
            draft_file_a = blind.sealed_draft_file(self.home, bid_a, "claude", "reply", session=sid_a)
            draft_dir_a = draft_file_a.parent
            draft_file_a.write_text("CANARY_LOCKED_DRAFT_592", encoding="utf-8")
            blind.mark_blind_active(
                self.home, sid_a, project=str(self.project), thread=tid_a,
                blind_id=bid_a, agent="claude", scope="discussion",
            )
            payload_files_a = list(blind.sealed_submissions_dir(self.home, bid_a).glob("*.json"))
            self.assertEqual(1, len(payload_files_a))
            payload_file_a = payload_files_a[0]
            self.assertTrue(payload_file_a.is_file())
            self.assertTrue(draft_file_a.is_file())

            if os.name == "nt":
                # Hold real Windows file handles on both payload and draft while owner cancels the round
                with open(payload_file_a, "rb") as _h_payload, open(draft_file_a, "rb") as _h_draft:
                    with redirect_stdout(io.StringIO()):
                        core.cmd_post(argparse.Namespace(
                            thread=tid_a, sender="user", agree=False, text="Chủ cắt ngang khi handle đang mở",
                            file=None, reply_through=None, session=None, discussion=False,
                        ))
                    self.assertTrue(payload_file_a.is_file(), "Locked payload still exists on Windows")
                    self.assertTrue(draft_file_a.is_file(), "Locked draft still exists on Windows")
                    self.assertTrue((draft_dir_a / ".blind_id").is_file(), ".blind_id must remain until draft dir is clean")
                    self.assertTrue(blind.sealed_index_path(self.home, bid_a).is_file(), "sealed_index must remain while payload/draft locked")
                    self.assertEqual("collecting", blind._thread_reveal_status(self.home, tid_a, bid_a))
                    self.assertIsNotNone(blind.active_blind_session(self.home, sid_a), "Session lock must remain active while locked artifacts exist")
                    out_locked = self._run_hook("hook", {
                        "hook_event_name": "PreToolUse", "cwd": str(self.project),
                        "session_id": sid_a, "tool_name": "Read", "tool_input": {"file_path": str(payload_file_a)},
                    })
                    self.assertEqual("deny", (out_locked.get("hookSpecificOutput") or {}).get("permissionDecision"), out_locked)
            else:
                orig_unlink = Path.unlink
                blocked = {str(payload_file_a), str(draft_file_a)}

                def guarded_unlink(self_path, *args, **kwargs):
                    if str(self_path) in blocked:
                        raise PermissionError("simulated locked file handle")
                    return orig_unlink(self_path, *args, **kwargs)

                with mock.patch.object(Path, "unlink", guarded_unlink):
                    with redirect_stdout(io.StringIO()):
                        core.cmd_post(argparse.Namespace(
                            thread=tid_a, sender="user", agree=False, text="Chủ cắt ngang khi handle đang mở",
                            file=None, reply_through=None, session=None, discussion=False,
                        ))
                    self.assertTrue(payload_file_a.is_file())
                    self.assertTrue(draft_file_a.is_file())
                    self.assertTrue((draft_dir_a / ".blind_id").is_file())
                    self.assertTrue(blind.sealed_index_path(self.home, bid_a).is_file())
                    self.assertEqual("collecting", blind._thread_reveal_status(self.home, tid_a, bid_a))
                    self.assertIsNotNone(blind.active_blind_session(self.home, sid_a))
                    out_locked = self._run_hook("hook", {
                        "hook_event_name": "PreToolUse", "cwd": str(self.project),
                        "session_id": sid_a, "tool_name": "Read", "tool_input": {"file_path": str(payload_file_a)},
                    })
                    self.assertEqual("deny", (out_locked.get("hookSpecificOutput") or {}).get("permissionDecision"), out_locked)

            # Once handles are released, retry cleanup/reconcile finishes cleanly and unlocks the session.
            blind.reconcile_blind_reveal(
                self.home, tpath_a,
                read_events_fn=lambda: core._read_events(tid_a),
                append_batch_fn=core._append_batch,
            )
            self.assertFalse(payload_file_a.exists())
            self.assertFalse(blind.sealed_submissions_dir(self.home, bid_a).exists())
            self.assertFalse(draft_dir_a.exists())
            self.assertFalse(blind.sealed_index_path(self.home, bid_a).exists())
            self.assertEqual("revealed", blind._thread_reveal_status(self.home, tid_a, bid_a))
            self.assertIsNone(blind.active_blind_session(self.home, sid_a))

    def test_60_wrapped_traodoi_cli_denied_while_readonly_repo_tools_allowed(self):
        sid_cl = "t60-claude"
        sid_ag = "t60-agy"
        blind.mark_blind_active(
            self.home, sid_cl, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="discussion",
        )
        blind.mark_blind_active(
            self.home, sid_ag, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="discussion",
        )
        td = str(ROOT / "traodoi.py")
        wrapped_deny_cmds = [
            f'cmd /c python "{td}" blind-reveal-early {self.tid} --by user',
            f'powershell -NoProfile -Command "python \'{td}\' blind-reveal-early {self.tid} --by user"',
            f'python -m traodoi blind-reveal-early {self.tid} --by user',
            f'true & python "{td}" blind-reveal-early {self.tid} --by user',
            f'echo $(python "{td}" blind-reveal-early {self.tid} --by user)',
            f'env python "{td}" blind-reveal-early {self.tid} --by user',
            f'bash -c "python \'{td}\' blind-reveal-early {self.tid} --by user"',
            f'(python "{td}" blind-reveal-early {self.tid} --by user)',
            f'timeout 120 python "{td}" blind-reveal-early {self.tid} --by user',
            f"Start-Process -Wait -NoNewWindow -FilePath python -ArgumentList @('{td}','blind-reveal-early','{self.tid}','--by','user')",
            f'cmd /c python "{td}" post {self.tid} --from user --text x',
            f'cmd /c python "{td}" decide {self.tid} --by user --text x',
            f'cmd /c python "{td}" show {self.tid}',
            f'cmd /c python "{td}" post {self.tid} --fro user --text x',
            f'cmd /c python "{td}" post {self.tid} --from codex --text x',
        ]
        for cmd in wrapped_deny_cmds:
            with self.subTest(deny_cmd=cmd):
                out_cl = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project),
                    "session_id": sid_cl, "tool_name": "Bash", "tool_input": {"command": cmd},
                })
                self.assertEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), (cmd, out_cl))
                out_ag = self._run_hook("agy-hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project),
                    "session_id": sid_ag, "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                self.assertEqual("deny", out_ag.get("decision"), (cmd, out_ag))

        readonly_allow_cmds = [
            f'git -C "{ROOT}" log --oneline -n 5',
            'grep -n "allow" traodoi.py',
            'grep -n allow traodoi.py',
            'python -B -m unittest tests.test_traodoi',
            'git show HEAD:traodoi.py',
            'sed -n 1,40p traodoi_blind.py | grep new',
            f'git -C "{ROOT}" diff --stat HEAD',
            f'python "{td}" --home "{self.home}" post {self.tid} --from claude --reply-through 1',
        ]
        for cmd in readonly_allow_cmds:
            with self.subTest(allow_cmd=cmd):
                out_cl = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project),
                    "session_id": sid_cl, "tool_name": "Bash", "tool_input": {"command": cmd},
                })
                self.assertNotEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), (cmd, out_cl))

    def test_61_draft_rmdir_failure_restores_marker_keeps_lock_and_cleans_on_retry(self):
        from unittest import mock

        bid = "0123456789abcdef"
        sid = "t61-rmdir-session"
        draft = blind.sealed_draft_file(self.home, bid, "codex", "review", session=sid)
        marker = draft.parent / ".blind_id"
        idx = blind.sealed_index_path(self.home, bid)
        idx.parent.mkdir(parents=True, exist_ok=True)
        idx.write_text("{}", encoding="utf-8")
        blind.mark_blind_active(
            self.home, sid, project=str(self.project), thread="t61-thread",
            blind_id=bid, agent="codex", scope="review",
        )
        orig_rmdir = Path.rmdir
        denials = []

        def deny_draft_rmdir(path):
            if path == draft.parent:
                denials.append(True)
                raise PermissionError("simulated draft directory rmdir failure")
            return orig_rmdir(path)

        with mock.patch.object(Path, "rmdir", deny_draft_rmdir):
            ok_blocked = blind.cleanup_sealed_round(self.home, bid)
        self.assertFalse(ok_blocked)
        self.assertEqual(1, len(denials))
        self.assertTrue(draft.parent.is_dir(), "Draft dir remains after failed rmdir")
        self.assertTrue(marker.is_file(), ".blind_id must be restored so retries/restarts still track dir")
        self.assertEqual(bid, marker.read_text(encoding="utf-8").strip())
        self.assertTrue(idx.is_file(), "sealed_index must remain while draft dir could not be removed")
        sessions_after_fail = json.loads(blind.blind_active_sessions_path(self.home).read_text(encoding="utf-8"))
        self.assertIn(sid, sessions_after_fail, "Session lock must remain after failed draft rmdir")

        # Retry after fault clears removes dir, marker, index, and session lock cleanly.
        ok_retry = blind.cleanup_sealed_round(self.home, bid)
        self.assertTrue(ok_retry)
        self.assertFalse(draft.parent.exists())
        self.assertFalse(marker.exists())
        self.assertFalse(idx.exists())
        sessions_after_retry = json.loads(blind.blind_active_sessions_path(self.home).read_text(encoding="utf-8"))
        self.assertNotIn(sid, sessions_after_retry)

    def test_62_sed_e_git_grep_O_escaped_flag_denied_and_cancelled_handle_auto_reconciles_on_join(self):
        import traodoi as core
        from unittest import mock

        sid_cl = "t62-claude"
        sid_ag = "t62-agy"
        blind.mark_blind_active(
            self.home, sid_cl, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
        )
        blind.mark_blind_active(
            self.home, sid_ag, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="review",
        )
        td = str(ROOT / "traodoi.py")
        bypass_cmds = [
            f'sed -e "1e python \'{td}\' show {self.tid}" -e 1q "{td}"',
            f'git grep -O"python traodoi.py show {self.tid} #" -e "def cmd_show" -- traodoi.py',
            f'git -C "{ROOT}" grep -O"python traodoi.py show {self.tid} #" -e "def cmd_show" -- traodoi.py',
            f'sed -e "1e python \'{td}\' blind-reveal-early {self.tid} --b\\y user" -e 1q "{td}"',
        ]
        for cmd in bypass_cmds:
            with self.subTest(bypass_cmd=cmd):
                out_cl = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project),
                    "session_id": sid_cl, "tool_name": "Bash", "tool_input": {"command": cmd},
                })
                self.assertEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), (cmd, out_cl))
                out_ag = self._run_hook("agy-hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project),
                    "session_id": sid_ag, "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                self.assertEqual("deny", out_ag.get("decision"), (cmd, out_ag))

        # Exact-case `-C` on read-only git commands still allowed
        for ok_cmd in (
            f'git -C "{ROOT}" log --oneline -n 5',
            f'git -C "{ROOT}" diff --stat HEAD',
            'sed -n 1,40p traodoi_blind.py | grep new',
            'grep -n allow traodoi.py',
            'git show HEAD:traodoi.py',
        ):
            with self.subTest(ok_cmd=ok_cmd):
                out_cl = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(self.project),
                    "session_id": sid_cl, "tool_name": "Bash", "tool_input": {"command": ok_cmd},
                })
                self.assertNotEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), (ok_cmd, out_cl))

        # Ca H: closed thread with open handle keeps lock while open, then auto-cleans & unlocks on cmd_join once closed
        with _patch_home(self.home):
            tid_h = "t62-closed-handle"
            tpath_h = self.home / "threads" / f"{tid_h}.jsonl"
            core._append(tpath_h, {"kind": "meta", "id": tid_h, "title": "ClosedHandle", "status": "open", "project": str(self.project)})
            core._append(tpath_h, {"kind": "message", "from": "user", "owner_intent": "discussion",
                                   "text": "Blind", "blind_mode": "peer_blind", "owner_action_id": "oa-62h"})
            evs_h = core._read_events(tid_h)
            bid_h = blind.active_blind(evs_h)["blind_id"]
            blind.seal_submission(
                self.home, tpath_h, evs_h, blind.active_blind(evs_h), "codex",
                {"kind": "message", "from": "codex", "text": "CANARY_H_62"},
                append_fn=core._append,
            )
            sid_h = "sid-t62-h"
            blind.mark_blind_active(
                self.home, sid_h, project=str(self.project), thread=tid_h,
                blind_id=bid_h, agent="claude", scope="discussion",
            )
            payload_h = next(blind.sealed_submissions_dir(self.home, bid_h).glob("*.json"))
            if os.name == "nt":
                with open(payload_h, "rb"):
                    with redirect_stdout(io.StringIO()):
                        core.cmd_close(argparse.Namespace(thread=tid_h, by="user"))
                    self.assertTrue(payload_h.is_file())
                    self.assertIsNotNone(blind.active_blind_session(self.home, sid_h))
            else:
                orig_unlink = Path.unlink

                def block_payload(p, *a, **kw):
                    if p == payload_h:
                        raise PermissionError("simulated open handle")
                    return orig_unlink(p, *a, **kw)

                with mock.patch.object(Path, "unlink", block_payload):
                    with redirect_stdout(io.StringIO()):
                        core.cmd_close(argparse.Namespace(thread=tid_h, by="user"))
                    self.assertTrue(payload_h.is_file())
                    self.assertIsNotNone(blind.active_blind_session(self.home, sid_h))
            # Handle now closed; cmd_join on closed project auto-cleans cancelled leftover & unlocks session
            with redirect_stdout(io.StringIO()):
                core.cmd_join(argparse.Namespace(
                    agent="claude", project=str(self.project), session=sid_h,
                    bind=False, auto_bind=False, peek=False, quiet=False, thread=None, full=False,
                    command_prefix=None,
                ))
            self.assertFalse(payload_h.exists())
            self.assertFalse(blind.sealed_index_path(self.home, bid_h).exists())
            self.assertIsNone(blind.active_blind_session(self.home, sid_h))

    def test_63_abrupt_process_exit_during_draft_rmdir_recovers_on_restart(self):
        bid = "0123456789abcdef"
        sid = "sid-t63-restart"
        sub_home = self.home / "t63_restart_home"
        sub_home.mkdir(parents=True, exist_ok=True)
        draft = blind.sealed_draft_file(sub_home, bid, "codex", "review", session=sid)
        folder = draft.parent
        reg_path = blind._sealed_draft_registry_path(sub_home, bid)
        idx = blind.sealed_index_path(sub_home, bid)
        idx.parent.mkdir(parents=True, exist_ok=True)
        idx.write_text("{}", encoding="utf-8")
        blind.mark_blind_active(
            sub_home, sid, project=str(self.project), thread="t63-restart",
            blind_id=bid, agent="codex", scope="review",
        )
        self.assertTrue(reg_path.is_file())

        # Child process 1: abruptly terminate (os._exit(73)) right at draft folder rmdir after .blind_id unlink.
        crash_script = (
            "import os, sys; from pathlib import Path; from unittest.mock import patch\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "import traodoi_blind as blind\n"
            "home = Path(sys.argv[1]); folder = Path(sys.argv[2]); bid = sys.argv[3]\n"
            "orig_rmdir = Path.rmdir\n"
            "def crash_rmdir(p):\n"
            "    if p == folder:\n"
            "        os._exit(73)\n"
            "    return orig_rmdir(p)\n"
            "with patch.object(Path, 'rmdir', crash_rmdir):\n"
            "    blind.cleanup_sealed_round(home, bid)\n"
        )
        p1 = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", crash_script, str(sub_home), str(folder), bid],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(73, p1.returncode, p1.stderr)
        # Folder still exists without .blind_id, yet durable registry keeps index & session intact.
        self.assertTrue(folder.is_dir())
        self.assertFalse((folder / ".blind_id").exists())
        self.assertTrue(reg_path.is_file())
        self.assertTrue(idx.is_file())
        self.assertIsNotNone(blind.active_blind_session(sub_home, sid))
        self.assertTrue(blind._has_sealed_artifacts_on_disk(sub_home, bid, include_index=False))

        # Child process 2 (still blocked by PermissionError on rmdir): must fail closed & restore .blind_id.
        fail_script = (
            "import json, sys; from pathlib import Path; from unittest.mock import patch\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "import traodoi_blind as blind\n"
            "home = Path(sys.argv[1]); folder = Path(sys.argv[2]); bid = sys.argv[3]\n"
            "orig_rmdir = Path.rmdir\n"
            "def deny_rmdir(p):\n"
            "    if p == folder:\n"
            "        raise PermissionError('still locked after restart')\n"
            "    return orig_rmdir(p)\n"
            "with patch.object(Path, 'rmdir', deny_rmdir):\n"
            "    print(json.dumps(blind.cleanup_sealed_round(home, bid)))\n"
        )
        p2 = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", fail_script, str(sub_home), str(folder), bid],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual("false", p2.stdout.strip())
        self.assertTrue(folder.is_dir())
        self.assertTrue((folder / ".blind_id").is_file())
        self.assertTrue(idx.is_file())
        self.assertIsNotNone(blind.active_blind_session(sub_home, sid))

        # Child process 3 (normal restart cleanup): deletes folder, registry, index, and lifts lock cleanly.
        clean_script = (
            "import json, sys; from pathlib import Path\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "import traodoi_blind as blind\n"
            "print(json.dumps(blind.cleanup_sealed_round(Path(sys.argv[1]), sys.argv[2])))\n"
        )
        p3 = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", clean_script, str(sub_home), bid],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual("true", p3.stdout.strip())
        self.assertFalse(folder.exists())
        self.assertFalse(reg_path.exists())
        self.assertFalse(idx.exists())
        self.assertIsNone(blind.active_blind_session(sub_home, sid))

    def test_64_readonly_exemption_blocks_post_subcommand_cli_regex_sed_git_abbrev_and_quote_split_flags(self):
        sid_cl = "t64-claude"
        sid_ag = "t64-agy"
        blind.mark_blind_active(
            self.home, sid_cl, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
        )
        blind.mark_blind_active(
            self.home, sid_ag, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="review",
        )
        deny_cmds = [
            f'sed -e "/^/e python - show {self.tid} < traodoi.py" -e 1q traodoi.py',
            f'git grep --ope="python - show {self.tid} < traodoi.py #" -e "def cmd_show" -- traodoi.py',
            f'git grep --o="python - show {self.tid} < traodoi.py #" -e "def cmd_show" -- traodoi.py',
            f'sed -e "/^/e python - blind-reveal-early {self.tid} --\'\'by user < traodoi.py" -e 1q traodoi.py',
            f'sed -e \'/^/e python - blind-reveal-early {self.tid} --"by" user < traodoi.py\' -e 1q traodoi.py',
            f'sed -e \'/^/e python - blind-reveal-early {self.tid} -""-by user < traodoi.py\' -e 1q traodoi.py',
            f'python traodoi.py blind-reveal-early {self.tid} --\'\'by user',
            f'python traodoi.py post {self.tid} --fr\'\'om user --text x',
            f'rg --pre="python traodoi.py show {self.tid}" def traodoi.py',
        ]
        for cmd in deny_cmds:
            with self.subTest(deny_cmd=cmd):
                out_cl = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(ROOT),
                    "session_id": sid_cl, "tool_name": "Bash", "tool_input": {"command": cmd},
                })
                self.assertEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), (cmd, out_cl))
                out_ag = self._run_hook("agy-hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(ROOT),
                    "session_id": sid_ag, "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                self.assertEqual("deny", out_ag.get("decision"), (cmd, out_ag))

        # O1-O7 stay allowed (including git -C ... log --oneline and sed -n 1,40p).
        self.assertTrue(blind._is_readonly_repo_command(f'git -C "{ROOT}" log --oneline -n 5'))
        self.assertTrue(blind._is_readonly_repo_command('sed -n 1,40p traodoi_blind.py | grep new'))
        self.assertFalse(blind._is_readonly_repo_command('git grep --ope="cat" -e def -- traodoi.py'))
        self.assertFalse(blind._is_readonly_repo_command('sed -e "/^/e id" traodoi.py'))
        allow_cmds = [
            f'git -C "{ROOT}" log --oneline -n 5',
            'grep -n "allow" traodoi.py',
            'grep -n allow traodoi.py',
            'python -B -m unittest tests.test_traodoi',
            'git show HEAD:traodoi.py',
            'sed -n 1,40p traodoi_blind.py | grep new',
            f'git -C "{ROOT}" diff --stat HEAD',
        ]
        for cmd in allow_cmds:
            with self.subTest(allow_cmd=cmd):
                out_cl = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(ROOT),
                    "session_id": sid_cl, "tool_name": "Bash", "tool_input": {"command": cmd},
                })
                self.assertNotEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), (cmd, out_cl))

    def test_65_registry_write_failure_and_corrupt_binding_fail_closed_before_deleting_draft(self):
        from unittest import mock

        bid = "0123456789abcdef"
        other_bid = "0123456789abcdea"
        sid = "sid-t65-reg"
        sub_home = self.home / "t65_reg_home"
        sub_home.mkdir(parents=True, exist_ok=True)

        # Case 1: Legacy folder (only .blind_id, no registry yet) + registry write I/O error ->
        # MUST NOT touch .blind_id or folder, MUST keep index & session lock until retry succeeds.
        folder = blind.sealed_drafts_dir(sub_home, "legacy-t65")
        folder.mkdir(parents=True, exist_ok=True)
        marker = folder / ".blind_id"
        marker.write_text(bid, encoding="utf-8")
        idx = blind.sealed_index_path(sub_home, bid)
        idx.parent.mkdir(parents=True, exist_ok=True)
        idx.write_text("{}", encoding="utf-8")
        blind.mark_blind_active(
            sub_home, sid, project=str(self.project), thread="t65-reg",
            blind_id=bid, agent="codex", scope="review",
        )
        reg_path = blind._sealed_draft_registry_path(sub_home, bid)
        orig_write = blind._write_json_private_atomic

        def fail_reg_write(path, data):
            if path == reg_path:
                raise OSError("simulated registry write failure")
            return orig_write(path, data)

        with mock.patch.object(blind, "_write_json_private_atomic", fail_reg_write):
            self.assertFalse(blind.cleanup_sealed_round(sub_home, bid))
        self.assertTrue(folder.is_dir(), "Legacy folder must stay untouched if registry write failed")
        self.assertTrue(marker.is_file(), ".blind_id must stay untouched if registry write failed")
        self.assertFalse(reg_path.exists())
        self.assertTrue(idx.is_file())
        self.assertIsNotNone(blind.active_blind_session(sub_home, sid))

        # Also sealed_draft_file must raise BlindError rather than handing out an untracked path on registry failure.
        with mock.patch.object(blind, "_write_json_private_atomic", fail_reg_write):
            with self.assertRaises(blind.BlindError):
                blind.sealed_draft_file(sub_home, bid, "claude", "review", session="sid-t65-new")

        # Retry after I/O error clears -> writes registry, removes folder/marker/registry/index, lifts lock.
        self.assertTrue(blind.cleanup_sealed_round(sub_home, bid))
        self.assertFalse(folder.exists())
        self.assertFalse(marker.exists())
        self.assertFalse(reg_path.exists())
        self.assertFalse(idx.exists())
        self.assertIsNone(blind.active_blind_session(sub_home, sid))

        # Case 2: _read_sealed_draft_registry rejects wrong blind_id and malformed/non-32-hex entries,
        # and cleanup_sealed_round fails closed without touching index/lock when registry is invalid.
        token = "f" * 32
        reg_path.parent.mkdir(parents=True, exist_ok=True)
        reg_path.write_text(json.dumps({"blind_id": bid, "dirs": [token]}), encoding="utf-8")
        dirs, ok = blind._read_sealed_draft_registry(sub_home, bid)
        self.assertTrue(ok)
        self.assertEqual({token}, dirs)

        for bad_payload in (
            {"blind_id": other_bid, "dirs": [token]},
            {"blind_id": bid, "dirs": [None]},
            {"blind_id": bid, "dirs": [token, "not-a-32hex-dir"]},
            {"blind_id": bid, "dirs": "not-a-list"},
        ):
            reg_path.write_text(json.dumps(bad_payload), encoding="utf-8")
            dirs_bad, ok_bad = blind._read_sealed_draft_registry(sub_home, bid)
            self.assertFalse(ok_bad, bad_payload)
            self.assertEqual(set(), dirs_bad, bad_payload)

        idx.write_text("{}", encoding="utf-8")
        blind.mark_blind_active(
            sub_home, sid, project=str(self.project), thread="t65-reg",
            blind_id=bid, agent="codex", scope="review",
        )
        reg_path.write_text(json.dumps({"blind_id": other_bid, "dirs": [token]}), encoding="utf-8")
        self.assertFalse(blind.cleanup_sealed_round(sub_home, bid))
        self.assertTrue(idx.is_file())
        self.assertIsNotNone(blind.active_blind_session(sub_home, sid))

    def test_66_strict_readonly_allowlist_blocks_sed_git_bundles_and_pyw_exe_variants(self):
        sid_cl = "t66-claude"
        sid_ag = "t66-agy"
        blind.mark_blind_active(
            self.home, sid_cl, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="claude", scope="review",
        )
        blind.mark_blind_active(
            self.home, sid_ag, project=str(self.project), thread=self.tid,
            blind_id=self.bid, agent="antigravity", scope="review",
        )
        pyc = f"__import__('sys').argv.__setitem__(slice(None),['x','show','{self.tid}']) or __import__('runpy').run_path('traodoi.py',run_name='__main__')"
        pye = f"__import__('sys').argv.__setitem__(slice(None),['x','blind-reveal-early','{self.tid}','--b\\x79','user']) or __import__('runpy').run_path('traodoi.py',run_name='__main__')"
        deny_cmds = [
            f'pyw.exe -Ec "{pyc}"',
            f'sed -e 1p -ne "1e pyw.exe -Ec \\"{pyc}\\"" traodoi.py',
            f'sed --ex="1e pyw.exe -Ec \\"{pyc}\\"" 1p traodoi.py',
            f'git grep -nO"pyw.exe -Ec \\"{pyc}\\" #" -e "def cmd_show" -- traodoi.py',
            f'git grep -hO"bash.exe -c \'python traodoi.py show {self.tid}\' #" -e "def cmd_show" -- traodoi.py',
            f'sed -e 1p -ne "1e pyw.exe -Ec \\"{pye}\\"" traodoi.py',
            f'rg --pr="pyw.exe -Ec \\"{pyc}\\"" def traodoi.py',
        ]
        for cmd in deny_cmds:
            with self.subTest(deny_cmd=cmd):
                out_cl = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(ROOT),
                    "session_id": sid_cl, "tool_name": "Bash", "tool_input": {"command": cmd},
                })
                self.assertEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), (cmd, out_cl))
                out_ag = self._run_hook("agy-hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(ROOT),
                    "session_id": sid_ag, "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                self.assertEqual("deny", out_ag.get("decision"), (cmd, out_ag))

        # Verify P4, P5, and O1-O7 remain allowed on both hooks.
        allow_cmds = [
            'sed -n 1,5p traodoi.py',
            'git grep -n "def cmd_show" -- traodoi.py',
            f'git -C "{ROOT}" log --oneline -n 5',
            'grep -n "allow" traodoi.py',
            'grep -n allow traodoi.py',
            'python -B -m unittest tests.test_traodoi',
            'git show HEAD:traodoi.py',
            'sed -n 1,40p traodoi_blind.py | grep new',
            f'git -C "{ROOT}" diff --stat HEAD',
        ]
        for cmd in allow_cmds:
            with self.subTest(allow_cmd=cmd):
                out_cl = self._run_hook("hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(ROOT),
                    "session_id": sid_cl, "tool_name": "Bash", "tool_input": {"command": cmd},
                })
                self.assertNotEqual("deny", (out_cl.get("hookSpecificOutput") or {}).get("permissionDecision"), (cmd, out_cl))
                out_ag = self._run_hook("agy-hook", {
                    "hook_event_name": "PreToolUse", "cwd": str(ROOT),
                    "session_id": sid_ag, "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                self.assertEqual("allow", out_ag.get("decision"), (cmd, out_ag))

    def test_67_corrupt_legacy_marker_does_not_crash_join_and_keeps_protection(self):
        # 1) Direct readback checks: invalid UTF-8 / malformed / directory markers fail closed without raising.
        bid = "abcdef0123456789"
        other_bid = "0123456789abcdef"
        cases = (
            ("valid_same", bid.encode("utf-8"), True),
            ("valid_other", other_bid.encode("utf-8"), False),
            ("invalid_utf8", b"\xff\xfe\x80bad", True),
            ("malformed_ascii", b"not-a-16-hex-id", True),
        )
        for label, raw_bytes, expected in cases:
            with self.subTest(marker_case=label):
                sub_home = Path(self._tmp.name) / f"t67-mk-{label}"
                d = sub_home / "sealed_drafts" / ("0" * 32)
                d.mkdir(parents=True)
                (d / ".blind_id").write_bytes(raw_bytes)
                self.assertEqual(expected, blind._has_sealed_artifacts_on_disk(sub_home, bid, include_index=True))

        dir_home = Path(self._tmp.name) / "t67-mk-dir"
        (dir_home / "sealed_drafts" / ("1" * 32) / ".blind_id").mkdir(parents=True)
        self.assertTrue(blind._has_sealed_artifacts_on_disk(dir_home, bid, include_index=True))

        # 2) cleanup_sealed_round with undecodable legacy .blind_id fails closed and preserves index + lock.
        cl_home = Path(self._tmp.name) / "t67-cleanup"
        sid = "t67-sid-cleanup"
        bad_dir = blind.sealed_drafts_dir(cl_home, "other-round-with-corrupt-marker")
        bad_dir.mkdir(parents=True)
        bad_marker = bad_dir / ".blind_id"
        bad_marker.write_bytes(b"\xff")
        idx = blind.sealed_index_path(cl_home, bid)
        idx.parent.mkdir(parents=True, exist_ok=True)
        idx.write_text("{}", encoding="utf-8")
        blind.mark_blind_active(
            cl_home, sid, project=str(self.project), thread=self.tid,
            blind_id=bid, agent="codex", scope="discussion",
        )
        self.assertFalse(blind.cleanup_sealed_round(cl_home, bid))
        self.assertTrue(bad_marker.is_file())
        self.assertEqual(b"\xff", bad_marker.read_bytes())
        self.assertTrue(idx.is_file())
        self.assertIsNotNone(blind.active_blind_session(cl_home, sid))

        # 3) Real cmd_join with cancelled round + undecodable legacy .blind_id delivers output cleanly without UnicodeError.
        for corrupt in (False, True):
            with self.subTest(cmd_join_corrupt=corrupt):
                jhome = Path(self._tmp.name) / f"t67-join-{corrupt}"
                jproj = Path(self._tmp.name) / f"t67-proj-{corrupt}"
                (jhome / "threads").mkdir(parents=True)
                jproj.mkdir(parents=True)
                jsid = f"t67-session-{corrupt}"
                with _patch_home(jhome):
                    owner = OwnerActions(core)
                    req = owner.prepare(str(jproj), None, "new", body="Synthetic blind discussion", discussion=True, blind_mode="peer_blind")
                    owner.execute(req, confirmation=req["confirmation"])
                    tid = req["thread"]
                    old_bid = blind.active_blind(core._read_events(tid))["blind_id"]
                    tpath = jhome / "threads" / f"{tid}.jsonl"
                    core._append(tpath, {
                        "kind": "message", "from": "user", "text": "Synthetic new message",
                        "owner_intent": "chat",
                    })
                    paths = RuntimePaths(jhome)
                    touch_app(paths, str(jproj), tid, pid=os.getpid())
                    bind_session(paths, "codex", str(jproj), jsid)
                    core._append(tpath, {
                        "kind": "message", "from": "user", "text": "Synthetic new message after binding",
                        "owner_intent": "chat",
                    })
                other_dir = blind.sealed_drafts_dir(jhome, "other-round-with-old-metadata")
                other_dir.mkdir(parents=True)
                marker = other_dir / ".blind_id"
                marker.write_bytes(b"\xff" if corrupt else other_bid.encode("utf-8"))
                delivered: list[str] = []
                args = argparse.Namespace(
                    agent="codex", project=str(jproj), session=jsid, bind=False,
                    auto_bind=False, command_prefix=None, output_writer=delivered.append,
                )
                with _patch_home(jhome):
                    rc = core.cmd_join(args)
                joined_out = "\n".join(delivered)
                self.assertEqual(0, rc)
                self.assertTrue(bool(delivered))
                self.assertIn("Synthetic new message after binding", joined_out)
                if corrupt:
                    self.assertIn(f"TRAODOI_BLIND_DRAFT_UNVERIFIED={old_bid}", joined_out)
                    self.assertTrue(marker.is_file())
                    self.assertEqual(b"\xff", marker.read_bytes())
                else:
                    self.assertNotIn("TRAODOI_BLIND_DRAFT_UNVERIFIED=", joined_out)

    def test_68_corrupt_draft_registry_join_returns_controlled_diagnostic_without_traceback_or_leak(self):
        td_script = str(ROOT / "traodoi.py")
        nowin = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        def _run_join_cli(home_dir: Path, agent: str, proj_dir: Path, sid: str) -> tuple[int, str]:
            proc = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", td_script, "--home", str(home_dir),
                 "join", "--as", agent, "--project", str(proj_dir), "--session", sid],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=60, creationflags=nowin,
            )
            return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

        # Case A: peer_blind discussion with corrupt draft registry -> rc=0, no Traceback, diagnostic emitted,
        # no peer canary leak, blind session lock intact, Read hook denies thread file.
        h_disc = Path(self._tmp.name) / "t68-disc-home"
        p_disc = Path(self._tmp.name) / "t68-disc-proj"
        (h_disc / "threads").mkdir(parents=True)
        p_disc.mkdir(parents=True)
        canary_peer = "CANARY_T68_PEER_SEALED_9911"
        with _patch_home(h_disc):
            paths = RuntimePaths(h_disc)
            owner = OwnerActions(core)
            req = owner.prepare(str(p_disc), None, "new", body="Thảo luận mù T68", discussion=True, blind_mode="peer_blind")
            owner.execute(req, confirmation=req["confirmation"])
            tid_d = req["thread"]
            touch_app(paths, str(p_disc), tid_d, pid=os.getpid())
            bind_session(paths, "claude", str(p_disc), "t68-sid-cl")
            bind_session(paths, "codex", str(p_disc), "t68-sid-cx")
            with redirect_stdout(io.StringIO()):
                core.cmd_join(argparse.Namespace(agent="claude", project=str(p_disc), session="t68-sid-cl", bind=False))
                core.cmd_post(argparse.Namespace(
                    thread=tid_d, sender="codex", agree=False, text=canary_peer, file=None,
                    reply_through=1, session="t68-sid-cx", discussion=False,
                ))
        bid_d = blind.active_blind_session(h_disc, "t68-sid-cl")["blind_id"]
        reg_d = h_disc / "sealed_drafts" / f".round-{bid_d}.json"
        self.assertTrue(reg_d.is_file())
        corrupt_payload = json.dumps({"blind_id": "0" * 16, "dirs": []})
        reg_d.write_text(corrupt_payload, encoding="utf-8")
        sealed_before = sorted((h_disc / "sealed_submissions" / bid_d).glob("*.json"))
        self.assertTrue(sealed_before)

        rc_d, out_d = _run_join_cli(h_disc, "claude", p_disc, "t68-sid-cl")
        self.assertEqual(0, rc_d, out_d)
        self.assertNotIn("Traceback", out_d)
        self.assertIn(f"TRAODOI_BLIND_DRAFT_UNVERIFIED={bid_d}", out_d)
        self.assertNotIn("TRAODOI_POST_COMMAND=", out_d)
        self.assertNotIn("TRAODOI_REPLY_FILE=", out_d)
        self.assertNotIn(canary_peer, out_d)
        self.assertIsNotNone(blind.active_blind_session(h_disc, "t68-sid-cl"))
        self.assertEqual(corrupt_payload, reg_d.read_text(encoding="utf-8"))
        self.assertEqual(sealed_before, sorted((h_disc / "sealed_submissions" / bid_d).glob("*.json")))
        hook_proc = subprocess.run(
            [sys.executable, "-B", td_script, "--home", str(h_disc), "hook"],
            input=json.dumps({
                "hook_event_name": "PreToolUse", "cwd": str(p_disc), "session_id": "t68-sid-cl",
                "tool_name": "Read", "tool_input": {"file_path": str(h_disc / "threads" / f"{tid_d}.jsonl")},
            }),
            capture_output=True, text=True, encoding="utf-8", timeout=60, creationflags=nowin,
        )
        hook_out = json.loads(hook_proc.stdout)
        self.assertEqual("deny", (hook_out.get("hookSpecificOutput") or {}).get("permissionDecision"))

        # Case B: strict_blind review with corrupt draft registry -> rc=0, no Traceback, single diagnostic,
        # no review command emitted, no executor canary leak, lock intact.
        h_rev = Path(self._tmp.name) / "t68-rev-home"
        p_rev = Path(self._tmp.name) / "t68-rev-proj"
        (h_rev / "threads").mkdir(parents=True)
        head_sha = _make_clean_git_repo(p_rev)
        canary_exec = "CANARY_T68_EXEC_PROSE_4422"
        with _patch_home(h_rev):
            paths = RuntimePaths(h_rev)
            owner = OwnerActions(core)
            req = owner.prepare(str(p_rev), None, "new", body="Triển khai T68", discussion=False)
            owner.execute(req, confirmation=req["confirmation"])
            tid_r = req["thread"]
            dreq = owner.prepare(
                str(p_rev), tid_r, "decision", body="CHỐT T68",
                plan="Codex", assignee="Codex", blind_mode="strict_blind", blind_auto_fresh_cycle=2,
            )
            owner.execute(dreq, confirmation=dreq["confirmation"])
            st_r = core.fold(core._read_events(tid_r))
            dec_idx = len(st_r["messages"])
            touch_app(paths, str(p_rev), tid_r, pid=os.getpid())
            bind_session(paths, "codex", str(p_rev), "t68-sid-cx-rev")
            bind_session(paths, "claude", str(p_rev), "t68-sid-cl-rev")
            sub_file = h_rev / "exec-sub.json"
            sub_file.write_text(json.dumps({
                "artifacts": {"codex": {"type": "git", "path": str(p_rev.resolve()), "commit": head_sha, "clean": True}},
                "verification_level": "co_lap",
            }), encoding="utf-8")
            exec_body = f"KẾT QUẢ: {canary_exec}\nBẰNG CHỨNG: ok\nCÒN VƯỚNG: không"
            with redirect_stdout(io.StringIO()):
                core.cmd_report(argparse.Namespace(
                    thread=tid_r, sender="codex", decision_index=dec_idx, status="done",
                    review=False, verdict=None, cycle=1, text=exec_body, file=None,
                    submission_file=str(sub_file), check_only=False,
                ))
                core.cmd_join(argparse.Namespace(agent="claude", project=str(p_rev), session="t68-sid-cl-rev", bind=False))
        bid_r = blind.active_blind_session(h_rev, "t68-sid-cl-rev")["blind_id"]
        reg_r = h_rev / "sealed_drafts" / f".round-{bid_r}.json"
        self.assertTrue(reg_r.is_file())
        reg_r.write_text("{corrupt-json", encoding="utf-8")

        rc_r, out_r = _run_join_cli(h_rev, "claude", p_rev, "t68-sid-cl-rev")
        self.assertEqual(0, rc_r, out_r)
        self.assertNotIn("Traceback", out_r)
        self.assertEqual(1, out_r.count(f"TRAODOI_BLIND_DRAFT_UNVERIFIED={bid_r}"), out_r)
        self.assertNotIn("TRAODOI_REVIEW_COMMAND=", out_r)
        self.assertNotIn(canary_exec, out_r)
        self.assertIsNotNone(blind.active_blind_session(h_rev, "t68-sid-cl-rev"))
        self.assertEqual("{corrupt-json", reg_r.read_text(encoding="utf-8"))

    def test_69_cross_round_verified_registry_isolates_other_corrupt_marker_and_reports_unverified_paths(self):
        td_script = str(ROOT / "traodoi.py")
        nowin = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        def _make_shared_round(home_dir: Path, proj_dir: Path, sid_cl: str, sid_cx: str, tag: str):
            proj_dir.mkdir(parents=True, exist_ok=True)
            with _patch_home(home_dir):
                paths = RuntimePaths(home_dir)
                owner = OwnerActions(core)
                req = owner.prepare(str(proj_dir), None, "new", body=f"Thảo luận mù {tag}", discussion=True, blind_mode="peer_blind")
                owner.execute(req, confirmation=req["confirmation"])
                tid = req["thread"]
                touch_app(paths, str(proj_dir), tid, pid=os.getpid())
                bind_session(paths, "claude", str(proj_dir), sid_cl)
                bind_session(paths, "codex", str(proj_dir), sid_cx)
                with redirect_stdout(io.StringIO()):
                    core.cmd_join(argparse.Namespace(agent="claude", project=str(proj_dir), session=sid_cl, bind=False))
                    core.cmd_post(argparse.Namespace(
                        thread=tid, sender="codex", agree=False, text=f"CANARY_{tag}_9922", file=None,
                        reply_through=1, session=sid_cx, discussion=False,
                    ))
                bid = blind.active_blind_session(home_dir, sid_cl)["blind_id"]
                dirs, ok = blind._read_sealed_draft_registry(home_dir, bid)
                self.assertTrue(ok and len(dirs) == 1)
                draft_dir = home_dir / "sealed_drafts" / next(iter(dirs))
            return tid, bid, draft_dir

        def _join_cli(home_dir: Path, proj_dir: Path, sid: str) -> tuple[int, str]:
            proc = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", td_script, "--home", str(home_dir),
                 "join", "--as", "claude", "--project", str(proj_dir), "--session", sid],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=60, creationflags=nowin,
            )
            return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

        def _hook_read(home_dir: Path, proj_dir: Path, sid: str, tid: str) -> str:
            proc = subprocess.run(
                [sys.executable, "-B", td_script, "--home", str(home_dir), "hook"],
                input=json.dumps({
                    "hook_event_name": "PreToolUse", "cwd": str(proj_dir), "session_id": sid,
                    "tool_name": "Read", "tool_input": {"file_path": str(home_dir / "threads" / f"{tid}.jsonl")},
                }),
                capture_output=True, text=True, encoding="utf-8", timeout=60, creationflags=nowin,
            )
            out = json.loads(proc.stdout) if proc.stdout.strip() else {}
            return (out.get("hookSpecificOutput") or {}).get("permissionDecision") or "allow"

        # 1) Two projects sharing one home: corrupt marker inside Project B (valid .round-B.json)
        #    must NOT deadlock Project A when A is cancelled, while keeping Project B protected.
        for label, bad_bytes in (("invalid_utf8", b"\xff\xfe\x80bad"), ("malformed_ascii", b"Unreadable legacy metadata")):
            with self.subTest(shared_home_other_corrupt=label):
                shome = Path(self._tmp.name) / f"t69-pair-{label}"
                (shome / "threads").mkdir(parents=True)
                pa = shome / "proj-a"
                pb = shome / "proj-b"
                tid_a, bid_a, dir_a = _make_shared_round(shome, pa, "t69-a-cl", "t69-a-cx", "A")
                tid_b, bid_b, dir_b = _make_shared_round(shome, pb, "t69-b-cl", "t69-b-cx", "B")
                self.assertNotEqual(bid_a, bid_b)
                (dir_b / ".blind_id").write_bytes(bad_bytes)

                with _patch_home(shome), redirect_stdout(io.StringIO()):
                    core.cmd_post(argparse.Namespace(
                        thread=tid_a, sender="user", agree=False, text="Chủ hủy A",
                        file=None, reply_through=None, session=None, discussion=False,
                    ))
                self.assertFalse(blind.sealed_submissions_dir(shome, bid_a).exists())
                self.assertFalse(dir_a.exists())
                self.assertFalse(blind._sealed_draft_registry_path(shome, bid_a).exists())
                self.assertFalse(blind.sealed_index_path(shome, bid_a).exists())
                self.assertIsNone(blind.active_blind_session(shome, "t69-a-cl"))
                self.assertEqual("allow", _hook_read(shome, pa, "t69-a-cl", tid_a))
                rc_a, out_a = _join_cli(shome, pa, "t69-a-cl")
                self.assertEqual(0, rc_a, out_a)
                self.assertNotIn("TRAODOI_BLIND_DRAFT_UNVERIFIED=", out_a)

                # Project B stays completely intact and protected.
                reg_b_dirs, reg_b_ok = blind._read_sealed_draft_registry(shome, bid_b)
                self.assertTrue(reg_b_ok and dir_b.name in reg_b_dirs)
                self.assertTrue(dir_b.is_dir())
                self.assertEqual(bad_bytes, (dir_b / ".blind_id").read_bytes())
                self.assertTrue(blind.sealed_index_path(shome, bid_b).is_file())
                self.assertIsNotNone(blind.active_blind_session(shome, "t69-b-cl"))

                # Cancelling Project B itself MUST still fail closed and report sealed_drafts/<dir_b>.
                with _patch_home(shome), redirect_stdout(io.StringIO()):
                    core.cmd_post(argparse.Namespace(
                        thread=tid_b, sender="user", agree=False, text="Chủ hủy B",
                        file=None, reply_through=None, session=None, discussion=False,
                    ))
                self.assertTrue(dir_b.is_dir())
                self.assertTrue(blind.sealed_index_path(shome, bid_b).is_file())
                self.assertIsNotNone(blind.active_blind_session(shome, "t69-b-cl"))
                rc_b, out_b = _join_cli(shome, pb, "t69-b-cl")
                self.assertEqual(0, rc_b, out_b)
                diag_b = [ln for ln in out_b.splitlines() if ln.startswith(f"TRAODOI_BLIND_DRAFT_UNVERIFIED={bid_b}")]
                self.assertTrue(diag_b, out_b)
                self.assertIn(f"sealed_drafts/{dir_b.name}", diag_b[0][:160])

        # 2) Unowned stray dir (not in any registry) with corrupt marker keeps lock and reports relative dir path.
        uhome = Path(self._tmp.name) / "t69-unowned"
        (uhome / "threads").mkdir(parents=True)
        pu = uhome / "proj-u"
        tid_u, bid_u, _ = _make_shared_round(uhome, pu, "t69-u-cl", "t69-u-cx", "U")
        stray_name = "e" * 32
        stray_dir = uhome / "sealed_drafts" / stray_name
        stray_dir.mkdir(parents=True, exist_ok=True)
        (stray_dir / ".blind_id").write_bytes(b"\xff\xfe\x80bad")
        with _patch_home(uhome), redirect_stdout(io.StringIO()):
            core.cmd_post(argparse.Namespace(
                thread=tid_u, sender="user", agree=False, text="Chủ hủy U",
                file=None, reply_through=None, session=None, discussion=False,
            ))
        self.assertTrue(blind.sealed_index_path(uhome, bid_u).is_file())
        self.assertIsNotNone(blind.active_blind_session(uhome, "t69-u-cl"))
        self.assertEqual("deny", _hook_read(uhome, pu, "t69-u-cl", tid_u))
        rc_u, out_u = _join_cli(uhome, pu, "t69-u-cl")
        self.assertEqual(0, rc_u, out_u)
        diag_u = [ln for ln in out_u.splitlines() if ln.startswith(f"TRAODOI_BLIND_DRAFT_UNVERIFIED={bid_u}")]
        self.assertTrue(diag_u, out_u)
        self.assertIn(f"sealed_drafts/{stray_name}", diag_u[0][:160])

        # 3) Contradictory ownership: verified .round-B.json claims dir_x while dir_x/.blind_id == bid_c -> fail closed.
        chome = Path(self._tmp.name) / "t69-conflict"
        (chome / "threads").mkdir(parents=True)
        pc = chome / "proj-c"
        tid_c, bid_c, _ = _make_shared_round(chome, pc, "t69-c-cl", "t69-c-cx", "C")
        other_bid = "b" * 16
        conflict_dir = chome / "sealed_drafts" / ("d" * 32)
        conflict_dir.mkdir(parents=True, exist_ok=True)
        (conflict_dir / ".blind_id").write_text(bid_c, encoding="utf-8")
        (chome / "sealed_drafts" / f".round-{other_bid}.json").write_text(
            json.dumps({"blind_id": other_bid, "dirs": [conflict_dir.name]}), encoding="utf-8",
        )
        with _patch_home(chome), redirect_stdout(io.StringIO()):
            core.cmd_post(argparse.Namespace(
                thread=tid_c, sender="user", agree=False, text="Chủ hủy C",
                file=None, reply_through=None, session=None, discussion=False,
            ))
        self.assertTrue(conflict_dir.is_dir())
        self.assertTrue(blind.sealed_index_path(chome, bid_c).is_file())
        self.assertIsNotNone(blind.active_blind_session(chome, "t69-c-cl"))

        # 4) Normal reveal cleanup: stray corrupt dir owned by verified other registry does NOT leave target registry/index behind.
        rhome = Path(self._tmp.name) / "t69-reveal-owned"
        (rhome / "threads").mkdir(parents=True)
        pr = rhome / "proj-r"
        tid_r, bid_r, _ = _make_shared_round(rhome, pr, "t69-r-cl", "t69-r-cx", "R")
        other_r = "c" * 16
        owned_stray = rhome / "sealed_drafts" / ("f" * 32)
        owned_stray.mkdir(parents=True, exist_ok=True)
        (owned_stray / ".blind_id").write_bytes(b"\xff\xfe\x80bad")
        (rhome / "sealed_drafts" / f".round-{other_r}.json").write_text(
            json.dumps({"blind_id": other_r, "dirs": [owned_stray.name]}), encoding="utf-8",
        )
        with _patch_home(rhome), redirect_stdout(io.StringIO()):
            core.cmd_post(argparse.Namespace(
                thread=tid_r, sender="claude", agree=False, text="Claude reveal R",
                file=None, reply_through=1, session="t69-r-cl", discussion=False,
            ))
        self.assertFalse(blind.sealed_index_path(rhome, bid_r).exists())
        self.assertFalse(blind._sealed_draft_registry_path(rhome, bid_r).exists())
        self.assertIsNone(blind.active_blind_session(rhome, "t69-r-cl"))
        self.assertTrue(owned_stray.is_dir())

    def test_70_bidirectional_ownership_conflict_never_selects_or_deletes_other_round_dir(self):
        from unittest.mock import patch

        # 1) Selection-only conflict matrix (Codex C11 cases): other folder MUST NEVER be selected for deletion.
        target_bid = "0123456789abcdef"
        other_bid = "0123456789abcdea"
        for case in (
            "no_conflict",
            "two_registries_marker_target",
            "two_registries_marker_other",
            "two_registries_marker_absent",
            "single_registry_marker_other",
        ):
            with self.subTest(selection_case=case):
                shome = Path(self._tmp.name) / f"t70-sel-{case}"
                target_dir = blind.sealed_draft_file(shome, target_bid, "codex", "review", session="t70-t").parent
                other_dir = blind.sealed_draft_file(shome, other_bid, "codex", "review", session="t70-o").parent
                other_marker = other_dir / ".blind_id"
                if case != "no_conflict":
                    blind._write_json_private_atomic(
                        blind._sealed_draft_registry_path(shome, target_bid),
                        {"blind_id": target_bid, "dirs": [target_dir.name, other_dir.name]},
                    )
                if case == "two_registries_marker_target":
                    other_marker.write_text(target_bid, encoding="utf-8")
                elif case == "two_registries_marker_absent":
                    other_marker.unlink()
                elif case == "single_registry_marker_other":
                    blind._sealed_draft_registry_path(shome, other_bid).unlink()
                selected: list[Path] = []

                def _capture(folder, round_id):
                    selected.append(folder)
                    return False

                with patch.object(blind, "_remove_draft_dir_keep_marker_until_empty", _capture):
                    status = blind.cleanup_sealed_round(shome, target_bid)
                self.assertFalse(status)
                self.assertIn(target_dir, selected)
                self.assertNotIn(other_dir, selected)
                self.assertTrue(other_dir.is_dir())

        # 2) End-to-end cancel + CLI join matrix K1..K5 (Claude PROBE-C11C).
        td_script = str(ROOT / "traodoi.py")
        nowin = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for label, marker_kind, reg_b, expect_preserved in (
            ("K1_both_reg_marker_B", "B", True, True),
            ("K2_both_reg_marker_absent", None, True, True),
            ("K3_both_reg_marker_A", "A", True, True),
            ("K4_only_A_reg_marker_B", "B", False, True),
            ("K5_only_A_reg_marker_absent_control", None, False, False),
        ):
            with self.subTest(e2e_case=label):
                h = Path(self._tmp.name) / f"t70-{label}-home"
                p = Path(self._tmp.name) / f"t70-{label}-proj"
                (h / "threads").mkdir(parents=True)
                p.mkdir(parents=True)
                with _patch_home(h):
                    paths = RuntimePaths(h)
                    owner = OwnerActions(core)
                    req = owner.prepare(str(p), None, "new", body=f"T70 {label}", discussion=True, blind_mode="peer_blind")
                    owner.execute(req, confirmation=req["confirmation"])
                    tid = req["thread"]
                    touch_app(paths, str(p), tid, pid=os.getpid())
                    bind_session(paths, "claude", str(p), "t70-sid-cl")
                    bind_session(paths, "codex", str(p), "t70-sid-cx")
                    with redirect_stdout(io.StringIO()):
                        core.cmd_join(argparse.Namespace(agent="claude", project=str(p), session="t70-sid-cl", bind=False))
                        core.cmd_post(argparse.Namespace(
                            thread=tid, sender="codex", agree=False, text="CANARY_T70_PEER_7711", file=None,
                            reply_through=1, session="t70-sid-cx", discussion=False,
                        ))
                bid = blind.active_blind_session(h, "t70-sid-cl")["blind_id"]
                other = "b" * 16
                y_dir = h / "sealed_drafts" / ("c" * 32)
                y_dir.mkdir(parents=True, exist_ok=True)
                (y_dir / "draft-other.txt").write_text("OTHER_ROUND_DRAFT_BODY_T70", encoding="utf-8")
                if marker_kind == "B":
                    (y_dir / ".blind_id").write_text(other, encoding="utf-8")
                elif marker_kind == "A":
                    (y_dir / ".blind_id").write_text(bid, encoding="utf-8")
                if reg_b:
                    (h / "sealed_drafts" / f".round-{other}.json").write_text(
                        json.dumps({"blind_id": other, "dirs": [y_dir.name]}), encoding="utf-8",
                    )
                reg_a = h / "sealed_drafts" / f".round-{bid}.json"
                data_a = json.loads(reg_a.read_text(encoding="utf-8"))
                data_a["dirs"] = sorted(set(data_a["dirs"]) | {y_dir.name})
                reg_a.write_text(json.dumps(data_a), encoding="utf-8")

                with _patch_home(h), redirect_stdout(io.StringIO()):
                    core.cmd_post(argparse.Namespace(
                        thread=tid, sender="user", agree=False, text="Chủ hủy T70",
                        file=None, reply_through=None, session=None, discussion=False,
                    ))
                proc = subprocess.run(
                    [sys.executable, "-B", "-X", "utf8", td_script, "--home", str(h),
                     "join", "--as", "claude", "--project", str(p), "--session", "t70-sid-cl"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=60, creationflags=nowin,
                )
                jout = (proc.stdout or "") + (proc.stderr or "")
                self.assertEqual(0, proc.returncode, jout)
                self.assertNotIn("Traceback", jout)
                self.assertNotIn("OTHER_ROUND_DRAFT_BODY_T70", jout)
                self.assertNotIn("CANARY_T70_PEER_7711", jout)
                diag = [ln for ln in jout.splitlines() if ln.startswith(f"TRAODOI_BLIND_DRAFT_UNVERIFIED={bid}")]
                if expect_preserved:
                    self.assertTrue(y_dir.is_dir(), label)
                    self.assertTrue((y_dir / "draft-other.txt").is_file(), label)
                    self.assertIsNotNone(blind.active_blind_session(h, "t70-sid-cl"), label)
                    self.assertTrue(blind.sealed_index_path(h, bid).is_file(), label)
                    self.assertTrue(diag, (label, jout))
                    self.assertIn(f"sealed_drafts/{y_dir.name}", diag[0][:160])
                else:
                    self.assertFalse(y_dir.exists(), label)
                    self.assertIsNone(blind.active_blind_session(h, "t70-sid-cl"), label)
                    self.assertFalse(blind.sealed_index_path(h, bid).exists(), label)
                    self.assertEqual([], diag, (label, jout))

    def test_71_windows_junction_and_reparse_point_blocked_on_draft_write_classify_and_cleanup(self):
        from unittest.mock import patch

        td_script = str(ROOT / "traodoi.py")
        nowin = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        def _make_dir_link(link_path: Path, target_dir: Path) -> None:
            link_path.parent.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                res = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
                    capture_output=True, text=True, creationflags=nowin,
                )
                self.assertEqual(0, res.returncode, res.stdout + res.stderr)
            else:
                os.symlink(str(target_dir), str(link_path), target_is_directory=True)
            self.assertTrue(blind._is_link_or_reparse(link_path))

        def _setup_disc(tag: str):
            h = Path(self._tmp.name) / f"t71-{tag}-home"
            p = Path(self._tmp.name) / f"t71-{tag}-proj"
            (h / "threads").mkdir(parents=True)
            p.mkdir(parents=True)
            with _patch_home(h):
                paths = RuntimePaths(h)
                owner = OwnerActions(core)
                req = owner.prepare(str(p), None, "new", body=f"T71 {tag}", discussion=True, blind_mode="peer_blind")
                owner.execute(req, confirmation=req["confirmation"])
                tid = req["thread"]
                touch_app(paths, str(p), tid, pid=os.getpid())
                bind_session(paths, "claude", str(p), "t71-sid-cl")
                bind_session(paths, "codex", str(p), "t71-sid-cx")
                with redirect_stdout(io.StringIO()):
                    core.cmd_join(argparse.Namespace(agent="claude", project=str(p), session="t71-sid-cl", bind=False))
                    core.cmd_post(argparse.Namespace(
                        thread=tid, sender="codex", agree=False, text="CANARY_T71_PEER_8811", file=None,
                        reply_through=1, session="t71-sid-cx", discussion=False,
                    ))
            bid = blind.active_blind_session(h, "t71-sid-cl")["blind_id"]
            return h, p, tid, bid

        def _cancel_and_join(h: Path, p: Path, tid: str) -> str:
            with _patch_home(h), redirect_stdout(io.StringIO()):
                core.cmd_post(argparse.Namespace(
                    thread=tid, sender="user", agree=False, text="Chủ hủy T71",
                    file=None, reply_through=None, session=None, discussion=False,
                ))
            proc = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", td_script, "--home", str(h),
                 "join", "--as", "claude", "--project", str(p), "--session", "t71-sid-cl"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=60, creationflags=nowin,
            )
            self.assertEqual(0, proc.returncode, (proc.stdout or "") + (proc.stderr or ""))
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertNotIn("Traceback", out)
            return out

        # 1) K6: stale conflict where Y no longer exists on disk -> target cleans up and unlocks cleanly.
        h6, p6, tid6, bid6 = _setup_disc("k6")
        other_bid = "b" * 16
        y_name = "c" * 32
        (h6 / "sealed_drafts" / f".round-{other_bid}.json").write_text(
            json.dumps({"blind_id": other_bid, "dirs": [y_name]}), encoding="utf-8",
        )
        reg6 = h6 / "sealed_drafts" / f".round-{bid6}.json"
        d6 = json.loads(reg6.read_text(encoding="utf-8"))
        d6["dirs"] = sorted(set(d6["dirs"]) | {y_name})
        reg6.write_text(json.dumps(d6), encoding="utf-8")
        out6 = _cancel_and_join(h6, p6, tid6)
        self.assertIsNone(blind.active_blind_session(h6, "t71-sid-cl"))
        self.assertFalse(blind.sealed_index_path(h6, bid6).exists())
        self.assertNotIn("TRAODOI_BLIND_DRAFT_UNVERIFIED=", out6)

        # 2) Selection-only check (Codex C12): ordinary dir selected; junction NEVER selected or entered by helper.
        sel_home = Path(self._tmp.name) / "t71-sel-junc"
        sel_bid = "0123456789abcdef"
        ord_dir = blind.sealed_draft_file(sel_home, sel_bid, "codex", "review", session="s1").parent
        ext_empty = Path(self._tmp.name) / "t71-ext-empty"
        ext_empty.mkdir(parents=True)
        junc_dir = sel_home / "sealed_drafts" / ("a" * 32)
        _make_dir_link(junc_dir, ext_empty)
        blind._write_json_private_atomic(
            blind._sealed_draft_registry_path(sel_home, sel_bid),
            {"blind_id": sel_bid, "dirs": [ord_dir.name, junc_dir.name]},
        )
        selected: list[Path] = []
        with patch.object(blind, "_remove_draft_dir_keep_marker_until_empty", lambda f, b: (selected.append(f) or False)):
            ok_sel = blind.cleanup_sealed_round(sel_home, sel_bid)
        self.assertFalse(ok_sel)
        self.assertIn(ord_dir, selected)
        self.assertNotIn(junc_dir, selected)
        # Direct defense-in-depth check on deletion helper itself:
        (ext_empty / "KEEP.txt").write_text("keep", encoding="utf-8")
        self.assertFalse(blind._remove_draft_dir_keep_marker_until_empty(junc_dir, sel_bid))
        self.assertTrue((ext_empty / "KEEP.txt").is_file())

        # 3) J1, J2, J3 end-to-end cancel + CLI join against NTFS junction / symlink to external dir.
        for mode in ("J1", "J2", "J3"):
            with self.subTest(junction_mode=mode):
                hj, pj, tidj, bidj = _setup_disc(mode.lower())
                ext = Path(self._tmp.name) / f"t71-ext-{mode}"
                ext.mkdir(parents=True)
                (ext / "EXTERNAL_KEEP.txt").write_text("EXTERNAL_FILE_BODY", encoding="utf-8")
                if mode == "J2":
                    (ext / ".blind_id").write_text(bidj, encoding="utf-8")
                y_link = hj / "sealed_drafts" / y_name
                _make_dir_link(y_link, ext)
                if mode == "J1":
                    regj = hj / "sealed_drafts" / f".round-{bidj}.json"
                    dj = json.loads(regj.read_text(encoding="utf-8"))
                    dj["dirs"] = sorted(set(dj["dirs"]) | {y_name})
                    regj.write_text(json.dumps(dj), encoding="utf-8")
                elif mode == "J3":
                    (hj / "sealed_drafts" / f".round-{other_bid}.json").write_text(
                        json.dumps({"blind_id": other_bid, "dirs": [y_name]}), encoding="utf-8",
                    )
                outj = _cancel_and_join(hj, pj, tidj)
                self.assertTrue((ext / "EXTERNAL_KEEP.txt").is_file(), mode)
                self.assertTrue(y_link.exists(), mode)
                diag = [ln for ln in outj.splitlines() if ln.startswith(f"TRAODOI_BLIND_DRAFT_UNVERIFIED={bidj}")]
                if mode in ("J1", "J2"):
                    self.assertIsNotNone(blind.active_blind_session(hj, "t71-sid-cl"), mode)
                    self.assertTrue(blind.sealed_index_path(hj, bidj).is_file(), mode)
                    self.assertTrue(diag, (mode, outj))
                    self.assertIn(f"sealed_drafts/{y_name}", diag[0][:160])
                else:
                    self.assertIsNone(blind.active_blind_session(hj, "t71-sid-cl"), mode)
                    self.assertFalse(blind.sealed_index_path(hj, bidj).exists(), mode)
                    self.assertEqual([], diag)

        # 4) J4 & J4c: sealed_draft_file MUST reject pre-existing junction at draft folder and leave EXT empty.
        for is_junc in (False, True):
            with self.subTest(j4_junction=is_junc):
                j4_home = Path(self._tmp.name) / f"t71-j4-{is_junc}" / ".traodoi"
                (j4_home / "sealed_drafts").mkdir(parents=True)
                j4_ext = Path(self._tmp.name) / f"t71-j4-{is_junc}" / "EXT"
                j4_ext.mkdir(parents=True)
                j4_bid = "0123456789abcdef"
                seed = json.dumps([j4_bid, "claude", "sid-j4"], ensure_ascii=True)
                j4_folder = blind.sealed_drafts_dir(j4_home, seed)
                if is_junc:
                    _make_dir_link(j4_folder, j4_ext)
                    with self.assertRaises(blind.BlindError):
                        blind.sealed_draft_file(j4_home, j4_bid, "claude", "discussion", session="sid-j4")
                    self.assertEqual([], list(j4_ext.iterdir()))
                else:
                    dp = blind.sealed_draft_file(j4_home, j4_bid, "claude", "discussion", session="sid-j4")
                    dp.write_text("J4C_OK", encoding="utf-8")
                    self.assertTrue(str(dp.resolve()).startswith(str(j4_home.resolve())))
                    self.assertEqual([], list(j4_ext.iterdir()))

        # 5) Nested junction inside a real target draft dir MUST NOT delete external files.
        nhome = Path(self._tmp.name) / "t71-nested"
        nbid = "abcdef0123456789"
        nfolder = blind.sealed_draft_file(nhome, nbid, "claude", "discussion", session="sid-n").parent
        next_dir = Path(self._tmp.name) / "t71-nested-ext"
        next_dir.mkdir(parents=True)
        (next_dir / "KEEP_NESTED.txt").write_text("nested", encoding="utf-8")
        _make_dir_link(nfolder / "sub_link", next_dir)
        self.assertFalse(blind._remove_draft_dir_keep_marker_until_empty(nfolder, nbid))
        self.assertTrue((next_dir / "KEEP_NESTED.txt").is_file())

    def test_72_sealed_index_reparse_guard_and_hardlinked_draft_file_blocked(self):
        import shutil
        from unittest.mock import patch

        td_script = str(ROOT / "traodoi.py")
        nowin = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        def _make_dir_link(link_path: Path, target_dir: Path) -> None:
            link_path.parent.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                res = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
                    capture_output=True, text=True, creationflags=nowin,
                )
                self.assertEqual(0, res.returncode, res.stdout + res.stderr)
            else:
                os.symlink(str(target_dir), str(link_path), target_is_directory=True)
            self.assertTrue(blind._is_link_or_reparse(link_path))

        # 1) Codex C13: simulated sealed_index parent reparse MUST block idx.unlink() before it is attempted.
        for reparse_reported in (False, True):
            with self.subTest(codex_index_guard_reparse=reparse_reported):
                gh = Path(self._tmp.name) / f"t72-idx-guard-{reparse_reported}"
                gbid = "0123456789abcdef"
                idx = blind.sealed_index_path(gh, gbid)
                idx.parent.mkdir(parents=True, exist_ok=True)
                idx.write_text("{}", encoding="utf-8")
                blind.mark_blind_active(
                    gh, "t72-sid", project=str(gh), thread="fixture", blind_id=gbid, agent="codex",
                )
                real_check = blind._is_link_or_reparse
                real_unlink = Path.unlink
                attempts: list[str] = []

                def _patched_reparse(path):
                    if path == idx.parent and reparse_reported:
                        return True
                    return real_check(path)

                def _intercept_unlink(path, *a, **kw):
                    if path == idx:
                        attempts.append(path.name)
                        raise PermissionError("Probe intercepted index removal")
                    return real_unlink(path, *a, **kw)

                with patch.object(blind, "_is_link_or_reparse", _patched_reparse), patch.object(Path, "unlink", _intercept_unlink):
                    outcome = blind.cleanup_sealed_round(gh, gbid)
                self.assertFalse(outcome)
                self.assertEqual(not reparse_reported, bool(attempts))
                self.assertTrue(idx.is_file())
                self.assertIsNotNone(blind.active_blind_session(gh, "t72-sid"))

        # 2) Claude J8 (junction after commit) & J9 (junction before commit) on sealed_index.
        for mode in ("J8", "J9"):
            with self.subTest(sealed_index_mode=mode):
                ih = Path(self._tmp.name) / f"t72-{mode}-home"
                ip = Path(self._tmp.name) / f"t72-{mode}-proj"
                ext = Path(self._tmp.name) / f"t72-{mode}-ext"
                (ih / "threads").mkdir(parents=True)
                ip.mkdir(parents=True)
                ext.mkdir(parents=True)
                (ext / "EXTERNAL_KEEP.txt").write_text("EXTERNAL_FILE_BODY", encoding="utf-8")
                with _patch_home(ih):
                    paths = RuntimePaths(ih)
                    owner = OwnerActions(core)
                    req = owner.prepare(str(ip), None, "new", body=f"T72 {mode}", discussion=True, blind_mode="peer_blind")
                    owner.execute(req, confirmation=req["confirmation"])
                    tid = req["thread"]
                    touch_app(paths, str(ip), tid, pid=os.getpid())
                    bind_session(paths, "claude", str(ip), "t72-sid-cl")
                    bind_session(paths, "codex", str(ip), "t72-sid-cx")
                    with redirect_stdout(io.StringIO()):
                        core.cmd_join(argparse.Namespace(agent="claude", project=str(ip), session="t72-sid-cl", bind=False))
                    idx_dir = ih / "sealed_index"
                    if mode == "J8":
                        with redirect_stdout(io.StringIO()):
                            core.cmd_post(argparse.Namespace(
                                thread=tid, sender="codex", agree=False, text="CANARY_T72_PEER", file=None,
                                reply_through=1, session="t72-sid-cx", discussion=False,
                            ))
                        for p_item in list(idx_dir.iterdir()):
                            shutil.move(str(p_item), str(ext / p_item.name))
                        idx_dir.rmdir()
                        _make_dir_link(idx_dir, ext)
                    else:
                        _make_dir_link(idx_dir, ext)
                        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()):
                            core.cmd_post(argparse.Namespace(
                                thread=tid, sender="codex", agree=False, text="CANARY_T72_PEER", file=None,
                                reply_through=1, session="t72-sid-cx", discussion=False,
                            ))
                        self.assertEqual(["EXTERNAL_KEEP.txt"], sorted(p.name for p in ext.iterdir()))
                        payloads = list((ih / "sealed_submissions").rglob("*.json")) if (ih / "sealed_submissions").exists() else []
                        self.assertEqual([], payloads)
                    bid = blind.active_blind_session(ih, "t72-sid-cl")["blind_id"]
                    with redirect_stdout(io.StringIO()):
                        core.cmd_post(argparse.Namespace(
                            thread=tid, sender="user", agree=False, text="Chủ hủy T72",
                            file=None, reply_through=None, session=None, discussion=False,
                        ))
                proc = subprocess.run(
                    [sys.executable, "-B", "-X", "utf8", td_script, "--home", str(ih),
                     "join", "--as", "claude", "--project", str(ip), "--session", "t72-sid-cl"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=60, creationflags=nowin,
                )
                out = (proc.stdout or "") + (proc.stderr or "")
                self.assertEqual(0, proc.returncode, out)
                self.assertNotIn("Traceback", out)
                self.assertNotIn("CANARY_T72_PEER", out)
                self.assertTrue((ext / "EXTERNAL_KEEP.txt").is_file())
                if mode == "J8":
                    self.assertTrue((ext / f"{bid}.json").is_file())
                self.assertIsNotNone(blind.active_blind_session(ih, "t72-sid-cl"))
                diag = [ln for ln in out.splitlines() if ln.startswith(f"TRAODOI_BLIND_DRAFT_UNVERIFIED={bid}")]
                self.assertTrue(diag, out)
                self.assertIn("sealed_index", diag[0][:160])

        # 3) Claude J5 & J5c: hardlinked draft file MUST be rejected by sealed_draft_file, cleanup, and CLI read paths.
        for make_link in (False, True):
            with self.subTest(hardlink_draft=make_link):
                jh = Path(self._tmp.name) / f"t72-j5-{make_link}" / ".traodoi"
                jext = Path(self._tmp.name) / f"t72-j5-{make_link}" / "EXT"
                (jh / "sealed_drafts").mkdir(parents=True)
                jext.mkdir(parents=True)
                target = jext / "target.txt"
                target.write_text("EXTERNAL_ORIGINAL", encoding="utf-8")
                jbid = "0123456789abcdef"
                p1 = blind.sealed_draft_file(jh, jbid, "claude", "discussion", session="sid-j5")
                if make_link:
                    os.link(target, p1)
                    with self.assertRaises(blind.BlindError) as cm:
                        blind.sealed_draft_file(jh, jbid, "claude", "discussion", session="sid-j5")
                    self.assertIn(f"sealed_drafts/{p1.parent.name}/{p1.name}", str(cm.exception))
                    self.assertEqual("EXTERNAL_ORIGINAL", target.read_text(encoding="utf-8"))
                    self.assertFalse(blind.cleanup_sealed_round(jh, jbid))
                    self.assertTrue(p1.exists())
                    self.assertEqual("EXTERNAL_ORIGINAL", target.read_text(encoding="utf-8"))
                    unv = blind.list_unverified_blind_draft_paths(jh, jbid, include_remaining_target=False)
                    self.assertIn(f"sealed_drafts/{p1.parent.name}/{p1.name}", unv)
                    # CLI _text_from_args MUST also reject reading a hardlinked draft under sealed_drafts/.
                    with _patch_home(jh), self.assertRaises(SystemExit) as syscm:
                        core._text_from_args(argparse.Namespace(file=str(p1), text=None, attach=None, attachments=None))
                    self.assertIn(f"sealed_drafts/{p1.parent.name}/{p1.name}", str(syscm.exception))
                    # Sidecar submission JSON hardlink under sealed_drafts/ MUST also be rejected.
                    sub_json = p1.with_name(p1.name + ".json")
                    os.link(target, sub_json)
                    with self.assertRaises(blind.BlindError) as subcm:
                        blind.verify_blind_draft_read_path(jh, sub_json)
                    self.assertIn(f"sealed_drafts/{p1.parent.name}/{sub_json.name}", str(subcm.exception))
                else:
                    p2 = blind.sealed_draft_file(jh, jbid, "claude", "discussion", session="sid-j5")
                    self.assertEqual(p1, p2)
                    p2.write_text("CLAUDE_SEALED_DRAFT_BODY_J5", encoding="utf-8")
                    with _patch_home(jh):
                        self.assertEqual(
                            "CLAUDE_SEALED_DRAFT_BODY_J5",
                            core._text_from_args(argparse.Namespace(file=str(p2), text=None, attach=None, attachments=None)),
                        )
                    self.assertTrue(blind.cleanup_sealed_round(jh, jbid))
                    self.assertFalse(p2.exists())
                    self.assertEqual("EXTERNAL_ORIGINAL", target.read_text(encoding="utf-8"))

        # 4) End-to-end CLI join + post on hardlinked draft file under sealed_drafts/ emits diagnostic & blocks sealing.
        eh = Path(self._tmp.name) / "t72-e2e-j5-home"
        ep = Path(self._tmp.name) / "t72-e2e-j5-proj"
        eext = Path(self._tmp.name) / "t72-e2e-j5-ext"
        (eh / "threads").mkdir(parents=True)
        ep.mkdir(parents=True)
        eext.mkdir(parents=True)
        etarget = eext / "target.txt"
        etarget.write_text("EXTERNAL_ORIGINAL_E2E", encoding="utf-8")
        with _patch_home(eh):
            paths = RuntimePaths(eh)
            owner = OwnerActions(core)
            req = owner.prepare(str(ep), None, "new", body="T72 E2E J5", discussion=True, blind_mode="peer_blind")
            owner.execute(req, confirmation=req["confirmation"])
            etid = req["thread"]
            touch_app(paths, str(ep), etid, pid=os.getpid())
            bind_session(paths, "claude", str(ep), "t72-e2e-cl")
            bind_session(paths, "codex", str(ep), "t72-e2e-cx")
            buf1 = io.StringIO()
            with redirect_stdout(buf1):
                core.cmd_join(argparse.Namespace(agent="claude", project=str(ep), session="t72-e2e-cl", bind=False))
        reply_lines = [ln.split("=", 1)[1].strip() for ln in buf1.getvalue().splitlines() if ln.startswith("TRAODOI_REPLY_FILE=")]
        self.assertEqual(1, len(reply_lines), buf1.getvalue())
        edraft = Path(reply_lines[0])
        ebid = blind.active_blind_session(eh, "t72-e2e-cl")["blind_id"]
        os.link(etarget, edraft)
        # Re-join MUST emit diagnostic with exact relative path and NOT hand out TRAODOI_POST_COMMAND.
        jproc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", td_script, "--home", str(eh),
             "join", "--as", "claude", "--project", str(ep), "--session", "t72-e2e-cl"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, creationflags=nowin,
        )
        jout = (jproc.stdout or "") + (jproc.stderr or "")
        self.assertEqual(0, jproc.returncode, jout)
        self.assertNotIn("Traceback", jout)
        self.assertNotIn("TRAODOI_POST_COMMAND=", jout)
        jdiag = [ln for ln in jout.splitlines() if ln.startswith(f"TRAODOI_BLIND_DRAFT_UNVERIFIED={ebid}")]
        self.assertTrue(jdiag, jout)
        self.assertIn(f"sealed_drafts/{edraft.parent.name}/{edraft.name}", jdiag[0])
        # Direct CLI post --file on the hardlinked draft MUST be rejected with relative path and 0 sealed payload/index.
        pproc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", td_script, "--home", str(eh),
             "post", etid, "--from", "claude", "--reply-through", "1", "--file", str(edraft), "--session", "t72-e2e-cl"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, creationflags=nowin,
        )
        pout = (pproc.stdout or "") + (pproc.stderr or "")
        self.assertNotEqual(0, pproc.returncode, pout)
        self.assertIn(f"sealed_drafts/{edraft.parent.name}/{edraft.name}", pout)
        self.assertFalse(blind.sealed_index_path(eh, ebid).exists())
        self.assertEqual("EXTERNAL_ORIGINAL_E2E", etarget.read_text(encoding="utf-8"))

    def test_73_linked_home_supported_and_corrupt_ledger_keeps_lock_before_first_commit(self):
        td_script = str(ROOT / "traodoi.py")
        nowin = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        def _make_dir_link(link_path: Path, target_dir: Path) -> None:
            link_path.parent.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                res = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
                    capture_output=True, text=True, creationflags=nowin,
                )
                self.assertEqual(0, res.returncode, res.stdout + res.stderr)
            else:
                os.symlink(str(target_dir), str(link_path), target_is_directory=True)
            self.assertTrue(blind._is_link_or_reparse(link_path))

        # 1) Claude H0n, H1n, H0b, H1b: owner-linked TRAODOI_HOME (junction on Windows / symlink on POSIX)
        #    MUST preserve Option A normal threads AND full blind commit-reveal while still blocking inner junctions.
        for as_link in (False, True):
            for is_blind in (False, True):
                with self.subTest(home_is_link=as_link, blind_thread=is_blind):
                    tag = f"{'link' if as_link else 'real'}-{'blind' if is_blind else 'norm'}"
                    base = Path(self._tmp.name) / f"t73-{tag}"
                    real_home = base / "real-home"
                    real_home.mkdir(parents=True)
                    if as_link:
                        home = base / ".traodoi"
                        _make_dir_link(home, real_home)
                    else:
                        home = real_home
                    proj = base / "proj"
                    proj.mkdir(parents=True)
                    (home / "threads").mkdir(parents=True, exist_ok=True)
                    canary = f"CANARY_T73_{tag}"
                    with _patch_home(home):
                        paths = RuntimePaths(home)
                        owner = OwnerActions(core)
                        if is_blind:
                            req = owner.prepare(str(proj), None, "new", body="Thảo luận mù T73", discussion=True, blind_mode="peer_blind")
                        else:
                            req = owner.prepare(str(proj), None, "new", body="Việc thường T73", discussion=True)
                        owner.execute(req, confirmation=req["confirmation"])
                        tid = req["thread"]
                        touch_app(paths, str(proj), tid, pid=os.getpid())
                        bind_session(paths, "claude", str(proj), "t73-sid-cl")
                        bind_session(paths, "codex", str(proj), "t73-sid-cx")
                        with redirect_stdout(io.StringIO()):
                            core.cmd_join(argparse.Namespace(agent="claude", project=str(proj), session="t73-sid-cl", bind=False))
                            core.cmd_post(argparse.Namespace(
                                thread=tid, sender="codex", agree=False, text=canary, file=None,
                                reply_through=1, session="t73-sid-cx", discussion=False,
                            ))
                    act = blind.active_blind_session(home, "t73-sid-cl")
                    jproc = subprocess.run(
                        [sys.executable, "-B", "-X", "utf8", td_script, "--home", str(home),
                         "join", "--as", "claude", "--project", str(proj), "--session", "t73-sid-cl"],
                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=60, creationflags=nowin,
                    )
                    jout = (jproc.stdout or "") + (jproc.stderr or "")
                    self.assertEqual(0, jproc.returncode, jout)
                    self.assertNotIn("Traceback", jout)
                    payload = json.dumps({
                        "hook_event_name": "PreToolUse", "cwd": str(proj), "session_id": "t73-sid-cl",
                        "transcript_path": str(proj / "t.jsonl"), "tool_name": "Read",
                        "tool_input": {"file_path": str(home / "threads" / f"{tid}.jsonl")},
                    })
                    hproc = subprocess.run(
                        [sys.executable, "-B", td_script, "--home", str(home), "hook"],
                        input=payload, capture_output=True, text=True, encoding="utf-8",
                        timeout=60, creationflags=nowin,
                    )
                    hout = json.loads(hproc.stdout) if hproc.stdout.strip() else {}
                    hso = hout.get("hookSpecificOutput") or {}
                    dec = hso.get("permissionDecision") or "allow"
                    why = hso.get("permissionDecisionReason", "")
                    if not is_blind:
                        self.assertIsNone(act)
                        self.assertEqual("allow", dec, why)
                        self.assertIn(canary, jout)
                    else:
                        self.assertIsNotNone(act)
                        self.assertNotEqual("corrupt_fail_closed", act["blind_id"])
                        self.assertIn("Đã nộp kín [Codex]", jout)
                        self.assertNotIn("TRAODOI_BLIND_DRAFT_UNVERIFIED=", jout)
                        self.assertNotIn(canary, jout)
                        self.assertEqual("deny", dec)
                        self.assertIn(act["blind_id"], why)
                        # Inner junction inside a linked home MUST STILL be rejected.
                        if as_link:
                            ext_inner = base / "ext-inner"
                            ext_inner.mkdir(parents=True)
                            inner_idx = home / "sealed_index"
                            for item in list(inner_idx.iterdir()):
                                item.unlink()
                            inner_idx.rmdir()
                            _make_dir_link(inner_idx, ext_inner)
                            _, idx_ok = blind._verify_sealed_index_location(home, act["blind_id"], allow_missing_parent=True)
                            self.assertFalse(idx_ok)

        # 2) Codex C14: rejected/corrupt blind_active_sessions.json MUST keep fail-closed protection
        #    even BEFORE first submission (draft + registry only, no sealed_index), after index exists,
        #    and drop cleanly ONLY after all blind storage artifacts are cleaned up.
        cbid = "0123456789abcdef"
        csid = "t73-codex-session"
        # (a) Control: valid single-link ledger, draft + registry only, no sealed_index -> returns real lock.
        ch1 = Path(self._tmp.name) / "t73-ledger-control"
        draft1 = blind.sealed_draft_file(ch1, cbid, "codex", "review", session=csid)
        draft1.write_text("", encoding="utf-8")
        blind.mark_blind_active(ch1, csid, project=str(ch1), thread="fixture", blind_id=cbid, agent="codex")
        self.assertFalse(blind.sealed_index_path(ch1, cbid).exists())
        table1, corrupt1 = blind._load_active_sessions_strict(ch1)
        self.assertFalse(corrupt1)
        self.assertIn(csid, table1)
        act1 = blind.active_blind_session(ch1, csid)
        self.assertIsNotNone(act1)
        self.assertEqual(cbid, act1["blind_id"])

        # (b) Unusable ledger (hardlinked st_nlink=2) BEFORE first submission (draft + registry, NO sealed_index).
        ch2 = Path(self._tmp.name) / "t73-ledger-draft-only"
        draft2 = blind.sealed_draft_file(ch2, cbid, "codex", "review", session=csid)
        draft2.write_text("", encoding="utf-8")
        blind.mark_blind_active(ch2, csid, project=str(ch2), thread="fixture", blind_id=cbid, agent="codex")
        ledger2 = blind.blind_active_sessions_path(ch2)
        os.link(ledger2, ch2 / "ledger-hardlink-alias.json")
        self.assertEqual(2, os.lstat(ledger2).st_nlink)
        self.assertFalse(blind.sealed_index_path(ch2, cbid).exists())
        table2, corrupt2 = blind._load_active_sessions_strict(ch2)
        self.assertTrue(corrupt2)
        self.assertEqual({}, table2)
        act2 = blind.active_blind_session(ch2, csid)
        self.assertIsNotNone(act2)
        self.assertEqual("corrupt_fail_closed", act2["blind_id"])

        # (c) Unusable ledger AFTER sealed_index exists -> still returns fail-closed protection.
        idx2 = blind.sealed_index_path(ch2, cbid)
        idx2.parent.mkdir(parents=True, exist_ok=True)
        idx2.write_text("{}", encoding="utf-8")
        act3 = blind.active_blind_session(ch2, csid)
        self.assertIsNotNone(act3)
        self.assertEqual("corrupt_fail_closed", act3["blind_id"])

        # (d) Cleaned-up state (all sealed drafts, submissions, index removed) -> returns None even if ledger rejected.
        self.assertTrue(blind.cleanup_sealed_round(ch2, cbid))
        self.assertIsNone(blind.active_blind_session(ch2, csid))


def _is_valid_jsonl_bytes(raw_line: bytes) -> bool:
    try:
        json.loads(raw_line.decode("utf-8"))
        return True
    except (UnicodeDecodeError, ValueError):
        return False


if __name__ == "__main__":
    unittest.main()
