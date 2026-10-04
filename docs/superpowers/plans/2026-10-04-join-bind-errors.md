# Vá join không được báo thành công khi lỗi trạng thái

Base: 312fe7e40d68a6fc8213bbf5839eec835ee5046b, nhánh codex/fix-join-bind-errors.
Quyền chủ: đọc báo cáo ô Chào nhé, đồng kiểm, vá đúng lỗi và build.
Báo cáo: C:/Users/Admin/.codex/visualizations/2026/10/04/01a106e8-418d-7482-9447-f519f81d3449/traodoi-join-bind-investigation-20261004.md.

- [x] Đối chiếu source và binding: PermissionError/OSError/JSON/schema lỗi bị cmd_join nuốt thành 0. Binding live hiện đã ở phiên mới sau thao tác cấp quyền của agent kia. Không có bằng chứng GUI tự giành lại.
- [x] TDD: 6 regression cases, 5 failures đúng lý do return0 trước vá. Điều chỉnh assertion đọc JSON diagnostic thay vì so chuỗi escape và fixture project không mở phải tồn tại. Sau vá 35 tests join/initial/worktree đạt.
- [x] Vá một nhánh except: exit2, stderr structured operation/type/home/path/errno/winerror, không in exception body. Không sửa semantics bind, lock, cursor, frozen commands hoặc hook.
- [x] Cập nhật hướng dẫn installer, thông tin phiên bản 2.0.3 và tài liệu. Không sửa AGENTS/settings live.
- [x] Review độc lập: 6 tests mới đạt; sửa script nghiệm thu đọc metadata EXE trên stderr đúng theo launcher; reviewer kiểm lại và đóng finding. Nhóm kiểm thử có version: 42 tests đạt.
- [x] Full suite 613 tests OK (skipped=1), exit 0. Build pinned toolchain exit 0, 2.0.3 / build 546b6a17fa34ad15938def90.
- [x] EXE thật: khóa ghi file binding trong home tạm, chứng minh bản cũ exit0/bản mới exit2 và không đổi receiver/cursor; bỏ khóa thì chuyển receiver đúng. Không đổi ACL/Defender, không dùng home thật.
- [x] Setup cô lập nâng 2.0.2→2.0.3 và các bước cài mới/cài lại/bảo toàn/hạ bản/phục hồi: PASS. Biên nhận docs/receipts/2026-10-04-join-bind-errors-2.0.3.md. Máy thật vẫn 2.0.2, không dừng phiên Salework.

Giới hạn: sửa báo lỗi không vượt sandbox. Không có yêu cầu thay chính sách last successful bind wins; không thêm owner service/watchdog hoặc tự retry. Báo tách source/test/build/cài; chỉ nghiệm thu điều đã kiểm.
