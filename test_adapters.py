import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import traodoi_bridge as bridge


class AdapterStateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.paths = bridge.RuntimePaths(home=Path(self.temp_dir.name))
        self.project = self.paths.home / "project"
        self.channel = "channel one/unsafe"
        self.registry = bridge.BindingRegistry(self.paths.bindings_path)
        self.binding = self.registry.bind(
            self.project,
            self.channel,
            "codex",
            "codex-session",
            adapter_receipt={"verified": False, "healthy": False},
            now=100.0,
        )
        self.lease = bridge.AppLease.acquire(
            self.paths.app_lease_path,
            self.paths.bus_path,
            pid=os.getpid(),
            now=100.0,
        )
        self.outbox = bridge.WakeOutbox(self.paths.wake_outbox_path)

    def claim(self, upto=10, now=100.0):
        return self.outbox.claim_wake(
            self.channel,
            "codex",
            self.binding["generation"],
            upto_event=upto,
            now=now,
        )

    def dispatch(self, *, runner, now=100.0, resolver=lambda _name: "C:/fake/codex.exe"):
        self.lease.heartbeat(now=now)
        return bridge.dispatch_codex_pending_once(
            self.paths,
            project_root=self.project,
            channel_id=self.channel,
            expected_session_id=self.binding["session_id"],
            expected_generation=self.binding["generation"],
            resolve_binary=resolver,
            runner=runner,
            now=now,
            process_alive=lambda _pid: True,
        )

    def test_receipt_update_is_owner_and_generation_cas(self):
        receipt = {
            "adapter": "codex_queue",
            "session_id": "codex-session",
            "generation": 1,
            "verified": True,
            "healthy": True,
            "checked_at": 101.0,
            "binary": "C:/fake/codex.exe",
        }

        self.assertFalse(
            self.registry.update_adapter_receipt(
                self.project,
                self.channel,
                "codex",
                expected_session_id="stale-session",
                expected_generation=1,
                adapter_receipt=receipt,
                now=101.0,
            )
        )
        self.assertTrue(
            self.registry.update_adapter_receipt(
                self.project,
                self.channel,
                "codex",
                expected_session_id="codex-session",
                expected_generation=1,
                adapter_receipt=receipt,
                now=101.0,
            )
        )
        updated = self.registry.get(self.project, self.channel, "codex")
        self.assertEqual(receipt, updated["adapter_receipt"])
        self.assertEqual(101.0, updated["last_seen"])

    def test_outbox_dispatch_failure_and_coverage_are_exact_cas(self):
        wake = self.claim()
        self.assertFalse(
            self.outbox.mark_dispatched(
                self.channel,
                "codex",
                1,
                wake_id="wrong",
                now=101.0,
            )
        )
        self.assertTrue(
            self.outbox.mark_failed(
                self.channel,
                "codex",
                1,
                wake_id=wake["wake_id"],
                error="exit 7",
                now=101.0,
            )
        )
        pending = self.outbox.pending_wake(
            self.channel, "codex", 1, now=101.5
        )
        self.assertIsNone(pending)
        pending = self.outbox.pending_wake(
            self.channel, "codex", 1, now=102.0
        )
        self.assertEqual(1, pending["attempts"])
        self.assertEqual(102.0, pending["next_retry_at"])
        self.assertFalse(
            self.outbox.acknowledge_covered(
                self.channel, "codex", 1, upto_event=9
            )
        )
        self.assertTrue(
            self.outbox.acknowledge_covered(
                self.channel, "codex", 1, upto_event=10
            )
        )

    def test_codex_success_uses_exact_argv_and_short_safe_token(self):
        self.claim()
        calls = []

        def runner(argv, **kwargs):
            calls.append((argv, kwargs))
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        result = self.dispatch(runner=runner)

        self.assertEqual("dispatched", result["state"])
        self.assertEqual(1, len(calls))
        self.assertEqual(
            [
                "C:/fake/codex.exe",
                "queue",
                "--thread",
                "codex-session",
                "--message",
                "[TRAODOI_WAKE] channel=channel_one_unsafe upto=10; run standalone traodoi join now",
            ],
            calls[0][0],
        )
        self.assertIsNot(calls[0][1].get("shell"), True)
        persisted = self.registry.get(self.project, self.channel, "codex")
        self.assertEqual(
            {
                "adapter": "codex_queue",
                "session_id": "codex-session",
                "generation": 1,
                "verified": True,
                "healthy": True,
                "checked_at": 100.0,
                "binary": "C:/fake/codex.exe",
            },
            persisted["adapter_receipt"],
        )
        self.assertEqual(
            "dispatched",
            self.outbox.get_wake(self.channel, "codex", 1)["state"],
        )

    def test_nonzero_exit_uses_bounded_exponential_backoff(self):
        self.claim()
        calls = []

        def runner(argv, **kwargs):
            calls.append(argv)
            return SimpleNamespace(returncode=7, stdout="secret", stderr="raw")

        now = 100.0
        delays = []
        for _attempt in range(7):
            result = self.dispatch(runner=runner, now=now)
            self.assertEqual("failed", result["state"])
            wake = self.outbox.get_wake(self.channel, "codex", 1)
            delays.append(wake["next_retry_at"] - now)
            self.assertNotIn("secret", wake["last_error"])
            self.assertNotIn("raw", wake["last_error"])
            now = wake["next_retry_at"]

        self.assertEqual([1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0], delays)
        self.assertEqual(7, len(calls))
        self.assertIsNone(
            self.outbox.pending_wake(self.channel, "codex", 1, now=now - 0.1)
        )
        receipt = self.registry.get(self.project, self.channel, "codex")[
            "adapter_receipt"
        ]
        self.assertTrue(receipt["verified"])
        self.assertFalse(receipt["healthy"])
        self.assertEqual("codex queue exited 7", receipt["error"])

    def test_timeout_is_ambiguous_and_never_automatically_retried(self):
        self.claim()
        calls = []

        def runner(argv, **kwargs):
            calls.append(argv)
            raise subprocess.TimeoutExpired(argv, 10)

        first = self.dispatch(runner=runner, now=100.0)
        second = self.dispatch(runner=runner, now=10_000.0)

        self.assertEqual("ambiguous", first["state"])
        self.assertIsNone(second)
        self.assertEqual(1, len(calls))
        wake = self.outbox.get_wake(self.channel, "codex", 1)
        self.assertEqual("ambiguous", wake["state"])
        self.assertIsNone(wake["next_retry_at"])
        coalesced = self.outbox.claim_wake(
            self.channel, "codex", 1, upto_event=11, now=20_000.0
        )
        self.assertFalse(coalesced["created"])
        self.assertEqual(wake["wake_id"], coalesced["wake_id"])
        self.assertEqual("ambiguous", coalesced["state"])
        self.assertEqual(11, coalesced["upto_event"])

    def test_missing_binary_degrades_without_runner_and_stale_identity_noops(self):
        self.claim()
        calls = []

        def runner(argv, **kwargs):
            calls.append(argv)
            raise AssertionError("runner must not be called")

        missing = self.dispatch(runner=runner, resolver=lambda _name: None)
        stale = bridge.dispatch_codex_pending_once(
            self.paths,
            project_root=self.project,
            channel_id=self.channel,
            expected_session_id="other",
            expected_generation=1,
            resolve_binary=lambda _name: "C:/fake/codex.exe",
            runner=runner,
            now=1_000.0,
            process_alive=lambda _pid: True,
        )

        self.assertEqual("failed", missing["state"])
        self.assertIsNone(stale)
        self.assertEqual([], calls)
        receipt = self.registry.get(self.project, self.channel, "codex")[
            "adapter_receipt"
        ]
        self.assertFalse(receipt["healthy"])
        self.assertEqual("codex executable was not found", receipt["error"])

    def test_unknown_runner_outcome_is_ambiguous_without_raw_error_or_retry(self):
        self.claim()

        def runner(_argv, **_kwargs):
            raise RuntimeError("raw secret from runner")

        result = self.dispatch(runner=runner)

        self.assertEqual("ambiguous", result["state"])
        wake = self.outbox.get_wake(self.channel, "codex", 1)
        self.assertEqual("ambiguous", wake["state"])
        self.assertNotIn("raw secret", wake["last_error"])


class ClaudeHookTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.paths = bridge.RuntimePaths(home=Path(self.temp_dir.name))
        self.project = self.paths.home / "project with spaces"
        self.project.mkdir()
        self.channel = "channel-1"
        bridge.save_app_context(self.paths, self.project, self.channel)
        self.lease = bridge.AppLease.acquire(
            self.paths.app_lease_path,
            self.paths.bus_path,
            pid=os.getpid(),
        )
        self.registry = bridge.BindingRegistry(self.paths.bindings_path)
        self.binding = self.registry.bind(
            self.project,
            self.channel,
            "claude",
            "claude-session",
            adapter_receipt={"verified": False, "healthy": False},
        )
        self.payload = {
            "hook_event_name": "SessionStart",
            "session_id": "claude-session",
            "cwd": str(self.project),
            "source": "startup",
        }

    def test_session_start_returns_bounded_context_and_exact_healthy_receipt(self):
        from hooks import claude_session_start

        now = self.binding["last_seen"] + 1.0
        result = claude_session_start.handle_session_start(
            self.payload,
            paths=self.paths,
            now=now,
            process_alive=lambda _pid: True,
        )

        hook_output = result["hookSpecificOutput"]
        self.assertEqual("SessionStart", hook_output["hookEventName"])
        context = hook_output["additionalContext"]
        self.assertLessEqual(len(context), 8_500)
        self.assertEqual("joined", __import__("json").loads(context)["status"])
        receipt = self.registry.get(self.project, self.channel, "claude")[
            "adapter_receipt"
        ]
        self.assertEqual(
            {
                "adapter": "claude_hooks",
                "session_id": "claude-session",
                "generation": 1,
                "verified": True,
                "healthy": True,
                "checked_at": now,
            },
            receipt,
        )

    def test_session_start_noops_without_state_theft_for_occupied_or_invalid_input(self):
        from hooks import claude_session_start

        before = self.paths.bindings_path.read_bytes()
        occupied = dict(self.payload, session_id="other-session")

        self.assertEqual(
            {},
            claude_session_start.handle_session_start(
                occupied,
                paths=self.paths,
                process_alive=lambda _pid: True,
            ),
        )
        self.assertEqual(before, self.paths.bindings_path.read_bytes())
        self.assertEqual(
            {},
            claude_session_start.handle_session_start(
                {"hook_event_name": "Wrong"}, paths=self.paths
            ),
        )

    def test_session_start_keeps_delivered_context_when_receipt_write_fails(self):
        from hooks import claude_session_start

        with patch.object(
            claude_session_start.BindingRegistry,
            "update_adapter_receipt",
            side_effect=OSError("receipt unavailable"),
        ):
            result = claude_session_start.handle_session_start(
                self.payload,
                paths=self.paths,
                process_alive=lambda _pid: True,
            )

        self.assertEqual(
            "joined",
            json.loads(result["hookSpecificOutput"]["additionalContext"])["status"],
        )

    def test_invalid_session_hook_subprocess_is_stdout_json_only(self):
        script = Path(__file__).with_name("hooks") / "claude_session_start.py"
        result = subprocess.run(
            [sys.executable, str(script)],
            input="not-json",
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "TRAODOI_HOME": str(self.paths.home)},
        )

        self.assertEqual(0, result.returncode)
        self.assertEqual("{}\n", result.stdout)
        self.assertEqual("", result.stderr)

    def _stop_payload(self):
        return {
            "hook_event_name": "Stop",
            "session_id": "claude-session",
            "cwd": str(self.project),
            "stop_hook_active": False,
        }

    def _append_message(self, sender):
        thread_path = self.paths.bus_path / "threads" / "thread-1.jsonl"
        return bridge.EventJournal(self.paths.event_sequence_path).append(
            thread_path,
            {"kind": "message", "from": sender, "text": "raw secret"},
        )

    def test_stop_dispatches_one_opponent_wake_and_same_wake_cannot_repeat(self):
        from hooks import claude_stop

        upto = self._append_message("codex")
        wake = bridge.WakeOutbox(self.paths.wake_outbox_path).claim_wake(
            self.channel, "claude", 1, upto_event=upto
        )

        first = claude_stop.wait_for_claude_wake(
            self._stop_payload(),
            paths=self.paths,
            max_wait=0,
            process_alive=lambda _pid: True,
        )
        second = claude_stop.wait_for_claude_wake(
            self._stop_payload(),
            paths=self.paths,
            max_wait=0,
            process_alive=lambda _pid: True,
        )

        self.assertTrue(first)
        self.assertFalse(second)
        persisted = bridge.WakeOutbox(self.paths.wake_outbox_path).get_wake(
            self.channel, "claude", 1
        )
        self.assertEqual(wake["wake_id"], persisted["wake_id"])
        self.assertEqual("dispatched", persisted["state"])

    def test_stop_suppresses_self_only_and_exits_after_app_close_or_generation_change(self):
        from hooks import claude_stop

        upto = self._append_message("claude")
        outbox = bridge.WakeOutbox(self.paths.wake_outbox_path)
        outbox.claim_wake(self.channel, "claude", 1, upto_event=upto)
        self.assertFalse(
            claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=0,
                process_alive=lambda _pid: True,
            )
        )

        self.lease.close()
        self.assertFalse(
            claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=10,
                process_alive=lambda _pid: True,
            )
        )

        self.lease = bridge.AppLease.acquire(
            self.paths.app_lease_path, self.paths.bus_path, pid=os.getpid()
        )
        self.registry.bind(
            self.project,
            self.channel,
            "claude",
            "new-session",
            takeover=True,
        )
        self.assertFalse(
            claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=10,
                process_alive=lambda _pid: True,
            )
        )

    def test_stop_singleton_prevents_a_second_waiter(self):
        from hooks import claude_stop

        lock_path = claude_stop.waiter_lock_path(
            self.paths, self.channel, "claude-session", 1
        )
        with bridge.try_process_lock(lock_path) as acquired:
            self.assertTrue(acquired)
            self.assertFalse(
                claude_stop.wait_for_claude_wake(
                    self._stop_payload(),
                    paths=self.paths,
                    max_wait=0,
                    process_alive=lambda _pid: True,
                )
            )


if __name__ == "__main__":
    unittest.main()
