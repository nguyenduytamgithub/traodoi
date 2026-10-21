"""macOS login keychain generic passwords via Security.framework (ctypes only).

Secrets stay inside this process: nothing is passed through argv, a shell or a
log. Only the generic-password class is used, keyed by (service, account).
"""
from __future__ import annotations

import ctypes
from ctypes import POINTER, byref, c_bool, c_char_p, c_int32, c_long, c_uint32, c_void_p

_UTF8 = 0x08000100
ERR_SUCCESS = 0
ERR_DUPLICATE = -25299
ERR_NOT_FOUND = -25300


class KeychainError(OSError):
    def __init__(self, status, action):
        super().__init__(status, f"Keychain {action} failed (OSStatus {status})")
        self.status = status


class _Api:
    def __init__(self):
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        sec = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
        signatures = (
            (cf.CFStringCreateWithBytes, [c_void_p, c_char_p, c_long, c_uint32, c_bool], c_void_p),
            (cf.CFDataCreate, [c_void_p, c_char_p, c_long], c_void_p),
            (cf.CFDataGetLength, [c_void_p], c_long),
            (cf.CFDataGetBytePtr, [c_void_p], c_void_p),
            (cf.CFDictionaryCreate, [c_void_p, POINTER(c_void_p), POINTER(c_void_p), c_long,
                                     c_void_p, c_void_p], c_void_p),
            (cf.CFRelease, [c_void_p], None),
            (sec.SecItemAdd, [c_void_p, POINTER(c_void_p)], c_int32),
            (sec.SecItemUpdate, [c_void_p, c_void_p], c_int32),
            (sec.SecItemCopyMatching, [c_void_p, POINTER(c_void_p)], c_int32),
            (sec.SecItemDelete, [c_void_p], c_int32),
        )
        for function, arguments, result in signatures:
            function.argtypes = arguments
            function.restype = result
        self.cf, self.sec = cf, sec
        self.key_callbacks = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
        self.value_callbacks = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
        constant = lambda library, name: c_void_p.in_dll(library, name).value
        self.k = {name: constant(sec, name) for name in (
            "kSecClass", "kSecClassGenericPassword", "kSecAttrService", "kSecAttrAccount",
            "kSecAttrLabel", "kSecValueData", "kSecReturnData", "kSecMatchLimit",
            "kSecMatchLimitOne")}
        self.k["kCFBooleanTrue"] = constant(cf, "kCFBooleanTrue")

    def string(self, text):
        raw = text.encode("utf-8")
        return self.cf.CFStringCreateWithBytes(None, raw, len(raw), _UTF8, False)

    def data(self, raw):
        return self.cf.CFDataCreate(None, raw, len(raw))

    def dictionary(self, pairs):
        keys = (c_void_p * len(pairs))(*(key for key, _ in pairs))
        values = (c_void_p * len(pairs))(*(value for _, value in pairs))
        return self.cf.CFDictionaryCreate(None, keys, values, len(pairs),
                                          self.key_callbacks, self.value_callbacks)


_API = None


def _api():
    global _API
    if _API is None:
        _API = _Api()
    return _API


class _Owned:
    """Release every CoreFoundation object created for one call."""

    def __init__(self, api):
        self.api, self.items = api, []

    def __call__(self, reference):
        if not reference:
            raise KeychainError(-1, "allocation")
        self.items.append(reference)
        return reference

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        for reference in reversed(self.items):
            self.api.cf.CFRelease(reference)


def _identity(api, own, service, account):
    k = api.k
    return [(k["kSecClass"], k["kSecClassGenericPassword"]),
            (k["kSecAttrService"], own(api.string(service))),
            (k["kSecAttrAccount"], own(api.string(account)))]


def set_password(service: str, account: str, secret: bytes) -> None:
    api = _api()
    with _Owned(api) as own:
        identity = _identity(api, own, service, account)
        value = own(api.data(secret))
        query = own(api.dictionary(identity))
        update = own(api.dictionary([(api.k["kSecValueData"], value)]))
        status = api.sec.SecItemUpdate(query, update)
        if status == ERR_NOT_FOUND:
            label = own(api.string(service))
            item = own(api.dictionary(identity + [(api.k["kSecAttrLabel"], label),
                                                  (api.k["kSecValueData"], value)]))
            status = api.sec.SecItemAdd(item, None)
        if status != ERR_SUCCESS:
            raise KeychainError(status, "write")


def get_password(service: str, account: str) -> bytes | None:
    api = _api()
    with _Owned(api) as own:
        k = api.k
        query = own(api.dictionary(_identity(api, own, service, account) + [
            (k["kSecReturnData"], k["kCFBooleanTrue"]),
            (k["kSecMatchLimit"], k["kSecMatchLimitOne"])]))
        result = c_void_p()
        status = api.sec.SecItemCopyMatching(query, byref(result))
        if status == ERR_NOT_FOUND:
            return None
        if status != ERR_SUCCESS or not result.value:
            raise KeychainError(status, "read")
        own(result.value)
        size = api.cf.CFDataGetLength(result.value)
        return ctypes.string_at(api.cf.CFDataGetBytePtr(result.value), size)


def delete_password(service: str, account: str) -> bool:
    api = _api()
    with _Owned(api) as own:
        status = api.sec.SecItemDelete(own(api.dictionary(_identity(api, own, service, account))))
        if status == ERR_NOT_FOUND:
            return False
        if status != ERR_SUCCESS:
            raise KeychainError(status, "delete")
        return True
