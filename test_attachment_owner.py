"""Remote previews freeze exactly the attachments the owner confirms."""
import contextlib
import io
import unittest

import traodoi as core
from traodoi_owner import OwnerActions
from traodoi_attachments import import_bytes, resolve_attachment
from test_reply_attribution import TraoDoiCliTestCase


class AttachmentOwnerTests(TraoDoiCliTestCase):
    def setUp(self):
        super().setUp()
        self.thread = self.new_thread()
        self.owner = OwnerActions(core)
        self.records = [import_bytes(self.home, 'ảnh.png', b'fixture-image')]

    def prepare(self, action='chat', **kw):
        return self.owner.prepare(str(self.home), self.thread, action, attachments=self.records, **kw)

    def test_chat_and_discussion_and_new_carry_frozen_records_without_text(self):
        for action in ('chat', 'discussion', 'new'):
            request = self.prepare(action)
            self.assertEqual(self.records, request['payload']['attachments'])
            self.assertIn('Tệp đính kèm', request['payload']['text'])
            result = self.owner.execute(request, confirmation=request['confirmation'])
            self.assertEqual('saved', result['status'], result)
            self.assertEqual(self.records, self.events(request['thread'])[-1]['attachments'])

    def test_decision_needs_scope_and_confirmation_with_files(self):
        with self.assertRaises(ValueError):
            self.prepare('decision')
        request = self.prepare('decision', body='Kiểm ảnh', assignee='Cả hai')
        self.assertEqual('needs_confirmation', self.owner.execute(request)['status'])
        self.assertEqual('saved', self.owner.execute(request, confirmation=request['confirmation'])['status'])
        self.assertEqual(self.records, self.events(self.thread)[-1]['attachments'])

    def test_changed_metadata_or_bytes_after_preview_cannot_be_saved(self):
        request = self.prepare(body='Read')
        request['payload']['attachments'][0]['name'] = 'changed.png'
        self.assertEqual('rejected', self.owner.execute(request)['status'])
        request = self.prepare(body='Read')
        resolve_attachment(self.home, self.records[0]).write_bytes(b'changed bytes')
        self.assertEqual('rejected', self.owner.execute(request)['status'])
        self.assertEqual(2, len(self.events(self.thread)))

    def test_other_control_actions_refuse_attachments(self):
        with self.assertRaises(ValueError):
            self.prepare('close')


if __name__ == '__main__':
    unittest.main()
