"""Foreign storage checkpoints through the real local Hub, with an in-memory Drive."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import traodoi_sync as sync
import traodoi_sync_hub_v2 as v2
from traodoi_sync_drive import RcloneDriveStore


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


    def test_external_bundle_restores_a_verified_git_checkpoint(self):
        source = self.pc_project.parent / "git"
        source.mkdir()
        sync._run_git(source, ["init", "-b", "main"])
        sync._run_git(source, ["config", "user.name", "Fixture"])
        sync._run_git(source, ["config", "user.email", "fixture@example.com"])
        (source / "README.md").write_text("test-only tree\n", encoding="utf-8")
        sync._run_git(source, ["add", "README.md"])
        sync._run_git(source, ["commit", "-m", "fixture checkpoint"])
        commit = sync._run_git(source, ["rev-parse", "HEAD"]).stdout.strip()
        v2.register_external_project(
            self.pc_home, self.pc, project_id="git-fixture", local_path=source,
            kind="git", external_store={"backend": "rclone_gdrive", "folder_id": "folder_id"},
        )
        sent = sync.handoff_send(self.pc_home, self.pc, project_id="git-fixture", selected_untracked=[])
        self.assertEqual("external_bundle", sent["project"]["published_checkpoint"]["git_source"])
        target = self.mac_project.parent / "git"
        result = sync.handoff_receive(self.mac_home, self.mac, project_id="git-fixture", target_dir=target)
        self.assertTrue(result["applied"])
        self.assertEqual(commit, sync._run_git(target, ["rev-parse", "HEAD"]).stdout.strip())
        self.assertEqual("test-only tree", (target / "README.md").read_text(encoding="utf-8").strip())


if __name__ == "__main__":
    unittest.main()
