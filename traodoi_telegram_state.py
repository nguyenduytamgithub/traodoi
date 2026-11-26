"""Local Telegram owner state. No network or Telegram action happens here."""

import base64
import binascii
from contextlib import contextmanager
from copy import deepcopy
import ctypes
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading
import time

if os.name == "nt":
    from ctypes import wintypes

from traodoi_bridge import (InvalidStateError, RuntimePaths, canonical_project,
                            read_mapping, session_lock, write_mapping_atomic)
from traodoi_telegram_api import validate_bot_token


_NAME = re.compile(r"[A-Za-z0-9_-]{1,160}\Z")
_DEFAULT_SETTINGS = {"enabled": False, "bot_id": None, "owner_user_id": None,
                     "chat_id": None, "projects": []}
_THREAD_GUARD = threading.Lock()
_THREAD_LOCKS = {}


def _positive_id(value):
    return type(value) is int and value > 0


def _dpapi(data, *, decrypt=False):
    if os.name != "nt":
        raise ValueError("Windows user encryption is unavailable")

    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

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


KEYCHAIN_SERVICE = "TraoDoi Telegram"
# Tests install an in-memory store here; production leaves it None.
SECRET_STORE_OVERRIDE = None


class _DpapiSecretStore:
    """Windows: the protected blob itself lives in telegram/secret.json."""
    record_keys = frozenset({"blob"})

    def save(self, account, secret):
        return {"blob": base64.b64encode(_dpapi(secret)).decode("ascii")}

    def load(self, account, record):
        if not isinstance(record["blob"], str):
            raise ValueError("Invalid stored token")
        return _dpapi(base64.b64decode(record["blob"], validate=True), decrypt=True)

    def delete(self, account, record):
        pass


class _KeychainSecretStore:
    """macOS: the token lives in the login keychain; the file only names it."""
    record_keys = frozenset({"keychain"})

    def __init__(self, service=None):
        self.service = service or KEYCHAIN_SERVICE

    def save(self, account, secret):
        import traodoi_keychain
        traodoi_keychain.set_password(self.service, account, secret)
        return {"keychain": account}

    def load(self, account, record):
        import traodoi_keychain
        if record["keychain"] != account:
            raise ValueError("Stored Telegram token belongs to another home")
        secret = traodoi_keychain.get_password(self.service, account)
        if secret is None:
            raise ValueError("Stored Telegram token is missing from the keychain")
        return secret

    def delete(self, account, record):
        import traodoi_keychain
        traodoi_keychain.delete_password(self.service, account)


def _secret_store():
    if SECRET_STORE_OVERRIDE is not None:
        return SECRET_STORE_OVERRIDE
    if os.name == "nt":
        return _DpapiSecretStore()
    if sys.platform == "darwin":
        return _KeychainSecretStore()
    raise ValueError("No user secret store is available on this platform")


if os.name == "nt":
    class _FindData(ctypes.Structure):
        _fields_ = [
            ("attributes", wintypes.DWORD),
            ("created", wintypes.FILETIME),
            ("accessed", wintypes.FILETIME),
            ("modified", wintypes.FILETIME),
            ("size_high", wintypes.DWORD),
            ("size_low", wintypes.DWORD),
            ("reserved0", wintypes.DWORD),
            ("reserved1", wintypes.DWORD),
            ("name", wintypes.WCHAR * 260),
            ("short_name", wintypes.WCHAR * 14),
        ]

    _find_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _find_first = _find_kernel.FindFirstFileW
    _find_first.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_FindData)]
    _find_first.restype = wintypes.HANDLE
    _find_next = _find_kernel.FindNextFileW
    _find_next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FindData)]
    _find_next.restype = wintypes.BOOL
    _find_close = _find_kernel.FindClose
    _find_close.argtypes = [wintypes.HANDLE]
    _find_close.restype = wintypes.BOOL
    _INVALID_FIND_HANDLE = ctypes.c_void_p(-1).value

    def _windows_record_entries(directory, prefix):
        # Filter in the filesystem. glob()/scandir() enumerate every other prefix too.
        pattern = os.path.abspath(directory / (prefix + "*.json"))
        if not pattern.startswith("\\\\?\\"):
            pattern = "\\\\?\\UNC\\" + pattern[2:] if pattern.startswith("\\\\") else "\\\\?\\" + pattern
        data = _FindData()
        handle = _find_first(pattern, ctypes.byref(data))
        if handle == _INVALID_FIND_HANDLE:
            error = ctypes.get_last_error()
            if error in (2, 3):  # No match or directory not found.
                return {}
            raise ctypes.WinError(error)
        entries = {}
        try:
            while True:
                # Win32 wildcards can also match a file's short 8.3 alias.
                if data.name.startswith(prefix) and data.name.lower().endswith(".json"):
                    if data.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        raise ValueError("Telegram record is a reparse point")
                    mtime = (data.modified.dwHighDateTime << 32) | data.modified.dwLowDateTime
                    size = (data.size_high << 32) | data.size_low
                    created = (data.created.dwHighDateTime << 32) | data.created.dwLowDateTime
                    entries[data.name[:-5]] = (mtime, size, created)
                if not _find_next(handle, ctypes.byref(data)):
                    error = ctypes.get_last_error()
                    if error != 18:  # ERROR_NO_MORE_FILES
                        raise ctypes.WinError(error)
                    return entries
        finally:
            _find_close(handle)


class TelegramStore:
    def __init__(self, home):
        self.home = Path(home)
        self.directory = self.home / "telegram"
        self._paths = RuntimePaths(self.home)
        self._index_lock = threading.Lock()
        self._active_outbox = set()
        self._cached_records = {}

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
        if default is not None and not path.exists():
            return deepcopy(default)
        return read_mapping(path)

    def write(self, name, value):
        if not isinstance(value, dict):
            raise ValueError("Telegram record must be a mapping")
        with self._locked(name):
            write_mapping_atomic(self._path(name), value)
            self._record_changed(name, value)

    def mutate(self, name, fn, default=None):
        with self._locked(name):
            before = deepcopy(self.read(name, default))
            after = fn(before)
            if not isinstance(after, dict):
                raise ValueError("Telegram mutation must return a mapping")
            write_mapping_atomic(self._path(name), after)
            self._record_changed(name, after)
            return deepcopy(after)

    def _record_changed(self, name, value):
        with self._index_lock:
            self._cached_records.pop(name, None)
            if name.startswith("out-"):
                if value.get("status") in ("pending", "sending"):
                    self._active_outbox.add(name)
                else:
                    self._active_outbox.discard(name)

    def load_outbox(self):
        """Scan once under the worker's single-owner lock, before polling starts."""
        with self._index_lock:
            active = [(name, row) for name, row in self.records("out-")
                      if row.get("status") in ("pending", "sending")]
            self._active_outbox = {name for name, _ in active}
            return active

    def active_outbox(self):
        with self._index_lock:
            names = sorted(self._active_outbox)
        return [(name, self.read(name)) for name in names]

    def has_active_outbox(self):
        with self._index_lock:
            return bool(self._active_outbox)

    def records(self, prefix):
        if os.name == "nt":
            return [(name, self.read(name)) for name in self.record_entries(prefix)]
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

    def record_entries(self, prefix):
        """Return sorted names and metadata for read-only view/result detection."""
        self._name(prefix)
        self._check_record_directory()
        if os.name == "nt":
            entries = _windows_record_entries(self.directory, prefix)
        else:
            entries = {}
            for path in self.directory.glob("*.json"):
                if path.stem.startswith(prefix):
                    stamp = self.record_stamp(path.stem)
                    if stamp is not None:
                        entries[path.stem] = stamp
        for name in entries:
            self._name(name)
        if prefix in ("view-", "result-"):
            with self._index_lock:
                for name in self._cached_records.keys() - entries.keys():
                    if name.startswith(prefix):
                        del self._cached_records[name]
        return dict(sorted(entries.items()))

    @staticmethod
    def _is_link(info):
        return stat.S_ISLNK(info.st_mode) or (os.name == "nt" and
            info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)

    def _check_record_directory(self):
        try:
            info = self.directory.lstat()
        except FileNotFoundError:
            return
        if self._is_link(info):
            raise ValueError("Telegram directory is a symlink or reparse point")

    def record_stamp(self, name):
        self._name(name)
        self._check_record_directory()
        try:
            info = (self.directory / (name + ".json")).lstat()
        except FileNotFoundError:
            return None
        if self._is_link(info):
            raise ValueError("Telegram record is a symlink or reparse point")
        return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size

    def read_cached(self, name, stamp):
        """Only for idle synchronization. Caller must treat the returned record as read-only."""
        with self._index_lock:
            if stamp is None:
                self._cached_records.pop(name, None)
                return {}
            entry = self._cached_records.get(name)
            if entry is not None and entry[0] == stamp:
                return entry[1]
            value = self.read(name)
            if value:
                self._cached_records[name] = (stamp, value)
            else:
                self._cached_records.pop(name, None)
            return value

    def remove(self, name):
        with self._locked(name):
            self._path(name).unlink(missing_ok=True)
            self._record_changed(name, {})

    def _secret_account(self):
        # One keychain item per TraoDoi home; the file never holds the token.
        return hashlib.sha256(str(self.home.resolve()).encode("utf-8")).hexdigest()

    def set_token(self, token):
        validate_bot_token(token)
        record = _secret_store().save(self._secret_account(), token.encode("utf-8"))
        self.write("secret", record)

    def get_token(self):
        try:
            if not self._path("secret").exists():
                return None
            value = self.read("secret")
            store = _secret_store()
            if set(value) != store.record_keys:
                raise ValueError("Invalid stored token")
            token = store.load(self._secret_account(), value).decode("utf-8")
            validate_bot_token(token)
            return token
        except (InvalidStateError, ValueError, UnicodeError, binascii.Error, OSError):
            raise ValueError("Stored Telegram token is invalid") from None

    def clear_token(self):
        try:
            value = self.read("secret")
            store = _secret_store()
            if set(value) == store.record_keys:
                store.delete(self._secret_account(), value)
        except (InvalidStateError, ValueError, OSError):
            pass  # Removing the record below still disables the stored token.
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
        return (sender.get("is_bot") is False and _positive_id(sender.get("id"))
                and sender["id"] == settings["owner_user_id"]
                and isinstance(chat, dict) and chat.get("type") == "private"
                and _positive_id(chat.get("id")) and chat["id"] == settings["chat_id"])
