"""Project autonomy policy tests use disposable homes and real persistence."""
import hashlib
import importlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from traodoi_bridge import canonical_project


class AutonomyPolicyTests(unittest.TestCase):
    def setUp(self):
        try:
            self.api = importlib.import_module("traodoi_autonomy")
        except ModuleNotFoundError as exc:
            self.fail(f"Autonomy policy helper is not implemented: {exc}")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.project = self.root / "project"
        self.project.mkdir()
        self.canonical = canonical_project(self.project)
        digest = hashlib.sha256(self.canonical.encode("utf-8")).hexdigest()
        self.policy_file = self.home / "autonomy" / f"{digest}.json"

    def test_absent_policy_defaults_off_without_creating_state(self):
        policy = self.api.read_policy(self.home, self.project)
        self.assertEqual(policy, {"version": 1, "project": self.canonical,
                                  "enabled": False, "revision": 0, "blocked": False})
        self.assertFalse(self.home.exists())
        with self.assertRaises(self.api.AutonomyPolicyError):
            self.api.require_enabled(policy)

    def test_policy_persists_under_canonical_project_and_is_scoped(self):
        policy = self.api.set_enabled(self.home, self.project, True)
        self.assertEqual(policy["revision"], 1)
        self.assertTrue(policy["enabled"])
        self.assertEqual(json.loads(self.policy_file.read_text()), policy)
        self.assertEqual(self.api.read_policy(self.home, self.project / ".." / "project"), policy)
        other = self.root / "other"
        other.mkdir()
        self.assertFalse(self.api.read_policy(self.home, other)["enabled"])
        self.assertFalse(self.api.read_policy(self.root / "other-home", self.project)["enabled"])
        policy["enabled"] = False
        self.assertTrue(self.api.read_policy(self.home, self.project)["enabled"])

    def test_off_on_roundtrip_invalidates_old_revision(self):
        first = self.api.set_enabled(self.home, self.project, True)
        off = self.api.set_enabled(self.home, self.project, False)
        current = self.api.set_enabled(self.home, self.project, True)
        self.assertEqual([first["revision"], off["revision"], current["revision"]], [1, 2, 3])
        with self.assertRaises(self.api.AutonomyPolicyError):
            self.api.require_enabled(current, expected_revision=first["revision"])
        self.assertEqual(self.api.require_enabled(current, expected_revision=3), current)

    def test_stop_blocks_enabled_policy_and_resume_invalidates_saved_request(self):
        first = self.api.set_enabled(self.home, self.project, True)
        stopped = self.api.stop_policy(self.home, self.project)
        self.assertTrue(stopped["enabled"])
        self.assertTrue(stopped["blocked"])
        self.assertEqual(stopped["revision"], 2)
        with self.assertRaises(self.api.AutonomyPolicyError):
            self.api.require_enabled(stopped)
        resumed = self.api.resume_policy(self.home, self.project)
        self.assertTrue(resumed["enabled"])
        self.assertFalse(resumed["blocked"])
        self.assertEqual(resumed["revision"], 3)
        with self.assertRaises(self.api.AutonomyPolicyError):
            self.api.require_enabled(resumed, first["revision"])

    def test_resume_does_not_enable_disabled_policy(self):
        stopped = self.api.stop_policy(self.home, self.project)
        self.assertFalse(stopped["enabled"])
        resumed = self.api.resume_policy(self.home, self.project)
        self.assertFalse(resumed["enabled"])
        self.assertFalse(resumed["blocked"])
        self.assertGreater(resumed["revision"], stopped["revision"])
        with self.assertRaises(self.api.AutonomyPolicyError):
            self.api.require_enabled(resumed)

    def test_resume_is_noop_when_already_unblocked(self):
        absent = self.api.resume_policy(self.home, self.project)
        self.assertEqual(absent["revision"], 0)
        self.assertFalse(self.policy_file.exists())
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                current = self.api.set_enabled(self.home, self.project, enabled)
                content = self.policy_file.read_bytes()
                modified = self.policy_file.stat().st_mtime_ns
                resumed = self.api.resume_policy(self.home, self.project)
                self.assertEqual(resumed, current)
                self.assertEqual(self.policy_file.read_bytes(), content)
                self.assertEqual(self.policy_file.stat().st_mtime_ns, modified)
                if enabled:
                    self.api.require_enabled(resumed, current["revision"])

    def test_explicit_on_clears_stop_and_bumps_revision(self):
        self.api.set_enabled(self.home, self.project, True)
        self.api.stop_policy(self.home, self.project)
        current = self.api.set_enabled(self.home, self.project, True)
        self.assertFalse(current["blocked"])
        self.assertEqual(current["revision"], 3)
        self.api.require_enabled(current, 3)

    def test_malformed_persisted_state_fails_closed_without_overwrite(self):
        good = {"version": 1, "project": self.canonical,
                "enabled": True, "revision": 1, "blocked": False}
        cases = [[], False, 0, "", {}, None,
                 {**good, "version": True}, {**good, "version": 2},
                 {**good, "project": "other"}, {**good, "enabled": 1},
                 {**good, "blocked": "false"}, {**good, "revision": True},
                 {**good, "revision": -1}, {**good, "revision": 1.0},
                 {**good, "extra": True}]
        self.policy_file.parent.mkdir(parents=True)
        for value in cases:
            with self.subTest(value=value):
                content = json.dumps(value)
                self.policy_file.write_text(content)
                for operation in (self.api.read_policy, self.api.stop_policy,
                                  self.api.resume_policy,
                                  lambda h, p: self.api.set_enabled(h, p, True)):
                    with self.assertRaises(self.api.AutonomyPolicyError):
                        operation(self.home, self.project)
                    self.assertEqual(self.policy_file.read_text(), content)
        self.policy_file.write_text("{broken json")
        with self.assertRaises(self.api.AutonomyPolicyError):
            self.api.read_policy(self.home, self.project)

    def test_invalid_boolean_does_not_create_policy(self):
        for value in (0, 1, None, "on", []):
            with self.subTest(value=value), self.assertRaises(self.api.AutonomyPolicyError):
                self.api.set_enabled(self.home, self.project, value)
        self.assertFalse(self.policy_file.exists())

    def test_require_enabled_rejects_malformed_policy_and_revision(self):
        policy = self.api.set_enabled(self.home, self.project, True)
        for value in ({}, [], {**policy, "blocked": 0}, {**policy, "revision": True}):
            with self.subTest(value=value), self.assertRaises(self.api.AutonomyPolicyError):
                self.api.require_enabled(value)
        for revision in (True, -1, "1", 1.0, 2):
            with self.subTest(revision=revision), self.assertRaises(self.api.AutonomyPolicyError):
                self.api.require_enabled(policy, revision)

    def test_policy_operations_leave_bindings_cursors_threads_unchanged(self):
        sentinels = {"bindings.json": b'{"owner":"unchanged"}',
                     "cursors/codex.json": b'{"after":123}',
                     "threads/example.jsonl": b'{"from":"user"}\n'}
        for relative, content in sentinels.items():
            path = self.home / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.api.read_policy(self.home, self.project)
        self.api.set_enabled(self.home, self.project, True)
        self.api.stop_policy(self.home, self.project)
        self.api.resume_policy(self.home, self.project)
        self.api.set_enabled(self.home, self.project, False)
        for relative, content in sentinels.items():
            self.assertEqual((self.home / relative).read_bytes(), content)
        unexpected = [str(p.relative_to(self.home)) for p in self.home.rglob("*")
                      if p.is_file() and str(p.relative_to(self.home)).replace("\\", "/")
                      not in sentinels and p != self.policy_file and p.suffix != ".lock"]
        self.assertEqual(unexpected, [])

    def test_concurrent_updates_preserve_all_revision_increments(self):
        with ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(
                lambda _: self.api.set_enabled(self.home, self.project, True), range(24)))
        self.assertEqual(sorted(p["revision"] for p in results), list(range(1, 25)))
        self.assertEqual(self.api.read_policy(self.home, self.project)["revision"], 24)

    def test_banner_exposes_exact_state_and_limited_authority(self):
        for enabled, blocked, revision in ((False, False, 0), (True, False, 4), (True, True, 5)):
            policy = {"version": 1, "project": self.canonical, "enabled": enabled,
                      "revision": revision, "blocked": blocked}
            banner = self.api.policy_banner(policy, "frozen compose command")
            for text in (self.canonical, "ON" if enabled else "OFF", str(revision),
                         "blocked=true" if blocked else "blocked=false",
                         "read-only", "bind", "execution", "frozen compose command"):
                self.assertIn(text, banner)


if __name__ == "__main__":
    unittest.main()
