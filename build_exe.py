"""Build and verify the private Windows TraoDoi executable package."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile

import traodoi_exe
from traodoi_version import VERSION, windows_version
from traodoi_brand import DISPLAY_NAME, PUBLISHER, COPYRIGHT


PRODUCT = "TraoDoi"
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


def nuitka_command(interpreter, entrypoint, output_dir, report_path, *, version=VERSION,
                   output_filename="TraoDoi.exe", console_mode="force"):
    output_dir = Path(output_dir).resolve()
    report_path = Path(report_path).resolve()
    return [
        str(Path(interpreter).resolve()),
        "-X", "utf8", "-m", "nuitka",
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
        f"--product-version={windows_version(version)}",
        f"--file-version={windows_version(version)}",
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


def _check_private_bytes(path):
    data = Path(path).read_bytes().lower()
    if any(marker in data for marker in _private_markers()):
        raise ArtifactPolicyError(f"Artifact chứa đường dẫn hoặc tên dự án riêng: {path}")
    if _THREAD_ASCII.search(data) or _THREAD_UTF16.search(data):
        raise ArtifactPolicyError(f"Artifact chứa mã thread riêng: {path}")


def _check_runtime_name(name):
    path = PurePosixPath(name)
    parts = tuple(part.casefold() for part in path.parts)
    if any(part in {".git", ".codegraph", "docs", "plans"} for part in parts):
        raise ArtifactPolicyError(f"Runtime chứa metadata hoặc tài liệu build: {name}")
    if path.name.casefold().startswith("test_"):
        raise ArtifactPolicyError(f"Runtime chứa test: {name}")


def verify_runtime_tree(runtime_dir):
    runtime_dir = Path(runtime_dir).resolve()
    try:
        manifest = traodoi_exe.verify_runtime(runtime_dir)
    except (traodoi_exe.RuntimeVerificationError, OSError) as exc:
        raise ArtifactPolicyError(str(exc)) from exc
    for name in manifest["files"]:
        _check_runtime_name(name)
        _check_private_bytes(runtime_dir / Path(*name.split("/")))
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


def source_identity(root=ROOT):
    """Full commit of a clean checkout; a release is only built from exact source."""
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout
    try:
        commit = git("rev-parse", "--verify", "HEAD^{commit}").strip()
        changes = git("status", "--porcelain", "--untracked-files=all")
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ArtifactPolicyError(f"Không xác định được commit nguồn: {exc}") from exc
    if changes.strip():
        raise ArtifactPolicyError("Nguồn build phải là commit sạch; còn thay đổi:\n" + changes)
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ArtifactPolicyError(f"Commit nguồn không hợp lệ: {commit!r}")
    return commit


def setup_receipt(evidence, manifest, manifest_hash, report_hash):
    return dict(evidence, schema=1, version=VERSION, build_id=manifest["build_id"],
                source_sha=manifest["source_sha"], platform=manifest["platform"],
                architecture=manifest["architecture"],
                runtime_manifest_sha256=manifest_hash,
                compilation_report_sha256=report_hash)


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


def _preserve_previous_runtime(build_root, output_filename):
    build_root = Path(build_root).resolve()
    runtime = build_root / f"{Path(output_filename).stem}.dist"
    if not runtime.exists():
        return None
    if runtime.resolve().parent != build_root or runtime.is_symlink() or runtime.is_junction():
        raise ArtifactPolicyError(f"Runtime cũ nằm ngoài thư mục build: {runtime}")
    archive = Path(tempfile.mkdtemp(prefix="previous-runtime-", dir=build_root)) / runtime.name
    if not archive.resolve().is_relative_to(build_root):
        raise ArtifactPolicyError(f"Thư mục lưu runtime nằm ngoài build: {archive}")
    runtime.rename(archive)
    return archive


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


def build_runtime(interpreter=sys.executable, *, source_sha):
    _customer_documents()
    BUILD_ROOT.mkdir(parents=True, exist_ok=True)
    _preserve_previous_runtime(BUILD_ROOT, "TraoDoi.exe")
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
    _preserve_previous_runtime(GUI_BUILD_ROOT, "TraoDoi-GUI.exe")
    _run_nuitka(gui_command)
    gui_runtime = _standalone_output(GUI_BUILD_ROOT, "TraoDoi-GUI.exe")
    _merge_gui_runtime(runtime, gui_runtime)
    _copy_customer_documents(runtime)
    _copy_tkdnd(runtime)
    build_id = _runtime_build_id(runtime)
    manifest = traodoi_exe.create_runtime_manifest(
        runtime, version=VERSION, build_id=build_id, source_sha=source_sha,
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
        f"/DVERSION={VERSION}",
        f"/DWINDOWS_VERSION={windows_version(VERSION)}",
        f"/DDISPLAY_NAME={DISPLAY_NAME}",
        f"/DPUBLISHER={PUBLISHER}",
        f"/DCOPYRIGHT={COPYRIGHT}",
        f"/DRUNTIME_DIR={Path(runtime_dir).resolve()}",
        f"/DOUTPUT_FILE={Path(output_file).resolve()}",
        str(Path(script).resolve()),
    ]


def _customer_documents():
    sources = (ROOT/'docs'/'CAI-DAT.md', ROOT/'docs'/'HUONG-DAN.md', ROOT/'THIRD-PARTY-NOTICES.txt')
    for source in sources:
        if not source.is_file() or not source.stat().st_size:
            raise ArtifactPolicyError(f'Thiếu tài liệu phát hành: {source.name}')
        _check_private_bytes(source)
    return sources


def _copy_tkdnd(runtime_dir):
    """Ship the pinned Windows tkdnd build (file drop) beside the compiled app."""
    import traodoi_drop
    target = Path(runtime_dir) / "vendor" / "tkdnd" / "win-x64"
    target.mkdir(parents=True, exist_ok=True)
    for name in traodoi_drop.PINNED_SHA256:
        folder, _sep, filename = name.partition("/")
        if folder == "win-x64":
            shutil.copy2(traodoi_drop.VENDOR / name, target / filename)
    bad = traodoi_drop.verify_vendor(target.parent, names={"win-x64"})
    if bad:
        raise ArtifactPolicyError("tkdnd đóng gói không khớp hash: " + ", ".join(bad))


def _copy_customer_documents(output_dir):
    for source in _customer_documents():
        shutil.copy2(source, Path(output_dir)/source.name)


def build_setup(runtime_dir, makensis):
    DIST_ROOT.mkdir(parents=True, exist_ok=True)
    manifest = verify_runtime_tree(runtime_dir)
    if manifest["version"] != VERSION:
        raise ArtifactPolicyError("Runtime không thuộc phiên bản nguồn hiện tại")
    if "source_sha" not in manifest:
        raise ArtifactPolicyError("Runtime không ghi commit nguồn; build lại từ commit sạch")
    manifest_hash = _sha256(Path(runtime_dir) / traodoi_exe.MANIFEST_NAME)
    _run(nsis_command(makensis, runtime_dir, SETUP_PATH, ROOT / "TraoDoi.nsi"))
    evidence = verify_private_artifact(SETUP_PATH, REPORT_PATH)
    if verify_runtime_tree(runtime_dir) != manifest:
        raise ArtifactPolicyError("Runtime thay đổi trong lúc đóng gói Setup")
    receipt = setup_receipt(evidence, manifest, manifest_hash, _sha256(REPORT_PATH))
    SETUP_PATH.with_suffix(".build.json").write_text(
        json.dumps(receipt, indent=2)+"\n", encoding="utf-8")
    _copy_customer_documents(DIST_ROOT)
    print(f"Setup: {SETUP_PATH}")
    print(f"SHA-256: {evidence['sha256']} | Size: {evidence['size']} bytes")
    return SETUP_PATH


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-only", action="store_true")
    parser.add_argument("--makensis")
    args = parser.parse_args(argv)
    source_sha = source_identity(ROOT)

    def same_source():
        if source_identity(ROOT) != source_sha:
            raise ArtifactPolicyError("Nguồn đổi trong lúc build; build lại từ commit sạch")

    runtime = build_runtime(source_sha=source_sha)
    same_source()
    if args.runtime_only:
        return 0
    makensis = args.makensis or shutil.which("makensis.exe")
    if not makensis:
        parser.error("Không tìm thấy makensis.exe; truyền --makensis với đường dẫn NSIS 3.12")
    build_setup(runtime, makensis)
    same_source()
    print(f"Source: {source_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
