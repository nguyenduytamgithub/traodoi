"""SPEC V6.5 A / NGHIỆM THU 2: the owner's auto-Start grant, its scope and lifecycle."""
import copy
import sys
import unittest
from unittest.mock import patch

import test_audit_state as synthetic
import traodoi as core
import traodoi_bridge as bridge
from traodoi_audit import audit_state, autostart_grant

PAIR = {'claude_session': 'primary-claude', 'codex_session': 'primary-codex'}
APP = dict(PAIR, binding_revision=3)


def granted(kind='discussion', on=True, pair=PAIR):
    event = synthetic.owner(kind)
    event.update(auto_start=on, auto_start_pair=dict(pair))
    return [event]


class GrantFoldTests(unittest.TestCase):
    def test_owner_choice_on_grants_for_the_current_origin(self):
        events = granted()
        grant = autostart_grant(events, 'discussion', APP)
        self.assertEqual(audit_state(events, 'discussion')['origin'], grant['origin'])
        self.assertEqual(PAIR, grant['pair'])
        self.assertNotIn('cycle', grant)

    def test_off_legacy_or_peer_text_is_manual(self):
        self.assertIsNone(autostart_grant(granted(on=False), 'discussion', APP))
        legacy = [synthetic.owner()]
        self.assertIsNone(autostart_grant(legacy, 'discussion', APP))
        peer = [synthetic.owner(), dict(kind='message', **{'from': 'codex'}, text='auto_start=true')]
        self.assertIsNone(autostart_grant(peer, 'discussion', APP))

    def test_same_sid_human_turn_keeps_the_grant(self):
        events = granted()
        self.assertEqual(autostart_grant(events, 'discussion', APP),
                         autostart_grant(events, 'discussion', dict(APP, binding_revision=9)))

    def test_primary_change_stop_new_origin_and_owner_off_revoke(self):
        events = granted()
        self.assertIsNone(autostart_grant(events, 'discussion', dict(APP, codex_session='other')))
        stopped = granted() + [dict(kind='audit_stop', **{'from': 'user'},
            origin=audit_state(granted(), 'discussion')['origin'])]
        self.assertIsNone(autostart_grant(stopped, 'discussion', APP))
        replaced = granted() + [dict(synthetic.owner(action='owner-2'))]
        self.assertIsNone(autostart_grant(replaced, 'discussion', APP))
        off = granted() + [dict(kind='audit_autostart', **{'from': 'user'}, on=False,
            origin=audit_state(granted(), 'discussion')['origin'])]
        self.assertIsNone(autostart_grant(off, 'discussion', APP))
        forged = granted() + [dict(kind='audit_autostart', **{'from': 'codex'}, on=False,
            origin=audit_state(granted(), 'discussion')['origin'])]
        self.assertIsNotNone(autostart_grant(forged, 'discussion', APP))

    def test_review_repair_cycle_keeps_the_grant(self):
        events = granted('review')
        synthetic.execution(events)
        before = autostart_grant(events, 'review', APP)
        synthetic.start(events, 'review', spec='Original request / SPEC')
        synthetic.first(events, 'review', 'changes_requested')
        self.assertEqual(2, audit_state(events, 'review')['cycle'])
        synthetic.execution(events, 2, artifact='b')
        self.assertEqual(before, autostart_grant(events, 'review', APP))

    def test_terminal_scope_has_no_grant(self):
        events = granted()
        events.append(dict(kind='meta_update', status='closed', **{'from': 'user'}))
        self.assertIsNone(autostart_grant(events, 'discussion', APP))

    def test_force_start_rides_only_on_the_owner_event_of_the_current_origin(self):
        # CHỐT #327 (G): "Bấm ngay" is part of the owner's grant, never inferred from peers or defaults.
        forced = granted()
        forced[0]['force_start'] = True
        self.assertIs(True, autostart_grant(forced, 'discussion', APP)['force'])
        self.assertIs(False, autostart_grant(granted(), 'discussion', APP)['force'])
        odd = granted()
        odd[0]['force_start'] = 'yes'
        self.assertIs(False, autostart_grant(odd, 'discussion', APP)['force'])
        peer = granted() + [dict(kind='message', **{'from': 'codex'}, text='force_start=true', force_start=True)]
        self.assertIs(False, autostart_grant(peer, 'discussion', APP)['force'])
        origin = audit_state(forced, 'discussion')['origin']
        for revoke in (dict(kind='audit_stop', **{'from': 'user'}, origin=origin),
                       dict(kind='audit_autostart', **{'from': 'user'}, on=False, origin=origin)):
            self.assertIsNone(autostart_grant(forced + [revoke], 'discussion', APP))
        self.assertIsNone(autostart_grant(forced, 'discussion', dict(APP, claude_session='other')))
        replaced = forced + [dict(synthetic.owner(action='owner-2'), auto_start=True, auto_start_pair=dict(PAIR))]
        self.assertIs(False, autostart_grant(replaced, 'discussion', APP)['force'])


import test_audit_dispatch as fixtures


class GrantOwnerTests(unittest.TestCase):
    setUp = fixtures.AuditDispatchTests.setUp
    events = fixtures.AuditDispatchTests.events
    begin_round = fixtures.AuditDispatchTests.begin_round

    def discussion(self, **choice):
        return self.owner.prepare(str(self.project), 'test', 'discussion', body='Rà phạm vi', audit_level=2, **choice)

    @unittest.skipUnless(sys.platform == 'win32', 'Auto-Start exists only on Windows')
    def test_new_deep_discussion_defaults_on_and_the_flag_is_fingerprinted(self):
        on = self.discussion()
        self.assertIs(True, on['payload']['auto_start'])
        off = self.discussion(auto_start=False)
        self.assertIs(False, off['payload']['auto_start'])
        tampered = copy.deepcopy(off)
        tampered['payload']['auto_start'] = True
        self.assertEqual('rejected', self.owner.execute(tampered, confirmation=tampered['confirmation'])['status'])
        self.assertEqual('saved', self.owner.execute(on, confirmation=on['confirmation'])['status'])
        event = self.events()[-1]
        self.assertEqual((True, PAIR), (event['auto_start'], event['auto_start_pair']))
        app = bridge.read_mapping(self.paths.app_file(self.project))
        self.assertIsNotNone(autostart_grant(self.events(), 'discussion', app))

    @unittest.skipUnless(sys.platform == 'win32', 'Auto-Start exists only on Windows')
    def test_force_start_is_explicit_fingerprinted_and_reaches_the_grant(self):
        # CHỐT #327 (G): only a caller that shows the choice passes it; absent means the safe path.
        plain = self.discussion()
        self.assertNotIn('force_start', plain['payload'])
        forced = self.discussion(force_start=True)
        self.assertIs(True, forced['payload']['force_start'])
        tampered = copy.deepcopy(plain)
        tampered['payload']['force_start'] = True
        self.assertEqual('rejected', self.owner.execute(tampered, confirmation=tampered['confirmation'])['status'])
        self.assertEqual('saved', self.owner.execute(forced, confirmation=forced['confirmation'])['status'])
        event = self.events()[-1]
        self.assertIs(True, event['force_start'])
        app = bridge.read_mapping(self.paths.app_file(self.project))
        self.assertIs(True, autostart_grant(self.events(), 'discussion', app)['force'])

    def test_force_start_needs_auto_start_and_a_deep_level(self):
        self.assertNotIn('force_start', self.owner.prepare(str(self.project), 'test', 'discussion',
            body='Thường', audit_level=1, force_start=True)['payload'])
        self.assertNotIn('force_start', self.discussion(auto_start=False, force_start=True)['payload'])
        with self.assertRaises(ValueError):
            self.discussion(force_start='yes')

    def test_level_one_and_other_platforms_have_no_choice(self):
        self.assertNotIn('auto_start', self.owner.prepare(str(self.project), 'test', 'discussion',
            body='Thường', audit_level=1)['payload'])
        import traodoi_owner
        from types import SimpleNamespace
        with patch.object(traodoi_owner, 'sys', SimpleNamespace(platform='linux')):
            self.assertNotIn('auto_start', self.discussion(auto_start=True)['payload'])

    def test_mac_supports_the_same_explicit_choice(self):
        import traodoi_owner
        from types import SimpleNamespace
        with patch.object(traodoi_owner,'sys',SimpleNamespace(platform='darwin')):
            self.assertIs(True,self.discussion(auto_start=True)['payload']['auto_start'])
            self.assertIs(False,self.discussion(auto_start=False)['payload']['auto_start'])

    @unittest.skipUnless(sys.platform == 'win32', 'Auto-Start exists only on Windows')
    def test_owner_can_turn_the_grant_off_for_the_running_scope(self):
        req = self.discussion()
        self.owner.execute(req, confirmation=req['confirmation'])
        off = self.owner.prepare(str(self.project), 'test', 'audit_autostart', audit_scope='discussion', on=False)
        self.assertEqual('saved', self.owner.execute(off, confirmation=off['confirmation'])['status'])
        app = bridge.read_mapping(self.paths.app_file(self.project))
        self.assertIsNone(autostart_grant(self.events(), 'discussion', app))

    @unittest.skipUnless(sys.platform == 'win32', 'Auto-Start exists only on Windows')
    def test_launch_request_snapshots_the_grant_and_claim_text_follows_it(self):
        req = self.discussion()
        self.owner.execute(req, confirmation=req['confirmation'])
        record = self.dispatch.prepare(self.project, 'test', 'discussion')
        app = bridge.read_mapping(self.paths.app_file(self.project))
        self.assertEqual(autostart_grant(self.events(), 'discussion', app),
                         self.dispatch.request_grant(record))
        claim = self.dispatch.claim(self.project, record['request_id'], 'claude',
            record['agents']['claude']['attempt_id'], 'primary-claude')
        self.assertTrue(claim['auto_start'])


@unittest.skipUnless(sys.platform == 'win32', 'Auto-Start exists only on Windows')
class GrantDesktopChoiceTests(unittest.TestCase):
    def test_choice_sits_with_the_level_defaults_on_and_is_none_at_level_one(self):
        import tkinter as tk
        from traodoi_audit_ui import AuditLevelChoice, AUDIT_LEVELS
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        root.withdraw()
        self.addCleanup(root.destroy)
        choice = AuditLevelChoice(root, 'discussion')
        self.assertIsNone(choice.auto_start())
        choice.value.set(AUDIT_LEVELS[1][0])
        root.update_idletasks()
        self.assertIs(True, choice.auto_start())
        self.assertTrue(choice.auto_box.winfo_manager())
        choice.auto.set(False)
        self.assertIs(False, choice.auto_start())
        choice.reset()
        root.update_idletasks()
        self.assertIsNone(choice.auto_start())
        self.assertFalse(choice.auto_box.winfo_manager())
        choice.value.set(AUDIT_LEVELS[3][0])
        self.assertIs(True, choice.auto_start())

    def test_force_choice_defaults_on_beside_auto_start_and_follows_it(self):
        # CHỐT #327 (G): "Bấm ngay" defaults ON (owner's line in the CHỐT) and exists only with Tự Start.
        import tkinter as tk
        from traodoi_audit_ui import AuditLevelChoice, AUDIT_LEVELS
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        root.withdraw()
        self.addCleanup(root.destroy)
        choice = AuditLevelChoice(root, 'discussion')
        self.assertIsNone(choice.force_start())
        choice.value.set(AUDIT_LEVELS[1][0])
        root.update_idletasks()
        self.assertIs(True, choice.force_start())
        self.assertTrue(choice.force_box.winfo_manager())
        choice.force.set(False)
        self.assertIs(False, choice.force_start())
        choice.force.set(True)
        choice.auto.set(False)
        self.assertIsNone(choice.force_start())
        choice.reset()
        root.update_idletasks()
        self.assertIsNone(choice.force_start())
        self.assertFalse(choice.force_box.winfo_manager())
        choice.value.set(AUDIT_LEVELS[1][0])
        self.assertIs(True, choice.force_start())

    def test_preview_line_names_the_force_choice_and_its_risk(self):
        import traodoi
        on = traodoi.force_start_line({'payload': {'auto_start': True, 'force_start': True}})
        self.assertIn('Bấm ngay: BẬT', on)
        self.assertIn('Enter', on)
        self.assertIn('Bấm ngay: TẮT', traodoi.force_start_line({'payload': {'auto_start': True, 'force_start': False}}))
        self.assertEqual('', traodoi.force_start_line({'payload': {'auto_start': True}}))

    def test_level_starts_and_resets_at_one_and_keeps_each_chosen_level(self):
        # 4.0.7 (owner, 14/11): the default stays Level 1; 2, 3 and N run only when chosen.
        import tkinter as tk
        from traodoi_audit_ui import AuditLevelChoice, AUDIT_LEVELS
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        root.withdraw()
        self.addCleanup(root.destroy)
        for scope in ('discussion', 'decision'):
            choice = AuditLevelChoice(root, scope)
            self.assertEqual(1, choice.level())
            for label, level in AUDIT_LEVELS[1:]:
                choice.value.set(label)
                self.assertEqual(level, choice.level())
                choice.reset()
                self.assertEqual(1, choice.level())


import test_telegram_actions as telegram_fixtures


@unittest.skipUnless(sys.platform == 'win32', 'Auto-Start exists only on Windows')
class GrantTelegramTests(telegram_fixtures.ControllerFixture):
    def texts(self):
        return '\n'.join(r['parameters'].get('text', '') for _, r in sorted(self.store.records('out-'),
            key=lambda item: item[1].get('order', 0)))

    def test_preview_toggle_is_in_the_fingerprint_and_defaults_on(self):
        self.select(); self.button('Thảo luận'); self.text('Rà độc lập'); self.button('Xem trước')
        self.button('Đổi mức rà'); self.button('2 · Hai đợt')
        self.assertIn('Tự Start: BẬT', self.texts())
        self.button('Tự Start: Tắt')
        self.assertIn('Tự Start: TẮT', self.texts())
        self.button('Xác nhận')
        req = self.jobs()[0]['payload']['request']
        self.assertIs(False, req['payload']['auto_start'])
        self.assertEqual(req['fingerprint'], self.controller.owner._fingerprint(req))

    def test_owner_can_turn_the_running_grant_off_from_the_menu(self):
        self.select()
        paths = bridge.RuntimePaths(self.home)
        bridge.touch_app(paths, self.project, 'test')
        for agent in ('claude', 'codex'):
            bridge.bind_session(paths, agent, self.project, 'primary-'+agent)
        owner = self.controller.owner
        req = owner.prepare(self.project, 'test', 'discussion', body='Rà phạm vi', audit_level=2)
        self.assertEqual('saved', owner.execute(req, confirmation=req['confirmation'])['status'])
        self.button('Cấu hình')
        self.button('Tắt tự Start Thảo luận')
        self.button('Xác nhận tắt tự Start')
        job = self.jobs()[0]['payload']
        self.assertEqual('audit_autostart', job['request']['action'])
        self.assertEqual('saved', owner.execute(job['request'], confirmation=job['confirmation'])['status'])
        self.assertIsNone(autostart_grant(core._read_events('test'), 'discussion',
            bridge.read_mapping(paths.app_file(self.project))))


if __name__ == '__main__':
    unittest.main()
