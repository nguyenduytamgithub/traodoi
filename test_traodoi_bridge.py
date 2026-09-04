import json
import multiprocessing
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import traodoi_bridge as bridge
from traodoi_bridge import (
    InvalidStateError,
    RuntimePaths,
    append_jsonl,
    read_mapping,
    write_mapping_atomic,
)


def _append_large_records(path, worker, count, start_event):
    start_event.wait(timeout=10)
    for index in range(count):
        chunks = [
            f"{worker}:{index}:{chunk}:" + ("x" * 2048)
            for chunk in range(256)
        ]
        append_jsonl(
            path,
            {"worker": worker, "index": index, "chunks": chunks},
        )


def _claim_clean_join(
    bindings_path,
    project_root,
    channel_id,
    agent,
    token_id,
    session_id,
    start_event,
    result_queue,
):
    registry = bridge.BindingRegistry(bindings_path)
    if not start_event.wait(timeout=10):
        result_queue.put(("timeout", session_id, None))
        return
    try:
        binding = registry.claim_clean_join(
            project_root,
            channel_id,
            agent,
            token_id=token_id,
            new_session_id=session_id,
            adapter_receipt={"claimed_by": session_id},
            now=110.0,
        )
    except bridge.CleanJoinError as exc:
        result_queue.put(("error", session_id, str(exc)))
    else:
        result_queue.put(("ok", session_id, binding["generation"]))


def _append_sequenced_records(
    sequence_path,
    thread_path,
    worker,
    count,
    start_event,
    result_queue,
):
    journal = bridge.EventJournal(sequence_path)
    if not start_event.wait(timeout=10):
        result_queue.put(("timeout", worker, []))
        return
    sequences = [
        journal.append(
            thread_path,
            {"kind": "message", "from": worker, "text": str(index)},
        )
        for index in range(count)
    ]
    result_queue.put(("ok", worker, sequences))


def _deliver_once(cursor_path, thread_path, start_event, result_queue):
    if not start_event.wait(timeout=10):
        result_queue.put(("timeout", []))
        return
    rendered = []

    def render(snapshots):
        messages = [message["text"] for snapshot in snapshots for message in snapshot.unread]
        return "\n".join(messages)

    bridge.deliver_unread(
        cursor_path,
        "codex",
        {"thread-1": thread_path},
        render=render,
        output=rendered.append,
    )
    result_queue.put(("ok", rendered))


class RuntimePathsTests(unittest.TestCase):
    def test_resolve_uses_local_app_data_by_default(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            local_app_data = Path(temp_dir) / "LocalAppData"
            with patch.dict(
                os.environ,
                {"LOCALAPPDATA": str(local_app_data)},
                clear=True,
            ):
                paths = RuntimePaths.resolve()

        self.assertEqual(local_app_data / "TraoDoi", paths.home)

    def test_resolve_honors_traodoi_home_override(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            override = Path(temp_dir) / "isolated-home"
            with patch.dict(
                os.environ,
                {
                    "LOCALAPPDATA": str(Path(temp_dir) / "ignored"),
                    "TRAODOI_HOME": str(override),
                },
                clear=True,
            ):
                paths = RuntimePaths.resolve()

        self.assertEqual(override, paths.home)

    def test_runtime_state_paths_are_explicit_children_of_home(self):
        home = Path("runtime-home")

        paths = RuntimePaths(home=home)

        self.assertEqual(home / "bus", paths.bus_path)
        self.assertEqual(home / "app_config.json", paths.app_config_path)
        self.assertEqual(home / "app-lease.json", paths.app_lease_path)
        self.assertEqual(home / "bindings.json", paths.bindings_path)
        self.assertEqual(home / "delivery_artifacts", paths.delivery_artifacts_path)
        self.assertEqual(home / "event-sequence.json", paths.event_sequence_path)
        self.assertEqual(home / "wake_outbox.json", paths.wake_outbox_path)


class AppContextTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.paths = RuntimePaths(home=self.home)
        self.project = self.home / "project"

    def test_absent_context_is_an_opt_in_noop(self):
        self.assertIsNone(bridge.resolve_app_context(self.paths, environ={}))
        self.assertFalse(self.paths.app_config_path.exists())

    def test_saved_context_is_canonical_validated_and_round_trips(self):
        context = bridge.save_app_context(
            self.paths,
            self.project / "nested" / "..",
            "channel-1",
        )

        self.assertEqual(self.project.resolve(), Path(context.project_root))
        self.assertEqual("channel-1", context.channel_id)
        self.assertEqual(context, bridge.resolve_app_context(self.paths, environ={}))

    def test_invalid_config_is_typed_instead_of_silently_ignored(self):
        invalid_values = (
            [],
            {"schema_version": 1, "project_root": "", "channel_id": "channel-1"},
            {"schema_version": 1, "project_root": str(self.project)},
            {"schema_version": 2, "project_root": str(self.project), "channel_id": "channel-1"},
        )
        for invalid in invalid_values:
            with self.subTest(invalid=invalid):
                self.paths.app_config_path.write_text(
                    json.dumps(invalid),
                    encoding="utf-8",
                )
                with self.assertRaises(InvalidStateError):
                    bridge.resolve_app_context(self.paths, environ={})

    def test_explicit_then_environment_context_override_saved_config(self):
        bridge.save_app_context(self.paths, self.project, "saved")
        environment_project = self.home / "environment-project"
        explicit_project = self.home / "explicit-project"

        from_environment = bridge.resolve_app_context(
            self.paths,
            environ={
                "TRAODOI_PROJECT_ROOT": str(environment_project),
                "TRAODOI_CHANNEL_ID": "environment",
            },
        )
        explicit = bridge.resolve_app_context(
            self.paths,
            project_root=explicit_project,
            channel_id="explicit",
            environ={
                "TRAODOI_PROJECT_ROOT": str(environment_project),
                "TRAODOI_CHANNEL_ID": "environment",
            },
        )

        self.assertEqual(environment_project.resolve(), Path(from_environment.project_root))
        self.assertEqual("environment", from_environment.channel_id)
        self.assertEqual(explicit_project.resolve(), Path(explicit.project_root))
        self.assertEqual("explicit", explicit.channel_id)

    def test_partial_explicit_or_environment_context_is_rejected(self):
        with self.assertRaises(ValueError):
            bridge.resolve_app_context(
                self.paths,
                project_root=self.project,
                environ={},
            )
        with self.assertRaises(ValueError):
            bridge.resolve_app_context(
                self.paths,
                environ={"TRAODOI_CHANNEL_ID": "channel-only"},
            )


class StorageContractTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)

    def test_missing_mapping_is_empty(self):
        self.assertEqual({}, read_mapping(self.home / "missing.json"))

    def test_mapping_round_trip_preserves_unicode_data(self):
        path = self.home / "state" / "mapping.json"
        expected = {"agent": "Codex", "message": "Xin chao độc lập", "round": 1}

        write_mapping_atomic(path, expected)

        self.assertEqual(expected, read_mapping(path))

    def test_write_mapping_atomic_retries_transient_replace_failure(self):
        path = self.home / "state" / "mapping.json"
        expected = {"status": "ready"}
        real_replace = os.replace
        replace_calls = 0

        def replace_after_transient_failures(source, destination):
            nonlocal replace_calls
            replace_calls += 1
            if replace_calls < 3:
                raise PermissionError(13, "sharing violation", str(path), 5)
            return real_replace(source, destination)

        with (
            patch(
                "traodoi_bridge.os.replace",
                side_effect=replace_after_transient_failures,
            ),
            patch("traodoi_bridge.time.sleep") as sleep,
        ):
            write_mapping_atomic(path, expected)

        self.assertEqual(3, replace_calls)
        self.assertEqual(2, sleep.call_count)
        self.assertEqual(expected, read_mapping(path))

    def test_write_mapping_atomic_stops_retrying_permanent_replace_failure(self):
        path = self.home / "state" / "mapping.json"
        path.parent.mkdir(parents=True)

        with (
            patch(
                "traodoi_bridge.os.replace",
                side_effect=PermissionError(
                    13,
                    "sharing violation",
                    str(path),
                    5,
                ),
            ) as replace,
            patch("traodoi_bridge.time.sleep") as sleep,
        ):
            with self.assertRaises(PermissionError):
                write_mapping_atomic(path, {"status": "blocked"})

        self.assertEqual(5, replace.call_count)
        self.assertEqual(4, sleep.call_count)
        self.assertTrue(all(call.args[0] <= 0.1 for call in sleep.call_args_list))
        self.assertEqual([], list(path.parent.glob(f".{path.name}.*.tmp")))

    def test_write_mapping_atomic_closes_descriptor_when_fdopen_fails(self):
        path = self.home / "state" / "mapping.json"
        created = {}
        real_mkstemp = tempfile.mkstemp

        def capture_temp_file(*args, **kwargs):
            descriptor, temp_name = real_mkstemp(*args, **kwargs)
            created["descriptor"] = descriptor
            created["path"] = Path(temp_name)

            def cleanup_leak_from_red_test():
                try:
                    os.fstat(descriptor)
                except OSError:
                    pass
                else:
                    os.close(descriptor)
                Path(temp_name).unlink(missing_ok=True)

            self.addCleanup(cleanup_leak_from_red_test)
            return descriptor, temp_name

        with (
            patch(
                "traodoi_bridge.tempfile.mkstemp",
                side_effect=capture_temp_file,
            ),
            patch(
                "traodoi_bridge.os.fdopen",
                side_effect=OSError("fdopen failed"),
            ),
        ):
            with self.assertRaisesRegex(OSError, "fdopen failed"):
                write_mapping_atomic(path, {"status": "ready"})

        with self.assertRaises(OSError):
            os.fstat(created["descriptor"])
        self.assertFalse(created["path"].exists())

    def test_read_mapping_rejects_non_mapping_json_roots(self):
        path = self.home / "state.json"
        for invalid_value in ([], False, "text", 7):
            with self.subTest(invalid_value=invalid_value):
                path.write_text(
                    json.dumps(invalid_value, ensure_ascii=False),
                    encoding="utf-8",
                )

                with self.assertRaises(InvalidStateError):
                    read_mapping(path)

    def test_append_jsonl_writes_one_compact_utf8_line(self):
        path = self.home / "events" / "bridge.jsonl"
        record = {"message": "Xin chào", "round": 1}

        append_jsonl(path, record)

        raw = path.read_bytes()
        self.assertEqual(
            '{"message":"Xin chào","round":1}\n',
            raw.decode("utf-8"),
        )
        self.assertEqual(record, json.loads(raw))

    def test_append_jsonl_serialization_failure_leaves_file_unchanged(self):
        path = self.home / "events.jsonl"
        original = b'{"existing":true}\n'
        path.write_bytes(original)

        with self.assertRaises(TypeError):
            append_jsonl(path, {"prefix": "written", "invalid": object()})

        self.assertEqual(original, path.read_bytes())

    def test_append_jsonl_keeps_large_multiprocess_records_intact(self):
        path = self.home / "events.jsonl"
        context = multiprocessing.get_context("spawn")
        start_event = context.Event()
        worker_count = 4
        records_per_worker = 6
        processes = [
            context.Process(
                target=_append_large_records,
                args=(path, worker, records_per_worker, start_event),
            )
            for worker in range(worker_count)
        ]

        try:
            for process in processes:
                process.start()
            start_event.set()
            for process in processes:
                process.join(timeout=30)

            for process in processes:
                self.assertFalse(process.is_alive(), "append worker timed out")
                self.assertEqual(0, process.exitcode)
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
                process.close()

        records = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(worker_count * records_per_worker, len(records))
        self.assertEqual(
            {
                (worker, index)
                for worker in range(worker_count)
                for index in range(records_per_worker)
            },
            {(record["worker"], record["index"]) for record in records},
        )


class EventJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.sequence_path = self.home / "event-sequence.json"

    def test_append_adds_positive_monotonic_sequence_and_preserves_legacy_lines(self):
        thread_path = self.home / "threads" / "legacy.jsonl"
        append_jsonl(thread_path, {"kind": "message", "text": "legacy"})
        journal = bridge.EventJournal(self.sequence_path)

        first = journal.append(thread_path, {"kind": "message", "text": "one"})
        second = journal.append(thread_path, {"kind": "decision", "text": "two"})

        records = [json.loads(line) for line in thread_path.read_text(encoding="utf-8").splitlines()]
        self.assertNotIn("event_seq", records[0])
        self.assertEqual([1, 2], [first, second])
        self.assertEqual([1, 2], [record["event_seq"] for record in records[1:]])

    def test_two_processes_never_duplicate_or_reorder_global_sequence(self):
        thread_path = self.home / "threads" / "shared.jsonl"
        context = multiprocessing.get_context("spawn")
        start_event = context.Event()
        result_queue = context.Queue()
        workers = ("claude", "codex")
        per_worker = 12
        processes = [
            context.Process(
                target=_append_sequenced_records,
                args=(
                    self.sequence_path,
                    thread_path,
                    worker,
                    per_worker,
                    start_event,
                    result_queue,
                ),
            )
            for worker in workers
        ]

        try:
            for process in processes:
                process.start()
            start_event.set()
            for process in processes:
                process.join(timeout=20)
            for process in processes:
                self.assertFalse(process.is_alive(), "sequence worker timed out")
                self.assertEqual(0, process.exitcode)
            results = [result_queue.get(timeout=5) for _process in processes]
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
                process.close()
            result_queue.close()
            result_queue.join_thread()

        self.assertTrue(all(result[0] == "ok" for result in results))
        records = [json.loads(line) for line in thread_path.read_text(encoding="utf-8").splitlines()]
        sequences = [record["event_seq"] for record in records]
        self.assertEqual(list(range(1, per_worker * len(workers) + 1)), sequences)
        self.assertEqual(len(sequences), len(set(sequences)))


class _CursorDeliveryBase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.cursor_path = self.home / "cursors" / "codex.json"
        self.thread_path = self.home / "threads" / "thread-1.jsonl"

    @staticmethod
    def _render_texts(snapshots):
        return "|".join(
            message["text"]
            for snapshot in snapshots
            for message in snapshot.unread
        )

    def _deliver(self, *, peek=False, render=None, output=None):
        rendered = []
        count = bridge.deliver_unread(
            self.cursor_path,
            "codex",
            {"thread-1": self.thread_path},
            render=render or self._render_texts,
            output=output or rendered.append,
            peek=peek,
        )
        return count, rendered


class CursorDeliveryTests(_CursorDeliveryBase):
    def test_corrupt_or_non_mapping_jsonl_is_degraded_and_cursor_is_byte_identical(self):
        invalid_lines = ("{not-json}\n", "[]\n")
        for invalid_line in invalid_lines:
            with self.subTest(invalid_line=invalid_line.strip()):
                self.thread_path.parent.mkdir(parents=True, exist_ok=True)
                self.thread_path.write_text(invalid_line, encoding="utf-8")
                self.cursor_path.parent.mkdir(parents=True, exist_ok=True)
                original = b'{"thread-1":0}\n'
                self.cursor_path.write_bytes(original)

                with self.assertRaises(bridge.DegradedStateError):
                    self._deliver()

                self.assertEqual(original, self.cursor_path.read_bytes())

    def test_unscoped_legacy_events_cannot_be_absorbed_by_another_context(self):
        project_a = os.path.normcase(str((self.home / "project-a").resolve()))
        project_b = os.path.normcase(str((self.home / "project-b").resolve()))
        append_jsonl(
            self.thread_path,
            {"kind": "message", "from": "claude", "text": "legacy A"},
        )
        append_jsonl(
            self.thread_path,
            {
                "kind": "message",
                "from": "claude",
                "text": "new B",
                "project_root": project_b,
                "channel_id": "channel-b",
            },
        )

        with self.assertRaisesRegex(bridge.DegradedStateError, "legacy.*context"):
            bridge.deliver_unread(
                self.cursor_path,
                "codex",
                {"thread-1": self.thread_path},
                render=self._render_texts,
                output=lambda _text: None,
                delivery_scope=(project_b, "channel-b"),
                legacy_scope=(project_a, "channel-a"),
            )

        self.assertFalse(self.cursor_path.exists())


class WakeOutboxTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.path = self.home / "wake_outbox.json"
        self.outbox = bridge.WakeOutbox(self.path)

    def test_ten_claims_for_same_generation_coalesce_to_one_pending_wake(self):
        claims = [
            self.outbox.claim_wake(
                "channel-1",
                "codex",
                3,
                upto_event=event_seq,
                now=100.0 + event_seq,
            )
            for event_seq in range(1, 11)
        ]

        self.assertTrue(claims[0]["created"])
        self.assertTrue(all(not claim["created"] for claim in claims[1:]))
        self.assertEqual(1, len({claim["wake_id"] for claim in claims}))
        persisted = read_mapping(self.path)
        wakes = list(persisted["wakes"].values())
        self.assertEqual(1, len(wakes))
        self.assertEqual(10, wakes[0]["upto_event"])
        self.assertEqual("pending", wakes[0]["state"])
        self.assertEqual(0, wakes[0]["attempts"])
        self.assertIsNone(wakes[0]["last_error"])

    def _write_v1_unscoped_wake(self, *, agent="codex", state="pending"):
        key = json.dumps(["channel-1", agent, 3], separators=(",", ":"))
        record = {
            "wake_id": "11111111-1111-4111-8111-111111111111",
            "channel_id": "channel-1",
            "agent": agent,
            "generation": 3,
            "upto_event": 10,
            "state": state,
            "created_at": 100.0,
            "attempts": 0,
            "last_error": None,
            "next_retry_at": None,
            "dispatched_at": 100.0 if state == "dispatched" else None,
            "dispatch_id": None,
            "started_at": None,
        }
        write_mapping_atomic(
            self.path, {"schema_version": 1, "wakes": {key: record}}
        )
        return record["wake_id"]

    def test_v1_unscoped_wake_migrates_only_with_matching_saved_context(self):
        wake_id = self._write_v1_unscoped_wake()
        paths = bridge.RuntimePaths(home=self.home)
        project = self.home / "legacy project"
        bridge.save_app_context(paths, project, "channel-1")

        wake = bridge.WakeOutbox(
            self.path, default_project_root=project
        ).get_wake("channel-1", "codex", 3)

        self.assertEqual(wake_id, wake["wake_id"])
        self.assertEqual(os.path.normcase(str(project.resolve())), wake["project_root"])
        persisted = read_mapping(self.path)
        self.assertEqual(bridge.WAKE_SCHEMA_VERSION, persisted["schema_version"])
        self.assertEqual(4, len(json.loads(next(iter(persisted["wakes"])))))
        self.assertEqual(
            {
                "schema_version": 1,
                "project_root": os.path.normcase(str(project.resolve())),
                "channel_id": "channel-1",
            },
            read_mapping(paths.legacy_context_path),
        )

    def test_v1_migration_retains_evidence_when_legacy_pin_cannot_be_written(self):
        self._write_v1_unscoped_wake()
        paths = bridge.RuntimePaths(home=self.home)
        project = self.home / "legacy project"
        bridge.save_app_context(paths, project, "channel-1")
        original_outbox = self.path.read_bytes()
        original_write = bridge.write_mapping_atomic

        def fail_legacy_pin(path, value):
            if Path(path) == paths.legacy_context_path:
                raise OSError("legacy pin failed")
            return original_write(path, value)

        with patch.object(
            bridge, "write_mapping_atomic", side_effect=fail_legacy_pin
        ):
            with self.assertRaisesRegex(
                bridge.DegradedStateError, "legacy wake context"
            ):
                bridge.WakeOutbox(self.path).get_wake_by_id(
                    "11111111-1111-4111-8111-111111111111"
                )

        self.assertEqual(original_outbox, self.path.read_bytes())
        self.assertFalse(paths.legacy_context_path.exists())

    def test_v1_unscoped_wake_without_provable_context_is_retained_degraded(self):
        self._write_v1_unscoped_wake()
        original = self.path.read_bytes()

        with self.assertRaisesRegex(bridge.DegradedStateError, "legacy wake context"):
            self.outbox.get_wake("channel-1", "codex", 3)

        self.assertEqual(original, self.path.read_bytes())

    def test_v1_claude_dispatched_wake_migrates_to_retryable_pending(self):
        wake_id = self._write_v1_unscoped_wake(
            agent="claude", state="dispatched"
        )
        paths = bridge.RuntimePaths(home=self.home)
        project = self.home / "legacy project"
        bridge.ensure_legacy_context(paths, project, "channel-1")

        wake = bridge.WakeOutbox(self.path).get_wake_by_id(wake_id)

        self.assertEqual("pending", wake["state"])
        self.assertIsNone(wake["dispatched_at"])
        self.assertIsNone(wake["next_retry_at"])
        self.assertIn("legacy Claude", wake["last_error"])

    def test_dispatched_wake_reclaim_never_reduces_coverage(self):
        dispatched = self.outbox.claim_wake(
            "channel-1", "codex", 3, upto_event=10, now=100.0
        )
        state = read_mapping(self.path)
        record = next(iter(state["wakes"].values()))
        record["state"] = "dispatched"
        write_mapping_atomic(self.path, state)

        reclaimed = self.outbox.claim_wake(
            "channel-1", "codex", 3, upto_event=5, now=101.0
        )
        raised = self.outbox.claim_wake(
            "channel-1", "codex", 3, upto_event=12, now=102.0
        )

        self.assertFalse(reclaimed["created"])
        self.assertEqual(dispatched["wake_id"], reclaimed["wake_id"])
        self.assertEqual(10, reclaimed["upto_event"])
        self.assertTrue(raised["created"])
        self.assertNotEqual(reclaimed["wake_id"], raised["wake_id"])
        self.assertEqual(12, raised["upto_event"])
        wakes = list(read_mapping(self.path)["wakes"].values())
        self.assertEqual(1, len(wakes))
        self.assertEqual("pending", wakes[0]["state"])
        self.assertEqual(12, wakes[0]["upto_event"])

    def test_clear_requires_exact_wake_id_and_generation(self):
        claim = self.outbox.claim_wake(
            "channel-1", "codex", 2, upto_event=8, now=100.0
        )
        original = self.path.read_bytes()

        self.assertFalse(
            self.outbox.clear_wake(
                "channel-1", "codex", 2, wake_id=str(uuid.uuid4())
            )
        )
        self.assertEqual(original, self.path.read_bytes())
        self.assertFalse(
            self.outbox.clear_wake(
                "channel-1", "codex", 1, wake_id=claim["wake_id"]
            )
        )
        self.assertEqual(original, self.path.read_bytes())
        self.assertTrue(
            self.outbox.clear_wake(
                "channel-1", "codex", 2, wake_id=claim["wake_id"]
            )
        )
        self.assertEqual({}, read_mapping(self.path)["wakes"])

    def test_new_generation_supersedes_old_generation_entry(self):
        old = self.outbox.claim_wake(
            "channel-1", "claude", 1, upto_event=4, now=100.0
        )

        current = self.outbox.claim_wake(
            "channel-1", "claude", 2, upto_event=5, now=101.0
        )

        self.assertTrue(current["created"])
        self.assertNotEqual(old["wake_id"], current["wake_id"])
        wakes = list(read_mapping(self.path)["wakes"].values())
        self.assertEqual(1, len(wakes))
        self.assertEqual(2, wakes[0]["generation"])
        self.assertFalse(
            self.outbox.clear_wake(
                "channel-1", "claude", 1, wake_id=old["wake_id"]
            )
        )

    def test_stale_generation_cannot_replace_a_newer_pending_wake(self):
        current = self.outbox.claim_wake(
            "channel-1", "codex", 2, upto_event=8, now=101.0
        )
        original = self.path.read_bytes()

        with self.assertRaises(bridge.StaleWakeGenerationError):
            self.outbox.claim_wake(
                "channel-1", "codex", 1, upto_event=9, now=102.0
            )

        self.assertEqual(original, self.path.read_bytes())
        persisted = list(read_mapping(self.path)["wakes"].values())
        self.assertEqual([current["wake_id"]], [record["wake_id"] for record in persisted])

    def test_malformed_persisted_state_is_typed_and_never_mutated(self):
        invalid_states = (
            [],
            {},
            {"schema_version": True, "wakes": {}},
            {"schema_version": 1, "wakes": []},
            {
                "schema_version": 1,
                "wakes": {
                    '["channel-1","codex",1]': {
                        "wake_id": "not-a-uuid",
                        "channel_id": "channel-1",
                        "agent": "codex",
                        "generation": 1,
                        "upto_event": 1,
                        "state": "pending",
                        "created_at": 100.0,
                        "attempts": 0,
                        "last_error": None,
                    }
                },
            },
        )
        for invalid_state in invalid_states:
            with self.subTest(invalid_state=invalid_state):
                original = json.dumps(invalid_state).encode("utf-8")
                self.path.write_bytes(original)

                with self.assertRaises(InvalidStateError):
                    self.outbox.claim_wake(
                        "channel-1", "codex", 1, upto_event=1, now=100.0
                    )
                self.assertEqual(original, self.path.read_bytes())
                with self.assertRaises(InvalidStateError):
                    self.outbox.clear_wake(
                        "channel-1", "codex", 1, wake_id=str(uuid.uuid4())
                    )
                self.assertEqual(original, self.path.read_bytes())


class RecipientWakeTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.paths = RuntimePaths(home=self.home)
        self.project_root = self.home / "project"
        self.channel_id = "channel-1"
        self.registry = bridge.BindingRegistry(self.paths.bindings_path)

    def _bind(self, agent, session_id=None):
        return self.registry.bind(
            self.project_root,
            self.channel_id,
            agent,
            session_id or f"session-{agent}",
            now=100.0,
        )

    def _live_app(self):
        return bridge.AppLease.acquire(
            self.paths.app_lease_path,
            self.home / "bus",
            pid=os.getpid(),
            now=100.0,
        )

    def _queue(self, sender, *, expected_generations=None, process_alive=None):
        return bridge.queue_recipient_wakes(
            self.paths,
            project_root=self.project_root,
            channel_id=self.channel_id,
            sender=sender,
            upto_event=9,
            expected_generations=expected_generations,
            now=100.0,
            process_alive=process_alive or (lambda _pid: True),
        )

    def test_sender_is_filtered_and_only_bound_recipient_is_claimed(self):
        self._bind("claude")
        codex = self._bind("codex")
        self._live_app()

        claims = self._queue("claude")

        self.assertEqual(1, len(claims))
        self.assertEqual("codex", claims[0]["agent"])
        self.assertEqual(codex["generation"], claims[0]["generation"])

    def test_unbound_disabled_and_dead_app_recipients_are_not_claimed(self):
        self._live_app()
        self.assertEqual([], self._queue("claude"))
        binding = self._bind("codex")
        self.assertTrue(
            self.registry.disable(
                self.project_root,
                self.channel_id,
                "codex",
                expected_session_id=binding["session_id"],
                expected_generation=binding["generation"],
                now=101.0,
            )
        )
        self.assertEqual([], self._queue("claude"))

        self._bind("codex")
        self.assertEqual([], self._queue("claude", process_alive=lambda _pid: False))
        self.assertFalse(self.paths.wake_outbox_path.exists())

    def test_binding_generation_mismatch_is_filtered(self):
        binding = self._bind("codex")
        self._live_app()

        mismatch = self._queue(
            "claude",
            expected_generations={"codex": binding["generation"] + 1},
        )
        matching = self._queue(
            "claude",
            expected_generations={"codex": binding["generation"]},
        )

        self.assertEqual([], mismatch)
        self.assertEqual(1, len(matching))

    def test_notifier_does_not_touch_delivery_cursor(self):
        self._bind("codex")
        self._live_app()
        cursor_path = self.home / "cursors" / "codex.json"
        cursor_path.parent.mkdir(parents=True)
        original = b'{"thread-1":7}\n'
        cursor_path.write_bytes(original)

        self._queue("claude")

        self.assertEqual(original, cursor_path.read_bytes())


class CursorDeliveryContinuationTests(_CursorDeliveryBase):
    def test_concurrent_readers_for_same_agent_deliver_batch_once(self):
        append_jsonl(
            self.thread_path,
            {"kind": "message", "from": "claude", "text": "only once"},
        )
        context = multiprocessing.get_context("spawn")
        start_event = context.Event()
        result_queue = context.Queue()
        processes = [
            context.Process(
                target=_deliver_once,
                args=(self.cursor_path, self.thread_path, start_event, result_queue),
            )
            for _index in range(2)
        ]

        try:
            for process in processes:
                process.start()
            start_event.set()
            for process in processes:
                process.join(timeout=20)
            for process in processes:
                self.assertFalse(process.is_alive(), "delivery worker timed out")
                self.assertEqual(0, process.exitcode)
            results = [result_queue.get(timeout=5) for _process in processes]
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
                process.close()
            result_queue.close()
            result_queue.join_thread()

        delivered = [item for status, batches in results if status == "ok" for item in batches]
        self.assertEqual(1, delivered.count("only once"))
        self.assertEqual({"thread-1": 1}, read_mapping(self.cursor_path))

    def test_message_appended_after_snapshot_remains_unread(self):
        append_jsonl(
            self.thread_path,
            {"kind": "message", "from": "claude", "text": "first"},
        )

        def render_then_append(snapshots):
            append_jsonl(
                self.thread_path,
                {"kind": "message", "from": "claude", "text": "second"},
            )
            return self._render_texts(snapshots)

        first_count, first_output = self._deliver(render=render_then_append)
        second_count, second_output = self._deliver()

        self.assertEqual((1, ["first"]), (first_count, first_output))
        self.assertEqual((1, ["second"]), (second_count, second_output))
        self.assertEqual({"thread-1": 2}, read_mapping(self.cursor_path))

    def test_output_failure_does_not_advance_cursor(self):
        append_jsonl(
            self.thread_path,
            {"kind": "message", "from": "claude", "text": "retry me"},
        )

        def fail_output(_text):
            raise OSError("stdout failed")

        with self.assertRaisesRegex(OSError, "stdout failed"):
            self._deliver(output=fail_output)

        self.assertFalse(self.cursor_path.exists())
        self.assertEqual((1, ["retry me"]), self._deliver())

    def test_self_sender_is_filtered_but_cursor_advances_through_snapshot(self):
        append_jsonl(
            self.thread_path,
            {"kind": "message", "from": "codex", "text": "self"},
        )

        first_count, first_output = self._deliver()
        append_jsonl(
            self.thread_path,
            {"kind": "message", "from": "claude", "text": "other"},
        )
        second_count, second_output = self._deliver()

        self.assertEqual((0, [""]), (first_count, first_output))
        self.assertEqual({"thread-1": 2}, read_mapping(self.cursor_path))
        self.assertEqual((1, ["other"]), (second_count, second_output))

    def test_peek_delivers_without_creating_or_advancing_cursor(self):
        append_jsonl(
            self.thread_path,
            {"kind": "message", "from": "claude", "text": "still unread"},
        )

        first = self._deliver(peek=True)
        second = self._deliver(peek=True)

        self.assertEqual((1, ["still unread"]), first)
        self.assertEqual(first, second)
        self.assertFalse(self.cursor_path.exists())

    def test_invalid_cursor_schema_is_rejected_without_mutation(self):
        append_jsonl(
            self.thread_path,
            {"kind": "message", "from": "claude", "text": "hello"},
        )
        invalid_values = ([], {"thread-1": -1}, {"thread-1": True}, {"": 0})
        for invalid_value in invalid_values:
            with self.subTest(invalid_value=invalid_value):
                self.cursor_path.parent.mkdir(parents=True, exist_ok=True)
                original = json.dumps(invalid_value).encode("utf-8")
                self.cursor_path.write_bytes(original)

                with self.assertRaises(InvalidStateError):
                    self._deliver()

                self.assertEqual(original, self.cursor_path.read_bytes())


class AppLeaseTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.lease_path = self.home / "app-lease.json"
        self.bus_path = self.home / "bus"

    def test_acquire_writes_valid_owned_lease_and_live_check_accepts_boundary(self):
        lease = bridge.AppLease.acquire(
            self.lease_path,
            self.bus_path,
            pid=321,
            now=100.0,
        )

        state = read_mapping(self.lease_path)
        self.assertEqual(1, state["schema_version"])
        self.assertEqual(lease.instance_id, state["instance_id"])
        self.assertEqual(lease.instance_id, str(uuid.UUID(lease.instance_id)))
        self.assertEqual(321, state["pid"])
        self.assertEqual(100.0, state["started_at"])
        self.assertEqual(100.0, state["heartbeat_at"])
        self.assertEqual(str(self.bus_path.resolve()), state["bus_path"])
        self.assertTrue(
            bridge.AppLease.is_live(
                self.lease_path,
                now=130.0,
                max_age=30.0,
                process_alive=lambda pid: pid == 321,
            )
        )

    def test_is_live_rejects_stale_heartbeat_and_dead_process(self):
        bridge.AppLease.acquire(
            self.lease_path,
            self.bus_path,
            pid=321,
            now=100.0,
        )

        self.assertFalse(
            bridge.AppLease.is_live(
                self.lease_path,
                now=130.001,
                max_age=30.0,
                process_alive=lambda _pid: True,
            )
        )
        self.assertFalse(
            bridge.AppLease.is_live(
                self.lease_path,
                now=101.0,
                process_alive=lambda _pid: False,
            )
        )

    def test_old_owner_cannot_heartbeat_over_or_close_new_lease(self):
        old_lease = bridge.AppLease.acquire(
            self.lease_path,
            self.bus_path,
            pid=111,
            now=100.0,
        )
        new_lease = bridge.AppLease.acquire(
            self.lease_path,
            self.bus_path,
            pid=222,
            now=101.0,
        )
        new_state = read_mapping(self.lease_path)

        self.assertFalse(old_lease.heartbeat(now=102.0))
        self.assertEqual(new_state, read_mapping(self.lease_path))
        self.assertTrue(new_lease.heartbeat(now=103.0))
        self.assertEqual(103.0, read_mapping(self.lease_path)["heartbeat_at"])
        self.assertFalse(old_lease.close())
        self.assertTrue(self.lease_path.exists())
        self.assertEqual(new_lease.instance_id, read_mapping(self.lease_path)["instance_id"])
        self.assertTrue(new_lease.close())
        self.assertFalse(self.lease_path.exists())

    def test_missing_lease_is_not_live_and_close_is_a_safe_noop(self):
        self.assertFalse(
            bridge.AppLease.is_live(
                self.lease_path,
                process_alive=lambda _pid: True,
            )
        )
        lease = bridge.AppLease.acquire(
            self.lease_path,
            self.bus_path,
            pid=123,
            now=100.0,
        )
        self.lease_path.unlink()
        self.assertFalse(lease.close())

    def test_malformed_lease_state_is_typed_and_never_overwritten(self):
        invalid_states = (
            [],
            {"schema_version": 99},
            {
                "schema_version": True,
                "instance_id": "fb0db0b1-f087-40fc-953b-3f15388fda34",
                "pid": 1,
                "started_at": 1.0,
                "heartbeat_at": 1.0,
                "bus_path": str(self.bus_path.resolve()),
            },
            {
                "schema_version": 1,
                "instance_id": "not-a-uuid",
                "pid": 1,
                "started_at": 1.0,
                "heartbeat_at": 1.0,
                "bus_path": str(self.bus_path.resolve()),
            },
        )
        for invalid_state in invalid_states:
            with self.subTest(invalid_state=invalid_state):
                original = json.dumps(invalid_state).encode("utf-8")
                self.lease_path.write_bytes(original)

                with self.assertRaises(InvalidStateError):
                    bridge.AppLease.acquire(
                        self.lease_path,
                        self.bus_path,
                        pid=123,
                        now=100.0,
                    )
                with self.assertRaises(InvalidStateError):
                    bridge.AppLease.is_live(
                        self.lease_path,
                        now=100.0,
                        process_alive=lambda _pid: True,
                    )

                self.assertEqual(original, self.lease_path.read_bytes())

    def test_heartbeat_and_close_reject_malformed_owned_lease_without_mutation(self):
        lease = bridge.AppLease.acquire(
            self.lease_path,
            self.bus_path,
            pid=123,
            now=100.0,
        )
        state = read_mapping(self.lease_path)
        state["heartbeat_at"] = "invalid"
        write_mapping_atomic(self.lease_path, state)
        original = self.lease_path.read_bytes()

        with self.assertRaises(InvalidStateError):
            lease.heartbeat(now=101.0)
        with self.assertRaises(InvalidStateError):
            lease.close()

        self.assertEqual(original, self.lease_path.read_bytes())


class BindingRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.bindings_path = self.home / "bindings.json"
        self.project_root = self.home / "project"
        self.registry = bridge.BindingRegistry(self.bindings_path)

    def test_canonical_key_resolves_project_and_validates_dimensions(self):
        equivalent_root = self.project_root / "nested" / ".."

        key = self.registry.canonical_key(
            equivalent_root,
            "channel-1",
            "codex",
        )

        self.assertEqual(
            (
                os.path.normcase(str(self.project_root.resolve())),
                "channel-1",
                "codex",
            ),
            key,
        )
        with self.assertRaises(ValueError):
            self.registry.canonical_key(self.project_root, "  ", "codex")
        with self.assertRaises(ValueError):
            self.registry.canonical_key(self.project_root, "channel-1", "Codex")

    def test_first_bind_and_same_session_refresh_keep_generation_one(self):
        first = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt={"cursor": "a"},
            now=100.0,
        )
        refreshed = self.registry.bind(
            self.project_root / ".",
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt={"cursor": "b"},
            now=101.0,
        )

        self.assertEqual(1, first["generation"])
        self.assertEqual(1, refreshed["generation"])
        self.assertEqual(101.0, refreshed["last_seen"])
        self.assertEqual({"cursor": "b"}, refreshed["adapter_receipt"])
        self.assertEqual(refreshed, self.registry.get(self.project_root, "channel-1", "codex"))

    def test_different_session_conflicts_without_explicit_takeover(self):
        self.registry.bind(
            self.project_root,
            "channel-1",
            "claude",
            "session-a",
            now=100.0,
        )
        original = self.bindings_path.read_bytes()

        with self.assertRaises(bridge.BindingConflictError):
            self.registry.bind(
                self.project_root,
                "channel-1",
                "claude",
                "session-b",
                now=101.0,
            )

        self.assertEqual(original, self.bindings_path.read_bytes())

    def test_explicit_takeover_changes_session_and_increments_generation(self):
        self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )

        taken = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-b",
            adapter_receipt={"joined": True},
            takeover=True,
            now=101.0,
        )

        self.assertEqual("session-b", taken["session_id"])
        self.assertEqual(2, taken["generation"])
        self.assertTrue(taken["enabled"])
        self.assertEqual({"joined": True}, taken["adapter_receipt"])

    def test_unbound_and_disabled_bindings_are_inactive_noops(self):
        self.assertIsNone(self.registry.get(self.project_root, "channel-1", "codex"))
        self.assertFalse(
            self.registry.disable(
                self.project_root,
                "channel-1",
                "codex",
                expected_session_id="session-a",
                expected_generation=1,
            )
        )
        active = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt={"cursor": 7},
            now=100.0,
        )

        self.assertTrue(
            self.registry.disable(
                self.project_root,
                "channel-1",
                "codex",
                expected_session_id=active["session_id"],
                expected_generation=active["generation"],
                now=101.0,
            )
        )
        self.assertIsNone(self.registry.get(self.project_root, "channel-1", "codex"))
        persisted = next(iter(read_mapping(self.bindings_path)["bindings"].values()))
        self.assertEqual(active["session_id"], persisted["session_id"])
        self.assertEqual(active["generation"], persisted["generation"])
        self.assertEqual(active["adapter_receipt"], persisted["adapter_receipt"])
        self.assertFalse(persisted["enabled"])

    def test_disabled_binding_same_session_reenables_without_new_generation(self):
        active = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt={"cursor": "old"},
            now=100.0,
        )
        self.registry.disable(
            self.project_root,
            "channel-1",
            "codex",
            expected_session_id=active["session_id"],
            expected_generation=active["generation"],
            now=101.0,
        )

        rebound = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt={"cursor": "new"},
            now=102.0,
        )

        self.assertTrue(rebound["enabled"])
        self.assertEqual(active["generation"], rebound["generation"])
        self.assertEqual({"cursor": "new"}, rebound["adapter_receipt"])

    def test_disabled_binding_different_session_still_conflicts_without_takeover(self):
        active = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        self.registry.disable(
            self.project_root,
            "channel-1",
            "codex",
            expected_session_id=active["session_id"],
            expected_generation=active["generation"],
            now=101.0,
        )
        before_bind = self.bindings_path.read_bytes()

        with self.assertRaises(bridge.BindingConflictError):
            self.registry.bind(
                self.project_root,
                "channel-1",
                "codex",
                "session-b",
                now=102.0,
            )

        self.assertEqual(before_bind, self.bindings_path.read_bytes())

    def test_disabled_binding_explicit_takeover_reenables_and_increments_once(self):
        active = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        self.registry.disable(
            self.project_root,
            "channel-1",
            "codex",
            expected_session_id=active["session_id"],
            expected_generation=active["generation"],
            now=101.0,
        )

        taken = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-b",
            takeover=True,
            now=102.0,
        )

        self.assertTrue(taken["enabled"])
        self.assertEqual("session-b", taken["session_id"])
        self.assertEqual(active["generation"] + 1, taken["generation"])

    def test_delayed_old_owner_cannot_disable_new_takeover_owner(self):
        old_binding = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        new_binding = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-b",
            takeover=True,
            now=101.0,
        )
        before_stale_disable = self.bindings_path.read_bytes()

        self.assertFalse(
            self.registry.disable(
                self.project_root,
                "channel-1",
                "codex",
                expected_session_id=old_binding["session_id"],
                expected_generation=old_binding["generation"],
                now=102.0,
            )
        )
        self.assertEqual(before_stale_disable, self.bindings_path.read_bytes())
        self.assertEqual(
            new_binding,
            self.registry.get(self.project_root, "channel-1", "codex"),
        )
        self.assertTrue(
            self.registry.disable(
                self.project_root,
                "channel-1",
                "codex",
                expected_session_id=new_binding["session_id"],
                expected_generation=new_binding["generation"],
                now=103.0,
            )
        )
        self.assertIsNone(self.registry.get(self.project_root, "channel-1", "codex"))

    def test_disable_invalidates_only_tokens_for_its_binding_key(self):
        binding = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        self.registry.bind(
            self.project_root,
            "channel-2",
            "codex",
            "session-other",
            now=100.0,
        )
        stale_token = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-1",
            "codex",
            now=100.0,
        )
        other_token = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-2",
            "codex",
            now=100.0,
        )

        self.assertTrue(
            self.registry.disable(
                self.project_root,
                "channel-1",
                "codex",
                expected_session_id=binding["session_id"],
                expected_generation=binding["generation"],
                now=101.0,
            )
        )
        persisted_tokens = read_mapping(self.bindings_path)["clean_join_tokens"]
        self.assertNotIn(stale_token.token_id, persisted_tokens)
        self.assertIn(other_token.token_id, persisted_tokens)

        rebound = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=102.0,
        )
        self.assertEqual(binding["generation"], rebound["generation"])
        before_claim = self.bindings_path.read_bytes()

        with self.assertRaises(bridge.CleanJoinError):
            self.registry.claim_clean_join(
                self.project_root,
                "channel-1",
                "codex",
                token_id=stale_token.token_id,
                new_session_id="session-b",
                now=103.0,
            )

        self.assertEqual(before_claim, self.bindings_path.read_bytes())

    def test_malformed_registry_state_is_typed_and_not_mutated(self):
        invalid_states = (
            [],
            {"schema_version": 1, "bindings": [], "clean_join_tokens": {}},
            {"schema_version": 99, "bindings": {}, "clean_join_tokens": {}},
            {"schema_version": True, "bindings": {}, "clean_join_tokens": {}},
        )
        for invalid_state in invalid_states:
            with self.subTest(invalid_state=invalid_state):
                original = json.dumps(invalid_state).encode("utf-8")
                self.bindings_path.write_bytes(original)

                with self.assertRaises(InvalidStateError):
                    self.registry.bind(
                        self.project_root,
                        "channel-1",
                        "codex",
                        "session-a",
                        now=100.0,
                    )

                self.assertEqual(original, self.bindings_path.read_bytes())

    def test_malformed_nested_binding_record_is_typed_and_not_mutated(self):
        self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        state = read_mapping(self.bindings_path)
        binding = next(iter(state["bindings"].values()))
        binding["generation"] = False
        write_mapping_atomic(self.bindings_path, state)
        original = self.bindings_path.read_bytes()

        with self.assertRaises(InvalidStateError):
            self.registry.get(self.project_root, "channel-1", "codex")
        with self.assertRaises(InvalidStateError):
            self.registry.bind(
                self.project_root,
                "channel-1",
                "codex",
                "session-a",
                now=101.0,
            )

        self.assertEqual(original, self.bindings_path.read_bytes())

    def test_malformed_nested_clean_token_is_typed_and_not_consumed(self):
        self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        token = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-1",
            "codex",
            now=100.0,
        )
        state = read_mapping(self.bindings_path)
        state["clean_join_tokens"][token.token_id]["expires_at"] = "invalid"
        write_mapping_atomic(self.bindings_path, state)
        original = self.bindings_path.read_bytes()

        with self.assertRaises(InvalidStateError):
            self.registry.claim_clean_join(
                self.project_root,
                "channel-1",
                "codex",
                token_id=token.token_id,
                new_session_id="session-b",
                now=101.0,
            )

        self.assertEqual(original, self.bindings_path.read_bytes())

    def test_clean_join_token_ttl_must_be_positive_and_at_most_300_seconds(self):
        self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        for ttl_seconds in (0.0, -1.0, 300.001):
            with self.subTest(ttl_seconds=ttl_seconds):
                before_issue = self.bindings_path.read_bytes()

                with self.assertRaises(ValueError):
                    self.registry.issue_clean_join_token(
                        self.project_root,
                        "channel-1",
                        "codex",
                        ttl_seconds=ttl_seconds,
                        now=100.0,
                    )

                self.assertEqual(before_issue, self.bindings_path.read_bytes())

        token = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-1",
            "codex",
            ttl_seconds=300.0,
            now=100.0,
        )
        self.assertEqual(400.0, token.expires_at)

    def test_clean_join_token_claim_is_atomic_and_one_use(self):
        self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        token = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-1",
            "codex",
            ttl_seconds=20.0,
            now=100.0,
        )

        self.assertEqual(token.token_id, str(uuid.UUID(token.token_id)))
        self.assertEqual(1, token.expected_generation)
        self.assertEqual(120.0, token.expires_at)
        claimed = self.registry.claim_clean_join(
            self.project_root,
            "channel-1",
            "codex",
            token_id=token.token_id,
            new_session_id="session-b",
            adapter_receipt={"joined": "clean"},
            now=110.0,
        )

        self.assertEqual("session-b", claimed["session_id"])
        self.assertEqual(2, claimed["generation"])
        self.assertEqual({}, read_mapping(self.bindings_path)["clean_join_tokens"])
        after_claim = self.bindings_path.read_bytes()
        with self.assertRaises(bridge.CleanJoinError):
            self.registry.claim_clean_join(
                self.project_root,
                "channel-1",
                "codex",
                token_id=token.token_id,
                new_session_id="session-c",
                now=111.0,
            )
        self.assertEqual(after_claim, self.bindings_path.read_bytes())

    def test_expired_clean_join_token_does_not_change_binding(self):
        original_binding = self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        token = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-1",
            "codex",
            ttl_seconds=5.0,
            now=100.0,
        )
        before_claim = self.bindings_path.read_bytes()

        with self.assertRaises(bridge.CleanJoinError):
            self.registry.claim_clean_join(
                self.project_root,
                "channel-1",
                "codex",
                token_id=token.token_id,
                new_session_id="session-b",
                now=105.0,
            )

        self.assertEqual(before_claim, self.bindings_path.read_bytes())
        self.assertEqual(original_binding, self.registry.get(self.project_root, "channel-1", "codex"))

    def test_clean_join_token_rejects_wrong_key_without_mutation(self):
        self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        self.registry.bind(
            self.project_root,
            "channel-2",
            "codex",
            "session-other",
            now=100.0,
        )
        token = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-1",
            "codex",
            now=100.0,
        )
        before_claim = self.bindings_path.read_bytes()

        with self.assertRaises(bridge.CleanJoinError):
            self.registry.claim_clean_join(
                self.project_root,
                "channel-2",
                "codex",
                token_id=token.token_id,
                new_session_id="session-b",
                now=101.0,
            )

        self.assertEqual(before_claim, self.bindings_path.read_bytes())

    def test_generation_mismatch_rejects_old_clean_join_token(self):
        self.registry.bind(
            self.project_root,
            "channel-1",
            "claude",
            "session-a",
            now=100.0,
        )
        token = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-1",
            "claude",
            now=100.0,
        )
        current = self.registry.bind(
            self.project_root,
            "channel-1",
            "claude",
            "session-b",
            takeover=True,
            now=101.0,
        )
        before_claim = self.bindings_path.read_bytes()

        with self.assertRaises(bridge.CleanJoinError):
            self.registry.claim_clean_join(
                self.project_root,
                "channel-1",
                "claude",
                token_id=token.token_id,
                new_session_id="session-c",
                now=102.0,
            )

        self.assertEqual(before_claim, self.bindings_path.read_bytes())
        self.assertEqual(current, self.registry.get(self.project_root, "channel-1", "claude"))

    def test_two_processes_claiming_one_token_have_exactly_one_winner(self):
        self.registry.bind(
            self.project_root,
            "channel-1",
            "codex",
            "session-a",
            now=100.0,
        )
        token = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-1",
            "codex",
            now=100.0,
        )
        context = multiprocessing.get_context("spawn")
        start_event = context.Event()
        result_queue = context.Queue()
        processes = [
            context.Process(
                target=_claim_clean_join,
                args=(
                    self.bindings_path,
                    self.project_root,
                    "channel-1",
                    "codex",
                    token.token_id,
                    session_id,
                    start_event,
                    result_queue,
                ),
            )
            for session_id in ("session-b", "session-c")
        ]

        try:
            for process in processes:
                process.start()
            start_event.set()
            for process in processes:
                process.join(timeout=20)

            for process in processes:
                self.assertFalse(process.is_alive(), "clean-claim worker timed out")
                self.assertEqual(0, process.exitcode)
            results = [result_queue.get(timeout=5) for _process in processes]
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
                process.close()
            result_queue.close()
            result_queue.join_thread()

        winners = [result for result in results if result[0] == "ok"]
        losers = [result for result in results if result[0] == "error"]
        self.assertEqual(1, len(winners))
        self.assertEqual(1, len(losers))
        final_binding = self.registry.get(self.project_root, "channel-1", "codex")
        self.assertEqual(winners[0][1], final_binding["session_id"])
        self.assertEqual(2, final_binding["generation"])

    def test_available_clean_join_claims_the_only_valid_token_without_its_id(self):
        self.registry.bind(
            self.project_root, "channel-1", "codex", "session-a", now=100.0
        )
        expired = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-1",
            "codex",
            ttl_seconds=5.0,
            now=90.0,
        )
        available = self.registry.issue_clean_join_token(
            self.project_root,
            "channel-1",
            "codex",
            ttl_seconds=30.0,
            now=100.0,
        )

        claimed = self.registry.claim_available_clean_join(
            self.project_root,
            "channel-1",
            "codex",
            "session-b",
            now=110.0,
            adapter_receipt={"verified": False, "healthy": False},
        )

        self.assertEqual("session-b", claimed["session_id"])
        self.assertEqual(2, claimed["generation"])
        persisted = read_mapping(self.bindings_path)["clean_join_tokens"]
        self.assertIn(expired.token_id, persisted)
        self.assertNotIn(available.token_id, persisted)

    def test_available_clean_join_none_does_not_steal_or_mutate(self):
        original = self.registry.bind(
            self.project_root, "channel-1", "codex", "session-a", now=100.0
        )
        before = self.bindings_path.read_bytes()

        claimed = self.registry.claim_available_clean_join(
            self.project_root, "channel-1", "codex", "session-b", now=110.0
        )

        self.assertIsNone(claimed)
        self.assertEqual(before, self.bindings_path.read_bytes())
        self.assertEqual(
            original,
            self.registry.get(self.project_root, "channel-1", "codex"),
        )

    def test_available_clean_join_rejects_multiple_valid_tokens_without_mutation(self):
        self.registry.bind(
            self.project_root, "channel-1", "codex", "session-a", now=100.0
        )
        for _index in range(2):
            self.registry.issue_clean_join_token(
                self.project_root, "channel-1", "codex", now=100.0
            )
        before = self.bindings_path.read_bytes()

        with self.assertRaisesRegex(bridge.CleanJoinError, "exactly one"):
            self.registry.claim_available_clean_join(
                self.project_root, "channel-1", "codex", "session-b", now=110.0
            )

        self.assertEqual(before, self.bindings_path.read_bytes())


class AgentConnectionStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.paths = RuntimePaths(home=self.home)
        self.project = self.home / "project"
        self.registry = bridge.BindingRegistry(self.paths.bindings_path)

    def status(self, *, agent="codex", presence=None, now=101.0):
        return bridge.agent_connection_status(
            self.paths,
            self.project,
            "channel-1",
            agent,
            presence=presence,
            now=now,
            process_alive=lambda _pid: True,
            receipt_ttl_seconds=30.0,
            binding_ttl_seconds=30.0,
            presence_ttl_seconds=10.0,
        )

    @staticmethod
    def receipt(*, session="session-a", generation=1, checked_at=100.0, healthy=True):
        return {
            "adapter": "codex_queue",
            "verified": True,
            "healthy": healthy,
            "session_id": session,
            "generation": generation,
            "checked_at": checked_at,
            "binary": "C:/fake/codex.exe",
            "version": "codex-cli 1.0",
        }

    def test_status_matrix_is_truthful_about_lease_binding_and_adapter(self):
        self.assertEqual("DISCONNECTED", self.status()["label"])
        bridge.AppLease.acquire(
            self.paths.app_lease_path,
            self.paths.bus_path,
            pid=123,
            now=100.0,
        )
        self.assertEqual("DISCONNECTED", self.status()["label"])

        self.registry.bind(
            self.project,
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt={"verified": False, "healthy": False},
            now=100.0,
        )
        degraded = self.status()
        self.assertEqual("DEGRADED", degraded["label"])
        self.assertIn("unverified", degraded["reason"].lower())
        self.assertEqual(100.0, degraded["last_seen"])

        self.registry.bind(
            self.project,
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt=self.receipt(checked_at=102.0),
            now=102.0,
        )
        connected = self.status(now=103.0)
        self.assertEqual("CONNECTED", connected["label"])
        self.assertNotIn("pid", connected["reason"].lower())

        busy = self.status(
            presence={"state": "thinking", "last_seen": 102.0},
            now=103.0,
        )
        self.assertEqual("BUSY", busy["label"])
        self.assertIn("thinking", busy["reason"].lower())

        self.registry.bind(
            self.project,
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt={
                "adapter": "codex_queue",
                "verified": True,
                "healthy": False,
                "session_id": "session-a",
                "generation": 1,
                "checked_at": 104.0,
                "binary": "C:/fake/codex.exe",
                "version": "codex-cli 1.0",
                "reason": "adapter check failed",
            },
            now=104.0,
        )
        unhealthy = self.status(now=105.0)
        self.assertEqual("DEGRADED", unhealthy["label"])
        self.assertEqual("adapter check failed", unhealthy["reason"])

        self.paths.app_lease_path.unlink()
        disconnected = self.status(now=106.0)
        self.assertEqual("DISCONNECTED", disconnected["label"])
        self.assertIn("app", disconnected["reason"].lower())

    def test_receipt_identity_must_match_current_session_and_generation(self):
        bridge.AppLease.acquire(
            self.paths.app_lease_path,
            self.paths.bus_path,
            pid=123,
            now=100.0,
        )
        mismatches = (
            self.receipt(session="other-session"),
            self.receipt(generation=2),
        )
        for receipt in mismatches:
            with self.subTest(receipt=receipt):
                self.registry.bind(
                    self.project,
                    "channel-1",
                    "codex",
                    "session-a",
                    adapter_receipt=receipt,
                    now=100.0,
                )

                status = self.status(now=101.0)

                self.assertEqual("DEGRADED", status["label"])
                self.assertIn("identity", status["reason"].lower())

    def test_connected_requires_exact_adapter_and_codex_binary_version(self):
        bridge.AppLease.acquire(
            self.paths.app_lease_path,
            self.paths.bus_path,
            pid=123,
            now=100.0,
        )
        complete = self.receipt()
        invalid_receipts = []
        for missing in ("binary", "version"):
            receipt = dict(complete)
            del receipt[missing]
            invalid_receipts.append(receipt)
        invalid_receipts.append({**complete, "adapter": "claude_hooks"})

        for receipt in invalid_receipts:
            with self.subTest(receipt=receipt):
                self.registry.bind(
                    self.project,
                    "channel-1",
                    "codex",
                    "session-a",
                    adapter_receipt=receipt,
                    now=100.0,
                )
                self.assertEqual("DEGRADED", self.status()["label"])

        self.registry.bind(
            self.project,
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt=complete,
            now=100.0,
        )
        self.assertEqual("CONNECTED", self.status()["label"])

    def test_claude_connected_requires_claude_hooks_adapter_identity(self):
        bridge.AppLease.acquire(
            self.paths.app_lease_path,
            self.paths.bus_path,
            pid=123,
            now=100.0,
        )
        receipt = {
            "adapter": "claude_hooks",
            "verified": True,
            "healthy": True,
            "session_id": "claude-session",
            "generation": 1,
            "checked_at": 100.0,
        }
        self.registry.bind(
            self.project,
            "channel-1",
            "claude",
            "claude-session",
            adapter_receipt=receipt,
            now=100.0,
        )
        self.assertEqual("CONNECTED", self.status(agent="claude")["label"])

        self.registry.bind(
            self.project,
            "channel-1",
            "claude",
            "claude-session",
            adapter_receipt={**receipt, "adapter": "codex_queue"},
            now=100.0,
        )
        self.assertEqual("DEGRADED", self.status(agent="claude")["label"])

        self.registry.bind(
            self.project,
            "channel-1",
            "claude",
            "claude-session",
            adapter_receipt={**receipt, "binary": "unexpected"},
            now=100.0,
        )
        self.assertEqual("DEGRADED", self.status(agent="claude")["label"])

    def test_stale_or_unparseable_receipt_and_binding_are_degraded(self):
        bridge.AppLease.acquire(
            self.paths.app_lease_path,
            self.paths.bus_path,
            pid=123,
            now=100.0,
        )
        for checked_at in (50.0, "not-a-time", None):
            with self.subTest(checked_at=checked_at):
                receipt = self.receipt(checked_at=100.0)
                if checked_at is None:
                    del receipt["checked_at"]
                else:
                    receipt["checked_at"] = checked_at
                self.registry.bind(
                    self.project,
                    "channel-1",
                    "codex",
                    "session-a",
                    adapter_receipt=receipt,
                    now=100.0,
                )
                self.assertEqual("DEGRADED", self.status(now=101.0)["label"])

        self.registry.bind(
            self.project,
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt=self.receipt(checked_at=50.0),
            now=50.0,
        )
        stale_binding = self.status(now=100.0)
        self.assertEqual("DEGRADED", stale_binding["label"])
        self.assertIn("binding", stale_binding["reason"].lower())

    def test_busy_requires_fresh_parseable_presence_otherwise_stays_connected(self):
        bridge.AppLease.acquire(
            self.paths.app_lease_path,
            self.paths.bus_path,
            pid=123,
            now=100.0,
        )
        self.registry.bind(
            self.project,
            "channel-1",
            "codex",
            "session-a",
            adapter_receipt=self.receipt(checked_at=100.0),
            now=100.0,
        )

        stale = self.status(
            presence={"state": "thinking", "at": "1970-01-01T00:00:50+00:00"},
            now=101.0,
        )
        invalid = self.status(
            presence={"state": "thinking", "at": "not-a-time"},
            now=101.0,
        )
        fresh_iso = self.status(
            presence={"state": "thinking", "at": "1970-01-01T00:01:40+00:00"},
            now=101.0,
        )
        fresh_numeric = self.status(
            presence={"state": "thinking", "last_seen": 100.0},
            now=101.0,
        )

        self.assertEqual("CONNECTED", stale["label"])
        self.assertEqual("CONNECTED", invalid["label"])
        self.assertEqual("BUSY", fresh_iso["label"])
        self.assertEqual("BUSY", fresh_numeric["label"])


if __name__ == "__main__":
    unittest.main()
