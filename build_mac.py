"""Build an unpublished Mac candidate from one clean release commit.

This helper never installs, publishes, changes VERSION or edits a checkout.
Build before installed acceptance; publish the exact tested bytes only after acceptance.
"""
import argparse,ast,hashlib,io,json,re,subprocess,zipfile
from pathlib import Path,PurePosixPath

from traodoi_version import version_tuple

def _git(repo,*args):
    return subprocess.check_output(['git','-c','core.autocrlf=false',*args],cwd=repo,stderr=subprocess.PIPE)

def _value(source,name):
    tree=ast.parse(source.decode('utf-8'))
    return next(node.value for node in tree.body if isinstance(node,ast.Assign)
        and any(isinstance(target,ast.Name) and target.id==name for target in node.targets))

def build_package(repo,commit,output,*,expected_version):
    repo=Path(repo).resolve();output=Path(output).resolve()
    if not re.fullmatch(r'[0-9a-f]{40}',commit):raise ValueError('Full source SHA required')
    if _git(repo,'rev-parse','HEAD').decode().strip()!=commit or _git(repo,'status','--porcelain').strip():
        raise ValueError('Expected one clean checkout at the requested source SHA')
    def blob(name):return _git(repo,'show',commit+':'+name)
    version=ast.literal_eval(_value(blob('traodoi_version.py'),'VERSION'))
    version_tuple(expected_version)
    if version != expected_version:
        raise ValueError(f'Source VERSION {version} does not match expected release {expected_version}')
    pins=ast.literal_eval(_value(blob('traodoi_drop.py'),'PINNED_SHA256'))
    runtime_node=_value(blob('install.py'),'RUNTIME_FILES');runtime=[]
    if not isinstance(runtime_node,ast.Tuple):raise ValueError('Unsupported runtime inventory')
    for item in runtime_node.elts:
        if isinstance(item,ast.Constant) and isinstance(item.value,str):runtime.append(item.value)
        elif (isinstance(item,ast.Starred) and ast.unparse(item.value)==
                "('vendor/tkdnd/' + _name for _name in _TKDND_PINNED)"):
            runtime.extend('vendor/tkdnd/'+name for name in pins)
        else:raise ValueError('Unsupported runtime expression; do not omit files')
    paths=runtime+['INSTALL-MAC.command','README-MAC.md','CHANGELOG.md','THIRD-PARTY-NOTICES.txt']
    if len(paths)!=len(set(paths)):raise ValueError('Duplicate package path')
    for name in paths:
        path=PurePosixPath(name)
        if path.is_absolute() or '..' in path.parts or '\\' in name:raise ValueError('Invalid package path')
    data={name:blob(name) for name in paths}
    sha=lambda value:hashlib.sha256(value).hexdigest()
    hashes={name:sha(value) for name,value in data.items()}
    for name,expected in pins.items():
        if hashes.get('vendor/tkdnd/'+name)!=expected:raise ValueError('Changed or missing pinned TkDND file: '+name)
    mode=_git(repo,'ls-tree',commit,'--','INSTALL-MAC.command').decode().split()[0]
    if mode!='100755' or b'\r\n' in data['INSTALL-MAC.command']:
        raise ValueError('Mac installer must retain executable mode and LF')
    package_name = f'TraoDoi-{version}-macOS-arm64'
    target=output/f'{package_name}-{commit[:7]}.zip'
    receipt_path=output/f'{package_name}-{commit[:7]}.json'
    if target.exists() or receipt_path.exists():raise FileExistsError('Preserve existing package/receipt')
    prefix=package_name+'/'
    archive=io.BytesIO(_git(repo,'archive','--format=zip','--prefix='+prefix,commit,'--',*paths))
    manifest=dict(schema=1,product='TraoDoi',version=version,source_sha=commit,platform='macos',
        architecture='arm64',build_id=commit[:12]+'-macos-arm64-source',package_type='source-installer',
        requires='Python.org3.14 with Tk9',files=hashes)
    manifest_bytes=(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n').encode()
    with zipfile.ZipFile(archive,'a',compression=zipfile.ZIP_DEFLATED) as handle:
        entry=zipfile.ZipInfo(prefix+'build-manifest.json',handle.infolist()[0].date_time)
        entry.create_system=3;entry.external_attr=0o100644<<16;entry.compress_type=zipfile.ZIP_DEFLATED
        handle.writestr(entry,manifest_bytes)
    with zipfile.ZipFile(archive) as handle:
        assert handle.testzip() is None
        actual={name[len(prefix):] for name in handle.namelist() if not name.endswith('/')}
        if actual!=set(paths)|{'build-manifest.json'}:raise ValueError('Incomplete or unexpected archive entry')
        for name,value in data.items():
            if handle.read(prefix+name)!=value:raise ValueError('Archive bytes changed: '+name)
        if not (handle.getinfo(prefix+'INSTALL-MAC.command').external_attr>>16)&0o111:
            raise ValueError('Archive lost executable installer mode')
        assert json.loads(handle.read(prefix+'build-manifest.json'))==manifest
    if _git(repo,'rev-parse','HEAD').decode().strip()!=commit or _git(repo,'status','--porcelain').strip():
        raise ValueError('Source changed during packaging')
    output.mkdir(parents=True,exist_ok=True)
    payload=archive.getvalue()
    receipt=dict(path=str(target),sha256=sha(payload),source_sha=commit,
        **{key:manifest[key] for key in ('version','platform','architecture','build_id','package_type')},
        manifest_sha256=sha(manifest_bytes),
        payload_files=len(data),runtime_files=len(runtime),archive_bytes=len(payload),
        verification='ZIP CRC, complete inventory, exact Git blobs and executable LF launcher; not installed/native proof')
    with target.open('xb') as handle:handle.write(payload)
    with receipt_path.open('x',encoding='utf-8') as handle:handle.write(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
    return receipt

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True);parser.add_argument('--commit',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--version',required=True,help='Expected VERSION of the approved release')
    args=parser.parse_args()
    print(json.dumps(build_package(args.repo,args.commit,args.output,expected_version=args.version),ensure_ascii=False))
