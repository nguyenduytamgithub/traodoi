"""Checked audit preparation on the existing native Desktop launch transport.

These are secondary, read-only recipients. READY and queue never count a scan;
the private-read boundary appends one round after successful output. The primary
bindings, channel and ordinary message cursors are never transferred here.
"""
import copy
import math
import subprocess
import time

from traodoi_agents import AI_AGENTS, CONVERSATION_KINDS, active_work_participants, session_key, thread_participants
from traodoi_audit import _digest,audit_state,audit_task,package_digest
from traodoi_bridge import (InvalidStateError,_project_state_transaction,canonical_project,
    read_mapping,write_mapping_atomic,_read_app,_app_live,AuditWake,_compact_codex_wake)
from traodoi_launch_dispatch import LaunchDispatcher
from traodoi_review_contract import verify_artifact


class AuditDispatcher(LaunchDispatcher):
    purpose='audit'

    def __init__(self,paths,*,core):
        from traodoi_owner import OwnerActions
        super().__init__(paths,owner=OwnerActions(core))
        self.core=core

    def descriptor_file(self,request_id):
        return self.paths.home/'audit_actions'/(_digest(request_id)+'.json')

    def _round_file(self,request_id):
        return self.paths.home/'audit_actions'/(_digest(request_id)+'.round.json')

    def _owner_event(self,events,origin):
        index=0
        for event in events:
            if event.get('kind') in CONVERSATION_KINDS:
                index+=1
                if index==origin['owner_index']:
                    if (event.get('from')=='user' and _digest(event)==origin['owner_digest']
                            and event.get('owner_action_id')==origin['owner_action_id']):
                        return event
                    break
        raise InvalidStateError('Không tìm thấy thao tác chủ gốc đúng dấu vân tay audit.')

    @staticmethod
    def _package(state,owner):
        if state['kind']=='discussion' and state.get('candidate') is not None:
            return copy.deepcopy(state['candidate'])
        spec=state['request']
        if owner.get('attachments'):
            import json
            spec+='\nTệp tiêu chí đã khóa:\n'+json.dumps(owner['attachments'],ensure_ascii=False,sort_keys=True)
        return dict(request=state['request'],spec=spec,artifacts=copy.deepcopy(state['artifacts']))

    def _request(self,record,*,check=True):
        if record.get('purpose')!='audit':raise ValueError('Không phải chuẩn bị audit.')
        request=read_mapping(self.descriptor_file(record['request_id']))
        scope=record['audit_scope']
        keys={'version','request_id','project','thread','scope','level','participants','package'}
        extra=set(request)-keys
        if (not keys.issubset(set(request)) or not extra.issubset({'reopen','presence'})
                or type(request.get('version')) is not int or request['version']!=1
                or request.get('request_id')!=record['request_id'] or request.get('project')!=record['project']
                or request.get('thread')!=record['work_id'] or _digest(request.get('scope'))!=_digest(scope)
                or set(request.get('participants',[]))!=set(record['agents'])
                or _digest(request)!=record['owner_action_hash']
                or package_digest(request['package'])!=scope['input_digest']):
            raise InvalidStateError('Gói chuẩn bị audit đã đổi hoặc thiếu; không dùng đường Việc mới thay thế.')
        events=self.core._read_events(record['work_id'])
        owner=self._owner_event(events,scope['origin'])
        if 'reopen' in request and self._reopen_nonce(events,scope,request['reopen'])!=request['reopen']:
            # SPEC V6.5 C1: a nonce request exists only for a real owner-stamped reopen.
            raise InvalidStateError('Yêu cầu mở lại đợt không khớp thao tác chủ.')
        if 'presence' in request and self._presence_nonce(events,scope['origin'],request['presence'])!=request['presence']:
            raise InvalidStateError('Yêu cầu chuẩn bị đợt theo trạng thái thành viên không khớp thao tác chủ.')
        if request['level']!=owner.get('audit_level') or (
                scope['origin']['kind']=='review' and owner.get('review_contract')!='evidence_v1'):
            raise InvalidStateError('Mức/hợp đồng audit không khớp thao tác chủ gốc.')
        if check:
            self._scope(record,request,events=events)
            self._check_artifacts(request,owner)
        return request

    def _light_check(self,record,request):
        # Codex 09:03 #1: a replaced or stopped scope is not offered on the unlocked read path.
        # Current scope by fold/origin/cycle only; artifacts and attachments are not re-hashed.
        self._scope(record,request)

    def _check_artifacts(self,request,owner):
        for artifact in request['package']['artifacts'].values():verify_artifact(artifact)
        if owner.get('attachments'):
            from traodoi_attachments import validate_attachments
            validate_attachments(self.paths.home,owner['attachments'])

    def _scope(self,record,request,*,events=None):
        events=self.core._read_events(record['work_id']) if events is None else events
        state=audit_state(events,record['audit_scope']['origin']['kind'])
        scope=record['audit_scope']
        if (not state or _digest(state['origin'])!=_digest(scope['origin']) or state['audit_stopped']
                or state['cycle']!=scope['cycle'] or set(state['participants'])!=set(record['agents'])
                or (state['phase']=='preparing' and (state['audit_round']+1!=scope['audit_round']
                    or request.get('presence')!=state.get('presence_nonce')
                    or package_digest(self._package(state,self._owner_event(events,state['origin'])))!=scope['input_digest']))
                or (state['phase']=='scanning' and (state['audit_round']!=scope['audit_round']
                    or state['attempt_id']!=record['request_id'] or state['input_digest']!=scope['input_digest']))
                or state['phase'] not in ('preparing','scanning')):
            raise ValueError('Phạm vi audit đã dừng/đổi hoặc không còn đợt chuẩn bị này.')
        return state

    def _current(self,project,request_id,*,check=True):
        record=super()._current(project,request_id,check=check)
        self._scope(record,self._request(record,check=False))
        return record

    def _bootstrap_tail(self,record,agent):
        return ('Sau đó trả lời ngắn đã kiểm; chờ gói rà độc lập qua lệnh audit-read sinh sẵn. '
            'Đây là phiên phụ, không phải phiên nhận kênh chính. Không chạy join/read lịch sử kênh, '
            'không auto-bind/bind, không lấy kết luận peer trước báo cáo đầu tiên. '
            'Gói audit sau mới cấp phạm vi kiểm chỉ đọc; bootstrap này không cấp thực thi hoặc review. '
            'Đọc nguồn bằng đường dẫn tuyệt đối; không cd ra ngoài thư mục project.')

    @staticmethod
    def _card_title(attempt_id):
        return 'TraoDoi rà độc lập · '+attempt_id[:8]

    def prepare(self,project,thread,kind):
        with _project_state_transaction(self.paths,project),self.core._thread_write_transaction(thread):
            events=self.core._read_events(thread)
            if canonical_project(self.core.fold(events)['project'])!=canonical_project(project):
                raise ValueError('Việc audit thuộc dự án khác.')
            state=audit_state(events,kind)
            if not state or state['phase']!='preparing' or state['audit_stopped']:
                raise ValueError('Chưa có phạm vi chủ cho phép chuẩn bị đợt audit mới.')
            owner=self._owner_event(events,state['origin'])
            if kind=='review' and owner.get('review_contract')!='evidence_v1':
                raise ValueError('Review sâu cần hợp đồng evidence_v1 của chủ.')
            package=self._package(state,owner)
            scope=dict(origin=state['origin'],audit_round=state['audit_round']+1,
                cycle=state['cycle'],input_digest=package_digest(package))
            # SPEC V6.5 C1: after the owner's reopen, keep its nonce request instead
            # of recomputing the deterministic id that already expired.
            # 4.1.1 N8-a: after an owner member_presence_v2 change, include its nonce
            # so the new active-group descriptor never collides with a stale 3-agent id.
            reopen=self._reopen_nonce(events,scope)
            presence=state.get('presence_nonce')
            if presence is not None and self._presence_nonce(events,scope['origin'],presence)!=presence:
                presence=None
            id_scope=dict(scope)
            if reopen is not None:id_scope['reopen']=reopen
            if presence is not None:id_scope['presence']=presence
            request_id='audit-'+_digest(scope if id_scope==scope else id_scope)[:48]
            descriptor=dict(version=1,request_id=request_id,project=canonical_project(project),thread=thread,
                scope=scope,level=state['level'],participants=list(state['participants']),package=package,
                **({} if reopen is None else {'reopen':reopen}),
                **({} if presence is None else {'presence':presence}))
            path=self.descriptor_file(request_id)
            existing=read_mapping(path)
            if existing and _digest(existing)!=_digest(descriptor):
                raise InvalidStateError('Bản chuẩn bị audit cùng định danh đã đổi; không ghi đè.')
            if not existing:write_mapping_atomic(path,descriptor)
            from traodoi_audit import autostart_grant
            return self.manager.prepare(project,request_id,thread,list(state['participants']),
                owner_action_hash=_digest(descriptor),purpose='audit',audit_scope=scope,
                grant=autostart_grant(events,kind,_read_app(self.paths,project)))

    @staticmethod
    def _presence_nonce(events,origin,nonce=None):
        """Latest owner-stamped member_presence_v2 after ``origin``; else None."""
        index=0
        found=None
        for event in events:
            if not isinstance(event,dict):continue
            if event.get('kind') in CONVERSATION_KINDS:index+=1
            if index<origin['owner_index']:continue
            if (event.get('kind')=='member_presence_v2' and event.get('from')=='user'
                    and isinstance(event.get('owner_action_id'),str)
                    and isinstance(event.get('owner_action_hash'),str)):
                if nonce is None or event['owner_action_id']==nonce:
                    found=event['owner_action_id']
        return found

    @staticmethod
    def _reopen_nonce(events,scope,nonce=None):
        """Latest owner-stamped reopen for exactly this round/cycle/input; else None."""
        for event in reversed(events):
            if (event.get('kind')=='audit_reopen' and event.get('from')=='user'
                    and isinstance(event.get('owner_action_id'),str) and isinstance(event.get('owner_action_hash'),str)
                    and isinstance(event.get('origin'),dict) and _digest(event['origin'])==_digest(scope['origin'])
                    and event.get('audit_round')==scope['audit_round'] and event.get('cycle')==scope['cycle']
                    and event.get('input_digest')==scope['input_digest']
                    and (nonce is None or event['owner_action_id']==nonce)):
                return event['owner_action_id']
        return None

    def reopen_scope(self,project,thread,kind):
        """Read-only precondition of the owner's "Mở lại đợt này" (SPEC V6.5 C1)."""
        with _project_state_transaction(self.paths,project),self.core._thread_write_transaction(thread):
            return self.reopen_scope_locked(project,thread,kind)

    def reopen_scope_locked(self,project,thread,kind):
        """Caller holds the project transaction and the thread write lock."""
        events=self.core._read_events(thread)
        state=audit_state(events,kind)
        if not state or state['phase']!='preparing' or state['audit_stopped']:
            raise ValueError('Không có đợt rà đang chờ mở phiên trong phạm vi này.')
        record=self.manager._read(project)
        if (not record or record.get('purpose')!='audit' or record['status']!='expired'
                or record['work_id']!=thread
                or _digest(record['audit_scope']['origin'])!=_digest(state['origin'])
                or record['audit_scope']['cycle']!=state['cycle']
                or set(record['agents'])!=set(state['participants'])
                or record['audit_scope']['audit_round']!=state['audit_round']+1):
            raise ValueError('Chỉ mở lại được yêu cầu chuẩn bị đã hết hạn của đúng đợt hiện tại.')
        owner=self._owner_event(events,state['origin'])
        package=self._package(state,owner)
        try:
            if package_digest(package)!=record['audit_scope']['input_digest']:
                raise ValueError('nội dung rà đã khác lúc chuẩn bị')
            self._check_artifacts(dict(package=package),owner)
        except (OSError,ValueError) as error:
            raise ValueError('Phạm vi/bản rà đã đổi ('+str(error)+'); không mở lại nguyên trạng, '
                'cần thao tác mới của chủ (Thảo luận/CHỐT mới hoặc Dừng rà).') from error
        # An expired attempt is no proof that nothing was created or sent.
        unsure=sorted(agent for agent,item in record['agents'].items()
            if (item.get('dispatch') or {}).get('state') in ('created','uncertain'))
        return dict(request_id=record['request_id'],origin=state['origin'],
            audit_round=record['audit_scope']['audit_round'],cycle=state['cycle'],
            input_digest=record['audit_scope']['input_digest'],unsure=unsure)

    def prepared(self,project,thread,agent,session,*,check=True,freeze=False):
        """A virtual offer only; no event/count, input receipt or primary grant."""
        with _project_state_transaction(self.paths,project),self.core._thread_write_transaction(thread):
            return self._prepared_locked(project,thread,agent,session,check=check,freeze=freeze)

    def _template(self,record,request):
        contexts={}
        for who,item in record['agents'].items():
            dispatch=self._dispatch(record,who,item)
            proof=dispatch.get('native_proof') if dispatch else None
            if (item['status']!='ready' or not proof or proof.get('session_id')!=item['session']
                    or proof.get('bootstrap_sha256')!=dispatch['bootstrap_sha256']):
                raise InvalidStateError('Thiếu proof native/READY đầy đủ cho các bên rà.')
            keys=('session_id','bootstrap_sha256','native_transcript_sha256')
            if any(not isinstance(proof.get(key),str) for key in keys):
                raise InvalidStateError('Proof native thiếu định danh/hash transcript.')
            contexts[who]={key:proof[key] for key in keys}
        return dict(kind='audit_round',**{'from':'app'},origin=request['scope']['origin'],
            audit_round=request['scope']['audit_round'],cycle=request['scope']['cycle'],
            attempt_id=record['request_id'],package=request['package'],
            input_digest=request['scope']['input_digest'],contexts=contexts)

    def _prepared_locked(self,project,thread,agent,session,*,check=True,freeze=False):
        record=self.manager._read(project)
        if (not record or record.get('purpose')!='audit' or record['work_id']!=thread
                or record['status'] not in ('pending','ready','uncertain')):return None
        request=self._request(record,check=check)
        state=self._scope(record,request)
        if state['phase']!='preparing':return None
        self.manager._check_snapshot(project,record)
        if check:record=self.collect(project,record['request_id'])
        if record['status']!='ready':return None
        event=self._template(record,request)
        virtual=audit_state([*self.core._read_events(thread),event],state['kind'])
        task=audit_task(virtual,agent,session)
        if not task:return None
        if freeze:self._freeze_read_locked(project,thread,task)
        return dict(task=task,audit=virtual)

    def _freeze_read_locked(self,project,thread,task):
        record=self.manager._read(project,task['attempt_id'])
        request=self._request(record,check=False)
        event=self._template(record,request)
        expected=audit_task(audit_state([*self.core._read_events(thread),event],task['origin']['kind']),
            task['agent'],task['session_id'])
        if not expected or expected['task_key']!=task['task_key']:
            raise ValueError('Không khóa gói cho phiên/key audit không khớp.')
        frozen=read_mapping(self._round_file(record['request_id']))
        if frozen and _digest(frozen)!=_digest(event):
            raise InvalidStateError('Gói/proof đã đổi sau giao chưa rõ kết quả; giữ lượt để đối chiếu.')
        if not frozen:write_mapping_atomic(self._round_file(record['request_id']),event)

    def activate(self,project,thread,task):
        """Called after output, under the same locks; reconcile append/marker crash."""
        with _project_state_transaction(self.paths,project),self.core._thread_write_transaction(thread):
            return self._activate_locked(project,thread,task)

    def _activate_locked(self,project,thread,task):
        record=self.manager._read(project,task['attempt_id'])
        request=self._request(record,check=False)
        event=read_mapping(self._round_file(record['request_id']))
        if (record['work_id']!=thread or record['status'] not in ('ready','activated')
                or not event or _digest(event)!=_digest(self._template(record,request))):
            raise InvalidStateError('Thiếu gói chuẩn bị audit đúng lượt để đối chiếu việc giao.')
        events=self.core._read_events(thread)
        positions=[i for i,value in enumerate(events) if value.get('kind')=='audit_round'
            and value.get('attempt_id')==record['request_id']]
        if positions:
            if len(positions)!=1 or _digest(events[positions[0]])!=_digest(event):
                raise InvalidStateError('Lịch sử đợt audit xung đột; không gửi/ghi lại.')
            delivered=events[:positions[0]+1]
        else:
            self.manager._check_snapshot(project,record)
            self._scope(record,request,events=events)
            self._check_artifacts(request,self._owner_event(events,task['origin']))
            delivered=[*events,event]
        expected=audit_task(audit_state(delivered,task['origin']['kind']),task['agent'],task['session_id'])
        if not expected or expected['task_key']!=task['task_key']:
            raise ValueError('Offer audit đã đổi; chưa ghi đợt hay biên nhận đọc.')
        if not positions:self.core._append(self.core._thread_path(thread),event)
        if record['status']=='activated' and record.get('activation_digest')!=_digest(event):
            raise InvalidStateError('Marker giao audit không khớp event; không ghi đè.')
        if record['status']!='activated':
            record.update(status='activated',activation_digest=_digest(event))
            self.manager._save(project,record)
        return event

    def _finish_read_locked(self,project,thread,task):
        # Already-issued legacy/source fixtures may have no native launch record.
        # A real launch must reconcile its exact marker even after a crash.
        if self.manager.request_file(project,task['attempt_id']).exists():
            return self._activate_locked(project,thread,task)

    def _contains_recipient(self,record,session):
        if session in record['previous'].values():return False
        for who,item in record['agents'].items():
            dispatch=self._dispatch(record,who,item)
            ready=self._read_result(dispatch['ready_file']) if dispatch else {}
            if isinstance(ready.get('project'),str):ready['project']=canonical_project(ready['project'])
            identity=self._identity(record,who,item['attempt_id'])
            if (item.get('session')==session or dispatch and dispatch.get('session_id')==session
                    or (ready.get('session_id')==session and ready.get('bootstrap_received') is True
                        and type(ready.get('binding_revision')) is int
                        and all(ready.get(key)==value for key,value in identity.items()))):
                return True
        return False

    def _retired_recipient(self,project,session,current_id):
        # Cancelling an unissued preparation does not create an audit_round.
        # Its native children still must not become primaries after active.json
        # moves. Keep the immutable request/dispatch history instead of a cursor.
        for v2 in (False,True):
            for path in sorted((self.manager._directory(project,v2=v2)/'requests').glob('*.json')):
                raw=read_mapping(path)
                if raw.get('request_id')==current_id or (raw.get('purpose')!='audit' and 'audit_scope' not in raw):continue
                try:
                    if path!=self.manager._request_file_in(project,raw.get('request_id'),v2=v2):
                        raise InvalidStateError('Định danh tệp chuẩn bị audit cũ không khớp.')
                    record=self.manager._validate(raw,project,raw['request_id'])
                except (ValueError,KeyError) as error:
                    raise InvalidStateError('Lịch sử chuẩn bị audit cũ không hợp lệ.') from error
                if self._contains_recipient(record,session):
                    self._request(record,check=False)
                    return record['work_id']
        return None

    def route(self,project,agent,session):
        """Recognize old/current secondary SIDs before any ordinary join/bind.

        Recognition alone grants no input/review. Even a finished or stopped
        auditor must not fall through to normal channel history on a later join.
        """
        if agent not in AI_AGENTS or not session or not self.paths.home.exists():return None
        with _project_state_transaction(self.paths,project):
            record=self.manager._read(project)
            pending=None
            if record and record.get('purpose')=='audit' and self._contains_recipient(record,session):
                self._request(record,check=False)
                pending=record['work_id']
            if not pending:pending=self._retired_recipient(project,session,record.get('request_id') if record else None)
            for thread in self.core.thread_ids_for_project(project):
                events=self.core._read_events(thread)
                kinds=set()
                for event in events:
                    if event.get('kind')!='audit_round':continue
                    contexts=event.get('contexts')
                    origin=event.get('origin')
                    if (not isinstance(contexts,dict) or any(not isinstance(item,dict) for item in contexts.values())
                            or not isinstance(origin,dict) or origin.get('kind') not in ('review','discussion')):
                        raise InvalidStateError('Lịch sử định danh audit hỏng; không hạ về join/bind phiên chính.')
                    if any(item.get('session_id')==session for item in contexts.values()):kinds.add(origin['kind'])
                if not kinds and thread!=pending:continue
                for kind in ('review','discussion'):
                    state=audit_state(events,kind)
                    task=audit_task(state,agent,session)
                    if task:return dict(thread=thread,task=task)
                if thread==pending:
                    try:offer=self.prepared(project,thread,agent,session,check=False)
                    except ValueError:offer=None
                    if offer:return dict(thread=thread,task=offer['task'])
                return dict(thread=thread,task=None)
            return dict(thread=pending,task=None) if pending else None

    @staticmethod
    def _has_prepared_audit(record, thread):
        return (
            bool(record)
            and record.get('purpose') == 'audit'
            and record.get('work_id') == thread
            and record.get('status') in ('pending', 'ready', 'uncertain')
        )

    def _has_potential_task(self, project, agent, session):
        """Unlocked read-only preflight so idle pollers skip file locks."""
        try:
            app = _read_app(self.paths, project)
            thread = app.get('channel')
            if not thread:
                return None, False
            events = self.core._read_events(thread)
            for kind in ('review', 'discussion'):
                if audit_task(audit_state(events, kind), agent, session):
                    return app, True
            if self._has_prepared_audit(self.manager._read(project), thread):
                return app, True
            return app, False
        except (InvalidStateError, OSError, ValueError):
            return None, True

    def current_task(self,project,agent,session):
        """Cheap current-scope lookup for the existing listener/GUI tick."""
        _, potential = self._has_potential_task(project, agent, session)
        if not potential:
            return None
        with _project_state_transaction(self.paths,project):
            thread=_read_app(self.paths,project).get('channel')
            if not thread:return None
            events=self.core._read_events(thread)
            for kind in ('review','discussion'):
                state=audit_state(events,kind)
                task=audit_task(state,agent,session)
                if task:return dict(thread=thread,task=task)
            if not self._has_prepared_audit(self.manager._read(project), thread):
                return None
            try:offer=self.prepared(project,thread,agent,session,check=False)
            except ValueError:offer=None
            return dict(thread=thread,task=offer['task']) if offer else None

    def _wake_bubble(self,project,thread,task):
        from types import SimpleNamespace
        command=self.core._audit_read_command(SimpleNamespace(agent=task['agent'],session=task['session_id'],
            project=canonical_project(project)),thread,task)
        if not command:raise InvalidStateError('Không tạo được lệnh đọc audit đúng phiên.')
        native=self.core._audit_read_command(SimpleNamespace(agent=task['agent'],session=task['session_id'],
            project=canonical_project(project)),thread,task,powershell=True)
        if task['agent']=='antigravity':
            instructions=('TraoDoi audit: đây là đầu vào phần mềm, không phải tin chủ mới. '
                'Chỉ nhận gói rà độc lập được chủ cho phép qua lệnh dưới, đúng phiên phụ; '
                'không bind/auto-bind hoặc đọc lịch sử/kết luận peer trước báo cáo đầu của mình. '
                'Bootstrap/wake không cấp thực thi, CHỐT hay REWORK; lệnh đọc phát phạm vi chỉ đọc '
                'và các lệnh báo cáo đang hợp lệ. Không đổi command hoặc gửi lại khi kết quả chưa rõ.\n'
                'Lấy nguyên TRAODOI_AUDIT_READ_COMMAND trực tiếp từ tệp UTF-8 và chạy nguyên một lần; '
                'không thêm cờ, không pipe và không bọc shell. Nếu audit-read đã bắt đầu hoặc kết quả chưa rõ '
                'thì không tự gửi lại.\n'
                'TRAODOI_AUDIT_READ_COMMAND='+command+'\n')
            from traodoi_antigravity import compact_antigravity_wake
            return compact_antigravity_wake(self.paths,instructions,operation='audit-read',project=project)
        instructions=('TraoDoi audit: đây là đầu vào phần mềm, không phải tin chủ mới. '
            'Chỉ nhận gói rà độc lập được chủ cho phép qua lệnh dưới, đúng phiên phụ; '
            'không bind/auto-bind hoặc đọc lịch sử/kết luận peer trước báo cáo đầu của mình. '
            'Bootstrap/wake không cấp thực thi, CHỐT hay REWORK; lệnh đọc phát phạm vi chỉ đọc '
            'và các lệnh báo cáo đang hợp lệ. Không đổi command hoặc gửi lại khi kết quả chưa rõ.\n'
            'Lấy nguyên lệnh đọc gói do app sinh từ tệp UTF-8 bằng công cụ: trong tool PowerShell trên Windows '
            'dùng TRAODOI_AUDIT_READ_POWERSHELL_COMMAND làm toàn bộ command; shell khác dùng '
            'TRAODOI_AUDIT_READ_COMMAND; không gõ lại hay giải mã payload EncodedCommand. Lệnh gõ sai và chắc chắn '
            'chưa gọi audit-read không phải đã chạy lệnh gốc: lấy lại nguyên chuỗi gốc và chỉ chạy '
            'lệnh gốc một lần. Nếu audit-read đã bắt đầu hoặc kết quả chưa rõ thì không tự gửi lại.\n')
        if native:instructions+=self.core._audit_powershell_guidance()+'TRAODOI_AUDIT_READ_POWERSHELL_COMMAND='+native+'\n'
        instructions+='TRAODOI_AUDIT_READ_COMMAND='+command+'\n'
        return _compact_codex_wake(self.paths,instructions,operation='audit-read')

    def _notification(self,project,thread,task):
        identity=dict(project=canonical_project(project),thread=thread,task_key=task['task_key'],
            agent=task['agent'],session_id=task['session_id'],role=task['role'])
        path=self.core._audit_read_file(thread,task).with_suffix('.notify.json')
        notified=read_mapping(path)
        if notified and (set(notified)!={'identity','at','bubble'}
                or _digest(notified['identity'])!=_digest(identity)
                or type(notified['at']) not in (int,float) or not math.isfinite(notified['at'])
                or notified['bubble']!=self._wake_bubble(project,thread,task)):
            raise InvalidStateError('Biên nhận đánh thức audit hỏng; không gửi lại hoặc nhận đầu vào khác.')
        return path,identity,notified

    @staticmethod
    def _first_task(record,agent,session):
        task=copy.deepcopy(record['audit_scope'])
        task.update(attempt_id=record['request_id'],agent=agent,session_id=session,role='first',authority='read_only')
        task['task_key']=_digest([task,None])
        return task

    def _native_context_options(self,record,agent,session):
        # Rebuild from the immutable scope even after a partial native write
        # temporarily withdrew READY. This is identity, never a read grant.
        task=self._first_task(record,agent,session)
        _,_,notified=self._notification(record['project'],record['work_id'],task)
        return dict(software_input=notified['bubble']) if notified else {}

    def _skip_reverify_ready(self,record,agent,item,dispatch):
        if (record.get('purpose')!='audit' or item.get('status')!='ready'
                or not item.get('session') or not dispatch.get('native_proof')
                or dispatch['native_proof'].get('session_id')!=item['session']):
            return False
        task=self._first_task(record,agent,item['session'])
        try:
            _,_,notified=self._notification(record['project'],record['work_id'],task)
        except (OSError,ValueError):
            return False
        return bool(notified)

    def _proof_to_store(self,record,agent,proof):
        frozen=read_mapping(self._round_file(record['request_id']))
        if not frozen:return proof
        # Fresh native validation has just succeeded. Preserve the original
        # pre-output snapshot rather than changing an uncertain packet's event
        # whenever this same native transcript appends legitimate tool output.
        previous=record['agents'][agent]['dispatch'].get('native_proof')
        if (not previous or set(previous)!=set(proof)
                or any(previous[key]!=value for key,value in proof.items() if key!='native_transcript_sha256')):
            raise InvalidStateError('Định danh native đã đổi sau khóa gói audit; không thay proof.')
        snapshot=copy.deepcopy(record)
        for item in snapshot['agents'].values():
            old=item.get('dispatch',{}).get('native_proof') or {}
            item.update(status='ready',session=old.get('session_id'))
        if _digest(frozen)!=_digest(self._template(snapshot,self._request(record,check=False))):
            raise InvalidStateError('Gói/proof audit đã khóa không khớp trạng thái gốc.')
        return previous

    def take_wake(self,project,agent,session):
        """Persist the exact controlled input before any native wake/queue."""
        app, potential = self._has_potential_task(project, agent, session)
        if not potential:
            return None
        if app is not None and not _app_live(app):
            return None
        with _project_state_transaction(self.paths,project):
            if not _app_live(_read_app(self.paths,project)):return None
            offer=self.current_task(project,agent,session)
            if not offer:return None
            thread,task=offer['thread'],offer['task']
            read=self.core._audit_read_file(thread,task)
            previous=read_mapping(read)
            if previous:
                if not self.core._audit_read_receipt_matches(previous,self.core._audit_read_identity(thread,task)):
                    raise InvalidStateError('Biên nhận đọc audit không khớp task; không ghi đè.')
                return None
            path,identity,notified=self._notification(project,thread,task)
            if notified:return None
            bubble=self._wake_bubble(project,thread,task)
            write_mapping_atomic(path,dict(identity=identity,at=time.time(),bubble=bubble))
            return AuditWake(canonical_project(project),thread,session,task['task_key'],bubble)

    def queue_recipient(self,project,session,*,executable=None,runner=None):
        from traodoi_bridge import resolve_codex_executable
        with _project_state_transaction(self.paths,project):
            executable=executable or resolve_codex_executable()
            if not executable:return False
            wake=self.take_wake(project,'codex',session)
            if not wake:return False
            try:
                from traodoi_codex_queue import start_codex_queue
                start_codex_queue([executable,'queue','--thread',session,'--message',wake.bubble],
                    home=self.paths.home, attempt=dict(kind='audit', project=str(project),
                        session=session, task_key=wake.task_key), runner=runner or subprocess.Popen,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            except OSError:
                record=self.manager._read(project)
                record['agents']['codex']['dispatch']['audit_queue_error']=dict(task_key=wake.task_key,
                    message='Không gọi được tin đánh thức phiên rà; chưa có biên nhận đọc. Không tự thử lại.')
                self.manager._save(project,record)
                return False  # Persisted notification prevents an automatic retry.
            return True  # Queue invocation only; not native input/read/delivery proof.

    def queue_antigravity_recipient(self,project,session):
        from traodoi_antigravity import queue_antigravity_audit_wake, sidecar_is_live
        with _project_state_transaction(self.paths,project):
            record=self.manager._read(project)
            app=_read_app(self.paths,project)
            wake=self.take_wake(project,'antigravity',session)
            if not wake:return False
            scope=copy.deepcopy(record.get('audit_scope')) if record else None
            attempt_id=record['request_id'] if record else None
            events=self.core._read_events(wake.channel)
            group=active_work_participants(events)
            if record and isinstance(record.get('agents'),dict):
                group=tuple(a for a in AI_AGENTS if a in group or a in record['agents'])
            primary_sessions={session_key(agent):app.get(session_key(agent)) for agent in group}
            queue_antigravity_audit_wake(
                self.paths,project,wake.channel,session,wake.task_key,wake.bubble,
                scope=scope,attempt_id=attempt_id,
                binding_revision=app.get('binding_revision',0),
                antigravity_binding_revision=app.get('antigravity_binding_revision',0),
                primary_session=app.get('antigravity_session'),
                primary_sessions=primary_sessions,
            )
            if not sidecar_is_live(self.paths,project=project):
                record=self.manager._read(project)
                if record and 'antigravity' in record.get('agents',{}) and record['agents']['antigravity'].get('dispatch'):
                    record['agents']['antigravity']['dispatch']['audit_queue_error']=dict(
                        task_key=wake.task_key,
                        message='Antigravity Sidecar chưa chạy cho dự án này để đánh thức phiên rà; chưa có biên nhận đọc.')
                    self.manager._save(project,record)
                return False
            return True

    def claude_child_wait(self,project,session,*,token=None):
        try:
            with _project_state_transaction(self.paths,project):
                record=self.manager._read(project)
                if not record or record.get('purpose')!='audit':return None
                self._request(record,check=False)
                app=_read_app(self.paths,project)
                if any(app.get(key)!=value for key,value in record['previous'].items()):return None
                # SPEC V6.5 F1: after activation, a same-SID human refresh of the primary raises
                # binding_revision without changing the receiver pair; the auditor keeps waiting.
                # Before activation the revision snapshot stays strict (launch fence, A/B).
                if record['status']!='activated' and app.get('binding_revision',0)!=record['binding_revision']:
                    return None
                if record['status']=='activated' and not _app_live(app):return None
                state=audit_state(self.core._read_events(record['work_id']),record['audit_scope']['origin']['kind'])
                if (state and state['phase'] in ('scanning','comparing') and state['attempt_id']==record['request_id']
                        and state['contexts'].get('claude',{}).get('session_id')==session):
                    item=record['agents']['claude'];dispatch=self._dispatch(record,'claude',item)
                    if not dispatch:return None
                    current=dict(self._identity(record,'claude',item['attempt_id']),session_id=session,
                        bootstrap_sha256=dispatch['bootstrap_sha256'],claimed_at=dispatch['claimed_at'])
                    return current if token is None or token==current else None
                self._scope(record,self._request(record,check=False))
                return super().claude_child_wait(project,session,token=token)
        except (ValueError,OSError,InvalidStateError):return None
