"""Exercise real GUI send controls with isolated home and read-only clipboard stubs."""
import argparse
import base64
import contextlib
import io
import sys
import tkinter as tk
from unittest.mock import patch

import traodoi as core
from traodoi_attachment_ui import AttachmentControls
from traodoi_telegram_ui import DraftBook
from test_reply_attribution import TraoDoiCliTestCase


PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z/l8AAAAASUVORK5CYII=')


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


class AttachmentViewTests(TraoDoiCliTestCase):
    def source(self, name='ghi chú.md'):
        path = self.home / name
        path.write_text('Bằng chứng', encoding='utf-8')
        return path

    def run_view(self, drive):
        """Real view, bounded callback, no network worker or agent wake."""
        root = tk.Tk()
        controllers = []
        def make(*args, **kwargs):
            control = AttachmentControls(*args, **kwargs)
            controllers.append(control)
            return control
        try:
            with patch('tkinter.Tk', return_value=root), \
                 patch.object(root, 'mainloop', side_effect=lambda: drive(root, controllers)), \
                 patch('traodoi_attachment_ui.AttachmentControls', side_effect=make), \
                 patch.object(core, 'queue_codex_once'), \
                 patch('traodoi_telegram_ui.ensure_worker'), contextlib.redirect_stdout(io.StringIO()):
                core.cmd_view(argparse.Namespace(project=str(self.home), interval=1))
        finally:
            try:
                for pending in root.tk.splitlist(root.tk.call('after', 'info')):
                    root.after_cancel(pending)
                root.eval(root.protocol('WM_DELETE_WINDOW'))
            except tk.TclError:
                pass

    def test_draft_switch_preserves_chat_and_decision_files_separately(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        chat, decision = tk.Text(root), tk.Text(root)
        a = AttachmentControls(root, chat, self.home, on_error=self.fail)
        b = AttachmentControls(root, decision, self.home, on_error=self.fail)
        a.add_files([self.source('chat.md')])
        b.add_files([self.source('scope.md')])
        book = DraftBook(chat, decision, tk.StringVar(root), tk.StringVar(root), 'first',
                         chat_attachments=a, decision_attachments=b)
        before = (a.records(), b.records())
        book.switch('second')
        self.assertEqual(([], []), (a.records(), b.records()))
        book.switch('first')
        self.assertEqual(before, (a.records(), b.records()))
        a.clear()
        book.switch('second')
        book.switch('first')
        self.assertEqual(([], before[1]), (a.records(), b.records()))

    def test_real_view_send_failure_retains_draft_then_success_clears_files(self):
        thread = self.new_thread()
        root = tk.Tk()
        controllers = []
        def make(*args, **kwargs):
            control = AttachmentControls(*args, **kwargs)
            controllers.append(control)
            return control
        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)
        def drive():
            self.assertEqual(2, len(controllers), 'Both composers need attachment controls')
            chat, decision = controllers
            buttons = {w.cget('text'): w for w in widgets(root) if isinstance(w, tk.Button)}
            chat.add_files([self.source()])
            records = chat.records()
            with patch.object(core, 'cmd_post', side_effect=SystemExit('fixture write failure')):
                buttons['GỬI'].invoke()
            self.assertEqual(records, chat.records())
            self.assertEqual(2, len(self.events(thread)))
            buttons['GỬI'].invoke()
            self.assertEqual(records, self.events(thread)[-1]['attachments'])
            self.assertEqual([], chat.records())
            decision.add_files([self.source('scope.md')])
            before = self.events(thread)
            buttons['CHỐT'].invoke()
            self.assertEqual(before, self.events(thread), 'Files alone cannot define a decision')
            self.assertTrue(decision.records())
            decision_records = decision.records()
            decision.text_widget.insert('1.0', 'Chỉ kiểm tra bằng chứng đính kèm trong môi trường cô lập.')
            buttons['CHỐT'].invoke()
            event = self.events(thread)[-1]
            self.assertEqual('decision', event['kind'])
            self.assertEqual('user', event['from'])
            self.assertEqual('codex', event['assignee'])
            self.assertEqual(decision_records, event['attachments'])
            self.assertIn('Chỉ kiểm tra bằng chứng đính kèm', event['text'])
            self.assertEqual([], decision.records())
            self.assertEqual('', decision.text_widget.get('1.0', 'end-1c'))
        try:
            with patch('tkinter.Tk', return_value=root), patch.object(root, 'mainloop', side_effect=drive), \
                 patch('traodoi_attachment_ui.AttachmentControls', side_effect=make), \
                 patch.object(core, 'queue_codex_once'), \
                 patch('traodoi_telegram_ui.ensure_worker'), contextlib.redirect_stdout(io.StringIO()):
                core.cmd_view(argparse.Namespace(project=str(self.home), interval=1))
        finally:
            try:
                for pending in root.tk.splitlist(root.tk.call('after', 'info')):
                    root.after_cancel(pending)
                root.eval(root.protocol('WM_DELETE_WINDOW'))
            except tk.TclError:
                pass

    def test_real_view_control_v_imports_image_once_and_keeps_unicode_draft(self):
        from traodoi_attachments import resolve_attachment
        thread = self.new_thread()
        def drive(root, controllers):
            chat, decision = controllers
            root.update()
            say = chat.text_widget
            say.insert('1.0', 'Nội dung tiếng Việt')
            say.focus_force()
            root.update()
            self.assertIs(root.focus_get(), say)
            with patch('traodoi_clipboard.clipboard_payload', return_value=('image', PNG)):
                # The physical paste key: Command+V on macOS, Ctrl+V elsewhere.
                say.event_generate('<Command-KeyPress-v>' if sys.platform == 'darwin'
                                   else '<Control-KeyPress-v>')
                root.update()
            record, = chat.records()
            self.assertEqual(PNG, resolve_attachment(self.home, record).read_bytes())
            self.assertEqual('Nội dung tiếng Việt', say.get('1.0', 'end-1c'))
            self.assertEqual([], decision.records())
            self.assertEqual(2, len(self.events(thread)), 'Pasting must not send the message')
        self.run_view(drive)

    def test_real_view_selection_and_new_work_keep_attachment_drafts_isolated(self):
        first = self.new_thread('first-work')
        second = self.new_thread('second-work')
        def drive(root, controllers):
            chat, decision = controllers
            root.update()
            listbox = next(w for w in widgets(root) if isinstance(w, tk.Listbox))
            buttons = {w.cget('text'): w for w in widgets(root) if isinstance(w, tk.Button)}
            def select(thread):
                ids = core.filtered_thread_ids(str(self.home), 'open')
                listbox.selection_clear(0, 'end')
                listbox.selection_set(ids.index(thread))
                listbox.event_generate('<<ListboxSelect>>')
                root.update()
            select(first)
            chat.add_files([self.source('first-chat.md')])
            decision.add_files([self.source('first-scope.md')])
            first_records = (chat.records(), decision.records())
            select(second)
            self.assertEqual(([], []), (chat.records(), decision.records()))
            chat.add_files([self.source('second-chat.md')])
            second_records = chat.records()
            select(first)
            self.assertEqual(first_records, (chat.records(), decision.records()))
            buttons['Việc mới'].invoke()
            self.assertEqual(([], []), (chat.records(), decision.records()))
            chat.add_files([self.source('new-chat.md')])
            new_records = chat.records()
            buttons['Việc mới'].invoke()
            self.assertEqual(first_records, (chat.records(), decision.records()))
            buttons['Việc mới'].invoke()
            self.assertEqual(new_records, chat.records())
            buttons['Việc mới'].invoke()
            select(second)
            self.assertEqual(second_records, chat.records())
            self.assertEqual([], decision.records())
            self.assertEqual(2, len(self.events(first)))
            self.assertEqual(2, len(self.events(second)))
            select(first)
            buttons['Việc mới'].invoke()
            self.assertEqual(new_records, chat.records())
            with patch('tkinter.messagebox.askyesno', return_value=True):
                buttons['GỬI'].invoke()
            created = set(core.thread_ids_for_project(str(self.home))) - {first, second}
            self.assertEqual(1, len(created))
            new_thread, = created
            self.assertEqual(new_records, self.events(new_thread)[-1]['attachments'])
            self.assertEqual([], chat.records(), 'New-work success must clear its own files')
            self.assertEqual('', chat.text_widget.get('1.0', 'end-1c'))
        self.run_view(drive)
