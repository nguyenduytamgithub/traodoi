"""NDT-only source issuer; exclude this file from every customer distribution.

Run with the reviewed cryptography 49.0.0 environment. Examples:
  python -m tools.issue_license init --private-out C:\\NDT-Keys\\issuer.pem --public-out C:\\NDT-Keys\\issuer.raw
  python -m tools.issue_license issue --private-key C:\\NDT-Keys\\issuer.pem --output C:\\NDT-Keys\\customer.json --key-id customer-001 --device-id <64 lowercase hex> --issued-at 2026-09-08T19:00:00+07:00 --expires-at 2026-10-08T19:00:00+07:00

Init creates an unencrypted PKCS8 PEM secret plus a raw 32-byte public key only
when explicitly invoked. Keep the secret in the owner's external protected
keystore. Both output parents must already exist; files are created exclusively.
No secret is printed. There is no default duration or expiry policy.

Private paths are resolved before access and forbidden under any repository,
conventional build/dist directory, or marked runtime ancestor. For distribution
folders with arbitrary names and no marker, pass each --distribution-root.
The tool cannot infer that an unmarked arbitrary directory is a distribution.
If an I/O error interrupts pair creation, preserve/review the new partial files;
the tool never overwrites them or reports initialization success.
"""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from traodoi_keys import LicenseKeyError, canonical_payload, verify_license


REPO_ROOT = Path(__file__).resolve().parents[1]
MAX_PEM_BYTES = 16384
_PEM = re.compile(rb'-----BEGIN PRIVATE KEY-----\r?\n(?:[A-Za-z0-9+/=]+\r?\n)+-----END PRIVATE KEY-----(?:\r?\n)?\Z')
_DIST_NAMES = frozenset(('build', 'dist', 'distribution', 'distributions'))
_DIST_MARKERS = ('runtime-manifest.json', 'TraoDoi.exe', 'TraoDoi-GUI.exe', 'SHA256-MANIFEST.json')


class IssuerError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _path(value):
    path = Path(value)
    if not path.is_absolute():
        raise IssuerError('absolute_path_required')
    # Reject Windows alternate streams and aliases before resolving the target.
    if any(':' in part or part.endswith((' ', '.')) for part in path.parts[1:]):
        raise IssuerError('noncanonical_path')
    try:
        return path.resolve()
    except (OSError, RuntimeError) as exc:
        raise IssuerError('path_resolution_failed') from exc


def _private_path(value, distribution_roots):
    path = _path(value)
    forbidden = [REPO_ROOT, *(_path(root) for root in distribution_roots)]
    if any(path == root or root in path.parents for root in forbidden):
        raise IssuerError('private_key_inside_repository_or_distribution')
    for parent in path.parents:
        name = parent.name.casefold()
        if (name in _DIST_NAMES or name.endswith(('.dist', '.build', '.onefile-build'))
                or (parent / '.git').exists()
                or any((parent / marker).exists() for marker in _DIST_MARKERS)):
            raise IssuerError('private_key_inside_repository_or_distribution')
    return path


def _new_output(value):
    path = _path(value)
    if path.exists() or path.is_symlink():
        raise IssuerError('output_already_exists')
    if not path.parent.is_dir():
        raise IssuerError('output_parent_missing')
    return path


def _write_new(path, data):
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        raise IssuerError('output_write_failed') from exc


def init_keypair(private_out, public_out, *, distribution_roots=()):
    """Explicit owner operation only; never called on import or normal issue."""
    private_out = _private_path(private_out, distribution_roots)
    public_out = _path(public_out)
    if private_out == public_out:
        raise IssuerError('distinct_output_paths_required')
    private_out, public_out = _new_output(private_out), _new_output(public_out)
    try:
        private = Ed25519PrivateKey.generate()
        secret = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption())
        public = private.public_key().public_bytes_raw()
    except UnsupportedAlgorithm as exc:
        raise IssuerError('crypto_unavailable') from exc
    _write_new(private_out, secret)
    _write_new(public_out, public)
    return hashlib.sha256(public).hexdigest()


def _read_private(path):
    try:
        with path.open('rb') as stream:
            pem = stream.read(MAX_PEM_BYTES + 1)
    except OSError as exc:
        raise IssuerError('private_key_read_failed') from exc
    if not pem or len(pem) > MAX_PEM_BYTES or not _PEM.fullmatch(pem):
        raise IssuerError('invalid_private_key_pem')
    try:
        private = serialization.load_pem_private_key(pem, password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm) as exc:
        raise IssuerError('invalid_private_key_pem') from exc
    if not isinstance(private, Ed25519PrivateKey):
        raise IssuerError('ed25519_private_key_required')
    return private


def issue_license(private_path, output, *, key_id, device_id, issued_at, expires_at,
                  now, distribution_roots=()):
    """Sign fixed explicit dates, verify locally, then create a new license file."""
    private_path = _private_path(private_path, distribution_roots)
    output = _new_output(output)
    canonical = canonical_payload(dict(schema=1, product='TraoDoi', key_id=key_id,
                                       device_id=device_id, issued_at=issued_at, expires_at=expires_at))
    private = _read_private(private_path)
    signature = private.sign(canonical)
    envelope = json.dumps({'payload': json.loads(canonical),
                           'signature': base64.b64encode(signature).decode('ascii')},
                          sort_keys=True, separators=(',', ':')).encode('ascii')
    entitlement = verify_license(envelope, trusted_public_key=private.public_key().public_bytes_raw(),
                                  device_id=device_id, now=now)
    _write_new(output, entitlement.canonical_key)
    return entitlement


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    initialize = commands.add_parser('init', help='Explicitly create a new external owner keypair')
    initialize.add_argument('--private-out', required=True)
    initialize.add_argument('--public-out', required=True)
    issue = commands.add_parser('issue', help='Issue one signed key with explicit calendar dates')
    for flag in ('private-key', 'output', 'key-id', 'device-id', 'issued-at', 'expires-at'):
        issue.add_argument('--' + flag, required=True)
    for command in (initialize, issue):
        command.add_argument('--distribution-root', action='append', default=[])
    args = parser.parse_args(argv)
    try:
        if args.command == 'init':
            digest = init_keypair(args.private_out, args.public_out, distribution_roots=args.distribution_root)
            print(json.dumps({'status': 'initialized', 'public_key_sha256': digest}))
        else:
            entitlement = issue_license(args.private_key, args.output, key_id=args.key_id,
                device_id=args.device_id, issued_at=args.issued_at, expires_at=args.expires_at,
                now=datetime.now(timezone.utc), distribution_roots=args.distribution_root)
            print(json.dumps({'status': 'issued', 'key_id': entitlement.key_id,
                              'expires_at': entitlement.expires_at.isoformat()}))
        return 0
    except (IssuerError, LicenseKeyError) as exc:
        print(json.dumps({'status': 'rejected', 'code': exc.code}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
