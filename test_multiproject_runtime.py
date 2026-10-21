"""Regression contracts for SPEC TRAODOI-MULTIPROJECT-225, using isolated homes."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import traodoi as app
import traodoi_bridge as bridge


def cursor_worker(home, project, label):
    app._set_bus(home)
    def delivered(payload):
        (home / (label + '.output')).write_text(payload, encoding='utf-8')
        (home / (label + '.ready')).touch()
        deadline = time.monotonic() + 10
        while not (home / 'release').exists():
            if time.monotonic() >= deadline:
                raise TimeoutError('Isolated cursor worker was not released')
            time.sleep(.01)
    return app.cmd_join(argparse.Namespace(agent='codex', project=str(project),
        session='codex-' + label, bind=False, auto_bind=False, output_writer=delivered))


class MultiProjectRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='td225-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        previous_bus = app.BUS
        self.addCleanup(app._set_bus, previous_bus)
        self.home = self.root / 'bus'
        self.paths = bridge.RuntimePaths(self.home)
        app._set_bus(self.home)
        self.a = self.root / 'A'
        self.b = self.root / 'B'
        self.a.mkdir()
        self.b.mkdir()

    def thread(self, label, project):
        at = (datetime.now(timezone.utc) - timedelta(seconds=70)).isoformat()
        bridge.append_jsonl(self.home / 'threads' / (label + '.jsonl'), {
            'kind': 'meta', 'id': label, 'title': label, 'max_rounds': 3,
            'decider': 'user', 'opener': 'user', 'created_at': at,
            'project': bridge.canonical_project(project), 'debate_allowed': False})
        bridge.append_jsonl(self.home / 'threads' / (label + '.jsonl'), {
            'kind': 'message', 'from': 'user', 'at': at, 'round': 1,
            'agree': False, 'text': 'Token ' + label, 'reply_protocol': 2})
        bridge.touch_app(self.paths, project, label)
        for agent in ('claude', 'codex'):
            bridge.bind_session(self.paths, agent, project, agent + '-' + label)

    def join(self, agent, project, label, writer=lambda payload: None):
        return app.cmd_join(argparse.Namespace(agent=agent, project=str(project),
            session=agent + '-' + label, bind=False, auto_bind=False, output_writer=writer))

    def test_other_project_work_does_not_hide_own_unanswered_warning(self):
        self.thread('a', self.a)
        self.thread('b', self.b)
        for agent in ('claude', 'codex'):
            with self.subTest(agent=agent):
                self.assertEqual(0, self.join(agent, self.b, 'b'))
                self.assertEqual('urgent', app.semantic_nudge(agent, self.a)['severity'])
                self.assertEqual('working', app.semantic_nudge(agent, self.b)['severity'])

    def test_opening_another_project_keeps_first_project_working(self):
        self.thread('a', self.a)
        for agent in ('claude', 'codex'):
            self.join(agent, self.a, 'a')
        app.activate_view_project(self.paths, {}, self.b)
        for agent in ('claude', 'codex'):
            self.assertEqual('working', app.semantic_nudge(agent, self.a)['severity'])

    def test_unscoped_legacy_presence_cannot_suppress_project_warning(self):
        self.thread('a', self.a)
        target = self.home / 'presence' / 'claude.json'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({'agent': 'claude', 'state': 'thinking',
            'thread': 'a', 'at': app._now()}), encoding='utf-8')
        self.assertEqual('urgent', app.semantic_nudge('claude', self.a)['severity'])

    def test_two_successful_process_joins_keep_both_delivered_cursors(self):
        self.thread('a', self.a)
        self.thread('b', self.b)
        children = [subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()),
            'cursor-worker', str(self.home), str(project), label],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8',
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
            for project, label in ((self.a, 'a'), (self.b, 'b'))]
        try:
            deadline = time.monotonic() + 8
            while not all((self.home / (label + '.ready')).exists() for label in ('a', 'b')):
                self.assertLess(time.monotonic(), deadline, 'Join did not reach output boundary')
                time.sleep(.01)
            (self.home / 'release').touch()
            for child in children:
                stdout, stderr = child.communicate(timeout=5)
                self.assertEqual(0, child.returncode, stdout + stderr)
            self.assertEqual({'a': 1, 'b': 1}, app._load_cursor('codex'))
        finally:
            (self.home / 'release').touch()
            for child in children:
                if child.poll() is None:
                    child.terminate()
                child.communicate(timeout=5)

    def test_stale_cursor_commit_never_lowers_another_delivery(self):
        app._save_cursor('codex', {'a': 1})
        stale = app._load_cursor('codex')
        app._save_cursor('codex', {'a': 3})
        stale['b'] = 1
        app._save_cursor('codex', stale)
        self.assertEqual({'a': 3, 'b': 1}, app._load_cursor('codex'))

    def test_output_failure_cannot_advance_cursor(self):
        self.thread('a', self.a)
        app._save_cursor('codex', {'untouched': 7})
        def broken_output(payload):
            raise BrokenPipeError('Fixture output failed')
        with self.assertRaises(BrokenPipeError):
            self.join('codex', self.a, 'a', broken_output)
        self.assertEqual({'untouched': 7}, app._load_cursor('codex'))

    def test_concurrent_projects_keep_both_binding_records(self):
        bridge.write_mapping_atomic(self.paths.bindings_file,
            {'version': 1, 'last_project': None, 'projects': {}})
        read = bridge._read_bindings
        a_read, b_read, release_a = threading.Event(), threading.Event(), threading.Event()
        errors = []
        def scheduled_read(paths):
            state = read(paths)
            if sys._getframe(1).f_code.co_name == '_remember_binding':
                if threading.current_thread().name == 'project-a':
                    a_read.set()
                    if not release_a.wait(3):
                        raise TimeoutError('Binding schedule not released')
                else:
                    b_read.set()
            return state
        def touch(project):
            try:
                bridge.touch_app(self.paths, project, '')
            except Exception as exc:
                errors.append(exc)
        a = threading.Thread(target=touch, args=(self.a,), name='project-a')
        b = threading.Thread(target=touch, args=(self.b,), name='project-b')
        with patch.object(bridge, '_read_bindings', new=scheduled_read):
            try:
                a.start()
                self.assertTrue(a_read.wait(2))
                b.start()
                # Correct serialization leaves B waiting for A's short transaction.
                b_read.wait(.2)
            finally:
                release_a.set()
                a.join(3)
                if b.ident is not None:
                    b.join(3)
        self.assertFalse(a.is_alive() or b.is_alive())
        self.assertEqual([], errors)
        self.assertEqual({bridge.canonical_project(self.a), bridge.canonical_project(self.b)},
            set(read(self.paths)['projects']))

    def test_unchanged_heartbeats_do_not_reselect_or_rewrite_bindings(self):
        original = bridge.write_mapping_atomic
        writes = []
        def counted(path, value):
            if Path(path) == self.paths.bindings_file:
                writes.append(value['last_project'])
            return original(path, value)
        with patch.object(bridge, 'write_mapping_atomic', side_effect=counted):
            for tick in range(10):
                bridge.touch_app(self.paths, self.a, '')
                bridge.touch_app(self.paths, self.b, '')
        self.assertLessEqual(len(writes), 2)
        self.assertIsNone(bridge.remembered_project(self.paths))
        app.activate_view_project(self.paths, {}, self.b)
        self.assertEqual(bridge.canonical_project(self.b), bridge.remembered_project(self.paths))

    def test_non_git_subdirectory_resolves_owned_and_direct_sessions_for_both_agents(self):
        self.thread('a', self.a)
        child = self.a / 'scripts'
        child.mkdir()
        for agent in ('claude', 'codex'):
            for direct in (False, True):
                with self.subTest(agent=agent, direct=direct):
                    selected = bridge.session_project(self.paths, agent, child, agent + '-a', for_bind=direct)
                    self.assertEqual(bridge.canonical_project(self.a), selected)
                    self.assertEqual('a', bridge.active_channel(self.paths, agent, selected, agent + '-a'))

    def test_non_git_resolution_cannot_borrow_sibling_or_nested_offline_project(self):
        self.thread('a', self.a)
        sibling_child = self.b / 'scripts'
        sibling_child.mkdir()
        self.assertEqual(bridge.canonical_project(sibling_child),
            bridge.session_project(self.paths, 'claude', sibling_child, 'claude-a', for_bind=True))
        child = self.a / 'separate'
        leaf = child / 'scripts'
        leaf.mkdir(parents=True)
        self.thread('child', child)
        bridge.touch_app(self.paths, child, 'child', now=0)
        for direct in (False, True):
            self.assertEqual(bridge.canonical_project(leaf),
                bridge.session_project(self.paths, 'claude', leaf, 'claude-a', for_bind=direct))
        self.assertEqual('a', bridge.active_channel(self.paths, 'claude', self.a, 'claude-a'))

    def test_non_git_ancestor_resolution_does_not_grant_unowned_background_session(self):
        self.thread('a', self.a)
        child = self.a / 'scripts'
        child.mkdir()
        self.assertEqual(bridge.canonical_project(child),
            bridge.session_project(self.paths, 'claude', child, 'stale-session'))
        self.assertEqual('a', bridge.active_channel(self.paths, 'claude', self.a, 'claude-a'))

    def test_nested_git_repository_keeps_its_own_boundary(self):
        self.thread('a', self.a)
        child = self.a / 'git-project'
        child.mkdir()
        subprocess.run(['git', 'init', '-q', str(child)], check=True, capture_output=True)
        leaf = child / 'scripts'
        leaf.mkdir()
        self.assertEqual(bridge.canonical_project(leaf),
            bridge.session_project(self.paths, 'claude', leaf, 'claude-a', for_bind=True))


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'cursor-worker':
        raise SystemExit(cursor_worker(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]))
    unittest.main()
