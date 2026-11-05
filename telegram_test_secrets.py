"""Test-only Telegram secret store.

Importing this module (test modules and scripts/run_mac_tests.py do) keeps unit
tests away from the real login keychain on macOS: tokens live in memory, and
any accidental real-keychain store is redirected to the dedicated test service.
"""
import sys

import traodoi_telegram_state as state

TEST_KEYCHAIN_SERVICE = "TraoDoi Telegram Test"


class MemorySecretStore:
    record_keys = frozenset({"keychain"})

    def __init__(self):
        self.items = {}

    def save(self, account, secret):
        self.items[account] = bytes(secret)
        return {"keychain": account}

    def load(self, account, record):
        if record.get("keychain") != account or account not in self.items:
            raise ValueError("Stored Telegram token is missing")
        return self.items[account]

    def delete(self, account, record):
        self.items.pop(account, None)


if sys.platform == "darwin":
    state.KEYCHAIN_SERVICE = TEST_KEYCHAIN_SERVICE
    if state.SECRET_STORE_OVERRIDE is None:
        state.SECRET_STORE_OVERRIDE = MemorySecretStore()
