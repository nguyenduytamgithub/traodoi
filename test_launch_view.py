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


if __name__=='__main__':
    unittest.main()
