"""Deep-audit progress on the existing GUI tick; never an authority source."""
from pathlib import Path
import time
from types import SimpleNamespace
from traodoi_agents import format_absent_summary
from traodoi_audit import (EXCHANGE_POLICIES, REVIEW_PASS_POLICIES, REVIEW_PASS_POLICY,
    audit_state, audit_task, autostart_grant, package_digest, passed_rounds, _digest, _owner_of)
from traodoi_audit_dispatch import AuditDispatcher
from traodoi_launch_dispatch import verify_reason_text as _reason_text
from traodoi_bridge import (RuntimePaths,_app_live,_read_app,_project_state_transaction,
    canonical_project,claude_listener_observation,read_mapping)

AUDIT_LEVELS=(('1 · Thường',1),('2 · Hai đợt',2),('3 · Ba đợt',3),('N · Đến khi đạt','N'))


AUTO_START_TEXT=('Cho phép TraoDoi tự mở và bấm Start các phiên rà của việc này '
    '(khi máy rảnh có thể mở đúng chat Claude rồi trả lại màn hình như cũ)')

# CHỐT #327 (G): the warning shown with the choice in every confirmation (owner chose ON by default).
FORCE_START_TEXT=('Không chờ máy rảnh: TraoDoi tự đưa chat Claude chính lên và bấm Start kể cả khi bạn đang '
    'dùng chuột/bàn phím. Phím đang gõ, kể cả Enter hoặc phím tắt, có thể rơi vào chat Claude chính hoặc '
    'chat khác và có thể gửi tin hoặc chạy lệnh ngoài ý muốn. TraoDoi không chặn bàn phím và không hoàn tác.')


class AuditLevelChoice:
    def __init__(self,parent,scope):
        import sys
        import tkinter as tk
        from tkinter import ttk
        self.frame=tk.Frame(parent)
        tk.Label(self.frame,text='Mức rà:').pack(side='left')
        self.value=tk.StringVar(value=AUDIT_LEVELS[0][0])
        self.combo=ttk.Combobox(self.frame,name=scope+'_audit_level',textvariable=self.value,
            values=[label for label,_ in AUDIT_LEVELS],state='readonly',width=18)
        self.combo.pack(side='left',padx=(2,6))
        # SPEC V6.5 A: next to the level selector, only for levels other than 1 and only on Windows.
        self.windows=sys.platform in ('win32', 'darwin')
        self.auto=tk.BooleanVar(value=True)
        self.auto_box=tk.Checkbutton(self.frame,text='Tự Start',variable=self.auto)
        self._tip=AUTO_START_TEXT
        # CHỐT #327 (G): "Bấm ngay" sits beside Tự Start, ON by default (the owner's line in the CHỐT).
        self.force=tk.BooleanVar(value=True)
        self.force_box=tk.Checkbutton(self.frame,text='Bấm ngay',variable=self.force)
        self.value.trace_add('write',lambda *_:self._show())
        self.auto.trace_add('write',lambda *_:self._show())

    def _show(self):
        if self.windows and self.level()!=1:self.auto_box.pack(side='left',padx=(0,6))
        else:self.auto_box.pack_forget()
        if self.windows and self.level()!=1 and self.auto.get():self.force_box.pack(side='left',padx=(0,6))
        else:self.force_box.pack_forget()

    def level(self):return dict(AUDIT_LEVELS)[self.value.get()]
    def auto_start(self):
        return bool(self.auto.get()) if self.windows and self.level()!=1 else None
    def force_start(self):
        return bool(self.force.get()) if self.auto_start() is True else None
    def reset(self):
        self.value.set(AUDIT_LEVELS[0][0]);self.auto.set(True);self.force.set(True)

_PHASES=dict(execution='Chờ thực hiện',preparing='Đang chuẩn bị phiên phụ',
    pending='Đang chuẩn bị phiên phụ',ready='Phiên sẵn sàng; chờ đọc gói',
    scanning='Đang rà độc lập',comparing='Đang đối chiếu ứng viên',
    complete='Đã đạt tiêu chí rà',stopped='Đã dừng mở đợt mới; chưa hoàn tất',
    exhausted='Đã hết số đợt; chưa đạt',needs_user='Cần bạn xử lý',
    cancelled='Đã dừng do đóng hoặc đổi phạm vi',artifact_changed='Bản đã kiểm đã đổi; chưa đạt',
    failed='Mở phiên lỗi; chưa rà',uncertain='Mở/gửi chưa rõ kết quả; không tự thử lại',
    notification_failed='Đánh thức phiên rà lỗi; chờ xử lý',
    expired='Hết hạn chuẩn bị; chưa rà',needs_connection='Cần nối phiên Desktop chính',
    busy='Đang có yêu cầu mở phiên khác',blocked='Chưa thể tiếp tục',
    # SPEC V6.5 C/I: what the preparation is actually waiting for.
    awaiting_parent='Chờ phiên chính nhận yêu cầu mở phiên',
    parent_creating='Phiên chính đã nhận; đang tạo phiên/thẻ',
    awaiting_start='Chờ Start trên thẻ / chờ máy rảnh',
    awaiting_ready='Chờ phiên con báo READY',
    verifying='Đang kiểm lại phiên con',
    verify_expired='Hết hạn; chưa rà')

# Most blocking first: the overall label is the worst agent stage.
_STAGE_ORDER=('failed','uncertain','verifying','awaiting_parent','parent_creating','awaiting_start','awaiting_ready','ready')
_EXPIRABLE=('pending','ready','failed','uncertain')


def _agent_stage(agent,item):
    dispatch=item.get('dispatch') or {}
    start=dispatch.get('start') or {}
    if item['status']=='ready':return 'ready',''
    if item['status']=='failed':return 'failed',item.get('error') or ''
    if not dispatch:return 'awaiting_parent',''
    if dispatch.get('verify'):
        return 'verifying',f'Chưa xác minh được phiên {agent.title()}: {_reason_text(dispatch["verify"])}; app đang kiểm lại'
    if dispatch.get('state')=='claimed':return 'parent_creating',''
    if start.get('intent_at') is not None and not start.get('result'):return 'uncertain',item.get('error') or ''
    if start.get('result')=='invoked' or dispatch.get('session_id'):return 'awaiting_ready',''
    if agent=='claude' and dispatch.get('state') in ('uncertain','created'):
        # Bootstrap contract: a card awaiting Start is reported uncertain with session_id=null.
        if start.get('result')=='manual':
            # SPEC V6.5 B: the app could not press it safely; the owner presses Start.
            return 'awaiting_start',('Chưa tự Start được ('+str(start.get('reason') or 'không rõ')
                +'); mở đúng chat Claude rồi bấm Start trên thẻ')
        return 'awaiting_start',''
    return 'uncertain',item.get('error') or ''


def launch_view(record,now=None):
    """Read-only (status,message) for a preparation; never an authority source."""
    now=time.time() if now is None else now
    if record['status']=='cancelled':
        return 'cancelled','; '.join(item['error'] for item in record['agents'].values() if item.get('error'))
    if record['status']=='expired' or (record['status'] in _EXPIRABLE and now>=record['deadline']):
        reasons=[f'Hết hạn xác minh phiên {agent.title()}: {_reason_text(item["dispatch"]["verify"])}'
            for agent,item in record['agents'].items()
            if item['status']!='ready' and (item.get('dispatch') or {}).get('verify')]
        return ('verify_expired','; '.join(reasons)) if reasons else ('expired','')
    if record['status'] not in _EXPIRABLE:return record['status'],''
    stages={agent:_agent_stage(agent,item) for agent,item in record['agents'].items()}
    status=min((stage for stage,_ in stages.values()),key=_STAGE_ORDER.index)
    details=[text if stage=='verifying' else f'{agent.title()}: {text}'
        for agent,(stage,text) in stages.items() if text]
    return status,'; '.join(details)


def _agreed(state):
    return sum(1 for item in state['history'] if item['result']=='accepted')


def _awaited(state):
    if state['phase']=='scanning':
        committed=set(state.get('sealed_commits') or ())
        pending=[who for who in state['participants'] if who not in state['findings'] and who not in committed]
    elif state['phase']=='comparing':pending=[who for who in state['participants'] if who not in state['confirmations']]
    else:pending=[]
    return ', '.join(who.title() for who in pending)


def wake_stages(core,thread,state,*,project=None):
    """SPEC V6.5 F: per awaited auditor, queued wake vs real read; never "đã rà" from a queue."""
    stages={}
    if not state or state['phase'] not in ('scanning','comparing'):return stages
    for agent in state['participants']:
        session=(state['contexts'].get(agent) or {}).get('session_id')
        task=audit_task(state,agent,session) if session else None
        if not task:continue  # Already answered for this turn.
        read=core._audit_read_file(thread,task)
        receipt=read_mapping(read)
        if receipt and core._audit_read_receipt_matches(receipt,core._audit_read_identity(thread,task)):
            stages[agent]='đã đọc gói, chờ báo cáo'
        elif read.with_suffix('.notify.json').exists():
            if agent=='antigravity' and project:
                from traodoi_antigravity import audit_wake_status
                wake_st=audit_wake_status(RuntimePaths(Path(core.BUS)),project,session,task['task_key'])
                if wake_st.get('state') in ('failed','uncertain','cancelled'):
                    stages[agent]='đánh thức lỗi/bị hủy ('+(wake_st.get('error') or wake_st['state'])+')'
                    continue
            stages[agent]=f'đã xếp đánh thức, chờ {agent.title()} đọc gói'
        else:
            stages[agent]='chưa xếp đánh thức'
    return stages


def _presence_suffix(state):
    absent=state.get('absent') or ()
    if not absent:return ''
    total=len(state.get('group') or ()) or 3
    active=max(0,total-len(absent))
    note=format_absent_summary(absent)
    if state.get('phase')=='complete':
        return f' · đạt {active}/{total}, {note}'
    return f' · {note}'


def audit_progress(state,status=None,message='',waits=None):
    status=status or ('stopped' if state['audit_stopped'] else state['phase'])
    if waits:
        message='; '.join(f'{agent.title()}: {text}' for agent,text in waits.items())+(f' · {message}' if message else '')
    label='Thảo luận' if state['kind']=='discussion' else 'CHỐT'
    presence_note=_presence_suffix(state)
    if state.get('policy') in EXCHANGE_POLICIES:
        # SPEC V6.5 H: never call an unagreed round "delivered"; show the real exchange turn.
        turn=f" · lượt {state['exchange_revision']}" if state['phase'] in ('scanning','comparing') else ''
        current=f"Đợt {state['audit_round']}{turn} · " if state['audit_round'] else ''
        awaited=_awaited(state)
        text=(f"Rà {label} · mức {state['level']} · {current}đã thống nhất {_agreed(state)}/{state['level']} · "
            +_PHASES.get(status,status)+(f' · chờ {awaited}' if awaited else '')+presence_note)
        short=f"Rà {label} {_agreed(state)}/{state['level']} thống nhất · "+_PHASES.get(status,status)+presence_note
        return dict(scope=state['kind'],origin=state['origin'],level=state['level'],count=_agreed(state),
            audit_round=state['audit_round'],has_candidate=bool(state.get('candidate') or state.get('package')),
            status=status,summary=text,short_text=short,message=message,text=text+(f' · {message}' if message else ''),
            can_stop=not state['audit_stopped'] and state['phase'] not in
                ('complete','cancelled','stopped','needs_user','exhausted','artifact_changed'),
            can_reopen=_can_reopen(state,status))
    count=state['audit_round']
    if state['kind']=='review' and state.get('policy') in REVIEW_PASS_POLICIES:
        # SPEC 4.0.5 V2 C.3: rounds reached, apart from review attempts and repair cycles.
        count=passed_rounds(state)
        detail=(f" · lần rà {state['audit_round']}" if state['audit_round'] else '')+(
            f" · vòng sửa {state['cycle']}" if state['cycle']>1 else '')
        text=f"Rà {label} · mức {state['level']} · đã đạt {count}/{state['level']} đợt{detail} · "+_PHASES.get(status,status)+presence_note
        short=f"Rà {label} {count}/{state['level']} đạt · "+_PHASES.get(status,status)+presence_note
    else:
        text=f"Rà {label} · mức {state['level']} · đã giao {state['audit_round']} đợt · "+_PHASES.get(status,status)+presence_note
        short=f"Rà {label} {state['audit_round']}/{state['level']} · "+_PHASES.get(status,status)+presence_note
    if state['kind']=='review' and state['level']=='N':
        text+=f" · đạt liên tiếp {state['pass_streak']}/2"
        short+=f" · PASS {state['pass_streak']}/2"
    if state.get('blind_mode') in ('peer_blind', 'strict_blind'):
        from traodoi_blind import BLIND_LABELS
        text+=f" · 🔒 {BLIND_LABELS.get(state['blind_mode'], state['blind_mode'])}"
        fresh_cycle=state.get('blind_auto_fresh_cycle')
        if fresh_cycle and state.get('cycle', 1) >= fresh_cycle:
            text+=f" · 🔄 Tự làm mới ngữ cảnh (vòng {state['cycle']} >= {fresh_cycle})"
    matrix=state.get('disagreement_matrix')
    if state['kind']=='review' and state.get('phase')=='comparing' and isinstance(matrix, dict) and matrix.get('summary'):
        text+=f" · ⚖ {matrix['summary']}"
    if state.get('cycle_limit_reached') and state.get('cycle_limit_note'):
        text+=f" · ⛔ {state['cycle_limit_note']}"
    return dict(scope=state['kind'],origin=state['origin'],level=state['level'],count=count,
        audit_round=state['audit_round'],has_candidate=bool(state.get('candidate') or state.get('package')),
        status=status,summary=text,short_text=short,message=message,text=text+(f' · {message}' if message else ''),
        can_stop=not state['audit_stopped'] and state['phase'] not in
            ('complete','cancelled','stopped','needs_user','exhausted','artifact_changed'),
        can_reopen=_can_reopen(state,status))


def reopen_note(payload):
    """Owner-facing preview of "Mở lại đợt này"; shared by GUI and Telegram."""
    text=('Mở lại đợt '+str(payload['audit_round'])+' bằng yêu cầu mới: phiên con mới, thẻ mới. '
        'Không tăng số đợt hay vòng CHỐT; đợt chỉ được tính khi phiên mới sẵn sàng.')
    if payload.get('unsure'):
        text+=('\nLượt cũ của '+', '.join(agent.title() for agent in payload['unsure'])
            +' có thể đã tạo phiên/thẻ. Phiên cũ (nếu có) chỉ còn là phiên phụ cũ, không nhận việc; '
            'không bấm Start trên thẻ cũ.')
    return text


def _can_reopen(state,status):
    # SPEC V6.5 C1: offered only for an expired preparation of a running scope.
    return status in ('expired','verify_expired') and state['phase']=='preparing' and not state['audit_stopped']


def _notification_problem(state,record,*,paths=None,core=None):
    if not record or record.get('purpose')!='audit' or state['audit_stopped']:return None
    if (state['origin']!=record['audit_scope']['origin'] or state['cycle']!=record['audit_scope']['cycle']):return None
    if paths is None and core is not None:
        paths=RuntimePaths(Path(core.BUS))
    for agent in ('codex','antigravity'):
        item=record['agents'].get(agent,{})
        session=item.get('session')
        if state['phase']=='preparing' and state['audit_round']+1==record['audit_scope']['audit_round']:
            task=AuditDispatcher._first_task(record,agent,session) if session else None
        else:task=audit_task(state,agent,session)
        if core is not None and session and task:
            try:
                read=core._audit_read_file(record['work_id'],task)
                receipt=read_mapping(read)
                if receipt and core._audit_read_receipt_matches(receipt,core._audit_read_identity(record['work_id'],task)):
                    continue
            except (OSError,ValueError):
                pass
        error=(item.get('dispatch') or {}).get('audit_queue_error')
        if error:
            if not isinstance(error,dict):raise ValueError('Biên nhận lỗi đánh thức audit bị hỏng.')
            if task and error.get('task_key')==task['task_key']:
                if set(error)!={'task_key','message'} or not isinstance(error['message'],str) or not error['message'].strip():
                    raise ValueError('Biên nhận lỗi đánh thức audit không hợp lệ; không suy diễn đã đọc.')
                return error['message']
        if agent=='antigravity' and paths is not None and session and task:
            from traodoi_antigravity import audit_wake_status
            wake_st=audit_wake_status(paths,record['project'],session,task['task_key'])
            if wake_st.get('state') in ('failed','uncertain','cancelled'):
                return wake_st.get('error') or f"Đánh thức phiên rà Antigravity không thành công ({wake_st['state']}); chưa có biên nhận đọc."
    return None


def discussion_result(core,thread):
    """Explicit owner preview, including the last unaccepted finite candidate.

    The text/signature is a view of evidence, never consensus or a decision.
    Recheck file identity here without changing history or issuing another scan.
    """
    import json
    from traodoi_review_contract import verify_artifact
    state=audit_state(core._read_events(thread),'discussion')
    if (not state or state['phase']=='cancelled' or not (state['audit_stopped'] or state['phase'] in
            ('complete','exhausted','stopped','needs_user','artifact_changed'))):return None
    package=state.get('candidate') or state.get('package')
    if not package:return None
    complete=state['phase']=='complete'
    problem=''
    try:
        for artifact in package['artifacts'].values():verify_artifact(artifact)
    except (OSError,ValueError) as error:
        complete=False;problem='Bản ứng viên không còn khớp dữ liệu đã khóa: '+str(error)
    count=(f" · đã thống nhất {_agreed(state)} đợt" if state.get('policy') in EXCHANGE_POLICIES
        else f" · {state['audit_round']} đợt đã giao")
    lines=[('ĐẠT' if complete else 'CHƯA ĐẠT')+f" · Thảo luận mức {state['level']}"+count,
        _PHASES.get(state['phase'],state['phase']),
        'DẤU VÂN TAY ỨNG VIÊN\n'+package_digest(package),
        'YÊU CẦU GỐC\n'+package['request'],'SPEC ỨNG VIÊN CUỐI\n'+package['spec'],
        'BẢN ĐANG XÉT\n'+json.dumps(package['artifacts'],ensure_ascii=False,indent=2),
        'NHẬN XÉT VÀ ĐỐI CHIẾU CUỐI']
    if problem:lines.append(problem)
    for agent in state['participants']:
        finding=state['findings'].get(agent)
        confirmation=state['confirmations'].get(agent)
        lines.append(agent.title()+': '+(finding['text'] if finding else 'Chưa có nhận xét độc lập.'))
        lines.append('Xác nhận: '+(confirmation['status']+'\n'+confirmation['text'] if confirmation else 'Chưa xác nhận cùng ứng viên.'))
    if not complete:lines.append('Còn vướng theo các nhận xét/xác nhận trên. Muốn rà thêm, bạn phải chọn và giao lượt tiếp rõ ràng.')
    body='\n\n'.join(lines)
    signature=_digest(dict(origin=state['origin'],round=state['audit_round'],phase=state['phase'],body=body))
    return dict(body=body,signature=signature,complete=complete,phase=state['phase'])


def _autostart_absent_reason(events,state):
    owner=_owner_of(events,state['origin'])
    autostart_off=any(event.get('kind')=='audit_autostart' and event.get('from')=='user'
        and event.get('on') is False and event.get('origin')==state['origin'] for event in events)
    if not owner or owner.get('from')!='user' or owner.get('auto_start') is not True or autostart_off:
        return 'Tự Start đang tắt — bấm "Mở đúng chat Claude" rồi bấm Start thủ công trên thẻ'
    if state.get('presence_changed'):
        return 'Tự Start đã bị thu hồi do nhóm thành viên thay đổi — bấm "Mở đúng chat Claude" rồi bấm Start thủ công trên thẻ'
    return 'Tự Start đã bị thu hồi do phiên/kết nối thay đổi — bấm "Mở đúng chat Claude" rồi bấm Start thủ công trên thẻ'


def audit_status_lines(core,project,events,thread=None):
    """4.0.7 P3: per-scope status text for join/post. Read-only and unlocked:
    never collect, launch, retry, notify or take the project lock (post holds it)."""
    from pathlib import Path
    from traodoi_bridge import InvalidStateError,RuntimePaths
    from traodoi_launch import LaunchManager
    lines={};record=None
    for kind in ('discussion','review'):
        state=audit_state(events,kind)
        if not state:continue
        status,message=None,''
        try:
            if state['phase']=='preparing':
                if record is None:record=LaunchManager(RuntimePaths(Path(core.BUS)))._read(project) or {}
                if (record.get('purpose')=='audit' and (thread is None or record.get('work_id')==thread)
                        and record['audit_scope']['origin']==state['origin']):
                    status,message=launch_view(record)
                    if status not in ('expired','verify_expired','cancelled'):
                        # Codex 08:46 #3: name each side, so a missing Claude (#286) is visible.
                        sides='; '.join(agent.title()+': '+('đã READY' if stage=='ready' else _PHASES.get(stage,stage))
                            for agent,item in sorted(record['agents'].items())
                            for stage,_ in [_agent_stage(agent,item)])
                        message='; '.join(part for part in (sides,message) if part)
        except (OSError,ValueError,TypeError,KeyError,InvalidStateError) as error:
            status,message='blocked',type(error).__name__
        try:waits=wake_stages(core,thread,state,project=project) if status is None and thread else None
        except (OSError,ValueError,TypeError,KeyError,InvalidStateError):waits=None
        lines[kind]=audit_progress(state,status,message,waits=waits)['text']
    return lines


def audit_snapshot(core,project,events,thread=None):
    """Read-only counterpart for Telegram; never collect, launch or retry."""
    events_thread=thread
    from pathlib import Path
    from traodoi_bridge import RuntimePaths
    from traodoi_launch import LaunchManager
    result={}
    for kind in ('discussion','review'):
        state=audit_state(events,kind)
        if not state:continue
        status,message=None,''
        try:
            if state['phase'] in ('preparing','scanning','comparing'):
                record=LaunchManager(RuntimePaths(Path(core.BUS))).read(project)
                if state['phase']=='preparing' and record and record.get('purpose')=='audit' and record['audit_scope']['origin']==state['origin']:
                    status,message=launch_view(record)
                problem=_notification_problem(state,record,core=core)
                if problem:status,message='notification_failed',problem
        except (OSError,ValueError,TypeError,KeyError) as error:status,message='blocked',str(error)
        try:waits=wake_stages(core,events_thread,state,project=project) if status is None and events_thread else None
        except (OSError,ValueError,TypeError,KeyError):waits=None
        result[kind]=audit_progress(state,status,message,waits=waits)
        try:
            from traodoi_bridge import RuntimePaths
            result[kind]['auto_start']=bool(autostart_grant(events,kind,_read_app(RuntimePaths(Path(core.BUS)),project)))
        except (OSError,ValueError,TypeError,KeyError):
            result[kind]['auto_start']=False
    return result


class AuditWorkflow:
    def __init__(self,core,*,parent_notifier=None,recipient_notifier=None,autostart=None):
        from traodoi_bridge import RuntimePaths
        from pathlib import Path
        self.core=core
        self.paths=RuntimePaths(Path(core.BUS))
        self.dispatch=AuditDispatcher(self.paths,core=core)
        if autostart is None:
            from traodoi_autostart import AutoStart
            autostart=AutoStart(self.dispatch)
        self.autostart=autostart
        self.parent_notifier=parent_notifier or self._notify_parent
        self.recipient_notifier=recipient_notifier or self.dispatch.queue_recipient
        self._checked_artifacts={}

    def _observe_artifacts(self,thread,state):
        if not state or state['phase'] not in ('preparing','complete') or not state['audit_round']:return state
        key=(thread,state['kind'],state['input_digest'],state['candidate_digest'])
        if time.monotonic()<self._checked_artifacts.get(key,0):return state
        from traodoi_review_contract import verify_artifact
        with self.core._thread_write_transaction(thread):
            current=audit_state(self.core._read_events(thread),state['kind'])
            keys=('origin','input_digest','audit_round','attempt_id','cycle','candidate_digest','phase')
            if not current or any(current[key]!=state[key] for key in keys):return current
            state=current
            artifacts=(state.get('candidate') or state.get('package') or {}).get('artifacts',{}) if state['kind']=='discussion' else state['artifacts']
            try:
                for artifact in artifacts.values():verify_artifact(artifact)
            except (OSError,ValueError) as error:
                text='Bản đã kiểm không còn khớp artifact đã khóa: '+str(error)
                self.core._append(self.core._thread_path(thread),dict(kind='audit_invalidate',**{'from':'app'},
                    origin=state['origin'],audit_round=state['audit_round'],attempt_id=state['attempt_id'],
                    input_digest=state['input_digest'],observed_digest=_digest(dict(previous=state['input_digest'],error=text)),
                    text=text,at=self.core._now()))
                return audit_state(self.core._read_events(thread),state['kind'])
            self._checked_artifacts[key]=time.monotonic()+5
        return state

    def _notify_parent(self,project):
        app=_read_app(self.paths,project)
        command=self.core._shell_command([*self.core._reply_command_prefix(SimpleNamespace()),
            '--home',str(self.paths.home),'join','--as','codex','--project',str(project),
            '--session',app.get('codex_session') or ''])
        return self.dispatch.queue_codex(project,join_command=command)

    def _retire(self,project,thread,states,record):
        if not record or record.get('purpose')!='audit' or record['status'] in ('cancelled','activated','expired'):
            return
        scope=record['audit_scope'];state=states.get(scope['origin']['kind'])
        if record['work_id']!=thread:
            state=audit_state(self.core._read_events(record['work_id']),scope['origin']['kind'])
        req=self.dispatch._request(record,check=False)
        current=(state and state['origin']==scope['origin']
            and state['cycle']==scope['cycle']
            and set(state['participants'])==set(record['agents']) and (
                state['phase']=='preparing' and not state['audit_stopped']
                    and state['audit_round']+1==scope['audit_round']
                    and req.get('presence')==state.get('presence_nonce')
                or state['attempt_id']==record['request_id']))
        if not current:self.dispatch.manager.cancel(project,record['request_id'])

    def tick(self,project):
        project=canonical_project(project)
        with _project_state_transaction(self.paths,project):
            app=_read_app(self.paths,project)
            if not _app_live(app):return {}
            thread=app.get('channel')
            if not thread:return {}
            # SPEC V6.5 C: persist expiry first so a stale request never fences new work.
            self.dispatch.manager.expire_due(project)
            events=self.core._read_events(thread)
            states={kind:audit_state(events,kind) for kind in ('discussion','review')}
            for kind in states:states[kind]=self._observe_artifacts(thread,states[kind])
            for v2 in (False,True):
                self._retire(project,thread,states,self.dispatch.manager._read_active_from(project,v2=v2))
            answers={}
            for kind,state in states.items():
                if not state:continue
                status,message=None,''
                grant_now=autostart_grant(events,kind,app)
                kind_record=None
                try:
                    if state['phase']=='preparing':
                        current=self.dispatch.manager._read(project)
                        if current and current['status'] not in ('cancelled','published','activated','expired') and (
                                current.get('purpose')!='audit' or current['audit_scope']['origin']!=state['origin']):
                            status='busy'
                        elif any(
                            not app.get(agent+'_session')
                            and not (agent=='antigravity' and __import__('traodoi_antigravity').sidecar_is_live(self.paths, project=project))
                            for agent in state['participants']
                        ):
                            missing=[agent for agent in state['participants']
                                if not app.get(agent+'_session')
                                and not (agent=='antigravity' and __import__('traodoi_antigravity').sidecar_is_live(self.paths, project=project))]
                            status='needs_connection'
                            message='Thiếu kết nối trong nhóm đã chọn: '+', '.join(m.title() for m in missing)
                        else:
                            record=self.dispatch.prepare(project,thread,kind)
                            if record['status'] in ('pending','ready','uncertain') and time.time()<record['deadline']:
                                # A parent may report uncertain while its native
                                # card awaits Start. Collect identity-only READY;
                                # the persisted claim still forbids another send.
                                record=self.dispatch.collect(project,record['request_id'],reverify_ready=False)
                                item=record['agents'].get('codex',{})
                                if item.get('status')=='pending' and item.get('dispatch') is None and item.get('notification') is None:
                                    self.parent_notifier(project)
                                    record=self.dispatch.manager._read(project)
                                # SPEC V6.5 B: press the owner-granted card at most once, only when safe.
                                self.autostart.step(project,record,grant_now)
                                record=self.dispatch.manager._read(project)
                            status,message=launch_view(record)
                    # Existing issued tasks remain valid after Stop. The native
                    # dispatcher persists each notification before queueing it.
                    record=self.dispatch.manager._read(project)
                    if record and record.get('purpose')=='audit' and record['work_id']==thread:
                        item=record['agents'].get('codex',{})
                        if item.get('status')=='ready' and self.dispatch.current_task(project,'codex',item['session']):
                            self.recipient_notifier(project,item['session'])
                        agy_item=record['agents'].get('antigravity',{})
                        if agy_item.get('status')=='ready' and self.dispatch.current_task(project,'antigravity',agy_item['session']):
                            self.dispatch.queue_antigravity_recipient(project,agy_item['session'])
                        record=self.dispatch.manager._read(project)
                        if record and record.get('purpose')=='audit' and record['work_id']==thread and record['audit_scope']['origin']['kind']==kind:
                            kind_record=record
                        problem=_notification_problem(state,record,paths=self.paths,core=self.core)
                        if problem:status,message='notification_failed',problem
                except (OSError,ValueError,KeyError,TypeError) as error:
                    status,message='blocked',str(error)
                if kind_record and status=='awaiting_start' and not grant_now and not message:
                    message=_autostart_absent_reason(events,state)
                elif kind_record and status=='awaiting_parent':
                    claude_item=kind_record['agents'].get('claude') or {}
                    if claude_item and not claude_item.get('dispatch'):
                        try:obs=claude_listener_observation(self.paths,project)
                        except (OSError,ValueError):obs=''
                        if obs!='ĐANG NGHE':
                            mins=max(1,int((max(0,kind_record['deadline']-time.time())+59)//60))
                            hint=f'Claude chính chưa ở trạng thái ĐANG NGHE (còn ~{mins} phút trước hết hạn) — mở chat Claude hoặc nhắc chạy join'
                            message=f'{message}; {hint}' if message else hint
                elif status in ('expired','verify_expired'):
                    hint='Không bấm Start trên thẻ cũ — bấm "Mở lại đợt này" để tạo thẻ mới'
                    message=f'{message}; {hint}' if message else hint
                try:waits=wake_stages(self.core,thread,state,project=project) if status is None else None
                except (OSError,ValueError,TypeError,KeyError):waits=None
                answers[kind]=audit_progress(state,status,message,waits=waits)
                answers[kind]['auto_start']=bool(grant_now)
                claude_disp=((kind_record or {}).get('agents',{}).get('claude') or {}).get('dispatch') or {}
                start=claude_disp.get('start') or {}
                ready_file=claude_disp.get('ready_file')
                has_ready_or_intent=bool(ready_file and (
                    Path(ready_file).exists() or Path(ready_file).with_name('start-intent.json').exists()))
                answers[kind]['open_parent']=bool(
                    kind_record
                    and status=='awaiting_start'
                    and kind_record.get('status') in ('pending','uncertain')
                    and time.time()<kind_record.get('deadline',0)
                    and start.get('result')!='blocked'
                    and start.get('intent_at') is None
                    and not has_ready_or_intent
                    and (start.get('result')=='manual' or not answers[kind]['auto_start']))
            return answers

    def open_parent(self,project):
        """Owner button "Mở đúng chat Claude": show the parent chat only; never Start or type."""
        record=self.dispatch.manager.read(project)
        if not record or record.get('purpose')!='audit':
            raise ValueError('Không có yêu cầu mở phiên rà đang chờ.')
        return self.autostart.open_parent(record)
