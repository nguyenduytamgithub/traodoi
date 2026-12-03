"""Read-only Discussion submissions, bound to one independently read packet."""
import json
from pathlib import Path

from traodoi_agents import report_kind_for, thread_participants
from traodoi_audit import _digest,audit_state,audit_task,package_digest
from traodoi_bridge import InvalidStateError,canonical_project,read_mapping
from traodoi_review_contract import verify_artifact


def _files(core,thread,task,operation,choice,*,project=None,blind_id=None):
    key=_digest([thread,task['task_key'],operation,choice])
    if blind_id and operation=='findings':
        from traodoi_blind import sealed_draft_file
        body=sealed_draft_file(core.BUS,blind_id,task['agent'],f'audit-disc-{choice}',session=task.get('session_id'))
        return str(body),str(body)+'.json',str(body)+'.candidate.json'
    if task.get('agent')=='antigravity':
        if not project:
            raise InvalidStateError('Thiếu dự án hợp lệ cho thư mục bài nộp audit Antigravity.')
        body=core._antigravity_draft_dir(project)/('audit-'+key+'.txt')
    else:
        body=Path(core.BUS).absolute()/'audit_replies'/(key+'.txt')
    return str(body),str(body)+'.json',str(body)+'.candidate.json'


def emit(core,args,task,*,package=None,blind_id=None):
    if args.agent!='antigravity':
        print(core._audit_powershell_guidance(),end='')
    else:
        core._ensure_antigravity_draft_dir(args.project)
    fallback=[]
    options=(('findings',value,'TRAODOI_AUDIT_FINDINGS_'+value.upper())
        for value in ('clean','issues','needs_user')) if task['role']=='first' else (
        ('proposal','proposal','TRAODOI_AUDIT_PROPOSAL'),
        ('confirm','accepted','TRAODOI_AUDIT_CONFIRM_ACCEPTED'),
        ('confirm','disputed','TRAODOI_AUDIT_CONFIRM_DISPUTED'),
        ('confirm','needs_user','TRAODOI_AUDIT_CONFIRM_NEEDS_USER'))
    for operation,choice,prefix in options:
        body,submission,candidate=_files(core,args.thread,task,operation,choice,project=args.project,blind_id=blind_id)
        print(prefix+'_FILE='+body)
        print(prefix+'_CHECK_FILE='+body)
        print(prefix+'_SUBMISSION_FILE='+submission)
        if operation=='proposal':print(prefix+'_CANDIDATE_FILE='+candidate)
        words=[*core._agent_command_prefix(args,args.agent),'--home',core.BUS,'audit-discussion',args.thread,
            '--as',args.agent,'--project',args.project,'--session',task['session_id'],
            '--task-key',task['task_key'],'--operation',operation,'--choice',choice,
            '--file',body,'--submission-file',submission]
        if operation=='proposal':words+=['--candidate-file',candidate]
        for check,label in ((False,'_COMMAND'),(True,'_CHECK_COMMAND')):
            argv = [*words, *(['--check'] if check else [])]
            if args.agent=='antigravity':
                print(prefix+label+'='+core._agent_command(argv,args.agent))
            else:
                native = core._powershell_command(argv)
                line = prefix+label+'='+core._shell_command(argv)
                if native:
                    print(prefix+label.replace('_COMMAND','_POWERSHELL_COMMAND')+'='+native)
                    fallback.append(line)
                else:
                    print(line)
    # Keep file paths and the primary transport ahead of a potentially truncated package.
    if package:package()
    for line in fallback:print(line)
    print('Thảo luận chỉ đọc: ghi KẾT QUẢ, BẰNG CHỨNG, CÒN VƯỚNG có nội dung; '
          'SUBMISSION_FILE là JSON {"attach": [đường dẫn log/tệp bằng chứng]}. '
          'Dùng nguyên cặp lệnh CHECK rồi lệnh nộp của transport đã chọn. CHECK_COMMAND chỉ kiểm đầu vào, không lưu; '
          'nếu chỉ lỗi nội dung/định dạng tệp và nhiệm vụ/bản đã khóa còn đúng, '
          'được sửa tệp và chạy lại CHECK_COMMAND của đúng đợt này; việc kiểm lại không phải nộp báo cáo lần nữa. '
          'Không đổi lệnh/snapshot/decision/cycle/round/artifact. Sau CHECK đạt, COMMAND nộp chỉ một lần; '
          'lỗi/thiếu SAVED của COMMAND thì không tự gửi lại. '
          'Đề xuất dùng CANDIDATE_FILE JSON gồm request gốc, spec và artifacts đầy đủ; không sửa sản phẩm. '
          'Sau đề xuất phải đọc lại gói so sánh mới trước xác nhận. Xác nhận chỉ ứng viên đúng digest, '
          'không biến thành CHỐT, review PASS hay quyền thực thi.')


def submit(core,args):
    events=core._read_events(args.thread)
    state=core.fold(events)
    audit=audit_state(events,'discussion')
    task=audit_task(audit,args.agent,args.session)
    expected_role='first' if args.operation=='findings' else 'compare'
    choices={'findings':('clean','issues','needs_user'),'proposal':('proposal',),
        'confirm':('accepted','disputed','needs_user')}
    if (audit and audit['phase']=='comparing' and args.operation in ('proposal','confirm')
            and task and task['role']=='compare' and task['task_key']!=args.task_key
            and args.choice in choices.get(args.operation,())
            and canonical_project(args.project)==canonical_project(state['project'])):
        raise SystemExit(
            f"STALE_EXCHANGE_REVISION: Lượt đối chiếu đã sang revision {audit.get('exchange_revision')} "
            'hoặc ứng viên đã đổi; không chạy lại lệnh cũ, hãy chạy audit-read / chờ wake cho lượt mới.')
    if (not task or task['role']!=expected_role or task['task_key']!=args.task_key
            or args.choice not in choices.get(args.operation,())
            or canonical_project(args.project)!=canonical_project(state['project'])):
        raise SystemExit('Lượt/phiên/ứng viên Thảo luận đã đổi hoặc không thuộc thao tác này.')
    receipt=read_mapping(core._audit_read_file(args.thread,task))
    if not core._audit_read_receipt_matches(receipt,core._audit_read_identity(args.thread,task)):
        raise SystemExit('Chưa có biên nhận đọc đúng gói riêng hiện tại; không nhận báo cáo/xác nhận thay thế.')
    imported=[]
    try:
        body=Path(args.file).read_text(encoding='utf-8-sig').strip()
        core._validate_sections(body,('KẾT QUẢ','BẰNG CHỨNG','CÒN VƯỚNG'),'Thảo luận độc lập')
        submission=json.loads(Path(args.submission_file).read_text(encoding='utf-8-sig'))
        if (not isinstance(submission,dict) or set(submission)!={'attach'}
                or not isinstance(submission['attach'],list)
                or any(not isinstance(path,str) for path in submission['attach'])):
            raise ValueError('Discussion submission only accepts attach paths')
        common={key:task[key] for key in ('origin','audit_round','attempt_id','cycle','input_digest','session_id')}
        if 'exchange_revision' in task:
            # SPEC V6.5 H: answers and proposals are bound to the exchange they were read for.
            common['exchange_revision']=task['exchange_revision']
        event=dict(common,at=core._now(),text=body)
        if args.choice in ('clean','accepted'):
            package=audit['package'] if args.operation=='findings' else audit['candidate']
            for artifact in package['artifacts'].values():verify_artifact(artifact)
        if args.operation=='findings':
            event.update(kind=report_kind_for(thread_participants(events), audit=True),
                **{'from':args.agent},report_type='discussion',verdict=args.choice,
                status='needs_user' if args.choice=='needs_user' else 'done')
        elif args.operation=='proposal':
            if not args.candidate_file:raise ValueError('Candidate file is required')
            package=json.loads(Path(args.candidate_file).read_text(encoding='utf-8-sig'))
            candidate=package_digest(package)
            if package['request']!=audit['request'] or candidate==audit['candidate_digest']:
                raise ValueError('Keep original request; unchanged candidate needs confirmation, not another proposal')
            for artifact in package['artifacts'].values():verify_artifact(artifact)
            event.update(kind='audit_candidate',**{'from':'app'},proposed_by=args.agent,
                package=package,candidate_digest=candidate)
        else:
            event.update(kind='audit_confirm',**{'from':args.agent},status=args.choice,
                candidate_digest=audit['candidate_digest'])
        from types import SimpleNamespace
        attachments=core._attachment_fields(SimpleNamespace(attach=submission['attach'],attachments=None),
            check_only=args.check_only)
        if not args.check_only:imported=attachments.get('attachments',[])
        event.update(attachments)
        identity=dict(thread=args.thread,sender=args.agent,operation=args.operation,choice=args.choice,
            task_key=task['task_key'],origin=task['origin'],audit_round=task['audit_round'],
            attempt_id=task['attempt_id'],session_id=args.session,input_digest=task['input_digest'])
        if args.check_only:
            print('TRAODOI_AUDIT_CHECKED='+json.dumps(dict(identity,ready=True,saved=False),ensure_ascii=False))
            return 0
        blind_round=None
        if args.operation=='findings' and audit.get('blind_mode')=='peer_blind':
            from traodoi_blind import blind_state as _blind_state, reveal_batch, seal_submission
            binfo=_blind_state(events)
            for cand in reversed(binfo.get('history') or ()):
                if (isinstance(cand, dict) and cand.get('phase')=='collecting'
                        and cand.get('scope')=='discussion'
                        and cand.get('attempt_id')==task['attempt_id']
                        and args.agent in (cand.get('expected_agents') or ())):
                    blind_round=cand
                    break
        if blind_round is not None:
            commit_ev, all_committed_now = seal_submission(
                core.BUS, core._thread_path(args.thread), events, blind_round, args.agent, event,
                append_fn=core._append, at=event['at'],
            )
            print(
                f"TRAODOI_BLIND_COMMITTED thread={args.thread} blind_id={blind_round['blind_id']} "
                f"from={args.agent} payload_sha256={commit_ev['payload_sha256']}"
            )
            if all_committed_now:
                fresh_events = core._read_events(args.thread)
                fresh_round = next(
                    (it for it in reversed(_blind_state(fresh_events).get('history') or ())
                     if it.get('blind_id') == blind_round['blind_id']),
                    None,
                )
                if fresh_round is not None:
                    rev_ev, _ = reveal_batch(
                        core.BUS, core._thread_path(args.thread), fresh_events, fresh_round,
                        trigger='all_committed', append_batch_fn=core._append_batch,
                        read_events_fn=lambda: core._read_events(args.thread), at=event['at'],
                    )
                    print(
                        f"TRAODOI_BLIND_REVEALED thread={args.thread} blind_id={blind_round['blind_id']} "
                        f"trigger=all_committed agents={','.join(rev_ev.get('revealed_agents') or ())}"
                    )
            imported=[]
            print('TRAODOI_AUDIT_SAVED='+json.dumps(dict(identity,blind_id=blind_round['blind_id'],sealed=True),ensure_ascii=False))
            return 0
        core._append(core._thread_path(args.thread),event)
        imported=[]
        print('TRAODOI_AUDIT_SAVED='+json.dumps(identity,ensure_ascii=False))
        return 0
    except (OSError,ValueError,InvalidStateError) as error:
        from traodoi_attachments import resolve_attachment
        for record in imported:resolve_attachment(core.BUS,record).unlink(missing_ok=True)
        raise SystemExit('Không lưu thao tác Thảo luận: '+type(error).__name__) from error
