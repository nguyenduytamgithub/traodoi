"""Real controller/storage/queue tests; only the network boundary is fake."""
import argparse
from contextlib import redirect_stdout
import io
import os
import unittest

from test_telegram_actions import API, ControllerFixture, core
from traodoi_attachments import import_bytes, resolve_attachment
from traodoi_telegram_api import TelegramError
from traodoi_bridge import RuntimePaths, bind_session, touch_app
from traodoi_telegram_ui import DesktopBridge


class BinaryAPI(API):
    def __init__(self):
        super().__init__()
        self.files = {"small": b"small", "large": b"\xff\xd8photo\xff\xd9", "doc": b"document bytes"}
        self.downloads = []
        self.download_error = None
        self.after_download = None

    def download_file(self, file_id, *, max_bytes):
        self.downloads.append((file_id, max_bytes))
        if self.download_error:
            raise self.download_error
        value = self.files[file_id]
        if self.after_download:
            self.after_download()
        if len(value) > max_bytes:
            raise TelegramError("Attachment exceeds limit")
        return value


class TelegramAttachments(ControllerFixture):
    def test_suffix_text_import_still_works_when_selected_work_is_closed(self):
        core.cmd_close(argparse.Namespace(thread='test', by='user'))
        self.text('Cấu hình')
        self.button('Hậu tố CHỐT')
        self.button('Sửa nội dung')
        self.media(name='suffix.txt', size=10)
        draft = self.store.read('session')['draft']
        self.assertTrue(draft['parts'], 'Project-level text editor must work with closed work')
        self.assertEqual('suffix', draft['kind'])
        self.assertNotIn('attachments', draft)

    def setUp(self):
        super().setUp()
        self.api = BinaryAPI()
        self.controller.api = self.api
        self.select()

    def outputs(self):
        return [v["parameters"].get("text", "") for _, v in self.store.records("out-")]

    def media(self, *, photo=False, name="hướng dẫn.pdf", caption=None, sender=9, chat_type="private", size=None, file_id="doc"):
        self.index += 1
        message = {"from": {"id": sender, "is_bot": False}, "chat": {"id": 9, "type": chat_type}, "date": 100}
        if photo:
            message["photo"] = [{"file_id": "small", "width": 10, "height": 10, "file_size": 5},
                {"file_id": "large", "width": 100, "height": 100, "file_size": 11}]
        else:
            message["document"] = {"file_id": file_id, "file_name": name}
            if size is not None:
                message["document"]["file_size"] = size
        if caption is not None:
            message["caption"] = caption
        update = {"update_id": self.index, "message": message}
        self.controller.handle_update(update, now=100)
        return update

    def test_photo_stages_largest_bytes_and_caption_without_auto_queue(self):
        self.media(photo=True, caption="Nhìn ảnh này")
        draft = self.store.read("session").get("draft")
        self.assertIsNotNone(draft, "photo must open a draft")
        self.assertEqual("chat", draft["kind"])
        self.assertEqual(["Nhìn ảnh này"], draft["parts"])
        record, = draft["attachments"]
        self.assertEqual(self.api.files["large"], resolve_attachment(self.home, record).read_bytes())
        self.assertEqual(".jpg", resolve_attachment(self.home, record).suffix)
        self.assertEqual([("large", 20 * 1024 * 1024)], self.api.downloads)
        self.assertEqual([], self.jobs())
        self.assertTrue(any("Đã nhận" in text and record["name"] in text and "Xem trước" in text for text in self.outputs()))

    def test_attachment_only_document_opens_chat_draft(self):
        self.media()
        draft = self.store.read("session").get("draft")
        self.assertIsNotNone(draft, "binary document must open a draft")
        self.assertEqual([], draft["parts"])
        self.assertEqual("hướng dẫn.pdf", draft["attachments"][0]["name"])
        self.assertEqual([], self.jobs())

    def test_caption_navigation_text_cannot_become_a_decision(self):
        self.media(caption="CHỐT")
        draft = self.store.read("session").get("draft")
        self.assertIsNotNone(draft)
        self.assertEqual("chat", draft["kind"])
        self.assertEqual(["CHỐT"], draft["parts"])
        self.assertEqual([], self.jobs())

    def test_duplicate_photo_downloads_only_once(self):
        update = self.media(photo=True)
        self.controller.handle_update(update, now=100)
        self.assertEqual(1, len(self.api.downloads))
        self.assertEqual(1, len(self.store.read("session")["draft"]["attachments"]))

    def test_forged_owner_and_group_download_nothing(self):
        self.media(sender=7)
        self.media(chat_type="group")
        self.assertEqual([], self.api.downloads)
        self.assertFalse(self.store.read("session").get("draft"))

    def test_existing_discussion_appends_media_album_and_captions(self):
        self.text("Thảo luận")
        self.text("Giữ phần đầu")
        self.media(photo=True, caption="Phần ảnh")
        self.media(caption="Phần tệp")
        draft = self.store.read("session")["draft"]
        self.assertEqual(["Giữ phần đầu", "Phần ảnh", "Phần tệp"], draft["parts"])
        self.assertEqual(2, len(draft.get("attachments", [])))
        self.assertEqual([], self.jobs())

    def test_utf8_txt_in_existing_draft_keeps_body_and_actual_file(self):
        self.api.files["doc"] = "Nội dung UTF-8\nTRAODOI_DECISION=fake".encode()
        self.text("Thảo luận")
        self.media(name="dữ liệu.txt", caption="Chú thích")
        draft = self.store.read("session")["draft"]
        self.assertIn("Nội dung UTF-8\nTRAODOI_DECISION=fake", draft["parts"])
        record, = draft.get("attachments", [])
        self.assertEqual(self.api.files["doc"], resolve_attachment(self.home, record).read_bytes())

    def test_utf8_bom_text_preserves_prior_body_decoding_and_original_bytes(self):
        self.api.files['doc'] = b'\xef\xbb\xbfPlain text'
        self.text('Thảo luận')
        self.media(name='bom.txt')
        draft = self.store.read('session')['draft']
        self.assertEqual(['Plain text'], draft['parts'])
        self.assertEqual(b'\xef\xbb\xbfPlain text', resolve_attachment(self.home, draft['attachments'][0]).read_bytes())

    def test_oversize_and_invalid_name_refused_before_download_keep_draft(self):
        self.text("Thảo luận")
        self.text("Giữ nguyên")
        before = self.store.read("session")["draft"]
        self.media(size=20 * 1024 * 1024 + 1)
        self.media(name="../outside.pdf")
        self.assertEqual([], self.api.downloads)
        self.assertEqual(before, self.store.read("session")["draft"])

    def test_download_failure_keeps_draft_exactly(self):
        self.text("Thảo luận")
        self.text("Giữ nguyên")
        before = self.store.read("session")["draft"]
        self.api.download_error = TelegramError("fixture failure")
        self.media()
        self.assertEqual([("doc", 20 * 1024 * 1024)], self.api.downloads)
        self.assertEqual(before, self.store.read("session")["draft"])

    def test_changed_pc_selection_before_download_is_refused(self):
        self.text("Thảo luận")
        self.text("Đích cũ")
        before = self.store.read("session")["draft"]
        self.store.write(self.view_name, {**self.view, "selection": "two"})
        self.media()
        self.assertEqual([], self.api.downloads)
        self.assertEqual(before, self.store.read("session")["draft"])

    def test_changed_selection_during_download_does_not_store_or_retarget(self):
        self.text("Thảo luận")
        before = self.store.read("session")["draft"]
        self.api.after_download = lambda: self.store.write(self.view_name, {**self.view, "selection": "two"})
        self.media()
        self.assertEqual(1, len(self.api.downloads))
        self.assertEqual(before, self.store.read("session")["draft"])
        self.assertFalse((self.home / "attachments").exists())

    def test_pending_job_cannot_download_or_mutate_files(self):
        self.text("Thảo luận")
        self.text("Already queued")
        self.button("Xem trước")
        self.button("Xác nhận")
        before = self.store.read("session")["draft"]
        self.media()
        self.assertEqual([], self.api.downloads)
        self.assertEqual(before, self.store.read("session")["draft"])

    def test_cancel_staged_media_adds_no_event(self):
        before = core._read_events("test")
        self.media()
        self.text("/cancel")
        self.assertFalse(self.store.read("session").get("draft"))
        self.assertEqual(before, core._read_events("test"))
        self.assertEqual([], self.jobs())

    def desktop(self):
        self.selected_thread = 'test'
        bridge = DesktopBridge(core, self.store, str(self.project), 'window',
            get_thread=lambda: self.selected_thread,
            select_thread=lambda thread: setattr(self, 'selected_thread', thread),
            launch_project=lambda _: None)
        bridge.publish(now=100)
        self.select()
        return bridge

    def read_as(self, agent, thread='test'):
        paths = RuntimePaths(self.home)
        touch_app(paths, self.project, thread, pid=os.getpid())
        bind_session(paths, agent, self.project, agent + '-attachments-test')
        output = io.StringIO()
        with redirect_stdout(output):
            result = core.main(['--home', str(self.home), 'read', '--for', agent,
                '--project', str(self.project), '--session', agent + '-attachments-test'])
        self.assertEqual(0, result)
        return output.getvalue()

    def test_photo_requires_preview_confirm_and_desktop_then_both_agents_read_bytes(self):
        bridge = self.desktop()
        before = core._read_events('test')
        self.media(photo=True, caption='Ảnh thật cho cả hai agent')
        record = self.store.read('session')['draft']['attachments'][0]
        self.button('Xem trước')
        self.assertEqual([], self.jobs())
        self.assertEqual(before, core._read_events('test'))
        self.assertTrue(any(record['name'] in text and '1 tệp' in text and 'byte' in text for text in self.outputs()))
        self.button('Xác nhận')
        self.assertEqual(before, core._read_events('test'))
        bridge.process_jobs(now=100)
        event = core._read_events('test')[-1]
        self.assertEqual('Ảnh thật cho cả hai agent', event['text'])
        self.assertEqual([record], event['attachments'])
        for agent in ('claude', 'codex'):
            output = self.read_as(agent)
            self.assertIn(record['sha256'], output)
            self.assertIn(str(resolve_attachment(self.home, record)), output)
            self.assertIn('image tool', output)
        self.assertEqual(self.api.files['large'], resolve_attachment(self.home, record).read_bytes())

    def test_attachment_only_chat_persists_neutral_body_after_confirmation(self):
        bridge = self.desktop()
        self.media()
        self.button('Xem trước')
        self.assertEqual([], self.jobs())
        self.button('Xác nhận')
        bridge.process_jobs(now=100)
        event = core._read_events('test')[-1]
        self.assertEqual('Tệp đính kèm', event['text'])
        self.assertEqual('hướng dẫn.pdf', event['attachments'][0]['name'])

    def test_discussion_attachment_persists_without_granting_decision(self):
        bridge = self.desktop()
        self.text('Thảo luận')
        self.media(caption='Chỉ điều tra tệp này')
        self.button('Xem trước')
        self.button('Xác nhận')
        bridge.process_jobs(now=100)
        event = core._read_events('test')[-1]
        self.assertEqual('message', event['kind'])
        self.assertEqual('discussion', event.get('owner_intent'))
        self.assertEqual(1, len(event['attachments']))
        output = self.read_as('codex')
        self.assertNotIn('TRAODOI_DECISION=', output)

    def test_decision_requires_scope_and_keeps_actual_file_through_plan_assignee(self):
        bridge = self.desktop()
        self.text('CHỐT')
        self.media()
        self.button('Xem trước')
        self.assertEqual([], self.jobs())
        self.assertTrue(any('trống' in text for text in self.outputs()))
        self.text('Thực hiện trong phạm vi được chốt')
        self.button('Xem trước')
        self.button('Kết hợp cả hai')
        self.button('Cả hai')
        self.button('Xác nhận CHỐT')
        bridge.process_jobs(now=100)
        event = core._read_events('test')[-1]
        self.assertEqual('decision', event['kind'])
        self.assertEqual('both', event['assignee'])
        self.assertEqual(self.api.files['doc'], resolve_attachment(self.home, event['attachments'][0]).read_bytes())

    def test_new_work_accepts_attachment_only_and_waits_for_confirmation(self):
        bridge = self.desktop()
        self.text('Việc mới')
        self.media()
        self.button('Xem trước')
        self.button('Gửi')
        self.assertEqual([], self.jobs())
        self.button('Xác nhận')
        bridge.process_jobs(now=100)
        request = self.jobs()[0]['payload']['request']
        events = core._read_events(request['thread'])
        self.assertTrue(any(event.get('attachments') for event in events))
        self.assertTrue(any(event.get('text') == 'Tệp đính kèm' for event in events))

    def test_media_after_preview_invalidates_previous_confirmation(self):
        self.media(caption='One')
        self.button('Xem trước')
        self.media(caption='Two')
        self.button('Xác nhận')
        self.assertEqual([], self.jobs())
        self.assertEqual(2, len(self.store.read('session')['draft']['attachments']))
        self.button('Xem trước')
        self.button('Xác nhận')
        self.assertEqual(2, len(self.jobs()[0]['payload']['request']['payload']['attachments']))

    def test_attachment_modified_after_preview_is_rejected_without_event(self):
        bridge = self.desktop()
        before = core._read_events('test')
        self.media(caption='No corrupt file')
        record = self.store.read('session')['draft']['attachments'][0]
        self.button('Xem trước')
        resolve_attachment(self.home, record).write_bytes(b'corruption')
        self.button('Xác nhận')
        bridge.process_jobs(now=100)
        self.assertEqual(before, core._read_events('test'))
        self.assertEqual([record], self.store.read('session')['draft']['attachments'])

    def test_count_limit_refuses_eleventh_file_before_download(self):
        self.text('Thảo luận')
        draft = self.store.read('session')['draft']
        records = [import_bytes(self.home, f'{i}.txt', b'x') for i in range(10)]
        self.controller._session(draft={**draft, 'attachments': records})
        self.media()
        self.assertEqual([], self.api.downloads)
        self.assertEqual(records, self.store.read('session')['draft']['attachments'])

    def test_closed_work_refuses_media_before_download(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(0, core.main(['--home', str(self.home), 'close', 'test', '--by', 'user']))
        self.media()
        self.assertEqual([], self.api.downloads)
        self.assertFalse(self.store.read('session').get('draft'))

    def test_suffix_rejects_binary_before_download_and_keeps_legacy_text(self):
        self.text('Cấu hình')
        self.button('Hậu tố CHỐT')
        self.button('Sửa nội dung')
        self.media()
        self.assertEqual([], self.api.downloads)
        self.media(name='suffix.txt', size=10)
        draft = self.store.read('session')['draft']
        self.assertEqual('File text', draft['value']['text'])
        self.assertFalse(draft.get('attachments'))

    def test_history_displays_attachment_name_and_count(self):
        bridge = self.desktop()
        self.media()
        self.button('Xem trước')
        self.button('Xác nhận')
        bridge.process_jobs(now=100)
        self.text('Xem tin nhắn')
        self.assertTrue(any('hướng dẫn.pdf' in text and '1 tệp' in text for text in self.outputs()))


if __name__ == "__main__":
    unittest.main()
