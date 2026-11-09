"""SPEC V6.5 C/I, NGHIỆM THU 2: one isolated record per preparation label."""
import copy
import time
import unittest

from traodoi_audit_ui import _PHASES, launch_view


NOW = 1_800_000_000.0


def record(**agents):
    base = dict(status='pending', deadline=NOW+600, created_at=NOW-60, request_id='audit-x',
        agents={})
    for agent, item in agents.items():
        base['agents'][agent] = dict(dict(attempt_id='a'*32, status='pending', session=None), **item)
    statuses = {item['status'] for item in base['agents'].values()}
    base['status'] = 'ready' if statuses == {'ready'} else ('uncertain' if 'uncertain' in statuses else 'pending')
    return base


def claimed(state='claimed', **extra):
    return dict(state=state, session_id=None, **extra)


class LaunchLabelTests(unittest.TestCase):
    def view(self, value, now=NOW):
        status, message = launch_view(copy.deepcopy(value), now)
        self.assertIn(status, _PHASES)
        return status, message

    def test_waiting_for_parent_to_claim(self):
        self.assertEqual('awaiting_parent', self.view(record(claude={}))[0])

    def test_parent_claimed_and_is_creating(self):
        self.assertEqual('parent_creating', self.view(record(claude=dict(dispatch=claimed())))[0])

    def test_card_created_waits_for_start_or_idle(self):
        value = record(claude=dict(status='uncertain', error='Thẻ đã tạo; chờ Start',
            dispatch=claimed('uncertain')))
        status, message = self.view(value)
        self.assertEqual('awaiting_start', status)
        self.assertNotIn('chưa rõ', message.casefold())

    def test_confirmed_start_or_native_create_waits_for_ready(self):
        started = record(claude=dict(status='uncertain', dispatch=claimed('uncertain',
            start=dict(intent_at=NOW-5, result='invoked'))))
        self.assertEqual('awaiting_ready', self.view(started)[0])
        created = record(codex=dict(dispatch=dict(state='created', session_id='fresh-codex')))
        self.assertEqual('awaiting_ready', self.view(created)[0])

    def test_intent_without_result_is_uncertain_not_started(self):
        value = record(claude=dict(status='uncertain', dispatch=claimed('uncertain',
            start=dict(intent_at=NOW-5))))
        self.assertEqual('uncertain', self.view(value)[0])

    def test_codex_uncertain_send_stays_uncertain(self):
        value = record(codex=dict(status='uncertain', error='Không rõ', dispatch=claimed('uncertain')))
        self.assertEqual('uncertain', self.view(value)[0])

    def test_unverified_ready_shows_latest_reason_while_rechecking(self):
        value = record(claude=dict(dispatch=claimed('uncertain', verify=dict(at=NOW-1,
            kind='verifier', message='Lượt đầu không phải bootstrap Desktop đúng yêu cầu.'))))
        status, message = self.view(value)
        self.assertEqual('verifying', status)
        self.assertIn('Chưa xác minh được phiên Claude: Lượt đầu không phải bootstrap Desktop đúng yêu cầu.; '
            'app đang kiểm lại', message)

    def test_envelope_reason_names_keys_only(self):
        value = record(codex=dict(dispatch=dict(state='created', session_id='fresh-codex',
            verify=dict(at=NOW-1, kind='envelope', keys=['binding_revision', 'session_id']))))
        status, message = self.view(value)
        self.assertEqual('verifying', status)
        self.assertIn('Codex', message)
        self.assertIn('binding_revision, session_id', message)

    def test_expired_with_reason_keeps_it_in_the_expiry_label(self):
        value = record(claude=dict(dispatch=claimed('uncertain', verify=dict(at=NOW-1,
            kind='envelope', keys=['bootstrap_received']))))
        value['status'] = 'expired'
        status, message = self.view(value)
        self.assertEqual('verify_expired', status)
        self.assertIn('Hết hạn xác minh phiên Claude: ', message)
        self.assertIn('bootstrap_received', message)

    def test_expired_without_reason_is_plain_expiry(self):
        value = record(claude=dict(dispatch=claimed('uncertain')))
        self.assertEqual(('expired', ''), self.view(value, NOW+601))

    def test_ready_record_is_ready(self):
        value = record(claude=dict(status='ready', session='s', dispatch=dict(state='created',
            session_id='s')))
        self.assertEqual('ready', self.view(value)[0])

    def test_failed_keeps_the_error(self):
        value = record(codex=dict(status='failed', error='Không có công cụ'))
        value['status'] = 'failed'
        self.assertEqual(('failed', 'Codex: Không có công cụ'), self.view(value))


if __name__ == '__main__':
    unittest.main()
