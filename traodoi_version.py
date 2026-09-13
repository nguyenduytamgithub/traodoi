"""Human-readable release identity shared by the app, installers and publisher."""
import json
from pathlib import Path
import re
import sys

VERSION = "1.0.2"
RELEASE_DATE = "2026-09-13"
RELEASE_NOTES = (
    "Giữ đúng ký tự Unicode từ bộ gõ trong ô chat trên Windows.",
    "Giữ nguyên Enter để gửi, Shift+Enter xuống dòng và khóa việc đã đóng.",
)


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", value):
        raise ValueError(f"Số phiên bản không hợp lệ: {value!r}; cần dạng 1.0.1")
    return tuple(int(part) for part in value.split("."))


def windows_version(value):
    parts = version_tuple(value)
    if any(part > 65535 for part in parts):
        raise ValueError("Thành phần phiên bản Windows không được vượt 65535")
    return ".".join(map(str, (*parts, 0)))


def window_title(project=None):
    return f"TraoDoi v{VERSION}" + (f" — {project}" if project else "")


def release_info(runtime=None):
    compiled = bool(globals().get("__compiled__")) or getattr(sys, "frozen", False)
    if runtime is None and compiled:
        runtime = Path(sys.executable).parent
    info = {"version": VERSION, "release_date": RELEASE_DATE,
            "notes": list(RELEASE_NOTES), "build_id": "không xác định" if runtime else "chạy từ mã nguồn"}
    if runtime is not None:
        try:
            manifest = json.loads((Path(runtime)/"runtime-manifest.json").read_text(encoding="utf-8"))
            if (manifest.get("product") == "TraoDoi" and manifest.get("version") == VERSION
                    and isinstance(manifest.get("build_id"), str)):
                info["build_id"] = manifest["build_id"]
        except (OSError, ValueError, AttributeError):
            pass
    return info


def support_text(info):
    return (f"TraoDoi v{info['version']}\nNgày phát hành: {info['release_date']}\n"
            f"Mã build: {info['build_id']}\n\nThay đổi:\n"
            + "\n".join("• " + note for note in info["notes"]))
