"""Pure DEMO trial rules and lifecycle controller.

Windows storage, DPAPI, clocks, and file leases are supplied through the IO
interface.  Importing this module has no operating-system side effects.
"""

from __future__ import annotations

import copy
import json
import secrets
from dataclasses import dataclass

from traodoi_version import TRIAL_EDITION


TRIAL_LIMIT_MS = 48 * 60 * 60 * 1000
WARNING_MS = 2 * 60 * 60 * 1000
CHECKPOINT_INTERVAL_MS = 10_000
MAX_STATE_BYTES = 1024 * 1024
PRODUCT = "TraoDoiDemo"


class TrialStateError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class TrialAccessError(Exception):
    def __init__(self, status: "TrialStatus", message: str | None = None):
        self.status = status
        if message is None:
            if status.mode == "unavailable":
                message = (
                    "Không đọc hoặc lưu được thời gian dùng thử. Lịch sử vẫn được giữ. "
                    "Vui lòng liên hệ NDT."
                )
                if status.error_code:
                    message += f" Mã lỗi: {status.error_code}."
            elif status.mode == "expired":
                message = "Bạn đã dùng hết 48 giờ trải nghiệm DEMO. Lịch sử vẫn được giữ nguyên."
            else:
                message = "Cần mở một cửa sổ dự án để tiếp tục công việc trong bản DEMO."
        super().__init__(message)


@dataclass(frozen=True)
class TrialStatus:
    mode: str
    edition: str
    used_ms: int | None
    remaining_ms: int | None
    device_code: str | None
    has_gui: bool
    error_code: str | None = None


def _valid_hex(value, length):
    return isinstance(value, str) and len(value) == length and all(c in "0123456789abcdef" for c in value)


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _validate_entry(entry):
    if not isinstance(entry, dict) or set(entry) != {"used_ms", "expired", "anchor_ms", "members"}:
        raise TrialStateError("data_invalid")
    if not _integer(entry["used_ms"]) or not _integer(entry["anchor_ms"]):
        raise TrialStateError("data_invalid")
    if not isinstance(entry["expired"], bool) or not isinstance(entry["members"], list):
        raise TrialStateError("data_invalid")
    if any(not _valid_hex(nonce, 32) for nonce in entry["members"]):
        raise TrialStateError("data_invalid")
    if len(set(entry["members"])) != len(entry["members"]):
        raise TrialStateError("data_invalid")


def _validate_ledger(ledger, device_digest):
    if not isinstance(ledger, dict) or set(ledger) != {
        "schema", "product", "ledger_id", "device_digest", "revision", "editions"
    }:
        raise TrialStateError("data_invalid")
    if type(ledger["schema"]) is not int or ledger["schema"] != 1 or ledger["product"] != PRODUCT:
        raise TrialStateError("data_invalid")
    if not _valid_hex(ledger["ledger_id"], 32) or not _valid_hex(ledger["device_digest"], 64):
        raise TrialStateError("data_invalid")
    if ledger["device_digest"] != device_digest:
        raise TrialStateError("device_mismatch")
    if not _integer(ledger["revision"]) or not isinstance(ledger["editions"], dict):
        raise TrialStateError("data_invalid")
    for edition, entry in ledger["editions"].items():
        if not isinstance(edition, str) or not edition.startswith("demo:") or len(edition) > 64:
            raise TrialStateError("data_invalid")
        _validate_entry(entry)
    return ledger


def new_ledger(device_digest: str) -> dict:
    if not _valid_hex(device_digest, 64):
        raise TrialStateError("identity_invalid")
    return {
        "schema": 1,
        "product": PRODUCT,
        "ledger_id": secrets.token_hex(16),
        "device_digest": device_digest,
        "revision": 0,
        "editions": {},
    }


def ensure_edition(ledger: dict, edition: str) -> dict:
    result = copy.deepcopy(ledger)
    _validate_ledger(result, result.get("device_digest"))
    if not isinstance(edition, str) or not edition.startswith("demo:") or len(edition) > 64:
        raise TrialStateError("edition_invalid")
    result["editions"].setdefault(
        edition,
        {"used_ms": 0, "expired": False, "anchor_ms": 0, "members": []},
    )
    return result


def _assert_not_rollback(newer, older):
    if newer["ledger_id"] != older["ledger_id"] or newer["device_digest"] != older["device_digest"]:
        raise TrialStateError("ledger_mismatch")
    for edition, old_entry in older["editions"].items():
        new_entry = newer["editions"].get(edition)
        if new_entry is None or new_entry["used_ms"] < old_entry["used_ms"]:
            raise TrialStateError("ledger_rollback")
        if old_entry["expired"] and not new_entry["expired"]:
            raise TrialStateError("ledger_rollback")


def reconcile(primary: dict | None, mirror: dict | None, device_digest: str) -> dict | None:
    if not _valid_hex(device_digest, 64):
        raise TrialStateError("identity_invalid")
    if primary is None and mirror is None:
        return None
    if primary is not None:
        _validate_ledger(primary, device_digest)
    if mirror is not None:
        _validate_ledger(mirror, device_digest)
    if primary is None:
        return copy.deepcopy(mirror)
    if mirror is None:
        return copy.deepcopy(primary)
    if primary["ledger_id"] != mirror["ledger_id"]:
        raise TrialStateError("ledger_mismatch")
    if primary["revision"] == mirror["revision"]:
        if primary != mirror:
            raise TrialStateError("revision_conflict")
        return copy.deepcopy(primary)
    newer, older = (primary, mirror) if primary["revision"] > mirror["revision"] else (mirror, primary)
    _assert_not_rollback(newer, older)
    return copy.deepcopy(newer)


def advance(entry: dict, now_ms: int, live_nonces: set[str], *, adding=None, removing=None) -> dict:
    _validate_entry(entry)
    if not _integer(now_ms) or not isinstance(live_nonces, set):
        raise TrialStateError("clock_invalid")
    if adding is not None and not _valid_hex(adding, 32):
        raise TrialStateError("nonce_invalid")
    if removing is not None and not _valid_hex(removing, 32):
        raise TrialStateError("nonce_invalid")

    result = copy.deepcopy(entry)
    old_members = set(entry["members"])
    surviving = old_members.intersection(live_nonces)
    if surviving:
        if now_ms < entry["anchor_ms"]:
            raise TrialStateError("clock_rollback")
        result["used_ms"] = min(TRIAL_LIMIT_MS, entry["used_ms"] + now_ms - entry["anchor_ms"])
    result["members"] = sorted(surviving)
    if adding is not None:
        result["members"] = sorted(set(result["members"]) | {adding})
    if removing is not None:
        result["members"] = [nonce for nonce in result["members"] if nonce != removing]
    result["anchor_ms"] = now_ms
    result["expired"] = result["expired"] or result["used_ms"] >= TRIAL_LIMIT_MS
    return result


class TrialRuntime:
    def __init__(self, io, edition=TRIAL_EDITION, *, nonce=None):
        self.io = io
        self.edition = edition
        self.nonce = nonce or secrets.token_hex(16)
        self._lease = None

    def _unavailable(self, code):
        return TrialStatus("unavailable", self.edition, None, None, None, self._lease is not None, code)

    def _translate_error(self, exc):
        if isinstance(exc, TrialStateError):
            return exc.code
        code = getattr(exc, "code", None)
        if isinstance(code, str):
            return code
        raise exc

    def _decode(self, blob):
        if blob is None:
            return None
        if not isinstance(blob, bytes) or len(blob) > MAX_STATE_BYTES:
            raise TrialStateError("data_invalid")
        try:
            raw = self.io.unprotect(blob)
            if not isinstance(raw, bytes) or len(raw) > MAX_STATE_BYTES:
                raise TrialStateError("data_invalid")
            ledger = json.loads(raw.decode("utf-8"))
            if not isinstance(ledger, dict):
                raise TrialStateError("data_invalid")
            return ledger
        except TrialStateError:
            raise
        except Exception as exc:
            code = getattr(exc, "code", None)
            if isinstance(code, str):
                raise TrialStateError(code) from exc
            raise TrialStateError("data_invalid") from exc

    def _read(self, device_digest):
        return reconcile(self._decode(self.io.read_file()), self._decode(self.io.read_registry()), device_digest)

    def _live(self, entry):
        live = set()
        for nonce in entry["members"]:
            state = self.io.observe_lease(nonce)
            if state == "alive":
                live.add(nonce)
            elif state != "dead":
                raise TrialStateError("lease_unknown")
        return live

    def _write(self, ledger):
        updated = copy.deepcopy(ledger)
        updated["revision"] += 1
        raw = json.dumps(updated, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(raw) > MAX_STATE_BYTES:
            raise TrialStateError("data_too_large")
        blob = self.io.protect(raw)
        self.io.write_file(blob)
        self.io.write_registry(blob)
        return updated

    def _status(self, ledger, *, estimate=False, now_ms=None, entry=None, live_nonces=None):
        if ledger is None or self.edition not in ledger["editions"]:
            return TrialStatus("not_started", self.edition, None, None, None, False)
        if entry is None:
            entry = ledger["editions"][self.edition]
        if live_nonces is None:
            live_nonces = self._live(entry)
        if estimate:
            entry = advance(entry, now_ms, live_nonces)
        used = min(TRIAL_LIMIT_MS, entry["used_ms"])
        remaining = max(0, TRIAL_LIMIT_MS - used)
        mode = "expired" if entry["expired"] or remaining == 0 else "active"
        return TrialStatus(mode, self.edition, used, remaining, ledger["device_digest"][:12], bool(live_nonces))

    def status(self):
        try:
            with self.io.transaction(timeout_ms=250):
                device = self.io.device_digest()
                ledger = self._read(device)
                now = self.io.awake_ms()
                return self._status(ledger, estimate=ledger is not None, now_ms=now)
        except Exception as exc:
            return self._unavailable(self._translate_error(exc))

    def open_gui(self):
        if self._lease is not None:
            return self.status()
        try:
            lease = self.io.acquire_lease(self.nonce)
            self._lease = lease
            with self.io.transaction(timeout_ms=250):
                device = self.io.device_digest()
                ledger = self._read(device)
                if ledger is None:
                    ledger = new_ledger(device)
                ledger = ensure_edition(ledger, self.edition)
                now = self.io.awake_ms()
                entry = advance(ledger["editions"][self.edition], now, self._live(ledger["editions"][self.edition]), adding=self.nonce)
                ledger["editions"][self.edition] = entry
                ledger = self._write(ledger)
                return self._status(ledger)
        except Exception as exc:
            if self._lease is not None:
                self._lease.close()
                self._lease = None
            return self._unavailable(self._translate_error(exc))

    def checkpoint(self, *, force=False):
        if self._lease is None and not force:
            return self.status()
        try:
            with self.io.transaction(timeout_ms=250):
                device = self.io.device_digest()
                ledger = self._read(device)
                if ledger is None or self.edition not in ledger["editions"]:
                    if self._lease is None:
                        return self._status(ledger)
                    raise TrialStateError("state_missing")
                now = self.io.awake_ms()
                entry = ledger["editions"][self.edition]
                live = self._live(entry)
                advanced = advance(entry, now, live)
                if self._lease is None and not live:
                    return self._status(ledger, entry=advanced, live_nonces=live)
                if not force and now >= entry["anchor_ms"] and now - entry["anchor_ms"] < CHECKPOINT_INTERVAL_MS:
                    if not advanced["expired"] or entry["expired"]:
                        return self._status(ledger, entry=advanced, live_nonces=live)
                ledger["editions"][self.edition] = advanced
                ledger = self._write(ledger)
                return self._status(ledger)
        except Exception as exc:
            return self._unavailable(self._translate_error(exc))

    def close_gui(self):
        if self._lease is None:
            return self.status()
        status = None
        try:
            with self.io.transaction(timeout_ms=250):
                device = self.io.device_digest()
                ledger = self._read(device)
                if ledger is None or self.edition not in ledger["editions"]:
                    raise TrialStateError("state_missing")
                now = self.io.awake_ms()
                entry = ledger["editions"][self.edition]
                ledger["editions"][self.edition] = advance(
                    entry, now, self._live(entry), removing=self.nonce
                )
                ledger = self._write(ledger)
                status = self._status(ledger)
        except Exception as exc:
            status = self._unavailable(self._translate_error(exc))
        finally:
            self._lease.close()
            self._lease = None
        return TrialStatus(
            status.mode, status.edition, status.used_ms, status.remaining_ms,
            status.device_code, False, status.error_code,
        )

    def require_new_work(self):
        status = self.checkpoint(force=True)
        if not status.has_gui or status.mode != "active":
            raise TrialAccessError(status)
