# A2 — Ed25519 standalone packaging probe

**Result: PASS on 2026-09-08, for the independent probe only.** A copied Nuitka
standalone distribution verified public Ed25519 test vectors without access to
the host Python environment. This is not full TraoDoi runtime, installer,
clean-machine, licensing, or trial acceptance.

Worktree: `C:\Users\Admin\Desktop\CODE\traodoi\.worktrees\claudegpt-offline-trial`
on `codex/claudegpt-offline-trial`, baseline
`7aeb1d8ee89796f79fc3fc1b6edb6fd2ba4463e1`.
The probe changes only `tools/crypto_probe.py`, `tools/accept_crypto_exe.py`,
`test_crypto_probe.py`, and this evidence file. Generated output is under
`.local-test/crypto/`; no product runtime file or installed application was used.

## Environment and build

| Component | Observed version |
|---|---|
| OS | Windows 11 Pro, 10.0.26200, 64-bit |
| Python | CPython 3.14.5, MSC v.1944, AMD64 |
| Nuitka | 4.2.1, from `requirements-build.txt` |
| Compiler | zig.exe 0.16.0, Nuitka-managed local cache |
| cryptography | 49.0.0, `cp311-abi3-win_amd64` wheel |
| Local transitive packages | cffi 2.1.1, pycparser 3.0 |

These were the build commands, run in PowerShell at the worktree root:

```powershell
python -m venv .local-test/crypto/venv
.\.local-test\crypto\venv\Scripts\python.exe -m pip install -r requirements-build.txt cryptography==49.0.0
$env:NUITKA_CACHE_DIR = Join-Path (Get-Location) '.local-test\crypto\nuitka-cache'
$env:ZIG_GLOBAL_CACHE_DIR = Join-Path (Get-Location) '.local-test\crypto\zig-cache'
.\.local-test\crypto\venv\Scripts\python.exe -m nuitka --mode=standalone --windows-console-mode=force --zig --assume-yes-for-downloads --python-flag=no_docstrings --python-flag=isolated --output-filename=CryptoProbe.exe --output-dir=.local-test/crypto/build --report=.local-test/crypto/compilation-report.xml tools/crypto_probe.py *> .local-test/crypto/build.log
```

Build exit code: **0**. The log confirms Nuitka 4.2.1, zig 0.16.0, and successful
creation of `build/crypto_probe.dist/CryptoProbe.exe` under the local output root.
Nuitka's dependency scanner and compiler were acquired in the specified local
cache. No global Python package installation was performed. A version-only query
without those cache environment variables initially could not locate a compiler;
the actual build and the repeated `--zig --version` query with the local cache
both exited 0. The latter output is in `.local-test/crypto/toolchain.txt`.

The standalone distribution must be copied **as a directory**, not as its EXE
alone. It contains 19 files, 32,254,256 bytes total.

| Artifact in `crypto_probe.dist` | Bytes | SHA-256 |
|---|---:|---|
| `CryptoProbe.exe` | 6,897,152 | `7e5992288066112a82dae4b183ca8c0948cf511e4796e61514941a07c687817e` |
| `cryptography/hazmat/bindings/_rust.pyd` | 9,907,712 | `813b101f70efb79c388239ce82ac891e195a1e19eeaeb43c32d9bf425e7b51b8` |
| `python314.dll` | 6,776,544 | `18310593c50ad109fc5c95db1fd5c92ecec9e1bfc66c976df9fc11dd62616d5a` |

## Source tests and compiled acceptance

RED: before adding `tools/crypto_probe.py`, the seven black-box tests failed with
ten expected subtest failures: `Ed25519 verification probe is not implemented`.
GREEN: after implementation, the same tests passed. The retained source test log
records **7 tests, 0.698s, OK**. A fresh pre-commit run again exited 0: **7 tests,
0.695s, OK**, followed by another compiled acceptance PASS in
`.local-test/crypto/acceptance-final.json` with the same EXE hash.

```powershell
.\.local-test\crypto\venv\Scripts\python.exe -m unittest test_crypto_probe -v
.\.local-test\crypto\venv\Scripts\python.exe -I tools/accept_crypto_exe.py C:\Users\Admin\Desktop\CODE\traodoi\.worktrees\claudegpt-offline-trial\.local-test\crypto\build\crypto_probe.dist\CryptoProbe.exe > .local-test/crypto/acceptance.json
```

The acceptance command exited **0**, and its JSON report has `"status": "PASS"`.
Fixtures are public keys, payloads and signatures from
[RFC 8032 section 7.1, tests 1 and 2](https://www.rfc-editor.org/rfc/rfc8032#section-7.1).
The probe uses the library's
[Ed25519 public-key verification API](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/).

| Compiled case | Expected and observed exit | Observed result |
|---|---:|---|
| RFC test 1, empty payload | 0 | accepted; 64-byte signature |
| RFC test 2, payload `72` | 0 | accepted; 64-byte signature |
| Payload changed to `73` | 1 | rejected |
| First signature byte changed `92` to `93` | 1 | rejected |
| Signature checked against the other vector's public key | 1 | rejected |
| Signature truncated to 63 bytes | 1 | rejected |
| Public key shortened to one byte | 1 | rejected |
| Non-hex payload | 2 | `{"error": "invalid_request"}` |
| Copied distribution with `_rust.pyd` renamed away | 1 | import failure, no stdout |

The runner copies the distribution to a new `accept-*` fixture. Every subprocess
uses an empty working directory, new profile/AppData/temp folders, and
`PATH=C:\Windows\System32`. It passes only selected Windows system variables and
the fixture paths; inherited Python, venv, OpenSSL, and user environment settings
are excluded. The build also enables Nuitka's
[isolated Python flag](https://nuitka.net/user-documentation/user-manual.html#python-flags).
All successful verification responses reported `compiled=true`,
`cryptography_version=49.0.0`, and `sys_path=[]`; cryptography/Ed25519/Rust module
paths resolved inside the copied distribution. Compiled module paths can be
virtual `.py` paths, and Nuitka reports a `python.exe` path for `sys.executable`;
the actual process command was the absolute copied `CryptoProbe.exe`.

The missing-Rust control proves this run did not fall back to the installed host
cryptography package. Its error ends with:

```text
ImportError: LoadLibraryExW '...\without-rust\cryptography\hazmat\bindings\_rust.pyd' failed: The specified module could not be found.
```

The first runner attempt passed the vector cases but stopped before this control
because Nuitka returned Windows 8.3 paths. Read-only reproduction showed raw
`is_relative_to` was false while `resolve(strict=True).is_relative_to` was true.
The runner now resolves the reported Rust path before deriving the copy-relative
path. The repeated acceptance above completed all cases, including the control.

## Key material and retained evidence

No private signing key was used, generated, loaded, persisted or supplied to this
EXE. `crypto_probe.py` contains no key fixture or signing path: it only accepts a
public key, message, and signature through stdin and calls `Ed25519PublicKey`.
Its source AST has no private-key import or signing/key-generation call. The
fixed public vectors live in the Python acceptance/test files, outside the EXE
entry point. The generic cryptography library can contain signing APIs; this
statement concerns key material, not removal of those generic APIs.

Local evidence, excluded from Git:

| File beneath `.local-test/crypto` | SHA-256 |
|---|---|
| `build.log` | `f8aefe8ec7c7221f224f0dc56a723768bd534352e3c9a63e05a9b13bc959bef4` |
| `compilation-report.xml` | `8c28f87c0e7fafc9ab9a636f4243ec2bec87f8f1bcb69b102d2213a6c07271af` |
| `acceptance.json` | `d565feb1bedb1d31d3fe2096ea615edb624e731aa4fd5ca1a20e136e430c7a2b` |

The JSON includes all response bodies, the exact child environment, a full
runtime file hash inventory, and the missing-Rust traceback. The successful
fixture is `.local-test/crypto/accept-u5ynt48d`. Source tests are also retained in
`.local-test/crypto/unit-tests.log`.

Limitations: this was the existing Windows host with isolated process state, not
a clean VM or another Windows account. It does not prove cross-account storage,
ACL/DPAPI behavior, machine binding, time rollback handling, offline license or
trial flows, installer behavior, GUI compatibility, or deployment of the full
product. No such state was changed. Rebuilding later may resolve different
transitive/compiler downloads or produce a different hash; compare versions and
rerun acceptance rather than treating this hash as a reproducible-build promise.
