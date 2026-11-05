"""Run the unittest suite with stdin closed and a per-test watchdog.

A test that runs longer than TRAODOI_TEST_TIMEOUT seconds (default 120) is a
failure: the watchdog prints the test id and every thread's stack, then exits
with status 3. Child CLI processes inherit /dev/null as stdin, so a command
that would read a body from stdin sees EOF instead of an open pipe.
"""
import faulthandler
import os
from pathlib import Path
import sys
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = float(os.environ.get("TRAODOI_TEST_TIMEOUT", "120"))
WATCHDOG_EXIT = 3
# Tests patch time.monotonic/time.sleep; the watchdog keeps the real clock.
_CLOCK = time.monotonic


class _Watchdog:
    def __init__(self, timeout):
        self.timeout = timeout
        self.current = None
        self.deadline = None
        self.lock = threading.Lock()
        self.tick = threading.Event()
        threading.Thread(target=self._run, name="test-watchdog", daemon=True).start()

    def start(self, test_id):
        with self.lock:
            self.current, self.deadline = test_id, _CLOCK() + self.timeout

    def stop(self):
        with self.lock:
            self.current = self.deadline = None

    def _run(self):
        while True:
            self.tick.wait(0.5)
            with self.lock:
                expired = self.deadline is not None and _CLOCK() > self.deadline
                test_id = self.current
            if expired:
                sys.stderr.write(f"\nWATCHDOG: {test_id} exceeded {self.timeout:g}s\n")
                faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
                sys.stderr.flush()
                os._exit(WATCHDOG_EXIT)


class WatchdogResult(unittest.TextTestResult):
    watchdog = None

    def startTest(self, test):
        self.watchdog.start(test.id())
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        self.watchdog.stop()


def main(argv):
    devnull = os.open(os.devnull, os.O_RDONLY)
    os.dup2(devnull, 0)
    os.close(devnull)
    sys.stdin = open(0, encoding="utf-8", closefd=False)
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    # Unit tests never touch the real login keychain (see telegram_test_secrets).
    import telegram_test_secrets  # noqa: F401
    WatchdogResult.watchdog = _Watchdog(TIMEOUT)
    names = argv[1:]
    loader = unittest.defaultTestLoader
    suite = (loader.loadTestsFromNames(names) if names
             else loader.discover(str(ROOT), pattern="test_*.py"))
    verbosity = int(os.environ.get("TRAODOI_TEST_VERBOSITY", "1"))
    result = unittest.TextTestRunner(resultclass=WatchdogResult,
                                     verbosity=verbosity).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
