"""Fresh native human turns replenish one diagnostic turn, never task authority."""
import json
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path
import unittest

import traodoi
from traodoi_autonomy import set_enabled, stop_policy
import test_proactive_compose as proactive
from test_proactive_compose import metadata
from test_reply_attribution import TraoDoiCliTestCase


class DirectOwnerComposeTests(TraoDoiCliTestCase):
    quiet = proactive.ProactiveComposeTests.quiet
    compose = proactive.ProactiveComposeTests.compose
    generated = proactive.ProactiveComposeTests.generated
    program = proactive.ProactiveComposeTests.program
    def setUp(self):
        super().setUp()
        self.codex_home = self.home / 'codex-state'
        self.env['CODEX_HOME'] = str(self.codex_home)
        self.env['CODEX_THREAD_ID'] = 'codex-1'

    def native_turn(self, text='Có bằng chứng mới, tiếp tục điều tra.', identity='human-1', *, source='user', project=None):
        filename = self.codex_home / 'sessions' / '2026' / '10' / '18' / 'rollout-fixture-codex-1.jsonl'
        filename.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc).isoformat()
        rows = [
            {'type': 'session_meta', 'payload': {'id': 'codex-1', 'cwd': str(project or self.home), 'thread_source': source, 'source': 'vscode'}},
            {'timestamp': now, 'type': 'response_item', 'payload': {'type': 'message', 'id': identity, 'role': 'user', 'content': [{'type': 'input_text', 'text': text}], 'internal_chat_message_metadata_passthrough': {'turn_id': identity, 'content_item_kinds': ['user.text']}}},
        ]
        filename.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
        return filename

    def spent(self, name='native-owner'):
        thread = self.quiet(name)
        set_enabled(self.home, self.home, True)
        flags = metadata(self.compose('codex'))
        Path(flags['TRAODOI_REPLY_FILE']).write_text('Bằng chứng ban đầu: fixture A.', encoding='utf-8')
        self.generated(flags['TRAODOI_POST_COMMAND'])
        return thread

    def post_fresh(self):
        flags = metadata(self.compose('codex'))
        Path(flags['TRAODOI_REPLY_FILE']).write_text('Bằng chứng mới sau lời chủ: fixture B.', encoding='utf-8')
        self.generated(flags['TRAODOI_POST_COMMAND'])
        return flags

    def test_verified_direct_owner_turn_replenishes_once_without_forging_owner_message(self):
        thread = self.spent()
        before = self.events(thread)
        self.native_turn()
        self.post_fresh()
        after = self.events(thread)
        self.assertEqual(sum(e.get('kind') == 'message' and e.get('from') == 'user' for e in before), sum(e.get('kind') == 'message' and e.get('from') == 'user' for e in after))
        self.assertEqual(1, sum(e.get('kind') == 'owner_activity' for e in after))
        self.compose('codex', success=False)
        self.assertEqual(after, self.events(thread))

    def test_wake_scheduled_subagent_and_wrong_project_never_replenish(self):
        thread = self.spent()
        before = self.events(thread)
        other = self.home / 'different'; other.mkdir()
        # A nested non-Git folder is a separate project only with its own scope.
        # Even an offline OFF scope must block borrowing its parent's permission.
        set_enabled(self.home, other, False)
        for text, source, project in [
            ('[TRAODOI_WAKE] fixture notification', 'user', self.home),
            ('<scheduled-task task=fixture>hello</scheduled-task>', 'user', self.home),
            ('<task-notification>done</task-notification>', 'user', self.home),
            ('A child asks for diagnostics', {'subagent': {'parent_thread_id': 'parent'}}, self.home),
            ('Human in a different project', 'user', other),
        ]:
            with self.subTest(text=text):
                self.native_turn(text, source=source, project=project)
                self.compose('codex', success=False)
                self.assertEqual(before, self.events(thread))

    def test_off_and_stop_deny_even_with_fresh_verified_turn(self):
        thread = self.spent()
        self.native_turn()
        set_enabled(self.home, self.home, False)
        self.compose('codex', success=False)
        set_enabled(self.home, self.home, True)
        stop_policy(self.home, self.home)
        before = self.events(thread)
        self.compose('codex', success=False)
        self.assertEqual(before, self.events(thread))

    def test_changed_native_turn_invalidates_old_grant_but_not_execution_workflow(self):
        thread = self.spent()
        self.native_turn(identity='first-human')
        old = metadata(self.compose('codex'))
        Path(old['TRAODOI_REPLY_FILE']).write_text('Old diagnostic draft.', encoding='utf-8')
        self.native_turn(identity='second-human')
        new = metadata(self.compose('codex'))
        self.assertNotEqual(old['TRAODOI_POST_COMMAND'], new['TRAODOI_POST_COMMAND'])
        self.generated(old['TRAODOI_POST_COMMAND'], success=False)
        self.assertIsNone(traodoi.iterative_state(self.events(thread)))

    def test_native_turn_does_not_change_pending_assignment_bindings_or_cursors(self):
        thread = self.spent()
        self.run_cli('decide', thread, '--by', 'user', '--assignee', 'claude',
                     '--review-until-done', '--text', 'Existing assigned task.')
        before = traodoi.iterative_state(self.events(thread))
        protected = {str(p): p.read_bytes() for p in [self.home / 'bindings.json', *(self.home / 'cursors').glob('*.json')]}
        self.native_turn()
        flags = metadata(self.compose('codex'))
        self.assertNotIn('TRAODOI_DECISION', flags)
        self.assertNotIn('TRAODOI_TASK', flags)
        after = traodoi.iterative_state(self.events(thread))
        self.assertEqual((before['phase'], before['decision'], before['cycle']),
                         (after['phase'], after['decision'], after['cycle']))
        self.assertEqual(protected, {str(Path(p)): Path(p).read_bytes() for p in protected})

    def test_human_turn_older_than_last_proactive_post_cannot_be_replayed_after_upgrade(self):
        thread = self.spent()
        path = self.native_turn()
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        rows[-1]['timestamp'] = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        before = self.events(thread)
        self.compose('codex', success=False)
        self.assertEqual(before, self.events(thread))

    def clock_case(self, *, precise, offset_microseconds, allowed):
        thread = self.spent('post-clock')
        events = self.events(thread)
        base = (datetime.now(timezone.utc) - timedelta(seconds=2)).replace(microsecond=0)
        posted = base.replace(microsecond=500000) if precise else base
        last = next(e for e in reversed(events) if e.get('kind') == 'message' and e.get('compose_token'))
        last['at'] = posted.isoformat(timespec='microseconds' if precise else 'seconds')
        # Old JSONL really has only seconds; no synthetic precise receipt is added.
        path = self.home / 'threads' / (thread + '.jsonl')
        path.write_text(''.join(json.dumps(e) + '\n' for e in events), encoding='utf-8')
        native = self.native_turn(identity='clock-human')
        rows = [json.loads(line) for line in native.read_text(encoding='utf-8').splitlines()]
        rows[-1]['timestamp'] = (posted + timedelta(microseconds=offset_microseconds)).isoformat()
        native.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        before = self.events(thread)
        output = self.compose('codex', success=allowed)
        if not allowed:
            self.assertEqual(before, self.events(thread))
        else:
            flags = metadata(output)
            Path(flags['TRAODOI_REPLY_FILE']).write_text('Verified later turn.', encoding='utf-8')
            self.generated(flags['TRAODOI_POST_COMMAND'])
            self.compose('codex', success=False)

    def test_legacy_seconds_post_cannot_certify_a_same_second_native_turn_as_new(self):
        self.clock_case(precise=False, offset_microseconds=250000, allowed=False)

    def test_legacy_seconds_post_accepts_a_verified_next_second_native_turn(self):
        self.clock_case(precise=False, offset_microseconds=1000000, allowed=True)

    def test_precise_post_denies_an_older_native_turn_in_the_same_second(self):
        self.clock_case(precise=True, offset_microseconds=-1, allowed=False)

    def test_precise_post_accepts_a_later_native_turn_in_the_same_second_once(self):
        self.clock_case(precise=True, offset_microseconds=1, allowed=True)

    def test_proactive_post_preserves_subsecond_time_for_future_owner_activity(self):
        thread = self.spent('precise-post')
        last = next(e for e in reversed(self.events(thread)) if e.get('kind') == 'message' and e.get('compose_token'))
        self.assertRegex(last['at'], r'T\d{2}:\d{2}:\d{2}\.\d{6}(?:Z|[+-]\d{2}:\d{2})$')

    def test_fresh_native_worktree_turn_maps_to_the_exact_live_project(self):
        self.spent()
        def git(*args):
            subprocess.run(['git', *args], check=True, capture_output=True)
        git('init', str(self.home))
        git('-C', str(self.home), '-c', 'user.name=Fixture', '-c',
            'user.email=fixture@example.invalid', 'commit', '--allow-empty', '-m', 'fixture')
        worktree = self.home / '.worktrees' / 'native'
        git('-C', str(self.home), 'worktree', 'add', '--detach', str(worktree))
        self.native_turn(project=worktree)
        self.assertIn('TRAODOI_POST_COMMAND', metadata(self.compose('codex', project=worktree)))

    def test_explicit_unknown_origin_or_unknown_content_kind_cannot_replenish(self):
        thread = self.spent()
        for value in ('background', 'unknown', None, {'kind': None}, {'kind': 'unknown'}):
            with self.subTest(origin=value):
                path = self.native_turn()
                rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
                rows[-1]['origin'] = value
                path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
                before = self.events(thread)
                self.compose('codex', success=False)
                self.assertEqual(before, self.events(thread))


if __name__ == '__main__':
    unittest.main()
