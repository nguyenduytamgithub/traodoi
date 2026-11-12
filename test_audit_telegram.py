"""Telegram owner callbacks against isolated files; no external sends."""
import unittest
import test_telegram_actions as fixtures
import traodoi as core


class AuditTelegramTests(fixtures.ControllerFixture):
    def seed_exhausted(self):
        from traodoi_audit import audit_state,package_digest
        self.select()
        # "exhausted" exists only in the 4.0.1 one-shot fold: seed a legacy owner event without
        # discussion_policy (SPEC V6.5 H keeps legacy scopes unchanged; exchange_v1 never exhausts).
        core._append(core._thread_path('test'),dict(kind='message',**{'from':'user'},owner_intent='discussion',
            text='[THẢO LUẬN]\nOriginal finite scope',owner_action_id='legacy-finite-scope',audit_level=2))
        for number in (1,2):
            state=audit_state(core._read_events('test'),'discussion')
            package=dict(request=state['request'],spec='Finite candidate SPEC',artifacts={})
            identity=dict(origin=state['origin'],audit_round=number,attempt_id='fixture-'+str(number),cycle=1)
            core._append(core._thread_path('test'),dict(kind='audit_round',**{'from':'app'},**identity,
                package=package,input_digest=package_digest(package),contexts={agent:dict(session_id=agent+str(number),
                    bootstrap_sha256='a'*64,native_transcript_sha256='b'*64) for agent in ('claude','codex')}))
            for agent in ('claude','codex'):
                core._append(core._thread_path('test'),dict(kind='audit_report',**{'from':agent},**identity,
                    session_id=agent+str(number),input_digest=package_digest(package),verdict='issues',text='Unresolved issue '+str(number)))
            for agent in ('claude','codex'):
                core._append(core._thread_path('test'),dict(kind='audit_confirm',**{'from':agent},**identity,
                    session_id=agent+str(number),candidate_digest=package_digest(package),status='disputed',text='Still disputed'))

    def test_discussion_level_is_repreviewed_and_old_confirmation_cannot_send(self):
        self.select();self.button('Thảo luận');self.text('Yêu cầu độc lập');self.button('Xem trước')
        buttons=[(record['order'],button) for _,record in self.store.records('out-')
            for row in record['parameters'].get('reply_markup',{}).get('inline_keyboard',[]) for button in row if button['text']=='Xác nhận']
        old_token=max(buttons,key=lambda item:item[0])[1]['callback_data']
        self.button('Đổi mức rà')
        self.button('2 · Hai đợt')
        self.index+=1
        self.controller.handle_update(dict(update_id=self.index,callback_query=dict(id=str(self.index),
            **{'from':dict(id=9,is_bot=False)},message=dict(chat=dict(id=9,type='private')),data=old_token)),now=100)
        self.assertEqual([],self.jobs())
        self.button('Xác nhận')
        req=self.jobs()[0]['payload']['request']
        self.assertEqual(2,req['payload']['audit_level'])
        self.assertEqual(1,req['payload']['text'].count('Yêu cầu độc lập'))
        self.assertEqual(1,len(self.jobs()))

    def test_deep_review_preview_keeps_plan_assignee_and_choice(self):
        self.select();self.button('CHỐT');self.text('Kiểm đúng bản');self.button('Xem trước')
        self.button('Kết hợp cả hai');self.button('Cả hai')
        self.button('Đổi mức rà');self.button('N · Đến khi đạt');self.button('Xác nhận CHỐT')
        req=self.jobs()[0]['payload']['request']
        self.assertEqual(('N','both'),(req['payload']['audit_level'],req['payload']['assignee']))
        self.assertIn('Kết hợp cả hai',req['payload']['text'])

    def test_editing_draft_invalidates_level_buttons(self):
        self.select();self.button('Thảo luận');self.text('Scope');self.button('Xem trước');self.button('Đổi mức rà')
        self.text('New line');self.button('3 · Ba đợt')
        self.assertEqual([],self.jobs())
        self.assertTrue(any('Bản nháp đã sửa' in record['parameters'].get('text','') for _,record in self.store.records('out-')))

    def test_status_and_scoped_Stop_do_not_revoke_execution(self):
        from traodoi_audit import audit_state
        self.select()
        owner=self.controller.owner
        req=owner.prepare(self.project,'test','decision',body='Keep assigned work',assignee='Codex',audit_level='N')
        owner.execute(req,confirmation=req['confirmation'])
        self.button('Cấu hình');self.button('Trạng thái')
        self.assertTrue(any('mức N · đã giao 0 đợt' in row['parameters'].get('text','') for _,row in self.store.records('out-')))
        self.button('Dừng rà CHỐT');self.button('Xác nhận dừng rà')
        job=self.jobs()[0]['payload'];self.assertEqual('saved',owner.execute(job['request'],confirmation=job['confirmation'])['status'])
        state=audit_state(core._read_events('test'),'review')
        self.assertTrue(state['audit_stopped']);self.assertEqual('execution',state['phase'])

    def test_history_contains_independent_discussion_findings_with_correct_label(self):
        self.select()
        core._append(core._thread_path('test'),dict(kind='audit_report',**{'from':'claude'},
            origin={'kind':'discussion'},audit_round=2,text='Private finding visible to owner',verdict='issues'))
        self.controller._history(0)
        texts='\n'.join(row['parameters'].get('text','') for _,row in self.store.records('out-'))
        self.assertIn('THẢO LUẬN ĐỘC LẬP',texts);self.assertIn('Private finding visible to owner',texts)
        self.assertNotIn('CHỐT #None',texts)

    def test_finite_result_is_incomplete_and_only_creates_an_unsent_decision_draft(self):
        self.seed_exhausted();self.button('Cấu hình');self.button('Xem kết quả rà')
        texts='\n'.join(row['parameters'].get('text','') for _,row in self.store.records('out-'))
        self.assertIn('CHƯA ĐẠT',texts);self.assertIn('Finite candidate SPEC',texts);self.assertIn('Unresolved issue 2',texts)
        self.button('Dùng làm nháp CHỐT')
        draft=self.store.read('session')['draft']
        self.assertEqual(('decision',1),(draft['kind'],draft['audit_level']))
        self.assertIn('Finite candidate SPEC','\n'.join(draft['parts']));self.assertEqual([],self.jobs())

    def test_result_draft_never_discards_an_existing_unsent_draft(self):
        self.seed_exhausted();self.button('Thảo luận');self.text('Keep this unsent draft')
        before=self.store.read('session')['draft']
        self.button('Cấu hình');self.button('Xem kết quả rà');self.button('Dùng làm nháp CHỐT')
        self.assertEqual(before,self.store.read('session')['draft']);self.assertEqual([],self.jobs())

    def test_replaced_scope_invalidates_an_old_result_to_draft_button(self):
        self.seed_exhausted();self.button('Cấu hình');self.button('Xem kết quả rà')
        owner=self.controller.owner;owner.execute(owner.prepare(self.project,'test','discussion',body='Replacement',audit_level=2))
        self.button('Dùng làm nháp CHỐT')
        self.assertFalse(self.store.read('session').get('draft'));self.assertEqual([],self.jobs())

    def test_review_heading_distinguishes_independent_round_from_repair_cycle(self):
        label=self.controller._event_heading('test',4,dict(kind='audit_report',**{'from':'claude'},
            report_type='review',cycle=1,audit_round=2,verdict='pass'))
        self.assertIn('Lần rà 2',label);self.assertIn('Vòng sửa 1',label)
