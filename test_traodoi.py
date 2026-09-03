import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import traodoi_bridge as bridge


class TraoDoiGovernanceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.script = Path(__file__).with_name("traodoi.py")
        self.env = os.environ.copy()
        self.env["TRAODOI_HOME"] = str(self.home)

    def run_cli(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, str(self.script), *args],
            cwd=self.script.parent,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if success and result.returncode != 0:
            self.fail(result.stdout + result.stderr)
        if not success and result.returncode == 0:
            self.fail("Lenh le ra phai bi tu choi: " + result.stdout)
        return result

    def new_thread(self, thread_id, *, max_rounds="3", decider="user"):
        self.run_cli(
            "new",
            "--id",
            thread_id,
            "--title",
            "Kiem thu quan tri",
            "--from",
            "user",
            "--decider",
            decider,
            "--max-rounds",
            max_rounds,
            "--debate",
            "--text",
            "Chu du an mo viec",
        )

    def events(self, thread_id):
        path = self.home / "threads" / f"{thread_id}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_agent_agree_waits_for_user_decider_instead_of_closing(self):
        self.new_thread("agent-agree")

        result = self.run_cli(
            "post",
            "agent-agree",
            "--from",
            "claude",
            "--agree",
            "--text",
            "Da kiem chung va dong y",
        )

        self.assertIn("cho nguoi chot", result.stdout.lower())
        show = self.run_cli("show", "agent-agree")
        self.assertIn("[open]", show.stdout)
        self.assertTrue(self.events("agent-agree")[-1]["agree"])

    def test_each_agent_can_answer_user_once_after_round_limit(self):
        self.new_thread("free-after-limit", max_rounds="1")
        for sender in ("claude", "codex"):
            self.run_cli(
                "post",
                "free-after-limit",
                "--from",
                sender,
                "--text",
                f"Tra loi dau cua {sender}",
            )
        for sender in ("claude", "codex"):
            self.run_cli(
                "post",
                "free-after-limit",
                "--from",
                sender,
                "--text",
                f"Phan bien cua {sender}",
            )
        self.assertIn("[awaiting_decision]", self.run_cli("show", "free-after-limit").stdout)
        self.run_cli(
            "post",
            "free-after-limit",
            "--from",
            "user",
            "--text",
            "Chu du an hoi them",
        )

        for sender in ("claude", "codex"):
            self.run_cli(
                "post",
                "free-after-limit",
                "--from",
                sender,
                "--text",
                f"Tra loi them cua {sender}",
            )
        denied = self.run_cli(
            "post",
            "free-after-limit",
            "--from",
            "codex",
            "--text",
            "Khong duoc loi dung luot mien phi",
            success=False,
        )

        self.assertIn("awaiting_decision", denied.stdout + denied.stderr)
        replies = [
            event
            for event in self.events("free-after-limit")
            if event.get("text", "").startswith("Tra loi them")
        ]
        self.assertEqual(2, len(replies))
        self.assertTrue(all(event["counts_round"] is False for event in replies))

    def test_closed_thread_still_blocks_agent_free_reply(self):
        self.new_thread("closed-is-absolute")
        self.run_cli(
            "decide",
            "closed-is-absolute",
            "--by",
            "user",
            "--text",
            "Chu du an chot",
        )

        denied = self.run_cli(
            "post",
            "closed-is-absolute",
            "--from",
            "codex",
            "--text",
            "Khong duoc noi sau khi dong",
            success=False,
        )

        self.assertIn("Thread da dong", denied.stdout + denied.stderr)

    def test_only_decider_agent_can_decide_but_user_keeps_override(self):
        self.new_thread("user-decides", decider="user")
        denied = self.run_cli(
            "decide",
            "user-decides",
            "--by",
            "claude",
            "--text",
            "Agent khong co quyen chot",
            success=False,
        )
        self.assertIn("nguoi chot", (denied.stdout + denied.stderr).lower())
        self.assertIn("[open]", self.run_cli("show", "user-decides").stdout)

        self.new_thread("agent-decides", decider="claude")
        self.run_cli(
            "decide",
            "agent-decides",
            "--by",
            "claude",
            "--text",
            "Dung nguoi chot",
        )
        self.assertIn("[closed]", self.run_cli("show", "agent-decides").stdout)

        self.new_thread("user-overrides", decider="claude")
        self.run_cli(
            "decide",
            "user-overrides",
            "--by",
            "user",
            "--text",
            "Chu du an luon co quyen chot",
        )
        self.assertIn("[closed]", self.run_cli("show", "user-overrides").stdout)

    def test_only_user_can_allow_debate_or_extend_rounds(self):
        self.run_cli(
            "new",
            "--id",
            "operator-controls",
            "--title",
            "Kiem thu quyen dieu phoi",
            "--from",
            "user",
            "--text",
            "Chua cho phep tranh luan",
        )

        for command in ("allow", "extend"):
            with self.subTest(command=command):
                denied = self.run_cli(
                    command,
                    "operator-controls",
                    success=False,
                )
                self.assertIn("--by", denied.stdout + denied.stderr)
                denied = self.run_cli(
                    command,
                    "operator-controls",
                    "--by",
                    "claude",
                    success=False,
                )
                self.assertIn("chu du an", (denied.stdout + denied.stderr).lower())

        self.run_cli("allow", "operator-controls", "--by", "user")
        self.run_cli(
            "extend",
            "operator-controls",
            "--by",
            "user",
            "--rounds",
            "2",
        )
        show = self.run_cli("show", "operator-controls")
        self.assertIn("gioi han: 5 vong/ben", show.stdout)

    def test_agent_cannot_create_thread_with_itself_as_decider(self):
        denied = self.run_cli(
            "new",
            "--id",
            "self-decider",
            "--title",
            "Agent khong tu dat quyen chot",
            "--from",
            "claude",
            "--decider",
            "claude",
            "--text",
            "Tu mo viec",
            success=False,
        )

        self.assertIn("chu du an", (denied.stdout + denied.stderr).lower())
        self.assertFalse((self.home / "threads" / "self-decider.jsonl").exists())

        self.run_cli(
            "new",
            "--id",
            "user-appoints-agent",
            "--title",
            "Chu du an dat nguoi chot",
            "--from",
            "user",
            "--decider",
            "claude",
            "--text",
            "Chu du an mo viec",
        )
        self.assertIn(
            "nguoi chot: claude",
            self.run_cli("show", "user-appoints-agent").stdout.lower(),
        )

    def test_new_events_receive_monotonic_sequences_without_changing_governance(self):
        self.new_thread("sequenced")
        self.run_cli(
            "post",
            "sequenced",
            "--from",
            "claude",
            "--text",
            "Tra loi",
        )
        self.run_cli(
            "decide",
            "sequenced",
            "--by",
            "user",
            "--text",
            "Chot",
        )

        sequences = [event["event_seq"] for event in self.events("sequenced")]
        self.assertEqual(list(range(1, len(sequences) + 1)), sequences)
        self.assertIn("[closed]", self.run_cli("show", "sequenced").stdout)

    def test_read_reports_degraded_and_does_not_advance_on_corrupt_jsonl(self):
        self.new_thread("corrupt-read")
        cursor_path = self.home / "cursors" / "codex.json"
        cursor_path.parent.mkdir(parents=True, exist_ok=True)
        original = b'{"corrupt-read":0}\n'
        cursor_path.write_bytes(original)
        thread_path = self.home / "threads" / "corrupt-read.jsonl"
        with thread_path.open("a", encoding="utf-8") as handle:
            handle.write("{not-json}\n")

        result = self.run_cli("read", "--for", "codex", success=False)

        self.assertIn("DEGRADED", result.stdout + result.stderr)
        self.assertEqual(original, cursor_path.read_bytes())

    def test_unconfigured_runtime_is_a_true_wake_noop(self):
        self.new_thread("unbound-noop")

        self.assertFalse((self.home / "wake_outbox.json").exists())

    def test_new_post_and_decide_claim_only_recipient_wakes(self):
        project_root = self.home / "project"
        channel_id = "channel-1"
        self.env["TRAODOI_PROJECT_ROOT"] = str(project_root)
        self.env["TRAODOI_CHANNEL_ID"] = channel_id
        paths = bridge.RuntimePaths(home=self.home)
        registry = bridge.BindingRegistry(paths.bindings_path)
        for agent in ("claude", "codex"):
            registry.bind(
                project_root,
                channel_id,
                agent,
                f"session-{agent}",
                now=100.0,
            )
        bridge.AppLease.acquire(
            paths.app_lease_path,
            self.home / "bus",
            pid=os.getpid(),
        )
        outbox = bridge.WakeOutbox(paths.wake_outbox_path)

        self.new_thread("wake-integration")
        initial = list(bridge.read_mapping(paths.wake_outbox_path)["wakes"].values())
        self.assertEqual({"claude", "codex"}, {record["agent"] for record in initial})
        self.assertTrue(all(record["upto_event"] == 2 for record in initial))
        for record in initial:
            self.assertTrue(
                outbox.clear_wake(
                    channel_id,
                    record["agent"],
                    record["generation"],
                    wake_id=record["wake_id"],
                )
            )

        self.run_cli(
            "post",
            "wake-integration",
            "--from",
            "claude",
            "--text",
            "Tra loi",
        )
        after_post = list(bridge.read_mapping(paths.wake_outbox_path)["wakes"].values())
        self.assertEqual(1, len(after_post))
        self.assertEqual("codex", after_post[0]["agent"])
        self.assertEqual(3, after_post[0]["upto_event"])
        self.assertTrue(
            outbox.clear_wake(
                channel_id,
                "codex",
                after_post[0]["generation"],
                wake_id=after_post[0]["wake_id"],
            )
        )

        self.run_cli(
            "decide",
            "wake-integration",
            "--by",
            "user",
            "--text",
            "Chot",
        )
        after_decide = list(bridge.read_mapping(paths.wake_outbox_path)["wakes"].values())
        self.assertEqual({"claude", "codex"}, {record["agent"] for record in after_decide})
        self.assertTrue(all(record["upto_event"] == 4 for record in after_decide))

    def test_wake_bookkeeping_failure_warns_but_keeps_durable_message(self):
        project_root = self.home / "project"
        channel_id = "channel-1"
        self.env["TRAODOI_PROJECT_ROOT"] = str(project_root)
        self.env["TRAODOI_CHANNEL_ID"] = channel_id
        paths = bridge.RuntimePaths(home=self.home)
        bridge.BindingRegistry(paths.bindings_path).bind(
            project_root,
            channel_id,
            "codex",
            "session-codex",
            now=100.0,
        )
        bridge.AppLease.acquire(
            paths.app_lease_path,
            self.home / "bus",
            pid=os.getpid(),
        )
        paths.wake_outbox_path.write_text("[]", encoding="utf-8")

        result = self.run_cli(
            "new",
            "--id",
            "degraded-wake",
            "--title",
            "Kiem thu warning",
            "--from",
            "user",
            "--text",
            "Tin van phai ben",
        )

        self.assertIn("DEGRADED", result.stdout + result.stderr)
        messages = [event for event in self.events("degraded-wake") if event["kind"] == "message"]
        self.assertEqual(["Tin van phai ben"], [message["text"] for message in messages])
        self.assertEqual([], json.loads(paths.wake_outbox_path.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
