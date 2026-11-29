"""Foreign storage checkpoints through the real local Hub, with an in-memory Drive."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import traodoi_sync as sync
import traodoi_sync_hub_v2 as v2
from traodoi_sync_apply import DocumentApply
from traodoi_sync_drive import DriveSyncError, RcloneDriveStore
from test_traodoi_sync import _make_clean_thread


class MemoryDrive:
    locator = RcloneDriveStore.locator
    require_locator = RcloneDriveStore.require_locator

    def __init__(self, prefix, objects):
        self.prefix = prefix
        self.objects = objects

    def upload(self, rows, workspace, check_writable):
        check_writable()
        result = {}
        for source, expected in rows:
            digest = expected["sha256"]
            self.objects.setdefault((self.prefix, digest), source.read_bytes())
            result[digest] = {"drive_file_id": digest, "verification": "sha256"}
        return result

    def download(self, rows, workspace):
        result = {}
        for loc in rows:
            self.require_locator(loc)
            path = workspace / loc["sha256"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.objects[(self.prefix, loc["sha256"])])
            result[loc["sha256"]] = path
        return result


class ExternalCheckpointTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.pc_home = root / "pc-home"
        self.mac_home = root / "mac-home"
        self.pc_project = root / "pc" / "files"
        self.mac_project = root / "mac" / "files"
        self.pc_project.mkdir(parents=True)
        hub = root / "hub"
        self.pc = sync.LocalHubTransport(hub_root=hub, machine_id="windows-test")
        self.mac = sync.LocalHubTransport(hub_root=hub, machine_id="mac-test")
        v2.register_external_project(
            self.pc_home, self.pc, project_id="tet", local_path=self.pc_project,
            external_store={"backend": "rclone_gdrive", "folder_id": "folder_id"},
        )
        objects = {}
        def stores(_home, project):
            store = project["external_store"]
            return MemoryDrive(store["object_prefix"], objects), MemoryDrive(store["manifest_prefix"], objects)

        store_patch = patch("traodoi_sync_external._stores", side_effect=stores)
        store_patch.start()
        self.addCleanup(store_patch.stop)

    def publish(self):
        (self.pc_project / "original.txt").write_bytes(b"sample")
        return sync.handoff_send(
            self.pc_home, self.pc, project_id="tet", doc_allowlist=["original.txt"],
        )

    def test_two_machine_both_directions_with_an_explicit_rename(self):
        published = self.publish()
        self.assertEqual(1, published["project"]["published_checkpoint"]["file_count"])
        first = sync.handoff_receive(self.mac_home, self.mac, project_id="tet", target_dir=self.mac_project)
        self.assertTrue(first["applied"])
        self.assertEqual(b"sample", (self.mac_project / "original.txt").read_bytes())

        (self.mac_project / "original.txt").rename(self.mac_project / "renamed.txt")
        reply = sync.handoff_send(
            self.mac_home, self.mac, project_id="tet", doc_allowlist=["renamed.txt"],
            doc_removed_paths=["original.txt"],
        )
        self.assertEqual(1, reply["project"]["published_checkpoint"]["renamed_count"])
        second = sync.handoff_receive(self.pc_home, self.pc, project_id="tet")
        self.assertTrue(second["applied"])
        self.assertEqual(["renamed.txt"], [p.name for p in self.pc_project.iterdir()])
        self.assertEqual(b"sample", (self.pc_project / "renamed.txt").read_bytes())

    def test_lost_claim_reply_requires_matching_receipt_before_touching_target(self):
        self.publish()
        actual_call = self.mac.call

        def lose_claim_reply(payload):
            result = actual_call(payload)
            if payload["op"] == "claim":
                raise sync.SyncOfflineError("ssh_offline", "fixture reply lost")
            return result

        with patch.object(self.mac, "call", side_effect=lose_claim_reply):
            with self.assertRaises(sync.SyncError) as blocked:
                sync.handoff_receive(self.mac_home, self.mac, project_id="tet", target_dir=self.mac_project)
        self.assertTrue(blocked.exception.details["uncertain_delivery"])
        self.assertFalse(self.mac_project.exists())
        recovered = sync.recover_project(self.mac_home, self.mac, project_id="tet")
        self.assertTrue(recovered["applied"])
        self.assertEqual(b"sample", (self.mac_project / "original.txt").read_bytes())

    def test_rejected_claim_leaves_the_same_checkpoint_eligible_for_retry(self):
        self.publish()

        def change_revision(_project, _workspace):
            for enabled in (False, True):
                v2.toggle_project_sync_v2(self.pc_home, self.pc, project_id="tet", enabled=enabled)

        with self.assertRaises(sync.SyncError) as rejected:
            sync.handoff_receive(
                self.mac_home, self.mac, project_id="tet", target_dir=self.mac_project,
                on_before_claim=change_revision,
            )
        self.assertEqual("claim_rejected_revision", rejected.exception.code)
        self.assertFalse(self.mac_project.exists())
        self.assertFalse(sync.recover_project(self.mac_home, self.mac, project_id="tet")["recovered"])
        self.assertTrue(sync.handoff_receive(
            self.mac_home, self.mac, project_id="tet", target_dir=self.mac_project,
        )["applied"])
        self.assertEqual(b"sample", (self.mac_project / "original.txt").read_bytes())

    def test_recover_retries_the_same_claim_after_a_clean_document_rollback(self):
        self.publish()
        sync.handoff_receive(self.mac_home, self.mac, project_id="tet", target_dir=self.mac_project)
        (self.mac_project / "original.txt").write_bytes(b"updated on the other host")
        sent = sync.handoff_send(self.mac_home, self.mac, project_id="tet", doc_allowlist=["original.txt"])
        (self.pc_project / "local-notes.txt").write_bytes(b"local work")

        with patch.object(DocumentApply, "_promote", side_effect=DriveSyncError("fixture", "interrupted promotion")):
            with self.assertRaises(sync.SyncError) as interrupted:
                sync.handoff_receive(self.pc_home, self.pc, project_id="tet")
        self.assertEqual("fixture", interrupted.exception.code)
        self.assertEqual(b"sample", (self.pc_project / "original.txt").read_bytes())
        self.assertEqual(b"local work", (self.pc_project / "local-notes.txt").read_bytes())

        download = MemoryDrive.download

        def change_revision_during_retry(store, rows, workspace):
            blobs = download(store, rows, workspace)
            for enabled in (False, True):
                v2.toggle_project_sync_v2(self.pc_home, self.pc, project_id="tet", enabled=enabled)
            return blobs

        with patch.object(MemoryDrive, "download", new=change_revision_during_retry):
            with self.assertRaises(sync.SyncError) as stale:
                sync.recover_project(self.pc_home, self.pc, project_id="tet")
        self.assertEqual("claim_changed", stale.exception.code)
        self.assertEqual(b"sample", (self.pc_project / "original.txt").read_bytes())

        claimed = self.pc.call({"op": "get_project", "project_id": "tet"})["project"]
        recovered = sync.recover_project(self.pc_home, self.pc, project_id="tet")
        self.assertTrue(recovered["applied"])
        self.assertEqual(sent["project"]["published_checkpoint"], recovered["project"]["published_checkpoint"])
        self.assertEqual(claimed["revision"], recovered["project"]["revision"])
        self.assertEqual(b"updated on the other host", (self.pc_project / "original.txt").read_bytes())
        self.assertEqual(b"local work", (self.pc_project / "local-notes.txt").read_bytes())

    def test_stage_abort_failure_preserves_the_rejection_and_allows_another_send(self):
        (self.pc_project / "original.txt").write_bytes(b"sample")
        thread_id, _ = _make_clean_thread(self.pc_home, self.pc_project, "test-thread", "Test thread")
        actual_call = self.pc.call

        def reject_publish_and_lose_abort(payload):
            if payload["op"] == "ext_publish":
                actual_call({
                    "op": "toggle_sync", "protocol_version": 2, "project_id": "tet",
                    "enabled": False, "expected_revision": payload["expected_revision"],
                })
            if payload["op"] == "stage_abort":
                raise sync.SyncOfflineError("ssh_offline", "fixture cleanup failed")
            return actual_call(payload)

        with patch.object(self.pc, "call", side_effect=reject_publish_and_lose_abort):
            with self.assertRaises(sync.SyncError) as rejected:
                sync.handoff_send(
                    self.pc_home, self.pc, project_id="tet", doc_allowlist=["original.txt"],
                    selected_thread_ids=[thread_id],
                )
        self.assertEqual("sync_disabled", rejected.exception.code)
        self.assertFalse(self.pc.call({"op": "get_project", "project_id": "tet"})["project"]["published_checkpoint"])
        v2.toggle_project_sync_v2(self.pc_home, self.pc, project_id="tet", enabled=True)
        self.assertEqual(1, self.publish()["project"]["published_checkpoint"]["file_count"])

    def test_external_bundle_restores_a_verified_git_checkpoint_with_approved_hook(self):
        source = self.pc_project.parent / "git"
        source.mkdir()
        sync._run_git(source, ["init", "-b", "main"])
        sync._run_git(source, ["config", "user.name", "Fixture"])
        sync._run_git(source, ["config", "user.email", "fixture@example.com"])
        (source / "README.md").write_text("test-only tree\n", encoding="utf-8")
        hooks = source / ".githooks"
        hooks.mkdir()
        hook = hooks / "pre-commit"
        hook.write_bytes(b"#!/bin/sh\nexit 0\n")
        hook.chmod(0o755)
        sync._run_git(source, ["add", "README.md", ".githooks/pre-commit"])
        sync._run_git(source, ["update-index", "--chmod=+x", ".githooks/pre-commit"])
        sync._run_git(source, ["commit", "-m", "fixture checkpoint"])
        sync._run_git(source, ["config", "--local", "core.hooksPath", ".githooks"])
        commit = sync._run_git(source, ["rev-parse", "HEAD"]).stdout.strip()
        v2.register_external_project(
            self.pc_home, self.pc, project_id="git-fixture", local_path=source,
            kind="git", external_store={"backend": "rclone_gdrive", "folder_id": "folder_id"},
            approved_hook=sync.compute_approved_hook_spec(source, ".githooks"),
        )
        sent = sync.handoff_send(self.pc_home, self.pc, project_id="git-fixture", selected_untracked=[])
        self.assertEqual("external_bundle", sent["project"]["published_checkpoint"]["git_source"])
        target = self.mac_project.parent / "git"
        result = sync.handoff_receive(self.mac_home, self.mac, project_id="git-fixture", target_dir=target)
        self.assertTrue(result["applied"])
        self.assertEqual(commit, sync._run_git(target, ["rev-parse", "HEAD"]).stdout.strip())
        self.assertEqual(".githooks", sync._run_git(target, ["config", "--local", "--get", "core.hooksPath"]).stdout.strip())
        self.assertEqual("test-only tree", (target / "README.md").read_text(encoding="utf-8").strip())


if __name__ == "__main__":
    unittest.main()
