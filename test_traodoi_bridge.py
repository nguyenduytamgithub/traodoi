import json
import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
