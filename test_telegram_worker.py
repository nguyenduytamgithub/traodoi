"""Regression coverage for the Telegram worker's idle path and wakeups."""
import json
import os
from pathlib import Path
from queue import Empty, Queue
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

import traodoi as core
from test_telegram_actions import ControllerFixture
from traodoi_bridge import canonical_project
import traodoi_telegram as telegram
import traodoi_telegram_api as api
from traodoi_telegram_state import TelegramStore


TOKEN = "123456789:" + "A" * 35


class TelegramOutboxTests(ControllerFixture):
    def pending(self, **overrides):
        return dict(method="sendMessage", parameters={"chat_id": 9, "text": "fixture"},
                    scope_version=1, status="pending", order=1, identity=self.controller.identity) | overrides

    def test_idle_flush_never_reads_5000_sent_records_after_restart(self):
        terminal = json.dumps(self.pending(status="sent"))
        for index in range(5000):
            (self.store.directory / f"out-sent-{index:04}.json").write_text(terminal, encoding="utf-8")
        controller = telegram.TelegramController(core, self.store, self.api)

        def unexpected_read(name, *args):
            self.fail(f"Idle flush read {name}")

        with patch.object(self.store, "read", side_effect=unexpected_read):
            self.assertFalse(controller.flush_outbox(now=100))
        self.assertEqual(self.api.calls, [])

    def test_store_writes_mutations_and_removal_are_visible_to_existing_controller(self):
        self.store.write("out-delete", self.pending())
        self.store.remove("out-delete")
        self.store.write("out-reopen", self.pending(status="rejected", order=1))
        self.store.mutate("out-reopen", lambda row: {**row, "status": "pending"})
        self.store.write("out-direct", self.pending(order=2, parameters={"chat_id": 9, "text": "direct"}))
        self.assertTrue(self.controller.flush_outbox(now=100))
        self.assertFalse(self.controller.flush_outbox(now=100.9))
        self.assertTrue(self.controller.flush_outbox(now=101))
        self.assertEqual([params["text"] for _, params in self.api.calls], ["fixture", "direct"])
        self.assertFalse(self.controller.flush_outbox(now=102))

    def test_interrupted_send_is_uncertain_even_with_same_identity(self):
        self.store.write("out-interrupted", self.pending(status="sending"))
        controller = telegram.TelegramController(core, self.store, self.api)
        self.assertEqual(self.store.read("out-interrupted")["status"], "uncertain")
        self.assertFalse(controller.flush_outbox(now=100))
        self.assertEqual(self.api.calls, [])


class TelegramSyncIdleTests(ControllerFixture):
    def setUp(self):
        super().setUp()
        self.checkpoint = "mirror-" + telegram._id(self.controller.identity, telegram.project_key(self.project))
        self.other_store = TelegramStore(self.home)

    def test_idle_mirror_does_not_take_lock_or_rewrite_unchanged_checkpoint(self):
        self.controller._mirror()
        self.controller._mirror()
        original_lock = self.store._locked
        def check_lock(name):
            if name == "mirror":
                self.fail("Unchanged mirror took the lock")
            return original_lock(name)
        with patch.object(self.store, "_locked", side_effect=check_lock):
            self.controller._mirror()

    def test_changed_checkpoint_reprocesses_unchanged_thread_without_duplicate(self):
        self.controller._mirror()
        self.controller._mirror()
        path = Path(core.THREADS) / "test.jsonl"
        initial = path.stat()
        self.other_store.write(self.checkpoint, {"tails": {"test": 0}})
        self.controller._mirror()
        outbox = self.store.records("out-")
        self.assertEqual(len(outbox), 1)
        self.assertEqual(path.stat().st_mtime_ns, initial.st_mtime_ns)
        self.other_store.write(self.checkpoint, {"tails": {"test": 0}})
        self.controller._mirror()
        self.assertEqual(self.store.records("out-"), outbox)

    def test_thread_append_after_snapshot_is_seen_next_tick(self):
        self.controller._mirror()
        self.controller._mirror()
        self.other_store.write(self.checkpoint, {"tails": {"test": 0}})
        emit_event = self.controller._emit_event
        path = Path(core.THREADS) / "test.jsonl"

        def append_after_processing(*args, **kwargs):
            emit_event(*args, **kwargs)
            core._append(str(path), {"kind": "message", "from": "user", "text": "appended after snapshot"})

        with patch.object(self.controller, "_emit_event", side_effect=append_after_processing):
            self.controller._mirror()
        self.assertEqual(len(self.store.records("out-")), 1)
        self.controller._mirror()
        self.assertEqual(sum("appended after snapshot" in row["parameters"].get("text", "")
                             for _, row in self.store.records("out-")), 1)

    def test_checkpoint_write_failure_keeps_durable_enqueue_deduplicated_after_restart(self):
        self.controller._mirror()
        self.other_store.write(self.checkpoint, {"tails": {"test": 0}})
        write = self.store.write

        def fail_checkpoint(name, value):
            if name == self.checkpoint:
                raise OSError("fixture checkpoint write failed")
            write(name, value)

        with patch.object(self.store, "write", side_effect=fail_checkpoint):
            with self.assertRaisesRegex(OSError, "checkpoint write failed"):
                self.controller._mirror()
        outbox = self.store.records("out-")
        self.assertEqual(len(outbox), 1)
        self.assertEqual(self.store.read(self.checkpoint)["tails"]["test"], 0)
        restarted = telegram.TelegramController(core, self.other_store, self.api)
        restarted._mirror()
        self.assertEqual(self.store.records("out-"), outbox)
        self.assertGreater(self.store.read(self.checkpoint)["tails"]["test"], 0)

    def test_results_unchanged_are_not_reopened_and_external_revision_is_seen(self):
        project = canonical_project(self.project)
        self.store.write("job-launch", {"id": "launch", "project": project,
                         "bot_id": 12345, "user_id": 9, "chat_id": 9, "op": "owner",
                         "payload": {"request": {"action": "new", "payload": {"launch_mode": "claude"}}}})
        result = {"id": "launch", "project": project, "status": "preparing", "message": "first phase"}
        self.other_store.write("result-launch", result)
        self.controller.sync_events(now=100)
        self.controller.sync_events(now=100)

        read = self.store.read
        def check_read(name, *args):
            if name in ("result-launch", "job-launch"):
                self.fail(f"Reopened unchanged notified {name}")
            return read(name, *args)
        with patch.object(self.store, "read", side_effect=check_read):
            self.controller.sync_events(now=101)

        self.other_store.write("result-launch", {**result, "status": "ready", "message": "second phase reached"})
        self.controller.sync_events(now=102)
        self.assertTrue(any("second phase reached" in row["parameters"].get("text", "")
                            for _, row in self.store.records("out-")))

    def test_owner_and_project_are_checked_with_unchanged_settings_metadata(self):
        cfg = self.store.settings()
        path = self.store.directory / "settings.json"
        info = path.stat()
        self.other_store.write("settings", {**cfg, "owner_user_id": 8, "chat_id": 8})
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertEqual((path.stat().st_size, path.stat().st_mtime_ns), (info.st_size, info.st_mtime_ns))
        self.store.write("out-stale", {"scope_version": 1, "status": "pending", "order": 1, "method": "sendMessage",
                         "parameters": {"chat_id": 9, "text": "old owner"}, "identity": self.controller.identity})
        self.assertFalse(self.controller.flush_outbox(now=100))
        self.assertEqual(self.store.read("out-stale")["status"], "rejected")
        self.project.rmdir()
        with self.assertRaisesRegex(ValueError, "Invalid Telegram project"):
            self.controller.sync_events(now=101)


class TelegramTokenValidationTests(TestCase):
    @skipUnless(os.name == "nt" or sys.platform == "darwin", "OS credential backend unavailable")
    def test_token_store_validates_syntax_without_constructing_transport(self):
        with tempfile.TemporaryDirectory() as home:
            store = TelegramStore(home)
            with patch.object(api, "build_opener", side_effect=AssertionError("Opener created for token validation")):
                store.set_token(TOKEN)
                self.assertEqual(store.get_token(), TOKEN)
                for invalid in (123, "", TOKEN + "/", TOKEN + "\n"):
                    with self.subTest(invalid=repr(invalid)):
                        with self.assertRaisesRegex(ValueError, "^Invalid bot token$"):
                            store.set_token(invalid)
                        with self.assertRaisesRegex(ValueError, "^Invalid bot token$"):
                            api.BotAPI(invalid)


class WorkerAPI:
    """Only the HTTP boundary is replaced; the worker processes real inbox/outbox files."""
    def __init__(self):
        self.updates = Queue()
        self.sent = Queue()
        self.reject_text = False

    def request(self, method, parameters=None):
        if method == "getWebhookInfo":
            return {}
        if method == "getUpdates":
            try:
                update = self.updates.get(timeout=1)
            except Empty:
                return []
            return [] if update is None else [update]
        self.sent.put((method, time.monotonic()))
        if method == "sendMessage" and self.reject_text:
            raise api.TelegramError("Rate limited", code=429, retry_after=20)
        return {"message_id": 42}


@skipUnless(os.name == "nt" or sys.platform == "darwin", "OS credential backend unavailable")
class TelegramWorkerLoopTests(ControllerFixture):
    def start_worker(self, transport=None):
        self.store.set_token(TOKEN)
        self.store.write(self.view_name, {**self.view, "at": time.time()})
        context = {key: self.view[key] for key in ("project", "thread", "instance_id", "selection")}
        self.store.write("session", {"context": context, "last_view": context, "ui_ready": True})
        if transport is None:
            transport = WorkerAPI()
        self.sync_ticks, self.heartbeats, self.worker_result = Queue(), Queue(), Queue()
        sync_events = telegram.TelegramController.sync_events
        heartbeat = telegram.TelegramController._heartbeat

        def observe_sync(controller, **kwargs):
            sync_events(controller, **kwargs)
            self.sync_ticks.put(time.monotonic())

        def observe_heartbeat(controller, **kwargs):
            heartbeat(controller, **kwargs)
            self.heartbeats.put(time.monotonic())

        def run():
            try:
                self.worker_result.put(telegram.run_worker(core, self.home))
            except BaseException as exc:
                self.worker_result.put(exc)

        self.enterContext(patch.object(telegram, "BotAPI", return_value=transport))
        self.enterContext(patch.object(telegram.TelegramController, "sync_events", observe_sync))
        self.enterContext(patch.object(telegram.TelegramController, "_heartbeat", observe_heartbeat))
        thread = threading.Thread(target=run, daemon=True)

        def stop():
            self.store.clear_token()
            transport.updates.put(None)
            thread.join(5)
            self.assertFalse(thread.is_alive(), "Worker did not stop when the token was removed")
            result = self.worker_result.get_nowait()
            if isinstance(result, BaseException):
                raise result
            self.assertTrue(result)

        thread.start()
        self.addCleanup(stop)
        return transport

    def deliver_callback(self, transport):
        key = "1" * 32
        context = self.store.read("session")["context"]
        self.store.write("button-" + key, {"identity": [12345, 9, 9], "owner": 9, "context": context,
                         "expires_at": time.time() + 30, "action": "help", "payload": None})
        before = time.monotonic()
        transport.updates.put({"update_id": 1, "callback_query": {"id": "callback1", "data": "td:" + key,
                              "from": {"id": 9, "is_bot": False}, "message": {"chat": {"id": 9, "type": "private"}}}})
        return before

    def test_callback_wakes_idle_worker(self):
        transport = self.start_worker()
        self.sync_ticks.get(timeout=4)
        before = self.deliver_callback(transport)
        method, sent_at = transport.sent.get(timeout=3)
        self.assertEqual(method, "answerCallbackQuery")
        self.assertLess(sent_at - before, .2)

    def test_long_429_does_not_keep_syncing_at_the_send_rate(self):
        self.store.write("out-retry", {"method": "sendMessage", "status": "pending", "scope_version": 1,
                         "order": 1, "identity": [12345, 9, 9], "parameters": {"chat_id": 9, "text": "fixture"}})
        transport = self.start_worker()
        transport.reject_text = True
        _, started = transport.sent.get(timeout=4)
        time.sleep(1.1)
        ticks = []
        while not self.sync_ticks.empty():
            ticks.append(self.sync_ticks.get_nowait())
        self.assertLessEqual(sum(tick > started for tick in ticks), 1)
        self.assertEqual(self.store.read("out-retry")["status"], "pending")
        self.assertGreater(self.store.read("out-retry")["retry_at"], time.time() + 10)
        self.assertTrue(transport.sent.empty(), "Retried before the deadline")
        self.deliver_callback(transport)
        method, _ = transport.sent.get(timeout=3)
        self.assertEqual(method, "answerCallbackQuery")
        self.assertEqual(self.store.read("out-retry")["status"], "pending")

    def test_callback_wake_arriving_after_timeout_bypasses_deferred_retry(self):
        self.store.write("out-retry", {"method": "sendMessage", "status": "pending", "scope_version": 1,
                         "order": 1, "identity": [12345, 9, 9], "parameters": {"chat_id": 9, "text": "fixture"},
                         "retry_at": time.time() + 30})
        transport = WorkerAPI()
        injected_at = Queue()
        deliver_callback = self.deliver_callback

        class WakeAtTimeout(threading.Event):
            injected = False

            def wait(self, timeout=None):
                observed = super().wait(timeout)
                # Skip the initial short tick. Inject only after the worker has
                # recorded the retry deadline and decided its timed wait expired.
                if not observed and timeout is not None and timeout > .5 and not self.injected:
                    self.injected = True
                    started = deliver_callback(transport)
                    if not super().wait(3):
                        raise AssertionError("Polling did not signal the queued callback")
                    injected_at.put(started)
                return observed

        events = iter((threading.Event(), WakeAtTimeout()))
        self.enterContext(patch.object(telegram, "threading", SimpleNamespace(
            Event=lambda: next(events), Thread=threading.Thread, RLock=threading.RLock)))
        self.start_worker(transport)
        started = injected_at.get(timeout=5)
        try:
            method, sent_at = transport.sent.get(timeout=.7)
        except Empty:
            self.fail("Callback wake was lost while retry_at was still in the future")
        self.assertEqual(method, "answerCallbackQuery")
        self.assertLess(sent_at - started, .2)
        self.assertEqual(self.store.read("out-retry")["status"], "pending")

    def test_heartbeat_and_gui_liveness_when_pairing_without_projects(self):
        self.store.write("settings", {"enabled": False, "bot_id": 12345, "owner_user_id": 9,
                         "chat_id": 9, "projects": []})
        self.store.begin_pairing()
        monotonic_offset = 0
        clock = SimpleNamespace(time=time.time, monotonic=lambda: time.monotonic() + monotonic_offset)
        self.enterContext(patch.object(telegram, "time", clock))
        self.start_worker()
        first_tick = self.sync_ticks.get(timeout=4)
        heartbeat = self.heartbeats.get(timeout=7)
        self.assertGreaterEqual(heartbeat - first_tick, 4)
        self.assertLess(heartbeat - first_tick, 6)
        self.assertLess(time.time() - self.store.read("worker-status")["at"], 30)
        after_jump = time.monotonic()
        monotonic_offset = 20
        # A view is still live in wall time even past the monotonic shutdown
        # threshold. Empty configured projects must not hide that view.
        while self.sync_ticks.get(timeout=3) < after_jump:
            pass
        self.assertTrue(self.worker_result.empty(), "Worker exited during pairing")
