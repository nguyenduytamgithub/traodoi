"""Owner previews reserve Desktop launch without publishing work or changing receivers."""
import argparse
from contextlib import redirect_stdout
import copy
import io
from pathlib import Path
import tempfile
import unittest

import traodoi as core
from traodoi_bridge import RuntimePaths, bind_session, read_mapping, touch_app, write_mapping_atomic
from traodoi_launch import LaunchManager
from traodoi_owner import OwnerActions


class OwnerLaunchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name) / 'dự án thử'
        self.project.mkdir()
        previous = core.BUS
        self.addCleanup(core._set_bus, previous)
        core._set_bus(Path(self.temp.name) / 'bus')
        self.enterContext(redirect_stdout(io.StringIO()))
        core.cmd_new(argparse.Namespace(title='Việc cũ', sender='user', id='old-work',
            decider=None, max_rounds=None, debate=False, text='Bản cũ', file=None,
            project=str(self.project), from_gui=True, discussion=False))
        self.paths = RuntimePaths(Path(core.BUS))
        touch_app(self.paths, self.project, 'old-work')
        bind_session(self.paths, 'claude', self.project, 'old-claude')
        bind_session(self.paths, 'codex', self.project, 'old-codex')
        self.owner = OwnerActions(core)
        self.manager = LaunchManager(self.paths)

    def prepare(self, mode='both'):
        return self.owner.prepare(str(self.project), None, 'new', body='Bản nháp mới',
                                  launch_mode=mode)

    def execute(self, req):
        return self.owner.execute(req, confirmation=req['confirmation'])

    def snapshot(self):
        return (self.paths.app_file(self.project).read_bytes(),
                self.paths.bindings_file.read_bytes(),
                {p.name: p.read_bytes() for p in Path(core.THREADS).glob('*.jsonl')})

    def test_default_current_keeps_existing_publication_behavior(self):
        req = self.owner.prepare(str(self.project), None, 'new', body='Dùng phiên hiện tại')
        result = self.execute(req)
        self.assertEqual('saved', result['status'])
        self.assertFalse(self.manager.read(self.project))
        app = read_mapping(self.paths.app_file(self.project))
        self.assertEqual(('old-claude', 'old-codex'),
                         (app['claude_session'], app['codex_session']))

    def test_selected_agents_stage_once_and_preserve_work_and_bindings(self):
        req = self.prepare()
        before = self.snapshot()
        first = self.execute(req)
        self.assertEqual('preparing', first['status'])
        reservation = self.manager.read(self.project)
        self.assertEqual({'claude', 'codex'}, set(reservation['agents']))
        self.assertEqual(req['thread'], reservation['work_id'])
        self.assertEqual(req['fingerprint'], reservation['owner_action_hash'])
        self.assertEqual(before, self.snapshot())
        self.assertEqual(first, self.execute(req))
        self.assertEqual(reservation, self.manager.read(self.project))
        stored = read_mapping(Path(first['action_file']))
        self.assertEqual(req, stored['request'])

    def test_confirmation_precedes_reservation(self):
        req = self.prepare('claude')
        self.assertEqual('needs_confirmation', self.owner.execute(req)['status'])
        self.assertFalse(self.manager.read(self.project))

    def test_mode_is_part_of_frozen_fingerprint(self):
        req = self.prepare('claude')
        changed = copy.deepcopy(req)
        changed['payload']['launch_mode'] = 'codex'
        self.assertEqual('rejected', self.execute(changed)['status'])
        self.assertFalse(self.manager.read(self.project))

    def test_changed_receiver_after_preview_rejects_before_reserving(self):
        req = self.prepare('codex')
        bind_session(self.paths, 'codex', self.project, 'a-new-human-window')
        before = self.snapshot()
        self.assertEqual('rejected', self.execute(req)['status'])
        self.assertFalse(self.manager.read(self.project))
        self.assertEqual(before, self.snapshot())

    def test_all_ready_is_not_a_saved_work_receipt_before_publication(self):
        req = self.prepare('codex')
        self.execute(req)
        reservation = self.manager.read(self.project)
        self.manager.ready(self.project, req['action_id'], 'codex', 'new-codex',
            reservation['agents']['codex']['attempt_id'], work_id=req['thread'],
            binding_revision=reservation['binding_revision'])
        before = self.snapshot()
        # Construct a new adapter to model app restart; no in-memory state needed.
        self.owner = OwnerActions(core)
        result = self.execute(req)
        self.assertEqual('ready', result['status'])
        self.assertEqual(before, self.snapshot())

    def test_launch_choice_rejected_for_chat_or_unknown_mode(self):
        with self.assertRaises(ValueError):
            self.owner.prepare(str(self.project), 'old-work', 'chat', body='Tin', launch_mode='both')
        with self.assertRaises(ValueError):
            self.prepare('terminal')

    def test_empty_saved_preview_is_not_silently_reconstructed_after_restart(self):
        req = self.prepare()
        staged = self.execute(req)
        action_file = Path(staged['action_file'])
        action_file.write_bytes(b'')
        before = self.snapshot()
        self.owner = OwnerActions(core)
        self.assertEqual('rejected', self.execute(req)['status'])
        self.assertEqual(b'', action_file.read_bytes())
        self.assertEqual(before, self.snapshot())

    def test_expired_preparation_cannot_be_shown_as_still_preparing(self):
        req = self.prepare('claude')
        self.execute(req)
        record = self.manager.read(self.project)
        record['deadline'] = record['created_at'] - 1
        write_mapping_atomic(self.manager.request_file(self.project, req['action_id']), record)
        before = self.snapshot()
        self.assertEqual('rejected', self.execute(req)['status'])
        self.assertEqual(before, self.snapshot())

    def test_damaged_reservation_is_rejected_without_an_uncaught_adapter_error(self):
        req=self.prepare()
        self.execute(req)
        write_mapping_atomic(self.manager.request_file(self.project,req['action_id']),{'version':1})
        before=self.snapshot()
        self.assertEqual('rejected',self.execute(req)['status'])
        self.assertEqual(before,self.snapshot())


if __name__ == '__main__':
    unittest.main()
