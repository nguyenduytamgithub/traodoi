from unittest.mock import patch
import os
from pathlib import Path
import sys

from traodoi_demo_trial import TrialAccessError, TrialStatus


class FakeTrial:
    def __init__(self, mode="active", *, has_gui=True):
        self.status_value = TrialStatus(
            mode=mode, edition="demo:0.0.4",
            used_ms=0 if mode == "active" else 172800000,
            remaining_ms=172800000 if mode == "active" else 0,
            device_code="0123456789ab", has_gui=has_gui,
            error_code=None,
        )
        self.required = 0
        self.opened = 0
        self.closed = 0

    def status(self):
        return self.status_value

    def checkpoint(self, *, force=False):
        return self.status_value

    def require_new_work(self):
        self.required += 1
        if self.status_value.mode != "active" or not self.status_value.has_gui:
            raise TrialAccessError(self.status_value)
        return self.status_value

    def open_gui(self):
        self.opened += 1
        return self.status_value

    def close_gui(self):
        self.closed += 1
        return self.status_value


def install_active_trial(module):
    fake = FakeTrial()
    trial_patch = patch.object(module, "get_demo_trial", return_value=fake)
    trial_patch.start()
    return trial_patch


def active_trial_cli_command(*args):
    code = (
        "import sys,traodoi; from test_demo_helpers import FakeTrial; "
        "traodoi.get_demo_trial=lambda:FakeTrial(); "
        "raise SystemExit(traodoi.main(sys.argv[1:]))"
    )
    return [sys.executable, "-c", code, *map(str, args)]


def active_trial_subprocess_env(env, root):
    """Install a test-only site hook so generated source commands use FakeTrial."""
    hook_dir = Path(root) / "fake-trial-site"
    hook_dir.mkdir(parents=True, exist_ok=True)
    (hook_dir / "sitecustomize.py").write_text(
        "import traodoi_demo_trial as trial\n"
        "import traodoi_demo_windows as windows\n"
        "status = trial.TrialStatus('active', 'demo:0.0.4', 0, 172800000, "
        "'0123456789ab', True, None)\n"
        "windows.WindowsTrialIO = lambda: object()\n"
        "trial.TrialRuntime.status = lambda self: status\n"
        "trial.TrialRuntime.checkpoint = lambda self, force=False: status\n"
        "trial.TrialRuntime.open_gui = lambda self: status\n"
        "trial.TrialRuntime.close_gui = lambda self: status\n"
        "trial.TrialRuntime.require_new_work = lambda self: status\n",
        encoding="utf-8",
    )
    updated = dict(env)
    paths = [str(hook_dir), str(Path(__file__).resolve().parent)]
    if updated.get("PYTHONPATH"):
        paths.append(updated["PYTHONPATH"])
    updated["PYTHONPATH"] = os.pathsep.join(paths)
    updated["PYTHONDONTWRITEBYTECODE"] = "1"
    return updated
