"""Private-owner Telegram controller; all canonical writes belong to the GUI."""
import hashlib
import json
import os
from pathlib import Path
import threading
import time

from traodoi_bridge import RuntimePaths, canonical_project, session_lock, listener_status
from traodoi_owner import OwnerActions, PLANS, ASSIGNEES
from traodoi_suffixes import load_setting, setting_revision
from traodoi_telegram_api import BotAPI, TelegramError, split_text
from traodoi_telegram_state import TelegramStore


def _id(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:32]


def project_key(project):
    return hashlib.sha256(canonical_project(project).encode()).hexdigest()[:24]


class TelegramController:
    def __init__(self, core, store, api):
        self.core, self.store, self.api = core, store, api
        self.owner = OwnerActions(core)
        self.lock = threading.RLock()
        self.source, self.serial, self.now = 'initial', 0, time.time()
        self.identity = self._identity()
        old_identity = store.read('generation').get('identity')
        if old_identity != self.identity:
            # Preserve old evidence but reset context/cursors before a new owner can read.
            store.write('generation', {'identity': self.identity})
            store.write('session', {})
            store.write('poll', {})
        for name, record in store.records('out-'):
            if record.get('status') == 'sending':
                store.write(name, {**record, 'status': 'uncertain'})

    def _identity(self):
        cfg = self.store.settings()
        return [cfg[k] for k in ('bot_id', 'owner_user_id', 'chat_id')]

    def _view(self, project):
        view = self.store.read('view-' + project_key(project))
        if not view or not 0 <= self.now - view.get('at', 0) <= 10:
            raise ValueError('GUI chưa kết nối. Bản nháp được giữ lại.')
        return {k: view.get(k, '') for k in ('project', 'thread', 'instance_id', 'selection')}

    def _context(self):
        session = self.store.read('session')
        context = session.get('context')
        if not context or context['project'] not in self.store.settings()['projects']:
            raise ValueError('Hãy chọn dự án và công việc trước.')
        if self._view(context['project']) != context:
            raise ValueError('Lựa chọn trên PC đã đổi. Giữ bản nháp; mở /projects để chọn lại.')
        return context

    def _emit(self, text, buttons=(), *, key=None, chat_id=None):
        self.serial += 1
        key = _id(self.identity, key or _id(self.source, self.serial))
        context = self.store.read('session').get('context')
        keyboard = []
        for i, (label, action, payload) in enumerate(buttons):
            token = _id(key, i)
            name = 'button-' + token
            if not self.store.read(name):
                self.store.write(name, dict(action=action, payload=payload, context=context,
                    expires_at=self.now + 600, owner=self.store.settings()['owner_user_id'], identity=self.identity,
                    intent_revision=self.store.read('session').get('intent_revision', 0)))
            keyboard.append([{'text': label, 'callback_data': 'td:' + token}])
        chunks = split_text(text or ' ', 3900)
        for index, chunk in enumerate(chunks):
            record_name = 'out-' + _id(key, index)
            if self.store.read(record_name):
                continue
            sequence = self.store.mutate('sequence', lambda s: {'value': s.get('value', 0) + 1})['value']
            parameters = {'chat_id': chat_id or self.store.settings()['chat_id'],
                'text': (f'[{index + 1}/{len(chunks)}]\n' if len(chunks) > 1 else '') + chunk}
            if index == len(chunks) - 1 and keyboard:
                parameters['reply_markup'] = {'inline_keyboard': keyboard}
            self.store.write(record_name, dict(method='sendMessage', parameters=parameters,
                status='pending', order=sequence, created_at=self.now, identity=self.identity,
                pairing=chat_id is not None))

    def _session(self, **changes):
        return self.store.mutate('session', lambda s: {**s, **changes,
            'intent_revision': s.get('intent_revision', 0) + (1 if 'draft' in changes else 0)})

    def _answer_callback(self, callback):
        callback_id = callback.get('id')
        if not isinstance(callback_id, str) or not callback_id:
            return
        name = 'out-' + _id(self.identity, 'answerCallbackQuery', callback_id)
        if self.store.read(name):
            return
        sequence = self.store.mutate('sequence', lambda s: {'value': s.get('value', 0) + 1})['value']
        self.store.write(name, {'method': 'answerCallbackQuery',
            'parameters': {'callback_query_id': callback_id}, 'identity': self.identity,
            'status': 'pending', 'order': sequence, 'created_at': self.now})

    def _projects(self):
        self._emit('Chọn dự án đang kết nối:', [(p, 'project', p) for p in self.store.settings()['projects']])

    def _panel(self):
        context = self._context()
        state = self.core.fold(self.core._read_events(context['thread']) or []) if context['thread'] else {}
        extend = ([('Thêm 3 lượt', 'control', ['extend', True])]
            if state and state.get('status') != 'closed' and not self.core.discussion_active(state) else [])
        self._emit(f"Dự án: {context['project']}\nViệc: {context['thread'] or '(chưa chọn)'}", [
            ('Dự án', 'projects', None),
            ('Trạng thái', 'status', None), ('Công việc', 'threads', ['open', 0]),
            ('Lịch sử', 'history', 0), ('Thảo luận', 'draft', 'discussion'),
            ('Việc mới', 'draft', 'new'), ('CHỐT', 'draft', 'decision'),
            ('Cho trao đổi', 'control', ['allow', True]), ('Dừng trao đổi', 'control', ['allow', False]),
            *extend, ('Đóng việc', 'control', ['close', True]),
            ('Mở lại', 'control', ['reopen', True]), ('Hậu tố thảo luận', 'suffix', 'discussion'),
            ('Hậu tố CHỐT', 'suffix', 'decision'), ('Mở thư mục dự án', 'open_draft', None),
            ('Trợ giúp', 'help', None), ('Hủy', 'cancel', None)])

    def _job(self, op, payload, *, intent=None):
        context = self._context()
        ident = _id(intent or self.source, op)
        cfg = self.store.settings()
        name = 'job-' + ident
        if not self.store.read(name):
            order = self.store.mutate('sequence', lambda s: {'value': s.get('value', 0) + 1})['value']
            self.store.write(name, dict(id=ident, project=context['project'], bot_id=cfg['bot_id'],
                user_id=cfg['owner_user_id'], chat_id=cfg['chat_id'], instance_id=context['instance_id'],
                selection=context['selection'], created_at=self.now, order=order, op=op, payload=payload))
        if op in ('owner', 'suffix_save'):
            draft = self.store.read('session').get('draft')
            if draft:
                self._session(draft={**draft, 'pending_job': ident})
        self._emit('Đã xếp yêu cầu chờ GUI xác nhận lưu. Chưa phải kết quả thực hiện của agent.')

    def _prepare(self, action, *, body='', force_confirmation=False, **kw):
        context = self._context()
        request = self.owner.prepare(context['project'], context['thread'], action,
            body=body, action_id=_id(self.source, action), **kw)
        if action == 'chat' and not request['requires_confirmation'] and not force_confirmation:
            self._job('owner', {'request': request, 'confirmation': None})
        else:
            label = 'Xác nhận CHỐT' if action == 'decision' else 'Xác nhận'
            preview = (f"Dự án: {request['project']}\nCông việc: {request['thread']}\n\n"
                + request['payload'].get('text', action))
            if request.get('replacing'):
                preview += '\n\nSẽ thay thế: ' + ', '.join(request['replacing'])
            self._emit(preview, [(label, 'confirm', request), ('Hủy', 'cancel', None)])

    def _draft_preview(self):
        session = self.store.read('session')
        draft = session.get('draft') or {}
        context = self._context()
        if draft.get('context') != context:
            raise ValueError('Bản nháp thuộc lựa chọn khác; chọn lại đúng việc hoặc hủy và soạn mới.')
        body = '\n'.join(draft.get('parts', []))
        if not body.strip():
            raise ValueError('Bản nháp đang trống.')
        if draft['kind'] == 'decision':
            self._emit('Chọn phương án:', [(p, 'plan', p) for p in PLANS])
        elif draft['kind'] == 'new':
            self._emit(body, [('Gửi', 'new_mode', False), ('Thảo luận', 'new_mode', True)])
        else:
            self._prepare(draft['kind'], body=body, force_confirmation=draft['kind'] == 'chat')

    def _action(self, action, payload):
        if action == 'project':
            if payload not in self.store.settings()['projects']:
                raise ValueError('Dự án chưa được cho phép.')
            self._session(context=self._view(payload))
            self._panel()
        elif action in ('menu', 'status'):
            self._panel() if action == 'menu' else self._status()
        elif action == 'projects':
            self._projects()
        elif action == 'draft':
            self._context()
            self._session(draft={'kind': payload, 'parts': [], 'context': self._context()})
            self._emit('Soạn nhiều phần hoặc gửi tệp UTF-8 .txt. Bấm Xem trước khi hoàn tất.', [('Xem trước', 'preview', None), ('Hủy', 'cancel', None)])
        elif action == 'preview':
            self._draft_preview()
        elif action == 'plan':
            s = self.store.read('session')
            self._session(draft={**s['draft'], 'plan': payload})
            self._emit('Giao cho:', [(p, 'assignee', p) for p in ASSIGNEES])
        elif action in ('assignee', 'new_mode'):
            d = self.store.read('session')['draft']
            if action == 'assignee':
                self._prepare('decision', body='\n'.join(d['parts']), plan=d['plan'], assignee=payload)
            else:
                self._prepare('new', body='\n'.join(d['parts']), discussion=payload)
        elif action == 'confirm':
            self._job('owner', {'request': payload, 'confirmation': payload['confirmation']}, intent=payload['action_id'])
        elif action == 'control':
            self._prepare(payload[0], on=payload[1])
        elif action == 'cancel':
            self._session(draft=None)
            self._emit('Đã hủy bản nháp; lịch sử không thay đổi.')
        elif action == 'threads':
            self._threads(*(payload or ['open', 0]))
        elif action == 'select':
            c = self._context()
            if payload not in self.core.thread_ids_for_project(c['project']):
                raise ValueError('Không tìm thấy công việc trong dự án.')
            self._job('select', {'thread': payload})
        elif action == 'history':
            self._history(payload or 0)
        elif action == 'history_export':
            self._history_export()
        elif action == 'help':
            from traodoi_help import HELP_TEXT
            self._emit(HELP_TEXT)
        elif action == 'suffix':
            self._context()
            value = load_setting(self.core.BUS, payload, self.core.DISCUSSION_REQUIREMENTS)
            self._session(draft={'kind': 'suffix', 'suffix_kind': payload, 'value': value,
                'expected': setting_revision(value), 'parts': [], 'context': self._context()})
            self._emit(f"Hậu tố {payload}; bật={value['enabled']}\n{value['text']}", [
                ('Bật/tắt', 'suffix_toggle', None), ('Sửa nội dung', 'suffix_edit', None),
                ('Khôi phục mặc định', 'suffix_reset', None), ('Lưu hậu tố', 'suffix_save', None), ('Hủy', 'cancel', None)])
        elif action.startswith('suffix_'):
            self._context()
            d = self.store.read('session')['draft']
            if d.get('kind') != 'suffix':
                raise ValueError('Mở lại menu hậu tố.')
            if action == 'suffix_toggle':
                d['value']['enabled'] = not d['value']['enabled']
            elif action == 'suffix_edit':
                d['editing'] = True
                d['parts'] = []
            elif action == 'suffix_reset':
                d['value'] = {'enabled': True, 'text': self.core.DISCUSSION_REQUIREMENTS}
            elif action == 'suffix_save':
                self._job('suffix_save', {'kind': d['suffix_kind'], 'value': d['value'], 'expected': d['expected']})
                return
            self._session(draft=d)
            self._emit(f"Bản nháp hậu tố; bật={d['value']['enabled']}\n{d['value']['text']}", [
                ('Bật/tắt', 'suffix_toggle', None), ('Sửa nội dung', 'suffix_edit', None),
                ('Khôi phục mặc định', 'suffix_reset', None), ('Lưu hậu tố', 'suffix_save', None), ('Hủy', 'cancel', None)])
        elif action == 'open_draft':
            self._context()
            self._session(draft={'kind': 'open_project', 'parts': [], 'context': self._context()})
            self._emit('Gửi đường dẫn thư mục dự án hiện có trên máy.')
        elif action == 'open_confirm':
            self._job('open_project', {'path': canonical_project(payload)})

    def handle_update(self, update, *, now=None):
        with self.lock:
            self.now = time.time() if now is None else now
            ident = update.get('update_id')
            if type(ident) is not int:
                return
            name = self._input_name(ident)
            old = self.store.read(name)
            if old.get('status') in ('done', 'uncertain'):
                return
            self.source, self.serial = 'update-' + _id(self.identity, ident), 0
            if old.get('status') == 'processing':
                self.store.write(name, {**old, 'status': 'uncertain'})
                self._emit('Yêu cầu bị gián đoạn; kiểm tra lịch sử và bản nháp trước khi thao tác lại.')
                return
            self.store.write(name, {'update': update, 'status': 'processing'})
            try:
                self._handle(update)
            except (ValueError, TelegramError) as exc:
                if self.store.authorized(update):
                    self._emit(str(exc))
            self.store.write(name, {'update': update, 'status': 'done'})

    def _handle(self, update):
        if self._identity() != self.identity:
            return
        if not self.store.authorized(update):
            m = update.get('message', {})
            if not isinstance(m, dict):
                return
            text = m.get('text', '')
            sender, chat = m.get('from'), m.get('chat')
            if (not self.store.settings()['enabled'] and isinstance(text, str) and text.startswith('/start ')
                    and isinstance(sender, dict) and isinstance(chat, dict) and sender.get('is_bot') is False):
                if self.store.offer_pairing(text[7:].strip(), sender.get('id'), chat.get('id'),
                        private=chat.get('type') == 'private', now=self.now):
                    self._emit('Chờ xác nhận ghép đôi trên PC.', chat_id=m['chat']['id'])
            return
        callback = update.get('callback_query')
        if callback:
            data = callback.get('data', '')
            if not data.startswith('td:') or len(data) != 35:
                raise ValueError('Nút không hợp lệ.')
            name = 'button-' + data[3:]
            b = self.store.read(name)
            if not b or b.get('identity') != self.identity or b.get('owner') != self.store.settings()['owner_user_id'] or self.now > b['expires_at']:
                raise ValueError('Nút đã hết hạn. Mở menu mới.')
            if b.get('consumed'):
                self._answer_callback(callback)
                self._emit('Nút đã được dùng; kiểm tra trạng thái yêu cầu, không gửi lại.')
                return
            if (b['action'] in ('preview', 'plan', 'assignee', 'new_mode', 'confirm', 'open_confirm')
                    or b['action'].startswith('suffix_')):
                if b.get('intent_revision') != self.store.read('session').get('intent_revision', 0):
                    raise ValueError('Bản nháp đã sửa hoặc hủy. Hãy xem trước lại.')
            if b['action'] != 'project' and b.get('context') != self.store.read('session').get('context'):
                raise ValueError('Nút thuộc lựa chọn cũ. Mở menu mới.')
            if b.get('context') and b['action'] not in ('project', 'projects', 'help', 'cancel'):
                self._context()
            self._answer_callback(callback)
            self.store.write(name, {**b, 'consumed': True})
            self._action(b['action'], b['payload'])
            return
        m = update.get('message', {})
        text = m.get('text', '')
        commands = {'/start': 'menu', '/menu': 'menu', '/projects': 'projects', '/status': 'status',
                    '/threads': 'threads', '/history': 'history', '/help': 'help', '/cancel': 'cancel'}
        if text.strip() in commands:
            if commands[text.strip()] == 'menu' and not self.store.read('session').get('context'):
                self._projects()
                return
            self._action(commands[text.strip()], None)
            return
        context = self._context()
        draft = self.store.read('session').get('draft')
        if m.get('document'):
            doc = m['document']
            if not draft or not doc.get('file_name', '').lower().endswith('.txt') or doc.get('file_size', 0) > 1048576:
                raise ValueError('Chỉ nhận tệp .txt UTF-8 tối đa 1 MB trong bản nháp.')
            text = self.api.download_text(doc['file_id'], max_bytes=1048576)
        if not text:
            return
        if draft:
            if draft.get('context') != context:
                raise ValueError('Bản nháp thuộc lựa chọn khác; giữ nguyên nội dung, không chuyển nơi gửi.')
            if draft.get('pending_job'):
                raise ValueError('Bản nháp đã xếp hàng. Kiểm tra biên nhận trước khi sửa hoặc hủy.')
            if draft['kind'] == 'open_project':
                path = canonical_project(text.strip())
                self._emit('Thêm và mở dự án: ' + path, [('Xác nhận mở dự án', 'open_confirm', path), ('Hủy', 'cancel', None)])
                return
            draft['parts'].append(text)
            if draft['kind'] == 'suffix':
                if not draft.get('editing'):
                    raise ValueError('Bấm Sửa nội dung trước.')
                draft['value']['text'] = '\n'.join(draft['parts'])
                buttons = [('Bật/tắt', 'suffix_toggle', None), ('Sửa nội dung', 'suffix_edit', None),
                    ('Khôi phục mặc định', 'suffix_reset', None), ('Lưu hậu tố', 'suffix_save', None)]
            else:
                buttons = [('Xem trước', 'preview', None)]
            self._session(draft=draft)
            self._emit(f"Bản nháp: {len(draft['parts'])} phần\n" + '\n'.join(draft['parts']), buttons + [('Hủy', 'cancel', None)])
        elif context.get('thread'):
            sent_at = m.get('date')
            fresh = type(sent_at) is int and sent_at > 0 and 0 <= self.now - sent_at <= 600
            if not fresh:
                self._session(draft={'kind': 'chat', 'parts': [text], 'context': context,
                    'original_date': sent_at})
                self._emit('Tin nhắn đến chậm quá 10 phút hoặc không xác minh được thời điểm gửi. '
                    'Đã giữ bản nháp; hãy xem đầy đủ nội dung và xác nhận trước khi lưu vào công việc.')
            self._prepare('chat', body=text, force_confirmation=not fresh)
        else:
            self._panel()

    def _threads(self, mode, page):
        c = self._context()
        ids = self.core.filtered_thread_ids(c['project'], mode)
        buttons = [(t, 'select', t) for t in ids[page * 8:(page + 1) * 8]]
        buttons += [(m, 'threads', [m, 0]) for m in ('open', 'closed', 'all')]
        if page:
            buttons.append(('Trang trước', 'threads', [mode, page - 1]))
        if len(ids) > (page + 1) * 8:
            buttons.append(('Trang sau', 'threads', [mode, page + 1]))
        buttons.append(('Việc đang hoạt động', 'threads', ['open', 0]))
        self._emit(f'Công việc {mode}; trang {page + 1}', buttons)

    def _event(self, project, thread, index, event):
        return (f"{project}\n{thread} | {event.get('from', event.get('by', 'system'))} | #{index}"
            f" | {event.get('kind')} | cycle={event.get('cycle', '-')} | verdict={event.get('verdict', '-')}\n"
            + event.get('text', json.dumps(event, ensure_ascii=False)))

    def _history(self, page):
        c = self._context()
        events = [(i, e) for i, e in enumerate(self.core._read_events(c['thread']) or [], 1)
                  if e.get('kind') in ('message', 'decision', 'report')]
        for index, event in events[page * 8:(page + 1) * 8]:
            self._emit(self._event(c['project'], c['thread'], index, event))
        buttons = [('Tải toàn bộ lịch sử (.txt)', 'history_export', None)]
        if page:
            buttons.append(('Trang trước', 'history', page - 1))
        if len(events) > (page + 1) * 8:
            buttons.append(('Trang sau', 'history', page + 1))
        self._emit(f'Lịch sử trang {page + 1}', buttons)

    def _history_export(self):
        context = self._context()
        state = self.owner._state(context['project'], context['thread'])
        events = state['events']
        content = '\n\n'.join(self._event(context['project'], context['thread'], index, event)
            for index, event in enumerate(events, 1))
        name = 'out-' + _id(self.identity, self.source, 'history-export')
        if not self.store.read(name):
            sequence = self.store.mutate('sequence', lambda s: {'value': s.get('value', 0) + 1})['value']
            self.store.write(name, {'method': 'sendDocument', 'parameters': {'chat_id': self.identity[2]},
                'document': {'filename': 'traodoi-history.txt', 'text': content,
                    'caption': f"Lịch sử công việc {context['thread']} — {len(events)} sự kiện."},
                'project': context['project'], 'thread': context['thread'],
                'status': 'pending', 'identity': self.identity, 'order': sequence, 'created_at': self.now})

    def _status(self):
        from traodoi_version import release_info
        c = self._context()
        state = self.core.fold(self.core._read_events(c['thread']) or []) if c['thread'] else {}
        connections = {agent: listener_status(RuntimePaths(self.store.home), agent, c['project']) for agent in ('claude', 'codex')}
        workflow = self.core.iterative_state(state.get('events', []))
        lines = [f"TraoDoi {getattr(self.core, 'VERSION', '')}", f"Mã build: {release_info().get('build_id')}",
            f"Dự án: {c['project']}", f"Công việc: {c['thread'] or 'Chưa chọn'}",
            'Giao diện PC: đang kết nối',
            f"Claude: {connections['claude']}", f"Codex: {connections['codex']}",
            'Kết nối không chứng minh agent đã thực hiện hoặc hoàn thành công việc.']
        if workflow:
            labels = {'execution': 'Chờ báo cáo thực hiện', 'review': 'Chờ review',
                'needs_user': 'Cần chủ dự án xử lý', 'complete': 'Đã có đủ báo cáo thực hiện và review đạt',
                'cancelled': 'Vòng thực hiện đã dừng do đóng hoặc đổi điều phối'}
            phase = workflow['phase']
            lines.extend([f"Vòng: {workflow['cycle']}", 'Tiến độ theo lịch sử: ' + labels.get(phase, phase)])
            if phase in ('execution', 'review'):
                agents = workflow['assignees' if phase == 'execution' else 'reviewers']
                done = workflow['executions' if phase == 'execution' else 'reviews']
                waiting = [agent.capitalize() for agent in agents if agent not in done]
                lines.append('Đang chờ: ' + ', '.join(waiting))
        else:
            lines.append('Chưa có CHỐT giao việc đang theo dõi thực hiện và review.')
        receipt = self.store.read('last-confirmed')
        if receipt:
            lines.append(f"Biên nhận lưu gần nhất: {receipt.get('thread', '')} #{receipt.get('event_index', '-')} — {receipt.get('message', '')}")
        else:
            lines.append('Chưa có biên nhận lưu từ điện thoại.')
        self._emit('\n'.join(lines))

    def sync_events(self, *, now=None):
        with self.lock:
            self.now = time.time() if now is None else now
            cfg = self.store.settings()
            if not cfg['enabled']:
                return
            for project in cfg['projects']:
                name = 'mirror-' + _id(self.identity, project_key(project))
                checkpoint = self.store.read(name)
                tails = checkpoint.get('tails', {})
                updated = dict(tails)
                for thread in self.core.thread_ids_for_project(project):
                    events = self.core._read_events(thread) or []
                    start = tails.get(thread, 0) if checkpoint else len(events)
                    for index, event in enumerate(events[start:], start + 1):
                        if event.get('kind') in ('message', 'decision', 'report'):
                            self._emit(self._event(project, thread, index, event),
                                key=_id('mirror', project, thread, index, event))
                    updated[thread] = len(events)
                if not checkpoint:
                    self._emit(f'Đã kết nối {project}; {len(updated)} công việc. Dùng /history để xem lịch sử.',
                        key=_id('baseline', project))
                self.store.write(name, {'tails': updated})
            for name, result in self.store.records('result-'):
                if result.get('status') not in ('saved', 'rejected', 'uncertain', 'needs_confirmation'):
                    continue
                if result.get('notified') or result.get('project') not in cfg['projects']:
                    continue
                ident = result.get('id')
                job = self.store.read('job-' + str(ident))
                if not job or any(job.get(k) != cfg.get(v) for k, v in
                    [('bot_id', 'bot_id'), ('user_id', 'owner_user_id'), ('chat_id', 'chat_id')]):
                    continue
                self._emit(f"{result['project']}\n{result.get('thread', '')}\n{result.get('status')}: {result.get('message', '')}\n"
                    'Biên nhận lưu không phải báo cáo hoàn thành của agent.', key=_id('result', ident))
                if result.get('status') == 'saved':
                    self.store.write('last-confirmed', result)
                    draft = self.store.read('session').get('draft')
                    if draft and draft.get('pending_job') == ident:
                        self.store.write('draft-saved-' + str(ident), draft)
                        self._session(draft=None)
                    owner_request = job.get('payload', {}).get('request', {})
                    target = (job['payload']['thread'] if job['op'] == 'select' else
                        owner_request.get('thread') if job['op'] == 'owner' and owner_request.get('action') in ('new', 'reopen') else None)
                    context = self.store.read('session').get('context') or {}
                    if target and all(context.get(k) == job.get(k) for k in ('project', 'instance_id', 'selection')):
                        try:
                            view = self._view(job['project'])
                            if view['thread'] == target and view['instance_id'] == job['instance_id']:
                                self._session(context=view)
                        except ValueError:
                            pass
                    if job['op'] == 'suffix_save':
                        value = load_setting(self.core.BUS, job['payload']['kind'], self.core.DISCUSSION_REQUIREMENTS)
                        self._emit(f"Hậu tố đã lưu; bật={value['enabled']}\n{value['text']}", key=_id('suffix-result', ident))
                self.store.write(name, {**result, 'notified': True})

    def flush_outbox(self, *, now=None):
        with self.lock:
            now = time.time() if now is None else now
            rows = sorted(self.store.records('out-'), key=lambda item:
                (item[1].get('method') != 'answerCallbackQuery', item[1].get('order', 0)))
            for name, record in rows:
                if record.get('status') != 'pending':
                    continue
                cfg = self.store.settings()
                pairing = self.store.read('pairing')
                pair_ok = (record.get('pairing') and pairing.get('expires_at', 0) > now
                    and (pairing.get('pending') or {}).get('chat_id') == record['parameters'].get('chat_id'))
                if (record.get('identity') != self._identity() or (not cfg['enabled'] and not pair_ok)
                        or (record.get('project') and record['project'] not in cfg['projects'])):
                    self.store.write(name, {**record, 'status': 'rejected', 'reason': 'Owner configuration changed'})
                    continue
                if record.get('retry_at', 0) > now:
                    if record['method'] == 'answerCallbackQuery':
                        continue
                    return False
                chat = str(record['parameters'].get('chat_id', 'callback'))
                throttle = self.store.read('throttle')
                if record['method'] != 'answerCallbackQuery' and now - throttle.get(chat, -1e20) < 1:
                    return False
                self.store.write(name, {**record, 'status': 'sending'})
                self.store.write('throttle', {**throttle, chat: now})
                try:
                    if record['method'] == 'sendDocument':
                        document = record['document']
                        result = self.api.send_document(record['parameters']['chat_id'], document['filename'],
                            document['text'].encode('utf-8'), document.get('caption', ''))
                    else:
                        result = self.api.request(record['method'], record['parameters'])
                    record.update(status='sent', message_id=result.get('message_id') if isinstance(result, dict) else None)
                except TelegramError as exc:
                    record['status'] = 'uncertain' if exc.uncertain else 'rejected'
                    record['error_code'] = exc.code
                    if exc.code == 429 and not exc.uncertain and exc.retry_after is not None:
                        record.update(status='pending', retry_at=now + max(1, exc.retry_after))
                    if exc.code in (401, 403):
                        self._worker_status('paused', 'Token bị từ chối; kiểm tra thiết lập trên PC.')
                self.store.write(name, record)
                return True
            return False

    def _worker_status(self, state, message):
        self.store.write('worker-status', {'pid': os.getpid(), 'at': time.time(), 'state': state, 'message': message})

    def _heartbeat(self, *, now=None):
        now = time.time() if now is None else now
        self.store.mutate('worker-status', lambda s: {**s, 'pid': os.getpid(), 'at': now})

    def poll_once(self):
        if self.store.read('worker-status').get('state') == 'paused':
            return False
        if self._identity() != self.identity:
            self._worker_status('paused', 'Ghép đôi đã đổi; chờ worker cho chủ hiện tại.')
            return False
        try:
            if not getattr(self, '_webhook_checked', False):
                webhook = self.api.request('getWebhookInfo')
                if webhook.get('url'):
                    self._worker_status('paused', 'Webhook đang hoạt động; không tự xóa webhook.')
                    return False
                self._webhook_checked = True
            # Replay durable inbox before asking Telegram to acknowledge its offset.
            for _, record in self.store.records('input-' + _id(self.identity) + '-'):
                if record.get('status') in ('received', 'processing'):
                    self.handle_update(record['update'])
            offset = self.store.read('poll').get('offset', 0)
            updates = self.api.request('getUpdates', {'offset': offset, 'timeout': 25,
                'allowed_updates': ['message', 'callback_query']})
            if self._identity() != self.identity:
                self._worker_status('paused', 'Ghép đôi đã đổi khi chờ Telegram; chưa ghi nhận mốc cập nhật.')
                return False
            if not isinstance(updates, list):
                raise TelegramError('Invalid updates response')
            with self.lock:
                for update in updates:
                    ident = update.get('update_id')
                    if type(ident) is not int:
                        raise TelegramError('Invalid update identifier')
                    name = self._input_name(ident)
                    if not self.store.read(name):
                        self.store.write(name, {'update': update, 'status': 'received'})
                # Entire batch is durable before next getUpdates can acknowledge it.
                if updates:
                    self.store.write('poll', {'offset': max(offset, max(u['update_id'] for u in updates) + 1)})
            for update in updates:
                self.handle_update(update)
            if self.store.read('worker-status').get('state') != 'paused':
                self._worker_status('running', 'Đã nhận phản hồi Telegram; GUI thực hiện yêu cầu chủ.')
            return True
        except TelegramError as exc:
            state = 'paused' if exc.code in (401, 403, 409) else 'error'
            self._worker_status(state, f'Telegram polling failure ({exc.code or "network"}); không sửa lịch sử.')
            return False

    def _input_name(self, ident):
        return 'input-' + _id(self.identity) + '-' + str(ident)


def run_worker(core, home):
    """One holder per home. A daemon poll never blocks UI receipts/outbox ticks."""
    holder = session_lock(RuntimePaths(Path(home)), 'telegram-worker')
    if holder is None:
        return False
    stop = threading.Event()
    try:
        store = TelegramStore(home)
        token = store.get_token()
        if not token:
            return False
        controller = TelegramController(core, store, BotAPI(token))
        controller._worker_status('connecting', 'Đang kiểm tra kết nối Telegram.')
        def poll():
            while not stop.is_set():
                try:
                    ok = controller.poll_once()
                except (OSError, ValueError):
                    controller._worker_status('paused', 'Không đọc/ghi được trạng thái Telegram; cần kiểm tra trên PC.')
                    return
                if not ok:
                    stop.wait(2)
        worker = threading.Thread(target=poll, daemon=True, name='telegram-poll')
        worker.start()
        last_live = time.monotonic()
        while not stop.wait(.2):
            now = time.time()
            if any(0 <= now - v.get('at', 0) <= 10 for _, v in store.records('view-')):
                last_live = time.monotonic()
            elif time.monotonic() - last_live >= 15:
                break
            cfg = store.settings()
            if controller._identity() != controller.identity:
                break
            if not cfg['enabled'] and store.read('pairing').get('expires_at', 0) <= now:
                break
            if store.get_token() != token:
                break
            if store.read('worker-status').get('state') == 'paused':
                break
            controller.sync_events(now=now)
            controller.flush_outbox(now=now)
            controller._heartbeat(now=now)
        stop.set()
        # Retain the lock until an in-flight poll finishes: never two poll owners.
        worker.join(timeout=40)
        if worker.is_alive():
            controller._worker_status('paused', 'Polling chưa dừng; giữ khóa tới khi tiến trình kết thúc.')
            worker.join()
        return True
    finally:
        stop.set()
        if 'worker' in locals() and worker.is_alive():
            worker.join()
        holder.close()
