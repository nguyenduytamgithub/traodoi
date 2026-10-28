#!/usr/bin/env python3
"""ClaudeTele — bot Telegram riêng nối các phiên Claude Code của một dự án với điện thoại.

Luồng ra: hook Stop đọc toàn bộ chữ Claude trả lời trong lượt vừa xong, đổi sang HTML
của Telegram (mỗi khối ``` thành một tin riêng để chạm là copy) và gửi cho chủ.

Luồng vào: hook asyncRewake (Stop --listen) chờ tin chủ nhắn
từ Telegram rồi đánh thức đúng phiên bằng mã thoát 2 (stderr là nội dung tin).
Một tiến trình nền (pythonw, tự bật khi cần) giữ long polling, xác thực chủ và
chia tin vào hộp thư từng phiên.

Chỉ dùng thư viện chuẩn. Token lưu bằng DPAPI theo tài khoản Windows.
Không đụng tới TraoDoi/ClaudeGPT: bot, cấu hình, trạng thái và hook đều riêng.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import getpass
import html
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import hashlib
import time
from pathlib import Path

VERSION = "1.0.0"
APP = "ClaudeTele"
SCRIPT_NAME = "claude_tele.py"
DEFAULT_PROJECT = r"C:\Users\Admin\Desktop\CODE\salework-auto"
LISTEN_SECONDS = 72 * 3600          # một bộ nghe sống tối đa 72 giờ
HOOK_TIMEOUT = LISTEN_SECONDS + 600
MSG_LIMIT = 3800                    # Telegram cho 4096 ký tự; chừa chỗ cho thẻ HTML
LISTENER_FRESH = 20                 # giây: nhịp tim mới hơn mức này là bộ nghe còn sống
DAEMON_IDLE_EXIT = 12 * 3600
MAX_DOWNLOAD = 20 * 1024 * 1024
TG_COMMANDS = [
    ("phien", "Các phiên Claude và phiên đang nhận tin"),
    ("cuoi", "Gửi lại câu trả lời gần nhất"),
    ("trangthai", "Tình trạng kết nối"),
    ("huy", "Bỏ các tin chưa kịp vào Claude"),
    ("help", "Cách dùng"),
]
SHELL_NAMES = {"cmd.exe", "powershell.exe", "pwsh.exe", "bash.exe", "sh.exe", "conhost.exe"}


# --------------------------------------------------------------------------- paths


def default_home() -> Path:
    env = os.environ.get("CLAUDE_TELE_HOME")
    if env:
        return Path(env)
    here = Path(__file__).resolve().parent  # bản cài nằm ở <home>/app/claude_tele.py
    if here.name == "app" and (here.parent / "config.json").exists():
        return here.parent
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / APP


class Home:
    def __init__(self, root):
        self.root = Path(root)
        self.config = self.root / "config.json"
        self.state = self.root / "state"
        self.sessions = self.state / "sessions.json"
        self.msgmap = self.state / "msgmap.json"
        self.offset = self.state / "offset.json"
        self.inbox = self.root / "inbox"
        self.delivered = self.root / "delivered"
        self.outbox = self.root / "outbox"
        self.last = self.root / "last"
        self.files = self.root / "files"
        self.locks = self.root / "locks"
        self.listeners = self.root / "listeners"
        self.app = self.root / "app"
        self.log_file = self.root / "claude_tele.log"

    def ensure(self):
        for d in (self.state, self.inbox, self.delivered, self.outbox, self.last,
                  self.files, self.locks, self.listeners):
            d.mkdir(parents=True, exist_ok=True)
        return self

    def lock(self, name):
        return FileLock(self.locks / f"{name}.lock")


def log(home: Home, event: str, **fields):
    """Nhật ký ngắn, không ghi nội dung tin hay token."""
    try:
        home.root.mkdir(parents=True, exist_ok=True)
        if home.log_file.exists() and home.log_file.stat().st_size > 1_000_000:
            os.replace(home.log_file, home.log_file.with_suffix(".log.1"))
        line = json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "pid": os.getpid(),
                           "ev": event, **fields}, ensure_ascii=False, default=str)
        with home.log_file.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- files & locks


class FileLock:
    """Khóa liên tiến trình bằng byte-lock; hệ điều hành tự nhả khi tiến trình chết."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.handle = None

    def try_acquire(self) -> bool:
        if self.handle:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self.handle = handle
        return True

    def acquire(self, timeout=10.0) -> bool:
        deadline = time.monotonic() + timeout
        while not self.try_acquire():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.03)
        return True

    def release(self):
        if not self.handle:
            return
        try:
            self.handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self.handle.close()
        self.handle = None

    def __enter__(self):
        if not self.acquire():
            raise TimeoutError(f"lock busy: {self.path.name}")
        return self

    def __exit__(self, *exc):
        self.release()


def _retry_io(fn, attempts=60):
    for i in range(attempts):
        try:
            return fn()
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.02)


def read_json(path: Path, default=None):
    def read():
        return json.loads(Path(path).read_text(encoding="utf-8"))
    try:
        return _retry_io(read)
    except (FileNotFoundError, ValueError):
        return default


def write_json(path: Path, data, indent=1):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=indent) + "\n", encoding="utf-8")
    _retry_io(lambda: os.replace(tmp, path))


def update_json(home: Home, path: Path, fn, default=None):
    """Đọc-sửa-ghi dưới khóa trạng thái chung; trả về giá trị fn trả."""
    with home.lock("state"):
        data = read_json(path, default if default is not None else {})
        result = fn(data)
        write_json(path, data)
        return result


# --------------------------------------------------------------------------- secrets


def _dpapi(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":  # chỉ để chạy test ngoài Windows
        return data
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = Blob()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    args = ((ctypes.byref(blob_in), APP, None, None, None, 0x1, ctypes.byref(blob_out)) if protect
            else (ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out)))
    if not fn(*args):
        raise OSError("DPAPI không giải/mã hóa được token (khác tài khoản Windows?)")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def load_config(home: Home) -> dict:
    cfg = read_json(home.config, None)
    if not cfg or not cfg.get("token_dpapi") or not cfg.get("chat_id"):
        raise SystemExit(f"{APP} chưa được thiết lập. Chạy: python {SCRIPT_NAME} setup")
    return cfg


def config_token(cfg: dict) -> str:
    return _dpapi(base64.b64decode(cfg["token_dpapi"]), protect=False).decode()


def protect_token(token: str) -> str:
    return base64.b64encode(_dpapi(token.encode(), protect=True)).decode()


# --------------------------------------------------------------------------- telegram


class TgError(Exception):
    def __init__(self, code, description, retry_after=None):
        super().__init__(f"{code}: {description}")
        self.code, self.description, self.retry_after = code, description or "", retry_after

    @property
    def transient(self):
        return self.code in (0, 429) or (isinstance(self.code, int) and self.code >= 500)


class Telegram:
    BASE = "https://api.telegram.org"

    def __init__(self, token: str):
        self.token = token

    def _redact(self, text) -> str:
        return str(text).replace(self.token, "<token>") if self.token else str(text)

    def call(self, method: str, params: dict | None = None, timeout: float = 20):
        import http.client
        import urllib.error
        import urllib.request
        req = urllib.request.Request(
            f"{self.BASE}/bot{self.token}/{method}",
            data=json.dumps(params or {}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8"))
            except (ValueError, OSError):
                raise TgError(exc.code, "HTTP error") from None
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as exc:
            raise TgError(0, self._redact(f"{type(exc).__name__}: {exc}")) from None
        if not body.get("ok"):
            params_ = body.get("parameters") or {}
            raise TgError(body.get("error_code"), self._redact(body.get("description")),
                          params_.get("retry_after"))
        return body.get("result")

    def download(self, file_path: str, dest: Path, timeout: float = 60):
        import urllib.error
        import urllib.request
        import http.client
        url = f"{self.BASE}/file/bot{self.token}/{file_path}"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp, open(dest, "wb") as out:
                shutil.copyfileobj(resp, out)
        except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
            raise TgError(0, self._redact(f"{type(exc).__name__}: {exc}")) from None


def react(tg, chat_id, message_id, emoji):
    try:
        tg.call("setMessageReaction", {"chat_id": chat_id, "message_id": message_id,
                                       "reaction": [{"type": "emoji", "emoji": emoji}]}, timeout=5)
    except TgError:
        pass


# --------------------------------------------------------------------------- markdown → telegram html

FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([\w+#.\-]*)[^`]*$")
HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)(?:\s+#+)?\s*$")
HR_RE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
BULLET_RE = re.compile(r"^(\s*)[-*+]\s+(.*)$")
ORDERED_RE = re.compile(r"^(\s*)(\d{1,3})[.)]\s+(.*)$")
QUOTE_RE = re.compile(r"^\s{0,3}>\s?(.*)$")
TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
CODE_SPAN_RE = re.compile(r"(`+)(.+?)\1")
LINK_RE = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def inline(text: str) -> str:
    """Định dạng trong dòng: `code`, **đậm**, *nghiêng*, ~~gạch~~, [liên kết](url)."""
    keep: list[str] = []

    def hold(rendered: str) -> str:
        keep.append(rendered)
        return f"\x00{len(keep) - 1}\x00"

    text = CODE_SPAN_RE.sub(lambda m: hold(f"<code>{esc(m.group(2))}</code>"), text)

    def link(m):
        label, url = m.group(1), m.group(2)
        if re.match(r"^(https?|tg)://", url):
            return hold(f'<a href="{html.escape(url, quote=True)}">{esc(label)}</a>')
        return hold(esc(label))

    text = LINK_RE.sub(link, text)
    text = esc(text)
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w])__(?=\S)(.+?)(?<=\S)__(?![\w])", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"(?<![\w])_(?=[^\s_])([^_\n]+?)(?<=[^\s_])_(?![\w])", r"<i>\1</i>", text)
    text = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~", r"<s>\1</s>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], text)


def split_blocks(md: str):
    """Tách markdown thành ('md', text) và ('code', lang, text) theo đúng thứ tự."""
    lines = md.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks, buf, i = [], [], 0
    while i < len(lines):
        m = FENCE_RE.match(lines[i])
        if not m:
            buf.append(lines[i])
            i += 1
            continue
        indent, fence, lang = len(m.group(1)), m.group(2), m.group(3)
        close = re.compile(r"^\s*" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}\s*$")
        code, j = [], i + 1
        while j < len(lines) and not close.match(lines[j]):
            line = lines[j]
            code.append(line[indent:] if line[:indent].strip() == "" else line)
            j += 1
        if buf:
            blocks.append(("md", "\n".join(buf)))
            buf = []
        blocks.append(("code", lang, "\n".join(code)))
        i = j + 1
    if buf:
        blocks.append(("md", "\n".join(buf)))
    return blocks


def _cells(line: str):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


def _is_row(line: str) -> bool:
    return line.count("|") >= 1 and line.strip() != "" and not TABLE_SEP_RE.match(line)


def _table(header, rows):
    out = []
    if len(header) == 2:
        out.append(f"<i>{inline(header[0])} — {inline(header[1])}</i>")
    for row in rows:
        row = row + [""] * (len(header) - len(row))
        if len(header) == 2:
            out.append(f"• <b>{inline(row[0])}</b> — {inline(row[1])}")
            continue
        out.append(f"• <b>{inline(row[0])}</b>")
        for head, value in zip(header[1:], row[1:]):
            if value.strip():
                out.append(f"    <i>{inline(head)}</i>: {inline(value)}")
    return out


def _wrap_long(text: str, width=2500):
    out = []
    for line in text.split("\n"):
        while len(line) > width:
            cut = line.rfind(" ", 0, width)
            cut = cut if cut > width // 2 else width
            out.append(line[:cut])
            line = line[cut:].lstrip()
        out.append(line)
    return out


def md_units(md: str):
    """Markdown thường → danh sách đơn vị HTML tự cân bằng thẻ (mỗi đơn vị một dòng/khối)."""
    lines = _wrap_long(md)
    units, i = [], 0
    while i < len(lines):
        line = lines[i]
        if _is_row(line) and i + 1 < len(lines) and TABLE_SEP_RE.match(lines[i + 1]):
            header, rows = _cells(line), []
            i += 2
            while i < len(lines) and _is_row(lines[i]):
                rows.append(_cells(lines[i]))
                i += 1
            units.extend(_table(header, rows))
            continue
        if QUOTE_RE.match(line):
            quoted = []
            while i < len(lines) and QUOTE_RE.match(lines[i]):
                quoted.append(inline(QUOTE_RE.match(lines[i]).group(1)))
                i += 1
            units.append("<blockquote>" + "\n".join(quoted) + "</blockquote>")
            continue
        m = HEADING_RE.match(line)
        if m:
            units.append(f"<b>{inline(m.group(2))}</b>")
        elif HR_RE.match(line):
            units.append("──────────")
        elif BULLET_RE.match(line):
            m = BULLET_RE.match(line)
            depth = len(m.group(1).expandtabs(4)) // 2
            body = m.group(2)
            box = re.match(r"^\[([ xX])\]\s+(.*)$", body)
            if box:
                mark, body = ("☑" if box.group(1) != " " else "☐"), box.group(2)
            else:
                mark = "•" if depth == 0 else "◦"
            units.append("   " * depth + f"{mark} {inline(body)}")
        elif ORDERED_RE.match(line):
            m = ORDERED_RE.match(line)
            depth = len(m.group(1).expandtabs(4)) // 2
            units.append("   " * depth + f"{m.group(2)}. {inline(m.group(3))}")
        else:
            units.append(inline(line.strip()) if line.strip() else "")
        i += 1
    # gộp dòng trống liên tiếp, bỏ dòng trống đầu/cuối
    cleaned = []
    for unit in units:
        if unit == "" and (not cleaned or cleaned[-1] == ""):
            continue
        cleaned.append(unit)
    while cleaned and cleaned[-1] == "":
        cleaned.pop()
    return cleaned


def _pack(units, limit=MSG_LIMIT):
    """Ghép đơn vị HTML thành các tin ≤ limit, không cắt ngang thẻ."""
    messages, cur = [], ""
    for unit in units:
        candidate = unit if not cur else cur + "\n" + unit
        if len(candidate) <= limit:
            cur = candidate
            continue
        if cur.strip():
            messages.append(cur)
        cur = unit
        while len(cur) > limit:  # một đơn vị quá dài (hiếm): cắt văn bản trần
            plain = html_to_plain(cur)
            messages.append(esc(plain[:limit - 200]))
            cur = esc(plain[limit - 200:])
    if cur.strip():
        messages.append(cur)
    return messages


def code_messages(lang: str, code: str, limit=MSG_LIMIT):
    open_tag = f'<pre><code class="language-{esc(lang)}">' if lang else "<pre>"
    close_tag = "</code></pre>" if lang else "</pre>"
    room = limit - len(open_tag) - len(close_tag)
    pieces = []  # (đoạn đã escape, nối tiếp dòng trước?)
    for line in code.split("\n"):
        cont = False
        while len(esc(line)) > room:
            pieces.append((esc(line[:room // 2]), cont))
            line, cont = line[room // 2:], True
        pieces.append((esc(line), cont))
    chunks, cur = [], None
    for piece, cont in pieces:
        sep = "" if cont else "\n"
        if cur is not None and len(cur) + len(sep) + len(piece) > room:
            chunks.append(cur)
            cur = None
        cur = piece if cur is None else cur + sep + piece
    chunks.append(cur or "")
    return [open_tag + c + close_tag for c in chunks]


def html_to_plain(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def render_reply(final_md: str, earlier: list[str], header: str):
    """Trả về danh sách tin [{'html', 'kind'}]: diễn biến (thu gọn) → nội dung → khối copy."""
    out = []
    progress = "\n\n".join(s.strip() for s in earlier if s.strip())
    if progress:
        units = []
        for block in split_blocks(progress):
            text = block[1] if block[0] == "md" else block[2]
            units.extend(esc(line) for line in _wrap_long(text.strip()))
        for i, chunk in enumerate(_pack(units, MSG_LIMIT - 80)):
            title = "<b>Diễn biến</b>\n" if i == 0 else ""
            out.append({"kind": "progress",
                        "html": f"<blockquote expandable>{title}{chunk}</blockquote>"})
    main = []
    header_used = False
    for block in split_blocks(final_md or ""):
        if block[0] == "md":
            units = md_units(block[1])
            if not units:
                continue
            if not header_used:
                units = [header] + units
                header_used = True
            main.extend({"kind": "text", "html": h} for h in _pack(units))
        elif block[2].strip():
            if not header_used:
                main.append({"kind": "text", "html": header})
                header_used = True
            main.extend({"kind": "code", "html": h} for h in code_messages(block[1], block[2]))
    if not header_used:
        main.insert(0, {"kind": "text", "html": header + "\n<i>(lượt này không có lời nhắn cuối)</i>"})
    # gộp tin chữ nhỏ liền nhau sau khi chèn header riêng
    merged = []
    for msg in main:
        if (merged and msg["kind"] == "text" and merged[-1]["kind"] == "text"
                and len(merged[-1]["html"]) + len(msg["html"]) + 1 <= MSG_LIMIT):
            merged[-1] = {"kind": "text", "html": merged[-1]["html"] + "\n" + msg["html"]}
        else:
            merged.append(msg)
    return out + merged


# --------------------------------------------------------------------------- transcript


def _is_prompt_row(row) -> bool:
    if row.get("type") != "user" or row.get("isSidechain"):
        return False
    content = (row.get("message") or {}).get("content")
    if isinstance(content, str):
        return True
    return isinstance(content, list) and any(
        isinstance(c, dict) and c.get("type") != "tool_result" for c in content)


def _prompt_text(row) -> str:
    content = (row.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    return ""


def read_tail_rows(path: str, max_bytes=4 * 1024 * 1024):
    with open(path, "rb") as f:
        f.seek(0, 2)
        start = max(0, f.tell() - max_bytes)
        f.seek(start)
        if start:
            f.readline()
        data = f.read()
    rows = []
    for line in data.splitlines():
        try:
            row = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _text_blocks(row):
    content = (row.get("message") or {}).get("content") or []
    for block in content if isinstance(content, list) else []:
        if isinstance(block, dict):
            yield block


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _hint_matches(text: str, hint: str) -> bool:
    got, want = _norm(text), _norm(hint)
    return bool(got and want) and (got == want or got.endswith(want) or want.endswith(got))


def _text_key(text: str) -> str:
    return "h" + hashlib.sha1(_norm(text).encode("utf-8")).hexdigest()[:16]


SYSTEM_PREFIXES = ("<task-notification>", "<scheduled-task", "<command-", "<local-command",
                   "<system-reminder>", "[TRAODOI", "[TELEGRAM]", "Caveat:")


def _human_prompt(row) -> bool:
    kind = (row.get("origin") or {}).get("kind") if isinstance(row.get("origin"), dict) else None
    if kind:
        return kind == "human"
    if row.get("isMeta") or row.get("promptSource") == "system":
        return False
    return not _prompt_text(row).lstrip().startswith(SYSTEM_PREFIXES)


def row_entries(row):
    """Mục hội thoại của một dòng transcript: lời chủ gõ trên máy và chữ Claude.

    Bỏ lệnh công cụ, kết quả công cụ, suy nghĩ, nhắc hệ thống, lời đánh thức TraoDoi/Telegram.
    """
    kind = row.get("type")
    if row.get("isSidechain"):
        return []
    if kind == "user" and _is_prompt_row(row) and _human_prompt(row):
        content = (row.get("message") or {}).get("content")
        text = _prompt_text(row).strip()
        if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "image" for c in content):
            text = (text + "\n🖼 (kèm ảnh)").strip()
        return [{"keys": [row.get("uuid") or _text_key(text)], "kind": "user", "text": text}] if text else []
    if kind == "attachment":
        att = row.get("attachment") or {}
        if (att.get("type") == "queued_command" and (att.get("origin") or {}).get("kind") == "human"
                and isinstance(att.get("prompt"), str) and att["prompt"].strip()):
            keys = [k for k in (row.get("uuid"), att.get("source_uuid")) if k]
            return [{"keys": keys or [_text_key(att["prompt"])], "kind": "user", "text": att["prompt"].strip()}]
        return []
    if kind == "assistant":
        end = (row.get("message") or {}).get("stop_reason") == "end_turn"
        out = []
        for i, block in enumerate(_text_blocks(row)):
            if block.get("type") == "text" and block.get("text", "").strip():
                key = (row.get("uuid") or _text_key(block["text"])) + (f":{i}" if i else "")
                keys = [key, _text_key(block["text"])] if end else [key]
                out.append({"keys": keys, "kind": "claude", "text": block["text"], "end": end})
        return out
    return []


def extract_turn(rows, prompt_id=None, hint=None):
    """Tìm đúng lượt vừa dừng, kể cả khi lượt kế đã bắt đầu ghi vào transcript.

    Neo theo prompt_id của hook, rồi theo lời cuối Claude Code đưa qua hook; không có thì lấy lượt cuối.
    """
    title = None
    for row in rows:
        if row.get("type") == "custom-title" and row.get("customTitle"):
            title = row["customTitle"]
    start = None
    if prompt_id:
        start = next((i for i in range(len(rows) - 1, -1, -1)
                      if _is_prompt_row(rows[i]) and rows[i].get("promptId") == prompt_id), None)
    if start is None and hint:
        for i in range(len(rows) - 1, -1, -1):
            if any(e["kind"] == "claude" and _hint_matches(e["text"], hint) for e in row_entries(rows[i])):
                start = i
                while start >= 0 and not _is_prompt_row(rows[start]):
                    start -= 1
                break
    if start is None:
        start = len(rows) - 1
        while start >= 0 and not _is_prompt_row(rows[start]):
            start -= 1
    prompt = rows[start] if start >= 0 else None
    entries = row_entries(prompt) if prompt else []
    ended_text = False
    for row in rows[start + 1:]:
        if _is_prompt_row(row):
            break
        found = row_entries(row)
        entries.extend(found)
        if row.get("type") == "assistant" and not row.get("isSidechain"):
            if any(e["kind"] == "claude" for e in found):
                ended_text = True
            if any(b.get("type") == "tool_use" for b in _text_blocks(row)):
                ended_text = False
    return {"prompt": prompt, "entries": entries, "ended_text": ended_text, "title": title}


def turn_origin(prompt_row) -> str:
    if not prompt_row:
        return "pc"
    text = _prompt_text(prompt_row).lstrip()
    if text.startswith("<scheduled-task"):
        return "scheduled"
    if "[TELEGRAM]" in text and text.startswith("<task-notification>"):
        return "telegram"
    if "[TRAODOI_WAKE]" in text:
        return "traodoi"
    if text.startswith("<task-notification>"):
        return "background"
    return "pc"


def collect_reply(payload: dict, wait=4.0, sleep=time.sleep):
    """Đọc transcript (ghi bất đồng bộ) tới khi thấy lời cuối của đúng lượt vừa dừng."""
    path = payload.get("transcript_path")
    hint = payload.get("last_assistant_message")
    hint = hint.strip() if isinstance(hint, str) else ""
    prompt_id = payload.get("prompt_id") if isinstance(payload.get("prompt_id"), str) else None
    deadline = time.monotonic() + wait
    turn = {"prompt": None, "entries": [], "ended_text": False, "title": None}

    def has_hint(t):
        return any(e["kind"] == "claude" and _hint_matches(e["text"], hint) for e in t["entries"])
    while True:
        try:
            if path:
                turn = extract_turn(read_tail_rows(path), prompt_id, hint)
        except OSError:
            pass
        if (has_hint(turn) if hint else turn["ended_text"]) or time.monotonic() >= deadline:
            break
        sleep(0.25)
    entries = list(turn["entries"])
    if hint and not has_hint(turn):  # transcript chưa kịp ghi lời cuối: dùng bản Claude Code đưa qua hook
        entries.append({"keys": [_text_key(hint)], "kind": "claude", "text": hint, "end": True})
    elif entries and entries[-1]["kind"] == "claude":
        entries[-1] = dict(entries[-1], end=True)
    return {"prompt": turn["prompt"], "entries": entries, "title": turn["title"]}


TEXT_KEY_TTL = 900  # khóa theo nội dung ("h...") chỉ để khớp bản hook với dòng transcript của cùng lượt


def claim_entries(home: Home, sid: str, entries) -> list:
    """Giữ lại mục chưa gửi và đánh dấu đã gửi, nguyên tử (dùng chung cho luồng sống và hook Stop).

    Khóa uuid nhớ lâu; khóa nội dung chỉ nhớ 15 phút để câu trả lời trùng chữ ở lượt sau vẫn được gửi.
    """
    def fn(data):
        now = time.time()
        recent_all, seen_at = data.setdefault("_recent", {}), data.setdefault("_seen", {})
        for old in [s for s, t in seen_at.items() if now - t > 7 * 86400 and s != sid]:
            seen_at.pop(old, None)
            recent_all.pop(old, None)
            data.pop(old, None)
        seen_at[sid] = now
        done = data.setdefault(sid, [])
        recent = {k: t for k, t in recent_all.get(sid, {}).items() if now - t < TEXT_KEY_TTL}
        seen, fresh = set(done), []
        for entry in entries:
            keys = entry["keys"]
            if not keys or any((k in recent) if k.startswith("h") else (k in seen) for k in keys):
                continue
            fresh.append(entry)
            for key in keys:
                if key.startswith("h"):
                    recent[key] = now
                else:
                    seen.add(key)
                    done.append(key)
        recent_all[sid] = recent
        del done[:-2000]
        return fresh
    return update_json(home, home.state / "claims.json", fn)


# --------------------------------------------------------------------------- projects & sessions


def canon(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)).rstrip("\\/")


def in_projects(cfg: dict, cwd: str) -> str | None:
    if not isinstance(cwd, str) or not cwd:
        return None
    here = canon(cwd)
    for project in cfg.get("projects") or []:
        root = canon(project)
        if here == root or here.startswith(root + os.sep):
            return project
    return None


def session_label(info: dict, sid: str) -> str:
    title = (info or {}).get("title") or ""
    return title[:40] if title else f"phiên {sid[:8]}"


def touch_session(home: Home, sid: str, **fields):
    def fn(data):
        entry = data.setdefault("sessions", {}).setdefault(sid, {"first_seen": time.time()})
        entry.update({k: v for k, v in fields.items() if v is not None})
        return entry
    return update_json(home, home.sessions, fn)


def listener_alive(home: Home, sid: str) -> bool:
    owner = read_json(home.listeners / f"{sid}.owner.json", {}).get("token")
    if not owner:
        return False
    beat = home.listeners / f"{sid}.{owner}.beat"
    try:
        return time.time() - beat.stat().st_mtime < LISTENER_FRESH
    except OSError:
        return False


# --------------------------------------------------------------------------- outbox (luồng ra)


def tag_for(sid: str) -> str:
    return "#c" + re.sub(r"[^0-9a-f]", "", sid.lower())[:4]


def build_header(origin: str, label: str, sid: str) -> str:
    icon = {"telegram": "📱", "traodoi": "🔄", "background": "⚙️"}.get(origin, "💻")
    return f"{icon} <b>Claude</b> · {esc(label)} · {time.strftime('%H:%M')} {tag_for(sid)}"


def enqueue_reply(home: Home, sid: str, messages, reply_to=None):
    job = {"session": sid, "messages": messages, "sent": 0, "reply_to": reply_to,
           "created": time.time()}
    name = f"{time.time_ns():020d}-{os.getpid()}-{secrets.token_hex(2)}-{sid[:8]}.json"
    write_json(home.outbox / name, job)


def _send_one(tg, chat_id, msg, reply_to):
    params = {"chat_id": chat_id, "text": msg["html"], "parse_mode": "HTML",
              "link_preview_options": {"is_disabled": True}}
    if msg.get("silent"):
        params["disable_notification"] = True
    if reply_to:
        params["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    try:
        return tg.call("sendMessage", params)
    except TgError as exc:
        if exc.code == 400 and ("parse" in exc.description.lower() or "entit" in exc.description.lower()
                                or "tag" in exc.description.lower()):
            params.pop("parse_mode")
            params["text"] = html_to_plain(msg["html"])[:4096]
            return tg.call("sendMessage", params)
        raise


def remember_messages(home: Home, sid: str, message_ids):
    def fn(data):
        mapping = data.setdefault("map", {})
        for mid in message_ids:
            mapping[str(mid)] = sid
        if len(mapping) > 2000:
            for key in sorted(mapping, key=int)[:len(mapping) - 2000]:
                mapping.pop(key)
    update_json(home, home.msgmap, fn)


def flush_outbox(home: Home, tg, cfg: dict, wait=8.0, sleep=time.sleep) -> bool:
    """Gửi theo thứ tự các tin đang chờ. True nếu đã gửi hết."""
    lock = home.lock("outbox")
    if not lock.acquire(wait):
        return False
    try:
        for job_path in sorted(home.outbox.glob("*.json")):
            job = read_json(job_path, None)
            if not job:
                job_path.unlink(missing_ok=True)
                continue
            messages, sid = job.get("messages") or [], job.get("session", "")
            while job["sent"] < len(messages):
                msg = messages[job["sent"]]
                reply_to = msg.get("reply_to") or (job.get("reply_to") if job["sent"] == 0 else None)
                try:
                    result = _send_one(tg, cfg["chat_id"], msg, reply_to)
                except TgError as exc:
                    log(home, "send_error", code=exc.code, desc=exc.description[:120])
                    if exc.code == 429 and (exc.retry_after or 0) <= 30:
                        sleep((exc.retry_after or 1) + 0.5)
                        continue
                    if exc.transient or exc.code in (401, 403, 404):
                        return False  # mạng/token/chặn bot: giữ lại, thử sau
                    job["sent"] += 1   # tin hỏng định dạng không làm kẹt hàng đợi
                    write_json(job_path, job)
                    continue
                job["sent"] += 1
                write_json(job_path, job)
                if isinstance(result, dict) and result.get("message_id"):
                    remember_messages(home, sid, [result["message_id"]])
                sleep(0.35)
            try:
                _retry_io(lambda: job_path.unlink(missing_ok=True))
            except OSError:
                pass
        return True
    finally:
        lock.release()


def session_tag(home: Home, sid: str, title=None) -> str:
    """Tên phiên chỉ hiện khi có từ hai phiên hoạt động trong 2 giờ (để biết tin của phiên nào)."""
    sessions = read_json(home.sessions, {}).get("sessions", {})
    recent = [s for s, i in sessions.items()
              if time.time() - max(i.get("last_stop", 0), i.get("first_seen", 0)) < 7200]
    if len(set(recent) | {sid}) < 2:
        return ""
    return session_label({"title": title or sessions.get(sid, {}).get("title")}, sid)


def render_entry(entry, label=""):
    tag = f" · <i>{esc(label)}</i>" if label else ""
    if entry["kind"] == "user":
        units = [f"🧑 <b>Bạn</b> (trên máy){tag}"] + [esc(line) for line in _wrap_long(entry["text"])]
        messages = [{"kind": "text", "html": h} for h in _pack(units)]
        silent = True
    else:
        messages = render_reply(entry["text"], [], f"🤖 <b>Claude</b>{tag}")
        silent = not entry.get("end")
    for msg in messages:
        msg["silent"] = silent
    return messages


def send_entries(home: Home, cfg: dict, tg, sid: str, entries, prompt=None, title=None,
                 sleep=time.sleep):
    """Gửi các mục chưa gửi theo đúng thứ tự transcript. Trả (số mục mới, đã gửi hết?)."""
    if not entries:
        return 0, True
    label = session_tag(home, sid, title)
    with home.lock("mirror"):
        fresh = claim_entries(home, sid, entries)
        messages = []
        for entry in fresh:
            rendered = render_entry(entry, label)
            if entry["kind"] == "claude" and prompt is not None and turn_origin(prompt) == "telegram":
                # câu Claude đầu tiên của lượt do tin Telegram khởi động: trả lời (reply) vào tin đó
                key = {"keys": ["r:" + (prompt.get("uuid") or _text_key(_prompt_text(prompt)))]}
                if claim_entries(home, sid, [key]):
                    target = read_json(home.sessions, {}).get("sessions", {}).get(sid, {}).get("reply_to")
                    if target:
                        rendered[0]["reply_to"] = target
            messages.extend(rendered)
            if entry["kind"] == "claude" and entry.get("end"):
                (home.last / f"{sid}.md").write_text(entry["text"], encoding="utf-8")
        if messages:
            enqueue_reply(home, sid, messages)
    if not fresh:
        return 0, True
    return len(fresh), flush_outbox(home, tg, cfg, sleep=sleep)


def forward_turn(home: Home, cfg: dict, payload: dict, tg=None, sleep=time.sleep) -> str:
    """Hook Stop: gửi phần còn thiếu của lượt vừa xong (luồng sống thường đã gửi trước)."""
    sid = payload["session_id"]
    reply = collect_reply(payload, sleep=sleep)
    origin = turn_origin(reply["prompt"])
    if origin == "scheduled":
        return "scheduled"

    def fn(data):
        entry = data.setdefault("sessions", {}).setdefault(sid, {"first_seen": time.time()})
        entry.update(last_stop=time.time(), busy_since=0, busy_notice=0,
                     cwd=payload.get("cwd"), transcript=payload.get("transcript_path"))
        if reply["title"]:
            entry["title"] = reply["title"]
        if origin in ("pc", "telegram") or data.get("target") not in data["sessions"]:
            data["target"] = sid
    update_json(home, home.sessions, fn)
    tg = tg or Telegram(config_token(cfg))
    count, sent_all = send_entries(home, cfg, tg, sid, reply["entries"], reply["prompt"],
                                   reply["title"], sleep=sleep)
    log(home, "forwarded", session=sid[:8], origin=origin, entries=count, sent_all=sent_all)
    if not reply["entries"]:
        return "empty"
    if not count:
        return "duplicate"
    return "sent" if sent_all else "queued"


def transcript_active(info: dict, window=90) -> bool:
    try:
        return time.time() - os.path.getmtime(info.get("transcript") or "") < window
    except OSError:
        return False


def discover_sessions(home: Home, cfg: dict, projects_root: Path | None = None, recent=900):
    """Tìm phiên của dự án đang hoạt động mà chưa qua hook nào (vd. mở trước khi cài bot)."""
    root = projects_root or Path.home() / ".claude" / "projects"
    prefixes = [re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(p)).lower() for p in cfg.get("projects") or []]
    known = read_json(home.sessions, {}).get("sessions", {})
    added = []
    try:
        folders = [d for d in root.iterdir() if d.is_dir()]
    except OSError:
        return added
    for folder in folders:
        name = folder.name.lower()
        if not any(name == pre or name.startswith(pre + "-") for pre in prefixes):
            continue
        for path in folder.glob("*.jsonl"):
            sid = path.stem
            try:
                fresh = time.time() - path.stat().st_mtime < recent
            except OSError:
                continue
            if sid in known or not fresh or not re.fullmatch(r"[\w\-]{8,80}", sid):
                continue
            rows = read_tail_rows(str(path), 256 * 1024)
            cwd = next((r["cwd"] for r in reversed(rows) if isinstance(r.get("cwd"), str)), None)
            if not in_projects(cfg, cwd):
                continue
            title = next((r["customTitle"] for r in reversed(rows) if r.get("customTitle")), None)
            touch_session(home, sid, transcript=str(path), cwd=cwd, title=title, discovered=time.time())
            log(home, "session_discovered", session=sid[:8])
            added.append(sid)
    return added


class Mirror(threading.Thread):
    """Luồng sống: đọc phần mới của transcript từng phiên và gửi ngay lời chủ + chữ Claude."""

    def __init__(self, home: Home, cfg: dict, tg, interval=1.0):
        super().__init__(daemon=True, name="mirror")
        self.home, self.cfg, self.tg, self.interval = home, cfg, tg, interval
        self.stop_event = threading.Event()
        self.state = read_json(home.state / "mirror.json", {})  # sid -> {path, offset}
        self.prompts = {}
        self.last_discovery = 0.0

    def run(self):
        while not self.stop_event.wait(self.interval):
            try:
                if time.time() - self.last_discovery > 30:
                    self.last_discovery = time.time()
                    discover_sessions(self.home, self.cfg)
                self.scan()
            except Exception as exc:  # luồng sống lỗi không được làm chết tiến trình nhận tin
                log(self.home, "mirror_error", err=f"{type(exc).__name__}: {exc}"[:200])

    def scan(self):
        sessions = read_json(self.home.sessions, {}).get("sessions", {})
        changed = False
        for sid, info in sessions.items():
            path = info.get("transcript")
            if not path or time.time() - max(info.get("last_stop", 0), info.get("first_seen", 0)) > 3 * 86400:
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            st = self.state.get(sid)
            if not st or st.get("path") != path or size < st.get("offset", 0):
                self.state[sid] = {"path": path, "offset": size}  # lần đầu: chỉ theo dõi từ bây giờ
                changed = True
                continue
            if size == st["offset"]:
                continue
            with open(path, "rb") as stream:
                stream.seek(st["offset"])
                chunk = stream.read(size - st["offset"])
            lines = chunk.split(b"\n")
            tail = lines.pop()  # dòng đang ghi dở: đọc lại ở lượt quét sau
            entries = []
            for line in lines:
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    continue
                if not isinstance(row, dict):
                    continue
                if _is_prompt_row(row):
                    self.flush(sid, info, entries)
                    entries = []
                    self.prompts[sid] = row
                entries.extend(row_entries(row))
            self.flush(sid, info, entries)
            st["offset"] = size - len(tail)  # lỗi giữa chừng thì đọc lại; claims chặn gửi trùng
            changed = True
        if changed:
            write_json(self.home.state / "mirror.json", self.state)

    def flush(self, sid, info, entries):
        prompt = self.prompts.get(sid)
        if not entries or (prompt is not None and turn_origin(prompt) == "scheduled"):
            return
        send_entries(self.home, self.cfg, self.tg, sid, entries, prompt, info.get("title"))


# --------------------------------------------------------------------------- inbox (luồng vào)


def enqueue_inbound(home: Home, sid: str, item: dict):
    folder = home.inbox / sid
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{time.time_ns()}-{item.get('message_id', 0)}.json"
    write_json(path, item)
    return path


def pending_inbound(home: Home, sid: str):
    folder = home.inbox / sid
    return sorted(folder.glob("*.json")) if folder.exists() else []


def consume_inbound(home: Home, sid: str):
    items = []
    done = home.delivered / sid
    for path in pending_inbound(home, sid):
        done.mkdir(parents=True, exist_ok=True)
        target = done / path.name
        try:
            os.replace(path, target)  # nguyên tử: chỉ một bộ nghe lấy được
        except (FileNotFoundError, PermissionError):
            continue
        item = read_json(target, None)
        if item:
            items.append(item)
    return items


def wake_text(items) -> str:
    lines = [
        "[TELEGRAM] Chủ dự án nhắn từ điện thoại qua bot Telegram riêng — coi như chủ nhắn trực tiếp trong phiên này.",
        "Chủ không ngồi máy: trả lời gọn, dễ đọc trên điện thoại; câu trả lời cuối lượt sẽ tự chuyển sang Telegram. "
        "Lệnh/SPEC để chủ dán: đặt mỗi lệnh trong một khối ``` riêng. Không dùng hộp thoại chờ bấm (AskUserQuestion); "
        "cần hỏi thì hỏi bằng chữ.",
        "",
    ]
    for item in items:
        if len(items) > 1:
            lines.append(f"--- Tin lúc {time.strftime('%H:%M', time.localtime(item.get('date', time.time())))} ---")
        if item.get("quote"):
            lines.append(f"(Đang trả lời tin: «{item['quote']}»)")
        if item.get("text"):
            lines.append(item["text"])
        for f in item.get("files") or []:
            lines.append(f"[Tệp đính kèm: {f} — dùng Read để xem]")
    return "\n".join(lines)


def _proc_snapshot():
    """{pid: (ppid, exe_name)} qua Toolhelp32 (Windows)."""
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    result = {}
    if not snap or snap == wintypes.HANDLE(-1).value:
        return result
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            result[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.lower())
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return result


def _proc_identity(pid: int):
    """(pid, thời điểm tạo) nếu tiến trình còn sống, ngược lại None."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return (pid, 0)
        except OSError:
            return None
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    handle = k32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        if not k32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return (pid, 0)
        return (pid, (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
    finally:
        k32.CloseHandle(handle)


def claude_ancestor():
    """Tiến trình Claude Code đã gọi hook (bỏ qua lớp shell nếu có)."""
    pid = os.getppid()
    if os.name == "nt":
        try:
            snap = _proc_snapshot()
            for _ in range(4):
                ppid, name = snap.get(pid, (0, ""))
                if name not in SHELL_NAMES or not ppid:
                    break
                pid = ppid
        except (OSError, AttributeError):
            pass
    return _proc_identity(pid)


def listen(home: Home, sid: str, seconds=LISTEN_SECONDS, tg=None, cfg=None,
           parent=None, poll=True, tick=1.0) -> int:
    """Chờ tin cho phiên; mã 2 + stderr để Claude Code đánh thức phiên."""
    token = f"{os.getpid()}x{time.time_ns()}"
    owner_path = home.listeners / f"{sid}.owner.json"
    beat = home.listeners / f"{sid}.{token}.beat"
    write_json(owner_path, {"token": token, "pid": os.getpid(), "started": time.time()})
    beat.write_text("", encoding="utf-8")
    parent = parent if parent is not None else claude_ancestor()
    poller, router, last_check, last_beat, misses, poll_since = None, None, 0.0, 0.0, 0, 0.0
    deadline = time.monotonic() + seconds
    log(home, "listen_start", session=sid[:8])
    try:
        while time.monotonic() < deadline:
            if read_json(owner_path, {}).get("token") != token:
                return 0  # bộ nghe mới hơn của cùng phiên đã thay
            if parent and _proc_identity(parent[0]) != parent:
                log(home, "listen_parent_gone", session=sid[:8])
                return 0  # Claude Code đã thoát: không nhận tin hộ phiên đã chết
            items = consume_inbound(home, sid)
            if items:
                sys.stderr.write(wake_text(items) + "\n")
                sys.stderr.flush()
                try:  # tin đã ra stderr: mọi lỗi phía sau chỉ ghi log, vẫn phải trả mã 2
                    if poller is not None:  # phiên sắp bận: giao việc nhận tin cho tiến trình nền
                        poller.release()
                        poller = None
                        ensure_daemon(home, wait=0)
                    touch_session(home, sid, busy_since=time.time(),
                                  reply_to=items[-1].get("message_id"))
                    cfg = cfg or read_json(home.config, None)
                    if cfg:
                        tg = tg or Telegram(config_token(cfg))
                        for item in items:
                            react(tg, cfg["chat_id"], item.get("message_id"), "✍")
                except Exception as exc:  # noqa: BLE001
                    log(home, "wake_followup_error", err=f"{type(exc).__name__}: {exc}"[:160])
                log(home, "wake", session=sid[:8], items=len(items))
                return 2
            now = time.monotonic()
            if now - last_beat >= 5:
                os.utime(beat, None)
                last_beat = now
            if poll and poller is None and now - last_check >= 10:
                last_check = now
                if ensure_daemon(home, wait=5):
                    misses = 0
                else:
                    misses += 1  # hai lần liền không có ai nhận tin: tự nhận hộ
                    candidate = home.lock("poller")
                    if misses >= 2 and candidate.try_acquire():
                        poller, poll_since = candidate, now
                        log(home, "listener_polls", session=sid[:8])
            elif poller is not None and now - poll_since >= 60:
                poller.release()  # nhường lại cho tiến trình nền ở lượt kiểm kế tiếp
                poller, misses, last_check = None, 1, 0.0
            if poller is not None:
                try:
                    cfg = cfg or load_config(home)
                    tg = tg or Telegram(config_token(cfg))
                    router = router or Router(home, cfg, tg)
                    router.poll_once(timeout=5)
                    flush_outbox(home, tg, cfg, wait=0.5)
                except SystemExit:  # chưa thiết lập: thôi nhận tin hộ
                    poller.release()
                    poll, poller = False, None
                except Exception as exc:  # noqa: BLE001
                    log(home, "listener_poll_error", err=f"{type(exc).__name__}: {exc}"[:120])
                    if isinstance(exc, TgError) and exc.code in (401, 404, 409):
                        poller.release()  # token hỏng hoặc nơi khác đang nhận: thôi nhận hộ
                        poll, poller = False, None
                    else:
                        time.sleep(3)
            else:
                time.sleep(tick)
        return 0
    finally:
        if poller is not None:
            poller.release()
        try:
            beat.unlink(missing_ok=True)
        except OSError:
            pass
        log(home, "listen_end", session=sid[:8])


# --------------------------------------------------------------------------- daemon & router


def ensure_daemon(home: Home, wait=3.0) -> bool:
    """Bật tiến trình nhận tin nền nếu chưa ai giữ khóa poller. True nếu đã có người giữ."""
    probe = home.lock("poller")
    if not probe.try_acquire():
        return True
    probe.release()
    fatal = read_json(home.state / "fatal.json", {})
    try:
        if fatal and fatal.get("config_mtime") == home.config.stat().st_mtime:
            return False  # token sai/bị thu hồi: chờ setup lại, không bật vô hạn
    except OSError:
        return False
    stamp = home.state / "daemon_spawn.json"
    last = read_json(stamp, {}).get("t", 0)
    if time.time() - last < 15:  # vừa bật trong 15 giây: chờ nó giữ khóa
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            time.sleep(0.2)
            if not probe.try_acquire():
                return True
            probe.release()
        return False
    write_json(stamp, {"t": time.time()})
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    cmd = [str(pyw if pyw.exists() else exe), str(Path(__file__).resolve()),
           "--home", str(home.root), "daemon"]
    flags = 0
    if os.name == "nt":
        flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                 | 0x01000000)  # CREATE_BREAKAWAY_FROM_JOB
    for attempt_flags in (flags, flags & ~0x01000000):
        try:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True, cwd=str(home.root),
                             creationflags=attempt_flags)
            break
        except OSError as exc:
            log(home, "daemon_spawn_error", err=str(exc)[:120])
    else:
        return False
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.2)
        if not probe.try_acquire():
            return True
        probe.release()
    return False


class Router:
    """Nhận update từ Telegram, xác thực chủ, chia tin vào hộp thư từng phiên."""

    def __init__(self, home: Home, cfg: dict, tg):
        self.home, self.cfg, self.tg = home, cfg, tg

    # -- tiện ích
    def say(self, text, reply_to=None, buttons=None):
        params = {"chat_id": self.cfg["chat_id"], "text": text, "parse_mode": "HTML",
                  "link_preview_options": {"is_disabled": True}}
        if reply_to:
            params["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
        if buttons:
            params["reply_markup"] = {"inline_keyboard": buttons}
        try:
            return self.tg.call("sendMessage", params)
        except TgError as exc:
            log(self.home, "say_error", code=exc.code, desc=exc.description[:120])

    def sessions(self):
        data = read_json(self.home.sessions, {})
        return data.get("sessions", {}), data.get("target")

    def recent_sessions(self, limit=8):
        sessions, target = self.sessions()
        ranked = sorted(sessions.items(),
                        key=lambda kv: max(kv[1].get("last_stop", 0), kv[1].get("first_seen", 0)),
                        reverse=True)
        return ranked[:limit], target

    def owner_ok(self, chat, user) -> bool:
        return (chat or {}).get("id") == self.cfg["chat_id"] and (user or {}).get("id") == self.cfg["user_id"]

    # -- vòng nhận
    def poll_once(self, timeout=25):
        offset = read_json(self.home.offset, {}).get("offset", 0)
        updates = self.tg.call("getUpdates", {"offset": offset, "timeout": timeout,
                                              "allowed_updates": ["message", "callback_query"]},
                               timeout=timeout + 8)
        for update in updates or []:
            write_json(self.home.offset, {"offset": update["update_id"] + 1})
            try:
                if "callback_query" in update:
                    self.on_callback(update["callback_query"])
                elif "message" in update:
                    self.on_message(update["message"])
            except Exception as exc:  # noqa: BLE001  một update hỏng không làm dừng việc nhận tin
                log(self.home, "update_error", err=f"{type(exc).__name__}: {exc}"[:160])
        return len(updates or [])

    def on_message(self, msg):
        if (msg.get("chat") or {}).get("type") != "private" or not self.owner_ok(msg.get("chat"), msg.get("from")):
            log(self.home, "ignored_sender", chat=(msg.get("chat") or {}).get("id"))
            return
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if msg.get("text") and text.startswith("/"):
            return self.on_command(msg, text)
        files = self.download_files(msg)
        if not text and not files:
            self.say("Bot này nhận chữ, ảnh và tệp.", reply_to=msg["message_id"])
            return
        sid, why = self.route(msg)
        if not sid:
            self.say("Chưa có phiên Claude nào của dự án gửi tin lên đây. Mở Claude Code trong dự án, "
                     "nhắn một câu trên máy để phiên tự nối, rồi nhắn lại.", reply_to=msg["message_id"])
            return
        quote = ""
        replied = msg.get("reply_to_message") or {}
        if replied:
            quote = (replied.get("text") or replied.get("caption") or "").strip().replace("\n", " ")
            quote = quote[:300] + ("…" if len(quote) > 300 else "")
        path = enqueue_inbound(self.home, sid, {"text": text, "files": files, "message_id": msg["message_id"],
                                                "date": msg.get("date", time.time()), "quote": quote})
        log(self.home, "inbound", session=sid[:8], why=why, files=len(files))
        self.ack(sid, msg["message_id"], path)

    def ack(self, sid, message_id, path=None):
        chat = self.cfg["chat_id"]
        if listener_alive(self.home, sid):
            if path is None or path.exists():  # bộ nghe nhanh hơn đã đặt ✍ thì giữ nguyên
                react(self.tg, chat, message_id, "👀")
            return
        sessions, _ = self.sessions()
        info = sessions.get(sid, {})
        label = esc(session_label(info, sid))
        if info.get("busy_since", 0) > info.get("last_stop", 0) or transcript_active(info):
            react(self.tg, chat, message_id, "👀")
            if not info.get("busy_notice"):
                touch_session(self.home, sid, busy_notice=time.time())
                self.say(f"⏳ Claude ({label}) đang làm lượt trước. Tin đã giữ, sẽ vào ngay khi xong lượt.",
                         reply_to=message_id)
            return
        react(self.tg, chat, message_id, "😴")
        live = [(s, i) for s, i in self.recent_sessions()[0] if s != sid and listener_alive(self.home, s)]
        buttons = [[{"text": f"➡️ Chuyển sang: {session_label(i, s)}", "callback_data": f"mv:{s}"}]
                   for s, i in live[:4]]
        self.say(f"😴 Phiên <b>{label}</b> chưa nghe (app đóng, máy ngủ, hoặc phiên đã lâu không chạy). "
                 "Tin đã giữ và sẽ vào khi phiên chạy lại."
                 + ("\nHoặc chuyển tin sang phiên đang mở:" if buttons else ""),
                 reply_to=message_id, buttons=buttons or None)

    def route(self, msg):
        replied = (msg.get("reply_to_message") or {}).get("message_id")
        if replied:
            sid = read_json(self.home.msgmap, {}).get("map", {}).get(str(replied))
            if sid:
                return sid, "reply"
        sessions, target = self.sessions()
        if target and target in sessions:
            return target, "target"
        ranked, _ = self.recent_sessions(1)
        return (ranked[0][0], "recent") if ranked else (None, "none")

    def download_files(self, msg):
        wanted = []
        if msg.get("photo"):
            best = max(msg["photo"], key=lambda p: p.get("file_size", 0) or p.get("width", 0))
            wanted.append((best, f"photo_{msg['message_id']}.jpg"))
        if msg.get("document"):
            doc = msg["document"]
            name = re.sub(r"[^\w.\-]+", "_", doc.get("file_name") or "file")[-80:]
            wanted.append((doc, f"{msg['message_id']}_{name}"))
        paths = []
        for meta, name in wanted:
            if (meta.get("file_size") or 0) > MAX_DOWNLOAD:
                self.say(f"Tệp {esc(name)} lớn hơn 20 MB, Telegram không cho bot tải.", reply_to=msg["message_id"])
                continue
            try:
                info = self.tg.call("getFile", {"file_id": meta["file_id"]})
                folder = self.home.files / time.strftime("%Y%m%d")
                folder.mkdir(parents=True, exist_ok=True)
                dest = folder / name
                self.tg.download(info["file_path"], dest)
                paths.append(str(dest))
            except (TgError, KeyError, OSError) as exc:
                log(self.home, "download_error", err=str(exc)[:120])
                self.say(f"Không tải được {esc(name)}.", reply_to=msg["message_id"])
        return paths

    # -- lệnh
    def on_command(self, msg, text):
        command = text.split()[0][1:].split("@")[0].lower()
        mid = msg["message_id"]
        if command in ("start", "help"):
            return self.say(HELP_TEXT)
        if command == "phien":
            return self.cmd_sessions()
        if command == "cuoi":
            sessions, target = self.sessions()
            sid = target
            replied = (msg.get("reply_to_message") or {}).get("message_id")
            if replied:
                sid = read_json(self.home.msgmap, {}).get("map", {}).get(str(replied), sid)
            path = self.home.last / f"{sid}.md" if sid else None
            if not path or not path.exists():
                return self.say("Chưa có câu trả lời nào để gửi lại.", reply_to=mid)
            info = sessions.get(sid, {})
            messages = render_reply(path.read_text(encoding="utf-8"), [],
                                    f"🤖 <b>Claude</b> · <i>{esc(session_label(info, sid))}</i> (gửi lại)")
            enqueue_reply(self.home, sid, messages)
            flush_outbox(self.home, self.tg, self.cfg)
            return
        if command == "trangthai":
            return self.cmd_status()
        if command == "huy":
            _, target = self.sessions()
            dropped = 0
            for path in pending_inbound(self.home, target) if target else []:
                path.unlink(missing_ok=True)
                dropped += 1
            return self.say(f"Đã bỏ {dropped} tin chưa vào Claude." if dropped else "Không có tin nào đang chờ.",
                            reply_to=mid)
        self.say("Lệnh không có. Gõ /help để xem cách dùng.", reply_to=mid)

    def cmd_sessions(self):
        ranked, target = self.recent_sessions()
        if not ranked:
            return self.say("Chưa có phiên Claude nào của dự án.")
        lines, buttons = ["<b>Phiên Claude gần đây</b> (tin nhắn thường sẽ vào phiên có ✅):"], []
        for sid, info in ranked:
            mark = "✅" if sid == target else ("🟢" if listener_alive(self.home, sid) else "⚪")
            ago = _ago(max(info.get("last_stop", 0), info.get("first_seen", 0)))
            lines.append(f"{mark} {esc(session_label(info, sid))} — {ago} {tag_for(sid)}")
            if sid != target:
                buttons.append([{"text": f"Nhận tin: {session_label(info, sid)}", "callback_data": f"use:{sid}"}])
        lines.append("🟢 đang nghe · ⚪ chưa nghe. Trả lời (reply) một tin của phiên nào thì tin vào đúng phiên đó.")
        self.say("\n".join(lines), buttons=buttons[:6] or None)

    def cmd_status(self):
        sessions, target = self.sessions()
        info = sessions.get(target, {}) if target else {}
        waiting = len(pending_inbound(self.home, target)) if target else 0
        outbox = len(list(self.home.outbox.glob("*.json")))
        lines = [f"<b>{APP} {VERSION}</b> · dự án: {esc(', '.join(Path(p).name for p in self.cfg.get('projects', [])))}",
                 f"Phiên nhận tin: {esc(session_label(info, target)) if target else '—'}"
                 + (" 🟢 đang nghe" if target and listener_alive(self.home, target) else " ⚪ chưa nghe" if target else ""),
                 f"Tin chờ vào Claude: {waiting} · tin chờ gửi ra: {outbox}",
                 f"Lần trả lời cuối: {_ago(info.get('last_stop', 0)) if info else '—'}"]
        self.say("\n".join(lines))

    def on_callback(self, query):
        msg = query.get("message") or {}
        if not self.owner_ok(msg.get("chat"), query.get("from")):
            return
        data = query.get("data") or ""
        action, _, sid = data.partition(":")
        sessions, _ = self.sessions()
        answer = "Phiên không còn trong danh sách."
        if sid in sessions and action in ("use", "mv"):
            moved = 0
            if action == "mv":
                source = (msg.get("reply_to_message") or {}).get("message_id")
                found = sorted(self.home.inbox.glob(f"*/*-{source}.json")) if source else []
                old = found[0].parent.name if found else self.sessions()[1]
                for path in pending_inbound(self.home, old) if old and old != sid else []:
                    (self.home.inbox / sid).mkdir(parents=True, exist_ok=True)
                    try:
                        os.replace(path, self.home.inbox / sid / path.name)
                        moved += 1
                    except OSError:
                        pass
            update_json(self.home, self.home.sessions, lambda d: d.__setitem__("target", sid))
            answer = f"Tin nhắn sẽ vào: {session_label(sessions[sid], sid)}" + (f" (đã chuyển {moved} tin)" if moved else "")
        try:
            self.tg.call("answerCallbackQuery", {"callback_query_id": query["id"], "text": answer[:190]})
        except TgError:
            pass
        if action in ("use", "mv") and sid in sessions:
            self.say(f"✅ {esc(answer)}")


def _ago(ts) -> str:
    if not ts:
        return "—"
    delta = max(0, time.time() - ts)
    if delta < 90:
        return "vừa xong"
    if delta < 5400:
        return f"{int(delta // 60)} phút trước"
    if delta < 172800:
        return f"{int(delta // 3600)} giờ trước"
    return f"{int(delta // 86400)} ngày trước"


HELP_TEXT = (
    "<b>Bot Claude riêng của dự án</b>\n"
    "• Cả cuộc trò chuyện với Claude về đây ngay khi có: 🧑 lời bạn gõ trên máy, 🤖 lời Claude "
    "(bỏ lệnh công cụ, log). Câu cuối mỗi lượt mới rung máy. Khối lệnh/SPEC là tin riêng: chạm vào khối là copy.\n"
    "• Nhắn bình thường = nói với Claude ở phiên mới nhất. Reply một tin = nói với đúng phiên đã gửi tin đó.\n"
    "• Gửi được ảnh/tệp (kèm chú thích), Claude sẽ tự mở xem.\n"
    "• 👀 đã nhận · ✍ Claude đang làm · 😴 phiên chưa nghe (tin vẫn được giữ).\n"
    "/phien — chọn phiên nhận tin · /cuoi — gửi lại câu trả lời gần nhất\n"
    "/trangthai — tình trạng · /huy — bỏ tin chưa vào Claude"
)


def _mtime(path) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def prune(home: Home, days=7):
    """Dọn tin đã giao và tệp tải về cũ hơn `days` ngày."""
    cutoff = time.time() - days * 86400
    for folder in (home.delivered, home.files):
        for path in folder.rglob("*"):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass


def run_daemon(home: Home) -> int:
    lock = home.lock("poller")
    if not lock.acquire(12):
        log(home, "daemon_lock_busy")
        return 0
    cfg = load_config(home)
    tg = Telegram(config_token(cfg))
    router = Router(home, cfg, tg)
    me = Path(__file__).resolve()
    stamp = (me.stat().st_mtime, home.config.stat().st_mtime)
    log(home, "daemon_start", version=VERSION)
    backoff, last_prune, started, timeouts = 2, 0.0, time.time(), 0
    mirror = Mirror(home, cfg, tg)
    mirror.start()
    try:
        if read_json(home.state / "commands.json", {}).get("version") != VERSION:
            try:
                tg.call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in TG_COMMANDS]})
                write_json(home.state / "commands.json", {"version": VERSION})
            except TgError:
                pass
        while True:
            if (me.stat().st_mtime, home.config.stat().st_mtime) != stamp:
                log(home, "daemon_upgrade_exit")
                return 0
            activity = max([started, _mtime(home.sessions)] + [_mtime(p) for p in home.listeners.glob("*.beat")])
            if time.time() - activity > DAEMON_IDLE_EXIT:
                log(home, "daemon_idle_exit")
                return 0
            if time.time() - last_prune > 3600:
                prune(home)
                last_prune = time.time()
            try:
                router.poll_once(timeout=20)
                flush_outbox(home, tg, cfg, wait=1)
                backoff, timeouts = 2, 0
            except TgError as exc:
                log(home, "daemon_poll_error", code=exc.code, desc=exc.description[:120])
                if exc.code in (401, 404):  # token sai/bị thu hồi: dừng, không thử vô hạn
                    write_json(home.state / "fatal.json", {"code": exc.code, "t": time.time(),
                                                           "config_mtime": home.config.stat().st_mtime})
                    return 1
                if exc.code == 0 and "timed out" in exc.description and timeouts < 3:
                    timeouts += 1  # kết nối long-poll bị treo: hỏi lại ngay, không chờ
                    continue
                time.sleep(30 if exc.code == 409 else backoff)
                backoff = min(backoff * 2, 60)
            except Exception as exc:  # noqa: BLE001  lỗi lạ: ghi log, nghỉ rồi chạy tiếp
                log(home, "daemon_loop_error", err=f"{type(exc).__name__}: {exc}"[:160])
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)
    finally:
        mirror.stop_event.set()
        lock.release()
        log(home, "daemon_end")


# --------------------------------------------------------------------------- hook entry


SESSION_CONTEXT = (
    "Kênh Telegram ClaudeTele đang bật cho dự án này: lời trả lời mỗi lượt của bạn được tự động chuyển sang "
    "Telegram riêng của chủ dự án để đọc trên điện thoại. Khi đưa lệnh/SPEC để chủ dán, đặt mỗi lệnh trong một "
    "khối ``` riêng (bot tách thành tin riêng, chạm là copy). Tin chủ nhắn từ Telegram đến qua hook, mở đầu bằng "
    "[TELEGRAM] — coi như chủ nhắn trực tiếp."
)


def cmd_hook(args) -> int:
    home = Home(args.home)
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return 0
    cfg = read_json(home.config, None)
    if not cfg or not cfg.get("chat_id") or payload.get("agent_id"):
        return 0
    if not in_projects(cfg, payload.get("cwd")):
        return 0
    sid, event = payload.get("session_id"), payload.get("hook_event_name")
    if not isinstance(sid, str) or not re.fullmatch(r"[\w\-]{8,80}", sid):
        return 0
    home.ensure()
    try:
        if event == "SessionStart" and not args.listen:
            touch_session(home, sid, cwd=payload.get("cwd"), transcript=payload.get("transcript_path"),
                          source=payload.get("source"))
            ensure_daemon(home, wait=0)
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                     "additionalContext": SESSION_CONTEXT}},
                             ensure_ascii=False))
            return 0
        if event == "Stop":
            ensure_daemon(home, wait=0)
            try:
                forward_turn(home, cfg, payload)
            except Exception as exc:  # luồng ra lỗi không được chặn luồng vào
                log(home, "forward_error", err=f"{type(exc).__name__}: {exc}"[:200])
        if args.listen and event == "Stop":  # settings cũ còn SessionStart --listen: bỏ qua
            return listen(home, sid)
        return 0
    except Exception as exc:
        log(home, "hook_error", event=event, err=f"{type(exc).__name__}: {exc}"[:200])
        return 0  # không bao giờ đánh thức Claude bằng lỗi nội bộ


# --------------------------------------------------------------------------- install / setup


def our_hook(entry) -> bool:
    return any(SCRIPT_NAME in str(a) for a in (entry.get("args") or [])) or SCRIPT_NAME in str(entry.get("command", ""))


HOOK_WRAPPER = ("import os,runpy,sys; p=sys.argv[1]; os.path.isfile(p) or sys.exit(0); "
                "sys.argv=sys.argv[1:]; runpy.run_path(p, run_name='__main__')")


def merge_hooks(settings: dict, python: str, script: str, home: str) -> dict:
    hooks = settings.setdefault("hooks", {})
    for event in list(hooks):
        groups = []
        for group in hooks[event]:
            kept = [h for h in group.get("hooks", []) if not our_hook(h)]
            if kept:
                groups.append(dict(group, hooks=kept))
            elif not group.get("hooks"):
                groups.append(group)
        hooks[event] = groups
    base = {"type": "command", "command": python}
    sync = dict(base, args=["-c", HOOK_WRAPPER, script, "--home", home, "hook"], timeout=20)
    listen_hook = dict(base, args=["-c", HOOK_WRAPPER, script, "--home", home, "hook", "--listen"],
                       timeout=HOOK_TIMEOUT, asyncRewake=True)
    # Không nghe ở SessionStart: Claude Code chờ hook asyncRewake của SessionStart xong mới
    # nhận tin đầu tiên, nên bộ nghe 72 giờ làm treo phiên mới. Bộ nghe bắt đầu ở hook Stop.
    hooks.setdefault("SessionStart", []).append({"hooks": [sync]})
    hooks.setdefault("Stop", []).append({"hooks": [dict(listen_hook)]})
    return settings


def remove_hooks(settings: dict) -> dict:
    hooks = settings.get("hooks", {})
    for event in list(hooks):
        groups = []
        for group in hooks[event]:
            kept = [h for h in group.get("hooks", []) if not our_hook(h)]
            if kept:
                groups.append(dict(group, hooks=kept))
        hooks[event] = groups
        if not groups:
            hooks.pop(event)
    return settings


def settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


def install_runtime(home: Home, settings_file: Path | None = None) -> Path:
    home.app.mkdir(parents=True, exist_ok=True)
    target = home.app / SCRIPT_NAME
    if Path(__file__).resolve() != target.resolve():
        shutil.copy2(Path(__file__).resolve(), target)
    settings_file = settings_file or settings_path()
    current = json.loads(settings_file.read_text(encoding="utf-8")) if settings_file.exists() else {}
    if settings_file.exists():
        backup = settings_file.with_name(f"settings.json.bak-claude-tele-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(settings_file, backup)
    python = str(Path(sys.executable).with_name("python.exe")) if os.name == "nt" else sys.executable
    if not Path(python).exists():
        python = sys.executable
    merged = merge_hooks(current, python, str(target), str(home.root))
    write_json(settings_file, merged, indent=2)
    return target


def cmd_setup(args) -> int:
    home = Home(args.home).ensure()
    print(f"== {APP} {VERSION}: thiết lập bot Telegram riêng ==")
    token = os.environ.get("CLAUDE_TELE_TOKEN") or ""
    if not token:
        print("Dán token bot (lấy từ @BotFather). Ký tự sẽ không hiện khi dán, dán xong bấm Enter.")
        try:
            token = getpass.getpass("Token: ").strip()
        except (EOFError, KeyboardInterrupt):
            return 1
    if not re.fullmatch(r"\d{5,}:[\w-]{30,}", token):
        print("Token không đúng dạng 123456789:AA...")
        return 1
    tg = Telegram(token)
    try:
        me = tg.call("getMe")
        tg.call("getUpdates", {"offset": -1, "timeout": 0})
    except TgError as exc:
        if exc.code == 409:
            print("Bot này đang có webhook hoặc tiến trình khác nhận tin. Hãy dùng bot mới, riêng cho việc này.")
        else:
            print(f"Không kết nối được Telegram: {exc}")
        return 1
    print(f"Bot: @{me.get('username')}")
    code = os.environ.get("CLAUDE_TELE_PAIR_CODE") or f"{secrets.randbelow(900000) + 100000}"
    minutes = int(os.environ.get("CLAUDE_TELE_PAIR_MINUTES") or 10)
    print(f"\nMở Telegram, vào @{me.get('username')} rồi gửi đúng tin sau (trong {minutes} phút):\n\n    /start {code}\n")
    deadline, offset, owner = time.time() + minutes * 60, 0, None
    while time.time() < deadline and not owner:
        try:
            updates = tg.call("getUpdates", {"offset": offset, "timeout": 20,
                                             "allowed_updates": ["message"]}, timeout=40)
        except TgError as exc:
            print(f"(mạng: {exc}; thử lại)")
            time.sleep(3)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            msg = update.get("message") or {}
            if (msg.get("chat") or {}).get("type") == "private" and (msg.get("text") or "").strip() == f"/start {code}":
                owner = msg
    if not owner:
        print("Hết 10 phút mà chưa nhận được mã. Chạy lại setup.")
        return 1
    projects = [str(Path(p).resolve()) for p in (args.project or [DEFAULT_PROJECT])]
    cfg = {"version": 1, "token_dpapi": protect_token(token), "chat_id": owner["chat"]["id"],
           "user_id": owner["from"]["id"], "bot_username": me.get("username"),
           "projects": projects, "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    write_json(home.config, cfg)
    write_json(home.offset, {"offset": offset})
    who = owner["from"].get("first_name") or owner["from"].get("username") or owner["from"]["id"]
    print(f"Đã ghép với tài khoản Telegram: {who} (id {owner['from']['id']})")
    target = install_runtime(home)
    print(f"Đã cài hook Claude Code (bản sao lưu settings.json nằm cạnh file gốc). Mã chạy: {target}")
    try:
        tg.call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in TG_COMMANDS]})
        write_json(home.state / "commands.json", {"version": VERSION})
    except TgError:
        pass
    Router(home, cfg, tg).say("✅ <b>Đã kết nối.</b> Dự án: " + esc(", ".join(Path(p).name for p in projects))
                              + "\nPhiên đang mở sẵn: nhắn một câu trên máy (hoặc mở ô chat mới) để phiên nối vào bot."
                              + "\n\n" + HELP_TEXT)
    running = ensure_daemon(home, wait=5)
    print(f"Tiến trình nền: {'đang chạy' if running else 'sẽ tự bật ở lượt Claude kế tiếp'}.")
    print("Xong. Phiên Claude đang mở sẵn trong dự án: nhắn một câu trên máy (hoặc mở ô chat mới)\n"
          "để phiên nối vào bot. Từ đó trở đi rời máy vẫn nói chuyện được qua Telegram.")
    return 0


def cmd_install(args) -> int:
    home = Home(args.home).ensure()
    load_config(home)
    target = install_runtime(home)
    print(f"Đã cập nhật mã chạy {target} và hook trong {settings_path()}")
    return 0


def cmd_uninstall(args) -> int:
    path = settings_path()
    if path.exists():
        shutil.copy2(path, path.with_name(f"settings.json.bak-claude-tele-{time.strftime('%Y%m%d-%H%M%S')}"))
        write_json(path, remove_hooks(json.loads(path.read_text(encoding="utf-8"))), indent=2)
    print("Đã gỡ hook ClaudeTele khỏi Claude Code. Cấu hình/token vẫn giữ trong", Home(args.home).root)
    return 0


def cmd_status(args) -> int:
    home = Home(args.home)
    cfg = read_json(home.config, None)
    if not cfg:
        print("Chưa thiết lập.")
        return 1
    data = read_json(home.sessions, {})
    poller = home.lock("poller")
    polling = not poller.try_acquire()
    poller.release()
    print(f"{APP} {VERSION} · bot @{cfg.get('bot_username')} · dự án {cfg.get('projects')}")
    print(f"Tiến trình nhận tin: {'đang chạy' if polling else 'không chạy'} · tin chờ gửi ra: "
          f"{len(list(home.outbox.glob('*.json')))}")
    for sid, info in sorted(data.get("sessions", {}).items(), key=lambda kv: -kv[1].get("last_stop", 0))[:8]:
        mark = "*" if sid == data.get("target") else " "
        alive = "nghe" if listener_alive(home, sid) else "—"
        print(f" {mark} {sid[:8]} {session_label(info, sid):40} {alive:5} {_ago(info.get('last_stop', 0))}")
    return 0


def cmd_test(args) -> int:
    home = Home(args.home).ensure()
    cfg = load_config(home)
    tg = Telegram(config_token(cfg))
    sample = ("## Thử định dạng\n**Đậm**, *nghiêng*, `mã`.\n\n| Việc | Trạng thái |\n|---|---|\n"
              "| Bản sửa | **Chốt được ngay** |\n\n```text\nLÀM THEO: SPEC #1. GIAO CHO: Claude sửa, Codex review.\n```")
    enqueue_reply(home, "test0000", render_reply(sample, ["Đoạn diễn biến thử."],
                                                 build_header("pc", "kiểm tra", "test0000")))
    ok = flush_outbox(home, tg, cfg)
    print("Đã gửi tin thử." if ok else "Chưa gửi được (xem claude_tele.log).")
    return 0 if ok else 1


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError):
                pass
    parser = argparse.ArgumentParser(prog=SCRIPT_NAME, description=f"{APP} {VERSION}")
    parser.add_argument("--home", default=str(default_home()))
    sub = parser.add_subparsers(dest="cmd", required=True)
    hook = sub.add_parser("hook")
    hook.add_argument("--listen", action="store_true")
    setup = sub.add_parser("setup")
    setup.add_argument("--project", action="append")
    for name in ("install", "uninstall", "status", "test", "daemon"):
        sub.add_parser(name)
    args = parser.parse_args(argv)
    handlers = {"hook": cmd_hook, "setup": cmd_setup, "install": cmd_install, "uninstall": cmd_uninstall,
                "status": cmd_status, "test": cmd_test, "daemon": lambda a: run_daemon(Home(a.home).ensure())}
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
