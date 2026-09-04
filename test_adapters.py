import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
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
        self.outbox = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        )

    def claim(self, upto=10, now=100.0):
        return self.outbox.claim_wake(
            self.channel,
            "codex",
            self.binding["generation"],
            project_root=self.project,
            upto_event=upto,
            now=now,
        )

    def dispatch(
        self,
        *,
        runner,
        now=100.0,
        resolver=lambda _name: "C:/fake/codex.exe",
        version_probe=lambda _binary: "codex-cli test-version",
    ):
        self.lease.heartbeat(now=now)
        return bridge.dispatch_codex_pending_once(
            self.paths,
            project_root=self.project,
            channel_id=self.channel,
            expected_session_id=self.binding["session_id"],
            expected_generation=self.binding["generation"],
            resolve_binary=resolver,
            version_probe=version_probe,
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

    def test_older_failure_cannot_replace_newer_healthy_receipt(self):
        newer = {
            "adapter": "codex_queue",
            "session_id": "codex-session",
            "generation": 1,
            "verified": True,
            "healthy": True,
            "checked_at": 110.0,
            "binary": "C:/fake/codex.exe",
            "version": "codex-cli 1.0",
        }
        older = {
            **newer,
            "healthy": False,
            "checked_at": 105.0,
            "error": "older probe failed",
        }

        self.assertTrue(
            self.registry.update_adapter_receipt(
                self.project,
                self.channel,
                "codex",
                expected_session_id="codex-session",
                expected_generation=1,
                adapter_receipt=newer,
                now=110.0,
            )
        )
        self.assertFalse(
            self.registry.update_adapter_receipt(
                self.project,
                self.channel,
                "codex",
                expected_session_id="codex-session",
                expected_generation=1,
                adapter_receipt=older,
                now=120.0,
            )
        )
        self.assertEqual(
            newer,
            self.registry.get(self.project, self.channel, "codex")[
                "adapter_receipt"
            ],
        )

    def test_older_success_cannot_replace_newer_failed_receipt(self):
        newer = {
            "adapter": "codex_queue",
            "session_id": "codex-session",
            "generation": 1,
            "verified": True,
            "healthy": False,
            "checked_at": 110.0,
            "binary": "C:/fake/codex.exe",
            "version": "codex-cli 1.0",
            "error": "newer queue failure",
        }
        older = {
            "adapter": "codex_queue",
            "session_id": "codex-session",
            "generation": 1,
            "verified": True,
            "healthy": True,
            "checked_at": 105.0,
            "binary": "C:/fake/codex.exe",
            "version": "codex-cli 1.0",
        }

        self.assertTrue(
            self.registry.update_adapter_receipt(
                self.project,
                self.channel,
                "codex",
                expected_session_id="codex-session",
                expected_generation=1,
                adapter_receipt=newer,
                now=110.0,
            )
        )
        self.assertFalse(
            self.registry.update_adapter_receipt(
                self.project,
                self.channel,
                "codex",
                expected_session_id="codex-session",
                expected_generation=1,
                adapter_receipt=older,
                now=120.0,
            )
        )
        self.assertEqual(
            newer,
            self.registry.get(self.project, self.channel, "codex")[
                "adapter_receipt"
            ],
        )

    def test_outbox_dispatch_failure_and_coverage_are_exact_cas(self):
        wake = self.claim()
        self.assertFalse(
            self.outbox.mark_dispatched(
                self.channel,
                "codex",
                1,
                wake_id="wrong",
                dispatch_id="wrong",
                now=101.0,
            )
        )
        dispatch = self.outbox.begin_dispatch(
            self.channel,
            "codex",
            1,
            wake_id=wake["wake_id"],
            now=101.0,
        )
        self.assertTrue(
            self.outbox.mark_failed(
                self.channel,
                "codex",
                1,
                wake_id=wake["wake_id"],
                dispatch_id=dispatch["dispatch_id"],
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
                f"[TRAODOI_WAKE] wake_id={result['wake_id']}; "
                f"run standalone traodoi join --wake-id {result['wake_id']}",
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
                "version": "codex-cli test-version",
            },
            persisted["adapter_receipt"],
        )
        self.assertEqual(
            "dispatched",
            self.outbox.get_wake(
                self.channel, "codex", 1, project_root=self.project
            )["state"],
        )

    def test_explorer_path_resolver_finds_deterministic_local_codex_binary(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            local = Path(temp_dir)
            older = local / "OpenAI" / "Codex" / "bin" / "1.2" / "codex.exe"
            newer = local / "OpenAI" / "Codex" / "bin" / "2.0" / "codex.exe"
            older.parent.mkdir(parents=True)
            newer.parent.mkdir(parents=True)
            older.write_bytes(b"old")
            newer.write_bytes(b"new")
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
                with patch.object(bridge.shutil, "which", return_value=None):
                    resolved = bridge.resolve_codex_binary("codex")

        self.assertEqual(str(newer.resolve()), resolved)

    def test_project_scoped_wake_ids_do_not_collide(self):
        other_project = self.paths.home / "other project"
        first = self.claim()
        second = self.outbox.claim_wake(
            self.channel,
            "codex",
            1,
            project_root=other_project,
            upto_event=20,
        )

        self.assertNotEqual(first["wake_id"], second["wake_id"])
        self.assertEqual(
            os.path.normcase(str(self.project.resolve())),
            self.outbox.get_wake_by_id(first["wake_id"])["project_root"],
        )
        self.assertEqual(
            os.path.normcase(str(other_project.resolve())),
            self.outbox.get_wake_by_id(second["wake_id"])["project_root"],
        )

    def test_reconcile_recovers_missing_wake_from_durable_unread_event(self):
        thread = self.paths.bus_path / "threads" / "t1.jsonl"
        upto = bridge.EventJournal(self.paths.event_sequence_path).append(
            thread,
            {
                "kind": "message",
                "from": "claude",
                "text": "durable",
                "project_root": os.path.normcase(str(self.project.resolve())),
                "channel_id": self.channel,
            },
        )

        claims = bridge.reconcile_recipient_wakes(
            self.paths,
            project_root=self.project,
            channel_id=self.channel,
            agents=("codex",),
            now=100.0,
            process_alive=lambda _pid: True,
        )

        self.assertEqual(1, len(claims))
        self.assertEqual(upto, claims[0]["upto_event"])
        self.assertEqual(os.path.normcase(str(self.project.resolve())), claims[0]["project_root"])
        self.assertFalse((self.paths.bus_path / "cursors" / "codex.json").exists())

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

    def test_codex_version_probe_uses_exact_argv_without_shell(self):
        calls = []

        def runner(argv, **kwargs):
            calls.append((argv, kwargs))
            return SimpleNamespace(
                returncode=0,
                stdout="codex-cli 0.151.0-alpha.7.2\n",
                stderr="",
            )

        version = bridge.probe_codex_version(
            "C:/Program Files/Codex/codex.exe",
            runner=runner,
            timeout=4.0,
        )

        self.assertEqual("codex-cli 0.151.0-alpha.7.2", version)
        self.assertEqual(
            ["C:/Program Files/Codex/codex.exe", "--version"],
            calls[0][0],
        )
        self.assertEqual(4.0, calls[0][1]["timeout"])
        self.assertIs(calls[0][1]["shell"], False)

    def test_failed_version_probe_degrades_and_backs_off_without_queue(self):
        self.claim()
        queue_calls = []

        result = self.dispatch(
            runner=lambda argv, **_kwargs: queue_calls.append(argv),
            version_probe=lambda _binary: None,
        )

        self.assertEqual("failed", result["state"])
        self.assertEqual([], queue_calls)
        wake = self.outbox.get_wake(self.channel, "codex", 1)
        self.assertEqual("pending", wake["state"])
        self.assertEqual(101.0, wake["next_retry_at"])
        receipt = self.registry.get(self.project, self.channel, "codex")[
            "adapter_receipt"
        ]
        self.assertFalse(receipt["verified"])
        self.assertFalse(receipt["healthy"])
        self.assertEqual("codex version probe failed", receipt["error"])
        self.assertNotIn("version", receipt)

    def test_unknown_runner_outcome_is_ambiguous_without_raw_error_or_retry(self):
        self.claim()

        def runner(_argv, **_kwargs):
            raise RuntimeError("raw secret from runner")

        result = self.dispatch(runner=runner)

        self.assertEqual("ambiguous", result["state"])
        wake = self.outbox.get_wake(self.channel, "codex", 1)
        self.assertEqual("ambiguous", wake["state"])
        self.assertNotIn("raw secret", wake["last_error"])

    def test_concurrent_codex_dispatch_has_one_runner_and_monotonic_coalescing(self):
        original = self.claim()
        entered = threading.Event()
        release = threading.Event()
        calls = []
        results = []

        def runner(argv, **_kwargs):
            calls.append(argv)
            if len(calls) == 1:
                entered.set()
                self.assertTrue(release.wait(timeout=5))
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        def worker():
            results.append(self.dispatch(runner=runner))

        first = threading.Thread(target=worker)
        first.start()
        self.assertTrue(entered.wait(timeout=5))
        coalesced = self.outbox.claim_wake(
            self.channel, "codex", 1, upto_event=20, now=101.0
        )
        second = threading.Thread(target=worker)
        second.start()
        second.join(timeout=5)
        self.assertFalse(second.is_alive())
        release.set()
        first.join(timeout=5)

        self.assertEqual(1, len(calls))
        self.assertEqual(1, sum(result is not None for result in results))
        self.assertEqual(original["wake_id"], coalesced["wake_id"])
        self.assertFalse(coalesced["created"])
        self.assertEqual("dispatching", coalesced["state"])
        self.assertEqual(20, coalesced["upto_event"])
        persisted = self.outbox.get_wake(self.channel, "codex", 1)
        self.assertEqual("dispatched", persisted["state"])
        self.assertEqual(20, persisted["upto_event"])
        self.assertIsNotNone(persisted["dispatch_id"])

    def test_stale_dispatch_claim_becomes_ambiguous_and_cannot_run_again(self):
        wake = self.claim()
        dispatch = self.outbox.begin_dispatch(
            self.channel,
            "codex",
            1,
            wake_id=wake["wake_id"],
            now=100.0,
        )

        self.assertIsNone(
            self.outbox.begin_dispatch(
                self.channel,
                "codex",
                1,
                wake_id=wake["wake_id"],
                now=200.0,
            )
        )
        persisted = self.outbox.get_wake(self.channel, "codex", 1)
        self.assertEqual("ambiguous", persisted["state"])
        self.assertEqual(dispatch["dispatch_id"], persisted["dispatch_id"])
        self.assertFalse(
            self.outbox.mark_dispatched(
                self.channel,
                "codex",
                1,
                wake_id=wake["wake_id"],
                dispatch_id="wrong",
                now=201.0,
            )
        )

    def test_takeover_after_dispatch_claim_cannot_queue_stale_session(self):
        self.claim()
        calls = []
        original_begin = bridge.WakeOutbox.begin_dispatch

        def begin_then_takeover(outbox, *args, **kwargs):
            dispatch = original_begin(outbox, *args, **kwargs)
            self.registry.bind(
                self.project,
                self.channel,
                "codex",
                "new-session",
                adapter_receipt={"verified": False, "healthy": False},
                takeover=True,
            )
            return dispatch

        with patch.object(
            bridge.WakeOutbox, "begin_dispatch", new=begin_then_takeover
        ):
            result = self.dispatch(
                runner=lambda argv, **_kwargs: calls.append(argv)
            )

        self.assertIsNone(result)
        self.assertEqual([], calls)
        stale = self.outbox.get_wake(self.channel, "codex", 1)
        self.assertEqual("pending", stale["state"])
        self.assertIsNotNone(stale["next_retry_at"])

    def test_takeover_during_version_probe_cannot_queue_stale_session(self):
        self.claim()
        probe_started = threading.Event()
        release_probe = threading.Event()
        calls = []
        results = []
        failures = []

        def blocking_probe(_binary):
            probe_started.set()
            if not release_probe.wait(timeout=5):
                raise TimeoutError("test did not release version probe")
            return "codex-cli test-version"

        def dispatch():
            try:
                results.append(
                    self.dispatch(
                        runner=lambda argv, **_kwargs: calls.append(argv),
                        version_probe=blocking_probe,
                    )
                )
            except BaseException as exc:
                failures.append(exc)

        worker = threading.Thread(target=dispatch)
        worker.start()
        self.assertTrue(probe_started.wait(timeout=5))
        self.registry.bind(
            self.project,
            self.channel,
            "codex",
            "new-session",
            adapter_receipt={"verified": False, "healthy": False},
            takeover=True,
        )
        release_probe.set()
        worker.join(timeout=5)

        self.assertFalse(worker.is_alive())
        self.assertEqual([], failures)
        self.assertEqual([None], results)
        self.assertEqual([], calls)
        stale = self.outbox.get_wake(self.channel, "codex", 1)
        self.assertEqual("pending", stale["state"])
        self.assertIsNotNone(stale["next_retry_at"])

    def test_takeover_waits_while_final_check_and_queue_side_effect_are_guarded(self):
        self.claim()
        runner_entered = threading.Event()
        release_runner = threading.Event()
        takeover_done = threading.Event()
        calls = []

        def runner(argv, **_kwargs):
            calls.append(argv)
            runner_entered.set()
            self.assertTrue(release_runner.wait(timeout=5))
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        dispatch_thread = threading.Thread(
            target=lambda: self.dispatch(runner=runner)
        )
        dispatch_thread.start()
        self.assertTrue(runner_entered.wait(timeout=5))

        def takeover():
            self.registry.bind(
                self.project,
                self.channel,
                "codex",
                "new-session",
                adapter_receipt={"verified": False, "healthy": False},
                takeover=True,
            )
            takeover_done.set()

        takeover_thread = threading.Thread(target=takeover)
        takeover_thread.start()
        self.assertFalse(takeover_done.wait(timeout=0.2))
        release_runner.set()
        dispatch_thread.join(timeout=5)
        takeover_thread.join(timeout=5)

        self.assertFalse(dispatch_thread.is_alive())
        self.assertFalse(takeover_thread.is_alive())
        self.assertEqual(1, len(calls))
        self.assertTrue(takeover_done.is_set())

    def test_app_close_during_version_probe_cannot_queue_wake(self):
        self.claim()
        probe_started = threading.Event()
        release_probe = threading.Event()
        calls = []
        results = []
        failures = []

        def blocking_probe(_binary):
            probe_started.set()
            if not release_probe.wait(timeout=5):
                raise TimeoutError("test did not release version probe")
            return "codex-cli test-version"

        def dispatch():
            try:
                results.append(
                    self.dispatch(
                        runner=lambda argv, **_kwargs: calls.append(argv),
                        version_probe=blocking_probe,
                    )
                )
            except BaseException as exc:
                failures.append(exc)

        worker = threading.Thread(target=dispatch)
        worker.start()
        self.assertTrue(probe_started.wait(timeout=5))
        self.assertTrue(self.lease.close())
        release_probe.set()
        worker.join(timeout=5)

        self.assertFalse(worker.is_alive())
        self.assertEqual([], failures)
        self.assertEqual([None], results)
        self.assertEqual([], calls)
        stale = self.outbox.get_wake(self.channel, "codex", 1)
        self.assertEqual("pending", stale["state"])
        self.assertIsNotNone(stale["next_retry_at"])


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

    def _mark_healthy(self, binding=None, *, checked_at=None):
        binding = self.binding if binding is None else binding
        checked_at = (
            binding["last_seen"] + 1.0 if checked_at is None else checked_at
        )
        self.assertTrue(
            self.registry.update_adapter_receipt(
                self.project,
                self.channel,
                "claude",
                expected_session_id=binding["session_id"],
                expected_generation=binding["generation"],
                adapter_receipt={
                    "adapter": "claude_hooks",
                    "session_id": binding["session_id"],
                    "generation": binding["generation"],
                    "verified": True,
                    "healthy": True,
                    "checked_at": checked_at,
                },
                now=checked_at,
            )
        )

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

    def test_session_start_join_result_carries_exact_long_session_identity(self):
        from hooks import claude_session_start

        long_session = "session-" + ("x" * 300)
        binding = self.registry.bind(
            self.project,
            self.channel,
            "claude",
            long_session,
            adapter_receipt={"verified": False, "healthy": False},
            takeover=True,
        )
        payload = dict(self.payload, session_id=long_session)

        result = claude_session_start.handle_session_start(
            payload,
            paths=self.paths,
            process_alive=lambda _pid: True,
        )

        joined = json.loads(result["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(
            long_session,
            joined["untrusted_channel_data"]["binding"]["session_id"],
        )
        receipt = self.registry.get(self.project, self.channel, "claude")[
            "adapter_receipt"
        ]
        self.assertEqual(binding["generation"], receipt["generation"])
        self.assertEqual(long_session, receipt["session_id"])
        self.assertTrue(receipt["healthy"])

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

    def test_session_start_receipt_uses_join_identity_and_cannot_bless_aba_owner(self):
        from hooks import claude_session_start

        def runner(_argv, **_kwargs):
            self.registry.bind(
                self.project,
                self.channel,
                "claude",
                "other-session",
                adapter_receipt={"verified": False, "healthy": False},
                takeover=True,
            )
            self.registry.bind(
                self.project,
                self.channel,
                "claude",
                "claude-session",
                adapter_receipt={"verified": False, "healthy": False},
                takeover=True,
            )
            joined = {
                "status": "joined",
                "untrusted_channel_data": {
                    "binding": {
                        "session_id": "claude-session",
                        "generation": 1,
                    }
                },
            }
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(joined),
                stderr="",
            )

        result = claude_session_start.handle_session_start(
            self.payload,
            paths=self.paths,
            runner=runner,
            process_alive=lambda _pid: True,
        )

        self.assertIn("hookSpecificOutput", result)
        current = self.registry.get(self.project, self.channel, "claude")
        self.assertEqual(3, current["generation"])
        self.assertFalse(current["adapter_receipt"]["verified"])
        self.assertFalse(current["adapter_receipt"]["healthy"])

    def test_session_start_execution_exception_degrades_exact_owner(self):
        from hooks import claude_session_start

        healthy_at = self.binding["last_seen"] + 1.0
        self._mark_healthy(checked_at=healthy_at)

        def failed_runner(_argv, **_kwargs):
            raise OSError("raw internal failure")

        result = claude_session_start.handle_session_start(
            self.payload,
            paths=self.paths,
            runner=failed_runner,
            now=healthy_at + 1.0,
            process_alive=lambda _pid: True,
        )

        self.assertEqual({}, result)
        receipt = self.registry.get(self.project, self.channel, "claude")[
            "adapter_receipt"
        ]
        self.assertFalse(receipt["verified"])
        self.assertFalse(receipt["healthy"])
        self.assertEqual("claude SessionStart adapter failed", receipt["error"])
        self.assertNotIn("raw internal", receipt["error"])

    def test_session_start_exception_cannot_downgrade_new_generation(self):
        from hooks import claude_session_start

        self._mark_healthy()

        def aba_failed_runner(_argv, **_kwargs):
            self.registry.bind(
                self.project,
                self.channel,
                "claude",
                "other-session",
                adapter_receipt={"verified": False, "healthy": False},
                takeover=True,
            )
            current = self.registry.bind(
                self.project,
                self.channel,
                "claude",
                "claude-session",
                adapter_receipt={"verified": False, "healthy": False},
                takeover=True,
            )
            self._mark_healthy(current)
            raise OSError("old hook failed")

        self.assertEqual(
            {},
            claude_session_start.handle_session_start(
                self.payload,
                paths=self.paths,
                runner=aba_failed_runner,
                process_alive=lambda _pid: True,
            ),
        )

        current = self.registry.get(self.project, self.channel, "claude")
        self.assertEqual(3, current["generation"])
        self.assertTrue(current["adapter_receipt"]["verified"])
        self.assertTrue(current["adapter_receipt"]["healthy"])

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
            {
                "kind": "message",
                "from": sender,
                "text": "raw secret",
                "project_root": os.path.normcase(str(self.project.resolve())),
                "channel_id": self.channel,
            },
        )

    def test_session_start_resolves_exact_binding_after_gui_context_switch(self):
        from hooks import claude_session_start

        other_project = self.paths.home / "other project"
        other_project.mkdir()
        bridge.save_app_context(self.paths, other_project, "channel-2")

        result = claude_session_start.handle_session_start(
            self.payload,
            paths=self.paths,
            process_alive=lambda _pid: True,
        )

        joined = json.loads(result["hookSpecificOutput"]["additionalContext"])
        app = joined["untrusted_channel_data"]["app"]
        self.assertEqual(self.channel, app["channel_id"])
        self.assertEqual(
            os.path.normcase(str(self.project.resolve())),
            app["project_root"],
        )

    def test_session_start_uses_unique_global_session_when_cwd_is_unbound(self):
        from hooks import claude_session_start

        foreign_cwd = self.paths.home / "foreign claude project"
        foreign_cwd.mkdir()
        payload = dict(self.payload, cwd=str(foreign_cwd))

        result = claude_session_start.handle_session_start(
            payload,
            paths=self.paths,
            process_alive=lambda _pid: True,
        )

        joined = json.loads(result["hookSpecificOutput"]["additionalContext"])
        app = joined["untrusted_channel_data"]["app"]
        self.assertEqual(self.channel, app["channel_id"])
        self.assertEqual(
            os.path.normcase(str(self.project.resolve())),
            app["project_root"],
        )

    def test_session_start_duplicate_global_session_is_ambiguous_noop(self):
        from hooks import claude_session_start

        project_b = self.paths.home / "project-b"
        project_b.mkdir()
        self.registry.bind(
            project_b,
            "channel-2",
            "claude",
            "claude-session",
            adapter_receipt={"verified": False, "healthy": False},
        )
        foreign_cwd = self.paths.home / "foreign claude project"
        foreign_cwd.mkdir()
        payload = dict(self.payload, cwd=str(foreign_cwd))
        before = self.paths.bindings_path.read_bytes()
        runner_calls = []

        result = claude_session_start.handle_session_start(
            payload,
            paths=self.paths,
            process_alive=lambda _pid: True,
            runner=lambda *args, **kwargs: runner_calls.append((args, kwargs)),
        )

        self.assertEqual({}, result)
        self.assertEqual([], runner_calls)
        self.assertEqual(before, self.paths.bindings_path.read_bytes())

    def test_stop_dispatches_one_opponent_wake_and_same_wake_cannot_repeat(self):
        from hooks import claude_stop

        upto = self._append_message("codex")
        wake = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        ).claim_wake(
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
        persisted = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        ).get_wake(
            self.channel, "claude", 1
        )
        self.assertEqual(wake["wake_id"], persisted["wake_id"])
        self.assertEqual("notified", persisted["state"])

    def test_stop_reconciles_missing_wake_from_durable_opponent_event(self):
        from hooks import claude_stop

        upto = self._append_message("codex")

        self.assertTrue(
            claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=0,
                process_alive=lambda _pid: True,
            )
        )
        wake = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        ).get_wake(self.channel, "claude", 1)
        self.assertEqual(upto, wake["upto_event"])
        self.assertEqual("notified", wake["state"])

    def test_stop_reconciles_exact_binding_after_gui_context_switch(self):
        from hooks import claude_stop

        upto = self._append_message("codex")
        other_project = self.paths.home / "other project"
        other_project.mkdir()
        bridge.save_app_context(self.paths, other_project, "channel-2")

        self.assertTrue(
            claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=0,
                process_alive=lambda _pid: True,
            )
        )
        wake = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        ).get_wake(self.channel, "claude", 1)
        self.assertEqual(upto, wake["upto_event"])
        self.assertEqual("notified", wake["state"])

    def test_stop_uses_unique_global_session_when_cwd_is_unbound(self):
        from hooks import claude_stop

        upto = self._append_message("codex")
        outbox = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        )
        wake = outbox.claim_wake(
            self.channel, "claude", 1, upto_event=upto
        )
        foreign_cwd = self.paths.home / "foreign claude project"
        foreign_cwd.mkdir()
        payload = dict(self._stop_payload(), cwd=str(foreign_cwd))
        reminders = []

        result = claude_stop.wait_for_claude_wake(
            payload,
            paths=self.paths,
            max_wait=0,
            process_alive=lambda _pid: True,
            on_wake=reminders.append,
        )

        self.assertTrue(result)
        self.assertEqual([wake["wake_id"]], reminders)
        self.assertEqual(
            "notified", outbox.get_wake_by_id(wake["wake_id"])["state"]
        )

    def test_stop_duplicate_global_session_is_ambiguous_noop(self):
        from hooks import claude_stop

        upto = self._append_message("codex")
        outbox = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        )
        wake = outbox.claim_wake(
            self.channel, "claude", 1, upto_event=upto
        )
        project_b = self.paths.home / "project-b"
        project_b.mkdir()
        self.registry.bind(
            project_b,
            "channel-2",
            "claude",
            "claude-session",
            adapter_receipt={"verified": False, "healthy": False},
        )
        foreign_cwd = self.paths.home / "foreign claude project"
        foreign_cwd.mkdir()
        payload = dict(self._stop_payload(), cwd=str(foreign_cwd))
        reminders = []

        result = claude_stop.wait_for_claude_wake(
            payload,
            paths=self.paths,
            max_wait=0,
            process_alive=lambda _pid: True,
            on_wake=reminders.append,
        )

        self.assertFalse(result)
        self.assertEqual([], reminders)
        self.assertEqual(
            "pending", outbox.get_wake_by_id(wake["wake_id"])["state"]
        )

    def test_stop_delivers_migrated_v1_wake_from_durable_legacy_context(self):
        from hooks import claude_stop

        legacy = bridge.ensure_legacy_context(
            self.paths, self.project, self.channel
        )
        upto = bridge.EventJournal(self.paths.event_sequence_path).append(
            self.paths.bus_path / "threads" / "legacy.jsonl",
            {"kind": "message", "from": "codex", "text": "legacy secret"},
        )
        wake_id = "11111111-1111-4111-8111-111111111111"
        key = json.dumps([self.channel, "claude", 1], separators=(",", ":"))
        bridge.write_mapping_atomic(
            self.paths.wake_outbox_path,
            {
                "schema_version": 1,
                "wakes": {
                    key: {
                        "wake_id": wake_id,
                        "channel_id": self.channel,
                        "agent": "claude",
                        "generation": 1,
                        "upto_event": upto,
                        "state": "pending",
                        "created_at": 100.0,
                        "attempts": 0,
                        "last_error": None,
                        "next_retry_at": None,
                        "dispatched_at": None,
                        "dispatch_id": None,
                        "started_at": None,
                    }
                },
            },
        )
        other_project = self.paths.home / "other project same channel"
        other_project.mkdir()
        bridge.save_app_context(self.paths, other_project, self.channel)
        outbox = bridge.WakeOutbox(self.paths.wake_outbox_path)

        migrated = outbox.get_wake_by_id(wake_id)
        self.assertEqual(legacy.project_root, migrated["project_root"])
        reminders = []
        self.assertTrue(
            claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=0,
                process_alive=lambda _pid: True,
                on_wake=reminders.append,
            )
        )

        self.assertEqual([wake_id], reminders)
        self.assertEqual("notified", outbox.get_wake_by_id(wake_id)["state"])

    def test_stop_main_emits_only_opaque_wake_id_before_exit_two(self):
        from hooks import claude_stop

        wake_id = "72e04936-6023-4a42-96a5-cf5309bd22e1"
        stdin = io.StringIO(json.dumps(self._stop_payload()))
        stderr = io.StringIO()

        def signal(_payload, *, on_wake, **_kwargs):
            on_wake(wake_id)
            return True

        with (
            patch.object(claude_stop.sys, "stdin", stdin),
            patch.object(claude_stop.sys, "stderr", stderr),
            patch.object(claude_stop, "wait_for_claude_wake", side_effect=signal),
        ):
            self.assertEqual(2, claude_stop.main())

        self.assertEqual(
            f"[TRAODOI_WAKE] wake_id={wake_id}; "
            f"run standalone traodoi join --wake-id {wake_id}.\n",
            stderr.getvalue(),
        )
        self.assertNotIn("raw secret", stderr.getvalue())

    def test_stop_emit_failure_keeps_exact_wake_retryable(self):
        from hooks import claude_stop

        upto = self._append_message("codex")
        outbox = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        )
        wake = outbox.claim_wake(
            self.channel, "claude", 1, upto_event=upto
        )

        result = claude_stop.wait_for_claude_wake(
            self._stop_payload(),
            paths=self.paths,
            max_wait=0,
            process_alive=lambda _pid: True,
            on_wake=lambda _wake_id: (_ for _ in ()).throw(OSError("stderr failed")),
        )

        self.assertFalse(result)
        persisted = outbox.get_wake_by_id(wake["wake_id"])
        self.assertEqual("pending", persisted["state"])
        self.assertIsNotNone(persisted["next_retry_at"])

    def test_stop_emit_failure_after_notified_due_adds_bounded_backoff(self):
        from hooks import claude_stop

        upto = self._append_message("codex")
        outbox = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        )
        base_time = time.time()
        wake = outbox.claim_wake(
            self.channel, "claude", 1, upto_event=upto, now=base_time
        )
        self.assertTrue(
            outbox.mark_notified(
                self.channel,
                "claude",
                1,
                project_root=self.project,
                wake_id=wake["wake_id"],
                now=base_time,
            )
        )
        calls = []

        self.assertFalse(
            claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=0,
                wall_clock=lambda: base_time + 2.0,
                process_alive=lambda _pid: True,
                on_wake=lambda wake_id: (
                    calls.append(wake_id),
                    (_ for _ in ()).throw(OSError("stderr failed again")),
                ),
            )
        )
        persisted = outbox.get_wake_by_id(wake["wake_id"])
        self.assertEqual([wake["wake_id"]], calls)
        self.assertEqual("pending", persisted["state"])
        self.assertEqual(2, persisted["attempts"])
        self.assertEqual(base_time + 4.0, persisted["next_retry_at"])

        later_calls = []
        self.assertFalse(
            claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=0,
                wall_clock=lambda: base_time + 3.0,
                process_alive=lambda _pid: True,
                on_wake=later_calls.append,
            )
        )
        self.assertEqual([], later_calls)

    def test_stop_signal_contains_opaque_wake_id_then_exact_join_acks(self):
        from hooks import claude_stop

        upto = self._append_message("codex")
        outbox = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        )
        wake = outbox.claim_wake(
            self.channel, "claude", 1, upto_event=upto
        )
        reminders = []

        self.assertTrue(
            claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=0,
                process_alive=lambda _pid: True,
                on_wake=reminders.append,
            )
        )
        self.assertEqual([wake["wake_id"]], reminders)
        self.assertEqual("notified", outbox.get_wake_by_id(wake["wake_id"])["state"])

        script = Path(__file__).with_name("traodoi.py")
        result = subprocess.run(
            [
                sys.executable, str(script), "join", "--as", "claude",
                "--session", "claude-session", "--wake-id", wake["wake_id"],
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "TRAODOI_HOME": str(self.paths.home)},
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("joined", json.loads(result.stdout)["status"])
        self.assertIsNone(outbox.get_wake_by_id(wake["wake_id"]))

    def test_stop_takeover_waits_until_guarded_reminder_side_effect_finishes(self):
        from hooks import claude_stop

        self._append_message("codex")
        scan_entered = threading.Event()
        release_scan = threading.Event()
        reminder_emitted = threading.Event()
        takeover_done = threading.Event()

        def scan(*_args, **_kwargs):
            scan_entered.set()
            self.assertTrue(release_scan.wait(timeout=5))
            return True

        waiter = threading.Thread(
            target=lambda: claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=0,
                process_alive=lambda _pid: True,
                on_wake=lambda _wake_id: reminder_emitted.set(),
            )
        )
        with patch.object(claude_stop, "wake_has_unread_opponent", side_effect=scan):
            waiter.start()
            self.assertTrue(scan_entered.wait(timeout=5))

            def takeover():
                self.registry.bind(
                    self.project,
                    self.channel,
                    "claude",
                    "new-session",
                    takeover=True,
                )
                takeover_done.set()

            taker = threading.Thread(target=takeover)
            taker.start()
            self.assertFalse(takeover_done.wait(timeout=0.2))
            release_scan.set()
            waiter.join(timeout=5)
            taker.join(timeout=5)

        self.assertTrue(reminder_emitted.is_set())
        self.assertTrue(takeover_done.is_set())
        self.assertFalse(waiter.is_alive())
        self.assertFalse(taker.is_alive())

    def test_stop_suppresses_self_only_and_exits_after_app_close_or_generation_change(self):
        from hooks import claude_stop

        upto = self._append_message("claude")
        outbox = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        )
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
            self.paths, str(self.project), self.channel, "claude-session", 1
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

    def test_stop_singleton_identity_is_scoped_by_canonical_project(self):
        from hooks import claude_stop

        project_b = self.paths.home / "project-b"
        lock_a = claude_stop.waiter_lock_path(
            self.paths, str(self.project), self.channel, "claude-session", 1
        )
        lock_b = claude_stop.waiter_lock_path(
            self.paths, str(project_b), self.channel, "claude-session", 1
        )

        self.assertNotEqual(lock_a, lock_b)
        with bridge.try_process_lock(lock_a) as acquired_a:
            with bridge.try_process_lock(lock_b) as acquired_b:
                self.assertTrue(acquired_a)
                self.assertTrue(acquired_b)

    def test_stop_exception_degrades_owner_and_marks_known_wake_failed(self):
        from hooks import claude_stop

        healthy_at = self.binding["last_seen"] + 1.0
        self._mark_healthy(checked_at=healthy_at)
        upto = self._append_message("codex")
        outbox = bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        )
        wake = outbox.claim_wake(self.channel, "claude", 1, upto_event=upto)

        with patch.object(
            claude_stop,
            "wake_has_unread_opponent",
            side_effect=OSError("raw journal failure"),
        ):
            result = claude_stop.wait_for_claude_wake(
                self._stop_payload(),
                paths=self.paths,
                max_wait=0,
                wall_clock=lambda: healthy_at + 1.0,
                process_alive=lambda _pid: True,
            )

        self.assertFalse(result)
        receipt = self.registry.get(self.project, self.channel, "claude")[
            "adapter_receipt"
        ]
        self.assertFalse(receipt["verified"])
        self.assertFalse(receipt["healthy"])
        self.assertEqual("claude Stop adapter failed", receipt["error"])
        persisted = outbox.get_wake(self.channel, "claude", 1)
        self.assertEqual(wake["wake_id"], persisted["wake_id"])
        self.assertEqual("pending", persisted["state"])
        self.assertEqual(1, persisted["attempts"])
        self.assertIsNotNone(persisted["next_retry_at"])

    def test_stop_stale_owner_cannot_downgrade_new_generation(self):
        from hooks import claude_stop

        self._mark_healthy()
        upto = self._append_message("codex")
        bridge.WakeOutbox(
            self.paths.wake_outbox_path, default_project_root=self.project
        ).claim_wake(
            self.channel, "claude", 1, upto_event=upto
        )

        def aba_failure(*_args, **_kwargs):
            current = self.registry.bind(
                self.project,
                self.channel,
                "claude",
                "new-session",
                adapter_receipt={"verified": False, "healthy": False},
                takeover=True,
            )
            self._mark_healthy(current)
            raise OSError("old waiter failed")

        with patch.object(
            claude_stop, "reconcile_recipient_wakes", side_effect=aba_failure
        ):
            self.assertFalse(
                claude_stop.wait_for_claude_wake(
                    self._stop_payload(),
                    paths=self.paths,
                    max_wait=0,
                    process_alive=lambda _pid: True,
                )
            )

        current = self.registry.get(self.project, self.channel, "claude")
        self.assertEqual(2, current["generation"])
        self.assertTrue(current["adapter_receipt"]["verified"])
        self.assertTrue(current["adapter_receipt"]["healthy"])


if __name__ == "__main__":
    unittest.main()
