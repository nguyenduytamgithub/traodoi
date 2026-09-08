"""Build and verify the private Windows TraoDoi executable package."""

import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile

import traodoi_exe
from install import RUNTIME_FILES
from traodoi_brand import COPYRIGHT, DISPLAY_NAME, PUBLISHER


PRODUCT = "TraoDoi"
VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parent
BUILD_ROOT = ROOT / "build" / "exe"
DIST_ROOT = ROOT / "dist" / "exe"
RUNTIME_DIR = BUILD_ROOT / "TraoDoi.dist"
REPORT_PATH = BUILD_ROOT / "compilation-report.xml"
GUI_BUILD_ROOT = BUILD_ROOT / "gui"
GUI_REPORT_PATH = GUI_BUILD_ROOT / "compilation-report.xml"
SETUP_PATH = DIST_ROOT / "TraoDoi-Setup.exe"


class ArtifactPolicyError(RuntimeError):
    """The build contains source, private data, or files outside its manifest."""


def _windows_version(version):
    parts = str(version).split(".")
    if not parts or len(parts) > 4 or any(not part.isdigit() for part in parts):
        raise ValueError(f"Invalid numeric Windows version: {version}")
    return ".".join((parts + ["0"] * 4)[:4])


def nuitka_command(interpreter, entrypoint, output_dir, report_path, *, version=VERSION,
                   output_filename="TraoDoi.exe", console_mode="force"):
    output_dir = Path(output_dir).resolve()
    report_path = Path(report_path).resolve()
    return [
        str(Path(interpreter).resolve()),
        "-m", "nuitka",
        "--mode=standalone",
        "--enable-plugin=tk-inter",
        f"--windows-console-mode={console_mode}",
        "--zig",
        "--python-flag=no_docstrings",
        f"--output-filename={output_filename}",
        f"--output-dir={output_dir}",
        f"--report={report_path}",
        f"--product-name={DISPLAY_NAME}",
        f"--file-description={DISPLAY_NAME}",
        f"--company-name={PUBLISHER}",
        f"--copyright={COPYRIGHT}",
        f"--product-version={_windows_version(version)}",
        f"--file-version={_windows_version(version)}",
        *(f"--include-module={Path(name).stem}" for name in RUNTIME_FILES),
        "--include-module=cryptography.hazmat.primitives.asymmetric.ed25519",
        "--nofollow-import-to=tools.issue_license",
        str(Path(entrypoint).resolve()),
    ]


def _private_markers():
    text = ("c:" + "\\" + "users" + "\\", "salework" + "-")
    return tuple(
        marker.encode(encoding).lower()
        for marker in text
        for encoding in ("utf-8", "utf-16le")
    )


_THREAD_ASCII = re.compile(rb"20\d{6}-\d{4}-[a-z0-9-]{8,}", re.IGNORECASE)
_THREAD_UTF16 = re.compile(
    rb"2\x000\x00(?:\d\x00){6}-\x00(?:\d\x00){4}-\x00(?:[a-z0-9-]\x00){8,}",
    re.IGNORECASE,
)


_PRIVATE_PEM = re.compile(
    rb"-----begin (?:[a-z]+ )*private key-----\s+[a-z0-9+/=\s]{32,}"
    rb"-----end (?:[a-z]+ )*private key-----", re.IGNORECASE,
)


# cryptography 49.0.0 Windows x64 wheel: _rust.pyd matches its installed
# RECORD SHA-256 and the unmodified runtime copy (9,907,712 bytes). Its Rust
# dependency source locations name upstream CI, not this project's machine.
_UPSTREAM_SCAN_ALLOWLIST = {
    ('cryptography/hazmat/bindings/_rust.pyd',
     '813b101f70efb79c388239ce82ac891e195a1e19eeaeb43c32d9bf425e7b51b8'): (
        b'C:\\Users\\runneradmin\\.cargo\\registry\\src\\'
        b'index.crates.io-1949cf8c6b5b557f\\',
    ),
}


def _check_private_bytes(path, *, runtime_name=None):
    original = Path(path).read_bytes()
    data = original.lower()
    prefixes = _UPSTREAM_SCAN_ALLOWLIST.get(
        (runtime_name, hashlib.sha256(original).hexdigest()), (),
    )
    for prefix in prefixes:
        # Normalize only the scan input; every check below still runs and the
        # shipped DLL/manifest remain byte-for-byte identical to the wheel.
        data = data.replace(prefix.lower(), b'')
    if any(marker in data for marker in _private_markers()):
        raise ArtifactPolicyError(f"Artifact chứa đường dẫn hoặc tên dự án riêng: {path}")
    if _THREAD_ASCII.search(data) or _THREAD_UTF16.search(data):
        raise ArtifactPolicyError(f"Artifact chứa mã thread riêng: {path}")
    # Crypto libraries contain delimiter literals; only a complete block is rejected.
    if _PRIVATE_PEM.search(data) or _PRIVATE_PEM.search(data.replace(b"\x00", b"")):
        raise ArtifactPolicyError(f"Artifact chứa khóa bí mật PEM: {path}")


def _check_runtime_name(name):
    path = PurePosixPath(name)
    parts = tuple(part.casefold() for part in path.parts)
    if any(part in {".git", ".codegraph", ".local-test", "docs", "plans", "tools"} for part in parts):
        raise ArtifactPolicyError(f"Runtime chứa metadata hoặc tài liệu build: {name}")
    if path.name.casefold().startswith("test_"):
        raise ArtifactPolicyError(f"Runtime chứa test: {name}")
    if (path.stem.casefold() in {"issue_license", "owner-licenses"}
            or path.suffix.casefold() in {".pem", ".key", ".p12", ".pfx"}):
        raise ArtifactPolicyError(f"Runtime chứa công cụ cấp key hoặc tệp khóa: {name}")


def verify_runtime_tree(runtime_dir):
    runtime_dir = Path(runtime_dir).resolve()
    try:
        manifest = traodoi_exe.verify_runtime(runtime_dir)
    except (traodoi_exe.RuntimeVerificationError, OSError) as exc:
        raise ArtifactPolicyError(str(exc)) from exc
    for name in manifest["files"]:
        _check_runtime_name(name)
        _check_private_bytes(runtime_dir / Path(*name.split("/")), runtime_name=name)
    return manifest


def verify_private_artifact(setup_path, report_path):
    setup_path = Path(setup_path).resolve()
    report_path = Path(report_path).resolve()
    if not setup_path.is_file() or not report_path.is_file():
        raise ArtifactPolicyError("Thiếu Setup hoặc báo cáo biên dịch")
    _check_private_bytes(setup_path)
    return {"sha256": _sha256(setup_path), "size": setup_path.stat().st_size}


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _runtime_build_id(runtime_dir):
    runtime_dir = Path(runtime_dir)
    digest = hashlib.sha256()
    for path in sorted(item for item in runtime_dir.rglob("*") if item.is_file()
                       and item.name != traodoi_exe.MANIFEST_NAME):
        digest.update(path.relative_to(runtime_dir).as_posix().encode("utf-8"))
        digest.update(bytes.fromhex(_sha256(path)))
    return digest.hexdigest()[:24]


def _run(command, *, env=None):
    print(subprocess.list2cmdline([str(part) for part in command]))
    subprocess.run([str(part) for part in command], check=True, env=env)


def _run_nuitka(command):
    # Zig 0.16 can reuse an object whose C23 #embed input changed. Each compile
    # needs both caches isolated, including CLI versus GUI and repeated builds.
    # Keep caches with build evidence; never delete the user's shared caches.
    BUILD_ROOT.mkdir(parents=True, exist_ok=True)
    cache = Path(tempfile.mkdtemp(prefix="zig-cache-", dir=BUILD_ROOT)).resolve()
    environment = dict(os.environ)
    environment["ZIG_LOCAL_CACHE_DIR"] = str(cache / "local")
    environment["ZIG_GLOBAL_CACHE_DIR"] = str(cache / "global")
    _run(command, env=environment)


def _standalone_output(build_root, output_filename="TraoDoi.exe"):
    expected = Path(build_root) / f"{Path(output_filename).stem}.dist"
    candidates = (
        expected,
        Path(build_root) / "traodoi_exe.dist",
    )
    found = [path for path in dict.fromkeys(candidates) if path.is_dir()]
    if len(found) != 1:
        raise ArtifactPolicyError(f"Không xác định được runtime Nuitka: {found}")
    if found[0] != expected:
        if expected.exists():
            raise ArtifactPolicyError(f"Đích runtime đã tồn tại: {expected}")
        found[0].replace(expected)
    return expected


def _merge_gui_runtime(cli_runtime, gui_runtime):
    cli_runtime = Path(cli_runtime)
    gui_runtime = Path(gui_runtime)
    cli_launcher = cli_runtime / "TraoDoi.exe"
    gui_launcher = gui_runtime / "TraoDoi-GUI.exe"
    if not cli_launcher.is_file() or not gui_launcher.is_file():
        raise ArtifactPolicyError("Runtime CLI hoặc GUI thiếu launcher")

    ignored = {traodoi_exe.MANIFEST_NAME, "TraoDoi.exe", "TraoDoi-GUI.exe"}

    def support_files(runtime):
        return {
            path.relative_to(runtime).as_posix(): path
            for path in runtime.rglob("*")
            if path.is_file() and path.name not in ignored
        }

    cli_support = support_files(cli_runtime)
    gui_support = support_files(gui_runtime)
    if set(cli_support) != set(gui_support):
        raise ArtifactPolicyError("Cây support CLI/GUI không khớp tên file")
    for name in cli_support:
        if _sha256(cli_support[name]) != _sha256(gui_support[name]):
            raise ArtifactPolicyError(f"Cây support CLI/GUI không khớp hash: {name}")
    shutil.copy2(gui_launcher, cli_runtime / gui_launcher.name)


def build_runtime(interpreter=sys.executable):
    _customer_documents()
    BUILD_ROOT.mkdir(parents=True, exist_ok=True)
    command = nuitka_command(interpreter, ROOT / "traodoi_exe.py", BUILD_ROOT, REPORT_PATH)
    _run_nuitka(command)
    runtime = _standalone_output(BUILD_ROOT)
    gui_command = nuitka_command(
        interpreter,
        ROOT / "traodoi_exe.py",
        GUI_BUILD_ROOT,
        GUI_REPORT_PATH,
        output_filename="TraoDoi-GUI.exe",
        console_mode="disable",
    )
    _run_nuitka(gui_command)
    gui_runtime = _standalone_output(GUI_BUILD_ROOT, "TraoDoi-GUI.exe")
    _merge_gui_runtime(runtime, gui_runtime)
    _copy_customer_documents(runtime)
    build_id = _runtime_build_id(runtime)
    manifest = traodoi_exe.create_runtime_manifest(
        runtime, version=VERSION, build_id=build_id,
    )
    traodoi_exe.write_runtime_manifest(runtime, manifest)
    verify_runtime_tree(runtime)
    # Hashes alone can certify a consistently broken binary. Start both launchers
    # before declaring a runtime ready for Setup packaging.
    for launcher in ("TraoDoi.exe", "TraoDoi-GUI.exe"):
        _run([runtime / launcher, "--exe-verify-runtime", runtime])
    print(f"Runtime: {runtime}")
    print(f"Build ID: {build_id}")
    return runtime


def nsis_command(makensis, runtime_dir, output_file, script):
    return [
        str(Path(makensis).resolve()),
        "/V4", "/WX", "/INPUTCHARSET", "UTF8",
        f"/DRUNTIME_DIR={Path(runtime_dir).resolve()}",
        f"/DOUTPUT_FILE={Path(output_file).resolve()}",
        f"/DDISPLAY_NAME={DISPLAY_NAME}",
        f"/DPUBLISHER={PUBLISHER}",
        f"/DCOPYRIGHT={COPYRIGHT}",
        f"/DVERSION={_windows_version(VERSION)}",
        str(Path(script).resolve()),
    ]


def _customer_documents():
    sources = (ROOT / "docs" / "CAI-DAT.md", ROOT / "THIRD-PARTY-NOTICES.txt")
    for source in sources:
        if not source.is_file() or not source.stat().st_size:
            raise ArtifactPolicyError(f"Thiếu tài liệu phát hành: {source.name}")
        _check_private_bytes(source)
    return sources


def _copy_customer_documents(output_dir):
    # No directory glob: the owner's guide and issuer must never be distributed.
    for source in _customer_documents():
        shutil.copy2(source, Path(output_dir) / source.name)


def build_setup(runtime_dir, makensis):
    _customer_documents()
    DIST_ROOT.mkdir(parents=True, exist_ok=True)
    _run(nsis_command(makensis, runtime_dir, SETUP_PATH, ROOT / "TraoDoi.nsi"))
    evidence = verify_private_artifact(SETUP_PATH, REPORT_PATH)
    _copy_customer_documents(DIST_ROOT)
    print(f"Setup: {SETUP_PATH}")
    print(f"SHA-256: {evidence['sha256']} | Size: {evidence['size']} bytes")
    return SETUP_PATH


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-only", action="store_true")
    parser.add_argument("--makensis")
    args = parser.parse_args(argv)
    runtime = build_runtime()
    if args.runtime_only:
        return 0
    makensis = args.makensis or shutil.which("makensis.exe")
    if not makensis:
        parser.error("Không tìm thấy makensis.exe; truyền --makensis với đường dẫn NSIS 3.12")
    build_setup(runtime, makensis)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
