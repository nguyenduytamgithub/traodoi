"""Guarded A1 acceptance probe. Never imports or installs the TraoDoi app."""

from pathlib import Path
from contextlib import contextmanager
import argparse
import csv
import ctypes
from ctypes import wintypes
import errno
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


def _dpapi(data, *, encrypt, machine=False):
    if os.name != "nt":
        raise OSError("Windows is required for this acceptance probe")
    if not isinstance(data, bytes) or not data or len(data) > 1_048_576:
        raise ValueError("Expected a nonempty acceptance blob of at most 1 MiB")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    function.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
                         ctypes.POINTER(_Blob)]
    function.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    incoming = _Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    outgoing = _Blob()
    flags = 1 | (4 if encrypt and machine else 0)  # UI_FORBIDDEN; LOCAL_MACHINE
    try:
        if not function(ctypes.byref(incoming), None, None, None, None, flags,
                        ctypes.byref(outgoing)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(outgoing.pbData, outgoing.cbData)
    finally:
        if outgoing.pbData:
            kernel32.LocalFree(outgoing.pbData)


def protect(data, *, machine):
    return _dpapi(data, encrypt=True, machine=machine)


def unprotect(data):
    return _dpapi(data, encrypt=False)


def awake_ms():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    query = kernel32.QueryUnbiasedInterruptTime
    query.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
    query.restype = wintypes.BOOL
    value = ctypes.c_ulonglong()
    if not query(ctypes.byref(value)):
        raise ctypes.WinError(ctypes.get_last_error())
    return value.value // 10_000


def atomic_write(path, data):
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix="a1-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextmanager
def file_lock(path):
    import msvcrt
    with Path(path).open("r+b") as handle:
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise BlockingIOError("Acceptance lock is already held") from exc
            raise
        yield


def validate_root(root, parent):
    root, parent = Path(root).absolute(), Path(parent).resolve()
    if (root.parent.resolve() != parent or
            not re.fullmatch(r"TraoDoi-Acceptance-[0-9a-f]{32}", root.name)):
        raise ValueError("Use a dedicated acceptance leaf directly under the test parent")
    if root.is_symlink() or root.is_junction():
        raise ValueError("An acceptance root cannot be a link or junction")
    return root


def next_stage(state, role, actor):
    digest = lambda value: isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{64}", value))
    if (not isinstance(state, dict) or
            set(state) != {"schema", "probe", "stage", "a", "b", "hours"} or
            type(state["schema"]) is not int or state["schema"] != 1 or
            state["probe"] != "TraoDoi-A1" or not digest(state["a"]) or
            not digest(actor) or type(state["hours"]) is not int):
        raise ValueError("Invalid acceptance state; do not reset it")
    expected_hours = {"A-created": 10, "B-updated": 30, "A-updated": 32,
                      "A-B-A-B-verified": 32}
    if state["hours"] != expected_hours.get(state["stage"]):
        raise ValueError("Invalid acceptance state stage/counter")
    if state["stage"] == "A-created":
        if state["b"] is not None:
            raise ValueError("Unexpected B identity")
    elif not digest(state["b"]) or state["a"] == state["b"]:
        raise ValueError("A and B must be a different Windows account")
    if role == "B" and actor == state["a"]:
        raise ValueError("Run B under a different Windows account")
    result = dict(state)
    if role == "B" and state["stage"] == "A-created":
        result.update(b=actor, hours=30, stage="B-updated")
    elif role == "A" and state["stage"] == "B-updated" and actor == state["a"]:
        result.update(hours=32, stage="A-updated")
    elif role == "B-verify" and state["stage"] == "A-updated" and actor == state["b"]:
        result["stage"] = "A-B-A-B-verified"
    else:
        raise ValueError("Wrong account or out-of-order acceptance step")
    return result


def _actor_digest():
    result = subprocess.run(["whoami.exe", "/user", "/fo", "csv", "/nh"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=15, check=True)
    rows = list(csv.reader(result.stdout.splitlines()))
    if len(rows) != 1 or not rows[0] or not re.fullmatch(r"S-1-\d+(?:-\d+)+", rows[0][-1]):
        raise ValueError("Cannot verify the current Windows account SID")
    return hashlib.sha256(rows[0][-1].encode("ascii")).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("init", "B", "A", "B-verify", "lock-hold", "lock-check"))
    parser.add_argument("--parent", type=Path, default=Path(os.environ.get("ProgramData", "C:/ProgramData")))
    parser.add_argument("--root", type=Path)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--expect-held", action="store_true")
    args = parser.parse_args(argv)
    try:
        if os.name != "nt":
            raise ValueError("Run this probe on Windows")
        if ctypes.windll.shell32.IsUserAnAdmin():
            raise ValueError("Use an unelevated Windows session for the acceptance probe")
        if not 1 <= args.seconds <= 60:
            raise ValueError("Lock hold must be 1 to 60 seconds")
        actor = _actor_digest()
        measured_awake_ms = awake_ms()  # A failed observation must not consume a test step.
        if args.step == "init":
            root = args.root or args.parent / ("TraoDoi-Acceptance-" + uuid.uuid4().hex)
            root = validate_root(root, args.parent)
            root.mkdir(exist_ok=False)  # Never alter ACLs on an existing directory.
            acl = subprocess.run(["icacls.exe", str(root), "/grant", "*S-1-5-32-545:(OI)(CI)M"],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace",
                                 timeout=15)
            if acl.returncode:
                raise OSError("Acceptance leaf ACL setup failed: " + acl.stdout + acl.stderr)
            (root / "probe.lock").write_bytes(b"0")
            state = {"schema": 1, "probe": "TraoDoi-A1", "stage": "A-created",
                     "a": actor, "b": None, "hours": 10}
            atomic_write(root / "state.bin", protect(json.dumps(state).encode(), machine=True))
            atomic_write(root / "user-control.bin", protect(b"A1 user-scoped negative control", machine=False))
        else:
            if args.root is None:
                raise ValueError("Reuse the exact --root printed by init")
            root = validate_root(args.root, args.parent)
            for name in ("probe.lock", "state.bin", "user-control.bin"):
                path = root / name
                if not path.is_file() or path.is_symlink() or path.is_junction():
                    raise ValueError("Missing or redirected acceptance file: " + name)
            if args.step in ("lock-hold", "lock-check"):
                # Validate the product marker before treating this as our test fixture.
                state = json.loads(unprotect((root / "state.bin").read_bytes()))
                if not isinstance(state, dict) or state.get("probe") != "TraoDoi-A1":
                    raise ValueError("Wrong acceptance fixture")
                try:
                    with file_lock(root / "probe.lock"):
                        if args.expect_held:
                            raise ValueError("Expected another process to hold the lock")
                        if args.step == "lock-hold":
                            print(json.dumps({"status": "LOCK_HELD", "seconds": args.seconds}), flush=True)
                            time.sleep(args.seconds)
                    held = False
                except BlockingIOError:
                    if not args.expect_held or args.step != "lock-check":
                        raise
                    held = True
                print(json.dumps({"status": "PASS", "check": "lock", "held": held,
                                  "actor": actor, "root": str(root)}))
                return 0
            with file_lock(root / "probe.lock"):
                state = json.loads(unprotect((root / "state.bin").read_bytes()))
                state = next_stage(state, args.step, actor)
                if args.step == "B":
                    control_data = (root / "user-control.bin").read_bytes()
                    try:
                        unprotect(control_data)
                    except OSError:
                        pass  # Expected: B can decrypt MACHINE, but not A's USER control.
                    else:
                        raise ValueError("Negative control failed: B decrypted A's user-scoped payload")
                atomic_write(root / "state.bin", protect(json.dumps(state).encode(), machine=True))
        print(json.dumps({"status": "PASS", "step": args.step, "root": str(root),
                          "stage": state["stage"], "fixture_hours": state["hours"],
                          "actor": actor, "awake_ms": measured_awake_ms,
                          "scope": "probe only; not product trial acceptance"}))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"A1_BLOCKED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
