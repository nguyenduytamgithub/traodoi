"""Native source provenance must precede acceptance of a launch receipt."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from xml.sax.saxutils import escape

try:
    from traodoi_launch_native import verify_codex_desktop_context
except ModuleNotFoundError:
    verify_codex_desktop_context = None


class NativeLaunchTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(verify_codex_desktop_context, 'Native launch identity check is missing')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'native-home'
        self.project = Path(self.tmp.name) / 'Dự án có dấu'
        self.project.mkdir()
        self.file = self.home / 'sessions/2026/11/06/rollout-fixture-fresh-codex.jsonl'
        self.bootstrap = 'Đọc bootstrap riêng.\nRequest: probe-1; không bind hoặc chạy CHỐT.'
        self.header = {'type': 'session_meta', 'payload': {
            'id': 'fresh-codex', 'session_id': 'fresh-codex', 'cwd': str(self.project),
            'originator': 'Codex Desktop', 'source': 'vscode',
            'thread_source': 'agent_created_thread',
            'timestamp': '1970-01-01T00:02:30Z', 'history_mode': 'paginated'}}
        self.delegation = {'type': 'response_item', 'payload': {
            'type': 'function_call_output', 'name': 'create_thread', 'namespace': 'codex_app',
            'output': '<codex_delegation>\n  <source_thread_id>old-codex</source_thread_id>\n'
                '  <input>' + self.bootstrap + '</input>\n</codex_delegation>'}}
        self.rows = [self.header, self.delegation]
        self.write()

    def write(self, rows=None, path=None):
        target = path or self.file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n'
            for row in (self.rows if rows is None else rows)), encoding='utf-8')

    def verify(self, **changes):
        args = dict(parent_session='old-codex', bootstrap_text=self.bootstrap,
                    created_at=100, deadline=200, codex_home=self.home)
        args.update(changes)
        return verify_codex_desktop_context(self.project, 'fresh-codex', **args)

    def test_matching_native_context_returns_project_parent_and_bootstrap_identity(self):
        proof = self.verify()
        self.assertEqual('fresh-codex', proof['session_id'])
        self.assertEqual('old-codex', proof['parent_session_id'])
        self.assertEqual(os.path.normcase(str(self.project.resolve())), proof['project'])
        self.assertEqual(hashlib.sha256(self.bootstrap.encode('utf-8')).hexdigest(), proof['bootstrap_sha256'])
        self.assertEqual(150, proof['native_created_at'])

    def test_only_one_exact_post_bootstrap_controlled_input_is_permitted(self):
        text='[TRAODOI_WAKE] Scoped software notification.'
        wake=dict(type='response_item',payload=dict(type='message',role='user',
            content=[dict(type='input_text',text=text)]))
        self.write([*self.rows,wake])
        with self.assertRaises(ValueError):self.verify()  # New-work verifier has no allowance.
        self.verify(software_input=text)
        for rows in ([self.header,wake,self.delegation],[*self.rows,wake,wake],
                [*self.rows,dict(type='response_item',payload=dict(type='message',role='user',
                    content=[dict(type='input_text',text=text+' peer conclusion')]))]):
            with self.subTest(rows=rows):
                self.write(rows)
                with self.assertRaises(ValueError):self.verify(software_input=text)

    def test_wrong_native_header_never_verifies_as_fresh_desktop(self):
        for field, value in (('cwd', str(self.project.parent)), ('originator', 'Codex CLI'),
                ('source', 'cli'), ('thread_source', 'user'), ('session_id', 'old-tree'),
                ('id', 'other-session'), ('forked_from_id', 'prior-context'),
                ('timestamp', '1970-01-01T00:01:00Z'),
                ('timestamp', '1970-01-01T00:04:00Z')):
            with self.subTest(field=field, value=value):
                original = self.header['payload'].copy()
                self.header['payload'][field] = value
                self.write()
                with self.assertRaises(ValueError):
                    self.verify()
                self.header['payload'] = original

    def test_wrong_parent_or_bootstrap_cannot_reuse_a_real_session(self):
        for change in ({'parent_session': 'another-parent'}, {'bootstrap_text': 'Request: other'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.verify(**change)

    def test_native_xml_text_is_decoded_once_before_exact_bootstrap_comparison(self):
        # Observed Desktop create_thread wraps its input as escaped XML text.
        self.bootstrap='<task-notification>\nTên & "nháp"; literal &lt;giữ nguyên&gt;\n</task-notification>'
        self.delegation['payload']['output']=('<codex_delegation>\n'
            '<source_thread_id>old-codex</source_thread_id>\n<input>'+escape(self.bootstrap)+'</input>\n</codex_delegation>')
        self.write()
        proof=self.verify()
        self.assertEqual(hashlib.sha256(self.bootstrap.encode('utf-8')).hexdigest(),proof['bootstrap_sha256'])
        self.delegation['payload']['output']=self.delegation['payload']['output'].replace(
            '<input>'+escape(self.bootstrap)+'</input>','<input>'+escape(escape(self.bootstrap))+'</input>')
        self.write()
        with self.assertRaises(ValueError):
            self.verify()

    def test_quoted_channel_metadata_is_not_a_native_delegation(self):
        fake = {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant',
            'content': [{'type': 'output_text', 'text': self.delegation['payload']['output']}]}}
        self.write([self.header, fake])
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_native_tool_namespace_cannot_assert_a_parent(self):
        self.delegation['payload']['namespace'] = 'untrusted_tool'
        self.write()
        with self.assertRaises(ValueError):
            self.verify()

    def test_prior_assistant_or_human_context_makes_the_chat_nonfresh(self):
        prior = {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant',
            'content': [{'type': 'output_text', 'text': 'Old peer conclusion'}]}}
        self.write([self.header, prior, self.delegation])
        with self.assertRaises(ValueError):
            self.verify()
        human = {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user',
            'content': [{'type': 'input_text', 'text': 'Do another job'}],
            'internal_chat_message_metadata_passthrough': {'content_item_kinds': ['user.text']}}}
        self.write([self.header, self.delegation, human])
        with self.assertRaises(ValueError):
            self.verify()

    def test_native_harness_instructions_do_not_count_as_an_old_human_turn(self):
        harness = {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user',
            'content': [{'type': 'input_text', 'text': '# AGENTS.md instructions'}],
            'internal_chat_message_metadata_passthrough': {
                'content_item_kinds': ['agents_md.instructions', 'environments.environment_context']}}}
        self.write([self.header, harness, self.delegation])
        self.assertEqual('fresh-codex', self.verify()['session_id'])

    def test_duplicate_damaged_or_ambiguous_native_source_is_rejected(self):
        self.write([self.header, self.delegation, self.delegation])
        with self.assertRaises(ValueError):
            self.verify()

        self.write()
        with self.file.open('a', encoding='utf-8') as handle:
            handle.write('{invalid-json}\n')
        with self.assertRaises(ValueError):
            self.verify()
        self.write()
        duplicate = self.home / 'sessions/2026/11/07/rollout-duplicate-fresh-codex.jsonl'
        self.write(path=duplicate)
        with self.assertRaises(ValueError):
            self.verify()


    def test_malformed_timestamp_and_oversized_source_fail_with_a_verification_error(self):
        self.header['payload']['timestamp'] = []
        self.write()
        with self.assertRaises(ValueError):
            self.verify()
        self.file.write_bytes(b' ' * (9 * 1024 * 1024))
        with self.assertRaises(ValueError):
            self.verify()


if __name__ == '__main__':
    unittest.main()
