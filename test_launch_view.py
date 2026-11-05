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


if __name__=='__main__':
    unittest.main()
