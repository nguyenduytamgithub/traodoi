"""Durable preparation receipts for owner-requested Desktop sessions.

Preparation never publishes work or transfers a binding. The caller must still
validate native Desktop identity and commit the owner action separately.
"""
import hashlib
import copy
import math
import re
import secrets
import time

from traodoi_agents import AI_AGENTS, LEGACY_AI_AGENTS, normalize_group, session_key
from traodoi_bridge import (InvalidStateError, _app_live, _project,
    _project_state_transaction, _read_antigravity_binding, _read_app,
    _read_bindings, _remember_binding, _state_transaction,
    _write_antigravity_binding, _write_app_file, read_mapping,
    write_mapping_atomic)


_AGENTS = set(AI_AGENTS)
_OPEN = {'pending', 'ready', 'failed', 'uncertain', 'publishing'}
# SPEC V6.5 C: only these preparation states may become terminal 'expired' past the deadline.
# 'publishing' stays for the journal recovery (binding may be half moved); activated/published never expire.
_EXPIRABLE = frozenset({'pending', 'ready', 'failed', 'uncertain'})


def _due(record, stamp):
    return record.get('status') in _EXPIRABLE and stamp >= record['deadline']


def _audit_scope_valid(value):
    if not isinstance(value,dict) or set(value)!={'origin','audit_round','cycle','input_digest'}:
        return False
    origin=value['origin']
    return (isinstance(origin,dict) and set(origin)=={'kind','owner_index','owner_action_id','owner_digest'}
        and origin['kind'] in ('discussion','review') and type(origin['owner_index']) is int and origin['owner_index']>=1
        and isinstance(origin['owner_action_id'],str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}',origin['owner_action_id']) is not None
        and isinstance(origin['owner_digest'],str) and re.fullmatch(r'[0-9a-f]{64}',origin['owner_digest']) is not None
        and all(type(value[key]) is int and value[key]>=1 for key in ('audit_round','cycle'))
        and isinstance(value['input_digest'],str) and re.fullmatch(r'[0-9a-f]{64}',value['input_digest']) is not None)


def launch_grant(req, app=None):
    """SPEC 4.0.3 M2 / 4.1.0: owner's auto-Start grant for one confirmed New Work request.

    None unless the owner left "Tự Start" on for a mode that opens a Claude session.
    Pins sessions and revisions for every selected member in the group so any
    binding change or newer verified input immediately invalidates the old grant.
    """
    req = req or {}
    payload = req.get('payload', {})
    mode = payload.get('launch_mode')
    claude_modes = ('claude', 'both', 'claude+codex', 'claude+antigravity', 'all')
    if (req.get('action') != 'new' or payload.get('launch_auto_start') is not True
            or mode not in claude_modes):
        return None
    source = app if app is not None else req.get('launch_snapshot', {})
    participants = normalize_group(payload.get('participants')) if 'participants' in payload else None
    if participants is None:
        participants = (
            AI_AGENTS if mode == 'all'
            else ('claude', 'antigravity') if mode == 'claude+antigravity'
            else LEGACY_AI_AGENTS
        )
    pair = {session_key(agent): source.get(session_key(agent)) for agent in participants}
    revisions = {'binding_revision': source.get('binding_revision', 0)}
    if 'antigravity' in participants:
        revisions['antigravity_binding_revision'] = source.get('antigravity_binding_revision', 0)
    return {
        'kind': 'new',
        'action_id': req['action_id'],
        'owner_action_hash': req['fingerprint'],
        'pair': pair,
        'revisions': revisions,
    }


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,180}', value):
        raise ValueError('Mã yêu cầu/việc không hợp lệ.')
    return value


def _clock(now=None):
    value = time.time() if now is None else now
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('Thời gian yêu cầu không hợp lệ.')
    return value


def _status(agents):
    states = {value['status'] for value in agents.values()}
    if 'uncertain' in states:
        return 'uncertain'
    if 'failed' in states:
        return 'failed'
    return 'ready' if states == {'ready'} else 'pending'


class LaunchExpired(ValueError):
    """A preparation reached its deadline, distinct from invalid or corrupt state."""


class LaunchManager:
    def __init__(self, paths):
        self.paths = paths

    def _directory(self, project, *, v2=False):
        key = hashlib.sha256(str(_project(project)).encode('utf-8')).hexdigest()
        return self.paths.home / ('launches_v2' if v2 else 'launches') / key

    def _request_file_in(self, project, request_id, *, v2=False):
        request_id = _identifier(request_id)
        key = hashlib.sha256(request_id.encode('utf-8')).hexdigest()
        return self._directory(project, v2=v2) / 'requests' / (key + '.json')

    def request_file(self, project, request_id):
        v2_path = self._request_file_in(project, request_id, v2=True)
        if v2_path.exists():
            return v2_path
        return self._request_file_in(project, request_id, v2=False)

    def _active_file(self, project, *, v2=False):
        return self._directory(project, v2=v2) / 'active.json'

    @staticmethod
    def _is_v2_record(record):
        return isinstance(record, dict) and 'antigravity' in (record.get('agents') or {})

    @staticmethod
    def _previous_sessions(record):
        prev = [record['previous']['claude_session'], record['previous']['codex_session']]
        agy_prev = record.get('antigravity_previous')
        if isinstance(agy_prev, dict):
            prev.append(agy_prev.get('antigravity_session'))
        return tuple(s for s in prev if s)

    def _validate(self, record, project, request_id):
        agy_prev = record.get('antigravity_previous')
        agy_prev_valid = (
            'antigravity_previous' not in record
            or (isinstance(agy_prev, dict)
                and set(agy_prev) == {'antigravity_session', 'antigravity_binding_revision'}
                and (agy_prev['antigravity_session'] is None or isinstance(agy_prev['antigravity_session'], str))
                and type(agy_prev['antigravity_binding_revision']) is int
                and agy_prev['antigravity_binding_revision'] >= 0)
        )
        valid = (type(record.get('version')) is int and record['version'] == 1
            and record.get('project') == str(_project(project))
            and record.get('request_id') == request_id
            and isinstance(record.get('work_id'), str)
            and re.fullmatch(r'[A-Za-z0-9_-]{1,180}', record['work_id'])
            and isinstance(record.get('owner_action_hash'), str)
            and re.fullmatch(r'[0-9a-f]{64}', record['owner_action_hash'])
            and type(record.get('binding_revision')) is int and record['binding_revision'] >= 0
            and isinstance(record.get('previous'), dict)
            and set(record['previous']) == {'channel', 'claude_session', 'codex_session'}
            and isinstance(record['previous']['channel'], str)
            and all(value is None or isinstance(value, str) for value in record['previous'].values())
            and agy_prev_valid
            and type(record.get('deadline')) in (int, float) and math.isfinite(record['deadline'])
            and isinstance(record.get('agents'), dict) and bool(record['agents'])
            and not set(record['agents']) - _AGENTS
            and isinstance(record.get('status'), str)
            and record.get('status') in _OPEN | {'cancelled', 'published','activated','expired'}
            and record.get('purpose','new') in ('new','audit')
            and (('audit_scope' not in record) if record.get('purpose','new')=='new' else
                (_audit_scope_valid(record.get('audit_scope')) and record['work_id']==record['previous']['channel'])))
        if valid:
            ready_sessions = set()
            previous_sessions = self._previous_sessions(record)
            for item in record['agents'].values():
                if (not isinstance(item, dict)
                        or not isinstance(item.get('attempt_id'), str)
                        or not re.fullmatch(r'[0-9a-f]{32}', item['attempt_id'])
                        or not isinstance(item.get('status'), str)
                        or item.get('status') not in {'pending', 'ready', 'failed', 'uncertain'}
                        or not isinstance(item.get('attempts'), list)
                        or (item['status'] == 'ready' and not self._session(item.get('session')))
                        or (item['status'] != 'ready' and item.get('session') is not None)):
                    valid = False
                    break
                if item['status'] == 'ready':
                    session = item['session']
                    if session in ready_sessions or session in previous_sessions:
                        valid = False
                        break
                    ready_sessions.add(session)
            if valid and record['status']=='activated':
                valid=(record.get('purpose')=='audit' and _status(record['agents'])=='ready'
                    and isinstance(record.get('activation_digest'),str)
                    and re.fullmatch(r'[0-9a-f]{64}',record['activation_digest']) is not None)
            elif valid and record['status'] in {'publishing', 'published'}:
                valid = _status(record['agents']) == 'ready'
                valid = valid and record.get('purpose','new')=='new'
                if valid and record['status'] == 'published':
                    valid = (type(record.get('published_binding_revision')) is int
                             and record['published_binding_revision'] == record['binding_revision']+1)
            elif (valid and record['status'] not in ('cancelled', 'expired')
                    and record['status'] != _status(record['agents'])):
                valid = False
        if not valid:
            raise InvalidStateError(f'Dữ liệu chuẩn bị phiên Desktop không hợp lệ: {self.request_file(project, request_id)}')
        return record

    @staticmethod
    def _session(value):
        return (isinstance(value, str) and bool(value.strip()) and len(value) <= 256
                and not any(ord(char) < 32 for char in value))

    def _read_active_from(self, project, *, v2=False):
        active = read_mapping(self._active_file(project, v2=v2))
        if not active:
            return {}
        if set(active) != {'request_id'}:
            raise InvalidStateError('Con trỏ chuẩn bị phiên Desktop không hợp lệ.')
        request_id = active['request_id']
        try:
            path = self._request_file_in(project, request_id, v2=v2)
        except ValueError as error:
            raise InvalidStateError('Con trỏ chuẩn bị phiên Desktop không hợp lệ.') from error
        return self._validate(read_mapping(path), project, request_id)

    def _read(self, project, request_id=None):
        if request_id is None:
            r1 = self._read_active_from(project, v2=False)
            r2 = self._read_active_from(project, v2=True)
            if r1 and r2:
                if r1['status'] in _OPEN and r2['status'] not in _OPEN:
                    return r1
                if r2['status'] in _OPEN and r1['status'] not in _OPEN:
                    return r2
                return r2 if r2.get('created_at', 0) >= r1.get('created_at', 0) else r1
            return r2 or r1
        try:
            path = self.request_file(project, request_id)
        except ValueError as error:
            raise InvalidStateError('Con trỏ chuẩn bị phiên Desktop không hợp lệ.') from error
        return self._validate(read_mapping(path), project, request_id)

    def read(self, project, request_id=None):
        with _project_state_transaction(self.paths, project):
            return self._read(project, request_id)

    def prepare(self, project, request_id, work_id, agents, *, owner_action_hash,
                now=None, timeout=600,purpose='new',audit_scope=None,grant=None):
        _identifier(request_id)
        _identifier(work_id)
        if (not isinstance(agents, (list, tuple)) or not agents
                or any(not isinstance(agent, str) or agent not in _AGENTS for agent in agents)
                or len(set(agents)) != len(agents)):
            raise ValueError('Chọn đúng Claude, Codex, Antigravity hoặc tổ hợp hợp lệ.')
        if not isinstance(owner_action_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', owner_action_hash):
            raise ValueError('Thiếu dấu vân tay thao tác của chủ.')
        if (purpose not in ('new','audit') or (purpose=='new' and audit_scope is not None)
                or (purpose=='audit' and not _audit_scope_valid(audit_scope))):
            raise ValueError('Mục đích/phạm vi chuẩn bị Desktop không hợp lệ.')
        stamp = _clock(now)
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('Thời hạn chuẩn bị không hợp lệ.')
        deadline = _clock(stamp + timeout)
        use_v2 = 'antigravity' in agents
        with _project_state_transaction(self.paths, project) as canonical:
            for flag in (False, True):
                existing = self._read_active_from(project, v2=flag)
                if existing and _due(existing, stamp):
                    self._expire_locked(project, existing, stamp)
            active = self._read(project)
            if active and active['request_id'] == request_id:
                if (active['work_id'] != work_id or set(active['agents']) != set(agents)
                        or active['owner_action_hash'] != owner_action_hash
                        or active.get('purpose','new')!=purpose or active.get('audit_scope')!=audit_scope):
                    raise ValueError('Mã yêu cầu đã dùng với nội dung khác.')
                return active  # A repeat does not launch again or renew a deadline.
            for flag in (False, True):
                other = self._read_active_from(project, v2=flag)
                if other and other['status'] in _OPEN:
                    raise ValueError('Đang chuẩn bị phiên khác; giữ nháp hoặc hủy yêu cầu cũ trước.')
            if (self._request_file_in(project, request_id, v2=False).exists()
                    or self._request_file_in(project, request_id, v2=True).exists()):
                raise ValueError('Không tái sử dụng mã yêu cầu cũ.')
            app = _read_app(self.paths, project)
            if not _app_live(app, stamp):
                raise ValueError('Cửa sổ dự án chưa sẵn sàng; giữ nguyên việc và kết nối cũ.')
            if purpose=='audit' and work_id!=app['channel']:
                raise ValueError('Audit chỉ chuẩn bị phiên phụ cho đúng việc đang được chọn.')
            if purpose == 'new':
                from traodoi_session_lock import check_launch_allowed
                check_launch_allowed(self.paths, canonical, agents)
            record = dict(version=1, project=canonical, request_id=request_id, work_id=work_id,
                owner_action_hash=owner_action_hash, status='pending', created_at=stamp,
                deadline=deadline, binding_revision=app.get('binding_revision', 0),
                previous={key: app[key] for key in ('channel', 'claude_session', 'codex_session')},
                agents={agent: dict(attempt_id=secrets.token_hex(16), status='pending',
                    session=None, attempts=[]) for agent in agents})
            if use_v2 or 'antigravity_session' in app:
                record['antigravity_previous'] = {
                    'antigravity_session': app.get('antigravity_session'),
                    'antigravity_binding_revision': app.get('antigravity_binding_revision', 0),
                }
            if purpose=='audit':record.update(purpose='audit',audit_scope=copy.deepcopy(audit_scope))
            if grant is not None:
                # SPEC V6.5 A: the grant in force when this request was prepared.
                record['grant']=copy.deepcopy(grant)
            path = self._request_file_in(project, request_id, v2=use_v2)
            write_mapping_atomic(path, record)
            write_mapping_atomic(self._active_file(project, v2=use_v2), {'request_id': request_id})
            return record

    def _current(self, project, request_id):
        record = self._read(project)
        if not record or record['request_id'] != request_id or record['status'] not in _OPEN:
            raise ValueError('Yêu cầu phiên đã hủy hoặc không còn hiện hành.')
        return record

    @staticmethod
    def _check_deadline(record, now=None):
        stamp = _clock(now)
        if stamp >= record['deadline']:
            raise LaunchExpired('Yêu cầu phiên đã hết hạn; giữ nguyên nháp và kết nối cũ.')
        return stamp

    def _check_snapshot(self, project, record, now=None):
        stamp = self._check_deadline(record, now)
        app = _read_app(self.paths, project)
        if (not _app_live(app, stamp)
                or app.get('binding_revision', 0) != record['binding_revision']
                or any(app.get(key) != value for key, value in record['previous'].items())):
            raise ValueError('Dự án/việc/kết nối đã thay đổi; cần xem trước lại.')
        agy_prev = record.get('antigravity_previous')
        if isinstance(agy_prev, dict):
            if (app.get('antigravity_session') != agy_prev['antigravity_session']
                    or app.get('antigravity_binding_revision', 0) != agy_prev['antigravity_binding_revision']):
                raise ValueError('Dự án/việc/kết nối đã thay đổi; cần xem trước lại.')

    @staticmethod
    def _agent(record, agent, attempt_id=None):
        item = record['agents'].get(agent)
        if not item or (attempt_id is not None and item['attempt_id'] != attempt_id):
            raise ValueError('Agent hoặc lượt mở phiên đã cũ; không nhận kết quả muộn.')
        return item

    def _save(self, project, record):
        if record['status'] not in {'cancelled', 'publishing', 'published','activated','expired'}:
            record['status'] = _status(record['agents'])
        path = self._request_file_in(project, record['request_id'], v2=self._is_v2_record(record))
        write_mapping_atomic(path, record)
        return record

    def _expire_locked(self, project, record, stamp):
        """Caller holds the project transaction. Terminal; never re-sends or re-creates."""
        record['status'] = 'expired'
        record['expired_at'] = stamp
        return self._save(project, record)

    def expire_due(self, project, now=None):
        """SPEC V6.5 C: persist expiry of the active preparation once its deadline passed."""
        stamp = _clock(now)
        with _project_state_transaction(self.paths, project):
            for flag in (False, True):
                candidate = self._read_active_from(project, v2=flag)
                if candidate and _due(candidate, stamp):
                    self._expire_locked(project, candidate, stamp)
            return self._read(project)

    def ready(self, project, request_id, agent, session, attempt_id, *, work_id,
              binding_revision, now=None, reconcile=False):
        if type(reconcile) is not bool:
            raise ValueError('Trạng thái đối chiếu phiên không hợp lệ.')
        with _project_state_transaction(self.paths, project):
            record = self._current(project, request_id)
            self._check_snapshot(project, record, now)
            item = self._agent(record, agent, attempt_id)
            if (record['work_id'] != work_id or type(binding_revision) is not int
                    or record['binding_revision'] != binding_revision
                    or not self._session(session)
                    or session in self._previous_sessions(record)):
                raise ValueError('Biên nhận không khớp việc, revision hoặc phiên mới.')
            if item['status'] == 'ready':
                if item['session'] != session:
                    raise ValueError('Lượt mở đã nhận một phiên khác; không ghi đè.')
                return record
            if item['status'] != 'pending' and not (reconcile and item['status']=='uncertain'):
                raise ValueError('Lượt mở này đã lỗi/chưa rõ; phải đối chiếu trước khi tiếp tục.')
            if any(other.get('session') == session for name, other in record['agents'].items() if name != agent):
                raise ValueError('Hai agent không được dùng cùng định danh phiên.')
            item.update(status='ready', session=session)
            return self._save(project, record)

    def fail(self, project, request_id, agent, attempt_id, message, *, uncertain=False):
        if type(uncertain) is not bool or not isinstance(message, str) or not message.strip():
            raise ValueError('Thiếu trạng thái/lý do mở phiên lỗi.')
        with _project_state_transaction(self.paths, project):
            record = self._current(project, request_id)
            item = self._agent(record, agent, attempt_id)
            if item['status'] != 'pending':
                raise ValueError('Lượt mở đã có kết quả; không ghi đè.')
            item.update(status='uncertain' if uncertain else 'failed', error=message)
            return self._save(project, record)

    def retry(self, project, request_id, agent):
        with _project_state_transaction(self.paths, project):
            record = self._current(project, request_id)
            self._check_snapshot(project, record)
            item = self._agent(record, agent)
            if item['status'] == 'uncertain':
                raise ValueError('Kết quả gửi chưa rõ; cần đối chiếu, không tự gửi lại.')
            if item['status'] != 'failed':
                raise ValueError('Chỉ thử lại phần đã có lỗi xác định.')
            item['attempts'].append({key: value for key, value in item.items() if key != 'attempts'})
            item.update(attempt_id=secrets.token_hex(16), status='pending', session=None)
            item.pop('error', None)
            item.pop('dispatch', None)
            item.pop('notification', None)
            return self._save(project, record)

    def cancel(self, project, request_id):
        with _project_state_transaction(self.paths, project):
            record = None
            for flag in (False, True):
                candidate = self._read_active_from(project, v2=flag)
                if candidate and candidate['request_id'] == request_id:
                    record = candidate
                    break
            if not record:
                raise ValueError('Yêu cầu không còn hiện hành.')
            if record['status'] in {'publishing', 'published','activated'}:
                raise ValueError('Đang/đã công bố việc; không hủy như một yêu cầu chuẩn bị.')
            record['status'] = 'cancelled'
            return self._save(project, record)

    def invalidate_stale(self, project, request_id, reason):
        """Terminate an open preparation whose owner preview/snapshot is no longer valid.

        Never overwrites publishing/published/activated records or discards an uncertain send:
        any still-pending agent is marked failed with ``reason`` so sidecars/dispatchers stop
        retrying immediately; if no agent is uncertain, the launch becomes terminal ``cancelled``
        with ``invalidated_reason`` so bindings and the GUI composer unlock immediately.
        """
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError('Thiếu lý do vô hiệu hóa chuẩn bị phiên.')
        clean_reason = ' '.join(reason.split())[:400]
        with _project_state_transaction(self.paths, project):
            record = self._current(project, request_id)
            if record['status'] in {'publishing', 'published', 'activated'}:
                raise ValueError('Đang/đã công bố việc; không hủy như một yêu cầu chuẩn bị.')
            for item in record['agents'].values():
                if item['status'] == 'pending':
                    item.update(status='failed', error=clean_reason)
            record['invalidated_reason'] = clean_reason
            if any(item['status'] == 'uncertain' for item in record['agents'].values()):
                record['status'] = 'uncertain'
            else:
                record['status'] = 'cancelled'
            return self._save(project, record)

    def require_ready(self, project, request_id, *, owner_action_hash, now=None,purpose='new'):
        with _project_state_transaction(self.paths, project):
            record = self._current(project, request_id)
            self._check_snapshot(project, record, now)
            if purpose not in ('new','audit') or record.get('purpose','new')!=purpose:
                raise ValueError('Mục đích chuẩn bị không khớp; audit không được công bố như Việc mới.')
            if record['owner_action_hash'] != owner_action_hash:
                raise ValueError('Nội dung thao tác đã thay đổi; cần xem trước lại.')
            if record['status'] != 'ready':
                raise ValueError('Chưa đủ các phiên mới sẵn sàng; giữ nguyên nháp và việc cũ.')
            return record


def binding_reserved(paths, project):
    """Caller holds the project transaction; corruption must fail closed."""
    record = LaunchManager(paths)._read(project)
    # SPEC V6.5 C: an expirable preparation past its deadline no longer fences the binding.
    return bool(record and record['status'] in _OPEN and not _due(record, _clock()))


class LaunchPublication:
    """Called only inside the existing project/work/history transaction."""
    def __init__(self, paths, project, request_id, owner_action_hash):
        self.paths, self.project = paths, str(_project(project))
        self.manager = LaunchManager(paths)
        self.before_request = self.manager.require_ready(self.project, request_id,
            owner_action_hash=owner_action_hash)
        self.record = copy.deepcopy(self.before_request)
        self.before_app = _read_app(paths, self.project)
        self.before_binding = _read_bindings(paths)['projects'].get(self.project)
        if self.before_binding != {key:self.before_app.get(key) for key in ('claude_session','codex_session')}:
            raise ValueError('Kết nối đang dùng và kết nối nhớ không khớp; cần đối chiếu.')
        self.after_app = dict(self.before_app, channel=self.record['work_id'],
                              binding_revision=self.record['binding_revision']+1)
        self.after_app.pop('incident_pending', None)
        for agent, receipt in self.record['agents'].items():
            self.after_app[agent+'_session'] = receipt['session']
            if agent == 'antigravity':
                self.after_app['antigravity_binding_revision'] = self.before_app.get('antigravity_binding_revision', 0) + 1
        self.started = False

    def snapshot(self):
        return dict(request=copy.deepcopy(self.before_request), before_app=self.before_app,
                    after_app=self.after_app, before_binding=self.before_binding)

    @classmethod
    def from_snapshot(cls, paths, project, saved):
        """Reconstruct only the exact immutable request left by this transaction."""
        if not isinstance(saved, dict) or set(saved) != {'request','before_app','after_app','before_binding'}:
            raise ValueError('Nhật ký chuyển phiên hỏng; không phục hồi bằng suy đoán.')
        obj = cls.__new__(cls)
        obj.paths, obj.project, obj.manager = paths, str(_project(project)), LaunchManager(paths)
        request = saved['request']
        if not isinstance(request, dict):
            raise ValueError('Thiếu yêu cầu mở phiên trong nhật ký.')
        obj.before_request = obj.manager._validate(request, obj.project, request.get('request_id'))
        if request.get('purpose','new')!='new':
            raise ValueError('Nhật ký Việc mới không được chuyển phiên audit thành phiên nhận chính.')
        if request['status'] != 'ready':
            raise ValueError('Nhật ký không xuất phát từ các phiên đã sẵn sàng.')
        obj.record = obj.manager._read(obj.project,request['request_id'])
        expected = dict(request, status=obj.record.get('status'))
        if expected['status'] == 'published':
            expected['published_binding_revision'] = request['binding_revision']+1
        if obj.record != expected or expected['status'] not in {'ready','publishing','published'}:
            raise ValueError('Yêu cầu đã đổi sau khi ngắt giao dịch; không ghi đè.')
        if expected['status'] != 'published' and obj.manager._read(obj.project).get('request_id') != request['request_id']:
            raise ValueError('Đã có reservation khác; không phục hồi yêu cầu mở cũ.')
        obj.before_app, obj.after_app, obj.before_binding = (
            saved['before_app'], saved['after_app'], saved['before_binding'])
        if (not isinstance(obj.before_app, dict) or not isinstance(obj.after_app, dict)
                or obj.before_app.get('project') != obj.project
                or obj.before_app.get('binding_revision',0) != request['binding_revision']
                or any(obj.before_app.get(key) != value for key,value in request['previous'].items())
                or obj.before_binding != {key:obj.before_app.get(key) for key in ('claude_session','codex_session')}):
            raise ValueError('Snapshot kết nối trước giao dịch không khớp yêu cầu.')
        after = dict(obj.before_app, channel=request['work_id'], binding_revision=request['binding_revision']+1)
        after.pop('incident_pending',None)
        for agent,item in request['agents'].items():
            after[agent+'_session'] = item['session']
            if agent == 'antigravity':
                after['antigravity_binding_revision'] = obj.before_app.get('antigravity_binding_revision', 0) + 1
        if after != obj.after_app:
            raise ValueError('Snapshot kết nối sau giao dịch không khớp biên nhận.')
        obj.started = True
        return obj

    def begin(self):
        self.started = True
        self.record['status'] = 'publishing'
        self.manager._save(self.project, self.record)

    def commit(self):
        self.manager._check_snapshot(self.project, self.record)
        _remember_binding(self.paths, self.project, self.after_app['claude_session'],
                          self.after_app['codex_session'], select=False)
        if 'antigravity' in self.record['agents']:
            _write_antigravity_binding(
                self.paths, self.project,
                self.after_app['antigravity_session'],
                self.after_app['antigravity_binding_revision'],
            )
            write_mapping_atomic(
                self.paths.antigravity_handover_file(self.project),
                dict(session=self.after_app['antigravity_session'],
                     submitted_ns=time.time_ns(), kind='manual', turn_id=None),
            )
        # Option A: write only legacy-compatible fields to apps/<hash>.json.
        _write_app_file(self.paths, self.project, self.after_app)
        self.record.update(status='published',
                           published_binding_revision=self.after_app['binding_revision'])
        self.manager._save(self.project, self.record)

    def rollback(self, *, preserve_liveness=False):
        if not self.started:
            return
        current = _read_app(self.paths, self.project)
        keys = ['channel', 'claude_session', 'codex_session', 'binding_revision']
        if 'antigravity' in self.record['agents'] or 'antigravity_session' in self.before_app:
            keys.extend(('antigravity_session', 'antigravity_binding_revision'))
        if not any(all(current.get(key, 0 if key in ('binding_revision', 'antigravity_binding_revision') else None)
                       == expected.get(key, 0 if key in ('binding_revision', 'antigravity_binding_revision') else None)
                       for key in keys) for expected in (self.before_app, self.after_app)):
            raise OSError('Kết nối đã đổi ngoài giao dịch; giữ nhật ký phục hồi, không ghi đè.')
        restored = dict(self.before_app)
        if preserve_liveness:
            restored.update({key:current[key] for key in ('pid','heartbeat_at')})
        _write_app_file(self.paths, self.project, restored)
        if 'antigravity' in self.record['agents']:
            agy_file = self.paths.antigravity_binding_file(self.project)
            if 'antigravity_session' in self.before_app:
                _write_antigravity_binding(
                    self.paths, self.project,
                    self.before_app['antigravity_session'],
                    self.before_app.get('antigravity_binding_revision', 0),
                )
            else:
                agy_file.unlink(missing_ok=True)
        with _state_transaction(self.paths, 'bindings'):
            bindings = _read_bindings(self.paths)
            desired = {key:self.after_app[key] for key in ('claude_session','codex_session')}
            if bindings['projects'].get(self.project) not in (self.before_binding, desired):
                raise OSError('Kết nối nhớ đã đổi; không ghi đè phần của bên khác.')
            if self.before_binding is None:
                bindings['projects'].pop(self.project, None)
            else:
                bindings['projects'][self.project] = self.before_binding
            # Keep every other project and the current last_project selection.
            write_mapping_atomic(self.paths.bindings_file, bindings)
        self.manager._save(self.project, copy.deepcopy(self.before_request))

    def finish_recovery(self):
        with _state_transaction(self.paths,'bindings'):
            bindings = _read_bindings(self.paths)
            desired = {key:self.after_app[key] for key in ('claude_session','codex_session')}
            current = bindings['projects'].get(self.project)
            if current not in (self.before_binding,desired):
                raise ValueError('Kết nối nhớ đã đổi; giữ nguyên để đối chiếu.')
            if current != desired:
                bindings['projects'][self.project] = desired
                write_mapping_atomic(self.paths.bindings_file,bindings)
        self.record.update(status='published',published_binding_revision=self.after_app['binding_revision'])
        self.manager._save(self.project,self.record)
