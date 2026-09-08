# Phạm vi thực hiện đã được giao

Quyết định TraoDoi số 22, ngày 08/09/2026: giao Codex làm theo phương án kết hợp,
kiểm thử kỹ, Claude review lại; giữ đúng spec và kiến trúc đang chạy.

Tài liệu thực hiện: kế hoạch và phản hồi review cùng ngày trong thư mục này.
Hai tài liệu đó giữ nguyên để đối chiếu lịch sử; các điểm dưới đây có hiệu lực
cao hơn mọi dòng khác nhau trong hai bản đó.

- Tên hiển thị: **ClaudeGPT - MÃI LÀ ANH EM**. Giữ định danh kỹ thuật TraoDoi.
- Thêm hướng dẫn sử dụng, giới thiệu NDT và liên hệ đã nêu.
- Dùng thử offline tổng 48 giờ app mở khi máy thức, kể cả để không/thu nhỏ.
  **Máy ngủ/hibernate không tính** theo lời chủ dự án lúc 08:09:29.
  Adapter dự kiến dùng QueryUnbiasedInterruptTime, đơn vị 100 ns đổi sang ms;
  không dùng GetTickCount64 làm lượng thời gian tính tiền/dùng thử.
- Nhiều cửa sổ/tài khoản tính hợp thời gian, không nhân lên.
- State chung ngoài app, mirror HKCU chỉ để đối chiếu/phục hồi. Không phân nhánh
  bộ đếm riêng khi không ghi được ProgramData. ACL chỉ ở thư mục dữ liệu sản phẩm.
- Key offline Ed25519 cấp tay. Bản crypto thử đầu tiên 49.0.0, pin sau build đạt.
- Không server, không mua gì, không sửa campaign, không cài đè app đang trao đổi.
- Hết hạn chặn việc mới, giữ đọc lịch sử/nhập key/báo cáo được giao từ trước.

## Các bước và điều kiện kiểm chứng

- [x] Worktree riêng, CodeGraph và baseline test trước thay đổi.
- [x] A1: tài khoản thường A/B đọc, ghi, replace, khóa và DPAPI giải mã chéo;
  A đọc lại cập nhật của B. SID phải khác thật, không dùng giả lập để báo đạt.
- [x] A1: nhận diện phiên còn mở xuyên tài khoản, không cộng trùng hoặc nhận nhầm
  access denied/mất nhịp tạm thời là bằng chứng tiến trình đã chết.
  Đề xuất heartbeat của review phải được kiểm chứng trong trường hợp trễ nhịp,
  sleep/resume và đóng/crash; không coi TTL tự nó là bằng chứng OS đã kết thúc.
  Đã kiểm A/B thật: Windows từ chối query tiến trình chéo tài khoản; lifetime
  file lock nhận đúng cửa sổ còn mở, tổng 34.589 ms đúng một lần và crash giữ
  checkpoint 6.078 ms, không cộng khoảng đã đóng. Phép ngủ thật loại 63.460,2264 ms
  khỏi bộ đếm, union đúng 12.525 ms; xem báo cáo ngủ để phân biệt kết quả trực tiếp
  với lỗi thời lượng của runner. Reboot thật giữ 6.064 ms, chỉ cộng lần mở mới
  3.210 ms thành 9.274 ms. Bản sản phẩm vẫn cần nghiệm thu riêng ở F.
- [x] A2: EXE crypto độc lập chấp nhận chữ ký đúng, từ chối payload/chữ ký sai.
- [ ] B: adapter định danh, sổ bền vững và các đường ghi/đọc lỗi.
- [ ] C: tích hợp giờ mở app, sleep không tính, hợp thời gian nhiều cửa sổ.
- [ ] D: kiểm quyền GUI/CLI, drain báo cáo đúng phạm vi, key ký hợp lệ/sai/hết hạn.
- [ ] E: đổi tên hiển thị, hướng dẫn/NDT, metadata/shortcut; giữ hook và manifest.
- [ ] F: toàn bộ test, build CLI/GUI/Setup, verifier, nghiệm thu cài lại,
  kiểm gói không chứa khóa riêng/dữ liệu cá nhân, Claude review kết quả thực tế.

A1/A2 là điều kiện đi trước phần triển khai đầy đủ. Nếu thiếu môi trường hoặc
phép thử không đạt, hoàn tất bằng chứng có thể thu được và báo đúng phần bị chặn;
không tự thu hẹp yêu cầu nhiều tài khoản hoặc tuyên bố đạt bằng mock.

Baseline: worktree bắt đầu ở 7aeb1d8 (chỉ thêm ignore worktree lên source 629a34e).
`python -X utf8 -m unittest discover -p "test_*.py"`: 251 tests, 69.083s, OK.
TRAODOI_HOME của phép thử được tách sang `.local-test/baseline-home`.

Sau review và sửa hai lỗi probe A1: toàn bộ suite274tests,80.180s,OK; log
`.local-test/preflight-reviewed-tests.log`. A2 và harness A1 đã qua review spec và chất lượng độc lập
trong Codex. Đây chưa phải review thực thi của Claude hoặc nghiệm thu sản phẩm.

Sau probe liveness v2 và phép thử A/B trên máy chính: toàn bộ suite 295 tests,
95.954s, OK; log `.local-test/preflight-main-proof-tests.log`, SHA-256
`cda367a9a10ab3b552ecc35531a651ded6b5936cfb502ee3f0ead1c9939646b4`.
Nguồn probe v2 đã được review lại sau khi sửa lỗi đọc file ngoài khóa chung.
Sau đó chủ máy đã cho phép ngủ/khởi động lại vì máy trống. Các phép đo thực tế
đã hoàn tất như trên; hồ sơ tài khoản thử đang được dọn theo đúng trạng thái
Windows, không ép xóa hồ sơ đang nạp. Không thay chính sách nguồn điện.
