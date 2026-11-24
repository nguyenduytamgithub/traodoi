"""Build-only entrypoint and integrity checks for the standalone runtime."""

from contextlib import redirect_stderr
import hashlib
from importlib import metadata
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import platform
import re
import sys
import tempfile

import traodoi
from traodoi_version import VERSION, RELEASE_DATE, RELEASE_NOTES
from traodoi_brand import DISPLAY_NAME


MANIFEST_NAME = "runtime-manifest.json"
MANIFEST_SCHEMA = 1
PRODUCT = "TraoDoi"
SOURCE_SUFFIXES = {".py", ".pyc"}
MB_ICONERROR = 0x00000010
MB_SETFOREGROUND = 0x00010000
MB_TOPMOST = 0x00040000
INSTALL_DIALOG_TITLE = f"Cài đặt {DISPLAY_NAME} {VERSION}"


class RuntimeVerificationError(RuntimeError):
    """The standalone runtime does not exactly match its manifest."""


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _nuitka_version():
    try:
        return metadata.version("Nuitka")
    except metadata.PackageNotFoundError:
        return "not-installed"


def _canonical_relative_path(value):
    if not isinstance(value, str) or not value or "\\" in value:
        raise RuntimeVerificationError(f"Đường dẫn manifest không hợp lệ: {value!r}")
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if posix.is_absolute() or windows.is_absolute() or ".." in posix.parts:
        raise RuntimeVerificationError(f"Đường dẫn manifest thoát runtime: {value!r}")
    if posix.as_posix() != value or any(part in ("", ".") for part in posix.parts):
        raise RuntimeVerificationError(f"Đường dẫn manifest không chuẩn: {value!r}")
    if posix.suffix.lower() in SOURCE_SUFFIXES:
        raise RuntimeVerificationError(f"Runtime chứa mã nguồn Python: {value}")
    return value


def _runtime_files(runtime):
    runtime = Path(runtime)
    if not runtime.is_dir():
        raise RuntimeVerificationError(f"Không tìm thấy thư mục runtime: {runtime}")
    files = {}
    for path in runtime.rglob("*"):
        if path.is_symlink():
            raise RuntimeVerificationError(f"Runtime chứa liên kết không được phép: {path}")
        if not path.is_file() or path.name == MANIFEST_NAME:
            continue
        relative = path.relative_to(runtime).as_posix()
        _canonical_relative_path(relative)
        files[relative] = path
    return dict(sorted(files.items()))


def runtime_platform():
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform)


def _check_source_identity(manifest):
    # Runtimes built before 4.0.0 carry neither field; when present they must
    # name exactly one full lowercase git commit and the operating system.
    if "source_sha" in manifest and not (
            isinstance(manifest["source_sha"], str)
            and re.fullmatch(r"[0-9a-f]{40}", manifest["source_sha"])):
        raise RuntimeVerificationError("Manifest runtime có source_sha không hợp lệ")
    if "platform" in manifest and not (
            isinstance(manifest["platform"], str) and manifest["platform"]):
        raise RuntimeVerificationError("Manifest runtime có platform không hợp lệ")


def create_runtime_manifest(runtime, *, version, build_id, source_sha=None):
    files = _runtime_files(runtime)
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "product": PRODUCT,
        "version": str(version),
        "release_date": RELEASE_DATE if version == VERSION else "",
        "release_notes": list(RELEASE_NOTES) if version == VERSION else [],
        "build_id": str(build_id),
        "platform": runtime_platform(),
        "architecture": platform.machine() or "unknown",
        "nuitka_version": _nuitka_version(),
        "files": {name: _sha256(path) for name, path in files.items()},
    }
    if source_sha is not None:
        manifest["source_sha"] = source_sha
    _check_source_identity(manifest)
    return manifest


def write_runtime_manifest(runtime, manifest):
    runtime = Path(runtime)
    runtime.mkdir(parents=True, exist_ok=True)
    target = runtime / MANIFEST_NAME
    payload = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=runtime, prefix=MANIFEST_NAME + ".", delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(payload)
        stream.flush()
    temporary.replace(target)


def _load_manifest(runtime):
    try:
        manifest = json.loads((Path(runtime) / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeVerificationError(f"Không đọc được manifest runtime: {exc}") from exc
    if not isinstance(manifest, dict):
        raise RuntimeVerificationError("Manifest runtime phải là object JSON")
    if manifest.get("schema") != MANIFEST_SCHEMA or manifest.get("product") != PRODUCT:
        raise RuntimeVerificationError("Manifest runtime sai schema hoặc sản phẩm")
    for key in ("version", "build_id", "architecture", "nuitka_version"):
        if not isinstance(manifest.get(key), str) or not manifest[key]:
            raise RuntimeVerificationError(f"Manifest runtime thiếu {key}")
    _check_source_identity(manifest)
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise RuntimeVerificationError("Manifest runtime thiếu bảng files")
    return manifest


def verify_runtime(runtime):
    runtime = Path(runtime)
    manifest = _load_manifest(runtime)
    expected = manifest["files"]
    for name, digest in expected.items():
        _canonical_relative_path(name)
        if not isinstance(digest, str) or len(digest) != 64:
            raise RuntimeVerificationError(f"Hash manifest không hợp lệ: {name}")
        try:
            int(digest, 16)
        except ValueError as exc:
            raise RuntimeVerificationError(f"Hash manifest không hợp lệ: {name}") from exc
    actual = _runtime_files(runtime)
    if set(actual) != set(expected):
        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        raise RuntimeVerificationError(f"Runtime thiếu/thừa file; thiếu={missing}, thừa={extra}")
    for name, path in actual.items():
        if _sha256(path) != expected[name].lower():
            raise RuntimeVerificationError(f"Hash runtime không khớp: {name}")
    return manifest


def _best_effort_print(message, *, file=None):
    try:
        print(message, file=file)
    except (AttributeError, OSError):
        pass


def _invalid_internal_command(message):
    _best_effort_print(f"[LỖI] {message}", file=sys.stderr)
    return 1


def _user32_dialog_functions():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    is_window = user32.IsWindow
    is_window.argtypes = [wintypes.HWND]
    is_window.restype = wintypes.BOOL
    message_box = user32.MessageBoxW
    message_box.argtypes = [
        wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT,
    ]
    message_box.restype = ctypes.c_int
    return is_window, message_box


def _show_install_error_dialog(message, parent_hwnd, *, is_window=None, message_box=None):
    try:
        hwnd = int(parent_hwnd, 10)
        if not hwnd:
            return False
        if is_window is None or message_box is None:
            is_window, message_box = _user32_dialog_functions()
        if not is_window(hwnd):
            return False
        flags = MB_ICONERROR | MB_SETFOREGROUND | MB_TOPMOST
        return bool(message_box(hwnd, message, INSTALL_DIALOG_TITLE, flags))
    except Exception:
        return False


def install_exe_cli(argv):
    import install

    if len(argv) != 1:
        return _invalid_internal_command("Lệnh cài EXE cần đúng một thư mục payload")
    payload = Path(argv[0]).resolve()
    try:
        result = install.install_exe(
            payload, install.layout(source=payload), printer=_best_effort_print,
            lifecycle=True, record_error=True, error_mode="silent",
        )
    except install.InstallError as exc:
        _best_effort_print(f"[LỖI] {exc}", file=sys.stderr)
        return 1
    _best_effort_print(f"Đã cài TraoDoi tại: {result['app']}")
    _best_effort_print(
        f"Đã xác minh sau cài: build {result['verified_build_id']} tại {result['app']}"
    )
    _best_effort_print(f"Backup: {result['backup']}")
    _best_effort_print("TraoDoi đã mở lại. Các phiên Claude/Codex đang chạy được giữ nguyên.")
    return 0


def install_exe_ui(argv):
    import install

    if len(argv) != 2:
        return 2
    parent_hwnd = argv[1]
    try:
        payload = Path(argv[0]).resolve()
        install.install_exe(
            payload, install.layout(source=payload), printer=_best_effort_print,
            confirm=lambda message: _confirm_install(message, parent_hwnd),
            lifecycle=True, record_error=True, error_mode="ui",
        )
    except install.InstallCancelled:
        return 3
    except install.InstallError as exc:
        shown = _show_install_error_dialog(str(exc), parent_hwnd)
        return 1 if shown else 2
    except Exception:
        return 2
    return 0


def _confirm_install(message, parent_hwnd):
    import install

    is_window, message_box = _user32_dialog_functions()
    hwnd = int(parent_hwnd, 10)
    if not hwnd or not is_window(hwnd):
        raise install.InstallError("Không tìm thấy cửa sổ Setup để xác nhận phiên bản.")
    # OK/Cancel, information icon, Cancel selected by default.
    result = message_box(hwnd, message, INSTALL_DIALOG_TITLE, 0x01 | 0x40 | 0x100 | MB_SETFOREGROUND)
    if result not in (1, 2):
        raise install.InstallError("Không thể hiển thị xác nhận phiên bản cài đặt.")
    return result == 1


_SOURCE_WAKE_COMMAND = re.compile(
    # SPEC V6.5 G: a short quote-free notice may sit between the token and "Run:".
    r'(?m)^(\[TRAODOI_WAKE\] (?:[^"\r\n]* )?Run: )"[^"\r\n]*" "[^"\r\n]*" (?=--home )'
)


def _command_name(argv):
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--home":
            index += 2
            continue
        if token.startswith("--home="):
            index += 1
            continue
        return token
    return None


def _is_hook_command(argv):
    return _command_name(argv) == "hook"


def _stderr_delivery(payload, *, stream=None):
    if not payload:
        return
    stream = sys.stderr if stream is None else stream
    written = stream.write(payload)
    if written is not None and written != len(payload):
        raise OSError("TraoDoi stderr delivery was incomplete")
    stream.flush()


def _run_traodoi(argv):
    launcher = Path(os.path.abspath(sys.argv[0]))
    if not (bool(globals().get("__compiled__")) or getattr(sys, "frozen", False)):
        return traodoi.main(argv)

    command_name = _command_name(argv)
    command_prefix = [str(launcher)]
    if command_name in ("read", "join", "next"):
        return traodoi.main(
            argv, output_writer=_stderr_delivery,
            command_prefix=command_prefix,
        )
    if command_name in ("agy-hook", "agy-listen"):
        return traodoi.main(argv, command_prefix=command_prefix)
    if command_name != "hook":
        return traodoi.main(argv)

    captured = io.StringIO()
    delivery_stream = sys.stderr
    try:
        with redirect_stderr(captured):
            result = traodoi.main(
                argv, output_writer=lambda payload: _stderr_delivery(payload, stream=delivery_stream),
                command_prefix=command_prefix,
            )
    except BaseException:
        sys.stderr.write(captured.getvalue())
        raise
    output = captured.getvalue()
    if result == 2:
        output = _SOURCE_WAKE_COMMAND.sub(
            lambda match: f'{match.group(1)}"{launcher}" ', output,
        )
    sys.stderr.write(output)
    return result


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    compiled = bool(globals().get('__compiled__')) or getattr(sys, 'frozen', False)
    if sys.platform == 'darwin' and compiled and not argv:
        from traodoi_mac_bundle import current_bundle, EXECUTABLE
        import install_mac_app
        source = current_bundle(sys.argv[0])
        paths = install_mac_app.layout(source)
        if source == paths['target']:
            from traodoi_mac_install_session import MacBackend
            MacBackend(paths['home']).launch([
                str(paths['target']/EXECUTABLE), '--home', str(paths['home']), 'view'])
            return 0
        return install_mac_app.run_ui(source)
    if argv[:1] == ['--mac-verify-bundle']:
        if len(argv) != 2 or sys.platform != 'darwin':
            return _invalid_internal_command('Tự kiểm bundle cần đúng một đường dẫn app trên Mac')
        try:
            from traodoi_mac_bundle import inspect_bundle
            import tkinter
            manifest = inspect_bundle(Path(argv[1]))
            print(json.dumps({'version': manifest['version'], 'build_id': manifest['build_id'],
                              'tk': tkinter.Tcl().call('info', 'patchlevel')}))
            return 0
        except Exception as error:
            return _invalid_internal_command(str(error))
    if argv == ["--mac-autostart-helper"]:
        from traodoi_mac_autostart import helper_main
        return helper_main()
    if argv[:1] == ["--exe-verify-runtime"]:
        if len(argv) != 2:
            return _invalid_internal_command("Lệnh verify cần đúng một thư mục runtime")
        try:
            verify_runtime(Path(argv[1]).resolve())
        except RuntimeVerificationError as exc:
            print(f"[LỖI] {exc}", file=sys.stderr)
            return 1
        return 0
    if argv[:1] == ["--exe-install"]:
        return install_exe_cli(argv[1:])
    if argv[:1] == ["--exe-install-ui"]:
        return install_exe_ui(argv[1:])
    return _run_traodoi(argv)


if __name__ == "__main__":
    raise SystemExit(main())
