"""Whole signed Mac bundles and external post-signing byte manifests."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import plistlib
from xml.parsers.expat import ExpatError
import re
import stat
import subprocess

from traodoi_brand import DISPLAY_NAME
from traodoi_version import version_tuple

BUNDLE_ID = 'vn.ndt.traodoi'
BUNDLE_NAME = DISPLAY_NAME + '.app'
BUILD_INFO = 'Contents/Resources/traodoi-build.json'
EXECUTABLE = 'Contents/MacOS/TraoDoi'


class BundleError(RuntimeError):
    pass


def copy_bundle(source, destination):
    """Preserve signed-script metadata and quarantine while copying a bundle."""
    source, destination = Path(source), Path(destination)
    if source.is_symlink() or not source.is_dir():
        raise BundleError('Nguồn sao chép không phải thư mục bundle nguyên bản')
    # Reserve a new directory: ditto must not merge into an existing target.
    try:
        destination.mkdir()
        result = subprocess.run(['/usr/bin/ditto', '--rsrc', '--extattr',
                                 str(source), str(destination)],
                                stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        raise BundleError('Không sao chép được đầy đủ bundle và metadata') from error
    if result.returncode:
        raise BundleError('Sao chép bundle thất bại: ' + result.stderr.strip()[:1000])


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _relative(name):
    if not isinstance(name, str) or not name or '\\' in name:
        raise BundleError('Tên tệp bundle không hợp lệ')
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or path.as_posix() != name:
        raise BundleError('Đường dẫn thoát bundle: ' + name)
    return path


def inventory(bundle, *, declared_links=None):
    """Hash regular files without following directory links or accepting special files."""
    bundle = Path(bundle)
    if bundle.is_symlink() or bundle.is_junction() or not bundle.is_dir():
        raise BundleError('Ứng dụng phải là một thư mục bundle thực')
    root = bundle.resolve()
    files, links = {}, {}

    def failed(error):
        raise BundleError('Không đọc đủ cây ứng dụng') from error

    for directory, dirs, names in os.walk(bundle, followlinks=False, onerror=failed):
        for name in sorted(dirs + names):
            path = Path(directory) / name
            relative = path.relative_to(bundle).as_posix()
            _relative(relative)
            if path.is_junction():
                raise BundleError('Không chấp nhận junction trong bundle')
            if path.is_symlink():
                target = os.readlink(path)
                if PurePosixPath(target).is_absolute() or '\\' in target:
                    raise BundleError('Liên kết bundle phải tương đối: ' + relative)
                try:
                    resolved = path.resolve(strict=True)
                except (OSError, RuntimeError) as error:
                    raise BundleError('Liên kết bundle hỏng hoặc lặp: ' + relative) from error
                if not resolved.is_relative_to(root):
                    raise BundleError('Liên kết thoát bundle: ' + relative)
                links[relative] = target
            elif stat.S_ISREG(path.stat().st_mode):
                if path.suffix.lower() in ('.py', '.pyc', '.pyo'):
                    raise BundleError('Bundle tự chứa không được kèm nguồn Python: ' + relative)
                files[relative] = sha256(path)
            elif not path.is_dir():
                raise BundleError('Bundle chứa tệp đặc biệt: ' + relative)
    if declared_links is not None and links != declared_links:
        raise BundleError('Liên kết thực tế không khớp khai báo đã ký')
    return {'files': dict(sorted(files.items())), 'symlinks': dict(sorted(links.items()))}


def verify_signature(bundle, certificate_sha1, *, runner=subprocess.run):
    requirement = f'=identifier "{BUNDLE_ID}" and certificate leaf = H"{certificate_sha1}"'
    try:
        result = runner(['/usr/bin/codesign', '--verify', '--deep', '--strict',
                         '--test-requirement', requirement, str(bundle)],
                        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        raise BundleError('Không xác minh được chữ ký ứng dụng') from error
    if result.returncode:
        raise BundleError('Chữ ký ứng dụng không hợp lệ: ' + result.stderr.strip()[:1000])


def inspect_bundle(bundle, *, expected=None):
    bundle = Path(bundle)
    try:
        # The whole bundle inventory and codesign validation also cover these files.
        info = json.loads((bundle / BUILD_INFO).read_text('utf-8'))
        plist = plistlib.loads((bundle / 'Contents/Info.plist').read_bytes())
        version_tuple(info['version'])
        if (info.get('schema') != 1 or info.get('product') != 'TraoDoi'
                or info.get('architecture') != 'arm64'
                or not re.fullmatch(r'[0-9a-f]{40}', info.get('source_sha', ''))
                or not re.fullmatch(r'[0-9a-f]{24}', info.get('build_id', ''))
                or not re.fullmatch(r'[0-9A-Fa-f]{40}', info.get('signing_certificate_sha1', ''))
                or not re.fullmatch(r'\d+\.\d+(?:\.\d+)?', info.get('minimum_os', ''))
                or not isinstance(info.get('symlinks'), dict)
                or plist.get('CFBundleIdentifier') != BUNDLE_ID
                or plist.get('CFBundleExecutable') != 'TraoDoi'
                or plist.get('CFBundleShortVersionString') != info['version']
                or plist.get('CFBundleVersion') != info['version']
                or plist.get('LSMinimumSystemVersion') != info['minimum_os']):
            raise ValueError('bundle identity')
        for name, target in info['symlinks'].items():
            _relative(name)
            if not isinstance(target, str):
                raise ValueError('symlink target')
        tree = inventory(bundle, declared_links=info['symlinks'])
        if EXECUTABLE not in tree['files']:
            raise ValueError('native executable')
    except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException, ExpatError) as error:
        raise BundleError('Metadata/cây ứng dụng không hợp lệ') from error
    verify_signature(bundle, info['signing_certificate_sha1'])
    manifest = {key: info[key] for key in ('schema', 'product', 'version', 'source_sha',
                 'build_id', 'architecture', 'signing_certificate_sha1', 'minimum_os')}
    manifest.update(platform='macos', **tree)
    if expected is not None and manifest != expected:
        raise BundleError('Byte hoặc danh tính bundle đã thay đổi')
    return manifest


def current_bundle(executable):
    executable = Path(os.path.abspath(executable))
    if executable.name != 'TraoDoi' or executable.parent.name != 'MacOS':
        raise BundleError('Không nhận diện được executable của ứng dụng')
    bundle = executable.parent.parent.parent
    if executable.parent.parent.name != 'Contents' or bundle.suffix != '.app':
        raise BundleError('Executable không nằm trong bundle')
    return bundle
