"""Owner actions shared by desktop and the authenticated Telegram adapter.

This is not a remote authentication endpoint. Only the desktop dispatcher may
apply queued requests after checking the live window and paired Telegram owner.
"""
from contextlib import contextmanager, redirect_stdout
from contextvars import ContextVar
import hashlib
import io
import json
from pathlib import Path
import re
import secrets
import sys
from types import SimpleNamespace

from traodoi_agents import (AGENT_DISPLAY, AI_AGENTS, DECISION_KINDS, LEGACY_AI_AGENTS,
    MESSAGE_KINDS, PRESENCE_KINDS, absent_participants, active_work_participants,
    derive_reviewers, encode_event_assignee, normalize_group, parse_assignees,
    resolve_assignee_for_group, session_key, thread_participants, uses_antigravity,
    work_participants)
from traodoi_bridge import canonical_project, read_mapping, write_mapping_atomic, InvalidStateError
from traodoi_suffixes import append_suffix, load_setting

PLANS = ('Codex', 'Claude', 'Antigravity', 'Kết hợp cả hai', 'Kết hợp cả ba', 'Tôi tự quyết')
_PLAN_AGENT = {
    'Codex': 'codex',
    'Claude': 'claude',
    'Antigravity': 'antigravity',
}
ASSIGNEES = {
    'Codex': 'codex',
    'Claude': 'claude',
    'Antigravity': 'antigravity',
    'Cả hai': 'both',
    'Claude + Antigravity': 'claude+antigravity',
    'Codex + Antigravity': 'codex+antigravity',
    'Cả ba': 'all',
    'Cả nhóm': 'group',
    'Chưa giao - chỉ ghi nhận': 'none',
}


def plan_valid_for_group(plan, participants) -> bool:
    """Return True iff ``plan`` belongs to ``participants`` (fail-closed)."""
    if plan not in PLANS:
        return False
    group = normalize_group(participants)
    if group is None:
        return False
    if plan == 'Tôi tự quyết':
        return True
    if plan == 'Kết hợp cả hai':
        return len(group) == 2
    if plan == 'Kết hợp cả ba':
        return len(group) == 3
    agent = _PLAN_AGENT.get(plan)
    return bool(agent and agent in group)


def decision_plan_choices(participants) -> tuple[str, ...]:
    """Ordered valid 'LÀM THEO' choices for ``participants``; legacy Claude+Codex keeps Codex first."""
    group = normalize_group(participants) or LEGACY_AI_AGENTS
    if group == LEGACY_AI_AGENTS:
        return ('Codex', 'Claude', 'Kết hợp cả hai', 'Tôi tự quyết')
    agents = tuple(AGENT_DISPLAY[a] for a in group)
    combined = ('Kết hợp cả ba',) if len(group) == 3 else ('Kết hợp cả hai',)
    return (*agents, *combined, 'Tôi tự quyết')


def default_decision_plan(participants) -> str:
    """Default 'LÀM THEO' choice: legacy Claude+Codex stays 'Codex'; other groups use first agent."""
    return decision_plan_choices(participants)[0]


def decision_assignee_choices(participants) -> tuple[str, ...]:
    """Ordered valid 'GIAO CHO' choices for ``participants``; legacy Claude+Codex keeps Codex first."""
    group = normalize_group(participants) or LEGACY_AI_AGENTS
    if group == LEGACY_AI_AGENTS:
        return ('Codex', 'Claude', 'Cả hai', 'Cả nhóm', 'Chưa giao - chỉ ghi nhận')
    agents = tuple(AGENT_DISPLAY[a] for a in group)
    extras = tuple(
        label for label, token in ASSIGNEES.items()
        if label not in agents and resolve_assignee_for_group(token, group) is not None
    )
    return (*agents, *extras)


def default_decision_assignee(participants) -> str:
    """Default 'GIAO CHO' choice: legacy Claude+Codex stays 'Codex'; other groups use first agent."""
    return decision_assignee_choices(participants)[0]
LAUNCH_MODE_AGENTS = {
    'current': (),
    'claude': ('claude',),
    'codex': ('codex',),
    'antigravity': ('antigravity',),
    'both': ('claude', 'codex'),
    'claude+codex': ('claude', 'codex'),
    'claude+antigravity': ('claude', 'antigravity'),
    'codex+antigravity': ('codex', 'antigravity'),
    'all': ('claude', 'codex', 'antigravity'),
}


def launch_mode_agents(mode):
    return list(LAUNCH_MODE_AGENTS.get(mode, ()))


ACTIONS = frozenset(('chat', 'discussion', 'decision', 'new', 'close', 'reopen', 'allow', 'extend', 'autonomy', 'audit_stop',
    'audit_reopen', 'audit_autostart', 'member_presence', 'blind_reveal_early', 'review_cycles_extend'))
_STAMP = ContextVar('traodoi_owner_action', default=None)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()


def stamp_event(path, record):
    """Stamp the persisted event itself, so lost output cannot replay an action."""
    if isinstance(record, dict) and record.get('blind_commit_sha256'):
        return record
    stamp = _STAMP.get()
    if not stamp:
        return record
    kind = record.get('kind') if isinstance(record, dict) else None
    if any(k in stamp for k in ('blind_mode', 'blind_auto_fresh_cycle', 'max_auto_cycles', 'convergence_gate')):
        is_blind_target = (
            (kind in MESSAGE_KINDS and record.get('from') == 'user' and record.get('owner_intent') == 'discussion')
            or (kind in DECISION_KINDS and record.get('from') == 'user')
        )
        is_decision_target = (kind in DECISION_KINDS and record.get('from') == 'user')
        filtered = dict(stamp)
        if not is_blind_target:
            filtered.pop('blind_mode', None)
            filtered.pop('blind_auto_fresh_cycle', None)
        if not is_decision_target:
            filtered.pop('max_auto_cycles', None)
            filtered.pop('convergence_gate', None)
        return {**record, **filtered}
    return {**record, **stamp}


def chat_payload(body, *, discussion=False, setting=None):
    if not isinstance(body, str) or not body.strip():
        raise ValueError('Nhập nội dung trước khi gửi.')
    if not discussion:
        return body.strip()
    for prefix in ('[THẢO LUẬN]\r\n', '[THẢO LUẬN]\n', '[THẢO LUẬN] ', '[THẢO LUẬN]'):
        if body.startswith(prefix):
            body = body[len(prefix):]
            break
    setting = setting or {'text': '', 'enabled': False}
    return '[THẢO LUẬN]\n' + append_suffix(body, setting['text'], enabled=setting['enabled'])


def decision_payload(body, plan, assignee, setting, *, participants=None):
    if plan not in PLANS or assignee not in ASSIGNEES:
        raise ValueError('Phương án hoặc người được giao (assignee) không hợp lệ.')
    if participants is not None:
        if not plan_valid_for_group(plan, participants):
            raise ValueError('Phương án đã chọn không thuộc nhóm tham gia đã chọn.')
        if resolve_assignee_for_group(ASSIGNEES[assignee], participants) is None:
            raise ValueError('Người được giao không thuộc nhóm tham gia đã chọn.')
    if not isinstance(body, str) or not body.strip():
        raise ValueError('Nhập lý do / phạm vi trước khi chốt.')
    return ('LÀM THEO: phương án của ' + plan + '\nGIAO CHO: ' + assignee + '\n\n'
            + append_suffix(body, setting['text'], enabled=setting['enabled']))


def control_revision(events):
    # Agent replies/reports must not invalidate an owner's pending chat.
    controls = [e for e in events or []
                if e.get('kind') in ('meta', 'meta_update', *DECISION_KINDS, 'audit_stop', 'blind_reveal_v1',
                                     'review_cycles_extend', *PRESENCE_KINDS)]
    latest = next((e for e in reversed(events or [])
                   if e.get('kind') in MESSAGE_KINDS and e.get('from') == 'user'), {})
    intent = latest.get('owner_intent','chat')
    if latest.get('audit_level',1)!=1 or latest.get('blind_mode'):
        intent=[intent,latest.get('audit_level',1),latest.get('blind_mode'),latest.get('owner_action_id')]
    return digest([controls, intent])


class OwnerActions:
    def __init__(self, core):
        self.core = core

    def _state(self, project, thread):
        if not isinstance(thread, str) or not re.fullmatch(r'[\w-]{1,180}', thread):
            raise ValueError('Mã công việc không hợp lệ.')
        events = self.core._read_events(thread)
        if events is None:
            raise ValueError('Không tìm thấy công việc.')
        state = self.core.fold(events)
        if canonical_project(state['project']) != project:
            raise ValueError('Công việc thuộc dự án khác; hãy chọn lại.')
        return state

    def _resolve_participants(self, project, action, *, state=None, participants=None,
                              launch_mode='current', assignee=None):
        """Resolve frozen per-work participants without EVER expanding from bindings or mutating an existing work."""
        if action == 'new':
            if participants is not None:
                group = normalize_group(participants)
                if group is None:
                    raise ValueError('Nhóm tham gia không hợp lệ; chọn đúng 1 trong 4 nhóm hợp lệ.')
                return group
            launch_agents = tuple(launch_mode_agents(launch_mode))
            if len(launch_agents) >= 2:
                return launch_agents
            return LEGACY_AI_AGENTS
        frozen = work_participants(state.get('events') if state is not None else None, fallback=LEGACY_AI_AGENTS)
        if participants is not None:
            requested = normalize_group(participants)
            if requested is None:
                raise ValueError('Nhóm tham gia không hợp lệ; chọn đúng 1 trong 4 nhóm hợp lệ.')
            if requested != frozen:
                raise ValueError('Không thể đổi nhóm tham gia trong công việc đang có; hãy mở "Việc mới" để chọn nhóm khác.')
        return frozen

    def _unfinished_chot_assignees(self, state):
        from traodoi_review import iterative_state
        workflow = iterative_state(state.get('events', ()))
        if workflow:
            if workflow['phase'] not in ('complete', 'cancelled', 'stopped', 'exhausted', 'artifact_changed'):
                return tuple(workflow.get('assignees') or ())
            return ()
        return tuple(self.core.pending_report_agents(state))

    def _validate_member_presence(self, project, state, agent, on):
        if agent not in AI_AGENTS or type(on) is not bool:
            raise ValueError('Thành viên hoặc trạng thái tạm vắng không hợp lệ.')
        events = state.get('events', ())
        base = work_participants(events, fallback=LEGACY_AI_AGENTS)
        if len(base) < 3:
            raise ValueError('Công tắc Tạm vắng chỉ dùng cho công việc 3 thành viên (Cả ba).')
        absent = set(absent_participants(events, fallback=LEGACY_AI_AGENTS))
        currently_active = agent not in absent
        if on == currently_active:
            raise ValueError(
                f"{AGENT_DISPLAY[agent]} đã ở trạng thái {'đang tham gia' if on else 'tạm vắng'}."
            )
        if not on:
            if len(base) - len(absent | {agent}) < 2:
                raise ValueError('Luôn cần ít nhất 2 thành viên hoạt động; không thể tắt thêm.')
            if agent in self._unfinished_chot_assignees(state):
                raise ValueError(
                    f'Không thể đặt {AGENT_DISPLAY[agent]} tạm vắng vì đang là người được giao của CHỐT chưa hoàn tất.'
                )
        elif agent == 'antigravity':
            from traodoi_autonomy import require_antigravity_runtime_ready
            require_antigravity_runtime_ready(
                self.core.BUS, project,
                antigravity_config_dir=getattr(self.core, 'ANTIGRAVITY_CONFIG_DIR', None),
            )

    def _presence_impact_lines(self, state, agent, on):
        from traodoi_audit import audit_state
        from traodoi_review import iterative_state
        events = state.get('events', ())
        lines = []
        has_active_audit = False
        if not on:
            workflow = iterative_state(events)
            if workflow and not workflow.get('audit') and workflow['phase'] == 'review' and agent in workflow.get('reviewers', ()):
                if agent in workflow.get('reviews', {}):
                    lines.append(
                        f'{AGENT_DISPLAY[agent]} đã nộp review ở vòng hiện tại nên bản review đó vẫn được giữ; '
                        f'tạm vắng áp dụng từ vòng/đợt tiếp theo.'
                    )
                else:
                    lines.append(
                        f'Đang chờ review của {AGENT_DISPLAY[agent]}: bỏ yêu cầu của {AGENT_DISPLAY[agent]} cho đợt hiện tại '
                        f'(nếu bên còn lại đã đạt sẽ hoàn tất với nhãn đạt 2/3, {AGENT_DISPLAY[agent]} tạm vắng).'
                    )
            for scope_kind, scope_label in (('discussion', 'Thảo luận'), ('review', 'CHỐT')):
                audit = audit_state(events, scope_kind)
                if audit and audit['phase'] not in ('cancelled', 'stopped', 'needs_user', 'complete', 'exhausted', 'artifact_changed'):
                    has_active_audit = True
                    lines.append(
                        f'Đang chạy rà độc lập {scope_label}: bỏ yêu cầu của {AGENT_DISPLAY[agent]} cho đợt hiện tại '
                        f'(đợt đủ người còn lại sẽ kết thúc sạch; đợt dở dang sẽ hủy và mở đợt chuẩn bị mới trên nhóm đang hoạt động).'
                    )
        else:
            lines.append(
                f'Bật lại {AGENT_DISPLAY[agent]} sẽ có hiệu lực từ lượt trao đổi và đợt rà/CHỐT tiếp theo; không đổi kết quả đợt đã xong.'
            )
            for scope_kind in ('discussion', 'review'):
                audit = audit_state(events, scope_kind)
                if audit and audit['phase'] not in ('cancelled', 'stopped', 'needs_user', 'complete', 'exhausted', 'artifact_changed'):
                    has_active_audit = True
        if has_active_audit:
            lines.append('Quyền tự Start của đợt rà đang chạy sẽ chuyển về Start tay.')
        return lines

    def prepare(self, project, thread, action, *, body='', plan=None, assignee=None,
                on=True, discussion=False, action_id=None, attachments=None, launch_mode='current',
                launch_source='local',audit_level=1,audit_scope=None,auto_start=None,
                launch_auto_start=None,force_start=None,participants=None,agent=None,
                blind_mode='off',blind_auto_fresh_cycle=None,blind_scope=None,
                max_auto_cycles=None,convergence_gate=None,add_cycles=None,
                accept_stop=False,clear_churn=False):
        if action not in ACTIONS:
            raise ValueError('Thao tác không được hỗ trợ.')
        if launch_mode not in LAUNCH_MODE_AGENTS:
            raise ValueError('Lựa chọn phiên Desktop không hợp lệ.')
        if launch_source not in ('local','telegram'):
            raise ValueError('Nguồn yêu cầu mở phiên không hợp lệ.')
        if action != 'new' and launch_mode != 'current':
            raise ValueError('Chỉ Việc mới được chọn mở phiên Desktop.')
        project = canonical_project(project)
        action_id = action_id or secrets.token_hex(16)
        if not isinstance(action_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', action_id):
            raise ValueError('Mã thao tác không hợp lệ.')
        req = dict(action_id=action_id, action=action, project=project, thread=thread,
                   payload={}, expected={}, confirmation='', requires_confirmation=False)
        state = None
        if action == 'autonomy':
            from traodoi_autonomy import read_policy
            if type(on) is not bool:
                raise ValueError('Trạng thái chủ động không hợp lệ.')
            req['policy_revision'] = read_policy(self.core.BUS, project)['revision']
            req['requires_confirmation'] = True
        elif action == 'new':
            req['thread'] = 'remote-' + digest([project, action_id])[:24]
            self._capture_replacing(req)
        else:
            state = self._state(project, thread)
            req['expected'][thread] = control_revision(state['events'])
            if action == 'reopen':
                self._capture_replacing(req)
        selected_participants = None
        if action in ('chat', 'discussion', 'new', 'decision'):
            selected_participants = self._resolve_participants(
                project, action, state=state, participants=participants,
                launch_mode=launch_mode, assignee=assignee if action == 'decision' else None,
            )
            if action == 'new' and launch_mode != 'current':
                if any(agent not in selected_participants for agent in launch_mode_agents(launch_mode)):
                    raise ValueError('Phiên mở mới nằm ngoài nhóm tham gia đã chọn; hãy chọn rõ nhóm chứa phiên đó.')
            if action == 'new' and uses_antigravity(selected_participants):
                from traodoi_autonomy import require_antigravity_runtime_ready
                require_antigravity_runtime_ready(
                    self.core.BUS, project,
                    antigravity_config_dir=getattr(self.core, 'ANTIGRAVITY_CONFIG_DIR', None),
                )
        elif participants is not None:
            raise ValueError('Thao tác này không nhận lựa chọn nhóm tham gia.')
        if action == 'reopen' and uses_antigravity(active_work_participants(state.get('events') if state else None, fallback=LEGACY_AI_AGENTS)):
            from traodoi_autonomy import require_antigravity_runtime_ready
            require_antigravity_runtime_ready(
                self.core.BUS, project,
                antigravity_config_dir=getattr(self.core, 'ANTIGRAVITY_CONFIG_DIR', None),
            )
        kind = ('discussion' if action == 'discussion' or (action == 'new' and discussion)
                else 'decision' if action == 'decision' else None)
        from traodoi_audit import normalize_level
        audit_level=normalize_level(audit_level)
        resolved_assignees = ()
        resolved_reviewers = ()
        active_decision_group = selected_participants
        effective_plan = plan
        effective_assignee = assignee
        if action == 'decision':
            active_decision_group = active_work_participants(
                state.get('events') if state else None,
                fallback=selected_participants,
            )
            if effective_plan is None:
                effective_plan = default_decision_plan(active_decision_group)
            if effective_assignee is None:
                effective_assignee = default_decision_assignee(active_decision_group)
            if effective_plan not in PLANS or effective_assignee not in ASSIGNEES:
                raise ValueError('Phương án hoặc người được giao (assignee) không hợp lệ.')
            if not plan_valid_for_group(effective_plan, active_decision_group):
                raise ValueError('Phương án đã chọn không thuộc nhóm đang hoạt động.')
            assignee_token = ASSIGNEES[effective_assignee]
            resolved_assignees = resolve_assignee_for_group(assignee_token, active_decision_group)
            if resolved_assignees is None:
                raise ValueError('Người được giao không thuộc nhóm đang hoạt động hoặc đang tạm vắng.')
            resolved_reviewers = derive_reviewers(resolved_assignees, selected_participants)
        if audit_level!=1 and (kind is None or (kind=='decision' and not resolved_assignees)):
            raise ValueError('Mức rà sâu chỉ dành cho Thảo luận hoặc CHỐT giao agent.')
        from traodoi_blind import normalize_auto_fresh_cycle, normalize_blind_mode
        blind_mode_norm = 'off'
        blind_fresh_norm = None
        if blind_mode not in (None, '', 'off'):
            if kind == 'discussion':
                blind_mode_norm = normalize_blind_mode(blind_mode, scope='discussion')
            elif kind == 'decision':
                if not resolved_assignees:
                    raise ValueError('Rà mù CHỐT chỉ dành cho CHỐT giao agent thực hiện.')
                blind_mode_norm = normalize_blind_mode(blind_mode, scope='review')
                blind_fresh_norm = normalize_auto_fresh_cycle(blind_auto_fresh_cycle)
            else:
                raise ValueError('Chế độ rà mù chỉ áp dụng cho Thảo luận hoặc CHỐT giao agent.')
        elif blind_auto_fresh_cycle is not None:
            normalize_auto_fresh_cycle(blind_auto_fresh_cycle)
        setting = load_setting(self.core.BUS, kind, self.core.DISCUSSION_REQUIREMENTS) if kind else None
        if kind:
            req['suffix'] = {'kind': kind, 'revision': digest(setting)}
        from traodoi_attachments import validate_attachments
        records = validate_attachments(self.core.BUS, attachments if attachments is not None else [])
        if records and action not in ('chat', 'discussion', 'new', 'decision'):
            raise ValueError('Thao tác này không nhận tệp đính kèm.')
        if records and action in ('chat', 'discussion', 'new') and isinstance(body, str) and not body.strip():
            body = 'Tệp đính kèm'
        if action in ('chat', 'discussion', 'new'):
            req['payload'] = dict(text=chat_payload(body, discussion=kind == 'discussion', setting=setting),
                                  discussion=kind == 'discussion', title=body[:48],
                                  participants=list(selected_participants))
        elif action == 'decision':
            doer_display = effective_assignee
            if effective_assignee == 'Cả nhóm':
                from traodoi_agents import format_group_label
                doer_display = format_group_label(active_decision_group) or effective_assignee
            event_assignee = encode_event_assignee(resolved_assignees, selected_participants)
            req['payload'] = dict(
                text=decision_payload(body, effective_plan, effective_assignee, setting,
                                      participants=active_decision_group),
                assignee=event_assignee,
                assignees=list(resolved_assignees),
                reviewers=list(resolved_reviewers),
                participants=list(selected_participants),
                active_participants=list(active_decision_group),
                plan=effective_plan,
                doer=doer_display,
                doer_choice=effective_assignee,
            )
            req['requires_confirmation'] = True
        elif action == 'member_presence':
            self._validate_member_presence(project, state, agent, on)
            req['payload'] = dict(
                agent=agent,
                active=on,
                impact=self._presence_impact_lines(state, agent, on),
            )
            req['requires_confirmation'] = True
        elif action in ('allow', 'autonomy'):
            if type(on) is not bool:
                raise ValueError('Trạng thái trao đổi không hợp lệ.')
            req['payload'] = {'on': on}
        elif action == 'close':
            req['requires_confirmation'] = bool(self.core.pending_report_agents(state))
        elif action == 'audit_stop':
            from traodoi_audit import audit_state
            if audit_scope not in ('discussion','review'):
                raise ValueError('Chọn đúng audit Thảo luận hoặc CHỐT để dừng.')
            audit=audit_state(state['events'],audit_scope)
            if not audit or audit['phase'] in ('cancelled','stopped','complete') or audit['audit_stopped']:
                raise ValueError('Không có audit đang chạy trong phạm vi này.')
            req['payload']={'scope':audit_scope,'origin':audit['origin']}
        elif action == 'audit_autostart':
            # SPEC V6.5 A: the owner turns the auto-Start grant off for the running scope.
            from traodoi_audit import audit_state
            if audit_scope not in ('discussion','review') or on is not False:
                raise ValueError('Chỉ tắt được quyền tự Start của audit Thảo luận hoặc CHỐT đang chạy.')
            audit=audit_state(state['events'],audit_scope)
            if (not audit or audit['audit_stopped'] or audit['phase'] in
                    ('cancelled','stopped','complete','exhausted','needs_user','artifact_changed')):
                raise ValueError('Không có audit đang chạy trong phạm vi này.')
            req['payload']={'scope':audit_scope,'origin':audit['origin'],'on':False}
            req['requires_confirmation']=True
        elif action == 'audit_reopen':
            # SPEC V6.5 C1: one owner step, checked against the current expired request.
            if audit_scope not in ('discussion','review'):
                raise ValueError('Chọn đúng audit Thảo luận hoặc CHỐT để mở lại đợt.')
            from traodoi_audit_dispatch import AuditDispatcher
            from traodoi_bridge import RuntimePaths
            found=AuditDispatcher(RuntimePaths(Path(self.core.BUS)),core=self.core).reopen_scope(project,thread,audit_scope)
            req['payload']={'scope':audit_scope,**found}
            req['requires_confirmation']=True
        elif action == 'blind_reveal_early':
            from traodoi_blind import active_blind
            if blind_scope is not None and blind_scope not in ('discussion', 'review'):
                raise ValueError('Phạm vi mở sớm rà mù không hợp lệ.')
            active = active_blind(state['events'], scope=blind_scope)
            if not active:
                raise ValueError('Không có đợt rà mù nào đang khóa kín để mở sớm.')
            req['payload'] = {
                'blind_id': active['blind_id'],
                'scope': active['scope'],
                'origin': dict(active['origin']),
                'committed_agents': list(active['committed_agents']),
                'waiting_agents': list(active['waiting_agents']),
            }
            req['requires_confirmation'] = True
        elif action == 'review_cycles_extend':
            from traodoi_review import iterative_state
            wf = iterative_state(state['events'])
            if not wf:
                raise ValueError('Không có CHỐT đang hoạt động để gia hạn hoặc chấp nhận.')
            chosen = sum(bool(x) for x in (add_cycles is not None, accept_stop, clear_churn))
            if chosen != 1:
                raise ValueError('Chọn đúng một thao tác: thêm vòng (+N), chấp nhận dừng, hoặc tiếp tục sau cảnh báo churn.')
            payload_ext = {'decision_index': wf['decision_index']}
            if wf.get('audit'):
                payload_ext['origin'] = dict(wf['audit']['origin'])
            if accept_stop:
                if wf['phase'] not in ('needs_user', 'execution', 'review', 'audit_preparing', 'audit_scanning', 'comparing'):
                    raise ValueError('CHỐT hiện tại không ở trạng thái có thể chấp nhận dừng.')
                payload_ext['accept_stop'] = True
            elif clear_churn:
                if wf['phase'] != 'needs_user' or not wf.get('churn_paused'):
                    raise ValueError('CHỐT hiện tại không đang tạm dừng vì cảnh báo phình diff (churn).')
                payload_ext['clear_churn'] = True
            else:
                if isinstance(add_cycles, bool) or not isinstance(add_cycles, int) or not (1 <= add_cycles <= 10):
                    raise ValueError('Số vòng thêm phải từ 1 đến 10.')
                if wf['phase'] != 'needs_user' or not wf.get('cycle_limit_reached'):
                    raise ValueError('Chỉ gia hạn vòng khi CHỐT đang tạm dừng vì chạm trần vòng review tự động.')
                payload_ext['add_cycles'] = add_cycles
            req['payload'] = payload_ext
            req['requires_confirmation'] = True
        if kind == 'decision' and resolved_assignees and max_auto_cycles is not None:
            from traodoi_review import normalize_max_auto_cycles
            cap = normalize_max_auto_cycles(max_auto_cycles)
            if cap is not None:
                req['payload']['max_auto_cycles'] = cap
                req['payload']['convergence_gate'] = True if convergence_gate is None else bool(convergence_gate)
        elif kind == 'decision' and resolved_assignees and convergence_gate is True:
            req['payload']['convergence_gate'] = True
        if blind_mode_norm != 'off':
            req['payload']['blind_mode'] = blind_mode_norm
            if kind == 'decision':
                req['payload']['blind_auto_fresh_cycle'] = blind_fresh_norm
        if audit_level!=1:
            req['payload']['audit_level']=audit_level
            has_agy = uses_antigravity(selected_participants)
            if kind=='discussion':
                # SPEC V6.5 H / 4.1.0 Option A: exchange_v2 prevents legacy readers from downgrading AGY groups.
                from traodoi_audit import EXCHANGE_POLICY, EXCHANGE_POLICY_V2
                req['payload']['discussion_policy']=EXCHANGE_POLICY_V2 if has_agy else EXCHANGE_POLICY
            elif kind=='decision' and audit_level in (2,3):
                # SPEC 4.0.5 V2 C / 4.1.0 Option A: pass_rounds_v2 prevents legacy readers from downgrading AGY groups.
                from traodoi_audit import REVIEW_PASS_POLICY, REVIEW_PASS_POLICY_V2
                req['payload']['audit_review_policy']=REVIEW_PASS_POLICY_V2 if has_agy else REVIEW_PASS_POLICY
            if sys.platform in ('win32', 'darwin'):
                # SPEC V6.5 A: new operations default to ON; the flag is in the fingerprint.
                if auto_start is not None and type(auto_start) is not bool:
                    raise ValueError('Lựa chọn tự Start không hợp lệ.')
                req['payload']['auto_start']=True if auto_start is None else auto_start
                # CHỐT #327 (G): "Bấm ngay" only from a caller that shows the choice and its warning
                # (the desktop preview); absent means the safe idle path. In the fingerprint.
                if force_start is not None and type(force_start) is not bool:
                    raise ValueError('Lựa chọn Bấm ngay không hợp lệ.')
                if force_start is not None and req['payload']['auto_start'] is True:
                    req['payload']['force_start']=force_start
        if records:
            req['payload']['attachments'] = records
        if launch_mode != 'current':
            from traodoi_bridge import RuntimePaths, _app_live, _project_state_transaction, _read_app
            from traodoi_session_lock import check_launch_allowed
            paths = RuntimePaths(Path(self.core.BUS))
            with _project_state_transaction(paths, project):
                app = _read_app(paths, project)
                if not _app_live(app):
                    raise ValueError('Cửa sổ dự án chưa sẵn sàng; giữ bản nháp và kết nối cũ.')
                check_launch_allowed(paths, project, launch_mode_agents(launch_mode))
                snap_keys = ['channel', 'claude_session', 'codex_session', 'binding_revision']
                if uses_antigravity(selected_participants) or 'antigravity' in launch_mode_agents(launch_mode) or 'antigravity_session' in app:
                    snap_keys.extend(('antigravity_session', 'antigravity_binding_revision'))
                req['launch_snapshot'] = {
                    key: app.get(key, 0 if key in ('binding_revision', 'antigravity_binding_revision') else None)
                    for key in snap_keys
                }
            req['payload']['launch_mode'] = launch_mode
            req['payload']['draft_text'] = body
            req['payload']['launch_source'] = launch_source
            if 'claude' in launch_mode_agents(launch_mode) and sys.platform in ('win32', 'darwin'):
                # SPEC 4.0.3 M2: New Work's own auto-Start flag, apart from the audit
                # auto_start. New operations default to ON; it is in the fingerprint.
                if launch_auto_start is not None and type(launch_auto_start) is not bool:
                    raise ValueError('Lựa chọn tự Start phiên mới không hợp lệ.')
                req['payload']['launch_auto_start'] = True if launch_auto_start is None else launch_auto_start
            req['requires_confirmation'] = True
        req['confirmation'] = secrets.token_hex(16)
        req['fingerprint'] = self._fingerprint(req)
        return req

    def _primary_pair(self, project, participants=None):
        from traodoi_bridge import RuntimePaths, _read_app
        app = _read_app(RuntimePaths(Path(self.core.BUS)), project)
        group = normalize_group(participants) if participants is not None else LEGACY_AI_AGENTS
        if group is None:
            group = LEGACY_AI_AGENTS
        return {session_key(agent): app.get(session_key(agent)) for agent in group}

    def _primary_revisions(self, project, participants=None):
        from traodoi_bridge import RuntimePaths, _read_app
        app = _read_app(RuntimePaths(Path(self.core.BUS)), project)
        group = normalize_group(participants) if participants is not None else LEGACY_AI_AGENTS
        revs = {'binding_revision': app.get('binding_revision', 0)}
        if group and uses_antigravity(group):
            revs['antigravity_binding_revision'] = app.get('antigravity_binding_revision', 0)
        return revs

    @staticmethod
    def _fingerprint(req):
        return digest({k: v for k, v in req.items() if k not in ('fingerprint', 'confirmation')})

    def _capture_replacing(self, req):
        ids = self.core.active_thread_ids(req['project'], exclude=req['thread'])
        req['replacing'] = ids
        for thread in ids:
            req['expected'][thread] = control_revision(self._state(req['project'], thread)['events'])
        req['requires_confirmation'] = bool(ids)

    def _check(self, req, *, attachments=True):
        """attachments=False skips only re-hashing attachments (SPEC 4.0.3 M2: a light display check)."""
        for thread, revision in req['expected'].items():
            state = self._state(req['project'], thread)
            if control_revision(state['events']) != revision:
                raise ValueError('Điều phối đã thay đổi; giữ bản nháp và chọn/xem trước lại.')
        suffix = req.get('suffix')
        if suffix and digest(load_setting(self.core.BUS, suffix['kind'], self.core.DISCUSSION_REQUIREMENTS)) != suffix['revision']:
            raise ValueError('Hậu tố đã thay đổi; hãy xem trước lại nội dung sẽ gửi.')
        if req['action'] == 'autonomy':
            from traodoi_autonomy import read_policy
            if read_policy(self.core.BUS, req['project'])['revision'] != req['policy_revision']:
                raise ValueError('Quyền dự án đã thay đổi; hãy xem trước lại.')
        elif req['action'] != 'new':
            state = self._state(req['project'], req['thread'])
            if state['status'] == 'closed' and req['action'] != 'reopen':
                raise ValueError('Việc đã đóng; hãy mở lại trước khi thao tác.')
            if req['action'] == 'extend':
                raise ValueError('Trao đổi không giới hạn lượt, không cần thêm lượt. Hãy mở lại Cấu hình.')
            if req['action'] in ('chat', 'discussion', 'decision'):
                frozen = work_participants(state.get('events'), fallback=LEGACY_AI_AGENTS)
                req_group = normalize_group(req['payload'].get('participants'))
                if req_group is not None and req_group != frozen:
                    raise ValueError('Không thể đổi nhóm tham gia trong công việc đang có; hãy mở "Việc mới" để chọn nhóm khác.')
            if req['action'] == 'member_presence':
                self._validate_member_presence(req['project'], state, req['payload'].get('agent'), req['payload'].get('active'))
            if req['action'] == 'reopen' and uses_antigravity(active_work_participants(state.get('events'), fallback=LEGACY_AI_AGENTS)):
                from traodoi_autonomy import require_antigravity_runtime_ready
                require_antigravity_runtime_ready(
                    self.core.BUS, req['project'],
                    antigravity_config_dir=getattr(self.core, 'ANTIGRAVITY_CONFIG_DIR', None),
                )
        elif req['action'] == 'new':
            req_group = normalize_group(req['payload'].get('participants')) or LEGACY_AI_AGENTS
            if uses_antigravity(req_group):
                from traodoi_autonomy import require_antigravity_runtime_ready
                require_antigravity_runtime_ready(
                    self.core.BUS, req['project'],
                    antigravity_config_dir=getattr(self.core, 'ANTIGRAVITY_CONFIG_DIR', None),
                )
        if attachments:
            from traodoi_attachments import validate_attachments
            validate_attachments(self.core.BUS, req['payload'].get('attachments', []))
        if 'launch_snapshot' in req:
            from traodoi_bridge import RuntimePaths, _app_live, _read_app
            from traodoi_session_lock import check_launch_allowed
            paths = RuntimePaths(Path(self.core.BUS))
            app = _read_app(paths, req['project'])
            current = {
                key: app.get(key, 0 if key in ('binding_revision', 'antigravity_binding_revision') else None)
                for key in req['launch_snapshot']
            }
            if not _app_live(app) or current != req['launch_snapshot']:
                raise ValueError('Dự án/việc/kết nối đã thay đổi; giữ nháp và xem trước lại.')
            check_launch_allowed(paths, req['project'], launch_mode_agents(req['payload'].get('launch_mode', 'current')))

    def _stage_launch(self, req):
        """Persist the confirmed preview; readiness alone cannot publish owner work."""
        from traodoi_bridge import RuntimePaths, _project_state_transaction
        from traodoi_launch import LaunchManager, launch_grant
        paths = RuntimePaths(Path(self.core.BUS))
        action_file = paths.home / 'launch_actions' / (digest(req['action_id']) + '.json')
        with _project_state_transaction(paths, req['project']):
            self._check(req)
            stored = read_mapping(action_file)
            if stored and stored != {'request': req}:
                raise ValueError('Bản xem trước mở phiên đã đổi/hỏng; không tự gửi lại.')
            if not stored:
                write_mapping_atomic(action_file, {'request': req})
            mode = req['payload']['launch_mode']
            agents = launch_mode_agents(mode)
            manager = LaunchManager(paths)
            # SPEC 4.0.3 M2: the grant of exactly this confirmation, or none when OFF.
            record = manager.prepare(req['project'], req['action_id'],
                req['thread'], agents, owner_action_hash=req['fingerprint'], grant=launch_grant(req))
            if record['status'] != 'cancelled':
                manager._check_snapshot(req['project'], record)
        status = 'preparing' if record['status'] == 'pending' else record['status']
        messages = {'preparing': 'Đang chuẩn bị phiên Desktop; giữ bản nháp và việc cũ.',
                    'ready': 'Các phiên đã sẵn sàng; chưa công bố việc hoặc chuyển kết nối.',
                    'failed': 'Có phiên mở lỗi; giữ bản nháp và kết nối cũ.',
                    'uncertain': 'Kết quả mở phiên chưa rõ; cần đối chiếu, không tự gửi lại.',
                    'cancelled': 'Đã hủy chuẩn bị phiên; giữ bản nháp và việc cũ.'}
        return dict(status=status, action_id=req['action_id'], thread=req['thread'],
                    request_id=record['request_id'], action_file=str(action_file),
                    message=messages[status])

    def _receipt(self, req):
        if req['action'] == 'autonomy':
            return None
        events = self.core._read_events(req['thread']) or []
        if not events:
            return None
        action = req['action']
        if action == 'new' and req['payload'].get('launch_mode', 'current') != 'current':
            from traodoi_bridge import RuntimePaths
            from traodoi_launch import LaunchManager
            launch = LaunchManager(RuntimePaths(Path(self.core.BUS))).read(req['project'], req['action_id'])
            if launch.get('status') != 'published' or launch.get('owner_action_hash') != req['fingerprint']:
                return None
        if action in ('new', 'reopen'):
            target = Path(self.core._thread_path(req['thread'])).resolve()
            for recovery in Path(self.core.BUS).glob('replacement-recovery-*.json'):
                value = read_mapping(recovery)
                if Path(value.get('target', '')).resolve() == target:
                    return None  # A surviving target is not proof rollback succeeded.
            for replaced in req.get('replacing', []):
                if not any(e.get('kind') == 'meta_update' and e.get('status') == 'closed'
                           and e.get('owner_action_id') == req['action_id']
                           and e.get('owner_action_hash') == req['fingerprint']
                           for e in self.core._read_events(replaced) or []):
                    return None
        for index, event in enumerate(events, 1):
            if event.get('owner_action_id') != req['action_id']:
                continue
            if event.get('owner_action_hash') != req['fingerprint']:
                raise ValueError('Mã thao tác đã dùng với nội dung khác.')
            kind = event.get('kind')
            primary = ((action in ('chat', 'discussion', 'new') and kind in MESSAGE_KINDS and event.get('from') == 'user')
                or (action == 'decision' and kind in DECISION_KINDS and event.get('from') == 'user')
                or (action == 'audit_stop' and kind == 'audit_stop' and event.get('from')=='user'
                    and event.get('origin')==req['payload']['origin'])
                or (action == 'audit_reopen' and kind == 'audit_reopen' and event.get('from')=='user'
                    and event.get('request_id')==req['payload']['request_id'])
                or (action == 'audit_autostart' and kind == 'audit_autostart' and event.get('from')=='user'
                    and event.get('origin')==req['payload']['origin'])
                or (action == 'member_presence' and kind == 'member_presence_v2' and event.get('from')=='user'
                    and event.get('agent')==req['payload']['agent']
                    and event.get('active') is req['payload']['active'])
                or (action == 'blind_reveal_early' and kind == 'blind_reveal_v1'
                    and event.get('blind_id') == req['payload']['blind_id'])
                or (action == 'review_cycles_extend' and kind == 'review_cycles_extend'
                    and event.get('from') == 'user'
                    and event.get('decision_index') == req['payload']['decision_index'])
                or (kind == 'meta_update' and (
                    (action == 'close' and event.get('status') == 'closed')
                    or (action == 'reopen' and event.get('status') == 'open')
                    or (action == 'allow' and ('debate_allowed' in event or 'debate_allowed_v2' in event))
                    or (action == 'extend' and 'max_rounds' in event))))
            if primary:
                return dict(status='saved', action_id=req['action_id'], thread=req['thread'],
                            event_index=index, message='Đã lưu vào công việc.')
        return None

    def publish_launch(self, req, *, confirmation=None):
        if req.get('action') != 'new' or req.get('payload', {}).get('launch_mode', 'current') == 'current':
            return dict(status='rejected', message='Không phải yêu cầu mở phiên Desktop mới.')
        return self.execute(req, confirmation=confirmation, _publish_launch=True)

    def retry_launch_publication(self, req, *, confirmation=None):
        """Explicit owner retry after a saved rollback proof; never launch again."""
        base = dict(action_id=req.get('action_id'),thread=req.get('thread'))
        def result(status,message): return dict(base,status=status,message=message)
        if (req.get('action') != 'new' or req.get('payload',{}).get('launch_mode','current') == 'current'
                or req.get('fingerprint') != self._fingerprint(req)):
            return result('rejected','Không phải yêu cầu mở phiên đã khóa.')
        if not secrets.compare_digest(str(confirmation or ''),str(req.get('confirmation',''))):
            return result('needs_confirmation','Xác nhận thử lưu lại; các phiên sẵn sàng được giữ nguyên.')
        journal = Path(self.core.BUS)/'owner_actions'/(digest(req['action_id'])+'.json')
        with self.core._history_write_lock('owner-action:'+req['action_id']):
            try:
                saved = read_mapping(journal)
                if saved.get('fingerprint') != req['fingerprint'] or saved.get('state') != 'rolled_back':
                    return result('rejected','Chưa có bằng chứng hoàn tác; không tự gửi/lưu lại.')
                self._check(req)
                staged = self._stage_launch(req)
                if staged['status'] != 'ready':
                    return staged
                journal.unlink()
            except (ValueError,SystemExit,InvalidStateError) as error:
                return result('rejected',str(error))
            except OSError:
                return result('uncertain','Không đối chiếu được lần lưu cũ; chưa thử lại.')
        return self.publish_launch(req,confirmation=confirmation)

    def execute(self, req, *, confirmation=None, _publish_launch=False):
        base = dict(action_id=req.get('action_id'), thread=req.get('thread'))
        def result(status, message):
            return dict(base, status=status, message=message)
        if req.get('action') not in ACTIONS or req.get('fingerprint') != self._fingerprint(req):
            return result('rejected', 'Nội dung thao tác đã thay đổi; hãy xem trước lại.')
        if req.get('requires_confirmation') and not secrets.compare_digest(str(confirmation or ''), req['confirmation']):
            return result('needs_confirmation', 'Kiểm tra nội dung và xác nhận thao tác.')
        journal = Path(self.core.BUS) / 'owner_actions' / (digest(req['action_id']) + '.json')
        with self.core._history_write_lock('owner-action:' + req['action_id']):
            try:
                old = read_mapping(journal)
                if old and old.get('fingerprint') != req['fingerprint']:
                    return result('rejected', 'Mã thao tác đã dùng với nội dung khác.')
                if _publish_launch:
                    recovered = self.core.recover_launch_replacement(req)
                    if recovered and recovered['status'] == 'uncertain':
                        return result('uncertain',recovered['message'])
                    if recovered and recovered['status'] == 'rolled_back':
                        answer = result('rejected','Đã phục hồi việc/kết nối cũ; giữ nháp và xác nhận lại trước khi thử lưu.')
                        write_mapping_atomic(journal,{'fingerprint':req['fingerprint'],'state':'rolled_back','result':answer})
                        return answer
                receipt = self._receipt(req)
                if receipt:
                    return receipt
                if old:
                    return old.get('result') or result('uncertain', 'Thao tác trước chưa có biên nhận; cần đối chiếu, không tự gửi lại.')
                self._check(req)
                if req['action'] == 'new' and req['payload'].get('launch_mode', 'current') != 'current':
                    staged = self._stage_launch(req)
                    if not _publish_launch or staged['status'] != 'ready':
                        return staged
            except (ValueError, SystemExit, InvalidStateError) as exc:
                return result('rejected', str(exc))
            except OSError:
                return result('uncertain', 'Không đọc được trạng thái thao tác; chưa gửi lại.')
            write_mapping_atomic(journal, {'fingerprint': req['fingerprint'], 'state': 'applying'})
            stamp={'owner_action_id': req['action_id'], 'owner_action_hash': req['fingerprint']}
            req_participants = req['payload'].get('participants')
            if req_participants and req['action'] in ('discussion', 'new', 'decision'):
                stamp['participants'] = list(req_participants)
            if req['payload'].get('audit_level',1)!=1:
                stamp['audit_level']=req['payload']['audit_level']
            if req['payload'].get('blind_mode') and req['payload']['blind_mode'] != 'off':
                stamp['blind_mode'] = req['payload']['blind_mode']
                if 'blind_auto_fresh_cycle' in req['payload']:
                    stamp['blind_auto_fresh_cycle'] = req['payload']['blind_auto_fresh_cycle']
            if 'max_auto_cycles' in req['payload']:
                stamp['max_auto_cycles'] = req['payload']['max_auto_cycles']
            if 'convergence_gate' in req['payload']:
                stamp['convergence_gate'] = req['payload']['convergence_gate']
            if req['payload'].get('discussion_policy'):
                stamp['discussion_policy']=req['payload']['discussion_policy']
            if req['payload'].get('audit_review_policy'):
                stamp['audit_review_policy']=req['payload']['audit_review_policy']
            if 'auto_start' in req['payload']:
                # SPEC V6.5 A / 4.1.0: pin sessions for every active member; for groups
                # including Antigravity also pin binding revisions on the owner event while
                # keeping legacy 2-agent owner events 100% 4.0.10-compatible.
                pin_group = req_participants
                if req['action'] in ('discussion', 'decision') and req.get('thread'):
                    pin_group = list(active_work_participants(
                        self._state(req['project'], req['thread'])['events'],
                        fallback=tuple(req_participants or LEGACY_AI_AGENTS),
                    ))
                stamp['auto_start']=req['payload']['auto_start']
                stamp['auto_start_pair']=self._primary_pair(req['project'], pin_group)
                if pin_group and 'antigravity' in pin_group:
                    stamp['auto_start_revisions']=self._primary_revisions(req['project'], pin_group)
            elif req['action'] == 'audit_reopen' and req.get('thread'):
                from traodoi_audit import _owner_of, audit_state
                from traodoi_bridge import RuntimePaths, _read_app
                reopen_events = self._state(req['project'], req['thread'])['events']
                reopen_state = audit_state(reopen_events, req['payload']['scope'])
                reopen_owner = _owner_of(reopen_events, reopen_state['origin']) if reopen_state else None
                if (reopen_state and not reopen_state['audit_stopped']
                        and not reopen_state.get('presence_changed')
                        and reopen_owner and reopen_owner.get('from') == 'user'
                        and reopen_owner.get('auto_start') is True
                        and reopen_owner.get('auto_start_revisions') is not None
                        and not any(
                            ev.get('kind') == 'audit_autostart' and ev.get('from') == 'user'
                            and ev.get('on') is False and ev.get('origin') == reopen_state['origin']
                            for ev in reopen_events
                        )):
                    pin_group = reopen_state.get('origin_active') or reopen_state.get('group') or reopen_state['participants']
                    expected_pair = reopen_owner.get('auto_start_pair')
                    app_state = _read_app(RuntimePaths(Path(self.core.BUS)), req['project'])
                    if (isinstance(expected_pair, dict)
                            and set(expected_pair) == {session_key(agent) for agent in pin_group}
                            and all(app_state.get(k) == v for k, v in expected_pair.items())):
                        stamp['auto_start_revisions'] = self._primary_revisions(req['project'], pin_group)
            if 'force_start' in req['payload']:
                stamp['force_start']=req['payload']['force_start']
            token = _STAMP.set(stamp)
            try:
                with redirect_stdout(io.StringIO()):
                    applied = self._apply(req, launch=True) if _publish_launch else self._apply(req)
                answer = applied or self._receipt(req) or result('uncertain', 'Chưa tìm được biên nhận lưu; cần đối chiếu.')
            except (OSError, ValueError, SystemExit) as exc:
                try:
                    answer = self._receipt(req)
                except (OSError, ValueError):
                    answer = None
                if answer is None:
                    answer = result('uncertain' if isinstance(exc, OSError) else 'rejected', str(exc))
            finally:
                _STAMP.reset(token)
            try:
                write_mapping_atomic(journal, {'fingerprint': req['fingerprint'], 'state': 'finished', 'result': answer})
            except OSError:
                pass  # The actual event receipt remains authoritative.
            return answer

    def _apply(self, req, *, launch=False):
        c, p, action = self.core, req['payload'], req['action']
        args = SimpleNamespace(thread=req['thread'], by='user', sender='user', file=None,
                               attachments=p.get('attachments', []),
                               _owner_guard=lambda: self._check(req))
        if action == 'autonomy':
            from traodoi_bridge import RuntimePaths, _project_state_transaction
            with _project_state_transaction(RuntimePaths(Path(c.BUS)), req['project']):
                self._check(req)
                c.cmd_autonomy(SimpleNamespace(by='user', project=req['project'], on=p['on']))
            return dict(status='saved', action_id=req['action_id'], thread=req['thread'],
                        message='Đã lưu quyền chủ động theo dự án.')
        if action in ('chat', 'discussion'):
            args.text, args.agree, args.discussion = p['text'], False, p['discussion']
            args.participants = p.get('participants')
            if p.get('blind_mode') and p['blind_mode'] != 'off':
                args.blind_mode = p['blind_mode']
            c.cmd_post(args)
        elif action == 'decision':
            args.text, args.assignee, args.review_until_done = p['text'], p['assignee'], True
            args.review_contract = 'evidence_v1'
            args.participants = p.get('participants')
            if p.get('blind_mode') and p['blind_mode'] != 'off':
                args.blind_mode = p['blind_mode']
                if 'blind_auto_fresh_cycle' in p:
                    args.blind_auto_fresh_cycle = p['blind_auto_fresh_cycle']
            if 'max_auto_cycles' in p:
                args.max_auto_cycles = p['max_auto_cycles']
            if 'convergence_gate' in p:
                args.convergence_gate = p['convergence_gate']
            c.cmd_decide(args)
        elif action == 'review_cycles_extend':
            args.add_cycles = p.get('add_cycles')
            args.accept = bool(p.get('accept_stop'))
            args.clear_churn = bool(p.get('clear_churn'))
            c.cmd_review_extend(args)
        elif action == 'blind_reveal_early':
            args.scope = p.get('scope')
            args.blind_id = p.get('blind_id')
            c.cmd_blind_reveal_early(args)
        elif action == 'audit_stop':
            args.scope,args.origin=p['scope'],p['origin']
            c.cmd_audit_stop(args)
        elif action == 'audit_autostart':
            args.scope,args.origin=p['scope'],p['origin']
            c.cmd_audit_autostart(args)
        elif action == 'audit_reopen':
            args.scope,args.expected_reopen=p['scope'],{key:value for key,value in p.items() if key!='scope'}
            c.cmd_audit_reopen(args)
        elif action == 'member_presence':
            args.agent, args.active = p['agent'], p['active']
            c.cmd_member_presence(args)
        elif action == 'new':
            args.title, args.id, args.text = p['title'], req['thread'], p['text']
            args.max_rounds = args.decider = None
            args.debate, args.project, args.from_gui = False, req['project'], True
            args.discussion = p['discussion']
            args.participants = p.get('participants')
            if p.get('blind_mode') and p['blind_mode'] != 'off':
                args.blind_mode = p['blind_mode']
            if launch:
                args._launch = dict(request_id=req['action_id'], owner_action_hash=req['fingerprint'])
            c.cmd_new(args, replacing=req['replacing'])
        elif action == 'reopen':
            c.cmd_reopen(args, replacing=req['replacing'])
        elif action == 'close':
            c.cmd_close(args)
        elif action == 'allow':
            args.on = p['on']
            c.cmd_allow(args)
        elif action == 'extend':
            args.rounds = 3
            c.cmd_extend(args)
