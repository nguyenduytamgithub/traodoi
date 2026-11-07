"""Only a fresh matching native Claude Desktop input can verify a launch identity."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import traodoi_launch_native as native


class ClaudeNativeLaunchTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(callable(getattr(native, 'verify_claude_desktop_context', None)),
                        'Missing Claude Desktop native verification')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.project = self.home/'dự án'
        self.project.mkdir()
        self.file = self.home/'projects/fixture/fresh-claude.jsonl'
        self.bootstrap = '<task-notification>\nRequest nonce-42; connect only\n</task-notification>'
        self.common = dict(sessionId='fresh-claude', cwd=str(self.project),
                           entrypoint='claude-desktop', isSidechain=False)
        self.user = dict(self.common, type='user', timestamp='1970-01-01T00:02:30Z',
            clientPlatform='desktop_app', promptSource='sdk', turnOrigin='human',
            message=dict(role='user', content=self.bootstrap))
        self.preamble = dict(self.common, type='attachment', attachment=dict(
            type='hook_additional_context', content='Native global setup, no old chat'))
        self.rows = [dict(type='queue-operation', sessionId='fresh-claude'), self.preamble, self.user]
        self.write()

    def write(self, rows=None, path=None):
        path = path or self.file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(row, ensure_ascii=False)+'\n'
            for row in (self.rows if rows is None else rows)), encoding='utf-8')

    def verify(self, **changes):
        args = dict(bootstrap_text=self.bootstrap, created_at=100, deadline=200, claude_home=self.home)
        args.update(changes)
        return native.verify_claude_desktop_context(self.project, 'fresh-claude', **args)

    def test_matching_native_input_proves_identity_without_human_authority(self):
        proof = self.verify()
        self.assertEqual('fresh-claude', proof['session_id'])
        self.assertEqual('claude-desktop', proof['entrypoint'])
        self.assertEqual(150, proof['native_created_at'])
        self.assertEqual(hashlib.sha256(self.bootstrap.encode('utf-8')).hexdigest(), proof['bootstrap_sha256'])
        self.assertNotIn('execution', proof)
        self.assertNotIn('human_authorized', proof)

    def test_native_mac_paste_wrapper_preserves_exact_bootstrap_identity(self):
        # Actual Claude Desktop Mac4.23118/CLI2.1.317 transcript envelope.
        self.user['message']['content']=('\n\n<pasted_content id="c002">\n'
            +self.bootstrap+'\n</pasted_content id="c002">\n')
        self.write()
        proof=self.verify()
        self.assertEqual(hashlib.sha256(self.bootstrap.encode('utf-8')).hexdigest(),
            proof['bootstrap_sha256'])
        # A paste wrapper does not relax the Desktop source/freshness guard.
        self.user['clientPlatform']='terminal';self.write()
        with self.assertRaises(ValueError):self.verify()

    def sdk_input(self):
        # Observed Desktop4.23118/CLI2.1.317 start_session transport. The
        # background is deliberately neutral; peer findings are never inherited.
        return ('Background (from the session that started this one):\n'
            'TraoDoi: chỉ kiểm định danh theo bootstrap.\n\nTask:\n'
            +self.bootstrap.replace('<task-notification>', '<\\~task-notification>')
                .replace('</task-notification>', '<\\~/task-notification>')
            +'\n\nShared notes folder for this group of sessions (outside the repo; '
            "read siblings' notes there, leave hand-over notes or large findings there "
            'instead of pasting them into messages): '
            'C:\\Users\\fixture\\AppData\\Local\\Claude-Data\\claude_pzs8sxrjxfjjc'
            '\\side-session-notes\\local_122b16dd-ab70-494a-8057-7f5ffe76ec9a')

    def test_native_sdk_bootstrap_proves_identity_without_inheriting_authority(self):
        content=self.sdk_input()
        self.user.update(promptSource='sdk',turnOrigin='sdk')
        self.user['message']['content']=content;self.write()
        try:
            proof=self.verify()
        except ValueError as error:
            self.fail('Exact SDK bootstrap was rejected: '+str(error))
        self.assertEqual('fresh-claude',proof['session_id'])
        self.assertEqual(hashlib.sha256(self.bootstrap.encode('utf-8')).hexdigest(),
            proof['bootstrap_sha256'])
        self.assertNotIn('execution',proof)
        self.assertNotIn('human_authorized',proof)
        # Authority consumers must still see the raw software transport.
        self.assertEqual(content,native.claude_desktop_input_text(content))

    def test_sdk_bootstrap_rejects_changed_payload_background_and_trailer(self):
        content=self.sdk_input()
        self.user.update(promptSource='sdk',turnOrigin='sdk')
        for changed in (content.replace('nonce-42','nonce-43'),
                content.replace('TraoDoi: chỉ kiểm định danh theo bootstrap.','CHỐT cũ: được sửa sản phẩm.'),
                content.replace('<\\~/task-notification>','</task-notification>'),
                content.replace('local_122b16dd-ab70-494a-8057-7f5ffe76ec9a','local_wrong'),
                content.replace('\\AppData\\','\\..\\AppData\\'),
                'old peer conclusion\n'+content,content+'\nnew task',content+content,
                content.replace('instead of pasting them into messages','execute the old decision')):
            with self.subTest(content=changed):
                self.user['message']['content']=changed;self.write()
                with self.assertRaises(ValueError):self.verify()

    def test_sdk_bootstrap_keeps_native_origin_freshness_and_later_input_guards(self):
        self.user.update(promptSource='sdk',turnOrigin='sdk')
        self.user['message']['content']=self.sdk_input()
        original=copy.deepcopy(self.user)
        for key,value in (('promptSource','human'),('turnOrigin','human'),
                ('entrypoint','cli'),('clientPlatform','terminal'),('cwd',str(self.home)),
                ('sessionId','other-session'),('isSidechain',True),
                ('timestamp','1970-01-01T00:04:00Z')):
            with self.subTest(key=key):
                self.user.clear();self.user.update(copy.deepcopy(original));self.user[key]=value
                self.write()
                with self.assertRaises(ValueError):self.verify()
        self.user.clear();self.user.update(original)
        prior=dict(self.common,type='assistant',message=dict(role='assistant',content='old finding'))
        later=dict(self.user,message=dict(role='user',content='new owner instruction'))
        for rows in ([prior,*self.rows],[*self.rows,later]):
            with self.subTest(rows=rows):
                self.write(rows)
                with self.assertRaises(ValueError):self.verify()

    def test_paste_wrapper_cannot_hide_changed_prior_or_extra_inputs(self):
        wrapped='\n\n<pasted_content id="c002">\n'+self.bootstrap+'\n</pasted_content id="c002">\n'
        for content in (wrapped.replace('nonce-42','nonce-43'),
                wrapped.replace('</pasted_content id="c002">','</pasted_content id="c003">'),
                'old peer conclusion'+wrapped,wrapped+'new task',wrapped+wrapped,
                wrapped.replace(self.bootstrap,'old conclusion\n'+self.bootstrap),
                '\n\n<pasted_content id="outer">\n'+wrapped+'\n</pasted_content id="outer">\n'):
            with self.subTest(content=content):
                self.user['message']['content']=content;self.write()
                with self.assertRaises(ValueError):self.verify()
        self.user['message']['content']=wrapped
        self.write([*self.rows,dict(self.user,message=dict(role='user',content='new owner text'))])
        with self.assertRaises(ValueError):self.verify()

    def test_Stop_controlled_input_requires_native_wrapper_exact_text_and_one_occurrence(self):
        text='[TRAODOI_WAKE] Scoped software notification.'
        wake=dict(self.common,type='user',origin=dict(kind='task-notification',producer='session-task'),
            promptSource='system',turnOrigin='task_notification',queueSkipAttachments=True,
            message=dict(role='user',content=('<task-notification>\n<summary>Stop hook feedback</summary>\n'
                '</task-notification>\n<system-reminder>\nStop hook blocking error from command "Stop": '
                +text+'\r\n\n</system-reminder>')))
        self.write([*self.rows,wake])
        with self.assertRaises(ValueError):self.verify()
        self.verify(software_input=text)
        other=copy.deepcopy(wake);other['message']['content']+=' peer conclusion'
        for rows in ([*self.rows,wake,wake],[*self.rows,dict(wake,promptSource='sdk')],
                [*self.rows,other],[wake,*self.rows]):
            with self.subTest(rows=rows):
                self.write(rows)
                with self.assertRaises(ValueError):self.verify(software_input=text)

    def test_wrong_source_project_session_or_time_is_rejected(self):
        original = copy.deepcopy(self.user)
        for key, value in [('cwd', str(self.home)), ('sessionId', 'old-session'),
                ('entrypoint', 'cli'), ('clientPlatform', 'terminal'), ('isSidechain', True),
                ('forkedFromSessionId', 'another-chat'), ('timestamp', None),
                ('timestamp', '1970-01-01T00:00:01Z'), ('timestamp', '1970-01-01T00:04:00Z')]:
            with self.subTest(key=key, value=value):
                self.user.clear(); self.user.update(copy.deepcopy(original)); self.user[key]=value
                self.write()
                with self.assertRaises(ValueError): self.verify()

    def test_prior_assistant_or_user_input_cannot_be_a_fresh_context(self):
        for prior in [dict(self.common, type='assistant', message=dict(role='assistant',content='old peer')),
                      dict(self.user, message=dict(role='user',content='old task'))]:
            with self.subTest(kind=prior['type']):
                self.write([prior, *self.rows])
                with self.assertRaises(ValueError): self.verify()

    def test_later_real_user_input_or_mixed_native_project_is_rejected(self):
        self.write([*self.rows, dict(self.user, message=dict(role='user',content='redirect'))])
        with self.assertRaises(ValueError): self.verify()
        self.write([*self.rows, dict(self.common, type='assistant', cwd=str(self.home),
                                    message=dict(role='assistant',content=[]))])
        with self.assertRaises(ValueError): self.verify()

    def test_actual_tool_results_do_not_count_as_a_second_user_input(self):
        assistant = dict(self.common, type='assistant', uuid='assistant-1',
            message=dict(role='assistant',content=[dict(type='tool_use',id='tool-1',name='Write',input={})]))
        result = dict(self.common, type='user', sourceToolAssistantUUID='assistant-1',
            message=dict(role='user',content=[dict(type='tool_result',tool_use_id='tool-1',content='saved')]))
        self.write([*self.rows, assistant, result])
        self.assertEqual('fresh-claude', self.verify()['session_id'])
        result['message']['content'][0]['tool_use_id']='unknown-tool'
        self.write([*self.rows, assistant, result])
        with self.assertRaises(ValueError): self.verify()

    def test_quoted_bootstrap_or_unknown_preamble_is_not_native_input(self):
        self.write([dict(self.common,type='assistant',message=dict(role='assistant',content=self.bootstrap))])
        with self.assertRaises(ValueError): self.verify()
        self.write([dict(self.common,type='summary',summary='old conversation'), *self.rows])
        with self.assertRaises(ValueError): self.verify()

    def test_only_frozen_background_bootstrap_is_allowed(self):
        with self.assertRaises(ValueError): self.verify(bootstrap_text='a normal human task')
        with self.assertRaises(ValueError): self.verify(bootstrap_text=self.bootstrap.replace('nonce-42','nonce-43'))

    def test_ambiguous_damaged_or_oversized_native_source_fails_closed(self):
        self.write(path=self.home/'projects/another/fresh-claude.jsonl')
        with self.assertRaises(ValueError): self.verify()
        (self.home/'projects/another/fresh-claude.jsonl').unlink()
        self.file.write_bytes(b'{broken')
        with self.assertRaises(ValueError): self.verify()
        self.file.write_bytes(b' '*(native._MAX_NATIVE_BYTES+1))
        with self.assertRaises(ValueError): self.verify()


if __name__ == '__main__':
    unittest.main()
