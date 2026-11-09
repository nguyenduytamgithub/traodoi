"""SPEC V6.5 B / NGHIỆM THU 2: when the app may press Start once, and when it must not."""
import json
import sys
import unittest
from pathlib import Path

import test_audit_dispatch as fixtures
import traodoi_bridge as bridge
from traodoi_audit import autostart_grant
from traodoi_autostart import AutoStart, helper_script, run_helper
from traodoi_launch_native import CLAUDE_CARD_BACKGROUND


class Runner:
    def __init__(self, status='invoked', write_intent=True):
        self.calls, self.status, self.write_intent = [], status, write_intent

    def __call__(self, params):
        self.calls.append(params)
        if self.write_intent and params.get('intent_file') and self.status in ('invoked', 'lost', 'invoke_error'):
            Path(params['intent_file']).write_text('{}', encoding='utf-8')
        return {'status': self.status, 'reason': '', 'view_restored': None, 'navigated': False}


@unittest.skipUnless(sys.platform == 'win32', 'Auto-Start exists only on Windows')
class AutoStartTests(unittest.TestCase):
    setUp_base = fixtures.AuditDispatchTests.setUp
    events = fixtures.AuditDispatchTests.events
    begin_round = fixtures.AuditDispatchTests.begin_round

    def setUp(self):
        self.setUp_base()
        req = self.owner.prepare(str(self.project), 'test', 'discussion', body='Rà phạm vi', audit_level=2)
        self.assertEqual('saved', self.owner.execute(req, confirmation=req['confirmation'])['status'])
        record = self.dispatch.prepare(self.project, 'test', 'discussion')
        self.claim = self.dispatch.claim(self.project, record['request_id'], 'claude',
            record['agents']['claude']['attempt_id'], 'primary-claude')
        self.card = self.claim['card']
        bridge.write_mapping_atomic(self.claim['result_file'], dict(status='uncertain', session_id=None,
            message='Đã tạo thẻ; chờ Start'))
        self.dispatch.finish(self.project, record['request_id'], 'claude',
            record['agents']['claude']['attempt_id'], 'primary-claude')
        self.home = Path(self.temp.name)/'claude-home'
        self.parent_call()

    def parent_call(self, **changes):
        value = dict(prompt=self.card['prompt'], title=self.card['title'], background=CLAUDE_CARD_BACKGROUND,
            initiation='own_initiative', context='fresh', use_worktree=False)
        value.update(changes)
        path = self.home/'projects'/'fixture'/'primary-claude.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [dict(type='assistant', message=dict(role='assistant', content=[dict(type='tool_use',
                    id='toolu_card', name='mcp__ccd_session__start_session', input=value)])),
                dict(type='user', message=dict(role='user', content=[dict(type='tool_result',
                    tool_use_id='toolu_card', content='proposal created')]))]
        path.write_text(''.join(json.dumps(row, ensure_ascii=False)+'\n' for row in rows), encoding='utf-8')

    def record(self):
        return self.dispatch.manager.read(self.project)

    def grant(self):
        return autostart_grant(self.events(), 'discussion', bridge.read_mapping(self.paths.app_file(self.project)))

    def auto(self, runner, idle=600.0):
        return AutoStart(self.dispatch, runner=runner, idle=lambda: idle, claude_home=self.home,
            data_root=Path(self.temp.name)/'no-desktop-data', platform='win32')

    def step(self, runner, **kw):
        return self.auto(runner, **kw).step(self.project, self.record(), self.grant())

    def test_current_grant_presses_the_unique_card_exactly_once(self):
        runner = Runner()
        self.assertEqual('invoked', self.step(runner))
        self.assertEqual(1, len(runner.calls))
        params = runner.calls[0]
        self.assertEqual((self.card['title'], 120), (params['card_title'], params['min_idle']))
        start = self.record()['agents']['claude']['dispatch']['start']
        self.assertEqual(('invoked', 'toolu_card'), (start['result'], start['tool_use_id']))
        self.assertIsNone(self.step(runner))
        self.assertEqual(1, len(runner.calls))
        from traodoi_audit_ui import _agent_stage
        self.assertEqual('awaiting_ready', _agent_stage('claude', self.record()['agents']['claude'])[0])

    def test_never_presses_without_a_current_grant(self):
        runner = Runner()
        auto = self.auto(runner)
        self.assertIsNone(auto.step(self.project, self.record(), None))  # Revoked or OFF now.
        changed = dict(self.grant(), pair={'claude_session': 'x', 'codex_session': 'y'})
        self.assertIsNone(auto.step(self.project, self.record(), changed))
        self.assertEqual([], runner.calls)

    def test_busy_locked_or_unknown_idle_presses_nothing(self):
        for idle in (5.0, 119.9, None):
            runner = Runner()
            self.assertIsNone(self.step(runner, idle=idle))
            self.assertEqual([], runner.calls)

    def test_parent_call_must_match_the_card_exactly(self):
        for change in (dict(background='Nền khác\nthêm dòng'), dict(title='Thẻ khác'), dict(initiation='user_asked')):
            self.parent_call(**change)
            runner = Runner()
            self.assertIsNone(self.step(runner))
            self.assertEqual([], runner.calls)

    def test_old_intent_is_unclear_and_never_pressed_again(self):
        dispatch = self.record()['agents']['claude']['dispatch']
        Path(dispatch['ready_file']).parent.mkdir(parents=True, exist_ok=True)
        Path(dispatch['ready_file']).with_name('start-intent.json').write_text('{}', encoding='utf-8')
        runner = Runner()
        self.assertEqual('uncertain', self.step(runner))
        self.assertEqual([], runner.calls)
        from traodoi_audit_ui import _agent_stage
        self.assertEqual('uncertain', _agent_stage('claude', self.record()['agents']['claude'])[0])
        self.assertIsNone(self.step(runner))

    def test_lost_result_after_intent_is_unclear_without_retry(self):
        runner = Runner('lost')
        self.assertEqual('uncertain', self.step(runner))
        self.assertIsNone(self.step(runner))
        self.assertEqual(1, len(runner.calls))

    def test_revision_or_receiver_change_before_invoke_returns_to_manual(self):
        app = bridge.read_mapping(self.paths.app_file(self.project))
        app['binding_revision'] += 1
        bridge.write_mapping_atomic(self.paths.app_file(self.project), app)
        runner = Runner()
        self.assertEqual('manual', self.step(runner))
        self.assertEqual([], runner.calls)
        from traodoi_audit_ui import _agent_stage, launch_view
        status, message = _agent_stage('claude', self.record()['agents']['claude'])
        self.assertEqual('awaiting_start', status)
        self.assertIn('Chưa tự Start được', message)
        self.assertIn('Chưa tự Start được', launch_view(self.record())[1])

    def test_helper_manual_answer_keeps_manual_start_and_waits_before_retrying(self):
        runner = Runner('manual', write_intent=False)
        self.assertEqual('manual', self.step(runner))
        self.assertIsNone(self.step(runner))
        self.assertEqual(1, len(runner.calls))

    def test_gui_tick_offers_the_current_grant_to_autostart_and_reports_it(self):
        import traodoi as core
        from traodoi_audit_ui import AuditWorkflow
        calls = []
        class Fake:
            def step(self_, project, record, grant):
                calls.append((record['request_id'], grant))
        flow = AuditWorkflow(core, parent_notifier=lambda _: False,
            recipient_notifier=lambda project, session: False, autostart=Fake())
        answer = flow.tick(self.project)['discussion']
        self.assertEqual([(self.record()['request_id'], self.grant())], calls)
        self.assertTrue(answer['auto_start'])
        off = self.owner.prepare(str(self.project), 'test', 'audit_autostart', audit_scope='discussion', on=False)
        self.assertEqual('saved', self.owner.execute(off, confirmation=off['confirmation'])['status'])
        answer = flow.tick(self.project)['discussion']
        self.assertIsNone(calls[-1][1])
        self.assertFalse(answer['auto_start'])

    def test_ready_child_or_other_platform_needs_no_start(self):
        runner = Runner()
        self.assertIsNone(AutoStart(self.dispatch, runner=runner, idle=lambda: 600.0, claude_home=self.home,
            platform='darwin').step(self.project, self.record(), self.grant()))
        bridge.write_mapping_atomic(self.claim['ready_file'], {**self.claim['identity'],
            'session_id': 'child', 'bootstrap_received': True})
        self.assertIsNone(self.step(runner))
        self.assertEqual([], runner.calls)


class HelperScriptTests(unittest.TestCase):
    def test_helper_module_ships_with_the_runtime(self):
        import install
        self.assertIn('traodoi_autostart.py', install.RUNTIME_FILES)

    def test_encoded_command_stays_under_the_windows_limit(self):
        captured = []
        def runner(command, **kw):
            captured.append(command)
            class Done:
                stdout = b'{"status":"busy","reason":"input:start"}'
            return Done()
        answer = run_helper(dict(mode='start', card_title='TraoDoi rà độc lập · '+'a'*8, parent_title='Phiên chính',
            allow_nav=True, intent_file='C:\\x\\start-intent.json', min_idle=120, request_id='r'*54,
            attempt_id='a'*32), runner=runner)
        self.assertEqual('busy', answer['status'])
        self.assertLess(len(' '.join(captured[0])), 32000)

    def test_script_never_names_forbidden_controls_as_targets(self):
        script = helper_script({})
        for word in ('Do it here', 'Trust', 'SendKeys', 'SendInput'):
            self.assertNotIn("-ceq '"+word+"'", script)
        self.assertIn("Start all", script)  # Only as a stop marker in the card walk.
        self.assertIn('CreateNew', script)

    def test_unreadable_answer_is_lost_not_success(self):
        def runner(command, **kw):
            class Done:
                stdout = b'not json'
            return Done()
        self.assertEqual('lost', run_helper({}, runner=runner)['status'])


if __name__ == '__main__':
    unittest.main()
