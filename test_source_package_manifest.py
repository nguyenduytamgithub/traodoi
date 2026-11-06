"""Real file/rollback checks for source-package identity; disposable paths only."""
import hashlib,json,shutil,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import install as core

ROOT=Path(core.__file__).resolve().parent

class SourcePackageManifestTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.source=self.root/'source';self.source.mkdir()
        for name in core.RUNTIME_FILES:
            target=self.source/name;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(ROOT/name,target)
        self.paths={'source':self.source,'app':self.root/'local/TraoDoi/app',
            'local':self.root/'local','home':self.root/'home'}
        self.manifest=dict(schema=1,product='TraoDoi',version=core.VERSION,
            source_sha='a'*40,platform='macos',architecture='arm64',build_id='fixture-source-build',
            package_type='source-installer',files={name:hashlib.sha256((self.source/name).read_bytes()).hexdigest()
                for name in core.RUNTIME_FILES})
        self.save()
    def save(self):
        self.raw=(json.dumps(self.manifest,ensure_ascii=False,indent=2)+'\n').encode()
        (self.source/'build-manifest.json').write_bytes(self.raw)
    def stage(self):return core.stage_runtime(self.paths,Path('/fixture/python'))
    def test_installed_manifest_retains_source_identity_and_exact_runtime_hashes(self):
        result=self.stage()
        actual=json.loads((self.paths['app']/'install-manifest.json').read_text(encoding='utf-8'))
        for key in ('source_sha','platform','architecture','build_id','package_type'):
            self.assertEqual(self.manifest[key],actual.get(key),key)
        self.assertEqual(hashlib.sha256(self.raw).hexdigest(),actual.get('source_manifest_sha256'))
        self.assertEqual(self.manifest['files'],actual['files'])
        self.assertEqual(actual,result['manifest'])
    def test_changed_payload_is_rejected_before_replacing_existing_runtime(self):
        self.paths['app'].mkdir(parents=True)
        marker=self.paths['app']/'keep';marker.write_bytes(b'old installation')
        (self.source/'traodoi.py').write_bytes(b'changed source')
        with self.assertRaises(core.InstallError):self.stage()
        self.assertEqual(b'old installation',marker.read_bytes())
        self.assertFalse(self.paths['app'].with_name('app.previous').exists())
    def test_wrong_version_incomplete_inventory_and_unsafe_paths_are_rejected(self):
        for change in ('version','missing','traversal'):
            with self.subTest(change=change):
                self.paths['local']=self.root/change
                self.paths['app']=self.paths['local']/'TraoDoi/app'
                original=json.loads(json.dumps(self.manifest))
                if change=='version':self.manifest['version']='0.0.0'
                elif change=='missing':self.manifest['files'].pop('traodoi.py')
                else:self.manifest['files']['../outside']='b'*64
                self.save()
                with self.assertRaises(core.InstallError):self.stage()
                self.assertFalse(self.paths['app'].exists())
                self.manifest=original
    def test_legacy_source_without_package_manifest_keeps_existing_install_contract(self):
        (self.source/'build-manifest.json').unlink()
        result=self.stage()
        self.assertEqual(core.VERSION,result['manifest']['version'])
        self.assertNotIn('source_sha',result['manifest'])

    def test_self_consistent_manifest_cannot_replace_the_pinned_tkdnd_bytes(self):
        name='vendor/tkdnd/'+next(iter(core._TKDND_PINNED))
        (self.source/name).write_bytes(b'wrong pinned payload')
        self.manifest['files'][name]=hashlib.sha256(b'wrong pinned payload').hexdigest()
        self.save()
        with self.assertRaisesRegex(core.InstallError,'TkDND'):self.stage()
        self.assertFalse(self.paths['app'].exists())

    def test_manifest_changed_during_copy_keeps_the_original_installation(self):
        self.paths['app'].mkdir(parents=True)
        marker=self.paths['app']/'keep';marker.write_bytes(b'old installation')
        original=core.shutil.copy2
        def copy(source,target):
            result=original(source,target)
            if Path(source).name=='traodoi.py':
                self.manifest['source_sha']='b'*40
                self.save()
            return result
        with patch.object(core.shutil,'copy2',side_effect=copy):
            with self.assertRaisesRegex(core.InstallError,'đổi trong khi cài'):self.stage()
        self.assertEqual(b'old installation',marker.read_bytes())
        self.assertFalse(self.paths['app'].with_name('app.staging').exists())

    def test_mac_preflight_rejects_corrupt_package_before_backups_or_global_writes(self):
        import install_mac as mac
        user=self.root/'mac-user'
        paths=mac.layout(self.source,env={'HOME':str(user)})
        paths['claude'].parent.mkdir(parents=True)
        raw=b'{"theme":"keep"}\n';paths['claude'].write_bytes(raw)
        (self.source/'traodoi.py').write_bytes(b'changed payload')
        with self.assertRaisesRegex(core.InstallError,'Manifest gói nguồn'):
            mac.install(paths,python=Path('/fixture/python'),printer=lambda _:None,
                probes={'python_probe':lambda _: '9.0.3','codex_probe':lambda: '/fixture/codex'})
        self.assertEqual(raw,paths['claude'].read_bytes())
        self.assertFalse(paths['app'].exists())
        self.assertFalse(paths['codex'].exists())
        self.assertFalse((paths['home']/'backups').exists())

if __name__=='__main__':unittest.main()
