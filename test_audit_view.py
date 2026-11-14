"""Real Tk controls with isolated storage; no actual Desktop auditor is sent."""
import unittest
from unittest.mock import patch
import test_launch_view as fixtures
import traodoi as core


class AuditViewTests(unittest.TestCase):
    setUp=fixtures.LaunchViewTests.setUp
    open_window=fixtures.LaunchViewTests.open_window

    @staticmethod
    def widgets(root):
        for child in root.winfo_children():
            yield child
            yield from AuditViewTests.widgets(child)

    def controls(self,root,mode):
        widgets=list(self.widgets(root))
        next(w for w in widgets if w.winfo_class()=='Radiobutton' and w.cget('text')==mode).invoke()
        root.update_idletasks()
        widgets=list(self.widgets(root))
        editor=next(w for w in widgets if w.winfo_class()=='Text' and w.winfo_ismapped() and w.cget('state')=='normal')
        selector=next(w for w in widgets if w.winfo_name()==('review' if mode=='CHỐT' else 'discussion')+'_audit_level')
        button=next(w for w in widgets if w.winfo_class()=='Button' and w.cget('text')==('CHỐT' if mode=='CHỐT' else 'THẢO LUẬN'))
        return editor,selector,button

    def test_deep_discussion_freezes_owner_choice_and_resets_default_after_saved(self):
        def act(root,_):
            editor,selector,button=self.controls(root,'Thảo luận')
            self.assertTrue(selector.get().startswith('1'))
            selector.set('2 · Hai đợt');editor.insert('1.0','Rà độc lập đúng yêu cầu');button.invoke()
            event=core.fold(core._read_events('long-read'))['messages'][-1]
            self.assertEqual((2,'user'),(event['audit_level'],event['from']))
            self.assertTrue(event['owner_action_id'])
            self.assertTrue(selector.get().startswith('1'))
            return {'checked':True}
        with patch('tkinter.messagebox.askyesno',return_value=True):self.assertTrue(self.open_window(act,900)['checked'])

    def test_declined_deep_preview_preserves_draft_and_does_not_start_scope(self):
        def act(root,_):
            editor,selector,button=self.controls(root,'Thảo luận')
            selector.set('N · Đến khi đạt');editor.insert('1.0','Chưa gửi');before=core._read_events('long-read')
            button.invoke()
            self.assertEqual('Chưa gửi',editor.get('1.0','end-1c'))
            self.assertEqual(before,core._read_events('long-read'))
            return {'checked':True}
        with patch('tkinter.messagebox.askyesno',return_value=False):self.assertTrue(self.open_window(act,900)['checked'])

    def test_deep_review_uses_owner_action_and_evidence_contract(self):
        def act(root,_):
            editor,selector,button=self.controls(root,'CHỐT')
            selector.set('N · Đến khi đạt');editor.insert('1.0','Kiểm đúng bản đã cài');button.invoke()
            event=core.fold(core._read_events('long-read'))['messages'][-1]
            self.assertEqual(('N','decision','evidence_v1'),(event['audit_level'],event['kind'],event['review_contract']))
            self.assertTrue(event['owner_action_id'])
            return {'checked':True}
        with patch('tkinter.messagebox.askyesno',return_value=True):self.assertTrue(self.open_window(act,900)['checked'])

    def test_large_audit_confirmation_is_compact_and_keeps_original_payload(self):
        body='Nội dung có dấu cần đọc trong ô soạn.\n'*2000
        for mode in ('Thảo luận','CHỐT'):
            with self.subTest(mode=mode):
                def act(root,_):
                    editor,selector,button=self.controls(root,mode)
                    selector.set('N · Đến khi đạt');editor.insert('1.0',body)
                    before=core._read_events('long-read')
                    with patch('tkinter.messagebox.askyesno',return_value=False) as declined:
                        button.invoke()
                    kept=editor.get('1.0','end-1c')
                    unchanged=core._read_events('long-read')==before
                    with patch('tkinter.messagebox.askyesno',return_value=True) as accepted:
                        button.invoke()
                    messages=core.fold(core._read_events('long-read'))['messages']
                    old_messages=core.fold(before)['messages']
                    return dict(previews=[declined.call_args,accepted.call_args],kept=kept,
                                unchanged=unchanged,event=messages[-1],added=len(messages)-len(old_messages),
                                cleared=editor.get('1.0','end-1c'),calls=(declined.call_count,accepted.call_count))
                result=self.open_window(act,900)
                # CHỐT #327: the owner's "Bấm ngay" choice and its risk are a fixed line the confirmation must
                # keep; the rest stays compact, without the full request text.
                from traodoi_audit_ui import FORCE_START_TEXT
                line='\nBấm ngay: BẬT — '+FORCE_START_TEXT
                for preview in result['previews']:
                    self.assertIn(line,preview.args[1])
                    self.assertLessEqual(len(preview.args[1].replace(line,'')),300,'The confirmation must fit without the full request text')
                    self.assertEqual('no',preview.kwargs['default'])
                self.assertEqual(body,result['kept']);self.assertTrue(result['unchanged'])
                self.assertIn(body,result['event']['text']);self.assertEqual(1,result['added'])
                self.assertEqual('',result['cleared']);self.assertEqual((1,1),result['calls'])

    def test_failed_audit_confirmation_keeps_large_draft_without_saving(self):
        body='Nháp có dấu phải còn nguyên sau lỗi.\n'*2000
        for mode in ('Thảo luận','CHỐT'):
            with self.subTest(mode=mode):
                def act(root,_):
                    editor,selector,button=self.controls(root,mode)
                    selector.set('N · Đến khi đạt');editor.insert('1.0',body)
                    before=core._read_events('long-read')
                    with patch('tkinter.messagebox.askyesno',return_value=True), \
                            patch('traodoi_owner.OwnerActions.execute',return_value=dict(status='rejected',message='Fixture save error')) as execute:
                        button.invoke()
                    return dict(kept=editor.get('1.0','end-1c'),unchanged=core._read_events('long-read')==before,
                                calls=execute.call_count,request=execute.call_args.args[0])
                result=self.open_window(act,900)
                self.assertEqual(body,result['kept']);self.assertTrue(result['unchanged'])
                self.assertEqual(1,result['calls']);self.assertIn(body,result['request']['payload']['text'])

    def test_progress_Stop_button_is_bound_to_the_displayed_scope(self):
        from traodoi_owner import OwnerActions
        from traodoi_audit import audit_state
        owner=OwnerActions(core)
        owner.execute(owner.prepare(self.project,'long-read','discussion',body='Original scope',audit_level=2))
        def act(root,_):
            button=next(w for w in self.widgets(root) if w.winfo_class()=='Button' and w.cget('text')=='Dừng rà Thảo luận')
            self.assertEqual('normal',button.cget('state'))
            owner.execute(owner.prepare(self.project,'long-read','discussion',body='Replacement scope',audit_level=3))
            button.invoke()
            current=audit_state(core._read_events('long-read'),'discussion')
            self.assertFalse(current['audit_stopped']);self.assertIn('Replacement scope',current['request'])
            return {'checked':True}
        self.assertTrue(self.open_window(act,900)['checked'])

    def seed_discussion(self,level='N',accepted=True):
        from traodoi_owner import OwnerActions
        from traodoi_audit import audit_state,package_digest
        owner=OwnerActions(core)
        if accepted:
            owner.execute(owner.prepare(self.project,'long-read','discussion',body='Keep original requirement',audit_level=level))
        else:
            # "exhausted" exists only in the 4.0.1 one-shot fold (SPEC V6.5 H): legacy owner event.
            core._append(core._thread_path('long-read'),dict(kind='message',**{'from':'user'},owner_intent='discussion',
                text='[THẢO LUẬN]\nKeep original requirement',owner_action_id='legacy-long-read',audit_level=level))
        for number in (1,2):
            state=audit_state(core._read_events('long-read'),'discussion')
            package=dict(request=state['request'],spec='Candidate SPEC',artifacts={})
            identity=dict(origin=state['origin'],audit_round=number,attempt_id='native-fixture-'+str(number),cycle=1)
            core._append(core._thread_path('long-read'),dict(kind='audit_round',**{'from':'app'},**identity,
                package=package,input_digest=package_digest(package),contexts={agent:dict(session_id=agent+str(number),
                    bootstrap_sha256='a'*64,native_transcript_sha256='b'*64) for agent in ('claude','codex')}))
            for agent in ('claude','codex'):
                core._append(core._thread_path('long-read'),dict(kind='audit_report',**{'from':agent},**identity,
                    session_id=agent+str(number),input_digest=package_digest(package),verdict='clean' if accepted else 'issues',text='Fixture independent finding'))
            exchange=audit_state(core._read_events('long-read'),'discussion').get('policy')=='exchange_v1'
            for agent in ('claude','codex'):
                core._append(core._thread_path('long-read'),dict(kind='audit_confirm',**{'from':agent},**identity,
                    **({'exchange_revision':audit_state(core._read_events('long-read'),'discussion')['exchange_revision']} if exchange else {}),
                    session_id=agent+str(number),candidate_digest=package_digest(package),status='accepted' if accepted else 'disputed',text='Fixture confirmation'))
        return audit_state(core._read_events('long-read'),'discussion')

    def test_final_candidate_opens_only_an_unsent_decision_draft(self):
        self.assertEqual('complete',self.seed_discussion()['phase'])
        def act(root,_):
            next(w for w in self.widgets(root) if w.winfo_class()=='Button' and w.cget('text')=='Xem đề xuất cuối').invoke()
            next(w for w in self.widgets(root) if w.winfo_class()=='Button' and w.cget('text')=='Dùng làm nháp CHỐT').invoke()
            editor,_,_=self.controls(root,'CHỐT')
            self.assertIn('Candidate SPEC',editor.get('1.0','end-1c'))
            self.assertFalse(any(event['kind']=='decision' for event in core._read_events('long-read')))
            return {'checked':True}
        self.assertTrue(self.open_window(act,900)['checked'])

    def test_exhausted_candidate_is_visible_as_incomplete_and_never_auto_decides(self):
        self.assertEqual('exhausted',self.seed_discussion(2,False)['phase'])
        def act(root,_):
            next(w for w in self.widgets(root) if w.winfo_class()=='Button' and w.cget('text')=='Xem đề xuất cuối').invoke()
            next(w for w in self.widgets(root) if w.winfo_class()=='Button' and w.cget('text')=='Dùng làm nháp CHỐT').invoke()
            editor,_,_=self.controls(root,'CHỐT')
            self.assertIn('CHƯA ĐẠT',editor.get('1.0','end-1c'))
            self.assertIn('Candidate SPEC',editor.get('1.0','end-1c'))
            self.assertFalse(any(event['kind']=='decision' for event in core._read_events('long-read')))
            return {'checked':True}
        self.assertTrue(self.open_window(act,900)['checked'])

    def test_stale_candidate_popup_cannot_replace_the_draft_after_new_scope(self):
        from traodoi_owner import OwnerActions
        self.seed_discussion(2,False)
        def act(root,_):
            next(w for w in self.widgets(root) if w.winfo_class()=='Button' and w.cget('text')=='Xem đề xuất cuối').invoke()
            owner=OwnerActions(core);owner.execute(owner.prepare(self.project,'long-read','discussion',body='Replacement',audit_level=2))
            next(w for w in self.widgets(root) if w.winfo_class()=='Button' and w.cget('text')=='Dùng làm nháp CHỐT').invoke()
            rejected.assert_called_once()
            self.assertFalse(any(event['kind']=='decision' for event in core._read_events('long-read')))
            return {'checked':True}
        with patch('tkinter.messagebox.showerror') as rejected:
            self.assertTrue(self.open_window(act,900)['checked'])

    def test_compact_view_keeps_send_and_editor_visible_when_two_audit_rows_appear(self):
        import time
        from traodoi_owner import OwnerActions
        def act(root,reading):
            owner=OwnerActions(core)
            req=owner.prepare(self.project,'long-read','decision',body='Keep execution',assignee='Codex',audit_level=3)
            owner.execute(req,confirmation=req['confirmation'])
            self.seed_discussion(2,False)
            deadline=time.monotonic()+1.3
            while time.monotonic()<deadline:root.update();time.sleep(.01)
            widgets=list(self.widgets(root))
            editors=[w for w in widgets if w.winfo_class()=='Text' and w.winfo_ismapped() and w.cget('state')=='normal']
            self.assertTrue(editors,[(str(w),w.cget('state'),w.winfo_ismapped(),w.winfo_height(),w.master.winfo_height())
                for w in widgets if w.winfo_class()=='Text'])
            editor=editors[0]
            send=next(w for w in widgets if w.winfo_class()=='Button' and w.cget('text')=='GỬI')
            for widget in (editor,send):
                self.assertGreaterEqual(widget.winfo_height(),20)
                self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),root.winfo_rooty()+root.winfo_height())
            self.assertGreaterEqual(reading.winfo_height(),50)
            return {'checked':True}
        with patch('tkinter.Misc.winfo_screenwidth',return_value=911),patch('tkinter.Misc.winfo_screenheight',return_value=512):
            self.assertTrue(self.open_window(act,900)['checked'])
