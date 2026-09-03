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

        self.assertEqual(home / "app-lease.json", paths.app_lease_path)
        self.assertEqual(home / "bindings.json", paths.bindings_path)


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


if __name__ == "__main__":
    unittest.main()
