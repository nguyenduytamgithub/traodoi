import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import traodoi_bridge
from traodoi_bridge import (
    InvalidStateError,
    RuntimePaths,
    append_jsonl,
    read_mapping,
    write_mapping_atomic,
)


class RuntimePathsTests(unittest.TestCase):
    def test_resolve_uses_fixed_user_home_not_local_app_data(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            user_home = Path(temp_dir) / "User"
            with patch.object(Path, "home", return_value=user_home), patch.dict(
                os.environ,
                {"LOCALAPPDATA": str(Path(temp_dir) / "ignored")},
                clear=True,
            ):
                paths = RuntimePaths.resolve()

        self.assertEqual(user_home / ".traodoi", paths.home)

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

    def test_app_binding_and_status_follow_the_visible_app_lifecycle(self):
        self.assertTrue(hasattr(traodoi_bridge, "touch_app"))
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = RuntimePaths(Path(temp_dir))
            project = Path(temp_dir) / "project"

            traodoi_bridge.touch_app(paths, project, "channel-a", pid=41, now=100)
            self.assertEqual(
                "OFF", traodoi_bridge.listener_status(paths, "claude", now=101)
            )
            self.assertEqual(
                "channel-a",
                traodoi_bridge.bind_session(
                    paths, "claude", project, "session-a", now=102
                ),
            )
            self.assertEqual(
                "LISTENING",
                traodoi_bridge.listener_status(paths, "claude", now=110),
            )
            self.assertIsNone(
                traodoi_bridge.bind_session(
                    paths, "codex", project / "other", "wrong", now=110
                )
            )
            self.assertEqual(
                "BOUND_NOT_LISTENING",
                traodoi_bridge.listener_status(paths, "claude", now=133),
            )

            state = traodoi_bridge.touch_app(
                paths, project, "channel-a", pid=42, now=140
            )
            self.assertIsNone(state["claude_session"])
            self.assertEqual(
                {"pid", "heartbeat_at", "project", "channel",
                 "claude_session", "codex_session"},
                set(state),
            )
            (paths.home / "app.json").write_text("[]", encoding="utf-8")
            self.assertEqual(
                "ERROR", traodoi_bridge.listener_status(paths, "claude", now=141)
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


if __name__ == "__main__":
    unittest.main()
