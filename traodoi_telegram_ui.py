"""Desktop side of Telegram: authenticate again, then use existing owner commands."""
import hashlib
import math
import os
import re
import secrets
import subprocess
import sys
import time
from contextlib import nullcontext
from pathlib import Path

from traodoi_bridge import canonical_project
from traodoi_owner import OwnerActions
from traodoi_suffixes import save_setting
from traodoi_telegram_api import BotAPI

# Seconds after the third failed worker launch before a new three-launch budget.
WORKER_BUDGET_COOLDOWN = 300


def _mirror_change(core, store, change):
    """SPEC V6.5 D: a settings change and its tail seed in one "mirror" section.

    Lock order is always "mirror" then "settings" (save_settings locks "settings" itself).
    `change` only builds the new settings; any move from "not mirrored" to "mirrored"
    seeds the current tail FIRST and commits the enabling settings only afterwards, so a
    failed seed leaves mirroring off rather than enabled on an old checkpoint.
    """
    with store._locked('mirror'):
        before = store.settings()
        after = change(before)
        if after is None:
            return before
        identity = lambda cfg: [cfg[k] for k in ('bot_id', 'owner_user_id', 'chat_id')]
        if after['enabled'] and (not before['enabled'] or identity(before) != identity(after)):
            seed = list(after['projects'])
        elif after['enabled']:
            seed = [p for p in after['projects'] if p not in before['projects']]
        else:
            seed = []
        if seed:
            from traodoi_telegram import seed_mirror
            seed_mirror(core, store, seed, after)
        return store.save_settings(after)


def allow_project(core, store, project):
    project = canonical_project(project)
    def change(cfg):
        if project in cfg['projects']:
            return None
        return {**cfg, 'projects': [*cfg['projects'], project]}
    return _mirror_change(core, store, change)


def remove_project(store, project):
    project = canonical_project(project)
    def change(cfg):
        if project not in cfg['projects']:
            return None
        return {**cfg, 'projects': [p for p in cfg['projects'] if p != project]}
    return _mirror_change(None, store, change)


class SetupActions:
    def __init__(self, store, project, *, api_factory=BotAPI, core=None):
        self.store, self.project, self.api_factory = store, canonical_project(project), api_factory
        self.core = core

    def _change(self, change):
        return _mirror_change(self.core, self.store, change)

    def verify_token(self, token):
        api = self.api_factory(token)
        who = api.request('getMe')
        if not isinstance(who, dict) or who.get('is_bot') is not True or type(who.get('id')) is not int:
            raise ValueError('Telegram chưa xác nhận được bot.')
        webhook = api.request('getWebhookInfo')
        if not isinstance(webhook, dict) or webhook.get('url') != '':
            raise ValueError('Bot đang dùng webhook ở nơi khác. Hãy tạo bot riêng; app không tự gỡ kết nối cũ.')
        def change(cfg):
            cfg = dict(cfg, enabled=False)
            if cfg['bot_id'] != who['id']:
                cfg.update(owner_user_id=None, chat_id=None)
            cfg['bot_id'] = who['id']
            return cfg
        self._change(change)
        self.store.cancel_pairing()
        self.store.set_token(token)
        self.store.write('bot-info', {'username': str(who.get('username', '')), 'id': who['id']})
        return str(who.get('username', ''))

    def begin_pairing(self):
        if not self.store.get_token() or not self.store.settings()['bot_id']:
            raise ValueError('Kiểm tra và lưu token trước khi ghép tài khoản.')
        self._change(lambda cfg: dict(cfg, enabled=False))
        return self.store.begin_pairing()

    def confirm_pairing(self, user_id, chat_id):
        def change(_):
            # Pairing locks "pairing" then "settings", still inside "mirror"; it saves the new
            # identity disabled, and enabling is committed only after the seed.
            cfg = self.store.confirm_pairing(user_id, chat_id)
            if self.project not in cfg['projects']:
                cfg['projects'].append(self.project)
            cfg['enabled'] = True
            return cfg
        self._change(change)

    def enable(self):
        self._change(lambda cfg: dict(cfg, enabled=True))

    def disable(self):
        self._change(lambda cfg: dict(cfg, enabled=False))
        self.store.cancel_pairing()


def ensure_worker(core, store, *, force=False, now=None, spawn=None):
    """Start only the optional app child; never install a service or change startup."""
    now = time.time() if now is None else now
    cfg = store.settings()
    pairing = store.read('pairing')
    if not cfg['enabled'] and pairing.get('expires_at', 0) <= time.time():
        return False
    if not force:
        status = store.read('worker-status')
        if 0 <= now - status.get('at', 0) < 30 and status.get('state') == 'running':
            previous = store.read('worker-launch')
            if not previous.get('attempts', 0):
                return False
    if not store.get_token():
        return False
    with store._locked('worker-launch'):
        previous = store.read('worker-launch')
        status = store.read('worker-status')
        from traodoi_bridge import write_mapping_atomic
        if (status.get('state') == 'running' and status.get('at', 0) > previous.get('at', 0)
                and previous.get('attempts', 0)):
            previous = {**previous, 'attempts': 0}
            write_mapping_atomic(store._path('worker-launch'), previous)
        if not force and 0 <= now - status.get('at', 0) < 30:
            return False
        since_launch = now - previous.get('at', -100)
        # Three failed launches pause retries, but only for one cooldown window:
        # a transient outage or reboot must not leave the channel dead until
        # someone clicks on this PC.
        fresh_budget = force or (previous.get('attempts', 0) >= 3
                                 and since_launch >= WORKER_BUDGET_COOLDOWN)
        if not fresh_budget and (since_launch < 60 or previous.get('attempts', 0) >= 3):
            return False
        write_mapping_atomic(store._path('worker-launch'), {'at': now,
            'attempts': 1 if fresh_budget else previous.get('attempts', 0) + 1})
        compiled = bool(getattr(core, '__compiled__', False))
        # Standalone Nuitka keeps a CPython sys.executable that is not shipped.
        command = [str(Path(sys.argv[0]).resolve()) if compiled else sys.executable]
        if not (compiled or getattr(sys, 'frozen', False)):
            command.append(str(Path(core.__file__).resolve()))
        command.extend(['--home', str(store.home.resolve()), 'telegram-worker'])
        hidden = ({'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0)} if os.name == 'nt'
                  else {'start_new_session': True})
        (spawn or subprocess.Popen)(command, **hidden, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True


class DraftBook:
    """Keep unsent widget text attached to its original work item."""
    def __init__(self, chat, decision, plan, doer, initial, *,
                 chat_attachments=None, decision_attachments=None,
                 default_choices=None):
        self.chat, self.decision, self.plan, self.doer = chat, decision, plan, doer
        self.key, self.saved = initial, {}
        self.attachments = (chat_attachments, decision_attachments)
        self.saved_attachments = {}
        self.default_choices = default_choices

    def switch(self, key):
        if key == self.key:
            return
        self.saved[self.key] = (self.chat.get('1.0', 'end-1c'), self.decision.get('1.0', 'end-1c'),
                                self.plan.get(), self.doer.get())
        self.saved_attachments[self.key] = tuple(
            control.records() if control is not None else [] for control in self.attachments)
        for control, records in zip(self.attachments, self.saved_attachments.get(key, ([], []))):
            if control is not None:
                control.restore(records)
        if key in self.saved:
            chat, decision, plan, doer = self.saved[key]
        else:
            default_plan, default_doer = (
                self.default_choices(key) if self.default_choices is not None else ('Codex', 'Codex')
            )
            chat, decision, plan, doer = '', '', default_plan, default_doer
        for widget, value in ((self.chat, chat), (self.decision, decision)):
            state = widget.cget('state')
            widget.configure(state='normal')
            widget.delete('1.0', 'end')
            widget.insert('1.0', value)
            widget.configure(state=state)
        self.plan.set(plan)
        self.doer.set(doer)
        self.key = key


class TelegramSettings:
    def __init__(self, parent, core, store, project, *, restart):
        import tkinter as tk
        from tkinter import ttk, filedialog
        import queue
        self.store, self.restart = store, restart
        self.actions = SetupActions(store, project, core=core)
        self.window = tk.Toplevel(parent)
        self.window.title('Telegram — ClaudeGPT')
        self.window.geometry('740x620')
        self.window.transient(parent)
        self.closed, self.busy, self.timer, self.pending = False, False, None, None
        self.results = queue.Queue()
        self.token = tk.StringVar(self.window)
        self.code = tk.StringVar(self.window)
        self.pending_text = tk.StringVar(self.window)
        self.status = tk.StringVar(self.window)
        self.connection = tk.StringVar(self.window)
        panel = ttk.Frame(self.window, padding=14)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='1. Tạo bot riêng bằng @BotFather trên Telegram, rồi nhập token tại đây.\n'
                  'Token được mã hóa cho tài khoản Windows này; không gửi token vào cuộc trò chuyện.',
                  wraplength=695).pack(anchor='w')
        self.token_entry = ttk.Entry(panel, textvariable=self.token, show='*')
        self.token_entry.pack(fill='x', pady=6)
        ttk.Button(panel, text='Kiểm tra và lưu token', command=self.check_token).pack(anchor='w')
        ttk.Separator(panel).pack(fill='x', pady=10)
        ttk.Label(panel, text='2. Tạo mã, mở cuộc trò chuyện riêng với bot và gửi đúng lệnh bên dưới.\n'
                  'Mã có hiệu lực 5 phút. Sau đó xác nhận tài khoản ngay trên máy này.', wraplength=695).pack(anchor='w')
        ttk.Button(panel, text='Tạo mã ghép tài khoản', command=self.start_pairing).pack(anchor='w', pady=6)
        ttk.Entry(panel, textvariable=self.code, state='readonly').pack(fill='x')
        ttk.Label(panel, textvariable=self.pending_text, wraplength=690).pack(anchor='w', pady=6)
        self.confirm_button = ttk.Button(panel, text='Xác nhận tài khoản hiển thị và bật Telegram', command=self.confirm_pending)
        self.confirm_button.pack(anchor='w')
        ttk.Separator(panel).pack(fill='x', pady=10)
        ttk.Label(panel, text='3. Dự án cho phép điều khiển từ xa:').pack(anchor='w')
        self.projects = tk.Listbox(panel, height=4, exportselection=False)
        self.projects.pack(fill='x', pady=4)
        row = ttk.Frame(panel)
        row.pack(fill='x')
        # Callback names must not shadow the module helpers allow_project/remove_project.
        def on_add_project():
            path = filedialog.askdirectory(parent=self.window, title='Cho phép dự án dùng Telegram')
            if path:
                try:
                    allow_project(core, store, path)
                    self.refresh_projects()
                except (ValueError, OSError):
                    self.status.set('Chưa lưu được danh sách dự án.')
        def on_remove_project():
            selected = self.projects.curselection()
            if selected:
                try:
                    remove_project(store, self.projects.get(selected[0]))
                    self.refresh_projects()
                except (ValueError, OSError):
                    self.status.set('Chưa lưu được danh sách dự án.')
        ttk.Button(row, text='Thêm dự án…', command=on_add_project).pack(side='left')
        ttk.Button(row, text='Bỏ dự án đã chọn', command=on_remove_project).pack(side='left', padx=6)
        row = ttk.Frame(panel)
        row.pack(fill='x', pady=10)
        ttk.Button(row, text='Bật / kết nối lại', command=self.enable).pack(side='left')
        ttk.Button(row, text='Tắt Telegram', command=self.disable).pack(side='left', padx=6)
        ttk.Button(row, text='Đóng', command=self.close).pack(side='right')
        ttk.Label(panel, textvariable=self.connection, wraplength=690).pack(anchor='w')
        ttk.Label(panel, textvariable=self.status, wraplength=690, foreground='#9c2600').pack(anchor='w', pady=5)
        ttk.Label(panel, text='Máy và cửa sổ ClaudeGPT phải đang chạy; có thể thu nhỏ.\n'
                  'Máy ngủ/tắt hoặc mất mạng thì lệnh chưa thực hiện. Không có dịch vụ tự khởi động.',
                  wraplength=690).pack(anchor='w')
        self.refresh_projects()
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.refresh()

    def refresh_projects(self):
        self.projects.delete(0, 'end')
        for project in self.store.settings()['projects']:
            self.projects.insert('end', project)

    def check_token(self):
        if self.busy:
            return
        import threading
        token = self.token.get().strip()
        self.token.set('')
        self.busy = True
        self.status.set('Đang kiểm tra bot…')
        def check():
            try:
                username = self.actions.verify_token(token)
                self.results.put((True, 'Đã lưu bot @' + username + '. Tiếp theo: tạo mã ghép tài khoản.'))
            except Exception:
                # Never display exception chains containing a URL or input token.
                self.results.put((False, 'Chưa xác minh được bot. Kiểm tra token, mạng và bảo đảm bot riêng không dùng webhook.'))
        threading.Thread(target=check, daemon=True, name='telegram-setup').start()

    def start_pairing(self):
        if self.busy:
            return
        try:
            code = self.actions.begin_pairing()
            self.code.set('/start ' + code)
            self.status.set('Gửi lệnh vào bot @' + self.store.read('bot-info').get('username', '') + ', rồi xác nhận tài khoản ở đây.')
            self.restart()
        except (ValueError, OSError) as exc:
            self.status.set(str(exc))

    def confirm_pending(self):
        if not self.pending or self.busy:
            return
        try:
            self.actions.confirm_pairing(self.pending['user_id'], self.pending['chat_id'])
            self.pending = None
            self.code.set('')
            self.status.set('Đã ghép đúng tài khoản. Mở bot và gửi /menu để chọn dự án.')
            self.refresh_projects()
            self.restart()
        except (ValueError, OSError) as exc:
            self.status.set(str(exc))

    def enable(self):
        if self.busy:
            return
        try:
            self.actions.enable()
            self.restart()
            self.status.set('Đã yêu cầu kết nối; xem trạng thái bên dưới.')
        except (ValueError, OSError):
            self.status.set('Chưa đủ cấu hình. Hãy kiểm tra token và ghép tài khoản trước.')

    def disable(self):
        self.actions.disable()
        self.code.set('')
        self.status.set('Đã tắt điều khiển Telegram. Các nút/lệnh cũ sẽ được kiểm tra lại trước khi áp dụng.')

    def refresh(self):
        if self.closed:
            return
        if self.timer:
            self.window.after_cancel(self.timer)
        try:
            while not self.results.empty():
                _, message = self.results.get_nowait()
                self.busy = False
                self.status.set(message)
            self.pending = self.store.pairing_candidate()
            self.pending_text.set(('Yêu cầu ghép: tài khoản ' + str(self.pending['user_id']) +
                                   ', cuộc trò chuyện riêng ' + str(self.pending['chat_id']) +
                                   '. Chỉ xác nhận nếu chính bạn vừa gửi mã.') if self.pending else 'Chưa có tài khoản chờ xác nhận.')
            self.confirm_button.configure(state='normal' if self.pending else 'disabled')
            state = self.store.read('worker-status')
            cfg = self.store.settings()
            live = time.time() - state.get('at', 0) < 30
            self.connection.set(('Telegram đang bật. ' if cfg['enabled'] else 'Telegram đang tắt. ')
                                + (str(state.get('message', 'Đang kết nối.')) if live else 'Chưa có worker kết nối.'))
        except (ValueError, OSError):
            self.connection.set('Chưa đọc được trạng thái Telegram; dữ liệu desktop vẫn giữ nguyên.')
        self.timer = self.window.after(1000, self.refresh)

    def close(self):
        self.closed = True
        self.token.set('')
        if self.timer:
            self.window.after_cancel(self.timer)
        self.window.destroy()


class DesktopBridge:
    def __init__(self, core, store, project, instance_id, *, get_thread, select_thread, launch_project):
        self.core, self.store = core, store
        self.project = canonical_project(project)
        self.instance_id = instance_id
        self.get_thread, self.select_thread, self.launch_project = get_thread, select_thread, launch_project
        self.view_name = 'view-' + hashlib.sha256(self.project.encode()).hexdigest()[:24]
        self._thread = object()
        self.selection = secrets.token_hex(16)
        self._published_key = None
        self._published_at = -1e9
        self._done_jobs = {}
        from traodoi_launch_dispatch import DesktopLaunchWorkflow
        self.launch=DesktopLaunchWorkflow(core)

    def publish(self, now=None):
        thread = self.get_thread()
        if thread != self._thread:
            self._thread = thread
            self.selection = secrets.token_hex(16)
        view = dict(project=self.project, instance_id=self.instance_id, pid=os.getpid(),
                    at=time.time() if now is None else now, thread=thread, selection=self.selection)
        self.store.write(self.view_name, view)
        return view

    def _validate(self, job, now):
        cfg = self.store.settings()
        if not cfg['enabled'] or self.project not in cfg['projects']:
            raise ValueError('Telegram đã tắt hoặc dự án chưa được cho phép.')
        for field, setting in (('bot_id', 'bot_id'), ('user_id', 'owner_user_id'), ('chat_id', 'chat_id')):
            if type(job.get(field)) is not int or job[field] != cfg[setting]:
                raise ValueError('Tài khoản Telegram đã thay đổi; lệnh cũ bị từ chối.')
        if job.get('instance_id') != self.instance_id or job.get('selection') != self.selection:
            raise ValueError('Cửa sổ/công việc đã đổi; hãy chọn lại trên Telegram. Bản nháp vẫn được giữ.')
        at = job.get('created_at')
        if type(at) not in (float, int) or not math.isfinite(at) or not 0 <= now - at <= 600:
            raise ValueError('Lệnh đã hết hạn; hãy xem lại và xác nhận mới.')
        if not isinstance(job.get('payload'), dict):
            raise ValueError('Nội dung lệnh không hợp lệ.')

    def _apply(self, job):
        op, payload = job['op'], job['payload']
        thread = self.get_thread()
        if op == 'owner':
            req = payload.get('request')
            if (not isinstance(req, dict) or req.get('project') != self.project
                    or (req.get('action') != 'new' and req.get('thread') != thread)):
                raise ValueError('Lệnh không thuộc dự án/công việc đang chọn.')
            if req.get('payload',{}).get('launch_mode','current')!='current':
                if req['payload'].get('launch_source')!='telegram':
                    raise ValueError('Yêu cầu mở phiên không thuộc bản xem trước Telegram.')
                answer=self.launch.start(req,confirmation=payload.get('confirmation'))
            else:
                answer = OwnerActions(self.core).execute(req, confirmation=payload.get('confirmation'))
            if answer['status'] == 'saved' and req['action'] in ('new', 'reopen'):
                if req.get('payload',{}).get('launch_mode','current')!='current':
                    self._select_launch_receipt(req)
                else:
                    self.select_thread(req['thread'])
                    self.publish()
            return answer
        if op in ('launch_cancel','launch_retry','launch_publish_retry'):
            return self._launch_control(job)
        if op == 'select':
            thread = payload.get('thread')
            OwnerActions(self.core)._state(self.project, thread)
            self.select_thread(thread)
            self.publish()
        elif op == 'suffix_save':
            if payload.get('kind') not in ('discussion', 'decision') or not isinstance(payload.get('expected'), str):
                raise ValueError('Cấu hình hậu tố không hợp lệ.')
            save_setting(self.core.BUS, payload['kind'], payload.get('value'),
                         expected=payload['expected'], default=self.core.DISCUSSION_REQUIREMENTS)
        elif op == 'open_project':
            project = canonical_project(payload['path'])
            cfg = self.store.settings()
            # Caller holds "mirror" then "settings"; no nested save_settings lock.
            from traodoi_bridge import write_mapping_atomic
            if project not in cfg['projects']:
                if cfg['enabled']:
                    from traodoi_telegram import seed_mirror
                    seed_mirror(self.core, self.store, [project], cfg)
                cfg['projects'].append(project)
                write_mapping_atomic(self.store._path('settings'), cfg)
            self.launch_project(project)
        else:
            raise ValueError('Thao tác Telegram không được hỗ trợ.')
        return dict(status='saved', message='Đã áp dụng trên máy tính.', thread=thread)

    @staticmethod
    def _launch_job(job):
        req=job.get('payload',{}).get('request',{})
        return (job.get('op')=='owner' and req.get('action')=='new'
                and req.get('payload',{}).get('launch_mode','current')!='current')

    def _launch_control(self,job):
        payload=job['payload']
        target=payload.get('target_job')
        if not isinstance(target,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',target):
            raise ValueError('Định danh yêu cầu mở phiên không hợp lệ.')
        original=self.store.read('job-'+target)
        req=payload.get('request')
        if (not self._launch_job(original) or original.get('id')!=target
                or original.get('payload',{}).get('request')!=req
                or req.get('project')!=self.project or req.get('fingerprint')!=OwnerActions._fingerprint(req)
                or req.get('payload',{}).get('launch_source')!='telegram'
                or any(original.get(key)!=job.get(key) for key in ('project','bot_id','user_id','chat_id'))):
            raise ValueError('Lệnh không thuộc yêu cầu Desktop đã xác nhận.')
        ident=original['id']
        old=self.store.read('result-'+ident)
        receipt=self.launch.owner._receipt(req)
        if receipt:
            answer=receipt
        elif job['op']=='launch_cancel':
            if self.launch.manager.request_file(self.project,req['action_id']).exists():
                answer=self.launch.cancel(req)
                if answer['status'] not in ('cancelled','saved'):
                    raise ValueError(answer['message'])
            else:
                answer=dict(status='cancelled',message='Đã hủy trước khi mở phiên; giữ bản nháp.',thread=req['thread'])
        elif job['op']=='launch_retry':
            answer=self.launch.retry(req,payload.get('agent'),confirmation=payload.get('confirmation'))
            if answer['status'] in ('rejected','needs_confirmation'):
                raise ValueError(answer['message'])
        else:
            answer=self.launch.retry_publication(req,confirmation=payload.get('confirmation'))
        if answer['status']=='saved':
            answer={**answer,'launch_active':False,'can_retry_publication':False}
            self._select_launch_receipt(req)
        self.store.write('result-'+ident,{**old,'id':ident,'project':self.project,**answer})
        return dict(status='control_applied',message='Đã cập nhật trạng thái yêu cầu mở phiên.',thread=req['thread'])

    def _select_launch_receipt(self,req,*,now=None):
        from traodoi_bridge import _project_state_transaction, _read_app
        with _project_state_transaction(self.launch.paths,self.project):
            app=_read_app(self.launch.paths,self.project)
            record=self.launch.manager.read(self.project,req['action_id'])
            if (app.get('channel')==req['thread'] and record.get('status')=='published'
                    and app.get('binding_revision')==record.get('published_binding_revision')):
                self.select_thread(req['thread'])
                self.publish(now=now)

    def _resume_launch(self,job,old,now):
        req=job['payload']['request']
        result=dict(old)
        if (req.get('project')!=self.project or req.get('fingerprint')!=OwnerActions._fingerprint(req)
                or req.get('payload',{}).get('launch_source')!='telegram'):
            self.store.write('result-'+job['id'],{**result,'status':'rejected','launch_active':True,
                'message':'Bản xem trước/dự án mở phiên đã đổi; chưa áp dụng hoặc đọc kết quả dự án khác.'})
            return
        try:
            with self.store._locked('settings'):
                # A saved event is evidence only; observing it performs no new action.
                receipt=self.launch.owner._receipt(req)
                if receipt:
                    answer={**receipt,'launch_active':False,'can_retry_publication':False}
                else:
                    self._validate(job,now)
                    if not self.launch.manager.request_file(self.project,req['action_id']).exists():
                        answer=dict(status='uncertain',message='Lượt trước bị ngắt trước biên nhận chuẩn bị; không tự mở/gửi lại.')
                    else:
                        answer=self.launch.poll(req)
                result.update(answer)
                if answer['status']=='saved':
                    self._select_launch_receipt(req,now=now)
        except ValueError as error:
            receipt=self.launch.owner._receipt(req)
            if receipt:
                result.update(receipt,launch_active=False,can_retry_publication=False)
                self._select_launch_receipt(req,now=now)
            else:
                if self.launch.manager.request_file(self.project,req['action_id']).exists():
                    self.launch.cancel(req)
                result.update(status='rejected',message=str(error))
        except (OSError,KeyError,TypeError,SystemExit):
            result.update(status='uncertain',message='Chưa đối chiếu được mở phiên; không tự gửi lại, giữ bản nháp.')
        self.store.write('result-'+job['id'],result)

    def process_jobs(self, now=None):
        explicit_now = now is not None
        now = time.time() if now is None else now
        pub_key = (self.project, self.get_thread())
        now_mono = time.monotonic()
        if explicit_now or pub_key != self._published_key or (now_mono - self._published_at) >= 3.0:
            self.publish(now=now)
            self._published_key = pub_key
            self._published_at = now_mono
        job_entries = self.store.record_entries('job-')
        result_entries = self.store.record_entries('result-')
        for cached_name in list(self._done_jobs):
            if cached_name not in job_entries:
                del self._done_jobs[cached_name]
        active_jobs = []
        for name, job_stamp in job_entries.items():
            ident = name[4:] if name.startswith('job-') else ''
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', ident):
                continue
            result_name = 'result-' + ident
            res_stamp = result_entries.get(result_name)
            cached = self._done_jobs.get(name)
            if cached is not None and cached == (job_stamp, res_stamp):
                continue
            job = self.store.read(name)
            if not job:
                continue
            if job.get('project') != self.project:
                self._done_jobs[name] = (job_stamp, res_stamp)
                continue
            if job.get('id') != ident:
                continue
            active_jobs.append((name, ident, job_stamp, result_name, res_stamp, job))
        jobs = sorted(
            active_jobs,
            key=lambda row: (row[5].get('op') != 'launch_cancel', row[5].get('order', 0), row[5].get('created_at', 0), row[0]),
        )
        for name, ident, job_stamp, result_name, res_stamp, job in jobs:
            with self.store._locked('dispatch-' + ident):
                old = self.store.read(result_name)
                if old:
                    if self._launch_job(job) and old.get('status') in ('applying','preparing','failed','uncertain','ready'):
                        self._resume_launch(job,old,now)
                    elif old.get('status') == 'applying':
                        self.store.write(result_name, {**old, 'status': 'uncertain',
                            'message': 'Lượt trước bị ngắt; cần đối chiếu, không tự gửi lại.'})
                    else:
                        # Terminal result already settled on disk before this pass: safe to cache by stamps.
                        if res_stamp is not None:
                            self._done_jobs[name] = (job_stamp, res_stamp)
                    continue
                result = dict(id=ident, project=self.project, thread=self.get_thread())
                started = False
                try:
                    # Serialize revocation with execution; old queued IDs cannot outlive a revocation.
                    # A job that may allow a project also takes "mirror" first (SPEC V6.5 D lock order).
                    with (self.store._locked('mirror') if job.get('op') == 'open_project' else nullcontext()), \
                            self.store._locked('settings'):
                        self._validate(job, now)
                        self.store.write(result_name, {**result, 'status': 'applying', 'message': 'Đang áp dụng.'})
                        started = True
                        result.update(self._apply(job))
                except ValueError as exc:
                    result.update(status='rejected', message=str(exc))
                except (OSError, KeyError, TypeError, SystemExit):
                    result.update(status='uncertain' if started else 'rejected',
                                  message='Không xác nhận được kết quả; giữ bản nháp và đối chiếu trước khi gửi lại.')
                self.store.write(result_name, result)

    def close(self):
        with self.store._locked(self.view_name):
            if self.store.read(self.view_name).get('instance_id') == self.instance_id:
                self.store._path(self.view_name).unlink(missing_ok=True)
