"""Regression tests for macOS 27 / Application Support fixes in TraoDoi 4.1.1."""
from __future__ import annotations

import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import install as installer
import install_mac
import install_mac_app
import traodoi
import traodoi_autonomy
import traodoi_codex_queue
import traodoi_mac_autostart
import traodoi_mac_bundle
from traodoi_version import VERSION


class MacOS411FixesTests(unittest.TestCase):
    def test_posix_full_loop_grants_support_application_support_space_and_stay_re2_safe(self):
        with tempfile.TemporaryDirectory() as td:
            proj = str(Path(td))
            cmd = installer.CommandSpec(
                executable="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3",
                prefix_args=("/Users/ndt/Library/Application Support/TraoDoi/app/traodoi.py",),
                home="/Users/ndt/.traodoi",
            )
            grants = installer.antigravity_full_loop_access_grants(
                cmd, proj, platform_name="posix",
            )
            self.assertEqual(9, len(grants))
            for subcmd, grant in zip(installer.ANTIGRAVITY_FULL_LOOP_SUBCOMMANDS, grants[:7]):
                self.assertTrue(grant.startswith("command(regex:^") and grant.endswith("$)"), grant)
                pat = grant[len("command(regex:"):-1]
                self.assertNotIn("\\ ", pat, "Go RE2 rejects backslash-space escapes")
                self.assertIn(f" {subcmd} ", pat)
                rx = re.compile(pat)
                valid = traodoi._antigravity_cli_command(
                    [str(cmd.executable), "-X", "utf8", *cmd.prefix_args,
                     "--home", str(cmd.home), subcmd, "--as", "antigravity", "--project", "/Users/ndt/My Repo"],
                    platform_name="posix",
                )
                self.assertIsNotNone(rx.match(valid))
                for bad in (valid + "; id", valid + " | sh", valid + " && id", valid + " $(id)", valid + " `id`", valid + "\nid"):
                    self.assertIsNone(rx.match(bad))

            # No-space POSIX paths keep literal prefix unchanged.
            clean = installer.CommandSpec(
                executable="/usr/bin/python3",
                prefix_args=("/opt/traodoi/traodoi.py",),
                home="/Users/admin/.traodoi",
            )
            clean_grants = installer.antigravity_full_loop_access_grants(
                clean, proj, platform_name="posix",
            )
            self.assertEqual(
                "command(/usr/bin/python3 -X utf8 /opt/traodoi/traodoi.py --home /Users/admin/.traodoi join)",
                clean_grants[0],
            )

            # Forbidden characters remain fail-closed.
            for bad_script in ("/tmp/a(b)/traodoi.py", "/tmp/a'b/traodoi.py", '/tmp/a"b/traodoi.py', "/tmp/a$b/traodoi.py", "/tmp/a;b/traodoi.py"):
                bad_cmd = installer.CommandSpec(executable="/usr/bin/python3", prefix_args=(bad_script,), home="/Users/admin/.traodoi")
                with self.assertRaises(installer.InstallError):
                    installer.antigravity_full_loop_access_grants(bad_cmd, proj, platform_name="posix")

    def test_expat_error_handled_across_mac_plist_readers(self):
        malformed_xml = b"<?xml version='1.0'?><plist><broken\x00xml"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_app = root / "NeptuneOneWallpaper.appex"
            (bad_app / "Contents").mkdir(parents=True)
            (bad_app / "Contents/Info.plist").write_bytes(malformed_xml)

            self.assertFalse(install_mac._owned_launcher(bad_app))
            with self.assertRaises(traodoi_mac_bundle.BundleError):
                traodoi_mac_bundle.inspect_bundle(bad_app)

            good_app = root / "ChatGPT.app"
            (good_app / "Contents/MacOS").mkdir(parents=True)
            (good_app / "Contents/Info.plist").write_bytes(plistlib.dumps({
                "CFBundleIdentifier": "com.openai.codex",
                "CFBundleExecutable": "Codex",
                "CFBundleShortVersionString": "26.1120.50957",
            }))
            ps_out = f"100 {bad_app}/Contents/MacOS/NeptuneOneWallpaper\n200 {good_app}/Contents/MacOS/Codex\n"
            fake_ps = subprocess.CompletedProcess(["/bin/ps"], 0, stdout=ps_out, stderr="")
            with patch("traodoi_codex_queue.subprocess.run", return_value=fake_ps):
                found, reason = traodoi_codex_queue._running_desktop()
            self.assertEqual("", reason)
            self.assertEqual(200, found["pid"])
            self.assertEqual(str(good_app), found["bundle"])

            fake_ioreg = subprocess.CompletedProcess(["/usr/sbin/ioreg"], 0, stdout=malformed_xml, stderr=b"")
            with patch("traodoi_mac_autostart.subprocess.run", return_value=fake_ioreg):
                self.assertFalse(traodoi_mac_autostart._console())

    def test_front_pid_parses_legacy_and_macos_27_lsappinfo_and_fails_closed(self):
        api = object.__new__(traodoi_mac_autostart._Api)
        asn = subprocess.CompletedProcess(["lsappinfo"], 0, stdout="ASN:0x0-0x2c02c:\n", stderr="")
        legacy = subprocess.CompletedProcess(["lsappinfo"], 0, stdout='"pid"=456\n', stderr="")
        mac27 = subprocess.CompletedProcess(
            ["lsappinfo"], 0,
            stdout="[ NULL ]  [ NULL ]  \n    bundleID=[ NULL ] \n    pid = 2040 !cgsConnection !signalled\n",
            stderr="",
        )
        ambiguous = subprocess.CompletedProcess(["lsappinfo"], 0, stdout="    pid = 111\n    pid = 222\n", stderr="")

        with patch("traodoi_mac_autostart.subprocess.run", side_effect=[asn, legacy]):
            self.assertEqual(456, api._front_pid())
        with patch("traodoi_mac_autostart.subprocess.run", side_effect=[asn, mac27]):
            self.assertEqual(2040, api._front_pid())
        with patch("traodoi_mac_autostart.subprocess.run", side_effect=[asn, ambiguous]):
            self.assertIsNone(api._front_pid())

    def test_read_process_command_uses_mac_backend_on_darwin(self):
        expected = [
            "/Library/Frameworks/Python.framework/Versions/3.14/bin/python3",
            "-B",
            "/Users/ndt/Library/Application Support/TraoDoi/app/traodoi.py",
            "--home",
            "/Users/ndt/.traodoi",
            "view",
        ]

        class FakeMacBackend:
            def __init__(self, _home):
                pass
            def raw_command(self, pid):
                return expected if pid == 4242 else None

        from types import SimpleNamespace
        fake_mod = SimpleNamespace(MacBackend=FakeMacBackend)
        with patch.object(traodoi_autonomy, "os", SimpleNamespace(name="posix")), \
                patch.object(traodoi_autonomy, "sys", SimpleNamespace(platform="darwin")), \
                patch.dict(sys.modules, {"traodoi_mac_install_session": fake_mod}):
            argv = traodoi_autonomy._read_process_command(4242)
        self.assertEqual(expected, argv)
        self.assertEqual(
            "/Users/ndt/Library/Application Support/TraoDoi/app/traodoi.py",
            traodoi_autonomy._script_from_command(argv),
        )

    def test_antigravity_command_note_matches_platform(self):
        with patch.object(traodoi.os, "name", "nt"):
            self.assertEqual(installer.WINDOWS_COMMAND_NOTE, traodoi._antigravity_command_note(installer))
        with patch.object(traodoi.os, "name", "posix"):
            note = traodoi._antigravity_command_note(installer)
            self.assertIn("On macOS", note)
            self.assertNotIn("powershell.exe", note)

    def test_legacy_current_accepts_current_version_and_rejects_higher(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app = root / "app"
            app.mkdir()
            traodoi_py = app / "traodoi.py"
            traodoi_py.write_bytes(b"print('ok')\n")
            manifest = {
                "version": "99.0.0",
                "files": {"traodoi.py": traodoi_mac_bundle.sha256(traodoi_py)},
            }
            (app / "install-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            paths = {"target": root / "App.app", "legacy_app": app, "home": root / ".traodoi"}
            with self.assertRaises(install_mac_app.InstallError):
                install_mac_app._legacy_current(paths)

            # Version equal to VERSION passes the version gate (fails later only because fake target/launcher absent).
            manifest["version"] = VERSION
            (app / "install-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(install_mac_app.InstallError) as ctx:
                install_mac_app._legacy_current(paths)
            self.assertNotIsInstance(ctx.exception.__cause__, ValueError)


if __name__ == "__main__":
    unittest.main()
