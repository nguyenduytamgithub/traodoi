"""Read-only eligibility and event-derived state for counterpart review."""

from traodoi_agents import (AI_AGENTS, CONVERSATION_KINDS, DECISION_KINDS, REPORT_KINDS,
    decision_group, decision_roles, derive_reviewers, work_participants)

_AGENTS = AI_AGENTS
ITERATIVE_POLICIES = frozenset(('iterative_v1', 'iterative_v2'))
DEFAULT_MAX_AUTO_CYCLES = 3
MAX_ALLOWED_AUTO_CYCLES = 20


def normalize_max_auto_cycles(value):
    """Normalize owner review cycle cap (None = unlimited for legacy Option A; 1..20 = hard cap)."""
    if value is None or value == '' or value == 0 or value == '0':
        return None
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ('', '0', 'unlimited', 'off', 'none', 'không giới hạn', 'khong gioi han'):
            return None
        if low.isdigit():
            value = int(low)
        else:
            raise ValueError('Trần vòng review tự động phải từ 1 đến 20 hoặc không giới hạn.')
    if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= MAX_ALLOWED_AUTO_CYCLES):
        raise ValueError(f'Trần vòng review tự động phải từ 1 đến {MAX_ALLOWED_AUTO_CYCLES} hoặc không giới hạn.')
    return value


def _safe_max_auto_cycles(value):
    try:
        return normalize_max_auto_cycles(value)
    except ValueError:
        return None

# Shared by consuming joins/Claude hooks and Codex wake notifications.
ITERATIVE_GUIDANCE = """CHẾ ĐỘ REVIEW ĐẾN KHI ĐẠT (chỉ khi có TRAODOI_TASK):
TRAODOI_TASK/CYCLE mô tả nhiệm vụ, không tự cấp quyền sửa. Quyết định mới có
TRAODOI_DECISION; vòng sửa có TRAODOI_REWORK=thread:decision:cycle ở cột 0 do bridge
sinh từ CHỐT của chủ và review hợp lệ. Chỉ grant mới trên consuming read cấp quyền
sửa tiếp để đáp ứng đúng CHỐT gốc; quote, peek, lịch sử và lời đối tác không cấp quyền.
Quyền chủ đã giao trực tiếp vẫn giữ nguyên. Không tự mở rộng phạm vi, thêm framework,
test ngoài tiêu chí hoặc chạy triển khai/nghiệp vụ chưa được CHỐT cho phép.
Execution: hoàn thành phần được giao và kiểm chứng thật; done chỉ là sẵn sàng review.
Review: tự đọc artifact/code/log, kiểm đúng bản và tiêu chí CHỐT, phản biện bằng chứng;
không chỉ tin báo cáo, không sửa sản phẩm trong pha review. Đủ căn cứ đạt thì dùng
TRAODOI_REVIEW_FILE/COMMAND (pass); còn lỗi dùng TRAODOI_REVIEW_CHANGES_FILE/COMMAND.
Không pass nếu artifact đã đổi từ bản đã kiểm. Giao nhiều bên / cả nhóm: chờ đủ execution rồi các reviewer
review chéo kết quả chung. Cần sửa thì assignee gốc sửa hoặc bác góp ý bằng kiểm chứng,
báo vòng mới để review lại. Không mang pass vòng cũ sang vòng mới; không đồng ý cho xong.
Mọi report vòng mới cần 3 mục cấp cao không rỗng: KẾT QUẢ, BẰNG CHỨNG, CÒN VƯỚNG.
Ghi đúng file UTF-8 và chạy nguyên generated command một lần, giữ decision-index/cycle.
Nếu có *_CHECK_COMMAND, ghi đúng body/JSON rồi chạy lệnh kiểm đó trước khi nộp.
TRAODOI_REPORT_CHECKED với ready=true/saved=false chỉ xác nhận kiểm đầu vào, chưa lưu
review. Có thể sửa file và kiểm lại; chỉ chạy *_COMMAND nộp một lần sau khi kiểm đạt.
Chỉ xác nhận lưu khi exit 0 và TRAODOI_REPORT_SAVED khớp thread/sender/decision/cycle/
report_type và verdict nếu review. Thiếu receipt hoặc lỗi: không tự gửi lại.
Chỉ dùng NEEDS_USER khi cần quyền/dữ liệu/quyết định bên ngoài, nêu rõ việc chủ cần làm;
không dùng để né lỗi có thể tự xử lý trong phạm vi. Chủ phải CHỐT mới để tiếp tục sau blocker.
POST/ACK/đã đọc không hoàn tất execution/review. Không có trần vòng, không tạo lượt rỗng.
Chỉ hoàn tất khi tất cả execution và review vòng hiện tại đạt; đóng/thay CHỐT hủy vòng cũ.
Quyết định legacy không có TRAODOI_TASK giữ review một lượt, không có quyền sửa tiếp."""


EVIDENCE_GUIDANCE = """HỢP ĐỒNG evidence_v1 chỉ áp dụng CHỐT mới có review_contract này:
Ghi JSON vào đúng *_SUBMISSION_FILE đã in; command đã đóng băng tự đọc JSON,
không sửa command/decision/cycle/status/verdict/artifact-digest. JSON gồm artifacts
(map claude/codex/antigravity), verification_level (nguon/co_lap/runtime/da_cai), attach (mảng
đường dẫn tệp tự kiểm; dùng cùng storage/SHA256 như --attach). Execution done chỉ
khai artifact của mình. Git: type=git,path=checkout tuyệt đối,commit=full SHA,clean=true.
Dirty/file/build: type=files,files=[{path:absolute,sha256:64-hex}, ...], khai đầy đủ mọi
thay đổi liên quan trong phạm vi, không lấy một tệp đại diện che phần dirty/untracked.
Review sao chép nguyên TRAODOI_REVIEW_ARTIFACTS là hợp đầy đủ executor vòng hiện tại.
PASS tự kiểm lại đúng bản; có ít nhất một log/kết quả reviewer tự chạy được app sao lưu.
Ngoài ba mục cấp cao, review phải có TỰ KIỂM, PHẢN VÍ DỤ, CHƯA CHỨNG MINH không rỗng.
Mỗi mục phải có nội dung trực tiếp trước tiêu đề kế tiếp; TỰ KIỂM không tự được
tính là nội dung của BẰNG CHỨNG. Không để một tiêu đề rỗng rồi nối ngay mục khác.
TỰ KIỂM nêu tiêu chí, tự đọc/chạy gì, bản nào, lệnh/kết quả và log/artifact đính kèm.
PHẢN VÍ DỤ xét lỗi/dữ liệu cũ-hỏng/restart/tương thích và nơi khác cùng đọc/ghi;
trả lời: ai khác cùng đọc/ghi dữ liệu đang dựa vào; hợp đồng môi trường đích nào
bản giả không kiểm. Chỉ kiểm liên quan rủi ro; không áp dụng thì nêu ngắn lý do.
CHƯA CHỨNG MINH phân biệt tiêu chí bắt buộc còn thiếu với giới hạn ngoài phạm vi,
và cách kiểm đúng phần bắt buộc. Chỉ PASS đủ tiêu chí ở mức chủ giao; unit/source
không thay runtime/bản đã cài. Mức là lời khai được hiển thị, validator không hiểu
nội dung log hoặc bảo đảm kết luận đúng. Không tuyên bố khách nhận/đọc từ SENT.
Đọc toàn bộ thay đổi/điểm tích hợp, SPEC có thể thiếu. Tái dùng bằng chứng còn đúng
bản/không bị ảnh hưởng; không ép tìm lỗi, không ép sửa hoặc chạy lại mọi test.
CẦN SỬA chỉ lỗi cụ thể, cách tái hiện, tiêu chí chưa đạt và cách kiểm lại. Quyết định
iterative_v1 cũ không có review_contract tiếp tục nguyên lệnh/quy tắc cũ."""
CONVERGENCE_GUIDANCE = """LUẬT HỘI TỤ CHỐNG VÒNG LẶP VÔ TẬN (v4.2):
- Vòng 1: rà toàn diện theo tiêu chí CHỐT và diff thực tế.
- Từ Vòng 2 trở đi (Khóa phạm vi hội tụ): chỉ đánh CẦN SỬA (changes_requested) cho đúng 2 loại:
  (a) lỗi [BLOCKER] đã nêu ở vòng trước chưa đóng, HOẶC
  (b) lỗi hồi quy [BLOCKER P0/P1] mới sinh trực tiếp từ chính diff vừa sửa.
- Phân hạng bắt buộc trong mục CÒN VƯỚNG: gắn nhãn [BLOCKER P0/P1] (vỡ tiêu chí/bất biến CHỐT,
  rò dữ liệu thật, sai logic/crash trên luồng người dùng bình thường, hồi quy test) hoặc
  [NON-BLOCKING / NIT] (tối ưu nhỏ, phong cách, kịch bản tấn công ngoài threat model như attacker
  đã có quyền ghi ngang user sửa file nội bộ). 0 [BLOCKER] = BẮT BUỘC trả pass và giữ ghi chú
  [NON-BLOCKING / NIT] trong báo cáo.
- Nếu CHỐT có trần vòng tự động (max_auto_cycles), chạm trần mà chưa đạt sẽ tự dừng chuyển
  needs_user để Chủ quyết định (+2 vòng hoặc Chấp nhận & Dừng)."""
ITERATIVE_GUIDANCE += "\n" + EVIDENCE_GUIDANCE + "\n" + CONVERGENCE_GUIDANCE


def iterative_state(events):
    """Fold the latest owner's iterative decision and its valid reports."""
    events=list(events or ())
    from traodoi_audit import audit_state
    from traodoi_blind import blind_state as _blind_state
    _blind_info = _blind_state(events)
    _blind_by_id = {
        item['blind_id']: item
        for item in (_blind_info.get('history') or ())
        if isinstance(item, dict) and item.get('blind_id')
    }
    _blind_review_by_key = {
        (item.get('decision_index'), item.get('cycle')): item
        for item in (_blind_info.get('history') or ())
        if isinstance(item, dict) and item.get('scope') == 'review'
    }
    messages=[event for event in events if isinstance(event,dict) and event.get('kind') in CONVERSATION_KINDS]
    latest=next(((index,event) for index,event in reversed(list(enumerate(messages,1)))
        if event.get('kind') in DECISION_KINDS and event.get('from')=='user'),None)
    enhanced=bool(latest and 'audit_level' in latest[1]
        and not (type(latest[1]['audit_level']) is int and latest[1]['audit_level']==1))
    try:audit=audit_state(events,'review')
    except (ValueError,TypeError):
        if not enhanced:raise
        audit=None
    if enhanced and (audit is None or latest[1].get('review_contract')!='evidence_v1'):
        # Missing/corrupt independent-round identity cannot become an ordinary
        # one-review decision. Require an explicit corrected owner scope instead.
        index,decision=latest
        assigned,_=decision_roles(decision)
        assigned=assigned or ()
        return dict(decision=decision,decision_index=index,cycle=1,phase='needs_user',
            assignees=assigned,reviewers=(),executions={},reviews={},feedback=[],trigger=decision,
            audit_error='Thiếu/hỏng định danh audit hoặc hợp đồng artifact; cần CHỐT đúng phạm vi mới.')
    if audit is not None:
        index=audit['origin']['owner_index']
        phase={'preparing':'audit_preparing','scanning':'audit_scanning'}.get(audit['phase'],audit['phase'])
        return dict(decision=messages[index-1],decision_index=index,cycle=audit['cycle'],phase=phase,
            assignees=audit['assignees'],reviewers=audit['participants'],
            absent_reviewers=tuple(audit.get('absent', ())),
            all_reviewers=derive_reviewers(audit['assignees'], audit.get('group')),
            executions=audit['executions'],
            reviews=audit['findings'],feedback=[report for report in audit['findings'].values()
                if report.get('verdict')=='changes_requested'],trigger=audit['trigger'],audit=audit,
            max_auto_cycles=audit.get('max_auto_cycles'),
            cycle_limit_reached=bool(audit.get('cycle_limit_reached')),
            cycle_limit_note=audit.get('cycle_limit_note'),
            churn_paused=bool(audit.get('churn_paused')),
            churn_warning=audit.get('churn_warning'),
            accepted_by_owner=bool(audit.get('accepted_by_owner')))
    base_group = work_participants(events)
    absent: set[str] = set()
    status, index = 'open', 0
    state = None
    for event in events or ():
        if not isinstance(event, dict):
            continue
        kind = event.get('kind')
        if kind in CONVERSATION_KINDS:
            index += 1
        if kind == 'member_presence_v2' and event.get('from') == 'user' and len(base_group) == 3:
            agent = event.get('agent')
            active = event.get('active')
            if agent in base_group and type(active) is bool:
                changed = False
                if not active:
                    if agent not in absent and len(base_group) - len(absent | {agent}) >= 2:
                        absent.add(agent)
                        changed = True
                else:
                    if agent in absent:
                        absent.discard(agent)
                        changed = True
                if changed and state is not None and state['phase'] in ('execution', 'review'):
                    active_group = tuple(a for a in base_group if a not in absent)
                    if state['phase'] == 'execution':
                        if all(a in active_group for a in state['assignees']):
                            eff = derive_reviewers(state['assignees'], active_group)
                            if eff:
                                state['reviewers'] = eff
                                state['absent_reviewers'] = tuple(
                                    r for r in state['all_reviewers'] if r not in eff
                                )
                    elif state['phase'] == 'review' and not active and agent in state['reviewers']:
                        if (agent not in state['reviews']
                                and agent not in state.get('sealed_review_commits', ())):
                            remaining = tuple(r for r in state['reviewers'] if r != agent)
                            if remaining:
                                state['reviewers'] = remaining
                                state['absent_reviewers'] = tuple(
                                    r for r in state['all_reviewers'] if r not in remaining
                                )
                                if all(r in state['reviews'] for r in remaining):
                                    active_reviews = [state['reviews'][r] for r in remaining]
                                    feedback = [r for r in active_reviews if r['verdict'] == 'changes_requested']
                                    if feedback:
                                        if state.get('max_auto_cycles') is not None and state['cycle'] >= state['max_auto_cycles']:
                                            state.update(
                                                phase='needs_user',
                                                cycle_limit_reached=True,
                                                cycle_limit_note=(
                                                    f"Đã chạm trần {state['max_auto_cycles']} vòng review tự động "
                                                    f"(vòng {state['cycle']}); dừng chờ Chủ chọn +2 vòng hoặc Chấp nhận & Dừng."
                                                ),
                                                feedback=feedback,
                                                trigger=event,
                                            )
                                        else:
                                            next_rev = derive_reviewers(state['assignees'], active_group) or remaining
                                            state.update(
                                                cycle=state['cycle'] + 1, phase='execution',
                                                reviewers=next_rev,
                                                absent_reviewers=tuple(r for r in state['all_reviewers'] if r not in next_rev),
                                                prev_execution_artifacts={
                                                    a: rep.get('artifacts') for a, rep in state['executions'].items()
                                                },
                                                executions={}, reviews={}, sealed_review_commits=set(),
                                                feedback=feedback, trigger=event,
                                            )
                                    else:
                                        state['phase'], state['trigger'] = 'complete', event
            continue
        if kind == 'review_cycles_extend' and event.get('from') == 'user':
            if state is not None and event.get('decision_index') == state['decision_index']:
                if event.get('accept_stop') is True and state['phase'] in ('needs_user', 'execution', 'review'):
                    state.update(
                        phase='complete',
                        accepted_by_owner=True,
                        cycle_limit_reached=False,
                        cycle_limit_note=None,
                        churn_paused=False,
                        trigger=event,
                    )
                elif (event.get('clear_churn') is True
                      and state['phase'] == 'needs_user' and state.get('churn_paused')):
                    state.update(
                        phase='review',
                        churn_paused=False,
                        trigger=event,
                    )
                elif (type(event.get('add_cycles')) is int
                      and 1 <= event['add_cycles'] <= 10):
                    new_cap = (state.get('max_auto_cycles') or state['cycle']) + event['add_cycles']
                    state['max_auto_cycles'] = new_cap
                    if state['phase'] == 'needs_user' and state.get('cycle_limit_reached'):
                        next_rev = state['reviewers']
                        if len(base_group) == 3:
                            active_group = tuple(a for a in base_group if a not in absent)
                            if all(a in active_group for a in state['assignees']):
                                next_rev = derive_reviewers(state['assignees'], active_group) or state['reviewers']
                        state.update(
                            cycle=state['cycle'] + 1,
                            phase='execution',
                            reviewers=next_rev,
                            absent_reviewers=tuple(r for r in state['all_reviewers'] if r not in next_rev),
                            prev_execution_artifacts={
                                a: rep.get('artifacts') for a, rep in state['executions'].items()
                            },
                            executions={},
                            reviews={},
                            sealed_review_commits=set(),
                            cycle_limit_reached=False,
                            cycle_limit_note=None,
                            trigger=event,
                        )
            continue
        if kind == 'blind_commit_v1':
            if (state is not None and state['phase'] == 'review'
                    and event.get('scope') == 'review'
                    and event.get('cycle') == state['cycle']
                    and isinstance(event.get('origin'), dict)
                    and event['origin'].get('owner_index') == state['decision_index']):
                agent = event.get('from')
                if agent in state['reviewers']:
                    state.setdefault('sealed_review_commits', set()).add(agent)
            continue
        if kind in DECISION_KINDS and event.get('from') == 'user':
            assignees, full_reviewers = decision_roles(event)
            if event.get('review_policy') not in ITERATIVE_POLICIES or not assignees or not full_reviewers:
                state = None
                continue
            eff_reviewers = full_reviewers
            absent_reviewers = ()
            if len(base_group) == 3 and absent:
                active_group = tuple(a for a in base_group if a not in absent)
                if all(a in active_group for a in assignees):
                    derived = derive_reviewers(assignees, active_group)
                    if derived:
                        eff_reviewers = derived
                        absent_reviewers = tuple(r for r in full_reviewers if r not in derived)
            max_cycles = _safe_max_auto_cycles(event.get('max_auto_cycles'))
            state = {'decision': event, 'decision_index': index, 'cycle': 1,
                     'phase': 'execution', 'assignees': assignees,
                     'reviewers': eff_reviewers, 'all_reviewers': full_reviewers,
                     'absent_reviewers': absent_reviewers, 'executions': {}, 'reviews': {},
                     'sealed_review_commits': set(),
                     'max_auto_cycles': max_cycles,
                     'cycle_limit_reached': False, 'cycle_limit_note': None,
                     'churn_paused': False, 'churn_warning': None,
                     'accepted_by_owner': False,
                     'prev_execution_artifacts': None,
                     'feedback': [], 'trigger': event}
            if status != 'open':
                state['phase'] = 'cancelled'
            continue
        if kind == 'meta_update' and 'status' in event:
            status = event['status']
            if status == 'closed' and state is not None:
                state['phase'] = 'cancelled'
                state['trigger'] = event
            continue
        if kind not in REPORT_KINDS or state is None or state['phase'] not in ('execution', 'review'):
            continue
        if (type(event.get('decision_index')) is not int
                or event['decision_index'] != state['decision_index']
                or type(event.get('cycle')) is not int
                or event['cycle'] != state['cycle']):
            continue
        phase = state['phase']
        report_type = event.get('report_type')
        agent = event.get('from')
        if phase == 'execution':
            if (report_type != 'execution' or agent not in state['assignees']
                    or agent in state['executions'] or 'verdict' in event):
                continue
            if event.get('status') not in ('done', 'needs_user'):
                continue
            state['executions'][agent] = event
            if event['status'] == 'needs_user':
                state['phase'], state['trigger'] = 'needs_user', event
            elif len(state['executions']) == len(state['assignees']):
                churn_hit = next(
                    (rep.get('churn_warning') for rep in state['executions'].values()
                     if isinstance(rep.get('churn_warning'), dict)),
                    None,
                )
                if (churn_hit is not None
                        and state.get('max_auto_cycles') is not None
                        and state['cycle'] >= 3):
                    state.update(
                        phase='needs_user',
                        churn_paused=True,
                        churn_warning=churn_hit,
                        trigger=event,
                    )
                else:
                    state['phase'], state['trigger'] = 'review', event
            continue
        if (report_type != 'review' or agent not in state['reviewers']
                or agent in state['reviews']):
            continue
        ev_bid = event.get('blind_id')
        if ev_bid:
            bround = _blind_by_id.get(ev_bid)
            if (bround is None or bround.get('phase') != 'revealed'
                    or not bround.get('reveal_complete')):
                continue
        else:
            bround = _blind_review_by_key.get((state['decision_index'], state['cycle']))
            if bround is not None and bround.get('phase') in ('collecting', 'revealing'):
                continue
        if (event.get('status') == 'done' and event.get('verdict') in ('pass', 'changes_requested')):
            pass
        elif event.get('status') == 'needs_user' and event.get('verdict') == 'needs_user':
            pass
        else:
            continue
        state['reviews'][agent] = event
        if event['status'] == 'needs_user':
            state['phase'], state['trigger'] = 'needs_user', event
        elif all(r in state['reviews'] for r in state['reviewers']):
            feedback = [state['reviews'][r] for r in state['reviewers']
                        if state['reviews'][r]['verdict'] == 'changes_requested']
            if feedback:
                if state.get('max_auto_cycles') is not None and state['cycle'] >= state['max_auto_cycles']:
                    state.update(
                        phase='needs_user',
                        cycle_limit_reached=True,
                        cycle_limit_note=(
                            f"Đã chạm trần {state['max_auto_cycles']} vòng review tự động "
                            f"(vòng {state['cycle']}); dừng chờ Chủ chọn +2 vòng hoặc Chấp nhận & Dừng."
                        ),
                        feedback=feedback,
                        trigger=event,
                    )
                else:
                    next_rev = state['reviewers']
                    if len(base_group) == 3:
                        active_group = tuple(a for a in base_group if a not in absent)
                        if all(a in active_group for a in state['assignees']):
                            next_rev = derive_reviewers(state['assignees'], active_group) or state['reviewers']
                    state.update(
                        cycle=state['cycle'] + 1, phase='execution',
                        reviewers=next_rev,
                        absent_reviewers=tuple(r for r in state['all_reviewers'] if r not in next_rev),
                        prev_execution_artifacts={
                            a: rep.get('artifacts') for a, rep in state['executions'].items()
                        },
                        executions={}, reviews={}, sealed_review_commits=set(),
                        feedback=feedback, trigger=event,
                    )
            else:
                state['phase'], state['trigger'] = 'complete', event
    return state


def iterative_pending(events, agent):
    """Return the current execution or review offer for an agent, if any."""
    state = iterative_state(events)
    if state is None:
        return None
    phase = state['phase']
    if phase == 'execution' and agent in state['assignees'] and agent not in state['executions']:
        return {**state, 'role': 'execution'}
    if phase == 'review' and agent in state['reviewers'] and agent not in state['reviews']:
        # If this review cycle is in blind collecting/revealing mode, never offer a
        # duplicate review turn after sealed commit or during a failed/incomplete reveal.
        from traodoi_blind import blind_state as _blind_state
        binfo = _blind_state(events)
        bround = binfo.get('review')
        if (isinstance(bround, dict)
                and bround.get('decision_index') == state['decision_index']
                and bround.get('cycle') == state['cycle']):
            if bround.get('phase') == 'revealing':
                return None
            if bround.get('phase') == 'collecting' and agent in (bround.get('commits') or {}):
                return None
        return {**state, 'role': 'review'}
    return None


def review_pending(events, agent):
    if agent not in ('claude', 'codex'):
        return None
    executor = 'codex' if agent == 'claude' else 'claude'
    status, index = 'open', 0
    decision, decision_index = None, 0
    cancelled = False
    reports = []
    for event in events or ():
        kind = event.get('kind')
        if kind in CONVERSATION_KINDS:
            index += 1
        if kind in DECISION_KINDS and event.get('from') == 'user':
            decision, decision_index = event, index
            cancelled, reports = False, []
        elif kind == 'meta_update' and 'status' in event:
            status = event['status']
            if status == 'closed':
                cancelled = True
        elif kind in REPORT_KINDS:
            reports.append(event)
    if (status != 'open' or cancelled or decision is None
            or decision.get('review_policy') in ITERATIVE_POLICIES
            or 'antigravity' in (decision.get('participants') or ())
            or decision.get('assignee') not in (executor, 'both')):
        return None
    reports = [report for report in reports
               if type(report.get('decision_index')) is int
               and report['decision_index'] == decision_index]
    # Any result by this reviewer consumes the offer, including execution results
    # on a both-assigned decision. A needs_user review is also the single result.
    if any(report.get('from') == agent for report in reports):
        return None
    completed = [report for report in reports if report.get('from') == executor
                 and report.get('status') == 'done'
                 and report.get('report_type', 'execution') == 'execution']
    if not completed:
        return None
    return {'decision_index': decision_index, 'executor': executor,
            'decision': decision, 'report': completed[-1]}
