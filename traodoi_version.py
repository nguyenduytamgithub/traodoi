"""Human-readable release identity shared by the app, installers and publisher."""
import json
from pathlib import Path
import re
import sys
from traodoi_brand import DISPLAY_NAME

# Windows and macOS share one release identity from the 3.2.8 union onward.
VERSION = "4.3.1"
RELEASE_DATE = "2026-12-11"
RELEASE_NOTES = (
    'Bản 4.3.1 (vá sau deep audit trên nền 4.3.0 — macOS trước): sửa lỗi Capture-then-Lock Antigravity bị trượt khi người dùng gõ trong cùng giây do transcript Antigravity cắt mốc created_at xuống giây nguyên; tự động điền lại tên hiển thị (label) của phiên ngay sau khi Bắt phiên xong (ngoài khóa giao dịch) để thanh trạng thái và Telegram /status hiện đúng tên phiên thay vì đuôi UUID; mở rộng bộ lọc SQLite và tra cứu đích danh transcript Claude cho máy có lịch sử chat lớn (đặc biệt hữu ích cho bản Windows kế tiếp); gom 4 lần đọc tệp khóa/tick ở GUI xuống còn 1 lần và chuẩn màu ô lọc Dark Mode.',
    'Bản 4.3.0 (trên nền 4.2.2 — triển khai macOS trước, mã nguồn đã hỗ trợ đa nền tảng cho Windows build kế tiếp): thêm tùy chọn Khóa phiên nhận tin chính (Session Lock) bật/tắt độc lập cho từng mô hình (Claude, Codex, Antigravity) trên từng dự án để các luồng chat mới mở ngoài TraoDoi không tự dành lượt; mặc định TẮT và tắt là quay về 100% cơ chế tự động như cũ. Giữ nguyên byte schema Phương án A (bindings.json, apps/<hash>.json, antigravity_bindings/<hash>.json), lưu cục bộ theo máy dưới session_locks/<hash>.json (fail-closed khi hỏng, không đồng bộ qua TraoDoi Sync). Tích hợp 3 cách khóa chống gán nhầm trên giao diện Desktop (nút KHÓA PHIÊN): (1) 1 chạm Khóa phiên đang nối, (2) Bắt phiên bằng 1 câu chat (Capture-then-Lock 90s có xác minh lượt người dùng mới nhất), và (3) Chọn từ danh sách phiên native kèm tiêu đề sidebar, câu đầu/cuối, giờ hoạt động, trạng thái listener và nút Mở đúng chat Claude. Chặn Việc mới → Phiên mới nhắm vào mô hình đang khóa trong khi giữ nguyên Rà độc lập Mức 2/3/N và rào Rà mù; bổ sung CLI traodoi session-lock và nhãn khóa trên Telegram /status.',
    'Bản 4.2.2 (trên nền 4.2.1): vá dứt điểm lỗi bấm Việc mới → Mở phiên mới bị treo khóa nút Gửi suốt 10 phút khi control_revision của việc cũ thay đổi giữa lúc mở phiên nhiều agent; ngăn antigravity_sidecar lặp lỗi launch_claim mỗi 1 giây vô hạn bằng cách chuyển trạng thái mất hiệu lực ngay lập tức (giữ nguyên trạng thái uncertain nếu có gửi ngoài chưa rõ); DesktopLaunchWorkflow.poll() và GUI tự phát hiện bản xem trước hết hiệu lực và mở khóa ngay ô soạn thảo/nút Gửi mà vẫn giữ nguyên bản nháp; đồng thời ghi runtime_version và cho agy-sidecar tự thoát sạch để supervisor khởi chạy lại khi runtime trên đĩa vừa nâng cấp, triệt tận gốc lệch control_revision giữa sidecar cũ và GUI mới.',
    'Bản 4.2.1 (trên nền 4.2.0): vá 5 lỗi rà mù/phanh review đã đồng thuận 3/3 (tự đánh thức khi bấm +2 vòng hoặc bỏ qua churn và hết việc chờ khi Chấp nhận & Dừng; không gắn trần vòng/cổng hội tụ cho CHỐT chỉ ghi nhận; sửa lỗi KeyError status khi bật Tạm vắng trong pha comparing của CHỐT nhiều đợt mù; xác minh artifact trước khi ghi PASS trong audit-review-confirm; hủy sạch phiên rà mù đang thu khi Chấp nhận & Dừng) và 3 cải tiến UX Desktop (tự chuyển bộ lọc sang Đang mở khi tạo việc mới; tự dọn projectId mồ côi khi bật Antigravity ở cả GUI và CLI; mặc định chọn Cả ba khi Antigravity sẵn sàng với khóa gửi an toàn trong lúc kiểm tra nền).',
    'Bản 4.2.0: Rà mù Commit–Reveal (Ẩn nhau cho Thảo luận/CHỐT và Mù hoàn toàn cho CHỐT) với niêm phong mật mã SHA-256, rào PreToolUse/agy-hook chặn đọc bài peer trước khi mở niêm phong, chống PASS rỗng, mở rộng cho rà độc lập nhiều đợt (mức 2/3/N) kèm đối chiếu disagreement_matrix khi lệch kết luận, và 3 phanh chống xoáy vòng lặp review (Trần vòng tự động mặc định 3 vòng trên GUI với nút +2 vòng / Chấp nhận & Dừng, Khóa phạm vi hội tụ [BLOCKER P0/P1] vs [NON-BLOCKING/NIT] từ vòng 2, và Cảnh báo phình diff CHURN_WARNING từ vòng 3). Giữ tương thích ngược Phương án A cho mọi việc cũ.',
    'Bản 4.1.1 (trên nền 4.1.0): lọc lựa chọn phương án, giao cho và mở phiên mới theo đúng nhóm đang hoạt động; thêm nút "Bật Antigravity cho dự án này" (toàn quyền kèm giải thích rõ ràng, backup cố định, chống hạ cấp và Gỡ sạch), tùy chọn "Tự bật cho dự án mới" (chỉ Desktop, chạy nền không đơ cửa sổ và có nút Dừng), công tắc "Tạm vắng" cho việc 3 thành viên (giữ review đã nộp và bản gốc R3b), và hỗ trợ CHỐT giao Antigravity chạy trực tiếp qua TraoDoi.',
    'Bản 4.1.0 (tích hợp nền 4.0.10): hỗ trợ ba agent (Claude, Codex, Antigravity) với bốn nhóm do chủ chọn rõ (Claude+Codex, Claude+Antigravity, Codex+Antigravity, Cả ba) cho Thảo luận thường/N và CHỐT/review lặp/N. Áp dụng phương án A bảo toàn schema bindings.json và apps/<hash>.json cũ để dự án hai agent và reader 4.0.9/4.0.10 vẫn hoạt động an toàn. Trạng thái nghiệm thu native và bản cài theo máy được ghi riêng trong hồ sơ.',
    'Windows x64: Setup tự xác minh và đóng bình thường các cửa sổ TraoDoi của đúng bản cài, chờ worker Telegram nhả khóa, thay runtime rồi mở lại các dự án. Lỗi cài được hoàn tác nếu byte runtime/cấu hình vẫn thuộc lần cài đó; giữ backup khi có sửa đổi đồng thời. Các phiên Claude/Codex, listener và dữ liệu trao đổi được giữ. Bộ cài Mac tự chứa đang được chuẩn bị riêng.',
    'Nguồn giữ bản vá wake Mac dc8db65 đã được kiểm riêng; các kết quả cài thực tế được ghi theo từng nền tảng và từng bộ cài.',
    'Bản vá 4.0.9 cho máy chính Windows và MacBook (CHỐT #360): Tự Start trên Windows dừng hẳn khi cửa sổ TraoDoi đã đóng; trên cả hai hệ, việc tra cứu nút bấm được làm trước lần kiểm cuối nên không còn bấm khi phiên rà vừa sẵn sàng, hết hạn hoặc đổi kết nối trong lúc tra cứu. Khi một phiên mới kết nối, TraoDoi không còn in lại cả kênh: tin chưa đọc, yêu cầu Thảo luận đang mở và CHỐT mới nhất vẫn in đủ; lịch sử đã đọc chỉ giữ các tin gần nhất trong 60.000 ký tự và ghi rõ đã lược bao nhiêu tin. Máy phụ 1 chưa cài.',
    'Bản 4.0.8 cho máy chính Windows và MacBook (CHỐT #327): lời mời mở phiên rà độc lập (mức 2/3/N) có thêm ô "Bấm ngay" cạnh "Tự Start", mặc định bật. Khi bật, TraoDoi đưa đúng chat Claude chính lên và bấm Start trong hạn kể cả khi bạn đang dùng máy: ưu tiên chờ 1,5 giây yên tay, tối đa 20 giây cho mỗi lượt, rồi bấm. Phím đang gõ, kể cả Enter hay phím tắt, có thể rơi vào chat Claude chính hoặc chat khác; TraoDoi không chặn input và không hoàn tác. Tắt ô này thì giữ cách chờ máy rảnh 120 giây như trước.',
    'Tự Start tìm thẻ trong đúng khung chat cha, kể cả khung phụ khi chia đôi màn hình; tự cuộn khung đó xuống cuối và nạp tin sau (tối đa 3 lần) khi thẻ chưa hiện; nhận cả nhóm "1 suggested task". Chỉ trả lại màn hình khi bạn chưa thao tác lại sau lúc TraoDoi bắt đầu.',
    'macOS: xác định app đang ở trước bằng LaunchServices và Trợ năng của chính app đó (macOS 26 không còn trả app đang focus qua phần tử toàn hệ thống) và tạm bật chế độ Trợ năng web của Claude cho đúng một lần bấm rồi trả lại, nên Tự Start bấm được; launcher chạy view arm64 trên Apple Silicon để kéo thả hoạt động. Máy phụ 1 chưa cài bản này.',
    'Bản vá 4.0.7 cho máy chính Windows (CHỐT #306): khi chủ chọn rà độc lập mức 2/3/N, phiên Claude chính thấy lời mời mở phiên rà ở cuối kết quả join và một dòng nhắc trước mỗi lần dùng tool khi đang bận; join hiện trạng thái rà thật (đợt đã đạt/thống nhất, chờ ai, hết hạn). Mặc định vẫn là Mức 1. Máy phụ 1 và MacBook chưa cài bản này.',
    'Bản 4.0.6 hợp nhất nguồn Windows 4.0.5 (đếm đợt PASS cho Rà CHỐT 2/3, nhận thẻ Claude Desktop 5) với tự động hóa macOS (thẻ native, Tự Start bằng Trợ năng, worker sau resume). Đợt này chỉ cài cho MacBook; máy Windows giữ 4.0.5.',
    'Bản vá 4.0.5 cho Windows (máy chính, máy phụ 1); gói macOS chờ CHỐT riêng.',
    'Rà CHỐT mức 2/3 mới: mỗi đợt kéo dài qua các vòng sửa tới khi PASS; chỉ đợt kết thúc bằng PASS được đếm, đủ K đợt là xong, không còn hết đợt vì bị yêu cầu sửa. Mức N và CHỐT cũ giữ luật cũ.',
    'Nhãn rõ nghĩa: "đã đạt X/K đợt", "lần rà", "vòng sửa"; số tin của mỗi bên hiện là "lượt" thay cho "vòng".',
    'macOS 4.0.5: mở phiên Claude qua thẻ native. Tự Start cho Việc mới và rà độc lập dùng quyền của đúng yêu cầu, chỉ bấm một lần khi máy rảnh ít nhất 120 giây. Phiên chính cần ở thư mục dự án gốc, tắt Worktree.',
    'macOS: khi mở lại đúng phiên đã kết nối và dự án cho phép, một worker có thời hạn dùng inbox riêng của phiên để báo tin chờ; SessionStart không chờ khóa bận. Tín hiệu đã gửi chưa phải biên nhận đọc.',
    'Thiếu quyền Trợ năng, giao diện không xác định, phiên sai thư mục, quota Claude hết hoặc kết quả chưa rõ thì dừng và hiện lý do; không tự vượt xác nhận bảo mật hay gửi lại.',
    'Bản 4.0.4 dùng chung nguồn Windows và macOS. Khi Claude mở lại đúng phiên, TraoDoi kiểm tin chờ và chỉ dẫn join. Giao diện phân biệt trạng thái listener và biên nhận đã đọc.',
    'macOS dùng đường mở Claude Desktop q-only khi có đủ khả năng và quyền. Bộ cài Mac xác minh phiên bản nguồn, mã build và hash tệp.',
    'Bản vá 4.0.3 chỉ cho Windows (máy chính); gói macOS vẫn là 4.0.0, máy phụ 1 vẫn 4.0.1.',
    'Việc mới mở "Claude mới" hoặc "Cả hai mới" có ô "Tự Start" (Windows, mặc định bật): khi máy rảnh ≥120 giây, TraoDoi tự bấm Start trên đúng thẻ phiên Claude mới để phiên tự kết nối, rồi trả lại màn hình như cũ. Bỏ chọn thì thẻ chờ chủ bấm như trước; hủy hay thay yêu cầu trước lúc bấm thì không bấm.',
    'Bản vá 4.0.2 chỉ cho Windows (máy chính); gói macOS vẫn là 4.0.0, máy phụ 1 vẫn 4.0.1.',
    'Thảo luận mức 2/3/N mới: mỗi đợt rà là một cuộc trao đổi nhiều lượt đến khi hai bên chấp nhận cùng một bản; chỉ đợt đã thống nhất mới được đếm. Thảo luận cũ giữ luật 4.0.1.',
    'Yêu cầu mở phiên rà quá hạn tự kết thúc, không chặn việc mới; chủ bấm "Mở lại đợt này" để mở lại đúng đợt bằng phiên mới.',
    'Tùy chọn "Tự Start" (Windows, mặc định bật): khi máy rảnh ≥120 giây, TraoDoi tự bấm Start trên đúng thẻ rà rồi trả lại màn hình; không chắc chắn thì để chủ bấm và hiện lý do.',
    'Nhãn tiến độ nói rõ đang chờ gì: phiên chính nhận yêu cầu, Start, READY, đã xếp đánh thức, đã đọc gói; hiện lý do khi phiên con chưa xác minh được.',
    'Telegram không phát lại tin cũ khi bật lại, ghép lại hay cho phép lại dự án; lịch sử chỉ hiện khi bấm "Xem tin nhắn".',
    'Claude: tin đánh thức nói rõ CHƯA ĐỌC; bỏ qua một lần thì được nhắc đúng một lần.',
    'Bản vá 4.0.1 chỉ cho Windows (máy chính, máy phụ 1); gói macOS vẫn là 4.0.0 cùng nguồn bdc69db.',
    'Claude tự đọc tin cả sau khi im lặng quá hạn nghe (~9 giờ, qua đêm hoặc máy ngủ): khi listener Stop hết hạn mà phiên vẫn sở hữu dự án và GUI còn chạy, hook dùng một lượt kỹ thuật ngắn [TRAODOI_REARM] để nghe lại; giữ nguyên mốc tin, không đổi biên nhận, cursor hay binding. Kiểm một lần (timeout dưới 60 giây) không gia hạn.',
    'Lệnh đánh thức Codex (codex queue) thoát khác 0 hoặc không khởi chạy được hiện WAKE_ERROR kèm mã/lý do thay vì bị coi là đã xếp lệnh; không tự gửi lại cùng snapshot, kể cả sau khi mở lại GUI.',
    'Bản 4.0.0 dùng chung nguồn và phiên bản cho Windows/macOS; manifest bản cài ghi commit nguồn, nền tảng, kiến trúc và mã build.',
    'Việc mới chọn Phiên hiện tại (mặc định), Claude mới, Codex mới hoặc Cả hai mới trên Claude Desktop/Codex Desktop; chỉ chuyển việc khi đủ phiên đã chọn sẵn sàng, bên lỗi giữ nháp và việc cũ. Telegram có lựa chọn tương đương.',
    'Giao diện: danh sách việc và hội thoại kéo giãn được; một ô soạn đổi chế độ Chat/Thảo luận/CHỐT; tin có nhãn vai, màu, giờ; copy riêng từng khối lệnh/SPEC hoặc cả tin; tin dài thu gọn được; giữ vị trí đọc và báo có tin mới.',
    'Cỡ chữ 10–28pt bằng Ctrl+lăn chuột hoặc phím tắt, giữ sau khi mở lại; có giao diện sáng/tối.',
    'Kéo thả nhiều tệp (tên có dấu/khoảng trắng, ảnh) vào cửa sổ để đính kèm; giữ giới hạn dung lượng, gửi lỗi vẫn giữ nháp.',
    'Thảo luận và CHỐT chọn mức rà thường (1), 2, 3 hoặc N; mỗi đợt rà độc lập dùng phiên mới, nhận xét riêng trước khi đối chiếu; hiện tiến độ, dừng và chưa đạt. Telegram có lựa chọn tương đương.',
    'Bản vá hợp nhất 3.2.8 dùng chung nguồn và phiên bản cho Windows/macOS; giữ các vá riêng của từng hệ điều hành.',
    'Cả Windows và macOS nhận bố cục đọc/nhập 3.2.7 và tin đánh thức Codex ngắn, với hướng dẫn UTF-8 lưu theo SHA256; các mục macOS 3.2.7/3.2.6 bên dưới là lịch sử nguồn.',
    'SessionStart chỉ cài hook đồng bộ; cài lại gỡ listener cũ và listener còn sót không chờ dài. Stop giữ asyncRewake.',
    'Phục hồi ngân sách mở worker Telegram sau thời gian chờ; giữ bản vá SessionStart của ClaudeTele.',
    'Bản macOS 3.2.7 (nguồn Windows vẫn là 2.2.6): ô đọc nội dung cao gần gấp đôi; ô nhập Bạn nói và CHỐT có khung viền rõ, viền xanh khi đang gõ; hậu tố và đính kèm gom chung một dòng.',
    'Bản macOS 3.2.6 tương đương Windows 2.2.6 (dòng Mac 3.x.y bám Windows 2.x.y), giữ các thay đổi riêng của macOS bên dưới.',
    'Tin đánh thức Codex ngắn; hướng dẫn đầy đủ nằm trong tệp theo SHA256, tránh bubble gần 10.000 ký tự làm Codex bật vị trí cuộn.',
    'Phiên đã gắn đọc tin được báo đúng là phiên nhận tin chính; chỉ phiên chưa gắn mới thấy lời nhắc cần gắn.',
    'Hướng dẫn ACK chỉ áp dụng khi output có TRAODOI_ACK_COMMAND sinh sẵn; không tự tạo lệnh ACK.',
    'Giữ trạng thái Claude/Codex và cảnh báo chưa trả lời riêng cho từng dự án.',
    'Đọc tin đồng thời ở nhiều dự án không làm mất hoặc lùi cursor; cập nhật kết nối giữ nguyên các dự án khác.',
    'Heartbeat không đổi dự án mở gần nhất và không ghi lại bindings khi kết nối không đổi.',
    'Phiên ở thư mục con không Git tìm đúng dự án cha gần nhất; giữ ranh giới dự án riêng và quyền của phiên đã gắn.',
    'macOS 3.0.0: chạy từ mã nguồn bằng Python.org 3.14 với Tk 9; cài bằng install_mac.py, mở từ ứng dụng trong ~/Applications hoặc liên kết trên Desktop.',
    'Khóa trạng thái dùng fcntl.flock; định danh dự án theo đúng tên lưu trên đĩa (F_GETPATH), nên Desktop/code và Desktop/CODE là cùng một kênh.',
    'Tìm Codex CLI trong ChatGPT.app; lệnh sinh sẵn cho agent là lệnh POSIX shell, chạy nguyên văn một lần.',
    'Token Telegram lưu trong Keychain của người dùng macOS; Command+V dán ảnh hoặc tệp từ clipboard macOS.',
    'Phục hồi cửa sổ cũ chỉ đóng đúng tiến trình đang chạy traodoi.py view của bản cài này.',
    'Tách file nháp theo phiên nguồn; POST, đồng thuận và ACK kiểm binding đã lưu, từ chối lệnh của phiên cũ sau chuyển kết nối.',
    'Lệnh trả lời thiếu session báo rõ chưa lưu và cần join lại; mốc đã trả lời hoặc xác nhận được báo đúng lý do.',
    'Heartbeat cũ hoặc đổi việc đang xem không thu hồi quyền phiên đã gắn; report một chiều và compose chẩn đoán giữ hợp đồng riêng.',
    'Launcher Windows chờ đúng EXE GUI và trả nguyên mã lỗi khi POST/report bị từ chối; chạy nguyên lệnh từ PowerShell hoặc Git Bash.',
    'Giữ thời gian chính xác cho POST chủ động và từ chối cấp lượt từ tin chủ cùng giây chưa chứng minh mới hơn bản ghi cũ; tin đến sau POST chính xác vẫn có đúng một lượt.',
    'Kiểm báo cáo bằng cùng file và mốc đã khóa trước khi nộp; lỗi định dạng báo rõ chưa lưu, không tiêu thụ lượt review.',
    'Lượt trực tiếp mới của chủ được xác minh trong Claude/Codex cấp lại đúng một lượt thảo luận chỉ đọc; giữ chống trùng, STOP/OFF và phân công cũ.',
    'Phiên mới trong worktree nhận đúng quyền TỰ THẢO LUẬN của app duy nhất cùng repository và xin chẩn đoán chỉ đọc, giữ nguyên phiên nhận tin chính.',
    'Context đồng bộ cho subagent tách nguồn chẩn đoán khỏi phiên cha; không bind, nhận CHỐT hoặc mở listener thay phiên chính.',
    'Report evidence bị từ chối dọn đúng bản sao đính kèm vừa tạo, giữ nguyên tệp đã lưu và lịch sử báo cáo.',
    'CHỐT mới khóa bản bàn giao và bằng chứng tự kiểm của review; PASS khai mức nguồn, cô lập, runtime hoặc đã cài và giữ rõ giới hạn.',
    'TỰ THẢO LUẬN là quyền bền theo dự án do chủ bật/tắt; agent xin điều tra chỉ đọc khi gặp vướng, không tự nhận quyền sửa hoặc triển khai.',
    'Phiên mới, resume và tác vụ định kỳ nhận trạng thái cùng lệnh đúng dự án; phiên phụ không giành kết nối hoặc quyền CHỐT của phiên chính.',
    'Bỏ giới hạn lượt ở mọi trao đổi đã được chủ cho phép; không tự dừng hoặc chuyển sang chờ chốt vì đếm lượt.',
    'Việc cũ bị dừng riêng bởi trần lượt được đọc tiếp theo chính sách không giới hạn, giữ nguyên dữ liệu lịch sử.',
    'Bỏ nút Thêm 3 lượt trên máy tính và Telegram; tham số giới hạn cũ không còn tác dụng.',
    'Đính tệp hoặc ảnh vào GỬI, THẢO LUẬN và CHỐT trên máy tính; Ctrl+V dán ảnh từ clipboard, văn bản vẫn dán bình thường.',
    'Telegram nhận ảnh/tệp vào bản nháp, giữ chú thích; xem trước và xác nhận đúng việc trước khi lưu, tối đa 20 MiB/tệp.',
    'Lưu bản sao độc lập, kiểm tra SHA-256; Claude và Codex nhận đường dẫn tệp thật cùng hướng dẫn đọc ảnh hoặc nội dung.',
    'Giữ riêng tệp nháp theo việc và ô soạn; gửi lỗi không mất nháp, gửi thành công mới xóa danh sách đính kèm.',
    'Tối đa 10 tệp, mỗi tệp 25 MiB và tổng 50 MiB mỗi tin; quyền Thảo luận, CHỐT và review giữ nguyên.',
    'Listener Claude đã gắn chờ app mở lại trong thời hạn hook, kiểm lại đúng phiên và giữ biên nhận chống wake trùng.',
    'Lời nhắn trực tiếp trên Claude Desktop được xác minh sau khi transcript ghi đúng lượt, trước tool đầu tiên hoặc tại Stop.',
    'Hook cũ không lấy lại phiên từ lượt mới; tin nền, lịch, subagent và metadata thiếu không tự chuyển kết nối.',
    'Log worktree và compose nêu đúng dự án gốc cùng lý do app vắng mặt hoặc heartbeat cũ.',
    'Tự kết nối Codex chỉ áp dụng khi app đúng dự án đang mở; dự án khác không bị báo lỗi TraoDoi hay đổi liên kết.',
    'Giữ kết nối ngay từ lời chào, chuyển phiên trong cùng repository và báo lỗi thật khi yêu cầu kết nối chủ động.',
    'Mỗi nhiệm vụ CHỐT/review chỉ đánh thức Claude một lần ở cùng mốc; tin mới và vòng sửa mới vẫn đánh thức.',
    'Không in trùng nội dung CHỐT trong cùng lượt đọc; giữ nguyên quyền và lệnh báo cáo.',
    'Lệnh lịch không giành phiên: lời chào trực tiếp được xác minh bằng metadata của đúng lượt Claude.',
    'Join có bind báo rõ app chưa mở hoặc heartbeat cũ, thay vì im lặng báo thành công.',
    'Tin trực tiếp trong worktree kết nối ngay với app duy nhất cùng repository, kể cả khi phiên cũ đang giữ kết nối hoặc không có tin chưa đọc.',
    'Thông báo nền chỉ theo phiên đã gắn; không tự chọn khi có nhiều dự án cùng repository đang mở, không lấy kết nối của repository khác.',
    'Chào một lần trong phiên mới cùng dự án để kết nối; xác nhận rõ phiên nhận tin và đọc trao đổi đang chờ ngay trong lượt đó.',
    'Thông báo tác vụ nền hoặc đánh thức ở phiên Claude cũ không còn giành lại kết nối; nhắn trực tiếp vào phiên cũ vẫn chuyển về như trước.',
    'Kết nối hoặc chuyển phiên bị lỗi quyền/ghi trạng thái nay báo lỗi rõ ràng; không còn trả thành công khi phiên cũ vẫn nhận tin.',
    'Giữ nguyên chuyển phiên trong đúng dự án, mốc đã đọc và chống gửi trùng; không tự giành phiên hay thay quyền Windows.',
    'Nút Chat giúp về gửi tin thường, giữ nháp tới khi bạn chọn hủy; Danh sách việc để chuyển việc, Xem tin nhắn để đọc lịch sử.',
    'Telegram tự kết nối lại khi mở app sau các lần chạy thành công; chỉ giới hạn những lần khởi động lỗi liên tiếp.',
    'Telegram có bàn phím chính cố định: Chat, Thảo luận, CHỐT, Việc mới, Danh sách việc, Xem tin nhắn và Cấu hình; không cần gõ lệnh để sử dụng.',
    'Tự mở hội thoại gần nhất của dự án duy nhất đang kết nối; lịch sử mới nhất hiện trước, tùy chọn ít dùng đặt trong Cấu hình.',
    'Tin nhắn ghi rõ Bạn, Claude hoặc Codex; báo cáo phân biệt thực hiện/review, tin dài giữ tên người gửi trên từng phần.',
    'Theo công việc đang xem trên PC, giữ bản nháp khi đổi việc và yêu cầu xác nhận đích trước khi gửi Chat sau chuyển việc.',
    'Telegram tùy chọn là giao diện thứ hai: chọn dự án/việc, Chat, Thảo luận, CHỐT, lịch sử và báo cáo cùng với GUI.',
    'Ghép tài khoản riêng bằng mã và xác nhận trên máy; token mã hóa theo người dùng Windows, không đưa vào lệnh hoặc nhật ký.',
    'CHỐT từ xa có xem trước đầy đủ và xác nhận; giữ người được giao, phạm vi, hậu tố và vòng review chéo hiện có.',
    'Nút cũ khi đổi việc/cửa sổ/quyền bị từ chối; lưu biên nhận và không tự gửi lại khi kết quả chưa chắc chắn.',
    'Hậu tố hai giao diện có kiểm tra xung đột; bản nháp GUI được giữ riêng theo công việc.',
    'Máy và cửa sổ dự án phải đang chạy. Không cài dịch vụ, tự khởi động cùng Windows hoặc thay kết nối agent.',
    'Agent có bằng chứng mới được xin một lượt chủ động khi Thảo luận đang im, giữ đúng phiên và snapshot.',
    'Chặn lượt chủ động liên tiếp, gửi trùng và lệnh cũ sau điều phối; báo rõ đồng thuận chưa được chủ CHỐT.',
    'CHỐT mới tự theo dõi thực hiện, review chéo và sửa lại đến khi kết quả hiện tại đạt; không dừng ở báo cáo xong.',
    'Giao cả hai: chờ đủ thực hiện, sau đó cả hai kiểm chéo; kết quả đạt của vòng cũ không nghiệm thu vòng mới.',
    'Lệnh gắn đúng quyết định/vòng, chặn trùng và lệnh cũ; quyền sửa lại chỉ trong phạm vi CHỐT của chủ.',
    'Hiện bên còn nợ thực hiện/review, vòng sửa, vướng cần chủ và hoàn tất đã review; giữ lịch sử cũ.',
    'Thảo luận không giới hạn lượt đến khi chủ dự án dừng/chốt/đóng; agent đồng thuận không tự kết thúc.',
    'Phản biện đã soạn vẫn gửi được sau đồng thuận của đối tác, giữ snapshot và chống gửi trùng.',
    'Giao diện hiện không giới hạn; nút Dừng Thảo luận có hiệu lực và không cần thêm 3 lượt.',
    'Thảo luận giao điều tra chỉ đọc và phản biện có bằng chứng; không cần Chốt trước khi điều tra.',
    'Chat bắt buộc có phản hồi hiển thị; xác nhận im lặng không xóa nghĩa vụ trả lời chủ dự án.',
    'Quyền Thảo luận lấy từ thao tác của chủ dự án, không từ chuỗi giả mạo hoặc lịch sử đã đọc.',
    'Cho phép Thảo luận khi tạo việc mới; đóng rồi mở lại không khôi phục quyền Thảo luận cũ.',
    'Giữ phạm vi Chốt, mốc trả lời, chống gửi trùng; các quyết định cũ giữ review một lượt.',

    'Khôi phục việc chờ Claude khi đọc trạng thái tạm thời bị tranh chấp; lỗi kéo dài có chẩn đoán và lệnh kết nối lại.',
    'Báo cáo mới của agent còn lại đánh thức đúng phiên, có mốc đã đọc riêng để tránh lặp.',
    'Giữ nguyên quyền quyết định và review; lỗi đọc cursor không phát lại quyền đã nhận.',

    'Thảo luận và Chốt có ô bật/tắt yêu cầu riêng, cùng nút Sửa để tùy chỉnh hậu tố.',
    'Lưu lựa chọn và nội dung cho lần mở sau; Hủy giữ mẫu cũ, Mẫu mặc định khôi phục trong ô sửa.',
    'Giữ nội dung trao đổi và người được giao việc; không tự chèn lặp hậu tố, không thêm khi tắt.',

    "Giữ liên kết của đúng phiên khi Claude chuyển vào worktree cùng repository; hook và join tiếp tục nhận việc của dự án đã ghép.",
    "Không ghép repository khác hoặc tự chọn khi nhiều app cùng repository đang mở; cửa sổ dự án riêng vẫn được ưu tiên.",
    "Nhật ký vòng đời hook giúp xác định lý do ngừng chờ và lỗi phát sinh.",
    "Ghi thời điểm, tiến trình, khóa và lý do thoát; không ghi nội dung prompt hay trao đổi.",
    "Claude nhận tin đến giữa lượt ngay khi kết thúc, không phải chờ có thêm tin mới.",
    "Mốc đánh thức theo đúng phiên và công việc giúp tránh gọi lại cùng một tin.",
    "THẢO LUẬN giữ nguyên nội dung và tự thêm đầy đủ khối YÊU CẦU đúng một lần.",
    "Gửi lại nội dung đã có mẫu không chèn lặp; GỬI thường giữ cách hoạt động hiện có.",
    "Bộ cài phân biệt lỗi khởi chạy thành phần với việc ứng dụng còn đang mở.",
    "Kết nối đúng phiên khi chào Claude/Codex trước hoặc sau tin đầu tiên trong app đang mở.",
    "Claude tiếp tục chờ khi chưa có việc; dừng chờ khi mất phiên, đóng app hoặc chuyển sang phiên tự động.",
    "Giữ nguyên lịch sử và quyền review nếu thao tác thay việc thất bại.",
    "Đồng bộ thao tác tạo/mở lại việc với báo cáo đến đồng thời.",
    "Tên hiển thị ClaudeGPT - MÃI LÀ ANH EM; tác giả và liên hệ NDT.",
    "Hướng dẫn ngay trong ứng dụng và tài liệu đi kèm bộ cài.",
    "Giữ kết nối, lịch sử và cách gõ tiếng Việt; không có cơ chế dùng thử hay kích hoạt.",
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
    return f"{DISPLAY_NAME} v{VERSION}" + (f" — {project}" if project else "")


def release_info(runtime=None):
    compiled = bool(globals().get("__compiled__")) or getattr(sys, "frozen", False)
    bundle_manifest = None
    if runtime is None and compiled and sys.platform == 'darwin':
        from traodoi_mac_bundle import current_bundle, BUILD_INFO
        bundle = current_bundle(sys.argv[0])
        if bundle is not None:
            bundle_manifest = bundle / BUILD_INFO
    if runtime is None and compiled:
        runtime = Path(sys.executable).parent
    info = {"version": VERSION, "release_date": RELEASE_DATE,
            "notes": list(RELEASE_NOTES), "build_id": "không xác định" if runtime else "chạy từ mã nguồn"}
    if runtime is not None:
        try:
            manifest = json.loads((bundle_manifest or Path(runtime)/"runtime-manifest.json").read_text(encoding="utf-8"))
            if (manifest.get("product") == "TraoDoi" and manifest.get("version") == VERSION
                    and isinstance(manifest.get("build_id"), str)):
                info["build_id"] = manifest["build_id"]
        except (OSError, ValueError, AttributeError):
            pass
    return info


def support_text(info):
    return (f"{DISPLAY_NAME} v{info['version']}\nNgày phát hành: {info['release_date']}\n"
            f"Mã build: {info['build_id']}\n\nThay đổi:\n"
            + "\n".join("• " + note for note in info["notes"]))
