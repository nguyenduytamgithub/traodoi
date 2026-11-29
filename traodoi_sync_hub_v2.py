#!/usr/bin/env python3
"""TraoDoi Sync Hub v2 (r4.4) client helpers, idempotent receipts, catalog cache & recovery probe.

Provides clean, stdlib-only helpers so:
- External-blob sync engines (rclone/manifest/tree apply) plug into Hub v2 without
  duplicating CAS/receipt/lease checks.
- Legacy r4.3 projects continue unchanged while v2 clients safely manage both
  hub_legacy and external_blob projects.
- traodoi_sync_ui.py reads/writes aged catalog cache and detects local recovery journals.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import time
from typing import Callable

import traodoi_hub_ctl as hub_ctl
import traodoi_sync as sync_mod

PROTOCOL_VERSION_V2 = hub_ctl.HUB_PROTOCOL_VERSION
DEFAULT_CACHE_STALE_SECONDS = 300.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def new_nonce(prefix: str = "op") -> str:
    clean = "".join(ch for ch in prefix if ch.isalnum() or ch in "._-")[:16] or "op"
    return f"{clean}-{int(time.time())}-{secrets.token_hex(8)}"


def check_hub_v2_support(transport: sync_mod.HubTransport) -> dict:
    resp = transport.call({"op": "ping"})
    versions = resp.get("protocol_versions")
    if not isinstance(versions, list) or PROTOCOL_VERSION_V2 not in versions:
        raise sync_mod.SyncError(
            "hub_protocol_v2_unsupported",
            "VPS Hub chưa hỗ trợ giao thức r4.4 (protocol_version=2). Cần cập nhật traodoi_hub_ctl.py trên Hub trước.",
            details={"ping": resp},
        )
    return resp


def register_external_project(
    home: Path,
    transport: sync_mod.HubTransport,
    *,
    project_id: str,
    local_path: str | Path,
    external_store: dict,
    name: str | None = None,
    kind: str = "docs",
    default_branch: str = "main",
    approved_origin: str = "",
    approved_hook: dict | None = None,
    protected_production: bool = False,
) -> dict:
    pid = hub_ctl._validate_project_id(project_id)
    lpath = Path(local_path).expanduser().resolve()
    if not lpath.is_dir():
        raise sync_mod.SyncError("local_path_missing", f"Thư mục dự án không tồn tại: {lpath}")
    if kind == "git" and not (lpath / ".git").exists():
        raise sync_mod.SyncError("not_a_git_repo", f"Thư mục không phải repo Git: {lpath}")
    clean_store = hub_ctl._validate_external_store(external_store, pid)
    resp = transport.call(
        {
            "op": "init_project",
            "protocol_version": PROTOCOL_VERSION_V2,
            "project_id": pid,
            "name": name or pid,
            "kind": kind,
            "storage_mode": hub_ctl.STORAGE_MODE_EXTERNAL,
            "external_store": clean_store,
            "default_branch": default_branch,
            "approved_origin": approved_origin,
            "approved_hook": approved_hook,
            "protected_production": protected_production,
            "sync_enabled": not protected_production,
        }
    )
    sync_mod.set_local_project_entry(home, pid, lpath, last_revision=0, pending_offline_handoff=False)
    return resp["project"]


def verify_publish_lease(
    transport: sync_mod.HubTransport,
    *,
    project_id: str,
    expected_revision: int,
) -> dict:
    """Re-verify Hub lease between rclone upload batches so OFF / ownership change halts immediately."""
    pid = hub_ctl._validate_project_id(project_id)
    state = transport.call({"op": "get_project", "project_id": pid})["project"]
    if state.get("protected_production"):
        raise sync_mod.SyncError("protected_production", "Dự án production bị chặn đồng bộ.")
    if not state.get("sync_enabled"):
        raise sync_mod.SyncError("sync_disabled", "Dự án đã bị TẮT đồng bộ trên Hub; dừng gửi lô tiếp theo.")
    if state.get("active_host") != transport.machine_id:
        raise sync_mod.SyncError(
            "not_active_host",
            f"Quyền ghi đã chuyển sang máy khác ({state.get('active_host')}); dừng gửi lô tiếp theo.",
            details={"active_host": state.get("active_host")},
        )
    if int(state.get("revision", -1)) != int(expected_revision):
        raise sync_mod.SyncError(
            "revision_mismatch",
            f"Revision trên Hub đã đổi ({expected_revision} -> {state.get('revision')}); dừng gửi lô tiếp theo.",
            details={"expected_revision": expected_revision, "current_revision": state.get("revision")},
        )
    return state


def make_lease_checker(
    transport: sync_mod.HubTransport,
    *,
    project_id: str,
    expected_revision: int,
) -> Callable[[], tuple[bool, str]]:
    """Return a boolean-returning lease guard for batch upload workers."""

    def _check() -> tuple[bool, str]:
        try:
            verify_publish_lease(transport, project_id=project_id, expected_revision=expected_revision)
            return True, ""
        except sync_mod.SyncError as exc:
            return False, f"{exc.code}: {exc.message}"

    return _check


def get_receipt(
    transport: sync_mod.HubTransport,
    *,
    project_id: str,
    nonce: str,
    receipt_op: str | None = None,
) -> dict:
    payload = {
        "op": "get_receipt",
        "protocol_version": PROTOCOL_VERSION_V2,
        "project_id": hub_ctl._validate_project_id(project_id),
        "nonce": hub_ctl._validate_nonce(nonce),
    }
    if receipt_op:
        payload["receipt_op"] = receipt_op
    return transport.call(payload)


def ext_publish_with_receipt(
    transport: sync_mod.HubTransport,
    *,
    project_id: str,
    expected_revision: int,
    external_store: dict,
    manifest_locator: dict,
    checkpoint: dict,
    publish_nonce: str | None = None,
    staging_id: str | None = None,
    threads: list[dict] | None = None,
    attachments: list[dict] | None = None,
) -> dict:
    """Publish an external-blob checkpoint with a deterministic nonce for lost-reply recovery."""
    pid = hub_ctl._validate_project_id(project_id)
    nonce = hub_ctl._validate_nonce(publish_nonce) if publish_nonce else new_nonce("pub")
    payload: dict = {
        "op": "ext_publish",
        "protocol_version": PROTOCOL_VERSION_V2,
        "project_id": pid,
        "expected_revision": int(expected_revision),
        "publish_nonce": nonce,
        "external_store": hub_ctl._validate_external_store(external_store, pid),
        "manifest_locator": hub_ctl._validate_external_locator(manifest_locator, label="manifest_locator"),
        "checkpoint": checkpoint,
    }
    if staging_id:
        payload["staging_id"] = hub_ctl._validate_staging_id(staging_id)
    if threads:
        payload["threads"] = threads
    if attachments:
        payload["attachments"] = attachments
    try:
        return transport.call(payload)
    except sync_mod.SyncError as exc:
        if exc.code in ("ssh_offline", "hub_transport_error", "invalid_hub_response"):
            raise sync_mod.SyncError(
                exc.code,
                exc.message,
                details={**exc.details, "publish_nonce": nonce, "uncertain_delivery": True},
            ) from exc
        raise


def recover_publish_receipt(
    transport: sync_mod.HubTransport,
    *,
    project_id: str,
    publish_nonce: str,
) -> dict:
    """Read back Hub receipt and state after a lost SSH reply before deciding next step."""
    return get_receipt(transport, project_id=project_id, nonce=publish_nonce, receipt_op="ext_publish")


def ext_get_checkpoint(transport: sync_mod.HubTransport, *, project_id: str) -> dict:
    return transport.call(
        {
            "op": "ext_get_checkpoint",
            "protocol_version": PROTOCOL_VERSION_V2,
            "project_id": hub_ctl._validate_project_id(project_id),
        }
    )


def ext_claim_with_receipt(
    transport: sync_mod.HubTransport,
    *,
    project_id: str,
    expected_revision: int,
    expected_checkpoint_hash: str,
    claim_nonce: str | None = None,
) -> dict:
    pid = hub_ctl._validate_project_id(project_id)
    nonce = hub_ctl._validate_nonce(claim_nonce) if claim_nonce else new_nonce("clm")
    try:
        return transport.call(
            {
                "op": "claim",
                "protocol_version": PROTOCOL_VERSION_V2,
                "project_id": pid,
                "expected_revision": int(expected_revision),
                "expected_checkpoint_hash": hub_ctl._validate_sha256(
                    expected_checkpoint_hash,
                    "expected_checkpoint_hash",
                ),
                "claim_nonce": nonce,
            }
        )
    except sync_mod.SyncError as exc:
        if exc.code in ("ssh_offline", "hub_transport_error", "invalid_hub_response"):
            raise sync_mod.SyncError(
                exc.code,
                exc.message,
                details={**exc.details, "claim_nonce": nonce, "uncertain_delivery": True},
            ) from exc
        raise


def toggle_project_sync_v2(
    home: Path,
    transport: sync_mod.HubTransport,
    *,
    project_id: str,
    enabled: bool,
) -> dict:
    """Toggle sync OFF/ON using protocol_version=2 (works for both legacy and external_blob projects)."""
    pid = hub_ctl._validate_project_id(project_id)
    current = transport.call({"op": "get_project", "project_id": pid})["project"]
    updated = transport.call(
        {
            "op": "toggle_sync",
            "protocol_version": PROTOCOL_VERSION_V2,
            "project_id": pid,
            "enabled": bool(enabled),
            "expected_revision": int(current["revision"]),
        }
    )["project"]
    reconcile = {"status": "disabled", "differences": []}
    if enabled:
        reconcile = sync_mod.inspect_reconcile_state(home, updated)
    return {"project": updated, "reconcile": reconcile}


# ---------------------------------------------------------------------------
# Aged catalog cache & local recovery journal probe (for traodoi_sync_ui.py)
# ---------------------------------------------------------------------------

def catalog_cache_path(home: Path) -> Path:
    return Path(home) / "sync_catalog_cache.json"


def load_catalog_cache(home: Path) -> dict | None:
    p = catalog_cache_path(home)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("projects"), list):
        return None
    return data


def save_catalog_cache(
    home: Path,
    projects: list[dict],
    *,
    machine_id: str = "",
    last_error: str = "",
    fetched_epoch: float | None = None,
) -> dict:
    now_ep = time.time() if fetched_epoch is None else float(fetched_epoch)
    payload = {
        "schema": 1,
        "machine_id": machine_id,
        "fetched_at": _now_iso(),
        "fetched_epoch": now_ep,
        "last_error": last_error,
        "projects": projects,
    }
    sync_mod._atomic_write_json(catalog_cache_path(home), payload)
    return payload


def format_cache_age(
    fetched_epoch: float | None,
    *,
    now_epoch: float | None = None,
    stale_after_seconds: float = DEFAULT_CACHE_STALE_SECONDS,
) -> tuple[str, bool]:
    if fetched_epoch is None:
        return "Chưa có cache Hub", True
    now_ep = time.time() if now_epoch is None else float(now_epoch)
    age = max(0.0, now_ep - float(fetched_epoch))
    is_stale = age >= float(stale_after_seconds)
    if age < 60:
        label = f"Cache: {int(age)} giây trước"
    elif age < 3600:
        label = f"Cache: {int(age // 60)} phút trước"
    elif age < 86400:
        label = f"Cache: {int(age // 3600)} giờ trước"
    else:
        label = f"Cache: {int(age // 86400)} ngày trước"
    if is_stale:
        label += " (QUÁ TUỔI)"
    return label, is_stale


def read_local_recovery_status(home: Path, project_id: str) -> dict | None:
    """Inspect whether a project has an unfinished apply/recovery journal on this machine."""
    hook = getattr(sync_mod, "get_project_recovery_status", None)
    if callable(hook):
        try:
            res = hook(Path(home), project_id)
            if isinstance(res, dict) and res.get("in_recovery"):
                return res
        except Exception:
            pass
    try:
        pid = hub_ctl._validate_project_id(project_id)
    except hub_ctl.HubError:
        return None
    jpath = Path(home) / "sync_journals" / f"{pid}.json"
    if not jpath.is_file():
        return None
    try:
        data = json.loads(jpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "in_recovery": True,
            "phase": "corrupt_journal",
            "message": f"Journal phục hồi bị lỗi JSON tại {jpath}",
            "recovery_path": str(jpath),
            "blocks_open": True,
            "blocks_send": True,
        }
    if not isinstance(data, dict):
        return None
    status = str(data.get("status") or data.get("state") or "").strip().lower()
    if status in ("completed", "committed", "clean", "recovered", "done", ""):
        return None
    phase = str(data.get("phase") or status)
    rec_path = str(data.get("recovery_path") or data.get("temp_tree_path") or data.get("staging_path") or jpath)
    msg = str(data.get("message") or f"Đang áp dụng/phục hồi ({phase}); kiểm tra tại {rec_path}")
    return {
        "in_recovery": True,
        "phase": phase,
        "status": status,
        "message": msg,
        "recovery_path": rec_path,
        "blocks_open": bool(data.get("blocks_open", True)),
        "blocks_send": bool(data.get("blocks_send", True)),
    }
