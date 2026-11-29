"""Isolated tests for SPEC r4.4 R2 Hub v2 protocol, legacy compatibility, and Tk background UI."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import install
import traodoi_hub_ctl as hub_ctl
import traodoi_sync as sync_mod
import traodoi_sync_hub_v2 as hub_v2
import traodoi_sync_ui as sync_ui


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _make_manifest_locator(
    payload: bytes = b'{"files": []}\n',
    *,
    drive_file_id: str = "1AbCdEfGhIjKlMnOpQrStUv",
    remote_path: str = "thung-qua-tet/manifests/m1.json",
    verify_kind: str = "sha256",
    include_md5: bool = True,
) -> dict:
    return {
        "sha256": _sha256(payload),
        "md5": _md5(payload) if include_md5 else "",
        "size": len(payload),
        "drive_file_id": drive_file_id,
        "remote_path": remote_path,
        "verify_kind": verify_kind,
    }


def _external_store(pid: str = "thung-qua-tet", folder_id: str = "1FolderIdPinnedTwoMachines") -> dict:
    return {
        "backend": "rclone_gdrive",
        "folder_id": folder_id,
        "object_prefix": f"{pid}/objects",
        "manifest_prefix": f"{pid}/manifests",
    }


class HubV2ProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="traodoi-r44-hub-")
        self.root = Path(self.tmp.name)
        self.hub_root = self.root / "hub"
        self.home_a = self.root / "home_a"
        self.home_b = self.root / "home_b"
        self.proj_a = self.root / "proj_a"
        self.proj_a.mkdir(parents=True)
        (self.proj_a / "notes.txt").write_text("hello r4.4\n", encoding="utf-8")
        self.tr_a = sync_mod.LocalHubTransport(hub_root=self.hub_root, machine_id="desktop-kgchmet")
        self.tr_b = sync_mod.LocalHubTransport(hub_root=self.hub_root, machine_id="macbook-tam")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_runtime_files_includes_hub_v2(self) -> None:
        self.assertIn("traodoi_sync_hub_v2.py", install.RUNTIME_FILES)
        self.assertIn("traodoi_hub_ctl.py", install.RUNTIME_FILES)
        self.assertIn("traodoi_sync_ui.py", install.RUNTIME_FILES)

    def test_ping_reports_v2_and_legacy_r43_project_works_unchanged(self) -> None:
        ping = hub_v2.check_hub_v2_support(self.tr_a)
        self.assertEqual(ping["hub_release"], "r4.4")
        self.assertEqual(ping["protocol_versions"], [1, 2])

        # Register legacy r4.3 docs project (no protocol_version, no storage_mode)
        legacy_proj = sync_mod.register_project(
            self.home_a,
            self.tr_a,
            project_id="legacy-docs",
            local_path=self.proj_a,
            kind="docs",
        )
        self.assertEqual(legacy_proj["storage_mode"], "hub_legacy")
        self.assertEqual(legacy_proj["min_protocol_version"], 1)

        sent = sync_mod.handoff_send(self.home_a, self.tr_a, project_id="legacy-docs", summary="legacy send")
        self.assertEqual(sent["project"]["revision"], 1)

        recv = sync_mod.handoff_receive(
            self.home_b,
            self.tr_b,
            project_id="legacy-docs",
            target_dir=self.root / "proj_b",
        )
        self.assertTrue(recv["applied"])
        self.assertEqual(recv["project"]["revision"], 2)
        self.assertEqual((self.root / "proj_b" / "notes.txt").read_text(encoding="utf-8"), "hello r4.4\n")

        # v2 toggle also works smoothly on legacy project
        tog = hub_v2.toggle_project_sync_v2(self.home_b, self.tr_b, project_id="legacy-docs", enabled=False)
        self.assertFalse(tog["project"]["sync_enabled"])
        self.assertEqual(tog["project"]["revision"], 3)

    def test_legacy_r43_client_rejected_with_protocol_upgrade_required_on_all_8_ops(self) -> None:
        pid = "thung-qua-tet"
        store = _external_store(pid)
        proj = hub_v2.register_external_project(
            self.home_a,
            self.tr_a,
            project_id=pid,
            local_path=self.proj_a,
            external_store=store,
            kind="docs",
        )
        self.assertEqual(proj["storage_mode"], "external_blob")
        self.assertEqual(proj["min_protocol_version"], 2)
        self.assertFalse((self.hub_root / "projects" / pid / "repo.git").exists())

        # Publish rev 1 via v2 ext_publish so download_manifest/download_chunk/claim have a live checkpoint.
        loc = _make_manifest_locator()
        pub_resp = hub_v2.ext_publish_with_receipt(
            self.tr_a,
            project_id=pid,
            expected_revision=0,
            external_store=store,
            manifest_locator=loc,
            checkpoint={"summary": "seed r4.4", "file_count": 10, "total_bytes": 1024},
            publish_nonce="pub-seed-0001",
        )
        self.assertEqual(pub_resp["project"]["revision"], 1)
        cp_hash = pub_resp["project"]["published_checkpoint"]["checkpoint_hash"]

        # Open a valid v2 staging dir to prove legacy stage_abort CANNOT delete it!
        self.tr_a.call(
            {
                "op": "stage_begin",
                "protocol_version": 2,
                "project_id": pid,
                "staging_id": "st-v2-valid",
                "expected_revision": 1,
                "expected_bytes": 64,
            }
        )
        v2_stage_dir = self.hub_root / "projects" / pid / "staging" / "st-v2-valid"
        self.assertTrue(v2_stage_dir.is_dir())

        # Read-only list_projects & get_project stay compatible for v1 clients!
        listed = self.tr_b.call({"op": "list_projects"})
        self.assertEqual([p["project_id"] for p in listed["projects"]], [pid])
        got = self.tr_b.call({"op": "get_project", "project_id": pid})
        self.assertEqual(got["project"]["revision"], 1)
        self.assertEqual(got["project"]["published_checkpoint"]["checkpoint_hash"], cp_hash)

        # Every single one of the 8 legacy ops (without protocol_version >= 2) MUST fail with protocol_upgrade_required.
        legacy_calls = [
            ("toggle_sync", {"op": "toggle_sync", "project_id": pid, "enabled": False, "expected_revision": 1}, self.tr_a),
            ("stage_begin", {"op": "stage_begin", "project_id": pid, "staging_id": "st-old", "expected_revision": 1, "expected_bytes": 10}, self.tr_a),
            ("stage_write", {"op": "stage_write", "project_id": pid, "staging_id": "st-v2-valid", "role": "thread", "item_id": "t1", "offset": 0, "data_b64": base64.b64encode(b"hi").decode("ascii")}, self.tr_a),
            ("stage_abort", {"op": "stage_abort", "project_id": pid, "staging_id": "st-v2-valid"}, self.tr_a),
            ("publish", {"op": "publish", "project_id": pid, "staging_id": "st-v2-valid", "expected_revision": 1}, self.tr_a),
            ("download_manifest", {"op": "download_manifest", "project_id": pid}, self.tr_b),
            ("download_chunk", {"op": "download_chunk", "project_id": pid, "rev": 1, "checkpoint_hash": cp_hash, "role": "doc_file", "item_id": "notes.txt"}, self.tr_b),
            ("claim", {"op": "claim", "project_id": pid, "expected_revision": 1, "expected_checkpoint_hash": cp_hash}, self.tr_b),
        ]
        for label, payload, tr in legacy_calls:
            with self.subTest(op=label):
                with self.assertRaises(sync_mod.SyncError) as ctx:
                    tr.call(payload)
                self.assertEqual(ctx.exception.code, "protocol_upgrade_required")
                self.assertEqual(ctx.exception.details.get("required_protocol_version"), 2)

        # Verify ZERO state mutation and v2 staging dir still intact!
        after = self.tr_a.call({"op": "get_project", "project_id": pid})["project"]
        self.assertEqual(after["revision"], 1)
        self.assertTrue(after["sync_enabled"])
        self.assertEqual(after["active_host"], "desktop-kgchmet")
        self.assertTrue(v2_stage_dir.is_dir())
        self.assertFalse((self.hub_root / "projects" / pid / "staging" / "st-old").exists())

    def test_external_blob_blocks_hub_payloads_secrets_and_unverified_locators(self) -> None:
        pid = "salework-dev"
        store = _external_store(pid)

        # Secret key in external_store rejected
        with self.assertRaises(sync_mod.SyncError) as ctx:
            self.tr_a.call(
                {
                    "op": "init_project",
                    "protocol_version": 2,
                    "project_id": pid,
                    "kind": "git",
                    "storage_mode": "external_blob",
                    "external_store": {**store, "client_secret": "do-not-store"},
                }
            )
        self.assertEqual(ctx.exception.code, "secret_key_forbidden")

        hub_v2.register_external_project(
            self.home_a,
            self.tr_a,
            project_id=pid,
            local_path=self.proj_a,
            external_store=store,
            kind="docs",
        )

        # Even with protocol_version=2, bundle & doc_file cannot be staged to VPS Hub!
        self.tr_a.call(
            {
                "op": "stage_begin",
                "protocol_version": 2,
                "project_id": pid,
                "staging_id": "st-meta",
                "expected_revision": 0,
                "expected_bytes": 1024,
            }
        )
        for bad_role, item in (("bundle", "repo.bundle"), ("doc_file", "big.pdf")):
            with self.assertRaises(sync_mod.SyncError) as ctx:
                self.tr_a.call(
                    {
                        "op": "stage_write",
                        "protocol_version": 2,
                        "project_id": pid,
                        "staging_id": "st-meta",
                        "role": bad_role,
                        "item_id": item,
                        "offset": 0,
                        "data_b64": base64.b64encode(b"data").decode("ascii"),
                    }
                )
            self.assertEqual(ctx.exception.code, "external_blob_disallows_hub_payload")

        # Thread + attachment ARE allowed in v2 staging and carried into ext_publish
        thread_bytes = b'{"kind":"meta","title":"Pilot"}\n'
        att_bytes = b"small-evidence-bytes"
        att_sha = _sha256(att_bytes)
        self.tr_a.call(
            {
                "op": "stage_write",
                "protocol_version": 2,
                "project_id": pid,
                "staging_id": "st-meta",
                "role": "thread",
                "item_id": "t-pilot",
                "offset": 0,
                "data_b64": base64.b64encode(thread_bytes).decode("ascii"),
            }
        )
        self.tr_a.call(
            {
                "op": "stage_write",
                "protocol_version": 2,
                "project_id": pid,
                "staging_id": "st-meta",
                "role": "attachment",
                "item_id": att_sha,
                "offset": 0,
                "data_b64": base64.b64encode(att_bytes).decode("ascii"),
            }
        )

        # Unverified locator blocked
        with self.assertRaises(sync_mod.SyncError) as ctx:
            self.tr_a.call(
                {
                    "op": "ext_publish",
                    "protocol_version": 2,
                    "project_id": pid,
                    "expected_revision": 0,
                    "publish_nonce": "pub-bad-0001",
                    "external_store": store,
                    "manifest_locator": _make_manifest_locator(verify_kind="none"),
                    "checkpoint": {"summary": "bad"},
                }
            )
        self.assertEqual(ctx.exception.code, "unverified_locator")

        # md5_only without md5 blocked
        with self.assertRaises(sync_mod.SyncError) as ctx:
            self.tr_a.call(
                {
                    "op": "ext_publish",
                    "protocol_version": 2,
                    "project_id": pid,
                    "expected_revision": 0,
                    "publish_nonce": "pub-bad-0002",
                    "external_store": store,
                    "manifest_locator": _make_manifest_locator(verify_kind="md5_only", include_md5=False),
                    "checkpoint": {"summary": "bad"},
                }
            )
        self.assertEqual(ctx.exception.code, "unverified_locator")

        # Wrong folder_id blocked
        with self.assertRaises(sync_mod.SyncError) as ctx:
            hub_v2.ext_publish_with_receipt(
                self.tr_a,
                project_id=pid,
                expected_revision=0,
                external_store=_external_store(pid, folder_id="1WrongFolderId99999"),
                manifest_locator=_make_manifest_locator(verify_kind="md5_only", include_md5=True),
                checkpoint={"summary": "wrong folder"},
                publish_nonce="pub-bad-0003",
            )
        self.assertEqual(ctx.exception.code, "external_store_mismatch")

        # Valid md5_only with md5 + staged thread/attachment succeeds
        pub = hub_v2.ext_publish_with_receipt(
            self.tr_a,
            project_id=pid,
            expected_revision=0,
            external_store=store,
            manifest_locator=_make_manifest_locator(verify_kind="md5_only", include_md5=True),
            checkpoint={"summary": "ok md5_only", "file_count": 3, "total_bytes": 555},
            publish_nonce="pub-good-0001",
            staging_id="st-meta",
            threads=[{"thread_id": "t-pilot", "sha256": _sha256(thread_bytes)}],
            attachments=[{"sha256": att_sha, "name": "proof.txt"}],
        )
        self.assertEqual(pub["project"]["revision"], 1)
        cp_hash = pub["project"]["published_checkpoint"]["checkpoint_hash"]

        # ext_get_checkpoint returns locator + threads + attachments
        cp_info = hub_v2.ext_get_checkpoint(self.tr_b, project_id=pid)
        self.assertEqual(cp_info["manifest_locator"]["verify_kind"], "md5_only")
        self.assertEqual(len(cp_info["threads"]), 1)
        self.assertEqual(len(cp_info["attachments"]), 1)

        # v2 download_chunk allows thread/attachment, forbids doc_file/bundle
        dl_t = self.tr_b.call(
            {
                "op": "download_chunk",
                "protocol_version": 2,
                "project_id": pid,
                "rev": 1,
                "checkpoint_hash": cp_hash,
                "role": "thread",
                "item_id": "t-pilot",
            }
        )
        self.assertEqual(base64.b64decode(dl_t["data_b64"]), thread_bytes)
        with self.assertRaises(sync_mod.SyncError) as ctx:
            self.tr_b.call(
                {
                    "op": "download_chunk",
                    "protocol_version": 2,
                    "project_id": pid,
                    "rev": 1,
                    "checkpoint_hash": cp_hash,
                    "role": "doc_file",
                    "item_id": "notes.txt",
                }
            )
        self.assertEqual(ctx.exception.code, "external_blob_disallows_hub_payload")

    def test_off_off_on_ownership_change_crash_boundary_and_lease_checker(self) -> None:
        pid = "thung-qua-tet"
        store = _external_store(pid)
        hub_v2.register_external_project(
            self.home_a,
            self.tr_a,
            project_id=pid,
            local_path=self.proj_a,
            external_store=store,
            kind="docs",
        )
        lease_ok = hub_v2.make_lease_checker(self.tr_a, project_id=pid, expected_revision=0)
        self.assertEqual(lease_ok(), (True, ""))

        # Toggle OFF -> rev 1
        hub_v2.toggle_project_sync_v2(self.home_a, self.tr_a, project_id=pid, enabled=False)
        ok, reason = lease_ok()
        self.assertFalse(ok)
        self.assertIn("sync_disabled", reason)
        with self.assertRaises(sync_mod.SyncError) as ctx:
            hub_v2.ext_publish_with_receipt(
                self.tr_a,
                project_id=pid,
                expected_revision=0,
                external_store=store,
                manifest_locator=_make_manifest_locator(),
                checkpoint={"summary": "while off"},
                publish_nonce="pub-off-0001",
            )
        self.assertEqual(ctx.exception.code, "sync_disabled")

        # Toggle ON -> rev 2; stale expected_revision=0 MUST STILL BE BLOCKED!
        hub_v2.toggle_project_sync_v2(self.home_a, self.tr_a, project_id=pid, enabled=True)
        ok, reason = lease_ok()
        self.assertFalse(ok)
        self.assertIn("revision_mismatch", reason)
        with self.assertRaises(sync_mod.SyncError) as ctx:
            hub_v2.ext_publish_with_receipt(
                self.tr_a,
                project_id=pid,
                expected_revision=0,
                external_store=store,
                manifest_locator=_make_manifest_locator(),
                checkpoint={"summary": "stale after off-on"},
                publish_nonce="pub-stale-0001",
            )
        self.assertEqual(ctx.exception.code, "revision_mismatch")

        # Crash boundary BEFORE state.json replace keeps rev=2 and published_checkpoint=None
        crash_tr = sync_mod.LocalHubTransport(
            hub_root=self.hub_root,
            machine_id="desktop-kgchmet",
            env_overrides={"TRAODOI_HUB_FAIL_BEFORE_STATE_REPLACE": "1"},
        )
        with self.assertRaises(sync_mod.SyncError) as ctx:
            hub_v2.ext_publish_with_receipt(
                crash_tr,
                project_id=pid,
                expected_revision=2,
                external_store=store,
                manifest_locator=_make_manifest_locator(),
                checkpoint={"summary": "crash"},
                publish_nonce="pub-crash-0001",
            )
        self.assertEqual(ctx.exception.code, "simulated_crash_before_state_replace")
        st = self.tr_a.call({"op": "get_project", "project_id": pid})["project"]
        self.assertEqual(st["revision"], 2)
        self.assertIsNone(st["published_checkpoint"])

        # Real publish at rev 2 -> rev 3, then machine B claims -> rev 4, machine A blocked by not_active_host
        pub = hub_v2.ext_publish_with_receipt(
            self.tr_a,
            project_id=pid,
            expected_revision=2,
            external_store=store,
            manifest_locator=_make_manifest_locator(),
            checkpoint={"summary": "valid"},
            publish_nonce="pub-valid-0001",
        )
        self.assertEqual(pub["project"]["revision"], 3)
        cp_hash = pub["project"]["published_checkpoint"]["checkpoint_hash"]
        hub_v2.ext_claim_with_receipt(
            self.tr_b,
            project_id=pid,
            expected_revision=3,
            expected_checkpoint_hash=cp_hash,
            claim_nonce="clm-valid-0001",
        )
        with self.assertRaises(sync_mod.SyncError) as ctx:
            hub_v2.ext_publish_with_receipt(
                self.tr_a,
                project_id=pid,
                expected_revision=4,
                external_store=store,
                manifest_locator=_make_manifest_locator(b"new\n"),
                checkpoint={"summary": "after claim"},
                publish_nonce="pub-lost-owner-0001",
            )
        self.assertEqual(ctx.exception.code, "not_active_host")

    def test_concurrent_claim_single_winner_and_lost_reply_idempotency(self) -> None:
        pid = "thung-qua-tet"
        store = _external_store(pid)
        hub_v2.register_external_project(
            self.home_a,
            self.tr_a,
            project_id=pid,
            local_path=self.proj_a,
            external_store=store,
            kind="docs",
        )
        loc = _make_manifest_locator()
        first = hub_v2.ext_publish_with_receipt(
            self.tr_a,
            project_id=pid,
            expected_revision=0,
            external_store=store,
            manifest_locator=loc,
            checkpoint={"summary": "first"},
            publish_nonce="pub-idem-0001",
        )
        self.assertFalse(first["idempotent_replay"])
        self.assertEqual(first["project"]["revision"], 1)
        cp_hash = first["project"]["published_checkpoint"]["checkpoint_hash"]

        # Lost-reply recovery readback
        rec = hub_v2.recover_publish_receipt(self.tr_a, project_id=pid, publish_nonce="pub-idem-0001")
        self.assertTrue(rec["found"])
        self.assertEqual(rec["receipt"]["rev"], 1)
        self.assertEqual(rec["receipt"]["checkpoint_hash"], cp_hash)

        # Replaying same ext_publish nonce does NOT duplicate revision!
        replay = hub_v2.ext_publish_with_receipt(
            self.tr_a,
            project_id=pid,
            expected_revision=0,
            external_store=store,
            manifest_locator=loc,
            checkpoint={"summary": "first"},
            publish_nonce="pub-idem-0001",
        )
        self.assertTrue(replay["idempotent_replay"])
        self.assertEqual(replay["project"]["revision"], 1)

        # Reusing same nonce with DIFFERENT payload fails with nonce_conflict
        with self.assertRaises(sync_mod.SyncError) as ctx:
            hub_v2.ext_publish_with_receipt(
                self.tr_a,
                project_id=pid,
                expected_revision=0,
                external_store=store,
                manifest_locator=_make_manifest_locator(b"different\n"),
                checkpoint={"summary": "tampered"},
                publish_nonce="pub-idem-0001",
            )
        self.assertEqual(ctx.exception.code, "nonce_conflict")

        # Two machines race claim on rev=1 -> strictly 1 winner, 1 loser!
        tr_c = sync_mod.LocalHubTransport(hub_root=self.hub_root, machine_id="macbook-aux")
        barrier = threading.Barrier(2)
        results: list[tuple[str, bool, str]] = []
        lock = threading.Lock()

        def _race(tr, name: str, nonce: str):
            barrier.wait()
            try:
                res = hub_v2.ext_claim_with_receipt(
                    tr,
                    project_id=pid,
                    expected_revision=1,
                    expected_checkpoint_hash=cp_hash,
                    claim_nonce=nonce,
                )
                with lock:
                    results.append((name, True, str(res["project"]["revision"])))
            except sync_mod.SyncError as exc:
                with lock:
                    results.append((name, False, exc.code))

        t1 = threading.Thread(target=_race, args=(self.tr_b, "macbook-tam", "clm-race-0001"))
        t2 = threading.Thread(target=_race, args=(tr_c, "macbook-aux", "clm-race-0002"))
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)
        winners = [r for r in results if r[1]]
        losers = [r for r in results if not r[1]]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(len(losers), 1, results)
        self.assertEqual(losers[0][2], "claim_rejected_revision")

        # Winner replays same claim_nonce -> idempotent_replay=True, rev stays 2
        winner_name = winners[0][0]
        winner_tr = self.tr_b if winner_name == "macbook-tam" else tr_c
        winner_nonce = "clm-race-0001" if winner_name == "macbook-tam" else "clm-race-0002"
        claim_replay = hub_v2.ext_claim_with_receipt(
            winner_tr,
            project_id=pid,
            expected_revision=1,
            expected_checkpoint_hash=cp_hash,
            claim_nonce=winner_nonce,
        )
        self.assertTrue(claim_replay["idempotent_replay"])
        self.assertEqual(claim_replay["project"]["revision"], 2)

    def test_ext_retention_preserves_retained_attachments_and_prunes_old_checkpoints(self) -> None:
        pid = "thung-qua-tet"
        store = _external_store(pid)
        hub_v2.register_external_project(
            self.home_a,
            self.tr_a,
            project_id=pid,
            local_path=self.proj_a,
            external_store=store,
            kind="docs",
        )
        att_shas = []
        for idx in range(5):
            att_data = f"att-payload-{idx}".encode("utf-8")
            sha = _sha256(att_data)
            att_shas.append(sha)
            sid = f"st-ret-{idx}"
            self.tr_a.call(
                {
                    "op": "stage_begin",
                    "protocol_version": 2,
                    "project_id": pid,
                    "staging_id": sid,
                    "expected_revision": idx,
                    "expected_bytes": len(att_data),
                }
            )
            self.tr_a.call(
                {
                    "op": "stage_write",
                    "protocol_version": 2,
                    "project_id": pid,
                    "staging_id": sid,
                    "role": "attachment",
                    "item_id": sha,
                    "offset": 0,
                    "data_b64": base64.b64encode(att_data).decode("ascii"),
                }
            )
            hub_v2.ext_publish_with_receipt(
                self.tr_a,
                project_id=pid,
                expected_revision=idx,
                external_store=store,
                manifest_locator=_make_manifest_locator(f"m-{idx}".encode("utf-8")),
                checkpoint={"summary": f"rev {idx + 1}"},
                publish_nonce=f"pub-ret-000{idx}",
                staging_id=sid,
                attachments=[{"sha256": sha, "name": f"a{idx}.txt"}],
            )
        st = self.tr_a.call({"op": "get_project", "project_id": pid})["project"]
        self.assertEqual(st["retained_checkpoints"], [3, 4, 5])
        aroot = self.hub_root / "projects" / pid / "attachments"
        kept_atts = {p.name for p in aroot.iterdir()}
        self.assertEqual(kept_atts, set(att_shas[2:]))

    def test_ext_publish_git_source_remote_and_external_bundle_contracts(self) -> None:
        git_dir = self.root / "salework_dev_git"
        git_dir.mkdir()
        (git_dir / ".git").mkdir()

        # Project without approved_origin rejects git_source=remote, accepts external_bundle
        pid_no_orig = "git-ext-bundle"
        store1 = _external_store(pid_no_orig)
        hub_v2.register_external_project(
            self.home_a,
            self.tr_a,
            project_id=pid_no_orig,
            local_path=git_dir,
            external_store=store1,
            kind="git",
            approved_origin="",
        )
        commit = "1" * 40
        tree = "2" * 40
        with self.assertRaises(sync_mod.SyncError) as ctx:
            hub_v2.ext_publish_with_receipt(
                self.tr_a,
                project_id=pid_no_orig,
                expected_revision=0,
                external_store=store1,
                manifest_locator=_make_manifest_locator(),
                checkpoint={"branch": "main", "commit_sha": commit, "tree_sha": tree, "git_source": "remote"},
                publish_nonce="pub-git-0001",
            )
        self.assertEqual(ctx.exception.code, "missing_approved_origin")

        with self.assertRaises(sync_mod.SyncError) as ctx:
            hub_v2.ext_publish_with_receipt(
                self.tr_a,
                project_id=pid_no_orig,
                expected_revision=0,
                external_store=store1,
                manifest_locator=_make_manifest_locator(),
                checkpoint={"branch": "main", "commit_sha": commit, "tree_sha": tree, "git_source": "external_bundle"},
                publish_nonce="pub-git-0002",
            )
        self.assertEqual(ctx.exception.code, "invalid_locator")

        bundle_loc = _make_manifest_locator(
            b"bundle-bytes",
            drive_file_id="1BundleDriveFileId0001",
            remote_path=f"{pid_no_orig}/objects/aa/{'3'*64}",
        )
        bundle_loc["bundle_ref"] = "refs/heads/main"
        pub_b = hub_v2.ext_publish_with_receipt(
            self.tr_a,
            project_id=pid_no_orig,
            expected_revision=0,
            external_store=store1,
            manifest_locator=_make_manifest_locator(),
            checkpoint={
                "branch": "main",
                "commit_sha": commit,
                "tree_sha": tree,
                "git_source": "external_bundle",
                "git_bundle_locator": bundle_loc,
                "summary": "external git bundle",
            },
            publish_nonce="pub-git-0003",
        )
        self.assertEqual(pub_b["project"]["revision"], 1)
        got_cp = hub_v2.ext_get_checkpoint(self.tr_b, project_id=pid_no_orig)
        self.assertEqual(got_cp["checkpoint_meta"]["git_bundle_locator"]["drive_file_id"], "1BundleDriveFileId0001")

        # Project with approved_origin accepts git_source=remote
        pid_remote = "salework-dev"
        store2 = _external_store(pid_remote)
        hub_v2.register_external_project(
            self.home_a,
            self.tr_a,
            project_id=pid_remote,
            local_path=git_dir,
            external_store=store2,
            kind="git",
            approved_origin="https://github.com/nguyenduytamgithub/salework-auto.git",
        )
        pub_r = hub_v2.ext_publish_with_receipt(
            self.tr_a,
            project_id=pid_remote,
            expected_revision=0,
            external_store=store2,
            manifest_locator=_make_manifest_locator(),
            checkpoint={"branch": "main", "commit_sha": commit, "tree_sha": tree, "git_source": "remote"},
            publish_nonce="pub-git-0004",
        )
        self.assertEqual(pub_r["project"]["revision"], 1)


class SyncBackgroundUiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="traodoi-r44-ui-")
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_controller_enforces_single_write_per_project_and_drops_closed_events(self) -> None:
        ctrl = sync_ui.SyncBackgroundController()
        gate = threading.Event()
        events_seen: list[tuple] = []

        def _slow_write(progress_cb):
            progress_cb({"phase": "upload", "done": 1, "total": 2})
            gate.wait(timeout=5.0)
            return "done-a"

        ok1, _ = ctrl.start_project_write(
            "proj-a",
            "gửi bàn giao",
            _slow_write,
            on_progress=lambda pid, op, ev: events_seen.append(("prog", pid, op, ev["done"])),
            on_done=lambda res: events_seen.append(("done", res)),
            on_error=lambda exc: events_seen.append(("err", str(exc))),
        )
        self.assertTrue(ok1)

        # Overlapping write on SAME project is rejected immediately!
        ok_dup, reason = ctrl.start_project_write(
            "proj-a",
            "nhận tiếp nối",
            lambda _cb: "should-not-run",
            on_done=lambda _r: None,
            on_error=lambda _e: None,
        )
        self.assertFalse(ok_dup)
        self.assertIn("proj-a", reason)

        # Write on DIFFERENT project runs concurrently and succeeds!
        done_b = threading.Event()
        ok_b, _ = ctrl.start_project_write(
            "proj-b",
            "bật/tắt",
            lambda _cb: "done-b",
            on_done=lambda res: (events_seen.append(("done", res)), done_b.set()),
            on_error=lambda _e: None,
        )
        self.assertTrue(ok_b)

        gate.set()
        self.assertTrue(ctrl.wait_all_threads(timeout=5.0))
        ctrl.drain(lambda: True)
        self.assertIn(("prog", "proj-a", "gửi bàn giao", 1), events_seen)
        self.assertIn(("done", "done-a"), events_seen)
        self.assertIn(("done", "done-b"), events_seen)

        # Destroyed-widget guard: late result after mark_closed MUST NOT fire callback!
        late_called = []
        gate2 = threading.Event()
        ok2, _ = ctrl.start_project_write(
            "proj-a",
            "gửi bàn giao",
            lambda cb: (gate2.wait(timeout=5.0), cb({"phase": "late"}), "late-res")[2],
            on_progress=lambda *_a: late_called.append("progress"),
            on_done=lambda _r: late_called.append("done"),
            on_error=lambda _e: late_called.append("error"),
        )
        self.assertTrue(ok2)
        ctrl.mark_closed()
        gate2.set()
        self.assertTrue(ctrl.wait_all_threads(timeout=5.0))
        ctrl.drain(lambda: False)
        self.assertEqual(late_called, [])

    def test_tk_dialog_nonblocking_refresh_stale_cache_recovery_block_and_close_safety(self) -> None:
        # Pre-seed stale cache (10 minutes old) + unfinished recovery journal
        cached_projects = [
            {
                "project_id": "thung-qua-tet",
                "name": "THÙNG QUÀ TẾT",
                "kind": "docs",
                "storage_mode": "external_blob",
                "sync_enabled": True,
                "active_host": "desktop-kgchmet",
                "revision": 2,
                "local_path": str(self.root / "thung-qua-tet"),
                "local_exists": True,
                "pending_offline_handoff": False,
                "published_checkpoint": {
                    "rev": 2,
                    "branch": "docs",
                    "commit_sha": "a" * 40,
                    "file_count": 5966,
                },
            }
        ]
        (self.root / "thung-qua-tet").mkdir()
        hub_v2.save_catalog_cache(
            self.home,
            cached_projects,
            machine_id="desktop-kgchmet",
            fetched_epoch=time.time() - 600.0,
        )
        jdir = self.home / "sync_journals"
        jdir.mkdir(parents=True, exist_ok=True)
        (jdir / "thung-qua-tet.json").write_text(
            json.dumps(
                {
                    "status": "applying",
                    "phase": "delta_apply",
                    "recovery_path": str(self.root / "recovery-tmp"),
                    "blocks_open": True,
                    "blocks_send": True,
                }
            ),
            encoding="utf-8",
        )

        # Slow transport gated by an event so we prove open_sync_dialog returns immediately!
        gate = threading.Event()
        calls = {"count": 0}

        class _GatedTransport(sync_mod.HubTransport):
            machine_id = "desktop-kgchmet"

            def call(self, payload: dict) -> dict:
                calls["count"] += 1
                gate.wait(timeout=5.0)
                return {"ok": True, "machine": self.machine_id, "projects": cached_projects}

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        root.withdraw()
        try:
            t0 = time.monotonic()
            win = sync_ui.open_sync_dialog(
                root,
                bus_home=self.home,
                transport=_GatedTransport(),
                cache_stale_seconds=60.0,
                poll_interval_ms=20,
            )
            elapsed = time.monotonic() - t0
            # Dialog MUST open immediately from aged cache without blocking on slow Hub!
            self.assertLess(elapsed, 2.0)
            self.assertIn("QUÁ TUỔI", win._sync_cache_var.get())
            tree = win._sync_tree
            self.assertIn("thung-qua-tet", tree.get_children())
            row_vals = tree.item("thung-qua-tet", "values")
            self.assertIn("[Drive]", row_vals[1])
            self.assertIn("Cần phục hồi", row_vals[4])

            # Release slow Hub and pump Tk loop -> cache refreshes to fresh!
            gate.set()
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and "QUÁ TUỔI" in win._sync_cache_var.get():
                root.update()
                time.sleep(0.02)
            self.assertNotIn("QUÁ TUỔI", win._sync_cache_var.get())
            self.assertIn("Đã tải 1 dự án", win._sync_status_var.get())

            # Close safety: start another gated refresh, destroy window BEFORE worker finishes!
            gate.clear()
            win._sync_refresh()
            time.sleep(0.05)
            win.destroy()
            root.update()
            gate.set()
            win._sync_controller.wait_all_threads(timeout=5.0)
            # Pumping Tk after late worker completion MUST NOT raise TclError!
            for _ in range(5):
                root.update()
                time.sleep(0.02)
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass

    def test_tk_dialog_recovery_blocks_open_and_send_and_runs_send_on_worker_thread(self) -> None:
        proj_dir = self.root / "thung-qua-tet"
        proj_dir.mkdir()
        sync_mod.set_local_project_entry(self.home, "thung-qua-tet", proj_dir)
        project_item = {
            "project_id": "thung-qua-tet",
            "name": "THÙNG QUÀ TẾT",
            "kind": "docs",
            "storage_mode": "external_blob",
            "sync_enabled": True,
            "active_host": "desktop-kgchmet",
            "revision": 1,
            "local_path": str(proj_dir),
            "local_exists": True,
            "pending_offline_handoff": False,
            "published_checkpoint": {"rev": 1, "branch": "docs", "commit_sha": "b" * 40, "checkpoint_hash": "c" * 64},
        }
        jdir = self.home / "sync_journals"
        jdir.mkdir(parents=True, exist_ok=True)
        jfile = jdir / "thung-qua-tet.json"
        jfile.write_text(
            json.dumps({"status": "applying", "phase": "rename_tree", "blocks_open": True, "blocks_send": True}),
            encoding="utf-8",
        )

        class _StaticTransport(sync_mod.HubTransport):
            machine_id = "desktop-kgchmet"

            def call(self, payload: dict) -> dict:
                return {"ok": True, "machine": self.machine_id, "projects": [project_item]}

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        root.withdraw()
        opened_paths: list[str] = []
        worker_threads: list[bool] = []
        try:
            win = sync_ui.open_sync_dialog(
                root,
                bus_home=self.home,
                transport=_StaticTransport(),
                on_open_project=lambda p: opened_paths.append(p),
                poll_interval_ms=20,
            )
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and "thung-qua-tet" not in win._sync_tree.get_children():
                root.update()
                time.sleep(0.02)
            win._sync_tree.selection_set("thung-qua-tet")
            root.update()

            def _find_button(text: str):
                for child in win.winfo_children():
                    for sub in child.winfo_children():
                        if isinstance(sub, tk.Button) and sub.cget("text") == text:
                            return sub
                raise AssertionError(f"Button not found: {text}")

            open_btn = _find_button("Mở thư mục dự án")
            send_btn = _find_button("Gửi bàn giao")

            # While journal is active, both Open and Send MUST be blocked!
            with patch.object(sync_ui.messagebox, "showerror") as mock_err:
                open_btn.invoke()
                self.assertEqual(opened_paths, [])
                self.assertEqual(mock_err.call_count, 1)
                send_btn.invoke()
                self.assertEqual(mock_err.call_count, 2)

            # Clear recovery journal -> Send asks scope on main thread, runs handoff_send on worker thread!
            jfile.unlink()
            main_tid = threading.get_ident()

            def _fake_send(home, tr, *, project_id, summary="", selected_thread_ids=None, progress_cb=None, **kw):
                worker_threads.append(threading.get_ident() != main_tid)
                if progress_cb:
                    progress_cb({"phase": "Tải lên", "done": 2, "total": 4, "bytes_done": 2048, "bytes_total": 4096, "message": "đang tải"})
                return {"project": {**project_item, "revision": 2}}

            with patch.object(sync_ui.simpledialog, "askstring", return_value="test send"), \
                 patch.object(sync_mod, "handoff_send", side_effect=_fake_send), \
                 patch.object(sync_ui.messagebox, "showinfo") as mock_info:
                send_btn.invoke()
                win._sync_controller.wait_all_threads(timeout=5.0)
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and mock_info.call_count < 1:
                    root.update()
                    time.sleep(0.02)
                self.assertEqual(worker_threads, [True])
                self.assertEqual(mock_info.call_count, 1)
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


class GitScanAllowlistAndTrailerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="traodoi-r44-scan-")
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir(parents=True)
        self.hub_root = self.root / "hub"
        self.hub_root.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _init_repo(self, name: str) -> Path:
        repo = self.root / name
        repo.mkdir(parents=True)
        sync_mod._run_git(repo, ["init", "-b", "main"])
        sync_mod._run_git(repo, ["config", "--local", "user.name", "Test User"])
        sync_mod._run_git(repo, ["config", "--local", "user.email", "tester@example.test"])
        return repo

    def test_commit_trailer_rules_and_reserved_email_domains(self) -> None:
        # Reserved RFC 2606/6761 domains are exempt; real non-reserved domain is blocked.
        reserved_lines = "\n".join(
            [
                "a@" + "example.com",
                "b@" + "sub.example.org",
                "c@" + "example.net",
                "d@" + "unit.test",
                "e@" + "host.invalid",
                "f@" + "dev.localhost",
            ]
        )
        self.assertEqual(sync_mod.scan_text_for_secrets(reserved_lines), [])
        non_reserved = "contact@" + "realvendor.org"
        self.assertEqual(sync_mod.scan_text_for_secrets(non_reserved), [(1, "email")])

        # 1. Valid final trailer block: Co-Authored-By / Signed-off-by skip email ONLY.
        repo_ok = self._init_repo("trailer-ok")
        (repo_ok / "ok.txt").write_text("clean\n", encoding="utf-8")
        sync_mod._run_git(repo_ok, ["add", "ok.txt"])
        ok_msg = (
            "Normal commit subject\n\n"
            "Co-Authored-By: Partner <partner@" + "realvendor.org>\n"
            "Signed-off-by: Maintainer <maint@" + "realvendor.org>\n"
        )
        sync_mod._run_git(repo_ok, ["commit", "-m", ok_msg])
        self.assertEqual(sync_mod.scan_git_reachable_history(repo_ok, "main"), [])

        # 2. Non-email secret on valid Co-Authored-By trailer line MUST STILL BE BLOCKED.
        repo_sec = self._init_repo("trailer-secret")
        (repo_sec / "ok.txt").write_text("clean\n", encoding="utf-8")
        sync_mod._run_git(repo_sec, ["add", "ok.txt"])
        sec_msg = (
            "Subject\n\n"
            "Co-Authored-By: " + "app_" + "secret=FIXTURE_TRAILER_SECRET_99 <partner@" + "realvendor.org>\n"
        )
        sync_mod._run_git(repo_sec, ["commit", "-m", sec_msg])
        viols_sec = sync_mod.scan_git_reachable_history(repo_sec, "main")
        self.assertTrue(any(v["pattern"] == "password_assign" for v in viols_sec))

        # 2b. Extra email outside structured identity span on a trailer line MUST BE BLOCKED!
        for idx, bad_trailer in enumerate(
            [
                "Co-Authored-By: Partner <partner@" + "realvendor.org> leak@" + "realvendor.org\n",
                "Co-Authored-By: leak@" + "realvendor.org <partner@" + "realvendor.org>\n",
                "Co-Authored-By: bare@" + "realvendor.org\n",
            ]
        ):
            repo_bad = self._init_repo(f"trailer-extra-email-{idx}")
            (repo_bad / "ok.txt").write_text("clean\n", encoding="utf-8")
            sync_mod._run_git(repo_bad, ["add", "ok.txt"])
            sync_mod._run_git(repo_bad, ["commit", "-m", "Subject\n\n" + bad_trailer])
            viols_bad = sync_mod.scan_git_reachable_history(repo_bad, "main")
            self.assertTrue(any(v["pattern"] == "email" for v in viols_bad), f"Expected email hit for case {idx}")

        # 3. Co-Authored-By OUTSIDE final trailer block MUST BE BLOCKED for email.
        repo_mid = self._init_repo("trailer-outside")
        (repo_mid / "ok.txt").write_text("clean\n", encoding="utf-8")
        sync_mod._run_git(repo_mid, ["add", "ok.txt"])
        mid_msg = (
            "Subject\n\n"
            "Co-Authored-By: Partner <partner@" + "realvendor.org>\n\n"
            "Trailing non-trailer body paragraph.\n"
        )
        sync_mod._run_git(repo_mid, ["commit", "-m", mid_msg])
        viols_mid = sync_mod.scan_git_reachable_history(repo_mid, "main")
        self.assertTrue(any(v["pattern"] == "email" for v in viols_mid))

    def test_binary_blob_pinning_blocks_unlisted_secret_and_dual_mode_alias(self) -> None:
        # 1. Unlisted non-UTF-8 blob with planted secret is ALWAYS blocked under default allow_binary=False.
        repo = self._init_repo("bin-guard")
        payload = b"\xff\x00\n" + ("pass" + "word=UNLISTED_BINARY_SECRET_123\n").encode("utf-8")
        (repo / "vendor.dll").write_bytes(payload)
        sync_mod._run_git(repo, ["add", "vendor.dll"])
        sync_mod._run_git(repo, ["commit", "-m", "add binary"])
        blob_sha = sync_mod._run_git(repo, ["rev-parse", "HEAD:vendor.dll"]).stdout.strip()
        viols = sync_mod.scan_git_reachable_history(repo, "main")
        self.assertEqual(len(viols), 1)
        self.assertEqual(viols[0]["pattern"], "khong_phai_utf8")

        allow_one = {
            "schema": 1,
            "project_id": "traodoi",
            "text_findings": [],
            "binary_blobs": [{"blob_sha": blob_sha, "path": "vendor.dll", "mode": "100644"}],
        }
        # Unpinned digest MUST be rejected unless it matches the reviewed policy digest!
        with self.assertRaises(sync_mod.SyncError) as unpinned:
            sync_mod.scan_git_reachable_history(repo, "main", project_id="traodoi", scan_allowlist=allow_one)
        self.assertEqual(unpinned.exception.code, "git_scan_allowlist_unapproved_digest")

        digest_one = sync_mod._canonical_git_scan_allowlist_sha256(allow_one)
        with patch.dict(sync_mod._APPROVED_GIT_SCAN_ALLOWLIST_SHA256, {"traodoi": digest_one}, clear=True):
            self.assertEqual(
                sync_mod.scan_git_reachable_history(repo, "main", project_id="traodoi", scan_allowlist=allow_one),
                [],
            )

        # 2. Same binary blob added at second path with mode 100755 -> MUST BE BLOCKED because not all occurrences match!
        (repo / "alias.bin").write_bytes(payload)
        sync_mod._run_git(repo, ["add", "alias.bin"])
        sync_mod._run_git(repo, ["update-index", "--chmod=+x", "alias.bin"])
        sync_mod._run_git(repo, ["commit", "-m", "add executable alias of same blob"])
        with patch.dict(sync_mod._APPROVED_GIT_SCAN_ALLOWLIST_SHA256, {"traodoi": digest_one}, clear=True):
            viols_dual = sync_mod.scan_git_reachable_history(repo, "main", project_id="traodoi", scan_allowlist=allow_one)
        self.assertEqual(len(viols_dual), 1)
        self.assertEqual(viols_dual[0]["pattern"], "khong_phai_utf8")

        # Allowing BOTH exact (blob_sha, path, mode) entries passes; wrong mode still blocks.
        allow_wrong_mode = {
            "schema": 1,
            "project_id": "traodoi",
            "text_findings": [],
            "binary_blobs": [
                {"blob_sha": blob_sha, "path": "vendor.dll", "mode": "100644"},
                {"blob_sha": blob_sha, "path": "alias.bin", "mode": "100644"},
            ],
        }
        digest_wrong = sync_mod._canonical_git_scan_allowlist_sha256(allow_wrong_mode)
        with patch.dict(sync_mod._APPROVED_GIT_SCAN_ALLOWLIST_SHA256, {"traodoi": digest_wrong}, clear=True):
            self.assertEqual(
                len(sync_mod.scan_git_reachable_history(repo, "main", project_id="traodoi", scan_allowlist=allow_wrong_mode)),
                1,
            )
        allow_both = {
            "schema": 1,
            "project_id": "traodoi",
            "text_findings": [],
            "binary_blobs": [
                {"blob_sha": blob_sha, "path": "vendor.dll", "mode": "100644"},
                {"blob_sha": blob_sha, "path": "alias.bin", "mode": "100755"},
            ],
        }
        digest_both = sync_mod._canonical_git_scan_allowlist_sha256(allow_both)
        with patch.dict(sync_mod._APPROVED_GIT_SCAN_ALLOWLIST_SHA256, {"traodoi": digest_both}, clear=True):
            self.assertEqual(
                sync_mod.scan_git_reachable_history(repo, "main", project_id="traodoi", scan_allowlist=allow_both),
                [],
            )

    def test_text_blob_pinning_rescan_on_edit_project_isolation_and_remote_gate(self) -> None:
        repo = self._init_repo("text-pin")
        fixture_line = "marker = " + "TRAODOI_SECRET_" + "MARKER_FIXTURE1\n"
        (repo / "fixture.py").write_text(fixture_line, encoding="utf-8")
        sync_mod._run_git(repo, ["add", "fixture.py"])
        sync_mod._run_git(repo, ["commit", "-m", "fixture commit"])
        blob_v1 = sync_mod._run_git(repo, ["rev-parse", "HEAD:fixture.py"]).stdout.strip()

        allow_traodoi = {
            "schema": 1,
            "project_id": "traodoi",
            "text_findings": [
                {"blob_sha": blob_v1, "path": "fixture.py", "line": 1, "pattern": "secret_marker"},
            ],
            "binary_blobs": [],
        }
        digest_traodoi = sync_mod._canonical_git_scan_allowlist_sha256(allow_traodoi)

        # 1. Non-approved project (even with empty arrays and matching project_id!) MUST ALWAYS BE REJECTED!
        empty_other = {"schema": 1, "project_id": "salework-dev", "text_findings": [], "binary_blobs": []}
        with self.assertRaises(sync_mod.SyncError) as rej_proj:
            sync_mod.validate_git_scan_allowlist(empty_other, expected_project_id="salework-dev")
        self.assertEqual(rej_proj.exception.code, "git_scan_allowlist_project_not_approved")
        with self.assertRaises(sync_mod.SyncError) as rej_proj2:
            sync_mod.validate_git_scan_allowlist(empty_other)
        self.assertEqual(rej_proj2.exception.code, "git_scan_allowlist_project_not_approved")

        # 2. High-risk credential patterns (e.g. telegram_bot_token, private_key) MUST NEVER be allowlistable!
        for bad_pat in ("telegram_bot_token", "private_key", "github_token"):
            bad_allow = {
                "schema": 1,
                "project_id": "traodoi",
                "text_findings": [{"blob_sha": blob_v1, "path": "fixture.py", "line": 1, "pattern": bad_pat}],
                "binary_blobs": [],
            }
            with self.assertRaises(sync_mod.SyncError) as rej_pat:
                sync_mod.validate_git_scan_allowlist(bad_allow, expected_project_id="traodoi")
            self.assertEqual(rej_pat.exception.code, "invalid_git_scan_allowlist")

        # 3. Extra fields (e.g. storing values) MUST be rejected.
        with self.assertRaises(sync_mod.SyncError) as bad_schema:
            sync_mod.validate_git_scan_allowlist({**allow_traodoi, "extra": True}, expected_project_id="traodoi")
        self.assertEqual(bad_schema.exception.code, "invalid_git_scan_allowlist")

        # 4. Exact reviewed digest for project_id='traodoi' passes; non-approved project fails closed!
        with patch.dict(sync_mod._APPROVED_GIT_SCAN_ALLOWLIST_SHA256, {"traodoi": digest_traodoi}, clear=True):
            self.assertEqual(
                sync_mod.scan_git_reachable_history(repo, "main", project_id="traodoi", scan_allowlist=allow_traodoi),
                [],
            )
            with self.assertRaises(sync_mod.SyncError) as mis:
                sync_mod.scan_git_reachable_history(repo, "main", project_id="salework-dev", scan_allowlist=allow_traodoi)
            self.assertEqual(mis.exception.code, "git_scan_allowlist_project_not_approved")

            # Editing the file creates a NEW blob SHA -> MUST be scanned and blocked!
            (repo / "fixture.py").write_text(fixture_line + "# edited\n", encoding="utf-8")
            sync_mod._run_git(repo, ["add", "fixture.py"])
            sync_mod._run_git(repo, ["commit", "-m", "edit fixture"])
            viols_v2 = sync_mod.scan_git_reachable_history(repo, "main", project_id="traodoi", scan_allowlist=allow_traodoi)
            self.assertEqual(len(viols_v2), 1)
            self.assertEqual(viols_v2[0]["pattern"], "secret_marker")

        # 5. End-to-end set_git_scan_allowlist + handoff_send enforcement (both setter & send-time):
        tr = sync_mod.LocalHubTransport(hub_root=self.hub_root, machine_id="desktop-kgchmet")
        bare = self.root / "origin.git"
        sync_mod._run_git(self.root, ["init", "--bare", str(bare)])
        repo_a = self._init_repo("proj-traodoi")
        (repo_a / "fixture.py").write_text(fixture_line, encoding="utf-8")
        sync_mod._run_git(repo_a, ["add", "fixture.py"])
        sync_mod._run_git(repo_a, ["commit", "-m", "v1"])
        sync_mod._run_git(repo_a, ["remote", "add", "origin", str(bare)])
        sync_mod._run_git(repo_a, ["push", "-u", "origin", "main"])

        hub_v2.register_external_project(
            self.home,
            tr,
            project_id="traodoi",
            local_path=repo_a,
            external_store=_external_store("traodoi"),
            kind="git",
            approved_origin=str(bare),
        )
        hub_v2.register_external_project(
            self.home,
            tr,
            project_id="salework-dev",
            local_path=repo_a,
            external_store=_external_store("salework-dev"),
            kind="git",
            approved_origin=str(bare),
        )

        # Setter MUST refuse non-approved project (even empty!) and leave machine_projects.json untouched.
        other_file = self.root / "allow_salework.json"
        other_file.write_text(json.dumps(empty_other), encoding="utf-8")
        with self.assertRaises(sync_mod.SyncError) as set_rej:
            sync_mod.set_git_scan_allowlist(self.home, "salework-dev", other_file)
        self.assertEqual(set_rej.exception.code, "git_scan_allowlist_project_not_approved")
        self.assertNotIn("git_scan_allowlist", sync_mod.load_machine_config(self.home)["projects"]["salework-dev"])

        # Tampering machine_projects.json directly on disk for salework-dev MUST still fail closed at send time!
        cfg_tampered = sync_mod.load_machine_config(self.home)
        cfg_tampered["projects"]["salework-dev"]["git_scan_allowlist"] = empty_other
        sync_mod.save_machine_config(self.home, cfg_tampered)
        with patch("traodoi_sync_external.send_git") as mock_send_git:
            with self.assertRaises(sync_mod.SyncError) as blocked_tamper:
                sync_mod.handoff_send(self.home, tr, project_id="salework-dev", summary="tampered")
            self.assertEqual(blocked_tamper.exception.code, "git_scan_allowlist_project_not_approved")
            mock_send_git.assert_not_called()

        # Removing tampered entry: salework-dev still runs strict scan before send_git and blocks!
        cfg_clean = sync_mod.load_machine_config(self.home)
        cfg_clean["projects"]["salework-dev"].pop("git_scan_allowlist", None)
        sync_mod.save_machine_config(self.home, cfg_clean)
        with patch("traodoi_sync_external.send_git") as mock_send_git:
            with self.assertRaises(sync_mod.SyncError) as blocked:
                sync_mod.handoff_send(self.home, tr, project_id="salework-dev", summary="should block")
            self.assertEqual(blocked.exception.code, "secret_detected_in_git_history")
            mock_send_git.assert_not_called()

        # traodoi with its reviewed digest reaches send_git cleanly!
        allow_file = self.root / "allow_traodoi.json"
        allow_file.write_text(json.dumps(allow_traodoi), encoding="utf-8")
        with patch.dict(sync_mod._APPROVED_GIT_SCAN_ALLOWLIST_SHA256, {"traodoi": digest_traodoi}, clear=True):
            sync_mod.set_git_scan_allowlist(self.home, "traodoi", allow_file)
            with patch("traodoi_sync_external.send_git", return_value={"project": {"revision": 1}}) as mock_send_git:
                res = sync_mod.handoff_send(self.home, tr, project_id="traodoi", summary="allowed")
                self.assertEqual(res["project"]["revision"], 1)
                mock_send_git.assert_called_once()


if __name__ == "__main__":
    unittest.main()
