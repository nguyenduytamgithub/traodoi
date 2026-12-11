"""Private-owner Telegram controller; all canonical writes belong to the GUI."""
import hashlib
import json
import os
from pathlib import Path
import threading
import time
import unicodedata

from traodoi_agents import (AI_AGENTS, HISTORY_KINDS, LEGACY_AI_AGENTS,
    PARTICIPANT_GROUP_CHOICES, absent_participants, active_work_participants,
    format_absent_summary, format_group_label, normalize_group,
    resolve_assignee_for_group, uses_antigravity, work_participants)
from traodoi_bridge import (RuntimePaths, canonical_project, codex_queue_error,
    listener_status, session_lock)
from traodoi_owner import (ASSIGNEES, OwnerActions, PLANS, decision_plan_choices,
                           launch_mode_agents)
from traodoi_suffixes import load_setting, setting_revision
from traodoi_telegram_api import BotAPI, TelegramError, split_text
from traodoi_telegram_state import TelegramStore
from traodoi_attachments import import_bytes, validate_attachments, MAX_ATTACHMENTS, MAX_TOTAL_BYTES

TELEGRAM_FILE_BYTES = 20 * 1024 * 1024


def _id(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:32]


def project_key(project):
    return _canonical_project_key(canonical_project(project))


def _canonical_project_key(project):
    return hashlib.sha256(project.encode()).hexdigest()[:24]


def seed_mirror(core, store, projects, cfg):
    """SPEC V6.5 D: mark the current tail as mirrored. Caller holds store._locked('mirror')."""
    identity = [cfg[k] for k in ('bot_id', 'owner_user_id', 'chat_id')]
    for project in projects:
        name = 'mirror-' + _id(identity, project_key(project))
        if core is None:
            # Without the core we cannot read tails; a missing checkpoint seeds at the next tick.
            store.remove(name)
            continue
        store.write(name, {'tails': {thread: len(core._read_events(thread) or [])
                                     for thread in core.thread_ids_for_project(project)}})


MAIN_KEYBOARD = (('Chat', 'Thảo luận', 'CHỐT'), ('Việc mới', 'Danh sách việc'),
    ('Xem tin nhắn', 'Cấu hình'))
# Jobs that hold the draft that produced them until their own receipt arrives. One list for
# both attaching the job and accepting its verified rejection, so the two cannot drift apart.
DRAFT_JOB_OPS = ('owner', 'suffix_save', 'open_project')


class TelegramController:
    def __init__(self, core, store, api):
        self.core, self.store, self.api = core, store, api
        self.owner = OwnerActions(core)
        self.lock = threading.RLock()
        self.source, self.serial, self.now = 'initial', 0, time.time()
        self._mirrored_signature = None
        self._notified_results = {}
        self._settled_inputs = {}
        self.outbox_due_at = None
        self.identity = self._identity()
        old_identity = store.read('generation').get('identity')
        if old_identity != self.identity:
            # Preserve old evidence but reset context/cursors before a new owner can read.
            store.write('generation', {'identity': self.identity})
            store.write('session', {})
            store.write('poll', {})
        for name, record in store.load_outbox():
            if record.get('status') == 'sending':
                store.write(name, {**record, 'status': 'uncertain'})

    def _identity(self, cfg=None):
        if cfg is None:
            cfg = self.store.settings()
        return [cfg[k] for k in ('bot_id', 'owner_user_id', 'chat_id')]

    def _view(self, project, views=None):
        if views is None:
            view = self.store.read('view-' + project_key(project))
        else:
            # Only sync_events uses the read-only snapshot, with a validated project.
            name = 'view-' + _canonical_project_key(project)
            view = self.store.read_cached(name, views.get(name))
        if not view or not 0 <= self.now - view.get('at', 0) <= 10:
            raise ValueError('GUI chưa kết nối. Bản nháp được giữ lại.')
        return {k: view.get(k, '') for k in ('project', 'thread', 'instance_id', 'selection')}

    def _context(self):
        session = self.store.read('session')
        context = session.get('context')
        if not context or context['project'] not in self.store.settings()['projects']:
            raise ValueError('Hãy chọn dự án và công việc trước.')
        if self._view(context['project']) != context:
            raise ValueError('Lựa chọn trên PC đã đổi. Bản nháp được giữ lại; dùng nút Hủy soạn và theo PC để đổi đích.')
        return context

    def _emit(self, text, buttons=(), *, key=None, chat_id=None, persistent=False, project=None, thread=None):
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
            elif index == len(chunks) - 1 and persistent and chat_id is None:
                parameters['reply_markup'] = {'keyboard': [[{'text': label} for label in row]
                    for row in MAIN_KEYBOARD], 'resize_keyboard': True,
                    'is_persistent': True, 'one_time_keyboard': False}
            # SPEC V6.5 D: every chunk carries its own scope, never the active context's.
            scope = {'project': canonical_project(project), 'thread': thread} if project else {}
            self.store.write(record_name, dict(method='sendMessage', parameters=parameters,
                status='pending', order=sequence, created_at=self.now, identity=self.identity,
                pairing=chat_id is not None, scope_version=1, **scope))

    def _session(self, **changes):
        return self.store.mutate('session', lambda s: {**s, **changes,
            'intent_revision': s.get('intent_revision', 0) + (1 if 'draft' in changes else 0)})

    def _rejected_job_for_draft(self, draft):
        ident = draft.get('pending_job')
        if not isinstance(ident, str) or not ident:
            return False
        job = self.store.read('job-' + ident)
        result = self.store.read('result-' + ident)
        context = draft.get('context') or {}
        cfg = self.store.settings()
        return (job.get('id') == ident and result.get('id') == ident
            and result.get('status') == 'rejected' and not result.get('launch_active') and result.get('notified') is True
            and result.get('project') == job.get('project') == context.get('project')
            and job.get('op') in DRAFT_JOB_OPS
            and all(job.get(k) == context.get(k) for k in ('instance_id', 'selection'))
            and all(job.get(k) == cfg.get(v) for k, v in
                (('bot_id', 'bot_id'), ('user_id', 'owner_user_id'), ('chat_id', 'chat_id'))))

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
            'status': 'pending', 'order': sequence, 'created_at': self.now, 'scope_version': 1})

    def _projects(self):
        projects = self.store.settings()['projects']
        names = [Path(p).name for p in projects]
        self._emit('Chọn dự án đang kết nối:', [
            (name if names.count(name) == 1 else str(Path(p).parent.name + ' / ' + name), 'project', p)
            for p, name in zip(projects, names)])

    def _panel(self):
        context = self._context()
        title = self._thread_title(context['thread']) if context['thread'] else '(chưa chọn)'
        absent_line = ''
        if context['thread']:
            absent = absent_participants(self.core._read_events(context['thread']) or [])
            if absent:
                absent_line = f"\nTạm vắng: {format_absent_summary(absent)}"
        self._emit(f"Dự án: {Path(context['project']).name}\nViệc: {title}{absent_line}\n"
            'Gửi tin nhắn để Chat. Chọn nút bên dưới để thao tác.', persistent=True)

    def _thread_title(self, thread):
        events = self.core._read_events(thread) or []
        return self.core.fold(events).get('title') or thread

    def _config(self):
        context = self._context()
        from traodoi_autonomy import read_policy
        policy = read_policy(self.core.BUS, context['project'])
        buttons=[
            ('Bật tự thảo luận dự án', 'control', ['autonomy', True]),
            ('Tắt tự thảo luận dự án', 'control', ['autonomy', False]),
            ('Dự án', 'projects', None),
            ('Trạng thái', 'status', None),
            ('Cho trao đổi', 'control', ['allow', True]), ('Dừng trao đổi', 'control', ['allow', False]),
            ('Đóng việc', 'control', ['close', True]),
            ('Mở lại', 'control', ['reopen', True]), ('Hậu tố thảo luận', 'suffix', 'discussion'),
            ('Hậu tố CHỐT', 'suffix', 'decision'), ('Mở thư mục dự án', 'open_draft', None),
            ('Trợ giúp', 'help', None), ('Xem tin nhắn', 'conversation', None)]
        from traodoi_audit_ui import audit_snapshot,discussion_result
        progress=audit_snapshot(self.core,context['project'],self.core._read_events(context['thread']) if context['thread'] else [],
            thread=context['thread'])
        for scope,item in progress.items():
            if item['can_stop']:buttons.append(('Dừng rà '+('Thảo luận' if scope=='discussion' else 'CHỐT'),
                'audit_stop',dict(scope=scope,origin=item['origin'])))
            if item.get('can_reopen'):buttons.append(('Mở lại đợt '+('Thảo luận' if scope=='discussion' else 'CHỐT'),
                'audit_reopen',dict(scope=scope,origin=item['origin'])))
            if item.get('auto_start'):buttons.append(('Tắt tự Start '+('Thảo luận' if scope=='discussion' else 'CHỐT'),
                'audit_autostart_off',dict(scope=scope,origin=item['origin'])))
        discussion=progress.get('discussion',{})
        if discussion.get('audit_round',0)>0 and discussion.get('has_candidate') and discussion.get('status') in ('complete','exhausted','stopped','needs_user','artifact_changed'):
            result=discussion_result(self.core,context['thread'])
            if result:buttons.append(('Xem kết quả rà','audit_result',result['signature']))
        if context['thread']:
            from traodoi_blind import active_blind
            ab = active_blind(self.core._read_events(context['thread']) or [])
            if ab and ab.get('phase') == 'collecting':
                buttons.append(('Mở niêm phong sớm', 'blind_reveal_early',
                                {'scope': ab['scope'], 'blind_id': ab['blind_id']}))
        self._emit('Cấu hình · ' + Path(context['project']).name + '\nTự thảo luận dự án: ' + ('ON' if policy['enabled'] else 'OFF') + (' — DỪNG' if policy['blocked'] else ''),buttons)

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
        if op in DRAFT_JOB_OPS:
            # The draft that produced this job is released only by this job's receipt.
            draft = self.store.read('session').get('draft')
            if draft:
                self._session(draft={**draft, 'pending_job': ident})
        selected=(op=='owner' and payload.get('request',{}).get('payload',{}).get('launch_mode','current')!='current')
        self._emit('Đã xếp yêu cầu chờ GUI xác nhận lưu. Chưa phải kết quả thực hiện của agent.',
            [('Hủy mở phiên','launch_cancel',ident)] if selected else ())

    def _prepare(self, action, *, body='', force_confirmation=False, **kw):
        context = self._context()
        if action=='new' and kw.get('launch_mode','current')!='current':
            kw['launch_source']='telegram'
        request = self.owner.prepare(context['project'], context['thread'], action,
            body=body, action_id=_id(self.source, action), **kw)
        if action == 'chat' and not request['requires_confirmation'] and not force_confirmation:
            self._job('owner', {'request': request, 'confirmation': None})
        else:
            label = 'Xác nhận CHỐT' if action == 'decision' else 'Xác nhận'
            preview = (f"Dự án: {request['project']}\nCông việc: {request['thread']}\n\n"
                + request['payload'].get('text', action))
            preview += self._attachment_summary(request['payload'].get('attachments', []))
            if request.get('replacing'):
                preview += '\n\nSẽ thay thế: ' + ', '.join(request['replacing'])
            if action=='new':
                from traodoi_launch_dispatch import DESKTOP_LAUNCH_MODES, LAUNCH_AUTO_START_TEXT
                preview += '\n\nPhiên: '+next(label for label,mode in DESKTOP_LAUNCH_MODES
                    if mode==request['payload'].get('launch_mode','current'))
                if 'launch_auto_start' in request['payload']:
                    # SPEC 4.0.3 M2: same wording and default as Desktop; the flag is in the fingerprint.
                    preview += ('\nTự Start phiên Claude mới: '+('BẬT' if request['payload']['launch_auto_start']
                        else 'TẮT')+' — '+LAUNCH_AUTO_START_TEXT)
            buttons=[(label,'confirm',request),('Hủy','cancel',None)]
            if 'launch_auto_start' in request['payload']:
                buttons.insert(1,('Tự Start phiên mới: '+('Tắt' if request['payload']['launch_auto_start'] else 'Bật'),
                    'launch_autostart_toggle',request))
            if action in ('discussion','decision') or action=='new' and request['payload'].get('discussion'):
                from traodoi_blind import BLIND_LABELS
                if request['payload'].get('participants'):
                    preview+='\n\nNhóm tham gia: '+format_group_label(request['payload']['participants'])
                preview+='\nMức rà: '+str(request['payload'].get('audit_level',1))
                bmode = request['payload'].get('blind_mode', 'off')
                preview+='\nRà mù: '+BLIND_LABELS.get(bmode, bmode)
                buttons.insert(1,('Đổi mức rà','audit_levels',request))
                buttons.insert(2,('Đổi rà mù','blind_modes',request))
                if action=='new':
                    buttons.insert(3,('Đổi nhóm','participant_groups',request))
            elif action=='new' and request['payload'].get('participants'):
                preview+='\n\nNhóm tham gia: '+format_group_label(request['payload']['participants'])
                buttons.insert(1,('Đổi nhóm','participant_groups',request))
            if 'auto_start' in request['payload']:
                # SPEC V6.5 A: same wording and default as Desktop; the flag is in the fingerprint.
                on=request['payload']['auto_start']
                preview+=('\nTự Start: '+('BẬT' if on else 'TẮT')+' — Cho phép TraoDoi tự mở và bấm Start các phiên rà của việc này (khi máy rảnh có thể mở đúng chat Claude rồi trả lại màn hình như cũ)')
                buttons.insert(2,('Tự Start: '+('Tắt' if on else 'Bật'),'audit_autostart_toggle',request))
            self._emit(preview,buttons)

    def _draft_preview(self):
        session = self.store.read('session')
        draft = session.get('draft') or {}
        context = self._context()
        if draft.get('context') != context:
            raise ValueError('Bản nháp thuộc lựa chọn khác; chọn lại đúng việc hoặc hủy và soạn mới.')
        body = '\n'.join(draft.get('parts', []))
        records = validate_attachments(self.core.BUS, draft.get('attachments', []))
        if not body.strip() and (not records or draft['kind'] == 'decision'):
            raise ValueError('Bản nháp đang trống.')
        if draft['kind'] == 'decision':
            group = normalize_group(draft.get('participants'))
            if group is None and context.get('thread'):
                group = active_work_participants(self.owner._state(context['project'], context['thread'])['events'])
            self._emit('Chọn phương án:', [(p, 'plan', p) for p in decision_plan_choices(group)])
        elif draft['kind'] == 'new':
            from traodoi_launch_dispatch import DESKTOP_LAUNCH_MODES
            label=next(label for label,mode in DESKTOP_LAUNCH_MODES if mode==draft.get('launch_mode','current'))
            self._emit((body or 'Tệp đính kèm') + self._attachment_summary(records)+'\n\nPhiên: '+label,
                [('Gửi', 'new_mode', False), ('Thảo luận', 'new_mode', True),('Chọn phiên','new_sessions',None)])
        else:
            self._prepare(draft['kind'], body=body, attachments=records or None, force_confirmation=draft['kind'] == 'chat',
                audit_level=draft.get('audit_level',1) if draft['kind']=='discussion' else 1,
                auto_start=draft.get('auto_start') if draft['kind']=='discussion' else None,
                blind_mode=draft.get('blind_mode','off') if draft['kind']=='discussion' else 'off',
                participants=draft.get('participants'))

    @staticmethod
    def _attachment_summary(records):
        if not records:
            return ''
        return f"\n\nTệp đính kèm: {len(records)} tệp\n" + '\n'.join(
            f"• {r['name']} ({r['size']} byte)" for r in records)

    def _receive_media(self, message, update_id):
        # All authority/dedup checks already ran in handle_update/_handle. Freeze
        # selection and draft before any remote read, then recheck after download.
        context = self._context()
        session = self.store.read('session')
        draft = session.get('draft')
        if draft and draft.get('context') != context:
            raise ValueError('Bản nháp thuộc lựa chọn khác; giữ nguyên nội dung, không chuyển nơi gửi.')
        if draft and draft.get('pending_job'):
            raise ValueError('Bản nháp đã xếp hàng. Kiểm tra biên nhận trước khi sửa hoặc hủy.')
        kind = draft['kind'] if draft else 'chat'
        if kind not in ('chat', 'discussion', 'decision', 'new', 'suffix', 'open_project'):
            raise ValueError('Không nhận tệp trong bản nháp này.')
        if kind in ('chat', 'discussion', 'decision'):
            state = self.owner._state(context['project'], context['thread'])
            if state.get('status') == 'closed':
                raise ValueError('Việc đã đóng; hãy mở lại trước khi nhận tệp.')
        caption = message.get('caption', '')
        if not isinstance(caption, str):
            raise ValueError('Chú thích tệp không hợp lệ.')
        document = message.get('document')
        if document is not None:
            if not isinstance(document, dict):
                raise ValueError('Thông tin tệp không hợp lệ.')
            media = document
            name = media.get('file_name')
            if (not isinstance(name, str) or not name or len(name) > 1024 or name in ('.', '..')
                    or any(c in '/\\:\x00' or unicodedata.category(c).startswith('C') for c in name)):
                raise ValueError('Tên tệp không hợp lệ; hãy đổi tên và gửi lại.')
        else:
            photos = message.get('photo')
            if not isinstance(photos, list):
                raise ValueError('Thông tin ảnh không hợp lệ.')
            candidates = [p for p in photos if isinstance(p, dict) and isinstance(p.get('file_id'), str)
                and p['file_id'] and type(p.get('width')) is int and p['width'] > 0
                and type(p.get('height')) is int and p['height'] > 0
                and ('file_size' not in p or (type(p['file_size']) is int and 0 <= p['file_size'] <= TELEGRAM_FILE_BYTES))]
            if not candidates:
                raise ValueError('Không có ảnh hợp lệ trong giới hạn 20 MiB.')
            media = max(candidates, key=lambda p: (p['width'] * p['height'], p.get('file_size', 0)))
            name = f'telegram-photo-{update_id}.jpg'
        file_id, size = media.get('file_id'), media.get('file_size')
        if not isinstance(file_id, str) or not file_id or (size is not None and (type(size) is not int or not 0 <= size <= TELEGRAM_FILE_BYTES)):
            raise ValueError('Tệp Telegram không hợp lệ hoặc vượt quá 20 MiB.')
        if kind in ('suffix', 'open_project'):
            if not document or not name.lower().endswith('.txt') or (size is not None and size > 1048576):
                raise ValueError('Trình sửa này chỉ nhận tệp .txt UTF-8 tối đa 1 MiB; tệp nhị phân dành cho Chat/Thảo luận/CHỐT.')
            if kind == 'suffix' and not draft.get('editing'):
                raise ValueError('Bấm Sửa nội dung trước.')
            text = self.api.download_text(file_id, max_bytes=1048576)
            self._check_media_context(context, session)
            if kind == 'open_project':
                path = canonical_project(text.strip())
                self._emit('Thêm và mở dự án: ' + path, [('Xác nhận mở dự án', 'open_confirm', path), ('Hủy', 'cancel', None)])
            else:
                parts = draft.get('parts', []) + [text]
                value = {**draft['value'], 'text': '\n'.join(parts)}
                self._session(draft={**draft, 'parts': parts, 'value': value})
                self._emit(f"Bản nháp hậu tố; bật={value['enabled']}\n{value['text']}", [
                    ('Bật/tắt', 'suffix_toggle', None), ('Sửa nội dung', 'suffix_edit', None),
                    ('Khôi phục mặc định', 'suffix_reset', None), ('Lưu hậu tố', 'suffix_save', None), ('Hủy', 'cancel', None)])
            return
        records = validate_attachments(self.core.BUS, (draft or {}).get('attachments', []))
        if len(records) >= MAX_ATTACHMENTS:
            raise ValueError('Bản nháp đã có tối đa 10 tệp.')
        remaining = MAX_TOTAL_BYTES - sum(r['size'] for r in records)
        if remaining <= 0 or (size is not None and size > remaining):
            raise ValueError('Tổng tệp trong bản nháp vượt quá 50 MiB.')
        data = self.api.download_file(file_id, max_bytes=min(TELEGRAM_FILE_BYTES, remaining))
        self._check_media_context(context, session)
        if not isinstance(data, bytes) or len(data) > min(TELEGRAM_FILE_BYTES, remaining):
            raise ValueError('Tệp tải về không hợp lệ hoặc vượt giới hạn.')
        parts = list((draft or {}).get('parts', []))
        if caption:
            parts.append(caption)
        if draft and document and name.lower().endswith('.txt') and len(data) <= 1048576:
            try:
                parts.append(data.decode('utf-8-sig'))
            except UnicodeDecodeError:
                pass  # Still an actual binary attachment, never an instruction.
        record = import_bytes(self.core.BUS, name, data)
        records = validate_attachments(self.core.BUS, records + [record])
        self._session(draft={**(draft or {'kind': 'chat', 'context': context}), 'parts': parts,
            'attachments': records}, confirm_next_chat=False)
        self._emit(f"Đã nhận {name}; bản nháp có {len(records)} tệp.\n"
            'Tệp sẽ được gửi vào công việc cùng nội dung. Bấm Xem trước rồi Xác nhận để lưu.',
            [('Xem trước', 'preview', None), ('Hủy', 'cancel', None)])

    def _check_media_context(self, context, session):
        current = self.store.read('session')
        if (self._identity() != self.identity or self._context() != context
                or current.get('intent_revision', 0) != session.get('intent_revision', 0)
                or current.get('draft') != session.get('draft')):
            raise ValueError('Lựa chọn hoặc bản nháp đã đổi khi tải tệp. Bản nháp cũ được giữ nguyên.')

    def _action(self, action, payload):
        if action == 'project':
            if payload not in self.store.settings()['projects']:
                raise ValueError('Dự án chưa được cho phép.')
            view = self._view(payload)
            self._session(context=view, last_view=view, ui_ready=True)
            self._panel()
            if self.store.read('session')['context']['thread']:
                self._history(0)
        elif action in ('menu', 'status'):
            self._panel() if action == 'menu' else self._status()
        elif action == 'conversation':
            self._panel()
            context = self.store.read('session')['context']
            self._session(ui_ready=True, last_view=context)
            if context['thread']:
                self._history(0)
        elif action == 'chat_mode':
            session = self.store.read('session')
            draft = session.get('draft')
            if draft:
                if draft.get('pending_job'):
                    if self._rejected_job_for_draft(draft):
                        self._emit('GUI đã từ chối yêu cầu. Bản nháp vẫn ở điện thoại; '
                            'xem lại hoặc hủy để về Chat. Yêu cầu cũ không được gửi lại.',
                            [('Xem bản nháp', 'resume_draft', None),
                             ('Hủy bản nháp, về Chat', 'cancel_draft_chat', None)])
                    else:
                        self._emit('Yêu cầu đã xếp hàng chờ GUI. Chat mới cần chờ biên nhận; '
                            'hủy bản nháp trên điện thoại không hủy yêu cầu đã xếp.')
                else:
                    self._emit('Bản nháp đang được giữ nguyên. Tiếp tục soạn hoặc hủy bản nháp '
                        'rồi trở về Chat.', [('Tiếp tục soạn', 'resume_draft', None),
                            ('Hủy bản nháp, về Chat', 'cancel_draft_chat', None)])
            elif not session.get('context'):
                self._projects()
            else:
                context = self._context()
                self._emit(f"Chat · Việc: {self._thread_title(context['thread']) if context['thread'] else 'chưa chọn'}\n"
                    'Gõ nội dung rồi bấm gửi Telegram để Chat vào việc đang chọn.', persistent=True)
        elif action == 'resume_draft':
            draft = self.store.read('session').get('draft') or {}
            if not draft:
                raise ValueError('Bản nháp đã đổi hoặc yêu cầu đã xếp hàng; hãy xem biên nhận.')
            self._context()
            if draft.get('pending_job'):
                if not self._rejected_job_for_draft(draft):
                    raise ValueError('Yêu cầu đã xếp hàng; hãy chờ biên nhận trước khi sửa.')
                self._emit('Bản nháp bị từ chối; chỉ xem nội dung, không gửi lại:\n'
                    + '\n'.join(draft.get('parts', [])),
                    [('Hủy bản nháp, về Chat', 'cancel_draft_chat', None)])
            elif draft['kind'] == 'suffix':
                self._emit('Tiếp tục sửa hậu tố. Bản nháp vẫn giữ nguyên.', [
                    ('Bật/tắt', 'suffix_toggle', None), ('Sửa nội dung', 'suffix_edit', None),
                    ('Khôi phục mặc định', 'suffix_reset', None), ('Lưu hậu tố', 'suffix_save', None),
                    ('Hủy', 'cancel', None)])
            elif draft['kind'] == 'open_project':
                self._emit('Tiếp tục gửi đường dẫn thư mục dự án hiện có trên máy.',
                    [('Hủy', 'cancel', None)])
            else:
                self._emit('Tiếp tục gửi nội dung bản nháp hoặc bấm Xem trước.',
                    [('Xem trước', 'preview', None), ('Hủy', 'cancel', None)])
        elif action == 'config':
            self._config()
        elif action == 'projects':
            self._projects()
        elif action == 'draft':
            self._context()
            if self.store.read('session').get('draft'):
                raise ValueError('Đang có bản nháp. Hãy xem trước hoặc hủy trước khi soạn việc khác.')
            self._session(draft={'kind': payload, 'parts': [], 'context': self._context()})
            self._emit('Soạn nhiều phần hoặc gửi ảnh/tệp. Bấm Xem trước rồi Xác nhận khi hoàn tất.', [('Xem trước', 'preview', None), ('Hủy', 'cancel', None)])
        elif action == 'preview':
            self._draft_preview()
        elif action in ('new_sessions','new_session_mode'):
            from traodoi_launch_dispatch import DESKTOP_LAUNCH_MODES
            draft=self.store.read('session').get('draft') or {}
            if draft.get('kind')!='new' or draft.get('context')!=self._context() or draft.get('pending_job'):
                raise ValueError('Bản nháp Việc mới đã đổi; xem lại trước khi chọn phiên.')
            if action=='new_sessions':
                self._emit('Chọn phiên cho Việc mới:',[(label,'new_session_mode',mode) for label,mode in DESKTOP_LAUNCH_MODES])
            else:
                if payload not in dict((mode,label) for label,mode in DESKTOP_LAUNCH_MODES):
                    raise ValueError('Lựa chọn phiên không hợp lệ.')
                needed=launch_mode_agents(payload)
                current_group=normalize_group(draft.get('participants')) or LEGACY_AI_AGENTS
                updated_draft={**draft,'launch_mode':payload}
                if draft.get('participants') is None and payload in ('claude+antigravity','codex+antigravity','all'):
                    updated_draft['participants']=list(normalize_group(payload))
                elif any(a not in current_group for a in needed):
                    updated_draft['participants']=[a for a in AI_AGENTS if a in current_group or a in needed]
                self._session(draft=updated_draft)
                self._draft_preview()
        elif action in ('launch_cancel','launch_retry','launch_retry_confirm','launch_publish_retry','launch_publish_retry_confirm'):
            ident=payload if action=='launch_cancel' else payload['job_id']
            draft=self.store.read('session').get('draft') or {}
            original=self.store.read('job-'+str(ident))
            req=original.get('payload',{}).get('request',{})
            if (draft.get('pending_job')!=ident or original.get('project')!=self._context()['project']
                    or req.get('payload',{}).get('launch_source')!='telegram'):
                raise ValueError('Yêu cầu mở phiên đã đổi; xem trạng thái mới.')
            if action=='launch_publish_retry':
                self._emit('Thử lưu lại việc sau phục hồi; không mở/gửi phiên lần nữa.',
                    [('Xác nhận thử lưu lại','launch_publish_retry_confirm',payload)])
            elif action=='launch_retry':
                agent=payload.get('agent')
                if agent not in AI_AGENTS:
                    raise ValueError('Bên cần thử lại không hợp lệ.')
                self._emit('Chỉ thử lại '+agent+' đã lỗi và chưa gửi; giữ phần đã sẵn sàng.',
                    [('Xác nhận thử lại','launch_retry_confirm',payload)])
            else:
                operation=('launch_cancel' if action=='launch_cancel' else
                    'launch_publish_retry' if action=='launch_publish_retry_confirm' else 'launch_retry')
                self._job(operation,dict(request=req,target_job=ident,
                    agent=payload.get('agent') if isinstance(payload,dict) else None,
                    confirmation=req.get('confirmation')))
        elif action == 'plan':
            s = self.store.read('session')
            self._session(draft={**s['draft'], 'plan': payload})
            context = self._context()
            group = normalize_group(s['draft'].get('participants'))
            if group is None and context.get('thread'):
                group = active_work_participants(self.owner._state(context['project'], context['thread'])['events'])
            choices = [
                p for p in ASSIGNEES
                if group is None or resolve_assignee_for_group(ASSIGNEES[p], group) is not None
            ]
            self._emit('Giao cho:', [(p, 'assignee', p) for p in choices])
        elif action in ('assignee', 'new_mode'):
            d = self.store.read('session')['draft']
            if action == 'assignee':
                self._prepare('decision', body='\n'.join(d['parts']), plan=d['plan'], assignee=payload, attachments=d.get('attachments') or None,
                    audit_level=d.get('audit_level',1),auto_start=d.get('auto_start'),
                    blind_mode=d.get('blind_mode','off'),participants=d.get('participants'))
            else:
                self._prepare('new', body='\n'.join(d['parts']), discussion=payload, attachments=d.get('attachments') or None,
                    launch_mode=d.get('launch_mode','current'),audit_level=d.get('audit_level',1) if payload else 1,
                    auto_start=d.get('auto_start') if payload else None,
                    blind_mode=d.get('blind_mode','off') if payload else 'off',
                    launch_auto_start=d.get('launch_auto_start') if 'claude' in launch_mode_agents(d.get('launch_mode')) else None,
                    participants=d.get('participants'))
        elif action in ('participant_groups','participant_group'):
            request=payload if action=='participant_groups' else payload['request']
            if (request.get('fingerprint')!=self.owner._fingerprint(request)
                    or request.get('action') not in ('discussion','decision','new')):
                raise ValueError('Bản xem trước nhóm tham gia không hợp lệ.')
            if request.get('action')!='new':
                raise ValueError('Không thể đổi nhóm tham gia trong công việc đang có; hãy chọn "Việc mới" để đổi nhóm.')
            self.owner._check(request)
            draft=self.store.read('session').get('draft') or {}
            if draft.get('context')!=self._context() or draft.get('pending_job'):
                raise ValueError('Bản nháp đã đổi hoặc đã xếp hàng; xem trước lại.')
            if action=='participant_groups':
                self._emit('Chọn nhóm tham gia cho bản xem trước này:',
                    [(label,'participant_group',dict(request=request,participants=list(group)))
                     for label,group in PARTICIPANT_GROUP_CHOICES])
            else:
                group=normalize_group(payload.get('participants'))
                if group is None:
                    raise ValueError('Nhóm tham gia không hợp lệ.')
                mode=request['payload'].get('launch_mode','current')
                launch_auto=request['payload'].get('launch_auto_start')
                if any(a not in group for a in launch_mode_agents(mode)):
                    mode='current'
                    launch_auto=None
                updated_draft={**draft,'participants':list(group),'launch_mode':mode}
                if launch_auto is None:
                    updated_draft.pop('launch_auto_start',None)
                else:
                    updated_draft['launch_auto_start']=launch_auto
                self._session(draft=updated_draft)
                discussion=bool(request['payload'].get('discussion'))
                self._prepare('new',body='\n'.join(draft.get('parts',[])),discussion=discussion,
                    attachments=draft.get('attachments') or None,
                    launch_mode=mode,
                    audit_level=request['payload'].get('audit_level',1) if discussion else 1,
                    auto_start=request['payload'].get('auto_start') if discussion else None,
                    blind_mode=request['payload'].get('blind_mode','off') if discussion else 'off',
                    launch_auto_start=launch_auto,
                    participants=list(group))
        elif action in ('blind_modes', 'blind_mode'):
            from traodoi_blind import BLIND_LABELS, DISCUSSION_BLIND_MODES, REVIEW_BLIND_MODES, normalize_blind_mode
            request = payload if action == 'blind_modes' else payload['request']
            if (request.get('fingerprint') != self.owner._fingerprint(request)
                    or request.get('action') not in ('discussion', 'decision', 'new')
                    or (request['action'] == 'new' and not request['payload'].get('discussion'))):
                raise ValueError('Bản xem trước rà mù không hợp lệ.')
            self.owner._check(request)
            draft = self.store.read('session').get('draft') or {}
            if draft.get('context') != self._context() or draft.get('pending_job'):
                raise ValueError('Bản nháp đã đổi hoặc đã xếp hàng; xem trước lại.')
            scope = 'review' if request['action'] == 'decision' else 'discussion'
            if action == 'blind_modes':
                choices = REVIEW_BLIND_MODES if scope == 'review' else DISCUSSION_BLIND_MODES
                self._emit(
                    'Chọn chế độ rà mù cho bản xem trước này (Tắt / Ẩn nhau / Mù toàn phần):',
                    [(BLIND_LABELS[m], 'blind_mode', dict(request=request, mode=m)) for m in choices],
                )
            else:
                mode = normalize_blind_mode(payload.get('mode'), scope=scope)
                self._session(draft={**draft, 'blind_mode': mode})
                params = dict(
                    audit_level=request['payload'].get('audit_level', 1),
                    attachments=draft.get('attachments') or None,
                    auto_start=draft.get('auto_start'),
                    blind_mode=mode,
                    participants=draft.get('participants'),
                )
                if request['action'] == 'decision':
                    params.update(
                        plan=request['payload']['plan'],
                        assignee=request['payload'].get('doer_choice') or request['payload']['doer'],
                    )
                if request['action'] == 'new':
                    params.update(
                        discussion=True,
                        launch_mode=request['payload'].get('launch_mode', 'current'),
                        launch_auto_start=request['payload'].get('launch_auto_start'),
                    )
                self._prepare(request['action'], body='\n'.join(draft.get('parts', [])), **params)
        elif action == 'blind_reveal_early':
            context = self._context()
            request = self.owner.prepare(
                context['project'], context['thread'], 'blind_reveal_early',
                blind_scope=payload.get('scope') if isinstance(payload, dict) else None,
            )
            if isinstance(payload, dict) and payload.get('blind_id') and request['payload'].get('blind_id') != payload['blind_id']:
                raise ValueError('Đợt rà mù đã đổi hoặc đã mở niêm phong trước đó.')
            committed = ', '.join(a.upper() for a in request['payload'].get('committed_agents') or ()) or 'chưa có'
            waiting = ', '.join(a.upper() for a in request['payload'].get('waiting_agents') or ()) or 'không còn'
            self._emit(
                f"Mở niêm phong sớm đợt rà mù ({request['payload']['scope']})?\n"
                f"Đã nộp kín: {committed}\nĐang chờ: {waiting}",
                [('Xác nhận mở sớm', 'confirm', request), ('Hủy', 'cancel', None)],
            )
        elif action in ('audit_levels','audit_level'):
            from traodoi_audit_ui import AUDIT_LEVELS
            request=payload if action=='audit_levels' else payload['request']
            if (request.get('fingerprint')!=self.owner._fingerprint(request)
                    or request.get('action') not in ('discussion','decision','new')
                    or request['action']=='new' and not request['payload'].get('discussion')):
                raise ValueError('Bản xem trước mức rà không hợp lệ.')
            self.owner._check(request)
            draft=self.store.read('session').get('draft') or {}
            if draft.get('context')!=self._context() or draft.get('pending_job'):
                raise ValueError('Bản nháp đã đổi hoặc đã xếp hàng; xem trước lại.')
            if action=='audit_levels':
                self._emit('Chọn mức rà cho bản xem trước này. Mức 1 giữ luồng thường; 2/3 là số đợt độc lập; N đến khi đạt.',
                    [(label,'audit_level',dict(request=request,level=level)) for label,level in AUDIT_LEVELS])
            else:
                from traodoi_audit import normalize_level
                level=normalize_level(payload['level'])
                self._session(draft={**draft,'audit_level':level})
                params=dict(audit_level=level,attachments=draft.get('attachments') or None,
                    auto_start=draft.get('auto_start'),blind_mode=draft.get('blind_mode','off'),
                    participants=draft.get('participants'))
                if request['action']=='decision':params.update(plan=request['payload']['plan'],
                    assignee=request['payload'].get('doer_choice') or request['payload']['doer'])
                if request['action']=='new':params.update(discussion=True,launch_mode=request['payload'].get('launch_mode','current'),
                    launch_auto_start=request['payload'].get('launch_auto_start'))
                self._prepare(request['action'],body='\n'.join(draft.get('parts',[])),**params)
        elif action=='launch_autostart_toggle':
            # SPEC 4.0.3 M2: flip New Work auto-Start on the preview; a fresh preview and fingerprint.
            request=payload
            if (request.get('fingerprint')!=self.owner._fingerprint(request) or request.get('action')!='new'
                    or 'launch_auto_start' not in request.get('payload',{})):
                raise ValueError('Bản xem trước tự Start phiên mới không hợp lệ.')
            self.owner._check(request)
            draft=self.store.read('session').get('draft') or {}
            if draft.get('context')!=self._context() or draft.get('pending_job'):
                raise ValueError('Bản nháp đã đổi hoặc đã xếp hàng; xem trước lại.')
            on=not request['payload']['launch_auto_start']
            self._session(draft={**draft,'launch_auto_start':on})
            discussion=bool(request['payload'].get('discussion'))
            self._prepare('new',body='\n'.join(draft.get('parts',[])),discussion=discussion,
                attachments=draft.get('attachments') or None,launch_mode=request['payload']['launch_mode'],
                audit_level=request['payload'].get('audit_level',1) if discussion else 1,
                auto_start=request['payload'].get('auto_start') if discussion else None,
                blind_mode=draft.get('blind_mode','off') if discussion else 'off',
                launch_auto_start=on,
                participants=draft.get('participants'))
        elif action=='audit_autostart_toggle':
            request=payload
            if (request.get('fingerprint')!=self.owner._fingerprint(request)
                    or request.get('action') not in ('discussion','decision','new')
                    or 'auto_start' not in request.get('payload',{})):
                raise ValueError('Bản xem trước tự Start không hợp lệ.')
            self.owner._check(request)
            draft=self.store.read('session').get('draft') or {}
            if draft.get('context')!=self._context() or draft.get('pending_job'):
                raise ValueError('Bản nháp đã đổi hoặc đã xếp hàng; xem trước lại.')
            on=not request['payload']['auto_start']
            self._session(draft={**draft,'auto_start':on})
            params=dict(audit_level=request['payload']['audit_level'],attachments=draft.get('attachments') or None,
                auto_start=on,blind_mode=draft.get('blind_mode','off'),participants=draft.get('participants'))
            if request['action']=='decision':params.update(plan=request['payload']['plan'],
                assignee=request['payload'].get('doer_choice') or request['payload']['doer'])
            if request['action']=='new':params.update(discussion=True,launch_mode=request['payload'].get('launch_mode','current'),
                launch_auto_start=request['payload'].get('launch_auto_start'))
            self._prepare(request['action'],body='\n'.join(draft.get('parts',[])),**params)
        elif action=='audit_autostart_off':
            context=self._context()
            request=self.owner.prepare(context['project'],context['thread'],'audit_autostart',
                audit_scope=payload['scope'],on=False)
            if request['payload']['origin']!=payload['origin']:raise ValueError('Phạm vi rà đã đổi; mở menu tiến độ mới.')
            self._emit('Tắt tự Start cho phạm vi rà '+('Thảo luận' if payload['scope']=='discussion' else 'CHỐT')
                +' đang chạy. Thẻ sau cần chủ bấm Start; phần rà đã giao vẫn giữ nguyên.',
                [('Xác nhận tắt tự Start','confirm',request),('Hủy','cancel',None)])
        elif action == 'confirm':
            self._job('owner', {'request': payload, 'confirmation': payload['confirmation']}, intent=payload['action_id'])
        elif action=='audit_stop':
            context=self._context()
            request=self.owner.prepare(context['project'],context['thread'],'audit_stop',audit_scope=payload['scope'])
            if request['payload']['origin']!=payload['origin']:raise ValueError('Phạm vi rà đã đổi; mở menu tiến độ mới.')
            self._emit('Dừng mở đợt rà mới của '+('Thảo luận' if payload['scope']=='discussion' else 'CHỐT')
                +'. Phần thực hiện đã giao vẫn giữ nguyên; kết quả rà chưa hoàn tất.',
                [('Xác nhận dừng rà','confirm',request),('Hủy','cancel',None)])
        elif action=='audit_reopen':
            # SPEC V6.5 C1: same owner step as the Desktop button, confirmed here.
            from traodoi_audit_ui import reopen_note
            context=self._context()
            request=self.owner.prepare(context['project'],context['thread'],'audit_reopen',audit_scope=payload['scope'])
            if request['payload']['origin']!=payload['origin']:raise ValueError('Phạm vi rà đã đổi; mở menu tiến độ mới.')
            self._emit(reopen_note(request['payload']),
                [('Xác nhận mở lại đợt','confirm',request),('Hủy','cancel',None)])
        elif action in ('audit_result','audit_result_draft'):
            from traodoi_audit_ui import discussion_result
            context=self._context();result=discussion_result(self.core,context['thread'])
            if not result or result['signature']!=payload:raise ValueError('Kết quả/ứng viên đã đổi; mở kết quả hiện tại.')
            if action=='audit_result':
                self._emit(result['body'],[('Dùng làm nháp CHỐT','audit_result_draft',result['signature'])])
            else:
                draft=self.store.read('session').get('draft')
                if draft and (draft.get('pending_job') or draft.get('parts') or draft.get('attachments')):
                    raise ValueError('Đang có bản nháp; giữ hoặc hủy nháp đó trước khi dùng đề xuất.')
                self._session(draft=dict(kind='decision',context=context,parts=[result['body']],attachments=[],audit_level=1))
                self._emit('Đã đưa ứng viên vào nháp CHỐT. Chọn phương án, người nhận và tự xác nhận; chưa giao việc.')
                self._draft_preview()
        elif action == 'control':
            self._prepare(payload[0], on=payload[1])
        elif action == 'cancel':
            draft = self.store.read('session').get('draft') or {}
            if draft.get('pending_job') and not self._rejected_job_for_draft(draft):
                raise ValueError('Yêu cầu đã xếp hàng; hủy bản nháp không hủy yêu cầu. Hãy chờ biên nhận.')
            self._session(draft=None, pending_view=None)
            self._emit('Đã hủy bản nháp; lịch sử không thay đổi.', [('Xem tin nhắn', 'conversation', None)])
        elif action == 'cancel_draft_chat':
            draft = self.store.read('session').get('draft') or {}
            if not draft or (draft.get('pending_job') and not self._rejected_job_for_draft(draft)):
                raise ValueError('Bản nháp đã đổi hoặc yêu cầu đã xếp hàng; không hủy yêu cầu.')
            self._context()
            self._session(draft=None, pending_view=None)
            self._action('chat_mode', None)
        elif action == 'follow_pc':
            current = self.store.read('session').get('context') or {}
            if not current or self._view(current['project']) != payload:
                raise ValueError('Lựa chọn trên PC lại đổi. Hãy mở Xem tin nhắn để xem đích mới.')
            self._session(context=payload, last_view=payload, ui_ready=True, draft=None,
                confirm_next_chat=True, pending_view=None)
            self._panel()
            if payload['thread']:
                self._history(0)
        elif action == 'retarget_chat':
            session = self.store.read('session')
            draft = session.get('draft') or {}
            context = session.get('context') or {}
            if (draft.get('kind') != 'chat' or not (draft.get('parts') or draft.get('attachments')) or
                    draft.get('context') != context or session.get('pending_view') != payload or
                    self._view(context['project']) != payload):
                raise ValueError('Đích hoặc bản nháp đã đổi. Hãy xem lại trước khi gửi.')
            self._session(context=payload, last_view=payload, ui_ready=True,
                draft={**draft, 'context': payload}, pending_view=None, confirm_next_chat=False)
            self._prepare('chat', body='\n'.join(draft['parts']), attachments=draft.get('attachments') or None, force_confirmation=True)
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
            self._emit(HELP_TEXT, [('Xem tin nhắn', 'conversation', None), ('Cấu hình', 'config', None)])
        elif action == 'suffix':
            self._context()
            if self.store.read('session').get('draft'):
                raise ValueError('Đang có bản nháp. Hãy xem trước hoặc hủy trước khi sửa hậu tố.')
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
            if self.store.read('session').get('draft'):
                raise ValueError('Đang có bản nháp. Hãy xem trước hoặc hủy trước khi mở dự án.')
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
            if (b['action'] in ('preview', 'plan', 'assignee', 'new_mode', 'new_sessions','new_session_mode','confirm', 'open_confirm','audit_levels','audit_level','blind_modes','blind_mode','participant_groups','participant_group','audit_autostart_toggle','launch_autostart_toggle','audit_result_draft',
                    'retarget_chat', 'resume_draft', 'cancel_draft_chat', 'cancel')
                    or b['action'].startswith('suffix_')):
                if b.get('intent_revision') != self.store.read('session').get('intent_revision', 0):
                    raise ValueError('Bản nháp đã sửa hoặc hủy. Hãy xem trước lại.')
            if b['action'] != 'project' and b.get('context') != self.store.read('session').get('context'):
                raise ValueError('Nút thuộc lựa chọn cũ. Mở menu mới.')
            if b.get('context') and b['action'] not in ('project', 'projects', 'help', 'cancel', 'follow_pc', 'retarget_chat'):
                self._context()
            self._answer_callback(callback)
            self.store.write(name, {**b, 'consumed': True})
            self._action(b['action'], b['payload'])
            return
        m = update.get('message', {})
        if 'document' in m or 'photo' in m:
            self._receive_media(m, update['update_id'])
            return
        text = m.get('text', '')
        commands = {'/start': 'menu', '/menu': 'menu', '/projects': 'projects', '/status': 'status',
                    '/threads': 'threads', '/history': 'history', '/help': 'help', '/cancel': 'cancel'}
        if isinstance(text, str) and text.strip() in commands:
            if commands[text.strip()] == 'menu' and not self.store.read('session').get('context'):
                self._projects()
                return
            self._action(commands[text.strip()], None)
            return
        navigation = {'Chat': ('chat_mode', None), 'Thảo luận': ('draft', 'discussion'),
            'CHỐT': ('draft', 'decision'), 'Việc mới': ('draft', 'new'),
            'Danh sách việc': ('threads', ['open', 0]), 'Công việc': ('threads', ['open', 0]),
            'Xem tin nhắn': ('conversation', None), 'Hội thoại': ('conversation', None),
            'Cấu hình': ('config', None)}
        if (isinstance(text, str) and text in navigation and not m.get('document')
                and not any(k in m for k in ('forward_origin', 'forward_from', 'forward_date',
                    'is_automatic_forward', 'reply_to_message', 'external_reply', 'quote'))):
            self._action(*navigation[text])
            return
        session = self.store.read('session')
        old_context = session.get('context') or {}
        pending_draft = session.get('draft') or {}
        if (old_context and pending_draft.get('kind') == 'chat' and
                pending_draft.get('context') == old_context and session.get('pending_view') and
                isinstance(text, str) and text and not m.get('document')):
            draft = {**pending_draft, 'parts': pending_draft['parts'] + [text]}
            self._session(draft=draft)
            self._emit('Đã giữ thêm nội dung trong bản nháp. Xem đích mới trước khi lưu.',
                [('Xem đích mới', 'retarget_chat', session['pending_view']),
                 ('Hủy soạn và theo PC', 'follow_pc', session['pending_view'])])
            return
        if old_context and not session.get('draft') and isinstance(text, str) and text and not m.get('document'):
            try:
                live_view = self._view(old_context['project'])
            except ValueError:
                live_view = None
            if live_view and live_view != old_context:
                self._session(draft={'kind': 'chat', 'parts': [text], 'context': old_context,
                    'original_date': m.get('date')}, pending_view=live_view)
                self._emit('PC đã đổi việc trước khi nhận tin. Nội dung vẫn ở bản nháp; '
                    'chọn đích mới và xem lại trước khi lưu.',
                    [('Xem đích mới', 'retarget_chat', live_view),
                     ('Hủy soạn và theo PC', 'follow_pc', live_view)])
                return
        context = self._context()
        draft = self.store.read('session').get('draft')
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
            confirm_target = self.store.read('session').get('confirm_next_chat', False)
            if not fresh or confirm_target:
                self._session(draft={'kind': 'chat', 'parts': [text], 'context': context,
                    'original_date': sent_at}, confirm_next_chat=False)
                if not fresh:
                    self._emit('Tin nhắn đến chậm quá 10 phút hoặc không xác minh được thời điểm gửi. '
                        'Đã giữ bản nháp; hãy xem đầy đủ nội dung và xác nhận trước khi lưu vào công việc.')
                else:
                    self._emit('PC đã đổi việc. Xem đúng đích và xác nhận trước khi lưu tin nhắn.')
            self._prepare('chat', body=text, force_confirmation=not fresh or confirm_target)
        else:
            self._panel()

    def _threads(self, mode, page):
        c = self._context()
        ids = self.core.filtered_thread_ids(c['project'], mode)
        buttons = [(self._thread_title(t)[:45] + ' · ' + t[-6:], 'select', t)
            for t in ids[page * 8:(page + 1) * 8]]
        labels = {'open': 'Đang mở', 'closed': 'Đã đóng', 'all': 'Tất cả'}
        buttons += [(labels[m], 'threads', [m, 0]) for m in ('open', 'closed', 'all')]
        if page:
            buttons.append(('Trang trước', 'threads', [mode, page - 1]))
        if len(ids) > (page + 1) * 8:
            buttons.append(('Trang sau', 'threads', [mode, page + 1]))
        buttons.append(('Xem tin nhắn', 'conversation', None))
        self._emit(f'Công việc {labels[mode].lower()}; trang {page + 1}', buttons)

    def _event_heading(self, thread, index, event):
        senders = {'user': 'Bạn', 'claude': 'Claude', 'codex': 'Codex', 'antigravity': 'Antigravity'}
        sender = event.get('from', event.get('by'))
        actor = senders.get(sender, str(sender or 'Hệ thống'))
        report_label = 'Báo cáo rà soát' if event.get('report_type') == 'review' else 'Báo cáo thực hiện'
        labels = {'message': 'Tin nhắn', 'message_v2': 'Tin nhắn',
            'decision': 'CHỐT', 'decision_v2': 'CHỐT',
            'report': report_label, 'report_v2': report_label}
        labels.update(audit_report='Báo cáo rà độc lập', audit_report_v2='Báo cáo rà độc lập',
            audit_candidate='Ứng viên Thảo luận', audit_confirm='Xác nhận ứng viên',
            blind_commit_v1='🔒 Nộp kín (Rà mù)', blind_reveal_v1='🔓 Mở niêm phong đồng loạt')
        kind = event.get('kind')
        extras = []
        if kind in ('message', 'message_v2') and event.get('agree'):
            extras.append('ĐỒNG Ý')
        label = self.core.audit_discussion_label(event) or self.core.review_result_label(event)
        if label:
            extras.append(label)
        if event.get('cycle') is not None:
            extras.append(('Vòng sửa ' if 'audit_round' in event else 'Vòng ') + str(event['cycle']))
        if 'audit_round' in event:extras.append('Lần rà '+str(event['audit_round']))
        if event.get('verdict'):
            extras.append('Đánh giá: ' + {'pass': 'đạt', 'changes_requested': 'cần sửa',
                'needs_user': 'cần chủ dự án'}.get(event['verdict'], str(event['verdict'])))
        return (f"{actor} | {labels.get(kind, kind)} | {self._thread_title(thread)[:60]} | #{index}"
            + (' | ' + ' | '.join(extras) if extras else ''))

    def _event_body(self, event, *, blind_counts=None):
        kind = event.get('kind')
        if kind == 'blind_commit_v1':
            from traodoi_blind import format_blind_commit_line
            committed, total = blind_counts if isinstance(blind_counts, tuple) else (None, None)
            return format_blind_commit_line(event, committed_count=committed, total_count=total)
        if kind == 'blind_reveal_v1':
            from traodoi_blind import format_blind_reveal_block
            return format_blind_reveal_block(event)
        return event.get('text', json.dumps(event, ensure_ascii=False)) + self._attachment_summary(event.get('attachments', []))

    def _event(self, project, thread, index, event, *, blind_counts=None):
        return (self._event_heading(thread, index, event) + '\n'
            + self._event_body(event, blind_counts=blind_counts))

    def _emit_event(self, project, thread, index, event, *, key=None, blind_counts=None):
        heading = self._event_heading(thread, index, event)
        body = self._event_body(event, blind_counts=blind_counts)
        parts = split_text(body, 3400) or ['']
        for part_index, part in enumerate(parts):
            suffix = f' · phần {part_index + 1}/{len(parts)}' if len(parts) > 1 else ''
            self._emit(heading + suffix + '\n' + part,
                key=_id(key, part_index) if key else None, project=project, thread=thread)

    def _thread_stamps(self):
        stamps = []
        try:
            with os.scandir(self.core.THREADS) as entries:
                for entry in entries:
                    if entry.name.endswith('.jsonl'):
                        try:
                            info = entry.stat()
                        except FileNotFoundError:
                            return None  # Raced with a move/removal. Recheck the next tick.
                        stamps.append((entry.name, info.st_mtime_ns, info.st_size))
        except FileNotFoundError:
            return ()
        return tuple(sorted(stamps))

    def _mirror_checkpoints(self, projects):
        entries = self.store.record_entries('mirror-')
        names = ('mirror-' + _id(self.identity, _canonical_project_key(project)) for project in projects)
        return {name: entries.get(name) for name in names}

    def _mirror(self, cfg=None):
        """SPEC V6.5 D: settings, decision, events, outbox and checkpoint in one "mirror" section."""
        if cfg is None:
            cfg = self.store.settings()
        if not cfg['enabled'] or self._identity(cfg) != self.identity:
            return
        projects = tuple(cfg['projects'])
        if self._mirrored_signature is not None:
            signature = (projects, self._mirror_checkpoints(projects), self._thread_stamps())
            if signature == self._mirrored_signature:
                return

        # Only a successful pass through the lock may mark the current snapshot seen.
        self._mirrored_signature = None
        lock = self.store._locked('mirror')
        try:
            lock.__enter__()
        except OSError:
            return  # The GUI is changing the mirror; skip this tick, write nothing.
        try:
            cfg = self.store.settings()
            if not cfg['enabled'] or self._identity(cfg) != self.identity:
                return
            projects = tuple(cfg['projects'])
            checkpoints = self._mirror_checkpoints(projects)
            threads = self._thread_stamps()
            complete = threads is not None
            written = []
            for project, name in zip(projects, checkpoints):
                checkpoint = self.store.read(name)
                if not checkpoint or checkpoints[name] is None:
                    complete = False
                tails = checkpoint.get('tails', {})
                updated = dict(tails)
                for thread in self.core.thread_ids_for_project(project):
                    events = self.core._read_events(thread) or []
                    start = tails.get(thread, 0) if checkpoint else len(events)
                    from traodoi_blind import blind_state as _blind_state
                    bstate = _blind_state(events)
                    b_by_id = {item['blind_id']: item for item in bstate.get('history', ())}
                    active_b = bstate.get('active')
                    seen_commits_by_bid = {}
                    for prev_ev in events[:start]:
                        if prev_ev.get('kind') == 'blind_commit_v1':
                            bid = prev_ev.get('blind_id')
                            seen_commits_by_bid[bid] = seen_commits_by_bid.get(bid, 0) + 1
                    for index, event in enumerate(events[start:], start + 1):
                        ev_kind = event.get('kind')
                        if ev_kind == 'blind_commit_v1':
                            bid = event.get('blind_id')
                            seen_commits_by_bid[bid] = seen_commits_by_bid.get(bid, 0) + 1
                            bitem = b_by_id.get(bid) or {}
                            total_n = len(bitem.get('expected_agents') or ())
                            self._emit_event(
                                project, thread, index, event,
                                key=_id('mirror', project, thread, index, event),
                                blind_counts=(seen_commits_by_bid[bid], total_n or None),
                            )
                        elif ev_kind in (*HISTORY_KINDS, 'audit_candidate', 'audit_confirm', 'blind_reveal_v1'):
                            # Defense-in-depth zero-leak: never mirror any unrevealed plaintext for a collecting round.
                            if (isinstance(active_b, dict) and active_b.get('phase') == 'collecting'
                                    and event.get('blind_id') == active_b.get('blind_id')
                                    and ev_kind != 'blind_reveal_v1'):
                                continue
                            self._emit_event(project, thread, index, event,
                                key=_id('mirror', project, thread, index, event))
                    updated[thread] = len(events)
                if not checkpoint or updated != tails:
                    self.store.write(name, {'tails': updated})
                    written.append(name)
            if complete:
                if written:
                    current = self.store.record_entries('mirror-')
                    for name in written:
                        checkpoints[name] = current.get(name)
                # Do not take a newer thread snapshot here: an append could have
                # arrived after its thread was processed.
                if all(stamp is not None for stamp in checkpoints.values()):
                    self._mirrored_signature = (projects, checkpoints, threads)
        finally:
            lock.__exit__(None, None, None)

    def _history(self, page):
        c = self._context()
        events = [(i, e) for i, e in enumerate(self.core._read_events(c['thread']) or [], 1)
                  if e.get('kind') in (*HISTORY_KINDS, 'audit_candidate', 'audit_confirm', 'blind_commit_v1', 'blind_reveal_v1')]
        end = max(0, len(events) - page * 8)
        start = max(0, end - 8)
        for index, event in events[start:end]:
            self._emit_event(c['project'], c['thread'], index, event)
        buttons = [('Tải toàn bộ lịch sử (.txt)', 'history_export', None)]
        if page:
            buttons.append(('Mới hơn', 'history', page - 1))
        if start:
            buttons.append(('Cũ hơn', 'history', page + 1))
        buttons.append(('Xem tin nhắn', 'conversation', None))
        self._emit(f'Lịch sử gần nhất · trang {page + 1}', buttons)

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
                'project': context['project'], 'thread': context['thread'], 'scope_version': 1,
                'status': 'pending', 'identity': self.identity, 'order': sequence, 'created_at': self.now})

    def _status(self):
        from traodoi_version import release_info
        c = self._context()
        state = self.core.fold(self.core._read_events(c['thread']) or []) if c['thread'] else {}
        paths = RuntimePaths(self.store.home)
        from traodoi_antigravity import antigravity_queue_error, sidecar_is_live
        from traodoi_session_lock import format_lock_summary_tag
        connections = {
            'claude': listener_status(paths, 'claude', c['project']),
            'codex': listener_status(
                paths, 'codex', c['project'],
                wake_error=codex_queue_error(paths, c['project']) or False,
            ),
            'antigravity': listener_status(
                paths, 'antigravity', c['project'],
                wake_error=antigravity_queue_error(paths, c['project']) or False,
            ),
        }
        lock_tags = {
            agent: format_lock_summary_tag(paths, c['project'], agent)
            for agent in ('claude', 'codex', 'antigravity')
        }
        work_group = work_participants(state.get('events', []))
        show_agy = (
            connections['antigravity'] != 'CHƯA KẾT NỐI'
            or sidecar_is_live(paths, project=c['project'])
            or uses_antigravity(work_group)
        )
        absent = absent_participants(state.get('events', []))
        workflow = self.core.iterative_state(state.get('events', []))
        lines = [f"TraoDoi {getattr(self.core, 'VERSION', '')}", f"Mã build: {release_info().get('build_id')}",
            f"Dự án: {c['project']}", f"Công việc: {c['thread'] or 'Chưa chọn'}",
            'Giao diện PC: đang kết nối',
            f"Claude: {lock_tags['claude']}{connections['claude']}",
            f"Codex: {lock_tags['codex']}{connections['codex']}",
            *([f"Antigravity: {lock_tags['antigravity']}{connections['antigravity']}"] if show_agy else []),
            *([f"Thành viên tạm vắng: {format_absent_summary(absent)}"] if absent else []),
            'Kết nối không chứng minh agent đã thực hiện hoặc hoàn thành công việc.']
        if workflow:
            labels = {'execution': 'Chờ báo cáo thực hiện', 'review': 'Chờ review',
                'needs_user': 'Cần chủ dự án xử lý', 'complete': 'Đã có đủ báo cáo thực hiện và review đạt',
                'cancelled': 'Vòng thực hiện đã dừng do đóng hoặc đổi điều phối'}
            phase = workflow['phase']
            status_label = labels.get(phase, phase)
            if phase == 'complete' and workflow.get('absent_reviewers'):
                total_n = len(work_participants(state.get('events', [])))
                active_n = max(0, total_n - len(workflow['absent_reviewers']))
                status_label += f" (đạt {active_n}/{total_n}, {format_absent_summary(workflow['absent_reviewers'])})"
            lines.extend([f"Vòng: {workflow['cycle']}", 'Tiến độ theo lịch sử: ' + status_label])
            if phase in ('execution', 'review'):
                agents = workflow['assignees' if phase == 'execution' else 'reviewers']
                done = workflow['executions' if phase == 'execution' else 'reviews']
                waiting = [agent.capitalize() for agent in agents if agent not in done]
                lines.append('Đang chờ: ' + ', '.join(waiting))
        else:
            lines.append('Chưa có CHỐT giao việc đang theo dõi thực hiện và review.')
            if state.get('messages'):
                cs = self.core.consensus_state(state)
                if cs['complete']:
                    agreed_names = ', '.join(a.title() for a in cs['agreed_active'])
                    lines.append(
                        f"Đồng thuận mức 1: ĐỦ {len(cs['agreed_active'])}/{len(cs['participants'])} "
                        f"({agreed_names}) — chờ CHỐT."
                    )
                elif cs['agreed_active']:
                    agreed_names = ', '.join(a.title() for a in cs['agreed_active'])
                    missing_names = ', '.join(a.title() for a in cs['missing_agree'])
                    lines.append(
                        f"Đồng thuận mức 1: {len(cs['agreed_active'])}/{len(cs['participants'])} "
                        f"({agreed_names}) — còn chờ {missing_names}."
                    )
        from traodoi_audit_ui import audit_snapshot
        lines.extend(item['text'] for item in audit_snapshot(self.core,c['project'],state.get('events',[]),thread=c['thread']).values())
        from traodoi_blind import active_blind, format_blind_progress
        ab = active_blind(state.get('events', []))
        if ab and ab.get('phase') == 'collecting':
            lines.append(format_blind_progress(ab))
        receipt = self.store.read('last-confirmed')
        if receipt:
            lines.append(f"Biên nhận lưu gần nhất: {receipt.get('thread', '')} #{receipt.get('event_index', '-')} — {receipt.get('message', '')}")
        else:
            lines.append('Chưa có biên nhận lưu từ điện thoại.')
        self._emit('\n'.join(lines))

    def sync_events(self, *, now=None, cfg=None, views=None):
        with self.lock:
            self.now = time.time() if now is None else now
            if cfg is None:
                cfg = self.store.settings()
            if not cfg['enabled']:
                return
            session = self.store.read('session')
            context = session.get('context')
            if not context and (len(cfg['projects']) == 1 or not session.get('ui_ready')):
                if len(cfg['projects']) == 1:
                    try:
                        view = self._view(cfg['projects'][0], views)
                    except ValueError:
                        if not session.get('ui_ready'):
                            self.source, self.serial = 'initial-ui-waiting', 0
                            self._projects()
                    else:
                        self.source, self.serial = 'initial-ui-ready', 0
                        self._session(context=view, last_view=view, ui_ready=True)
                        # SPEC V6.5 D: no implicit history; "Xem tin nhắn" shows it on request.
                        self._panel()
                else:
                    self.source, self.serial = 'initial-ui-projects', 0
                    self._projects()
                self._session(ui_ready=True)
            elif context and context['project'] in cfg['projects']:
                try:
                    view = self._view(context['project'], views)
                except ValueError:
                    view = None
                if view and view == context and not session.get('ui_ready'):
                    self.source, self.serial = 'upgrade-ui-' + _id(view), 0
                    self._session(ui_ready=True, last_view=view)
                    self._panel()
                elif view and view != context and view != session.get('last_view') and view != session.get('pending_view'):
                    self.source, self.serial = 'view-' + _id(view), 0
                    if session.get('draft'):
                        self._session(pending_view=view)
                        self._emit('PC đã đổi việc. Bản nháp giữ nguyên ở việc cũ; '
                            'hủy soạn nếu muốn theo việc mới.',
                            [('Hủy soạn và theo PC', 'follow_pc', view)])
                    else:
                        self._session(context=view, last_view=view, ui_ready=True,
                            confirm_next_chat=True, pending_view=None)
                        self._panel()
            self._mirror(cfg)
            results = self.store.record_entries('result-')
            for name in self._notified_results.keys() - results.keys():
                del self._notified_results[name]
            for name, stamp in results.items():
                result = self.store.read_cached(name, stamp)
                if self._notified_results.get(name) is result:
                    continue
                if result.get('status') not in ('saved', 'rejected', 'uncertain', 'needs_confirmation',
                                               'preparing','ready','failed','cancelled','expired'):
                    continue
                if result.get('project') not in cfg['projects']:
                    continue
                ident = result.get('id')
                job = self.store.read('job-' + str(ident))
                if not job or any(job.get(k) != cfg.get(v) for k, v in
                    [('bot_id', 'bot_id'), ('user_id', 'owner_user_id'), ('chat_id', 'chat_id')]):
                    continue
                request=job.get('payload',{}).get('request',{})
                launch=(job.get('op')=='owner' and request.get('action')=='new'
                    and request.get('payload',{}).get('launch_mode','current')!='current')
                revision=_id(result.get('status'),result.get('message'),result.get('agents'))
                if (launch and result.get('notified_revision')==revision) or (not launch and result.get('notified')):
                    # The job identified by this result is immutable. The cached
                    # record object changes when the GUI publishes a new revision.
                    self._notified_results[name] = result
                    continue
                labels = {'saved': 'Đã lưu', 'rejected': 'Không lưu', 'uncertain': 'Chưa rõ kết quả',
                    'needs_confirmation': 'Cần xác nhận','preparing':'Đang chuẩn bị phiên',
                    'ready':'Phiên sẵn sàng, chưa lưu việc','failed':'Mở phiên lỗi','cancelled':'Đã hủy mở phiên',
                    'expired':'Hết hạn mở phiên'}
                buttons=[('Xem tin nhắn', 'conversation', None), ('Trạng thái', 'status', None)]
                if launch and (result.get('launch_active') or result['status'] in ('preparing','ready','failed','uncertain')):
                    buttons.insert(0,('Hủy mở phiên','launch_cancel',ident))
                    for agent,status in result.get('agents',{}).items():
                        if status=='failed':
                            buttons.append(('Thử lại '+agent.title(),'launch_retry',dict(job_id=ident,agent=agent)))
                    if result.get('can_retry_publication'):
                        buttons.append(('Thử lưu việc lại','launch_publish_retry',dict(job_id=ident)))
                self._emit(f"{Path(result['project']).name}\n{self._thread_title(result['thread']) if result.get('thread') else ''}\n"
                    f"{labels[result['status']]}: {result.get('message', '')}\n"
                    'Biên nhận lưu không phải báo cáo hoàn thành của agent.',
                    buttons,key=_id('result',ident,revision) if launch else _id('result', ident),
                    project=result['project'], thread=result.get('thread'))
                if launch and result['status'] in ('cancelled','expired'):
                    draft=self.store.read('session').get('draft') or {}
                    if draft.get('pending_job')==ident:
                        self._session(draft={key:value for key,value in draft.items() if key!='pending_job'})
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
                                self._session(context=view, last_view=view)
                        except ValueError:
                            pass
                    if job['op'] == 'suffix_save':
                        value = load_setting(self.core.BUS, job['payload']['kind'], self.core.DISCUSSION_REQUIREMENTS)
                        self._emit(f"Hậu tố đã lưu; bật={value['enabled']}\n{value['text']}", key=_id('suffix-result', ident))
                self.store.write(name, {**result, 'notified': True,**({'notified_revision':revision} if launch else {})})

    def flush_outbox(self, *, now=None):
        with self.lock:
            now = time.time() if now is None else now
            self.outbox_due_at = None
            rows = sorted(self.store.active_outbox(), key=lambda item:
                (item[1].get('method') != 'answerCallbackQuery', item[1].get('order', 0)))
            for name, record in rows:
                if record.get('status') != 'pending':
                    continue
                if ('scope_version' not in record and record.get('method') != 'answerCallbackQuery'
                        and not record.get('project') and not record.get('pairing')):
                    # SPEC V6.5 D: an older record cannot prove its project; keep it unsent.
                    self.store.write(name, {**record, 'status': 'held',
                        'reason': 'Legacy record without project scope; not sent'})
                    self.store.mutate('migration-scope', lambda s: {**s,
                        'held': sorted(set(s.get('held', [])) | {name})})
                    continue
                cfg = self.store.settings()
                pairing = self.store.read('pairing')
                pair_ok = (record.get('pairing') and pairing.get('expires_at', 0) > now
                    and (pairing.get('pending') or {}).get('chat_id') == record['parameters'].get('chat_id'))
                if (record.get('identity') != self._identity(cfg) or (not cfg['enabled'] and not pair_ok)
                        or (record.get('project') and record['project'] not in cfg['projects'])):
                    self.store.write(name, {**record, 'status': 'rejected', 'reason': 'Owner configuration changed'})
                    continue
                if record.get('retry_at', 0) > now:
                    self._defer_outbox(record['retry_at'])
                    if record['method'] == 'answerCallbackQuery':
                        continue
                    return False
                chat = str(record['parameters'].get('chat_id', 'callback'))
                throttle = self.store.read('throttle')
                if record['method'] != 'answerCallbackQuery' and now - throttle.get(chat, -1e20) < 1:
                    self._defer_outbox(throttle[chat] + 1)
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

    def _defer_outbox(self, at):
        if self.outbox_due_at is None or at < self.outbox_due_at:
            self.outbox_due_at = at

    def _worker_status(self, state, message):
        self.store.write('worker-status', {'pid': os.getpid(), 'at': time.time(), 'state': state, 'message': message})

    def _heartbeat(self, *, now=None):
        now = time.time() if now is None else now
        self.store.mutate('worker-status', lambda s: {**s, 'pid': os.getpid(), 'at': now})

    def poll_once(self, *, on_update=None):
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
            input_prefix = 'input-' + _id(self.identity) + '-'
            input_entries = self.store.record_entries(input_prefix)
            for name in list(self._settled_inputs):
                if name not in input_entries:
                    del self._settled_inputs[name]
            for name, stamp in input_entries.items():
                if self._settled_inputs.get(name) == stamp:
                    continue
                record = self.store.read(name)
                if record.get('status') in ('received', 'processing'):
                    self.handle_update(record['update'])
                    if on_update is not None:
                        on_update()
                elif record:
                    self._settled_inputs[name] = stamp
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
                if on_update is not None:
                    on_update()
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
    wake = threading.Event()
    sync_interval, send_interval, heartbeat_interval = 1.5, .2, 5
    try:
        store = TelegramStore(home)
        windows = os.name == 'nt'
        secret_stamp = store.record_stamp('secret') if windows else None
        token = store.get_token()
        if not token:
            return False
        controller = TelegramController(core, store, BotAPI(token))
        controller._worker_status('connecting', 'Đang kiểm tra kết nối Telegram.')
        def poll():
            while not stop.is_set():
                try:
                    ok = controller.poll_once(on_update=wake.set)
                except (OSError, ValueError):
                    controller._worker_status('paused', 'Không đọc/ghi được trạng thái Telegram; cần kiểm tra trên PC.')
                    wake.set()
                    return
                if not ok:
                    stop.wait(2)
        worker = threading.Thread(target=poll, daemon=True, name='telegram-poll')
        worker.start()
        last_live = time.monotonic()
        next_sync, next_heartbeat = last_live, last_live + heartbeat_interval
        next_send = 0
        delay = send_interval
        while not stop.is_set():
            # Catch a signal that lands just after the timed wait expires.
            # A signal that arrives after both checks stays set for the next tick.
            signalled = wake.wait(delay) or wake.is_set()
            if signalled:
                wake.clear()
            now = time.time()
            sync_due = time.monotonic() >= next_sync
            send_due = store.has_active_outbox() and now >= next_send
            # A heartbeat-only wake does not need a second control/sync tick.
            if sync_due or send_due or signalled:
                cfg = store.settings()
                if controller._identity(cfg) != controller.identity:
                    break
                if not cfg['enabled'] and store.read('pairing').get('expires_at', 0) <= now:
                    break
                # On Windows the protected token lives in this file. On macOS
                # the Keychain can change while the reference file stays the same.
                current_stamp = store.record_stamp('secret') if windows else None
                checked_token = current_stamp is None or current_stamp != secret_stamp
                if checked_token:
                    if store.get_token() != token:
                        break
                    secret_stamp = current_stamp
                if store.read('worker-status').get('state') == 'paused':
                    break

                if sync_due:
                    views = store.record_entries('view-')
                    if any(0 <= now - store.read_cached(name, stamp).get('at', 0) <= 10
                           for name, stamp in views.items()):
                        last_live = time.monotonic()
                    elif time.monotonic() - last_live >= 15:
                        break
                    controller.sync_events(now=now, cfg=cfg, views=views)
                    next_sync = time.monotonic() + sync_interval

                if store.has_active_outbox() and (signalled or time.time() >= next_send):
                    if not checked_token and store.get_token() != token:
                        break
                    if controller.flush_outbox():
                        next_send = time.time() + send_interval
                    else:
                        next_send = controller.outbox_due_at or time.time() + sync_interval
                    if not store.has_active_outbox():
                        next_send = 0

            if time.monotonic() >= next_heartbeat:
                controller._heartbeat()
                next_heartbeat = time.monotonic() + heartbeat_interval
            delay = min(next_sync, next_heartbeat) - time.monotonic()
            if store.has_active_outbox():
                delay = min(delay, next_send - time.time())
            delay = max(0, delay)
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
