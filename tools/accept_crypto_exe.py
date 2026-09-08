"""Run a copied standalone CryptoProbe.exe without the host Python environment.

Usage: python tools/accept_crypto_exe.py <absolute path to CryptoProbe.exe>
Writes JSON evidence to stdout and retains only local, generated fixture folders.
No cryptography dependency is imported by this acceptance runner.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


# RFC 8032 section 7.1, tests 1 and 2: public keys/messages/signatures only.
# https://www.rfc-editor.org/rfc/rfc8032#section-7.1
VECTORS = (
    {
        "public_key_hex": "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "payload_hex": "",
        "signature_hex": (
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
            "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
        ),
    },
    {
        "public_key_hex": "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "payload_hex": "72",
        "signature_hex": (
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
            "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"
        ),
    },
)


def run_acceptance(exe):
    if os.name != "nt" or not exe.is_absolute() or exe.suffix.lower() != ".exe":
        raise ValueError("Windows and an absolute .exe path are required")
    exe = exe.resolve(strict=True)
    work_root = Path(__file__).resolve().parents[1] / ".local-test" / "crypto"
    work_root.mkdir(parents=True, exist_ok=True)
    fixture = Path(tempfile.mkdtemp(prefix="accept-", dir=work_root))
    runtime = fixture / "runtime"
    shutil.copytree(exe.parent, runtime)
    for name in ("cwd", "profile", "appdata", "localappdata", "temp"):
        (fixture / name).mkdir()
    env = {key: value for key, value in os.environ.items() if key.upper() in (
        "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT",
        "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
    )}
    env.update({
        "PATH": str(Path(os.environ["SystemRoot"]) / "System32"),
        "USERPROFILE": str(fixture / "profile"),
        "HOME": str(fixture / "profile"),
        "APPDATA": str(fixture / "appdata"),
        "LOCALAPPDATA": str(fixture / "localappdata"),
        "TEMP": str(fixture / "temp"),
        "TMP": str(fixture / "temp"),
    })
    cases = [
        ("rfc8032-test-1", VECTORS[0], 0),
        ("rfc8032-test-2", VECTORS[1], 0),
        ("altered-payload", dict(VECTORS[1], payload_hex="73"), 1),
        ("altered-signature", dict(VECTORS[1], signature_hex="93" + VECTORS[1]["signature_hex"][2:]), 1),
        ("wrong-public-key", dict(VECTORS[1], public_key_hex=VECTORS[0]["public_key_hex"]), 1),
        ("truncated-signature", dict(VECTORS[1], signature_hex=VECTORS[1]["signature_hex"][:-2]), 1),
        ("invalid-key-length", dict(VECTORS[1], public_key_hex="00"), 1),
        ("malformed-request", dict(VECTORS[1], payload_hex="zz"), 2),
    ]
    records = []
    for name, request, expected_code in cases:
        command = [str(runtime / exe.name)]
        result = subprocess.run(command, input=json.dumps(request), cwd=fixture / "cwd",
            env=env, capture_output=True, text=True, encoding="utf-8", timeout=30)
        if result.returncode != expected_code or result.stderr:
            raise RuntimeError(f"{name}: unexpected exit/output: {result.returncode}: {result.stdout}{result.stderr}")
        report = json.loads(result.stdout)
        if expected_code == 2:
            if report != {"error": "invalid_request"}:
                raise RuntimeError(f"{name}: malformed request was not rejected")
        else:
            if report["accepted"] is not (expected_code == 0) or report["compiled"] is not True:
                raise RuntimeError(f"{name}: wrong verification or not a compiled binary")
            loaded_paths = [report["executable"], *report["module_files"].values(), *report["sys_path"]]
            if any(not Path(path).resolve().is_relative_to(runtime) for path in loaded_paths):
                raise RuntimeError(f"{name}: runtime escaped copied distribution: {loaded_paths}")
            if expected_code == 0 and report["signature_bytes"] != 64:
                raise RuntimeError(f"{name}: valid signature must have 64 bytes")
        records.append({"case": name, "exit_code": result.returncode, "output": report})

    # Remove only the copied Rust extension. Falling back to host cryptography
    # would make this unexpectedly succeed and invalidate the isolation result.
    rust = Path(records[0]["output"]["module_files"]["_rust"]).resolve(strict=True)
    broken = fixture / "without-rust"
    shutil.copytree(runtime, broken)
    missing = broken / rust.relative_to(runtime)
    missing.rename(missing.with_name(missing.name + ".disabled"))
    result = subprocess.run([str(broken / exe.name)], input=json.dumps(VECTORS[1]),
        cwd=fixture / "cwd", env=env, capture_output=True, text=True,
        encoding="utf-8", timeout=30)
    if result.returncode == 0 or "_rust" not in result.stderr or result.stdout.strip():
        raise RuntimeError("Missing-Rust negative control did not fail at import: " + result.stdout + result.stderr)

    files = sorted(path for path in runtime.rglob("*") if path.is_file())
    return {
        "status": "PASS",
        "scope": "standalone crypto probe only; not full product or clean-machine acceptance",
        "source_exe": str(exe),
        "exe_sha256": hashlib.sha256(exe.read_bytes()).hexdigest(),
        "fixture": str(fixture),
        "cwd": str(fixture / "cwd"),
        "environment": env,
        "cases": records,
        "missing_rust_control": {"exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr},
        "runtime_files": [
            {"path": str(path.relative_to(runtime)), "bytes": path.stat().st_size,
             "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in files
        ],
    }


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass exactly one absolute path to CryptoProbe.exe")
    print(json.dumps(run_acceptance(Path(sys.argv[1])), indent=2, sort_keys=True))
