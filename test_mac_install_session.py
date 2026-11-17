"""Mac installer boundaries; native adapter also has a Darwin-only self probe."""
import copy
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock

from traodoi_mac_install_session import (MacBackend, parse_procargs, parse_domain,
                                         consume_close_request, close_request_path)


class MacContractTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'darwin', 'real Mac path aliases')
    def test_native_path_comparison_recognizes_the_same_directory_through_an_alias(self):
        from traodoi_install_session import _path_key
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            real = root/'real'
            real.mkdir()
            alias = root/'alias'
            alias.symlink_to(real, target_is_directory=True)
            self.assertEqual(_path_key(alias), _path_key(real))

    def test_native_argv_keeps_unicode_spaces_and_does_not_parse_environment(self):
        words = ['/Applications/MÃI LÀ ANH EM.app/Contents/MacOS/TraoDoi',
                 '--home', '/Users/Example/Thư mục', 'view', '--project', '/Project A']
        data = struct.pack('=i', len(words)) + b'/image\0\0' + b'\0'.join(
            word.encode() for word in words) + b'\0PRIVATE=not-an-argument\0'
        self.assertEqual(parse_procargs(data), words)
        with self.assertRaises(ValueError):
            parse_procargs(struct.pack('=i', 9000) + b'/image\0')

    def test_domain_reads_only_root_security_context(self):
        text = ('gui/501 = {\n\ttype = login\n\tsession = Aqua\n'
                '\tservices = {\n\t\tuid = 0\n\t\tasid = 1\n\t}\n'
                '\tsecurity context = {\n\t\tuid = 501\n\t\tasid = 98765\n\t}\n}')
        self.assertEqual(parse_domain(text), {'user': 501, 'session': 98765,
                                            'type': 'login', 'desktop': 'Aqua'})
        with self.assertRaises(ValueError):
            parse_domain('pid/1 = {\n\tservices = {\n\t\tuid = 501\n\t\tasid = 98765\n\t}\n}')

    @unittest.skipUnless(sys.platform == 'darwin', 'libproc and sysctl are macOS APIs')
    def test_native_current_process_identity_and_exact_argv(self):
        backend = MacBackend(Path(tempfile.gettempdir()))
        record = backend.snapshot(os.getpid())
        self.assertEqual(record['user'], os.getuid())
        self.assertEqual(record['pid'], os.getpid())
        self.assertTrue(Path(record['executable']).is_file())
        self.assertLessEqual(record['started_at'], time.time())
        self.assertTrue(backend.command(os.getpid()))
        self.assertEqual(backend.snapshot(os.getpid()), record)


class MacCloseRequestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.process = dict(pid=45, executable='/Applications/App.app/Contents/MacOS/TraoDoi',
                            user=501, session=10027, started_at=100., birth='100.0')
        self.installer = dict(self.process, pid=46, started_at=101., birth='101.0',
                              executable='/Downloads/App.app/Contents/MacOS/TraoDoi')
        self.owner = dict(project='/Project A', pid=45, executable=self.process['executable'],
                          instance_id='abc', updated_at=105.)
        self.request = dict(schema=1, request_id='a'*32, created_at=110.,
                            process=self.process, installer=self.installer, owner=self.owner)
        self.backend = Mock()
        self.backend.snapshot.side_effect = lambda pid: {45: self.process, 46: self.installer}.get(pid)
        self.backend.current_identity.return_value = {'user': 501, 'session': 10027}
        self.close, self.verify = Mock(), Mock()
        self.path = close_request_path(self.home, 45)
        self.path.parent.mkdir()

    def check(self, request=None, **kwargs):
        self.path.write_text(json.dumps(self.request if request is None else request), encoding='utf-8')
        return consume_close_request(self.home, self.process, self.owner, self.close,
                                     backend=self.backend, verify_installer=self.verify,
                                     installer_locked=kwargs.pop('installer_locked', lambda: True),
                                     now=110., **kwargs)

    def test_exact_live_request_closes_once_and_removes_request(self):
        self.assertTrue(self.check())
        self.close.assert_called_once_with()
        self.verify.assert_called_once_with(self.installer['executable'])
        self.assertFalse(self.path.exists())

    def test_changed_owner_birth_session_and_expired_request_do_not_close(self):
        mutations = [('owner', 'instance_id', 'new'), ('process', 'birth', 'other'),
                     ('installer', 'session', 500)]
        for section, key, value in mutations:
            with self.subTest(section=section, key=key):
                request = copy.deepcopy(self.request)
                request[section][key] = value
                self.assertFalse(self.check(request))
        for stamp in (0., 112.):
            self.assertFalse(self.check(dict(self.request, created_at=stamp)))
        self.close.assert_not_called()

    def test_missing_installer_lock_or_invalid_signature_never_closes(self):
        self.assertFalse(self.check(installer_locked=lambda: False))
        self.verify.side_effect = ValueError('signature mismatch')
        self.assertFalse(self.check())
        self.close.assert_not_called()

    def test_recheck_after_signature_rejects_process_change(self):
        self.verify.side_effect = lambda _: self.installer.update(birth='changed')
        self.assertFalse(self.check())
        self.close.assert_not_called()

    def test_recheck_after_signature_rejects_replaced_owner(self):
        self.path.write_text(json.dumps(self.request), encoding='utf-8')
        owners = Mock(side_effect=[self.owner, dict(self.owner, instance_id='replacement')])
        self.assertFalse(consume_close_request(
            self.home, self.process, owners, self.close, backend=self.backend,
            verify_installer=self.verify, installer_locked=lambda: True, now=110.))
        self.close.assert_not_called()


if __name__ == '__main__':
    unittest.main()
