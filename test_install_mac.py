"""macOS installer contract, run against a disposable HOME (no real config is touched)."""
import json
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import tempfile
import unittest

import install_mac as mac
import install as core

ROOT = Path(__file__).resolve().parent
PYTHON = Path("/opt/fixture/Python.framework/Versions/3.14/bin/python3")
FOREIGN_HOOK = {"type": "command", "command": "/usr/local/bin/other-tool", "args": ["--x"]}


@unittest.skipIf(os.name == "nt", "macOS installer")
class MacInstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.user = Path(temp.name).resolve() / "Người Dùng"
        self.source = Path(temp.name).resolve() / "source"
        self.source.mkdir(parents=True)
        for name in core.RUNTIME_FILES:
            (self.source / name).parent.mkdir(parents=True, exist_ok=True)  # vendor/tkdnd/...
            shutil.copy2(ROOT / name, self.source / name)
        self.paths = mac.layout(self.source, env={"HOME": str(self.user)})
        self.messages = []
        self.verified = []

    def install(self):
        return mac.install(self.paths, python=PYTHON, printer=self.messages.append,
                           probes={"python_probe": lambda python: "9.0.3",
                                   "codex_probe": lambda: "/Applications/ChatGPT.app/codex"},
                           verify=lambda paths, python: self.verified.append(python))

    def settings(self):
        return json.loads(self.paths["claude"].read_text(encoding="utf-8"))

    def owned(self):
        return [hook for groups in self.settings()["hooks"].values() for group in groups
                for hook in group["hooks"] if mac.owned_mac_hook(hook)]

    def test_layout_uses_application_support_and_user_traodoi(self):
        self.assertEqual(self.user / "Library/Application Support/TraoDoi/app", self.paths["app"])
        self.assertEqual(self.user / ".traodoi", self.paths["home"])
        self.assertEqual(self.user / "Applications" / (mac.DISPLAY_NAME + ".app"), self.paths["launcher"])

    def test_install_writes_runtime_hooks_codex_block_and_launcher(self):
        self.paths["claude"].parent.mkdir(parents=True)
        self.paths["claude"].write_text(json.dumps({"hooks": {"Stop": [{"hooks": [FOREIGN_HOOK]}]},
                                                    "theme": "dark"}), encoding="utf-8")
        result = self.install()
        manifest = json.loads((self.paths["app"] / "install-manifest.json").read_text("utf-8"))
        self.assertEqual(mac.VERSION, manifest["version"])
        self.assertEqual(set(core.RUNTIME_FILES), set(manifest["files"]))
        self.assertTrue((self.paths["app"] / "traodoi_keychain.py").is_file())
        settings = self.settings()
        self.assertEqual("dark", settings["theme"])
        self.assertIn(FOREIGN_HOOK, [h for g in settings["hooks"]["Stop"] for h in g["hooks"]])
        owned = self.owned()
        self.assertEqual(4, len(owned))  # SessionStart is sync-only; Stop keeps asyncRewake.
        for hook in owned:
            self.assertEqual(str(PYTHON), hook["command"])
            self.assertEqual([str(self.paths["app"] / "traodoi.py"), "--home",
                              str(self.paths["home"]), "hook"], hook["args"][:4])
        by_event = {event: [h for g in groups for h in g["hooks"] if mac.owned_mac_hook(h)]
                    for event, groups in settings["hooks"].items()}
        # PreToolUse/UserPromptSubmit/SessionStart stay synchronous; Stop rewakes.
        for event in ("PreToolUse", "UserPromptSubmit"):
            self.assertEqual([(10, None)], [(h["timeout"], h.get("asyncRewake")) for h in by_event[event]])
        self.assertEqual([(32400, True)], [(h["timeout"], h.get("asyncRewake")) for h in by_event["Stop"]])
        self.assertEqual([[]], [h["args"][4:] for h in by_event["SessionStart"]])
        self.assertEqual([(10, None)], [(h["timeout"], h.get("asyncRewake")) for h in by_event["SessionStart"]])
        block = self.paths["codex"].read_text(encoding="utf-8")
        self.assertIn(core.CODEX_START, block)
        self.assertIn("POSIX shell command", block)
        self.assertNotIn("powershell.exe", block)
        self.assertIn(f'"{PYTHON}" "{self.paths["app"] / "traodoi.py"}" --home', block)
        launcher = self.paths["launcher"]
        with (launcher / "Contents/Info.plist").open("rb") as stream:
            info = plistlib.load(stream)
        self.assertEqual((mac.BUNDLE_ID, mac.VERSION, "TraoDoi"),
                         (info["CFBundleIdentifier"], info["CFBundleShortVersionString"],
                          info["CFBundleExecutable"]))
        executable = launcher / "Contents/MacOS/TraoDoi"
        self.assertTrue(os.access(executable, os.X_OK))
        command = shlex.split(executable.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(["exec", str(PYTHON), "-B", str(self.paths["app"] / "traodoi.py"),
                          "--home", str(self.paths["home"]), "view"], command)
        self.assertTrue(self.paths["desktop"].is_symlink())
        self.assertEqual(launcher, Path(os.readlink(self.paths["desktop"])))
        self.assertEqual([PYTHON], self.verified)
        self.assertTrue((Path(result["backup"]) / "claude-settings.json").is_file())

    def test_rerun_is_idempotent_and_keeps_foreign_config(self):
        self.install()
        first = (self.paths["claude"].read_bytes(), self.paths["codex"].read_bytes())
        self.paths["codex"].write_text(self.paths["codex"].read_text("utf-8") + "\n# của tôi\n",
                                       encoding="utf-8")
        self.install()
        self.assertEqual(first[0], self.paths["claude"].read_bytes())
        self.assertEqual(4, len(self.owned()))
        text = self.paths["codex"].read_text("utf-8")
        self.assertEqual(1, text.count(core.CODEX_START))
        self.assertIn("# của tôi", text)
        self.assertFalse(self.paths["app"].with_name("app.previous").exists())

    def test_foreign_launcher_or_desktop_item_is_never_replaced(self):
        foreign = self.paths["launcher"] / "Contents"
        foreign.mkdir(parents=True)
        with (foreign / "Info.plist").open("wb") as stream:
            plistlib.dump({"CFBundleIdentifier": "com.example.other"}, stream)
        with self.assertRaises(mac.InstallError):
            self.install()
        self.assertFalse(self.paths["app"].exists())
        shutil.rmtree(self.paths["launcher"])
        self.paths["desktop"].parent.mkdir(parents=True)
        self.paths["desktop"].write_text("not ours")
        self.install()
        self.assertEqual("not ours", self.paths["desktop"].read_text())

    def test_missing_codex_or_invalid_settings_fail_before_any_change(self):
        with self.assertRaises(mac.InstallError):
            mac.install(self.paths, python=PYTHON, printer=self.messages.append,
                        probes={"python_probe": lambda python: "9.0.3", "codex_probe": lambda: None})
        self.paths["claude"].parent.mkdir(parents=True)
        self.paths["claude"].write_text("{broken", encoding="utf-8")
        with self.assertRaises(mac.InstallError):
            self.install()
        self.assertFalse(self.paths["app"].exists())
        self.assertFalse(self.paths["codex"].exists())
        self.assertEqual("{broken", self.paths["claude"].read_text(encoding="utf-8"))

    def test_uninstall_removes_integration_and_keeps_data(self):
        self.install()
        data = self.paths["home"] / "threads" / "giữ.jsonl"
        data.parent.mkdir(parents=True, exist_ok=True)
        data.write_text("{}\n", encoding="utf-8")
        mac.uninstall(self.paths, python=PYTHON, printer=self.messages.append)
        self.assertEqual([], self.owned())
        self.assertNotIn(core.CODEX_START, self.paths["codex"].read_text("utf-8"))
        self.assertFalse(self.paths["launcher"].exists())
        self.assertFalse(self.paths["desktop"].is_symlink())
        self.assertFalse(self.paths["app"].exists())
        self.assertTrue(data.is_file())

    def test_owned_hook_recognition_is_narrow(self):
        hook = {"type": "command", "command": str(PYTHON),
                "args": ["/Users/a/Library/Application Support/TraoDoi/app/traodoi.py",
                         "--home", "/Users/a/.traodoi", "hook"]}
        self.assertTrue(mac.owned_mac_hook(hook))
        self.assertTrue(mac.owned_mac_hook({**hook, "args": hook["args"] + ["--listen"]}))
        for bad in ({**hook, "command": "python3"},
                    {**hook, "command": "/usr/bin/node"},
                    {**hook, "args": ["/tmp/traodoi.py"] + hook["args"][1:]},
                    {**hook, "args": hook["args"][:3] + ["join"]},
                    {**hook, "type": "prompt"}, FOREIGN_HOOK):
            with self.subTest(bad=bad):
                self.assertFalse(mac.owned_mac_hook(bad))


if __name__ == "__main__":
    unittest.main()
