"""Request-scoped native dispatch; software bootstraps grant identity checks only."""
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import time

from traodoi_agents import AI_AGENTS
from traodoi_bridge import (InvalidStateError, _project_state_transaction, _read_app, canonical_project,
    read_mapping, write_mapping_atomic)
from traodoi_launch import LaunchManager, LaunchExpired
from traodoi_launch_native import (CLAUDE_CARD_BACKGROUND, inspect_antigravity_permission_state,
    verify_antigravity_desktop_context, verify_claude_desktop_context, verify_codex_desktop_context)
from traodoi_owner import LAUNCH_MODE_AGENTS, digest, launch_mode_agents

DESKTOP_LAUNCH_MODES=(('Phiên hiện tại','current'),('Claude mới','claude'),
                      ('Codex mới','codex'),('Antigravity mới','antigravity'),
                      ('Cả hai mới','both'),('Claude + Antigravity mới','claude+antigravity'),
                      ('Codex + Antigravity mới','codex+antigravity'),('Cả ba mới','all'))


def desktop_launch_modes_for_group(participants):
    """Filter DESKTOP_LAUNCH_MODES to labels whose launch agents belong to ``participants``."""
    from traodoi_agents import LEGACY_AI_AGENTS, normalize_group
    group = normalize_group(participants) or LEGACY_AI_AGENTS
    return tuple(
        (label, mode) for label, mode in DESKTOP_LAUNCH_MODES
        if all(agent in group for agent in launch_mode_agents(mode))
    )

# SPEC 4.0.3 M2: same wording on Desktop and Telegram; shown only for modes that open Claude.
LAUNCH_AUTO_START_TEXT=('Cho phép TraoDoi tự bấm Start thẻ phiên Claude mới của việc này '
    '(khi máy rảnh có thể mở đúng chat Claude rồi trả lại màn hình như cũ)')


class LaunchAutoStartChoice:
    """SPEC 4.0.3 M2: the New Work "Tự Start" box, only on Windows and only for modes with Claude."""
    def __init__(self,parent,mode_var,*,after=None):
        import sys
        import tkinter as tk
        self.windows=sys.platform in ('win32', 'darwin')
        self.mode_var,self.after=mode_var,after
        self.auto=tk.BooleanVar(value=True)
        self.box=tk.Checkbutton(parent,text='Tự Start',variable=self.auto)
        mode_var.trace_add('write',lambda *_:self._show())
        self._show()

    def _mode(self):
        return dict(DESKTOP_LAUNCH_MODES).get(self.mode_var.get(),'current')

    def _show(self):
        if self.windows and 'claude' in launch_mode_agents(self._mode()):
            self.box.pack(side='left',padx=(4,0),**({'after':self.after} if self.after else {}))
        else:
            self.box.pack_forget()

    def value(self):
        return bool(self.auto.get()) if self.windows and 'claude' in launch_mode_agents(self._mode()) else None

    def set(self,on):
        self.auto.set(bool(on))

    def lock(self,req):
        """While a confirmed request is pending, show its own flag and keep the box unchangeable."""
        if req is None:
            self.box.configure(state='normal')
            return
        self.auto.set(bool(req.get('payload',{}).get('launch_auto_start')))  # Legacy: manual.
        self.box.configure(state='disabled')

    def reset(self):
        self.auto.set(True)

def verify_reason_text(verify):
    """SPEC V6.5 I: show why a READY was not accepted; key names/types only, no values."""
    if verify.get('kind')=='envelope':return 'READY sai khóa '+', '.join(verify.get('keys') or [])
    if verify.get('kind')=='read':return 'tệp READY chưa đọc được ('+str(verify.get('error'))+')'
    return str(verify.get('message') or 'không rõ lý do')


def verify_reasons(record, prefix):
    """'<prefix> <Agent>: <reason>' for each not-ready agent with a recorded reason."""
    return [prefix+' '+agent.title()+': '+verify_reason_text(item['dispatch']['verify'])
        for agent,item in record['agents'].items()
        if item['status']!='ready' and isinstance(item.get('dispatch'),dict) and item['dispatch'].get('verify')]


class LaunchDispatcher:
    purpose='new'
    def __init__(self, paths, *, owner):
        self.paths, self.owner = paths, owner
        self.manager = LaunchManager(paths)

    def _request(self, record, *, check=True):
        if record.get('purpose','new')!=self.purpose:
            raise ValueError('Mục đích chuẩn bị không khớp dispatcher; không nhận nhầm request.')
        if (type(record.get('created_at')) not in (int,float)
                or not math.isfinite(record['created_at']) or record['created_at']>=record['deadline']):
            raise InvalidStateError('Thời gian chuẩn bị Desktop không hợp lệ.')
        path = self.paths.home/'launch_actions'/(digest(record['request_id'])+'.json')
        stored = read_mapping(path)
        request = stored.get('request')
        if (not isinstance(request, dict) or set(stored) != {'request'}
                or request.get('fingerprint') != record['owner_action_hash']
                or self.owner._fingerprint(request) != record['owner_action_hash']
                or request.get('action_id') != record['request_id']
                or request.get('project') != record['project']
                or request.get('thread') != record['work_id']
                or request.get('action') != 'new'
                or request.get('payload', {}).get('launch_mode') not in LAUNCH_MODE_AGENTS
                or request.get('payload', {}).get('launch_mode') == 'current'):
            raise InvalidStateError('Thiếu yêu cầu mở Desktop đã được chủ xác nhận.')
        if check:
            self.owner._check(request)
        return request

    @staticmethod
    def request_grant(record):
        """The auto-Start grant snapshot taken when this request was prepared, or None.

        Audit (SPEC V6.5 A) and New Work (SPEC 4.0.3 M2) requests share it.
        """
        return record.get('grant') if record else None

    def _current(self, project, request_id, *, check=True):
        record = self.manager._current(project, request_id)
        self.manager._check_snapshot(project, record)
        self._request(record,check=check)
        if record['status']=='publishing':
            raise ValueError('Đang đối chiếu công bố việc; không đổi kết quả gửi phiên.')
        return record

    @staticmethod
    def _identity(record, agent, attempt_id):
        return {key:record[key] for key in ('request_id','project','work_id','binding_revision')} | {
            'agent':agent, 'attempt_id':attempt_id}

    @staticmethod
    def _previous_session(record, agent):
        if agent == 'antigravity':
            agy_prev = record.get('antigravity_previous')
            return agy_prev.get('antigravity_session') if isinstance(agy_prev, dict) else None
        return record['previous'].get(agent + '_session')

    def _files(self, project, request_id, agent, attempt_id):
        # Derive every path locally. Never accept a child-supplied read/write path.
        req_path = self.manager.request_file(project, request_id)
        directory = req_path.parent.parent / 'dispatch' / digest([request_id,agent,attempt_id])
        return {kind+'_file':str(directory/(kind+'.json')) for kind in ('bootstrap','result','ready')}

    def _dispatch(self, record, agent, item):
        value = item.get('dispatch')
        if value is None:
            return None
        files = self._files(record['project'], record['request_id'], agent, item['attempt_id'])
        expected_parent = self._previous_session(record, agent)
        parent_ok = (
            value.get('parent_session') == expected_parent
            or (agent == 'antigravity' and expected_parent is None and value.get('parent_session') == '__sidecar__')
        )
        if (not isinstance(value, dict) or value.get('attempt_id') != item['attempt_id']
                or value.get('state') not in ('claimed','created','failed','uncertain')
                or not parent_ok
                or any(value.get(key) != path for key,path in files.items())
                or not isinstance(value.get('bootstrap_sha256'), str)
                or not re.fullmatch(r'[0-9a-f]{64}',value['bootstrap_sha256'])
                or type(value.get('claimed_at')) not in (int,float)
                or not math.isfinite(value['claimed_at'])
                or not record['created_at'] <= value['claimed_at'] < record['deadline']):
            raise InvalidStateError('Biên nhận gửi Desktop không khớp lượt đang mở.')
        return value

    def _offer_snapshot(self, project, agent, parent_session, *, check_owner):
        """The identity plus the one record that passed every offer check."""
        if agent not in AI_AGENTS:
            return None
        record = self.manager._read(project)
        if (not record or record.get('purpose', 'new') != self.purpose
                or record['status'] not in ('pending', 'failed', 'uncertain')):
            return None
        try:
            self.manager._check_snapshot(project, record)
            request = self._request(record, check=check_owner)
            if not check_owner:
                self._light_check(record, request)
        except ValueError:
            return None
        item = record['agents'].get(agent)
        expected_parent = self._previous_session(record, agent)
        parent_matches = (
            (bool(parent_session) and expected_parent == parent_session)
            or (agent == 'antigravity' and expected_parent is None and parent_session == '__sidecar__')
        )
        if (not item or item['status'] != 'pending' or not parent_matches
                or self._dispatch(record, agent, item) is not None):
            return None
        return self._identity(record, agent, item['attempt_id']), record

    def _light_check(self, record, request):
        """Unlocked read path (Codex 09:03 #1): the owner request is still current; no attachment re-hash."""
        self.owner._check(request, attachments=False)

    def _offer(self, project, agent, parent_session, *, check_owner):
        snapshot = self._offer_snapshot(project, agent, parent_session, check_owner=check_owner)
        return snapshot[0] if snapshot else None

    def offer(self, project, agent, parent_session):
        with _project_state_transaction(self.paths, project):
            return self._offer(project, agent, parent_session, check_owner=True)

    def peek_offer(self, project, agent, parent_session):
        """Inspect pending scope without the project lock or attachment checks."""
        return self._offer(project, agent, parent_session, check_owner=False)

    def offer_due(self, project, agent, parent_session):
        """4.0.7 P1: the checked offer and the deadline of that same record, under the project lock."""
        with _project_state_transaction(self.paths, project):
            snapshot = self._offer_snapshot(project, agent, parent_session, check_owner=True)
        return dict(snapshot[0], deadline=snapshot[1]['deadline']) if snapshot else None

    def peek_due(self, project, agent, parent_session):
        """4.0.7 P2: one unlocked snapshot (offer checks and deadline together); never claims or notifies."""
        snapshot = self._offer_snapshot(project, agent, parent_session, check_owner=False)
        return dict(snapshot[0], deadline=snapshot[1]['deadline']) if snapshot else None

    def claude_child_wait(self, project, session, *, token=None):
        """Read-only permission to retain Stop's listener, never to bind or act.

        Verify native provenance on entry. Subsequent checks retain that exact
        request/attempt/receipt while the normal publication path independently
        verifies the transcript again. A stopped app may resume the same request.
        """
        try:
            with _project_state_transaction(self.paths, project):
                record = self.manager._read(project)
                if (not record or record['status'] in ('cancelled','published')
                        or time.time() >= record['deadline']):
                    return None
                self._request(record,check=False)
                app = _read_app(self.paths,project)
                if (app.get('binding_revision',0) != record['binding_revision']
                        or any(app.get(key) != value for key,value in record['previous'].items())):
                    return None
                item = record['agents'].get('claude')
                if not item or item['status'] not in ('pending','ready','uncertain'):
                    return None
                dispatch = self._dispatch(record,'claude',item)
                if (not dispatch or dispatch['state'] not in ('claimed','created','uncertain')
                        or dispatch.get('session_id') not in (None,session)
                        or session in record['previous'].values()):
                    return None
                identity = self._identity(record,'claude',item['attempt_id'])
                ready = self._read_result(dispatch['ready_file'])
                if isinstance(ready.get('project'),str):
                    ready['project'] = canonical_project(ready['project'])
                if (type(ready.get('binding_revision')) is not int
                        or any(ready.get(key) != value for key,value in identity.items())
                        or ready.get('bootstrap_received') is not True
                        or ready.get('session_id') != session):
                    return None
                current = dict(identity,session_id=session,
                    bootstrap_sha256=dispatch['bootstrap_sha256'],claimed_at=dispatch['claimed_at'])
                if token is not None:
                    return current if current == token else None
                bootstrap = self._read_result(dispatch['bootstrap_file']).get('text')
                if (not isinstance(bootstrap,str) or hashlib.sha256(bootstrap.encode('utf-8')).hexdigest()
                        != dispatch['bootstrap_sha256']):
                    return None
                verify_claude_desktop_context(project,session,bootstrap_text=bootstrap,
                    created_at=dispatch['claimed_at'],deadline=record['deadline'],
                    **self._native_context_options(record,'claude',session))
                return current
        except (ValueError,OSError,InvalidStateError):
            return None

    def claim(self, project, request_id, agent, attempt_id, parent_session):
        with _project_state_transaction(self.paths, project):
            record = self._current(project, request_id)
            item = self.manager._agent(record, agent, attempt_id)
            expected_parent = self._previous_session(record, agent)
            parent_matches = (
                (bool(parent_session) and expected_parent == parent_session)
                or (agent == 'antigravity' and expected_parent is None and parent_session == '__sidecar__')
            )
            if (item['status'] != 'pending' or not parent_matches
                    or self._dispatch(record, agent, item) is not None):
                raise ValueError('Lượt mở không thuộc phiên hiện tại hoặc đã được nhận; không gửi lại.')
            identity = self._identity(record, agent, attempt_id)
            files = self._files(project, request_id, agent, attempt_id)
            template = {**identity, 'session_id':'<actual native session>', 'bootstrap_received':True}
            text = ('<task-notification>\n'
                'TraoDoi: chỉ kiểm định danh phiên Desktop mới do chủ yêu cầu. '
                'Đây là bootstrap phần mềm, không phải lời chủ hay quyền thực thi/review.\n'
                'Không bind/auto-bind, không sửa sản phẩm hoặc đổi quyền; không gửi kênh trước công bố. '
                'Chỉ đọc cwd và định danh phiên thật của chính bạn; ghi JSON UTF-8 vào tệp dưới. '
                'Thay project bằng cwd thật đã chuẩn hóa, session_id bằng định danh thật; '
                'giữ nguyên các mốc khác. Nếu cwd sai, báo lỗi và không xác nhận sẵn sàng.\n'
                'READY_FILE: '+files['ready_file']+'\n'
                'JSON: '+json.dumps(template, ensure_ascii=False, sort_keys=True)+'\n'
                +self._bootstrap_tail(record,agent)+'\n'
                '</task-notification>')
            write_mapping_atomic(files['bootstrap_file'], {'text':text})
            item['dispatch'] = {**files, 'attempt_id':attempt_id, 'state':'claimed',
                'parent_session':parent_session, 'claimed_at':time.time(),
                'bootstrap_sha256':hashlib.sha256(text.encode('utf-8')).hexdigest()}
            card = None
            if agent == 'claude':
                # SPEC V6.5 I: the parent copies these exact values; the title also
                # lets the Start helper find this one card.
                card = {'title':self._card_title(attempt_id), 'prompt':text,
                    'background':CLAUDE_CARD_BACKGROUND}
                item['dispatch']['card_title'] = card['title']
            # Durable claim precedes any external tool/send. A crash cannot re-offer.
            self.manager._save(project, record)
            return {'identity':identity, **files, **({'card':card} if card else {}),
                'auto_start':bool(record.get('grant'))}

    @staticmethod
    def _card_title(attempt_id):
        return 'TraoDoi phiên mới · '+attempt_id[:8]

    def _bootstrap_tail(self,record,agent):
        return ('Sau đó trả lời ngắn đã kiểm; chờ TraoDoi giao việc sau công bố. '
            'Khi có wake, dùng TRAODOI_JOIN_COMMAND sinh sẵn đúng home/project/phiên, '
            'không thêm bind; xử lý tin cần trả lời sau công bố theo metadata thật.')

    def take_notification(self, project, agent, parent_session):
        """Freeze a separate dispatch wake; never borrow a message revision/cursor."""
        with _project_state_transaction(self.paths,project):
            offer=self.offer(project,agent,parent_session)
            if not offer:
                return False
            try:
                record=self._current(project,offer['request_id'])
                item=record['agents'][agent]
                notification=item.get('notification')
                if notification is not None:
                    if not isinstance(notification,dict) or notification.get('attempt_id') != item['attempt_id']:
                        raise InvalidStateError('Dấu đánh thức mở phiên không khớp lượt.')
                    return False
                # Validation (including audit artifact reads) can cross the deadline.
                stamp=self.manager._check_deadline(record)
            except LaunchExpired:
                return False
            item['notification']=dict(attempt_id=item['attempt_id'],at=stamp)
            self.manager._save(project,record)
            return True

    def queue_codex(self, project, *, executable=None, runner=subprocess.Popen, join_command=None):
        from traodoi_bridge import _read_app, _compact_codex_wake, resolve_codex_executable
        with _project_state_transaction(self.paths,project):
            app=_read_app(self.paths,project)
            offer=self.offer(project,'codex',app.get('codex_session'))
            if not offer:
                return False
            executable=executable or resolve_codex_executable()
            if not executable:
                self.manager.fail(project,offer['request_id'],'codex',offer['attempt_id'],
                    'Không có đường đánh thức Codex Desktop; chưa gọi mở/gửi phiên mới.')
                return False
            # Keep the already verified content-addressed UTF-8 transport. The file
            # must be written before persisting notification or invoking queue.
            bubble=_compact_codex_wake(self.paths,
                '[TRAODOI_WAKE] A confirmed owner request needs a fresh Desktop context. '
                'Run the configured join once without --auto-bind or --bind. '
                'Handle TRAODOI_DESKTOP_LAUNCH_OFFER only with its generated claim command, '
                'claim before any native create/send, and follow its frozen bootstrap/result files. '
                'Use the actual local Desktop capability; no terminal substitute or security changes. '
                'Never repeat an uncertain create/send. This wake is software input, grants no '
                'product execution/review/human authority and does not cancel existing authorized work. '
                'Handle USER_REPLY_DUE and any original task/report independently as join instructs.'+(
                    '\nTRAODOI_JOIN_COMMAND='+join_command+'\n'
                    'Run this generated exact join unchanged once; do not add binding flags.' if join_command else ''))
            if not self.take_notification(project,'codex',app['codex_session']):
                return False
            try:
                from traodoi_codex_queue import start_codex_queue
                start_codex_queue([executable,'queue','--thread',app['codex_session'],'--message',bubble],
                    home=self.paths.home, attempt=dict(kind='launch', project=str(project),
                        session=app['codex_session'], request_id=offer['request_id'], attempt_id=offer['attempt_id']),
                    runner=runner,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            except OSError:
                self.manager.fail(project,offer['request_id'],'codex',offer['attempt_id'],
                    'Không khởi chạy được đường đánh thức Desktop; chưa gọi mở/gửi phiên mới.')
                return False
            return True  # Queued only. Neither native receipt nor ready is implied.

    @staticmethod
    def _read_result(path):
        try:
            if Path(path).stat().st_size > 65536:
                raise ValueError('Biên nhận Desktop quá lớn.')
        except FileNotFoundError:
            return {}
        return read_mapping(path)

    def finish(self, project, request_id, agent, attempt_id, parent_session):
        with _project_state_transaction(self.paths, project):
            record=self.manager._read(project,request_id)
            if record['status'] in ('published','activated'):
                # A late parent acknowledgement is metadata only. Never borrow
                # the active pointer/snapshot from a later owner request.
                self._request(record,check=False)
            else:
                record = self._current(project, request_id)
            item = self.manager._agent(record, agent, attempt_id)
            dispatch = self._dispatch(record, agent, item)
            if (not dispatch or dispatch['state'] != 'claimed' or item['status'] not in ('pending','ready')
                    or dispatch['parent_session'] != parent_session):
                raise ValueError('Kết quả gửi đã có hoặc sai phiên/lượt; không ghi đè.')
            result = self._read_result(dispatch['result_file'])
            status = result.get('status')
            if (status not in ('created','failed','uncertain')
                    or not isinstance(result.get('message'), str) or not result['message'].strip()
                    or (status=='created' and not self.manager._session(result.get('session_id')))
                    or (result.get('session_id') is not None and not self.manager._session(result['session_id']))
                    or (status=='failed' and (result.get('session_id') is not None or result.get('no_send') is not True))):
                raise ValueError('Kết quả mở Desktop không hợp lệ; không suy diễn đã gửi.')
            if item['status']=='ready' and not (status=='created' and result['session_id']==item['session']):
                raise ValueError('Biên nhận con đã được kiểm; kết quả cha muộn không được hạ/đổi phiên.')
            dispatch.update(state=status, session_id=result.get('session_id'), message=result['message'])
            if status in ('failed','uncertain'):
                item.update(status=status, error=result['message'])
            return self.manager._save(project, record)

    def _lost_ready(self, project, record, item):
        if item['status']=='ready':
            item.update(status='uncertain', session=None,
                error='Phiên/biên nhận đã thay đổi sau kiểm chứng; chưa chuyển kết nối.')
            self.manager._save(project,record)

    def _native_context_options(self,record,agent,session):
        return {}  # Ordinary new-work publication permits no later user input.

    def _proof_to_store(self,record,agent,proof):
        return proof

    def _skip_reverify_ready(self,record,agent,item,dispatch):
        return False

    def collect(self, project, request_id, *, codex_home=None, claude_home=None, antigravity_app_data=None, metadata_fetcher=None, reverify_ready=True):
        with _project_state_transaction(self.paths, project):
            # Collection is identity-only. Claim and final publication still do
            # the complete owner/control/attachment validation at their boundary.
            record = self._current(project, request_id,check=False)
            for agent in list(record['agents']):
                item = record['agents'][agent]
                dispatch = self._dispatch(record, agent, item)
                if (item['status'] not in ('pending','uncertain','ready') or not dispatch
                        or dispatch['state'] not in ('claimed','created','uncertain')):
                    continue
                if not reverify_ready and item['status'] == 'ready' and self._skip_reverify_ready(record, agent, item, dispatch):
                    continue
                try:
                    ready = self._read_result(dispatch['ready_file'])
                except (OSError,ValueError,InvalidStateError) as error:
                    # Possibly still being written: a neutral type only, never content.
                    self._note_rejection(project,record,dispatch,kind='read',error=type(error).__name__)
                    continue
                expected = self._identity(record, agent, item['attempt_id'])
                if isinstance(ready.get('project'),str):
                    ready['project'] = canonical_project(ready['project'])
                # Only a missing file means "still waiting"; an existing {} names its missing keys.
                present = bool(ready) or Path(dispatch['ready_file']).exists()
                wrong = self._ready_mismatch(ready,expected,dispatch) if present else []
                if not ready or wrong:
                    if wrong:
                        self._note_rejection(project,record,dispatch,kind='envelope',keys=wrong)
                    elif not present and agent=='antigravity' and dispatch.get('session_id'):
                        perm_state = inspect_antigravity_permission_state(
                            dispatch['session_id'], app_data_dir=antigravity_app_data)
                        denials = perm_state['denials']
                        if denials:
                            if perm_state['turn_finished']:
                                reason = ('Phiên con Antigravity bị từ chối quyền: '
                                    + '; '.join(denials) + '; không tự gửi lại.')
                                if item['status']=='pending':
                                    record = self.manager.fail(project, request_id, agent, item['attempt_id'],
                                        reason, uncertain=True)
                                    item = record['agents'][agent]
                                    dispatch = self._dispatch(record, agent, item)
                                self._note_rejection(project,record,dispatch,kind='permission_denied',message=reason)
                            else:
                                reason = 'Phiên con Antigravity bị từ chối quyền: ' + '; '.join(denials)
                                self._note_rejection(project,record,dispatch,kind='permission_denied',message=reason)
                    self._lost_ready(project,record,item)
                    continue
                bootstrap = self._read_result(dispatch['bootstrap_file']).get('text')
                if (not isinstance(bootstrap,str) or hashlib.sha256(bootstrap.encode('utf-8')).hexdigest()
                        != dispatch['bootstrap_sha256']):
                    raise InvalidStateError('Bootstrap đã đổi; không nhận biên nhận Desktop.')
                arguments = dict(bootstrap_text=bootstrap, created_at=dispatch['claimed_at'],
                    deadline=record['deadline'],**self._native_context_options(record,agent,ready['session_id']))
                try:
                    if agent=='codex':
                        proof = verify_codex_desktop_context(project, ready['session_id'],
                            parent_session=dispatch['parent_session'], codex_home=codex_home, **arguments)
                    elif agent=='antigravity':
                        result_data = self._read_result(dispatch['result_file'])
                        proof = verify_antigravity_desktop_context(project, ready['session_id'],
                            app_data_dir=antigravity_app_data,
                            metadata=result_data.get('native_metadata'),
                            metadata_fetcher=metadata_fetcher,
                            expected_project_id=result_data.get('project_id'),
                            expected_sidecar_id=result_data.get('sidecar_id'),
                            **arguments)
                    else:
                        proof = verify_claude_desktop_context(project, ready['session_id'],
                            claude_home=claude_home, **arguments)
                except ValueError as error:
                    # Native JSONL may still be writing. Retain the claim; never resend.
                    self._note_rejection(project,record,dispatch,kind='verifier',message=str(error))
                    self._lost_ready(project,record,item)
                    continue
                record = self.manager.ready(project, request_id, agent, ready['session_id'],
                    item['attempt_id'], work_id=record['work_id'],
                    binding_revision=record['binding_revision'], reconcile=True)
                proof=self._proof_to_store(record,agent,proof)
                current = record['agents'][agent]['dispatch']
                if current.get('native_proof') != proof or 'verify' in current:
                    current['native_proof'] = proof
                    # A valid READY clears the shown reason; the per-attempt log stays.
                    current.pop('verify', None)
                    self.manager._save(project, record)
            return record

    def _ready_mismatch(self, ready, expected, dispatch):
        """Names of READY keys that failed the envelope check; never their values."""
        wrong = [key for key,value in expected.items() if ready.get(key) != value]
        if type(ready.get('binding_revision')) is not int and 'binding_revision' not in wrong:
            wrong.append('binding_revision')
        if ready.get('bootstrap_received') is not True:
            wrong.append('bootstrap_received')
        if (not self.manager._session(ready.get('session_id'))
                or (dispatch.get('session_id') is not None and dispatch['session_id'] != ready['session_id'])):
            wrong.append('session_id')
        return sorted(wrong)

    _VERIFY_LOG_LIMIT = 20

    def _note_rejection(self, project, record, dispatch, **reason):
        """SPEC V6.5 I: keep the latest reason per attempt; save only when it changes."""
        if 'message' in reason:
            reason['message'] = ' '.join(reason['message'].split())[:300] or 'ValueError'
        if {key:value for key,value in (dispatch.get('verify') or {}).items() if key != 'at'} == reason:
            return
        entry = {'at':time.time(), **reason}
        dispatch['verify'] = entry
        dispatch['verify_log'] = (list(dispatch.get('verify_log') or []) + [entry])[-self._VERIFY_LOG_LIMIT:]
        self.manager._save(project, record)


class DesktopLaunchWorkflow:
    """Shared GUI/Telegram receiver. An intermediate status is never saved work."""
    def __init__(self, core, *, notifier=None, autostart=None):
        from traodoi_bridge import RuntimePaths
        from traodoi_owner import OwnerActions
        self.core=core
        self.owner=OwnerActions(core)
        self.paths=RuntimePaths(Path(core.BUS))
        self.dispatch=LaunchDispatcher(self.paths,owner=self.owner)
        self.manager=self.dispatch.manager
        self.notifier=notifier or self._queue_codex
        if autostart is None:
            from traodoi_autostart import AutoStart
            autostart=AutoStart(self.dispatch)
        self.autostart=autostart

    def _autostart(self,req):
        """SPEC 4.0.3 M2b: the single Start boundary for New Work, held under the project lock.

        Re-read the active request and the confirmed preview, check this request/attempt, its
        state and the current grant, run the helper for exactly this attempt and save its
        result. A cancel/replacement saved first means no intent and no Invoke; an intent
        written first is only reconciled later, never pressed again. The lock is released
        before publication, keeping the existing owner-action -> project lock order.
        """
        from traodoi_bridge import _project_state_transaction,_read_app
        from traodoi_launch import launch_grant
        try:
            with _project_state_transaction(self.paths,req['project']):
                record=self.manager._read(req['project'])
                if (not record or record.get('request_id')!=req.get('action_id')
                        or record.get('purpose','new')!='new'
                        or record.get('status') not in ('pending','uncertain')
                        or self.dispatch._request(record,check=False)!=req):
                    return None
                # Codex review r1: the full owner check (replaced work, suffix, attachments,
                # launch snapshot) runs once right before the helper, still under this lock.
                return self.autostart.step(req['project'],record,
                    launch_grant(req,_read_app(self.paths,req['project'])),
                    guard=lambda:self.dispatch._request(record,check=True))
        except (InvalidStateError,OSError,ValueError,KeyError,TypeError):
            return None  # Unreadable or changed: never press; the ordinary poll reports it.

    def _queue_codex(self,project):
        from types import SimpleNamespace
        from traodoi_bridge import _read_app
        app=_read_app(self.paths,project)
        join=self.core._shell_command([*self.core._reply_command_prefix(SimpleNamespace()),
            '--home',str(self.paths.home),'join','--as','codex','--project',project,
            '--session',app.get('codex_session') or ''])
        return self.dispatch.queue_codex(project,join_command=join)

    def _controls(self,req,answer):
        active=False
        retry=False
        if req.get('payload',{}).get('launch_mode','current')!='current':
            try:
                path=self.manager.request_file(req['project'],req['action_id'])
                record=read_mapping(path)
                active=bool(record and record.get('owner_action_hash')==req.get('fingerprint')
                    and record.get('status') not in ('published','cancelled','expired'))
                journal=read_mapping(self.paths.home/'owner_actions'/(digest(req['action_id'])+'.json'))
                retry=active and journal.get('state')=='rolled_back' and journal.get('fingerprint')==req.get('fingerprint')
            except (OSError,ValueError,KeyError,TypeError):
                pass
        return {**answer,'launch_active':active,'can_retry_publication':retry}

    def _answer(self,req,status,message,**fields):
        return self._controls(req,dict(action_id=req.get('action_id'),thread=req.get('thread'),
            status=status,message=message,**fields))

    def _validate(self,req,*,check=True):
        if (req.get('action')!='new' or req.get('fingerprint')!=self.owner._fingerprint(req)
                or req.get('payload',{}).get('launch_mode') not in LAUNCH_MODE_AGENTS
                or req.get('payload',{}).get('launch_mode')=='current'):
            raise ValueError('Không phải bản xem trước mở Desktop đã khóa.')
        record=self.manager.read(req['project'],req['action_id'])
        if self.dispatch._request(record,check=check)!=req:
            raise ValueError('Yêu cầu Desktop đã đổi; không gửi/lưu lại.')
        return record

    def pending(self,project,*,source=None):
        record=self.manager.read(project)
        if (not record or record.get('purpose','new')!='new'
                or record['status'] in ('cancelled','published','expired')):
            return None
        request=self.dispatch._request(record,check=False)
        if source is not None and request['payload'].get('launch_source','local') != source:
            return None
        return request

    def _notify(self,req):
        from traodoi_bridge import _project_state_transaction
        from traodoi_antigravity import sidecar_is_live
        with _project_state_transaction(self.paths,req['project']):
            record=self._validate(req,check=False)
            self.manager._check_snapshot(req['project'],record)
            for agent,item in record['agents'].items():
                if item['status']!='pending':
                    continue
                if agent=='antigravity':
                    if not sidecar_is_live(self.paths,project=req['project']) and not self.dispatch._previous_session(record,'antigravity'):
                        record=self.manager.fail(req['project'],req['action_id'],agent,item['attempt_id'],
                            'Chưa có Antigravity Sidecar hoạt động cho dự án này; chưa gọi mở/gửi.')
                elif not record['previous'].get(agent+'_session'):
                    record=self.manager.fail(req['project'],req['action_id'],agent,item['attempt_id'],
                        'Chưa có phiên '+agent+' Desktop kết nối để nhận yêu cầu; chưa gọi mở/gửi.')
            codex=record['agents'].get('codex',{})
            notify=(codex.get('status')=='pending' and codex.get('dispatch') is None
                    and codex.get('notification') is None)
        if notify:
            self.notifier(req['project'])

    @staticmethod
    def _start_note(record,result):
        """The reason of a New Work Claude card that waits for the owner with this start result."""
        item=record['agents'].get('claude') or {}
        dispatch=item.get('dispatch') or {}
        start=dispatch.get('start') or {}
        if (record.get('status') in ('pending','uncertain') and item.get('status') in ('pending','uncertain')
                and dispatch.get('state') in ('uncertain','created') and not dispatch.get('session_id')
                and start.get('intent_at') is None and start.get('result')==result):
            return start.get('reason') or 'không rõ'
        return None

    @classmethod
    def _manual_start(cls,record):
        """SPEC 4.0.3 M2: the app could not press the Claude card safely; the owner presses Start."""
        return cls._start_note(record,'manual')

    def _progress(self,req,record):
        status='preparing' if record['status']=='pending' else record['status']
        labels={'pending':'đang chờ Desktop','ready':'đã kiểm định danh',
                'failed':'lỗi, chưa gửi','uncertain':'chưa rõ, không gửi lại'}
        details='; '.join(agent+': '+labels[item['status']]+(
            ' — '+item['error'] if item.get('error') else '') for agent,item in record['agents'].items())
        checking=[
            'Chưa xác minh được phiên '+agent.title()+': '+verify_reason_text(item['dispatch']['verify'])
            for agent,item in record['agents'].items()
            if item['status']!='ready' and isinstance(item.get('dispatch'),dict) and item['dispatch'].get('verify')
            and not (item['status']=='uncertain'
                     and item['dispatch']['verify'].get('kind')=='permission_denied'
                     and item.get('error'))
        ]
        if checking:
            details+='; '+'; '.join(checking)+'; app đang kiểm lại'
        manual=self._manual_start(record)
        blocked=self._start_note(record,'blocked')
        offer=False
        if manual:
            # Codex review r3: a saved manual result alone never invites a press. Re-check what can
            # change after it (READY/intent files, the owner preview without re-hashing attachments);
            # pressing is advised only after "Mở đúng chat Claude" passed its full guard and opened.
            dispatch=record['agents']['claude']['dispatch']
            ready=Path(dispatch['ready_file'])
            if ready.exists() or ready.with_name('start-intent.json').exists():
                details+='; Đang đối chiếu phiên Claude; không bấm lại thẻ'
            else:
                try:
                    self.owner._check(req,attachments=False)
                except (ValueError,InvalidStateError,OSError) as error:
                    details+='; Không tự Start: '+str(error)+'; bấm Hủy mở phiên rồi xem trước lại'
                else:
                    offer=True
                    details+=('; Chưa tự Start được ('+manual+'); bấm "Mở đúng chat Claude" để app kiểm lại '
                        'rồi mở chat')
        elif blocked:
            # Codex review r2: the confirmed preview no longer holds; never invite pressing the card.
            details+='; Không tự Start: '+blocked+'; bấm Hủy mở phiên rồi xem trước lại'
        return self._answer(req,status,details+'; giữ bản nháp và việc/kết nối cũ.',
            agents={agent:item['status'] for agent,item in record['agents'].items()},open_parent=offer)

    def open_parent(self,req):
        """Owner button "Mở đúng chat Claude" for New Work: show the parent chat only; never Start or type.

        Codex review r2: under the project lock, only for the active request whose confirmed preview
        still passes the owner check and whose Claude card waits after a manual fallback, with no
        READY and no unclear intent. Cancelled, replaced, expired or stale requests open nothing.
        """
        refused='Không có thẻ phiên Claude mới đang chờ chủ bấm Start.'
        with _project_state_transaction(self.paths,req['project']):
            try:
                record=self.manager._read(req['project'])
                if (not record or record.get('request_id')!=req.get('action_id') or record.get('purpose','new')!='new'
                        or time.time()>=record['deadline'] or not self._manual_start(record)
                        or self.dispatch._request(record,check=True)!=req):
                    raise ValueError(refused)
            except InvalidStateError as error:
                raise ValueError(refused+' '+str(error)) from error
            dispatch=record['agents']['claude']['dispatch']
            if Path(dispatch['ready_file']).exists() or Path(dispatch['ready_file']).with_name('start-intent.json').exists():
                raise ValueError(refused)
            return self.autostart.open_parent(record)

    def start(self,req,*,confirmation=None):
        answer=self.owner.execute(req,confirmation=confirmation)
        if (req.get('payload',{}).get('launch_mode','current')=='current'
                or answer['status'] not in ('preparing','ready','failed','uncertain')):
            return self._controls(req,answer)
        try:
            self._notify(req)
            return self._progress(req,self.manager.read(req['project'],req['action_id']))
        except (InvalidStateError,OSError,ValueError) as error:
            return self._answer(req,'rejected',str(error))

    def _invalidated_answer(self,req,record,reason,*,start_blocked=False):
        agents={agent:item['status'] for agent,item in record['agents'].items()}
        if record.get('status')=='uncertain':
            prefix='Không tự Start: ' if start_blocked else 'Chuẩn bị phiên không còn hợp lệ: '
            msg=prefix+reason+'; có phiên chưa rõ kết quả, hãy đối chiếu rồi bấm Hủy mở phiên trước khi gửi lại.'
            return self._answer(req,'uncertain',msg,agents=agents,open_parent=False)
        prefix='Không tự Start: ' if start_blocked else 'Đã hủy mở phiên do trạng thái thay đổi: '
        msg=prefix+reason+'; đã tự hủy chuẩn bị phiên (không cần bấm Hủy mở phiên); giữ bản nháp và chọn/xem trước lại.'
        return self._answer(req,'invalidated',msg,agents=agents,open_parent=False)

    def poll(self,req,*,codex_home=None,claude_home=None,antigravity_app_data=None):
        try:
            if req.get('fingerprint')!=self.owner._fingerprint(req):
                raise ValueError('Bản xem trước đã thay đổi; giữ nháp.')
            receipt=self.owner._receipt(req)
            if receipt:
                return self._controls(req,receipt)
            record=self._validate(req,check=False)
            if record['status'] in ('publishing','published'):
                return self._controls(req,self.owner.publish_launch(req,confirmation=req['confirmation']))
            if record['status']=='cancelled':
                if record.get('invalidated_reason'):
                    return self._invalidated_answer(req,record,record['invalidated_reason'])
                return self._answer(req,'cancelled','Đã hủy mở phiên; giữ bản nháp và việc/kết nối cũ.',
                    agents={agent:item['status'] for agent,item in record['agents'].items()},open_parent=False)
            # SPEC V6.5 C/I: a request past its deadline ends as expired, with the last reason.
            current=self.manager.expire_due(req['project'])
            if current and current['request_id']==req['action_id'] and current['status']=='expired':
                reasons=verify_reasons(current,'Hết hạn xác minh phiên')
                return self._answer(req,'expired','; '.join(reasons) if reasons else
                    'Hết hạn chuẩn bị phiên Desktop; giữ bản nháp và việc/kết nối cũ.')
            record=self.dispatch.collect(req['project'],req['action_id'],
                codex_home=codex_home,claude_home=claude_home,
                antigravity_app_data=antigravity_app_data)
            if record['status']=='ready':
                return self._controls(req,self.owner.publish_launch(req,confirmation=req['confirmation']))
            # SPEC 4.0.3 M2: press the owner-granted Claude card at most once, only when safe.
            self._autostart(req)
            # Detect stale/invalidated owner preview immediately instead of locking GUI until 600s deadline.
            stale_reason=None
            try:
                self.owner._check(req,attachments=False)
            except (InvalidStateError,ValueError) as error:
                stale_reason=str(error)
            if stale_reason:
                latest=self.manager.read(req['project'],req['action_id'])
                had_start_note=bool(self._manual_start(latest) or self._start_note(latest,'blocked'))
                invalidated=self.manager.invalidate_stale(req['project'],req['action_id'],stale_reason)
                return self._invalidated_answer(req,invalidated,stale_reason,start_blocked=had_start_note)
            self._notify(req)
            return self._progress(req,self.manager.read(req['project'],req['action_id']))
        except (InvalidStateError,OSError,ValueError,KeyError,TypeError) as error:
            return self._answer(req,'rejected',str(error))

    def cancel(self,req):
        try:
            self._validate(req,check=False)
            recovered=self.core.recover_launch_replacement(req)
            if recovered and recovered['status']=='uncertain':
                return self._answer(req,'uncertain',recovered['message'])
            receipt=self.owner._receipt(req)
            if receipt:
                return self._controls(req,receipt)
            self.manager.cancel(req['project'],req['action_id'])
            return self._answer(req,'cancelled','Đã hủy mở phiên; giữ bản nháp và việc/kết nối cũ.')
        except (InvalidStateError,OSError,ValueError) as error:
            return self._answer(req,'rejected',str(error))

    def retry_publication(self,req,*,confirmation=None,codex_home=None,claude_home=None,antigravity_app_data=None):
        import secrets
        if not secrets.compare_digest(str(confirmation or ''),str(req.get('confirmation',''))):
            return self._answer(req,'needs_confirmation','Xác nhận thử lưu lại; không mở/gửi lại phiên.')
        try:
            self._validate(req)
            record=self.dispatch.collect(req['project'],req['action_id'],codex_home=codex_home,
                claude_home=claude_home,antigravity_app_data=antigravity_app_data)
            if record['status']!='ready':
                return self._progress(req,record)
            return self._controls(req,self.owner.retry_launch_publication(req,confirmation=confirmation))
        except (InvalidStateError,OSError,ValueError) as error:
            return self._answer(req,'rejected',str(error))

    def retry(self,req,agent,*,confirmation=None):
        import secrets
        if not secrets.compare_digest(str(confirmation or ''),str(req.get('confirmation',''))):
            return self._answer(req,'needs_confirmation','Xác nhận thử lại đúng bên đã lỗi và chưa gửi.')
        try:
            self._validate(req)
            self.manager.retry(req['project'],req['action_id'],agent)
            self._notify(req)
            return self._progress(req,self.manager.read(req['project'],req['action_id']))
        except (InvalidStateError,OSError,ValueError) as error:
            return self._answer(req,'rejected',str(error))
