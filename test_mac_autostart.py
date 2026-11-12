"""Mac native identity and known-unlocked console are preconditions, not guesses."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

import traodoi_mac_autostart as mac


class MacStartIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / 'CODE' / 'project'
        self.project.mkdir(parents=True)
        self.data = self.root / 'claude-code-sessions'
        self.row = dict(sessionId='local_11111111-2222-3333-4444-555555555555',
            cliSessionId='parent-cli', title='Phiên chính', cwd=str(self.project),
            originCwd=str(self.project), worktreePath=None, isArchived=False)
        self.write('one', self.row)

    def write(self, name, row):
        path = self.data / 'account' / 'org' / ('local_'+name+'.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(row, ensure_ascii=False))
        return path

    def context(self):
        return mac.parent_context('parent-cli', str(self.project), data_root=self.data)

    def test_exact_normal_project_parent_has_native_id_and_unique_group(self):
        self.assertEqual(dict(title='Phiên chính', local_id='local_11111111-2222-3333-4444-555555555555',
                              group='project'), self.context())

    def test_worktree_foreign_cwd_and_archived_parent_are_not_eligible(self):
        for change in (dict(cwd=str(self.root)), dict(worktreePath=str(self.project/'.claude/worktrees/x')),
                dict(originCwd=str(self.root)), dict(isArchived=True), dict(sessionId='not-native')):
            with self.subTest(change=change):
                self.write('one', dict(self.row, **change))
                self.assertIsNone(self.context())

    def test_ambiguous_sid_or_title_never_identifies_a_parent(self):
        for change in (dict(title='Other'), dict(cliSessionId='other-cli')):
            path = self.write('two', dict(self.row, **change))
            with self.subTest(change=change):
                self.assertIsNone(self.context())
            path.unlink()

    def test_a_group_leaf_collision_disables_group_navigation(self):
        self.write('two', dict(self.row, cliSessionId='other', title='Other',
            cwd=str(self.root/'other/project'), originCwd=str(self.root/'other/project')))
        value = self.context()
        self.assertIsNotNone(value)
        self.assertIsNone(value['group'])

    def test_unreadable_record_does_not_make_a_false_unique_match(self):
        self.write('bad', {}).write_text('{incomplete')
        self.assertIsNone(self.context())


class MacConsoleGuardTests(unittest.TestCase):
    def test_a_card_without_start_cannot_borrow_another_cards_start(self):
        title = 'Requested card'
        target = dict(role='AXGroup',children=[button(title,'target'),
            button('Dismiss suggestion '+title,'dismiss'),button('Options','options'),
            button('Do it here','here')])
        other = dict(role='AXGroup',children=[button('Other card','other'),
            button('Dismiss suggestion Other card','dismiss-other'),
            button('Options','options-other'),button('Do it here','here-other'),
            button('Start','start-other')])
        view = dict(role='AXWebArea',children=[dict(role='AXGroup',
            name='2 suggested tasks',children=[target,other])])
        self.assertEqual([],mac._cards(view,title,CardUI()))
        other['children'] = [button('Unrelated action','other'),button('Start','start-other')]
        self.assertEqual([],mac._cards(view,title,CardUI()))
        other['children'] = [button('Start','start-other')]
        self.assertEqual([],mac._cards(view,title,CardUI()))

    def test_sidebar_menu_can_be_in_the_observed_mac_sibling_group(self):
        row = button('Probe parent','parent')
        menu = dict(role='AXGroup',children=[dict(role='AXPopUpButton',
            name='More options for Probe parent',ref='menu',children=[])])
        root = dict(role='AXWebArea',children=[dict(role='AXGroup',children=[row,menu])])
        self.assertIs(row, mac._row(root,'Probe parent'))

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS native frameworks')
    def test_native_backend_can_query_trust_without_requesting_permission(self):
        self.assertTrue(hasattr(mac, '_Api'), 'Native AX backend is required')
        with mac._Api() as api:
            self.assertIs(type(api.trusted()), bool)

    def test_helper_uses_detached_stdio_and_never_exports_inbox_secrets(self):
        self.assertTrue(hasattr(mac, 'run_helper'), 'Native helper transport is required')
        seen = []
        def child(command, **kwargs):
            seen.append((command, kwargs))
            return type('Result', (), {'returncode': 0, 'stdout': b'{"status":"manual","reason":"fixture"}'})()
        with patch.dict(os.environ, {'CLAUDE_CODE_MESSAGING_TOKEN': 'private',
                'CLAUDE_CODE_MESSAGING_SOCKET': '/private/inbox'}):
            self.assertEqual('manual', mac.run_helper({'mode': 'open'}, runner=child)['status'])
        command, options = seen[0]
        self.assertEqual('--helper', command[-1])
        self.assertNotIn('CLAUDE_CODE_MESSAGING_TOKEN', options['env'])
        self.assertNotIn('CLAUDE_CODE_MESSAGING_SOCKET', options['env'])
        self.assertIsNotNone(options['stdin'])

    def test_only_one_explicitly_unlocked_current_console_is_eligible(self):
        good = {'IOConsoleLocked': False, 'IOConsoleUsers': [{
            'kCGSSessionUserIDKey': 501, 'kCGSSessionOnConsoleKey': True,
            'kCGSessionLoginDoneKey': True}]}
        self.assertTrue(mac.console_unlocked(good, 501))
        bad = []
        for key, value in (('IOConsoleLocked', True), ('IOConsoleLocked', None),
                           ('IOConsoleLocked', 0), ('IOConsoleUsers', [])):
            row = copy.deepcopy(good)
            row[key] = value
            bad.append(row)
        for key in good['IOConsoleUsers'][0]:
            row = copy.deepcopy(good)
            row['IOConsoleUsers'][0].pop(key)
            bad.append(row)
        duplicate = copy.deepcopy(good)
        duplicate['IOConsoleUsers'] *= 2
        bad.append(duplicate)
        for row in bad:
            with self.subTest(row=row):
                self.assertFalse(mac.console_unlocked(row, 501))
        self.assertFalse(mac.console_unlocked(good, 502))


def button(name, ref, **fields):
    return dict(role='AXButton', name=name, ref=ref, enabled=True, children=[], **fields)


class CardUI:
    """Isolated external UI boundary; native AX availability is a separate check."""
    parent_id = 'local_11111111-2222-3333-4444-555555555555'
    other_id = 'local_aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
    title = 'TraoDoi phiên mới · aaaaaaaa'

    def __init__(self):
        self.view, self.started = self.parent_id, 0
        self.focused, self.foreground = 'owner-field', 'owner-app'
        self.drafts = {self.parent_id: '', self.other_id: 'Bản nháp riêng chưa gửi'}
        self.duplicate = self.modal = self.fail_press = False
        self.trusted_value = True
        self.on_snapshot = self.on_start = None

    def trusted(self): return self.trusted_value
    def front_blocked(self): return False
    def focus(self): return self.focused
    def front(self): return self.foreground
    def same(self, a, b): return a == b
    def restore_focus(self, ref): self.focused = ref
    def restore_front(self, ref): self.foreground = ref
    def value(self, ref): return self.drafts[self.view] if ref == 'prompt' else None

    def snapshot(self):
        if self.on_snapshot:
            callback, self.on_snapshot = self.on_snapshot, None
            callback()
        rows = [button('Phiên chính', 'row-parent'), button('More options for Phiên chính', 'menu-parent'),
                button('Other', 'row-other'), button('More options for Other', 'menu-other')]
        cards = []
        if self.view == self.parent_id:
            for index in range(2 if self.duplicate else 1):
                cards.append(dict(role='AXGroup', name='1 suggested tasks', ref='card'+str(index), children=[
                    button(self.title, 'title'+str(index)),
                    button('Dismiss suggestion '+self.title, 'dismiss'+str(index)),
                    button('Options', 'options'+str(index)), button('Do it here', 'here'+str(index)),
                    button('Started' if self.started else 'Start', 'start'+str(index))]))
        name = 'Phiên chính' if self.view == self.parent_id else 'Other'
        view = dict(role='AXWebArea', name=name+' - Claude Code',
            url='https://claude.ai/epitaxy/'+self.view, ref='view', children=[
                dict(role='AXGroup', name='Sidebar', children=rows), *cards,
                dict(role='AXTextArea', name='Prompt', ref='prompt', children=[])])
        if self.modal:
            view['children'].append(dict(role='AXSheet', name='Trust workspace', ref='security', children=[]))
        return dict(role='AXApplication', children=[dict(role='AXWindow', subrole='AXStandardWindow',
            minimized=False, ref='window', children=[view])])

    def press(self, ref):
        if ref.startswith('start'):
            if self.fail_press:
                raise OSError('PRIVATE_UI_CONTENT')
            self.started += 1
            if self.on_start:
                self.on_start()
        elif ref == 'row-parent':
            self.view = self.parent_id
            self.foreground, self.focused = 'claude-app', 'claude-field'
        elif ref == 'row-other':
            self.view = self.other_id
        else:
            raise AssertionError('Unexpected UI operation: '+str(ref))


class MacStartActionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = self.root / 'app.json'
        self.ready = self.root / 'ready.json'
        self.intent = self.root / 'start-intent.json'
        self.expected = dict(channel='work', claude_session='parent-cli', codex_session='codex', binding_revision=4)
        self.app.write_text(json.dumps(dict(self.expected, pid=os.getppid())))
        self.params = dict(mode='start', card_title=CardUI.title, parent_title='Phiên chính',
            parent_local_id=CardUI.parent_id, parent_group='project', allow_nav=True,
            intent_file=str(self.intent), ready_file=str(self.ready), app_file=str(self.app),
            app_expected=self.expected, controller_pid=os.getppid(), deadline=200,
            request_id='request-one', attempt_id='a'*32, min_idle=120)
        self.ui, self.now, self.idle = CardUI(), 100, 500

    def run_start(self):
        return mac.run(self.params, self.ui, idle=lambda:self.idle, console=lambda:True, clock=lambda:self.now)

    def test_one_guarded_card_press_writes_an_exclusive_durable_intent(self):
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        self.assertEqual(1, self.ui.started)
        intent = json.loads(self.intent.read_text())
        self.assertEqual(('request-one', 'a'*32), (intent['request_id'], intent['attempt_id']))
        self.assertEqual('uncertain', self.run_start()['status'])
        self.assertEqual(1, self.ui.started)

    def test_busy_unknown_permission_modal_and_duplicate_card_never_press(self):
        for case in ('busy', 'unknown_idle', 'permission', 'modal', 'duplicate'):
            self.ui, self.idle = CardUI(), 500
            if case == 'busy': self.idle = 119
            if case == 'unknown_idle': self.idle = None
            if case == 'permission': self.ui.trusted_value = False
            if case == 'modal': self.ui.modal = True
            if case == 'duplicate': self.ui.duplicate = True
            with self.subTest(case=case):
                self.assertIn(self.run_start()['status'], ('busy','manual'))
                self.assertEqual(0, self.ui.started)
                self.assertFalse(self.intent.exists())

    def test_ready_binding_or_deadline_change_during_scan_prevents_intent(self):
        for case in ('ready', 'binding', 'deadline'):
            self.ui, self.now = CardUI(), 100
            self.ready.unlink(missing_ok=True)
            self.app.write_text(json.dumps(dict(self.expected, pid=os.getppid())))
            def change():
                if case == 'ready': self.ready.write_text('{}')
                elif case == 'binding': self.app.write_text(json.dumps(dict(self.expected, binding_revision=5, pid=os.getppid())))
                else: self.now = 201
            self.ui.on_snapshot = change
            with self.subTest(case=case):
                self.assertEqual('manual', self.run_start()['status'])
                self.assertEqual(0, self.ui.started)
                self.assertFalse(self.intent.exists())

    def test_navigation_restores_view_draft_focus_and_foreground_without_typing(self):
        self.ui.view = CardUI.other_id
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        self.assertEqual(CardUI.other_id, self.ui.view)
        self.assertEqual('Bản nháp riêng chưa gửi', self.ui.drafts[CardUI.other_id])
        for field in ('navigated','view_restored','draft_kept','focus_restored','foreground_restored'):
            self.assertIs(True, result[field], field)

    def test_input_after_intent_stops_restoration_and_never_retries(self):
        self.ui.view = CardUI.other_id
        self.ui.on_start = lambda:setattr(self, 'idle', 0)
        result = self.run_start()
        self.assertEqual('uncertain', result['status'])
        self.assertEqual(CardUI.parent_id, self.ui.view)
        self.assertEqual(1, self.ui.started)
        self.assertEqual('uncertain', self.run_start()['status'])
        self.assertEqual(1, self.ui.started)

    def test_action_error_after_intent_has_no_private_error_text_or_retry(self):
        self.ui.fail_press = True
        result = self.run_start()
        self.assertEqual('uncertain', result['status'])
        self.assertTrue(self.intent.exists())
        self.assertNotIn('PRIVATE_UI_CONTENT', json.dumps(result))
        self.ui.fail_press = False
        self.assertEqual('uncertain', self.run_start()['status'])
        self.assertEqual(0, self.ui.started)


if __name__ == '__main__':
    unittest.main()
