"""Build a self-contained arm64 app; seal once in Aqua, then package signed bytes.

--prepare-only compiles without accessing a private signing key. --seal consumes
that exact prepared tree in the builder's GUI session. It never exports keys,
changes trust/ACL/TCC, or retries an uncertain signing attempt.
"""
import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
import time

from build_exe import source_identity, _check_private_bytes, _check_runtime_name
from traodoi_brand import DISPLAY_NAME
from traodoi_drop import PINNED_SHA256
from traodoi_mac_bundle import (BUNDLE_ID, BUNDLE_NAME, BUILD_INFO, EXECUTABLE,
                                copy_bundle, inventory, inspect_bundle, sha256)
from traodoi_version import VERSION

ROOT = Path(__file__).resolve().parent
MACHO = {b'\xfe\xed\xfa\xce', b'\xce\xfa\xed\xfe', b'\xfe\xed\xfa\xcf',
         b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca'}


class BuildError(RuntimeError):
    pass


def run(command, *, cwd=None):
    subprocess.run([str(word) for word in command], cwd=cwd, check=True)


def output(command):
    return subprocess.check_output([str(word) for word in command], text=True, timeout=30)


def load_commands(text):
    result = {'minimum_os': None, 'rpaths': [], 'id': None}
    for block in re.split(r'Load command \d+', text):
        if re.search(r'\bcmd LC_(?:BUILD_VERSION|VERSION_MIN_MACOSX)\b', block):
            version = re.search(r'^\s*(?:minos|version) ([0-9.]+)\s*$', block, re.M)
            if version:
                result['minimum_os'] = version[1]
        if re.search(r'\bcmd LC_RPATH\b', block):
            match = re.search(r'^\s*path (.+?) \(offset \d+\)', block, re.M)
            if match: result['rpaths'].append(match[1])
        if re.search(r'\bcmd LC_ID_DYLIB\b', block):
            match = re.search(r'^\s*name (.+?) \(offset \d+\)', block, re.M)
            if match: result['id'] = match[1]
    return result


def _expand(value, binary, app):
    if value == '@loader_path' or value.startswith('@loader_path/'):
        return (binary.parent/value[len('@loader_path'):].lstrip('/')).resolve()
    if value == '@executable_path' or value.startswith('@executable_path/'):
        return (app/'Contents/MacOS'/value[len('@executable_path'):].lstrip('/')).resolve()
    if value.startswith('/'):
        return Path(value).resolve()
    raise BuildError('Đường Mach-O chưa xác định: ' + value)


def dependency_path(name, binary, app, rpaths):
    app, binary = Path(app).resolve(), Path(binary).resolve()
    if name.startswith(('/System/Library/', '/usr/lib/')):
        return None
    values = []
    if name.startswith('@rpath/'):
        for root in rpaths:
            values.append(_expand(root, binary, app)/name[len('@rpath/'):])
    else:
        values = [_expand(name, binary, app)]
    for value in values:
        candidate = value.resolve()
        if candidate.is_relative_to(app) and candidate.is_file():
            return candidate
    raise BuildError('Thư viện phụ thuộc bên ngoài/không có trong app: ' + name)


def normalize_nuitka_rpath(app):
    # Nuitka4.2.1 can leave its ELF $ORIGIN token in the macOS main binary.
    # Rewrite only that known token before signing; vendor dylibs remain pinned.
    binary = Path(app)/EXECUTABLE
    commands = load_commands(output(['/usr/bin/otool', '-l', binary]))
    if '$ORIGIN' in commands['rpaths']:
        run(['/usr/bin/install_name_tool', '-rpath', '$ORIGIN', '@executable_path', binary])


def audit_macho(app):
    app = Path(app).resolve()
    native = []
    for path in sorted(app.rglob('*')):
        if path.is_file() and not path.is_symlink():
            with path.open('rb') as stream:
                if stream.read(4) in MACHO:
                    native.append(path)
    if app/EXECUTABLE not in native:
        raise BuildError('Thiếu executable Mach-O arm64')
    commands = {path: load_commands(output(['/usr/bin/otool', '-l', path])) for path in native}
    main_rpaths = [str(_expand(value, app/EXECUTABLE, app))
                   for value in commands[app/EXECUTABLE]['rpaths']]
    rows = {}
    floor = (13, 0, 0)
    for path in native:
        archs = output(['/usr/bin/lipo', '-archs', path]).strip().split()
        if 'arm64' not in archs:
            raise BuildError('Mach-O không có arm64: ' + str(path.relative_to(app)))
        info = commands[path]
        if not info['minimum_os']:
            raise BuildError('Chưa xác định minimum OS: ' + str(path.relative_to(app)))
        parts = tuple(map(int, info['minimum_os'].split('.')))
        floor = max(floor, parts + (0,)*(3-len(parts)))
        for rpath in info['rpaths']:
            resolved = _expand(rpath, path, app)
            if not resolved.is_relative_to(app) and not str(resolved).startswith(('/System/Library/', '/usr/lib/')):
                raise BuildError('RPATH nằm ngoài app/hệ thống: ' + rpath)
        deps = []
        for line in output(['/usr/bin/otool', '-L', path]).splitlines()[1:]:
            name = line.strip().rsplit(' (', 1)[0]
            if not name or name == info['id']:
                continue
            resolved = dependency_path(name, path, app, info['rpaths'] + main_rpaths)
            deps.append(str(resolved.relative_to(app)) if resolved is not None else name)
        rows[path.relative_to(app).as_posix()] = dict(architectures=archs,
            minimum_os=info['minimum_os'], dependencies=deps, sha256=sha256(path))
    return {'minimum_os': '.'.join(map(str, floor[:2] if floor[2] == 0 else floor)), 'files': rows}


def scan_private(app):
    user_marker = str(Path.home()).encode().lower()
    for name in inventory(app)['files']:
        _check_runtime_name(name)
        path = app/name
        _check_private_bytes(path)
        raw = path.read_bytes().lower()
        if user_marker in raw:
            raise BuildError('Bundle chứa đường dẫn riêng của máy build: ' + name)


def prepare(identity):
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise BuildError('Build trên Mac Apple Silicon')
    if metadata.version('Nuitka') != '4.2.1':
        raise BuildError('Toolchain cần Nuitka4.2.1')
    if not re.fullmatch('[0-9A-Fa-f]{40}', identity):
        raise BuildError('Cần SHA1 công khai của danh tính ký đã chọn')
    sha = source_identity(ROOT)
    build = ROOT/'build/mac-app'/(time.strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(3))
    build.mkdir(parents=True)
    out = build/'nuitka'
    vendor = ROOT/'vendor/tkdnd/osx-arm64-tcl9'
    command = [sys.executable, '-X', 'utf8', '-m', 'nuitka', '--mode=app', '--enable-plugin=tk-inter',
        '--python-flag=no_docstrings', '--macos-target-arch=arm64', '--jobs=4',
        '--macos-app-name=' + DISPLAY_NAME, '--macos-signed-app-name=' + BUNDLE_ID,
        '--macos-app-version=' + VERSION, '--output-filename=TraoDoi',
        '--output-dir=' + str(out), '--report=' + str(build/'compilation-report.xml'),
        '--include-data-dir=' + str(vendor) + '=vendor/tkdnd/osx-arm64-tcl9',
        str(ROOT/'traodoi_exe.py')]
    run(command, cwd=ROOT)
    bundles = list(out.glob('*.app'))
    if len(bundles) != 1:
        raise BuildError('Không xác định được app Nuitka vừa build')
    app = build/BUNDLE_NAME
    bundles[0].rename(app)
    if not (app/EXECUTABLE).is_file():
        raise BuildError('Nuitka trả sai tên executable')
    # Nuitka excludes dylibs from include-data-dir. Copy only the pinned vendor
    # bytes now, before the final outer signature; preserve its existing signature.
    for relative, digest in PINNED_SHA256.items():
        if not relative.startswith('osx-arm64-tcl9/'):
            continue
        source = ROOT/'vendor/tkdnd'/relative
        if sha256(source) != digest:
            raise BuildError('TkDND nguồn không khớp hash ghim: ' + relative)
        destination = app/'Contents/MacOS/vendor/tkdnd'/relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    normalize_nuitka_rpath(app)
    audit = audit_macho(app)
    plist = plistlib.loads((app/'Contents/Info.plist').read_bytes())
    plist.update(CFBundleIdentifier=BUNDLE_ID, CFBundleExecutable='TraoDoi',
                 CFBundleName=DISPLAY_NAME, CFBundleDisplayName=DISPLAY_NAME,
                 CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION,
                 LSMinimumSystemVersion=audit['minimum_os'], NSHighResolutionCapable=True)
    (app/'Contents/Info.plist').write_bytes(plistlib.dumps(plist))
    build_id = hashlib.sha256((sha + secrets.token_hex(16)).encode()).hexdigest()[:24]
    info = dict(schema=1, product='TraoDoi', version=VERSION, architecture='arm64',
                source_sha=sha, build_id=build_id, signing_certificate_sha1=identity.upper(),
                minimum_os=audit['minimum_os'], symlinks=inventory(app)['symlinks'])
    (app/BUILD_INFO).parent.mkdir(parents=True, exist_ok=True)
    (app/BUILD_INFO).write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    scan_private(app)
    if source_identity(ROOT) != sha:
        raise BuildError('Nguồn đổi trong khi build')
    receipt = dict(status='prepared_unsigned_not_releasable', source_sha=sha,
                   app=str(app), build_info=info, inventory=inventory(app))
    (build/'mach-o-audit.json').write_text(json.dumps(audit, indent=2) + '\n', encoding='utf-8')
    (build/'prepared.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'status': receipt['status'], 'prepared': str(build), 'source_sha': sha, 'build_id': build_id}))
    return build


def package_release(release, zip_path):
    # Archive Utility must consume AppleDouble metadata outside the sealed tree.
    run(['/usr/bin/ditto', '-c', '-k', '--sequesterRsrc', '--keepParent', release, zip_path])


def seal(build):
    from traodoi_mac_install_session import MacBackend
    MacBackend(Path.home()/'.traodoi').current_identity()  # Require the GUI audit session.
    build = Path(build).resolve()
    receipt = json.loads((build/'prepared.json').read_text('utf-8'))
    app = Path(receipt['app'])
    if app.parent != build or app.name != BUNDLE_NAME or app.is_symlink():
        raise BuildError('Đích seal không khớp thư mục đã chuẩn bị')
    if source_identity(ROOT) != receipt['source_sha'] or inventory(app) != receipt['inventory']:
        raise BuildError('Nguồn/bundle đã đổi sau prepare')
    identity = receipt['build_info']['signing_certificate_sha1']
    requirement = '=designated => identifier "' + BUNDLE_ID + '" and certificate leaf = H"' + identity + '"'
    # Exclusive intent prevents silently repeating a key-use request after a lost
    # result. The operator resolves the existing pending attempt instead.
    with (build/'signing-intent.json').open('x', encoding='utf-8') as stream:
        json.dump({'at': time.time(), 'source_sha': receipt['source_sha'], 'identity': identity}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    run(['/usr/bin/codesign', '--force', '--sign', identity, '--timestamp=none',
         '--identifier', BUNDLE_ID, '--requirements', requirement, app])
    manifest = inspect_bundle(app)
    audit = audit_macho(app)
    scan_private(app)
    release = build/'release'
    release.mkdir()
    copy_bundle(app, release/BUNDLE_NAME)
    inspect_bundle(release/BUNDLE_NAME, expected=manifest)
    (release/'runtime-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    (release/'README.txt').write_text(
        f'{DISPLAY_NAME} v{VERSION}\nMac Apple Silicon, macOS {manifest["minimum_os"]} trở lên.\n'
        'Cần Claude và ChatGPT/Codex đã cài, đăng nhập.\n'
        'Giải nén ZIP ngay trên Mac bằng bấm đúp (Archive Utility); không giải nén qua Windows hoặc công cụ khác.\n'
        'Mở ứng dụng trong thư mục này, chọn Cài đặt. Bản đã cài nằm trong Applications của tài khoản.\n'
        'Không cần cài Python, pip, brew hoặc chạy Terminal.\n'
        'Gói dùng chứng chỉ tự ký riêng, chưa notarized. Làm theo xác nhận mở/cấp quyền của macOS nếu được yêu cầu.\n'
        'Không tắt Gatekeeper hoặc sửa quyền hệ thống.\n', encoding='utf-8')
    zip_path = build/f'TraoDoi-{VERSION}-macOS-arm64.zip'
    package_release(release, zip_path)
    if source_identity(ROOT) != receipt['source_sha']:
        raise BuildError('Nguồn đổi trong khi seal')
    result = dict(status='signed_packaged_not_installed', source_sha=receipt['source_sha'],
                  version=VERSION, build_id=manifest['build_id'], zip=str(zip_path),
                  sha256=sha256(zip_path), size=zip_path.stat().st_size,
                  manifest_sha256=sha256(release/'runtime-manifest.json'))
    (build/'signed-mach-o-audit.json').write_text(json.dumps(audit, indent=2) + '\n', encoding='utf-8')
    (build/'package-receipt.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--identity', help='Public SHA1 fingerprint of the fixed Keychain signing identity')
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--seal', type=Path)
    args = parser.parse_args()
    if args.seal is not None:
        if args.identity or args.prepare_only:
            parser.error('--seal uses the frozen prepared identity')
        seal(args.seal)
    else:
        if not args.identity: parser.error('--identity is required')
        build = prepare(args.identity)
        if not args.prepare_only: seal(build)


if __name__ == '__main__':
    main()
