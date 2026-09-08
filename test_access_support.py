"""Source-only protocol test entrypoint. Never include this in a product build.

The explicit in-memory controller avoids production factories. It does not
change command arguments, snapshots, receipt rules, HOME or fixture histories.
"""
from pathlib import Path
import sys

from traodoi_access import AccessController, AccessSnapshot


def allow_controller():
    snapshot = AccessSnapshot(True, '1' * 32, 1, '2' * 64)
    return AccessController(lambda callback: callback(snapshot))


def inject_test_access(test_case=None):
    import traodoi
    previous = traodoi.configure_access(allow_controller())
    if test_case is not None:
        test_case.addCleanup(traodoi.configure_access, previous)
    return previous


def main(argv=None):
    import traodoi
    return traodoi.main(argv, access_controller=allow_controller(),
                        command_prefix=[sys.executable, str(Path(__file__).resolve())])


if __name__ == '__main__':
    raise SystemExit(main())
