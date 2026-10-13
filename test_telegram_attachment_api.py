"""Offline binary-download boundary tests; every HTTP operation is simulated."""

import io
import json
import unittest
import urllib.request
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.response import addinfourl

from traodoi_telegram_api import BotAPI, TelegramError


TOKEN = "123456:" + "B" * 35
CEILING = 20 * 1024 * 1024


class Response(io.BytesIO):
    def __init__(self, data, *, status=200, headers=None, url=None, chunk_size=None):
        super().__init__(data)
        self.status = status
        self.headers = headers or {}
        self.url = url
        self.chunk_size = chunk_size
        self.read_sizes = []

    def geturl(self):
        return self.url

    def read(self, size=-1):
        self.read_sizes.append(size)
        if self.chunk_size is not None and size > 0:
            size = min(size, self.chunk_size)
        return super().read(size)


class FakeOpener:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, *, timeout):
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("Unexpected HTTP operation")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def metadata(path="documents/file_1.bin", size=None):
    result = {"file_id": "file-id", "file_unique_id": "unique-id", "file_path": path}
    if size is not None:
        result["file_size"] = size
    return Response(json.dumps({"ok": True, "result": result}).encode())


class BinaryDownloadTests(unittest.TestCase):
    def test_truncated_http_body_without_optional_file_size_is_rejected(self):
        fake = FakeOpener(metadata(), Response(b'ab', headers={'Content-Length': '3'}))
        with self.assertRaises(TelegramError):
            BotAPI(TOKEN, opener=fake).download_file('id')

    def test_download_returns_exact_binary_with_fixed_https_host(self):
        fake = FakeOpener(metadata(size=5), Response(b"\x00\xff\x80ab"))
        self.assertEqual(b"\x00\xff\x80ab", BotAPI(TOKEN, opener=fake).download_file("file-id"))
        self.assertEqual("https://api.telegram.org/bot" + TOKEN + "/getFile", fake.requests[0].full_url)
        self.assertEqual({"file_id": "file-id"}, json.loads(fake.requests[0].data))
        self.assertEqual("https://api.telegram.org/file/bot" + TOKEN + "/documents/file_1.bin", fake.requests[1].full_url)
        self.assertEqual("GET", fake.requests[1].get_method())

    def test_download_collects_short_reads_and_keeps_every_read_bounded(self):
        response = Response(b"\x00abc\xff", chunk_size=2)
        fake = FakeOpener(metadata(size=5), response)
        self.assertEqual(b"\x00abc\xff", BotAPI(TOKEN, opener=fake).download_file("id", max_bytes=5))
        self.assertTrue(response.read_sizes)
        self.assertTrue(all(0 < size <= 6 for size in response.read_sizes))

    def test_exact_limit_and_empty_files_are_supported(self):
        for data in (b"", b"abc"):
            with self.subTest(data=data):
                fake = FakeOpener(metadata(size=len(data)), Response(data))
                self.assertEqual(data, BotAPI(TOKEN, opener=fake).download_file("id", max_bytes=3))

    def test_declared_oversize_and_invalid_sizes_stop_before_file_request(self):
        for size in (4, CEILING + 1, -1, True, "3", 3.0):
            with self.subTest(size=size):
                fake = FakeOpener(metadata(size=size))
                with self.assertRaises(TelegramError):
                    BotAPI(TOKEN, opener=fake).download_file("id", max_bytes=3)
                self.assertEqual(1, len(fake.requests))

    def test_oversized_body_is_rejected_with_or_without_size_metadata(self):
        for size in (None, 2):
            with self.subTest(size=size):
                response = Response(b"abcd", chunk_size=1)
                fake = FakeOpener(metadata(size=size), response)
                with self.assertRaises(TelegramError):
                    BotAPI(TOKEN, opener=fake).download_file("id", max_bytes=3)
                self.assertTrue(all(0 < value <= 4 for value in response.read_sizes))

    def test_declared_size_mismatch_is_rejected(self):
        for size, data in ((3, b"ab"), (1, b"ab")):
            with self.subTest(size=size):
                fake = FakeOpener(metadata(size=size), Response(data))
                with self.assertRaises(TelegramError):
                    BotAPI(TOKEN, opener=fake).download_file("id", max_bytes=3)

    def test_invalid_inputs_do_not_make_an_http_request(self):
        fake = FakeOpener()
        api = BotAPI(TOKEN, opener=fake)
        for file_id in (None, "", True, 5, "\x00bad", "id\nother"):
            with self.subTest(file_id=file_id), self.assertRaises(ValueError):
                api.download_file(file_id)
        for limit in (None, 0, -1, True, 3.0, CEILING + 1):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                api.download_file("id", max_bytes=limit)
        self.assertEqual([], fake.requests)

    def test_unsafe_paths_never_trigger_a_file_request(self):
        for path in (None, "", "../a", "/a", "//evil/a", "https://evil/a", "a/../b", "a/./b",
                     "a//b", "a\\b", "a?b", "a#b", "a\x00b", "a\nb", "a\x7fb",
                     "%2e%2e/a", "a/%2f/b", "a/%252e%252e/b"):
            with self.subTest(path=path):
                fake = FakeOpener(metadata(path=path, size=1))
                with self.assertRaises(TelegramError):
                    BotAPI(TOKEN, opener=fake).download_file("id")
                self.assertEqual(1, len(fake.requests))

    def test_missing_or_non_object_metadata_is_rejected(self):
        for result in (None, [], "documents/a", {}, {"file_size": 1}):
            with self.subTest(result=result):
                fake = FakeOpener(Response(json.dumps({"ok": True, "result": result}).encode()))
                with self.assertRaises(TelegramError):
                    BotAPI(TOKEN, opener=fake).download_file("id")
                self.assertEqual(1, len(fake.requests))

    def test_metadata_response_is_bounded_before_json_decode(self):
        response = Response(b'{"ok":true,"result":{},"padding":"' + b"a" * 100000 + b'"}')
        fake = FakeOpener(response)
        with self.assertRaises(TelegramError):
            BotAPI(TOKEN, opener=fake).download_text("id")
        self.assertTrue(response.read_sizes)
        self.assertTrue(all(0 < size <= 65537 for size in response.read_sizes))
        self.assertEqual(1, len(fake.requests))

    def test_declared_response_length_above_limit_prevents_body_read(self):
        response = Response(b"abc", headers={"Content-Length": "4"})
        fake = FakeOpener(metadata(), response)
        with self.assertRaises(TelegramError):
            BotAPI(TOKEN, opener=fake).download_file("id", max_bytes=3)
        self.assertEqual([], response.read_sizes)

    def test_redirect_status_or_final_url_is_rejected_with_custom_opener(self):
        for status, url in ((302, None), (206, None), (200, "https://evil.example/file")):
            with self.subTest(status=status, url=url):
                fake = FakeOpener(metadata(), Response(b"abc", status=status, url=url))
                with self.assertRaises(TelegramError):
                    BotAPI(TOKEN, opener=fake).download_file("id")
                self.assertEqual(2, len(fake.requests))

    def test_file_failures_redact_token_and_never_retry(self):
        url = "https://api.telegram.org/file/bot" + TOKEN + "/a"
        for error in (HTTPError(url, 403, TOKEN, {}, io.BytesIO(TOKEN.encode())),
                      URLError(url), OSError(url), TimeoutError(url)):
            with self.subTest(error=type(error).__name__):
                fake = FakeOpener(metadata(), error)
                with self.assertRaises(TelegramError) as caught:
                    BotAPI(TOKEN, opener=fake).download_file("id")
                self.assertNotIn(TOKEN, str(caught.exception))
                self.assertIsNone(caught.exception.__cause__)
                self.assertFalse(caught.exception.uncertain)
                self.assertEqual(2, len(fake.requests))

    def test_metadata_errors_redact_token(self):
        fake = FakeOpener(Response(json.dumps({"ok": False, "error_code": 400, "description": TOKEN}).encode()))
        with self.assertRaises(TelegramError) as caught:
            BotAPI(TOKEN, opener=fake).download_file("id")
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertFalse(caught.exception.uncertain)

    def test_default_opener_rejects_binary_redirect_without_following_it(self):
        seen = []

        def respond(handler, request):
            seen.append(request.full_url)
            headers = Message()
            if len(seen) == 1:
                data = b'{"ok":true,"result":{"file_path":"documents/a.bin","file_size":1}}'
                status = 200
            else:
                data = b""
                status = 302
                headers["Location"] = "https://evil.example/steal"
            response = addinfourl(io.BytesIO(data), headers, request.full_url, code=status)
            response.msg = "fixture"
            return response

        with patch.object(urllib.request, "_opener", None), patch.object(urllib.request.HTTPSHandler, "https_open", respond):
            with self.assertRaises(TelegramError) as caught:
                BotAPI(TOKEN).download_file("id")
        self.assertEqual(2, len(seen))
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_text_download_preserves_bom_decode_and_rejects_non_utf8(self):
        fake = FakeOpener(metadata(size=6), Response(b"\xef\xbb\xbfabc"))
        self.assertEqual("abc", BotAPI(TOKEN, opener=fake).download_text("id"))
        fake = FakeOpener(metadata(size=1), Response(b"\xff"))
        with self.assertRaises(TelegramError):
            BotAPI(TOKEN, opener=fake).download_text("id")


if __name__ == "__main__":
    unittest.main()
