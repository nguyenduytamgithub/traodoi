"""Installation identity across macOS canonical Unicode spellings."""
from pathlib import Path
import sys
import tempfile
import unicodedata
import unittest
from unittest.mock import patch

import traodoi
from test_install_session import FakeDesktop
from traodoi_bridge import RuntimePaths, write_project_window_owner
from traodoi_install_session import InstallSession, SessionError


class MacPathIdentityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.paths = RuntimePaths(self.root / 'home')
        self.project = self.root / 'project'
        self.project.mkdir()
        self.executable = (self.root / 'MÃI LÀ ANH EM.app' /
                           'Contents' / 'MacOS' / 'TraoDoi')
        self.executable.parent.mkdir(parents=True)
        self.executable.write_bytes(b'identity fixture, never executed')
        self.nfd_executable = unicodedata.normalize('NFD', str(self.executable))
        self.backend = FakeDesktop(self.paths, self.executable)
        self.backend.add_view(self.project)
        self.session = InstallSession({'home': self.paths.home}, self.executable,
                                      backend=self.backend, timeout=.2)
        self.addCleanup(self.session.release)

    @unittest.skipUnless(sys.platform == 'darwin', 'Mac filesystem identity')
    def test_decomposed_argv_is_captured_and_closed_normally(self):
        self.assertTrue(Path(self.nfd_executable).samefile(self.executable))
        self.backend.commands[400][0] = self.nfd_executable
        views = self.session.capture()
        self.assertEqual([400], [view['process']['pid'] for view in views])
        self.assertEqual('test-channel', views[0]['channel'])
        self.session.close_and_drain()
        self.assertEqual([400], self.backend.closed)
        self.assertNotIn(400, self.backend.processes)

    @unittest.skipUnless(sys.platform == 'darwin', 'Mac filesystem identity')
    def test_decomposed_owner_matches_same_live_image(self):
        write_project_window_owner(self.paths, self.project, instance_id='nfd-owner',
                                   pid=400, executable=self.nfd_executable)
        views = self.session.capture()
        self.assertEqual('nfd-owner', views[0]['owner']['instance_id'])
        self.session.close_and_drain()
        self.assertEqual([400], self.backend.closed)

    @unittest.skipUnless(sys.platform == 'darwin', 'Mac filesystem identity')
    def test_different_executable_still_refuses_before_close(self):
        other = self.root / 'different' / self.executable.relative_to(self.root)
        self.backend.commands[400][0] = unicodedata.normalize('NFD', str(other))
        with self.assertRaises(SessionError):
            self.session.capture()
        self.assertEqual([], self.backend.closed)

    @unittest.skipUnless(sys.platform == 'darwin', 'Mac filesystem identity')
    def test_same_unicode_file_does_not_authorize_reused_pid(self):
        self.backend.commands[400][0] = self.nfd_executable
        self.session.capture()
        self.backend.processes[400]['birth'] = 'reused-pid'
        with self.assertRaises(SessionError):
            self.session.close_and_drain()
        self.assertEqual([], self.backend.closed)

    @unittest.skipUnless(sys.platform == 'darwin', 'Mac owner recovery boundary')
    def test_native_owner_recovery_accepts_same_file_but_rejects_other_image(self):
        owner = write_project_window_owner(
            self.paths, self.project, instance_id='nfd-owner', pid=400,
            executable=self.nfd_executable)
        command = [self.nfd_executable, '--home', str(self.paths.home),
                   'view', '--project', str(self.project)]
        cases = ((str(self.executable), True),
                 (str(self.root / 'different' / 'TraoDoi'), False))
        with patch.object(traodoi, '__compiled__', True, create=True), \
                patch.object(traodoi.sys, 'argv', [str(self.executable)]), \
                patch.object(traodoi, 'BUS', self.paths.home):
            for live_image, accepted in cases:
                with self.subTest(live_image=live_image):
                    closed = []
                    ok, reason = traodoi.terminate_project_window_owner(
                        self.paths, self.project, owner,
                        process_image=lambda _pid: live_image,
                        process_command=lambda _pid: list(command),
                        terminator=lambda pid: closed.append(pid) or True)
                    self.assertEqual(accepted, ok, reason)
                    self.assertEqual([400] if accepted else [], closed)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows paths stay distinct')
    def test_windows_distinct_unicode_spelling_is_not_collapsed(self):
        other = Path(self.nfd_executable)
        other.parent.mkdir(parents=True)
        other.write_bytes(b'a different Windows file')
        self.assertFalse(other.samefile(self.executable))
        self.assertNotEqual(traodoi._canonical_executable(other),
                            traodoi._canonical_executable(self.executable))
        self.backend.commands[400][0] = str(other)
        with self.assertRaises(SessionError):
            self.session.capture()
        self.assertEqual([], self.backend.closed)

    @unittest.skipUnless(sys.platform == 'darwin', 'Mac volume identity boundary')
    def test_unicode_alias_requires_same_file_evidence(self):
        self.backend.commands[400][0] = self.nfd_executable
        for result in (False, OSError('volume unavailable')):
            with self.subTest(same_file=result):
                kwargs = ({'side_effect': result} if isinstance(result, OSError)
                          else {'return_value': result})
                with patch.object(Path, 'samefile', **kwargs):
                    with self.assertRaises(SessionError):
                        self.session.capture()
                    self.assertNotEqual(
                        traodoi._canonical_executable(self.nfd_executable),
                        traodoi._canonical_executable(self.executable))
                self.assertEqual([], self.backend.closed)


if __name__ == '__main__':
    unittest.main()
