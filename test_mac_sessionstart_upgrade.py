"""Regression for V5 phase0: Mac upgrade removes its legacy SessionStart listener."""
import json
import os
import unittest
from pathlib import Path
import install_mac as mac

@unittest.skipIf(os.name == "nt", "POSIX installer contract")
class MacSessionStartUpgrade(unittest.TestCase):
    def test_merge_removes_legacy_listener_preserves_foreign_and_stop(self):
        python = Path("/Library/Frameworks/Python.framework/Versions/3.14/bin/python3")
        script = Path("/Users/fixture/Library/Application Support/TraoDoi/app/traodoi.py")
        home = Path("/Users/fixture/.traodoi")
        foreign = {"type": "command", "command": "/usr/local/bin/other", "args": ["--keep"]}
        sync = {"type": "command", "command": str(python),
                "args": [str(script), "--home", str(home), "hook"], "timeout": 10}
        legacy = dict(sync, args=sync["args"] + ["--listen"], timeout=32400, asyncRewake=True)
        original = json.dumps({"theme": "dark", "hooks": {
            "SessionStart": [{"hooks": [foreign, sync, legacy]}],
            "Stop": [{"hooks": [foreign]}]}}).encode()
        merged = mac.merge_claude(original, python, script, home)
        settings = json.loads(merged)
        own = lambda event: [h for group in settings["hooks"][event]
                            for h in group["hooks"] if mac.owned_mac_hook(h)]
        start = own("SessionStart")
        self.assertEqual(1, len(start), "Upgrade must leave only the sync SessionStart hook")
        self.assertNotIn("--listen", start[0]["args"])
        self.assertFalse(start[0].get("asyncRewake", False))
        self.assertEqual(10, start[0]["timeout"])
        stop = own("Stop")
        self.assertEqual(1, len(stop))
        self.assertTrue(stop[0].get("asyncRewake"))
        self.assertEqual(32400, stop[0]["timeout"])
        self.assertEqual("dark", settings["theme"])
        for event in ("SessionStart", "Stop"):
            self.assertIn(foreign, [h for group in settings["hooks"][event] for h in group["hooks"]])
        self.assertEqual(merged, mac.merge_claude(merged, python, script, home))
        removed = json.loads(mac.merge_claude(merged, python, script, home, remove=True))
        for event in ("SessionStart", "Stop"):
            self.assertEqual([foreign], [h for group in removed["hooks"][event] for h in group["hooks"]])

if __name__ == "__main__":
    unittest.main()
