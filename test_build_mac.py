"""Packaging-contract fixtures only; never builds the real TraoDoi candidate."""
import hashlib,importlib.util,json,subprocess,sys,tempfile,unittest,zipfile
from pathlib import Path

class PackageContractTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.repo=self.root/'fixture';self.repo.mkdir()
        self.git('init','-q');self.git('config','user.name','Packaging fixture');self.git('config','user.email','fixture@example.invalid')
        self.git('config','core.autocrlf','false')
        binary=b'fixture binary bytes, not executable code\x00\xff';self.vendor='vendor/tkdnd/osx-arm64-tcl9/fixture.dylib'
        files={'install.py':"RUNTIME_FILES = ('install.py', 'traodoi_version.py', 'traodoi_drop.py', *(\"vendor/tkdnd/\" + _name for _name in _TKDND_PINNED))\n",
            'traodoi_version.py':"VERSION = '4.0.0'\n",'traodoi_drop.py':"PINNED_SHA256 = "+repr({'osx-arm64-tcl9/fixture.dylib':hashlib.sha256(binary).hexdigest()})+'\n',
            'INSTALL-MAC.command':'#!/bin/sh\necho fixture\n','README-MAC.md':'Fixture only\n',
            'CHANGELOG.md':'Fixture only\n','THIRD-PARTY-NOTICES.txt':'Fixture only\n',self.vendor:binary}
        for name,body in files.items():
            path=self.repo/name;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(body if isinstance(body,bytes) else body.encode())
        (self.repo/'INSTALL-MAC.command').chmod(0o755)
        self.git('add','.');self.git('update-index','--chmod=+x','INSTALL-MAC.command');self.git('commit','-qm','Fixture only')
        self.commit=self.git('rev-parse','HEAD')
        spec=importlib.util.spec_from_file_location('mac_v4_packager',Path(__file__).with_name('build_mac.py'))
        self.module=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.module)
    def git(self,*args):return subprocess.check_output(['git',*args],cwd=self.repo,text=True,stderr=subprocess.STDOUT).strip()
    def build(self):return self.module.build_package(self.repo,self.commit,self.root/'output',expected_version='4.0.0')
    def test_nested_vendor_complete_manifest_exact_bytes_and_executable_installer(self):
        receipt=self.build();prefix='TraoDoi-4.0.0-macOS-arm64/'
        with zipfile.ZipFile(receipt['path']) as archive:
            manifest=json.loads(archive.read(prefix+'build-manifest.json'))
            self.assertEqual(self.commit,manifest['source_sha']);self.assertIn(self.vendor,manifest['files'])
            for key in ('version','platform','architecture','build_id','package_type'):
                self.assertEqual(manifest[key],receipt[key])
            for name,digest in manifest['files'].items():self.assertEqual(digest,hashlib.sha256(archive.read(prefix+name)).hexdigest())
            self.assertTrue((archive.getinfo(prefix+'INSTALL-MAC.command').external_attr>>16)&0o111)
            self.assertNotIn(b'\r\n',archive.read(prefix+'INSTALL-MAC.command'))
        with self.assertRaises(FileExistsError):self.build()
    def test_expected_404_builds_same_version_and_exact_source(self):
        (self.repo/'traodoi_version.py').write_bytes(b"VERSION = '4.0.4'\n")
        self.git('add', 'traodoi_version.py')
        self.git('commit', '-qm', 'Fixture 4.0.4')
        self.commit = self.git('rev-parse', 'HEAD')
        script = Path(__file__).with_name('build_mac.py')
        result = subprocess.run([sys.executable, '-B', str(script), '--repo', str(self.repo),
            '--commit', self.commit, '--output', str(self.root/'output'), '--version', '4.0.4'],
            capture_output=True, text=True, timeout=20)
        self.assertEqual(0, result.returncode, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(self.commit, receipt['source_sha'])
        self.assertEqual('4.0.4', receipt['version'])
        self.assertEqual(f'TraoDoi-4.0.4-macOS-arm64-{self.commit[:7]}.zip', Path(receipt['path']).name)
        with zipfile.ZipFile(receipt['path']) as archive:
            prefix = 'TraoDoi-4.0.4-macOS-arm64/'
            self.assertEqual("VERSION = '4.0.4'\n", archive.read(prefix+'traodoi_version.py').decode())
            self.assertEqual('4.0.4', json.loads(archive.read(prefix+'build-manifest.json'))['version'])

    def test_dirty_checkout_refuses_before_an_artifact_is_written(self):
        (self.repo/'untracked.txt').write_text('keep user file')
        with self.assertRaisesRegex(ValueError,'clean'):self.build()
        self.assertFalse((self.root/'output').exists())
    def test_version_328_cannot_be_packaged_as_400(self):
        (self.repo/'traodoi_version.py').write_text("VERSION = '3.2.8'\n",encoding='utf-8')
        self.git('add','.');self.git('commit','-qm','Fixture old version');self.commit=self.git('rev-parse','HEAD')
        with self.assertRaisesRegex(ValueError,'4.0.0'):self.build()
        self.assertFalse((self.root/'output').exists())
    def test_pinned_vendor_mismatch_cannot_be_silently_omitted(self):
        (self.repo/self.vendor).write_bytes(b'wrong bytes');self.git('add','.');self.git('commit','-qm','Fixture wrong binary');self.commit=self.git('rev-parse','HEAD')
        with self.assertRaisesRegex(ValueError,'pinned'):self.build()
        self.assertFalse((self.root/'output').exists())

if __name__=='__main__':unittest.main()
