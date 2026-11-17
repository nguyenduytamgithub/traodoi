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

    def test_a_parent_row_awaiting_input_is_still_the_parent(self):
        # CHỐT #327 Mac runtime 14/11 15:27 (Claude 5.11492.5): a parent whose turn ended with a next-step box
        # shows "<title> Awaiting input" in the sidebar; that is a status word, its menu names the bare title.
        row = button('Probe parent Awaiting input', 'parent')
        menu = dict(role='AXGroup', children=[dict(role='AXPopUpButton',
            name='More options for Probe parent', ref='menu', children=[])])
        root = dict(role='AXWebArea', children=[dict(role='AXGroup', children=[row, menu])])
        self.assertIs(row, mac._row(root, 'Probe parent'))
        other = dict(role='AXGroup', children=[button('Probe parent Awaiting input', 'other'),
            dict(role='AXPopUpButton', name='More options for Probe parent Awaiting input', ref='m2', children=[])])
        root = dict(role='AXWebArea', children=[other])
        self.assertIsNone(mac._row(root, 'Probe parent'))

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
        # Claude 5.11492 layout: content inside "Primary pane"/"Secondary pane" groups whose header
        # is "<title>, rename session". split: the parent chat sits in the Secondary pane while the
        # Primary pane shows another chat. hidden: steps (scroll or Load later) before the card renders.
        self.panes = self.split = False
        self.hidden, self.scrolled, self.later_presses = 0, [], 0
        # Measured 14/11 18:50 (5.11492.5): a parent pane left above its end shows a "Scroll to bottom" button;
        # after it come the session side panel (Environment, Context, Changes) and the Prompt, so the last
        # element before the Prompt is not a message and scrolling it into view never reaches the new card.
        self.away = False
        self.blocked = False
        # Electron's web AX opt-in (AXManualAccessibility). Measured 14/11 15:04 on 5.11492.5: with the flag
        # False the view is readable but no web button offers AXPress; ~2.5 s after True all of them do.
        self.manual, self.manual_settable, self.press_delay = True, True, 0
        self.manual_writes = []
        self.presses_without_flag = False  # another assistive client already gave the web buttons AXPress
        self.unreadable_without_flag = False  # a build whose web view is not in the AX tree until the opt-in
        self.log = []
        # CHỐT #360 (2): the native lookup (prepare) and the action are separate calls, as in the real _Api.
        self.prepared, self.on_prepare = [], None

    def web_accessibility(self): return self.manual

    def set_web_accessibility(self, value):
        self.manual_writes.append(value)
        if not self.manual_settable:
            return False
        self.manual = value
        return True

    def pressable(self, root):
        if self.presses_without_flag:
            return True
        if self.manual is not True:
            return False
        if self.press_delay:
            self.press_delay -= 1
            return False
        return True

    def trusted(self): return self.trusted_value
    def front_blocked(self): return self.blocked
    def focus(self): return self.focused
    def front(self): return self.foreground
    def same(self, a, b): return a == b
    def claude_owned(self, token): return token in ('claude-app', 'claude-field')  # Claude's own front app / focus
    def restore_focus(self, ref): self.focused = ref
    def restore_front(self, ref): self.foreground = ref
    def activate(self): self.foreground = 'claude-app'
    def prepare_focus(self, ref): return lambda: self.restore_focus(ref)
    def prepare_front(self, ref): return lambda: self.restore_front(ref)
    def prepare_activate(self): return self.activate
    def value(self, ref): return self.drafts[self.view] if ref == 'prompt' else None

    def prepare(self, ref, action='AXPress'):
        """The lookup that can wait; the call it gives back is the action alone."""
        self.prepared.append((action, ref))
        if self.on_prepare:
            self.on_prepare(action, ref)
        return (lambda: self.press(ref)) if action == 'AXPress' else (lambda: self.scroll_to_visible(ref))

    def parent_pane(self):
        if self.split:
            return 's'
        return ('p' if self.panes else '') if self.view == self.parent_id else None

    def cards(self, pane):
        if self.away:
            return [button('Older message', 'msg'+pane), button('Changes', 'panel'+pane),
                    button('Scroll to bottom', 'tobottom'+pane)]
        if self.hidden:
            return [button('Older message', 'msg'+pane), button('Load later messages', 'later'+pane)]
        cards = []
        for index in range(2 if self.duplicate else 1):
            key = pane+str(index)
            cards.append(dict(role='AXGroup', name='1 suggested tasks', ref='card'+key, children=[
                button(self.title, 'title'+key),
                button('Dismiss suggestion '+self.title, 'dismiss'+key),
                button('Options', 'options'+key), button('Do it here', 'here'+key),
                button('Started' if self.started else 'Start', 'start'+key)]))
        return cards

    def snapshot(self):
        if self.on_snapshot:
            callback, self.on_snapshot = self.on_snapshot, None
            callback()
        rows = [button('Phiên chính', 'row-parent'), button('More options for Phiên chính', 'menu-parent'),
                button('Other', 'row-other'), button('More options for Other', 'menu-other')]
        name = 'Phiên chính' if self.view == self.parent_id else 'Other'
        prompt = dict(role='AXTextArea', name='Prompt', ref='prompt', children=[])
        if not (self.panes or self.split):
            content = [*(self.cards('') if self.view == self.parent_id else []), prompt]
        else:
            shown = self.cards('p') if self.view == self.parent_id else [button('Other message', 'msgp')]
            content = [dict(role='AXGroup', name='Primary pane', ref='pane-p', children=[
                button(name+', rename session', 'header-p'), *shown, prompt])]
            if self.split:
                content.append(dict(role='AXGroup', name='Secondary pane', ref='pane-s', children=[
                    button('Phiên chính, rename session', 'header-s'), *self.cards('s'),
                    dict(role='AXTextArea', name='Prompt', ref='prompt-s', children=[])]))
        view = dict(role='AXWebArea', name=name+' - Claude Code',
            url='https://claude.ai/epitaxy/'+self.view, ref='view', children=[
                dict(role='AXGroup', name='Sidebar', children=rows), *content])
        if self.unreadable_without_flag and self.manual is not True:
            view = dict(role='AXGroup', name='', ref='web-hidden', children=[])
        if self.modal:
            view['children'].append(dict(role='AXSheet', name='Trust workspace', ref='security', children=[]))
        return dict(role='AXApplication', children=[dict(role='AXWindow', subrole='AXStandardWindow',
            minimized=False, ref='window', children=[view])])

    def scroll_to_visible(self, ref):
        self.scrolled.append(ref)
        pane = self.parent_pane()
        if pane is None or ref not in ('msg'+pane, 'later'+pane):
            raise AssertionError('Scrolled outside the parent pane: '+str(ref))
        if self.hidden:
            self.hidden -= 1

    def press(self, ref):
        self.log.append('press:' + str(ref))
        if self.manual is not True and not self.presses_without_flag:
            raise ValueError('AXPress unavailable')  # as the real _Api.press without the opt-in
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
        elif ref.startswith('later') and ref == 'later'+str(self.parent_pane()):
            self.later_presses += 1
            if self.hidden:
                self.hidden -= 1
        elif ref == 'tobottom'+str(self.parent_pane()):
            self.away = False
        else:
            raise AssertionError('Unexpected UI operation: '+str(ref))


@unittest.skipUnless(sys.platform == 'darwin',
                     'Mac controller liveness uses POSIX kill(pid, 0), unsafe on Windows')
class _MacStartBase(unittest.TestCase):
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
        return mac.run(self.params, self.ui, idle=lambda:self.idle, console=lambda:True, clock=lambda:self.now,
                       sleep=lambda seconds: None)


class MacStartActionTests(_MacStartBase):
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
        self.assertEqual(['press:row-parent', 'press:start0', 'press:row-other'], self.ui.log)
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


class MacPaneTests(_MacStartBase):
    """CHỐT #327 W2/W3 on Mac: the card is read only inside the parent chat's own pane."""

    def test_singular_suggested_task_group_is_a_card_group(self):
        # W3: one card shows as "1 suggested task". The flat-sibling reader must accept it too.
        title = 'Requested card'
        group = dict(role='AXGroup', name='1 suggested task', children=[
            dict(role='AXStaticText', name='New session', children=[]), button(title, 'title'),
            button('Dismiss suggestion '+title, 'dismiss'), button('Options', 'options'),
            button('Do it here', 'here'), button('Start', 'start'), button('Hide', 'hide')])
        view = dict(role='AXWebArea', children=[group])
        self.assertEqual(['start'], [node['ref'] for node in mac._cards(view, title, CardUI())])
        group['name'] = '1 suggested tasks'
        self.assertEqual(['start'], [node['ref'] for node in mac._cards(view, title, CardUI())])
        group['name'] = 'suggested task'
        self.assertEqual([], mac._cards(view, title, CardUI()))

    def test_card_in_the_split_secondary_pane_is_pressed_without_navigation(self):
        self.ui.split, self.ui.view = True, CardUI.other_id
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        self.assertEqual(1, self.ui.started)
        self.assertEqual(CardUI.other_id, self.ui.view)
        self.assertIs(False, result['navigated'])

    def test_card_below_the_loaded_messages_is_found_by_scrolling_the_parent_pane_only(self):
        self.ui.panes, self.ui.hidden = True, 1
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        self.assertEqual(['laterp'], self.ui.scrolled)
        self.assertEqual(0, self.ui.later_presses)
        self.assertIs(True, result['scrolled'])

    def test_load_later_is_pressed_at_most_three_times_in_the_parent_pane(self):
        self.ui.split, self.ui.view, self.ui.hidden = True, CardUI.other_id, 3
        self.assertEqual('invoked', self.run_start()['status'])
        self.assertEqual(1, self.ui.later_presses)
        self.ui = CardUI()
        self.intent.unlink()
        self.ui.split, self.ui.view, self.ui.hidden = True, CardUI.other_id, 50
        result = self.run_start()
        self.assertEqual(('manual', 'card_not_visible'), (result['status'], result['reason']))
        self.assertEqual(3, self.ui.later_presses)
        self.assertEqual(0, self.ui.started)
        self.assertIs(False, result['navigated'])  # the parent is shown: never take the owner's pane
        self.assertFalse(self.intent.exists())

    def test_a_pane_left_above_its_end_is_brought_down_with_its_scroll_to_bottom_button(self):
        # Runtime r3don2 (14/11 18:41, 6d34314): card_not_visible although the card was below the end.
        for panes in (False, True):
            self.ui = CardUI()
            self.intent.unlink(missing_ok=True)
            self.ui.panes, self.ui.away = panes, True
            with self.subTest(panes=panes):
                result = self.run_start()
                self.assertEqual('invoked', result['status'])
                self.assertEqual(1, self.ui.started)
                self.assertIn('press:tobottom' + ('p' if panes else ''), self.ui.log)
                self.assertEqual([], self.ui.scrolled)  # never scrolls panel elements
                self.assertIs(True, result['scrolled'])

    def test_ready_before_the_scroll_to_bottom_press_stops_it(self):
        self.ui.away = True
        self.ui.on_snapshot = lambda: self.ready.write_text('{}')
        result = self.run_start()
        self.assertEqual(('manual', 'ready_arrived'), (result['status'], result['reason']))
        self.assertNotIn('press:tobottom', self.ui.log)
        self.assertEqual(0, self.ui.started)

    def test_a_pane_header_alone_never_proves_the_main_view_parent(self):
        # Pane layout without a URL match: the Primary pane is the parent only when the view is.
        self.ui.panes, self.ui.view = True, CardUI.other_id
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        self.assertIs(True, result['navigated'])
        self.assertEqual(CardUI.other_id, self.ui.view)


class MacWebAccessibilityTests(_MacStartBase):
    """CHỐT #327 M3: opt in only when AXPress is missing, for one action, then put the flag back."""

    def test_missing_press_actions_are_opted_in_for_one_action_then_restored(self):
        self.ui.manual, self.ui.press_delay = False, 2
        self.ui.view = CardUI.other_id  # navigation needs AXPress too
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        self.assertEqual(1, self.ui.started)
        self.assertEqual(('enabled', True), (result['web_ax'], result['web_ax_restored']))
        self.assertEqual([True, False], self.ui.manual_writes)
        self.assertIs(False, self.ui.manual)
        self.assertEqual(CardUI.other_id, self.ui.view)

    def test_an_existing_opt_in_is_kept_and_never_turned_off(self):
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        # Codex 16:37 #2: the flag is already on and AXPress is there, so nothing is needed or written.
        self.assertEqual(('not_needed', None), (result['web_ax'], result['web_ax_restored']))
        self.assertEqual([], self.ui.manual_writes)
        self.assertIs(True, self.ui.manual)

    def test_press_actions_that_never_appear_leave_no_intent_and_restore_the_flag(self):
        for case in ('refused', 'never_ready'):
            self.ui = CardUI()
            self.intent.unlink(missing_ok=True)
            self.ui.manual = False
            if case == 'refused':
                self.ui.manual_settable = False
            else:
                self.ui.press_delay = 10**6
            with self.subTest(case=case):
                result = self.run_start()
                self.assertEqual(('manual', 'press_unavailable'), (result['status'], result['reason']))
                self.assertEqual(0, self.ui.started)
                self.assertFalse(self.intent.exists())
                self.assertIs(False, self.ui.manual)

    def test_open_mode_also_opts_in_and_restores(self):
        self.ui.manual, self.ui.view = False, CardUI.other_id
        params = dict(mode='open', parent_title='Phiên chính', parent_local_id=CardUI.parent_id,
                      parent_group='project', intent_file='')
        result = mac.run(params, self.ui, idle=lambda: 0, console=lambda: True, clock=lambda: self.now,
                         sleep=lambda seconds: None)
        self.assertEqual('opened', result['status'])
        self.assertEqual(('enabled', True), (result['web_ax'], result['web_ax_restored']))
        self.assertIs(False, self.ui.manual)


class MacReviewFixTests(_MacStartBase):
    """CHỐT #327, Codex pre-install review 16:37: waits first, fences and the exact card right before acting;
    the web AX opt-in only when needed and known; restore only what the helper itself left."""

    def setUp(self):
        super().setUp()
        self.params.update(force=True, quiet=1.5, budget_until=150)
        self.idle, self.on_sleep = 30, None

    def run_logged(self):
        real = mac.read_mapping
        def idle():
            self.ui.log.append('idle'); return self.idle
        def console():
            self.ui.log.append('console'); return True
        def sleep(seconds):
            self.ui.log.append('sleep'); self.now += seconds
            if self.on_sleep:
                self.on_sleep()
        def read(path):
            self.ui.log.append('fence'); return real(path)
        with patch.object(mac, 'read_mapping', read):
            return mac.run(self.params, self.ui, idle=idle, console=console, clock=lambda: self.now, sleep=sleep)

    def test_nothing_waits_or_rechecks_input_between_the_last_fence_and_the_start_press(self):
        result = self.run_logged()
        self.assertEqual('invoked', result['status'])
        log = self.ui.log
        press = next(i for i, item in enumerate(log) if item.startswith('press:start'))
        last_fence = max(i for i, item in enumerate(log[:press]) if item == 'fence')
        self.assertEqual([], [item for item in log[last_fence:press] if item in ('sleep', 'idle', 'console')], log)

    def test_a_card_changed_inside_the_last_wait_is_never_pressed(self):
        self.ui.on_snapshot = lambda: setattr(self, 'idle', 0.2)  # the owner starts typing after the first read
        self.on_sleep = lambda: setattr(self.ui, 'duplicate', True)
        result = self.run_logged()
        self.assertEqual('manual', result['status'])
        self.assertTrue(result['reason'].startswith('card_changed'), result['reason'])
        self.assertEqual(0, self.ui.started)
        self.assertFalse(self.intent.exists())

    def test_ready_arriving_inside_the_last_wait_is_never_pressed(self):
        self.ui.on_snapshot = lambda: setattr(self, 'idle', 0.2)
        self.on_sleep = lambda: self.ready.write_text('{}')
        result = self.run_logged()
        self.assertEqual(('manual', 'ready_arrived'), (result['status'], result['reason']))
        self.assertEqual(0, self.ui.started)
        self.assertFalse(self.intent.exists())

    def test_web_ax_is_not_written_when_presses_already_exist(self):
        self.ui.manual, self.ui.presses_without_flag = False, True
        result = self.run_logged()
        self.assertEqual(('invoked', 'not_needed'), (result['status'], result['web_ax']))
        self.assertEqual([], self.ui.manual_writes)

    def test_web_ax_is_not_written_when_its_state_is_unknown(self):
        self.ui.manual = None
        result = self.run_logged()
        self.assertEqual(('manual', 'web_ax_unknown'), (result['status'], result['reason']))
        self.assertEqual([], self.ui.manual_writes)
        self.assertEqual(0, self.ui.started)

    def test_a_web_ax_flag_changed_by_another_client_is_left_alone(self):
        self.ui.manual = False
        self.ui.on_start = lambda: setattr(self.ui, 'manual', 'other')
        result = self.run_logged()
        self.assertEqual('invoked', result['status'])
        self.assertEqual([True], self.ui.manual_writes)
        self.assertEqual(('enabled', 'changed'), (result['web_ax'], result['web_ax_restored']))

    def test_restore_leaves_a_foreground_another_program_took(self):
        # The owner did not type (idle unchanged); another program brought itself to the front after Start.
        self.ui.view = CardUI.other_id
        self.ui.on_start = lambda: setattr(self.ui, 'on_snapshot', lambda: setattr(self.ui, 'foreground', 'third-app'))
        result = self.run_logged()
        self.assertEqual('invoked', result['status'])
        self.assertEqual('changed:foreground', result['restore_skipped'])
        self.assertEqual('third-app', self.ui.foreground)
        self.assertEqual(CardUI.parent_id, self.ui.view)

    def test_restore_leaves_a_view_another_program_changed(self):
        self.ui.view = CardUI.other_id
        def away():
            self.ui.view = 'local_99999999-2222-3333-4444-555555555555'
        self.ui.on_start = away
        result = self.run_logged()
        self.assertEqual('invoked', result['status'])
        self.assertEqual('changed:view', result['restore_skipped'])


class MacReview1811Tests(_MacStartBase):
    """CHỐT #327, Codex pre-install review 18:11: the slow UI read before the last fence, scrolls fenced like
    every other action, restore trusts only states the helper can create, and M3 writes only for a run that
    can act."""

    def setUp(self):
        _MacStartBase.setUp(self)
        self.params.update(force=True, quiet=1.5, budget_until=150)
        self.idle, self.on_sleep = 30, None

    run_logged = MacReviewFixTests.run_logged

    def ready_on_snapshot_after(self, condition):
        real = self.ui.snapshot
        def snapshot():
            if condition():
                self.ready.write_text('{}')
            return real()
        self.ui.snapshot = snapshot

    def test_ready_arriving_in_the_last_card_read_after_the_intent_is_never_pressed(self):
        self.ready_on_snapshot_after(self.intent.exists)
        result = self.run_logged()
        self.assertEqual(0, self.ui.started)
        self.assertEqual(('uncertain', 'ready_arrived'), (result['status'], result['reason']))
        self.assertTrue(self.intent.exists())

    def test_ready_arriving_in_the_card_read_before_the_intent_writes_no_intent(self):
        reads = []
        self.ready_on_snapshot_after(lambda: reads.append(1) or len(reads) == 2)  # the read right before the intent
        result = self.run_logged()
        self.assertEqual(0, self.ui.started)
        self.assertEqual(('manual', 'ready_arrived'), (result['status'], result['reason']))
        self.assertFalse(self.intent.exists())

    def test_ready_or_deadline_before_a_scroll_stops_every_further_scroll(self):
        for case in ('ready', 'deadline'):
            self.ui, self.now = CardUI(), 100
            self.ready.unlink(missing_ok=True)
            self.ui.panes, self.ui.hidden = True, 1
            self.ui.on_snapshot = (lambda: self.ready.write_text('{}')) if case == 'ready' else (
                lambda: setattr(self, 'now', 201))
            with self.subTest(case=case):
                result = self.run_logged()
                self.assertEqual([], self.ui.scrolled)
                self.assertEqual(('manual', 0), (result['status'], self.ui.started))

    def test_ready_between_load_later_and_its_scroll_stops_the_scroll(self):
        self.ui.split, self.ui.view, self.ui.hidden = True, CardUI.other_id, 3
        real = self.ui.press
        def press(ref):
            real(ref)
            if ref.startswith('later'):
                self.on_sleep = lambda: self.ready.write_text('{}')
        self.ui.press = press
        result = self.run_logged()
        self.assertEqual(1, self.ui.later_presses)
        self.assertEqual(1, len(self.ui.scrolled), self.ui.scrolled)  # only the scroll before Load later
        self.assertEqual(('manual', 'ready_arrived', 0), (result['status'], result['reason'], self.ui.started))

    def test_a_third_app_taking_front_and_focus_in_the_start_callback_is_left_alone(self):
        for view in (CardUI.parent_id, CardUI.other_id):
            self.ui = CardUI()
            self.intent.unlink(missing_ok=True)
            self.ui.view = view
            self.ui.on_start = lambda: (setattr(self.ui, 'foreground', 'third-app'),
                                        setattr(self.ui, 'focused', 'third-field'))
            with self.subTest(navigated=view != CardUI.parent_id):
                result = self.run_logged()
                self.assertEqual('invoked', result['status'])
                self.assertEqual('changed:foreground', result['restore_skipped'])
                self.assertEqual(('third-app', 'third-field'), (self.ui.foreground, self.ui.focused))

    def test_a_third_app_focus_inside_an_unchanged_front_is_left_alone(self):
        self.ui.on_start = lambda: setattr(self.ui, 'focused', 'third-field')
        result = self.run_logged()
        self.assertEqual(('invoked', 'changed:focus'), (result['status'], result['restore_skipped']))
        self.assertEqual('third-field', self.ui.focused)

    def test_own_navigation_and_restore_still_give_everything_back(self):
        self.ui.view = CardUI.other_id
        result = self.run_logged()
        self.assertEqual('invoked', result['status'])
        self.assertIsNone(result['restore_skipped'])
        self.assertEqual(('owner-app', 'owner-field'), (self.ui.foreground, self.ui.focused))
        self.assertEqual(CardUI.other_id, self.ui.view)

    def test_web_ax_is_not_written_for_a_run_that_cannot_act(self):
        self.ui.manual, self.ui.view = False, CardUI.other_id
        self.params['allow_nav'] = False
        result = self.run_logged()
        self.assertEqual(('manual', 'safe_return_view_unknown'), (result['status'], result['reason']))
        self.assertEqual([], self.ui.manual_writes)
        self.assertEqual(0, self.ui.started)

    def test_web_ax_is_not_written_when_the_view_is_unreadable_without_it(self):
        # Measured case only (5.11492.5): view readable, AXPress missing. An unreadable view is not that case.
        self.ui.manual, self.ui.unreadable_without_flag = False, True
        result = self.run_logged()
        self.assertEqual(('manual', 'native_view_unknown'), (result['status'], result['reason']))
        self.assertEqual([], self.ui.manual_writes)

    def test_ready_before_the_web_ax_write_stops_without_writing(self):
        self.ui.manual = False
        self.ui.on_snapshot = lambda: self.ready.write_text('{}')
        result = self.run_logged()
        self.assertEqual(('manual', 'ready_arrived'), (result['status'], result['reason']))
        self.assertEqual([], self.ui.manual_writes)


class MacForceStartTests(_MacStartBase):
    """CHỐT #327 path B on Mac ("Bấm ngay"): quiet gap within one budget, no 120 s idle gate."""

    def setUp(self):
        super().setUp()
        self.params.update(force=True, quiet=1.5, budget_until=120)
        self.idle, self.grow, self.sleeps = 0.2, True, 0

    def sleep(self, seconds):
        self.sleeps += 1
        self.now += seconds
        if self.grow:
            self.idle += seconds

    def run_start(self):
        return mac.run(self.params, self.ui, idle=lambda:self.idle, console=lambda:self.console,
                       clock=lambda:self.now, sleep=self.sleep)

    console = True

    def test_force_waits_for_a_short_quiet_gap_then_presses_without_the_idle_gate(self):
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        self.assertEqual(1, self.ui.started)
        self.assertEqual('B', result['path'])
        self.assertIs(True, result['input_seen'])
        self.assertLess(self.now, 102)  # 1.3 s of quiet, far below 120 s of idle

    def test_force_presses_after_the_one_budget_while_input_continues(self):
        self.grow = False  # The owner keeps typing: idle stays near zero while time passes.
        self.ui.view = CardUI.other_id
        self.ui.on_start = lambda: setattr(self, 'now', self.now+0.5)
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        self.assertEqual(1, self.ui.started)
        self.assertGreaterEqual(self.now, 120)
        self.assertLess(self.now, 121)  # one shared budget, never reset between steps
        self.assertEqual('user_active:restore_view', result['restore_skipped'])
        self.assertEqual(CardUI.parent_id, self.ui.view)  # left as the owner now has it

    def test_force_keeps_console_modal_and_unknown_idle_refusals(self):
        for case in ('console', 'front', 'idle', 'modal'):
            self.ui, self.console, self.idle = CardUI(), True, 5
            if case == 'console': self.console = False
            if case == 'front': self.ui.blocked = True
            if case == 'idle': self.idle = None
            if case == 'modal': self.ui.modal = True
            with self.subTest(case=case):
                self.assertIn(self.run_start()['status'], ('busy', 'manual'))
                self.assertEqual(0, self.ui.started)
                self.assertFalse(self.intent.exists())
        self.console = True

    def test_force_restores_when_the_owner_stayed_away(self):
        self.ui.view, self.idle = CardUI.other_id, 30
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        self.assertEqual(CardUI.other_id, self.ui.view)
        self.assertIsNone(result['restore_skipped'])
        for field in ('view_restored', 'draft_kept', 'focus_restored', 'foreground_restored'):
            self.assertIs(True, result[field], field)

    def test_a_force_flag_without_valid_budget_numbers_keeps_the_idle_gate(self):
        for bad in (dict(quiet=None), dict(budget_until='soon'), dict(force='yes')):
            self.ui, self.idle = CardUI(), 5
            with self.subTest(bad=bad):
                params = dict(self.params, **bad)
                result = mac.run(params, self.ui, idle=lambda:self.idle, console=lambda:True,
                                 clock=lambda:self.now, sleep=self.sleep)
                self.assertEqual('busy', result['status'])
                self.assertEqual('idle', result['path'])
                self.assertEqual(0, self.ui.started)


class MacPreparedActionTests(_MacStartBase):
    """CHỐT #360 (2): the native lookup of an action runs before the last checks; after them only the
    prepared action runs. Counterexample of 15/11 (final-lookup-repro): READY created inside
    AXUIElementCopyActionNames, after the last fence, was still followed by AXUIElementPerformAction."""

    def during_lookup(self, of, change):
        def lookup(action, ref):
            if of(action, ref):
                change()
        self.ui.on_prepare = lookup

    def test_a_change_inside_the_start_lookup_after_the_intent_is_never_pressed(self):
        changes = dict(
            ready_arrived=lambda: self.ready.write_text('{}'),
            deadline=lambda: setattr(self, 'now', 201),
            binding_changed=lambda: self.app.write_text(json.dumps(dict(self.expected, binding_revision=5,
                                                                        pid=os.getppid()))),
            controller_changed=lambda: self.app.write_text(json.dumps(dict(self.expected, pid=os.getppid()+1))))
        for reason, change in changes.items():
            self.ui, self.now = CardUI(), 100
            self.ready.unlink(missing_ok=True)
            self.intent.unlink(missing_ok=True)
            self.app.write_text(json.dumps(dict(self.expected, pid=os.getppid())))
            self.during_lookup(lambda action, ref: ref.startswith('start'), change)
            with self.subTest(reason=reason):
                result = self.run_start()
                self.assertEqual(0, self.ui.started)
                self.assertNotIn('press:start0', self.ui.log)
                self.assertEqual(('uncertain', reason), (result['status'], result['reason']))
                self.assertTrue(self.intent.exists())  # kept: unclear, never pressed again
                self.assertEqual(0, (self.run_start(), self.ui.started)[1])

    def test_ready_arriving_inside_a_navigation_lookup_stops_before_the_press(self):
        self.ui.view = CardUI.other_id  # the parent chat is hidden: the helper must open it from the sidebar
        self.during_lookup(lambda action, ref: ref == 'row-parent', lambda: self.ready.write_text('{}'))
        result = self.run_start()
        self.assertEqual(('manual', 'ready_arrived'), (result['status'], result['reason']))
        self.assertEqual(CardUI.other_id, self.ui.view)
        self.assertEqual([], self.ui.log)  # no press at all
        self.assertIs(False, result['navigated'])
        self.assertFalse(self.intent.exists())

    def test_ready_arriving_inside_a_scroll_or_load_later_lookup_stops_that_action(self):
        for case, of in (('scroll', lambda action, ref: action == 'AXScrollToVisible'),
                         ('later', lambda action, ref: ref.startswith('later'))):
            self.ui = CardUI()
            self.ready.unlink(missing_ok=True)
            self.ui.panes, self.ui.hidden = True, 2
            self.during_lookup(of, lambda: self.ready.write_text('{}'))
            with self.subTest(case=case):
                result = self.run_start()
                self.assertEqual(('manual', 'ready_arrived', 0), (result['status'], result['reason'], self.ui.started))
                self.assertEqual([] if case == 'scroll' else 0, self.ui.scrolled if case == 'scroll' else self.ui.later_presses)
                self.assertFalse(self.intent.exists())

    def test_a_valid_card_is_looked_up_then_pressed_exactly_once(self):
        result = self.run_start()
        self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
        self.assertEqual([('AXPress', 'start0')], self.ui.prepared)
        self.assertEqual(['press:start0'], self.ui.log)
        again = self.run_start()  # the intent exists: unclear, never a second press
        self.assertEqual(('uncertain', 1), (again['status'], self.ui.started))

    def test_a_failed_lookup_after_the_intent_stays_unclear_like_a_failed_press(self):
        def lookup(action, ref):
            if ref.startswith('start'):
                raise ValueError('AXPress unavailable')
        self.ui.on_prepare = lookup
        result = self.run_start()
        self.assertEqual(('uncertain', 'ValueError', 0), (result['status'], result['reason'], self.ui.started))
        self.assertTrue(self.intent.exists())

    def test_restore_steps_are_looked_up_before_their_checks_and_skipped_when_the_state_changed(self):
        # The helper opened the parent; a third app takes the front inside the restore lookup: nothing is given back.
        self.ui.view = CardUI.other_id
        self.during_lookup(lambda action, ref: ref == 'row-other' and self.ui.started == 1,
                           lambda: setattr(self.ui, 'foreground', 'third-app'))
        result = self.run_start()
        self.assertEqual('invoked', result['status'])
        self.assertEqual('changed:foreground', result['restore_skipped'])
        self.assertEqual(CardUI.parent_id, self.ui.view)  # left as it is
        self.assertNotIn('press:row-other', self.ui.log)


class MacBoundedNavigationTests(_MacStartBase):
    """A successful AXPress can leave a background Claude row unchanged; only that exact row may repeat."""

    def setUp(self):
        super().setUp()
        self.navigation()

    def navigation(self, parent=(0,), back=(0,)):
        self.ui, self.now, self.idle = CardUI(), 100, 500
        self.ui.view = CardUI.other_id
        self.ready.unlink(missing_ok=True)
        self.intent.unlink(missing_ok=True)
        self.app.write_text(json.dumps(dict(self.expected, pid=os.getppid())))
        self.params['mode'] = 'start'
        self.effects = {'row-parent': list(parent), 'row-other': list(back)}
        self.pending, self.row_changes, self.on_wait = [], {}, None
        real_press, real_snapshot = self.ui.press, self.ui.snapshot

        def moved(ref):
            self.ui.view = CardUI.parent_id if ref == 'row-parent' else CardUI.other_id
            if ref == 'row-parent':
                self.ui.foreground, self.ui.focused = 'claude-app', 'claude-field'

        def press(ref):
            if ref not in self.effects:
                return real_press(ref)
            effects = self.effects[ref]
            delay = effects.pop(0) if effects else 0
            if delay == 0:
                return real_press(ref)
            self.ui.log.append('press:' + ref)
            if delay is not None:
                self.pending.append((self.now + delay, ref))

        def snapshot():
            root = real_snapshot()
            rows = root['children'][0]['children'][0]['children'][0]['children']
            for ref, change in self.row_changes.items():
                index = next(i for i, row in enumerate(rows) if row.get('ref') == ref)
                if change == 'duplicate':
                    rows.extend(copy.deepcopy(rows[index:index+2]))
                else:
                    rows[index]['ref'] = ref + '-changed'
            return root

        def sleep(seconds):
            self.now += seconds
            self.idle += seconds
            for at, ref in list(self.pending):
                if self.now >= at:
                    moved(ref)
                    self.pending.remove((at, ref))
            if self.on_wait:
                callback, self.on_wait = self.on_wait, None
                callback()

        self.ui.press, self.ui.snapshot, self.sleep = press, snapshot, sleep

    def run_start(self):
        return mac.run(self.params, self.ui, idle=lambda: self.idle, console=lambda: True,
                       clock=lambda: self.now, sleep=self.sleep)

    def change(self, kind, ref):
        if kind == 'view':
            self.ui.view = 'local_99999999-2222-3333-4444-555555555555'
            self.ui.drafts[self.ui.view] = self.ui.drafts[CardUI.other_id]
        elif kind == 'foreground':
            self.ui.foreground = 'third-app'
        elif kind == 'focus':
            self.ui.focused = 'third-field'
        elif kind == 'input':
            self.idle = 0
        elif kind == 'modal':
            self.ui.modal = True
        else:
            self.row_changes[ref] = kind

    def after_first_lookup(self, ref, change):
        def prepare(action, found):
            if found == ref and self.ui.log.count('press:' + ref) == 1:
                change()
        self.ui.on_prepare = prepare

    def test_delayed_first_parent_press_finishes_without_a_second_press(self):
        self.navigation(parent=(0.5,))
        result = self.run_start()
        self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
        self.assertEqual(1, self.ui.log.count('press:row-parent'))
        self.assertTrue(result['view_restored'])

    def test_one_noop_each_way_repeats_only_the_rows_and_keeps_the_nonempty_draft(self):
        self.navigation(parent=(None, 0), back=(None, 0))
        result = self.run_start()
        self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
        self.assertEqual(['press:row-parent', 'press:row-parent', 'press:start0',
                          'press:row-other', 'press:row-other'], self.ui.log)
        self.assertEqual(CardUI.other_id, self.ui.view)
        self.assertEqual('Bản nháp riêng chưa gửi', self.ui.drafts[CardUI.other_id])
        self.assertTrue(result['view_restored'])
        self.assertTrue(result['draft_kept'])
        self.assertLess(self.now, 105)

    def test_two_parent_noops_fail_with_a_bound_and_without_start_or_intent(self):
        self.navigation(parent=(None, None))
        result = self.run_start()
        self.assertEqual(('manual', 'parent_not_shown'), (result['status'], result['reason']))
        self.assertEqual(['press:row-parent', 'press:row-parent'], self.ui.log)
        self.assertEqual((0, CardUI.other_id), (self.ui.started, self.ui.view))
        self.assertFalse(self.intent.exists())
        self.assertLess(self.now, 105)

    def test_delayed_first_restore_is_read_back_without_a_second_press(self):
        self.navigation(back=(0.5,))
        result = self.run_start()
        self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
        self.assertEqual(1, self.ui.log.count('press:row-other'))
        self.assertEqual(CardUI.other_id, self.ui.view)
        self.assertTrue(result['view_restored'])
        self.assertTrue(result['draft_kept'])

    def test_two_restore_noops_report_the_actual_view_and_draft_with_a_bound(self):
        self.navigation(back=(None, None))
        result = self.run_start()
        self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
        self.assertEqual(2, self.ui.log.count('press:row-other'))
        self.assertEqual(CardUI.parent_id, self.ui.view)
        self.assertIs(False, result['view_restored'])
        self.assertIs(False, result['draft_kept'])
        self.assertLess(self.now, 105)

    def test_parent_wait_stops_on_foreign_view_owner_input_or_ambiguous_row(self):
        reasons = dict(view='view_changed:open_parent', foreground='changed:foreground',
                       focus='changed:focus', input='user_input_or_idle_unknown',
                       duplicate='target_changed:open_parent')
        for kind, reason in reasons.items():
            with self.subTest(kind=kind):
                self.navigation(parent=(None, 0))
                self.on_wait = lambda: self.change(kind, 'row-parent')
                result = self.run_start()
                self.assertEqual(reason, result['reason'])
                self.assertEqual(['press:row-parent'], self.ui.log)
                self.assertEqual(0, self.ui.started)
                self.assertFalse(self.intent.exists())

    def test_extra_parent_lookup_keeps_ready_binding_deadline_and_controller_fences(self):
        changes = dict(
            ready_arrived=lambda: self.ready.write_text('{}'),
            deadline=lambda: setattr(self, 'now', 201),
            binding_changed=lambda: self.app.write_text(json.dumps(dict(self.expected, binding_revision=5,
                                                                        pid=os.getppid()))),
            controller_changed=lambda: self.app.write_text(json.dumps(dict(self.expected, pid=os.getppid()+1))))
        for reason, change in changes.items():
            with self.subTest(reason=reason):
                self.navigation(parent=(None, 0))
                self.after_first_lookup('row-parent', change)
                result = self.run_start()
                self.assertEqual(('manual', reason), (result['status'], result['reason']))
                self.assertEqual(['press:row-parent'], self.ui.log)
                self.assertEqual(0, self.ui.started)
                self.assertFalse(self.intent.exists())

    def test_changed_parent_row_reference_during_wait_cannot_receive_the_extra_press(self):
        self.navigation(parent=(None, 0))
        self.on_wait = lambda: self.change('identity', 'row-parent')
        result = self.run_start()
        self.assertEqual(('manual', 'target_changed:open_parent'), (result['status'], result['reason']))
        self.assertEqual(['press:row-parent'], self.ui.log)
        self.assertEqual(0, self.ui.started)
        self.assertFalse(self.intent.exists())

    def test_changed_restore_row_reference_during_wait_cannot_receive_the_extra_press(self):
        self.navigation(back=(None, 0))
        self.on_wait = lambda: self.change('identity', 'row-other')
        result = self.run_start()
        self.assertEqual(('invoked', 'changed:restore_view'), (result['status'], result['restore_skipped']))
        self.assertEqual(['press:row-parent', 'press:start0', 'press:row-other'], self.ui.log)
        self.assertEqual(1, self.ui.started)
        self.assertIs(False, result['view_restored'])
        self.assertIs(False, result['draft_kept'])

    def test_extra_parent_lookup_rechecks_view_owner_input_row_identity_and_modal(self):
        reasons = dict(view='view_changed:open_parent', foreground='changed:foreground',
                       focus='changed:focus', input='user_input_or_idle_unknown',
                       duplicate='target_changed:open_parent', identity='target_changed:open_parent',
                       modal='security_or_modal_dialog')
        for kind, reason in reasons.items():
            with self.subTest(kind=kind):
                self.navigation(parent=(None, 0))
                self.after_first_lookup('row-parent', lambda: self.change(kind, 'row-parent'))
                result = self.run_start()
                self.assertEqual(reason, result['reason'])
                self.assertEqual(['press:row-parent'], self.ui.log)
                self.assertEqual(0, self.ui.started)
                self.assertFalse(self.intent.exists())

    def test_parent_arriving_during_extra_lookup_is_not_pressed_again(self):
        self.navigation(parent=(None, 0))
        self.after_first_lookup('row-parent', lambda: setattr(self.ui, 'view', CardUI.parent_id))
        result = self.run_start()
        self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
        self.assertEqual(1, self.ui.log.count('press:row-parent'))
        self.assertTrue(result['view_restored'])

    def test_restore_wait_stops_on_foreign_view_owner_input_or_ambiguous_row(self):
        for kind in ('view', 'foreground', 'focus', 'input', 'duplicate'):
            with self.subTest(kind=kind):
                self.navigation(back=(None, 0))
                self.on_wait = lambda: self.change(kind, 'row-other')
                result = self.run_start()
                self.assertEqual(1, self.ui.started)
                self.assertEqual(1, self.ui.log.count('press:row-other'))
                self.assertTrue(result['restore_skipped'] or result['reason'], result)
                self.assertIs(False, result['view_restored'])
                self.assertIs(False, result['draft_kept'])

    def test_extra_restore_lookup_rechecks_view_owner_input_and_row_identity(self):
        for kind in ('view', 'foreground', 'focus', 'input', 'duplicate', 'identity'):
            with self.subTest(kind=kind):
                self.navigation(back=(None, 0))
                self.after_first_lookup('row-other', lambda: self.change(kind, 'row-other'))
                result = self.run_start()
                self.assertEqual(1, self.ui.started)
                self.assertEqual(1, self.ui.log.count('press:row-other'))
                self.assertTrue(result['restore_skipped'] or result['reason'], result)
                self.assertIs(False, result['view_restored'])
                self.assertIs(False, result['draft_kept'])

    def test_restore_arriving_during_extra_lookup_is_not_pressed_again(self):
        self.navigation(back=(None, 0))
        self.after_first_lookup('row-other', lambda: setattr(self.ui, 'view', CardUI.other_id))
        result = self.run_start()
        self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
        self.assertEqual(1, self.ui.log.count('press:row-other'))
        self.assertTrue(result['view_restored'])
        self.assertTrue(result['draft_kept'])

    def test_open_mode_repeats_a_noop_row_but_still_stops_for_a_modal_in_lookup(self):
        for modal in (False, True):
            with self.subTest(modal=modal):
                self.navigation(parent=(None, 0))
                self.params['mode'] = 'open'
                if modal:
                    self.after_first_lookup('row-parent', lambda: setattr(self.ui, 'modal', True))
                result = self.run_start()
                self.assertEqual('manual' if modal else 'opened', result['status'])
                self.assertEqual(1 if modal else 2, self.ui.log.count('press:row-parent'))
                self.assertEqual(0, self.ui.started)
                self.assertFalse(self.intent.exists())
                if modal:
                    self.assertEqual('security_or_modal_dialog', result['reason'])
                    self.assertEqual('owner-app', self.ui.foreground)


class MacRestoreIdentityTests(_MacStartBase):
    """READY after Start permits restoration, but a different controller or binding does not."""

    run_start = MacBoundedNavigationTests.run_start
    after_first_lookup = MacBoundedNavigationTests.after_first_lookup

    def setUp(self):
        super().setUp()
        self.navigation()

    def navigation(self, *, back=(0,), group=False):
        MacBoundedNavigationTests.navigation(self, back=back)
        self.controller_exited = False
        self.ui.on_start = lambda: self.ready.write_text('{}')
        focus, front = self.ui.restore_focus, self.ui.restore_front

        def restore_focus(ref):
            self.ui.log.append('focus:' + ref)
            focus(ref)

        def restore_front(ref):
            self.ui.log.append('front:' + ref)
            front(ref)

        self.ui.restore_focus, self.ui.restore_front = restore_focus, restore_front
        if group:
            self.expanded = False
            snapshot, press = self.ui.snapshot, self.ui.press

            def grouped_snapshot():
                root = snapshot()
                rows = root['children'][0]['children'][0]['children'][0]['children']
                if not self.expanded:
                    rows[:] = [row for row in rows if row.get('ref') not in ('row-parent', 'menu-parent')]
                rows[:0] = [button('project', 'group', expanded=self.expanded),
                            button('New session in project', 'new-session')]
                return root

            def group_press(ref):
                if ref == 'group':
                    self.ui.log.append('press:group')
                    self.expanded = not self.expanded
                else:
                    press(ref)

            self.ui.snapshot, self.ui.press = grouped_snapshot, group_press

    def invalidate(self, kind):
        if kind == 'missing':
            self.app.unlink()
        elif kind == 'malformed':
            self.app.write_text('{')
        elif kind == 'not_mapping':
            self.app.write_text('[]')
        elif kind == 'exited':
            self.controller_exited = True
        else:
            app = dict(self.expected, pid=os.getppid())
            if kind == 'replaced':
                app['pid'] += 1
            elif kind == 'binding':
                app['binding_revision'] += 1
            elif kind == 'session':
                app['codex_session'] = 'another-codex'
            self.app.write_text(json.dumps(app))

    def during_restore_lookup(self, step, change):
        if step in ('focus', 'foreground'):
            name = 'prepare_focus' if step == 'focus' else 'prepare_front'
            prepare = getattr(self.ui, name)

            def lookup(ref):
                change()
                return prepare(ref)

            setattr(self.ui, name, lookup)
        else:
            ref = 'group' if step == 'group' else 'row-other'
            self.ui.on_prepare = lambda action, found: change() if found == ref and self.ui.started else None

    def run_checked(self):
        probe = mac.os.kill

        def alive(pid, sig):
            if self.controller_exited:
                raise ProcessLookupError('fixture controller exited')
            return probe(pid, sig)

        with patch.object(mac.os, 'kill', alive):
            return self.run_start()

    def test_ready_and_expired_deadline_keep_valid_controller_restoration(self):
        for force in (False, True):
            with self.subTest(force=force):
                self.navigation(back=(None, 0), group=True)
                self.params.update(force=force, quiet=1.5, budget_until=150)

                def ready_after_deadline():
                    self.ready.write_text('{}')
                    self.now = 201

                self.ui.on_start = ready_after_deadline
                result = self.run_checked()
                self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
                self.assertTrue(self.intent.exists())
                self.assertEqual(['press:group', 'press:row-parent', 'press:start0', 'press:row-other',
                                  'press:row-other', 'press:group', 'focus:owner-field', 'front:owner-app'], self.ui.log)
                self.assertIsNone(result['restore_skipped'])
                for field in ('view_restored', 'draft_kept', 'group_restored', 'focus_restored', 'foreground_restored'):
                    self.assertIs(True, result[field], field)

    def test_extra_restore_lookup_invalid_identity_skips_all_remaining_actions(self):
        reasons = dict(replaced='controller_changed', missing='controller_changed',
                       malformed='controller_unavailable', not_mapping='controller_unavailable',
                       binding='binding_changed', session='binding_changed', exited='controller_unavailable')
        for kind, reason in reasons.items():
            with self.subTest(kind=kind):
                self.navigation(back=(None, 0))
                self.after_first_lookup('row-other', lambda: self.invalidate(kind))
                result = self.run_checked()
                self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
                self.assertEqual(reason + ':restore_view', result['restore_skipped'])
                self.assertEqual(['press:row-parent', 'press:start0', 'press:row-other'], self.ui.log)
                self.assertTrue(self.intent.exists())
                self.assertIs(False, result['view_restored'])
                self.assertIs(False, result['draft_kept'])

    def test_each_other_restore_lookup_blocks_controller_or_binding_changes(self):
        expected = dict(
            view=['press:row-parent', 'press:start0'],
            group=['press:group', 'press:row-parent', 'press:start0', 'press:row-other'],
            focus=['press:row-parent', 'press:start0', 'press:row-other'],
            foreground=['press:row-parent', 'press:start0', 'press:row-other', 'focus:owner-field'])
        for step, actions in expected.items():
            for kind, reason in (('replaced', 'controller_changed'), ('binding', 'binding_changed')):
                with self.subTest(step=step, kind=kind):
                    self.navigation(group=step == 'group')
                    self.during_restore_lookup(step, lambda: self.invalidate(kind))
                    result = self.run_checked()
                    self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
                    self.assertEqual(reason + ':restore_' + step, result['restore_skipped'])
                    self.assertEqual(actions, self.ui.log)
                    self.assertTrue(self.intent.exists())

    def test_open_group_restoration_needs_no_controller_fields(self):
        self.navigation(group=True)
        self.params = dict(mode='open', parent_title='Phiên chính', parent_local_id=CardUI.parent_id,
                           parent_group='project', intent_file='')
        result = self.run_checked()
        self.assertEqual(('opened', 0), (result['status'], self.ui.started))
        self.assertEqual(['press:group', 'press:row-parent', 'press:group'], self.ui.log)
        self.assertIs(True, result['group_restored'])
        self.assertIsNone(result['restore_skipped'])
        self.assertFalse(self.intent.exists())

    def test_own_web_accessibility_cleanup_is_retained_after_restore_identity_skip(self):
        self.navigation(back=(None, 0))
        self.ui.manual = False
        self.after_first_lookup('row-other', lambda: self.invalidate('replaced'))
        result = self.run_checked()
        self.assertEqual(('invoked', 1), (result['status'], self.ui.started))
        self.assertEqual('controller_changed:restore_view', result['restore_skipped'])
        self.assertEqual(['press:row-parent', 'press:start0', 'press:row-other'], self.ui.log)
        self.assertEqual([True, False], self.ui.manual_writes)
        self.assertIs(True, result['web_ax_restored'])
        self.assertTrue(self.intent.exists())


class MacApiPrepareTests(unittest.TestCase):
    """CHỐT #360 (2): _Api.prepare does the native lookup; the call it gives back only performs the action."""

    def api(self, names=('AXPress',), fail=0):
        calls = []
        class AX:
            def AXUIElementCopyActionNames(self, ref, pointer):
                calls.append(('names', ref))
                return 0
            def AXUIElementPerformAction(self, ref, action):
                calls.append(('perform', ref, action))
                return fail
        api = mac._Api.__new__(mac._Api)
        api.ax = AX()
        api.keep = api.text = api.string = lambda value: value
        api.array = lambda value: list(names)
        return api, calls

    def test_prepare_only_looks_up_and_the_returned_call_only_performs(self):
        api, calls = self.api()
        go = api.prepare('card')
        self.assertEqual([('names', 'card')], calls)
        go()
        self.assertEqual([('names', 'card'), ('perform', 'card', 'AXPress')], calls)

    def test_a_missing_action_is_refused_in_the_lookup_and_nothing_is_performed(self):
        api, calls = self.api(names=('AXShowMenu',))
        with self.assertRaises(ValueError):
            api.prepare('card')
        self.assertEqual([('names', 'card')], calls)

    def test_a_failed_action_is_an_oserror_and_press_and_scroll_keep_their_one_call_form(self):
        api, calls = self.api(fail=1)
        with self.assertRaises(OSError):
            api.prepare('card')()
        api, calls = self.api(names=('AXPress', 'AXScrollToVisible'))
        api.press('a')
        api.scroll_to_visible('b')
        self.assertEqual([('names', 'a'), ('perform', 'a', 'AXPress'),
                          ('names', 'b'), ('perform', 'b', 'AXScrollToVisible')], calls)


class MacForegroundTests(unittest.TestCase):
    """CHỐT #327 M1: LaunchServices names the front app; that app's own AX gives window/modal."""

    def api(self, fronts, windows, modal=False, rows=None):
        api = mac._Api.__new__(mac._Api)
        api.app, api.build, api.owned, api.strings = None, None, [], {}
        sequence = list(fronts)
        api._front_pid = lambda: sequence.pop(0) if len(sequence) > 1 else sequence[0]
        api._processes = lambda: rows if rows is not None else [(os.getuid() if hasattr(os, 'getuid') else 0, 4485, '/x/Python')]
        api._app_of = lambda pid: 'app-%s' % pid
        api.attribute = lambda ref, name: (windows.get(ref) if name == 'AXFocusedWindow' else
            ('focus-of-'+ref if name == 'AXFocusedUIElement' else None))
        api.boolean = lambda ref, name: modal if name == 'AXModal' else None
        return api

    def setUp(self):
        if not hasattr(os, 'getuid'):
            patcher = patch.object(mac.os, 'getuid', create=True, return_value=0)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_front_comes_from_launch_services_not_the_system_wide_element(self):
        api = self.api([4485], {'app-4485': 'win'})
        api.system = 'system'
        self.assertEqual(('app', 4485), api.front())
        self.assertTrue(api.same(('app', 4485), api.front()))
        self.assertFalse(api.same(('app', 4485), ('app', 25511)))
        self.assertFalse(api.same(None, None))
        self.assertEqual('focus-of-app-4485', api.focus())

    def test_front_blocked_refuses_missing_window_unknown_modal_and_a_changed_front(self):
        uid = os.getuid()
        self.assertIs(False, self.api([4485], {'app-4485': 'win'}).front_blocked())
        cases = dict(
            no_front=self.api([None], {}),
            no_window=self.api([4485], {}),
            unknown_modal=self.api([4485], {'app-4485': 'win'}, modal=None),
            modal=self.api([4485], {'app-4485': 'win'}, modal=True),
            changed=self.api([4485, 25511], {'app-4485': 'win', 'app-25511': 'win2'}),
            other_user=self.api([4485], {'app-4485': 'win'}, rows=[(uid+1, 4485, '/x/Python')]),
            security=self.api([4485], {'app-4485': 'win'}, rows=[(uid, 4485, '/System/SecurityAgent')]))
        for name, api in cases.items():
            with self.subTest(case=name):
                self.assertIs(True, api.front_blocked())

    def test_only_claudes_own_front_token_and_elements_count_as_the_helpers(self):
        # Codex 18:11 #2: the restore trusts only states the helper can create.
        uid = os.getuid()
        api = self.api([4485], {}, rows=[(uid, 871, '/Applications/Claude.app/Contents/MacOS/Claude'),
                                         (uid, 4485, '/x/TextEdit')])
        api.ax = type('AX', (), dict(AXUIElementCreateApplication=lambda self, pid: 'claude-ax',
                                     AXUIElementSetMessagingTimeout=lambda self, ref, t: 0))()
        api.keep = lambda ref: ref
        api._pid = lambda ref: dict(claude_field=871, textedit_field=4485).get(ref)
        self.assertTrue(api.claude_owned(('app', 871)))
        self.assertTrue(api.claude_owned('claude_field'))
        for token in (('app', 4485), 'textedit_field', None, ('app', None)):
            with self.subTest(token=token):
                self.assertFalse(api.claude_owned(token))
        lost = self.api([4485], {}, rows=[(uid, 4485, '/x/TextEdit')])
        self.assertFalse(lost.claude_owned(('app', 871)))

    def test_focus_is_unknown_when_the_front_changes_while_reading(self):
        self.assertIsNone(self.api([4485, 25511], {'app-4485': 'win'}).focus())

    def test_lsappinfo_front_pid_is_parsed_strictly(self):
        api = mac._Api.__new__(mac._Api)
        def answers(*outputs):
            items = list(outputs)
            def run(command, **kwargs):
                code, text = items.pop(0)
                return type('Done', (), dict(returncode=code, stdout=text))()
            return run
        with patch.object(mac.subprocess, 'run', answers((0, 'ASN:0x0-0x67067:\n'), (0, '"pid"=4485\n'))):
            self.assertEqual(4485, api._front_pid())
        for outputs in (((0, 'garbage\n'),), ((1, 'ASN:0x0-0x67067:\n'),),
                        ((0, 'ASN:0x0-0x67067:\n'), (0, '"pid"=abc\n')),
                        ((0, 'ASN:0x0-0x67067:\n'), (1, '"pid"=4485\n'))):
            with self.subTest(outputs=outputs), patch.object(mac.subprocess, 'run', answers(*outputs)):
                self.assertIsNone(api._front_pid())

    def test_restore_front_uses_the_same_launch_services_token(self):
        api = self.api([4485], {})
        writes = []
        api._prepare_true = lambda ref, name: (lambda: writes.append((ref, name)))
        go = api.prepare_front(('app', 25511))
        self.assertEqual([], writes)  # CHỐT #360 (2): preparing only looks up; nothing is set yet
        go()
        self.assertEqual([('app-25511', 'AXFrontmost')], writes)
        writes.clear()
        api.restore_front(('app', 25511))
        self.assertEqual([('app-25511', 'AXFrontmost')], writes)
        with self.assertRaises(ValueError):
            api.restore_front('app-25511')


if __name__ == '__main__':
    unittest.main()
