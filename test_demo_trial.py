import copy
import json
import unittest
from contextlib import contextmanager

from traodoi_demo_trial import (
    TRIAL_LIMIT_MS,
    TrialAccessError,
    TrialRuntime,
    TrialStateError,
    advance,
    ensure_edition,
    new_ledger,
    reconcile,
)


DEVICE = "a" * 64
EDITION = "demo:0.0.4"


class Lease:
    def __init__(self, io, nonce):
        self.io = io
        self.nonce = nonce

    def close(self):
        self.io.live.discard(self.nonce)


class FakeIO:
    def __init__(self):
        self.file = None
        self.registry = None
        self.now = 0
        self.live = set()
        self.unknown = set()
        self.fail_registry_once = False
        self.write_count = 0

    def read_file(self):
        return self.file

    def read_registry(self):
        return self.registry

    def write_file(self, blob):
        self.file = blob
        self.write_count += 1

    def write_registry(self, blob):
        if self.fail_registry_once:
            self.fail_registry_once = False
            raise FakeStorageError("registry_write")
        self.registry = blob

    def protect(self, data):
        return b"protected:" + data

    def unprotect(self, data):
        if not data.startswith(b"protected:"):
            raise FakeStorageError("decrypt")
        return data[len(b"protected:"):]

    def device_digest(self):
        return DEVICE

    def awake_ms(self):
        return self.now

    @contextmanager
    def transaction(self, timeout_ms=250):
        yield

    def acquire_lease(self, nonce):
        self.live.add(nonce)
        return Lease(self, nonce)

    def observe_lease(self, nonce):
        if nonce in self.unknown:
            return "unknown"
        return "alive" if nonce in self.live else "dead"


class FakeStorageError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def decode(blob):
    return json.loads(blob[len(b"protected:"):].decode("utf-8"))


def encode(io, ledger):
    return io.protect(json.dumps(ledger, sort_keys=True, separators=(",", ":")).encode())


class PureTrialRulesTests(unittest.TestCase):
    def test_new_version_gets_new_hours_without_erasing_old_expiry(self):
        ledger = ensure_edition(new_ledger(DEVICE), EDITION)
        ledger["editions"][EDITION]["used_ms"] = TRIAL_LIMIT_MS
        ledger["editions"][EDITION]["expired"] = True
        upgraded = ensure_edition(ledger, "demo:0.0.5")
        self.assertEqual(0, upgraded["editions"]["demo:0.0.5"]["used_ms"])
        self.assertTrue(upgraded["editions"][EDITION]["expired"])
        again = ensure_edition(upgraded, EDITION)
        self.assertEqual(TRIAL_LIMIT_MS, again["editions"][EDITION]["used_ms"])

    def test_overlapping_windows_count_union_once(self):
        entry = ensure_edition(new_ledger(DEVICE), EDITION)["editions"][EDITION]
        entry = advance(entry, 1000, set(), adding="a" * 32)
        entry = advance(entry, 11000, {"a" * 32}, adding="b" * 32)
        entry = advance(entry, 16000, {"a" * 32, "b" * 32}, removing="a" * 32)
        entry = advance(entry, 21000, {"b" * 32}, removing="b" * 32)
        self.assertEqual(20000, entry["used_ms"])

    def test_dead_leases_discard_crash_tail_even_with_larger_new_uptime(self):
        entry = {"used_ms": 4000, "expired": False, "anchor_ms": 1000, "members": ["a" * 32]}
        result = advance(entry, 90000, set(), adding="b" * 32)
        self.assertEqual(4000, result["used_ms"])
        self.assertEqual(90000, result["anchor_ms"])

    def test_live_lease_rejects_clock_rollback(self):
        entry = {"used_ms": 4000, "expired": False, "anchor_ms": 5000, "members": ["a" * 32]}
        with self.assertRaises(TrialStateError) as caught:
            advance(entry, 4999, {"a" * 32})
        self.assertEqual("clock_rollback", caught.exception.code)

    def test_reconcile_rejects_split_brain_and_rollback(self):
        old = ensure_edition(new_ledger(DEVICE), EDITION)
        same_revision = copy.deepcopy(old)
        same_revision["editions"][EDITION]["used_ms"] = 1
        with self.assertRaises(TrialStateError) as caught:
            reconcile(old, same_revision, DEVICE)
        self.assertEqual("revision_conflict", caught.exception.code)

        newer = copy.deepcopy(old)
        newer["revision"] += 1
        newer["editions"] = {}
        with self.assertRaises(TrialStateError) as caught:
            reconcile(newer, old, DEVICE)
        self.assertEqual("ledger_rollback", caught.exception.code)

    def test_schema_rejects_bool_numbers_and_wrong_identity(self):
        ledger = ensure_edition(new_ledger(DEVICE), EDITION)
        ledger["revision"] = True
        with self.assertRaises(TrialStateError):
            reconcile(ledger, None, DEVICE)
        with self.assertRaises(TrialStateError) as caught:
            reconcile(new_ledger("b" * 64), None, DEVICE)
        self.assertEqual("device_mismatch", caught.exception.code)

    def test_schema_bool_and_unhashable_member_are_rejected_as_state_errors(self):
        for mutate in (
            lambda ledger: ledger.update(schema=True),
            lambda ledger: ledger["editions"][EDITION].update(members=[{}]),
            lambda ledger: ledger["editions"][EDITION].update(members=[[]]),
        ):
            with self.subTest(mutate=mutate):
                ledger = ensure_edition(new_ledger(DEVICE), EDITION)
                mutate(ledger)
                with self.assertRaises(TrialStateError) as caught:
                    reconcile(ledger, None, DEVICE)
                self.assertEqual("data_invalid", caught.exception.code)


class RuntimeTests(unittest.TestCase):
    def test_status_does_not_start_or_write_trial(self):
        io = FakeIO()
        status = TrialRuntime(io, EDITION).status()
        self.assertEqual("not_started", status.mode)
        self.assertEqual(0, io.write_count)

    def test_open_checkpoint_sleep_and_close_count_only_awake_open_time(self):
        io = FakeIO()
        runtime = TrialRuntime(io, EDITION, nonce="a" * 32)
        self.assertEqual("active", runtime.open_gui().mode)
        io.now = 10_000
        self.assertEqual(10_000, runtime.checkpoint(force=True).used_ms)
        io.now = 10_000  # sleep does not advance the unbiased awake clock
        self.assertEqual(10_000, runtime.checkpoint(force=True).used_ms)
        io.now = 15_000
        self.assertEqual(15_000, runtime.close_gui().used_ms)
        io.now = 90_000
        self.assertEqual(15_000, TrialRuntime(io, EDITION).status().used_ms)

    def test_two_runtimes_checkpoint_without_duplicate_charge(self):
        io = FakeIO()
        first = TrialRuntime(io, EDITION, nonce="a" * 32)
        second = TrialRuntime(io, EDITION, nonce="b" * 32)
        first.open_gui()
        io.now = 10_000
        second.open_gui()
        io.now = 20_000
        self.assertEqual(20_000, first.checkpoint(force=True).used_ms)
        self.assertEqual(20_000, second.checkpoint(force=True).used_ms)

    def test_unknown_lease_becomes_unavailable_snapshot(self):
        io = FakeIO()
        runtime = TrialRuntime(io, EDITION, nonce="a" * 32)
        runtime.open_gui()
        io.unknown.add("a" * 32)
        status = runtime.status()
        self.assertEqual("unavailable", status.mode)
        self.assertEqual("lease_unknown", status.error_code)

    def test_partial_commit_recovers_latest_revision_without_double_charge(self):
        io = FakeIO()
        runtime = TrialRuntime(io, EDITION, nonce="a" * 32)
        runtime.open_gui()
        io.now = 10_000
        io.fail_registry_once = True
        failed = runtime.checkpoint(force=True)
        self.assertEqual("unavailable", failed.mode)
        self.assertEqual(10_000, decode(io.file)["editions"][EDITION]["used_ms"])
        recovered = runtime.checkpoint(force=True)
        self.assertEqual(10_000, recovered.used_ms)
        self.assertEqual(io.file, io.registry)

    def test_missing_copy_is_repaired_on_next_mutating_checkpoint(self):
        io = FakeIO()
        ledger = ensure_edition(new_ledger(DEVICE), EDITION)
        io.file = encode(io, ledger)
        runtime = TrialRuntime(io, EDITION, nonce="a" * 32)
        runtime.open_gui()
        self.assertEqual(io.file, io.registry)

    def test_require_new_work_needs_live_gui_and_raises_friendly_error(self):
        io = FakeIO()
        runtime = TrialRuntime(io, EDITION)
        with self.assertRaises(TrialAccessError) as caught:
            runtime.require_new_work()
        self.assertEqual("not_started", caught.exception.status.mode)
        self.assertIn("cửa sổ", str(caught.exception).lower())

    def test_nonowning_cli_uses_another_process_live_gui_without_taking_a_lease(self):
        io = FakeIO()
        gui = TrialRuntime(io, EDITION, nonce="a" * 32)
        cli = TrialRuntime(io, EDITION, nonce="b" * 32)
        gui.open_gui()

        self.assertTrue(cli.status().has_gui)
        self.assertIsNone(cli.require_new_work())
        self.assertNotIn("b" * 32, io.live)

        gui.close_gui()
        with self.assertRaises(TrialAccessError) as caught:
            cli.require_new_work()
        self.assertFalse(caught.exception.status.has_gui)

    def test_nonowning_cli_forced_checkpoint_persists_live_gui_time(self):
        io = FakeIO()
        gui = TrialRuntime(io, EDITION, nonce="a" * 32)
        cli = TrialRuntime(io, EDITION, nonce="b" * 32)
        gui.open_gui()
        io.now = 15_000

        self.assertIsNone(cli.require_new_work())

        persisted = decode(io.file)["editions"][EDITION]
        self.assertEqual(15_000, persisted["used_ms"])
        self.assertEqual(2, io.write_count)
        self.assertNotIn("b" * 32, io.live)

    def test_nonowning_cli_denies_work_when_forced_checkpoint_write_fails(self):
        io = FakeIO()
        gui = TrialRuntime(io, EDITION, nonce="a" * 32)
        cli = TrialRuntime(io, EDITION, nonce="b" * 32)
        gui.open_gui()
        io.now = 15_000
        io.fail_registry_once = True

        with self.assertRaises(TrialAccessError) as caught:
            cli.require_new_work()

        self.assertEqual("unavailable", caught.exception.status.mode)
        self.assertEqual("registry_write", caught.exception.status.error_code)
        self.assertNotIn("b" * 32, io.live)

    def test_nonowning_forced_checkpoint_without_gui_does_not_start_or_write(self):
        io = FakeIO()
        cli = TrialRuntime(io, EDITION, nonce="b" * 32)

        status = cli.checkpoint(force=True)

        self.assertEqual("not_started", status.mode)
        self.assertFalse(status.has_gui)
        self.assertEqual(0, io.write_count)
        self.assertEqual(set(), io.live)

    def test_malformed_member_snapshot_is_unavailable_and_preserves_storage(self):
        io = FakeIO()
        ledger = ensure_edition(new_ledger(DEVICE), EDITION)
        ledger["editions"][EDITION]["members"] = [{}]
        io.file = io.registry = encode(io, ledger)
        original = io.file

        status = TrialRuntime(io, EDITION).status()

        self.assertEqual("unavailable", status.mode)
        self.assertEqual("data_invalid", status.error_code)
        self.assertEqual(original, io.file)
        self.assertEqual(original, io.registry)

    def test_json_null_in_either_mirror_is_unavailable_without_reset(self):
        for invalid_store in ("file", "registry"):
            for other_content in ("missing", "valid", "null"):
                for operation in ("status", "open_gui", "checkpoint"):
                    with self.subTest(
                        invalid_store=invalid_store,
                        other_content=other_content,
                        operation=operation,
                    ):
                        io = FakeIO()
                        ledger = ensure_edition(new_ledger(DEVICE), EDITION)
                        ledger["editions"][EDITION]["used_ms"] = 12_000
                        other = {
                            "missing": None,
                            "valid": encode(io, ledger),
                            "null": b"protected:null",
                        }[other_content]
                        other_store = "registry" if invalid_store == "file" else "file"
                        setattr(io, invalid_store, b"protected:null")
                        setattr(io, other_store, other)
                        original = (io.file, io.registry)
                        runtime = TrialRuntime(io, EDITION, nonce="a" * 32)

                        if operation == "checkpoint":
                            status = runtime.checkpoint(force=True)
                        else:
                            status = getattr(runtime, operation)()

                        self.assertEqual("unavailable", status.mode)
                        self.assertEqual("data_invalid", status.error_code)
                        self.assertEqual(original, (io.file, io.registry))
                        self.assertEqual(0, io.write_count)
                        self.assertEqual(set(), io.live)

    def test_expiry_inside_checkpoint_interval_is_persisted_before_crash(self):
        io = FakeIO()
        runtime = TrialRuntime(io, EDITION, nonce="a" * 32)
        runtime.open_gui()
        ledger = decode(io.file)
        ledger["editions"][EDITION].update(
            used_ms=TRIAL_LIMIT_MS - 1000,
            expired=False,
            anchor_ms=0,
        )
        io.file = io.registry = encode(io, ledger)
        io.now = 1000

        status = runtime.checkpoint(force=False)

        persisted = decode(io.file)["editions"][EDITION]
        self.assertEqual("expired", status.mode)
        self.assertTrue(persisted["expired"])
        self.assertEqual(TRIAL_LIMIT_MS, persisted["used_ms"])
        io.live.clear()  # simulated process death after the expiry checkpoint
        self.assertEqual("expired", TrialRuntime(io, EDITION).status().mode)

    def test_expired_edition_never_reports_negative_remaining(self):
        io = FakeIO()
        ledger = ensure_edition(new_ledger(DEVICE), EDITION)
        ledger["editions"][EDITION].update(used_ms=TRIAL_LIMIT_MS, expired=True)
        io.file = io.registry = encode(io, ledger)
        status = TrialRuntime(io, EDITION).status()
        self.assertEqual("expired", status.mode)
        self.assertEqual(0, status.remaining_ms)


if __name__ == "__main__":
    unittest.main()
