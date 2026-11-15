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

# CHỐT #360 (1): every harness stub of the helper's TDA class answers the controller check. GoneAt=N makes
# the N-th Alive() call (and every later one) find that the controller has exited.
CONTROLLER_STUB = (" public static bool Gone=false; public static int AliveCalls=0; public static int GoneAt=0;\n"
                   " public static bool Alive(){ AliveCalls++; if(GoneAt>0 && AliveCalls>=GoneAt){ Gone=true; } return !Gone; }\n")


class Runner:
    def __init__(self, status='invoked', write_intent=True, **extra):
        self.calls, self.status, self.write_intent, self.extra = [], status, write_intent, extra

    def __call__(self, params):
        self.calls.append(params)
        if self.write_intent and params.get('intent_file') and self.status in ('invoked', 'lost', 'invoke_error'):
            Path(params['intent_file']).write_text('{}', encoding='utf-8')
        return {'status': self.status, 'reason': '', 'view_restored': None, 'navigated': False, **self.extra}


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

    def desktop_session(self, root, name, cli, title, cwd, archived=False):
        path = root/'acct'/'claude-code-sessions'/'x'/'y'/('local_'+name+'.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(cliSessionId=cli, title=title, cwd=cwd, isArchived=archived),
                                   ensure_ascii=False), encoding='utf-8')

    def test_parent_title_and_project_folder_come_from_the_unique_desktop_record(self):
        # Native NT3: the parent row sits in a collapsed project group; B2 must know its folder.
        from traodoi_autostart import parent_group, parent_title
        project = 'c:\\users\\a\\code\\traodoi-kiem4'  # canonical form, as in the request
        root = Path(self.temp.name)/'desktop-data'
        self.desktop_session(root, 'a', 'primary-claude', 'Phiên chính kiem4', 'C:\\Users\\A\\CODE\\traodoi-kiem4')
        self.desktop_session(root, 'b', 'other', 'Phiên khác', 'C:\\Users\\A\\CODE\\traodoi')
        self.assertEqual('Phiên chính kiem4', parent_title('primary-claude', data_root=root))
        self.assertEqual('traodoi-kiem4', parent_group('primary-claude', project, data_root=root))
        # Not proven: no project, the parent works elsewhere (e.g. a worktree), or unknown parent.
        self.assertIsNone(parent_group('primary-claude', data_root=root))
        self.assertIsNone(parent_group('primary-claude', 'c:\\users\\a\\code\\traodoi-kiem4\\.worktrees\\x', data_root=root))
        self.assertIsNone(parent_group('missing', project, data_root=root))
        # Another folder with the same name somewhere else: the group header could be that one.
        self.desktop_session(root, 'd', 'someone', 'Khác cùng tên', 'D:\\Other\\traodoi-kiem4')
        self.assertIsNone(parent_group('primary-claude', project, data_root=root))
        root2 = Path(self.temp.name)/'desktop-data-2'
        self.desktop_session(root2, 'a', 'primary-claude', 'Phiên chính kiem4', 'C:\\Users\\A\\CODE\\traodoi-kiem4')
        self.desktop_session(root2, 'c', 'primary-claude', 'Phiên chính kiem4', 'C:\\Users\\A\\CODE\\khac')
        self.assertIsNone(parent_group('primary-claude', project, data_root=root2))  # Ambiguous parent.

    def test_helper_gets_the_parent_project_folder_for_a_collapsed_group(self):
        root = Path(self.temp.name)/'no-desktop-data'
        self.desktop_session(root, 'a', 'primary-claude', 'Phiên chính', str(self.project))
        runner = Runner()
        self.step(runner)
        self.assertEqual(('Phiên chính', self.project.name, True),
            (runner.calls[0]['parent_title'], runner.calls[0]['parent_group'], runner.calls[0]['allow_nav']))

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

    def test_deadline_passing_during_the_slow_scan_presses_nothing(self):
        # Codex review r2 P2: re-check the frozen snapshot after the slow steps.
        import traodoi_autostart
        from unittest.mock import patch
        deadline = self.record()['deadline']
        late = {'on': False}
        real = traodoi_autostart.parent_card_call
        def slow(*args, **kwargs):
            late['on'] = True
            return real(*args, **kwargs)
        import time
        runner = Runner()
        with patch.object(traodoi_autostart, 'parent_card_call', side_effect=slow), \
                patch('traodoi_launch._clock', side_effect=lambda now=None: (deadline + 1 if late['on'] else time.time())
                      if now is None else now):
            self.step(runner)
        self.assertTrue(late['on'], 'the scan was reached')
        self.assertEqual([], runner.calls)

    def test_helper_gets_the_frozen_fences_to_check_right_before_intent(self):
        runner = Runner()
        self.step(runner)
        params = runner.calls[0]
        record = self.record()
        self.assertEqual(record['deadline'], params['deadline'])
        self.assertEqual(record['agents']['claude']['dispatch']['ready_file'], params['ready_file'])
        self.assertEqual(str(self.paths.app_file(self.project)), params['app_file'])
        self.assertEqual(dict(record['previous'], binding_revision=record['binding_revision']), params['app_expected'])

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

    def test_a_saved_audit_stop_presses_nothing_on_the_next_tick(self):
        # SPEC 4.0.3 V3: the audit path keeps its lock and owner events; a saved Stop ends pressing.
        import traodoi as core
        from traodoi_audit_ui import AuditWorkflow
        calls = []
        class Fake:
            def step(self_, project, record, grant):
                calls.append(grant)
        flow = AuditWorkflow(core, parent_notifier=lambda _: False,
            recipient_notifier=lambda project, session: False, autostart=Fake())
        flow.tick(self.project)
        self.assertEqual([self.grant()], calls)
        stop = self.owner.prepare(str(self.project), 'test', 'audit_stop', audit_scope='discussion')
        self.assertEqual('saved', self.owner.execute(stop, confirmation=stop['confirmation'])['status'])
        flow.tick(self.project)
        self.assertTrue(all(grant is None for grant in calls[1:]))
        self.assertIsNone(self.grant())
        runner = Runner()
        self.assertIsNone(self.step(runner))
        self.assertEqual([], runner.calls)

    def test_ready_child_or_other_platform_needs_no_start(self):
        # darwin gained its own AX Start in 4.0.6 (test_mac_autostart); an
        # unsupported platform must still never start anything.
        runner = Runner()
        self.assertIsNone(AutoStart(self.dispatch, runner=runner, idle=lambda: 600.0, claude_home=self.home,
            platform='linux').step(self.project, self.record(), self.grant()))
        bridge.write_mapping_atomic(self.claim['ready_file'], {**self.claim['identity'],
            'session_id': 'child', 'bootstrap_received': True})
        self.assertIsNone(self.step(runner))
        self.assertEqual([], runner.calls)


@unittest.skipUnless(sys.platform == 'win32', 'Auto-Start exists only on Windows')
class ForceStartTests(AutoStartTests):
    """CHỐT #327 (W1): with the owner's "Bấm ngay" the idle gate goes; one wait budget per attempt."""

    def setUp(self):
        self.setUp_base()
        req = self.owner.prepare(str(self.project), 'test', 'discussion', body='Rà phạm vi', audit_level=2,
            force_start=True)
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
        self.now = [self.record()['created_at'] + 30]

    def auto(self, runner, idle=600.0):
        return AutoStart(self.dispatch, runner=runner, idle=lambda: idle, claude_home=self.home,
            data_root=Path(self.temp.name)/'no-desktop-data', platform='win32', clock=lambda: self.now[0])

    # The inherited idle-gate case does not apply under "Bấm ngay"; it is replaced below.
    def test_busy_locked_or_unknown_idle_presses_nothing(self):
        pass

    def test_force_grant_skips_the_idle_gate_and_passes_one_budget(self):
        self.assertIs(True, self.grant()['force'])
        runner = Runner()
        self.assertEqual('invoked', self.step(runner, idle=0.2))
        params = runner.calls[0]
        record = self.record()
        started = record['agents']['claude']['dispatch']['start']['budget_started_at']
        self.assertEqual(self.now[0], started)
        self.assertEqual((True, 1.5, min(started + 20, record['deadline'] - 60)),
                         (params['force'], params['quiet'], params['budget_until']))

    def test_budget_is_not_reset_when_the_helper_is_called_again(self):
        runner = Runner('manual', write_intent=False)
        self.assertEqual('manual', self.step(runner, idle=0.2))
        first = runner.calls[0]['budget_until']
        self.now[0] += 61
        self.assertEqual('manual', self.step(runner, idle=0.2))
        self.assertEqual(2, len(runner.calls))
        self.assertEqual(first, runner.calls[1]['budget_until'])

    def test_the_mac_web_accessibility_opt_in_is_kept_as_start_evidence(self):
        # CHỐT #327 M3: the macOS helper reports whether it opted in and whether the flag went back.
        self.assertEqual('invoked', self.step(Runner(web_ax='enabled', web_ax_restored=True), idle=0.2))
        start = self.record()['agents']['claude']['dispatch']['start']
        self.assertEqual(('enabled', True), (start['web_ax'], start['web_ax_restored']))

    def test_without_force_the_idle_gate_stays(self):
        record = self.record()
        grant = dict(self.grant(), force=False)
        runner = Runner()
        self.assertIsNone(self.auto(runner, idle=5.0).step(self.project, record, grant))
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

    def test_parameters_travel_in_the_environment_so_long_paths_never_break_the_limit(self):
        # Native NT3 (22:2x): realistic launch paths pushed the embedded command past 32767.
        import base64
        captured = []
        def runner(command, **kw):
            captured.append((command, kw))
            class Done:
                stdout = b'{"status":"busy","reason":"input:start"}'
            return Done()
        long = 'C:\\Users\\Admin\\.traodoi\\launches\\' + 'b'*64 + '\\dispatch\\' + 'c'*64
        params = dict(mode='start', card_title='TraoDoi rà độc lập · '+'a'*8, parent_title='Phiên chính '+'x'*200,
            parent_group='traodoi-kiem4', allow_nav=True, intent_file=long+'\\start-intent.json', min_idle=120,
            request_id='r'*54, attempt_id='a'*32, deadline=1.0, ready_file=long+'\\ready.json',
            app_file='C:\\x\\'+'e'*64+'.json', app_expected=dict(channel='c'*40, binding_revision=10))
        run_helper(params, runner=runner)
        command, kw = captured[0]
        self.assertLess(len(' '.join(command)), 32000)
        decoded = base64.b64decode(command[-1]).decode('utf-16-le')
        self.assertNotIn('x'*200, decoded)
        sent = json.loads(base64.b64decode(kw['env']['TRAODOI_AUTOSTART_PARAMS']).decode('utf-8'))
        # CHỐT #360 (1): the helper also receives the identity of the process that starts it (its controller).
        import os
        self.assertEqual(os.getpid(), sent.pop('controller_pid'))
        started = sent.pop('controller_started')
        if sys.platform == 'win32':
            self.assertRegex(started, r'^[1-9]\d{16,18}$')  # FILETIME of this process' creation
        self.assertEqual(params, sent)

    def test_script_body_travels_in_the_environment_and_each_part_stays_under_the_limit(self):
        # CHỐT #327: W1-W3 grew the reviewed script past the 32767-character command line; the
        # body now travels like the parameters and a short fixed bootstrap runs it unchanged.
        import base64
        from traodoi_autostart import compact_script
        captured = []
        def runner(command, **kw):
            captured.append((command, kw))
            class Done:
                stdout = b'{"status":"busy","reason":"input:start"}'
            return Done()
        run_helper(dict(mode='start', card_title='x'), runner=runner)
        command, kw = captured[0]
        decoded = base64.b64decode(command[-1]).decode('utf-16-le')
        self.assertIn('TRAODOI_AUTOSTART_SCRIPT', decoded)
        self.assertNotIn('function Guard', decoded)
        body = kw['env']['TRAODOI_AUTOSTART_SCRIPT']
        self.assertEqual(compact_script(helper_script({})), base64.b64decode(body).decode('utf-8'))
        self.assertLess(len(body), 32000)
        self.assertLess(len(' '.join(command)), 32000)

    def test_script_never_names_forbidden_controls_as_targets(self):
        script = helper_script({})
        for word in ('Do it here', 'Trust', 'SendKeys', 'SendInput'):
            self.assertNotIn("-ceq '"+word+"'", script)
        self.assertIn("Start all", script)  # Only as a stop marker in the card walk.
        self.assertIn('CreateNew', script)

    def test_every_ui_action_has_its_own_check_and_fences_precede_intent(self):
        # Codex review r2 P2: a check right before each action, and deadline/READY/binding
        # fences right before navigation and the intent/Invoke.
        script = helper_script({})
        # The unattended start path; the owner-clicked "open" mode is not idle-gated by design.
        body = script[script.index("Guard 'start'"):]
        lines = body.splitlines()
        actions = ('SetFocus()', 'SetForegroundWindow($fg0)', '.Select()', 'Open $go[0]', 'Open $back[0]',
                   'ScrollIntoView()', 'Expand()', '.Invoke()')
        for action in actions:
            for number, line in enumerate(lines):
                if action in line and 'Guard' not in line and 'function' not in line:
                    # The Start Invoke follows only the durable intent write (no UI step between).
                    reach = 6 if action == '.Invoke()' else 2
                    window = '\n'.join(lines[max(0, number-reach):number+1])
                    # CHỐT #327: after the intent, Final is the fresh check that never waits.
                    # Codex 20:09: Gate = modal/Trust check + Final + Fence, right before the action.
                    self.assertRegex(window, r"Guard '|Guard \(|Final '|Gate '", f'no fresh input check before {action}')
        intent = body.index('[IO.FileMode]::CreateNew')
        self.assertIn("Gate 'invoke'", body[:intent])
        self.assertIn("Gate 'open_parent'", body)
        for word in ('deadline', 'ready_file', 'app_expected'):
            self.assertIn('$P.'+word, script)

    def test_open_mode_reports_opened_only_after_reading_the_parent_back(self):
        # Codex review r2 P2: foregrounding Claude is not "the right chat is open".
        script = helper_script({})
        block = script[script.index("if($P.mode -eq 'open')"):script.index("Guard 'start'")]
        self.assertIn("Done 'manual'", block)
        opened = block.index("Done 'opened'")
        self.assertIn('Views', block[:opened])
        self.assertIn('parent_title', block[block.index('-contains'):] if '-contains' in block else '')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell parser')
    def test_embedded_script_parses_without_errors(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'helper.ps1'
            path.write_text(helper_script({'mode': 'start'}), encoding='utf-8-sig')
            command = ("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('"
                       + str(path) + "',[ref]$t,[ref]$e);$e.Count")
            done = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual('0', done.stdout.strip(), done.stdout + done.stderr)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell parser')
    def test_compacted_script_that_actually_runs_parses_and_keeps_every_check(self):
        import re
        import subprocess
        import tempfile
        from traodoi_autostart import compact_script
        full = helper_script({'mode': 'start'})
        small = compact_script(full)
        self.assertLess(len(small), len(full))
        self.assertNotRegex(small, r'(?m)^\s*#')
        guards = lambda s: sorted(re.findall(r"Guard '([a-z_]+)'", s))
        self.assertEqual(guards(full), guards(small))
        for word in ('Fence', 'CreateNew', "'@", 'Done '):
            self.assertEqual(full.count(word), small.count(word), word)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'helper.ps1'
            path.write_text(small, encoding='utf-8-sig')
            command = ("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('"
                       + str(path) + "',[ref]$t,[ref]$e);$e.Count")
            done = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual('0', done.stdout.strip(), done.stdout + done.stderr)

    def restore_run(self, navigated, returns=True, shown='parent', focused='rid-left', left_fg=2, gone=''):
        """Run the real Guard and restore block with harmless stubs (no Win32/UIA).

        CHỐT #360: gone='before' = the controller exited before the restore; 'all:N' = it exits inside the
        N-th full UI read (All); 'focused' = it exits inside Mine's focus read."""
        import subprocess
        import tempfile
        script = helper_script({})
        guard = script[script.index('function Guard($label){'):script.index('function Fence($label){')]
        restore = script[script.index('  # Give the screen back'):script.index('  Done $status $reason')]
        harness = (
            "$ErrorActionPreference='Stop'\n"
            "$P=[pscustomobject]@{mode='start';min_idle=120;parent_title='parent';controller_pid=4242;"
            "app_file=(Join-Path $PSScriptRoot 'app.json')}\n"
            "[IO.File]::WriteAllText($P.app_file,'{\"pid\":4242}')\n"
            "Add-Type -TypeDefinition @'\nusing System;\npublic static class TDA {\n" + CONTROLLER_STUB +
            " public static double IdleValue=130; public static double Idle(){ return IdleValue; }\n"
            " public static bool Desktop(){ return true; }\n"
            " public static IntPtr GetForegroundWindow(){ return new IntPtr(2); }\n"
            " public static bool SetForegroundWindow(IntPtr h){ return true; }\n}\n'@\n"
            "$out=[ordered]@{navigated=$" + ('true' if navigated else 'false') + ";intent=$false}\n"
            "$script:last=$null; $global:calls=@(); $script:acted=1; $global:opened=$false; $global:alls=0\n"
            + ("[TDA]::Gone=$true\n" if gone == 'before' else "") +
            "$script:leftFocus='rid-left'; $script:leftFg=[IntPtr]::new(" + str(left_fg) + "); $global:focused='" + focused + "'\n"
            "function Done($s,$r){ [Console]::Out.Write((@{status=$s;reason=$r;calls=@($global:calls);skipped=$out.restore_skipped}|ConvertTo-Json -Compress)); exit 0 }\n"
            + guard +
            "$el=[pscustomobject]@{Name='el'}\n"
            "$el|Add-Member -MemberType ScriptMethod -Name SetFocus -Value { $global:calls+='SetFocus' }\n"
            + ("function All($r){ [TDA]::IdleValue=0; return @($el) }  # the owner returns during the read\n"
               if returns else ("function All($r){ $global:alls++; if($global:alls -eq " + gone[4:] + "){ [TDA]::Gone=$true }; return @($el) }\n"
                                if gone.startswith('all:') else "function All($r){ return @($el) }\n")) +
            "function Rid($e){ 'rid' }\nfunction Entry($all,$title){ ,@($el) }\n"
            + ("function Focused(){ [TDA]::Gone=$true; $global:focused }\n" if gone == 'focused' else "function Focused(){ $global:focused }\n") +
            "function Left(){ }\n"
            "function Blocked($all){ $null }\n"
            + script[script.index('function Mine('):script.index('try{\n  $procs')] +
            "function Opener($e){ ,@('invoke',$e) }\nfunction Open($o){ $global:calls+='Open'; $global:opened=$true }\n"
            "function Views($all){ if($global:opened){ @('prev') } else { @('" + shown + "') } }\n"
            "function Draft($all){ 'd' }\n"
            "$root=$null; $frid='rid'; $views0=@('prev'); $draft0='d'; $fg0=[IntPtr]::new(1); $status='invoked'; $reason=''\n"
            + restore + "  Done $status $reason\n")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'restore.ps1'
            path.write_text(harness, encoding='utf-8-sig')
            done = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                   '-File', str(path)], capture_output=True, text=True, timeout=60)
        import json
        return json.loads(done.stdout.strip() or '{}'), done

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_input_during_the_restore_read_stops_before_focus_or_open(self):
        # Codex review r3 P2: the check must sit right before the action, after slow reads.
        for navigated in (False, True):
            with self.subTest(navigated=navigated):
                answer, done = self.restore_run(navigated)
                self.assertTrue(answer, done.stdout + done.stderr)
                self.assertEqual([], answer['calls'], 'acted after the owner returned')
                self.assertIn('input:', answer['reason'])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_restore_gives_back_only_what_the_helper_itself_left(self):
        # Codex 16:37 #3: another program changed the view, focus or foreground (idle unchanged): leave it.
        for case, kwargs, calls in (('view', dict(shown='third'), []),
                                    ('focus', dict(focused='rid-other'), []),
                                    ('foreground', dict(left_fg=3), [])):
            with self.subTest(case=case):
                answer, done = self.restore_run(True, returns=False, **kwargs)
                self.assertEqual('invoked', answer.get('status'), done.stdout + done.stderr)
                self.assertEqual(calls, answer['calls'])
                self.assertEqual('changed:' + case, answer['skipped'])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_a_controller_that_exits_before_or_inside_the_last_restore_reads_stops_the_restore(self):
        # CHỐT #360 (1), Codex early review 15/11 14:01: Mine checked the controller first and then read the UI
        # (All, Focused); a controller that exited inside those reads was not seen and focus was still given back.
        for navigated in (False, True):
            step = 'restore_view' if navigated else 'restore_focus'
            for gone in ('before', 'all:2', 'focused'):
                with self.subTest(navigated=navigated, gone=gone):
                    answer, done = self.restore_run(navigated, returns=False, gone=gone)
                    self.assertEqual('invoked', answer.get('status'), done.stdout + done.stderr)
                    self.assertEqual([], answer['calls'], 'acted after the controller had exited')
                    self.assertEqual('controller_gone:' + step, answer['skipped'])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_owner_still_away_gets_the_view_and_focus_back(self):
        for navigated in (False, True):
            with self.subTest(navigated=navigated):
                answer, done = self.restore_run(navigated, returns=False)
                self.assertEqual(['Open', 'SetFocus'] if navigated else ['SetFocus'], answer['calls'],
                                 done.stdout + done.stderr)
                self.assertEqual('invoked', answer['status'])

    def controller_restore_run(self, step, change='none', during='focused', result='invoked'):
        """Execute the real restore/Finish with file mutations during slow reads; no UIA or Win32 calls."""
        script = helper_script({})
        guard = script[script.index('function Guard($label){'):script.index('function Fence($label){')]
        ownership = script[script.index('function Mine('):script.index('try{\n  $procs')]
        finish = script[script.index('function Collapsed('):script.index('function Opener(')]
        restore = script[script.index('  # Give the screen back'):script.index('  Done $status $reason')]
        mutations = {
            'none': '',
            'replaced': "[IO.File]::WriteAllText($P.app_file,'{\"pid\":4243}')",
            'missing': '[IO.File]::Delete($P.app_file)',
            'malformed': "[IO.File]::WriteAllText($P.app_file,'{')",
            'pid_missing': "[IO.File]::WriteAllText($P.app_file,'{}')",
            'pid_invalid': "[IO.File]::WriteAllText($P.app_file,'{\"pid\":\"invalid\"}')",
            'pid_array': "[IO.File]::WriteAllText($P.app_file,'{\"pid\":[4242]}')",
            'pid_string': "[IO.File]::WriteAllText($P.app_file,'{\"pid\":\"4242\"}')",
            'path_missing': "$P.app_file=''",
            'ready': "[IO.File]::WriteAllText($P.ready_file,'{}')",
            'exit_in_app_read': '',
        }
        harness = (
            "$ErrorActionPreference='Stop'\n"
            "$P=[pscustomobject]@{mode='start';min_idle=120;parent_title='parent';parent_group='group';"
            "controller_pid=4242;app_file=(Join-Path $PSScriptRoot 'app.json');"
            "ready_file=(Join-Path $PSScriptRoot 'ready.json');intent_file=(Join-Path $PSScriptRoot 'intent.json')}\n"
            "[IO.File]::WriteAllText($P.app_file,'{\"pid\":4242}')\n"
            + ("[IO.File]::WriteAllText($P.intent_file,'preserved intent')\n" if step != 'finish' else '') +
            "Add-Type -TypeDefinition @'\nusing System;\npublic static class TDA {\n" + CONTROLLER_STUB +
            " public static System.Collections.Generic.List<string> Calls=new System.Collections.Generic.List<string>();\n"
            " public static double Idle(){ return 130; }\n public static bool Desktop(){ return true; }\n"
            " public static IntPtr GetForegroundWindow(){ return new IntPtr(2); }\n"
            " public static bool SetForegroundWindow(IntPtr h){ Calls.Add(\"SetForegroundWindow\"); return true; }\n}\n'@\n"
            "$out=[ordered]@{navigated=$" + ('true' if step == 'view' else 'false') + ";intent=$"
            + ('false' if step == 'finish' else 'true') + ";"
            "group_expanded=$" + ('true' if step in ('group', 'finish') else 'false') + ";group_restored=$null;restore_skipped=$null}\n"
            "$script:last=$null; $script:acted=1; $script:foreign=$null; $script:changed=$false; $global:opened=$false\n"
            "$script:leftFocus='rid-left'; $script:leftFg=[IntPtr]::new(2)\n"
            "function Done($s,$r){ [Console]::Out.Write((@{status=$s;reason=$r;calls=@([TDA]::Calls.ToArray());"
            "skipped=$out.restore_skipped;intent=$out.intent;"
            "intent_text=$(if([IO.File]::Exists($P.intent_file)){[IO.File]::ReadAllText($P.intent_file)}else{$null});"
            "app_text=$(if($P.app_file -and [IO.File]::Exists($P.app_file)){[IO.File]::ReadAllText($P.app_file)}else{$null});"
            "controller_live=[TDA]::Alive();changed=$script:changed;ready=(Test-Path -LiteralPath $P.ready_file)}"
            "|ConvertTo-Json -Compress)); exit 0 }\n"
            + guard + ownership + finish +
            "function Change($where){ if($where -eq '" + during + "' -and -not $script:changed){ "
            "$script:changed=$true; " + mutations[change] + " } }\n"
            "$el=[pscustomobject]@{Name='el'}\n"
            "$el|Add-Member -MemberType ScriptMethod -Name SetFocus -Value { [TDA]::Calls.Add('SetFocus') }\n"
            "$pat=[pscustomobject]@{Current=[pscustomobject]@{ExpandCollapseState='Expanded'}}\n"
            "$pat|Add-Member -MemberType ScriptMethod -Name Collapse -Value { [TDA]::Calls.Add('Collapse') }\n"
            "$el|Add-Member -MemberType ScriptMethod -Name GetCurrentPattern -Value { param($patternId) Change 'pattern'; $pat }\n"
            "function All($r){ Change 'all'; ,@($el) }\n"
            "function Rid($e){ '" + ('rid' if step == 'focus' else 'other') + "' }\n"
            "function Focused(){ Change 'focused'; 'rid-left' }\n"
            "function Entry($all,$title){ ,@($el) }\nfunction GroupButtons($all,$title){ ,@($el) }\n"
            "function Opener($e){ Change 'opener'; ,@('invoke',$e) }\n"
            "function Open($o){ [TDA]::Calls.Add('Open'); $global:opened=$true }\n"
            "function Views($all){ if($global:opened){ @('prev') }else{ @('parent') } }\n"
            "function Draft($all){ 'd' }\nfunction Left(){ }\nfunction Blocked($all){ $null }\n"
            "$root=$null; $EC='ec'; $frid='rid'; $views0=@('prev'); $draft0='d'; $fg0=[IntPtr]::new("
            + ('1' if step == 'foreground' else '2') + "); $status='" + result + "'; $reason='preserved result'\n"
            + ("function Get-Content { param([string]$LiteralPath,[switch]$Raw,[string]$Encoding) "
               "$v=Microsoft.PowerShell.Management\\Get-Content @PSBoundParameters; [TDA]::Gone=$true; $v }\n"
               if change == 'exit_in_app_read' else '')
            + ("Finish $status $reason\n" if step == 'finish' else restore + "  Done $status $reason\n"))
        return self.ps_run(harness)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_replaced_controller_during_restore_reads_stops_each_remaining_action(self):
        # A live pinned process is insufficient when a new controller owns the project after a slow read.
        for step, reads in (('view', ('opener', 'focused')), ('group', ('pattern', 'focused')),
                            ('focus', ('all', 'focused')), ('foreground', ('focused',))):
            for during in reads:
                with self.subTest(step=step, during=during):
                    answer, done = self.controller_restore_run(step, 'replaced', during)
                    self.assertEqual(0, done.returncode, done.stderr)
                    self.assertTrue(answer['changed'])
                    self.assertEqual(4243, json.loads(answer['app_text'])['pid'])
                    self.assertTrue(answer['controller_live'])
                    self.assertEqual([], answer['calls'], 'acted after the app controller changed')
                    self.assertEqual('fence_controller:restore_' + step, answer['skipped'])
                    self.assertEqual(('invoked', 'preserved result', True, 'preserved intent'),
                                     (answer['status'], answer['reason'], answer['intent'], answer['intent_text']))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_missing_or_invalid_controller_record_stops_restore_without_changing_start_result(self):
        for change, reason in (('missing', 'fence_app_unreadable'), ('malformed', 'fence_app_unreadable'),
                               ('path_missing', 'fence_app_unreadable'), ('pid_missing', 'fence_controller'),
                               ('pid_invalid', 'fence_controller'), ('pid_array', 'fence_controller'),
                               ('pid_string', 'fence_controller')):
            with self.subTest(change=change):
                answer, done = self.controller_restore_run('focus', change, result='uncertain')
                self.assertEqual(0, done.returncode, done.stderr)
                self.assertEqual([], answer['calls'])
                self.assertEqual(reason + ':restore_focus', answer['skipped'])
                self.assertEqual(('uncertain', 'preserved result', True, 'preserved intent'),
                                 (answer['status'], answer['reason'], answer['intent'], answer['intent_text']))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_restore_accepts_unchanged_controller_after_start_even_when_ready_arrives(self):
        for step, action in (('view', 'Open'), ('group', 'Collapse'), ('focus', 'SetFocus'),
                             ('foreground', 'SetForegroundWindow'), ('finish', 'Collapse')):
            with self.subTest(step=step):
                status = 'manual' if step == 'finish' else 'invoked'
                answer, done = self.controller_restore_run(step, 'ready', result=status)
                self.assertEqual(0, done.returncode, done.stderr)
                self.assertTrue(answer['ready'])
                self.assertEqual([action], answer['calls'])
                self.assertIsNone(answer['skipped'])
                expected = (('manual', 'preserved result', False, None) if step == 'finish'
                            else ('invoked', 'preserved result', True, 'preserved intent'))
                self.assertEqual(expected,
                                 (answer['status'], answer['reason'], answer['intent'], answer['intent_text']))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_early_group_restore_stops_when_controller_changes_during_pattern_lookup(self):
        answer, done = self.controller_restore_run('finish', 'replaced', 'pattern', result='manual')
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual(4243, json.loads(answer['app_text'])['pid'])
        self.assertEqual([], answer['calls'])
        self.assertEqual('fence_controller:restore_group', answer['skipped'])
        self.assertEqual(('manual', 'preserved result', False, None),
                         (answer['status'], answer['reason'], answer['intent'], answer['intent_text']))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_restore_rechecks_pinned_controller_after_reading_app_record(self):
        answer, done = self.controller_restore_run('focus', 'exit_in_app_read')
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual([], answer['calls'])
        self.assertEqual('controller_gone:restore_focus', answer['skipped'])
        self.assertFalse(answer['controller_live'])

    def ps_run(self, body):
        """Run a PowerShell harness file; return (json answer, completed process)."""
        import json
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'h.ps1'
            path.write_text(body, encoding='utf-8-sig')
            done = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                   '-File', str(path)], capture_output=True, timeout=60)
        out = done.stdout.decode('utf-8', 'replace').strip()
        return (json.loads(out) if out else {}), done

    def guard_run(self, idle, desktop=True, budget_in=1.0, label='invoke'):
        script = helper_script({})
        guard = script[script.index('function Now('):script.index('function Fence($label){')]
        harness = (
            "$ErrorActionPreference='Stop'\n"
            "$P=[pscustomobject]@{mode='start';min_idle=120;force=$true;quiet=1.5;budget_until=0}\n"
            "Add-Type -TypeDefinition @'\nusing System;\npublic static class TDA {\n" + CONTROLLER_STUB +
            " public static double Idle(){ return " + str(idle) + "; }\n"
            " public static bool Desktop(){ return " + ('true' if desktop else 'false') + "; }\n}\n'@\n"
            "$out=[ordered]@{intent=$false;navigated=$false;input_seen=$false;waited=$null;restore_skipped=$null}\n"
            "$script:last=$null; $script:acted=$null; $script:t0=([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()/1000.0)\n"
            "function Done($s,$r){ [Console]::Out.Write((@{status=$s;reason=$r;out=$out}|ConvertTo-Json -Compress)); exit 0 }\n"
            + guard +
            "$P.budget_until=(Now)+" + str(budget_in) + "\n"
            "$t=[Diagnostics.Stopwatch]::StartNew(); Guard '" + label + "'\n"
            "[Console]::Out.Write((@{status='went';ms=$t.ElapsedMilliseconds;out=$out}|ConvertTo-Json -Compress))\n")
        return self.ps_run(harness)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_force_guard_prefers_quiet_then_goes_on_when_the_budget_ends(self):
        # CHỐT #327 W1 path B: the owner keeps typing (idle 0.2 s); the helper waits only inside its budget.
        answer, done = self.guard_run(idle=0.2, budget_in=1.0)
        self.assertEqual('went', answer.get('status'), done.stdout + done.stderr)
        self.assertGreaterEqual(answer['ms'], 800)
        self.assertTrue(answer['out']['input_seen'])
        quiet, done = self.guard_run(idle=5.0, budget_in=10.0)
        self.assertEqual('went', quiet.get('status'), done.stdout + done.stderr)
        self.assertLess(quiet['ms'], 800)
        self.assertFalse(quiet['out']['input_seen'])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_force_guard_still_stops_on_a_locked_desktop(self):
        answer, done = self.guard_run(idle=5.0, desktop=False)
        self.assertEqual('busy', answer.get('status'), done.stdout + done.stderr)
        self.assertIn('desktop_unavailable:', answer['reason'])

    def force_restore_run(self, idle, acted_ago):
        script = helper_script({})
        guard = script[script.index('function Now('):script.index('function Fence($label){')]
        restore = script[script.index('  # Give the screen back'):script.index('  Done $status $reason')]
        harness = (
            "$ErrorActionPreference='Stop'\n"
            "$P=[pscustomobject]@{mode='start';min_idle=120;force=$true;quiet=1.5;budget_until=0;parent_title='parent';"
            "controller_pid=4242;app_file=(Join-Path $PSScriptRoot 'app.json')}\n"
            "[IO.File]::WriteAllText($P.app_file,'{\"pid\":4242}')\n"
            "Add-Type -TypeDefinition @'\nusing System;\npublic static class TDA {\n" + CONTROLLER_STUB +
            " public static double Idle(){ return " + str(idle) + "; }\n"
            " public static bool Desktop(){ return true; }\n"
            " public static IntPtr GetForegroundWindow(){ return new IntPtr(2); }\n"
            " public static bool SetForegroundWindow(IntPtr h){ return true; }\n}\n'@\n"
            "$out=[ordered]@{navigated=$true;intent=$true;input_seen=$false;restore_skipped=$null}\n"
            "$script:last=$null; $script:t0=0; $global:calls=@(); $global:opened=$false\n"
            "$script:leftFocus='rid-left'; $script:leftFg=[IntPtr]::new(2); $global:focused='rid-left'\n"
            "$script:acted=([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()/1000.0)-" + str(acted_ago) + "\n"
            "function Done($s,$r){ [Console]::Out.Write((@{status=$s;reason=$r;calls=@($global:calls);skipped=$out.restore_skipped}|ConvertTo-Json -Compress)); exit 0 }\n"
            + guard +
            "$el=[pscustomobject]@{Name='el'}\n"
            "$el|Add-Member -MemberType ScriptMethod -Name SetFocus -Value { $global:calls+='SetFocus' }\n"
            "function All($r){ return @($el) }\nfunction Rid($e){ 'rid' }\nfunction Entry($all,$title){ ,@($el) }\n"
            "function Focused(){ $global:focused }\nfunction Left(){ }\nfunction Blocked($all){ $null }\n"
            + script[script.index('function Mine('):script.index('try{\n  $procs')] +
            "function Opener($e){ ,@('invoke',$e) }\nfunction Open($o){ $global:calls+='Open'; $global:opened=$true }\n"
            "function Views($all){ if($global:opened){ @('prev') } else { @('parent') } }\n"
            "function Draft($all){ 'd' }\n"
            "$root=$null; $frid='rid'; $views0=@('prev'); $draft0='d'; $fg0=[IntPtr]::new(1); $status='invoked'; $reason=''\n"
            + restore + "  Done $status $reason\n")
        return self.ps_run(harness)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_force_restore_is_skipped_once_the_owner_acted_after_the_helper(self):
        answer, done = self.force_restore_run(idle=1.0, acted_ago=5.0)
        self.assertEqual('invoked', answer.get('status'), done.stdout + done.stderr)
        self.assertEqual([], answer['calls'])
        self.assertIn('user_active:restore', answer['skipped'])
        away, done = self.force_restore_run(idle=10.0, acted_ago=5.0)
        self.assertEqual(['Open', 'SetFocus'], away['calls'], done.stdout + done.stderr)

    def open_run(self, invoke_supported=True, invoke_throws=False):
        """Run the real Opener/Open with a stub element (InvokePattern and SelectionItemPattern)."""
        script = helper_script({})
        block = script[script.index('function Opener('):script.index('function PaneOf(')]
        harness = (
            "$ErrorActionPreference='Stop'\n"
            "$IV='invoke-pattern'; $global:calls=@()\n"
            "Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes\n"
            "function Guard($label){ $global:calls+='Guard' }\n"
            "$inv=[pscustomobject]@{}; $inv|Add-Member -MemberType ScriptMethod -Name Invoke -Value { $global:calls+='Invoke'"
            + ("; throw 'invoke failed'" if invoke_throws else "") + " }\n"
            "$sel=[pscustomobject]@{}; $sel|Add-Member -MemberType ScriptMethod -Name Select -Value { $global:calls+='Select' }\n"
            "$e=[pscustomobject]@{}; $e|Add-Member -MemberType ScriptMethod -Name GetCurrentPattern -Value { param($p) "
            "if($p -eq 'invoke-pattern'){ " + ("return $inv" if invoke_supported else "throw 'unsupported'") + " }; return $sel }\n"
            + block +
            "$o=Opener $e; $err=$null; try{ Open $o }catch{ $err='error' }\n"
            "[Console]::Out.Write((@{kind=$o[0];calls=@($global:calls);err=$err}|ConvertTo-Json -Compress))\n")
        return self.ps_run(harness)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_open_picks_its_pattern_first_and_never_selects_after_a_failed_invoke(self):
        # Codex 20:09 #1: Open fell back to Guard (which may wait) and Select after an Invoke error.
        answer, done = self.open_run(invoke_throws=True)
        self.assertEqual(('invoke', ['Invoke'], 'error'), (answer.get('kind'), answer.get('calls'), answer.get('err')),
                         done.stdout + done.stderr)
        answer, done = self.open_run(invoke_supported=False)
        self.assertEqual(('select', ['Select']), (answer.get('kind'), answer.get('calls')), done.stdout + done.stderr)
        script = helper_script({})
        opener = script[script.index('function Opener('):script.index('function PaneOf(')]
        self.assertNotIn('Guard', opener)

    @staticmethod
    def ctl_source(script):
        """The helper's real controller check (CHỐT #360), for harnesses that run a block which calls it."""
        return script[script.index('function Ctl($label){'):script.index('function Fence($label){')]

    def open_mode_run(self, blocked_at, gone_at=0):
        """Run the real mode=open block (owner's "Mở đúng chat Claude") with stubs; Blocked answers a dialog
        on its N-th call (0 = never). The parent row sits in a collapsed project group. gone_at=N: the
        controller is found exited at the N-th controller check."""
        script = helper_script({})
        block = script[script.index("  if($P.mode -eq 'open'){\n    # Owner pressed"):script.index("  Guard 'start'")]
        harness = (
            "$ErrorActionPreference='Stop'\n"
            "$P=[pscustomobject]@{mode='open';parent_title='p';parent_group='g'}\n"
            "Add-Type -TypeDefinition @'\nusing System;\npublic static class TDA {\n" + CONTROLLER_STUB +
            " public static int Fronts=0; public static bool SetForegroundWindow(IntPtr h){ Fronts++; return true; }\n}\n'@\n"
            "$global:expanded=0; $global:opened=0; $global:blockedCalls=0; $hwnd=[IntPtr]::new(5); $root=$null; $EC='ec'\n"
            "function Done($s,$r){ [Console]::Out.Write((@{status=$s;reason=$r;expanded=$global:expanded;opened=$global:opened;"
            "fronts=[TDA]::Fronts}|ConvertTo-Json -Compress)); exit 0 }\n"
            "function All($r){ ,@() }\n"
            "function Entry($all,$title){ if($global:expanded){ ,@('row') } else { ,@() } }\n"
            "$pat=[pscustomobject]@{}; $pat|Add-Member -MemberType ScriptMethod -Name Expand -Value { $global:expanded++ }\n"
            "$grp=[pscustomobject]@{}; $grp|Add-Member -MemberType ScriptMethod -Name GetCurrentPattern -Value { param($x) $pat }\n"
            "function GroupButtons($all,$leaf){ ,@($grp) }\nfunction Collapsed($g){ $global:expanded -eq 0 }\n"
            "function Blocked($all){ $global:blockedCalls++; if($global:blockedCalls -eq " + str(blocked_at) + "){ "
            "return 'security_or_modal_dialog:dialog' }; return $null }\n"
            "function Opener($e){ ,@('invoke',$e) }\nfunction Open($o){ $global:opened++ }\n"
            "function Views($all){ if($global:opened){ @('p') } else { @('x') } }\n"
            "function Start-Sleep { }\n"
            "[TDA]::GoneAt=" + str(gone_at) + "\n"
            + self.ctl_source(script) + block + "Done 'none' ''\n")
        return self.ps_run(harness)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_open_mode_stops_before_each_ui_change_once_the_controller_has_exited(self):
        # CHỐT #360 (1): the owner's "open the right chat" helper also ends when its TraoDoi view is gone.
        for gone_at, expected in ((1, (0, 0, 0)), (2, (1, 0, 0)), (3, (1, 1, 0))):
            with self.subTest(gone_at=gone_at):
                answer, done = self.open_mode_run(0, gone_at=gone_at)
                self.assertEqual('manual', answer.get('status'), done.stdout + done.stderr)
                self.assertIn('controller_gone:open_', answer['reason'])
                self.assertEqual(expected, (answer['expanded'], answer['opened'], answer['fronts']))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_open_mode_checks_for_dialogs_before_expand_open_and_foreground(self):
        # Codex 21:16: mode=open expanded the project group before its only Blocked check and foregrounded
        # Claude after a wait without checking again.
        for blocked_at, expected in ((1, (0, 0, 0)), (2, (1, 0, 0)), (3, (1, 1, 0))):
            with self.subTest(blocked_at=blocked_at):
                answer, done = self.open_mode_run(blocked_at)
                self.assertEqual('manual', answer.get('status'), done.stdout + done.stderr)
                self.assertIn('security_or_modal_dialog', answer['reason'])
                self.assertEqual(expected, (answer['expanded'], answer['opened'], answer['fronts']))
        answer, done = self.open_mode_run(0)
        self.assertEqual(('opened', 1, 1, 1), (answer.get('status'), answer.get('expanded'), answer.get('opened'),
                                               answer.get('fronts')), done.stdout + done.stderr)

    def blocked_run(self, items, tops=1):
        """Run the real Blocked on fake UIA elements (name, control type, localized type) and a Tops count."""
        script = helper_script({})
        block = script[script.index('function Blocked('):script.index('function Gate(')]
        rows = ";".join("[pscustomobject]@{Current=[pscustomobject]@{Name='%s';ControlType=$T::%s;LocalizedControlType='%s'}}"
                        % item for item in items)
        harness = (
            "$ErrorActionPreference='Stop'\nAdd-Type -AssemblyName UIAutomationClient, UIAutomationTypes\n"
            "$T=[System.Windows.Automation.ControlType]\n"
            "function Tops(){ " + str(tops) + " }\n"
            + block +
            "$all=@(" + rows + ")\n"
            "[Console]::Out.Write((@{blocked=(Blocked $all)}|ConvertTo-Json -Compress))\n")
        return self.ps_run(harness)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_a_dialog_trust_prompt_or_second_claude_window_blocks_every_ui_action(self):
        # Codex 20:09 #2 / SPEC path B: "không có modal hay Trust" right before each action.
        normal = [('Start', 'Button', 'button'), ('Load later messages', 'Button', 'button'), ('x', 'Group', 'group')]
        answer, done = self.blocked_run(normal)
        self.assertIsNone(answer.get('blocked', 'missing'), done.stdout + done.stderr)
        for case, items, tops in (
                ('trust', normal + [('Trust workspace', 'Button', 'button')], 1),
                ('allow', normal + [('Allow once', 'Button', 'button')], 1),
                ('dialog', normal + [('', 'Pane', 'dialog')], 1),
                ('inner window', normal + [('Save', 'Window', 'window')], 1),
                ('second window', normal, 2)):
            with self.subTest(case=case):
                answer, done = self.blocked_run(items, tops)
                self.assertTrue((answer.get('blocked') or '').startswith('security_or_modal_dialog'),
                                done.stdout + done.stderr)

    def lock_run(self, body):
        """Compile the helper's real TDA class and run a snippet against it."""
        script = helper_script({})
        start = script.index("Add-Type -TypeDefinition @'")
        types = script[start:script.index("'@\n", start) + 3]
        return self.ps_run("$ErrorActionPreference='Stop'\n" + types + body)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_a_locked_or_inactive_session_is_never_an_available_desktop(self):
        # Runtime r7k on 128cd7b (15/11 01:25): Windows 10 locked with LockApp in front, OpenInputDesktop still
        # succeeded, so the helper opened the parent chat and on the 60 s retry pressed Start while locked.
        # The session state (WTSSessionInfoEx) said LOCK. Unlock = active session AND flags UNLOCK; else not free.
        answer, done = self.lock_run(
            "$r=@{unlocked=[TDA]::Free(1,0,1);locked=[TDA]::Free(1,0,0);unknown=[TDA]::Free(1,0,-1);"
            "disconnected=[TDA]::Free(1,4,1);connected=[TDA]::Free(1,1,1);badlevel=[TDA]::Free(0,0,1)}\n"
            "[Console]::Out.Write(($r|ConvertTo-Json -Compress))\n")
        self.assertEqual(dict(unlocked=True, locked=False, unknown=False, disconnected=False, connected=False,
                              badlevel=False), answer, done.stdout + done.stderr)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_a_short_or_missing_session_buffer_reads_as_unknown(self):
        # Codex 01:44: Session() reads up to offset 16; a buffer shorter than 20 bytes must read as unknown.
        answer, done = self.lock_run(
            "$p=[Runtime.InteropServices.Marshal]::AllocHGlobal(24)\n"
            "foreach($o in 0,4,8,12,16,20){ [Runtime.InteropServices.Marshal]::WriteInt32($p,$o,0) }\n"
            "[Runtime.InteropServices.Marshal]::WriteInt32($p,0,1); [Runtime.InteropServices.Marshal]::WriteInt32($p,8,1)\n"
            "[Runtime.InteropServices.Marshal]::WriteInt32($p,16,1)\n"
            "$r=@{full=([TDA]::Read($p,24) -join ',');exact=([TDA]::Read($p,20) -join ',');short=([TDA]::Read($p,16) -join ',');"
            "none=([TDA]::Read([IntPtr]::Zero,24) -join ',')}\n"
            "[Runtime.InteropServices.Marshal]::FreeHGlobal($p)\n"
            "[Console]::Out.Write(($r|ConvertTo-Json -Compress))\n")
        self.assertEqual(dict(full='1,1,0,1', exact='1,1,0,1', short='-1,-1,-1,-1', none='-1,-1,-1,-1'), answer,
                         done.stdout + done.stderr)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_the_session_state_is_read_for_this_very_session(self):
        # The first probe read the WTSINFOEXW union at offset 4 and got session 0; the union is 8-byte aligned.
        answer, done = self.lock_run(
            "$s=[TDA]::Session(); [Console]::Out.Write((@{level=$s[0];session=$s[1];mine="
            "[Diagnostics.Process]::GetCurrentProcess().SessionId}|ConvertTo-Json -Compress))\n")
        self.assertEqual(1, answer.get('level'), done.stdout + done.stderr)
        self.assertEqual(answer['mine'], answer['session'], answer)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell and Tk')
    def test_counting_claude_windows_never_waits_on_the_blocked_traodoi_window(self):
        # Runtime r5b1/r5b1b on 0eed1be (14/11 23:21, 23:37): the GUI runs the helper on its Tk thread, so the
        # TraoDoi window stops answering; Tops() enumerated every top-level window through UIA and waited
        # 15 s on that window in each Gate, and the helper hit its 90 s timeout ("lost"). Measured: 0.14 s vs
        # 15.07 s with a blocked Tk window. The count must not touch other windows at all.
        import subprocess
        import time
        tk = subprocess.Popen([sys.executable, '-c', (
            "import os, tkinter as tk, time, sys\n"
            "root = tk.Tk(); root.title('blocked-traodoi-like'); root.geometry('160x60+40+40')\n"
            "second = tk.Toplevel(root); second.title('second'); second.geometry('160x60+60+120')\n"
            "root.update(); print('ready', os.getpid(), flush=True); time.sleep(40)\n")], stdout=subprocess.PIPE)
        try:
            ready, owner = tk.stdout.readline().split()  # a venv python.exe is a launcher: use the Tk process id
            self.assertEqual(b'ready', ready)
            time.sleep(1.0)  # the Tk thread is now blocked, exactly like the GUI while it waits on the helper
            script = helper_script({})
            types = script[script.index("Add-Type -TypeDefinition @'"):script.index("'@\n", script.index("Add-Type -TypeDefinition @'")) + 3]
            tops = script[script.index('function Tops('):script.index('function Blocked(')]
            harness = (
                "$ErrorActionPreference='Stop'\nAdd-Type -AssemblyName UIAutomationClient,UIAutomationTypes\n" + types +
                "$claudePid=" + owner.decode() + "\n" + tops +
                "$sw=[Diagnostics.Stopwatch]::StartNew(); $n=Tops\n"
                "[Console]::Out.Write((@{tops=$n;seconds=$sw.Elapsed.TotalSeconds}|ConvertTo-Json -Compress))\n")
            answer, done = self.ps_run(harness)
        finally:
            tk.kill()
            tk.wait()
        self.assertEqual(2, answer.get('tops'), done.stdout + done.stderr)  # both visible windows of that process
        self.assertLess(answer['seconds'], 3.0, answer)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell and Tk')
    def test_reading_focus_never_waits_on_a_foreground_window_that_does_not_answer(self):
        # Same cause as above (measured 14/11 23:47): when the owner's foreground window is TraoDoi's own Tk
        # window, blocked while it waits on the helper, UIA FocusedElement waited 30.14 s. The helper reads
        # focus at the start, after each action (Left) and before each restore (Mine): unknown, not a wait.
        import subprocess
        import time
        tk = subprocess.Popen([sys.executable, '-c', (
            "import tkinter as tk, time\n"
            "root = tk.Tk(); root.title('focused-blocked'); root.geometry('200x70+70+70')\n"
            "entry = tk.Entry(root); entry.pack()\n"
            "root.attributes('-topmost', True); root.focus_force(); entry.focus_set(); root.update()\n"
            "print('ready', flush=True); time.sleep(40)\n")], stdout=subprocess.PIPE)
        try:
            self.assertEqual(b'ready', tk.stdout.readline().strip())
            time.sleep(1.0)
            script = helper_script({})
            start = script.index("Add-Type -TypeDefinition @'")
            types = script[start:script.index("'@\n", start) + 3]
            focus = (script[script.index('function Rid('):script.index('function Sha(')]
                     + script[script.index('function Focused('):script.index('function Same(')]
                     + script[script.index('function FocusNow('):script.index('function Left(')])
            harness = (
                "$ErrorActionPreference='Stop'\nAdd-Type -AssemblyName UIAutomationClient,UIAutomationTypes\n" + types + focus +
                "$sw=[Diagnostics.Stopwatch]::StartNew(); $a=Focused; $b=FocusNow\n"
                "[Console]::Out.Write((@{focused=$a;now=$b;seconds=$sw.Elapsed.TotalSeconds}|ConvertTo-Json -Compress))\n")
            answer, done = self.ps_run(harness)
        finally:
            tk.kill()
            tk.wait()
        self.assertLess(answer.get('seconds', 99), 3.0, done.stdout + done.stderr)
        self.assertEqual((None, None), (answer.get('focused'), answer.get('now')), answer)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_a_dialog_before_or_after_the_intent_is_never_pressed(self):
        answer, done = self.invoke_run(ready_at_idle_call=0, blocked_at=1)
        self.assertEqual((0, 'manual', False), (answer.get('pressed'), answer.get('status'), answer.get('intent')),
                         done.stdout + done.stderr)
        self.assertIn('security_or_modal_dialog', answer['reason'])
        answer, done = self.invoke_run(ready_at_idle_call=0, blocked_at=2)
        self.assertEqual((0, 'uncertain', True), (answer.get('pressed'), answer.get('status'), answer.get('intent')),
                         done.stdout + done.stderr)

    def invoke_run(self, ready_at_idle_call, budget_in=1.0, same=True, same_after=True, ready_in_same=0, blocked_at=0,
                   gone_at=0, lookup='', app=False):
        """Run the real invoke block (Guard, Fence, intent, Invoke) with a stub card and a temp READY file.

        TDA.Idle creates ready.json on its N-th call (0 = never), so READY can arrive inside the wait;
        the N-th Same (the slow UIA card read) can create it too (ready_in_same).
        CHỐT #360: gone_at=N makes the N-th controller check find the controller exited; lookup is a
        PowerShell snippet run inside the card's pattern lookup (GetCurrentPattern), where 'READY', 'APP' and
        'INTENT' stand for the temp file paths; app=True binds the request to a temp app file whose pid is
        the controller's.
        """
        import tempfile
        script = helper_script({})
        guard = script[script.index('function Now('):script.index('function All($r){')]
        block = script[script.index('  $fence=$null\n'):script.index('  # Give the screen back')]
        folder = tempfile.mkdtemp()
        ready, intent, app_file = Path(folder)/'ready.json', Path(folder)/'start-intent.json', Path(folder)/'app.json'
        expected = dict(claude_session='parent', codex_session='codex', binding_revision=4)
        app_file.write_text(json.dumps(dict(expected, pid=4242, channel='work')), encoding='utf-8')
        lookup = lookup.replace('READY', str(ready)).replace('APP', str(app_file)).replace('INTENT', str(intent))
        harness = (
            "$ErrorActionPreference='Stop'\n"
            "$P=[pscustomobject]@{mode='start';min_idle=120;force=$true;quiet=1.5;budget_until=0;deadline=$null;"
            "app_file='" + (str(app_file) if app else '') + "';controller_pid=4242;"
            "app_expected=(ConvertFrom-Json '" + json.dumps(expected) + "');"
            "ready_file='" + str(ready) + "';intent_file='" + str(intent) + "';card_title='c';"
            "request_id='r';attempt_id='a';parent_title='p'}\n"
            "Add-Type -TypeDefinition @'\nusing System;\npublic static class TDA {\n" + CONTROLLER_STUB +
            " public static int Calls=0; public static int ReadyAt=" + str(ready_at_idle_call) + ";\n"
            " public static double Idle(){ Calls++; if(ReadyAt>0 && Calls==ReadyAt){ System.IO.File.WriteAllText(@\""
            + str(ready) + "\",\"{}\"); } return 0.2; }\n"
            " public static bool Desktop(){ return true; }\n"
            " public static IntPtr GetForegroundWindow(){ return new IntPtr(2); }\n}\n'@\n"
            "$out=[ordered]@{intent=$false;navigated=$false;input_seen=$false;waited=$null;restore_skipped=$null;build='b'}\n"
            "$script:last=$null; $script:acted=$null; $script:t0=([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()/1000.0)\n"
            "$global:pressed=0; $global:sameCalls=0; $global:lookups=0; [TDA]::GoneAt=" + str(gone_at) + "\n"
            "function Done($s,$r){ [Console]::Out.Write((@{status=$s;reason=$r;pressed=$global:pressed;intent=$out.intent;"
            "lookups=$global:lookups;intent_file=(Test-Path -LiteralPath $P.intent_file)}|ConvertTo-Json -Compress)); exit 0 }\n"
            + guard +
            "$global:blockedCalls=0; function All($r){ ,@() }\n"
            "function Blocked($all){ $global:blockedCalls++; if($global:blockedCalls -eq " + str(blocked_at) + "){ "
            "return 'security_or_modal_dialog:Trust workspace' }; return $null }\n"
            "function Same($e){ $global:sameCalls++; if($global:sameCalls -eq " + str(ready_in_same) + "){ "
            "[IO.File]::WriteAllText('" + str(ready) + "','{}') }; if($global:sameCalls -eq 1){ return $" + ('true' if same else 'false')
            + " }; return $" + ('true' if same_after else 'false') + " }\n"
            "function Focused(){ 'f' }\nfunction Left(){ }\n"
            "$pat=[pscustomobject]@{}; $pat|Add-Member -MemberType ScriptMethod -Name Invoke -Value { $global:pressed++ }\n"
            "$start=[pscustomobject]@{Current=[pscustomobject]@{IsOffscreen=$false}}\n"
            "$start|Add-Member -MemberType ScriptMethod -Name GetCurrentPattern -Value { param($p) $global:lookups++; "
            + lookup + " $pat }\n"
            "$IV=$null; $match=@($start)\n"
            "$P.budget_until=(Now)+" + str(budget_in) + "\n"
            + block + "Done $status $reason\n")
        return self.ps_run(harness)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_a_controller_that_exited_stops_the_press_before_and_after_the_intent(self):
        # CHỐT #360 (1), counterexample of 15/11 (orphan-controller-repro): the TraoDoi view exited while its
        # helper still ran; the helper went on and pressed Start.
        answer, done = self.invoke_run(ready_at_idle_call=0, gone_at=1)
        self.assertEqual((0, 'manual', False, False), (answer.get('pressed'), answer.get('status'), answer.get('intent'),
                                                       answer.get('intent_file')), done.stdout + done.stderr)
        self.assertEqual('controller_gone:invoke', answer['reason'])
        answer, done = self.invoke_run(ready_at_idle_call=0, gone_at=2)
        self.assertEqual((0, 'uncertain', True, True), (answer.get('pressed'), answer.get('status'), answer.get('intent'),
                                                        answer.get('intent_file')), done.stdout + done.stderr)
        self.assertEqual('controller_gone:invoke_after_intent', answer['reason'])  # kept unclear, never retried

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_the_app_of_the_project_must_still_be_this_controller(self):
        # CHỐT #360 (1): a newer TraoDoi view took the project over (another pid in the app file).
        answer, done = self.invoke_run(ready_at_idle_call=0, app=True)
        self.assertEqual((1, 'invoked'), (answer.get('pressed'), answer.get('status')), done.stdout + done.stderr)
        other = ("$j=Get-Content -LiteralPath 'APP' -Raw|ConvertFrom-Json; $j.pid=4243; "
                 "[IO.File]::WriteAllText('APP',($j|ConvertTo-Json -Compress));")
        answer, done = self.invoke_run(ready_at_idle_call=0, app=True, lookup=other)
        self.assertEqual((0, 'manual', False), (answer.get('pressed'), answer.get('status'), answer.get('intent')),
                         done.stdout + done.stderr)
        self.assertEqual('fence_controller:invoke', answer['reason'])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_a_change_inside_the_start_pattern_lookup_is_never_pressed(self):
        # CHỐT #360 (2), counterexample of 15/11 (final-lookup-repro): READY created inside GetCurrentPattern,
        # which ran after the last Gate, was still invoked. The lookup now runs before the checks.
        changes = (('fence_ready:invoke', "[IO.File]::WriteAllText('READY','{}');"),
                   ('fence_deadline:invoke', "$script:P.deadline=1;"),
                   ('fence_binding:invoke', "$j=Get-Content -LiteralPath 'APP' -Raw|ConvertFrom-Json; $j.binding_revision=5; "
                                            "[IO.File]::WriteAllText('APP',($j|ConvertTo-Json -Compress));"))
        for reason, lookup in changes:
            with self.subTest(reason=reason):
                answer, done = self.invoke_run(ready_at_idle_call=0, app=True, lookup=lookup)
                self.assertEqual((0, 'manual', False, False), (answer.get('pressed'), answer.get('status'),
                                 answer.get('intent'), answer.get('intent_file')), done.stdout + done.stderr)
                self.assertEqual(reason, answer['reason'])
                self.assertEqual(1, answer['lookups'])
        answer, done = self.invoke_run(ready_at_idle_call=0, app=True)
        self.assertEqual((1, 'invoked', 1), (answer.get('pressed'), answer.get('status'), answer.get('lookups')),
                         done.stdout + done.stderr)  # one lookup, one press, nothing looked up after the intent

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_ready_arriving_inside_the_last_wait_is_never_pressed(self):
        # Codex 16:37 #1: the fences ran before the Guard wait; READY created during that wait was still pressed.
        answer, done = self.invoke_run(ready_at_idle_call=3)
        self.assertEqual(0, answer.get('pressed'), done.stdout + done.stderr)
        self.assertEqual('manual', answer['status'])
        self.assertIn('fence_ready:invoke', answer['reason'])
        self.assertIs(False, answer['intent'])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_a_changed_card_after_the_intent_is_kept_uncertain_and_never_pressed(self):
        answer, done = self.invoke_run(ready_at_idle_call=0, same=True, same_after=False)
        self.assertEqual(0, answer.get('pressed'), done.stdout + done.stderr)
        self.assertEqual('uncertain', answer['status'])
        self.assertIn('card_changed', answer['reason'])
        self.assertIs(True, answer['intent'])
        answer, done = self.invoke_run(ready_at_idle_call=0, same=False)
        self.assertEqual((0, 'manual', False), (answer.get('pressed'), answer.get('status'), answer.get('intent')),
                         done.stdout + done.stderr)
        answer, done = self.invoke_run(ready_at_idle_call=0)
        self.assertEqual((1, 'invoked'), (answer.get('pressed'), answer.get('status')), done.stdout + done.stderr)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_ready_arriving_in_the_slow_card_read_is_never_pressed(self):
        # Codex 18:11 #1: Same (a full UIA read) ran after the last Fence; READY created during it was pressed.
        answer, done = self.invoke_run(ready_at_idle_call=0, ready_in_same=2)
        self.assertEqual(0, answer.get('pressed'), done.stdout + done.stderr)
        self.assertEqual(('uncertain', True), (answer['status'], answer['intent']))
        self.assertIn('fence_ready:invoke_after_intent', answer['reason'])
        answer, done = self.invoke_run(ready_at_idle_call=0, ready_in_same=1)
        self.assertEqual((0, 'manual', False), (answer.get('pressed'), answer.get('status'), answer.get('intent')),
                         done.stdout + done.stderr)
        self.assertIn('fence_ready:invoke', answer['reason'])

    def controller_run(self, wrong=False):
        """Compile the helper's REAL TDA class (no stub) and let it pin a real, disposable controller process:
        a Python child that prints its own PID and creation time, then exits when a flag file appears."""
        import subprocess
        import tempfile
        script = helper_script({})
        first = script.index("Add-Type -TypeDefinition @'")
        types = script[first:script.index("'@\n", first) + 3]
        fence = script[script.index('function Ctl($label){'):script.index('function Tops(){')]
        folder = Path(tempfile.mkdtemp())
        code = ("import os,sys,time\nfrom pathlib import Path\nfrom traodoi_autostart import process_started\n"
                "print(os.getpid(), process_started(), flush=True)\n"
                "while not Path(sys.argv[1]).exists(): time.sleep(0.05)\n")
        child = subprocess.Popen([sys.executable, '-B', '-c', code, str(folder/'go')], stdout=subprocess.PIPE,
            stdin=subprocess.DEVNULL, cwd=str(Path(__file__).resolve().parent),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            # The PID the child reports about itself (sys.executable may be a venv launcher with another PID).
            pid, started = child.stdout.readline().decode('ascii').split()
            harness = (
                "$ErrorActionPreference='Stop'\n" + types +
                "$pin=[TDA]::Pin(" + pid + "," + (str(int(started) + 1) if wrong else started) + "); $before=[TDA]::Alive()\n"
                "[IO.File]::WriteAllText('" + str(folder/'go') + "','x')\n"
                "$limit=[DateTime]::UtcNow.AddSeconds(20)\n"
                "while((Get-Process -Id " + pid + " -ErrorAction SilentlyContinue) -and [DateTime]::UtcNow -lt $limit){ Start-Sleep -Milliseconds 50 }\n"
                "$exited=-not (Get-Process -Id " + pid + " -ErrorAction SilentlyContinue)\n"
                "$P=[pscustomobject]@{deadline=$null;ready_file='';app_file=''}\n" + fence +
                "[Console]::Out.Write((@{pin=$pin;before=$before;exited=$exited;after=[TDA]::Alive();fence=(Fence 'x')}|ConvertTo-Json -Compress))\n")
            return self.ps_run(harness)
        finally:
            (folder/'go').write_text('x')
            child.wait(timeout=20)
            child.stdout.close()

    @unittest.skipUnless(sys.platform == 'win32', 'Windows process handles')
    def test_the_real_pin_follows_one_live_process_and_never_a_wrong_identity(self):
        # CHỐT #360 (1): no stub here. The handle taken at the start tells a live controller from an exited one,
        # and a process with the same PID but another creation time (what a reused PID would be) is refused.
        answer, done = self.controller_run()
        self.assertEqual((True, True, True, False), (answer.get('pin'), answer.get('before'), answer.get('exited'),
                                                     answer.get('after')), done.stdout + done.stderr)
        self.assertEqual('controller_gone:x', answer['fence'])
        answer, done = self.controller_run(wrong=True)
        self.assertEqual((False, False, False), (answer.get('pin'), answer.get('before'), answer.get('after')),
                         done.stdout + done.stderr)
        self.assertEqual('controller_gone:x', answer['fence'])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_the_whole_helper_does_nothing_without_a_proven_live_controller(self):
        # CHỐT #360 (1): the complete, unmodified helper ends at its first step, before any UI read or action.
        import os
        import subprocess
        import tempfile
        cases = dict(missing={}, wrong_time=dict(controller_pid=os.getpid(), controller_started='1'),
                     not_numbers=dict(controller_pid='x', controller_started='y'),
                     no_such_process=dict(controller_pid=4, controller_started='1'))
        for name, extra in cases.items():
            with self.subTest(case=name), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/'helper.ps1'
                intent = Path(folder)/'start-intent.json'
                path.write_text(helper_script(dict(mode='start', card_title='c', intent_file=str(intent), **extra)),
                                encoding='utf-8-sig')
                done = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                    '-File', str(path)], capture_output=True, timeout=90,
                    env={key: value for key, value in os.environ.items() if key != 'TRAODOI_AUTOSTART_PARAMS'})
                answer = json.loads(done.stdout.decode('utf-8', 'replace').strip() or '{}')
                self.assertEqual(('manual', 'controller_unknown', False), (answer.get('status'), answer.get('reason'),
                                 answer.get('intent')), done.stdout + done.stderr)
                self.assertFalse(intent.exists())

    def findcard_run(self, ready_at_idle_call=0, ready_on_later=False):
        """Run the real Scrollers/Bottom/FindCard with stub panes, a stub "Load later" and a stub scroller."""
        import tempfile
        script = helper_script({})
        guard = script[script.index('function Now('):script.index('function All($r){')]
        block = script[script.index('function Scrollers('):script.index('function Focused(')]
        folder = tempfile.mkdtemp()
        ready = Path(folder)/'ready.json'
        harness = (
            "$ErrorActionPreference='Stop'\n"
            "$P=[pscustomobject]@{mode='start';min_idle=120;force=$true;quiet=1.5;budget_until=0;deadline=$null;"
            "app_file='';ready_file='" + str(ready) + "'}\n"
            "Add-Type -TypeDefinition @'\nusing System;\npublic static class TDA {\n" + CONTROLLER_STUB +
            " public static int Calls=0; public static int ReadyAt=" + str(ready_at_idle_call) + ";\n"
            " public static double Idle(){ Calls++; if(ReadyAt>0 && Calls==ReadyAt){ System.IO.File.WriteAllText(@\""
            + str(ready) + "\",\"{}\"); } return 0.2; }\n"
            " public static bool Desktop(){ return true; }\n}\n'@\n"
            "$out=[ordered]@{intent=$false;navigated=$false;input_seen=$false;waited=$null;restore_skipped=$null;scrolled=$false}\n"
            "$script:last=$null; $script:acted=$null; $script:t0=0\n"
            "$global:scrolls=0; $global:laters=0\n"
            "function Done($s,$r){ [Console]::Out.Write((@{status=$s;reason=$r}|ConvertTo-Json -Compress)); exit 0 }\n"
            + guard +
            "$root=$null; function All($r){ ,@() }; function PaneOf($all,$title){ 'pane' }; function Card($all){ ,@() }\n"
            "function Blocked($all){ $null }\n"
            "$scroller=[pscustomobject]@{}; $scroller|Add-Member -MemberType ScriptMethod -Name SetScrollPercent -Value { param($h,$v) $global:scrolls++ }\n"
            "$pat=[pscustomobject]@{}; $pat|Add-Member -MemberType ScriptMethod -Name Invoke -Value { $global:laters++"
            + ("; [IO.File]::WriteAllText('" + str(ready) + "','{}')" if ready_on_later else "") + " }\n"
            "$later=[pscustomobject]@{}; $later|Add-Member -MemberType ScriptMethod -Name GetCurrentPattern -Value { param($p) $pat }\n"
            "$IV=$null\n"
            + block +
            "function Scrollers($pane){ ,@($scroller) }\nfunction Later($pane){ ,@($later) }\n"
            "$P.budget_until=(Now)\n"
            "$m=FindCard 'p'\n"
            "[Console]::Out.Write((@{status='done';scrolls=$global:scrolls;laters=$global:laters;fence=$script:findFence}|ConvertTo-Json -Compress))\n")
        return self.ps_run(harness)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_ready_before_a_scroll_or_after_load_later_stops_every_further_scroll(self):
        # Codex 18:11 #1: Bottom scrolled after a Guard without any Fence, and again after Load later.
        answer, done = self.findcard_run(ready_at_idle_call=1)
        self.assertEqual('done', answer.get('status'), done.stdout + done.stderr)
        self.assertEqual((0, 0), (answer['scrolls'], answer['laters']))
        self.assertIn('fence_ready:scroll_pane', answer['fence'])
        answer, done = self.findcard_run(ready_on_later=True)
        self.assertEqual('done', answer.get('status'), done.stdout + done.stderr)
        self.assertEqual((1, 1), (answer['scrolls'], answer['laters']))
        self.assertIn('fence_ready:scroll_pane', answer['fence'])
        answer, done = self.findcard_run()
        self.assertEqual((4, 3, None), (answer.get('scrolls'), answer.get('laters'), answer.get('fence')),
                         done.stdout + done.stderr)

    def left_run(self, fg, focus):
        """Run the real Left + Mine with stub foreground/focus: Claude is window 5, process 50."""
        script = helper_script({})
        block = script[script.index('function Left('):script.index('try{\n  $procs')]
        harness = (
            "$ErrorActionPreference='Stop'\n"
            "Add-Type -TypeDefinition @'\nusing System;\npublic static class TDA {\n" + CONTROLLER_STUB +
            " public static IntPtr Fg=new IntPtr(" + str(fg) + "); public static IntPtr GetForegroundWindow(){ return Fg; }\n}\n'@\n"
            "$out=[ordered]@{restore_skipped=$null}; $script:endStatus='invoked'; $script:endReason=''\n"
            "$script:leftFg=$null; $script:leftFocus=$null; $script:foreign=$null\n"
            "$hwnd=[IntPtr]::new(5); $claudePid=50; $fg0=[IntPtr]::new(1); $frid='rid-owner'\n"
            "$global:focus=@(" + ",".join(repr(x) if isinstance(x, str) else str(x) for x in focus) + ")\n"
            "function Done($s,$r){ [Console]::Out.Write((@{status=$s;skipped=$out.restore_skipped}|ConvertTo-Json -Compress)); exit 0 }\n"
            "function FocusNow(){ ,@($global:focus) }\nfunction Focused(){ $global:focus[0] }\n"
            "$root=$null; function All($r){ ,@() }; function Blocked($all){ $null }\n"
            + self.ctl_source(script) + block +
            "Left; Mine 'restore_focus'\n"
            "[Console]::Out.Write((@{status='restoring';skipped=$out.restore_skipped}|ConvertTo-Json -Compress))\n")
        return self.ps_run(harness)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_restore_trusts_only_states_the_helper_can_create(self):
        # Codex 18:11 #2: a third app taking front/focus during the helper's own action (no input) was
        # recorded as the helper's and later "restored" over.
        for case, fg, focus, skipped in (
                ('claude front, focus in claude', 5, ('rid-c', 50), None),
                ('front and focus unchanged', 1, ('rid-owner', 77), None),
                ('third app front', 9, ('rid-x', 90), 'changed:foreground'),
                ('third app focus in claude front', 5, ('rid-x', 90), 'changed:focus')):
            with self.subTest(case=case):
                answer, done = self.left_run(fg, focus)
                self.assertTrue(answer, done.stdout + done.stderr)
                self.assertEqual(skipped, answer['skipped'])
                self.assertEqual('invoked' if skipped else 'restoring', answer['status'])

    def test_every_action_waits_first_and_checks_the_fences_after_the_wait(self):
        # Codex 16:37 #1: Guard (which may wait) must come before the Fence of the same action.
        script = helper_script({})
        for label in ('expand_group', 'open_parent', 'load_later', 'scroll', 'invoke'):
            with self.subTest(label=label):
                guard, fence = script.index("Guard '" + label + "'"), script.index("Gate '" + label + "'")
                self.assertLess(guard, fence)
        intent, press = script.index('CreateNew'), script.index('$inv.Invoke()')
        after = script.index("Gate 'invoke_after_intent'")
        self.assertLess(intent, after)
        self.assertLess(after, press)
        # CHỐT #360 (2): the Start pattern is read before the first of the last checks, never after them, and
        # no UIA pattern lookup is left between any Gate and its action.
        lookup = script.index('$inv=$start.GetCurrentPattern($IV)')
        self.assertLess(script.index("Guard 'invoke'"), lookup)
        self.assertLess(lookup, script.index("Gate 'invoke'"))
        self.assertEqual(1, script.count('$inv.Invoke()'))
        # Nowhere is a pattern looked up and used in one call; where a lookup shares a line with a check,
        # the lookup comes first.
        self.assertNotRegex(script, r'GetCurrentPattern\([^)\n]*\)\.(Invoke|Expand|Collapse|ScrollIntoView|Select|SetScrollPercent)\(')
        for line in script.splitlines():
            checks = [line.index(word) for word in ("Gate '", "Guard '", "Mine '", 'Blocked (') if word in line]
            if 'GetCurrentPattern' in line and checks and not line.lstrip().startswith(('function', '#')):
                self.assertLess(line.index('GetCurrentPattern'), min(checks), line.strip())

    def tree_run(self, tree, title, card):
        """Run the real PaneOf + Card on a fake UIA tree (nested dicts: name, type, kids)."""
        import base64
        script = helper_script({})
        functions = (script[script.index('function All($r){'):script.index('function Rid($e)')]
                     + script[script.index('function Card($all){'):script.index('function Next($e)')]
                     + script[script.index('function PaneOf('):script.index('function Bottom(')])
        harness = (
            "$ErrorActionPreference='Stop'\nAdd-Type -AssemblyName UIAutomationClient,UIAutomationTypes\n"
            "$T=[System.Windows.Automation.ControlType]\n"
            "$spec=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"
            + base64.b64encode(json.dumps(tree, ensure_ascii=False).encode('utf-8')).decode('ascii') + "'))|ConvertFrom-Json\n"
            "function Make($s,$parent){ $e=[pscustomobject]@{Current=[pscustomobject]@{Name=$s.name;ControlType=$T::($s.type)};"
            "Kids=@();Parent=$parent}; $e|Add-Member -MemberType ScriptMethod -Name FindAll -Value { param($a,$b) Desc $this }; "
            "foreach($k in @($s.kids)){ if($k){ $e.Kids+=,(Make $k $e) } }; return $e }\n"
            "function Desc($e){ $r=@(); foreach($k in $e.Kids){ $r+=,$k; $r+=Desc $k }; return ,$r }\n"
            "$W=[pscustomobject]@{}\n"
            "$W|Add-Member -MemberType ScriptMethod -Name GetFirstChild -Value { param($e) if($e.Kids.Count){$e.Kids[0]}else{$null} }\n"
            "$W|Add-Member -MemberType ScriptMethod -Name GetParent -Value { param($e) $e.Parent }\n"
            "$W|Add-Member -MemberType ScriptMethod -Name GetNextSibling -Value { param($e) $p=$e.Parent; if(-not $p){return $null}; "
            "$i=[array]::IndexOf($p.Kids,$e); if($i -ge 0 -and $i+1 -lt $p.Kids.Count){$p.Kids[$i+1]}else{$null} }\n"
            "$root=Make $spec $null\n"
            "$P=[pscustomobject]@{card_title=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"
            + base64.b64encode(card.encode('utf-8')).decode('ascii') + "'))}\n"
            + functions +
            "$title=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"
            + base64.b64encode(title.encode('utf-8')).decode('ascii') + "'))\n"
            "$pane=PaneOf (All $root) $title\n"
            "$m=if($pane){ Card (All $pane) }else{ ,@() }\n"
            "[Console]::Out.Write((@{pane=$(if($pane){$pane.Current.Name}else{$null});matches=$m.Count}|ConvertTo-Json -Compress))\n")
        return self.ps_run(harness)

    @staticmethod
    def card_group(name, title):
        return dict(name=name, type='Group', kids=[dict(name='New session', type='Text'),
            dict(name=title, type='Button'), dict(name='Dismiss suggestion '+title, type='Button'),
            dict(name='Options', type='Button'), dict(name='Do it here', type='Button'), dict(name='Start', type='Button')])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_card_in_the_split_secondary_pane_and_the_singular_group_is_found_there_only(self):
        # CHỐT #327 W2/W3 (runtime 13:08): the parent sits in the split's secondary pane; the group is singular.
        parent, mine, card = 'Phiên cha thử', 'Phiên chính', 'TraoDoi rà độc lập · 8ae495ad'
        tree = dict(name='Claude', type='Window', kids=[
            dict(name=mine+' - Claude Code', type='Document', kids=[
                dict(name='Primary pane', type='Group', kids=[dict(name=mine+', rename session', type='Button')]),
                dict(name='Secondary pane', type='Group', kids=[dict(name=parent+', rename session', type='Button'),
                    self.card_group('1 suggested task', card)])])])
        answer, done = self.tree_run(tree, parent, card)
        self.assertEqual({'pane': 'Secondary pane', 'matches': 1}, answer, done.stdout + done.stderr)
        # The same card title in the other pane is never taken for the parent's.
        answer, done = self.tree_run(tree, mine, card)
        self.assertEqual({'pane': 'Primary pane', 'matches': 0}, answer, done.stdout + done.stderr)
        answer, done = self.tree_run(tree, 'Không có', card)
        self.assertEqual({'pane': None, 'matches': 0}, answer, done.stdout + done.stderr)

    def name_match_run(self, function, title, rows):
        """Run the real sidebar matching function on fake UIA rows (no Claude, no input)."""
        import json
        import subprocess
        import tempfile
        script = helper_script({})
        start = script.index('function Row(')
        end = script.index('function Open(')
        harness = (
            "$ErrorActionPreference='Stop'\nAdd-Type -AssemblyName UIAutomationTypes\n"
            "$T=[System.Windows.Automation.ControlType]\n"
            "$rows=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"
            + __import__('base64').b64encode(json.dumps(rows, ensure_ascii=False).encode('utf-8')).decode('ascii')
            + "'))|ConvertFrom-Json\n"
            "$all=@($rows|ForEach-Object { [pscustomobject]@{Current=[pscustomobject]@{Name=$_.name;"
            "ControlType=$T::($_.type)}} })\n"
            # Sidebar order: each element's next sibling is the following row of the list.
            "for($i=0;$i -lt $all.Count;$i++){ $all[$i]|Add-Member -NotePropertyName Next -NotePropertyValue "
            "$(if($i+1 -lt $all.Count){$all[$i+1]}else{$null}) }\n"
            "function Next($e){ $e.Next }\n"
            + script[start:end] +
            "$title=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"
            + __import__('base64').b64encode(title.encode('utf-8')).decode('ascii') + "'))\n"
            "$hit=" + function + " $all $title\n"
            "[Console]::Out.Write((@($hit|ForEach-Object { $_.Current.Name })|ConvertTo-Json -Compress))\n")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'names.ps1'
            path.write_text(harness, encoding='utf-8-sig')
            done = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                   '-File', str(path)], capture_output=True, timeout=60)
        out = done.stdout.decode('utf-8', 'replace').strip()
        value = json.loads(out) if out else None
        return ([value] if isinstance(value, str) else (value or [])), done

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_sidebar_rows_with_status_suffixes_match_only_the_exact_session(self):
        # Native NT3 21:52 (Claude Desktop 4.16336.0): rows read "<title> Running",
        # "<title> Started by Claude from <parent>", so an exact name never matched (B2 manual).
        # The row is the one followed by its own menu button "More options for <title>" (live order).
        parent = 'TraoDoi kiểm định danh phiên mới f16132ff'
        mine = 'Phiên mới tiếp nhận handoff'
        child = 'TraoDoi rà độc lập · cec52a25'
        rows = [
            dict(name='New session in traodoi', type='Button'),
            dict(name=mine + ' Running', type='Button'),
            dict(name='More options for ' + mine, type='Button'),
            dict(name='Hide nested sessions ' + mine, type='Button'),
            dict(name=mine + ', rename session', type='Button'),
            dict(name=mine, type='Text'),
            dict(name=mine + ' 2 Running', type='Button'),
            dict(name='More options for ' + mine + ' 2', type='Button'),
            dict(name=parent + ' Started by Claude from TraoDoi kiểm định danh phiên Desktop 7bbd1a92', type='Button'),
            dict(name='More options for ' + parent, type='Button'),
            dict(name=child + ' Started by Claude from ' + parent, type='Button'),
            dict(name='More options for ' + child, type='Button'),
            dict(name='Open session ' + child + ' (Working)', type='Button'),
        ]
        for title, expected in ((mine, [mine + ' Running']),
                                (parent, [parent + ' Started by Claude from TraoDoi kiểm định danh phiên Desktop 7bbd1a92']),
                                (mine + ' 2', [mine + ' 2 Running'])):
            with self.subTest(title=title):
                hit, done = self.name_match_run('Entry', title, rows)
                self.assertEqual(expected, hit, done.stdout.decode('utf-8', 'replace') + done.stderr.decode('utf-8', 'replace'))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_a_session_really_named_like_title_plus_status_is_never_taken(self):
        # Codex R13 counterexample: target "Base" is hidden; another session is REALLY named
        # "Base Running" / "Base Started by Claude from Other". Its menu names its real title.
        for real in ('Base Running', 'Base Started by Claude from Other', 'Base Unread response'):
            with self.subTest(real=real):
                rows = [dict(name=real, type='Button'), dict(name='More options for ' + real, type='Button')]
                hit, done = self.name_match_run('Entry', 'Base', rows)
                self.assertEqual([], hit, done.stderr.decode('utf-8', 'replace'))
        # CHỐT #327: a parent whose turn ended with a next-step box shows "<title> Awaiting input".
        rows = [dict(name='Base Awaiting input', type='Button'), dict(name='More options for Base', type='Button')]
        hit, done = self.name_match_run('Entry', 'Base', rows)
        self.assertEqual(['Base Awaiting input'], hit, done.stderr.decode('utf-8', 'replace'))
        # Two rows that both look like "Base": both are returned, so the caller's "exactly one" fails.
        rows = [dict(name='Base Running', type='Button'), dict(name='More options for Base', type='Button'),
                dict(name='Base', type='Button'), dict(name='More options for Base', type='Button')]
        hit, _ = self.name_match_run('Entry', 'Base', rows)
        self.assertEqual(['Base Running', 'Base'], hit)
        # A menu, a Text or a row without its menu right after it never counts.
        rows = [dict(name='More options for Base', type='Button'), dict(name='Base', type='Text'),
                dict(name='More options for Base', type='Button'), dict(name='Base Running', type='Button'),
                dict(name='Hide nested sessions Base', type='Button')]
        hit, _ = self.name_match_run('Entry', 'Base', rows)
        self.assertEqual([], hit)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_a_single_open_view_keeps_its_whole_title(self):
        # Live check 22:2x: with one view PowerShell unrolled @('<title>') to a string, so
        # $views0[0] was its first letter ('P') and the restore row was searched by that letter.
        import json
        import subprocess
        import tempfile
        script = helper_script({})
        views = script[script.index('function Views('):script.index('function Rid(')]
        harness = ("$ErrorActionPreference='Stop'\nAdd-Type -AssemblyName UIAutomationTypes\n"
            "$T=[System.Windows.Automation.ControlType]\n" + views +
            "$all=@([pscustomobject]@{Current=[pscustomobject]@{Name='Phien chinh - Claude Code';ControlType=$T::Document}})\n"
            "$v=Views $all\n[Console]::Out.Write((@{count=$v.Count;first=[string]$v[0]}|ConvertTo-Json -Compress))\n")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'views.ps1'
            path.write_text(harness, encoding='utf-8-sig')
            done = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                   '-File', str(path)], capture_output=True, text=True, timeout=60)
        self.assertEqual({'count': 1, 'first': 'Phien chinh'}, json.loads(done.stdout or '{}'), done.stderr)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_collapsed_project_group_button_matches_its_folder_only(self):
        rows = [dict(name='traodoi-kiem4 Unread response', type='Button'),
                dict(name='New session in traodoi-kiem4', type='Button'),
                dict(name='traodoi-kiem4-rearm Unread response', type='Button'),
                dict(name='New session in traodoi-kiem4-rearm', type='Button'),
                dict(name='traodoi-kiem4', type='Text')]
        hit, done = self.name_match_run('GroupButtons', 'traodoi-kiem4', rows)
        self.assertEqual(['traodoi-kiem4 Unread response'], hit,
                         done.stdout.decode('utf-8', 'replace') + done.stderr.decode('utf-8', 'replace'))
        # No "New session in <folder>" (no such group) or two of them (same folder name twice): none.
        without = [r for r in rows if r['name'] != 'New session in traodoi-kiem4']
        twice = rows + [dict(name='traodoi-kiem4', type='Button'), dict(name='New session in traodoi-kiem4', type='Button')]
        for case in (without, twice):
            hit, _ = self.name_match_run('GroupButtons', 'traodoi-kiem4', case)
            self.assertEqual([], hit)

    def finish_run(self, expanded, restored=None, idle=130, state='Expanded'):
        """Run the real Finish (leave after a group expansion) with stubs; no Win32/UIA."""
        import json
        import subprocess
        import tempfile
        script = helper_script({})
        guard = script[script.index('function Guard($label){'):script.index('function Fence($label){')]
        finish = script[script.index('function Collapsed('):script.index('function Open(')]
        harness = (
            "$ErrorActionPreference='Stop'\n$P=[pscustomobject]@{mode='start';min_idle=120;parent_group='traodoi-kiem4';"
            "controller_pid=4242;app_file=(Join-Path $PSScriptRoot 'app.json')}\n"
            "[IO.File]::WriteAllText($P.app_file,'{\"pid\":4242}')\n"
            "Add-Type -TypeDefinition @'\nusing System;\npublic static class TDA {\n" + CONTROLLER_STUB +
            " public static double Idle(){ return " + str(idle) + "; }\n public static bool Desktop(){ return true; }\n}\n'@\n"
            "$EC='ec'; $global:calls=@()\n"
            "$out=[ordered]@{navigated=$true;intent=$false;group_expanded=$" + ('true' if expanded else 'false')
            + ";group_restored=" + ('$true' if restored else '$null') + "}\n$script:last=$null\n"
            "function Done($s,$r){ [Console]::Out.Write((@{status=$s;reason=$r;calls=@($global:calls);"
            "restored=$out.group_restored}|ConvertTo-Json -Compress)); exit 0 }\n" + guard +
            "$pat=[pscustomobject]@{Current=[pscustomobject]@{ExpandCollapseState='" + state + "'}}\n"
            "$pat|Add-Member -MemberType ScriptMethod -Name Collapse -Value { $global:calls+='Collapse' }\n"
            "$g=[pscustomobject]@{Name='grp'}\n"
            "$g|Add-Member -MemberType ScriptMethod -Name GetCurrentPattern -Value { param($x) $pat }\n"
            "function All($r){ @() }\nfunction GroupButtons($all,$leaf){ ,@($g) }\n$root=$null\n"
            "function Focused(){ $null }\nfunction Blocked($all){ $null }\n$script:leftFg=$null; $script:leftFocus=$null\n"
            + script[script.index('function Mine('):script.index('try{\n  $procs')]
            + finish + "Finish 'manual' 'card_after_open:0'\n")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'finish.ps1'
            path.write_text(harness, encoding='utf-8-sig')
            done = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                   '-File', str(path)], capture_output=True, text=True, timeout=60)
        return json.loads(done.stdout.strip() or '{}'), done

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_leaving_early_closes_only_the_group_the_helper_opened(self):
        answer, done = self.finish_run(expanded=True)
        self.assertEqual((['Collapse'], True, 'manual'), (answer.get('calls'), answer.get('restored'), answer.get('status')),
                         done.stdout + done.stderr)
        answer, _ = self.finish_run(expanded=False)  # The group was already open: leave it open.
        self.assertEqual(([], None), (answer.get('calls'), answer.get('restored')))
        answer, _ = self.finish_run(expanded=True, state='Collapsed')  # Already closed again: nothing to do.
        self.assertEqual(([], False), (answer.get('calls'), answer.get('restored')))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_owner_back_before_the_group_restore_stops_without_collapsing(self):
        answer, done = self.finish_run(expanded=True, idle=3)
        self.assertEqual([], answer.get('calls'), done.stdout + done.stderr)
        self.assertIn('input:restore_group', answer.get('reason', ''))
        self.assertIsNone(answer.get('restored'))

    def test_group_expansion_is_guarded_fenced_and_restored(self):
        script = helper_script({})
        body = script[script.index("Guard 'start'"):]
        expand = body.index("Guard 'expand_group'")
        # CHỐT #327 (Codex 16:37, 20:09): the gate (modal, hard stops, fences) runs after the (possibly
        # waiting) Guard, before Expand.
        self.assertIn("Gate 'expand_group'", body[expand:body.index('Expand()', expand)])
        self.assertIn("Guard 'restore_group'", body)
        self.assertIn('Collapse()', body[body.index("Guard 'restore_group'"):])
        self.assertIn('group_restored', script)

    def test_unreadable_answer_is_lost_not_success(self):
        def runner(command, **kw):
            class Done:
                stdout = b'not json'
            return Done()
        self.assertEqual('lost', run_helper({}, runner=runner)['status'])


if __name__ == '__main__':
    unittest.main()
