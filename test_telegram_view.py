"""Exercise the actual desktop event loop on an isolated home, without Telegram IO."""
import argparse
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import traodoi as core
from traodoi_owner import OwnerActions
import telegram_test_secrets  # noqa: F401  (macOS: in-memory token store)
from traodoi_telegram_state import TelegramStore


def children(widget):
    for child in widget.winfo_children():
        yield child
        yield from children(child)


class TelegramViewTests(unittest.TestCase):
    def test_actual_gui_consumes_remote_job_and_renders_same_history(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            home, project = Path(temp) / 'home', Path(temp) / 'project'
            project.mkdir()
            old = core.BUS
            self.addCleanup(core._set_bus, old)
            core._set_bus(str(home))
            core.cmd_new(argparse.Namespace(title='Việc cũ', sender='user', id='closed',
                max_rounds=3, decider='user', debate=False, text='Cũ', file=None,
                project=str(project), from_gui=True))
            core.cmd_close(argparse.Namespace(thread='closed', by='user'))
            core.cmd_new(argparse.Namespace(title='Thử GUI', sender='user', id='fixture',
                max_rounds=3, decider='user', debate=False, text='Bắt đầu', file=None,
                project=str(project), from_gui=True))
            store = TelegramStore(home)
            store.set_token('123456:' + 'A' * 35)
            store.save_settings(dict(enabled=True, bot_id=123456, owner_user_id=7, chat_id=7, projects=[str(project)]))
            original = tk.Tk
            def create_root():
                root = original()
                geometry = root.geometry
                root.geometry = lambda value=None: geometry(value.split('+')[0] + '+20000+20000') if value else geometry()
                def drive():
                    try:
                        buttons = [w.cget('text') for w in children(root) if isinstance(w, tk.Button)]
                        self.assertIn('TELEGRAM', buttons)
                        view = store.records('view-')[0][1]
                        request = OwnerActions(core).prepare(str(project), 'fixture', 'chat', body='Tin từ điện thoại 🙂')
                        store.write('job-gui', dict(id='gui', project=view['project'], bot_id=123456,
                            user_id=7, chat_id=7, instance_id=view['instance_id'], selection=view['selection'],
                            created_at=time.time(), op='owner', payload={'request': request}))
                        deadline = time.monotonic() + 5
                        while not store.read('result-gui') and time.monotonic() < deadline:
                            root.update()
                            time.sleep(.01)
                        self.assertEqual('saved', store.read('result-gui').get('status'))
                        root.update()
                        self.assertTrue(any('Tin từ điện thoại 🙂' in w.get('1.0', 'end-1c')
                                            for w in children(root) if isinstance(w, tk.Text)))
                        next(w for w in children(root) if isinstance(w, tk.Radiobutton)
                             and w.cget('text') == 'TẤT CẢ').invoke()
                        box = next(w for w in children(root) if isinstance(w, tk.Listbox))
                        deadline = time.monotonic() + 3
                        while box.size() < 2 and time.monotonic() < deadline:
                            root.update()
                            time.sleep(.01)
                        self.assertEqual(2, box.size())
                        old = store.records('view-')[0][1]
                        first = box.curselection()[0]
                        box.selection_clear(0, 'end')
                        box.selection_set(1 - first)
                        box.event_generate('<<ListboxSelect>>', when='now')
                        box.selection_clear(0, 'end')
                        box.selection_set(first)
                        box.event_generate('<<ListboxSelect>>', when='now')
                        fresh = store.records('view-')[0][1]
                        self.assertEqual(old['thread'], fresh['thread'])
                        self.assertNotEqual(old['selection'], fresh['selection'])
                    finally:
                        callback = root.protocol('WM_DELETE_WINDOW')
                        if callback:
                            root.tk.call(callback)
                        else:
                            root.destroy()
                root.mainloop = drive
                return root
            with patch.object(tk, 'Tk', side_effect=create_root), patch('traodoi_telegram_ui.ensure_worker'):
                core.cmd_view(argparse.Namespace(project=str(project), interval=1))
            self.assertFalse(store.records('view-'))


if __name__ == '__main__':
    unittest.main()
