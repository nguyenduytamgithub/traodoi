# Cài TraoDoi 2.0.8 lên Máy phụ 1 — 13/10/2026

Chủ yêu cầu trực tiếp cài bản mới nhất để chuẩn bị dùng Máy phụ 1, qua SSH key v3. Phạm vi lần này là cài trên máy đó; không phát hành hoặc thay bản cài Máy chính.

## Máy và artifact

- SSH xác minh đúng hostname `DESKTOP-TJU00GG`, tài khoản `Admin`, profile `C:/Users/Admin`, cùng SID của profile đang đăng nhập. IP lưu `192.168.1.125` hết phản hồi; tìm lại qua `DESKTOP-TJU00GG.local`, máy báo IP `192.168.1.151`.
- Dùng IdentityFile v3 đã cấu hình cho `may-phu-1`, `BatchMode=yes`, `IdentitiesOnly=yes`, `StrictHostKeyChecking=yes`; giữ khóa máy cũ bằng `HostKeyAlias=192.168.1.125`. Không chép private key, thêm ssh-agent hoặc tắt kiểm tra khóa máy. Không sửa SSH config toàn cục.
- Trước cài: không có runtime tại `C:/Users/Admin/AppData/Local/TraoDoi`, không có `.traodoi`, không có tiến trình TraoDoi/Claude trong kiểm tra. Có `.claude/settings.json`; chưa có `.codex/AGENTS.md`.
- Bản đã nghiệm thu mới nhất trong các artifact/nhánh đã kiểm: **2.0.8**, build **6acb1daf76bee08eb182b0b2**; nguồn sản phẩm `90b01059c141428b3b0cedfb756b199cc0386a14`. Nhánh ClaudeTele mới hơn về ngày commit là sản phẩm riêng trên base1.0.15, không thay bộ cài TraoDoi2.0.8.
- Setup SHA-256 đối chiếu tại Máy chính và trước chạy trên Máy phụ 1: `82c062cb9f9c80794e36b6e8b35bed5ab0ffd83a98e76da0b5035f9bba35ab9c`.

## Kết quả cài và xác minh

- Chạy Setup `/S` đúng một lần với cửa sổ ẩn dưới tài khoản Admin; PID11608, **exit0**. Hoàn tất ghi nhận lúc **15:13:52 +07**.
- Runtime cài tại `C:/Users/Admin/AppData/Local/TraoDoi/app`, manifest đúng2.0.8/build6acb1daf76bee08eb182b0b2, **954 file**.
- CLI và GUI launcher đều qua `--exe-verify-runtime` với **exit0** trên máy đích.
- Claude có hook `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `Stop`. Codex có block `TRAODOI_CONNECT_START` và lệnh `--auto-bind` trong `.codex/AGENTS.md`.
- Shortcut Desktop `ClaudeGPT - MÃI LÀ ANH EM.lnk` trỏ đúng `TraoDoi-GUI.exe`, tham số `--home C:\Users\Admin\.traodoi view`.
- Settings Claude gốc được installer sao lưu tại `C:/Users/Admin/.traodoi/backups/install-20261013-151347-377f46/claude-settings.json`; hash khớp snapshot trước cài. Settings cũ không có field/hook ngoài TraoDoi cần giữ; kiểm tra đối chiếu không phát hiện thay đổi ngoài phần tích hợp.
- Không chuyển lịch sử, binding, bot token hoặc dữ liệu từ Máy chính; không tự gắn dự án/phiên và không gửi tin thật.

Biên nhận trên Máy phụ 1: `C:/Users/Admin/Downloads/TraoDoi-2.0.8-20261013/installed.json`. Bản sao tại worktree: `.local-test/may-phu-1-install-20261013/installed.json`, SHA-256 `d594aed39f571c560c5130691c2ebc28ae9b95e3fdf4f1c83a18386c9b49ee05`.

## Dùng trên Máy phụ 1

Mở shortcut **ClaudeGPT - MÃI LÀ ANH EM** trên Desktop, chọn dự án cần dùng. Mở phiên Claude/Codex mới để nạp phần tích hợp; nếu đã có phiên cũ thì mở lại trước khi kết nối. Lần này đã xác minh cài đặt, runtime và tích hợp; chưa mở GUI tương tác hoặc thử hội thoại thật giữa các agent.
