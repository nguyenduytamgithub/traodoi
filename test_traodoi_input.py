"""Native-message regression on disposable Tk widgets, not live typing proof."""
import ctypes
import argparse
from ctypes import wintypes
import gc
import os
import json
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

from traodoi_input import preserve_unicode_wm_char
import traodoi
from test_demo_helpers import install_active_trial


def setUpModule():
    global _trial_patch
    _trial_patch = install_active_trial(traodoi)


def tearDownModule():
    _trial_patch.stop()


@unittest.skipUnless(os.name == 'nt', 'Windows Unicode window messages')
class UnicodeInputTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry('200x100+20000+20000')
        self.widget = tk.Text(self.root, undo=True)
        self.widget.pack()
        self.root.update()
        self.widget.focus_force()
        self.root.update()
        self.user32 = ctypes.WinDLL('user32', use_last_error=True)
        self.user32.SendMessageW.argtypes = [wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
        self.user32.SendMessageW.restype = ctypes.c_ssize_t
        self.hwnd = self.widget.winfo_id()
        # Set only this test process's Tk decoder, not the OS keyboard layout.
        self.user32.SendMessageW(self.hwnd, 0x51, 163, 0)  # Vietnamese charset / CP1258

    def tearDown(self):
        self.user32.SendMessageW(self.hwnd, 0x51, 0, 0)
        self.root.destroy()

    def send_text(self, value):
        data = value.encode('utf-16le')
        for index in range(0,len(data),2):
            codepoint = int.from_bytes(data[index:index+2],'little')
            if codepoint in (8,13):
                self.user32.SendMessageW(self.hwnd,0x100,codepoint,1)
                self.user32.SendMessageW(self.hwnd,0x101,codepoint,1)
            else:
                self.user32.SendMessageW(self.hwnd,0x102,codepoint,1)
            self.root.update()

    def text(self):
        return self.widget.get('1.0','end-1c')

    def test_unicode_latin1_characters_do_not_become_cp1258_bytes(self):
        self.assertTrue(preserve_unicode_wm_char(self.widget))
        expected = 'đã, gõ, thì, gì, kì, rất kì lạ'
        self.send_text(expected)
        self.assertEqual(expected,self.text())

    def test_toplevel_delivery_is_correct_only_while_composer_has_focus(self):
        preserve_unicode_wm_char(self.widget)
        self.hwnd = self.root.winfo_id()
        self.send_text('ãõì')
        self.assertEqual('ãõì',self.text())
        self.root.geometry('300x300+20000+20000')
        self.widget.configure(height=3)
        other = tk.Text(self.root, height=3)
        other.pack()
        self.root.update()
        other.focus_force()
        self.root.update()
        self.assertIs(other,self.root.focus_get())
        self.send_text('ã')
        self.assertEqual('ă',other.get('1.0','end-1c'))
        self.assertEqual('ãõì',self.text())

    def test_replace_i_after_unikey_backspace_retains_the_accented_letter(self):
        preserve_unicode_wm_char(self.widget)
        self.send_text('thi\bì')
        self.assertEqual('thì',self.text())

    def test_closed_widget_stays_locked_and_retains_draft_when_reopened(self):
        preserve_unicode_wm_char(self.widget)
        self.widget.insert('1.0','draft thì')
        self.widget.configure(state='disabled')
        self.send_text('ãõì\b')
        self.assertEqual('draft thì',self.text())
        self.widget.configure(state='normal')
        self.send_text(' đã')
        self.assertEqual('draft thì đã',self.text())

    def test_combining_marks_and_surrogate_pairs_are_not_normalized(self):
        preserve_unicode_wm_char(self.widget)
        expected = 'thi\u0300 🙂 đ ế ạ'
        self.send_text(expected)
        self.assertEqual(expected,self.text())

    def test_reinstall_and_gc_do_not_duplicate_input_or_lose_callback(self):
        preserve_unicode_wm_char(self.widget)
        preserve_unicode_wm_char(self.widget)
        gc.collect()
        self.send_text('ãõì')
        self.assertEqual('ãõì',self.text())

    def test_destroy_removes_native_callbacks_before_widget_is_collected(self):
        preserve_unicode_wm_char(self.widget)
        callback, detach, common, user32 = self.widget._unicode_char_guard
        common.GetWindowSubclass.argtypes = [wintypes.HWND,type(callback),ctypes.c_size_t,ctypes.POINTER(ctypes.c_size_t)]
        common.GetWindowSubclass.restype = wintypes.BOOL
        handles = tuple(dict.fromkeys((self.hwnd,self.root.winfo_id(),user32.GetParent(self.root.winfo_id()))))
        reference = ctypes.c_size_t()
        for handle in handles:
            self.assertTrue(common.GetWindowSubclass(handle,callback,id(self.widget),ctypes.byref(reference)))
        self.widget.destroy()
        for handle in handles:
            self.assertFalse(common.GetWindowSubclass(handle,callback,id(self.widget),ctypes.byref(reference)))
        detach()  # safe repeated cleanup
        gc.collect()
        self.widget = tk.Text(self.root)
        self.widget.pack()
        self.widget.focus_force()
        self.root.update()
        self.hwnd = self.widget.winfo_id()
        preserve_unicode_wm_char(self.widget)
        self.send_text('ãõì')
        self.assertEqual('ãõì',self.text())

    def test_partial_native_install_failure_removes_successful_hooks(self):
        actual_loader = ctypes.WinDLL
        common = actual_loader('comctl32',use_last_error=True)
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t,wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM,ctypes.c_size_t,ctypes.c_size_t)
        common.SetWindowSubclass.argtypes = [wintypes.HWND,callback_type,ctypes.c_size_t,ctypes.c_size_t]
        common.SetWindowSubclass.restype = wintypes.BOOL
        common.RemoveWindowSubclass.argtypes = [wintypes.HWND,callback_type,ctypes.c_size_t]
        common.RemoveWindowSubclass.restype = wintypes.BOOL
        installed = []
        def install(handle,callback,ident,data):
            if len(installed) == 2:
                ctypes.set_last_error(5)
                return False
            success = common.SetWindowSubclass(handle,callback,ident,data)
            if success:
                installed.append((handle,callback,ident))
            return success
        remove = Mock(wraps=common.RemoveWindowSubclass)
        wrapper = SimpleNamespace(SetWindowSubclass=Mock(side_effect=install),
                                  RemoveWindowSubclass=remove,DefSubclassProc=common.DefSubclassProc)
        with patch('ctypes.WinDLL',side_effect=lambda name,**kw: wrapper if name=='comctl32' else actual_loader(name,**kw)):
            with self.assertRaises(OSError):
                preserve_unicode_wm_char(self.widget)
        self.assertEqual(2,len(installed))
        self.assertEqual(installed,[call.args for call in remove.call_args_list])
        self.assertFalse(hasattr(self.widget,'_unicode_char_guard'))
        # A successful retry must work after the failed partial install.
        preserve_unicode_wm_char(self.widget)
        self.send_text('ãõì')
        self.assertEqual('ãõì',self.text())

    def test_return_and_shift_return_bindings_remain_owned_by_tk(self):
        sent = []
        self.widget.bind('<Return>',lambda event: (sent.append(self.text()),'break')[1])
        self.widget.bind('<Shift-Return>',lambda event: None)
        before = (self.widget.bind('<Return>'),self.widget.bind('<Shift-Return>'))
        preserve_unicode_wm_char(self.widget)
        self.assertEqual(before,(self.widget.bind('<Return>'),self.widget.bind('<Shift-Return>')))
        self.send_text('đã')
        keyboard_type = ctypes.c_ubyte * 256
        keyboard = keyboard_type()
        self.user32.GetKeyboardState.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
        self.user32.SetKeyboardState.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
        self.assertTrue(self.user32.GetKeyboardState(keyboard))
        shifted = keyboard_type(*keyboard)
        shifted[0x10] |= 0x80  # calling test thread's Shift state only
        shifted[0xa0] |= 0x80
        try:
            self.assertTrue(self.user32.SetKeyboardState(shifted))
            self.user32.SendMessageW(self.hwnd,0x100,0x10,1)
            self.send_text('\r')
        finally:
            self.user32.SetKeyboardState(keyboard)
            self.user32.SendMessageW(self.hwnd,0x101,0x10,1)
        self.assertEqual([],sent)
        self.assertEqual('đã\n',self.text())
        self.send_text('thì\r')
        self.assertEqual(['đã\nthì'],sent)
        self.assertEqual('đã\nthì',self.text())


@unittest.skipUnless(os.name == 'nt', 'Windows GUI input round trip')
class GuiInputRoundTripTests(unittest.TestCase):
    def test_native_unicode_reaches_real_send_payload_and_jsonl_once(self):
        import traodoi
        previous_home = traodoi.BUS
        root = tk.Tk()
        root.withdraw()
        user32 = ctypes.WinDLL('user32',use_last_error=True)
        user32.SendMessageW.argtypes = [wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
        user32.SendMessageW.restype = ctypes.c_ssize_t
        def descendants(parent):
            for child in parent.winfo_children():
                yield child
                yield from descendants(child)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                project = home/'project'
                project.mkdir()
                traodoi._set_bus(home)
                traodoi.cmd_new(argparse.Namespace(title='Input fixture',sender='user',id='input-fixture',
                    project=str(project),max_rounds=3,decider='user',debate=False,
                    text='Sample only',file=None,from_gui=True))
                expected = 'đã, gõ, thì, gì, kì, rất kì lạ; thi\u0300 🙂'
                def exercise():
                    # Own mapped window only; these are messages, not physical Telex.
                    root.geometry('1000x700+20000+20000')
                    root.deiconify()
                    root.update()
                    chat = next(w for w in descendants(root)
                                if isinstance(w,tk.LabelFrame) and w.cget('text').startswith('Bạn nói'))
                    say = next(w for w in descendants(chat) if isinstance(w,tk.Text))
                    say.focus_force()
                    root.update()
                    self.assertIs(say,root.focus_get())
                    hwnd = root.winfo_id()
                    user32.SendMessageW(hwnd,0x51,163,0)
                    try:
                        data = expected.encode('utf-16le')
                        for index in range(0,len(data),2):
                            user32.SendMessageW(hwnd,0x102,int.from_bytes(data[index:index+2],'little'),1)
                            root.update()
                        self.assertEqual(expected,say.get('1.0','end-1c'))
                        user32.SendMessageW(hwnd,0x100,13,1)
                        user32.SendMessageW(hwnd,0x101,13,1)
                        root.update()
                        self.assertEqual('',say.get('1.0','end-1c'))
                        self.assertEqual(1,post.call_count)
                        self.assertEqual(expected,post.call_args.args[0].text)
                        records = [json.loads(line) for line in
                                   (home/'threads/input-fixture.jsonl').read_text(encoding='utf-8').splitlines()]
                        messages = [r['text'] for r in records if r.get('kind') == 'message']
                        self.assertEqual(['Sample only',expected],messages)
                    finally:
                        user32.SendMessageW(hwnd,0x51,0,0)
                with patch('tkinter.Tk',return_value=root), patch.object(root,'mainloop',side_effect=exercise), \
                        patch.object(traodoi,'cmd_post',wraps=traodoi.cmd_post) as post:
                    try:
                        self.assertEqual(0,traodoi.cmd_view(argparse.Namespace(interval=1,project=str(project))))
                    finally:
                        for pending in root.tk.splitlist(root.tk.call('after','info')):
                            root.after_cancel(pending)
                        close = root.protocol('WM_DELETE_WINDOW')
                        if close:
                            root.tk.call(close)
        finally:
            traodoi._set_bus(previous_home)
            try:
                root.destroy()
            except tk.TclError:
                pass
