"""Local Telegram owner state. No network or Telegram action happens here."""

import base64
import binascii
from contextlib import contextmanager
from copy import deepcopy
import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import re
import secrets
import threading
import time

from traodoi_bridge import (InvalidStateError, RuntimePaths, canonical_project,
                            read_mapping, session_lock, write_mapping_atomic)
from traodoi_telegram_api import BotAPI


_NAME = re.compile(r"[A-Za-z0-9_-]{1,160}\Z")
_DEFAULT_SETTINGS = {"enabled": False, "bot_id": None, "owner_user_id": None,
                     "chat_id": None, "projects": []}
_THREAD_GUARD = threading.Lock()
_THREAD_LOCKS = {}


def _positive_id(value):
    return type(value) is int and value > 0


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _dpapi(data, *, decrypt=False):
    if os.name != "nt":
        raise ValueError("Windows user encryption is unavailable")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = ([ctypes.POINTER(_DataBlob), ctypes.POINTER(ctypes.c_wchar_p),
                           ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                           wintypes.DWORD, ctypes.POINTER(_DataBlob)] if decrypt else
                          [ctypes.POINTER(_DataBlob), ctypes.c_wchar_p,
                           ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                           wintypes.DWORD, ctypes.POINTER(_DataBlob)])
    operation.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    source = ctypes.create_string_buffer(data)
    incoming = _DataBlob(len(data), ctypes.cast(source, ctypes.POINTER(ctypes.c_byte)))
    outgoing = _DataBlob()
    flags = 0x1  # CRYPTPROTECT_UI_FORBIDDEN; no LOCAL_MACHINE scope.
    try:
        if decrypt:
            ok = operation(ctypes.byref(incoming), None, None, None, None, flags, ctypes.byref(outgoing))
        else:
            ok = operation(ctypes.byref(incoming), None, None, None, None, flags, ctypes.byref(outgoing))
        if not ok:
            raise ValueError("Token protection failed")
        return ctypes.string_at(outgoing.pbData, outgoing.cbData)
    finally:
        if outgoing.pbData:
            kernel.LocalFree(ctypes.cast(outgoing.pbData, ctypes.c_void_p))


class TelegramStore:
    def __init__(self, home):
        self.home = Path(home)
        self.directory = self.home / "telegram"
        self._paths = RuntimePaths(self.home)

    @staticmethod
    def _name(name):
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("Invalid Telegram record name")
        return name

    def _path(self, name):
        self._name(name)
        if self.directory.is_symlink():
            raise ValueError("Telegram directory is a symlink")
        path = self.directory / (name + ".json")
        if path.is_symlink():
            raise ValueError("Telegram record is a symlink")
        return path

    @contextmanager
    def _locked(self, name):
        self._name(name)
        key = str(self.home.resolve()) + ":" + name
        with _THREAD_GUARD:
            thread_lock = _THREAD_LOCKS.setdefault(key, threading.Lock())
        deadline = time.monotonic() + 3
        if not thread_lock.acquire(timeout=3):
            raise OSError("Telegram record lock timed out")
        holder = None
        try:
            while holder is None:
                holder = session_lock(self._paths, "telegram:" + key)
                if holder is None:
                    if time.monotonic() >= deadline:
                        raise OSError("Telegram record lock timed out")
                    time.sleep(0.01)
            yield
        finally:
            if holder is not None:
                holder.close()
            thread_lock.release()

    def read(self, name, default=None):
        path = self._path(name)
        if not path.exists():
            return {} if default is None else deepcopy(default)
        return read_mapping(path)

    def write(self, name, value):
        if not isinstance(value, dict):
            raise ValueError("Telegram record must be a mapping")
        with self._locked(name):
            write_mapping_atomic(self._path(name), value)

    def mutate(self, name, fn, default=None):
        with self._locked(name):
            before = deepcopy(self.read(name, default))
            after = fn(before)
            if not isinstance(after, dict):
                raise ValueError("Telegram mutation must return a mapping")
            write_mapping_atomic(self._path(name), after)
            return deepcopy(after)

    def records(self, prefix):
        self._name(prefix)
        if self.directory.is_symlink():
            raise ValueError("Telegram directory is a symlink")
        if not self.directory.exists():
            return []
        result = []
        for path in sorted(self.directory.glob("*.json"), key=lambda p: p.name):
            if not path.stem.startswith(prefix):
                continue
            self._name(path.stem)
            result.append((path.stem, self.read(path.stem)))
        return result

    def remove(self, name):
        with self._locked(name):
            self._path(name).unlink(missing_ok=True)

    def set_token(self, token):
        BotAPI(token)  # Syntax only; construction performs no request.
        blob = base64.b64encode(_dpapi(token.encode("utf-8"))).decode("ascii")
        self.write("secret", {"blob": blob})

    def get_token(self):
        try:
            if not self._path("secret").exists():
                return None
            value = self.read("secret")
            if set(value) != {"blob"} or not isinstance(value["blob"], str):
                raise ValueError("Invalid stored token")
            data = base64.b64decode(value["blob"], validate=True)
            token = _dpapi(data, decrypt=True).decode("utf-8")
            BotAPI(token)
            return token
        except (InvalidStateError, ValueError, UnicodeError, binascii.Error, OSError):
            raise ValueError("Stored Telegram token is invalid") from None

    def clear_token(self):
        self.remove("secret")

    def _validated_settings(self, value, *, require_token):
        if not isinstance(value, dict) or set(value) != set(_DEFAULT_SETTINGS):
            raise ValueError("Invalid Telegram settings")
        if type(value["enabled"]) is not bool:
            raise ValueError("Invalid Telegram settings")
        for field in ("bot_id", "owner_user_id", "chat_id"):
            if value[field] is not None and not _positive_id(value[field]):
                raise ValueError("Invalid Telegram settings")
        projects = value["projects"]
        if not isinstance(projects, list) or any(not isinstance(p, str) for p in projects):
            raise ValueError("Invalid Telegram settings")
        try:
            canonical = [canonical_project(p) for p in projects]
        except (InvalidStateError, ValueError, OSError):
            raise ValueError("Invalid Telegram project") from None
        if len(set(canonical)) != len(canonical):
            raise ValueError("Duplicate Telegram project")
        result = {**value, "projects": canonical}
        if result["enabled"]:
            if not all(_positive_id(result[f]) for f in ("bot_id", "owner_user_id", "chat_id")):
                raise ValueError("Telegram owner settings incomplete")
            if require_token and self.get_token() is None:
                raise ValueError("Telegram token missing")
        return result

    def settings(self):
        value = self.read("settings", _DEFAULT_SETTINGS)
        return self._validated_settings(value, require_token=False)

    def save_settings(self, value):
        with self._locked("settings"):
            result = self._validated_settings(value, require_token=True)
            write_mapping_atomic(self._path("settings"), result)
            return deepcopy(result)

    def begin_pairing(self, now=None):
        now = time.time() if now is None else now
        code = f"{secrets.randbelow(100000000):08d}"
        self.write("pairing", {"code_hash": hashlib.sha256(code.encode()).hexdigest(),
                               "expires_at": now + 300, "attempts": 0, "pending": None})
        return code

    def offer_pairing(self, code, user_id, chat_id, *, private=True, now=None):
        if private is not True or not _positive_id(user_id) or not _positive_id(chat_id):
            return False
        now = time.time() if now is None else now
        with self._locked("pairing"):
            state = self.read("pairing")
            if (not state or not isinstance(code, str) or not isinstance(state.get("expires_at"), (int, float))
                    or now >= state["expires_at"] or state.get("pending") is not None
                    or type(state.get("attempts")) is not int or state["attempts"] >= 10
                    or not isinstance(state.get("code_hash"), str)):
                return False
            if not secrets.compare_digest(hashlib.sha256(code.encode()).hexdigest(), state["code_hash"]):
                state["attempts"] += 1
                write_mapping_atomic(self._path("pairing"), state)
                return False
            state["code_hash"] = None
            state["pending"] = {"user_id": user_id, "chat_id": chat_id}
            write_mapping_atomic(self._path("pairing"), state)
            return True

    def pairing_candidate(self):
        state = self.read("pairing")
        pending = state.get("pending")
        if (isinstance(state.get("expires_at"), (int, float)) and time.time() < state["expires_at"]
                and isinstance(pending, dict) and set(pending) == {"user_id", "chat_id"}
                and all(_positive_id(pending[k]) for k in pending)):
            return deepcopy(pending)
        return None

    def confirm_pairing(self, user_id, chat_id, now=None):
        now = time.time() if now is None else now
        with self._locked("pairing"):
            state = self.read("pairing")
            if (not _positive_id(user_id) or not _positive_id(chat_id)
                    or not isinstance(state.get("expires_at"), (int, float))
                    or now >= state["expires_at"]
                    or state.get("pending") != {"user_id": user_id, "chat_id": chat_id}):
                raise ValueError("No matching pending Telegram pairing")
            with self._locked("settings"):
                current = self.settings()
                updated = {**current, "owner_user_id": user_id, "chat_id": chat_id, "enabled": False}
                write_mapping_atomic(self._path("settings"), updated)
            self._path("pairing").unlink(missing_ok=True)
            return updated

    def cancel_pairing(self):
        self.remove("pairing")

    def authorized(self, update):
        settings = self.settings()
        if not settings["enabled"] or not isinstance(update, dict):
            return False
        if "message" in update:
            message = update.get("message")
            sender = message.get("from") if isinstance(message, dict) else None
        else:
            callback = update.get("callback_query")
            if not isinstance(callback, dict):
                return False
            sender = callback.get("from")
            message = callback.get("message")
        if not isinstance(sender, dict) or not isinstance(message, dict):
            return False
        chat = message.get("chat")
        return (sender.get("is_bot") is not True and _positive_id(sender.get("id"))
                and sender["id"] == settings["owner_user_id"]
                and isinstance(chat, dict) and chat.get("type") == "private"
                and _positive_id(chat.get("id")) and chat["id"] == settings["chat_id"])
