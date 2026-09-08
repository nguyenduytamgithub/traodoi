# Kết quả bước A — 08/09/2026

**A2 đạt. A1 còn thiếu môi trường chạy chéo tài khoản và các ca phiên/sleep.**
Chưa qua điều kiện để triển khai B–F; chưa có bản app mới để phát hành.

## Bằng chứng đã có

- Baseline251tests,69.083s,OK. Sau review/sửa probe274tests,80.180s,OK.
- Crypto source7testsOK; EXE độc lập chạy8ca đúng/sai và ca bỏ `_rust.pyd`.
  Hai vector RFC hợp lệ được nhận; payload/chữ ký/key sai bị từ chối.
  Bỏ dependency gây ImportError, không dùng nhầm thư viện Python của máy build.
- Probe Windows16testsOK: DPAPI ở hai tiến trình cùng tài khoản, ghi/replace,
  khóa liên tiến trình, các trạng thái lỗi, clock khi thức và từ chối giả vai B.
- Đã đóng gói A1 thành ZIP gồm runtime standalone, không cần Python trên máy thử.
  Chạy từ ZIP giải nén, PATH chỉ System32: help/init đạt, B cùng SID bị từ chối
  exit2 và state giữ nguyên; init vào thư mục không thuộc probe bị từ chối.
- Review spec và chất lượng A2/A1 harness đã duyệt. Review A1 bắt hai lỗi đã có
  test tái hiện và đã sửa: không nuốt lỗi đọc control thành PASS, không đo clock
  sau khi đã ghi trạng thái. Gói trước hai sửa đổi đã bị loại khỏi bản bàn giao.

Gói A1 sau review: `.local-test/windows-state/WindowsStateProbe.zip` (8.850.674bytes).
SHA256: `4d9ea52bc5415dccee230703248967aed3a273b1a70b0fa6b8344353a8438edd`.
Thao tác và giới hạn: [hướng dẫn A1](2026-09-08-windows-state-probe.md).
Lệnh build/kiểm gói: [bằng chứng A2](2026-09-08-crypto-probe.md) và
[bằng chứng gói A1](2026-09-08-windows-state-exe.md).

## Điểm cần môi trường thử

Phiên hiện tại không elevated; không có Windows Sandbox executable hay VM/A-B
được cung cấp cho nhiệm vụ. Chủ dự án đã được hỏi về máy/VM Windows thử có hai
tài khoản thường; không xin/đọc mật khẩu và không tạo tài khoản trên máy đang dùng.

Cần chạy A → B → A → B theo hướng dẫn, kiểm khóa chéo tài khoản và DPAPI thật.
Sau đó mới có nền để kiểm phiên còn mở, hợp thời gian, trễ heartbeat, crash và
sleep/resume. Mock/SID giả hay hai tiến trình cùng tài khoản không thay ca này.

Theo quyết định mới: máy ngủ không tính. Phần thử đã dùng
QueryUnbiasedInterruptTime; chưa tự đưa máy đang dùng ngủ để tạo số liệu.

## Phạm vi bảo toàn

Thay đổi chỉ ở worktree `codex/claudegpt-offline-trial`: tài liệu, test, probe và
ignore output cục bộ. Runtime/installer/GUI/bridge sản phẩm chưa bị sửa; chưa cài
đè app đang trao đổi. Repo gốc chỉ có commit thêm ignore `.worktrees/`.

Runtime đang dùng vẫn được nhận diện bằng manifest build
`e5ba469cce9222a38969fa64`; probe không có bước install vào runtime này.
Không gọi kết quả review nội bộ Codex là review của Claude. Chưa gửi báo cáo
hoàn tất toàn bộ quyết định hoặc tạo bộ cài khách có tính năng license.
