"""SPEC V6.5 I: exact Claude card values, and why a READY was not accepted."""
import json
from pathlib import Path
import time
from unittest.mock import patch

import traodoi as core
from traodoi_bridge import read_mapping, write_mapping_atomic
from traodoi_launch_native import CLAUDE_CARD_BACKGROUND
from test_launch_dispatch import LaunchDispatchTests as _Base


class CardJsonAndReasonTests(_Base):
    def cli_claim(self, agent):
        offer = self.dispatch.offer(self.project, agent, 'old-'+agent)
        arguments = ['--as', agent, '--project', str(self.project), '--session', 'old-'+agent,
            '--request-id', offer['request_id'], '--attempt-id', offer['attempt_id']]
        import io
        from contextlib import redirect_stdout
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(0, core.main(['--home', str(self.paths.home), 'desktop-claim', *arguments]))
        return offer, buffer.getvalue()

    def dispatch_of(self, agent):
        return read_mapping(self.manager.request_file(self.project, self.req['action_id']))['agents'][agent]['dispatch']

    def test_windows_claude_claim_prints_one_card_json_line_with_exact_values(self):
        self.stage()
        with patch.object(core, '_mac_claude_launch', return_value=False):
            offer, output = self.cli_claim('claude')
        lines = [line for line in output.splitlines() if line.startswith('TRAODOI_DESKTOP_CARD_JSON=')]
        self.assertEqual(1, len(lines))
        card = json.loads(lines[0].split('=', 1)[1])
        self.assertEqual({'title', 'prompt', 'background'}, set(card))
        dispatch = self.dispatch_of('claude')
        self.assertEqual(read_mapping(dispatch['bootstrap_file'])['text'], card['prompt'])
        self.assertEqual(CLAUDE_CARD_BACKGROUND, card['background'])
        self.assertNotIn('\n', card['background'])
        self.assertEqual(dispatch['card_title'], card['title'])
        self.assertIn(offer['attempt_id'][:8], card['title'])
        self.assertLessEqual(len(card['title']), 60)
        # Old keys stay for compatibility; the instruction points at the structured line.
        self.assertIn('\nTRAODOI_DESKTOP_CARD_BACKGROUND='+CLAUDE_CARD_BACKGROUND+'\n', output)
        self.assertIn('TRAODOI_DESKTOP_CARD_JSON', output.split('TRAODOI_DESKTOP_FINISH_COMMAND=')[1].split('\n', 1)[1])

    def test_codex_claim_has_no_card_json(self):
        self.stage()
        _, output = self.cli_claim('codex')
        self.assertNotIn('TRAODOI_DESKTOP_CARD_JSON=', output)

    def test_missing_ready_file_is_waiting_without_a_reason(self):
        self.stage()
        self.claim()
        self.dispatch.collect(self.project, self.req['action_id'])
        self.assertNotIn('verify', self.dispatch_of('codex'))
        self.assertNotIn('verify_log', self.dispatch_of('codex'))

    def test_envelope_mismatch_records_key_names_only_for_pending_and_uncertain(self):
        for state in ('pending', 'uncertain'):
            with self.subTest(state=state):
                record = self.manager.read(self.project)
                if record:
                    self.manager.cancel(self.project, record['request_id'])
                self.req = self.owner.prepare(str(self.project), None, 'new', body='Mới '+state, launch_mode='codex')
                self.stage()
                claim = self.claim()
                if state == 'uncertain':
                    self.finish(claim, 'uncertain', message='Chưa rõ')
                self.ready(claim, binding_revision=987654, session_id='fresh-codex', bootstrap_received=False)
                record = self.dispatch.collect(self.project, self.req['action_id'])
                self.assertEqual(state, record['agents']['codex']['status'])
                verify = self.dispatch_of('codex')['verify']
                self.assertEqual('envelope', verify['kind'])
                self.assertEqual(['binding_revision', 'bootstrap_received'], verify['keys'])
                self.assertNotIn('987654', json.dumps(verify))
                self.assertIsInstance(verify['at'], (int, float))

    def test_present_but_empty_ready_object_names_every_missing_key(self):
        # Codex early review P2: an existing {} is not "no file yet".
        for state in ('pending', 'uncertain'):
            with self.subTest(state=state):
                record = self.manager.read(self.project)
                if record:
                    self.manager.cancel(self.project, record['request_id'])
                self.req = self.owner.prepare(str(self.project), None, 'new', body='Rỗng '+state, launch_mode='codex')
                self.stage()
                claim = self.claim()
                if state == 'uncertain':
                    self.finish(claim, 'uncertain', message='Chưa rõ')
                write_mapping_atomic(claim['ready_file'], {})
                record = self.dispatch.collect(self.project, self.req['action_id'])
                self.assertEqual(state, record['agents']['codex']['status'])
                verify = self.dispatch_of('codex')['verify']
                self.assertEqual('envelope', verify['kind'])
                for key in ('request_id', 'project', 'attempt_id', 'binding_revision', 'session_id', 'bootstrap_received'):
                    self.assertIn(key, verify['keys'])

    def test_unreadable_ready_file_records_a_neutral_read_reason(self):
        self.stage()
        claim = self.claim()
        Path(claim['ready_file']).parent.mkdir(parents=True, exist_ok=True)
        Path(claim['ready_file']).write_text('{"session_id": "bí mật', encoding='utf-8')
        record = self.dispatch.collect(self.project, self.req['action_id'])
        self.assertEqual('pending', record['agents']['codex']['status'])
        verify = self.dispatch_of('codex')['verify']
        self.assertEqual('read', verify['kind'])
        self.assertNotIn('bí mật', json.dumps(verify, ensure_ascii=False))
        Path(claim['ready_file']).write_text('', encoding='utf-8')
        self.dispatch.collect(self.project, self.req['action_id'])
        self.assertEqual('read', self.dispatch_of('codex')['verify']['kind'])

    def test_verifier_rejection_is_recorded_then_cleared_by_valid_ready_keeping_history(self):
        self.stage()
        claim = self.claim()
        self.finish(claim)
        self.ready(claim)
        empty = Path(self.temp.name)/'no-native'
        record = self.dispatch.collect(self.project, self.req['action_id'], codex_home=empty)
        self.assertEqual('pending', record['agents']['codex']['status'])
        verify = self.dispatch_of('codex')['verify']
        self.assertEqual('verifier', verify['kind'])
        self.assertTrue(verify['message'].strip())
        self.assertNotIn('\n', verify['message'])
        # The same reason on the next tick is not appended again.
        before = self.manager.request_file(self.project, self.req['action_id']).read_bytes()
        self.dispatch.collect(self.project, self.req['action_id'], codex_home=empty)
        self.assertEqual(before, self.manager.request_file(self.project, self.req['action_id']).read_bytes())
        home = self.native(claim)
        record = self.dispatch.collect(self.project, self.req['action_id'], codex_home=home)
        self.assertEqual('ready', record['agents']['codex']['status'])
        dispatch = self.dispatch_of('codex')
        self.assertNotIn('verify', dispatch)
        self.assertEqual(['verifier'], [entry['kind'] for entry in dispatch['verify_log']])

    def test_claude_wrong_background_reason_survives_until_expiry(self):
        self.req = self.owner.prepare(str(self.project), None, 'new', body='Claude', launch_mode='claude')
        self.stage()
        claim = self.claim('claude')
        self.ready(claim, session_id='11111111-2222-4333-8444-555555555555')
        empty = Path(self.temp.name)/'claude-home'
        self.dispatch.collect(self.project, self.req['action_id'], claude_home=empty)
        verify = self.dispatch_of('claude')['verify']
        self.assertEqual('verifier', verify['kind'])
        late = self.manager.read(self.project)['deadline']+1
        expired = self.manager.expire_due(self.project, now=late)
        self.assertEqual('expired', expired['status'])
        self.assertEqual(verify, expired['agents']['claude']['dispatch']['verify'])


class NewWorkReasonTests(_Base):
    def test_new_work_poll_shows_reason_then_expiry_reason(self):
        from traodoi_launch_dispatch import DesktopLaunchWorkflow
        flow = DesktopLaunchWorkflow(self.owner.core, notifier=lambda _: False)
        self.req = self.owner.prepare(str(self.project), None, 'new', body='Mới', launch_mode='codex')
        flow.start(self.req, confirmation=self.req['confirmation'])
        claim = self.claim()
        self.finish(claim)
        self.ready(claim)
        empty = Path(self.temp.name)/'no-native'
        answer = flow.poll(self.req, codex_home=empty)
        self.assertEqual('preparing', answer['status'])
        self.assertIn('Chưa xác minh được phiên Codex: ', answer['message'])
        self.assertIn('app đang kiểm lại', answer['message'])
        late = self.manager.read(self.project)['deadline']+1
        from unittest.mock import patch
        with patch('traodoi_launch._clock', side_effect=lambda now=None: late if now is None else now):
            answer = flow.poll(self.req, codex_home=empty)
        self.assertEqual('expired', answer['status'])
        self.assertIn('Hết hạn xác minh phiên Codex: ', answer['message'])
        self.assertEqual('expired', self.manager.read(self.project)['status'])


def load_tests(loader, tests, pattern):
    # Reuse the base fixture without running the inherited base tests twice.
    import unittest
    return unittest.TestSuite(case(name) for case in (CardJsonAndReasonTests, NewWorkReasonTests)
        for name in loader.getTestCaseNames(case) if name in case.__dict__)


if __name__ == '__main__':
    import unittest
    unittest.main()
