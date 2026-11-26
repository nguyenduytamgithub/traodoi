"""Small, one-request-at-a-time Telegram Bot API HTTPS transport."""

import json
import math
import re
import secrets
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener


_TOKEN = re.compile(r"\A[0-9]{5,12}:[A-Za-z0-9_-]{30,}\Z")
_METHODS = frozenset({
    "getMe", "getWebhookInfo", "getUpdates", "sendMessage", "sendDocument",
    "getFile", "answerCallbackQuery", "editMessageText", "editMessageReplyMarkup",
})
_READS = frozenset({"getMe", "getWebhookInfo", "getUpdates", "getFile"})
_FILE_LIMIT = 20 * 1024 * 1024
_FILE_METADATA_LIMIT = 64 * 1024


def _read_file_response(response, limit):
    """Read through short chunks, stopping after at most limit + 1 bytes."""
    headers = getattr(response, "headers", None)
    length = headers.get("Content-Length") if headers is not None else None
    if length is not None:
        if not isinstance(length, str) or not re.fullmatch(r"[0-9]+", length) or len(length) > 20:
            raise TelegramError("Invalid Telegram response length")
        if int(length) > limit:
            raise TelegramError("Telegram file exceeds download limit")
    chunks = []
    received = 0
    while received <= limit:
        chunk = response.read(min(65536, limit + 1 - received))
        if not chunk:
            if length is not None and received != int(length):
                raise TelegramError("Telegram file download is incomplete")
            return b"".join(chunks)
        received += len(chunk)
        if received > limit:
            raise TelegramError("Telegram file exceeds download limit")
        chunks.append(chunk)


def _check_file_response(response, expected_url):
    if getattr(response, "status", 200) != 200:
        raise TelegramError("Telegram file download failed")
    geturl = getattr(response, "geturl", None)
    final_url = geturl() if callable(geturl) else None
    if final_url is not None and final_url != expected_url:
        raise TelegramError("Telegram file redirect rejected")


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class TelegramError(Exception):
    """A sanitized Telegram failure; uncertain means a write may have arrived."""

    def __init__(self, message, *, code=None, retry_after=None, uncertain=False):
        super().__init__(message)
        self.code = code if type(code) is int else None
        self.retry_after = _retry_after(retry_after)
        self.uncertain = bool(uncertain)


def _retry_after(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if math.isfinite(value) and value >= 0:
            return value
    return None


def _units(character):
    return len(character.encode("utf-16-le")) // 2


def split_text(text, limit=4000):
    """Split without loss or a UTF-16 code-unit overflow."""
    if not isinstance(text, str) or not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("Invalid text or limit")
    chunks = []
    current = []
    used = 0
    for character in text:
        units = _units(character)
        if units > limit:
            raise ValueError("Limit cannot hold a character")
        if used + units > limit:
            chunks.append("".join(current))
            current = []
            used = 0
        current.append(character)
        used += units
    if current:
        chunks.append("".join(current))
    return chunks


def validate_bot_token(token):
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise ValueError("Invalid bot token")


class BotAPI:
    def __init__(self, token, *, opener=None, timeout=35):
        validate_bot_token(token)
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Invalid timeout")
        self._token = token
        self._opener = opener if opener is not None else build_opener(_RejectRedirects()).open
        self._timeout = timeout

    def _open(self, request, *, method, timeout):
        uncertain = method not in _READS
        try:
            with self._opener(request, timeout=timeout) as response:
                if method == "getFile":
                    _check_file_response(response, request.full_url)
                    return _read_file_response(response, _FILE_METADATA_LIMIT), getattr(response, "status", 200)
                return response.read(), getattr(response, "status", 200)
        except HTTPError as exc:
            status = exc.code
            try:
                body = (_read_file_response(exc, _FILE_METADATA_LIMIT)
                        if method == "getFile" else exc.read())
            except OSError:
                body = b""
            finally:
                exc.close()
            return body, status
        except (URLError, OSError, TimeoutError):
            raise TelegramError("Telegram connection failed", uncertain=uncertain) from None

    def _result(self, body, status, *, method):
        uncertain = method not in _READS
        try:
            payload = json.loads(body)
        except (ValueError, UnicodeError, TypeError):
            raise TelegramError("Malformed Telegram response", code=status if status >= 400 else None,
                                uncertain=uncertain and (status < 400 or status >= 500)) from None
        if not isinstance(payload, dict) or type(payload.get("ok")) is not bool:
            raise TelegramError("Malformed Telegram response", code=status if status >= 400 else None,
                                uncertain=uncertain and (status < 400 or status >= 500))
        if not payload["ok"] or status >= 400:
            code = payload.get("error_code")
            if status in (401, 403, 429):
                code = status
            elif type(code) is not int:
                code = status if status >= 400 else None
            parameters = payload.get("parameters")
            retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None
            raise TelegramError("Telegram API rejected request", code=code,
                                retry_after=retry_after, uncertain=uncertain and status >= 500)
        if "result" not in payload:
            raise TelegramError("Malformed Telegram response", uncertain=uncertain)
        return payload["result"]

    def _post(self, method, body, content_type, *, timeout):
        request = Request("https://api.telegram.org/bot" + self._token + "/" + method,
                          data=body, headers={"Content-Type": content_type}, method="POST")
        raw, status = self._open(request, method=method, timeout=timeout)
        return self._result(raw, status, method=method)

    def request(self, method, parameters=None):
        if method not in _METHODS:
            raise ValueError("Unsupported Telegram method")
        if parameters is None:
            parameters = {}
        if not isinstance(parameters, dict):
            raise ValueError("Invalid Telegram parameters")
        timeout = self._timeout
        if method == "getUpdates":
            poll = parameters.get("timeout", 0)
            if not isinstance(poll, (int, float)) or isinstance(poll, bool) or not math.isfinite(poll) or poll < 0 or poll > 25:
                raise ValueError("Invalid long-poll timeout")
            timeout = max(timeout, poll + 10)
        try:
            body = json.dumps(parameters, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (ValueError, TypeError, UnicodeError):
            raise ValueError("Invalid Telegram parameters") from None
        return self._post(method, body, "application/json; charset=utf-8", timeout=timeout)

    def send_text(self, chat_id, text, reply_markup=None):
        if not isinstance(text, str) or not text or len(text.encode("utf-16-le")) // 2 > 4096:
            raise ValueError("Telegram message must contain at most 4096 UTF-16 units")
        parameters = {"chat_id": chat_id, "text": text}
        if reply_markup is not None:
            parameters["reply_markup"] = reply_markup
        return self.request("sendMessage", parameters)

    def send_document(self, chat_id, filename, content: bytes, caption=""):
        if not isinstance(content, bytes) or not isinstance(filename, str) or not filename or not isinstance(caption, str):
            raise ValueError("Invalid document")
        if any(c in filename for c in ('"', "\r", "\n", "/", "\\")):
            raise ValueError("Invalid document filename")
        boundary = "traodoi-" + secrets.token_hex(16)
        parts = []
        for name, value in (("chat_id", str(chat_id)), ("caption", caption)):
            parts.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n".encode()
                          + value.encode("utf-8") + b"\r\n"))
        parts.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{filename}\"\r\n"
                      "Content-Type: application/octet-stream\r\n\r\n").encode("utf-8") + content + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        return self._post("sendDocument", b"".join(parts),
                          "multipart/form-data; boundary=" + boundary, timeout=self._timeout)

    def download_file(self, file_id, max_bytes=20 * 1024 * 1024):
        """Download opaque bytes from Telegram's fixed host without redirects."""
        if (not isinstance(file_id, str) or not file_id
                or any(ord(character) < 32 or ord(character) == 127 for character in file_id)):
            raise ValueError("Invalid Telegram file identifier")
        if type(max_bytes) is not int or not 1 <= max_bytes <= _FILE_LIMIT:
            raise ValueError("Invalid download limit")
        info = self.request("getFile", {"file_id": file_id})
        if not isinstance(info, dict):
            raise TelegramError("Invalid Telegram file metadata")
        path = info.get("file_path")
        size = info.get("file_size")
        if (not isinstance(path, str) or not path or path.startswith(("/", "\\"))
                or ":" in path or "\\" in path or "?" in path or "#" in path or "%" in path
                or any(ord(character) < 32 or ord(character) == 127 for character in path)
                or any(part in ("", ".", "..") for part in path.split("/"))):
            raise TelegramError("Unsafe Telegram file path")
        if size is not None and (type(size) is not int or size < 0 or size > max_bytes):
            raise TelegramError("Telegram file exceeds download limit")
        try:
            url = "https://api.telegram.org/file/bot" + self._token + "/" + quote(path, safe="/")
        except UnicodeError:
            raise TelegramError("Unsafe Telegram file path") from None
        try:
            with self._opener(Request(url, method="GET"), timeout=self._timeout) as response:
                _check_file_response(response, url)
                content = _read_file_response(response, max_bytes)
        except HTTPError as exc:
            exc.close()
            raise TelegramError("Telegram file download failed") from None
        except (URLError, OSError, TimeoutError):
            raise TelegramError("Telegram file download failed") from None
        if size is not None and len(content) != size:
            raise TelegramError("Telegram file size does not match metadata")
        return content

    def download_text(self, file_id, max_bytes=1048576):
        content = self.download_file(file_id, max_bytes=max_bytes)
        try:
            return content.decode("utf-8-sig", errors="strict")
        except UnicodeError:
            raise TelegramError("Telegram file is not UTF-8 text") from None
