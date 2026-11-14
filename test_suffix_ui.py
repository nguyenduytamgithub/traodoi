"""Real Tk controls in disposable fixtures; never the owner's app or history."""
import ast
import traodoi_view_ui
import io
import os
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import Mock, patch

import traodoi
from traodoi_attachment_ui import AttachmentControls
import traodoi_suffixes as suffixes


def children(widget):
    for child in widget.winfo_children():
        yield child
        yield from children(child)


class SuffixUITests(unittest.TestCase):
    def setUp(self):
        if hasattr(traodoi, 'get_demo_trial'):
            from test_demo_helpers import FakeTrial
            self.enterContext(patch.object(traodoi, 'get_demo_trial', return_value=FakeTrial()))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = tk.Tk()
        self.root.geometry('900x600+20000+20000')
        self.addCleanup(self.root.destroy)
        self.discussion = suffixes.SuffixControls(self.root, self.temp.name, 'discussion', traodoi.DISCUSSION_REQUIREMENTS)
        self.decision = suffixes.SuffixControls(self.root, self.temp.name, 'decision', traodoi.DISCUSSION_REQUIREMENTS)
        self.root.update_idletasks()

    def editor(self, control):
        dialog = control.edit()
        dialog.geometry('760x540+20000+20000')
        dialog.update_idletasks()
        editor = next(w for w in children(dialog) if isinstance(w, tk.Text))
        buttons = {w.cget('text'):w for w in children(dialog) if isinstance(w, ttk.Button)}
        return dialog, editor, buttons

    def test_toggle_is_independent_and_saved(self):
        self.discussion.checkbox.invoke()
        self.assertFalse(self.discussion.enabled.get())
        self.assertTrue(self.decision.enabled.get())
        self.assertFalse(suffixes.load_setting(self.temp.name,'discussion','default')['enabled'])

    def test_cancel_and_reset_do_not_change_saved_suffix(self):
        self.discussion.text = 'Mẫu riêng cũ'
        dialog, editor, buttons = self.editor(self.discussion)
        buttons['Mẫu mặc định'].invoke()
        self.assertEqual(traodoi.DISCUSSION_REQUIREMENTS, editor.get('1.0','end-1c'))
        buttons['Hủy'].invoke()
        self.assertFalse(dialog.winfo_exists())
        self.assertEqual('Mẫu riêng cũ',self.discussion.text)
        self.assertFalse(suffixes.setting_path(self.temp.name,'discussion').exists())

    def test_save_custom_unicode_and_reopen_without_changing_other_section(self):
        dialog, editor, buttons = self.editor(self.decision)
        value='[YÊU CẦU]\nđã, gõ, thì, gì, kì 🙂\n  giữ khoảng trắng'
        editor.delete('1.0','end'); editor.insert('1.0',value)
        if os.name == 'nt':  # The WM_CHAR guard exists only for Windows Tk.
            self.assertIsNotNone(editor._unicode_char_guard)
        buttons['Lưu'].invoke()
        self.assertFalse(dialog.winfo_exists())
        self.assertEqual(value,self.decision.text)
        self.assertEqual(traodoi.DISCUSSION_REQUIREMENTS,self.discussion.text)
        self.assertEqual(value,suffixes.load_setting(self.temp.name,'decision','default')['text'])
        _, editor, _ = self.editor(self.decision)
        self.assertEqual(value,editor.get('1.0','end-1c'))

    def test_failed_editor_save_keeps_draft_and_effective_setting(self):
        dialog, editor, buttons = self.editor(self.decision)
        editor.delete('1.0','end'); editor.insert('1.0','bản đang sửa')
        with patch.object(suffixes,'save_setting',side_effect=PermissionError('fixture')):
            buttons['Lưu'].invoke()
        self.assertTrue(dialog.winfo_exists())
        self.assertEqual('bản đang sửa',editor.get('1.0','end-1c'))
        self.assertEqual(traodoi.DISCUSSION_REQUIREMENTS,self.decision.text)

    def test_failed_toggle_reverts_checkbox(self):
        with patch.object(suffixes,'save_setting',side_effect=PermissionError('fixture')):
            self.discussion.checkbox.invoke()
        self.assertTrue(self.discussion.enabled.get())
        self.assertIn('Chưa lưu',self.discussion.status.get())

    def test_invalid_file_starts_disabled_without_overwrite(self):
        path=suffixes.setting_path(self.temp.name,'decision')
        path.parent.mkdir(exist_ok=True)
        path.write_text('{broken',encoding='utf-8')
        control=suffixes.SuffixControls(self.root,self.temp.name,'decision','default')
        self.assertFalse(control.enabled.get())
        self.assertIn('Không đọc',control.status.get())
        self.assertEqual('{broken',path.read_text(encoding='utf-8'))

    def callback(self, name, **bindings):
        view=next(n for n in ast.parse(Path(traodoi.__file__).read_text(encoding='utf-8')).body
                  if isinstance(n,ast.FunctionDef) and n.name=='cmd_view')
        node=next(n for n in view.body if isinstance(n,ast.FunctionDef) and n.name==name)
        env=dict(vars(traodoi),colors=traodoi_view_ui.palette('light'),
                 discussion_audit=SimpleNamespace(level=lambda:1,auto_start=lambda:None,force_start=lambda:None),review_audit=SimpleNamespace(level=lambda:1,auto_start=lambda:None,force_start=lambda:None),
                 discussion_suffix=self.discussion,decision_suffix=self.decision,
                 chat_attachments=AttachmentControls(
                     self.root, bindings.get('say', tk.Text(self.root)), self.temp.name, on_error=self.fail),
                 decision_attachments=AttachmentControls(
                     self.root, bindings.get('entry', tk.Text(self.root)), self.temp.name, on_error=self.fail),
                 state_ref={'current':'fixture'},**bindings)
        exec(compile(ast.Module(body=[node],type_ignores=[]),'<suffix callback>','exec'),env)
        return env[name],env

    def test_decision_actual_callback_preserves_assignee_and_custom_suffix(self):
        entry=tk.Text(self.root)
        body='  Phạm vi giữ nguyên\n\n  '
        entry.insert('1.0',body)
        self.decision.text='[YÊU CẦU]\nChỉ thực hiện phạm vi đã chốt'
        captured=[]
        callback,_=self.callback('do_decide',entry=entry,plan=Mock(get=lambda:'Kết hợp cả hai'),
            doer=Mock(get=lambda:'Cả hai'),msg_var=Mock(),cmd_decide=lambda args:captured.append(args))
        callback()
        self.assertEqual('both',captured[0].assignee)
        self.assertEqual('LÀM THEO: phương án của Kết hợp cả hai\nGIAO CHO: Cả hai\n\n'+body+'\n\n'+self.decision.text,captured[0].text)
        self.assertEqual('',entry.get('1.0','end-1c'))
        self.decision.checkbox.invoke()
        entry.insert('1.0',body)
        callback()
        self.assertTrue(captured[1].text.endswith(body))
        self.assertNotIn('[YÊU CẦU]',captured[1].text)

    def test_empty_decision_and_write_failure_never_clear_draft(self):
        entry=tk.Text(self.root)
        sink=Mock()
        callback,env=self.callback('do_decide',entry=entry,plan=Mock(),doer=Mock(),msg_var=Mock(),cmd_decide=sink)
        callback(); sink.assert_not_called()
        entry.insert('1.0','  Giữ bản nháp  ')
        env['plan']=Mock(get=lambda:'Codex'); env['doer']=Mock(get=lambda:'Codex')
        sink.side_effect=OSError('fixture')
        callback()
        self.assertEqual('  Giữ bản nháp  ',entry.get('1.0','end-1c'))

    def test_custom_suffix_cannot_remove_fixed_decision_headers(self):
        entry=tk.Text(self.root)
        entry.insert('1.0','Giữ phạm vi')
        self.decision.text='LÀM THEO: phương án của Codex'
        captured=[]
        callback,_=self.callback('do_decide',entry=entry,plan=Mock(get=lambda:'Codex'),
            doer=Mock(get=lambda:'Codex'),msg_var=Mock(),cmd_decide=lambda args:captured.append(args))
        callback()
        self.assertEqual('LÀM THEO: phương án của Codex\nGIAO CHO: Codex\n\nGiữ phạm vi\n\n'+self.decision.text,
                         captured[0].text)
        self.assertEqual('codex',captured[0].assignee)

    def test_discussion_control_off_and_on_changes_only_automatic_suffix(self):
        self.discussion.text='Yêu cầu riêng'
        say=tk.Text(self.root)
        body='  Câu hỏi\n '
        messages=[]
        callback,env=self.callback('send_say',say=say,chat_msg=Mock(),chat_msg_var=Mock(),
            fold=lambda data:{'status':'open'},_read_events=lambda key:[],cmd_post=lambda args:messages.append(args.text))
        for enabled in (False,True):
            self.discussion.enabled.set(enabled)
            say.insert('1.0',body)
            callback(discussion=True)
        self.assertEqual('[THẢO LUẬN]\n'+body,messages[0])
        self.assertEqual('[THẢO LUẬN]\n'+body+'\n\nYêu cầu riêng',messages[1])


if __name__ == '__main__': unittest.main()
