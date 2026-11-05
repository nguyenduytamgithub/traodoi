import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

import telegram_test_secrets
import traodoi_telegram_state
from traodoi_telegram_state import TelegramStore
from traodoi_bridge import InvalidStateError


TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"


class TelegramStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.store = TelegramStore(self.home)

    def test_records_are_atomic_validated_and_enumerated(self):
        self.assertEqual({}, self.store.read("absent"))
        self.assertFalse((self.home / "telegram").exists())
        self.store.write("queue-a", {"n": 1})
        self.store.mutate("queue-a", lambda old: {"n": old["n"] + 1})
        self.store.write("other", {"n": 9})
        self.assertEqual([("queue-a", {"n": 2})], self.store.records("queue"))
        self.assertEqual({"n": 2}, json.loads((self.home / "telegram" / "queue-a.json").read_text()))
        self.store.remove("queue-a")
        self.assertEqual({}, self.store.read("queue-a"))
        for name in ("../secret", "a/b", "", "a.json"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.store.read(name)
        (self.home / "telegram" / "broken.json").write_text("[1]", encoding="utf-8")
        with self.assertRaises(InvalidStateError):
            self.store.read("broken")
        with self.assertRaises(InvalidStateError):
            self.store.records("broken")

    def test_mutate_concurrent_and_exception_does_not_leak_lock(self):
        failures = []
        def increment():
            try:
                for _ in range(30):
                    self.store.mutate("counter", lambda d: {"n": d.get("n", 0) + 1})
            except Exception as exc:
                failures.append(exc)
        workers = [threading.Thread(target=increment) for _ in range(4)]
        for worker in workers: worker.start()
        for worker in workers: worker.join()
        self.assertFalse(failures)
        self.assertEqual(120, self.store.read("counter")["n"])
        with self.assertRaises(ZeroDivisionError):
            self.store.mutate("counter", lambda _: 1 / 0)
        self.assertEqual(121, self.store.mutate("counter", lambda d: {"n": d["n"] + 1})["n"])

    def test_symlink_records_are_rejected(self):
        outside = self.home / "outside.json"
        outside.write_text('{"safe":true}', encoding="utf-8")
        self.store.directory.mkdir()
        try:
            (self.store.directory / "queue-link.json").symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"Symlink creation unavailable: {exc.winerror if os.name == 'nt' else exc.errno}")
        with self.assertRaises(ValueError):
            self.store.read("queue-link")
        with self.assertRaises(ValueError):
            self.store.records("queue")
        (self.store.directory / "queue-link.json").unlink()
        self.store.directory.rmdir()
        self.store.directory.symlink_to(self.home, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.store.read("outside")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_token_roundtrip_and_corrupt_blob(self):
        self.store.set_token(TOKEN)
        self.assertEqual(TOKEN, self.store.get_token())
        secret = (self.home / "telegram" / "secret.json").read_text()
        self.assertNotIn(TOKEN, secret)
        self.assertNotIn(TOKEN, repr(self.store.settings()))
        self.store.write("secret", {"blob": "not base64!"})
        with self.assertRaises(ValueError) as error:
            self.store.get_token()
        self.assertNotIn("not base64", str(error.exception))
        (self.home / "telegram" / "secret.json").write_text("[1]", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.get_token()
        self.store.write("secret", {})
        with self.assertRaises(ValueError):
            self.store.get_token()
        self.store.clear_token()
        self.assertIsNone(self.store.get_token())

    @unittest.skipUnless(sys.platform == "darwin", "macOS Keychain record")
    def test_macos_token_lives_in_secret_store_not_in_files(self):
        secrets = traodoi_telegram_state.SECRET_STORE_OVERRIDE
        self.assertIsInstance(secrets, telegram_test_secrets.MemorySecretStore)
        self.store.set_token(TOKEN)
        self.assertEqual(TOKEN, self.store.get_token())
        record = json.loads((self.home / "telegram" / "secret.json").read_text())
        self.assertEqual({"keychain"}, set(record))
        self.assertEqual(64, len(record["keychain"]))
        self.assertEqual(TOKEN.encode(), secrets.items[record["keychain"]])
        for path in (self.home / "telegram").iterdir():
            self.assertNotIn(TOKEN, path.read_text(encoding="utf-8"))
        other = TelegramStore(self.home / "other-home")
        self.assertIsNone(other.get_token())
        self.store.write("secret", {"keychain": "0" * 64})
        with self.assertRaises(ValueError):
            self.store.get_token()
        self.store.write("secret", {"blob": "AAAA"})
        with self.assertRaises(ValueError):
            self.store.get_token()
        self.store.set_token(TOKEN)
        self.store.clear_token()
        self.assertIsNone(self.store.get_token())
        self.assertNotIn(record["keychain"], secrets.items)

    @unittest.skipUnless(sys.platform == "darwin" and os.environ.get("TRAODOI_TEST_KEYCHAIN") == "1",
                         "writes the real login keychain under the test service; opt in explicitly")
    def test_real_keychain_roundtrip_under_test_service(self):
        import traodoi_keychain as keychain
        service = telegram_test_secrets.TEST_KEYCHAIN_SERVICE
        account = "integration-" + os.urandom(8).hex()
        self.addCleanup(keychain.delete_password, service, account)
        self.assertIsNone(keychain.get_password(service, account))
        keychain.set_password(service, account, TOKEN.encode())
        self.assertEqual(TOKEN.encode(), keychain.get_password(service, account))
        keychain.set_password(service, account, b"updated")
        self.assertEqual(b"updated", keychain.get_password(service, account))
        self.assertTrue(keychain.delete_password(service, account))
        self.assertIsNone(keychain.get_password(service, account))
        self.assertFalse(keychain.delete_password(service, account))
        real = traodoi_telegram_state._KeychainSecretStore(service)
        record = real.save(account, TOKEN.encode())
        self.assertEqual(TOKEN.encode(), real.load(account, record))
        real.delete(account, record)
        self.assertIsNone(keychain.get_password(service, account))

    def test_settings_require_token_owner_and_canonical_projects(self):
        project = self.home / "project"
        project.mkdir()
        self.assertFalse(self.store.settings()["enabled"])
        with self.assertRaises(ValueError):
            self.store.save_settings({"enabled": True, "bot_id": 123, "owner_user_id": 1, "chat_id": 2, "projects": []})
        self.store.set_token(TOKEN)
        base = {"enabled": True, "bot_id": 123, "owner_user_id": 1, "chat_id": 2, "projects": [str(project)]}
        saved = self.store.save_settings(base)
        self.assertEqual(os.path.normcase(str(project.resolve())), saved["projects"][0])
        self.assertTrue(self.store.settings()["enabled"])
        for change in ({"bot_id": True}, {"projects": [str(project), str(project)]}, {"extra": 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.store.save_settings({**base, **change})
        self.assertTrue(self.store.settings()["enabled"])
        with self.assertRaises(ValueError):
            self.store.save_settings({**base, "projects": [str(self.home / "missing")]})
        self.assertTrue(self.store.settings()["enabled"])

    def test_pairing_requires_local_confirmation_and_expires(self):
        code = self.store.begin_pairing(now=100)
        self.assertNotIn(code, (self.home / "telegram" / "pairing.json").read_text())
        self.assertFalse(self.store.offer_pairing("wrong", 5, 8, now=101))
        self.assertFalse(self.store.offer_pairing(code, 5, 8, private=False, now=101))
        self.assertTrue(self.store.offer_pairing(code, 5, 8, now=102))
        self.assertFalse(self.store.offer_pairing(code, 6, 9, now=103))
        with self.assertRaises(ValueError):
            self.store.confirm_pairing(6, 9, now=104)
        updated = self.store.confirm_pairing(5, 8, now=104)
        self.assertEqual(5, updated["owner_user_id"])
        self.assertFalse(updated["enabled"])
        self.assertIsNone(self.store.pairing_candidate())
        code = self.store.begin_pairing(now=200)
        self.assertFalse(self.store.offer_pairing(code, 7, 7, now=501))
        with self.assertRaises(ValueError):
            self.store.confirm_pairing(7, 7, now=501)

    def test_pairing_attempt_limit(self):
        code = self.store.begin_pairing(now=100)
        for _ in range(10):
            self.assertFalse(self.store.offer_pairing("wrong", 1, 1, now=101))
        self.assertFalse(self.store.offer_pairing(code, 1, 1, now=102))

    def test_candidate_and_cancel(self):
        code = self.store.begin_pairing()
        self.assertTrue(self.store.offer_pairing(code, 17, 18))
        self.assertEqual({"user_id": 17, "chat_id": 18}, self.store.pairing_candidate())
        self.store.cancel_pairing()
        self.assertIsNone(self.store.pairing_candidate())

    def test_authorization_uses_actual_private_sender(self):
        self.store.set_token(TOKEN)
        self.store.save_settings({"enabled": True, "bot_id": 123, "owner_user_id": 5, "chat_id": 8, "projects": []})
        message = {"message": {"from": {"id": 5, "is_bot": False}, "chat": {"id": 8, "type": "private"}, "text": "x"}}
        self.assertTrue(self.store.authorized(message))
        self.assertFalse(self.store.authorized({'message': {**message['message'], 'from': {'id': 5}}}))
        for value in (True, 1, 'true', 0, None):
            with self.subTest(is_bot=value):
                self.assertFalse(self.store.authorized({'message': {**message['message'],
                    'from': {'id': 5, 'is_bot': value}}}))
        self.assertFalse(self.store.authorized({"message": {**message["message"], "from": {"id": True}}}))
        self.assertFalse(self.store.authorized({"message": {**message["message"], "chat": {"id": 8, "type": "group"}}}))
        self.assertFalse(self.store.authorized({"message": {**message["message"], "from": {"id": 9}, "forward_origin": {"sender_user": {"id": 5}}}}))
        self.assertTrue(self.store.authorized({"callback_query": {"from": {"id": 5, "is_bot": False}, "message": message["message"]}}))
        self.assertFalse(self.store.authorized({"callback_query": {"from": {"id": 5}, "inline_message_id": "x"}}))


if __name__ == "__main__":
    unittest.main()
