"""Telegram owner callbacks against isolated files; no external sends."""
import unittest
import test_telegram_actions as fixtures
import traodoi as core


class AuditTelegramTests(fixtures.ControllerFixture):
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
