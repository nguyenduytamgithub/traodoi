"""Real Tk Việc mới controls preserve the unsent draft while Desktop prepares."""
from pathlib import Path
import unittest
from unittest.mock import patch

import test_view_scroll as fixtures
import traodoi as core
from traodoi_bridge import RuntimePaths,bind_session,read_mapping,touch_app
from traodoi_launch import LaunchManager


class LaunchViewTests(unittest.TestCase):
    def setUp(self):
        fixtures.ViewScrollTests.setUp(self)
        self.enterContext(patch('traodoi.queue_codex_once',return_value=core.QueueResult(0,0,'IDLE')))
    open_window=fixtures.ViewScrollTests.open_window
    drive=fixtures.ViewScrollTests.drive

    def controls(self,root):
        def walk(parent):
            for widget in parent.winfo_children():
                yield widget
                yield from walk(widget)
        widgets=list(walk(root))
        buttons={str(w.cget('text')):w for w in widgets if w.winfo_class()=='Button'}
        selector=next(w for w in widgets if w.winfo_class()=='TCombobox'
            and 'Phiên hiện tại' in tuple(w.cget('values')))
        editor=next(w for w in widgets if w.winfo_class()=='Text' and w.winfo_ismapped()
            and str(w.cget('state'))=='normal')
        return buttons,selector,editor

    def bind(self):
        self.paths=RuntimePaths(self.home)
        touch_app(self.paths,self.project,'long-read')
        for agent in ('claude','codex'):
            bind_session(self.paths,agent,self.project,'old-'+agent)

    def test_selected_desktop_mode_keeps_draft_until_saved_or_cancelled(self):
        self.bind()
        def act(root,_reading):
            buttons,selector,editor=self.controls(root)
            self.assertEqual('Phiên hiện tại',selector.get())
            buttons['Việc mới'].invoke()
            selector.set('Codex mới')
            editor.insert('1.0','Giữ nguyên nháp có dấu\nDòng hai')
            buttons['GỬI'].invoke()
            self.assertEqual('Giữ nguyên nháp có dấu\nDòng hai',editor.get('1.0','end-1c'))
            self.assertEqual('disabled',str(editor.cget('state')))
            record=LaunchManager(self.paths).read(self.project)
            self.assertEqual('pending',record['status'])
            self.assertEqual('long-read',read_mapping(self.paths.app_file(self.project))['channel'])
            buttons,_,_=self.controls_after_pending(root,editor)
            buttons['Hủy mở phiên'].invoke()
            self.assertEqual('normal',str(editor.cget('state')))
            self.assertEqual('Giữ nguyên nháp có dấu\nDòng hai',editor.get('1.0','end-1c'))
            self.assertEqual('cancelled',LaunchManager(self.paths).read(self.project)['status'])
            return {'checked':True}
        with patch('tkinter.messagebox.askyesno',return_value=True), \
                patch('traodoi_launch_dispatch.LaunchDispatcher.queue_codex',return_value=False):
            self.assertTrue(self.open_window(act,900)['checked'])

    def controls_after_pending(self,root,editor):
        def walk(parent):
            for widget in parent.winfo_children():
                yield widget
                yield from walk(widget)
        widgets=list(walk(root))
        buttons={str(w.cget('text')):w for w in widgets if w.winfo_class()=='Button'}
        selector=next(w for w in widgets if w.winfo_class()=='TCombobox'
            and 'Phiên hiện tại' in tuple(w.cget('values')))
        return buttons,selector,editor

    def test_declined_confirmation_never_reserves_or_clears_the_draft(self):
        self.bind()
        def act(root,_reading):
            buttons,selector,editor=self.controls(root)
            buttons['Việc mới'].invoke()
            selector.set('Cả hai mới')
            editor.insert('1.0','Chưa xác nhận')
            buttons['GỬI'].invoke()
            self.assertFalse(LaunchManager(self.paths).read(self.project))
            self.assertEqual('Chưa xác nhận',editor.get('1.0','end-1c'))
            self.assertEqual('normal',str(editor.cget('state')))
            return {'checked':True}
        with patch('tkinter.messagebox.askyesno',return_value=False):
            self.assertTrue(self.open_window(act,900)['checked'])

    def test_default_current_mode_saves_through_owner_actions_and_then_clears(self):
        self.bind()
        def act(root,_reading):
            buttons,selector,editor=self.controls(root)
            buttons['Việc mới'].invoke()
            self.assertEqual('Phiên hiện tại',selector.get())
            editor.insert('1.0','Việc mới dùng phiên đang có')
            buttons['GỬI'].invoke()
            self.assertEqual('',editor.get('1.0','end-1c'))
            self.assertFalse(LaunchManager(self.paths).read(self.project))
            app=read_mapping(self.paths.app_file(self.project))
            # Current mode keeps the established path: saved history first, GUI
            # heartbeat advertises its new selection on the next refresh.
            active=core.active_thread_ids(str(self.project))
            self.assertEqual(1,len(active))
            self.assertNotEqual('long-read',active[0])
            event=core.fold(core._read_events(active[0]))['events'][1]
            self.assertIn('owner_action_id',event)
            self.assertEqual(('old-claude','old-codex'),(app['claude_session'],app['codex_session']))
            return {'checked':True}
        with patch('tkinter.messagebox.askyesno',return_value=True):
            self.assertTrue(self.open_window(act,900)['checked'])

    def test_failed_side_retry_button_survives_the_gui_refresh(self):
        from traodoi_launch_dispatch import LaunchDispatcher
        from traodoi_owner import OwnerActions
        self.bind()
        def start(root,_reading):
            buttons,selector,editor=self.controls(root)
            buttons['Việc mới'].invoke()
            selector.set('Codex mới')
            editor.insert('1.0','Nháp khi một bên lỗi')
            buttons['GỬI'].invoke()
            dispatch=LaunchDispatcher(self.paths,owner=OwnerActions(core))
            offer=dispatch.offer(self.project,'codex','old-codex')
            claim=dispatch.claim(self.project,offer['request_id'],'codex',offer['attempt_id'],'old-codex')
            from traodoi_bridge import write_mapping_atomic
            write_mapping_atomic(claim['result_file'],dict(status='failed',session_id=None,
                no_send=True,message='Công cụ không có, chưa gửi.'))
            dispatch.finish(self.project,offer['request_id'],'codex',offer['attempt_id'],'old-codex')
            return {}
        def check(root,_reading):
            buttons,_,_=self.controls_after_pending(root,None)
            self.assertEqual('normal',str(buttons['Thử lại Codex'].cget('state')))
            self.assertEqual('disabled',str(buttons['Thử lại Claude'].cget('state')))
            buttons['Hủy mở phiên'].invoke()
            return {'checked':True}
        with patch('tkinter.messagebox.askyesno',return_value=True), \
                patch('traodoi_launch_dispatch.LaunchDispatcher.queue_codex',return_value=False):
            self.assertTrue(self.drive([(900,start),(1300,check)])['checked'])

    def _walk_widgets(self, root):
        for widget in root.winfo_children():
            yield widget
            yield from self._walk_widgets(widget)

    def _chot_and_group_combos(self, root):
        widgets = list(self._walk_widgets(root))
        combos = [w for w in widgets if w.winfo_class() == 'TCombobox']
        group_combo = next(w for w in combos if 'Claude + Antigravity' in tuple(w.cget('values'))
                           and 'Cả ba' in tuple(w.cget('values'))
                           and 'Chưa giao - chỉ ghi nhận' not in tuple(w.cget('values')))
        plan_combo = next(w for w in combos if 'Tôi tự quyết' in tuple(w.cget('values')))
        doer_combo = next(w for w in combos if 'Chưa giao - chỉ ghi nhận' in tuple(w.cget('values')))
        launch_combo = next(w for w in combos if 'Phiên hiện tại' in tuple(w.cget('values')))
        listbox = next(w for w in widgets if w.winfo_class() == 'Listbox')
        radios = {str(w.cget('text')): w for w in widgets if w.winfo_class() == 'Radiobutton'}
        buttons = {str(w.cget('text')): w for w in widgets if w.winfo_class() == 'Button'}
        return group_combo, plan_combo, doer_combo, launch_combo, listbox, radios, buttons

    def _drive_view(self, steps):
        import argparse
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        original_loop = root.mainloop
        seen = {}

        def run(index):
            try:
                seen.update(steps[index][1](root) or {})
                if index + 1 < len(steps):
                    root.after(steps[index + 1][0], run, index + 1)
                    return
            except Exception as error:
                seen['error'] = repr(error)
            fixtures._close_test_window(root)

        root.mainloop = lambda: (root.after(steps[0][0], run, 0), original_loop())
        with patch('tkinter.Tk', return_value=root), \
                patch('traodoi_view_ui.system_prefers_dark', return_value=False):
            core.cmd_view(argparse.Namespace(interval=1, project=str(self.project)))
        self.assertNotIn('error', seen)
        return seen

    def test_n6a_chot_comboboxes_follow_selected_work_and_group_changes(self):
        from traodoi_owner import OwnerActions
        self.bind()
        # Seed a C+A active thread and a 3-agent closed thread alongside the fixture C+X thread.
        core.cmd_close(core.argparse.Namespace(thread='long-read', by='user'))
        owner = OwnerActions(core)
        with patch('traodoi_autonomy.require_antigravity_runtime_ready'):
            r3 = owner.prepare(self.project, None, 'new', body='Ba ben N6a',
                               participants=('claude', 'codex', 'antigravity'))
            self.assertEqual('saved', owner.execute(r3, confirmation=r3['confirmation'])['status'])
            tid_3 = r3['thread']
            core.cmd_close(core.argparse.Namespace(thread=tid_3, by='user'))
            rca = owner.prepare(self.project, None, 'new', body='CA N6a active',
                                participants=('claude', 'antigravity'))
            self.assertEqual('saved', owner.execute(rca, confirmation=rca['confirmation'])['status'])

        observed = {}

        def check_ca_and_switch_all(root):
            group_combo, plan_combo, doer_combo, _launch, _lb, radios, _btns = self._chot_and_group_combos(root)
            observed['ca_group'] = group_combo.get()
            observed['ca_plan_values'] = tuple(plan_combo.cget('values'))
            observed['ca_plan'] = plan_combo.get()
            observed['ca_doer_values'] = tuple(doer_combo.cget('values'))
            observed['ca_doer'] = doer_combo.get()
            radios['TẤT CẢ'].invoke()
            return {}

        def select_3agent(root):
            _gc, _pc, _dc, _lc, lb, _radios, _btns = self._chot_and_group_combos(root)
            items = [lb.get(i) for i in range(lb.size())]
            idx_3 = next(i for i, label in enumerate(items) if 'Ba ben N6a' in label)
            lb.selection_clear(0, 'end')
            lb.selection_set(idx_3)
            lb.event_generate('<<ListboxSelect>>')
            return {}

        def check_3agent_and_select_cx(root):
            group_combo, plan_combo, doer_combo, _lc, lb, _radios, _btns = self._chot_and_group_combos(root)
            observed['t3_group'] = group_combo.get()
            observed['t3_plan_values'] = tuple(plan_combo.cget('values'))
            observed['t3_plan'] = plan_combo.get()
            observed['t3_doer_values'] = tuple(doer_combo.cget('values'))
            observed['t3_doer'] = doer_combo.get()
            items = [lb.get(i) for i in range(lb.size())]
            idx_cx = next(i for i, label in enumerate(items) if 'Ba ben N6a' not in label and 'CA N6a active' not in label)
            lb.selection_clear(0, 'end')
            lb.selection_set(idx_cx)
            lb.event_generate('<<ListboxSelect>>')
            return {}

        def check_cx_and_new_group_switch(root):
            group_combo, plan_combo, doer_combo, _lc, _lb, _radios, buttons = self._chot_and_group_combos(root)
            observed['cx_group'] = group_combo.get()
            observed['cx_plan_values'] = tuple(plan_combo.cget('values'))
            observed['cx_plan'] = plan_combo.get()
            observed['cx_doer_values'] = tuple(doer_combo.cget('values'))
            observed['cx_doer'] = doer_combo.get()
            # Also verify changing group while in Việc mới updates CHỐT choices & defaults immediately.
            buttons['Việc mới'].invoke()
            group_combo.set('Claude + Antigravity')
            observed['new_ca_plan'] = (tuple(plan_combo.cget('values')), plan_combo.get())
            observed['new_ca_doer'] = (tuple(doer_combo.cget('values')), doer_combo.get())
            group_combo.set('Cả ba')
            observed['new_3_plan'] = (tuple(plan_combo.cget('values')), plan_combo.get())
            observed['new_3_doer'] = (tuple(doer_combo.cget('values')), doer_combo.get())
            group_combo.set('Claude + Codex')
            observed['new_cx_plan'] = (tuple(plan_combo.cget('values')), plan_combo.get())
            observed['new_cx_doer'] = (tuple(doer_combo.cget('values')), doer_combo.get())
            return observed

        res = self._drive_view([
            (700, check_ca_and_switch_all),
            (1200, select_3agent),
            (1200, check_3agent_and_select_cx),
            (1200, check_cx_and_new_group_switch),
        ])
        self.assertEqual('Claude + Antigravity', res['ca_group'])
        self.assertEqual(('Claude', 'Antigravity', 'Kết hợp cả hai', 'Tôi tự quyết'), res['ca_plan_values'])
        self.assertEqual('Claude', res['ca_plan'])
        self.assertEqual(('Claude', 'Antigravity', 'Claude + Antigravity', 'Cả nhóm', 'Chưa giao - chỉ ghi nhận'),
                         res['ca_doer_values'])
        self.assertEqual('Claude', res['ca_doer'])

        self.assertEqual('Cả ba', res['t3_group'])
        self.assertEqual(('Claude', 'Codex', 'Antigravity', 'Kết hợp cả ba', 'Tôi tự quyết'), res['t3_plan_values'])
        self.assertEqual('Claude', res['t3_plan'])
        self.assertEqual(('Claude', 'Codex', 'Antigravity', 'Cả hai', 'Claude + Antigravity',
                          'Codex + Antigravity', 'Cả ba', 'Cả nhóm', 'Chưa giao - chỉ ghi nhận'),
                         res['t3_doer_values'])
        self.assertEqual('Claude', res['t3_doer'])

        self.assertEqual('Claude + Codex', res['cx_group'])
        self.assertEqual(('Codex', 'Claude', 'Kết hợp cả hai', 'Tôi tự quyết'), res['cx_plan_values'])
        self.assertEqual('Codex', res['cx_plan'])
        self.assertEqual(('Codex', 'Claude', 'Cả hai', 'Cả nhóm', 'Chưa giao - chỉ ghi nhận'), res['cx_doer_values'])
        self.assertEqual('Codex', res['cx_doer'])

        self.assertEqual((('Claude', 'Antigravity', 'Kết hợp cả hai', 'Tôi tự quyết'), 'Claude'), res['new_ca_plan'])
        self.assertEqual((('Claude', 'Antigravity', 'Claude + Antigravity', 'Cả nhóm', 'Chưa giao - chỉ ghi nhận'), 'Claude'),
                         res['new_ca_doer'])
        self.assertEqual((('Claude', 'Codex', 'Antigravity', 'Kết hợp cả ba', 'Tôi tự quyết'), 'Claude'), res['new_3_plan'])
        self.assertEqual((('Codex', 'Claude', 'Kết hợp cả hai', 'Tôi tự quyết'), 'Codex'), res['new_cx_plan'])
        self.assertEqual((('Codex', 'Claude', 'Cả hai', 'Cả nhóm', 'Chưa giao - chỉ ghi nhận'), 'Codex'), res['new_cx_doer'])

    def test_n6b_launch_selector_filters_by_group_and_resets_invalid_mode(self):
        from traodoi_launch_dispatch import DESKTOP_LAUNCH_MODES
        from traodoi_owner import OwnerActions
        self.bind()
        core.cmd_close(core.argparse.Namespace(thread='long-read', by='user'))
        owner = OwnerActions(core)
        with patch('traodoi_autonomy.require_antigravity_runtime_ready'):
            r3 = owner.prepare(self.project, None, 'new', body='Ba ben N6b',
                               participants=('claude', 'codex', 'antigravity'))
            self.assertEqual('saved', owner.execute(r3, confirmation=r3['confirmation'])['status'])
            tid_3 = r3['thread']
            core.cmd_close(core.argparse.Namespace(thread=tid_3, by='user'))
            rca = owner.prepare(self.project, None, 'new', body='CA N6b active',
                                participants=('claude', 'antigravity'))
            self.assertEqual('saved', owner.execute(rca, confirmation=rca['confirmation'])['status'])

        observed = {}

        def check_ca_and_switch_all(root):
            _gc, _pc, _dc, launch_combo, _lb, radios, _btns = self._chot_and_group_combos(root)
            observed['ca_launch_values'] = tuple(launch_combo.cget('values'))
            observed['ca_launch'] = launch_combo.get()
            radios['TẤT CẢ'].invoke()
            return {}

        def select_3agent(root):
            _gc, _pc, _dc, _lc, lb, _radios, _btns = self._chot_and_group_combos(root)
            items = [lb.get(i) for i in range(lb.size())]
            idx_3 = next(i for i, label in enumerate(items) if 'Ba ben N6b' in label)
            lb.selection_clear(0, 'end')
            lb.selection_set(idx_3)
            lb.event_generate('<<ListboxSelect>>')
            return {}

        def check_3agent_and_select_cx(root):
            _gc, _pc, _dc, launch_combo, lb, _radios, _btns = self._chot_and_group_combos(root)
            observed['t3_launch_values'] = tuple(launch_combo.cget('values'))
            observed['t3_launch'] = launch_combo.get()
            items = [lb.get(i) for i in range(lb.size())]
            idx_cx = next(i for i, label in enumerate(items) if 'Ba ben N6b' not in label and 'CA N6b active' not in label)
            lb.selection_clear(0, 'end')
            lb.selection_set(idx_cx)
            lb.event_generate('<<ListboxSelect>>')
            return {}

        def check_cx_and_switch_group_reset(root):
            group_combo, _pc, _dc, launch_combo, _lb, _radios, buttons = self._chot_and_group_combos(root)
            observed['cx_launch_values'] = tuple(launch_combo.cget('values'))
            observed['cx_launch'] = launch_combo.get()
            buttons['Việc mới'].invoke()
            launch_combo.set('Codex mới')
            observed['before_reset'] = launch_combo.get()
            group_combo.set('Claude + Antigravity')
            observed['after_reset_ca'] = (tuple(launch_combo.cget('values')), launch_combo.get())
            launch_combo.set('Antigravity mới')
            group_combo.set('Cả ba')
            observed['after_3_keeps_valid'] = (tuple(launch_combo.cget('values')), launch_combo.get())
            group_combo.set('Claude + Codex')
            observed['after_reset_cx'] = (tuple(launch_combo.cget('values')), launch_combo.get())
            return observed

        res = self._drive_view([
            (700, check_ca_and_switch_all),
            (1200, select_3agent),
            (1200, check_3agent_and_select_cx),
            (1200, check_cx_and_switch_group_reset),
        ])
        self.assertEqual(
            ('Phiên hiện tại', 'Claude mới', 'Antigravity mới', 'Claude + Antigravity mới'),
            res['ca_launch_values'],
        )
        self.assertEqual('Phiên hiện tại', res['ca_launch'])
        self.assertEqual(tuple(label for label, _ in DESKTOP_LAUNCH_MODES), res['t3_launch_values'])
        self.assertEqual('Phiên hiện tại', res['t3_launch'])
        self.assertEqual(
            ('Phiên hiện tại', 'Claude mới', 'Codex mới', 'Cả hai mới'),
            res['cx_launch_values'],
        )
        self.assertEqual('Phiên hiện tại', res['cx_launch'])
        self.assertEqual('Codex mới', res['before_reset'])
        self.assertEqual(
            (('Phiên hiện tại', 'Claude mới', 'Antigravity mới', 'Claude + Antigravity mới'), 'Phiên hiện tại'),
            res['after_reset_ca'],
        )
        self.assertEqual(
            (tuple(label for label, _ in DESKTOP_LAUNCH_MODES), 'Antigravity mới'),
            res['after_3_keeps_valid'],
        )
        self.assertEqual(
            (('Phiên hiện tại', 'Claude mới', 'Codex mới', 'Cả hai mới'), 'Phiên hiện tại'),
            res['after_reset_cx'],
        )

    def test_n7b_antigravity_setup_button_and_auto_enable_toggle_in_desktop_view(self):
        import install as installer
        self.bind()
        cfg_dir = self.home.parent / 'gemini-n7b-ui'
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / 'config.json').write_text('{}\n', encoding='utf-8')
        observed = {}

        def open_dialog_and_toggle(root):
            widgets = list(self._walk_widgets(root))
            agy_btn = next(w for w in widgets if w.winfo_class() == 'Button'
                           and 'Antigravity' in str(w.cget('text')))
            observed['btn_before'] = str(agy_btn.cget('text'))
            agy_btn.invoke()
            root.update_idletasks()
            top = next(w for w in root.winfo_children() if w.winfo_class() == 'Toplevel')
            top_widgets = list(self._walk_widgets(top))
            top_btns = {str(w.cget('text')): w for w in top_widgets if w.winfo_class() == 'Button'}
            observed['dialog_buttons'] = sorted(top_btns)
            auto_cb = next(w for w in top_widgets if w.winfo_class() == 'Checkbutton'
                           and 'Tự bật Antigravity' in str(w.cget('text')))
            observed['auto_before'] = installer.read_antigravity_auto_enable(self.home)['enabled']
            auto_cb.invoke()
            observed['auto_after_on'] = installer.read_antigravity_auto_enable(self.home)['enabled']
            auto_cb.invoke()
            observed['auto_after_off'] = installer.read_antigravity_auto_enable(self.home)['enabled']
            top.destroy()
            return observed

        prev_cfg = getattr(core, 'ANTIGRAVITY_CONFIG_DIR', None)
        core.ANTIGRAVITY_CONFIG_DIR = str(cfg_dir)
        try:
            with patch('tkinter.messagebox.askyesno', return_value=True):
                res = self._drive_view([(600, open_dialog_and_toggle)])
        finally:
            core.ANTIGRAVITY_CONFIG_DIR = prev_cfg

        self.assertEqual('Bật Antigravity', res['btn_before'])
        self.assertIn('Bật Antigravity (toàn quyền)', res['dialog_buttons'])
        self.assertIn('Gỡ khỏi dự án', res['dialog_buttons'])
        self.assertIn('Kiểm tra lại', res['dialog_buttons'])
        self.assertFalse(res['auto_before'])
        self.assertTrue(res['auto_after_on'])
        self.assertFalse(res['auto_after_off'])

    def test_n8b_member_presence_toggles_and_filtered_combos_in_desktop_view(self):
        import json, os, sys
        import traodoi_antigravity as agy_mod
        import traodoi_agents as agents_mod
        from traodoi_owner import OwnerActions
        self.bind()
        cfg_dir = self.home.parent / 'gemini-n8b-ui'
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / 'config.json').write_text('{}\n', encoding='utf-8')
        proj_cfg_dir = cfg_dir / 'projects'
        proj_cfg_dir.mkdir(parents=True, exist_ok=True)
        exe_path = self.home.parent / 'app-n8b' / 'TraoDoi.exe'
        exe_path.parent.mkdir(parents=True, exist_ok=True)
        exe_path.write_bytes(b'exe')
        import install as installer
        res_en = installer.enable_antigravity_for_project(
            installer.command_spec(exe_path, self.home), self.project,
            config_dir=cfg_dir, full_access=True, wait_timeout=0.0,
        )
        sc_id = res_en['sidecar_id']
        ap = json.loads((cfg_dir / 'sidecars' / sc_id / 'sidecar.json').read_text(encoding='utf-8'))['agent_permissions']
        cfg_now = json.loads((cfg_dir / 'config.json').read_text(encoding='utf-8'))
        cfg_now['sidecars'][sc_id]['projectId'] = 'managed-n8b'
        cfg_now['sidecars'][sc_id]['resolvedPermissions'] = {
            'workspaceUris': ap['workspace_uris'],
            'accessGrants': ap['access_grants'],
        }
        (cfg_dir / 'config.json').write_text(json.dumps(cfg_now, indent=2), encoding='utf-8')
        (proj_cfg_dir / 'managed-n8b.json').write_text(json.dumps({
            'id': 'managed-n8b',
            'name': sc_id,
            'projectResources': {'resources': [{'folderUri': ap['workspace_uris'][0]}]},
            'sidecar': {'sidecarId': sc_id},
            'permissionGrants': {'permissionGrants': {'allow': ap['access_grants']}},
        }), encoding='utf-8')
        agy_mod.touch_sidecar(self.paths, project=self.project, pid=os.getpid(), agentapi_ready=True)
        bind_session(self.paths, 'antigravity', self.project, 'antigravity-1')

        # Create a 2-agent work first and check toggles are hidden; then a 3-agent work!
        observed = {}

        def check_two_agent(root):
            widgets = list(self._walk_widgets(root))
            cb_codex = next(w for w in widgets if w.winfo_name() == 'presence_codex')
            observed['two_agent_mapped'] = bool(cb_codex.winfo_ismapped())
            return observed

        prev_cfg = getattr(core, 'ANTIGRAVITY_CONFIG_DIR', None)
        core.ANTIGRAVITY_CONFIG_DIR = str(cfg_dir)
        try:
            self._drive_view([(500, check_two_agent)])
            self.assertFalse(observed['two_agent_mapped'])

            # Now create a 3-agent work as the newest open item.
            owner = OwnerActions(core)
            req3 = owner.prepare(str(self.project), None, 'new', body='Ba thanh vien N8-b',
                                 discussion=True, participants=('claude', 'codex', 'antigravity'))
            res3 = owner.execute(req3, confirmation=req3['confirmation'])
            self.assertEqual('saved', res3['status'])
            tid3 = res3['thread']

            def toggle_three_agent(root):
                widgets = list(self._walk_widgets(root))
                cb_codex = next(w for w in widgets if w.winfo_name() == 'presence_codex')
                combos = [w for w in widgets if w.winfo_class() == 'TCombobox']
                plan_cb = next(w for w in combos if 'Tôi tự quyết' in tuple(w.cget('values')))
                doer_cb = next(w for w in combos if 'Chưa giao - chỉ ghi nhận' in tuple(w.cget('values')))
                launch_cb = next(w for w in combos if 'Phiên hiện tại' in tuple(w.cget('values')))
                labels = [w for w in widgets if w.winfo_class() == 'Label']

                observed['three_agent_mapped'] = bool(cb_codex.winfo_ismapped())
                observed['plan_before'] = tuple(plan_cb.cget('values'))
                observed['doer_before'] = tuple(doer_cb.cget('values'))
                observed['launch_before'] = tuple(launch_cb.cget('values'))

                # Toggle Codex OFF
                cb_codex.invoke()
                root.update_idletasks()
                observed['plan_absent'] = tuple(plan_cb.cget('values'))
                observed['doer_absent'] = tuple(doer_cb.cget('values'))
                observed['launch_absent'] = tuple(launch_cb.cget('values'))
                observed['labels_absent'] = [str(w.cget('text')) for w in labels]
                observed['absent_after_off'] = agents_mod.absent_participants(core._read_events(tid3))

                # Toggle Codex back ON
                cb_codex.invoke()
                root.update_idletasks()
                observed['plan_restored'] = tuple(plan_cb.cget('values'))
                observed['absent_after_on'] = agents_mod.absent_participants(core._read_events(tid3))
                return observed

            with patch('tkinter.messagebox.askyesno', return_value=True):
                self._drive_view([(600, toggle_three_agent)])
        finally:
            core.ANTIGRAVITY_CONFIG_DIR = prev_cfg

        self.assertTrue(observed['three_agent_mapped'])
        self.assertIn('Codex', observed['plan_before'])
        self.assertIn('Kết hợp cả ba', observed['plan_before'])
        self.assertIn('Cả ba mới', observed['launch_before'])
        self.assertEqual(('codex',), observed['absent_after_off'])
        self.assertNotIn('Codex', observed['plan_absent'])
        self.assertNotIn('Kết hợp cả ba', observed['plan_absent'])
        self.assertIn('Kết hợp cả hai', observed['plan_absent'])
        self.assertNotIn('Codex', observed['doer_absent'])
        self.assertNotIn('Cả ba', observed['doer_absent'])
        self.assertNotIn('Codex mới', observed['launch_absent'])
        self.assertNotIn('Cả ba mới', observed['launch_absent'])
        self.assertTrue(any('CODEX: TẠM VẮNG' in text for text in observed['labels_absent']))
        self.assertEqual((), observed['absent_after_on'])
        self.assertIn('Codex', observed['plan_restored'])
        self.assertIn('Kết hợp cả ba', observed['plan_restored'])

    def test_auto_enable_runs_in_worker_without_blocking_tk_supports_stop_and_keeps_draft(self):
        import threading
        import time
        import install as installer
        self.bind()
        installer.write_antigravity_auto_enable(self.home, True, source='desktop')

        started = threading.Event()
        release = threading.Event()
        seen = {'threads': [], 'cancelled': False}
        observed = {}
        say_ref = [None]

        def fake_auto_enable(_args, _project, *, cancel_event=None, **_kwargs):
            seen['threads'].append(threading.current_thread().ident)
            started.set()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    seen['cancelled'] = True
                    return {'installed': True, 'ready': False, 'cancelled': True}
                if release.is_set():
                    return {'installed': True, 'ready': True, 'cancelled': False}
                time.sleep(0.01)
            raise ValueError('timeout fake')

        def trigger_and_check_non_blocking(root, _reading):
            buttons, _selector, editor = self.controls(root)
            say_ref[0] = editor
            widgets = list(self._walk_widgets(root))
            combos = [w for w in widgets if w.winfo_class() == 'TCombobox']
            group_cb = next(w for w in combos if 'Cả ba' in tuple(w.cget('values')))
            buttons['Việc mới'].invoke()
            group_cb.set('Claude + Antigravity')
            group_cb.event_generate('<<ComboboxSelected>>')
            root.update_idletasks()
            editor.insert('1.0', 'Nháp tự bật không đơ')

            t0 = time.monotonic()
            buttons['GỬI'].invoke()
            elapsed = time.monotonic() - t0
            observed['invoke_elapsed'] = elapsed
            self.assertTrue(started.wait(1.0))
            root.update_idletasks()

            widgets_now = list(self._walk_widgets(root))
            stop_btn = next(w for w in widgets_now if w.winfo_name() == 'agy_auto_enable_stop')
            labels_now = [str(w.cget('text')) for w in widgets_now if w.winfo_class() == 'Label']
            observed['status_during_wait'] = any('Đang bật Antigravity…' in txt for txt in labels_now)
            observed['stop_mapped'] = bool(stop_btn.winfo_ismapped())
            stop_btn.invoke()
            return observed

        def verify_after_stop(root, _reading):
            widgets = list(self._walk_widgets(root))
            stop_btn = next(w for w in widgets if w.winfo_name() == 'agy_auto_enable_stop')
            say_widget = say_ref[0]
            observed['draft_after_stop'] = say_widget.get('1.0', 'end-1c')
            observed['say_state_after_stop'] = str(say_widget.cget('state'))
            observed['stop_hidden_after'] = not bool(stop_btn.winfo_ismapped())
            observed['threads_after_stop'] = core.active_thread_ids(str(self.project))
            return observed

        with patch('traodoi._ensure_antigravity_auto_enabled_desktop', side_effect=fake_auto_enable), \
                patch('tkinter.messagebox.askyesno', return_value=True):
            self.drive([(600, trigger_and_check_non_blocking), (950, verify_after_stop)])

        self.assertLess(observed['invoke_elapsed'], 0.3)
        self.assertNotEqual(threading.main_thread().ident, seen['threads'][0])
        self.assertTrue(observed['status_during_wait'])
        self.assertTrue(observed['stop_mapped'])
        self.assertTrue(seen['cancelled'])
        self.assertEqual('Nháp tự bật không đơ', observed['draft_after_stop'])
        self.assertEqual('normal', observed['say_state_after_stop'])
        self.assertTrue(observed['stop_hidden_after'])
        self.assertEqual(['long-read'], observed['threads_after_stop'])

    def test_auto_enable_worker_error_keeps_draft_and_success_runs_prepare_on_tk_thread(self):
        import threading
        import install as installer
        from traodoi_owner import OwnerActions
        self.bind()
        installer.write_antigravity_auto_enable(self.home, True, source='desktop')

        prepare_threads = []
        orig_prepare = OwnerActions.prepare

        def spy_prepare(self_owner, *a, **kw):
            prepare_threads.append(threading.current_thread().ident)
            return orig_prepare(self_owner, *a, **kw)

        observed = {}
        say_ref = [None]

        def trigger_error(root):
            buttons, _selector, editor = self.controls(root)
            say_ref[0] = editor
            widgets = list(self._walk_widgets(root))
            combos = [w for w in widgets if w.winfo_class() == 'TCombobox']
            group_cb = next(w for w in combos if 'Cả ba' in tuple(w.cget('values')))
            buttons['Việc mới'].invoke()
            group_cb.set('Claude + Antigravity')
            group_cb.event_generate('<<ComboboxSelected>>')
            root.update_idletasks()
            editor.insert('1.0', 'Giữ nháp khi lỗi')
            buttons['GỬI'].invoke()
            return {}

        def check_error_and_retry_success(root):
            widgets = list(self._walk_widgets(root))
            say_widget = say_ref[0]
            labels_now = [str(w.cget('text')) for w in widgets if w.winfo_class() == 'Label']
            observed['draft_on_error'] = say_widget.get('1.0', 'end-1c')
            observed['error_shown'] = any('hết thời gian chờ nạp' in txt for txt in labels_now)
            observed['prepare_count_on_error'] = len(prepare_threads)
            return observed

        with patch('traodoi._ensure_antigravity_auto_enabled_desktop',
                   side_effect=ValueError('Đã cài cầu nối Antigravity nhưng hết thời gian chờ nạp.')), \
                patch.object(OwnerActions, 'prepare', spy_prepare):
            self._drive_view([(600, trigger_error), (350, check_error_and_retry_success)])

        self.assertEqual('Giữ nháp khi lỗi', observed['draft_on_error'])
        self.assertTrue(observed['error_shown'])
        self.assertEqual(0, observed['prepare_count_on_error'])

        observed2 = {}

        def trigger_success(root):
            buttons, _selector, editor = self.controls(root)
            widgets = list(self._walk_widgets(root))
            combos = [w for w in widgets if w.winfo_class() == 'TCombobox']
            group_cb = next(w for w in combos if 'Cả ba' in tuple(w.cget('values')))
            buttons['Việc mới'].invoke()
            group_cb.set('Claude + Antigravity')
            group_cb.event_generate('<<ComboboxSelected>>')
            root.update_idletasks()
            editor.insert('1.0', 'Việc mới sau tự bật')
            buttons['GỬI'].invoke()
            return {}

        def check_success(root):
            observed2['threads'] = core.active_thread_ids(str(self.project))
            return observed2

        with patch('traodoi._ensure_antigravity_auto_enabled_desktop',
                   return_value={'installed': True, 'ready': True}), \
                patch('traodoi_autonomy.require_antigravity_runtime_ready', return_value=None), \
                patch.object(OwnerActions, 'prepare', spy_prepare), \
                patch('tkinter.messagebox.askyesno', return_value=True):
            self._drive_view([(600, trigger_success), (350, check_success)])

        self.assertEqual(1, len(prepare_threads))
        self.assertEqual(threading.main_thread().ident, prepare_threads[0])
        self.assertEqual(1, len(observed2['threads']))
        self.assertNotEqual('long-read', observed2['threads'][0])

    def test_n9_enable_dialog_names_non_antigravity_blocker_without_saying_not_loaded(self):
        self.bind()
        cfg_dir = self.home.parent / 'gemini-n9-2-ui'
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / 'config.json').write_text('{}\n', encoding='utf-8')
        observed = {}

        def open_and_enable(root):
            widgets = list(self._walk_widgets(root))
            agy_btn = next(w for w in widgets if w.winfo_class() == 'Button'
                           and 'Antigravity' in str(w.cget('text')))
            agy_btn.invoke()
            root.update_idletasks()
            top = next(w for w in root.winfo_children() if w.winfo_class() == 'Toplevel')
            top_widgets = list(self._walk_widgets(top))
            enable_btn = next(w for w in top_widgets if w.winfo_class() == 'Button'
                              and str(w.cget('text')) == 'Bật Antigravity (toàn quyền)')
            enable_btn.invoke()
            return {'top_opened': True}

        def check_status(root):
            top = next(w for w in root.winfo_children() if w.winfo_class() == 'Toplevel')
            labels = [str(w.cget('text')) for w in self._walk_widgets(top) if w.winfo_class() == 'Label']
            observed['labels'] = labels
            top.destroy()
            return observed

        non_agy_blocker = [{'kind': 'old_claude_listener', 'pid': 4242, 'phase': 'waiting', 'runtime_version': '4.0.9'}]
        prev_cfg = getattr(core, 'ANTIGRAVITY_CONFIG_DIR', None)
        core.ANTIGRAVITY_CONFIG_DIR = str(cfg_dir)
        try:
            with patch('traodoi_autonomy.check_antigravity_runtime_ready', return_value=non_agy_blocker), \
                    patch('install.enable_antigravity_for_project', return_value={'installed': True, 'ready': True, 'blockers': []}), \
                    patch('tkinter.messagebox.askyesno', return_value=True):
                self._drive_view([(600, open_and_enable), (300, check_status)])
        finally:
            core.ANTIGRAVITY_CONFIG_DIR = prev_cfg

        joined = '\n'.join(observed['labels'])
        self.assertIn('old_claude_listener', joined)
        self.assertNotIn('chưa nạp kịp', joined)

    def test_n10a_leaving_new_work_during_auto_enable_skips_prepare_and_keeps_draft(self):
        import threading
        import time
        import install as installer
        from traodoi_owner import OwnerActions
        self.bind()
        # Create a second open work item so listbox has an item to select while waiting.
        owner = OwnerActions(core)
        r_other = owner.prepare(str(self.project), None, 'new', body='Việc khác đang mở')
        self.assertEqual('saved', owner.execute(r_other, confirmation=r_other['confirmation'])['status'])
        installer.write_antigravity_auto_enable(self.home, True, source='desktop')

        started = threading.Event()
        release = threading.Event()
        prepare_calls = []
        orig_prepare = OwnerActions.prepare

        def spy_prepare(self_owner, *a, **kw):
            prepare_calls.append(a)
            return orig_prepare(self_owner, *a, **kw)

        def slow_enable(_args, _project, *, cancel_event=None, **_kwargs):
            started.set()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    return {'installed': True, 'ready': False, 'cancelled': True}
                if release.is_set():
                    return {'installed': True, 'ready': True, 'cancelled': False}
                time.sleep(0.01)
            return {'installed': True, 'ready': False, 'cancelled': False}

        observed = {}

        def trigger_and_leave_new(root):
            buttons, _selector, editor = self.controls(root)
            widgets = list(self._walk_widgets(root))
            combos = [w for w in widgets if w.winfo_class() == 'TCombobox']
            group_cb = next(w for w in combos if 'Cả ba' in tuple(w.cget('values')))
            buttons['Việc mới'].invoke()
            group_cb.set('Claude + Antigravity')
            group_cb.event_generate('<<ComboboxSelected>>')
            root.update_idletasks()
            editor.insert('1.0', 'Nháp giữ lại khi rời Việc mới')
            buttons['GỬI'].invoke()
            self.assertTrue(started.wait(1.0))

            # User switches to another item in the listbox while auto-enable is still running.
            lb = next(w for w in widgets if w.winfo_class() == 'Listbox')
            lb.selection_clear(0, 'end')
            lb.selection_set(0)
            lb.event_generate('<<ListboxSelect>>')
            root.update_idletasks()
            release.set()
            return {}

        def verify_after_finish(root):
            widgets = list(self._walk_widgets(root))
            labels = [str(w.cget('text')) for w in widgets if w.winfo_class() == 'Label']
            observed['msg_shown'] = any(
                'Đã bật Antigravity; bạn đã rời Việc mới nên chưa tạo việc' in txt
                for txt in labels
            )
            # Switching back to Việc mới shows the preserved draft in DraftBook.
            buttons, _selector, editor = self.controls(root)
            buttons['Việc mới'].invoke()
            root.update_idletasks()
            observed['draft_restored'] = editor.get('1.0', 'end-1c')
            return observed

        with patch('traodoi._ensure_antigravity_auto_enabled_desktop', side_effect=slow_enable), \
                patch.object(OwnerActions, 'prepare', spy_prepare):
            self._drive_view([(600, trigger_and_leave_new), (350, verify_after_finish)])

        self.assertEqual([], prepare_calls)
        self.assertTrue(observed['msg_shown'])
        self.assertEqual('Nháp giữ lại khi rời Việc mới', observed['draft_restored'])

    def test_n10a_worker_handles_closed_root_without_runtime_error(self):
        import threading
        import time
        import install as installer
        self.bind()
        installer.write_antigravity_auto_enable(self.home, True, source='desktop')

        started = threading.Event()
        allow_finish = threading.Event()
        worker_errors = []
        orig_thread = threading.Thread

        class SpyThread(orig_thread):
            def run(self):
                try:
                    super().run()
                except Exception as exc:  # pragma: no cover - must never fire
                    worker_errors.append(exc)

        def slow_enable(_args, _project, *, cancel_event=None, **_kwargs):
            started.set()
            allow_finish.wait(2.0)
            return {'installed': True, 'ready': True, 'cancelled': False}

        def trigger_then_close(root):
            buttons, _selector, editor = self.controls(root)
            widgets = list(self._walk_widgets(root))
            combos = [w for w in widgets if w.winfo_class() == 'TCombobox']
            group_cb = next(w for w in combos if 'Cả ba' in tuple(w.cget('values')))
            buttons['Việc mới'].invoke()
            group_cb.set('Claude + Antigravity')
            group_cb.event_generate('<<ComboboxSelected>>')
            root.update_idletasks()
            editor.insert('1.0', 'Đóng cửa sổ giữa chừng')
            buttons['GỬI'].invoke()
            self.assertTrue(started.wait(1.0))
            return {}

        with patch('traodoi._ensure_antigravity_auto_enabled_desktop', side_effect=slow_enable), \
                patch('threading.Thread', SpyThread):
            self._drive_view([(600, trigger_then_close)])
            allow_finish.set()
            time.sleep(0.15)

        self.assertEqual([], worker_errors)


if __name__=='__main__':
    unittest.main()
