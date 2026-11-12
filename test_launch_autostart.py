"""SPEC 4.0.3 M2/M2b: owner-confirmed auto-Start of the New Work Claude card, one lock boundary."""
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import test_launch_dispatch as fixtures
from traodoi_bridge import read_mapping, write_mapping_atomic
from traodoi_launch import launch_grant
from traodoi_launch_native import CLAUDE_CARD_BACKGROUND


class Runner:
    """Stands in for the UIA helper: records each call and writes the intent like the real one."""
    def __init__(self, status='invoked', hold=None):
        self.calls, self.status, self.hold = [], status, hold

    def __call__(self, params):
        self.calls.append(params)
        if self.hold:
            self.hold['entered'].set()
            self.hold['release'].wait(10)
        if params.get('intent_file') and self.status == 'invoked':
            Path(params['intent_file']).write_text('{}', encoding='utf-8')
        return {'status': self.status, 'reason': '', 'view_restored': None, 'navigated': False}


@unittest.skipUnless(sys.platform == 'win32', 'Auto-Start exists only on Windows')
class LaunchAutoStartTests(unittest.TestCase):
    setUp_base = fixtures.LaunchDispatchTests.setUp

    def setUp(self):
        self.setUp_base()
        self.home = Path(self.temp.name)/'claude-home'

    def flow(self, runner):
        from traodoi_autostart import AutoStart
        from traodoi_launch_dispatch import DesktopLaunchWorkflow
        flow = DesktopLaunchWorkflow(self.owner.core, notifier=lambda _: False)
        flow.autostart = AutoStart(flow.dispatch, runner=runner, idle=lambda: 600.0, claude_home=self.home,
            data_root=Path(self.temp.name)/'no-desktop-data', platform='win32')
        return flow

    def prepare(self, **kw):
        return self.owner.prepare(str(self.project), None, 'new', body='Việc mới tự Start', **kw)

    def card(self, flow, req):
        """Confirm the request, let the parent claim it and create the card, as natively."""
        self.assertEqual('preparing', flow.start(req, confirmation=req['confirmation'])['status'])
        offer = self.dispatch.offer(self.project, 'claude', 'old-claude')
        claim = self.dispatch.claim(self.project, offer['request_id'], 'claude', offer['attempt_id'], 'old-claude')
        write_mapping_atomic(claim['result_file'], dict(status='uncertain', session_id=None,
            message='Đã tạo thẻ; chờ Start'))
        self.dispatch.finish(self.project, req['action_id'], 'claude', offer['attempt_id'], 'old-claude')
        card = claim['card']
        value = dict(prompt=card['prompt'], title=card['title'], background=CLAUDE_CARD_BACKGROUND,
            initiation='own_initiative', context='fresh', use_worktree=False)
        rows = [dict(type='assistant', message=dict(role='assistant', content=[dict(type='tool_use',
                    id='toolu_new_card', name='mcp__ccd_session__start_session', input=value)])),
                dict(type='user', message=dict(role='user', content=[dict(type='tool_result',
                    tool_use_id='toolu_new_card', content='proposal created')]))]
        path = self.home/'projects'/'fixture'/'old-claude.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(row, ensure_ascii=False)+'\n' for row in rows), encoding='utf-8')
        return claim

    def start_of(self, req):
        return self.manager.read(self.project, req['action_id'])['agents']['claude']['dispatch'].get('start')

    def test_flag_exists_only_for_modes_with_claude_and_is_in_the_fingerprint(self):
        for mode in ('claude', 'both'):
            self.assertIs(True, self.prepare(launch_mode=mode)['payload']['launch_auto_start'])
            self.assertIs(False, self.prepare(launch_mode=mode, launch_auto_start=False)['payload']['launch_auto_start'])
        for mode in ('codex', 'current'):
            self.assertNotIn('launch_auto_start', self.prepare(launch_mode=mode)['payload'])
        with self.assertRaises(ValueError):
            self.prepare(launch_mode='both', launch_auto_start='yes')
        on = self.prepare(launch_mode='both', action_id='same-id')
        off = self.prepare(launch_mode='both', action_id='same-id', launch_auto_start=False)
        self.assertNotEqual(on['fingerprint'], off['fingerprint'])
        # A Discussion level keeps its own audit flag apart from the launch flag.
        deep = self.prepare(launch_mode='both', discussion=True, audit_level=2, auto_start=False)
        self.assertEqual((False, True), (deep['payload']['auto_start'], deep['payload']['launch_auto_start']))

    def test_the_request_keeps_the_grant_of_exactly_this_confirmation(self):
        req = self.prepare(launch_mode='both')
        self.assertEqual('preparing', self.owner.execute(req, confirmation=req['confirmation'])['status'])
        record = self.manager.read(self.project)
        grant = launch_grant(req)
        self.assertEqual(grant, record['grant'])
        self.assertEqual(('new', req['action_id'], req['fingerprint']),
            (grant['kind'], grant['action_id'], grant['owner_action_hash']))
        self.assertEqual({'claude_session': 'old-claude', 'codex_session': 'old-codex'}, grant['pair'])
        offer = self.dispatch.offer(self.project, 'claude', 'old-claude')
        claim = self.dispatch.claim(self.project, offer['request_id'], 'claude', offer['attempt_id'], 'old-claude')
        self.assertIs(True, claim['auto_start'])

    def test_off_keeps_the_manual_card_and_no_grant(self):
        runner = Runner()
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both', launch_auto_start=False)
        claim = self.card(flow, req)
        self.assertIs(False, claim['auto_start'])
        self.assertNotIn('grant', self.manager.read(self.project))
        flow.poll(req)
        self.assertEqual([], runner.calls)
        self.assertIsNone(self.start_of(req))

    def test_poll_presses_the_new_work_card_once(self):
        runner = Runner()
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        claim = self.card(flow, req)
        # The parent created the card ("uncertain" until the child READY); the poll presses it.
        self.assertEqual('uncertain', flow.poll(req)['status'])
        self.assertEqual(1, len(runner.calls))
        params = runner.calls[0]
        self.assertEqual((claim['card']['title'], req['action_id'], 120),
            (params['card_title'], params['request_id'], params['min_idle']))
        self.assertTrue(params['card_title'].startswith('TraoDoi phiên mới · '))
        start = self.start_of(req)
        self.assertEqual(('invoked', 'toolu_new_card'), (start['result'], start['tool_use_id']))
        flow.poll(req)
        self.assertEqual(1, len(runner.calls))  # Never pressed twice.

    def test_cancel_saved_before_the_boundary_presses_nothing(self):
        runner = Runner()
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        self.card(flow, req)
        self.assertEqual('cancelled', flow.cancel(req)['status'])
        self.assertIsNone(flow._autostart(req))  # The old preview is now only a stale snapshot.
        self.assertEqual([], runner.calls)
        self.assertEqual('old-work', read_mapping(self.paths.app_file(self.project))['channel'])

    def test_a_replaced_request_presses_nothing(self):
        runner = Runner()
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        self.card(flow, req)
        flow.cancel(req)
        other = self.prepare(launch_mode='both')
        self.assertEqual('preparing', flow.start(other, confirmation=other['confirmation'])['status'])
        self.assertIsNone(flow._autostart(req))
        self.assertEqual([], runner.calls)

    def test_wrong_state_corrupt_record_or_wrong_grant_presses_nothing(self):
        runner = Runner()
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        self.card(flow, req)
        path = self.manager.request_file(self.project, req['action_id'])
        original = read_mapping(path)
        changed = json.loads(json.dumps(original))
        changed['grant']['pair']['claude_session'] = 'someone-else'
        write_mapping_atomic(path, changed)
        self.assertIsNone(flow._autostart(req))
        changed = json.loads(json.dumps(original))
        changed['agents']['claude']['status'] = 'failed'
        write_mapping_atomic(path, changed)
        self.assertIsNone(flow._autostart(req))
        path.write_text('{ không phải JSON', encoding='utf-8')
        self.assertIsNone(flow._autostart(req))
        self.assertEqual([], runner.calls)

    def test_an_audit_shaped_grant_never_presses_new_work(self):
        from traodoi_bridge import _read_app
        runner = Runner()
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        self.card(flow, req)
        record = self.manager.read(self.project)
        audit_like = {'origin': {'kind': 'discussion', 'owner_index': 1}, 'pair': launch_grant(req)['pair']}
        self.assertIsNone(flow.autostart.step(self.project, record, audit_like))
        self.assertEqual([], runner.calls)
        self.assertEqual(record['grant'], launch_grant(req, _read_app(self.paths, self.project)))

    def test_a_cancel_from_another_thread_waits_for_the_start_boundary(self):
        hold = {'entered': threading.Event(), 'release': threading.Event()}
        runner = Runner(hold=hold)
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        self.card(flow, req)
        done = {}
        def cancel():
            hold['entered'].wait(10)
            done['answer'] = flow.cancel(req)
            done['at'] = time.monotonic()
        other = threading.Thread(target=cancel)
        other.start()
        worker = threading.Thread(target=flow._autostart, args=(req,))
        worker.start()
        self.assertTrue(hold['entered'].wait(10))
        time.sleep(0.3)
        self.assertNotIn('answer', done)  # The owner mutation waits for the boundary.
        released = time.monotonic()
        hold['release'].set()
        worker.join(10)
        other.join(10)
        self.assertGreaterEqual(done['at'], released)
        self.assertEqual('cancelled', done['answer']['status'])
        self.assertEqual('invoked', self.start_of(req)['result'])  # The intent won; it is never repeated.
        self.assertIsNone(flow._autostart(req))
        self.assertEqual(1, len(runner.calls))

    def test_an_owner_change_saved_after_the_card_presses_nothing(self):
        # Codex review r1 (10:16:47) finding 1: a CHỐT saved on the old work after the card exists
        # makes the confirmed preview stale (owner _check rejects it); the boundary must not press.
        runner = Runner()
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        self.card(flow, req)
        decision = self.owner.prepare(str(self.project), 'old-work', 'decision', body='CHỐT mới trên việc cũ')
        self.assertEqual('saved', self.owner.execute(decision, confirmation=decision['confirmation'])['status'])
        with self.assertRaises(ValueError):
            self.owner._check(req)
        app = read_mapping(self.paths.app_file(self.project))
        self.assertEqual(('old-work', 'old-claude', 'old-codex'), (app['channel'], app['claude_session'], app['codex_session']))
        flow.poll(req)
        self.assertEqual([], runner.calls)
        start = self.start_of(req)
        self.assertEqual('blocked', start['result'])  # Review r2: a refused guard is not a manual fallback.
        self.assertIsNone(start.get('intent_at'))
        self.assertFalse(Path(self.manager.read(self.project)['agents']['claude']['dispatch']['ready_file'])
            .with_name('start-intent.json').exists())

    def test_manual_fallback_shows_the_reason_and_offers_only_opening_the_parent_chat(self):
        # Codex review r1 finding 3: the helper could not press safely; say why and offer the chat.
        runner = Runner('manual')
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        self.card(flow, req)
        answer = flow.poll(req)
        self.assertEqual(1, len(runner.calls))
        self.assertIn('Chưa tự Start được', answer['message'])
        self.assertIs(True, answer['open_parent'])
        flow.open_parent(req)
        self.assertEqual(2, len(runner.calls))
        self.assertEqual('open', runner.calls[-1]['mode'])
        self.assertEqual('', runner.calls[-1]['intent_file'])  # Opening the chat never presses Start.
        self.assertIsNone(self.start_of(req).get('intent_at'))

    def test_a_stale_preview_says_cancel_and_offers_no_chat_to_press(self):
        # Codex review r2 (10:31:20) counterexample A: a guard refusal is not a manual fallback.
        runner = Runner()
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        self.card(flow, req)
        decision = self.owner.prepare(str(self.project), 'old-work', 'decision', body='CHỐT khác trên việc cũ')
        self.assertEqual('saved', self.owner.execute(decision, confirmation=decision['confirmation'])['status'])
        answer = flow.poll(req)
        self.assertEqual([], runner.calls)
        self.assertIs(False, answer['open_parent'])
        self.assertIn('Không tự Start', answer['message'])
        self.assertIn('Hủy mở phiên', answer['message'])
        self.assertNotIn('bấm Start trên thẻ', answer['message'])
        self.assertEqual('blocked', self.start_of(req)['result'])
        with self.assertRaises(ValueError):
            flow.open_parent(req)
        self.assertEqual([], runner.calls)
        flow.poll(req)  # A blocked start stays blocked; the guard is not re-run on every tick.
        self.assertEqual([], runner.calls)

    def test_opening_the_chat_refuses_a_cancelled_request(self):
        # Codex review r2 counterexample B: an old callback/snapshot after Hủy must not open anything.
        runner = Runner('manual')
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        self.card(flow, req)
        self.assertIs(True, flow.poll(req)['open_parent'])
        self.assertEqual('cancelled', flow.cancel(req)['status'])
        with self.assertRaises(ValueError):
            flow.open_parent(req)
        self.assertEqual(['start'], [call['mode'] for call in runner.calls])

    def manual_then(self, change):
        """Codex review r3: a valid manual fallback first, then a change; the next poll must not invite a press."""
        runner = Runner('manual')
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        claim = self.card(flow, req)
        first = flow.poll(req)
        self.assertIs(True, first['open_parent'])
        self.assertNotIn('bấm Start trên thẻ', first['message'])  # Pressing is advised only after opening.
        change(req, claim)
        second = flow.poll(req)  # The cooldown keeps the helper idle; only the shown state is checked.
        self.assertEqual(1, len(runner.calls))
        self.assertIs(False, second['open_parent'])
        self.assertNotIn('Mở đúng chat Claude', second['message'])
        self.assertNotIn('bấm Start', second['message'])
        return second

    def test_after_a_fallback_a_new_owner_change_points_to_cancel(self):
        def chot(req, claim):
            decision = self.owner.prepare(str(self.project), 'old-work', 'decision', body='CHỐT sau fallback')
            self.assertEqual('saved', self.owner.execute(decision, confirmation=decision['confirmation'])['status'])
        self.assertIn('Hủy mở phiên', self.manual_then(chot)['message'])

    def test_after_a_fallback_an_intent_or_ready_shows_checking_only(self):
        def intent(req, claim):
            Path(claim['ready_file']).with_name('start-intent.json').write_text('{}', encoding='utf-8')
        self.assertIn('Đang đối chiếu phiên Claude', self.manual_then(intent)['message'])

    def test_after_a_fallback_an_unverified_ready_shows_checking_only(self):
        def ready(req, claim):
            write_mapping_atomic(claim['ready_file'], {**claim['identity'], 'session_id': 'fresh-claude',
                'bootstrap_received': True})
        self.assertIn('Đang đối chiếu phiên Claude', self.manual_then(ready)['message'])

    def test_the_boundary_never_publishes_or_takes_the_owner_journal(self):
        runner = Runner()
        flow = self.flow(runner)
        req = self.prepare(launch_mode='both')
        self.card(flow, req)
        with patch.object(flow.owner, 'execute', side_effect=AssertionError('owner journal inside boundary')), \
                patch.object(flow.owner, 'publish_launch', side_effect=AssertionError('publish inside boundary')):
            self.assertEqual('invoked', flow._autostart(req))
        self.assertEqual(1, len(runner.calls))


@unittest.skipUnless(sys.platform in ('win32', 'darwin'), 'Desktop Auto-Start')
class LaunchAutoStartChoiceTests(unittest.TestCase):
    def test_the_box_shows_and_locks_the_confirmed_value_while_a_request_is_pending(self):
        # Codex review r1 finding 2: during a pending request the box shows the confirmed flag and
        # cannot be changed; only a new draft can change it.
        import tkinter as tk
        from traodoi_launch_dispatch import LaunchAutoStartChoice
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        root.withdraw()
        self.addCleanup(root.destroy)
        mode = tk.StringVar(master=root, value='Phiên hiện tại')
        choice = LaunchAutoStartChoice(root, mode)
        self.assertIsNone(choice.value())
        mode.set('Cả hai mới')
        root.update_idletasks()
        self.assertIs(True, choice.value())
        choice.lock({'payload': {'launch_mode': 'both', 'launch_auto_start': True}})
        choice.auto.set(False)  # A click on a disabled box does nothing; the shown value is restored.
        choice.lock({'payload': {'launch_mode': 'both', 'launch_auto_start': True}})
        self.assertEqual('disabled', str(choice.box.cget('state')))
        self.assertIs(True, bool(choice.auto.get()))
        choice.lock({'payload': {'launch_mode': 'both'}})  # Legacy request: manual.
        self.assertIs(False, bool(choice.auto.get()))
        choice.lock(None)
        self.assertEqual('normal', str(choice.box.cget('state')))


class LaunchAutoStartLineTests(unittest.TestCase):
    def test_confirmation_says_plainly_whether_new_work_auto_start_is_on(self):
        import traodoi
        self.assertEqual('', traodoi.launch_auto_start_line({'payload': {}}))
        on = traodoi.launch_auto_start_line({'payload': {'launch_auto_start': True}})
        off = traodoi.launch_auto_start_line({'payload': {'launch_auto_start': False}})
        self.assertIn('Tự Start phiên Claude mới: BẬT', on)
        self.assertIn('Tự Start phiên Claude mới: TẮT', off)


class MacLaunchAutoStartTests(LaunchAutoStartTests):
    __unittest_skip__ = False

    def flow(self, runner):
        flow = super().flow(runner)
        flow.autostart.platform = 'darwin'
        data = flow.autostart.data_root
        path = data/'account'/'org'/'local_parent.json'
        path.parent.mkdir(parents=True,exist_ok=True)
        write_mapping_atomic(path,dict(cliSessionId='old-claude',title='Mac parent',
            sessionId='local_11111111-2222-3333-4444-555555555555',isArchived=False,
            cwd=str(self.project),originCwd=str(self.project),worktreePath=None))
        return flow

    def test_worktree_parent_cannot_invoke_helper(self):
        runner = Runner()
        flow = self.flow(runner)
        path = flow.autostart.data_root/'account'/'org'/'local_parent.json'
        value = read_mapping(path)
        value['worktreePath'] = str(self.project/'.claude/worktrees/other')
        write_mapping_atomic(path,value)
        req = self.prepare(launch_mode='both')
        self.card(flow,req)
        self.assertEqual('manual',flow._autostart(req))
        self.assertEqual([],runner.calls)



if __name__ == '__main__':
    unittest.main()
