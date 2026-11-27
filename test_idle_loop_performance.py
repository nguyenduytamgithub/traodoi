"""Regression tests for TraoDoi idle-loop caching, throttling, and lock-free prechecks."""
import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import traodoi as core
import traodoi_antigravity as agy_mod
from traodoi_audit_dispatch import AuditDispatcher
import traodoi_bridge as bridge_mod
from traodoi_bridge import (
    InvalidStateError,
    RuntimePaths,
    bind_session,
    canonical_project,
    touch_app,
    write_mapping_atomic,
)
import traodoi_telegram as telegram_mod
from traodoi_telegram_state import TelegramStore
from traodoi_telegram_ui import DesktopBridge, ensure_worker
import test_audit_dispatch as audit_fixtures
from test_telegram_actions import ControllerFixture


class CoreEventAndMetaCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.orig_bus = core.BUS
        self.addCleanup(core._set_bus, self.orig_bus)
        self.home1 = Path(self.tmp.name) / "bus1"
        self.home2 = Path(self.tmp.name) / "bus2"
        self.proj1 = Path(self.tmp.name) / "proj1"
        self.proj2 = Path(self.tmp.name) / "proj2"
        self.proj1.mkdir()
        self.proj2.mkdir()
        core._EVENTS_CACHE.clear()
        core._THREAD_META_CACHE.clear()
        core._set_bus(str(self.home1))
        with redirect_stdout(io.StringIO()):
            core.cmd_new(argparse.Namespace(
                title="First", sender="user", id="shared-id", max_rounds=3,
                decider="user", debate=False, text="Hello 1", file=None,
                project=str(self.proj1), from_gui=True,
            ))

    def test_meta_and_events_caches_avoid_rereading_and_isolate_by_path(self):
        # Warm cache across both helpers.
        self.assertEqual(["shared-id"], core.thread_ids_for_project(self.proj1))
        self.assertEqual(["shared-id"], core.filtered_thread_ids(self.proj1, "open"))

        real_open = open
        opened = []

        def counting_open(file, *args, **kwargs):
            text = str(file)
            if text.endswith("shared-id.jsonl"):
                opened.append(text)
            return real_open(file, *args, **kwargs)

        with patch("builtins.open", side_effect=counting_open), \
             patch.object(core, "_all_thread_ids", wraps=core._all_thread_ids) as scan_spy:
            with core._thread_ids_snapshot():
                self.assertEqual(["shared-id"], core.thread_ids_for_project(self.proj1))
                self.assertEqual(["shared-id"], core.filtered_thread_ids(self.proj1, "open"))
                core.attention_for("claude", self.proj1)
                core.semantic_nudge("claude", self.proj1)
            self.assertEqual(1, scan_spy.call_count)
        self.assertEqual([], opened)

        # Appending an event invalidates both _read_events and _thread_meta.
        thread_path = Path(core._thread_path("shared-id"))
        before_bytes = thread_path.read_bytes()
        with redirect_stdout(io.StringIO()):
            core.cmd_close(argparse.Namespace(thread="shared-id", text="Done", by="user"))
        self.assertEqual([], core.filtered_thread_ids(self.proj1, "open"))
        self.assertEqual(["shared-id"], core.filtered_thread_ids(self.proj1, "closed"))

        # Switching BUS with the same thread_id keeps cache keys strictly path-scoped.
        core._set_bus(str(self.home2))
        with redirect_stdout(io.StringIO()):
            core.cmd_new(argparse.Namespace(
                title="Second", sender="user", id="shared-id", max_rounds=3,
                decider="user", debate=False, text="Hello 2", file=None,
                project=str(self.proj2), from_gui=True,
            ))
        self.assertEqual(["shared-id"], core.thread_ids_for_project(self.proj2))
        self.assertEqual([], core.thread_ids_for_project(self.proj1))

        # Clearing _EVENTS_CACHE must also invalidate _THREAD_META_CACHE even if stamp is unchanged.
        core._set_bus(str(self.home1))
        self.assertEqual(["shared-id"], core.filtered_thread_ids(self.proj1, "closed"))
        st_before = os.stat(thread_path)
        thread_path.write_bytes(before_bytes)
        os.utime(thread_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))
        # Recreate equal size? Pad space before newline to keep exact byte size and mtime_ns.
        if len(before_bytes) < st_before.st_size:
            lines = before_bytes.decode("utf-8").splitlines()
            padded = (lines[0][:-1] + (" " * (st_before.st_size - len(before_bytes) + 1)) + "}\n").encode("utf-8")
            # Keep valid JSON by padding before closing brace.
            first_obj = json.loads(lines[0])
            pad_len = st_before.st_size - len(json.dumps(first_obj, ensure_ascii=False).encode("utf-8")) - 1
            if pad_len >= 0:
                first_obj["_pad"] = "x" * max(0, pad_len - len(',"_pad":""'))
                raw = json.dumps(first_obj, ensure_ascii=False).encode("utf-8")
                diff = st_before.st_size - len(raw) - 1
                if diff != 0:
                    first_obj["_pad"] += "y" * diff
                    raw = json.dumps(first_obj, ensure_ascii=False).encode("utf-8")
                thread_path.write_bytes(raw + b"\n")
                os.utime(thread_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))
        core._EVENTS_CACHE.clear()
        self.assertEqual(["shared-id"], core.filtered_thread_ids(self.proj1, "open"))


class BridgeChannelEventsCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paths = RuntimePaths(Path(self.tmp.name) / "bus")
        (self.paths.home / "threads").mkdir(parents=True)
        with bridge_mod._CHANNEL_EVENTS_LOCK:
            bridge_mod._CHANNEL_EVENTS_CACHE.clear()

    def test_channel_events_cache_hit_copy_safety_and_invalidation(self):
        jsonl = self.paths.home / "threads" / "ch1.jsonl"
        jsonl.write_text(json.dumps({"kind": "message", "from": "user", "text": "one"}) + "\n", encoding="utf-8")

        ev1 = bridge_mod._channel_events(self.paths, "ch1")
        self.assertEqual(1, len(ev1))
        # Caller mutation must not pollute cached copy.
        ev1.append({"kind": "bogus"})

        with patch.object(Path, "read_text", side_effect=AssertionError("Should hit cache")):
            ev2 = bridge_mod._channel_events(self.paths, "ch1")
        self.assertEqual(1, len(ev2))

        jsonl.write_text(
            json.dumps({"kind": "message", "from": "user", "text": "one"}) + "\n"
            + json.dumps({"kind": "message", "from": "claude", "text": "two"}) + "\n",
            encoding="utf-8",
        )
        ev3 = bridge_mod._channel_events(self.paths, "ch1")
        self.assertEqual(2, len(ev3))


class TelegramUiIdleTests(ControllerFixture):
    def test_ensure_worker_skips_dpapi_and_lock_when_running_and_healthy(self):
        self.store.write("worker-status", {"state": "running", "at": 100.0, "message": "ok"})
        self.store.write("worker-launch", {"at": 90.0, "attempts": 0})
        with patch.object(self.store, "get_token", side_effect=AssertionError("DPAPI get_token called")), \
             patch.object(self.store, "_locked", side_effect=AssertionError("worker-launch lock taken")):
            self.assertFalse(ensure_worker(core, self.store, now=110.0))

        # Non-zero attempts must fall through to reset attempts under lock.
        self.store.write("worker-launch", {"at": 90.0, "attempts": 2})
        with patch.object(self.store, "get_token", return_value="tok"):
            self.assertFalse(ensure_worker(core, self.store, now=110.0))
        self.assertEqual(0, self.store.read("worker-launch")["attempts"])

    def test_desktop_bridge_caches_settled_jobs_and_throttles_publish(self):
        selected = ["test"]
        bridge = DesktopBridge(
            core, self.store, str(self.project), "win-1",
            get_thread=lambda: selected[0],
            select_thread=lambda sid: selected.__setitem__(0, sid),
            launch_project=lambda _: None,
        )
        # Seed a settled job for this project and a job for another project.
        self.store.write("job-done1", {"id": "done1", "project": canonical_project(self.project), "op": "select", "thread": "test"})
        self.store.write("result-done1", {"id": "done1", "project": canonical_project(self.project), "status": "applied", "message": "ok"})
        other_proj = Path(self.tmp.name) / "other"
        other_proj.mkdir()
        self.store.write("job-other1", {"id": "other1", "project": canonical_project(other_proj), "op": "select", "thread": "x"})

        # Pass 1 populates _done_jobs.
        bridge.process_jobs(now=100.0)
        self.assertIn("job-done1", bridge._done_jobs)
        self.assertIn("job-other1", bridge._done_jobs)

        # Idle pass with explicit now must NOT read job-done1/other1 or lock dispatch-*.
        orig_read = self.store.read
        orig_locked = self.store._locked
        read_calls = []
        dispatch_locks = []

        def tracked_read(name, *args, **kwargs):
            if name.startswith(("job-", "result-")):
                read_calls.append(name)
            return orig_read(name, *args, **kwargs)

        def tracked_locked(name):
            if name.startswith("dispatch-"):
                dispatch_locks.append(name)
            return orig_locked(name)

        with patch.object(self.store, "read", side_effect=tracked_read), \
             patch.object(self.store, "_locked", side_effect=tracked_locked):
            bridge.process_jobs(now=101.0)
        self.assertEqual([], read_calls)
        self.assertEqual([], dispatch_locks)

        # Idle pass with now=None within 3s must take ZERO locks (publish throttled + _done_jobs hit).
        bridge.process_jobs()  # initial publish at monotonic time
        with patch.object(self.store, "read", side_effect=tracked_read), \
             patch.object(self.store, "_locked", side_effect=AssertionError("Took lock when throttled & idle")):
            bridge.process_jobs()
        self.assertEqual([], read_calls)

        # Modifying job-done1 invalidates _done_jobs cleanly and re-reads/locks dispatch-done1.
        self.store.write("job-done1", {"id": "done1", "project": canonical_project(self.project), "op": "select", "thread": "test", "rev": 2})
        read_calls.clear()
        dispatch_locks.clear()
        with patch.object(self.store, "read", side_effect=tracked_read), \
             patch.object(self.store, "_locked", side_effect=tracked_locked):
            bridge.process_jobs(now=102.0)
        self.assertIn("job-done1", read_calls)
        self.assertIn("dispatch-done1", dispatch_locks)

        # Publish throttling when now=None (live GUI loop): skips repeat write within 3s unless thread changes.
        with patch.object(bridge, "publish", wraps=bridge.publish) as pub_spy:
            first_count = pub_spy.call_count
            bridge.process_jobs()  # < 3s, same thread -> throttled
            self.assertEqual(first_count, pub_spy.call_count)
            selected[0] = "other-thread"
            bridge.process_jobs()  # thread changed -> publishes immediately
            self.assertEqual(first_count + 1, pub_spy.call_count)


class AntigravitySidecarIdleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paths = RuntimePaths(Path(self.tmp.name) / "bus")
        self.project = Path(self.tmp.name) / "proj"
        self.other = Path(self.tmp.name) / "other"
        self.project.mkdir()
        self.other.mkdir()
        (self.paths.home / "antigravity_wakes").mkdir(parents=True)
        self.canonical = canonical_project(self.project)
        touch_app(self.paths, self.project, "test", pid=os.getpid())

    def test_settled_wake_skips_project_transaction_and_project_filter_avoids_other_glob(self):
        wake_hash = hashlib.sha256(self.canonical.encode("utf-8")).hexdigest()
        wake_file = self.paths.home / "antigravity_wakes" / f"{wake_hash}.json"
        write_mapping_atomic(wake_file, {
            "version": 2,
            "project": self.canonical,
            "channel": "test",
            "session": "agy-1",
            "upto": 1,
            "message": "hi",
            "created_at": time.time(),
            "queue_result": {"state": "finished", "exit_code": 0, "error": ""},
        })
        # Write invalid active.json under another project to ensure project_filter never globs it.
        other_hash = hashlib.sha256(canonical_project(self.other).encode("utf-8")).hexdigest()
        other_active = self.paths.home / "launches_v2" / other_hash / "active.json"
        other_active.parent.mkdir(parents=True)
        other_active.write_text("{corrupt", encoding="utf-8")

        with patch.object(agy_mod, "resolve_agentapi_command", return_value=["agentapi"]), \
             patch.object(agy_mod, "_project_state_transaction", side_effect=AssertionError("Took lock on settled wake")), \
             patch.object(agy_mod, "touch_sidecar", side_effect=AssertionError("Touched sidecar when touch_heartbeat=False")):
            stats = agy_mod.process_sidecar_once(
                self.paths, project=self.project, env={}, touch_heartbeat=False,
            )
        self.assertEqual([], stats["errors"])
        self.assertEqual(0, stats["launches_started"])


class AuditDispatchIdleTests(unittest.TestCase):
    setUp = audit_fixtures.AuditDispatchTests.setUp
    events = audit_fixtures.AuditDispatchTests.events
    cli = audit_fixtures.AuditDispatchTests.cli
    begin_round = audit_fixtures.AuditDispatchTests.begin_round
    stage = audit_fixtures.AuditDispatchTests.stage
    ready = audit_fixtures.AuditDispatchTests.ready

    def test_idle_current_task_and_take_wake_take_zero_locks_and_still_fail_closed(self):
        import traodoi_audit_dispatch as audit_disp_mod

        with patch.object(audit_disp_mod, "_project_state_transaction", side_effect=AssertionError("Took project lock")), \
             patch.object(core, "_thread_write_transaction", side_effect=AssertionError("Took thread lock")):
            self.assertIsNone(self.dispatch.current_task(self.project, "claude", "primary-claude"))
            self.assertIsNone(self.dispatch.take_wake(self.project, "claude", "primary-claude"))

        # Corrupted launch state still falls through and raises InvalidStateError under lock.
        bad_active = self.dispatch.manager._directory(self.project, v2=True) / "active.json"
        bad_active.parent.mkdir(parents=True, exist_ok=True)
        bad_active.write_text('{"version": 999}', encoding="utf-8")
        with self.assertRaises(InvalidStateError):
            self.dispatch.current_task(self.project, "claude", "primary-claude")


class TelegramPollIdleTests(ControllerFixture):
    def test_poll_once_caches_settled_input_records(self):
        prefix = "input-" + telegram_mod._id(self.controller.identity) + "-"
        self.store.write(prefix + "10", {"update": {"update_id": 10}, "status": "done"})
        self.store.write(prefix + "11", {"update": {"update_id": 11, "message": {"from": {"id": 9, "is_bot": False}, "chat": {"id": 9, "type": "private"}, "date": 100, "text": "Trang thai"}}, "status": "received"})

        self.assertTrue(self.controller.poll_once())
        self.assertIn(prefix + "10", self.controller._settled_inputs)

        # Second poll_once marks input 11 settled on third pass.
        self.assertTrue(self.controller.poll_once())
        self.assertIn(prefix + "11", self.controller._settled_inputs)

        orig_read = self.store.read
        input_reads = []

        def tracked_read(name, *args, **kwargs):
            if name.startswith(prefix):
                input_reads.append(name)
            return orig_read(name, *args, **kwargs)

        with patch.object(self.store, "read", side_effect=tracked_read):
            self.assertTrue(self.controller.poll_once())
        self.assertEqual([], input_reads)


if __name__ == "__main__":
    unittest.main()
