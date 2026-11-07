from test_reply_attribution import assert_policy_context_only
"""A failed receiver switch must not look like a quiet successful join."""
from contextlib import redirect_stderr, redirect_stdout
import errno
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import traodoi
import traodoi_bridge as bridge
import test_initial_connection as fixture


class JoinErrorTests(unittest.TestCase):
    setUp = fixture.InitialConnectionTests.setUp
    new_work = fixture.InitialConnectionTests.new_work

    def join(self, *, bind=True, session="codex-new", project=None):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--home", str(self.paths.home), "join", "--as", "codex",
                "--project", str(project or self.project), "--session", session]
        if bind:
            argv.append("--bind")
        with redirect_stdout(out), redirect_stderr(err):
            result = traodoi.main(argv)
        return result, out.getvalue(), err.getvalue()

    def assert_failed(self, result, error_type):
        code, out, err = result
        self.assertNotEqual(0, code, "State errors must not report successful join")
        self.assertEqual("", out, "Failed binding must emit no actionable metadata")
        self.assertIn("TRAODOI_JOIN_ERROR", err)
        self.assertIn(error_type, err)
        diagnostic = json.loads(err.splitlines()[0].split("=", 1)[1])
        self.assertEqual(error_type, diagnostic["error"])
        self.assertEqual(str(self.paths.home), diagnostic["home"])
        self.assertFalse((self.paths.home / "cursors" / "codex.json").exists())
        return diagnostic

    def test_denied_project_lock_preserves_previous_receiver(self):
        self.new_work()
        bridge.bind_session(self.paths, "codex", self.project, "codex-old")
        before = self.paths.bindings_file.read_bytes()
        blocked = self.paths.home / "locks" / "denied.lock"
        with patch.object(bridge, "session_lock", side_effect=PermissionError(
                errno.EACCES, "private payload must not be printed", str(blocked))):
            result = self.join()
        diagnostic = self.assert_failed(result, "PermissionError")
        self.assertEqual(str(blocked), diagnostic["path"])
        self.assertEqual("route_audit_context", diagnostic["operation"])
        self.assertNotIn("private payload", result[2])
        self.assertEqual(before, self.paths.bindings_file.read_bytes())
        self.assertEqual("first", bridge.active_channel(self.paths, "codex", self.project, "codex-old"))

    def test_bind_failure_after_audit_preflight_is_attributed_to_binding(self):
        self.new_work();bridge.bind_session(self.paths,'codex',self.project,'codex-old')
        before=self.paths.bindings_file.read_bytes()
        blocked=self.paths.home/'locks'/'bind-denied.lock'
        with patch.object(traodoi,'bind_session',side_effect=PermissionError(errno.EACCES,'private payload',str(blocked))):
            result=self.join()
        diagnostic=self.assert_failed(result,'PermissionError')
        self.assertEqual('bind_session',diagnostic['operation'])
        self.assertEqual(before,self.paths.bindings_file.read_bytes())
        self.assertNotIn('private payload',result[2])

    def test_live_registry_write_failure_is_not_a_completed_bind(self):
        self.new_work()
        bridge.bind_session(self.paths, "codex", self.project, "codex-old")
        app_file = self.paths.app_file(self.project)
        write = bridge.write_mapping_atomic

        def fail_live(path, value):
            if Path(path) == app_file:
                raise OSError(errno.ENOSPC, "fixture full", str(path))
            return write(path, value)

        with patch.object(bridge, "write_mapping_atomic", side_effect=fail_live):
            result = self.join()
        diagnostic = self.assert_failed(result, "OSError")
        self.assertEqual(str(app_file), diagnostic["path"])
        self.assertEqual("codex-new", bridge.read_mapping(self.paths.bindings_file)
                         ["projects"][bridge.canonical_project(self.project)]["codex_session"])
        self.assertEqual("codex-old", bridge.read_mapping(app_file)["codex_session"])
        self.assertIsNone(bridge.active_channel(self.paths, "codex", self.project, "codex-new"))

    def test_invalid_state_is_reported_without_overwriting_or_leaking_body(self):
        self.new_work()
        app_file = self.paths.app_file(self.project)
        for body, expected in (("{private payload", "JSONDecodeError"),
                               ('{"private payload": true}', "InvalidStateError")):
            with self.subTest(expected=expected):
                app_file.write_text(body, encoding="utf-8")
                result = self.join()
                self.assert_failed(result, expected)
                self.assertEqual(body, app_file.read_text(encoding="utf-8"))
                self.assertNotIn("private payload", result[2])

    def test_nonbinding_join_read_error_is_not_silent(self):
        self.new_work()
        blocked = self.paths.app_file(self.project)
        # The non-binding join reads ownership through bound_channel (keeps '' for a
        # fresh project's launch offer); inject the read error where it is read now.
        with patch.object(traodoi, "bound_channel", side_effect=PermissionError(
                errno.EACCES, "fixture denied", str(blocked))):
            self.assert_failed(self.join(bind=False), "PermissionError")

    def test_bind_without_app_reports_failure_but_wrong_nonbinding_reader_stays_quiet(self):
        unopened = self.project / "not-open"
        unopened.mkdir()
        bridge._remember_binding(self.paths, bridge.canonical_project(unopened), None, None)
        code, out, err = self.join(project=unopened)
        self.assertEqual(2, code)
        self.assertEqual('', out)
        self.assertIn('app_missing', err)
        self.new_work()
        bridge.bind_session(self.paths, "codex", self.project, "codex-old")
        before = self.paths.bindings_file.read_bytes()
        code, context, error = self.join(bind=False)
        self.assertEqual((0, ""), (code, error))
        assert_policy_context_only(self, context)
        self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_successful_switch_invalidates_old_reader_without_touching_other_project(self):
        self.new_work()
        other = self.project / "other"
        other.mkdir()
        bridge.touch_app(self.paths, other, "other-work")
        bridge.bind_session(self.paths, "codex", other, "other-session")
        bridge.bind_session(self.paths, "codex", self.project, "codex-old")
        result = self.join()
        self.assertEqual(0, result[0])
        self.assertEqual("", result[2])
        self.assertIn("USER_REPLY_DUE=YES", result[1])
        code, context, error = self.join(bind=False, session="codex-old")
        self.assertEqual((0, ""), (code, error))
        assert_policy_context_only(self, context)
        bridge.touch_app(self.paths, self.project, "first")
        self.assertEqual("first", bridge.active_channel(self.paths, "codex", self.project, "codex-new"))
        self.assertEqual("other-work", bridge.active_channel(self.paths, "codex", other, "other-session"))


if __name__ == "__main__":
    unittest.main()
