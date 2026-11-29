"""Comprehensive tests for SPEC r4.3 (T1-T7): traodoi_hub_ctl, traodoi_sync, traodoi_sync_ui."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import build_exe
import install
import traodoi
import traodoi_bridge
import traodoi_hub_ctl as hub_ctl
import traodoi_sync as sync_mod
import traodoi_sync_ui as sync_ui


def _git(repo: Path, *args: str, env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    merged_env = dict(os.environ)
    if env:
        merged_env.update(env)
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        env=merged_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def _init_git_repo(path: Path, *, with_hook: bool = False) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "--local", "user.name", "Test Owner")
    _git(path, "config", "--local", "user.email", "owner@example.test")
    (path / "README.md").write_text("# Pilot Repo\nDong 1\n", encoding="utf-8")
    if with_hook:
        hdir = path / ".githooks"
        hdir.mkdir()
        hook_script = (
            "#!/bin/sh\n"
            "git diff --cached | grep -q 'HOOK_BLOCK''_MARKER' && {\n"
            "  echo 'BLOCKED BY APPROVED HOOK' >&2\n"
            "  exit 1\n"
            "}\n"
            "exit 0\n"
        )
        hp = hdir / "pre-commit"
        hp.write_bytes(hook_script.encode("utf-8"))
        if os.name != "nt":
            os.chmod(hp, 0o755)
        _git(path, "config", "--local", "core.hooksPath", ".githooks")
    _git(path, "add", ".")
    _git(path, "commit", "-m", "initial commit")
    return path


def _make_clean_thread(home: Path, project_dir: Path, thread_id: str, text: str, *, attachment_bytes: bytes | None = None) -> tuple[str, str | None]:
    tdir = home / "threads"
    tdir.mkdir(parents=True, exist_ok=True)
    att_sha = None
    att_list = []
    if attachment_bytes is not None:
        att_sha = hashlib.sha256(attachment_bytes).hexdigest()
        adir = home / "attachments"
        adir.mkdir(parents=True, exist_ok=True)
        (adir / att_sha).write_bytes(attachment_bytes)
        att_list.append({"sha256": att_sha, "name": "proof.txt", "size": len(attachment_bytes)})
    proj_canon = traodoi_bridge.canonical_project(str(project_dir))
    events = [
        {"kind": "meta", "id": thread_id, "title": "Viec thu sach", "decider": "user", "opener": "user",
         "created_at": "2026-11-29T10:00:00+07:00", "project": proj_canon, "debate_allowed": False},
        {"kind": "message_v2", "from": "user", "at": "2026-11-29T10:01:00+07:00", "round": 0, "agree": False,
         "text": text, **({"attachments": att_list} if att_list else {})},
    ]
    tpath = tdir / f"{thread_id}.jsonl"
    tpath.write_bytes(("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n").encode("utf-8"))
    return thread_id, att_sha


class TraoDoiSyncTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.hub_root = self.root / "vps-hub"
        self.home_win = self.root / "home-win"
        self.home_mac = self.root / "home-mac"
        self.ws_win = self.root / "ws-win"
        self.ws_mac = self.root / "ws-mac"
        for d in (self.hub_root, self.home_win, self.home_mac, self.ws_win, self.ws_mac):
            d.mkdir(parents=True, exist_ok=True)
        sync_mod.save_machine_config(self.home_win, {
            **sync_mod.load_machine_config(self.home_win),
            "machine_id": "desktop-kgchmet",
            "workspace_root": str(self.ws_win),
        })
        sync_mod.save_machine_config(self.home_mac, {
            **sync_mod.load_machine_config(self.home_mac),
            "machine_id": "macbook-tam",
            "workspace_root": str(self.ws_mac),
        })
        self.t_win = sync_mod.LocalHubTransport(hub_root=self.hub_root, machine_id="desktop-kgchmet")
        self.t_mac = sync_mod.LocalHubTransport(hub_root=self.hub_root, machine_id="macbook-tam")

    # ------------------------------------------------------------------
    # T1: Windows register & send -> Mac fresh clone -> Mac WIP -> Windows receive
    # ------------------------------------------------------------------
    def test_T1_full_roundtrip_and_tree_sha_and_clean_origin(self):
        repo_win = _init_git_repo(self.ws_win / "javis-os-ho-so", with_hook=True)
        hook_spec = sync_mod.compute_approved_hook_spec(repo_win, ".githooks")
        tid, att_sha = _make_clean_thread(
            self.home_win, repo_win, "pilot-clean-1", "Tin thu nghiem sach khong chua du lieu nhay cam.",
            attachment_bytes=b"clean-evidence-log\n",
        )
        init_state = sync_mod.register_project(
            self.home_win, self.t_win,
            project_id="javis-os-ho-so",
            local_path=repo_win,
            approved_origin="",
            approved_hook=hook_spec,
        )
        self.assertEqual(init_state["revision"], 0)
        self.assertIsNone(init_state["published_checkpoint"])

        # Windows send rev 0 -> 1 (explicitly selecting clean thread!)
        sent1 = sync_mod.handoff_send(
            self.home_win, self.t_win,
            project_id="javis-os-ho-so",
            summary="Lan ban giao dau tien",
            selected_thread_ids=[tid],
        )
        p1 = sent1["project"]
        self.assertEqual(p1["revision"], 1)
        cp1 = p1["published_checkpoint"]
        self.assertEqual(cp1["commit_sha"], _git(repo_win, "rev-parse", "HEAD").stdout.strip())
        self.assertEqual(cp1["tree_sha"], _git(repo_win, "rev-parse", "HEAD^{tree}").stdout.strip())

        # Mac receives with NO local copy -> fresh clone + approved hook + NO temp bundle origin
        recv_mac = sync_mod.handoff_receive(self.home_mac, self.t_mac, project_id="javis-os-ho-so")
        self.assertTrue(recv_mac["applied"])
        self.assertTrue(recv_mac["fresh_clone"])
        self.assertEqual(recv_mac["project"]["revision"], 2)
        self.assertEqual(recv_mac["project"]["active_host"], "macbook-tam")
        repo_mac = Path(recv_mac["local_path"])
        self.assertEqual(_git(repo_mac, "rev-parse", "HEAD").stdout.strip(), cp1["commit_sha"])
        self.assertEqual(_git(repo_mac, "rev-parse", "HEAD^{tree}").stdout.strip(), cp1["tree_sha"])
        # Verify origin does NOT point to temp bundle!
        remotes = _git(repo_mac, "remote").stdout.strip()
        self.assertEqual(remotes, "")
        # Verify approved hook was enabled!
        self.assertEqual(_git(repo_mac, "config", "--local", "--get", "core.hooksPath").stdout.strip(), ".githooks")
        # Verify read-only history on Mac
        hist_mac = sync_mod.load_synced_history(self.home_mac, "javis-os-ho-so")
        self.assertTrue(hist_mac["exists"])
        self.assertEqual(len(hist_mac["threads"]), 1)
        self.assertTrue(hist_mac["threads"][0]["sha256_ok"])
        self.assertEqual(hist_mac["attachments"][0]["sha256"], att_sha)
        self.assertTrue(hist_mac["attachments"][0]["sha256_ok"])

        # Mac modifies tracked file + adds untracked file -> requires explicit untracked selection!
        _git(repo_mac, "config", "--local", "user.name", "Test Owner")
        _git(repo_mac, "config", "--local", "user.email", "owner@example.test")
        (repo_mac / "README.md").write_text("# Pilot Repo\nDong 1\nDong Mac WIP\n", encoding="utf-8")
        (repo_mac / "mac_note.txt").write_text("Ghi chu moi tu Mac\n", encoding="utf-8")
        with self.assertRaises(sync_mod.UntrackedSelectionRequired) as ctx:
            sync_mod.handoff_send(self.home_mac, self.t_mac, project_id="javis-os-ho-so", summary="Mac WIP")
        self.assertIn("mac_note.txt", ctx.exception.untracked_files)

        sent_mac = sync_mod.handoff_send(
            self.home_mac, self.t_mac,
            project_id="javis-os-ho-so",
            summary="Mac WIP co tep moi",
            selected_untracked=["mac_note.txt"],
        )
        cp_wip = sent_mac["project"]["published_checkpoint"]
        self.assertEqual(sent_mac["project"]["revision"], 3)
        self.assertEqual(cp_wip["branch"], "wip/javis-os-ho-so")

        # Windows receives WIP cleanly -> commit & tree SHA match 100%
        recv_win = sync_mod.handoff_receive(self.home_win, self.t_win, project_id="javis-os-ho-so")
        self.assertTrue(recv_win["applied"])
        self.assertFalse(recv_win["fresh_clone"])
        self.assertEqual(recv_win["project"]["revision"], 4)
        self.assertEqual(_git(repo_win, "rev-parse", "HEAD").stdout.strip(), cp_wip["commit_sha"])
        self.assertEqual(_git(repo_win, "rev-parse", "HEAD^{tree}").stdout.strip(), cp_wip["tree_sha"])
        self.assertTrue((repo_win / "mac_note.txt").is_file())

    def test_T1_docs_non_git_allowlist_roundtrip(self):
        doc_win = self.ws_win / "schedule-docs"
        doc_win.mkdir()
        (doc_win / "lich.txt").write_text("Thu 2: hop nhom\n", encoding="utf-8")
        sync_mod.register_project(self.home_win, self.t_win, project_id="schedule-docs", local_path=doc_win, kind="docs")
        sync_mod.handoff_send(self.home_win, self.t_win, project_id="schedule-docs", summary="Docs rev 1", doc_allowlist=["lich.txt"])
        res = sync_mod.handoff_receive(self.home_mac, self.t_mac, project_id="schedule-docs")
        self.assertTrue(res["applied"])
        self.assertEqual((Path(res["local_path"]) / "lich.txt").read_text(encoding="utf-8"), "Thu 2: hop nhom\n")

    # ------------------------------------------------------------------
    # T2: Local contract, non-empty target, dirty/diverged, worktree, approved hook only
    # ------------------------------------------------------------------
    def test_T2_nonempty_target_dirty_worktree_and_approved_hook_contract(self):
        repo_win = _init_git_repo(self.ws_win / "pilot-t2", with_hook=True)
        hook_spec = sync_mod.compute_approved_hook_spec(repo_win, ".githooks")
        sync_mod.register_project(
            self.home_win, self.t_win, project_id="pilot-t2", local_path=repo_win, approved_hook=hook_spec,
        )
        sync_mod.handoff_send(self.home_win, self.t_win, project_id="pilot-t2", summary="v1")

        # 1. Target dir already exists & non-empty -> stopped BEFORE claim, 0 bytes overwritten
        nonempty = self.ws_mac / "pilot-t2"
        nonempty.mkdir()
        (nonempty / "keep.txt").write_text("khong duoc xoa", encoding="utf-8")
        with self.assertRaises(sync_mod.SyncError) as ctx:
            sync_mod.handoff_receive(self.home_mac, self.t_mac, project_id="pilot-t2")
        self.assertEqual(ctx.exception.code, "target_dir_not_empty")
        self.assertEqual((nonempty / "keep.txt").read_text(encoding="utf-8"), "khong duoc xoa")
        self.assertEqual(self.t_mac.call({"op": "get_project", "project_id": "pilot-t2"})["project"]["revision"], 1)

        # Clean target dir and test destination changing AFTER claim before apply
        shutil.rmtree(nonempty)
        def pollute_dest(_claimed, dest_path, _stage_dir):
            dest_path.mkdir(parents=True, exist_ok=True)
            (dest_path / "late.txt").write_text("moi chen vao", encoding="utf-8")
        with self.assertRaises(sync_mod.SyncError) as ctx_late:
            sync_mod.handoff_receive(self.home_mac, self.t_mac, project_id="pilot-t2", on_after_claim_before_apply=pollute_dest)
        self.assertEqual(ctx_late.exception.code, "target_changed_before_apply")
        self.assertEqual((nonempty / "late.txt").read_text(encoding="utf-8"), "moi chen vao")
        self.assertFalse(ctx_late.exception.details.get("applied", True))

        # Clean target and do real fresh clone on Mac -> verify approved hook blocks fake marker WIP!
        shutil.rmtree(nonempty)
        recv_mac = sync_mod.handoff_receive(self.home_mac, self.t_mac, project_id="pilot-t2")
        repo_mac = Path(recv_mac["local_path"])
        _git(repo_mac, "config", "--local", "user.name", "Test Owner")
        _git(repo_mac, "config", "--local", "user.email", "owner@example.test")
        (repo_mac / "README.md").write_text("HOOK_BLOCK_MARKER\n", encoding="utf-8")
        with self.assertRaises(sync_mod.SyncError) as hook_err:
            sync_mod.handoff_send(self.home_mac, self.t_mac, project_id="pilot-t2", summary="should fail hook")
        self.assertEqual(hook_err.exception.code, "git_failed")
        self.assertIn("BLOCKED BY APPROVED HOOK", hook_err.exception.message)

        # Fix Mac file, send valid WIP to Hub, then dirty Windows checkout -> blocked + worktree works!
        (repo_mac / "README.md").write_text("# Pilot Repo\nValid Mac edit\n", encoding="utf-8")
        sent_mac = sync_mod.handoff_send(self.home_mac, self.t_mac, project_id="pilot-t2", summary="valid wip")
        (repo_win / "README.md").write_text("local unsaved Windows edit\n", encoding="utf-8")
        with self.assertRaises(sync_mod.SyncError) as dirty_err:
            sync_mod.handoff_receive(self.home_win, self.t_win, project_id="pilot-t2")
        self.assertEqual(dirty_err.exception.code, "dirty_checkout")
        self.assertEqual((repo_win / "README.md").read_text(encoding="utf-8"), "local unsaved Windows edit\n")

        # Open separate worktree without touching dirty checkout; verify distinct canonical_project scopes!
        wt_dest = self.ws_win / "pilot-t2-wt"
        created_wt = sync_mod.open_handoff_worktree(
            repo_win, dirty_err.exception.details["bundle_path"], sent_mac["project"]["published_checkpoint"]["commit_sha"], wt_dest,
        )
        self.assertTrue(created_wt.is_dir())
        self.assertNotEqual(
            traodoi_bridge.canonical_project(str(repo_win)),
            traodoi_bridge.canonical_project(str(created_wt)),
        )
        self.assertEqual((repo_win / "README.md").read_text(encoding="utf-8"), "local unsaved Windows edit\n")

    def test_T2_unapproved_githooks_not_auto_enabled(self):
        repo_win = _init_git_repo(self.ws_win / "unapproved-hook-repo", with_hook=True)
        # Register WITHOUT approved_hook!
        sync_mod.register_project(self.home_win, self.t_win, project_id="unapproved-hook-repo", local_path=repo_win, approved_hook=None)
        sync_mod.handoff_send(self.home_win, self.t_win, project_id="unapproved-hook-repo", summary="v1")
        recv = sync_mod.handoff_receive(self.home_mac, self.t_mac, project_id="unapproved-hook-repo")
        got = _git(Path(recv["local_path"]), "config", "--local", "--get", "core.hooksPath", check=False).stdout.strip()
        self.assertEqual(got, "")

    # ------------------------------------------------------------------
    # T3: Interleaved OFF/takeover, crash before state.json replace, claim CAS, OFF->ON, offline host
    # ------------------------------------------------------------------
    def test_T3_cas_crash_boundary_off_on_and_offline_host(self):
        repo_win = _init_git_repo(self.ws_win / "pilot-t3")
        sync_mod.register_project(self.home_win, self.t_win, project_id="pilot-t3", local_path=repo_win)
        s1 = sync_mod.handoff_send(self.home_win, self.t_win, project_id="pilot-t3", summary="r1")
        cp1 = s1["project"]["published_checkpoint"]

        # T3(a): OFF intervenes between preflight and publish -> rejected, state & checkpoint unchanged
        (repo_win / "README.md").write_text("Edit blocked by OFF\n", encoding="utf-8")
        def flip_off(_st, _sid):
            sync_mod.toggle_project_sync(self.home_win, self.t_win, project_id="pilot-t3", enabled=False)
        with self.assertRaises(sync_mod.SyncError) as err_a:
            sync_mod.handoff_send(self.home_win, self.t_win, project_id="pilot-t3", summary="r2", on_before_publish=flip_off)
        self.assertEqual(err_a.exception.code, "sync_disabled")
        after_a = self.t_win.call({"op": "get_project", "project_id": "pilot-t3"})["project"]
        self.assertEqual(after_a["published_checkpoint"]["checkpoint_hash"], cp1["checkpoint_hash"])

        # Turn ON again (rev 2 -> 3) and test T3(e): crash AFTER Git import & BEFORE state.json replace
        sync_mod.toggle_project_sync(self.home_win, self.t_win, project_id="pilot-t3", enabled=True)
        t_win_crash = sync_mod.LocalHubTransport(
            hub_root=self.hub_root, machine_id="desktop-kgchmet",
            env_overrides={"TRAODOI_HUB_FAIL_BEFORE_STATE_REPLACE": "1"},
        )
        with self.assertRaises(sync_mod.SyncError) as err_crash:
            sync_mod.handoff_send(self.home_win, t_win_crash, project_id="pilot-t3", summary="crash before replace")
        self.assertEqual(err_crash.exception.code, "simulated_crash_before_state_replace")
        # Receiver STILL sees complete old checkpoint cp1!
        dl_old = self.t_mac.call({"op": "download_manifest", "project_id": "pilot-t3"})
        self.assertEqual(dl_old["project"]["published_checkpoint"]["checkpoint_hash"], cp1["checkpoint_hash"])

        # Retry without crash -> now published cleanly (rev 3 -> 4)
        s_ok = sync_mod.handoff_send(self.home_win, self.t_win, project_id="pilot-t3", summary="r4 ok")
        cp4 = s_ok["project"]["published_checkpoint"]
        self.assertEqual(s_ok["project"]["revision"], 4)

        # T3(f): Mac downloads rev 4 / H4, owner flips OFF then ON (rev 4 -> 5 -> 6) BEFORE claim -> REJECTED!
        def flip_off_then_on(_st, _sdir):
            sync_mod.toggle_project_sync(self.home_win, self.t_win, project_id="pilot-t3", enabled=False)
            sync_mod.toggle_project_sync(self.home_win, self.t_win, project_id="pilot-t3", enabled=True)
        with self.assertRaises(sync_mod.SyncError) as err_f:
            sync_mod.handoff_receive(self.home_mac, self.t_mac, project_id="pilot-t3", on_before_claim=flip_off_then_on)
        self.assertEqual(err_f.exception.code, "claim_rejected_revision")
        self.assertIn("Chưa tiếp nối", err_f.exception.message)
        self.assertFalse((self.ws_mac / "pilot-t3").exists())
        self.assertTrue(Path(err_f.exception.details["staging_dir"]).is_dir())
        st_f = self.t_mac.call({"op": "get_project", "project_id": "pilot-t3"})["project"]
        self.assertEqual(st_f["revision"], 6)
        self.assertEqual(st_f["active_host"], "desktop-kgchmet")
        self.assertEqual(st_f["published_checkpoint"]["checkpoint_hash"], cp4["checkpoint_hash"])

        # T3(g): Windows is offline while holding active_host -> Mac still claims from published checkpoint!
        recv_mac = sync_mod.handoff_receive(self.home_mac, self.t_mac, project_id="pilot-t3")
        self.assertTrue(recv_mac["applied"])
        self.assertIn("máy nguồn (desktop-kgchmet)", recv_mac["offline_source_notice"])
        # When Windows returns with local unsaved WIP -> stale publish rejected & dirty receive stops safely
        (repo_win / "README.md").write_text("unsaved offline win edit\n", encoding="utf-8")
        with self.assertRaises(sync_mod.SyncError) as stale_pub:
            sync_mod.handoff_send(self.home_win, self.t_win, project_id="pilot-t3", summary="stale")
        self.assertEqual(stale_pub.exception.code, "not_active_host")
        with self.assertRaises(sync_mod.SyncError) as dirty_rec:
            sync_mod.handoff_receive(self.home_win, self.t_win, project_id="pilot-t3")
        self.assertEqual(dirty_rec.exception.code, "dirty_checkout")

        # T3(d): Two independent projects update state concurrently without lost updates or deadlock
        repo_p1 = _init_git_repo(self.ws_win / "conc-p1")
        repo_p2 = _init_git_repo(self.ws_win / "conc-p2")
        sync_mod.register_project(self.home_win, self.t_win, project_id="conc-p1", local_path=repo_p1)
        sync_mod.register_project(self.home_win, self.t_win, project_id="conc-p2", local_path=repo_p2)

        def _publish_loop(pid: str, repo_p: Path):
            for idx in range(1, 4):
                (repo_p / "README.md").write_text(f"{pid} update {idx}\n", encoding="utf-8")
                sync_mod.handoff_send(self.home_win, self.t_win, project_id=pid, summary=f"{pid}-{idx}")

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_publish_loop, "conc-p1", repo_p1)
            f2 = pool.submit(_publish_loop, "conc-p2", repo_p2)
            f1.result()
            f2.result()

        st_p1 = self.t_win.call({"op": "get_project", "project_id": "conc-p1"})["project"]
        st_p2 = self.t_win.call({"op": "get_project", "project_id": "conc-p2"})["project"]
        self.assertEqual(st_p1["revision"], 3)
        self.assertEqual(st_p2["revision"], 3)

    # ------------------------------------------------------------------
    # T4: OFF/ON unified revision, reconcile guard, protected_production
    # ------------------------------------------------------------------
    def test_T4_toggle_and_production_protection(self):
        repo_prod = _init_git_repo(self.ws_win / "salework-prod")
        st_prod = sync_mod.register_project(
            self.home_win, self.t_win, project_id="salework-prod", local_path=repo_prod, protected_production=True,
        )
        self.assertFalse(st_prod["sync_enabled"])
        with self.assertRaises(sync_mod.SyncError) as err_p:
            sync_mod.toggle_project_sync(self.home_win, self.t_win, project_id="salework-prod", enabled=True)
        self.assertEqual(err_p.exception.code, "protected_production")

        repo_ok = _init_git_repo(self.ws_win / "pilot-t4")
        sync_mod.register_project(self.home_win, self.t_win, project_id="pilot-t4", local_path=repo_ok)
        sync_mod.handoff_send(self.home_win, self.t_win, project_id="pilot-t4", summary="v1")
        t_off = sync_mod.toggle_project_sync(self.home_win, self.t_win, project_id="pilot-t4", enabled=False)
        self.assertEqual(t_off["project"]["revision"], 2)
        self.assertTrue((repo_ok / "README.md").is_file())
        self.assertIsNotNone(t_off["project"]["published_checkpoint"])

        # Modify locally while OFF, then toggle ON -> reconcile reports diverged and blocks auto-push
        (repo_ok / "README.md").write_text("Changed while OFF\n", encoding="utf-8")
        t_on = sync_mod.toggle_project_sync(self.home_win, self.t_win, project_id="pilot-t4", enabled=True)
        self.assertEqual(t_on["project"]["revision"], 3)
        self.assertEqual(t_on["reconcile"]["status"], "diverged")
        self.assertTrue(t_on["reconcile"]["auto_push_blocked"])

    # ------------------------------------------------------------------
    # T5: Read-only history store -> ZERO grant replay for iterative_v1 review & legacy CHỐT
    # ------------------------------------------------------------------
    def test_T5_readonly_history_zero_grant_replay(self):
        repo_win = _init_git_repo(self.ws_win / "pilot-t5")
        proj_canon = traodoi_bridge.canonical_project(str(repo_win))
        tdir_win = self.home_win / "threads"
        tdir_win.mkdir(parents=True, exist_ok=True)
        # Fixture with BOTH iterative_v1 review pending AND unread legacy CHỐT
        iter_events = [
            {"kind": "meta", "id": "t5-iter", "title": "Chot vong lap", "decider": "user", "opener": "user",
             "created_at": "2026-11-29T09:00:00+07:00", "project": proj_canon, "debate_allowed": False},
            {"kind": "decision", "from": "user", "at": "2026-11-29T09:01:00+07:00", "text": "Thuc hien viec A",
             "assignee": "codex", "review_policy": "iterative_v1"},
            {"kind": "report", "from": "codex", "at": "2026-11-29T09:02:00+07:00", "decision_index": 1,
             "cycle": 1, "report_type": "execution", "status": "done", "text": "KET QUA xong\nBANG CHUNG ok\nCON VUONG khong"},
        ]
        legacy_events = [
            {"kind": "meta", "id": "t5-legacy", "title": "Chot legacy", "decider": "user", "opener": "user",
             "created_at": "2026-11-29T09:05:00+07:00", "project": proj_canon, "debate_allowed": False},
            {"kind": "decision", "from": "user", "at": "2026-11-29T09:06:00+07:00", "text": "Chot legacy cho claude",
             "assignee": "claude"},
        ]
        (tdir_win / "t5-iter.jsonl").write_bytes(("\n".join(json.dumps(e) for e in iter_events) + "\n").encode("utf-8"))
        (tdir_win / "t5-legacy.jsonl").write_bytes(("\n".join(json.dumps(e) for e in legacy_events) + "\n").encode("utf-8"))

        sync_mod.register_project(self.home_win, self.t_win, project_id="pilot-t5", local_path=repo_win)
        sync_mod.handoff_send(
            self.home_win, self.t_win,
            project_id="pilot-t5",
            summary="Chuyen lich su",
            selected_thread_ids=["t5-iter", "t5-legacy"],
        )
        recv_mac = sync_mod.handoff_receive(self.home_mac, self.t_mac, project_id="pilot-t5")
        repo_mac = Path(recv_mac["local_path"])

        # Live threads/ and cursors/ on Mac MUST be completely untouched/empty!
        self.assertFalse((self.home_mac / "threads").exists() and any((self.home_mac / "threads").iterdir()))
        self.assertFalse((self.home_mac / "cursors").exists() and any((self.home_mac / "cursors").iterdir()))

        # Read-only history on Mac displays raw threads + open items clearly!
        hist = sync_mod.load_synced_history(self.home_mac, "pilot-t5")
        self.assertEqual(len(hist["threads"]), 2)
        self.assertTrue(all(t["sha256_ok"] for t in hist["threads"]))
        self.assertEqual(len(hist["open_items"]), 2)
        rendered = sync_ui.render_readonly_history_text(hist)
        self.assertIn("CHẾ ĐỘ CHỈ ĐỌC", rendered)
        self.assertIn("t5-iter", rendered)

        # Running traodoi read on Mac emits ZERO grants (no DECISION / REWORK / TASK / REVIEW_COMMAND)!
        out = io.StringIO()
        with redirect_stdout(out):
            traodoi.main(["--home", str(self.home_mac), "read", "--project", str(repo_mac), "--for", "claude", "--peek"])
        output = out.getvalue()
        for forbidden in ("TRAODOI_DECISION=", "TRAODOI_REWORK=", "TRAODOI_TASK=", "TRAODOI_REVIEW_COMMAND="):
            self.assertNotIn(forbidden, output)

    # ------------------------------------------------------------------
    # T6: Size cap, historical-commit & thread secret scan, path traversal, concurrent quota, low disk, 10-handoff prune
    # ------------------------------------------------------------------
    def test_T6_secrets_in_old_commit_and_thread_blocked_before_upload(self):
        repo = _init_git_repo(self.ws_win / "pilot-secret")
        # Plant fake secret in an OLD commit, then delete from HEAD & add to .gitignore!
        (repo / "old_secret.txt").write_text("token = TRAODOI_SECRET_MARKER_OLDCOMMIT99\n", encoding="utf-8")
        _git(repo, "add", "old_secret.txt")
        _git(repo, "commit", "-m", "add secret temporarily")
        (repo / "old_secret.txt").unlink()
        (repo / ".gitignore").write_text("old_secret.txt\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "remove secret and gitignore")

        sync_mod.register_project(self.home_win, self.t_win, project_id="pilot-secret", local_path=repo)
        with self.assertRaises(sync_mod.SyncError) as err_git:
            sync_mod.handoff_send(self.home_win, self.t_win, project_id="pilot-secret", summary="leak test")
        self.assertEqual(err_git.exception.code, "secret_detected_in_git_history")
        # Verify ZERO bytes were staged on Hub!
        sroot = self.hub_root / "projects" / "pilot-secret" / "staging"
        self.assertEqual(list(sroot.iterdir()), [])

        # Thread body secret test (with explicit thread selection)
        repo2 = _init_git_repo(self.ws_win / "pilot-secret-thread")
        _make_clean_thread(self.home_win, repo2, "t6-leak", "Chu gui so dien thoai 0901234567 trong thread")
        sync_mod.register_project(self.home_win, self.t_win, project_id="pilot-secret-thread", local_path=repo2)
        with self.assertRaises(sync_mod.SyncError) as err_th:
            sync_mod.handoff_send(
                self.home_win, self.t_win,
                project_id="pilot-secret-thread",
                summary="thread leak",
                selected_thread_ids=["t6-leak"],
            )
        self.assertEqual(err_th.exception.code, "secret_detected_in_thread")
        self.assertEqual(list((self.hub_root / "projects" / "pilot-secret-thread" / "staging").iterdir()), [])

    def test_T6_path_traversal_quota_low_disk_and_10_handoff_prune(self):
        # T6(c): Path traversal & invalid IDs rejected by traodoi_hub_ctl
        for bad_req in (
            {"op": "get_project", "project_id": "../escape"},
            {"op": "get_project", "project_id": "/etc/passwd"},
            {"op": "stage_write", "project_id": "ok-proj", "staging_id": "../bad", "role": "thread", "item_id": "x", "data_b64": ""},
            {"op": "download_chunk", "project_id": "ok-proj", "rev": 1, "checkpoint_hash": "a" * 64, "role": "doc_file", "item_id": "../secret"},
        ):
            resp = hub_ctl.dispatch_request(self.hub_root, "desktop-kgchmet", bad_req)
            self.assertFalse(resp["ok"])

        # T6(d): Two projects near Hub cap (100 bytes total, each requests 60 bytes) -> second rejected!
        tight_hub = self.root / "tight-hub"
        tight_hub.mkdir()
        t_tight = sync_mod.LocalHubTransport(
            hub_root=tight_hub, machine_id="desktop-kgchmet",
            env_overrides={"TRAODOI_HUB_MAX_BYTES": "100", "TRAODOI_HUB_MIN_FREE_BYTES": "0"},
        )
        # Init 2 docs projects directly on tight hub (note: state.json takes bytes, so use realistic overhead cap)
        hub_ctl.dispatch_request(tight_hub, "desktop-kgchmet", {"op": "init_project", "project_id": "proj-a", "kind": "docs"})
        hub_ctl.dispatch_request(tight_hub, "desktop-kgchmet", {"op": "init_project", "project_id": "proj-b", "kind": "docs"})
        base_used = hub_ctl._hub_used_bytes(tight_hub)
        cap_str = str(base_used + 100)
        t_tight = sync_mod.LocalHubTransport(
            hub_root=tight_hub, machine_id="desktop-kgchmet",
            env_overrides={"TRAODOI_HUB_MAX_BYTES": cap_str, "TRAODOI_HUB_MIN_FREE_BYTES": "0"},
        )
        t_tight.call({"op": "stage_begin", "project_id": "proj-a", "staging_id": "s-a", "expected_revision": 0, "expected_bytes": 60})
        with self.assertRaises(sync_mod.SyncError) as qerr:
            t_tight.call({"op": "stage_begin", "project_id": "proj-b", "staging_id": "s-b", "expected_revision": 0, "expected_bytes": 60})
        self.assertEqual(qerr.exception.code, "hub_quota_exceeded")
        t_tight.call({"op": "stage_abort", "project_id": "proj-a", "staging_id": "s-a"})

        # Low VPS free disk (< 5 GiB) blocks writes
        t_low = sync_mod.LocalHubTransport(
            hub_root=self.hub_root, machine_id="desktop-kgchmet",
            env_overrides={"TRAODOI_HUB_FAKE_FREE_BYTES": str(1024 * 1024 * 1024)},
        )
        with self.assertRaises(sync_mod.SyncError) as low_err:
            t_low.call({"op": "init_project", "project_id": "low-disk-proj", "kind": "docs"})
        self.assertEqual(low_err.exception.code, "vps_low_disk")

        # T6(e): 10 consecutive handoffs -> max 3 checkpoints, max 3 internal refs, closure intact, 0 staging, 0 orphan attachments
        repo10 = _init_git_repo(self.ws_win / "pilot-10")
        sync_mod.register_project(self.home_win, self.t_win, project_id="pilot-10", local_path=repo10)
        for i in range(1, 11):
            (repo10 / "README.md").write_text(f"Lan ban giao thu {i}\n", encoding="utf-8")
            _make_clean_thread(
                self.home_win, repo10, "t-rot", f"Tin sach lan {i}",
                attachment_bytes=f"unique-attachment-payload-{i}\n".encode("utf-8"),
            )
            sync_mod.handoff_send(
                self.home_win, self.t_win,
                project_id="pilot-10",
                summary=f"handoff {i}",
                selected_thread_ids=["t-rot"],
            )

        pdir = self.hub_root / "projects" / "pilot-10"
        cp_dirs = sorted(
            (p.name for p in (pdir / "checkpoints").iterdir() if p.is_dir()),
            key=lambda name: int(name.split("-")[1]),
        )
        self.assertEqual(cp_dirs, ["rev-8", "rev-9", "rev-10"])
        self.assertEqual(list((pdir / "staging").iterdir()), [])
        refs = _git(pdir / "repo.git", "for-each-ref", "--format=%(refname)", "refs/traodoi/checkpoints/").stdout.splitlines()
        self.assertEqual(sorted(refs), ["refs/traodoi/checkpoints/rev-10", "refs/traodoi/checkpoints/rev-8", "refs/traodoi/checkpoints/rev-9"])
        # Verify complete Git object closure of all 3 retained commits!
        for ref in refs:
            self.assertEqual(_git(pdir / "repo.git", "rev-list", "--objects", ref).returncode, 0)
        # Only 3 unique attachments (from rev 8, 9, 10) remain; 7 older orphan attachments pruned!
        att_files = list((pdir / "attachments").iterdir())
        self.assertEqual(len(att_files), 3)

        # Offline send preserves local WIP and marks pending_offline_handoff=True
        t_off = sync_mod.LocalHubTransport(hub_root=self.hub_root, machine_id="desktop-kgchmet", offline=True)
        (repo10 / "README.md").write_text("offline unsent edit\n", encoding="utf-8")
        with self.assertRaises(sync_mod.SyncOfflineError):
            sync_mod.handoff_send(self.home_win, t_off, project_id="pilot-10", summary="offline")
        cfg_after = sync_mod.load_machine_config(self.home_win)
        self.assertTrue(cfg_after["projects"]["pilot-10"]["pending_offline_handoff"])
        self.assertEqual((repo10 / "README.md").read_text(encoding="utf-8"), "offline unsent edit\n")

    # ------------------------------------------------------------------
    # T7: RUNTIME_FILES registration & Git identity preflight
    # ------------------------------------------------------------------
    def test_T7_runtime_files_and_git_identity_preflight(self):
        for mod_name in ("traodoi_hub_ctl.py", "traodoi_sync.py", "traodoi_sync_ui.py"):
            self.assertIn(mod_name, install.RUNTIME_FILES)
        # Missing git identity triggers clear preflight error
        bare_env = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(self.root / "empty.gitconfig")}
        repo_noid = self.ws_win / "no-id-repo"
        repo_noid.mkdir()
        _git(repo_noid, "init", "-b", "main", env=bare_env)
        old_nosys = os.environ.get("GIT_CONFIG_NOSYSTEM")
        old_glob = os.environ.get("GIT_CONFIG_GLOBAL")
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        os.environ["GIT_CONFIG_GLOBAL"] = str(self.root / "empty.gitconfig")
        try:
            with self.assertRaises(sync_mod.SyncError) as id_err:
                sync_mod.check_git_identity(repo_noid)
            self.assertEqual(id_err.exception.code, "git_identity_missing")
        finally:
            if old_nosys is None:
                os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
            else:
                os.environ["GIT_CONFIG_NOSYSTEM"] = old_nosys
            if old_glob is None:
                os.environ.pop("GIT_CONFIG_GLOBAL", None)
            else:
                os.environ["GIT_CONFIG_GLOBAL"] = old_glob

        # Verify all 3 new modules satisfy build_exe private-byte policy (zero personal paths/markers)
        root_dir = Path(__file__).resolve().parent
        for mod_name in ("traodoi_hub_ctl.py", "traodoi_sync.py", "traodoi_sync_ui.py"):
            build_exe._check_private_bytes(root_dir / mod_name)

        # CLI smoke test: traodoi sync config / ping / list via --hub-root
        cli_home = self.root / "cli-home"
        cli_hub = self.root / "cli-hub"
        cli_hub.mkdir()
        out = io.StringIO()
        with redirect_stdout(out):
            rc1 = traodoi.main([
                "--home", str(cli_home), "sync", "config",
                "--machine", "cli-box", "--ssh-target", "user@example.invalid",
                "--workspace-root", str(self.ws_win),
            ])
        self.assertEqual(rc1, 0)
        cfg = json.loads(out.getvalue())
        self.assertEqual(cfg["machine_id"], "cli-box")
        self.assertEqual(cfg["ssh_target"], "user@example.invalid")

        out2 = io.StringIO()
        with redirect_stdout(out2):
            rc2 = traodoi.main([
                "--home", str(cli_home), "sync", "--hub-root", str(cli_hub), "ping",
            ])
        self.assertEqual(rc2, 0)
        self.assertEqual(json.loads(out2.getvalue())["machine"], "cli-box")

    # ------------------------------------------------------------------
    # Cycle 2 review hardening: diverged send/receive ref, stage_write after OFF/OFF->ON/claim,
    # explicit thread selection/project scope, commit/tag/opaque blob scan
    # ------------------------------------------------------------------
    def test_cycle2_review_hardening_T2_T4_T5_T6(self):
        # 1. T2 Receive-side: clean main HEAD, but existing local wip/<pid> diverged -> blocked BEFORE claim!
        pid = "branch-guard"
        sender_repo = _init_git_repo(self.ws_win / pid)
        recv_repo = self.ws_mac / pid
        _git(self.ws_mac, "clone", "--no-local", str(sender_repo), str(recv_repo))
        _git(recv_repo, "remote", "remove", "origin")
        _git(recv_repo, "config", "--local", "user.name", "Test Owner")
        _git(recv_repo, "config", "--local", "user.email", "owner@example.test")
        _git(recv_repo, "checkout", "-b", f"wip/{pid}")
        (recv_repo / "README.md").write_text("local diverged wip on receiver\n", encoding="utf-8")
        _git(recv_repo, "add", "README.md")
        _git(recv_repo, "commit", "-m", "local diverged wip")
        local_wip_sha = _git(recv_repo, "rev-parse", f"refs/heads/wip/{pid}").stdout.strip()
        _git(recv_repo, "checkout", "main")
        main_sha = _git(recv_repo, "rev-parse", "HEAD").stdout.strip()

        sync_mod.register_project(self.home_win, self.t_win, project_id=pid, local_path=sender_repo)
        sync_mod.set_local_project_entry(self.home_mac, pid, recv_repo, last_revision=0)
        (sender_repo / "README.md").write_text("sender incoming wip\n", encoding="utf-8")
        sent = sync_mod.handoff_send(self.home_win, self.t_win, project_id=pid, summary="sender wip", selected_thread_ids=[])
        incoming_sha = sent["project"]["published_checkpoint"]["commit_sha"]

        with self.assertRaises(sync_mod.SyncError) as recv_div:
            sync_mod.handoff_receive(self.home_mac, self.t_mac, project_id=pid)
        self.assertEqual(recv_div.exception.code, "diverged_branch")
        self.assertEqual(_git(recv_repo, "rev-parse", f"refs/heads/wip/{pid}").stdout.strip(), local_wip_sha)
        self.assertEqual(_git(recv_repo, "rev-parse", "HEAD").stdout.strip(), main_sha)
        st_after_div = self.t_win.call({"op": "get_project", "project_id": pid})["project"]
        self.assertEqual(st_after_div["active_host"], "desktop-kgchmet")
        self.assertEqual(st_after_div["revision"], 1)
        # Separate worktree STILL opens cleanly from the staged bundle!
        wt_div = sync_mod.open_handoff_worktree(
            recv_repo, recv_div.exception.details["bundle_path"], incoming_sha, self.ws_mac / f"{pid}-wt",
        )
        self.assertEqual(_git(wt_div, "rev-parse", "HEAD").stdout.strip(), incoming_sha)
        self.assertEqual(_git(recv_repo, "rev-parse", f"refs/heads/wip/{pid}").stdout.strip(), local_wip_sha)

        # 2. T2 Send-side: dirty main HEAD + diverged local wip/<pid> -> blocked BEFORE mutating ref/Hub!
        pid_s = "send-branch-guard"
        repo_s = _init_git_repo(self.ws_win / pid_s)
        _git(repo_s, "checkout", "-b", f"wip/{pid_s}")
        (repo_s / "README.md").write_text("old diverged wip on sender\n", encoding="utf-8")
        _git(repo_s, "add", "README.md")
        _git(repo_s, "commit", "-m", "old diverged wip")
        old_wip = _git(repo_s, "rev-parse", f"refs/heads/wip/{pid_s}").stdout.strip()
        _git(repo_s, "checkout", "main")
        s_main = _git(repo_s, "rev-parse", "HEAD").stdout.strip()
        (repo_s / "README.md").write_text("dirty edit on main\n", encoding="utf-8")
        sync_mod.register_project(self.home_win, self.t_win, project_id=pid_s, local_path=repo_s)
        with self.assertRaises(sync_mod.SyncError) as send_div:
            sync_mod.handoff_send(self.home_win, self.t_win, project_id=pid_s, summary="blocked send", selected_thread_ids=[])
        self.assertEqual(send_div.exception.code, "diverged_wip_branch")
        self.assertEqual(_git(repo_s, "rev-parse", f"refs/heads/wip/{pid_s}").stdout.strip(), old_wip)
        self.assertEqual(_git(repo_s, "rev-parse", "HEAD").stdout.strip(), s_main)
        self.assertEqual(self.t_win.call({"op": "get_project", "project_id": pid_s})["project"]["revision"], 0)

        # 3. T4: stage_write blocked with 0 bytes written after OFF, OFF->ON (revision change), and claim!
        off_hub = self.root / "off-chunk-hub"
        off_hub.mkdir()
        self.assertTrue(hub_ctl.dispatch_request(off_hub, "desktop-kgchmet", {"op": "init_project", "project_id": "chunk-guard", "kind": "docs"})["ok"])
        sid = "a" * 32
        self.assertTrue(hub_ctl.dispatch_request(off_hub, "desktop-kgchmet", {
            "op": "stage_begin", "project_id": "chunk-guard", "staging_id": sid, "expected_revision": 0, "expected_bytes": 1024,
        })["ok"])
        # Flip OFF (rev 0 -> 1) -> stage_write MUST reject & write 0 bytes!
        self.assertTrue(hub_ctl.dispatch_request(off_hub, "desktop-kgchmet", {
            "op": "toggle_sync", "project_id": "chunk-guard", "enabled": False, "expected_revision": 0,
        })["ok"])
        r_off = hub_ctl.dispatch_request(off_hub, "desktop-kgchmet", {
            "op": "stage_write", "project_id": "chunk-guard", "staging_id": sid, "role": "manifest", "item_id": "",
            "offset": 0, "data_b64": base64.b64encode(b"{}").decode("ascii"),
        })
        self.assertFalse(r_off["ok"])
        self.assertEqual(r_off["code"], "sync_disabled")
        self.assertEqual(sum(p.stat().st_size for p in (off_hub / "projects" / "chunk-guard" / "staging").rglob("manifest.json")), 0)
        # Flip back ON (rev 1 -> 2) -> old rev 0 reservation STILL rejected with revision_mismatch & 0 bytes!
        self.assertTrue(hub_ctl.dispatch_request(off_hub, "desktop-kgchmet", {
            "op": "toggle_sync", "project_id": "chunk-guard", "enabled": True, "expected_revision": 1,
        })["ok"])
        r_rev = hub_ctl.dispatch_request(off_hub, "desktop-kgchmet", {
            "op": "stage_write", "project_id": "chunk-guard", "staging_id": sid, "role": "manifest", "item_id": "",
            "offset": 0, "data_b64": base64.b64encode(b"{}").decode("ascii"),
        })
        self.assertFalse(r_rev["ok"])
        self.assertEqual(r_rev["code"], "revision_mismatch")
        self.assertEqual(sum(p.stat().st_size for p in (off_hub / "projects" / "chunk-guard" / "staging").rglob("manifest.json")), 0)

        # 4. T5/T6: explicit thread selection + foreign project rejection + commit/tag/opaque blob scan
        repo_a = _init_git_repo(self.ws_win / "scope-a")
        repo_b = _init_git_repo(self.ws_win / "scope-b")
        _make_clean_thread(self.home_win, repo_a, "ta-clean", "Tin sach thuoc A")
        _make_clean_thread(self.home_win, repo_b, "tb-foreign", "Tin thuoc du an B")
        auto_threads, _, _, _ = sync_mod.prepare_threads_for_sync(self.home_win, repo_a, "desktop-kgchmet", selected_thread_ids=None)
        self.assertEqual(auto_threads, [])
        sync_mod.register_project(self.home_win, self.t_win, project_id="scope-a", local_path=repo_a)
        with self.assertRaises(sync_mod.SyncError) as foreign_err:
            sync_mod.handoff_send(self.home_win, self.t_win, project_id="scope-a", summary="bad thread", selected_thread_ids=["tb-foreign"])
        self.assertEqual(foreign_err.exception.code, "thread_not_in_project")
        ok_send = sync_mod.handoff_send(self.home_win, self.t_win, project_id="scope-a", summary="good thread", selected_thread_ids=["ta-clean"])
        self.assertEqual(ok_send["project"]["published_checkpoint"]["thread_count"], 1)

        # Commit message secret blocked before upload
        repo_cm = _init_git_repo(self.ws_win / "commit-msg-leak")
        (repo_cm / "safe.txt").write_text("clean text\n", encoding="utf-8")
        _git(repo_cm, "add", "safe.txt")
        _git(repo_cm, "commit", "-m", "leak app_secret=FIXTURE_ONLY_NON_SECRET_VALUE")
        sync_mod.register_project(self.home_win, self.t_win, project_id="commit-msg-leak", local_path=repo_cm)
        with self.assertRaises(sync_mod.SyncError) as cm_err:
            sync_mod.handoff_send(self.home_win, self.t_win, project_id="commit-msg-leak", summary="clean")
        self.assertEqual(cm_err.exception.code, "secret_detected_in_git_history")
        self.assertEqual(list((self.hub_root / "projects" / "commit-msg-leak" / "staging").iterdir()), [])

        # Unapproved opaque non-UTF-8 blob blocked before upload
        repo_bin = _init_git_repo(self.ws_win / "opaque-blob-leak")
        (repo_bin / "opaque.dat").write_bytes(b"\xff\x00\xfeopaque")
        _git(repo_bin, "add", "opaque.dat")
        _git(repo_bin, "commit", "-m", "clean msg")
        sync_mod.register_project(self.home_win, self.t_win, project_id="opaque-blob-leak", local_path=repo_bin)
        with self.assertRaises(sync_mod.SyncError) as bin_err:
            sync_mod.handoff_send(self.home_win, self.t_win, project_id="opaque-blob-leak", summary="clean")
        self.assertEqual(bin_err.exception.code, "secret_detected_in_git_history")
        self.assertEqual(list((self.hub_root / "projects" / "opaque-blob-leak" / "staging").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
