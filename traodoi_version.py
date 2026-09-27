"""Human-readable release identity shared by the app, installers and publisher."""
import json
from pathlib import Path
import re
import sys
from traodoi_brand import DISPLAY_NAME

VERSION = "0.0.10"
TRIAL_EDITION = f"demo:{VERSION}"
RELEASE_LABEL = "DEMO"
DISPLAY_VERSION = f"{RELEASE_LABEL} v{VERSION}"
RELEASE_DATE = "2026-09-27"
RELEASE_NOTES = (
    'Thảo luận và Chốt có ô bật/tắt yêu cầu riêng, cùng nút Sửa để tùy chỉnh hậu tố.',
    'Lưu lựa chọn và nội dung cho lần mở sau; Hủy giữ mẫu cũ, Mẫu mặc định khôi phục trong ô sửa.',
    'Giữ nội dung trao đổi và người được giao việc; không tự chèn lặp hậu tố, không thêm khi tắt.',

    "Kênh DEMO 0.x.x có 48 giờ trải nghiệm, chỉ tính khi ứng dụng mở và máy đang thức.",
    "Đồng bộ các bản vá chung đến chính thức 1.0.10, gồm kết nối Claude trong worktree của đúng phiên đã ghép.",
    "Claude nhận tin đến giữa lượt khi kết thúc; mốc đánh thức theo đúng phiên và công việc tránh lặp tin.",
    "Nhật ký vòng đời hook ghi lý do thoát và lỗi, không ghi nội dung prompt hay trao đổi.",
    "THẢO LUẬN giữ nguyên nội dung và thêm đầy đủ khối YÊU CẦU đúng một lần.",
    "Bộ cài phân biệt lỗi khởi chạy thành phần với việc ứng dụng còn đang mở.",
    "Kết nối đúng phiên khi chào Claude/Codex trước hoặc sau tin đầu tiên trong app đang mở.",
    "Giữ hướng dẫn, sửa gõ tiếng Việt, lịch sử và quyền review.",
    "Mỗi phiên bản DEMO có 48 giờ riêng; cài lại cùng phiên bản không đặt lại thời gian và không cần mã kích hoạt.",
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
    return f"{DISPLAY_NAME} — {DISPLAY_VERSION}" + (f" — {project}" if project else "")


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
    return (f"{DISPLAY_NAME} — {RELEASE_LABEL} v{info['version']}\nNgày phát hành: {info['release_date']}\n"
            f"Mã build: {info['build_id']}\n\nThay đổi:\n"
            + "\n".join("• " + note for note in info["notes"]))
