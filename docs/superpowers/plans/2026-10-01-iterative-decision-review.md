# Review và sửa đến khi đạt — ledger triển khai

**Goal:** Không hoàn tất CHỐT trước khi kết quả mới nhất được counterpart kiểm chứng; tự chuyển về sửa nếu còn lỗi trong phạm vi quyết định.
**Architecture:** Mở rộng report/event hiện có bằng decision policy, cycle và verdict. Máy trạng thái thuần từ log; không server/framework/watchdog. Legacy giữ nguyên. GUI CHỐT bật mới, CLI opt-in rõ ràng.
**Tech Stack:** Python/unittest, Tk/Win32, Nuitka/NSIS hiện có.
**Scope/approval:** Spec `docs/superpowers/specs/2026-10-01-iterative-decision-review-design.md` được duyệt bằng yêu cầu sửa trực tiếp mới nhất. Chủ xác nhận thêm: sau khi viết kế hoạch, tự rà rồi triển khai/build mới, chủ chỉ sử dụng. Bao gồm cài trên máy này khi gate đạt, theo quyền nâng cấp đã có. Baseline `db9dc13`, installed 1.0.13. Nhánh `codex/iterative-decision-review`. Không thử kênh thật/chiến dịch; các join bắt buộc đầu lượt đều trả rỗng.

## Interface cố định cho core và integration

`traodoi_review.iterative_state(events)` trả `None` nếu latest owner decision không có `review_policy=iterative_v1`/không có assignee hợp lệ. Nếu có trả dict:
- `decision`, `decision_index`, `cycle` (int >=1), `phase` (`execution`, `review`, `needs_user`, `complete`, `cancelled`).
- `assignees` tuple có `claude`/`codex`; `reviewers` tuple: đối tác nếu giao một, cả hai nếu giao both.
- `executions`, `reviews`: dict agent -> report hợp lệ của vòng hiện tại; `feedback`: list review vòng trước cần sửa (dùng cho pha sửa).
- `trigger`: tham chiếu event trong input đã mở pha hiện hành (decision ban đầu, execution cuối mở review, review cuối mở vòng sửa); dùng chính event revision để đánh thức, không tạo tin rỗng giả để gọi agent.

Report cycle: `kind=report`, `decision_index`, `cycle`, `report_type=execution|review`, `from`, `status=done|needs_user`; review done thêm `verdict=pass|changes_requested`, review needs_user thêm `verdict=needs_user`. Chỉ xét số int thật (không bool), đúng phase/agent/vòng/quyết định; duplicate không tiến thêm. Đủ executions done -> review. Đủ review pass -> complete. Đủ review, có changes_requested -> cycle+1, execution với feedback; needs_user ở pha hợp lệ -> needs_user. Close hủy dù reopen, quyết định mới vô hiệu hóa vòng cũ. Không report cũ/ngoại lai nào làm tiến trạng thái.

`iterative_pending(events, agent)` -> None hoặc dict cùng các trường trên + `role=execution|review`, khi agent còn thiếu nhiệm vụ ở phase đó. `review_pending` trả None cho policy mới để không lẫn legacy.

## Tasks và bằng chứng

- [x] **1. Core, TDD (agent độc lập):** chỉ sửa `traodoi_review.py`, thêm `test_iterative_review_state.py`. Test fixture literal: một/both assignee, >3 cycles, done chưa complete, needs_user, cancellation/legacy, sai phase/số/vòng/verdict/duplicate. Run `python -B -m unittest test_iterative_review_state test_review_followup`; ghi RED/GREEN tại `.local-test/iterative-review-014`. Không sửa integration hoặc runtime thật.
- [x] **2. Protocol/CLI, TDD (root):** `traodoi.py` cmd_decide, cmd_report, actionability/read/generated commands, parser. Thêm `test_iterative_review_commands.py`. CLI flag owner `--review-until-done`; report `--cycle`, review `--verdict`. Validate đúng pending task trước append, frozen round, structured evidence sections. Sinh `TRAODOI_TASK`, cycle-specific files/commands, fresh `TRAODOI_REWORK` chỉ cho execution cycle>1 chưa cấp trên consuming read; không nhận peek/historical grant. Reuse session read guards, thread locks, report receipt.
- [x] **3. Wake/UI/guidance:** cùng pending state cho bridge `_unread_upto`, GUI phase label/pending close warning và report display. Bật GUI CHỐT mới, không migrate các CHỐT đã tiêu thụ. Sync install Codex/Claude guidance/banner/wake. Cả hai executions done vẫn phải review; ACK/POST không hoàn tất phase.
- [x] **4. Verification:** focused integration + legacy authority/snapshot/wake, concurrent stale commands, test code paths thật không chỉ chuỗi guidance. Full `python -B -m unittest discover -p 'test_*.py'`; review độc lập phần thay đổi, xử lý phát hiện có test. EXE fixture inherited integration tests với actual generated launchers. Live Desktop chỉ ghi đạt khi có chứng cứ thật, không dùng CLI login thay Desktop.
- [x] **5. Delivery:** version 1.0.14, docs/notes, commit sạch Co-Authored-By. Build/audit official, Setup disposable, backup + cài máy chủ theo quyền nâng cấp đang có nếu tất cả đạt. Không public/push/network release hoặc DEMO ngoài phạm vi; ghi từng trạng thái nguồn/test/build/cài/live riêng.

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

2026-10-01: spec và triển khai/build/cài đã duyệt; source/installed baseline xác minh. Chưa sửa sản phẩm. Kế hoạch được hoàn thiện dưới đây trước khi triển khai. API cố định cho core độc lập và integration. Tiếp tục từ ledger và git, không chạy lại các bước hoàn tất nếu không có thay đổi liên quan.

## A. Tiêu chí thành công, không nhầm báo cáo với nghiệm thu

| Tình huống | Trạng thái phải có | Không được làm |
|---|---|---|
| Một executor gửi done | Chờ counterpart review | Hiện task hoàn tất chung |
| Giao both, chỉ một bên done | Chờ bên còn lại làm xong | Bỏ qua phần bên còn lại hoặc review bản đang bị sửa |
| Giao both, cả hai done | Cả hai review chéo kết quả tổng hợp | Coi hai execution reports là hai review |
| Review cần sửa | Nêu lỗi/bằng chứng, chuyển vòng sửa cho người có quyền | Reviewer tự mở rộng phạm vi/sửa thay khi không được giao |
| Người thực hiện bác góp ý | Phản biện bằng kiểm chứng, nộp kết quả/bằng chứng để review lại | Im lặng, làm theo góp ý sai hoặc ép đối tác đồng ý |
| Đạt ở vòng cũ, vòng mới đã sửa | Review lại vòng hiện hành | Mang pass cũ sang nghiệm thu bản mới |
| Agent dừng giữa chừng/không kết nối | Giữ rõ còn nợ ai, chưa hoàn tất | Đánh dấu đạt vì timeout/ACK/đã đọc |
| Tất cả execution và review của vòng hiện tại hợp lệ/đạt | HOÀN TẤT — ĐÃ REVIEW | Tự đóng việc của chủ |

Không có trần vòng cứng 3/21. Không thêm retry tự động cho thao tác gửi/ghi chưa rõ kết quả. Agent phải tiếp tục phần được giao khi còn khả năng xử lý; không dùng needs_user để né một lỗi/test thất bại mà chính nó có thể điều tra/sửa trong phạm vi CHỐT.

## B. Phân công và chống làm thừa

- Giao Codex: Codex chịu trách nhiệm triển khai và sửa, Claude review. Giao Claude thì đảo vai.
- Giao both: mỗi người chịu trách nhiệm phần đã được CHỐT; chỉ bước sang review khi cả hai sẵn sàng, sau đó cả hai kiểm kết quả tổng hợp và phần đối tác. Nếu một review yêu cầu sửa, chờ nốt review còn lại để tập hợp phát hiện, rồi mở vòng mới.
- Chỉ sửa phát hiện có căn cứ trong phạm vi/tiêu chí CHỐT. Ưu tiên sửa hiện có, không thêm framework, tái cấu trúc rộng, nâng dependency hoặc test ngoài phạm vi chỉ vì reviewer đề nghị.
- Nếu không cần thay đổi phần đã đạt, bên đó kiểm lại tương thích với kết quả chung và báo không cần sửa, không tạo commit/test thừa cho đủ lượt.
- Không sửa sản phẩm khi đang ở pha review. Report thực hiện gắn rõ commit/build/file hoặc artifact đã kiểm; reviewer tự đọc/kiểm đối chiếu đúng kết quả đó. Nếu phát hiện kết quả đã đổi trong lúc review thì không pass bản cũ.
- Ứng dụng kiểm trình tự và danh tính vòng; không tự đọc mọi dự án để chứng minh ngữ nghĩa công việc. Hai lời đồng ý, đoạn văn đủ mục hoặc test fixture của bridge không phải bằng chứng mọi nhiệm vụ ngoài đời đều đúng.

## C. Quy tắc chuyển pha đầy đủ

1. Owner CHỐT mới có assignee hợp lệ và bật policy → execution cycle 1. `assignee=none` không mở workflow.
2. Executor done hợp lệ → lưu một kết quả vòng hiện tại. Chưa đủ các executor thì vẫn execution. Đủ → review, reviewer lấy toàn bộ kết quả vòng hiện tại.
3. Review done + verdict pass/changes_requested → lưu đúng một kết quả của reviewer trong vòng đó. Chưa đủ reviewer → giữ review, không kết thúc sớm theo báo cáo đến trước.
4. Đủ reviewer: toàn pass → complete; có changes_requested → execution cycle+1 với các review cần sửa làm feedback. Báo cáo/pass vòng cũ giữ trong log, không được tái sử dụng làm kết quả vòng mới.
5. needs_user hợp lệ ở pha thực hiện hoặc review → needs_user, giữ rõ ai thiếu gì. Chỉ dùng khi thật sự cần quyết định/quyền/dữ liệu bên ngoài hoặc bất đồng cần chủ phân xử sau kiểm chứng. Không tự resume từ Chat, ACK hoặc một report cũ; chủ CHỐT mới sau khi gỡ vướng.
6. Đóng thread → cancelled, kể cả mở lại. CHỐT mới thay thế workflow cũ. Lệnh report cũ ở chế độ mới không được append sau đóng/thay quyết định. Legacy giữ khả năng report một chiều theo quy tắc cũ.
7. Duplicate/sai phase/sai agent/sai cycle/sai status-verdict không được chuyển trạng thái. Validate trong thread lock trước append; không dựa vào GUI giấu nút.

## D. Protocol cụ thể và quyền

### CLI và event

```text
decide <thread> --by user --assignee codex|claude|both --review-until-done --file <body>
report <thread> --from <agent> --decision-index <frozen> --cycle <frozen> --status done|needs_user --file <body>
report <thread> --from <agent> --decision-index <frozen> --cycle <frozen> --review --status done --verdict pass|changes_requested --file <body>
report <thread> --from <agent> --decision-index <frozen> --cycle <frozen> --review --status needs_user --verdict needs_user --file <body>
```

GUI tự bật policy khi CHỐT giao việc. CLI cũ không có cờ giữ mode một lượt để tránh đổi quyền của tích hợp cũ. Không dùng `--cycle` để nâng cấp ngầm một quyết định legacy. Body hoặc trích dẫn `review_policy=...` không tạo quyền.

Mỗi report mới phải có ba mục cấp cao không rỗng:

```text
KẾT QUẢ: Đã làm/đã review gì, đối chiếu tiêu chí nào; nếu phản biện thì nêu điểm sai của nhận xét.
BẰNG CHỨNG: File/artifact/commit và thao tác kiểm đã thực hiện, kết quả thật; nêu rõ chưa kiểm phần nào.
CÒN VƯỚNG: Từng lỗi/tiêu chí chưa đạt hoặc Không còn trong phạm vi đã kiểm; needs_user phải nêu đúng việc chủ cần làm.
```

Validator không chấp nhận mục chỉ trong quote/fence, mục trùng hoặc trống. Verdict lấy từ cờ có cấu trúc của generated command, không từ câu trong body. Không chấp nhận pass nếu status needs_user. Không áp định dạng mới lên report lịch sử.

### Generated metadata và file

- `TRAODOI_TASK=<thread>:<decision>:<cycle>:<role>` và `TRAODOI_CYCLE=<cycle>`: mô tả nhiệm vụ đang còn nợ, không tự là quyền sửa.
- Execution: `TRAODOI_REPORT_FILE/COMMAND`, `TRAODOI_REPORT_NEEDS_USER_FILE/COMMAND` có decision+cycle đóng băng.
- Review: `TRAODOI_REVIEW_FILE/COMMAND` là pass; `TRAODOI_REVIEW_CHANGES_FILE/COMMAND` là cần sửa; `TRAODOI_REVIEW_NEEDS_USER_FILE/COMMAND` là blocker của chủ.
- Tên file dùng `_body_file` với identity chứa cycle, role, verdict để không ghi đè nháp giữa các vòng. File chỉ được chỉ đường dẫn khi read; không tự tạo/ghi đè body.
- Receipt `TRAODOI_REPORT_SAVED` thêm cycle và verdict trong mode mới, giữ receipt legacy. Chỉ báo gửi thành công khi exit 0 + thread/sender/decision/cycle/loại/kết quả khớp.
- Pha sửa cycle>1 có `TRAODOI_REWORK=<thread>:<decision>:<cycle>` do bridge sinh từ owner policy và review hợp lệ. Kèm nội dung CHỐT gốc và feedback đúng vòng. Quyền chỉ dành cho assignee gốc, chỉ sửa để đáp ứng CHỐT.
- Chỉ phát grant sửa mới trên consuming read/join/next khi sự kiện chuyển vòng mới chưa được tiêu thụ. Ghi watermark vòng vào cursor sau khi xuất đầy đủ thành công. Peek/advisory/quote/show/bind lịch sử không phát lại grant. Đọc lại có thể cung cấp file/command để hoàn tất nhiệm vụ đang làm, không tái cấp quyền đã tiêu thụ hoặc tự làm lại một thao tác chưa rõ kết quả.
- Review chỉ cấp kiểm tra và báo kết quả. Report không tự đổi assignee, phạm vi hoặc cho phép deploy/ghi dữ liệu khác. Đồng thuận Chat và ACK không hoàn tất execution/review.

## E. Triển khai theo file, thứ tự TDD

### E1. Core thuần, không đụng transport

**Files:** `traodoi_review.py`, mới `test_iterative_review_state.py`.

Viết fixture literal cho state machine theo Interface ở đầu plan. RED trước khi có hàm, rồi triển khai `iterative_state` và `iterative_pending`. Test từng chuyển pha, both, >=4 vòng, needs_user, close/reopen/new decision, duplicate/out-of-order, số bool/âm, report legacy. `review_pending` chỉ tách policy mới; không đổi legacy.

```python
# Fixture có 1 owner decision (index 1), cycle 1, giao codex.
decision = {'kind': 'decision', 'from': 'user', 'assignee': 'codex',
            'review_policy': 'iterative_v1', 'text': 'Sửa đúng phạm vi fixture'}
done = {'kind': 'report', 'from': 'codex', 'decision_index': 1,
        'cycle': 1, 'report_type': 'execution', 'status': 'done'}
review = {'kind': 'report', 'from': 'claude', 'decision_index': 1,
          'cycle': 1, 'report_type': 'review', 'status': 'done',
          'verdict': 'changes_requested'}
assert iterative_state([decision, done])['phase'] == 'review'
state = iterative_state([decision, done, review])
assert (state['cycle'], state['phase']) == (2, 'execution')
assert iterative_pending([decision, done, review], 'claude') is None
assert iterative_pending([decision, done, review], 'codex')['role'] == 'execution'
```

Run `python -B -m unittest test_iterative_review_state test_review_followup`; lưu RED/GREEN. Core agent chỉ sửa hai file trên để root có thể làm integration độc lập.

### E2. Command validation và receipts

**Files:** `traodoi.py` (`build_parser`, `cmd_decide`, `cmd_report`), mới `test_iterative_review_commands.py`.

Test bằng CLI thật/home tạm trước sửa. Thêm owner policy và cờ report. Với iterative decision, bắt buộc cycle, đúng latest active task; kiểm body/status/verdict rồi append một lần dưới lock. Với legacy cấm tham số cycle/verdict không tương thích, giữ report-after-close hiện có. Khi hai tiến trình cùng gửi một report, chỉ một receipt được lưu.

Test fixture kế thừa `test_reply_attribution.TraoDoiCliTestCase` (home tạm, `new_thread`, `run_cli`, `join`, `events`). Index decision là 2 vì fixture có sẵn owner message đầu. Dùng report body literal ba mục, không tính giá trị mong đợi từ production helper.

```python
thread = self.new_thread('review-cycle')
self.run_cli('decide', thread, '--by', 'user', '--assignee', 'codex',
             '--review-until-done', '--text', 'Sửa lỗi fixture và chứng minh kết quả.')
self.run_cli('report', thread, '--from', 'codex', '--decision-index', '2',
             '--cycle', '1', '--status', 'done', '--text', self.evidence_body)
self.run_cli('report', thread, '--from', 'claude', '--decision-index', '2',
             '--cycle', '1', '--review', '--status', 'done',
             '--verdict', 'changes_requested', '--text', self.findings_body)
before = self.events(thread)
self.run_cli('report', thread, '--from', 'codex', '--decision-index', '2',
             '--cycle', '1', '--status', 'done', '--text', self.evidence_body, success=False)
self.assertEqual(before, self.events(thread))
```

Run core + `test_iterative_review_commands test_trusted_decisions test_reply_attribution`. Commit chỉ khi log chứng minh RED đúng nguyên nhân và GREEN, không thay tests legacy để che regression.

### E3. Read/actionable/wake, không bỏ nhiệm vụ sau khi đọc

**Files:** `traodoi.py` (`actionable_for`, `_assigned_report_command`, `_render_read`), `traodoi_bridge.py` (`_unread_upto`, wake guidance), tests integration/bridge.

Thêm `_iterative_task_output` hoặc helper nhỏ tương đương để một nơi sinh metadata/files/commands cho pending task. Tránh legacy và iterative cùng phát hai bộ lệnh cho một quyết định. Initial `TRAODOI_DECISION` vẫn chỉ fresh consuming owner decision; repair dùng grant riêng theo mục D. Output failure không tiêu thụ cursor/grant.

Bridge dùng `iterative_pending(...).trigger` trong snapshot để chọn đúng report/message revision cần đánh thức. Mỗi chuyển execution→review/review→repair tạo nhiệm vụ cho đúng agent; không tự đánh thức do report của mình nếu không có nhiệm vụ mới. Giao both có thể tạo review cho người vừa báo execution cuối; đó là nhiệm vụ mới hợp lệ, phải phân biệt với vòng lặp self-report legacy.

Tests thực thi nguyên generated PowerShell command và ghi body UTF-8 vào file metadata, không decode/viết lại flags. Cover fresh vs peek/advisory/wrong session/bind-history; snapshot tin owner đến giữa lượt; repeated join không tạo bản ghi; repeated wake không tạo execution/report trùng; Stop hook process sau report mới; đọc cursor không xóa pending task; ACK/POST không nghiệm thu.

Không thêm timer luôn chạy hoặc tự retry queue/send thất bại không rõ kết quả. Nếu agent không hoạt động, giữ pending và hiện bên đang thiếu; không gọi đó là xong. Khi có kết quả hợp lệ mới thì dùng wake hiện có tiếp tục.

### E4. GUI và hướng dẫn agent

**Files:** `traodoi.py` (`do_decide`, `work_item_mark`, `pending_report_agents`, report/header display, `context_banner`), `install.py::_codex_block_command`, `traodoi_bridge.py` wake text, `docs/TRAODOI.md`, `docs/HUONG-DAN.md`.

GUI CHỐT giao việc bật chế độ mới tự động, không bắt chủ gõ flag. Các nhãn: ĐANG LÀM/ĐANG SỬA — VÒNG N; CHỜ REVIEW — tên agent; CẦN CHỦ DỰ ÁN; HOÀN TẤT — ĐÃ REVIEW; ĐÃ DỪNG. Giữ nguyên lịch sử và nút chủ ĐÓNG/CHỐT. Hộp cảnh báo đóng/thay việc phải tính cả review còn nợ, không chỉ execution done. Show/list thống nhất state, không hiện HOÀN TẤT vì latest execution report có status done.

Hướng dẫn Codex qua installer và Claude qua hook/join/banner cùng yêu cầu: kiểm độc lập, không tin lời done, kiểm đúng artifact/tiêu chí, sửa/rebut có bằng chứng trong phạm vi, không đồng ý cho xong, không hỏi chủ khi có thể tự xử lý. Phân biệt legacy one-shot với iterative mode, quyền sửa riêng và immutable cycle. Không sửa hậu tố tùy chỉnh của chủ để làm policy; policy nằm trong bridge.

Test gọi handler GUI trong fixture và kiểm event policy, label/state và close warning qua hành vi. Không xem assertion chứa câu hướng dẫn là bằng chứng AI đã tuân thủ.

### E5. Nghiệm thu nguồn và độc lập

Run focused theo Task 4 ở đầu plan, sau đó chuẩn repo `python -B -m unittest discover -p 'test_*.py'`. Ghi command, exit, counts và log; giữ log lỗi, sửa đúng nguyên nhân rồi chỉ chạy lại phần cần thiết hoặc full khi code nền thay đổi.

Review độc lập tập trung: có đường thoát giả complete; thiếu counterpart review khi both; grant từ dữ liệu không tin cậy; stale/concurrent command; cần sửa nhưng không wake; report đã đọc làm mất pending; legacy/history bị làm lại; close/reopen và scope. Không mở chiến dịch thử hoặc audit ngoài thay đổi.

### E6. Bằng chứng AI/EXE và triển khai 1.0.14

1. Thêm `accept_iterative_review_exe.py`, kế thừa regression integration, đổi launcher sang EXE đã verify. Test owner→execution→changes→repair→pass, both, duplicate/stale và receipt thực, không chỉ gọi hàm source.
2. Fixture hành vi agent dùng một dự án thử riêng với yêu cầu/tiêu chí nhỏ và lỗi đã biết, không chứa dữ liệu thật. Một candidate thử chưa đạt được đưa review có chủ đích; cần thấy đối tác thực sự đọc file/chạy kiểm, nêu đúng lỗi, người thực hiện sửa và reviewer kiểm lại artifact mới. Thu transcript, report receipt, artifact trước/sau và kết quả kiểm. Không tự tạo “hai bên đã đồng ý” bằng hai lệnh report rồi gọi đó là AI acceptance.
3. Dùng phiên Desktop thật phù hợp nếu có quyền/công cụ hỗ trợ. Không ép đăng nhập Claude CLI hoặc dùng CLI thay bằng chứng Desktop. Nếu không có đường chạy Desktop, ghi rõ gate đó chưa đạt; tiếp tục kiểm nguồn/EXE, không tuyên bố đã xác minh toàn bộ hành vi AI.
4. Tăng VERSION/notes/test identity và hướng dẫn sang 1.0.14 trước build; commit sạch có Co-Authored-By. Giữ baseline1.0.13 bất biến.
5. Reuse pipeline `.local-test/unlimited-013` đã kiểm, tạo helpers `.local-test/iterative-review-014`; sửa đúng version/gate mới, không chạy installer trong lúc chuẩn bị helpers. Build Git archive bất biến trên D bằng toolchain hiện có; kiểm source/snapshot/hash/manifest/compiler/privacy/version.
6. Nghiệm thu EXE mới và các regression join/shell/Discussion/wake/REPORT/review legacy. Setup thật trong hồ sơ tạm: mới, nâng1.0.13→1.0.14, cài lại, từ chối hạ. Kiểm dữ liệu/config khác/shortcut được giữ.
7. Khi gates phần mềm đạt và không có blocker đã xác nhận, backup runtime/dữ liệu/config thật rồi cài chính Setup đã kiểm lên máy chủ, theo quyền trực tiếp. Đóng riêng GUI khi cần; không kill agent hoặc thử gửi vào nghiệp vụ thật. Mở lại đúng project/channel, chờ đủ heartbeat+channel (tránh lỗi helper1.0.13 bắt trạng thái khởi động quá sớm).
8. Kiểm runtime path/PID/title/version/build/hash, toàn bộ file manifest, lịch sử trước cài còn nguyên, managed merge đúng; chạy acceptance trên EXE đã cài với home tạm. Update local current/versions giữ các bản cũ trong kho phục hồi. Không public source/official hoặc cập nhật DEMO/network release ngoài phạm vi.
9. Nếu Setup/GUI gate không đạt: giữ receipts, không cài lại mù; phục hồi runtime trước nếu cần và không chép đè lịch sử mới. Báo chính xác phần hoàn tất/chưa kiểm. Bàn giao một bản đang dùng rõ version, source commit, test/build/install/live evidence và backup.

## F. Rà kế hoạch trước khi code

- [x] Đúng ý chủ: làm xong phải được đối tác review; cần sửa phải quay lại; chỉ nghiệm thu kết quả hiện hành khi đủ hai phía.
- [x] Both không mất review vì đã có execution report; có hàng rào chờ hết execution trước review.
- [x] Không tăng trần vòng, không thay bằng hậu tố, không framework/server/watchdog.
- [x] Scope/quyền sửa/blocked/cancel/legacy/không tự replay đã xác định.
- [x] Files/interfaces, TDD, wake receipts, UI, source/EXE/AI acceptance và rollback có bước cụ thể.
- [x] Không cam kết hai AI đồng thuận đồng nghĩa hết mọi lỗi; không ghi nhận đạt nếu thiếu kiểm chứng đã quy định.
- [x] Core/integration/verification/build/install có log đạt; giới hạn Desktop AI ghi riêng, không coi fixture là bằng chứng hành vi AI thực tế.

## Bằng chứng triển khai nguồn — 2026-10-01

- Core TDD: `core-red.txt` tái hiện thiếu state API; `core-green.txt`: 24 tests OK, 9.567s (state + legacy review).
- CLI TDD: `commands-red.txt` 7 tests/8 failures đúng do thiếu `--review-until-done`; `commands-stage2-red.txt` tái hiện thiếu frozen cycle/review commands và mất pending wake.
- GUI TDD: `gui-red.txt` thiếu policy; `attention-red.txt` tái hiện thiếu nhãn execution; đã sửa đúng nhánh hiển thị.
- Integration lần đầu: 89 tests, 1 lỗi trong harness dùng `TRAODOI_POST_FILE` thay `TRAODOI_REPLY_FILE`; sửa harness theo metadata thật. `commands-green.txt`: 13 tests OK, 56.533s.
- `hook-release.txt`: 9 tests OK, 9.444s, gồm Stop-hook subprocess thật với pending review/repair sau consuming read, CHỐT khi awaiting_decision và version.
- Review độc lập đọc diff/core/commands/wake/UI; phát hiện CHỐT iterative trên việc closed bị nhận rồi cancelled. `closed-red.txt` tái hiện; sửa từ chối trước append, hướng dẫn mở lại; `closed-green.txt` 1 test OK, 1.691s. Reviewer đã kiểm lại fix, không còn phát hiện có thể hành động trong phạm vi đã đọc.
- Full source suite đang chạy tại `full-source.txt`. Chưa build/cài 1.0.14 ở thời điểm ghi mục này. Các log trên nằm trong `.local-test/iterative-review-014`.
- Giới hạn: các report fixture/launcher và hook process chứng minh protocol, không chứng minh hai Desktop AI đã tự điều tra và hoàn tất vòng trong thực tế. Không dùng Claude CLI login thay Desktop, không gửi vào kênh/chiến dịch thật.
- Full source lần 1: 464 tests, 427.334s, 5 failures thuộc 3 test methods kiểm câu hướng dẫn cũ (không có failure hành vi). Chỉ sửa assertions để yêu cầu đúng legacy + fresh scoped REWORK và both-cycle; không sửa mã sản phẩm. `contract-green.txt`: 7 tests OK, 0.108s. Đang chạy lại chuẩn repo vào `full-source-green.txt`.
- Full source lần cuối: `python -B -m unittest discover -p 'test_*.py'`, **464 tests OK, 406.653s, exit 0**, log `full-source-green.txt`. Đủ gate nguồn/review; tiếp theo commit sạch, build EXE, thử Setup, backup/cài theo E6. Chưa có bằng chứng Desktop AI.
- Bàn giao phần mềm: commit nguồn `90e58c9a45286ae330925ff3fde5e88bdf6d403e`; build 1.0.14 `bd27422bed473e62179677ec`, 246.87s. Audit 953 files/PE/version/privacy đạt. Tám nhóm EXE đạt; 5 tình huống Setup đúng kỳ vọng. Backup `D:/TraoDoi-PhatHanh/rollback/1.0.13-before-1.0.14-20261001-135147` rồi cài/mở lại PID 9500 đúng salework-auto/kênh cũ. 11 history files và 4 protected files giữ nguyên, managed merge/shortcut đúng. EXE đã cài chạy 13 iterative tests OK, 27.203s. Local current/versions cập nhật; không push/public/DEMO.
- Bằng chứng và giới hạn đầy đủ ở `docs/releases/1.0.14.md`. Chưa xác minh vòng tự điều tra/phản biện/sửa trên hai Desktop thật; công cụ native Desktop không có trong phiên này. Không đòi Claude CLI login hoặc gửi giả vào kênh thật để thay thế nghiệm thu đó.
