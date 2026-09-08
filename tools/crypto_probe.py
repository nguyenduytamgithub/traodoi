"""Independent Ed25519 packaging probe, not a product license verifier.

Read public_key_hex, payload_hex and signature_hex from one JSON object on stdin.
Exit 0 means accepted, 1 rejected, 2 malformed request. No signing keys are used.
"""
import json
import sys

import cryptography
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.bindings import _rust
from cryptography.hazmat.primitives.asymmetric import ed25519


def verify_bytes(public_key, payload, signature):
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(public_key).verify(signature, payload)
    except (InvalidSignature, ValueError):
        return False
    return True


def main():
    try:
        request = json.load(sys.stdin)
        public_key, payload, signature = (
            bytes.fromhex(request[field])
            for field in ("public_key_hex", "payload_hex", "signature_hex")
        )
    except (ValueError, TypeError, KeyError):
        print(json.dumps({"error": "invalid_request"}))
        return 2
    accepted = verify_bytes(public_key, payload, signature)
    print(json.dumps({
        "accepted": accepted,
        "signature_bytes": len(signature),
        "compiled": "__compiled__" in globals(),
        "python_version": sys.version,
        "executable": sys.executable,
        "cryptography_version": cryptography.__version__,
        "module_files": {
            "cryptography": cryptography.__file__,
            "ed25519": ed25519.__file__,
            "_rust": _rust.__file__,
        },
        "sys_path": sys.path,
    }, sort_keys=True))
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
