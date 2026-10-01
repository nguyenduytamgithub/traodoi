# Review và sửa đến khi đạt — ledger triển khai

**Goal:** Không hoàn tất CHỐT trước khi kết quả mới nhất được counterpart kiểm chứng; tự chuyển về sửa nếu còn lỗi trong phạm vi quyết định.
**Architecture:** Mở rộng report/event hiện có bằng decision policy, cycle và verdict. Máy trạng thái thuần từ log; không server/framework/watchdog. Legacy giữ nguyên. GUI CHỐT bật mới, CLI opt-in rõ ràng.
**Tech Stack:** Python/unittest, Tk/Win32, Nuitka/NSIS hiện có.
**Scope/approval:** Spec `docs/superpowers/specs/2026-10-01-iterative-decision-review-design.md` được duyệt bằng yêu cầu sửa trực tiếp mới nhất. Baseline `db9dc13`, installed 1.0.13. Nhánh `codex/iterative-decision-review`. Không thử kênh thật/chiến dịch; join đầu lượt trả rỗng.

## Interface cố định cho core và integration

`traodoi_review.iterative_state(events)` trả `None` nếu latest owner decision không có `review_policy=iterative_v1`/không có assignee hợp lệ. Nếu có trả dict:
- `decision`, `decision_index`, `cycle` (int >=1), `phase` (`execution`, `review`, `needs_user`, `complete`, `cancelled`).
- `assignees` tuple có `claude`/`codex`; `reviewers` tuple: đối tác nếu giao một, cả hai nếu giao both.
- `executions`, `reviews`: dict agent -> report hợp lệ của vòng hiện tại; `feedback`: list review vòng trước cần sửa (dùng cho pha sửa).

Report cycle: `kind=report`, `decision_index`, `cycle`, `report_type=execution|review`, `from`, `status=done|needs_user`; review done thêm `verdict=pass|changes_requested`, review needs_user thêm `verdict=needs_user`. Chỉ xét số int thật (không bool), đúng phase/agent/vòng/quyết định; duplicate không tiến thêm. Đủ executions done -> review. Đủ review pass -> complete. Đủ review, có changes_requested -> cycle+1, execution với feedback; needs_user ở pha hợp lệ -> needs_user. Close hủy dù reopen, quyết định mới vô hiệu hóa vòng cũ. Không report cũ/ngoại lai nào làm tiến trạng thái.

`iterative_pending(events, agent)` -> None hoặc dict cùng các trường trên + `role=execution|review`, khi agent còn thiếu nhiệm vụ ở phase đó. `review_pending` trả None cho policy mới để không lẫn legacy.

## Tasks và bằng chứng

- [ ] **1. Core, TDD (agent độc lập):** chỉ sửa `traodoi_review.py`, thêm `test_iterative_review_state.py`. Test fixture literal: một/both assignee, >3 cycles, done chưa complete, needs_user, cancellation/legacy, sai phase/số/vòng/verdict/duplicate. Run `python -B -m unittest test_iterative_review_state test_review_followup`; ghi RED/GREEN tại `.local-test/iterative-review-014`. Không sửa integration hoặc runtime thật.
- [ ] **2. Protocol/CLI, TDD (root):** `traodoi.py` cmd_decide, cmd_report, actionability/read/generated commands, parser. Thêm `test_iterative_review_commands.py`. CLI flag owner `--review-until-done`; report `--cycle`, review `--verdict`. Validate đúng pending task trước append, frozen round, structured evidence sections. Sinh `TRAODOI_TASK`, cycle-specific files/commands, fresh `TRAODOI_REWORK` chỉ cho execution cycle>1 chưa cấp trên consuming read; không nhận peek/historical grant. Reuse session read guards, thread locks, report receipt.
- [ ] **3. Wake/UI/guidance:** cùng pending state cho bridge `_unread_upto`, GUI phase label/pending close warning và report display. Bật GUI CHỐT mới, không migrate các CHỐT đã tiêu thụ. Sync install Codex/Claude guidance/banner/wake. Cả hai executions done vẫn phải review; ACK/POST không hoàn tất phase.
- [ ] **4. Verification:** focused integration + legacy authority/snapshot/wake, concurrent stale commands, test code paths thật không chỉ chuỗi guidance. Full `python -B -m unittest discover -p 'test_*.py'`; review độc lập phần thay đổi, xử lý phát hiện có test. EXE fixture inherited integration tests với actual generated launchers. Live Desktop chỉ ghi đạt khi có chứng cứ thật, không dùng CLI login thay Desktop.
- [ ] **5. Delivery:** version 1.0.14, docs/notes, commit sạch Co-Authored-By. Build/audit official, Setup disposable, backup + cài máy chủ theo quyền nâng cấp đang có nếu tất cả đạt. Không public/push/network release hoặc DEMO ngoài phạm vi; ghi từng trạng thái nguồn/test/build/cài/live riêng.

## Ví dụ test tích hợp bắt buộc

```python
# Home/project tạm, quyết định do owner operation thật tạo.
cli('decide', thread, '--by', 'user', '--assignee', 'codex',
    '--review-until-done', '--text', 'Sửa fixture, kiểm output đúng.')
execute_generated(join('codex'), 'TRAODOI_REPORT_COMMAND', evidence)
assert workflow()['phase'] == 'review'
execute_generated(join('claude'), 'TRAODOI_REVIEW_CHANGES_COMMAND', findings)
assert workflow()['cycle'] == 2
stale_command_must_fail_without_append()
execute_generated(join('codex'), 'TRAODOI_REPORT_COMMAND', corrected_evidence)
execute_generated(join('claude'), 'TRAODOI_REVIEW_COMMAND', acceptance_evidence)
assert workflow()['phase'] == 'complete'
```

## Tiến độ

2026-10-01: spec đã duyệt; source/installed baseline xác minh. Chưa sửa sản phẩm. Đã thống nhất API để core có thể làm độc lập trong khi root viết tests tích hợp và wiring. Tiếp tục từ ledger và git, không chạy lại các bước hoàn tất nếu không có thay đổi liên quan.
