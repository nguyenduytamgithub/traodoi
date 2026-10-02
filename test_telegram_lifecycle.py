from unittest.mock import patch
from test_telegram_actions import ControllerFixture, core
from traodoi_bridge import RuntimePaths, session_lock
from traodoi_telegram_api import TelegramError


class Lifecycle(ControllerFixture):
    def test_pairing_change_during_network_poll_does_not_advance_offset(self):
        original = self.api.request
        cfg = self.store.settings()
        def request(method, parameters=None):
            if method == 'getUpdates':
                self.store.write('settings', {**cfg, 'owner_user_id': 10, 'chat_id': 10})
                return [{'update_id': 123, 'message': {'from': {'id': 10, 'is_bot': False},
                    'chat': {'id': 10, 'type': 'private'}, 'text': '/menu'}}]
            return original(method, parameters)
        self.api.request = request
        self.assertFalse(self.controller.poll_once())
        self.assertFalse(self.store.read('poll').get('offset'))
        self.assertEqual([], self.store.records('input-'))

    def test_worker_heartbeat_preserves_network_error_until_successful_poll(self):
        self.assertTrue(hasattr(self.controller, '_heartbeat'), 'Heartbeat must preserve poll state')
        self.api.error = TelegramError('Offline')
        self.controller.poll_once()
        self.controller._heartbeat(now=101)
        self.assertEqual('error', self.store.read('worker-status')['state'])
        self.assertEqual(101, self.store.read('worker-status')['at'])
        self.api.error = None
        self.controller.poll_once()
        self.assertEqual('running', self.store.read('worker-status')['state'])

    def test_malformed_pairing_sender_is_ignored_without_poll_thread_failure(self):
        cfg = self.store.settings()
        self.store.write('settings', {**cfg, 'enabled': False})
        error = None
        try:
            self.controller.handle_update({'update_id': 987, 'message': {'from': None,
                'chat': {'id': 9, 'type': 'private'}, 'text': '/start 123'}}, now=100)
        except Exception as exc:
            error = exc
        self.assertIsNone(error, 'Malformed update must not kill polling')
        self.assertEqual([], self.jobs())

    def test_poll_revoked_token_pauses_without_mutating_history(self):
        before = core._read_events('test')
        self.api.error = TelegramError('Rejected', code=401)
        self.assertFalse(self.controller.poll_once())
        self.assertEqual('paused', self.store.read('worker-status')['state'])
        self.assertEqual(before, core._read_events('test'))
        calls = len(self.api.calls)
        self.controller.poll_once()
        self.assertEqual(calls, len(self.api.calls))

    def test_expired_callback_cannot_write(self):
        self.select()
        self.button('Thảo luận')
        self.text('Scope')
        self.button('Xem trước')
        for name, record in self.store.records('button-'):
            if record['action'] == 'confirm':
                self.store.write(name, {**record, 'expires_at': 99})
        self.button('Xác nhận')
        self.assertEqual([], self.jobs())

    def test_new_bot_same_update_number_receives_fresh_menu(self):
        self.text('/projects')
        before = len(self.store.records('out-'))
        cfg = self.store.settings()
        self.store.write('settings', {**cfg, 'bot_id': 67890})
        from traodoi_telegram import TelegramController
        self.controller = TelegramController(core, self.store, self.api)
        self.index = 0
        self.text('/projects')
        self.assertGreater(len(self.store.records('out-')), before)

    def test_poll_persists_input_before_offset_and_restart_no_duplicate(self):
        self.assertTrue(hasattr(self.controller, 'poll_once'), 'Polling missing')
        self.select()
        update = {'update_id': 100, 'message': {'from': {'id': 9, 'is_bot': False}, 'chat': {'id': 9, 'type': 'private'}, 'text': '/help'}}
        self.api.updates = [update]
        self.controller.poll_once()
        self.assertEqual(update, self.store.read(self.controller._input_name(100))['update'])
        self.assertEqual(101, self.store.read('poll')['offset'])
        before = self.store.records('out-')
        self.controller.poll_once()
        self.assertEqual(before, self.store.records('out-'))
    def test_interrupted_input_is_uncertain_not_reprocessed(self):
        self.select()
        update = {'update_id': 100, 'message': {'from': {'id': 9, 'is_bot': False}, 'chat': {'id': 9, 'type': 'private'}, 'text': 'Do not replay'}}
        self.store.write(self.controller._input_name(100), {'update': update, 'status': 'processing'})
        self.controller.handle_update(update, now=100)
        self.assertEqual('uncertain', self.store.read(self.controller._input_name(100))['status'])
        self.assertEqual([], self.jobs())
    def test_second_worker_cannot_poll(self):
        import traodoi_telegram
        self.assertTrue(hasattr(traodoi_telegram, 'run_worker'), 'Worker missing')
        holder = session_lock(RuntimePaths(self.home), 'telegram-worker')
        self.assertIsNotNone(holder)
        try:
            with patch.object(traodoi_telegram, 'BotAPI', side_effect=AssertionError('Second worker polled')):
                self.assertFalse(traodoi_telegram.run_worker(core, self.home))
        finally:
            holder.close()
