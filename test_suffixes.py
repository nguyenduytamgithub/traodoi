"""Optional suffixes preserve user text and independent saved preferences."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import traodoi


class SuffixTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_suffixes'), 'suffix controls are missing')
        import traodoi_suffixes
        return traodoi_suffixes

    def test_disabled_discussion_retains_prefix_and_manual_requirements(self):
        body = '  Nội dung\n\n[YÊU CẦU]\nTôi tự nhập\n '
        self.module()
        self.assertEqual('[THẢO LUẬN]\n'+body,
                         traodoi.discussion_payload(body, 'Mẫu riêng', enabled=False))

    def test_custom_discussion_and_empty_suffix(self):
        self.module()
        body = '  đã gõ\n\n  '
        self.assertEqual('[THẢO LUẬN]\n'+body+'\n\nKiểm tra A',
                         traodoi.discussion_payload(body, 'Kiểm tra A'))
        self.assertEqual('[THẢO LUẬN]\n'+body, traodoi.discussion_payload(body, ''))

    def test_append_preserves_body_and_disabled_is_exact(self):
        m = self.module()
        body = '  nội dung\n\n  '
        self.assertEqual(body+'\n\n[YÊU CẦU]\nriêng', m.append_suffix(body,'[YÊU CẦU]\nriêng'))
        self.assertEqual(body, m.append_suffix(body,'x',enabled=False))
        self.assertEqual(body, m.append_suffix(body,'  \n  '))

    def test_repeated_payload_and_crlf_have_one_suffix(self):
        m = self.module()
        block = '[YÊU CẦU]\nkiểm chứng'
        once = m.append_suffix('Nội dung',block)
        self.assertEqual(once, m.append_suffix(once,block))
        self.assertEqual(once, m.append_suffix(once+'\n\n'+block,block))
        self.assertEqual(once, m.append_suffix('Nội dung\r\n\r\n'+block.replace('\n','\r\n'),block))

    def test_custom_words_inside_prose_are_not_removed(self):
        m = self.module()
        body = 'Kết quả OK rồi.\nOK vẫn còn trong câu.\nVí dụ: OK'
        self.assertEqual(body+'\n\nOK', m.append_suffix(body,'OK'))

    def test_existing_suffix_on_next_line_is_not_duplicated(self):
        m = self.module()
        block = '[YÊU CẦU]\nKiểm chứng'
        for newline in ('\n', '\r\n'):
            self.assertEqual('Nội dung\n\n'+block,
                             m.append_suffix('Nội dung'+newline+block.replace('\n',newline),block))

    def test_existing_block_moves_after_all_exchange_text(self):
        m = self.module()
        self.assertEqual('A\nB\n\n[YÊU CẦU]\nx',
                         m.append_suffix('A\n\n[YÊU CẦU]\nx\nB','[YÊU CẦU]\nx'))

    def test_independent_settings_survive_reload_and_toggle(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual({'enabled':True,'text':'Mẫu'},m.load_setting(tmp,'discussion','Mẫu'))
            m.save_setting(tmp,'discussion',{'enabled':False,'text':'  thảo luận riêng\n'})
            m.save_setting(tmp,'decision',{'enabled':True,'text':'chốt riêng'})
            self.assertEqual({'enabled':False,'text':'  thảo luận riêng\n'},m.load_setting(tmp,'discussion','Mẫu'))
            self.assertEqual({'enabled':True,'text':'chốt riêng'},m.load_setting(tmp,'decision','Mẫu'))

    def test_failed_atomic_save_preserves_existing_preference(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            saved={'enabled':False,'text':'giữ nguyên'}
            m.save_setting(tmp,'decision',saved)
            with patch('traodoi_bridge.os.replace',side_effect=PermissionError('fixture')):
                with self.assertRaises(OSError): m.save_setting(tmp,'decision',{'enabled':True,'text':'mới'})
            self.assertEqual(saved,m.load_setting(tmp,'decision','default'))

    def test_invalid_settings_fail_without_rewriting(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            path=m.setting_path(tmp,'discussion')
            path.parent.mkdir(parents=True)
            for value in ('{broken', '[1]', '{"enabled":"false","text":"abc"}', '{"enabled":true,"text":2}'):
                path.write_text(value,encoding='utf-8')
                with self.assertRaises((ValueError,TypeError)): m.load_setting(tmp,'discussion','default')
                self.assertEqual(value,path.read_text(encoding='utf-8'))

    def test_only_known_settings_names_can_be_written(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError): m.save_setting(tmp,'../other',{'enabled':True,'text':'x'})
            with self.assertRaises(ValueError): m.save_setting(tmp,'decision',{'enabled':1,'text':'x'})


if __name__ == '__main__': unittest.main()
