"""Regression tests for macOS bounded scrollable confirmation dialogs in traodoi.py."""

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import install as installer
import traodoi


class AntigravityMacDialogTests(unittest.TestCase):
    def test_compute_dialog_geometry_clamps_to_screen_bounds(self):
        for sw, sh in [(1440, 900), (1280, 800), (800, 600), (640, 480)]:
            w, h, x, y = traodoi._compute_dialog_geometry(sw, sh)
            self.assertLessEqual(w, sw - 40)
            self.assertLessEqual(h, sh - 100)
            self.assertGreaterEqual(x, 20)
            self.assertGreaterEqual(y, 48)
            self.assertLessEqual(x + w, sw)
            self.assertLessEqual(y + h, sh)

    def test_askyesno_safe_routes_long_antigravity_summary_to_scrollable_dialog(self):
        cmd = installer.command_spec(
            Path("/Library/Frameworks/Python.framework/Versions/3.14/bin/python3"),
            Path("/Users/ndt/.traodoi"),
            REPO / "traodoi.py",
        )
        summary = traodoi._antigravity_enable_summary(
            cmd, "/Users/ndt/Desktop/WORKSPACE/THUNG QUA TET", full_access=True
        )
        self.assertGreater(len(summary), 1000)

        fake_parent = object()
        with (
            mock.patch.object(traodoi.sys, "platform", "darwin"),
            mock.patch.object(traodoi, "_confirm_scrollable_dialog", return_value=True) as scroll_mock,
            mock.patch("tkinter.messagebox.askyesno") as native_mock,
        ):
            res = traodoi._askyesno_safe(
                "Bật Antigravity cho dự án này (toàn quyền)?",
                summary,
                parent=fake_parent,
                default="no",
                ok_label="Đồng ý bật",
                cancel_label="Hủy",
                force_scrollable=True,
            )
            self.assertTrue(res)
            scroll_mock.assert_called_once()
            native_mock.assert_not_called()

    def test_askyesno_safe_delegates_short_prompt_to_native_messagebox(self):
        fake_parent = object()
        with (
            mock.patch.object(traodoi.sys, "platform", "darwin"),
            mock.patch.object(traodoi, "_confirm_scrollable_dialog") as scroll_mock,
            mock.patch("tkinter.messagebox.askyesno", return_value=False) as native_mock,
        ):
            res = traodoi._askyesno_safe("Xác nhận?", "Ngắn gọn.", parent=fake_parent, default="no")
            self.assertFalse(res)
            native_mock.assert_called_once()
            scroll_mock.assert_not_called()

    def test_live_tk_scrollable_dialog_renders_bounded_and_closes_on_escape(self):
        import tkinter as tk

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

        root.withdraw()
        long_body = "\n".join(f"• quyền số {i}: " + ("x" * 160) for i in range(40))
        inspected = {}

        def _inspect_and_escape():
            children = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
            if not children:
                root.after(50, _inspect_and_escape)
                return
            dlg = children[0]
            dlg.update_idletasks()
            inspected["w"] = dlg.winfo_width()
            inspected["h"] = dlg.winfo_height()
            inspected["sw"] = root.winfo_screenwidth()
            inspected["sh"] = root.winfo_screenheight()
            inspected["has_text"] = any(
                isinstance(c, tk.Text)
                for f in dlg.winfo_children()
                for c in f.winfo_children()
            )
            buttons = [
                c
                for f in dlg.winfo_children()
                for c in f.winfo_children()
                if isinstance(c, tk.Button)
            ]
            inspected["buttons"] = [c.cget("text") for c in buttons]
            inspected["escape_bound"] = bool(dlg.bind("<Escape>"))
            cancel_btn = next((b for b in buttons if b.cget("text") == "Hủy"), None)
            if cancel_btn is not None:
                cancel_btn.invoke()
            else:
                dlg.destroy()

        root.after(150, _inspect_and_escape)
        try:
            ans = traodoi._confirm_scrollable_dialog(
                root,
                "Test Antigravity Dialog",
                long_body,
                ok_label="Đồng ý bật",
                cancel_label="Hủy",
                default_ok=False,
            )
        finally:
            root.destroy()

        self.assertFalse(ans)
        self.assertTrue(inspected.get("has_text"))
        self.assertTrue(inspected.get("escape_bound"))
        self.assertIn("Đồng ý bật", inspected.get("buttons", []))
        self.assertIn("Hủy", inspected.get("buttons", []))
        self.assertLessEqual(inspected["h"], inspected["sh"] - 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
