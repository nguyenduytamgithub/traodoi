"""Durable preparation receipts for owner-requested Desktop sessions.

Preparation never publishes work or transfers a binding. The caller must still
validate native Desktop identity and commit the owner action separately.
"""
import hashlib
import math
import re
import secrets
import time

from traodoi_bridge import (InvalidStateError, _app_live, _project,
    _project_state_transaction, _read_app, read_mapping, write_mapping_atomic)


_AGENTS = {'claude', 'codex'}
_OPEN = {'pending', 'ready', 'failed', 'uncertain'}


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


class LaunchManager:
    def __init__(self, paths):
        self.paths = paths

    def _directory(self, project):
        key = hashlib.sha256(str(_project(project)).encode('utf-8')).hexdigest()
        return self.paths.home / 'launches' / key

    def request_file(self, project, request_id):
        request_id = _identifier(request_id)
        key = hashlib.sha256(request_id.encode('utf-8')).hexdigest()
        return self._directory(project) / 'requests' / (key + '.json')

    def _active_file(self, project):
        return self._directory(project) / 'active.json'

    def _validate(self, record, project, request_id):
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
            and type(record.get('deadline')) in (int, float) and math.isfinite(record['deadline'])
            and isinstance(record.get('agents'), dict) and bool(record['agents'])
            and not set(record['agents']) - _AGENTS
            and isinstance(record.get('status'), str)
            and record.get('status') in _OPEN | {'cancelled'})
        if valid:
            ready_sessions = set()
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
                    if (session in ready_sessions or session in
                            (record['previous']['claude_session'], record['previous']['codex_session'])):
                        valid = False
                        break
                    ready_sessions.add(session)
            if valid and record['status'] != 'cancelled' and record['status'] != _status(record['agents']):
                valid = False
        if not valid:
            raise InvalidStateError(f'Dữ liệu chuẩn bị phiên Desktop không hợp lệ: {self.request_file(project, request_id)}')
        return record

    @staticmethod
    def _session(value):
        return (isinstance(value, str) and bool(value.strip()) and len(value) <= 256
                and not any(ord(char) < 32 for char in value))

    def _read(self, project, request_id=None):
        if request_id is None:
            active = read_mapping(self._active_file(project))
            if not active:
                return {}
            if set(active) != {'request_id'}:
                raise InvalidStateError('Con trỏ chuẩn bị phiên Desktop không hợp lệ.')
            request_id = active['request_id']
        try:
            path = self.request_file(project, request_id)
        except ValueError as error:
            raise InvalidStateError('Con trỏ chuẩn bị phiên Desktop không hợp lệ.') from error
        return self._validate(read_mapping(path), project, request_id)

    def read(self, project, request_id=None):
        with _project_state_transaction(self.paths, project):
            return self._read(project, request_id)

    def prepare(self, project, request_id, work_id, agents, *, owner_action_hash,
                now=None, timeout=600):
        _identifier(request_id)
        _identifier(work_id)
        if (not isinstance(agents, (list, tuple)) or not agents
                or any(not isinstance(agent, str) or agent not in _AGENTS for agent in agents)
                or len(set(agents)) != len(agents)):
            raise ValueError('Chọn đúng Claude, Codex hoặc cả hai.')
        if not isinstance(owner_action_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', owner_action_hash):
            raise ValueError('Thiếu dấu vân tay thao tác của chủ.')
        stamp = _clock(now)
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('Thời hạn chuẩn bị không hợp lệ.')
        deadline = _clock(stamp + timeout)
        with _project_state_transaction(self.paths, project) as canonical:
            active = self._read(project)
            if active and active['request_id'] == request_id:
                if (active['work_id'] != work_id or set(active['agents']) != set(agents)
                        or active['owner_action_hash'] != owner_action_hash):
                    raise ValueError('Mã yêu cầu đã dùng với nội dung khác.')
                return active  # A repeat does not launch again or renew a deadline.
            if active and active['status'] in _OPEN:
                raise ValueError('Đang chuẩn bị phiên khác; giữ nháp hoặc hủy yêu cầu cũ trước.')
            path = self.request_file(project, request_id)
            if path.exists():
                raise ValueError('Không tái sử dụng mã yêu cầu cũ.')
            app = _read_app(self.paths, project)
            if not _app_live(app, stamp):
                raise ValueError('Cửa sổ dự án chưa sẵn sàng; giữ nguyên việc và kết nối cũ.')
            record = dict(version=1, project=canonical, request_id=request_id, work_id=work_id,
                owner_action_hash=owner_action_hash, status='pending', created_at=stamp,
                deadline=deadline, binding_revision=app.get('binding_revision', 0),
                previous={key: app[key] for key in ('channel', 'claude_session', 'codex_session')},
                agents={agent: dict(attempt_id=secrets.token_hex(16), status='pending',
                    session=None, attempts=[]) for agent in agents})
            write_mapping_atomic(path, record)
            write_mapping_atomic(self._active_file(project), {'request_id': request_id})
            return record

    def _current(self, project, request_id):
        record = self._read(project)
        if not record or record['request_id'] != request_id or record['status'] not in _OPEN:
            raise ValueError('Yêu cầu phiên đã hủy hoặc không còn hiện hành.')
        return record

    def _check_snapshot(self, project, record, now=None):
        stamp = _clock(now)
        if stamp >= record['deadline']:
            raise ValueError('Yêu cầu phiên đã hết hạn; giữ nguyên nháp và kết nối cũ.')
        app = _read_app(self.paths, project)
        if (not _app_live(app, stamp)
                or app.get('binding_revision', 0) != record['binding_revision']
                or any(app.get(key) != value for key, value in record['previous'].items())):
            raise ValueError('Dự án/việc/kết nối đã thay đổi; cần xem trước lại.')

    @staticmethod
    def _agent(record, agent, attempt_id=None):
        item = record['agents'].get(agent)
        if not item or (attempt_id is not None and item['attempt_id'] != attempt_id):
            raise ValueError('Agent hoặc lượt mở phiên đã cũ; không nhận kết quả muộn.')
        return item

    def _save(self, project, record):
        if record['status'] != 'cancelled':
            record['status'] = _status(record['agents'])
        write_mapping_atomic(self.request_file(project, record['request_id']), record)
        return record

    def ready(self, project, request_id, agent, session, attempt_id, *, work_id,
              binding_revision, now=None):
        with _project_state_transaction(self.paths, project):
            record = self._current(project, request_id)
            self._check_snapshot(project, record, now)
            item = self._agent(record, agent, attempt_id)
            if (record['work_id'] != work_id or type(binding_revision) is not int
                    or record['binding_revision'] != binding_revision
                    or not self._session(session)
                    or session in (record['previous']['claude_session'], record['previous']['codex_session'])):
                raise ValueError('Biên nhận không khớp việc, revision hoặc phiên mới.')
            if item['status'] == 'ready':
                if item['session'] != session:
                    raise ValueError('Lượt mở đã nhận một phiên khác; không ghi đè.')
                return record
            if item['status'] != 'pending':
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
            return self._save(project, record)

    def cancel(self, project, request_id):
        with _project_state_transaction(self.paths, project):
            record = self._read(project)
            if not record or record['request_id'] != request_id:
                raise ValueError('Yêu cầu không còn hiện hành.')
            record['status'] = 'cancelled'
            return self._save(project, record)

    def require_ready(self, project, request_id, *, owner_action_hash, now=None):
        with _project_state_transaction(self.paths, project):
            record = self._current(project, request_id)
            self._check_snapshot(project, record, now)
            if record['owner_action_hash'] != owner_action_hash:
                raise ValueError('Nội dung thao tác đã thay đổi; cần xem trước lại.')
            if record['status'] != 'ready':
                raise ValueError('Chưa đủ các phiên mới sẵn sàng; giữ nguyên nháp và việc cũ.')
            return record


def binding_reserved(paths, project):
    """Caller holds the project transaction; corruption must fail closed."""
    record = LaunchManager(paths)._read(project)
    return bool(record and record['status'] in _OPEN)
