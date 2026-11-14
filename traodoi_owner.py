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

from traodoi_bridge import canonical_project, read_mapping, write_mapping_atomic, InvalidStateError
from traodoi_suffixes import append_suffix, load_setting

PLANS = ('Codex', 'Claude', 'Kết hợp cả hai', 'Tôi tự quyết')
ASSIGNEES = {'Codex': 'codex', 'Claude': 'claude', 'Cả hai': 'both',
             'Chưa giao - chỉ ghi nhận': 'none'}
ACTIONS = frozenset(('chat', 'discussion', 'decision', 'new', 'close', 'reopen', 'allow', 'extend', 'autonomy','audit_stop',
    'audit_reopen', 'audit_autostart'))
_STAMP = ContextVar('traodoi_owner_action', default=None)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()


def stamp_event(path, record):
    """Stamp the persisted event itself, so lost output cannot replay an action."""
    stamp = _STAMP.get()
    return {**record, **stamp} if stamp else record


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


def decision_payload(body, plan, assignee, setting):
    if plan not in PLANS or assignee not in ASSIGNEES:
        raise ValueError('Phương án hoặc người được giao (assignee) không hợp lệ.')
    if not isinstance(body, str) or not body.strip():
        raise ValueError('Nhập lý do / phạm vi trước khi chốt.')
    return ('LÀM THEO: phương án của ' + plan + '\nGIAO CHO: ' + assignee + '\n\n'
            + append_suffix(body, setting['text'], enabled=setting['enabled']))


def control_revision(events):
    # Agent replies/reports must not invalidate an owner's pending chat.
    controls = [e for e in events or [] if e.get('kind') in ('meta', 'meta_update', 'decision','audit_stop')]
    latest = next((e for e in reversed(events or [])
                   if e.get('kind') == 'message' and e.get('from') == 'user'), {})
    intent = latest.get('owner_intent','chat')
    if latest.get('audit_level',1)!=1:
        intent=[intent,latest['audit_level'],latest.get('owner_action_id')]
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

    def prepare(self, project, thread, action, *, body='', plan='Codex', assignee='Codex',
                on=True, discussion=False, action_id=None, attachments=None, launch_mode='current',
                launch_source='local',audit_level=1,audit_scope=None,auto_start=None,
                launch_auto_start=None,force_start=None):
        if action not in ACTIONS:
            raise ValueError('Thao tác không được hỗ trợ.')
        if launch_mode not in ('current', 'claude', 'codex', 'both'):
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
        kind = ('discussion' if action == 'discussion' or (action == 'new' and discussion)
                else 'decision' if action == 'decision' else None)
        from traodoi_audit import normalize_level
        audit_level=normalize_level(audit_level)
        if audit_level!=1 and (kind is None or kind=='decision' and ASSIGNEES.get(assignee) not in ('claude','codex','both')):
            raise ValueError('Mức rà sâu chỉ dành cho Thảo luận hoặc CHỐT giao agent.')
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
                                  discussion=kind == 'discussion', title=body[:48])
        elif action == 'decision':
            req['payload'] = dict(text=decision_payload(body, plan, assignee, setting),
                                  assignee=ASSIGNEES[assignee], plan=plan, doer=assignee)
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
        if audit_level!=1:
            req['payload']['audit_level']=audit_level
            if kind=='discussion':
                # SPEC V6.5 H: new deep Discussions run each round as an exchange until agreement.
                from traodoi_audit import EXCHANGE_POLICY
                req['payload']['discussion_policy']=EXCHANGE_POLICY
            elif kind=='decision' and audit_level in (2,3):
                # SPEC 4.0.5 V2 C: new deep reviews 2/3 count only rounds that end in PASS.
                from traodoi_audit import REVIEW_PASS_POLICY
                req['payload']['audit_review_policy']=REVIEW_PASS_POLICY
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
            paths = RuntimePaths(Path(self.core.BUS))
            with _project_state_transaction(paths, project):
                app = _read_app(paths, project)
                if not _app_live(app):
                    raise ValueError('Cửa sổ dự án chưa sẵn sàng; giữ bản nháp và kết nối cũ.')
                req['launch_snapshot'] = {key: app.get(key, 0 if key == 'binding_revision' else None)
                    for key in ('channel', 'claude_session', 'codex_session', 'binding_revision')}
            req['payload']['launch_mode'] = launch_mode
            req['payload']['draft_text'] = body
            req['payload']['launch_source'] = launch_source
            if launch_mode in ('claude', 'both') and sys.platform in ('win32', 'darwin'):
                # SPEC 4.0.3 M2: New Work's own auto-Start flag, apart from the audit
                # auto_start. New operations default to ON; it is in the fingerprint.
                if launch_auto_start is not None and type(launch_auto_start) is not bool:
                    raise ValueError('Lựa chọn tự Start phiên mới không hợp lệ.')
                req['payload']['launch_auto_start'] = True if launch_auto_start is None else launch_auto_start
            req['requires_confirmation'] = True
        req['confirmation'] = secrets.token_hex(16)
        req['fingerprint'] = self._fingerprint(req)
        return req

    def _primary_pair(self, project):
        from traodoi_bridge import RuntimePaths, _read_app
        app = _read_app(RuntimePaths(Path(self.core.BUS)), project)
        return {'claude_session': app.get('claude_session'), 'codex_session': app.get('codex_session')}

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
        if attachments:
            from traodoi_attachments import validate_attachments
            validate_attachments(self.core.BUS, req['payload'].get('attachments', []))
        if 'launch_snapshot' in req:
            from traodoi_bridge import RuntimePaths, _app_live, _read_app
            app = _read_app(RuntimePaths(Path(self.core.BUS)), req['project'])
            current = {key: app.get(key, 0 if key == 'binding_revision' else None)
                       for key in req['launch_snapshot']}
            if not _app_live(app) or current != req['launch_snapshot']:
                raise ValueError('Dự án/việc/kết nối đã thay đổi; giữ nháp và xem trước lại.')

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
            agents = ['claude', 'codex'] if mode == 'both' else [mode]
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
            primary = ((action in ('chat', 'discussion', 'new') and kind == 'message' and event.get('from') == 'user')
                or (action == 'decision' and kind == 'decision' and event.get('from') == 'user')
                or (action == 'audit_stop' and kind == 'audit_stop' and event.get('from')=='user'
                    and event.get('origin')==req['payload']['origin'])
                or (action == 'audit_reopen' and kind == 'audit_reopen' and event.get('from')=='user'
                    and event.get('request_id')==req['payload']['request_id'])
                or (action == 'audit_autostart' and kind == 'audit_autostart' and event.get('from')=='user'
                    and event.get('origin')==req['payload']['origin'])
                or (kind == 'meta_update' and (
                    (action == 'close' and event.get('status') == 'closed')
                    or (action == 'reopen' and event.get('status') == 'open')
                    or (action == 'allow' and 'debate_allowed' in event)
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
            if req['payload'].get('audit_level',1)!=1:
                stamp['audit_level']=req['payload']['audit_level']
            if req['payload'].get('discussion_policy'):
                stamp['discussion_policy']=req['payload']['discussion_policy']
            if req['payload'].get('audit_review_policy'):
                stamp['audit_review_policy']=req['payload']['audit_review_policy']
            if 'auto_start' in req['payload']:
                # SPEC V6.5 A: the grant binds to the primary pair at the owner's confirmation.
                stamp['auto_start']=req['payload']['auto_start']
                stamp['auto_start_pair']=self._primary_pair(req['project'])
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
            c.cmd_post(args)
        elif action == 'decision':
            args.text, args.assignee, args.review_until_done = p['text'], p['assignee'], True
            args.review_contract = 'evidence_v1'
            c.cmd_decide(args)
        elif action == 'audit_stop':
            args.scope,args.origin=p['scope'],p['origin']
            c.cmd_audit_stop(args)
        elif action == 'audit_autostart':
            args.scope,args.origin=p['scope'],p['origin']
            c.cmd_audit_autostart(args)
        elif action == 'audit_reopen':
            args.scope,args.expected_reopen=p['scope'],{key:value for key,value in p.items() if key!='scope'}
            c.cmd_audit_reopen(args)
        elif action == 'new':
            args.title, args.id, args.text = p['title'], req['thread'], p['text']
            args.max_rounds = args.decider = None
            args.debate, args.project, args.from_gui = False, req['project'], True
            args.discussion = p['discussion']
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
