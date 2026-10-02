import io
import json
import unittest
import urllib.request
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.response import addinfourl

from traodoi_telegram_api import BotAPI, TelegramError, split_text


TOKEN = "123456:" + "A" * 35


class Response(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data)
        self.status = status


class FakeOpener:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.timeouts = []

    def __call__(self, request, *, timeout):
        self.requests.append(request)
        self.timeouts.append(timeout)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def ok(result):
    return Response(json.dumps({"ok": True, "result": result}).encode())


def wire_response(data, headers, url, status):
    message = Message()
    for name, value in headers.items():
        message[name] = value
    response = addinfourl(io.BytesIO(data), message, url, code=status)
    response.msg = "fixture"
    return response


class BotAPITests(unittest.TestCase):
    def test_validates_token_without_leaking_it(self):
        for token in ("", "secret", "abc:abcd", "123:bad token"):
            with self.subTest(token=token), self.assertRaises(ValueError) as caught:
                BotAPI(token)
            self.assertNotIn(token or "secret", str(caught.exception))
        self.assertNotIn(TOKEN, repr(BotAPI(TOKEN)))

    def test_serializes_json_post_and_returns_result(self):
        fake = FakeOpener(ok({"id": 7}))
        api = BotAPI(TOKEN, opener=fake)
        self.assertEqual({"id": 7}, api.request("answerCallbackQuery", {"callback_query_id": "cb", "text": "Đã nhận"}))
        req = fake.requests[0]
        self.assertEqual("POST", req.get_method())
        self.assertEqual("https://api.telegram.org/bot" + TOKEN + "/answerCallbackQuery", req.full_url)
        self.assertEqual("application/json; charset=utf-8", req.get_header("Content-type"))
        self.assertEqual({"callback_query_id": "cb", "text": "Đã nhận"}, json.loads(req.data))
        self.assertEqual([35], fake.timeouts)

    def test_rejects_unlisted_method_and_long_poll_timeout_above_25(self):
        fake = FakeOpener()
        api = BotAPI(TOKEN, opener=fake)
        with self.assertRaises(ValueError):
            api.request("deleteWebhook")
        with self.assertRaises(ValueError):
            api.request("getUpdates", {"timeout": 26})
        self.assertEqual([], fake.requests)

    def test_long_poll_uses_timeout_beyond_poll(self):
        fake = FakeOpener(ok([]))
        api = BotAPI(TOKEN, opener=fake, timeout=3)
        self.assertEqual([], api.request("getUpdates", {"timeout": 25}))
        self.assertGreater(fake.timeouts[0], 25)

    def test_explicit_api_failures_have_code_retry_after_and_no_uncertainty(self):
        fake = FakeOpener(Response(b'{"ok":false,"error_code":429,"description":"rate limited","parameters":{"retry_after":4}}'))
        with self.assertRaises(TelegramError) as caught:
            BotAPI(TOKEN, opener=fake).send_text(7, "hi")
        error = caught.exception
        self.assertEqual(429, error.code)
        self.assertEqual(4, error.retry_after)
        self.assertFalse(error.uncertain)
        self.assertNotIn(TOKEN, str(error))

    def test_http_errors_classify_401_and_500_without_leaking_url(self):
        for status, uncertain in ((401, False), (500, True)):
            with self.subTest(status=status):
                url = "https://api.telegram.org/bot" + TOKEN + "/sendMessage"
                http_error = HTTPError(url, status, url, {}, io.BytesIO(b'{"ok":false,"description":"failed"}'))
                with self.assertRaises(TelegramError) as caught:
                    BotAPI(TOKEN, opener=FakeOpener(http_error)).send_text(7, "hi")
                self.assertEqual(status, caught.exception.code)
                self.assertEqual(uncertain, caught.exception.uncertain)
                self.assertIsNone(caught.exception.__cause__)
                self.assertNotIn(TOKEN, str(caught.exception))

    def test_http_auth_and_rate_status_take_precedence_over_body_code(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                url = "https://api.telegram.org/bot" + TOKEN + "/sendMessage"
                body = b'{"ok":false,"error_code":500,"parameters":{"retry_after":2}}'
                fake = FakeOpener(HTTPError(url, status, url, {}, io.BytesIO(body)))
                with self.assertRaises(TelegramError) as caught:
                    BotAPI(TOKEN, opener=fake).send_text(7, "hi")
                self.assertEqual(status, caught.exception.code)
                self.assertFalse(caught.exception.uncertain)

    def test_declared_download_size_above_limit_stops_before_file_get(self):
        fake = FakeOpener(ok({"file_path": "a.txt", "file_size": 4}))
        with self.assertRaises(TelegramError):
            BotAPI(TOKEN, opener=fake).download_text("id", max_bytes=3)
        self.assertEqual(1, len(fake.requests))

    def test_default_opener_rejects_api_redirect_without_second_request(self):
        seen = []

        def redirect(handler, request):
            seen.append(request.full_url)
            return wire_response(b"", {"Location": "https://evil.example/steal"},
                                 request.full_url, 302)

        with patch.object(urllib.request, "_opener", None), patch.object(urllib.request.HTTPSHandler, "https_open", redirect):
            with self.assertRaises(TelegramError) as caught:
                BotAPI(TOKEN).send_text(7, "hi")
        self.assertEqual(1, len(seen))
        self.assertTrue(caught.exception.uncertain)
        self.assertIsNone(caught.exception.__cause__)
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_default_opener_rejects_file_redirect_without_second_request(self):
        seen = []

        def respond(handler, request):
            seen.append(request.full_url)
            if len(seen) == 1:
                return wire_response(b'{"ok":true,"result":{"file_path":"a.txt"}}',
                                     {}, request.full_url, 200)
            return wire_response(b"", {"Location": "https://evil.example/steal"},
                                 request.full_url, 302)

        with patch.object(urllib.request, "_opener", None), patch.object(urllib.request.HTTPSHandler, "https_open", respond):
            with self.assertRaises(TelegramError) as caught:
                BotAPI(TOKEN).download_text("id")
        self.assertEqual(2, len(seen))
        self.assertIsNone(caught.exception.__cause__)
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_network_error_is_uncertain_only_for_write_and_does_not_retry(self):
        for method, uncertain in (("getMe", False), ("sendMessage", True)):
            with self.subTest(method=method):
                fake = FakeOpener(URLError("https://api.telegram.org/bot" + TOKEN))
                with self.assertRaises(TelegramError) as caught:
                    BotAPI(TOKEN, opener=fake).request(method)
                self.assertEqual(uncertain, caught.exception.uncertain)
                self.assertEqual(1, len(fake.requests))
                self.assertIsNone(caught.exception.__cause__)
                self.assertNotIn(TOKEN, str(caught.exception))

    def test_malformed_success_is_uncertain_for_write(self):
        for method, uncertain in (("getMe", False), ("sendMessage", True)):
            with self.subTest(method=method):
                with self.assertRaises(TelegramError) as caught:
                    BotAPI(TOKEN, opener=FakeOpener(Response(b'{"ok":true}'))).request(method)
                self.assertEqual(uncertain, caught.exception.uncertain)

    def test_send_text_is_one_request_and_rejects_empty_or_oversized(self):
        fake = FakeOpener(ok({"message_id": 1}))
        api = BotAPI(TOKEN, opener=fake)
        self.assertEqual({"message_id": 1}, api.send_text(7, "chào", reply_markup={"inline_keyboard": []}))
        self.assertEqual({"chat_id": 7, "text": "chào", "reply_markup": {"inline_keyboard": []}}, json.loads(fake.requests[0].data))
        with self.assertRaises(ValueError):
            api.send_text(7, "")
        with self.assertRaises(ValueError):
            api.send_text(7, "😀" * 2049)
        self.assertEqual(1, len(fake.requests))

    def test_document_is_one_multipart_request_with_bytes(self):
        fake = FakeOpener(ok({"message_id": 2}))
        api = BotAPI(TOKEN, opener=fake)
        self.assertEqual({"message_id": 2}, api.send_document(7, "báo cáo.txt", b"hello\n", caption="xong"))
        req = fake.requests[0]
        self.assertEqual("POST", req.get_method())
        self.assertIn("multipart/form-data; boundary=", req.get_header("Content-type"))
        self.assertIn(b'name="chat_id"', req.data)
        self.assertIn(b'name="caption"', req.data)
        self.assertIn('filename="báo cáo.txt"'.encode(), req.data)
        self.assertIn(b"hello\n", req.data)
        self.assertEqual(1, len(fake.requests))

    def test_download_validates_path_size_and_decodes_utf8_sig(self):
        fake = FakeOpener(ok({"file_path": "docs/a.txt", "file_size": 6}), Response(b"\xef\xbb\xbfabc"))
        self.assertEqual("abc", BotAPI(TOKEN, opener=fake).download_text("id"))
        self.assertEqual("https://api.telegram.org/file/bot" + TOKEN + "/docs/a.txt", fake.requests[1].full_url)
        self.assertEqual("GET", fake.requests[1].get_method())
        for bad in ("../a", "/etc/a", "https://evil/a", "a/../b", "a\\b"):
            with self.subTest(path=bad):
                fake = FakeOpener(ok({"file_path": bad, "file_size": 1}))
                with self.assertRaises(TelegramError):
                    BotAPI(TOKEN, opener=fake).download_text("id")
                self.assertEqual(1, len(fake.requests))
        for data, size in ((b"abcdef", 2), (b"\xff", 1)):
            fake = FakeOpener(ok({"file_path": "a.txt", "file_size": size}), Response(data))
            with self.assertRaises(TelegramError):
                BotAPI(TOKEN, opener=fake).download_text("id", max_bytes=3)


class SplitTextTests(unittest.TestCase):
    def test_roundtrips_unicode_without_splitting_character_or_exceeding_utf16_limit(self):
        text = "Xin chào\n😀👍🏽\nKết thúc"
        chunks = split_text(text, limit=5)
        self.assertEqual(text, "".join(chunks))
        self.assertTrue(all(chunk and len(chunk.encode("utf-16-le")) // 2 <= 5 for chunk in chunks))
        self.assertEqual([], split_text(""))
        with self.assertRaises(ValueError):
            split_text("😀", limit=1)


if __name__ == "__main__":
    unittest.main()
