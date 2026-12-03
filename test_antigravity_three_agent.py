"""Comprehensive isolated verification for TraoDoi 4.1.0 three-agent integration.

Covers:
- All 4 owner-selected groups (Claude+Codex, Claude+Antigravity, Codex+Antigravity,
  All 3) across UI/OwnerActions, CLI, Telegram, ordinary Discussion, Discussion N,
  CHỐT iterative review/rework, and CHỐT N.
- Hardened C1-C8 fixes: participant freeze, AutoStart/launch fences, unique project
  routing, native workspace/projectId READY verification, uncertain vs no_send,
  per-project sidecar liveness, transactional single-claim audit wake queue with
  live pre-send revalidation, turn-ID/timestamp PreInvocation dedup, and silent
  no-app hooks.
- Option A backwards compatibility against pinned legacy readers (f215bc9 & 2d9ecda).
- Scoped Antigravity plugin install (project-first, no Stop hook) and surgical
  rollback preserving unrelated keys and post-backup changes.

All tests execute strictly in disposable temporary directories and never touch
live ~/.traodoi or ~/.gemini/config.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import re
import shutil
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

import install as installer
import traodoi
import traodoi_agents as agents_mod
import traodoi_antigravity as agy_mod
import traodoi_audit as audit_mod
import traodoi_audit_dispatch as audit_disp_mod
import traodoi_bridge as bridge_mod
import traodoi_launch as launch_mod
import traodoi_launch_dispatch as launch_disp_mod
import traodoi_launch_native as launch_native_mod
import traodoi_owner as owner_mod
import traodoi_prompt as prompt_mod
import traodoi_review as review_mod
import traodoi_telegram as telegram_mod
import traodoi_telegram_state as telegram_state_mod


ROOT = Path(__file__).resolve().parent
LEGACY_SHAS = (
    ("f215bc9", "f215bc9ee7db8c22f9c258210fb93077b9eae04b"),
    ("2d9ecda", "2d9ecda4b9e845d298c2048bd122f46c7852a5f7"),
)


def _bind_traodoi_home(test_case: unittest.TestCase, home: Path) -> bridge_mod.RuntimePaths:
    old_bus = traodoi.BUS
    traodoi._set_bus(str(home))
    test_case.addCleanup(traodoi._set_bus, old_bus)
    return bridge_mod.RuntimePaths(home)


def _new_thread_args(tid: str, project: Path, *, title: str = "Work", text: str = "Seed",
                     discussion: bool = False, participants=None):
    return argparse.Namespace(
        id=tid, title=title, text=text, max_rounds=None,
        decider=None, debate=False, project=str(project), sender="user",
        from_gui=True, discussion=discussion, file=None, attachments=[],
        participants=participants,
    )


def _make_project_config(config_dir: Path, project: Path, project_id: str, filename: str | None = None):
    pdir = config_dir / "projects"
    pdir.mkdir(parents=True, exist_ok=True)
    uri = project.resolve().as_uri()
    target = pdir / (filename or f"{project_id}.json")
    target.write_text(
        json.dumps({
            "id": project_id,
            "name": project.name,
            "projectResources": {"resources": [{"gitFolder": {"folderUri": uri}}]},
        }),
        encoding="utf-8",
    )
    return target


def _make_managed_sidecar_config(
    config_dir: Path,
    home: Path,
    project: Path,
    managed_project_id: str,
    *,
    sidecar_id: str | None = None,
    resources: list | None = None,
    write_config: bool = True,
    access_grants: list[str] | None = None,
    enabled: bool = True,
) -> tuple[str, Path, Path]:
    sid = sidecar_id or installer.standalone_sidecar_id(home, project)
    cmd = installer.command_spec(Path(sys.executable), home, Path(traodoi.__file__))
    sdir = config_dir / "sidecars" / sid
    sdir.mkdir(parents=True, exist_ok=True)
    spec = installer.antigravity_sidecar_spec(cmd, project=project)
    (sdir / "sidecar.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    pdir = config_dir / "projects"
    pdir.mkdir(parents=True, exist_ok=True)
    uri = project.resolve().as_uri()
    if os.name == "nt":
        uri_lower = re.sub(r"^file:///([A-Za-z]):/", lambda m: f"file:///{m.group(1).lower()}:/", uri)
        uri_encoded = re.sub(r"^file:///([A-Za-z]):/", lambda m: f"file:///{m.group(1).lower()}%3A/", uri)
        default_resources = [{"folderUri": uri_encoded}, {"folderUri": uri_lower}]
        ws_uris = [uri_lower]
    else:
        default_resources = [{"folderUri": uri}]
        ws_uris = [uri]
    res_list = default_resources if resources is None else resources
    grants = list(access_grants or [])
    pfile = pdir / f"{managed_project_id}.json"
    pfile.write_text(
        json.dumps({
            "id": managed_project_id,
            "name": sid,
            "projectResources": {"resources": res_list},
            "permissionGrants": {"permissionGrants": {"allow": grants}, "v2Migrated": True},
            "sidecar": {"sidecarId": sid},
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if write_config:
        cfg_file = config_dir / "config.json"
        cfg_data = json.loads(cfg_file.read_text(encoding="utf-8-sig")) if cfg_file.is_file() else {}
        sidecars = cfg_data.setdefault("sidecars", {})
        sidecars[sid] = {
            "enabled": enabled,
            "projectId": managed_project_id,
            "resolvedPermissions": {
                "accessGrants": grants,
                "workspaceUris": ws_uris,
            },
            "schemaVersion": 1,
        }
        cfg_file.write_text(json.dumps(cfg_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return sid, sdir / "sidecar.json", pfile


def _write_agy_transcript(app_data: Path, session: str, rows: list[dict]) -> Path:
    tpath = app_data / "brain" / session / ".system_generated" / "logs" / "transcript.jsonl"
    tpath.parent.mkdir(parents=True, exist_ok=True)
    tpath.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return tpath


def _native_metadata_payload(project: Path, project_id: str, *, created_at: str | None = None,
                             nesting_depth: int = 0, session: str | None = None,
                             sidecar_id: str | None = None) -> dict:
    uri = project.resolve().as_uri()
    encoded_uri = re.sub(r'^file:///([A-Za-z]):/', r'file:///\1%3A/', uri) if os.name == "nt" else uri
    meta = {
        "projectId": project_id,
        "workspaces": [{"workspaceFolderAbsoluteUri": uri, "gitRootAbsoluteUri": uri}],
        "workspaceUris": [encoded_uri],
        "createdAt": created_at or (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")),
        "nestingDepth": nesting_depth,
    }
    if session:
        meta["conversationId"] = session
    if sidecar_id is not None:
        meta["sourceMetadata"] = {"sidecar": {"sidecarId": sidecar_id}}
    return {"response": {"conversationMetadata": {"metadata": meta}}}


def _seed_artifact(project: Path, name: str = "artifact.txt", body: str = "content-v1") -> tuple[Path, dict]:
    fpath = project / name
    fpath.write_text(body, encoding="utf-8")
    digest = hashlib.sha256(fpath.read_bytes()).hexdigest()
    spec = {
        "kind": "file_manifest",
        "root": str(project.resolve()),
        "files": [{"path": name, "sha256": digest, "size": fpath.stat().st_size}],
    }
    return fpath, spec


class FourGroupMatrixTests(unittest.TestCase):
    """Test all 4 owner-selected groups across OwnerActions, CLI, N-reducers, and Telegram."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.project = self.root / "repo"
        self.project.mkdir()
        self.paths = _bind_traodoi_home(self, self.home)
        bridge_mod.touch_app(self.paths, self.project, "", pid=os.getpid())
        for agent in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(self.paths, agent, self.project, f"{agent}-primary")
        self.owner = owner_mod.OwnerActions(traodoi)

    def _fresh_project_home(self, label: str):
        sub_home = self.root / f"home-{label}"
        paths = _bind_traodoi_home(self, sub_home)
        bridge_mod.touch_app(paths, self.project, "", pid=os.getpid())
        for agent in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths, agent, self.project, f"{agent}-primary")
        return paths, owner_mod.OwnerActions(traodoi)

    def test_all_four_groups_freeze_participants_and_isolate_excluded_agent(self):
        for idx, group in enumerate(agents_mod.VALID_PARTICIPANT_GROUPS):
            with self.subTest(group=group):
                paths, owner = self._fresh_project_home(f"freeze-{idx}")
                req = owner.prepare(
                    self.project, None, "new",
                    body=f"Group {idx} seed discussion",
                    discussion=True, participants=group,
                )
                self.assertEqual(list(group), req["payload"]["participants"])
                res = owner.execute(req, confirmation=req["confirmation"])
                self.assertEqual("saved", res["status"])
                created_tid = res["thread"]
                bridge_mod.touch_app(paths, self.project, created_tid, pid=os.getpid())

                events = traodoi._read_events(created_tid)
                self.assertEqual(group, agents_mod.thread_participants(events))

                # Excluded agent (if any) must NEVER have unread messages or wake obligation.
                excluded = [a for a in agents_mod.AI_AGENTS if a not in group]
                for agent in group:
                    self.assertGreater(bridge_mod._unread_upto(paths, agent, created_tid), 0)
                for agent in excluded:
                    self.assertEqual(0, bridge_mod._unread_upto(paths, agent, created_tid))

                # Rebinding or adding sessions must NOT change the running work's group.
                for agent in agents_mod.AI_AGENTS:
                    bridge_mod.bind_session(paths, agent, self.project, f"{agent}-rebound-{idx}")
                self.assertEqual(group, agents_mod.thread_participants(traodoi._read_events(created_tid)))

    def test_assignee_aliases_ui_group_and_invalid_rejected(self):
        # Legacy 'both' == Claude+Codex, 'all' == all 3, 'Cả nhóm'/'group' == exact chosen group.
        self.assertEqual(("claude", "codex"), agents_mod.resolve_assignee_for_group("both", ("claude", "codex")))
        self.assertIsNone(agents_mod.resolve_assignee_for_group("both", ("claude", "antigravity")))
        self.assertEqual(agents_mod.AI_AGENTS, agents_mod.resolve_assignee_for_group("all", agents_mod.AI_AGENTS))
        self.assertIsNone(agents_mod.resolve_assignee_for_group("all", ("codex", "antigravity")))
        for group in agents_mod.VALID_PARTICIPANT_GROUPS:
            self.assertEqual(group, agents_mod.resolve_assignee_for_group("group", group))
            self.assertEqual(group, agents_mod.resolve_assignee_for_group("Cả nhóm", group))
            self.assertEqual((), agents_mod.resolve_assignee_for_group("none", group))
        # Duplicates / unknown / out-of-group are rejected.
        self.assertIsNone(agents_mod.resolve_assignee_for_group("claude+claude", ("claude", "codex")))
        self.assertIsNone(agents_mod.resolve_assignee_for_group("unknown", ("claude", "codex")))
        self.assertIsNone(agents_mod.resolve_assignee_for_group("codex", ("claude", "antigravity")))

    def test_all_four_groups_chot_iterative_roles_single_multi_and_none(self):
        labels = {"claude": "Claude", "codex": "Codex", "antigravity": "Antigravity"}
        for idx, group in enumerate(agents_mod.VALID_PARTICIPANT_GROUPS):
            with self.subTest(group=group):
                valid_plan = owner_mod.default_decision_plan(group)
                paths, owner = self._fresh_project_home(f"chot-{idx}")
                tid = f"chot-{idx}"
                traodoi.cmd_new(_new_thread_args(tid, self.project, participants=list(group)))
                bridge_mod.touch_app(paths, self.project, tid, pid=os.getpid())

                # 1. Single executor -> remaining members review.
                solo = group[0]
                req = owner.prepare(
                    self.project, tid, "decision", body="Solo execution",
                    plan=valid_plan, assignee=labels[solo], participants=group,
                )
                self.assertEqual("saved", owner.execute(req, confirmation=req["confirmation"])["status"])
                st = review_mod.iterative_state(traodoi._read_events(tid))
                self.assertEqual((solo,), st["assignees"])
                self.assertEqual(tuple(a for a in group if a != solo), st["reviewers"])

                # 2. Multi-executor ('Cả nhóm') -> entire group reviews combined artifact.
                req_all = owner.prepare(
                    self.project, tid, "decision", body="Group execution",
                    plan=valid_plan, assignee="Cả nhóm", participants=group,
                )
                self.assertEqual("saved", owner.execute(req_all, confirmation=req_all["confirmation"])["status"])
                st_all = review_mod.iterative_state(traodoi._read_events(tid))
                self.assertEqual(group, st_all["assignees"])
                self.assertEqual(group, st_all["reviewers"])

                # 3. 'Chưa giao - chỉ ghi nhận' -> no execution authority or iterative executors.
                req_none = owner.prepare(
                    self.project, tid, "decision", body="Record only",
                    plan=valid_plan, assignee="Chưa giao - chỉ ghi nhận", participants=group,
                )
                self.assertEqual("saved", owner.execute(req_none, confirmation=req_none["confirmation"])["status"])
                self.assertIsNone(review_mod.iterative_state(traodoi._read_events(tid)))

                # 4. Out-of-group assignee must be rejected clearly.
                excluded = [a for a in agents_mod.AI_AGENTS if a not in group]
                for outsider in excluded:
                    with self.assertRaises(ValueError):
                        owner.prepare(
                            self.project, tid, "decision", body="Invalid outsider",
                            plan=valid_plan, assignee=labels[outsider], participants=group,
                        )

    def test_r1_legacy_threads_and_omitted_group_never_expand_from_bindings(self):
        """R1: legacy threads without participants & omitted new-work groups never widen on Antigravity bind."""
        paths, owner = self._fresh_project_home("r1-legacy")
        # 1. Legacy thread written without any participants field (matches f215/2d format).
        legacy_tid = "legacy-2agent-no-participants"
        traodoi._ensure_dirs()
        tpath = traodoi._thread_path(legacy_tid)
        created = traodoi._now()
        traodoi._append(tpath, {
            "kind": "meta", "id": legacy_tid, "title": "Legacy work",
            "decider": "user", "opener": "user", "created_at": created,
            "project": bridge_mod.canonical_project(self.project),
            "context": {}, "debate_allowed": False,
        })
        traodoi._append(tpath, {
            "kind": "message", "from": "user", "at": created,
            "round": 1, "agree": False, "text": "[THẢO LUẬN]\nLegacy thread",
            "reply_protocol": 2, "owner_intent": "discussion",
        })
        bridge_mod.touch_app(paths, self.project, legacy_tid, pid=os.getpid())
        self.assertEqual(("claude", "codex"), agents_mod.thread_participants(traodoi._read_events(legacy_tid)))

        # Antigravity is already bound in _fresh_project_home; rebind to be explicit.
        bridge_mod.bind_session(paths, "antigravity", self.project, "agy-later")

        # 1a. CLI decide --assignee both --review-until-done (no --participants) keeps C/X, both, iterative_v1.
        traodoi.cmd_decide(SimpleNamespace(
            thread=legacy_tid, by="user", text="Legacy CLI CHOT", file=None,
            assignee="both", review_until_done=True, review_contract=None,
            attachments=None, attach=None, participants=None,
        ))
        events_cli = traodoi._read_events(legacy_tid)
        dec_cli = events_cli[-1]
        self.assertEqual("decision", dec_cli["kind"])
        self.assertEqual("both", dec_cli["assignee"])
        self.assertEqual("iterative_v1", dec_cli["review_policy"])
        self.assertNotIn("participants", dec_cli)
        it_cli = review_mod.iterative_state(events_cli)
        self.assertEqual(("claude", "codex"), it_cli["assignees"])
        self.assertEqual(("claude", "codex"), it_cli["reviewers"])
        self.assertEqual((0, 0, None), bridge_mod.unread_info(paths, "antigravity", legacy_tid))
        self.assertEqual(0, bridge_mod._unread_upto(paths, "antigravity", legacy_tid))

        # 1b. OwnerActions prepare/execute decision with assignee="Cả hai" (no participants) also stays C/X.
        req = owner.prepare(
            self.project, legacy_tid, "decision", body="Legacy Owner CHOT",
            plan=owner_mod.PLANS[0], assignee="Cả hai",
        )
        self.assertEqual(["claude", "codex"], req["payload"]["participants"])
        self.assertEqual("both", req["payload"]["assignee"])
        self.assertEqual(["claude", "codex"], req["payload"]["reviewers"])
        self.assertEqual("saved", owner.execute(req, confirmation=req["confirmation"])["status"])
        events_owner = traodoi._read_events(legacy_tid)
        dec_owner = events_owner[-1]
        self.assertEqual("decision", dec_owner["kind"])
        self.assertEqual("both", dec_owner["assignee"])
        self.assertEqual("iterative_v1", dec_owner["review_policy"])
        self.assertEqual(("claude", "codex"), agents_mod.thread_participants(events_owner))
        self.assertEqual((0, 0, None), bridge_mod.unread_info(paths, "antigravity", legacy_tid))
        self.assertEqual(0, bridge_mod._unread_upto(paths, "antigravity", legacy_tid))

        # 2. New work omitting participants while all 3 agents are bound stays legacy C/X, never expands.
        new_req = owner.prepare(self.project, None, "new", body="Omitted new work", discussion=True)
        self.assertEqual(["claude", "codex"], new_req["payload"]["participants"])
        self.assertEqual("saved", owner.execute(new_req, confirmation=new_req["confirmation"])["status"])
        new_tid = new_req["thread"]
        new_events = traodoi._read_events(new_tid)
        self.assertEqual(("claude", "codex"), agents_mod.thread_participants(new_events))
        self.assertEqual("message", new_events[-1]["kind"])
        self.assertEqual((0, 0, None), bridge_mod.unread_info(paths, "antigravity", new_tid))
        self.assertEqual(0, bridge_mod._unread_upto(paths, "antigravity", new_tid))

        # 3. CLI new omitting participants while all 3 bound also stays legacy C/X.
        traodoi.cmd_new(_new_thread_args("cli-omitted", self.project, participants=None), replacing=[new_tid])
        cli_events = traodoi._read_events("cli-omitted")
        self.assertEqual(("claude", "codex"), agents_mod.thread_participants(cli_events))
        self.assertEqual("message", cli_events[-1]["kind"])
        self.assertEqual(0, bridge_mod._unread_upto(paths, "antigravity", "cli-omitted"))

        # 4. launch_mode="antigravity" without explicit Antigravity group is rejected instead of guessing.
        with self.assertRaises(ValueError):
            owner.prepare(self.project, None, "new", body="Missing group", launch_mode="antigravity")

    def test_discussion_n_and_chot_n_reducers_for_all_four_groups(self):
        for idx, group in enumerate(agents_mod.VALID_PARTICIPANT_GROUPS):
            with self.subTest(group=group):
                valid_plan = owner_mod.default_decision_plan(group)
                paths, owner = self._fresh_project_home(f"disc-n-{idx}")
                tid = f"n-round-{idx}"
                traodoi.cmd_new(_new_thread_args(tid, self.project, participants=list(group)))
                bridge_mod.touch_app(paths, self.project, tid, pid=os.getpid())

                # --- Discussion N ---
                req = owner.prepare(
                    self.project, tid, "discussion", body="Deep N check",
                    audit_level=2, participants=group,
                )
                self.assertEqual("saved", owner.execute(req, confirmation=req["confirmation"])["status"])
                events = traodoi._read_events(tid)
                st0 = audit_mod.audit_state(events, "discussion")
                self.assertEqual(group, st0["participants"])
                self.assertEqual("preparing", st0["phase"])

                pkg1 = {"request": st0["request"], "spec": st0["request"], "artifacts": {}}
                dig1 = audit_mod.package_digest(pkg1)
                ctxs = {
                    a: {"session_id": f"{a}-r1", "bootstrap_sha256": "a" * 64, "native_transcript_sha256": "b" * 64}
                    for a in group
                }
                events.append({
                    "kind": "audit_round", "from": "app", "origin": st0["origin"],
                    "audit_round": 1, "cycle": 1, "attempt_id": "att-r1",
                    "package": pkg1, "input_digest": dig1, "contexts": ctxs,
                })
                # Missing member blocks comparing phase; first member's private input has NO peer findings.
                st_scan = audit_mod.audit_state(events, "discussion")
                self.assertEqual("scanning", st_scan["phase"])
                self.assertNotIn("peer_findings", audit_mod.private_input(st_scan, group[0]))
                for member in group[:-1]:
                    events.append({
                        "kind": "audit_report", "from": member, "origin": st0["origin"],
                        "audit_round": 1, "cycle": 1, "attempt_id": "att-r1",
                        "session_id": f"{member}-r1", "input_digest": dig1,
                        "verdict": "clean", "text": f"{member} findings",
                    })
                self.assertEqual("scanning", audit_mod.audit_state(events, "discussion")["phase"])

                # Last member submits -> enters comparing.
                last = group[-1]
                events.append({
                    "kind": "audit_report", "from": last, "origin": st0["origin"],
                    "audit_round": 1, "cycle": 1, "attempt_id": "att-r1",
                    "session_id": f"{last}-r1", "input_digest": dig1,
                    "verdict": "clean", "text": f"{last} findings",
                })
                st_cmp = audit_mod.audit_state(events, "discussion")
                self.assertEqual("comparing", st_cmp["phase"])

                # Dispute does NOT count as accepted round; opens exchange_revision 1.
                events.append({
                    "kind": "audit_confirm", "from": group[0], "origin": st0["origin"],
                    "audit_round": 1, "cycle": 1, "attempt_id": "att-r1",
                    "session_id": f"{group[0]}-r1", "candidate_digest": dig1,
                    "exchange_revision": 0, "status": "disputed", "text": "Need revision",
                })
                for member in group[1:]:
                    events.append({
                        "kind": "audit_confirm", "from": member, "origin": st0["origin"],
                        "audit_round": 1, "cycle": 1, "attempt_id": "att-r1",
                        "session_id": f"{member}-r1", "candidate_digest": dig1,
                        "exchange_revision": 0, "status": "accepted", "text": "Agree",
                    })
                st_after_dispute = audit_mod.audit_state(events, "discussion")
                self.assertEqual("comparing", st_after_dispute["phase"])
                self.assertEqual(0, len(st_after_dispute["history"]))
                self.assertEqual(1, st_after_dispute["exchange_revision"])

                # Candidate replacement opens exchange_revision 2 -> requires ALL group members to accept.
                pkg2 = {"request": st0["request"], "spec": st0["request"] + " v2", "artifacts": {}}
                dig2 = audit_mod.package_digest(pkg2)
                events.append({
                    "kind": "audit_candidate", "from": "app", "origin": st0["origin"],
                    "audit_round": 1, "cycle": 1, "attempt_id": "att-r1",
                    "exchange_revision": 1, "proposed_by": group[0],
                    "candidate_digest": dig2, "package": pkg2, "text": "Updated candidate",
                })
                for member in group[:-1]:
                    events.append({
                        "kind": "audit_confirm", "from": member, "origin": st0["origin"],
                        "audit_round": 1, "cycle": 1, "attempt_id": "att-r1",
                        "session_id": f"{member}-r1", "candidate_digest": dig2,
                        "exchange_revision": 2, "status": "accepted", "text": "Accept v2",
                    })
                self.assertEqual("comparing", audit_mod.audit_state(events, "discussion")["phase"])
                events.append({
                    "kind": "audit_confirm", "from": last, "origin": st0["origin"],
                    "audit_round": 1, "cycle": 1, "attempt_id": "att-r1",
                    "session_id": f"{last}-r1", "candidate_digest": dig2,
                    "exchange_revision": 2, "status": "accepted", "text": "Accept v2",
                })
                st_r1_done = audit_mod.audit_state(events, "discussion")
                self.assertEqual("preparing", st_r1_done["phase"])
                self.assertEqual(1, len(st_r1_done["history"]))
                self.assertEqual("accepted", st_r1_done["history"][0]["result"])

                # --- CHỐT N (level=2, 1 executor, changes_requested opens repair, 2 PASS completes) ---
                cpaths, cowner = self._fresh_project_home(f"chot-n-{idx}")
                tid_c = f"chot-n-{idx}"
                traodoi.cmd_new(_new_thread_args(tid_c, self.project, participants=list(group)))
                bridge_mod.touch_app(cpaths, self.project, tid_c, pid=os.getpid())
                solo = group[0]
                labels = {"claude": "Claude", "codex": "Codex", "antigravity": "Antigravity"}
                reviewers = tuple(a for a in group if a != solo)
                req_c = cowner.prepare(
                    self.project, tid_c, "decision", body="Build & audit N",
                    plan=valid_plan, assignee=labels[solo], audit_level=2, participants=group,
                )
                self.assertEqual("saved", cowner.execute(req_c, confirmation=req_c["confirmation"])["status"])
                cevents = traodoi._read_events(tid_c)
                cst = audit_mod.audit_state(cevents, "review")
                self.assertEqual(reviewers, cst["participants"])
                self.assertEqual("execution", cst["phase"])

                _, art1 = _seed_artifact(self.project, f"f-{idx}.txt", "v1")
                cevents.append({
                    "kind": "report", "report_type": "execution", "from": solo,
                    "decision_index": cst["origin"]["owner_index"], "cycle": 1,
                    "status": "done", "artifacts": {solo: art1}, "text": "Done c1",
                })
                cst = audit_mod.audit_state(cevents, "review")
                self.assertEqual("preparing", cst["phase"])

                # Round 1: changes_requested -> opens repair cycle 2 (does NOT count as passed round).
                rpkg1 = {"request": cst["request"], "spec": cst["request"], "artifacts": {solo: art1}}
                rdig1 = audit_mod.package_digest(rpkg1)
                rctxs1 = {
                    a: {"session_id": f"{a}-cr1", "bootstrap_sha256": "c" * 64, "native_transcript_sha256": "d" * 64}
                    for a in reviewers
                }
                cevents.append({
                    "kind": "audit_round", "from": "app", "origin": cst["origin"],
                    "audit_round": 1, "cycle": 1, "attempt_id": "c-att-1",
                    "package": rpkg1, "input_digest": rdig1, "contexts": rctxs1,
                })
                for r_idx, rev in enumerate(reviewers):
                    cevents.append({
                        "kind": "audit_report", "from": rev, "origin": cst["origin"],
                        "audit_round": 1, "cycle": 1, "attempt_id": "c-att-1",
                        "session_id": f"{rev}-cr1", "input_digest": rdig1,
                        "verdict": "changes_requested" if r_idx == 0 else "pass",
                        "text": "Fix defect" if r_idx == 0 else "Ok",
                    })
                cst_rework = audit_mod.audit_state(cevents, "review")
                self.assertEqual("execution", cst_rework["phase"])
                self.assertEqual(2, cst_rework["cycle"])
                self.assertEqual(0, audit_mod.passed_rounds(cst_rework))

                # Repair cycle 2 + 2 consecutive PASS rounds -> complete.
                _, art2 = _seed_artifact(self.project, f"f-{idx}.txt", "v2-fixed")
                cevents.append({
                    "kind": "report", "report_type": "execution", "from": solo,
                    "decision_index": cst["origin"]["owner_index"], "cycle": 2,
                    "status": "done", "artifacts": {solo: art2}, "text": "Fixed c2",
                })
                rpkg2 = {"request": cst["request"], "spec": cst["request"], "artifacts": {solo: art2}}
                rdig2 = audit_mod.package_digest(rpkg2)
                for rnd in (2, 3):
                    rctxs = {
                        a: {"session_id": f"{a}-cr{rnd}", "bootstrap_sha256": "e" * 64, "native_transcript_sha256": "f" * 64}
                        for a in reviewers
                    }
                    cevents.append({
                        "kind": "audit_round", "from": "app", "origin": cst["origin"],
                        "audit_round": rnd, "cycle": 2, "attempt_id": f"c-att-{rnd}",
                        "package": rpkg2, "input_digest": rdig2, "contexts": rctxs,
                    })
                    for rev in reviewers:
                        cevents.append({
                            "kind": "audit_report", "from": rev, "origin": cst["origin"],
                            "audit_round": rnd, "cycle": 2, "attempt_id": f"c-att-{rnd}",
                            "session_id": f"{rev}-cr{rnd}", "input_digest": rdig2,
                            "verdict": "pass", "text": f"PASS r{rnd}",
                        })
                cst_final = audit_mod.audit_state(cevents, "review")
                self.assertEqual("complete", cst_final["phase"])
                self.assertEqual(2, audit_mod.passed_rounds(cst_final))

    def test_missing_session_in_chosen_group_stops_locally_without_demanding_outsider(self):
        # Bind ONLY Claude (Antigravity missing, Codex unbound and outside chosen group).
        sub_home = self.root / "missing-home"
        sub_paths = _bind_traodoi_home(self, sub_home)
        bridge_mod.touch_app(sub_paths, self.project, "", pid=os.getpid())
        bridge_mod.bind_session(sub_paths, "claude", self.project, "c-only")
        traodoi.cmd_new(_new_thread_args("miss-1", self.project, participants=["claude", "antigravity"]))
        bridge_mod.touch_app(sub_paths, self.project, "miss-1", pid=os.getpid())
        owner = owner_mod.OwnerActions(traodoi)
        req = owner.prepare(
            self.project, "miss-1", "discussion", body="Need Claude+AGY",
            audit_level=2, participants=("claude", "antigravity"),
        )
        owner.execute(req, confirmation=req["confirmation"])
        from traodoi_audit_ui import AuditWorkflow
        wf = AuditWorkflow(traodoi)
        tick = wf.tick(self.project)
        self.assertIsNotNone(tick)
        rendered = json.dumps(tick, ensure_ascii=False).lower()
        self.assertIn("antigravity", rendered)
        self.assertNotIn("codex", rendered)

    def test_b4_attention_and_semantic_nudge_exclude_non_participants_and_group_labels(self):
        """B4 (R3b): attention_for/semantic_nudge ignore threads where agent is outside the work's group (all buckets); legacy keeps C+X; UI labels reflect active group."""
        future = datetime.now(timezone.utc) + timedelta(seconds=120)

        # 1. Claude + Antigravity work -> Codex gets ZERO attention & ZERO nudge (across open unread/user_reply AND closed decisions).
        paths_ca, owner_ca = self._fresh_project_home("b4-ca")
        r_ca = owner_ca.prepare(
            self.project, None, "new", body="B4 Claude + AGY", discussion=True,
            participants=("claude", "antigravity"),
        )
        tid_ca = owner_ca.execute(r_ca, confirmation=r_ca["confirmation"])["thread"]
        bridge_mod.touch_app(paths_ca, self.project, tid_ca, pid=os.getpid())
        self.assertIsNone(traodoi.attention_for("codex", self.project, now=future)["kind"])
        self.assertEqual(0, traodoi.attention_for("codex", self.project, now=future)["count"])
        self.assertIsNone(traodoi.semantic_nudge("codex", self.project, now=future))
        self.assertIsNotNone(traodoi.semantic_nudge("claude", self.project, now=future))
        self.assertIsNotNone(traodoi.semantic_nudge("antigravity", self.project, now=future))
        # Even after a peer posts (unread bucket) and after closing with a decision, Codex stays None!
        claude_sid = bridge_mod._read_app(paths_ca, self.project)["claude_session"]
        traodoi.cmd_post(SimpleNamespace(
            thread=tid_ca, sender="claude", text="Claude reply", file=None,
            agree=False, discussion=False, reply_through=1, session=claude_sid,
            compose_token=None, attachments=None, attach=None, participants=None,
        ))
        self.assertIsNone(traodoi.semantic_nudge("codex", self.project, now=future))
        r_close = owner_ca.prepare(self.project, tid_ca, "close")
        owner_ca.execute(r_close, confirmation=r_close["confirmation"])
        self.assertIsNone(traodoi.attention_for("codex", self.project, now=future)["kind"])

        # 2. Claude + Codex work (explicit AND legacy without participants) -> Antigravity gets ZERO attention & ZERO nudge.
        for label, explicit in (("b4-cx", ("claude", "codex")), ("b4-legacy", None)):
            paths_cx, owner_cx = self._fresh_project_home(label)
            if explicit is not None:
                r_cx = owner_cx.prepare(self.project, None, "new", body="B4 C+X", participants=explicit)
                owner_cx.execute(r_cx, confirmation=r_cx["confirmation"])
            else:
                traodoi.cmd_new(_new_thread_args("legacy-no-part", self.project))
                r_leg = owner_cx.prepare(self.project, "legacy-no-part", "chat", body="Legacy C+X")
                owner_cx.execute(r_leg, confirmation=r_leg["confirmation"])
            self.assertIsNone(traodoi.attention_for("antigravity", self.project, now=future)["kind"])
            self.assertIsNone(traodoi.semantic_nudge("antigravity", self.project, now=future))
            self.assertIsNotNone(traodoi.semantic_nudge("claude", self.project, now=future))
            self.assertIsNotNone(traodoi.semantic_nudge("codex", self.project, now=future))

        # 3. Codex + Antigravity work -> Claude gets ZERO nudge; Codex & Antigravity both nudged.
        _, owner_xa = self._fresh_project_home("b4-xa")
        r_xa = owner_xa.prepare(
            self.project, None, "new", body="B4 X+A", participants=("codex", "antigravity"),
        )
        owner_xa.execute(r_xa, confirmation=r_xa["confirmation"])
        self.assertIsNone(traodoi.semantic_nudge("claude", self.project, now=future))
        self.assertIsNotNone(traodoi.semantic_nudge("codex", self.project, now=future))
        self.assertIsNotNone(traodoi.semantic_nudge("antigravity", self.project, now=future))

        # 4. All 3 ("Cả ba") -> ALL 3 agents get attention & semantic_nudge!
        _, owner_all = self._fresh_project_home("b4-all")
        r_all = owner_all.prepare(
            self.project, None, "new", body="B4 All 3", participants=("claude", "codex", "antigravity"),
        )
        owner_all.execute(r_all, confirmation=r_all["confirmation"])
        for ag in ("claude", "codex", "antigravity"):
            self.assertIsNotNone(traodoi.attention_for(ag, self.project, now=future)["kind"])
            self.assertIsNotNone(traodoi.semantic_nudge(ag, self.project, now=future))

        # 5. Pure display labels adapt cleanly to all 4 participant groups (legacy C+X wording preserved).
        self.assertEqual("Bạn nói (cả Claude và Codex đều nghe)", traodoi.composer_say_label(("claude", "codex")))
        self.assertEqual("Bạn nói (cả Claude và Antigravity đều nghe)", traodoi.composer_say_label(("claude", "antigravity")))
        self.assertEqual("Bạn nói (cả Codex và Antigravity đều nghe)", traodoi.composer_say_label(("codex", "antigravity")))
        self.assertEqual("Bạn nói (cả Claude, Codex và Antigravity đều nghe)", traodoi.composer_say_label(("claude", "codex", "antigravity")))
        self.assertEqual(
            ">>> Hai agent CHƯA được phép phản biện nhau; chúng chỉ trả lời bạn. <<<",
            traodoi.debate_blocked_label(("claude", "codex")),
        )
        self.assertEqual(
            ">>> Claude và Antigravity CHƯA được phép phản biện nhau; chúng chỉ trả lời bạn. <<<",
            traodoi.debate_blocked_label(("claude", "antigravity")),
        )
        self.assertEqual(
            ">>> Claude, Codex và Antigravity CHƯA được phép phản biện nhau; chúng chỉ trả lời bạn. <<<",
            traodoi.debate_blocked_label(("claude", "codex", "antigravity")),
        )

    def test_telegram_group_selection_and_assignee_filtering(self):
        import test_telegram_actions as tg_fixtures
        fx = tg_fixtures.ControllerFixture()
        fx.setUp()
        self.addCleanup(fx.tearDown)
        paths = bridge_mod.RuntimePaths(Path(traodoi.BUS))
        bridge_mod.bind_session(paths, "antigravity", fx.project, "agy-tg-primary")
        fx.select()
        # 1. Existing work: preview must NOT offer "Đổi nhóm", and direct group-change callbacks reject cleanly.
        tid_tg = fx.view["thread"]
        before_events = traodoi._read_events(tid_tg)
        fx.button("Thảo luận")
        fx.text("Thảo luận cùng nhóm trên việc cũ")
        fx.button("Xem trước")
        out_rows = sorted(fx.store.records("out-"), key=lambda kv: kv[1].get("order", 0))
        last_markup = out_rows[-1][1]["parameters"]["reply_markup"]["inline_keyboard"]
        last_buttons = [btn["text"] for row in last_markup for btn in row]
        self.assertNotIn("Đổi nhóm", last_buttons)
        confirm_cb = next(
            btn["callback_data"] for row in last_markup for btn in row
            if (fx.store.read("button-" + btn["callback_data"].removeprefix("td:")) or {}).get("action") == "confirm"
        )
        req_existing = fx.store.read("button-" + confirm_cb.removeprefix("td:"))["payload"]
        with self.assertRaises(ValueError):
            fx.controller._action("participant_groups", req_existing)
        with self.assertRaises(ValueError):
            fx.controller._action(
                "participant_group",
                dict(request=req_existing, participants=["codex", "antigravity"]),
            )
        self.assertEqual(len(before_events), len(traodoi._read_events(tid_tg)))
        fx.button("Hủy")

        # 2. Switching groups uses the existing "Việc mới" flow (closes old work via meta_update status=closed).
        fx.button("Việc mới")
        fx.text("Kiểm tra chéo Codex + Antigravity")
        fx.button("Xem trước")
        # Click inline "Thảo luận" button (new_mode=True) rather than the reply-keyboard text shortcut.
        out_new = sorted(fx.store.records("out-"), key=lambda kv: kv[1].get("order", 0))
        new_markup = out_new[-1][1]["parameters"]["reply_markup"]["inline_keyboard"]
        new_disc_cb = next(btn["callback_data"] for row in new_markup for btn in row if btn["text"] == "Thảo luận")
        fx.index += 1
        fx.controller.handle_update({
            "update_id": fx.index,
            "callback_query": {
                "id": str(fx.index), "from": {"id": 9, "is_bot": False},
                "message": {"chat": {"id": 9, "type": "private"}}, "data": new_disc_cb,
            },
        }, now=100)
        fx.button("Đổi nhóm")
        fx.button("Codex + Antigravity")
        fx.button("Xác nhận")
        jobs = fx.jobs()
        self.assertEqual(1, len(jobs))
        req = jobs[0]["payload"]["request"]
        self.assertEqual("new", req["action"])
        self.assertEqual(["codex", "antigravity"], req["payload"]["participants"])
        self.assertIn(tid_tg, req["replacing"])


class TransportReadyAndRoutingTests(unittest.TestCase):
    """Verify C2, C3, C4: AutoStart/launch fences, unique mapping, native READY, uncertain vs no_send."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.project = self.root / "repo"
        self.project.mkdir()
        self.paths = _bind_traodoi_home(self, self.home)
        bridge_mod.touch_app(self.paths, self.project, "", pid=os.getpid())
        for agent in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(self.paths, agent, self.project, f"{agent}-old")
        self.fake_exe = self.root / "fake-agentapi.exe"
        self.fake_exe.write_bytes(b"fixture")
        self.owner = owner_mod.OwnerActions(traodoi)

    def _start_agy_launch(self):
        agy_mod.touch_sidecar(self.paths, project=self.project, agentapi_ready=True)
        req = self.owner.prepare(
            self.project, None, "new", body="Launch AGY",
            launch_mode="antigravity", participants=agents_mod.AI_AGENTS,
        )
        wf = launch_disp_mod.DesktopLaunchWorkflow(traodoi)
        wf.start(req, confirmation=req["confirmation"])
        return wf, req

    def test_c2_autostart_and_launch_grant_revoke_on_antigravity_rebind_or_revision(self):
        traodoi.cmd_new(_new_thread_args("c2-work", self.project, participants=list(agents_mod.AI_AGENTS)))
        bridge_mod.touch_app(self.paths, self.project, "c2-work", pid=os.getpid())
        req = self.owner.prepare(
            self.project, "c2-work", "discussion", body="3-agent auto",
            audit_level="N", auto_start=True, participants=agents_mod.AI_AGENTS,
        )
        self.owner.execute(req, confirmation=req["confirmation"])
        events = traodoi._read_events("c2-work")
        app0 = bridge_mod._read_app(self.paths, self.project)
        self.assertIsNotNone(audit_mod.autostart_grant(events, "discussion", app0))

        # Rebinding Antigravity immediately invalidates autostart_grant.
        bridge_mod.bind_session(self.paths, "antigravity", self.project, "agy-rebound")
        app1 = bridge_mod._read_app(self.paths, self.project)
        self.assertIsNone(audit_mod.autostart_grant(events, "discussion", app1))

        # New Work launch_grant also pins Antigravity session & revision.
        lreq = self.owner.prepare(
            self.project, None, "new", body="Launch both+agy",
            launch_mode="claude+antigravity", launch_auto_start=True,
            participants=("claude", "antigravity"),
        )
        g0 = launch_mod.launch_grant(lreq, app1)
        self.assertIsNotNone(g0)
        self.assertEqual("agy-rebound", g0["pair"]["antigravity_session"])
        bridge_mod.bind_session(self.paths, "antigravity", self.project, "agy-rebound-2")
        app2 = bridge_mod._read_app(self.paths, self.project)
        self.assertNotEqual(g0, launch_mod.launch_grant(lreq, app2))

    def test_c3_missing_and_ambiguous_project_mapping_never_calls_agentapi(self):
        for kind in ("missing", "ambiguous"):
            with self.subTest(kind=kind):
                sub_home = self.root / f"home-{kind}"
                self.paths = _bind_traodoi_home(self, sub_home)
                bridge_mod.touch_app(self.paths, self.project, "", pid=os.getpid())
                for a in agents_mod.AI_AGENTS:
                    bridge_mod.bind_session(self.paths, a, self.project, f"{a}-old")
                self.owner = owner_mod.OwnerActions(traodoi)
                cfg = self.root / f"cfg-{kind}"
                if kind == "ambiguous":
                    sid_a, _, _ = _make_managed_sidecar_config(cfg, sub_home, self.project, "proj-1")
                    (cfg / "projects" / "p2.json").write_text(json.dumps({
                        "id": "proj-2",
                        "projectResources": {"resources": [{"folderUri": self.project.resolve().as_uri()}]},
                        "sidecar": {"sidecarId": sid_a},
                    }), encoding="utf-8")
                wf, _ = self._start_agy_launch()
                calls = []
                def runner(command, **kwargs):
                    calls.append(command)
                    raise AssertionError("Runner must never be invoked when mapping is missing/ambiguous")
                agy_mod.process_sidecar_once(
                    self.paths, runner=runner,
                    env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe), "ANTIGRAVITY_PROJECT_ID": "inherited-other"},
                    config_dir=cfg, core=traodoi,
                )
                self.assertEqual(0, len(calls))
                rec = wf.dispatch.manager._read(self.project)
                item = rec["agents"]["antigravity"]
                receipt = json.loads(Path(item["dispatch"]["result_file"]).read_text(encoding="utf-8"))
                self.assertEqual("failed", item["status"])
                self.assertTrue(receipt["no_send"])

    def test_native_direct_folder_uri_mapping_bidirectional_and_ambiguity_controls(self):
        """Native direct resource folderUri resolves both ways while preserving nested, ambiguity & no-fallback fences."""
        non_git = self.root / "TraoDoi-410-TEST-NonGit"
        other_dir = self.root / "Other-Folder"
        non_git.mkdir()
        other_dir.mkdir()
        canon_ng = bridge_mod.canonical_project(non_git)

        def encode_native_uri(path: Path) -> str:
            uri = path.resolve().as_uri()
            if os.name == "nt" and len(uri) >= 10 and uri[9] == ":":
                # Match actual Windows Antigravity native config encoding (file:///c%3A/...).
                uri = uri[:8] + uri[8].lower() + "%3A" + uri[10:]
            return uri

        native_uri = encode_native_uri(non_git)
        other_uri = encode_native_uri(other_dir)
        missing_uri = encode_native_uri(self.root / "Does-Not-Exist")

        # 1. Exact native direct folderUri shape resolves uniquely forward & reverse.
        cfg_direct = self.root / "cfg-direct"
        (cfg_direct / "projects").mkdir(parents=True, exist_ok=True)
        (cfg_direct / "projects" / "e9e45992.json").write_text(json.dumps({
            "id": "e9e45992-0f70-46dc-99a4-09d2e37575b5",
            "name": "TraoDoi-410-TEST",
            "projectResources": {"resources": [{"folderUri": native_uri}]},
            "permissionGrants": {"v2Migrated": True},
            "settings": {},
            "isWorkspaceOnly": False,
        }), encoding="utf-8")
        self.assertEqual(
            {"status": "unique", "project_id": "e9e45992-0f70-46dc-99a4-09d2e37575b5",
             "matches": ["e9e45992-0f70-46dc-99a4-09d2e37575b5"]},
            agy_mod.resolve_antigravity_project_mapping(non_git, config_dir=cfg_direct),
        )
        self.assertEqual(
            canon_ng,
            agy_mod.find_project_for_antigravity_project_id("e9e45992-0f70-46dc-99a4-09d2e37575b5", config_dir=cfg_direct),
        )

        # 2. Nested gitFolder / folder / workspace shapes still resolve cleanly.
        for key in ("gitFolder", "folder", "workspace"):
            cfg_nested = self.root / f"cfg-nested-{key}"
            (cfg_nested / "projects").mkdir(parents=True, exist_ok=True)
            (cfg_nested / "projects" / "p.json").write_text(json.dumps({
                "id": f"pid-{key}",
                "projectResources": {"resources": [{key: {"folderUri": native_uri}}]},
            }), encoding="utf-8")
            self.assertEqual(f"pid-{key}", agy_mod.find_antigravity_project_id(non_git, config_dir=cfg_nested))
            self.assertEqual(canon_ng, agy_mod.find_project_for_antigravity_project_id(f"pid-{key}", config_dir=cfg_nested))

        # 3. Direct + nested duplicate for same project remains unique; two projects (direct+direct or direct+nested) are ambiguous.
        cfg_mixed_ambig = self.root / "cfg-mixed-ambig"
        (cfg_mixed_ambig / "projects").mkdir(parents=True, exist_ok=True)
        (cfg_mixed_ambig / "projects" / "a.json").write_text(json.dumps({
            "id": "pid-direct",
            "projectResources": {"resources": [{"folderUri": native_uri}, {"folder": {"folderUri": native_uri}}]},
        }), encoding="utf-8")
        self.assertEqual("pid-direct", agy_mod.find_antigravity_project_id(non_git, config_dir=cfg_mixed_ambig))
        self.assertEqual(canon_ng, agy_mod.find_project_for_antigravity_project_id("pid-direct", config_dir=cfg_mixed_ambig))
        (cfg_mixed_ambig / "projects" / "b.json").write_text(json.dumps({
            "id": "pid-nested",
            "projectResources": {"resources": [{"gitFolder": {"folderUri": native_uri}}]},
        }), encoding="utf-8")
        amb = agy_mod.resolve_antigravity_project_mapping(non_git, config_dir=cfg_mixed_ambig)
        self.assertEqual("ambiguous", amb["status"])
        self.assertIsNone(amb["project_id"])
        self.assertEqual(["pid-direct", "pid-nested"], amb["matches"])
        self.assertIsNone(agy_mod.find_antigravity_project_id(non_git, config_dir=cfg_mixed_ambig))

        # 4. Reverse ambiguity (one projectId with two different existing direct folders) returns None; non-existent folder ignored.
        cfg_rev = self.root / "cfg-rev"
        (cfg_rev / "projects").mkdir(parents=True, exist_ok=True)
        (cfg_rev / "projects" / "multi.json").write_text(json.dumps({
            "id": "pid-multi",
            "projectResources": {"resources": [{"folderUri": native_uri}, {"folderUri": other_uri}]},
        }), encoding="utf-8")
        self.assertIsNone(agy_mod.find_project_for_antigravity_project_id("pid-multi", config_dir=cfg_rev))
        (cfg_rev / "projects" / "ghost.json").write_text(json.dumps({
            "id": "pid-ghost",
            "projectResources": {"resources": [{"folderUri": missing_uri}]},
        }), encoding="utf-8")
        self.assertIsNone(agy_mod.find_project_for_antigravity_project_id("pid-ghost", config_dir=cfg_rev))

        # 5. Ambiguous direct folderUri never falls back to inherited ANTIGRAVITY_PROJECT_ID during sidecar dispatch.
        sub_home = self.root / "home-direct-ambig"
        self.paths = _bind_traodoi_home(self, sub_home)
        bridge_mod.touch_app(self.paths, non_git, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(self.paths, a, non_git, f"{a}-ng")
        self.owner = owner_mod.OwnerActions(traodoi)
        agy_mod.touch_sidecar(self.paths, project=non_git, agentapi_ready=True)
        wf = launch_disp_mod.DesktopLaunchWorkflow(traodoi)
        req = self.owner.prepare(
            non_git, None, "new", body="Ambiguous direct mapping",
            participants=("claude", "antigravity"), launch_mode="antigravity",
        )
        wf.start(req, confirmation=req["confirmation"])
        calls = []
        agy_mod.process_sidecar_once(
            self.paths, runner=lambda cmd, **kw: calls.append(cmd),
            env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe), "ANTIGRAVITY_PROJECT_ID": "e9e45992-0f70-46dc-99a4-09d2e37575b5"},
            config_dir=cfg_mixed_ambig, core=traodoi,
        )
        self.assertEqual(0, len(calls))
        rec = wf.dispatch.manager._read(non_git)
        self.assertEqual("failed", rec["agents"]["antigravity"]["status"])

    def test_managed_sidecar_project_excluded_from_human_mapping_with_fail_closed_controls(self):
        """Platform-managed sidecar projects (sidecar.sidecarId) do not make human workspace mapping ambiguous."""
        target = self.root / "TraoDoi-410-TEST-Managed"
        target.mkdir()
        canon_target = bridge_mod.canonical_project(target)
        uri = target.resolve().as_uri()
        if os.name == "nt" and len(uri) >= 10 and uri[9] == ":":
            uri = uri[:8] + uri[8].lower() + "%3A" + uri[10:]

        human_id = "e9e45992-0f70-46dc-99a4-09d2e37575b5"
        managed_id = "c66222c6-74cd-44f3-9201-507754bfa782"
        swarm_id = "621bb4bb-392a-455d-9fc7-d048e9f9206b"

        cfg = self.root / "cfg-managed"
        (cfg / "projects").mkdir(parents=True, exist_ok=True)
        # 1. Managed sidecar project ALONE (no human workspace project) -> forward MUST return missing (never route into managed project).
        (cfg / "projects" / f"{managed_id}.json").write_text(json.dumps({
            "id": managed_id,
            "name": "traodoi-bridge",
            "projectResources": {"resources": [{"folderUri": uri}]},
            "permissionGrants": {"permissionGrants": {}, "v2Migrated": True},
            "settings": {},
            "isWorkspaceOnly": False,
            "sidecar": {"sidecarId": "traodoi-bridge"},
        }), encoding="utf-8")
        (cfg / "projects" / f"{swarm_id}.json").write_text(json.dumps({
            "id": swarm_id,
            "name": "swarm/swarm_board",
            "projectResources": {},
            "sidecar": {"sidecarId": "swarm/swarm_board"},
        }), encoding="utf-8")
        self.assertEqual(
            {"status": "missing", "project_id": None, "matches": []},
            agy_mod.resolve_antigravity_project_mapping(target, config_dir=cfg),
        )
        # Reverse mapping by explicit managed projectId still resolves its local workspace folder.
        self.assertEqual(canon_target, agy_mod.find_project_for_antigravity_project_id(managed_id, config_dir=cfg))

        # 2. Adding the genuine human workspace project -> forward resolves UNIQUELY to human_id (exact 3-key dict).
        (cfg / "projects" / f"{human_id}.json").write_text(json.dumps({
            "id": human_id,
            "name": "TraoDoi-410-TEST",
            "projectResources": {"resources": [{"folderUri": uri}]},
            "permissionGrants": {"v2Migrated": True},
            "settings": {},
            "isWorkspaceOnly": False,
        }), encoding="utf-8")
        self.assertEqual(
            {"status": "unique", "project_id": human_id, "matches": [human_id]},
            agy_mod.resolve_antigravity_project_mapping(target, config_dir=cfg),
        )
        self.assertEqual(canon_target, agy_mod.find_project_for_antigravity_project_id(human_id, config_dir=cfg))

        # 3. Malformed "sidecar" field MUST NOT be skipped -> fails closed as ambiguous!
        for idx, bad_sidecar in enumerate(({}, {"sidecarId": ""}, {"sidecarId": 123}, None, "traodoi-bridge")):
            with self.subTest(bad_sidecar=bad_sidecar):
                bad_path = cfg / "projects" / f"bad-{idx}.json"
                bad_path.write_text(json.dumps({
                    "id": f"bad-id-{idx}",
                    "projectResources": {"resources": [{"folderUri": uri}]},
                    "sidecar": bad_sidecar,
                }), encoding="utf-8")
                try:
                    res = agy_mod.resolve_antigravity_project_mapping(target, config_dir=cfg)
                    self.assertEqual("ambiguous", res["status"])
                    self.assertIsNone(res["project_id"])
                    self.assertIn(human_id, res["matches"])
                    self.assertIn(f"bad-id-{idx}", res["matches"])
                finally:
                    bad_path.unlink()

        # 4. Two genuine human workspace projects pointing to the same folder -> STILL ambiguous!
        human2 = cfg / "projects" / "human-2.json"
        human2.write_text(json.dumps({
            "id": "second-human-project-id",
            "name": "Duplicate Human",
            "projectResources": {"resources": [{"folderUri": uri}]},
        }), encoding="utf-8")
        res_dup = agy_mod.resolve_antigravity_project_mapping(target, config_dir=cfg)
        self.assertEqual("ambiguous", res_dup["status"])
        self.assertIsNone(res_dup["project_id"])
        self.assertEqual(sorted([human_id, "second-human-project-id"]), sorted(res_dup["matches"]))

    def test_c4_uncertain_outcomes_never_marked_no_send_or_auto_retried(self):
        wrong_project = self.root / "other-repo"
        wrong_project.mkdir()
        scenarios = ("timeout", "oserror", "nonzero_with_id", "nonzero_no_id", "zero_no_id", "wrong_workspace_meta")
        for scen in scenarios:
            with self.subTest(scenario=scen):
                sub_home = self.root / f"home-{scen}"
                self.paths = _bind_traodoi_home(self, sub_home)
                bridge_mod.touch_app(self.paths, self.project, "", pid=os.getpid())
                for a in agents_mod.AI_AGENTS:
                    bridge_mod.bind_session(self.paths, a, self.project, f"{a}-old")
                self.owner = owner_mod.OwnerActions(traodoi)
                cfg = self.root / f"cfg-{scen}"
                sid_c4, _, _ = _make_managed_sidecar_config(cfg, sub_home, self.project, "proj-unique")
                wf, req = self._start_agy_launch()
                cid = "11111111-2222-3333-4444-555555555555"

                def runner(command, **kwargs):
                    subcmd = command[2]
                    if subcmd == "new-conversation":
                        self.assertEqual("proj-unique", kwargs["env"]["ANTIGRAVITY_PROJECT_ID"])
                        if scen == "timeout":
                            raise subprocess.TimeoutExpired(command, timeout=45)
                        if scen == "oserror":
                            raise OSError("broken pipe after spawn")
                        if scen == "nonzero_with_id":
                            return subprocess.CompletedProcess(
                                command, 1,
                                stdout=json.dumps({"response": {"newConversation": {"conversationId": cid}}}),
                                stderr="dropped",
                            )
                        if scen == "nonzero_no_id":
                            return subprocess.CompletedProcess(command, 1, stdout="", stderr="rpc failed")
                        if scen == "zero_no_id":
                            return subprocess.CompletedProcess(command, 0, stdout="{}", stderr="")
                        return subprocess.CompletedProcess(
                            command, 0,
                            stdout=json.dumps({"response": {"newConversation": {"conversationId": cid}}}),
                            stderr="",
                        )
                    if subcmd == "get-conversation-metadata":
                        return subprocess.CompletedProcess(
                            command, 0,
                            stdout=json.dumps(_native_metadata_payload(
                                wrong_project, "proj-unique", session=cid, sidecar_id=sid_c4,
                            )),
                            stderr="",
                        )
                    raise AssertionError(f"Unexpected subcommand: {subcmd}")

                agy_mod.process_sidecar_once(
                    self.paths, runner=runner,
                    env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe), "ANTIGRAVITY_PROJECT_ID": "wrong-env"},
                    config_dir=cfg, core=traodoi,
                )
                rec = wf.dispatch.manager._read(self.project)
                item = rec["agents"]["antigravity"]
                receipt = json.loads(Path(item["dispatch"]["result_file"]).read_text(encoding="utf-8"))
                self.assertEqual("uncertain", item["status"])
                self.assertIs(False, receipt.get("no_send"))
                with self.assertRaises(ValueError):
                    wf.dispatch.manager.retry(self.project, req["action_id"], "antigravity")

    def test_happy_path_verified_launch_and_ready_rejects_spoofed_workspace(self):
        cfg = self.root / "cfg-ok"
        sid_ok, _, _ = _make_managed_sidecar_config(cfg, self.home, self.project, "proj-ok")
        wf, req = self._start_agy_launch()
        cid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        app_data = self.root / "agy-data"

        def runner(command, **kwargs):
            subcmd = command[2]
            if subcmd == "new-conversation":
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps({"response": {"newConversation": {"conversationId": cid}}}),
                    stderr="",
                )
            if subcmd == "get-conversation-metadata":
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps(_native_metadata_payload(
                        self.project, "proj-ok", session=cid, sidecar_id=sid_ok,
                    )),
                    stderr="",
                )
            raise AssertionError(f"Unexpected: {subcmd}")

        stats = agy_mod.process_sidecar_once(
            self.paths, runner=runner,
            env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe)},
            config_dir=cfg, core=traodoi,
        )
        self.assertEqual(1, stats["launches_started"])
        rec = wf.dispatch.manager._read(self.project)
        dispatch = rec["agents"]["antigravity"]["dispatch"]
        self.assertEqual("created", dispatch["state"])
        bootstrap = bridge_mod.read_mapping(dispatch["bootstrap_file"])["text"]
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.987654321Z")
        _write_agy_transcript(app_data, cid, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "step_index": 0, "created_at": now_iso,
             "content": f"<USER_REQUEST>\n{bootstrap}\n</USER_REQUEST>"},
            {"type": "PLANNER_RESPONSE", "source": "MODEL", "step_index": 1, "created_at": now_iso,
             "content": "READY_OK"},
        ])

        # Verify READY without metadata fails closed.
        with self.assertRaises(ValueError):
            launch_native_mod.verify_antigravity_desktop_context(
                str(self.project), cid, bootstrap_text=bootstrap,
                created_at=dispatch["claimed_at"], deadline=rec["deadline"],
                app_data_dir=app_data,
            )
        # Verify nested subagent metadata fails closed.
        with self.assertRaises(ValueError):
            launch_native_mod.verify_antigravity_desktop_context(
                str(self.project), cid, bootstrap_text=bootstrap,
                created_at=dispatch["claimed_at"], deadline=rec["deadline"],
                app_data_dir=app_data,
                metadata=_native_metadata_payload(self.project, "proj-ok", nesting_depth=1, session=cid),
            )

        # Write matching READY file and collect -> transitions cleanly to 'ready'.
        ready_payload = {
            "request_id": rec["request_id"],
            "project": bridge_mod.canonical_project(self.project),
            "work_id": rec["work_id"],
            "binding_revision": rec["binding_revision"],
            "agent": "antigravity",
            "attempt_id": rec["agents"]["antigravity"]["attempt_id"],
            "session_id": cid,
            "bootstrap_received": True,
        }
        bridge_mod.write_mapping_atomic(dispatch["ready_file"], ready_payload)
        collected = wf.dispatch.collect(self.project, rec["request_id"], antigravity_app_data=app_data)
        self.assertEqual("ready", collected["agents"]["antigravity"]["status"])
        self.assertTrue(collected["agents"]["antigravity"]["dispatch"]["native_proof"]["workspace_verified"])
        self.assertEqual("proj-ok", collected["agents"]["antigravity"]["dispatch"]["native_proof"]["project_id"])

    def test_b2_verify_antigravity_accepts_only_matching_session_start_hook_after_bootstrap(self):
        """B2: native child transcript with TraoDoi SessionStart SYSTEM_MESSAGE after bootstrap passes; mismatched/foreign/pre-bootstrap fail closed."""
        canon_proj = bridge_mod.canonical_project(self.project)
        cid = "43c3b636-0000-49e6-9379-0000000000b2"
        app_data = self.root / "agy-b2"
        now_ts = time.time()
        created_at = now_ts - 5
        deadline = now_ts + 600
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        bootstrap = (
            "<task-notification>\n"
            "TraoDoi: chỉ kiểm định danh phiên Desktop mới do chủ yêu cầu.\n"
            "READY_FILE: C:\\temp\\ready.json\n"
            "</task-notification>"
        )
        meta = _native_metadata_payload(self.project, "e9e45992-0f70-46dc-99a4-09d2e37575b5", session=cid)

        def _session_start_row(proj_text, sess_text, *, source="SYSTEM_SDK", step_index=1):
            return {
                "step_index": step_index,
                "source": source,
                "type": "SYSTEM_MESSAGE",
                "status": "DONE",
                "created_at": now_iso,
                "content": (
                    "The following is a <SYSTEM_MESSAGE> not actually sent by the user. "
                    "It is provided by the system as important information to pay attention to.\n\n"
                    "<SYSTEM_MESSAGE>\n"
                    "The following system message was injected by a SessionStart hook:\n"
                    f"TRAODOI ANTIGRAVITY CONTEXT | project={proj_text} | session={sess_text}\n"
                    "Sidecar: ĐANG CHẠY (tự đánh thức tức thì).\n"
                    "<truncated 1559 bytes>\n"
                    "</SYSTEM_MESSAGE>"
                ),
                "truncated_fields": ["content"],
            }

        bootstrap_row = {
            "step_index": 0,
            "source": "USER_EXPLICIT",
            "type": "USER_INPUT",
            "status": "DONE",
            "created_at": now_iso,
            "content": f"<USER_REQUEST>\n{bootstrap}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n</ADDITIONAL_METADATA>",
        }
        planner_row = {
            "step_index": 2,
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "created_at": now_iso,
            "content": "READY_OK",
        }

        # 1. Exact native shape (like child 43c3b636: bootstrap step 0 + SessionStart hook step 1 + planner) -> PASSES!
        _write_agy_transcript(app_data, cid, [bootstrap_row, _session_start_row(canon_proj, cid), planner_row])
        proof = launch_native_mod.verify_antigravity_desktop_context(
            str(self.project), cid, bootstrap_text=bootstrap,
            created_at=created_at, deadline=deadline, app_data_dir=app_data,
            metadata=meta, expected_project_id="e9e45992-0f70-46dc-99a4-09d2e37575b5",
        )
        self.assertEqual(cid, proof["session_id"])
        self.assertTrue(proof["workspace_verified"])

        # 1b. Coexists with a later scoped audit software_input wake!
        wake = "[TRAODOI_WAKE] Scoped audit read"
        _write_agy_transcript(app_data, cid, [
            bootstrap_row,
            _session_start_row(canon_proj, cid),
            planner_row,
            {"step_index": 3, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "created_at": now_iso, "content": wake},
        ])
        proof_wake = launch_native_mod.verify_antigravity_desktop_context(
            str(self.project), cid, bootstrap_text=bootstrap,
            created_at=created_at, deadline=deadline, app_data_dir=app_data,
            metadata=meta, expected_project_id="e9e45992-0f70-46dc-99a4-09d2e37575b5",
            software_input=wake,
        )
        self.assertEqual(cid, proof_wake["session_id"])

        # 2. All counterexamples MUST fail closed with ValueError:
        other_proj = self.root / "other-proj"
        other_proj.mkdir()
        bad_cases = {
            "wrong_project": [bootstrap_row, _session_start_row(bridge_mod.canonical_project(other_proj), cid), planner_row],
            "wrong_session": [bootstrap_row, _session_start_row(canon_proj, "00000000-0000-0000-0000-000000000000"), planner_row],
            "wrong_source": [bootstrap_row, _session_start_row(canon_proj, cid, source="SYSTEM"), planner_row],
            "foreign_system_message": [
                bootstrap_row,
                {"step_index": 1, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "created_at": now_iso,
                 "content": "Unrelated system injection"},
                planner_row,
            ],
            "preinvocation_bind_notice": [
                bootstrap_row,
                {"step_index": 1, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "created_at": now_iso,
                 "content": (
                     "The following is a <SYSTEM_MESSAGE> not actually sent by the user. "
                     "It is provided by the system as important information to pay attention to.\n\n"
                     "<SYSTEM_MESSAGE>\n"
                     "The following system message was injected by a PreInvocation hook:\n"
                     f"TraoDoi: phiên Antigravity ({cid}) đã tự gắn làm phiên nhận tin chính cho dự án {canon_proj}."
                 )},
                planner_row,
            ],
            "system_message_before_bootstrap": [_session_start_row(canon_proj, cid, step_index=0), dict(bootstrap_row, step_index=1), planner_row],
            "duplicate_session_start": [
                bootstrap_row,
                _session_start_row(canon_proj, cid, step_index=1),
                _session_start_row(canon_proj, cid, step_index=2),
                planner_row,
            ],
            "second_user_input": [
                bootstrap_row,
                _session_start_row(canon_proj, cid, step_index=1),
                {"step_index": 2, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": now_iso,
                 "content": "<USER_REQUEST>\nExtra human prompt\n</USER_REQUEST>"},
            ],
        }
        for name, rows in bad_cases.items():
            with self.subTest(case=name):
                _write_agy_transcript(app_data, cid, rows)
                with self.assertRaises(ValueError):
                    launch_native_mod.verify_antigravity_desktop_context(
                        str(self.project), cid, bootstrap_text=bootstrap,
                        created_at=created_at, deadline=deadline, app_data_dir=app_data,
                        metadata=meta, expected_project_id="e9e45992-0f70-46dc-99a4-09d2e37575b5",
                    )

    def test_b3_collect_surfaces_antigravity_permission_denial_early_without_retry(self):
        """B3: collect() surfaces child permission denial from ERROR rows early into dispatch.verify & UI progress, fail-closed uncertain with no retry."""
        cfg = self.root / "cfg-b3"
        sid_b3, _, _ = _make_managed_sidecar_config(cfg, self.home, self.project, "proj-b3")
        wf, req = self._start_agy_launch()
        cid = "43c3b636-0000-49e6-9379-0000000000b3"
        app_data = self.root / "agy-b3"

        def runner(command, **kwargs):
            subcmd = command[2]
            if subcmd == "new-conversation":
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps({"response": {"newConversation": {"conversationId": cid}}}),
                    stderr="",
                )
            if subcmd == "get-conversation-metadata":
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps(_native_metadata_payload(
                        self.project, "proj-b3", session=cid, sidecar_id=sid_b3,
                    )),
                    stderr="",
                )
            raise AssertionError(f"Unexpected: {subcmd}")

        stats = agy_mod.process_sidecar_once(
            self.paths, runner=runner,
            env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe)},
            config_dir=cfg, core=traodoi,
        )
        self.assertEqual(1, stats["launches_started"])
        rec = wf.dispatch.manager._read(self.project)
        dispatch = rec["agents"]["antigravity"]["dispatch"]
        bootstrap = bridge_mod.read_mapping(dispatch["bootstrap_file"])["text"]
        ready_posix = dispatch["ready_file"].replace("\\", "/")
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        canon_proj = bridge_mod.canonical_project(self.project)

        # Control: untrusted prose mentioning "user denied permission" in PLANNER_RESPONSE (no ERROR row) MUST NOT trigger B3!
        _write_agy_transcript(app_data, cid, [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "created_at": now_iso,
             "content": f"<USER_REQUEST>\n{bootstrap}\n</USER_REQUEST>"},
            {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": now_iso,
             "content": "Discussing user denied permission prose only"},
        ])
        polled_ctrl = wf.poll(req, antigravity_app_data=app_data)
        self.assertEqual("preparing", polled_ctrl["status"])
        self.assertEqual("pending", wf.dispatch.manager._read(self.project)["agents"]["antigravity"]["status"])

        # Exact transcript shape matching native child 43c3b636:
        # Case (c): denial #1 occurred, child turn NOT finished yet (even with a tool-calling PLANNER_RESPONSE)
        # -> MUST stay pending (NOT uncertain!), while progress surfaces the denial reason and keeps checking.
        session_start_row = {
            "step_index": 1, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "status": "DONE", "created_at": now_iso,
            "content": (
                "The following is a <SYSTEM_MESSAGE> not actually sent by the user. "
                "It is provided by the system as important information to pay attention to.\n\n"
                "<SYSTEM_MESSAGE>\nThe following system message was injected by a SessionStart hook:\n"
                f"TRAODOI ANTIGRAVITY CONTEXT | project={canon_proj} | session={cid}\n</SYSTEM_MESSAGE>"
            ),
        }
        denial_cmd_row = {
            "step_index": 3, "source": "MODEL", "type": "GENERIC", "status": "ERROR", "created_at": now_iso,
            "error": (
                'permission check failed for unsandboxed "(Get-Location).Path": '
                "user denied permission to run command:\n(Get-Location).Path\nDo not attempt to circumvent..."
            ),
            "content": 'Encountered error in step execution: permission check failed for unsandboxed "(Get-Location).Path"',
        }
        mid_turn_tool_call_row = {
            "step_index": 4, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": now_iso,
            "content": "Thử ghi ready.json trực tiếp.",
            "tool_calls": [{"name": "write_file", "arguments": {"Path": dispatch["ready_file"]}}],
        }
        denial_write_row = {
            "step_index": 5, "source": "MODEL", "type": "GENERIC", "status": "ERROR", "created_at": now_iso,
            "error": (
                f'permission check failed for write_file "{ready_posix}": '
                f"user denied permission for write_file({ready_posix})\nDo not attempt to circumvent..."
            ),
            "content": f'Encountered error in step execution: permission check failed for write_file "{ready_posix}"',
        }
        _write_agy_transcript(app_data, cid, [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "created_at": now_iso,
             "content": f"<USER_REQUEST>\n{bootstrap}\n</USER_REQUEST>"},
            session_start_row,
            denial_cmd_row,
            mid_turn_tool_call_row,
        ])
        polled_pending = wf.poll(req, antigravity_app_data=app_data)
        self.assertEqual("preparing", polled_pending["status"])
        self.assertIn("bị từ chối quyền", polled_pending["message"])
        self.assertIn("run_command (Get-Location).Path", polled_pending["message"])
        self.assertIn("app đang kiểm lại", polled_pending["message"])
        mid_saved = wf.dispatch.manager._read(self.project)
        self.assertEqual("pending", mid_saved["agents"]["antigravity"]["status"])
        self.assertEqual("permission_denied", mid_saved["agents"]["antigravity"]["dispatch"]["verify"]["kind"])

        # Denial #2 arrives, still NO final PLANNER_RESPONSE after denial #2 -> still pending with both denials surfaced.
        _write_agy_transcript(app_data, cid, [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "created_at": now_iso,
             "content": f"<USER_REQUEST>\n{bootstrap}\n</USER_REQUEST>"},
            session_start_row,
            denial_cmd_row,
            mid_turn_tool_call_row,
            denial_write_row,
        ])
        polled_pending2 = wf.poll(req, antigravity_app_data=app_data)
        self.assertEqual("preparing", polled_pending2["status"])
        self.assertEqual("pending", wf.dispatch.manager._read(self.project)["agents"]["antigravity"]["status"])
        self.assertIn("write_file .../ready.json", polled_pending2["message"])

        # Case (b): final non-error PLANNER_RESPONSE with content AFTER the last denial row, still no ready.json
        # -> NOW marks uncertain with reason, no retry.
        _write_agy_transcript(app_data, cid, [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "created_at": now_iso,
             "content": f"<USER_REQUEST>\n{bootstrap}\n</USER_REQUEST>"},
            session_start_row,
            denial_cmd_row,
            mid_turn_tool_call_row,
            denial_write_row,
            {"step_index": 6, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": now_iso,
             "content": "Không thể ghi tệp xác nhận sẵn sàng do bị chặn quyền thực thi công cụ."},
        ])
        polled = wf.poll(req, antigravity_app_data=app_data)
        self.assertEqual("uncertain", polled["status"])
        self.assertIn("bị từ chối quyền", polled["message"])
        self.assertIn("run_command (Get-Location).Path", polled["message"])
        self.assertIn("write_file .../ready.json", polled["message"])
        self.assertIn("không tự gửi lại", polled["message"])
        self.assertNotIn("đang chờ Desktop", polled["message"])
        self.assertNotIn("app đang kiểm lại", polled["message"])

        saved = wf.dispatch.manager._read(self.project)
        item = saved["agents"]["antigravity"]
        self.assertEqual("uncertain", item["status"])
        self.assertEqual("permission_denied", item["dispatch"]["verify"]["kind"])
        self.assertFalse(Path(dispatch["ready_file"]).exists())

        # Must refuse retry (fail-closed C4) and stay idempotent across repeated poll().
        with self.assertRaises(ValueError):
            wf.dispatch.manager.retry(self.project, req["action_id"], "antigravity")
        verify_log_len = len(item["dispatch"]["verify_log"])
        polled_again = wf.poll(req, antigravity_app_data=app_data)
        self.assertEqual("uncertain", polled_again["status"])
        self.assertEqual(verify_log_len, len(wf.dispatch.manager._read(self.project)["agents"]["antigravity"]["dispatch"]["verify_log"]))

    def test_f1_b3_denial_then_late_ready_before_turn_end_becomes_ready(self):
        """F1(a): a permission denial during bootstrap followed by ready.json before turn end still succeeds as READY."""
        cfg = self.root / "cfg-f1a"
        sid_f1a, _, _ = _make_managed_sidecar_config(cfg, self.home, self.project, "proj-f1a")
        wf, req = self._start_agy_launch()
        cid = "43c3b636-0000-49e6-9379-000000000f1a"
        app_data = self.root / "agy-f1a"

        def runner(command, **kwargs):
            subcmd = command[2]
            if subcmd == "new-conversation":
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps({"response": {"newConversation": {"conversationId": cid}}}),
                    stderr="",
                )
            if subcmd == "get-conversation-metadata":
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps(_native_metadata_payload(
                        self.project, "proj-f1a", session=cid, sidecar_id=sid_f1a,
                    )),
                    stderr="",
                )
            raise AssertionError(f"Unexpected: {subcmd}")

        stats = agy_mod.process_sidecar_once(
            self.paths, runner=runner,
            env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe)},
            config_dir=cfg, core=traodoi,
        )
        self.assertEqual(1, stats["launches_started"])
        rec = wf.dispatch.manager._read(self.project)
        item = rec["agents"]["antigravity"]
        dispatch = item["dispatch"]
        bootstrap = bridge_mod.read_mapping(dispatch["bootstrap_file"])["text"]
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        canon_proj = bridge_mod.canonical_project(self.project)

        # Step 1: Get-Location denied while child is still executing -> collect/poll keeps status pending + shows denial.
        base_rows = [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "created_at": now_iso,
             "content": f"<USER_REQUEST>\n{bootstrap}\n</USER_REQUEST>"},
            {"step_index": 1, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "status": "DONE", "created_at": now_iso,
             "content": (
                 "The following is a <SYSTEM_MESSAGE> not actually sent by the user. "
                 "It is provided by the system as important information to pay attention to.\n\n"
                 "<SYSTEM_MESSAGE>\nThe following system message was injected by a SessionStart hook:\n"
                 f"TRAODOI ANTIGRAVITY CONTEXT | project={canon_proj} | session={cid}\n</SYSTEM_MESSAGE>"
             )},
            {"step_index": 3, "source": "MODEL", "type": "GENERIC", "status": "ERROR", "created_at": now_iso,
             "error": 'permission check failed for unsandboxed "(Get-Location).Path": user denied permission',
             "content": 'Encountered error in step execution: permission check failed for unsandboxed "(Get-Location).Path"'},
        ]
        _write_agy_transcript(app_data, cid, base_rows)
        polled1 = wf.poll(req, antigravity_app_data=app_data)
        self.assertEqual("preparing", polled1["status"])
        self.assertEqual("pending", wf.dispatch.manager._read(self.project)["agents"]["antigravity"]["status"])
        self.assertIn("run_command (Get-Location).Path", polled1["message"])

        # Step 2: write_file ready.json succeeds before turn end -> collect() accepts READY & clears verify!
        ready_payload = {
            "request_id": rec["request_id"],
            "agent": "antigravity",
            "attempt_id": item["attempt_id"],
            "project": canon_proj,
            "work_id": rec["work_id"],
            "binding_revision": rec["binding_revision"],
            "session_id": cid,
            "bootstrap_received": True,
        }
        bridge_mod.write_mapping_atomic(Path(dispatch["ready_file"]), ready_payload)
        collected = wf.dispatch.collect(self.project, rec["request_id"], antigravity_app_data=app_data)
        self.assertEqual("ready", collected["agents"]["antigravity"]["status"])
        self.assertEqual(cid, collected["agents"]["antigravity"]["session"])
        self.assertNotIn("verify", collected["agents"]["antigravity"]["dispatch"])
        polled2 = wf.poll(req, antigravity_app_data=app_data)
        self.assertEqual("saved", polled2["status"])
        self.assertEqual("published", wf.dispatch.manager._read(self.project)["status"])
        self.assertEqual(cid, bridge_mod._read_app(self.paths, self.project).get("antigravity_session"))

    def test_h1a_managed_sidecar_project_resolver_strict_and_fail_closed(self):
        """H1-a: managed resolver accepts ONLY unique owned TraoDoi sidecar project matching (home, P) with all folderUris == P."""
        proj_q = self.root / "repo-q"
        proj_q.mkdir()
        other_home = self.root / "other-home"
        other_home.mkdir()

        # 1. Happy path: legacy "traodoi-bridge" AND coexisting human project + swarm/swarm_board + Q's managed project.
        cfg1 = self.root / "cfg-h1a-ok"
        _make_project_config(cfg1, self.project, "e9e45992-0f70-46dc-99a4-09d2e37575b5")
        sid1, _, pfile1 = _make_managed_sidecar_config(
            cfg1, self.home, self.project, "c66222c6-74cd-44f3-9201-507754bfa782",
            sidecar_id="traodoi-bridge",
        )
        # Add swarm/swarm_board (even with P's folderUri!) and Q's managed project -> must NEVER match or cause ambiguity.
        (cfg1 / "projects" / "621bb4bb-392a-455d-9fc7-d048e9f9206b.json").write_text(json.dumps({
            "id": "621bb4bb-392a-455d-9fc7-d048e9f9206b",
            "name": "swarm/swarm_board",
            "projectResources": {"resources": [{"folderUri": self.project.resolve().as_uri()}]},
            "sidecar": {"sidecarId": "swarm/swarm_board"},
        }), encoding="utf-8")
        _make_managed_sidecar_config(cfg1, self.home, proj_q, "832a2a1c-9707-4d14-b62f-e9af45867b04")

        res = agy_mod.resolve_antigravity_sidecar_managed_project(self.home, self.project, config_dir=cfg1)
        self.assertEqual("unique", res["status"])
        self.assertEqual("c66222c6-74cd-44f3-9201-507754bfa782", res["project_id"])
        self.assertEqual(sid1, res["sidecar_id"])
        self.assertEqual(str(pfile1), res["project_file"])
        # Human mapping remains unchanged -> still returns ONLY human project e9e45992!
        human = agy_mod.resolve_antigravity_project_mapping(self.project, config_dir=cfg1)
        self.assertEqual("unique", human["status"])
        self.assertEqual("e9e45992-0f70-46dc-99a4-09d2e37575b5", human["project_id"])

        # 2. Per-project deterministic sidecar ID works identically.
        cfg2 = self.root / "cfg-h1a-perproj"
        sid2, _, _ = _make_managed_sidecar_config(cfg2, self.home, self.project, "managed-per-proj-1")
        res2 = agy_mod.resolve_antigravity_sidecar_managed_project(self.home, self.project, config_dir=cfg2)
        self.assertEqual("unique", res2["status"])
        self.assertEqual("managed-per-proj-1", res2["project_id"])
        self.assertEqual(sid2, res2["sidecar_id"])

        # 3. Fail-closed counterexamples:
        # 3a. Managed project missing folderUri (empty resources) -> missing.
        cfg_empty = self.root / "cfg-h1a-empty-res"
        _make_managed_sidecar_config(cfg_empty, self.home, self.project, "m-empty", resources=[])
        r_empty = agy_mod.resolve_antigravity_sidecar_managed_project(self.home, self.project, config_dir=cfg_empty)
        self.assertEqual("missing", r_empty["status"])
        self.assertTrue(r_empty["reason"])

        # 3b. Managed project with extra folder Q alongside P -> rejected!
        cfg_extra = self.root / "cfg-h1a-extra-folder"
        _make_managed_sidecar_config(
            cfg_extra, self.home, self.project, "m-extra",
            resources=[{"folderUri": self.project.resolve().as_uri()}, {"folderUri": proj_q.resolve().as_uri()}],
        )
        r_extra = agy_mod.resolve_antigravity_sidecar_managed_project(self.home, self.project, config_dir=cfg_extra)
        self.assertEqual("missing", r_extra["status"])

        # 3c. Sidecar owned by a different TRAODOI_HOME -> rejected!
        cfg_home = self.root / "cfg-h1a-other-home"
        _make_managed_sidecar_config(cfg_home, other_home, self.project, "m-other-home")
        r_home = agy_mod.resolve_antigravity_sidecar_managed_project(self.home, self.project, config_dir=cfg_home)
        self.assertEqual("missing", r_home["status"])

        # 3d. Foreign (non-TraoDoi) sidecar using the same folder name -> rejected!
        cfg_foreign = self.root / "cfg-h1a-foreign"
        _make_managed_sidecar_config(cfg_foreign, self.home, self.project, "m-foreign", sidecar_id="traodoi-bridge")
        (cfg_foreign / "sidecars" / "traodoi-bridge" / "sidecar.json").write_text(
            json.dumps({"command": "foreign.exe", "args": ["--run"]}), encoding="utf-8",
        )
        r_for = agy_mod.resolve_antigravity_sidecar_managed_project(self.home, self.project, config_dir=cfg_foreign)
        self.assertEqual("missing", r_for["status"])

        # 3e. Only swarm/swarm_board exists (no TraoDoi sidecar) -> rejected!
        cfg_swarm = self.root / "cfg-h1a-swarm"
        (cfg_swarm / "sidecars" / "swarm").mkdir(parents=True)
        (cfg_swarm / "projects").mkdir(parents=True)
        (cfg_swarm / "projects" / "swarm.json").write_text(json.dumps({
            "id": "swarm-id", "projectResources": {"resources": [{"folderUri": self.project.resolve().as_uri()}]},
            "sidecar": {"sidecarId": "swarm/swarm_board"},
        }), encoding="utf-8")
        r_sw = agy_mod.resolve_antigravity_sidecar_managed_project(self.home, self.project, config_dir=cfg_swarm)
        self.assertEqual("missing", r_sw["status"])

        # 3f. Ambiguous: two managed projects matching the same verified sidecar ID -> ambiguous!
        cfg_amb = self.root / "cfg-h1a-ambig"
        sid_a, _, _ = _make_managed_sidecar_config(cfg_amb, self.home, self.project, "m-dup-1")
        (cfg_amb / "projects" / "m-dup-2.json").write_text(json.dumps({
            "id": "m-dup-2",
            "projectResources": {"resources": [{"folderUri": self.project.resolve().as_uri()}]},
            "sidecar": {"sidecarId": sid_a},
        }), encoding="utf-8")
        r_amb = agy_mod.resolve_antigravity_sidecar_managed_project(self.home, self.project, config_dir=cfg_amb)
        self.assertEqual("ambiguous", r_amb["status"])
        self.assertEqual(["m-dup-1", "m-dup-2"], sorted(r_amb["matches"]))

        # 3g. Ambiguous: two TraoDoi sidecars pointing at the same (home, P) -> ambiguous!
        cfg_amb_sc = self.root / "cfg-h1a-ambig-sc"
        _make_managed_sidecar_config(cfg_amb_sc, self.home, self.project, "m-sc-1", sidecar_id="traodoi-bridge")
        _make_managed_sidecar_config(cfg_amb_sc, self.home, self.project, "m-sc-2")
        r_amb_sc = agy_mod.resolve_antigravity_sidecar_managed_project(self.home, self.project, config_dir=cfg_amb_sc)
        self.assertEqual("ambiguous", r_amb_sc["status"])

        # 3h. config.json projectId contradicts resolved managed project -> mismatch (fail-closed)!
        cfg_mis = self.root / "cfg-h1a-mismatch"
        sid_m, _, _ = _make_managed_sidecar_config(cfg_mis, self.home, self.project, "m-real")
        cfile = cfg_mis / "config.json"
        cdata = json.loads(cfile.read_text(encoding="utf-8"))
        cdata["sidecars"][sid_m]["projectId"] = "m-stale-other"
        cfile.write_text(json.dumps(cdata), encoding="utf-8")
        r_mis = agy_mod.resolve_antigravity_sidecar_managed_project(self.home, self.project, config_dir=cfg_mis)
        self.assertEqual("mismatch", r_mis["status"])
        self.assertIsNone(r_mis["project_id"])

    def test_h1b_sidecar_launches_new_and_audit_in_managed_project_and_verifies_sidecar_id(self):
        """H1-b: Sidecar creates both new-work (b) and audit bootstrap (a) in managed projectId; verifies sourceMetadata.sidecar.sidecarId & workspace P; rejects spoofs."""
        human_id = "e9e45992-0f70-46dc-99a4-09d2e37575b5"
        managed_id = "c66222c6-74cd-44f3-9201-507754bfa782"
        other_proj = self.root / "other-h1b"
        other_proj.mkdir()

        # 1. Human project ONLY (no managed sidecar project) -> Sidecar refuses launch without calling agentapi!
        cfg_human_only = self.root / "cfg-h1b-human-only"
        _make_project_config(cfg_human_only, self.project, human_id)
        wf0, req0 = self._start_agy_launch()
        calls0 = []
        agy_mod.process_sidecar_once(
            self.paths, runner=lambda cmd, **kw: calls0.append(cmd),
            env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe)},
            config_dir=cfg_human_only, core=traodoi,
        )
        self.assertEqual(0, len(calls0))
        self.assertEqual("failed", wf0.dispatch.manager._read(self.project)["agents"]["antigravity"]["status"])
        wf0.cancel(req0)

        # 2. Both human & managed projects exist -> new-work (b) launches into managed_id (NEVER human_id) and verifies sidecarId + workspace P!
        cfg = self.root / "cfg-h1b-ok"
        _make_project_config(cfg, self.project, human_id)
        sid, _, _ = _make_managed_sidecar_config(cfg, self.home, self.project, managed_id, sidecar_id="traodoi-bridge")
        wf, req = self._start_agy_launch()
        cid_new = "bbbbbbbb-1111-2222-3333-444444444444"
        seen_envs = []

        def runner_new(command, **kwargs):
            subcmd = command[2]
            if subcmd == "new-conversation":
                seen_envs.append(kwargs["env"]["ANTIGRAVITY_PROJECT_ID"])
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps({"response": {"newConversation": {"conversationId": cid_new}}}),
                    stderr="",
                )
            if subcmd == "get-conversation-metadata":
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps(_native_metadata_payload(
                        self.project, managed_id, session=cid_new, sidecar_id=sid,
                    )),
                    stderr="",
                )
            raise AssertionError(f"Unexpected: {subcmd}")

        stats = agy_mod.process_sidecar_once(
            self.paths, runner=runner_new,
            env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe), "ANTIGRAVITY_PROJECT_ID": human_id},
            config_dir=cfg, core=traodoi,
        )
        self.assertEqual(1, stats["launches_started"])
        self.assertEqual([managed_id], seen_envs)
        rec = wf.dispatch.manager._read(self.project)
        item = rec["agents"]["antigravity"]
        dispatch = item["dispatch"]
        result_data = bridge_mod.read_mapping(Path(dispatch["result_file"]))
        self.assertEqual(managed_id, result_data["project_id"])
        self.assertEqual(sid, result_data["sidecar_id"])

        app_data = self.root / "agy-h1b"
        bootstrap = bridge_mod.read_mapping(dispatch["bootstrap_file"])["text"]
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _write_agy_transcript(app_data, cid_new, [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "created_at": now_iso,
             "content": f"<USER_REQUEST>\n{bootstrap}\n</USER_REQUEST>"},
            {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": now_iso,
             "content": "READY_OK"},
        ])

        # 3. Verifier fail-closed checks on sidecarId / projectId / workspace:
        for label, bad_meta in (
            ("missing_sidecar_id", _native_metadata_payload(self.project, managed_id, session=cid_new, sidecar_id=None)),
            ("wrong_sidecar_id", _native_metadata_payload(self.project, managed_id, session=cid_new, sidecar_id="swarm/swarm_board")),
            ("human_project_id", _native_metadata_payload(self.project, human_id, session=cid_new, sidecar_id=sid)),
            ("wrong_workspace", _native_metadata_payload(other_proj, managed_id, session=cid_new, sidecar_id=sid)),
        ):
            with self.subTest(bad_case=label):
                with self.assertRaises(ValueError):
                    launch_native_mod.verify_antigravity_desktop_context(
                        str(self.project), cid_new, bootstrap_text=bootstrap,
                        created_at=dispatch["claimed_at"], deadline=rec["deadline"],
                        app_data_dir=app_data, metadata=bad_meta,
                        expected_project_id=managed_id, expected_sidecar_id=sid,
                        config_dir=cfg, home=self.home,
                    )

        # Valid READY collects cleanly with managed project_id + sidecar_id proof!
        bridge_mod.write_mapping_atomic(Path(dispatch["ready_file"]), {
            "request_id": rec["request_id"], "agent": "antigravity",
            "attempt_id": item["attempt_id"], "project": bridge_mod.canonical_project(self.project),
            "work_id": rec["work_id"], "binding_revision": rec["binding_revision"],
            "session_id": cid_new, "bootstrap_received": True,
        })
        collected = wf.dispatch.collect(self.project, rec["request_id"], antigravity_app_data=app_data)
        self.assertEqual("ready", collected["agents"]["antigravity"]["status"])
        proof = collected["agents"]["antigravity"]["dispatch"]["native_proof"]
        self.assertEqual(managed_id, proof["project_id"])
        self.assertEqual(sid, proof["sidecar_id"])
        self.assertTrue(proof["workspace_verified"])
        polled = wf.poll(req, antigravity_app_data=app_data)
        self.assertEqual("saved", polled["status"])

        # 4. Audit child bootstrap (a) ALSO launches strictly into managed_id and verifies sidecarId!
        tid = bridge_mod._read_app(self.paths, self.project)["channel"]
        r_aud = self.owner.prepare(
            self.project, tid, "discussion", body="Audit H1-b", audit_level=2,
        )
        self.owner.execute(r_aud, confirmation=r_aud["confirmation"])
        from traodoi_audit_dispatch import AuditDispatcher
        adisp = AuditDispatcher(self.paths, core=traodoi)
        adisp.prepare(self.project, tid, "discussion")
        cid_aud = "cccccccc-1111-2222-3333-555555555555"
        audit_envs = []

        def runner_aud(command, **kwargs):
            subcmd = command[2]
            if subcmd == "new-conversation":
                audit_envs.append(kwargs["env"]["ANTIGRAVITY_PROJECT_ID"])
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps({"response": {"newConversation": {"conversationId": cid_aud}}}),
                    stderr="",
                )
            if subcmd == "get-conversation-metadata":
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps(_native_metadata_payload(
                        self.project, managed_id, session=cid_aud, sidecar_id=sid,
                    )),
                    stderr="",
                )
            raise AssertionError(f"Unexpected: {subcmd}")

        stats_aud = agy_mod.process_sidecar_once(
            self.paths, runner=runner_aud,
            env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe), "ANTIGRAVITY_PROJECT_ID": human_id},
            config_dir=cfg, core=traodoi,
        )
        self.assertEqual(1, stats_aud["launches_started"])
        self.assertEqual([managed_id], audit_envs)
        aud_rec = adisp.manager._read(self.project)
        self.assertEqual("created", aud_rec["agents"]["antigravity"]["dispatch"]["state"])
        self.assertEqual(cid_aud, aud_rec["agents"]["antigravity"]["dispatch"]["session_id"])

        # 5. Sidecar marks launch uncertain (no_send=False) when metadata returns wrong sidecarId!
        adisp.manager.cancel(self.project, aud_rec["request_id"])
        r_aud2 = self.owner.prepare(
            self.project, tid, "discussion", body="Audit H1-b wrong sidecar", audit_level=2,
        )
        self.owner.execute(r_aud2, confirmation=r_aud2["confirmation"])
        adisp.prepare(self.project, tid, "discussion")
        cid_bad = "dddddddd-1111-2222-3333-666666666666"

        def runner_bad_sid(command, **kwargs):
            subcmd = command[2]
            if subcmd == "new-conversation":
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps({"response": {"newConversation": {"conversationId": cid_bad}}}),
                    stderr="",
                )
            if subcmd == "get-conversation-metadata":
                return subprocess.CompletedProcess(
                    command, 0,
                    stdout=json.dumps(_native_metadata_payload(
                        self.project, managed_id, session=cid_bad, sidecar_id="swarm/swarm_board",
                    )),
                    stderr="",
                )
            raise AssertionError(f"Unexpected: {subcmd}")

        stats_bad = agy_mod.process_sidecar_once(
            self.paths, runner=runner_bad_sid,
            env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe)},
            config_dir=cfg, core=traodoi,
        )
        self.assertEqual(0, stats_bad["launches_started"])
        bad_rec = adisp.manager._read(self.project)
        self.assertEqual("uncertain", bad_rec["agents"]["antigravity"]["status"])


class SidecarAndAuditQueueTests(unittest.TestCase):
    """Verify C5: per-project liveness, single-claim live race, STOP/close/rebind, crash recovery, error logging."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.project_a = self.root / "repo-a"
        self.project_b = self.root / "repo-b"
        self.project_a.mkdir()
        self.project_b.mkdir()
        self.paths = _bind_traodoi_home(self, self.home)
        self.fake_exe = self.root / "fake-agentapi.exe"
        self.fake_exe.write_bytes(b"fixture")

    def _setup_live_scanning_audit(self, tid: str = "audit-live"):
        bridge_mod.touch_app(self.paths, self.project_a, "", pid=os.getpid())
        bridge_mod.bind_session(self.paths, "claude", self.project_a, "c-prim")
        bridge_mod.bind_session(self.paths, "antigravity", self.project_a, "a-prim")
        traodoi.cmd_new(_new_thread_args(tid, self.project_a, participants=["claude", "antigravity"]))
        bridge_mod.touch_app(self.paths, self.project_a, tid, pid=os.getpid())
        owner = owner_mod.OwnerActions(traodoi)
        req = owner.prepare(
            self.project_a, tid, "discussion", body="Live audit wake",
            audit_level=2, participants=("claude", "antigravity"),
        )
        owner.execute(req, confirmation=req["confirmation"])
        events = traodoi._read_events(tid)
        st = audit_mod.audit_state(events, "discussion")
        pkg = {"request": st["request"], "spec": st["request"], "artifacts": {}}
        dig = audit_mod.package_digest(pkg)
        ctxs = {
            "claude": {"session_id": "c-child-1", "bootstrap_sha256": "a" * 64, "native_transcript_sha256": "b" * 64},
            "antigravity": {"session_id": "a-child-1", "bootstrap_sha256": "c" * 64, "native_transcript_sha256": "d" * 64},
        }
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "audit_round", "from": "app", "origin": st["origin"],
            "audit_round": 1, "cycle": 1, "attempt_id": "att-live-1",
            "package": pkg, "input_digest": dig, "contexts": ctxs,
        })
        st_live = audit_mod.audit_state(traodoi._read_events(tid), "discussion")
        task = audit_mod.audit_task(st_live, "antigravity", "a-child-1")
        scope = {"origin": st["origin"], "audit_round": 1, "cycle": 1, "input_digest": dig}
        agy_mod.queue_antigravity_audit_wake(
            self.paths, self.project_a, tid, "a-child-1", task["task_key"], "[TRAODOI_WAKE] audit-read",
            scope=scope, attempt_id="att-live-1", primary_session="a-prim",
        )
        return tid, st["origin"], task

    def test_per_project_sidecar_liveness_isolation(self):
        agy_mod.touch_sidecar(self.paths, project=self.project_a, agentapi_ready=True)
        self.assertTrue(agy_mod.sidecar_is_live(self.paths, project=self.project_a))
        self.assertFalse(agy_mod.sidecar_is_live(self.paths, project=self.project_b))
        self.assertFalse(agy_mod.sidecar_is_live(self.paths, project=None))

    def test_two_sidecars_concurrent_claim_on_valid_live_audit_sends_strictly_once(self):
        self._setup_live_scanning_audit()
        sent = []
        lock = threading.Lock()
        barrier = threading.Barrier(2, timeout=5)
        orig_read = agy_mod.read_mapping

        def racing_read(path):
            val = orig_read(path)
            if Path(path).parent.name == "antigravity_audit_wakes" and val.get("state") == "pending":
                barrier.wait()
            return val

        def runner(command, **kwargs):
            with lock:
                sent.append(command)
            return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

        with patch.object(agy_mod, "read_mapping", side_effect=racing_read):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                futs = [
                    pool.submit(
                        agy_mod.process_sidecar_once, self.paths,
                        runner=runner, env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe)},
                    )
                    for _ in range(2)
                ]
                results = [f.result(timeout=10) for f in futs]
        self.assertEqual(1, len(sent))
        self.assertEqual(1, sum(r["audits_sent"] for r in results))

    def test_audit_wake_cancelled_on_stop_close_rebind_and_never_replayed_after_sending_crash(self):
        for cause in ("stop", "close", "rebind", "crash_sending"):
            with self.subTest(cause=cause):
                sub_home = self.root / f"q-{cause}"
                self.paths = _bind_traodoi_home(self, sub_home)
                tid, origin, task = self._setup_live_scanning_audit(f"t-{cause}")
                wfile = agy_mod._audit_wake_file(self.paths, self.project_a, "a-child-1", task["task_key"])
                if cause == "stop":
                    traodoi._append(traodoi._thread_path(tid), {
                        "kind": "audit_stop", "from": "user", "origin": origin,
                    })
                elif cause == "close":
                    traodoi._append(traodoi._thread_path(tid), {
                        "kind": "meta_update", "from": "user", "status": "closed",
                    })
                elif cause == "rebind":
                    bridge_mod.bind_session(self.paths, "antigravity", self.project_a, "a-prim-new")
                elif cause == "crash_sending":
                    rec = bridge_mod.read_mapping(wfile)
                    rec["state"] = "sending"
                    bridge_mod.write_mapping_atomic(wfile, rec)

                sent = []
                def runner(command, **kwargs):
                    sent.append(command)
                    return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

                agy_mod.process_sidecar_once(
                    self.paths, runner=runner,
                    env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe)},
                )
                self.assertEqual(0, len(sent))
                final = bridge_mod.read_mapping(wfile)
                if cause == "crash_sending":
                    self.assertEqual("sending", final["state"])
                else:
                    self.assertEqual("cancelled", final["state"])

    def test_r2_audit_wake_scanning_and_comparing_rebind_and_missing_snapshot(self):
        """R2: scanning & comparing wakes invalidate on same-session reconnect, A->B->A, peer rebind, missing rev."""
        for phase in ("scanning", "comparing"):
            for scenario in (
                "unchanged_control",
                "same_primary_reconnect",
                "primary_A_B_A",
                "selected_peer_rebind",
                "stop_control",
                "missing_binding_revision",
            ):
                with self.subTest(phase=phase, scenario=scenario):
                    sub_home = self.root / f"r2-{phase}-{scenario}"
                    self.paths = _bind_traodoi_home(self, sub_home)
                    tid = f"t-{phase}-{scenario}"
                    bridge_mod.touch_app(self.paths, self.project_a, "", pid=os.getpid())
                    bridge_mod.bind_session(self.paths, "claude", self.project_a, "c-prim")
                    bridge_mod.bind_session(self.paths, "antigravity", self.project_a, "a-prim")
                    traodoi.cmd_new(_new_thread_args(tid, self.project_a, participants=["claude", "antigravity"]))
                    bridge_mod.touch_app(self.paths, self.project_a, tid, pid=os.getpid())
                    owner = owner_mod.OwnerActions(traodoi)
                    req = owner.prepare(
                        self.project_a, tid, "discussion", body=f"R2 {phase} {scenario}",
                        audit_level=2, participants=("claude", "antigravity"),
                    )
                    owner.execute(req, confirmation=req["confirmation"])
                    events = traodoi._read_events(tid)
                    st = audit_mod.audit_state(events, "discussion")
                    pkg = {"request": st["request"], "spec": st["request"], "artifacts": {}}
                    dig = audit_mod.package_digest(pkg)
                    ctxs = {
                        "claude": {"session_id": "c-child-1", "bootstrap_sha256": "a" * 64, "native_transcript_sha256": "b" * 64},
                        "antigravity": {"session_id": "a-child-1", "bootstrap_sha256": "c" * 64, "native_transcript_sha256": "d" * 64},
                    }
                    traodoi._append(traodoi._thread_path(tid), {
                        "kind": "audit_round", "from": "app", "origin": st["origin"],
                        "audit_round": 1, "cycle": 1, "attempt_id": "att-r2",
                        "package": pkg, "input_digest": dig, "contexts": ctxs,
                    })
                    if phase == "comparing":
                        for member, sid in (("claude", "c-child-1"), ("antigravity", "a-child-1")):
                            traodoi._append(traodoi._thread_path(tid), {
                                "kind": "audit_report_v2", "from": member, "origin": st["origin"],
                                "audit_round": 1, "cycle": 1, "attempt_id": "att-r2",
                                "session_id": sid, "input_digest": dig,
                                "verdict": "clean", "text": f"{member} scan clean",
                            })
                    st_live = audit_mod.audit_state(traodoi._read_events(tid), "discussion")
                    self.assertEqual(phase, st_live["phase"])
                    task = audit_mod.audit_task(st_live, "antigravity", "a-child-1")
                    self.assertIsNotNone(task)
                    app_before = bridge_mod._read_app(self.paths, self.project_a)
                    scope = {"origin": st["origin"], "audit_round": 1, "cycle": 1, "input_digest": dig}
                    queued = agy_mod.queue_antigravity_audit_wake(
                        self.paths, self.project_a, tid, "a-child-1", task["task_key"], "[TRAODOI_WAKE] r2",
                        scope=scope, attempt_id="att-r2",
                        binding_revision=app_before.get("binding_revision", 0),
                        primary_session=app_before.get("antigravity_session"),
                    )
                    self.assertTrue(queued)
                    wfile = agy_mod._audit_wake_file(self.paths, self.project_a, "a-child-1", task["task_key"])
                    if scenario == "same_primary_reconnect":
                        bridge_mod.bind_session(self.paths, "antigravity", self.project_a, "a-prim")
                    elif scenario == "primary_A_B_A":
                        bridge_mod.bind_session(self.paths, "antigravity", self.project_a, "a-other")
                        bridge_mod.bind_session(self.paths, "antigravity", self.project_a, "a-prim")
                    elif scenario == "selected_peer_rebind":
                        bridge_mod.bind_session(self.paths, "claude", self.project_a, "c-prim-new")
                    elif scenario == "stop_control":
                        traodoi._append(traodoi._thread_path(tid), {
                            "kind": "audit_stop", "from": "user", "origin": st["origin"],
                        })
                    elif scenario == "missing_binding_revision":
                        rec = bridge_mod.read_mapping(wfile)
                        rec.pop("binding_revision", None)
                        bridge_mod.write_mapping_atomic(wfile, rec)

                    sent = []
                    def runner(command, **kwargs):
                        sent.append(command)
                        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

                    stats = agy_mod.process_sidecar_once(
                        self.paths, runner=runner,
                        env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe)},
                    )
                    final = bridge_mod.read_mapping(wfile)
                    if scenario == "unchanged_control":
                        self.assertEqual(1, len(sent))
                        self.assertEqual("finished", final["state"])
                        self.assertEqual(1, stats["audits_sent"])
                    else:
                        self.assertEqual(0, len(sent))
                        self.assertEqual("cancelled", final["state"])
                        self.assertEqual(1, stats["audits_cancelled"])
                        # Must never retry a cancelled item on subsequent sidecar ticks.
                        agy_mod.process_sidecar_once(
                            self.paths, runner=runner,
                            env={"ANTIGRAVITY_AGENTAPI_EXE": str(self.fake_exe)},
                        )
                        self.assertEqual(0, len(sent))

    def test_sidecar_logs_errors_and_never_swallows_run_sidecar_failure(self):
        with patch.object(agy_mod, "process_sidecar_once", side_effect=RuntimeError("boom-sidecar")):
            rc = agy_mod.run_sidecar(self.paths, once=True)
        self.assertEqual(1, rc)
        log = self.home / "antigravity_sidecars" / "errors.log"
        self.assertTrue(log.is_file())
        self.assertIn("boom-sidecar", log.read_text(encoding="utf-8"))


class HookHardeningTests(unittest.TestCase):
    """Verify C6 & C8: turn-ID/timestamp dedup, SYSTEM_MESSAGE wake immunity, no-app silence, Stop drop."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.project = self.root / "repo"
        self.project.mkdir()
        self.paths = _bind_traodoi_home(self, self.home)

    def test_c6_stale_repeated_wake_stop_and_nonexistent_cwd(self):
        traodoi.cmd_new(_new_thread_args("hk", self.project))
        bridge_mod.touch_app(self.paths, self.project, "hk", pid=os.getpid())
        bridge_mod.bind_session(self.paths, "antigravity", self.project, "s-new-manual")

        # 1. Stale turn (2 min old) cannot hijack newer manual bind.
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t_old = self.root / "old.jsonl"
        t_old.write_text(json.dumps({
            "type": "USER_INPUT", "source": "USER_EXPLICIT",
            "content": "Old prompt", "step_index": 1, "created_at": old_ts,
        }) + "\n", encoding="utf-8")
        before = bridge_mod._read_app(self.paths, self.project)
        r_stale = agy_mod.handle_hook(self.paths, {
            "hookEventName": "PreInvocation", "cwd": str(self.project),
            "conversationId": "s-old", "transcriptPath": str(t_old), "lastUserInput": "Old prompt",
        }, core=traodoi)
        self.assertEqual({}, r_stale)
        self.assertEqual("s-new-manual", bridge_mod._read_app(self.paths, self.project)["antigravity_session"])
        self.assertEqual(before["binding_revision"], bridge_mod._read_app(self.paths, self.project)["binding_revision"])

        # 2. Fresh human turn binds ONCE; repeated PreInvocation of SAME turn does NOT bump revision again.
        time.sleep(0.02)
        fresh_ts = (datetime.now(timezone.utc) + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S.500000Z")
        t_fresh = self.root / "fresh.jsonl"
        t_fresh.write_text(json.dumps({
            "type": "USER_INPUT", "source": "USER_EXPLICIT",
            "content": "<USER_REQUEST>\nTake over\n</USER_REQUEST>", "step_index": 2, "created_at": fresh_ts,
        }) + "\n", encoding="utf-8")
        payload = {
            "hookEventName": "PreInvocation", "cwd": str(self.project),
            "conversationId": "s-fresh", "transcriptPath": str(t_fresh), "lastUserInput": "Take over",
        }
        r1 = agy_mod.handle_hook(self.paths, payload, core=traodoi)
        self.assertTrue(r1.get("injectSteps"))
        rev1 = bridge_mod._read_app(self.paths, self.project)["binding_revision"]
        self.assertEqual("s-fresh", bridge_mod._read_app(self.paths, self.project)["antigravity_session"])

        r2 = agy_mod.handle_hook(self.paths, payload, core=traodoi)
        self.assertEqual({}, r2)
        self.assertEqual(rev1, bridge_mod._read_app(self.paths, self.project)["binding_revision"])

        # 3. SYSTEM_MESSAGE wake appended AFTER earlier USER_EXPLICIT must classify as 'background'.
        t_wake = self.root / "wake.jsonl"
        t_wake.write_text(
            json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Human",
                        "step_index": 0, "created_at": fresh_ts}) + "\n"
            + json.dumps({"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": "[TRAODOI_WAKE] wake",
                          "step_index": 1, "created_at": fresh_ts}) + "\n",
            encoding="utf-8",
        )
        origin, turn = prompt_mod.antigravity_prompt_origin({
            "conversationId": "s-wake", "transcriptPath": str(t_wake),
        })
        self.assertEqual(("background", None), (origin, turn))

        # 4. Stop event & nonexistent cwd return {} immediately without error.
        self.assertEqual({}, agy_mod.handle_hook(self.paths, {
            "hookEventName": "Stop", "cwd": str(self.project), "conversationId": "s-fresh",
        }, core=traodoi))
        self.assertEqual({}, agy_mod.handle_hook(self.paths, {
            "hookEventName": "SessionStart", "cwd": str(self.root / "does-not-exist"), "conversationId": "s-x",
        }, core=traodoi))

    def test_c8_non_traodoi_project_hooks_are_silent_and_write_free(self):
        unrelated = self.root / "unrelated-repo"
        unrelated.mkdir()
        fresh_home = self.root / "clean-home"
        paths = bridge_mod.RuntimePaths(fresh_home)
        for event in ("SessionStart", "PreInvocation", "Stop"):
            t0 = time.perf_counter()
            resp = agy_mod.handle_hook(paths, {
                "hookEventName": event, "cwd": str(unrelated), "conversationId": "unrel-1",
            })
            elapsed = time.perf_counter() - t0
            self.assertEqual({}, resp)
            self.assertLess(elapsed, 0.5)
        self.assertFalse(fresh_home.exists())


class LegacyReaderOptionACompatTests(unittest.TestCase):
    """Verify Option A schema compatibility with real pinned readers f215bc9 & 2d9ecda."""

    @staticmethod
    def _extract_legacy(sha: str, dest: Path) -> bool:
        try:
            archive = subprocess.check_output(
                ["git", "-C", str(ROOT), "archive", "--format=zip", sha],
                stderr=subprocess.DEVNULL,
            )
        except (OSError, subprocess.CalledProcessError):
            return False
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            zf.extractall(dest)
        return True

    def test_mixed_2agent_and_3agent_home_keeps_legacy_readers_healthy_without_downgrade(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home"
        proj2 = root / "proj-2agent"
        proj3 = root / "proj-3agent"
        proj2.mkdir()
        proj3.mkdir()
        paths = _bind_traodoi_home(self, home)

        # Project 1: pure 2-agent (Claude+Codex) with Discussion N + CHỐT N + launch.
        bridge_mod.touch_app(paths, proj2, "", pid=os.getpid())
        bridge_mod.bind_session(paths, "claude", proj2, "c2")
        bridge_mod.bind_session(paths, "codex", proj2, "x2")
        traodoi.cmd_new(_new_thread_args("w2", proj2, participants=["claude", "codex"]))
        bridge_mod.touch_app(paths, proj2, "w2", pid=os.getpid())
        owner = owner_mod.OwnerActions(traodoi)
        r2d = owner.prepare(proj2, "w2", "discussion", body="2-agent N", audit_level=2, participants=("claude", "codex"))
        owner.execute(r2d, confirmation=r2d["confirmation"])
        r2c = owner.prepare(proj2, "w2", "decision", body="2-agent CHOT", plan=owner_mod.PLANS[0], assignee="Codex",
                            audit_level=2, participants=("claude", "codex"))
        owner.execute(r2c, confirmation=r2c["confirmation"])

        # Project 2: 3-agent (All 3) with Antigravity binding + Discussion N + CHỐT N + launches_v2.
        bridge_mod.touch_app(paths, proj3, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths, a, proj3, f"{a}3")
        traodoi.cmd_new(_new_thread_args("w3", proj3, participants=list(agents_mod.AI_AGENTS)))
        bridge_mod.touch_app(paths, proj3, "w3", pid=os.getpid())
        r3d = owner.prepare(proj3, "w3", "discussion", body="3-agent N", audit_level=2, participants=agents_mod.AI_AGENTS)
        owner.execute(r3d, confirmation=r3d["confirmation"])
        r3c = owner.prepare(proj3, "w3", "decision", body="3-agent CHOT", plan=owner_mod.PLANS[0], assignee="Codex",
                            audit_level=2, participants=agents_mod.AI_AGENTS)
        owner.execute(r3c, confirmation=r3c["confirmation"])
        agy_mod.touch_sidecar(paths, project=proj3, agentapi_ready=True)
        r3l = owner.prepare(
            proj3, None, "new", body="3-agent launch",
            launch_mode="antigravity", participants=agents_mod.AI_AGENTS,
        )
        launch_disp_mod.DesktopLaunchWorkflow(traodoi).start(r3l, confirmation=r3l["confirmation"])

        # Also test ordinary 3-agent CHỐT (level 1) on a separate project proj3s.
        proj3s = root / "proj-3agent-simple"
        proj3s.mkdir()
        bridge_mod.touch_app(paths, proj3s, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths, a, proj3s, f"{a}3s")
        traodoi.cmd_new(_new_thread_args("w3s", proj3s, participants=list(agents_mod.AI_AGENTS)))
        bridge_mod.touch_app(paths, proj3s, "w3s", pid=os.getpid())
        r3s = owner.prepare(proj3s, "w3s", "decision", body="3-agent CHOT L1", plan=owner_mod.PLANS[0],
                            assignee="Codex", audit_level=1, participants=agents_mod.AI_AGENTS)
        owner.execute(r3s, confirmation=r3s["confirmation"])

        # Inspect raw on-disk schemas: NO antigravity keys leaked into bindings.json or apps/*.json!
        raw_bindings = json.loads(paths.bindings_file.read_text(encoding="utf-8"))
        for sessions in raw_bindings["projects"].values():
            self.assertEqual({"claude_session", "codex_session"}, set(sessions))
        for proj in (proj2, proj3, proj3s):
            raw_app = json.loads(paths.app_file(proj).read_text(encoding="utf-8"))
            self.assertNotIn("antigravity_session", raw_app)
            self.assertNotIn("antigravity_binding_revision", raw_app)

        # Run real legacy readers in clean isolated subprocesses (-I -B).
        probe_script = root / "legacy_probe.py"
        probe_script.write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import traodoi_bridge as b, traodoi_audit as a, traodoi_review as r, traodoi_launch as l\n"
            "home, p2, p3 = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])\n"
            "paths = b.RuntimePaths(home)\n"
            "ev2 = [json.loads(x) for x in (home/'threads'/'w2.jsonl').read_text(encoding='utf-8').splitlines() if x.strip()]\n"
            "ev3 = [json.loads(x) for x in (home/'threads'/'w3.jsonl').read_text(encoding='utf-8').splitlines() if x.strip()]\n"
            "ev3s = [json.loads(x) for x in (home/'threads'/'w3s.jsonl').read_text(encoding='utf-8').splitlines() if x.strip()]\n"
            "it3 = r.iterative_state(ev3)\n"
            "it3s = r.iterative_state(ev3s)\n"
            "out = {\n"
            "  'bindings_ok': isinstance(b._read_bindings(paths), dict),\n"
            "  'app2_ok': b._read_app(paths, p2).get('claude_session') == 'c2',\n"
            "  'app3_ok': b._read_app(paths, p3).get('claude_session') == 'claude3',\n"
            "  'launch3_legacy_empty': not l.LaunchManager(paths)._read(p3),\n"
            "  'w2_disc': a.audit_state(ev2, 'discussion') is not None,\n"
            "  'w2_rev': a.audit_state(ev2, 'review') is not None,\n"
            "  'w2_iter': r.iterative_state(ev2) is not None,\n"
            "  'w3_disc_refused': a.audit_state(ev3, 'discussion') is None,\n"
            "  'w3_rev_refused': a.audit_state(ev3, 'review') is None,\n"
            "  'w3_iter_refused_locally': (it3 is None or (it3.get('phase') == 'needs_user' and not it3.get('assignees') and not it3.get('reviewers') and bool(it3.get('audit_error')))),\n"
            "  'w3_level1_iter_none': it3s is None,\n"
            "}\n"
            "print(json.dumps(out))\n",
            encoding="utf-8",
        )
        extracted_any = False
        for label, sha in LEGACY_SHAS:
            dest = root / f"legacy-{label}"
            if not self._extract_legacy(sha, dest):
                continue
            extracted_any = True
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", "-I", "-B", str(probe_script),
                 str(dest), str(home), str(proj2), str(proj3)],
                capture_output=True, text=True, encoding="utf-8", timeout=20,
            )
            self.assertEqual(0, proc.returncode, f"{label} failed: {proc.stderr}")
            data = json.loads(proc.stdout)
            for key, ok in data.items():
                self.assertTrue(ok, f"Legacy reader {label} failed check {key}: {data}")
        if not extracted_any:
            self.skipTest("Git archive of pinned legacy commits not available in standalone copy")

    def test_r3_legacy_join_refuses_antigravity_groups_and_keeps_2agent_and_410_cursors(self):
        """R3 + R1 real-upgrade: real f215/2d traodoi.py join & thread upgrade checks across all 7 scenarios."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        extracted = []
        for label, sha in LEGACY_SHAS:
            dest = root / f"legacy-{label}"
            if self._extract_legacy(sha, dest):
                extracted.append((label, dest))
        if not extracted:
            self.skipTest("Git archive of pinned legacy commits not available in standalone copy")

        # Part A (R3): Produce all 7 scenarios via 4.1.0 OwnerActions and run real f215/2d join.
        cases = [
            ("cc_discN", ("claude", "codex"), "discussion", "N", None),
            ("ca_disc", ("claude", "antigravity"), "discussion", 1, None),
            ("xa_discN", ("codex", "antigravity"), "discussion", "N", None),
            ("all_disc", ("claude", "codex", "antigravity"), "discussion", 1, None),
            ("ca_chot", ("claude", "antigravity"), "decision", 1, "Claude"),
            ("xa_chot", ("codex", "antigravity"), "decision", 1, "Antigravity"),
            ("all_chotN", ("claude", "codex", "antigravity"), "decision", "N", "Codex"),
        ]
        home_r3 = root / "home-r3"
        paths_r3 = _bind_traodoi_home(self, home_r3)
        owner = owner_mod.OwnerActions(traodoi)
        case_projects = {}
        for name, group, action, level, assignee in cases:
            proj = root / f"proj-{name}"
            proj.mkdir()
            case_projects[name] = (proj, group)
            tid = f"t-{name}"
            bridge_mod.touch_app(paths_r3, proj, "", pid=os.getpid())
            for agent in agents_mod.AI_AGENTS:
                bridge_mod.bind_session(paths_r3, agent, proj, f"{agent}-{name}")
            traodoi.cmd_new(_new_thread_args(tid, proj, participants=list(group)))
            bridge_mod.touch_app(paths_r3, proj, tid, pid=os.getpid())
            if action == "discussion":
                req = owner.prepare(proj, tid, "discussion", body=f"Body {name}", audit_level=level, participants=group)
            else:
                req = owner.prepare(
                    proj, tid, "decision", body=f"Body {name}", plan=owner_mod.default_decision_plan(group),
                    assignee=assignee, audit_level=level, participants=group,
                )
            self.assertEqual("saved", owner.execute(req, confirmation=req["confirmation"])["status"])

        forbidden_markers = (
            "TRAODOI_DISCUSSION=",
            "USER_REPLY_DUE=YES",
            "TRAODOI_POST_COMMAND=",
            "TRAODOI_CONSENSUS_COMMAND=",
            "TRAODOI_ACK_COMMAND=",
            "TRAODOI_DECISION=",
            "TRAODOI_TASK=",
            "TRAODOI_AUDIT_STATUS=",
        )
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        for label, legacy_dir in extracted:
            for name, (proj, group) in case_projects.items():
                home_copy = root / f"copy-{label}-{name}"
                shutil.copytree(home_r3, home_copy)
                for agent in ("claude", "codex"):
                    proc = subprocess.run(
                        [
                            sys.executable, "-X", "utf8", "-B",
                            str(legacy_dir / "traodoi.py"),
                            "--home", str(home_copy),
                            "join", "--as", agent, "--project", str(proj), "--session", f"{agent}-{name}",
                        ],
                        capture_output=True, text=True, encoding="utf-8", timeout=20,
                        env=clean_env,
                    )
                    cursor_file = home_copy / "cursors" / f"{agent}.json"
                    cursor_val = json.loads(cursor_file.read_text(encoding="utf-8")).get(f"t-{name}", 0) if cursor_file.is_file() else 0
                    if name == "cc_discN":
                        self.assertEqual(0, proc.returncode, f"{label} {name} {agent} stderr={proc.stderr}")
                        self.assertNotIn("Traceback", proc.stdout + proc.stderr)
                        self.assertIn(f"TRAODOI_DISCUSSION=t-{name}:2", proc.stdout, f"{label} {agent} missed 2-agent disc")
                        self.assertIn("USER_REPLY_DUE=YES", proc.stdout)
                        self.assertIn("TRAODOI_POST_COMMAND=", proc.stdout)
                        self.assertEqual(2, cursor_val)
                    else:
                        # Active Antigravity works carry the version-2 policy guard so frozen
                        # f215/2d runtimes refuse join/compose/owner-ON locally (rc!=0, 0 markers, cursor=0).
                        self.assertNotEqual(0, proc.returncode, f"Legacy {label} unexpectedly succeeded on {name}/{agent}")
                        for marker in forbidden_markers:
                            self.assertNotIn(
                                marker, proc.stdout + proc.stderr,
                                f"Legacy {label} leaked {marker} for {name}/{agent}:\n{proc.stdout[:500]}",
                            )
                        self.assertEqual(0, cursor_val, f"Legacy {label} mutated cursor for {name}/{agent}")

        # Verify 4.1.0 itself still delivers full duties with contiguous indices to included agents
        # and isolates excluded agents without mutating their cursor.
        worktree_traodoi = Path(__file__).resolve().parent / "traodoi.py"
        home_410 = root / "copy-410-ca_disc"
        shutil.copytree(home_r3, home_410)
        proj_ca = case_projects["ca_disc"][0]
        for agent in agents_mod.AI_AGENTS:
            proc = subprocess.run(
                [
                    sys.executable, "-X", "utf8", "-B",
                    str(worktree_traodoi),
                    "--home", str(home_410),
                    "join", "--as", agent, "--project", str(proj_ca), "--session", f"{agent}-ca_disc",
                ],
                capture_output=True, text=True, encoding="utf-8", timeout=20,
                env=clean_env,
            )
            self.assertEqual(0, proc.returncode, proc.stderr)
            cursor_file = home_410 / "cursors" / f"{agent}.json"
            cursor_val = json.loads(cursor_file.read_text(encoding="utf-8")).get("t-ca_disc", 0) if cursor_file.is_file() else 0
            if agent in ("claude", "antigravity"):
                self.assertIn("TRAODOI_DISCUSSION=t-ca_disc:2", proc.stdout)
                self.assertIn("USER_REPLY_DUE=YES", proc.stdout)
                self.assertIn("TRAODOI_POST_COMMAND=", proc.stdout)
                self.assertEqual(2, cursor_val)
            else:
                for marker in forbidden_markers:
                    self.assertNotIn(marker, proc.stdout)
                self.assertEqual(0, cursor_val)

        # Part B (R1 real upgrade): create legacy thread via real f215 & 2d OwnerActions, then bind all 3 in 4.1.0.
        for label, legacy_dir in extracted:
            up_home = root / f"upgrade-{label}"
            up_proj = root / f"upgrade-proj-{label}"
            up_proj.mkdir()
            creator = (
                "import sys; sys.path.insert(0, sys.argv[1])\n"
                "import traodoi, traodoi_owner\n"
                "traodoi._set_bus(sys.argv[2])\n"
                "owner = traodoi_owner.OwnerActions(traodoi)\n"
                "req = owner.prepare(sys.argv[3], None, 'new', body='Real legacy thread', discussion=True)\n"
                "res = owner.execute(req, confirmation=req['confirmation'])\n"
                "assert res.get('status') == 'saved', res\n"
                "print(req['thread'])\n"
            )
            proc_new = subprocess.run(
                [
                    sys.executable, "-X", "utf8", "-B", "-c", creator,
                    str(legacy_dir), str(up_home), str(up_proj),
                ],
                capture_output=True, text=True, encoding="utf-8", timeout=20,
                env=clean_env,
            )
            self.assertEqual(0, proc_new.returncode, proc_new.stderr)
            tid = proc_new.stdout.strip().splitlines()[-1]
            up_paths = _bind_traodoi_home(self, up_home)
            bridge_mod.touch_app(up_paths, up_proj, tid, pid=os.getpid())
            for agent in agents_mod.AI_AGENTS:
                bridge_mod.bind_session(up_paths, agent, up_proj, f"{agent}-up-{label}")
            up_owner = owner_mod.OwnerActions(traodoi)
            req = up_owner.prepare(
                up_proj, tid, "decision", body=f"Upgrade CHOT {label}",
                plan=owner_mod.PLANS[0], assignee="Cả hai",
            )
            self.assertEqual(["claude", "codex"], req["payload"]["participants"])
            self.assertEqual("both", req["payload"]["assignee"])
            self.assertEqual("saved", up_owner.execute(req, confirmation=req["confirmation"])["status"])
            ev_up = traodoi._read_events(tid)
            self.assertEqual("decision", ev_up[-1]["kind"])
            self.assertEqual("iterative_v1", ev_up[-1]["review_policy"])
            self.assertEqual(("claude", "codex"), agents_mod.thread_participants(ev_up))
            self.assertEqual((0, 0, None), bridge_mod.unread_info(up_paths, "antigravity", tid))
            self.assertEqual(0, bridge_mod._unread_upto(up_paths, "antigravity", tid))

    def test_r3b_per_work_participant_lock_and_new_work_group_switch(self):
        """R3b: lock participants per work (both directions, zero append), switch via Việc mới, alternating cursors."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        extracted = []
        for label, sha in LEGACY_SHAS:
            dest = root / f"legacy-{label}"
            if self._extract_legacy(sha, dest):
                extracted.append((label, dest))
        if not extracted:
            self.skipTest("Git archive of pinned legacy commits not available in standalone copy")

        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        worktree_traodoi = Path(__file__).resolve().parent / "traodoi.py"

        # 1. Both directions rejected BEFORE any append across OwnerActions and CLI post/decide.
        for case_name, initial_group, target_group in (
            ("legacy_missing_meta_to_CA", None, ("claude", "antigravity")),
            ("explicit_CX_to_CA", ("claude", "codex"), ("claude", "antigravity")),
            ("CA_to_CX_reverse", ("claude", "antigravity"), ("claude", "codex")),
            ("CA_to_ALL", ("claude", "antigravity"), agents_mod.AI_AGENTS),
        ):
            with self.subTest(case=case_name):
                home = root / f"lock-{case_name}"
                proj = root / f"proj-{case_name}"
                proj.mkdir()
                paths = _bind_traodoi_home(self, home)
                bridge_mod.touch_app(paths, proj, "", pid=os.getpid())
                for a in agents_mod.AI_AGENTS:
                    bridge_mod.bind_session(paths, a, proj, f"{a}-{case_name}")
                tid = f"t-{case_name}"
                traodoi.cmd_new(_new_thread_args(tid, proj, participants=list(initial_group) if initial_group else None))
                bridge_mod.touch_app(paths, proj, tid, pid=os.getpid())
                owner = owner_mod.OwnerActions(traodoi)
                expected_group = initial_group or agents_mod.LEGACY_AI_AGENTS
                before = list(traodoi._read_events(tid))

                for action in ("chat", "discussion", "decision"):
                    kw = dict(body=f"Try change {action}", participants=target_group)
                    if action == "decision":
                        kw.update(plan=owner_mod.PLANS[0], assignee="Claude")
                    with self.assertRaises(ValueError):
                        owner.prepare(proj, tid, action, **kw)
                with self.assertRaises(SystemExit):
                    traodoi.cmd_post(SimpleNamespace(
                        thread=tid, sender="user", text="CLI change", file=None,
                        agree=False, discussion=True, attachments=None, attach=None,
                        participants="+".join(target_group),
                    ))
                with self.assertRaises(SystemExit):
                    traodoi.cmd_decide(SimpleNamespace(
                        thread=tid, by="user", text="CLI decide change", file=None,
                        assignee="claude", review_until_done=True, review_contract=None,
                        attachments=None, attach=None, participants="+".join(target_group),
                    ))
                # Zero new events appended on any rejection.
                self.assertEqual(before, traodoi._read_events(tid))

                # Same-group operations continue working cleanly.
                same_req = owner.prepare(proj, tid, "discussion", body="Same group ok", participants=expected_group)
                self.assertEqual("saved", owner.execute(same_req, confirmation=same_req["confirmation"])["status"])
                self.assertEqual(len(before) + 1, len(traodoi._read_events(tid)))

        # 2. Group switch via existing "Việc mới" closes previous work via meta_update status=closed (legacy-readable).
        #    Both directions: C/X -> Việc mới C/A (Codex gets zero duties on f215/2d/4.1.0)
        #    and C/A -> Việc mới C/X (all 3 readers agree on exact TRAODOI_DECISION index & cursor).
        home_sw = root / "home-switch"
        proj_sw = root / "proj-switch"
        proj_sw.mkdir()
        paths_sw = _bind_traodoi_home(self, home_sw)
        bridge_mod.touch_app(paths_sw, proj_sw, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths_sw, a, proj_sw, f"{a}-sw")
        owner_sw = owner_mod.OwnerActions(traodoi)

        # Start C/X work with legacy discussion + decision for Codex.
        req_cx = owner_sw.prepare(proj_sw, None, "new", body="CX work", discussion=True, participants=("claude", "codex"))
        self.assertEqual("saved", owner_sw.execute(req_cx, confirmation=req_cx["confirmation"])["status"])
        tid_cx = req_cx["thread"]
        bridge_mod.touch_app(paths_sw, proj_sw, tid_cx, pid=os.getpid())
        req_cx_dec = owner_sw.prepare(
            proj_sw, tid_cx, "decision", body="CX CHOT", plan=owner_mod.PLANS[0],
            assignee="Codex", participants=("claude", "codex"),
        )
        self.assertEqual("saved", owner_sw.execute(req_cx_dec, confirmation=req_cx_dec["confirmation"])["status"])

        # Switch to C/A via Việc mới -> closes tid_cx with meta_update status=closed.
        req_ca = owner_sw.prepare(proj_sw, None, "new", body="CA work", discussion=True, participants=("claude", "antigravity"))
        self.assertIn(tid_cx, req_ca["replacing"])
        self.assertEqual("saved", owner_sw.execute(req_ca, confirmation=req_ca["confirmation"])["status"])
        tid_ca = req_ca["thread"]
        bridge_mod.touch_app(paths_sw, proj_sw, tid_ca, pid=os.getpid())
        self.assertEqual("closed", traodoi.fold(traodoi._read_events(tid_cx))["status"])
        for label, src in [*extracted, ("410", worktree_traodoi.parent)]:
            hcopy = root / f"sw-ca-{label}"
            shutil.copytree(home_sw, hcopy)
            bridge_mod.touch_app(bridge_mod.RuntimePaths(hcopy), proj_sw, tid_ca, pid=os.getpid())
            p = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(src / "traodoi.py"),
                 "--home", str(hcopy), "join", "--as", "codex", "--project", str(proj_sw), "--session", "codex-sw"],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
            )
            if label == "410":
                self.assertEqual(0, p.returncode, p.stderr)
            else:
                self.assertNotEqual(0, p.returncode, f"{label} unexpectedly succeeded on active C/A work")
            for marker in ("TRAODOI_DISCUSSION=", "TRAODOI_DECISION=", "USER_REPLY_DUE=YES", "TRAODOI_POST_COMMAND="):
                self.assertNotIn(marker, p.stdout + p.stderr, f"{label} leaked {marker} to excluded Codex after Việc mới C/A")

        # Reverse switch: C/A -> Việc mới C/X + CHỐT for Codex -> ALL 3 readers agree on exact index=2.
        req_cx2 = owner_sw.prepare(proj_sw, None, "new", body="CX2 work", discussion=False, participants=("claude", "codex"))
        self.assertIn(tid_ca, req_cx2["replacing"])
        self.assertEqual("saved", owner_sw.execute(req_cx2, confirmation=req_cx2["confirmation"])["status"])
        tid_cx2 = req_cx2["thread"]
        bridge_mod.touch_app(paths_sw, proj_sw, tid_cx2, pid=os.getpid())
        req_cx2_dec = owner_sw.prepare(
            proj_sw, tid_cx2, "decision", body="CX2 CHOT", plan=owner_mod.PLANS[0],
            assignee="Codex", participants=("claude", "codex"),
        )
        self.assertEqual("saved", owner_sw.execute(req_cx2_dec, confirmation=req_cx2_dec["confirmation"])["status"])
        grants = {}
        for label, src in [*extracted, ("410", worktree_traodoi.parent)]:
            hcopy = root / f"sw-cx2-{label}"
            shutil.copytree(home_sw, hcopy)
            bridge_mod.touch_app(bridge_mod.RuntimePaths(hcopy), proj_sw, tid_cx2, pid=os.getpid())
            p = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(src / "traodoi.py"),
                 "--home", str(hcopy), "join", "--as", "codex", "--project", str(proj_sw), "--session", "codex-sw"],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
            )
            self.assertEqual(0, p.returncode, p.stderr)
            grants[label] = re.findall(r"^TRAODOI_DECISION=(.+)$", p.stdout, re.M)
        self.assertEqual({f"{tid_cx2}:2"}, {tuple(v)[0] for v in grants.values() if v})
        self.assertEqual(3, len(grants))

        # 3. Alternating old/new joins on a C/X work never skip or duplicate owner messages.
        for label, old_dir in extracted:
            home_alt = root / f"alt-{label}"
            proj_alt = root / f"proj-alt-{label}"
            proj_alt.mkdir()
            paths_alt = _bind_traodoi_home(self, home_alt)
            bridge_mod.touch_app(paths_alt, proj_alt, "", pid=os.getpid())
            for a in agents_mod.AI_AGENTS:
                bridge_mod.bind_session(paths_alt, a, proj_alt, f"{a}-alt")
            owner_alt = owner_mod.OwnerActions(traodoi)
            r0 = owner_alt.prepare(proj_alt, None, "new", body="ALT-MSG-1", participants=("claude", "codex"))
            owner_alt.execute(r0, confirmation=r0["confirmation"])
            tid_alt = r0["thread"]
            bridge_mod.touch_app(paths_alt, proj_alt, tid_alt, pid=os.getpid())
            r1 = owner_alt.prepare(proj_alt, tid_alt, "chat", body="ALT-MSG-2", participants=("claude", "codex"))
            owner_alt.execute(r1, confirmation=r1["confirmation"])
            # New reader joins first -> sees ALT-MSG-1, ALT-MSG-2, cursor=2.
            p1 = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(worktree_traodoi),
                 "--home", str(home_alt), "join", "--as", "claude", "--project", str(proj_alt), "--session", "claude-alt"],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
            )
            self.assertEqual(0, p1.returncode, p1.stderr)
            self.assertIn("ALT-MSG-1", p1.stdout)
            self.assertIn("ALT-MSG-2", p1.stdout)
            # Append ALT-MSG-3; old reader uses incremental read -> MUST deliver ONLY ALT-MSG-3 (zero skip, zero repeat).
            r2 = owner_alt.prepare(proj_alt, tid_alt, "chat", body="ALT-MSG-3", participants=("claude", "codex"))
            owner_alt.execute(r2, confirmation=r2["confirmation"])
            bridge_mod.touch_app(paths_alt, proj_alt, tid_alt, pid=os.getpid())
            p2 = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(old_dir / "traodoi.py"),
                 "--home", str(home_alt), "read", "--for", "claude", "--project", str(proj_alt), "--session", "claude-alt"],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
            )
            self.assertEqual(0, p2.returncode, p2.stderr)
            shown_lines = re.findall(r"^\|\s+(ALT-MSG-\d+)$", p2.stdout, re.M)
            self.assertEqual(["ALT-MSG-3"], shown_lines)
            cur = json.loads((home_alt / "cursors" / "claude.json").read_text(encoding="utf-8"))
            self.assertEqual(3, cur.get(tid_alt))

    def test_r3b_legacy_autonomy_compose_and_allow_blocked_on_v2_work(self):
        """R3b autonomy edge: real f215/2d compose under autonomy ON (or allow ON) cannot write into v2 work."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        extracted = []
        for label, sha in LEGACY_SHAS:
            dest = root / f"legacy-{label}"
            if self._extract_legacy(sha, dest):
                extracted.append((label, dest))
        if not extracted:
            self.skipTest("Git archive of pinned legacy commits not available in standalone copy")

        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        worktree_traodoi = Path(__file__).resolve().parent / "traodoi.py"

        for order in ("autonomy_before_v2", "autonomy_after_v2", "allow_with_autonomy_off"):
            with self.subTest(order=order):
                home = root / f"auto-{order}"
                proj = root / f"proj-{order}"
                proj.mkdir()
                paths = _bind_traodoi_home(self, home)
                bridge_mod.touch_app(paths, proj, "", pid=os.getpid())
                for a in agents_mod.AI_AGENTS:
                    bridge_mod.bind_session(paths, a, proj, f"{a}-au")
                if order == "autonomy_before_v2":
                    auto_mod.set_enabled(str(home), str(proj), True)
                owner = owner_mod.OwnerActions(traodoi)
                req = owner.prepare(proj, None, "new", body="V2 work", discussion=True, participants=("claude", "antigravity"))
                self.assertEqual("saved", owner.execute(req, confirmation=req["confirmation"])["status"])
                tid = req["thread"]
                bridge_mod.touch_app(paths, proj, tid, pid=os.getpid())
                if order == "autonomy_after_v2":
                    auto_mod.set_enabled(str(home), str(proj), True)
                elif order == "allow_with_autonomy_off":
                    traodoi.cmd_allow(SimpleNamespace(thread=tid, by="user", on=True))

                # Legacy autonomy/<hash>.json remains schema-valid; legacy compose refuses BOTH included & excluded!
                before_events = list(traodoi._read_events(tid))
                before_threads = set(os.listdir(home / "threads"))
                for label, legacy_dir in extracted:
                    for agent in ("claude", "codex"):
                        p = subprocess.run(
                            [sys.executable, "-X", "utf8", "-B", str(legacy_dir / "traodoi.py"),
                             "--home", str(home), "compose", "--as", agent,
                             "--project", str(proj), "--session", f"{agent}-au"],
                            capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
                        )
                        self.assertNotEqual(0, p.returncode, f"{label}/{agent} compose unexpectedly succeeded on v2 work")
                        self.assertNotIn("TRAODOI_POST_COMMAND=", p.stdout + p.stderr)
                self.assertEqual(before_events, traodoi._read_events(tid))
                self.assertEqual(before_threads, set(os.listdir(home / "threads")))
                self.assertEqual(tid, bridge_mod._read_app(paths, proj).get("channel"))

                # 4.1.0 compose rejects excluded codex (even diagnostic!), while allowing included claude under autonomy ON.
                if order != "allow_with_autonomy_off":
                    p_ex_prim = subprocess.run(
                        [sys.executable, "-X", "utf8", "-B", str(worktree_traodoi),
                         "--home", str(home), "compose", "--as", "codex",
                         "--project", str(proj), "--session", "codex-au"],
                        capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
                    )
                    self.assertNotEqual(0, p_ex_prim.returncode)
                    p_ex_diag = subprocess.run(
                        [sys.executable, "-X", "utf8", "-B", str(worktree_traodoi),
                         "--home", str(home), "compose", "--as", "codex",
                         "--project", str(proj), "--session", "codex-diagnostic-extra"],
                        capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
                    )
                    self.assertNotEqual(0, p_ex_diag.returncode)

                    # Verify 4.1.0 still sees autonomy ON for the v2 work.
                    pol_410 = auto_mod.read_policy(str(home), str(proj))
                    self.assertTrue(pol_410["enabled"])
                    self.assertFalse(pol_410["blocked"])

                    # Switching back to 2-agent C/X via Việc mới restores legacy autonomy/<hash>.json cleanly.
                    req_back = owner.prepare(proj, None, "new", body="Back to CX", participants=("claude", "codex"))
                    self.assertEqual("saved", owner.execute(req_back, confirmation=req_back["confirmation"])["status"])
                    legacy_pol_file = auto_mod._policy_path(str(home), bridge_mod.canonical_project(proj))
                    legacy_pol = json.loads(legacy_pol_file.read_text(encoding="utf-8"))
                    self.assertTrue(legacy_pol["enabled"])
                    self.assertFalse(legacy_pol["blocked"])
                    self.assertFalse(auto_mod._policy_v2_path(str(home), bridge_mod.canonical_project(proj)).exists())

    def test_r5_legacy_policy_cross_writer_cannot_defeat_fence_or_lose_off_stop(self):
        """R5: version-2 active-AGY guard blocks old owner ON/compose/join/resume across ON/OFF/STOP; restores v1 on close/CX."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        extracted = []
        for label, sha in LEGACY_SHAS:
            dest = root / f"legacy-{label}"
            if self._extract_legacy(sha, dest):
                extracted.append((label, dest))
        if not extracted:
            self.skipTest("Git archive of pinned legacy commits not available in standalone copy")

        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        home = root / "home-r5"
        proj_ca = root / "proj-ca"
        proj_cx = root / "proj-cx"
        proj_ca.mkdir()
        proj_cx.mkdir()
        paths = _bind_traodoi_home(self, home)
        owner = owner_mod.OwnerActions(traodoi)
        for p in (proj_ca, proj_cx):
            bridge_mod.touch_app(paths, p, "", pid=os.getpid())
            for a in agents_mod.AI_AGENTS:
                bridge_mod.bind_session(paths, a, p, f"{a}-{p.name}")

        r_ca = owner.prepare(proj_ca, None, "new", body="CA work", participants=("claude", "antigravity"))
        self.assertEqual("saved", owner.execute(r_ca, confirmation=r_ca["confirmation"])["status"])
        tid_ca = r_ca["thread"]
        r_cx = owner.prepare(proj_cx, None, "new", body="CX control", participants=("claude", "codex"))
        self.assertEqual("saved", owner.execute(r_cx, confirmation=r_cx["confirmation"])["status"])
        tid_cx = r_cx["thread"]
        bridge_mod.touch_app(paths, proj_ca, tid_ca, pid=os.getpid())
        bridge_mod.touch_app(paths, proj_cx, tid_cx, pid=os.getpid())

        canon_ca = bridge_mod.canonical_project(proj_ca)
        guard_path = auto_mod._policy_path(str(home), canon_ca)
        expected_guard = {"version": 2, "guard": "antigravity_active_work", "project": canon_ca}
        # Guard is active from creation even while autonomy is OFF (rev=0)!
        self.assertEqual(expected_guard, json.loads(guard_path.read_text(encoding="utf-8")))
        self.assertFalse(auto_mod.read_policy(str(home), str(proj_ca))["enabled"])

        def assert_legacy_refused(legacy_dir: Path, label: str, phase: str):
            before_thread = Path(traodoi._thread_path(tid_ca)).read_bytes()
            before_guard = guard_path.read_bytes()
            for expr in (
                "set_enabled(sys.argv[2], sys.argv[3], True)",
                "resume_policy(sys.argv[2], sys.argv[3])",
            ):
                code = f"import sys; sys.path.insert(0, sys.argv[1]); import traodoi_autonomy as a; a.{expr}"
                p = subprocess.run(
                    [sys.executable, "-X", "utf8", "-B", "-c", code, str(legacy_dir), str(home), str(proj_ca)],
                    capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
                )
                self.assertNotEqual(0, p.returncode, f"{label}/{phase}/{expr} unexpectedly succeeded")
                self.assertIn("AutonomyPolicyError", p.stderr)
            p_cli_on = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(legacy_dir / "traodoi.py"),
                 "--home", str(home), "autonomy", "--project", str(proj_ca), "--by", "user", "--on"],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
            )
            self.assertNotEqual(0, p_cli_on.returncode, f"{label}/{phase}/cli autonomy --on succeeded")
            for agent in ("claude", "codex"):
                for subcmd in ("compose", "join"):
                    p = subprocess.run(
                        [sys.executable, "-X", "utf8", "-B", str(legacy_dir / "traodoi.py"),
                         "--home", str(home), subcmd, "--as", agent,
                         "--project", str(proj_ca), "--session", f"{agent}-{proj_ca.name}"],
                        capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
                    )
                    self.assertNotEqual(0, p.returncode, f"{label}/{phase}/{subcmd}/{agent} succeeded")
                    self.assertNotIn("TRAODOI_POST_COMMAND=", p.stdout + p.stderr)
                    self.assertNotIn("DEBATE_REPLY_ALLOWED=YES", p.stdout + p.stderr)
            self.assertEqual(before_thread, Path(traodoi._thread_path(tid_ca)).read_bytes())
            self.assertEqual(before_guard, guard_path.read_bytes())

        # 1. Blocked while autonomy is initial OFF (rev=0).
        for label, legacy_dir in extracted:
            assert_legacy_refused(legacy_dir, label, "initial_off")

        # 2. Turn ON in 4.1.0 for both projects -> guard remains version=2 on P, version=1 on Q.
        for p, tid in ((proj_ca, tid_ca), (proj_cx, tid_cx)):
            req = owner.prepare(p, tid, "autonomy", on=True)
            self.assertEqual("saved", owner.execute(req, confirmation=req["confirmation"])["status"])
        self.assertEqual(expected_guard, json.loads(guard_path.read_text(encoding="utf-8")))
        self.assertTrue(auto_mod.read_policy(str(home), str(proj_ca))["enabled"])
        for label, legacy_dir in extracted:
            assert_legacy_refused(legacy_dir, label, "after_410_on")

        # 3. Turn OFF in 4.1.0 -> guard MUST stay active while AGY work is open (blocks old owner ON!).
        req_off = owner.prepare(proj_ca, tid_ca, "autonomy", on=False)
        self.assertEqual("saved", owner.execute(req_off, confirmation=req_off["confirmation"])["status"])
        self.assertEqual(expected_guard, json.loads(guard_path.read_text(encoding="utf-8")))
        self.assertFalse(auto_mod.read_policy(str(home), str(proj_ca))["enabled"])
        for label, legacy_dir in extracted:
            assert_legacy_refused(legacy_dir, label, "after_410_off")

        # 4. Turn ON then STOP in 4.1.0 -> guard MUST stay active while AGY work is open.
        req_on2 = owner.prepare(proj_ca, tid_ca, "autonomy", on=True)
        self.assertEqual("saved", owner.execute(req_on2, confirmation=req_on2["confirmation"])["status"])
        pol_stop = auto_mod.stop_policy(str(home), str(proj_ca))
        self.assertTrue(pol_stop["blocked"])
        self.assertEqual(expected_guard, json.loads(guard_path.read_text(encoding="utf-8")))
        for label, legacy_dir in extracted:
            assert_legacy_refused(legacy_dir, label, "after_410_stop")

        # 5. Turn OFF then close in 4.1.0 -> restores valid v1 policy with enabled=False (NO stale ON resurrection!).
        req_off2 = owner.prepare(proj_ca, tid_ca, "autonomy", on=False)
        self.assertEqual("saved", owner.execute(req_off2, confirmation=req_off2["confirmation"])["status"])
        rev_before_close = auto_mod.read_policy(str(home), str(proj_ca))["revision"]
        req_close = owner.prepare(proj_ca, tid_ca, "close")
        self.assertEqual("saved", owner.execute(req_close, confirmation=req_close["confirmation"])["status"])
        restored = json.loads(guard_path.read_text(encoding="utf-8"))
        self.assertEqual(1, restored["version"])
        self.assertFalse(restored["enabled"])
        self.assertFalse(restored["blocked"])
        self.assertGreaterEqual(restored["revision"], rev_before_close)
        self.assertFalse(auto_mod._policy_v2_path(str(home), canon_ca).exists())

        # 6. Reopen C/A -> guard re-installed; turn ON then switch via Việc mới C/X -> restores valid v1 ON.
        req_reopen = owner.prepare(proj_ca, tid_ca, "reopen")
        self.assertEqual("saved", owner.execute(req_reopen, confirmation=req_reopen["confirmation"])["status"])
        self.assertEqual(expected_guard, json.loads(guard_path.read_text(encoding="utf-8")))
        req_on3 = owner.prepare(proj_ca, tid_ca, "autonomy", on=True)
        self.assertEqual("saved", owner.execute(req_on3, confirmation=req_on3["confirmation"])["status"])
        req_cx_new = owner.prepare(proj_ca, None, "new", body="Switch back to CX", participants=("claude", "codex"))
        self.assertEqual("saved", owner.execute(req_cx_new, confirmation=req_cx_new["confirmation"])["status"])
        restored_on = json.loads(guard_path.read_text(encoding="utf-8"))
        self.assertEqual(1, restored_on["version"])
        self.assertTrue(restored_on["enabled"])
        self.assertFalse(restored_on["blocked"])
        self.assertFalse(auto_mod._policy_v2_path(str(home), canon_ca).exists())

        # 7. Unrelated C/X project Q in the same home stays v1 ON and accepts real legacy compose & join.
        self.assertTrue(auto_mod.read_policy(str(home), str(proj_cx))["enabled"])
        p_cx = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(extracted[-1][1] / "traodoi.py"),
             "--home", str(home), "compose", "--as", "codex",
             "--project", str(proj_cx), "--session", "codex-diag-cx"],
            capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
        )
        self.assertEqual(0, p_cx.returncode, p_cx.stderr)
        self.assertIn("TRAODOI_POST_COMMAND=", p_cx.stdout)

    def test_p2_foreign_corrupt_history_isolation_and_own_v2_fail_closed(self):
        """P2: corrupt UTF-8 in foreign project history never breaks target; own invalid v2 state fails closed."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home-p2"
        p_target = root / "target"
        p_foreign = root / "foreign"
        p_target_v2 = root / "target-v2"
        for p in (p_target, p_foreign, p_target_v2):
            p.mkdir()
        paths = _bind_traodoi_home(self, home)
        for p, tid, grp in (
            (p_target, "t-target", ["claude", "codex"]),
            (p_foreign, "t-foreign", ["claude", "codex"]),
            (p_target_v2, "t-target-v2", ["claude", "antigravity"]),
        ):
            bridge_mod.touch_app(paths, p, "", pid=os.getpid())
            traodoi.cmd_new(_new_thread_args(tid, p, participants=grp))
            bridge_mod.touch_app(paths, p, tid, pid=os.getpid())
        auto_mod.set_enabled(str(home), str(p_target), True)
        auto_mod.set_enabled(str(home), str(p_target_v2), True)
        pol_path = auto_mod._policy_path(str(home), bridge_mod.canonical_project(p_target))
        pol_bytes = pol_path.read_bytes()

        # Corrupt foreign history tail with invalid UTF-8 byte -> target C/X and target v2 still read & update cleanly.
        with Path(traodoi._thread_path("t-foreign")).open("ab") as handle:
            handle.write(b"\n\xff\n")
        self.assertTrue(auto_mod.read_policy(str(home), str(p_target))["enabled"])
        self.assertEqual(pol_bytes, pol_path.read_bytes())
        self.assertTrue(auto_mod.read_policy(str(home), str(p_target_v2))["enabled"])
        self.assertTrue(auto_mod.stop_policy(str(home), str(p_target))["blocked"])
        self.assertFalse(auto_mod.resume_policy(str(home), str(p_target))["blocked"])

        # Corrupt foreign history line 1 -> both targets still unaffected.
        Path(traodoi._thread_path("t-foreign")).write_bytes(b"\xff\xfeinvalid\n")
        self.assertTrue(auto_mod.read_policy(str(home), str(p_target))["enabled"])
        self.assertTrue(auto_mod.read_policy(str(home), str(p_target_v2))["enabled"])

        # Corrupt target_v2's OWN history -> MUST fail closed (AutonomyPolicyError), never assume no active v2 work.
        with Path(traodoi._thread_path("t-target-v2")).open("ab") as handle:
            handle.write(b"\n\xff\n")
        with self.assertRaises(auto_mod.AutonomyPolicyError):
            auto_mod.read_policy(str(home), str(p_target_v2))

        # Corrupt target_v2's OWN autonomy_v2 JSON -> MUST fail closed (AutonomyPolicyError).
        auto_mod._policy_v2_path(str(home), bridge_mod.canonical_project(p_target_v2)).write_bytes(b"{corrupt\xff")
        with self.assertRaises(auto_mod.AutonomyPolicyError):
            auto_mod.read_policy(str(home), str(p_target_v2))
        # Target C/X project remains completely unaffected throughout.
        self.assertTrue(auto_mod.read_policy(str(home), str(p_target))["enabled"])

    def test_r6_policy_lookup_skips_unrelated_histories_and_preserves_lifecycle(self):
        """R6: read_policy avoids scanning/parsing unrelated histories while keeping STOP/rev/new/close/reopen."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home-r6"
        proj_cx = root / "proj-cx-r6"
        proj_ca = root / "proj-ca-r6"
        proj_foreign = root / "proj-foreign-r6"
        for p in (proj_cx, proj_ca, proj_foreign):
            p.mkdir()
        paths = _bind_traodoi_home(self, home)
        owner = owner_mod.OwnerActions(traodoi)
        for p in (proj_cx, proj_ca):
            bridge_mod.touch_app(paths, p, "", pid=os.getpid())
            for a in agents_mod.AI_AGENTS:
                bridge_mod.bind_session(paths, a, p, f"{a}-{p.name}")

        # Populate 30 multi-line unrelated 2-agent histories (30 * 50 = 1,500 unrelated message lines).
        threads_dir = home / "threads"
        threads_dir.mkdir(parents=True, exist_ok=True)
        canon_foreign = bridge_mod.canonical_project(proj_foreign)
        msg_payload = json.dumps({
            "kind": "message", "from": "claude", "at": "2026-11-23T00:00:00+07:00",
            "text": "x" * 2048,
        }) + "\n"
        for idx in range(30):
            tpath = threads_dir / f"foreign-big-{idx:02d}.jsonl"
            meta_line = json.dumps({
                "kind": "meta", "id": f"foreign-big-{idx:02d}", "title": "Foreign",
                "project": canon_foreign, "opener": "user",
                "created_at": "2026-11-23T00:00:00+07:00", "decider": "user",
                "context": {}, "debate_allowed": False,
            }) + "\n"
            tpath.write_text(meta_line + (msg_payload * 50), encoding="utf-8")

        r_cx = owner.prepare(proj_cx, None, "new", body="CX work", participants=("claude", "codex"))
        self.assertEqual("saved", owner.execute(r_cx, confirmation=r_cx["confirmation"])["status"])
        tid_cx = r_cx["thread"]
        r_ca = owner.prepare(proj_ca, None, "new", body="CA work", participants=("claude", "antigravity"))
        self.assertEqual("saved", owner.execute(r_ca, confirmation=r_ca["confirmation"])["status"])
        tid_ca = r_ca["thread"]
        bridge_mod.touch_app(paths, proj_cx, tid_cx, pid=os.getpid())
        bridge_mod.touch_app(paths, proj_ca, tid_ca, pid=os.getpid())
        for p, tid in ((proj_cx, tid_cx), (proj_ca, tid_ca)):
            req_on = owner.prepare(p, tid, "autonomy", on=True)
            self.assertEqual("saved", owner.execute(req_on, confirmation=req_on["confirmation"])["status"])

        inspected = []
        json_loads_calls = 0
        orig_inspect = auto_mod._inspect_thread_for_project
        orig_loads = auto_mod.json.loads

        def spy_inspect(path, project, *, is_active_channel):
            inspected.append((path.name, is_active_channel))
            return orig_inspect(path, project, is_active_channel=is_active_channel)

        def spy_loads(*a, **kw):
            nonlocal json_loads_calls
            json_loads_calls += 1
            return orig_loads(*a, **kw)

        with unittest.mock.patch.object(auto_mod, "_inspect_thread_for_project", side_effect=spy_inspect), \
             unittest.mock.patch.object(auto_mod.json, "loads", side_effect=spy_loads):
            # 1. 2-agent C/X read_policy touches ZERO thread files.
            pol_cx = auto_mod.read_policy(str(home), str(proj_cx))
            self.assertTrue(pol_cx["enabled"])
            self.assertEqual([], inspected)

            # 2. Active Antigravity read_policy with bound apps/<hash>.json touches ONLY its active channel.
            inspected.clear()
            json_loads_calls = 0
            pol_ca = auto_mod.read_policy(str(home), str(proj_ca))
            self.assertTrue(pol_ca["enabled"])
            self.assertEqual([(f"{tid_ca}.jsonl", True)], inspected)

            # 3. Fallback (no apps/<hash>.json) reads ONLY line 1 (meta) of each unrelated non-v2 history,
            #    never parsing the 1,500 body lines.
            paths.app_file(proj_ca).unlink()
            inspected.clear()
            json_loads_calls = 0
            pol_ca_fb = auto_mod.read_policy(str(home), str(proj_ca))
            self.assertTrue(pol_ca_fb["enabled"])
            # 30 foreign files + 1 CX + 1 CA => << 1,500 (at most ~40 json.loads total, 1 per unrelated file).
            self.assertLess(json_loads_calls, 60)

        # Restore app binding and verify full STOP / resume / close / reopen / legacy-close lifecycle.
        bridge_mod.touch_app(paths, proj_ca, tid_ca, pid=os.getpid())
        rev_on = auto_mod.read_policy(str(home), str(proj_ca))["revision"]
        pol_stop = auto_mod.stop_policy(str(home), str(proj_ca))
        self.assertTrue(pol_stop["blocked"])
        self.assertGreater(pol_stop["revision"], rev_on)
        pol_resumed = auto_mod.resume_policy(str(home), str(proj_ca))
        self.assertFalse(pol_resumed["blocked"])
        self.assertTrue(pol_resumed["enabled"])
        self.assertGreater(pol_resumed["revision"], pol_stop["revision"])

        # Close via 4.1.0 -> restores legacy ON; reopen C/A -> re-fences legacy enabled=False & restores v2.
        req_close = owner.prepare(proj_ca, tid_ca, "close")
        self.assertEqual("saved", owner.execute(req_close, confirmation=req_close["confirmation"])["status"])
        canon_ca = bridge_mod.canonical_project(proj_ca)
        self.assertFalse(auto_mod._policy_v2_path(str(home), canon_ca).exists())
        self.assertTrue(auto_mod.read_policy(str(home), str(proj_ca))["enabled"])

        req_reopen = owner.prepare(proj_ca, tid_ca, "reopen")
        self.assertEqual("saved", owner.execute(req_reopen, confirmation=req_reopen["confirmation"])["status"])
        self.assertTrue(auto_mod._policy_v2_path(str(home), canon_ca).exists())
        guard_doc = json.loads(auto_mod._policy_path(str(home), canon_ca).read_text(encoding="utf-8"))
        self.assertEqual(2, guard_doc["version"])
        self.assertEqual("antigravity_active_work", guard_doc["guard"])
        self.assertTrue(auto_mod.read_policy(str(home), str(proj_ca))["enabled"])

        # Simulated legacy close (appends meta_update status=closed without sync_policy_for_work):
        # read_policy must fail closed to legacy (enabled=False) instead of serving stale v2 ON.
        traodoi._append(traodoi._thread_path(tid_ca), {
            "kind": "meta_update", "status": "closed", "from": "user", "at": traodoi._now(),
        })
        self.assertFalse(auto_mod.read_policy(str(home), str(proj_ca))["enabled"])

        # Subsequent 4.1.0 Việc mới (2-agent C/X) cleanly reconciles and restores ON.
        req_new_cx = owner.prepare(proj_ca, None, "new", body="Switch to CX", participants=("claude", "codex"))
        self.assertEqual("saved", owner.execute(req_new_cx, confirmation=req_new_cx["confirmation"])["status"])
        self.assertFalse(auto_mod._policy_v2_path(str(home), canon_ca).exists())
        self.assertTrue(auto_mod.read_policy(str(home), str(proj_ca))["enabled"])


class AntigravityPluginInstallRollbackTests(unittest.TestCase):
    """Verify scoped plugin install (project-first, no Stop hook) and surgical rollback."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project-test"
        self.project.mkdir()
        self.home = self.root / "traodoi-home"
        self.config_dir = self.root / "gemini-config"
        self.config_dir.mkdir()
        self.backup_dir = self.root / "backups"
        self.cmd = installer.command_spec(Path(sys.executable), self.home, ROOT / "traodoi.py")

    def test_project_scope_install_and_rollback_leaves_global_config_untouched(self):
        global_cfg = self.config_dir / "config.json"
        original_global = json.dumps({"userSettings": {"theme": "dark"}}, indent=2) + "\n"
        global_cfg.write_text(original_global, encoding="utf-8")

        manifest = installer.install_antigravity_plugin(
            self.cmd, scope="project", project=self.project, backup_dir=self.backup_dir,
        )
        pdir = self.project / ".agents" / "plugins" / "traodoi"
        self.assertTrue((pdir / "plugin.json").is_file())
        self.assertTrue((pdir / "hooks.json").is_file())
        self.assertTrue((pdir / "sidecars" / "traodoi-bridge" / "sidecar.json").is_file())
        self.assertTrue((pdir / "rules" / "AGENTS.md").is_file())

        hooks = json.loads((pdir / "hooks.json").read_text(encoding="utf-8"))["traodoi"]
        self.assertEqual({"SessionStart", "PreInvocation", "PreToolUse"}, set(hooks))
        self.assertNotIn("Stop", hooks)

        sidecar = json.loads((pdir / "sidecars" / "traodoi-bridge" / "sidecar.json").read_text(encoding="utf-8"))
        self.assertIn("--project", sidecar["args"])
        self.assertEqual(original_global, global_cfg.read_text(encoding="utf-8"))

        # Rollback removes only the project plugin.
        installer.rollback_antigravity_plugin(manifest["backup_manifest"])
        self.assertFalse(pdir.exists())
        self.assertEqual(original_global, global_cfg.read_text(encoding="utf-8"))

    def test_global_scope_surgical_rollback_preserves_unrelated_and_post_backup_changes(self):
        cfg_file = self.config_dir / "config.json"
        cfg_file.write_text(
            json.dumps({
                "plugins": {"swarm": {"enabled": True}},
                "sidecars": {"swarm/swarm_board": {"projectId": "p-swarm"}},
                "userSettings": {"model": "pro"},
            }, indent=2) + "\n",
            encoding="utf-8",
        )
        manifest = installer.install_antigravity_plugin(
            self.cmd, scope="global", config_dir=self.config_dir,
            backup_dir=self.backup_dir, enable_sidecar=True,
        )
        after_install = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual({"enabled": True}, after_install["plugins"]["traodoi"])
        self.assertEqual({"enabled": True}, after_install["sidecars"]["traodoi/traodoi-bridge"])
        self.assertEqual({"enabled": True}, after_install["plugins"]["swarm"])

        # Simulate POST-BACKUP changes to config.json AND TraoDoi home data!
        after_install["plugins"]["other-new-plugin"] = {"enabled": True}
        after_install["userSettings"]["newOption"] = "keep-me"
        after_install["sidecars"]["other/worker"] = {"projectId": "p-other"}
        cfg_file.write_text(json.dumps(after_install, indent=2) + "\n", encoding="utf-8")
        post_msg = self.home / "threads" / "post-backup-msg.jsonl"
        post_msg.parent.mkdir(parents=True, exist_ok=True)
        post_msg.write_text('{"kind":"message","text":"after backup"}\n', encoding="utf-8")

        # Surgical rollback restores ONLY TraoDoi keys and plugin dir.
        installer.rollback_antigravity_plugin(manifest["backup_manifest"])
        self.assertFalse((self.config_dir / "plugins" / "traodoi").exists())
        after_rb = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertNotIn("traodoi", after_rb["plugins"])
        self.assertNotIn("traodoi/traodoi-bridge", after_rb["sidecars"])
        self.assertEqual({"enabled": True}, after_rb["plugins"]["swarm"])
        self.assertEqual({"enabled": True}, after_rb["plugins"]["other-new-plugin"])
        self.assertEqual("keep-me", after_rb["userSettings"]["newOption"])
        self.assertEqual({"projectId": "p-other"}, after_rb["sidecars"]["other/worker"])
        self.assertTrue(post_msg.is_file())

    def test_rollback_refuses_while_active_antigravity_work_open_and_succeeds_after_close(self):
        """Installer rollback gate blocks rolling back plugin/hooks while an AGY work is open."""
        import traodoi_autonomy as auto_mod
        paths = _bind_traodoi_home(self, self.home)
        bridge_mod.touch_app(paths, self.project, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths, a, self.project, f"{a}-rb")
        owner = owner_mod.OwnerActions(traodoi)
        r_ca = owner.prepare(self.project, None, "new", body="Active AGY work", participants=("claude", "antigravity"))
        self.assertEqual("saved", owner.execute(r_ca, confirmation=r_ca["confirmation"])["status"])
        tid = r_ca["thread"]

        manifest = installer.install_antigravity_plugin(
            self.cmd, scope="project", project=self.project, backup_dir=self.backup_dir,
        )
        pdir = self.project / ".agents" / "plugins" / "traodoi"
        self.assertTrue(pdir.is_dir())
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(manifest["backup_manifest"])
        # Plugin remains untouched when rollback is refused.
        self.assertTrue(pdir.is_dir())

        # Closing the Antigravity work restores policy state and permits clean rollback.
        r_close = owner.prepare(self.project, tid, "close")
        self.assertEqual("saved", owner.execute(r_close, confirmation=r_close["confirmation"])["status"])
        self.assertEqual([], auto_mod.active_antigravity_works(self.home))
        self.assertEqual([], auto_mod.active_policy_guards(self.home))
        installer.rollback_antigravity_plugin(manifest["backup_manifest"])
        self.assertFalse(pdir.exists())

    def test_r5_partial_old_close_recovery_and_guard_before_reopen(self):
        """Item 3: recover cleanly from real old close (appended closed then rc=1) without editing history/cursor."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        extracted = []
        for label, sha in LEGACY_SHAS:
            dest = root / f"legacy-{label}"
            if LegacyReaderOptionACompatTests._extract_legacy(sha, dest):
                extracted.append((label, dest))
        if not extracted:
            self.skipTest("Git archive of pinned legacy commits not available")
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}

        home = root / "home-partial-close"
        proj = root / "proj-pc"
        proj.mkdir()
        paths = _bind_traodoi_home(self, home)
        bridge_mod.touch_app(paths, proj, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths, a, proj, f"{a}-pc")
        owner = owner_mod.OwnerActions(traodoi)
        r_ca = owner.prepare(proj, None, "new", body="CA partial close", participants=("claude", "antigravity"))
        self.assertEqual("saved", owner.execute(r_ca, confirmation=r_ca["confirmation"])["status"])
        tid = r_ca["thread"]
        bridge_mod.touch_app(paths, proj, tid, pid=os.getpid())
        req_on = owner.prepare(proj, tid, "autonomy", on=True)
        self.assertEqual("saved", owner.execute(req_on, confirmation=req_on["confirmation"])["status"])

        # Real old close appends status=closed then fails rc=1 at resume_policy leaving v2 guard on disk.
        old_dir = extracted[0][1]
        p_close = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(old_dir / "traodoi.py"),
             "--home", str(home), "close", tid, "--by", "user"],
            capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
        )
        self.assertNotEqual(0, p_close.returncode)
        self.assertEqual("closed", traodoi.fold(traodoi._read_events(tid))["status"])
        hist_after_old_close = Path(traodoi._thread_path(tid)).read_bytes()
        # 4.1.0 read_policy fails closed to enabled=False while guard remains; guard is detected by active_policy_guards.
        self.assertFalse(auto_mod.read_policy(str(home), str(proj))["enabled"])
        self.assertTrue(auto_mod.active_policy_guards(str(home)))

        # 4.1.0 close heals the leftover guard back to valid v1 without modifying history!
        traodoi.cmd_close(SimpleNamespace(thread=tid, by="user"))
        self.assertEqual(hist_after_old_close, Path(traodoi._thread_path(tid)).read_bytes())
        canon = bridge_mod.canonical_project(proj)
        restored = json.loads(auto_mod._policy_path(str(home), canon).read_text(encoding="utf-8"))
        self.assertEqual(1, restored["version"])
        self.assertTrue(restored["enabled"])
        self.assertEqual([], auto_mod.active_policy_guards(str(home)))

        # Reopening AGY work restores the version-2 guard and blocks old owner ON again.
        r_reopen = owner.prepare(proj, tid, "reopen")
        self.assertEqual("saved", owner.execute(r_reopen, confirmation=r_reopen["confirmation"])["status"])
        self.assertEqual(2, json.loads(auto_mod._policy_path(str(home), canon).read_text(encoding="utf-8"))["version"])
        p_old_on = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(old_dir / "traodoi.py"),
             "--home", str(home), "autonomy", "--project", str(proj), "--by", "user", "--on"],
            capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
        )
        self.assertNotEqual(0, p_old_on.returncode)

    def test_r5_runtime_readiness_blocks_old_hooks_listeners_and_views_without_force_kill(self):
        """Items 4 & 5: verify hook version, listener liveness/malformed, and old view owner gates (isolated contract)."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home-ready"
        proj_p = root / "proj-p"
        proj_q = root / "proj-q"
        proj_p.mkdir(); proj_q.mkdir()
        paths = _bind_traodoi_home(self, home)

        # Fake old (4.0.9) and new (4.1.0) runtime directories (checked by manifest content, NOT dir name).
        rt_old = root / "dir-looks-like-4.1.0" / "TraoDoi" / "app"
        rt_new = root / "dir-looks-like-4.0.9" / "TraoDoi" / "app"
        rt_old.mkdir(parents=True); rt_new.mkdir(parents=True)
        (rt_old / "TraoDoi.exe").write_bytes(b"old")
        (rt_old / "TraoDoi-GUI.exe").write_bytes(b"old-gui")
        (rt_old / "install-manifest.json").write_text(json.dumps({"version": "4.0.9"}), encoding="utf-8")
        (rt_new / "TraoDoi.exe").write_bytes(b"new")
        (rt_new / "TraoDoi-GUI.exe").write_bytes(b"new-gui")
        (rt_new / "install-manifest.json").write_text(json.dumps({"version": "4.1.0"}), encoding="utf-8")
        self.assertEqual((4, 0, 9), auto_mod.runtime_version_for_path(rt_old / "TraoDoi.exe"))
        self.assertEqual((4, 1, 0), auto_mod.runtime_version_for_path(rt_new / "TraoDoi.exe"))

        # 1. Claude hook pointing to 4.0.9 for THIS home blocks; 4.1.0 passes.
        settings = root / "settings.json"
        old_cmd = installer.command_spec(rt_old / "TraoDoi.exe", home)
        new_cmd = installer.command_spec(rt_new / "TraoDoi.exe", home)
        settings.write_bytes(installer.merge_claude_command(None, old_cmd))
        b_hook = auto_mod.check_antigravity_runtime_ready(home, proj_p, claude_settings=settings)
        self.assertTrue(any(b["kind"] == "old_claude_hook" for b in b_hook), b_hook)
        settings.write_bytes(installer.merge_claude_command(settings.read_bytes(), new_cmd))
        self.assertEqual([], auto_mod.check_antigravity_runtime_ready(home, proj_p, claude_settings=settings))
        # Missing a required hook event (e.g. Stop deleted) and JSON null settings must block explicitly checked settings.
        partial_cfg = json.loads(settings.read_text(encoding="utf-8"))
        partial_cfg["hooks"].pop("Stop", None)
        settings.write_text(json.dumps(partial_cfg), encoding="utf-8")
        b_missing = auto_mod.check_antigravity_runtime_ready(home, proj_p, claude_settings=settings)
        self.assertTrue(any(b["kind"] == "missing_claude_hook" and b["event"] == "Stop" for b in b_missing), b_missing)
        settings.write_text("null\n", encoding="utf-8")
        b_null = auto_mod.check_antigravity_runtime_ready(home, proj_p, claude_settings=settings)
        self.assertEqual(["claude_settings_unreadable"], [b["kind"] for b in b_null])
        settings.write_bytes(installer.merge_claude_command(None, new_cmd))
        self.assertEqual([], auto_mod.check_antigravity_runtime_ready(home, proj_p, claude_settings=settings))

        # 2. Live old Claude listener on P blocks without deleting listener file; malformed & unknown liveness block;
        #    exited old listener and live 4.1.0 listener pass.
        lpath = paths.claude_listener_file(proj_p, "s-claude")
        lpath.parent.mkdir(parents=True, exist_ok=True)
        canon_p = bridge_mod.canonical_project(proj_p)
        old_rec = {"version": 1, "project": canon_p, "session": "s-claude", "channel": "t1",
                   "pid": 42424, "birth": "birth-old", "token": "a" * 32, "phase": "waiting"}
        lpath.write_text(json.dumps(old_rec), encoding="utf-8")
        b_live = auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: pid == 42424,
            process_birth_fn=lambda pid: "birth-old" if pid == 42424 else "",
        )
        self.assertEqual(["old_listener_alive"], [b["kind"] for b in b_live])
        self.assertTrue(lpath.is_file())  # Never deleted or force-killed.
        b_unk = auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: True,
            process_birth_fn=lambda pid: None,
        )
        self.assertEqual(["listener_liveness_unknown"], [b["kind"] for b in b_unk])
        # Exited old listener (birth="" -> confirmed gone) passes.
        self.assertEqual([], auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: False,
            process_birth_fn=lambda pid: "",
        ))
        # Live 4.1.0 listener passes.
        lpath.write_text(json.dumps({**old_rec, "runtime_version": "4.1.0"}), encoding="utf-8")
        self.assertEqual([], auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: pid == 42424,
            process_birth_fn=lambda pid: "birth-old" if pid == 42424 else "",
        ))
        # B1 regression: channelless project writes valid "channel": "" in claude_listeners/*.json.
        empty_ch_rec = {**old_rec, "channel": "", "runtime_version": "4.1.0"}
        lpath.write_text(json.dumps(empty_ch_rec), encoding="utf-8")
        self.assertEqual([], auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: pid == 42424,
            process_birth_fn=lambda pid: "birth-old" if pid == 42424 else "",
        ))
        # B1 regression: channel="" with old (4.0.9) or missing runtime_version MUST still block.
        for bad_rv_rec in ({**empty_ch_rec, "runtime_version": "4.0.9"}, {k: v for k, v in empty_ch_rec.items() if k != "runtime_version"}):
            lpath.write_text(json.dumps(bad_rv_rec), encoding="utf-8")
            b_old_empty = auto_mod.check_antigravity_runtime_ready(
                home, proj_p, claude_settings=settings,
                process_alive_fn=lambda pid: pid == 42424,
                process_birth_fn=lambda pid: "birth-old" if pid == 42424 else "",
            )
            self.assertEqual(["old_listener_alive"], [b["kind"] for b in b_old_empty], bad_rv_rec)
        # B1 regression: missing, null, or non-string channel MUST still be listener_record_malformed.
        for bad_ch_rec in (
            {k: v for k, v in empty_ch_rec.items() if k != "channel"},
            {**empty_ch_rec, "channel": None},
            {**empty_ch_rec, "channel": 123},
        ):
            lpath.write_text(json.dumps(bad_ch_rec), encoding="utf-8")
            b_bad_ch = auto_mod.check_antigravity_runtime_ready(
                home, proj_p, claude_settings=settings,
                process_alive_fn=lambda pid: pid == 42424,
                process_birth_fn=lambda pid: "birth-old" if pid == 42424 else "",
            )
            self.assertEqual(["listener_record_malformed"], [b["kind"] for b in b_bad_ch], bad_ch_rec)
        # B1 regression: PID reuse with channel="" still recognized as exited (no blocker).
        lpath.write_text(json.dumps({k: v for k, v in empty_ch_rec.items() if k != "runtime_version"}), encoding="utf-8")
        self.assertEqual([], auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: pid == 42424,
            process_birth_fn=lambda pid: "birth-recycled" if pid == 42424 else "",
        ))
        # Malformed expected listener record fails closed even via bindings.json alone (after apps/<hash>.json removed).
        bridge_mod.touch_app(paths, proj_p, "t1", pid=os.getpid())
        bridge_mod.bind_session(paths, "claude", proj_p, "s-claude")
        paths.app_file(proj_p).unlink()
        lpath.write_text("{broken", encoding="utf-8")
        b_mal = auto_mod.check_antigravity_runtime_ready(home, proj_p, claude_settings=settings)
        self.assertEqual(["listener_record_malformed"], [b["kind"] for b in b_mal])
        lpath.unlink()

        # 3. Live old GUI window_owner on P blocks P (and OwnerActions.prepare rejects!), while live old GUI on Q does NOT block P.
        bridge_mod.write_project_window_owner(
            paths, proj_q, instance_id="inst-q", pid=55555, executable=str(rt_old / "TraoDoi-GUI.exe"),
        )
        self.assertEqual([], auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: pid in (55555, 66666),
        ))
        bridge_mod.write_project_window_owner(
            paths, proj_p, instance_id="inst-p", pid=66666, executable=str(rt_old / "TraoDoi-GUI.exe"),
        )
        b_view = auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: pid in (55555, 66666),
        )
        self.assertEqual(["old_view_alive"], [b["kind"] for b in b_view])
        with unittest.mock.patch.object(auto_mod, "process_alive", side_effect=lambda pid: pid == 66666):
            with self.assertRaises(auto_mod.AutonomyPolicyError):
                owner_mod.OwnerActions(traodoi).prepare(
                    proj_p, None, "new", body="Should block", participants=("claude", "antigravity"),
                )
        # Source-mode GUI (python.exe running traodoi.py) inspects script version read-only: 4.0.9 blocks, 4.1.0 passes.
        src_old = root / "src-old"
        src_new = root / "src-new"
        src_old.mkdir(); src_new.mkdir()
        (src_old / "traodoi.py").write_text("# old\n", encoding="utf-8")
        (src_old / "traodoi_version.py").write_text('VERSION = "4.0.9"\n', encoding="utf-8")
        (src_new / "traodoi.py").write_text("# new\n", encoding="utf-8")
        (src_new / "traodoi_version.py").write_text('VERSION = "4.1.0"\n', encoding="utf-8")
        bridge_mod.write_project_window_owner(
            paths, proj_p, instance_id="inst-py", pid=77777, executable=sys.executable,
        )
        b_py_old = auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: pid in (55555, 77777),
            process_command_fn=lambda pid: [sys.executable, str(src_old / "traodoi.py"), "--home", str(home), "view"],
        )
        self.assertEqual(["old_view_alive"], [b["kind"] for b in b_py_old])
        self.assertEqual("4.0.9", b_py_old[0]["version"])
        self.assertEqual([], auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: pid in (55555, 77777),
            process_command_fn=lambda pid: [sys.executable, str(src_new / "traodoi.py"), "--home", str(home), "view"],
        ))
        # Once P's old view exits (alive=False), P is ready even while Q's old view remains open!
        self.assertEqual([], auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings,
            process_alive_fn=lambda pid: pid == 55555,
        ))

    def test_h1c_antigravity_permissions_missing_readiness_gate(self):
        """H1-c: read-only antigravity_permissions_missing gate checks BOTH config.json resolvedPermissions AND projects/<managed>.json allow."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home"
        proj_p = root / "proj-h1c-p"
        proj_q = root / "proj-h1c-q"
        home.mkdir()
        proj_p.mkdir()
        proj_q.mkdir()
        paths = _bind_traodoi_home(self, home)
        bridge_mod.touch_app(paths, proj_p, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths, a, proj_p, f"{a}-h1c")

        # Valid 4.1.0 Claude hooks so only Antigravity permission readiness is under test.
        settings = root / "claude-settings.json"
        cmd_410 = installer.command_spec(Path(sys.executable), home, Path(traodoi.__file__))
        settings.write_bytes(installer.merge_claude_command(b"{}\n", cmd_410))

        ready_p = agy_mod.antigravity_ready_permissions(home, proj_p)
        ready_q = agy_mod.antigravity_ready_permissions(home, proj_q)
        cfg = root / "cfg-h1c"
        sid_p, sc_file, pfile = _make_managed_sidecar_config(
            cfg, home, proj_p, "managed-h1c-p",
            sidecar_id="traodoi-bridge",
            access_grants=ready_p["access_grants"],
        )
        cfg_file = cfg / "config.json"

        # 1. Both config.json resolvedPermissions AND projects/<managed>.json allow present -> READY ([]).
        before_bytes = {p: p.read_bytes() for p in (cfg_file, sc_file, pfile)}
        self.assertEqual([], auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg))
        self.assertEqual([], auto_mod.check_antigravity_runtime_ready(
            home, proj_p, claude_settings=settings, antigravity_config_dir=cfg,
        ))
        # Strictly read-only: zero bytes modified.
        for p, raw in before_bytes.items():
            self.assertEqual(raw, p.read_bytes())

        # 2. cmd_agy_readiness reports ready=True AND explicitly documents H1 limitation (c).
        buf_ok = io.StringIO()
        with contextlib.redirect_stdout(buf_ok):
            rc = traodoi.cmd_agy_readiness(SimpleNamespace(
                project=str(proj_p), claude_settings=str(settings), config_dir=str(cfg),
            ))
        self.assertEqual(0, rc)
        readiness_json = json.loads(buf_ok.getvalue())
        self.assertTrue(readiness_json["ready"])
        self.assertTrue(any("phiên chính" in line for line in readiness_json["limitations"]))

        # 3. Missing from projects/<managed>.json permissionGrants.allow (while config.json has them) -> BLOCKED!
        pdata = json.loads(pfile.read_text(encoding="utf-8"))
        pdata["permissionGrants"]["permissionGrants"]["allow"] = [ready_p["access_grants"][0]]  # missing write_file
        pfile.write_text(json.dumps(pdata), encoding="utf-8")
        b_proj = auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg)
        self.assertEqual(["antigravity_permissions_missing"], [b["kind"] for b in b_proj])
        self.assertIn("permissionGrants.allow:write_file_dispatch", b_proj[0]["missing"])
        self.assertTrue(b_proj[0]["guidance"])

        # 4. Q's write_file grant in P's managed project MUST NOT satisfy P!
        pdata["permissionGrants"]["permissionGrants"]["allow"] = [ready_p["access_grants"][0], ready_q["access_grants"][1]]
        pfile.write_text(json.dumps(pdata), encoding="utf-8")
        b_wrong_q = auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg)
        self.assertEqual(["antigravity_permissions_missing"], [b["kind"] for b in b_wrong_q])
        self.assertIn("permissionGrants.allow:write_file_dispatch", b_wrong_q[0]["missing"])

        # 4b. N3-a: on Windows, old drive-less "/Users/..." or backslash "C:\\..." MUST be rejected as missing!
        if os.name == "nt":
            driveless_path = re.sub(r"^[A-Za-z]:", "", ready_p["access_grants"][1][len("write_file("):-1])
            backslash_path = ready_p["access_grants"][1][len("write_file("):-1].replace("/", "\\")
            for bad_write in (f"write_file({driveless_path})", f"write_file({backslash_path})"):
                pdata["permissionGrants"]["permissionGrants"]["allow"] = [ready_p["access_grants"][0], bad_write]
                pfile.write_text(json.dumps(pdata), encoding="utf-8")
                b_bad = auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg)
                self.assertEqual(["antigravity_permissions_missing"], [b["kind"] for b in b_bad])
                self.assertIn("permissionGrants.allow:write_file_dispatch", b_bad[0]["missing"])
            # Lowercase drive-letter variant ("c:/...") matches case-insensitively on Windows.
            lower_write = f"write_file({ready_p['access_grants'][1][len('write_file('):-1].lower()})"
            pdata["permissionGrants"]["permissionGrants"]["allow"] = [ready_p["access_grants"][0], lower_write]
            pfile.write_text(json.dumps(pdata), encoding="utf-8")
            self.assertEqual([], auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg))

        # 5. Restore projects/<managed>.json, remove resolvedPermissions from config.json -> BLOCKED!
        pfile.write_bytes(before_bytes[pfile])
        cdata = json.loads(cfg_file.read_text(encoding="utf-8"))
        cdata["sidecars"][sid_p]["resolvedPermissions"] = {"accessGrants": [], "workspaceUris": []}
        cfg_file.write_text(json.dumps(cdata), encoding="utf-8")
        b_cfg = auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg)
        self.assertEqual(["antigravity_permissions_missing"], [b["kind"] for b in b_cfg])
        self.assertIn("resolvedPermissions.workspaceUris", b_cfg[0]["missing"])
        self.assertIn("resolvedPermissions.accessGrants:command_cwd", b_cfg[0]["missing"])
        self.assertIn("resolvedPermissions.accessGrants:write_file_dispatch", b_cfg[0]["missing"])

        # 6. OwnerActions.prepare for Antigravity group blocks immediately BEFORE creating any launch request,
        #    while 2-agent Claude+Codex work is NOT blocked!
        owner = owner_mod.OwnerActions(traodoi)
        old_cfg_attr = getattr(traodoi, "ANTIGRAVITY_CONFIG_DIR", None)
        traodoi.ANTIGRAVITY_CONFIG_DIR = cfg
        try:
            with self.assertRaises(auto_mod.AutonomyPolicyError) as ctx:
                owner.prepare(
                    proj_p, None, "new", body="Blocked by H1-c",
                    participants=("claude", "antigravity"), launch_mode="antigravity",
                )
            self.assertIn("antigravity_permissions_missing", str(ctx.exception))
            self.assertIn("Hướng dẫn", str(ctx.exception))
            # Claude+Codex still prepares cleanly!
            r_cx = owner.prepare(proj_p, None, "new", body="OK C+X", participants=("claude", "codex"))
            self.assertEqual("new", r_cx["action"])

            # Restore config.json -> Antigravity group prepares cleanly!
            cfg_file.write_bytes(before_bytes[cfg_file])
            r_ca = owner.prepare(
                proj_p, None, "new", body="OK C+A",
                participants=("claude", "antigravity"), launch_mode="antigravity",
            )
            self.assertEqual("new", r_ca["action"])
        finally:
            if old_cfg_attr is None and hasattr(traodoi, "ANTIGRAVITY_CONFIG_DIR"):
                delattr(traodoi, "ANTIGRAVITY_CONFIG_DIR")
            elif old_cfg_attr is not None:
                traodoi.ANTIGRAVITY_CONFIG_DIR = old_cfg_attr

    def test_n4c_readiness_full_loop_checks_seven_regex_grants_and_two_folders_keeping_ready_unchanged(self):
        """N4-c: when full-loop is enabled (explicitly or in sidecar.json), readiness checks all 7 regex grants + drafts write + wake read; READY-only remains unchanged."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home"
        proj_p = root / "TraoDoi-410-N4C"
        home.mkdir()
        proj_p.mkdir()
        _bind_traodoi_home(self, home)

        settings = root / "claude-settings.json"
        cmd_410 = installer.command_spec(Path(sys.executable), home, Path(traodoi.__file__))
        settings.write_bytes(installer.merge_claude_command(b"{}\n", cmd_410))

        ready_p = agy_mod.antigravity_ready_permissions(home, proj_p)
        full_extra = installer.antigravity_full_loop_access_grants(cmd_410, proj_p)
        all_grants = [*ready_p["access_grants"], *full_extra]

        # 1. READY-only sidecar -> default readiness PASSES ([]), while explicit --full-loop blocks listing all 9 full-loop items!
        cfg = root / "cfg-n4c"
        sid, sc_file, pfile = _make_managed_sidecar_config(
            cfg, home, proj_p, "managed-n4c",
            sidecar_id="traodoi-bridge",
            access_grants=ready_p["access_grants"],
        )
        cfg_file = cfg / "config.json"
        self.assertEqual([], auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg))
        b_full_req = auto_mod.check_antigravity_permissions_ready(
            home, proj_p, config_dir=cfg, require_full_loop=True,
        )
        self.assertEqual(["antigravity_permissions_missing"], [b["kind"] for b in b_full_req])
        self.assertTrue(b_full_req[0]["full_loop"])
        for subcmd in installer.ANTIGRAVITY_FULL_LOOP_SUBCOMMANDS:
            self.assertIn(f"resolvedPermissions.accessGrants:command_{subcmd}", b_full_req[0]["missing"])
            self.assertIn(f"permissionGrants.allow:command_{subcmd}", b_full_req[0]["missing"])
        self.assertIn("resolvedPermissions.accessGrants:write_file_drafts", b_full_req[0]["missing"])
        self.assertIn("permissionGrants.allow:read_file_wake", b_full_req[0]["missing"])

        buf_fl = io.StringIO()
        with contextlib.redirect_stdout(buf_fl):
            rc_fl = traodoi.cmd_agy_readiness(SimpleNamespace(
                project=str(proj_p), claude_settings=str(settings), config_dir=str(cfg), full_loop=True,
            ))
        self.assertEqual(1, rc_fl)
        self.assertFalse(json.loads(buf_fl.getvalue())["ready"])

        # 2. Opt sidecar.json into full-loop + sync all 11 grants into config.json & projects/<managed>.json -> READY ([]).
        full_spec = installer.antigravity_sidecar_spec(cmd_410, project=proj_p, include_full_loop_permissions=True)
        sc_file.write_text(json.dumps(full_spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        cdata = json.loads(cfg_file.read_text(encoding="utf-8"))
        cdata["sidecars"][sid]["resolvedPermissions"]["accessGrants"] = list(all_grants)
        cfg_file.write_text(json.dumps(cdata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        pdata = json.loads(pfile.read_text(encoding="utf-8"))
        pdata["permissionGrants"]["permissionGrants"]["allow"] = list(all_grants)
        pfile.write_text(json.dumps(pdata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.assertEqual([], auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg))
        self.assertEqual([], auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg, require_full_loop=True))

        # 3. Auto-enforced when sidecar.json has full-loop enabled: dropping one subcommand, using loose `.*`,
        #    using old literal prefix on Windows, or dropping drafts/wake folder blocks immediately!
        # 3a. Replace `join` regex with loose `.*` or drop `post` -> missing lists exact items.
        broken_grants = [g for g in all_grants if g != full_extra[1]]  # drop `post`
        if os.name == "nt":
            broken_grants = [
                (g.replace(r" [^;&|\r\n]+)", " .*)") if g == full_extra[0] else g)
                for g in broken_grants
            ]
        pdata["permissionGrants"]["permissionGrants"]["allow"] = broken_grants
        pfile.write_text(json.dumps(pdata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        b_broken = auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg)
        self.assertEqual(["antigravity_permissions_missing"], [b["kind"] for b in b_broken])
        self.assertIn("permissionGrants.allow:command_post", b_broken[0]["missing"])
        if os.name == "nt":
            self.assertIn("permissionGrants.allow:command_join", b_broken[0]["missing"])

        # 3b. Drop write_file_drafts & read_file_wake from resolvedPermissions -> missing lists both folders!
        pdata["permissionGrants"]["permissionGrants"]["allow"] = list(all_grants)
        pfile.write_text(json.dumps(pdata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        cdata["sidecars"][sid]["resolvedPermissions"]["accessGrants"] = list(all_grants[:-2])
        cfg_file.write_text(json.dumps(cdata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        b_dirs = auto_mod.check_antigravity_permissions_ready(home, proj_p, config_dir=cfg)
        self.assertEqual(["antigravity_permissions_missing"], [b["kind"] for b in b_dirs])
        self.assertIn("resolvedPermissions.accessGrants:write_file_drafts", b_dirs[0]["missing"])
        self.assertIn("resolvedPermissions.accessGrants:read_file_wake", b_dirs[0]["missing"])
        # Explicit require_full_loop=False still inspects READY set only -> [].
        self.assertEqual([], auto_mod.check_antigravity_permissions_ready(
            home, proj_p, config_dir=cfg, require_full_loop=False,
        ))

    def test_r5_first_setup_preflight_rollback_and_hook_restore_gates(self):
        """Items 6, 7 & 8: first Setup 4.0.9->4.1.0 preflight, rollback to old, and hook restore gates."""
        import traodoi_autonomy as auto_mod
        import traodoi_exe as exe_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        user = root / "user"
        local = root / "local"
        home = root / "home"
        proj = root / "proj-setup"
        cfg_dir = user / ".gemini" / "config"
        for d in (user / ".claude", user / ".codex", local, home, proj, cfg_dir):
            d.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "config.json").write_text(json.dumps({"userSettings": {"theme": "dark"}}) + "\n", encoding="utf-8")

        def make_exe_dir(dest: Path, ver: str):
            dest.mkdir(parents=True, exist_ok=True)
            for name in ("TraoDoi.exe", "TraoDoi-GUI.exe"):
                (dest / name).write_bytes(f"{name}-{ver}".encode("utf-8"))
            manifest = exe_mod.create_runtime_manifest(
                dest, version=ver, build_id=f"build-{ver}", source_sha="a" * 40,
            )
            exe_mod.write_runtime_manifest(dest, manifest)

        app_dir = local / "TraoDoi" / "app"
        payload_410 = root / "payload-410"
        payload_411 = root / "payload-411"
        make_exe_dir(app_dir, "4.0.9")
        make_exe_dir(payload_410, "4.1.0")
        make_exe_dir(payload_411, "4.1.1")

        paths_inst = {
            "source": ROOT, "app": app_dir, "home": home,
            "claude": user / ".claude" / "settings.json",
            "codex": user / ".codex" / "AGENTS.md",
            "shortcut": user / "Desktop" / "TraoDoi.lnk",
            "local": local, "antigravity_config": cfg_dir,
        }
        paths_inst["shortcut"].parent.mkdir(parents=True, exist_ok=True)

        # Create active AGY work + install project plugin -> first Setup 4.0.9->4.1.0 MUST refuse!
        bpaths = _bind_traodoi_home(self, home)
        bridge_mod.touch_app(bpaths, proj, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(bpaths, a, proj, f"{a}-setup")
        owner = owner_mod.OwnerActions(traodoi)
        r_ca = owner.prepare(proj, None, "new", body="TEST AGY", participants=("claude", "antigravity"))
        self.assertEqual("saved", owner.execute(r_ca, confirmation=r_ca["confirmation"])["status"])
        tid = r_ca["thread"]
        bridge_mod.touch_app(bpaths, proj, tid, pid=os.getpid())
        plugin_manifest = installer.install_antigravity_plugin(
            installer.command_spec(payload_410 / "TraoDoi.exe", home),
            scope="project", project=proj, backup_dir=root / "plugin-bak",
        )

        # First Setup 4.0.9 -> 4.1.0 blocked while AGY work & plugin exist.
        with self.assertRaises(installer.InstallError):
            installer.preflight_exe(
                payload_410, paths_inst,
                codex_probe=lambda: "codex.exe", shell_probe=lambda: "powershell.exe",
                destination_probe=lambda d: Path(d).resolve(),
            )

        # Hook restore to 4.0.9 also blocked while AGY work / guard / plugin remain.
        settings = paths_inst["claude"]
        foreign_settings = json.dumps({
            "theme": "keep-foreign",
            "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "other-tool", "args": ["--ok"]}]}]},
        }) + "\n"
        cmd_410 = installer.command_spec(payload_410 / "TraoDoi.exe", home)
        cmd_409 = installer.command_spec(app_dir / "TraoDoi.exe", home)
        settings.write_bytes(installer.merge_claude_command(foreign_settings.encode("utf-8"), cmd_410))
        with self.assertRaises(installer.InstallError):
            installer.restore_claude_hooks(
                settings, cmd_409, home=home, config_dir=cfg_dir, projects=[proj],
            )

        # Close AGY work (restores guard), STILL blocked until Antigravity plugin is rolled back!
        r_close = owner.prepare(proj, tid, "close")
        self.assertEqual("saved", owner.execute(r_close, confirmation=r_close["confirmation"])["status"])
        with self.assertRaises(installer.InstallError):
            installer.preflight_exe(
                payload_410, paths_inst,
                codex_probe=lambda: "codex.exe", shell_probe=lambda: "powershell.exe",
                destination_probe=lambda d: Path(d).resolve(),
            )
        with self.assertRaises(installer.InstallError):
            installer.restore_claude_hooks(
                settings, cmd_409, home=home, config_dir=cfg_dir, projects=[proj],
            )

        # Roll back Antigravity plugin via matching backup manifest -> now both restore_claude_hooks AND preflight_exe PASS!
        installer.rollback_antigravity_plugin(plugin_manifest["backup_manifest"])
        before_restore = settings.read_bytes()
        # Compare-before-write rejects mismatched expected_current.
        with self.assertRaises(installer.InstallError):
            installer.restore_claude_hooks(
                settings, cmd_409, home=home, expected_current=b"{}", config_dir=cfg_dir, projects=[proj],
            )
        res_restore = installer.restore_claude_hooks(
            settings, cmd_409, home=home, expected_current=before_restore, config_dir=cfg_dir, projects=[proj],
        )
        self.assertTrue(res_restore["restored"])
        restored_json = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual("keep-foreign", restored_json["theme"])
        ss_cmds = [h["command"] for g in restored_json["hooks"]["SessionStart"] for h in g["hooks"]]
        self.assertIn("other-tool", ss_cmds)
        self.assertIn(str(app_dir / "TraoDoi.exe"), ss_cmds)

        checks_first = installer.preflight_exe(
            payload_410, paths_inst,
            codex_probe=lambda: "codex.exe", shell_probe=lambda: "powershell.exe",
            destination_probe=lambda d: Path(d).resolve(),
        )
        self.assertEqual("4.1.0", checks_first["manifest"]["version"])

        # Subsequent upgrade 4.1.0 -> 4.1.1 IS allowed while active AGY work & plugin exist ONLY when
        # both installed app AND existing Claude hooks already point to verified >= 4.1.0!
        shutil.rmtree(app_dir)
        make_exe_dir(app_dir, "4.1.0")
        old_other = root / "old-409-separate"
        make_exe_dir(old_other, "4.0.9")
        r_ca2 = owner.prepare(proj, None, "new", body="AGY during 4.1.1 upgrade", participants=("claude", "antigravity"))
        self.assertEqual("saved", owner.execute(r_ca2, confirmation=r_ca2["confirmation"])["status"])
        tid2 = r_ca2["thread"]
        plugin_manifest2 = installer.install_antigravity_plugin(
            installer.command_spec(app_dir / "TraoDoi.exe", home),
            scope="project", project=proj, backup_dir=root / "plugin-bak-2",
        )
        # Existing settings still pointing to separate 4.0.9 runtime -> preflight refuses before touching anything!
        settings.write_bytes(installer.merge_claude_command(
            foreign_settings.encode("utf-8"),
            installer.command_spec(old_other / "TraoDoi.exe", home),
        ))
        with self.assertRaises(installer.InstallError):
            installer.preflight_exe(
                payload_411, paths_inst,
                codex_probe=lambda: "codex.exe", shell_probe=lambda: "powershell.exe",
                destination_probe=lambda d: Path(d).resolve(),
            )
        # Pointing hooks to 4.1.0 app_dir -> upgrade 4.1.0 -> 4.1.1 preflight PASSES!
        settings.write_bytes(installer.merge_claude_command(
            foreign_settings.encode("utf-8"),
            installer.command_spec(app_dir / "TraoDoi.exe", home),
        ))
        checks_next = installer.preflight_exe(
            payload_411, paths_inst,
            codex_probe=lambda: "codex.exe", shell_probe=lambda: "powershell.exe",
            destination_probe=lambda d: Path(d).resolve(),
        )
        self.assertEqual("4.1.1", checks_next["manifest"]["version"])

        # Fresh install (no existing app dir) with active AGY work/plugin must also refuse because rollback removes app.
        shutil.rmtree(app_dir)
        with self.assertRaises(installer.InstallError):
            installer.preflight_exe(
                payload_410, paths_inst,
                codex_probe=lambda: "codex.exe", shell_probe=lambda: "powershell.exe",
                destination_probe=lambda d: Path(d).resolve(),
            )

        # Direct _rollback_exe_install refuses rolling back written["claude"] to 4.0.9 even when promoted=False.
        make_exe_dir(app_dir, "4.1.0")
        raw_old_claude = installer.merge_claude_command(
            foreign_settings.encode("utf-8"),
            installer.command_spec(old_other / "TraoDoi.exe", home),
        )
        written_new_claude = installer.merge_claude_command(
            foreign_settings.encode("utf-8"),
            installer.command_spec(app_dir / "TraoDoi.exe", home),
        )
        settings.write_bytes(written_new_claude)
        snap_410 = installer._runtime_tree_snapshot(app_dir)
        with self.assertRaises(installer.InstallError):
            installer._rollback_exe_install(
                paths_inst,
                original_runtime=snap_410,
                incoming_runtime=snap_410,
                promoted=False,
                raw={"claude": raw_old_claude, "codex": None, "shortcut": None},
                written={"claude": written_new_claude},
                remove_runtime=installer._remove_runtime_dir,
            )
        self.assertEqual(written_new_claude, settings.read_bytes())

        # rollback_antigravity_plugin refuses missing manifest, mismatched home, or missing previous backup without deleting plugin!
        pdir = proj / ".agents" / "plugins" / "traodoi"
        self.assertTrue(pdir.is_dir())
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(root / "no-such-manifest.json", home=home)
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(plugin_manifest2["backup_manifest"], home=root / "other-home")
        bad_manifest = dict(plugin_manifest2, plugin_existed=True, previous_plugin_backup=str(root / "missing-prev"))
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(bad_manifest, home=home, allow_active_antigravity=True)
        self.assertTrue(pdir.is_dir())

        # Close work + remove project plugin; install GLOBAL plugin and verify restore_claude_hooks blocks
        # EVEN WITHOUT passing config_dir explicitly (auto-derived from settings_path)!
        r_close2 = owner.prepare(proj, tid2, "close")
        self.assertEqual("saved", owner.execute(r_close2, confirmation=r_close2["confirmation"])["status"])
        installer.rollback_antigravity_plugin(plugin_manifest2["backup_manifest"], home=home)
        global_manifest = installer.install_antigravity_plugin(
            installer.command_spec(app_dir / "TraoDoi.exe", home),
            scope="global", config_dir=cfg_dir, backup_dir=root / "plugin-bak-global",
        )
        with self.assertRaises(installer.InstallError):
            installer.restore_claude_hooks(
                settings, installer.command_spec(old_other / "TraoDoi.exe", home), home=home,
            )
        installer.rollback_antigravity_plugin(global_manifest["backup_manifest"], home=home)
        res_final = installer.restore_claude_hooks(
            settings, installer.command_spec(old_other / "TraoDoi.exe", home), home=home,
        )
        self.assertTrue(res_final["restored"])

    def test_r5_source_and_mac_installer_downgrade_gates(self):
        """Source installer preflight, macOS uninstall, and macOS bundle preflight/rollback enforce R5 gates."""
        import install_mac as mac_src
        import install_mac_app as mac_app
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home"
        proj = root / "proj-mac"
        local = root / "local"
        user = root / "user"
        for d in (home, proj, local / "TraoDoi" / "app", user / ".claude", user / ".codex", user / "Desktop"):
            d.mkdir(parents=True, exist_ok=True)
        # Put an old 4.0.9 source runtime in local/TraoDoi/app.
        (local / "TraoDoi" / "app" / "install-manifest.json").write_text(
            json.dumps({"version": "4.0.9"}), encoding="utf-8",
        )
        bpaths = _bind_traodoi_home(self, home)
        bridge_mod.touch_app(bpaths, proj, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(bpaths, a, proj, f"{a}-mac")
        owner = owner_mod.OwnerActions(traodoi)
        r_ca = owner.prepare(proj, None, "new", body="AGY mac gate", participants=("claude", "antigravity"))
        self.assertEqual("saved", owner.execute(r_ca, confirmation=r_ca["confirmation"])["status"])
        tid = r_ca["thread"]

        # 1. Windows source installer preflight refuses when existing app is 4.0.9 and AGY work is open.
        win_paths = {
            "source": ROOT, "local": local, "app": local / "TraoDoi" / "app", "home": home,
            "claude": user / ".claude" / "settings.json", "codex": user / ".codex" / "AGENTS.md",
            "shortcut": user / "Desktop" / "TraoDoi.lnk",
        }
        with self.assertRaises(installer.InstallError):
            installer.preflight(
                win_paths, tk_probe=lambda: True, codex_probe=lambda: "codex.exe",
                shell_probe=lambda: "powershell.exe", destination_probe=lambda d: Path(d).resolve(),
            )

        # 2. macOS source installer preflight & uninstall refuse while AGY work is open.
        mac_paths = {
            "source": ROOT, "local": local, "app": local / "TraoDoi" / "app", "home": home,
            "claude": user / ".claude" / "settings.json", "codex": user / ".codex" / "AGENTS.md",
            "launcher": user / "Applications" / "TraoDoi.app", "desktop": user / "Desktop" / "TraoDoi.app",
        }
        with self.assertRaises(installer.InstallError):
            mac_src.preflight(
                mac_paths, python=Path(sys.executable),
                python_probe=lambda _p: "8.6", codex_probe=lambda: "/usr/bin/codex",
                writable_probe=lambda _p: True, arm64_probe=lambda _p: True,
            )
        with self.assertRaises(installer.InstallError):
            mac_src.uninstall(mac_paths, python=Path(sys.executable))

        # 3. macOS app bundle _rollback refuses rolling back to a <4.1.0 previous bundle while AGY work is open.
        prev_bundle = root / "retired" / "previous.app"
        target_bundle = root / "Applications" / "TraoDoi.app"
        failed_bundle = root / "retired" / "failed.app"
        (prev_bundle / "Contents" / "Resources").mkdir(parents=True, exist_ok=True)
        (prev_bundle / "Contents" / "Resources" / "build-info.json").write_text(
            json.dumps({"version": "4.0.10"}), encoding="utf-8",
        )
        (target_bundle / "Contents" / "Resources").mkdir(parents=True, exist_ok=True)
        (target_bundle / "Contents" / "Resources" / "build-info.json").write_text(
            json.dumps({"version": "4.1.0"}), encoding="utf-8",
        )
        app_paths = {
            "source": root / "src.app", "target": target_bundle, "home": home,
            "claude": user / ".claude" / "settings.json", "codex": user / ".codex" / "AGENTS.md",
            "desktop": user / "Desktop" / "TraoDoi.app", "metadata": local / "install-manifest.json",
            "legacy_app": local / "TraoDoi" / "app", "retired": root / "retired",
        }
        orig_tree = mac_app._tree(prev_bundle)
        incoming_tree = mac_app._tree(target_bundle)
        checks = {"raw": {"claude": None, "codex": None, "metadata": None},
                  "desktop": None, "original": orig_tree, "legacy": None}
        tx = {"target": str(target_bundle), "failed": str(failed_bundle), "previous": str(prev_bundle),
              "link_created": False, "promoted": True, "old_moved": True, "incoming": incoming_tree}
        with self.assertRaises(installer.InstallError):
            mac_app._rollback(app_paths, checks, tx, {})
        # Target bundle stayed 4.1.0 (not reverted to 4.0.10).
        self.assertEqual(incoming_tree, mac_app._tree(target_bundle))

        # Close AGY work -> uninstall now succeeds cleanly!
        r_close = owner.prepare(proj, tid, "close")
        self.assertEqual("saved", owner.execute(r_close, confirmation=r_close["confirmation"])["status"])
        mac_src.uninstall(mac_paths, python=Path(sys.executable))

    def test_r5_gate_probe_fail_closed_missing_home_corrupt_header_and_leftover_guard(self):
        """Claude review-6bd84ae gate_probe cases: never skip gate on missing home or treat unreadable files as empty."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home-gate"
        proj = root / "P"
        proj.mkdir()
        paths = _bind_traodoi_home(self, home)
        bridge_mod.touch_app(paths, proj, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths, a, proj, f"{a}-gp")
        owner = owner_mod.OwnerActions(traodoi)
        r_ca = owner.prepare(proj, None, "new", body="C+A gate", participants=("claude", "antigravity"))
        tid = owner.execute(r_ca, confirmation=r_ca["confirmation"])["thread"]
        bridge_mod.touch_app(paths, proj, tid, pid=os.getpid())
        r_on = owner.prepare(proj, tid, "autonomy", on=True)
        owner.execute(r_on, confirmation=r_on["confirmation"])

        cmd = installer.command_spec(Path(sys.executable), home, ROOT / "traodoi.py")
        man = installer.install_antigravity_plugin(cmd, scope="project", project=proj, backup_dir=root / "bk")
        pdir = proj / ".agents" / "plugins" / "traodoi"
        self.assertTrue(pdir.is_dir())

        # Case 1: open AGY work refuses rollback.
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(man["backup_manifest"])
        self.assertTrue(pdir.is_dir())

        # Case 3: pre-6bd manifest without "home" refuses rollback instead of bypassing gate.
        no_home_path = root / "bk" / "no-home-manifest.json"
        m_no_home = json.loads(Path(man["backup_manifest"]).read_text(encoding="utf-8"))
        m_no_home.pop("home", None)
        no_home_path.write_text(json.dumps(m_no_home), encoding="utf-8")
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(no_home_path)
        self.assertTrue(pdir.is_dir())
        # Passing explicit home= still checks the real home and refuses while work is open.
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(no_home_path, home=home)

        # Case 2: legacy partial close (status=closed appended, v2 guard remains) -> active works []
        #         but active_policy_guards non-empty, so BOTH plugin rollback and downgrade gate refuse!
        tpath = Path(traodoi._thread_path(tid))
        orig_bytes = tpath.read_bytes()
        with tpath.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "kind": "meta_update", "at": "2026-11-24T01:30:00+07:00",
                "status": "closed", "reason": "đóng bởi chủ dự án",
            }) + "\n")
        self.assertEqual([], auto_mod.active_antigravity_works(home))
        self.assertTrue(auto_mod.active_policy_guards(home))
        self.assertTrue(auto_mod.has_downgrade_blockers(auto_mod.antigravity_downgrade_blockers(home, projects=[proj])))
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(man["backup_manifest"])
        self.assertTrue(pdir.is_dir())

        # Case 4: undecodable first line in thread file MUST NOT return [] — fails closed as unreadable!
        tpath.write_bytes(b"\xff\xfe" + orig_bytes)
        works_corrupt = auto_mod.active_antigravity_works(home)
        self.assertEqual(1, len(works_corrupt))
        self.assertTrue(works_corrupt[0].get("unreadable"))
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(man["backup_manifest"])
        self.assertTrue(pdir.is_dir())

        # Restore valid closed thread + heal via new close -> guard removed; verify corrupt autonomy file fails closed too!
        tpath.write_bytes(orig_bytes)
        r_close = owner.prepare(proj, tid, "close")
        self.assertEqual("saved", owner.execute(r_close, confirmation=r_close["confirmation"])["status"])
        self.assertEqual([], auto_mod.active_antigravity_works(home))
        self.assertEqual([], auto_mod.active_policy_guards(home))
        bad_pol = home / "autonomy" / "corrupt.json"
        bad_pol.parent.mkdir(parents=True, exist_ok=True)
        bad_pol.write_bytes(b"{broken-policy")
        guards_corrupt = auto_mod.active_policy_guards(home)
        self.assertTrue(any(g["kind"] == "autonomy_unreadable" for g in guards_corrupt), guards_corrupt)
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(man["backup_manifest"])
        bad_pol.unlink()

        # Verify non-AGY thread with corrupt body after line 1 is NOT scanned past line 1 by active_antigravity_works.
        cx_thread = home / "threads" / "cx-untouched-body.jsonl"
        cx_thread.write_bytes(
            (json.dumps({"kind": "meta", "id": "cx-untouched-body", "project": str(proj)}) + "\n").encode("utf-8")
            + b"\xff\xfeNOT-READ-PAST-LINE-1\n"
        )
        self.assertEqual([], auto_mod.active_antigravity_works(home))
        # Clean rollback now succeeds (including with explicit home= on the no-home manifest).
        installer.rollback_antigravity_plugin(no_home_path, home=home)
        self.assertFalse(pdir.exists())

    def test_project_plugin_with_standalone_global_sidecar_install_rollback_and_r5_gate(self):
        """Per-(home, project) standalone global Sidecar: P+Q coexistence, per-project heartbeats, foreign/migration protection, rollback & R5 gate."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home-sa"
        home_2 = root / "home-other"
        proj = root / "TraoDoi-410-TEST-SA"
        proj_q = root / "Other-Project-Q"
        proj_h2 = root / "Project-Home2"
        cfg_dir = root / "user" / ".gemini" / "config"
        settings = root / "user" / ".claude" / "settings.json"
        for d in (home, home_2, proj, proj_q, proj_h2, cfg_dir / "projects", settings.parent):
            d.mkdir(parents=True, exist_ok=True)

        def _folder_uri(folder: Path) -> str:
            u = folder.resolve().as_uri()
            if os.name == "nt" and len(u) >= 10 and u[9] == ":":
                u = u[:8] + u[8].lower() + "%3A" + u[10:]
            return u

        human_id = "e9e45992-0f70-46dc-99a4-09d2e37575b5"
        managed_id = "c66222c6-74cd-44f3-9201-507754bfa782"
        human_q_id = "11111111-2222-3333-4444-555555555555"
        sid_p = installer.standalone_sidecar_id(home, proj)
        sid_q = installer.standalone_sidecar_id(home, proj_q)
        sid_h2 = installer.standalone_sidecar_id(home_2, proj_h2)
        self.assertEqual(3, len({sid_p, sid_q, sid_h2}))
        self.assertTrue(installer.is_owned_standalone_sidecar_id(sid_p))
        self.assertTrue(sid_p.startswith("traodoi-bridge-"))

        human_file = cfg_dir / "projects" / f"{human_id}.json"
        managed_file = cfg_dir / "projects" / f"{managed_id}.json"
        human_q_file = cfg_dir / "projects" / f"{human_q_id}.json"
        human_file.write_text(json.dumps({
            "id": human_id, "name": "TEST",
            "projectResources": {"resources": [{"folderUri": _folder_uri(proj)}]},
        }), encoding="utf-8")
        managed_file.write_text(json.dumps({
            "id": managed_id, "name": sid_p,
            "projectResources": {"resources": [{"folderUri": _folder_uri(proj)}]},
            "sidecar": {"sidecarId": sid_p},
        }), encoding="utf-8")
        human_q_file.write_text(json.dumps({
            "id": human_q_id, "name": "Q",
            "projectResources": {"resources": [{"folderUri": _folder_uri(proj_q)}]},
        }), encoding="utf-8")
        human_before = human_file.read_bytes()
        managed_before = managed_file.read_bytes()

        cfg_file = cfg_dir / "config.json"
        cfg_file.write_text(json.dumps({
            "plugins": {"swarm": {"enabled": True}},
            "sidecars": {"swarm/swarm_board": {"projectId": "621bb4bb-392a-455d-9fc7-d048e9f9206b", "schemaVersion": 1}},
            "userSettings": {"theme": "dark"},
        }, indent=2) + "\n", encoding="utf-8")

        cmd = installer.command_spec(Path(sys.executable), home, ROOT / "traodoi.py")
        cmd_h2 = installer.command_spec(Path(sys.executable), home_2, ROOT / "traodoi.py")
        manifest = installer.install_antigravity_plugin(
            cmd, scope="project", project=proj, config_dir=cfg_dir,
            backup_dir=root / "bk-sa", enable_sidecar=True,
        )
        self.assertEqual(sid_p, manifest["sidecar_id"])

        # 1. Project plugin holds ONLY hooks/rules/plugin.json; NO global plugins/traodoi and NO global plugins["traodoi"] key!
        pdir = proj / ".agents" / "plugins" / "traodoi"
        sdir = cfg_dir / "sidecars" / sid_p
        self.assertTrue((pdir / "plugin.json").is_file())
        self.assertTrue((pdir / "hooks.json").is_file())
        self.assertTrue((pdir / "rules" / "AGENTS.md").is_file())
        self.assertFalse((pdir / "sidecars").exists())
        self.assertFalse((cfg_dir / "plugins" / "traodoi").exists())
        self.assertTrue((sdir / "sidecar.json").is_file())
        sc_spec = json.loads((sdir / "sidecar.json").read_text(encoding="utf-8"))
        self.assertEqual(f"TraoDoi Bridge ({proj.name})", sc_spec["display_name"])
        self.assertIn("--project", sc_spec["args"])
        self.assertIn(bridge_mod.canonical_project(proj), sc_spec["args"])

        after_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual({"swarm": {"enabled": True}}, after_cfg["plugins"])
        self.assertNotIn("traodoi", after_cfg["plugins"])
        self.assertEqual({"enabled": True, "projectId": human_id}, after_cfg["sidecars"][sid_p])
        self.assertNotIn("schemaVersion", after_cfg["sidecars"][sid_p])
        self.assertEqual("621bb4bb-392a-455d-9fc7-d048e9f9206b", after_cfg["sidecars"]["swarm/swarm_board"]["projectId"])
        self.assertEqual({"theme": "dark"}, after_cfg["userSettings"])

        # 2. R5 downgrade detector catches deterministic standalone sidecar dir + config key.
        detected = auto_mod.installed_antigravity_plugins(home, config_dir=cfg_dir, projects=[proj])
        kinds = {(d["scope"], d["kind"], d.get("key") or d.get("id")) for d in detected}
        self.assertIn(("global", "sidecar_dir", sid_p), kinds)
        self.assertIn(("global", "config_sidecar_key", sid_p), kinds)
        self.assertIn(("project", "plugin_dir", None), kinds)

        old_rt = root / "old-409"
        old_rt.mkdir()
        (old_rt / "traodoi.py").write_text("# old\n", encoding="utf-8")
        (old_rt / "traodoi_version.py").write_text('VERSION = "4.0.9"\n', encoding="utf-8")
        settings.write_bytes(installer.merge_claude_command(None, cmd))
        with self.assertRaises(installer.InstallError):
            installer.restore_claude_hooks(
                settings, installer.command_spec(Path(sys.executable), home, old_rt / "traodoi.py"),
                home=home, config_dir=cfg_dir,
            )

        # 3. Simulate platform migrating sidecars[sid_p] to managed_id + schemaVersion AND adding a post-backup foreign key.
        after_cfg["sidecars"][sid_p] = {"enabled": True, "projectId": managed_id, "schemaVersion": 1}
        after_cfg["userSettings"]["postBackupPref"] = True
        after_cfg["sidecars"]["other-foreign"] = {"enabled": True}
        cfg_file.write_text(json.dumps(after_cfg, indent=2) + "\n", encoding="utf-8")

        # 3b. Reinstall for SAME project + SAME home MUST preserve platform-migrated projectId/schemaVersion!
        reinstall_man = installer.install_antigravity_plugin(
            cmd, scope="project", project=proj, config_dir=cfg_dir,
            backup_dir=root / "bk-sa-reinstall", enable_sidecar=True,
        )
        reinstalled_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(
            {"enabled": True, "projectId": managed_id, "schemaVersion": 1},
            reinstalled_cfg["sidecars"][sid_p],
        )
        self.assertEqual({"theme": "dark", "postBackupPref": True}, reinstalled_cfg["userSettings"])
        self.assertTrue(reinstall_man["sidecar_existed"])
        self.assertTrue(Path(reinstall_man["previous_sidecar_backup"]).is_dir())

        # 3c. Per-project coexistence (P + Q in same home, plus home_2 in separate project):
        #     installing Q registers distinct sid_q WITHOUT touching P's sidecar.json or migrated config entry!
        p_sc_before = (sdir / "sidecar.json").read_bytes()
        man_q = installer.install_antigravity_plugin(
            cmd, scope="project", project=proj_q, config_dir=cfg_dir,
            backup_dir=root / "bk-q", enable_sidecar=True,
        )
        self.assertEqual(sid_q, man_q["sidecar_id"])
        self.assertEqual(p_sc_before, (sdir / "sidecar.json").read_bytes())
        sdir_q = cfg_dir / "sidecars" / sid_q
        self.assertTrue((sdir_q / "sidecar.json").is_file())
        q_spec = json.loads((sdir_q / "sidecar.json").read_text(encoding="utf-8"))
        self.assertIn(bridge_mod.canonical_project(proj_q), q_spec["args"])
        both_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual({"enabled": True, "projectId": managed_id, "schemaVersion": 1}, both_cfg["sidecars"][sid_p])
        self.assertEqual({"enabled": True, "projectId": human_q_id}, both_cfg["sidecars"][sid_q])

        # Home isolation: home_2 trying to overwrite P's plugin dir MUST refuse; home_2 on proj_h2 gets its own sid_h2
        # without being reported as a blocker for `home` (and vice versa).
        with self.assertRaises(installer.InstallError):
            installer.install_antigravity_plugin(
                cmd_h2, scope="project", project=proj, config_dir=cfg_dir,
                backup_dir=root / "bk-h2-conflict", enable_sidecar=True,
            )
        man_h2 = installer.install_antigravity_plugin(
            cmd_h2, scope="project", project=proj_h2, config_dir=cfg_dir,
            backup_dir=root / "bk-h2", enable_sidecar=True,
        )
        self.assertEqual(sid_h2, man_h2["sidecar_id"])
        det_home1 = auto_mod.installed_antigravity_plugins(home, config_dir=cfg_dir, projects=[proj, proj_q])
        det_home1_keys = {d.get("key") or d.get("id") for d in det_home1 if d["scope"] == "global"}
        self.assertEqual({sid_p, sid_q}, det_home1_keys)
        det_home2 = auto_mod.installed_antigravity_plugins(home_2, config_dir=cfg_dir, projects=[proj_h2])
        det_home2_keys = {d.get("key") or d.get("id") for d in det_home2 if d["scope"] == "global"}
        self.assertEqual({sid_h2}, det_home2_keys)

        # Both P and Q maintain independent per-project heartbeats under the same home.
        paths = _bind_traodoi_home(self, home)
        agy_mod.process_sidecar_once(paths, project=proj, env={}, config_dir=cfg_dir, core=traodoi)
        agy_mod.process_sidecar_once(paths, project=proj_q, env={}, config_dir=cfg_dir, core=traodoi)
        hb_p = bridge_mod.read_mapping(paths.antigravity_sidecar_file(proj))
        hb_q = bridge_mod.read_mapping(paths.antigravity_sidecar_file(proj_q))
        self.assertEqual(bridge_mod.canonical_project(proj), hb_p["project"])
        self.assertEqual(bridge_mod.canonical_project(proj_q), hb_q["project"])
        self.assertNotEqual(paths.antigravity_sidecar_file(proj), paths.antigravity_sidecar_file(proj_q))

        # Roll back Q and home_2 independently -> P stays completely intact and STILL blocks R5 downgrade!
        installer.rollback_antigravity_plugin(man_q["backup_manifest"], home=home)
        installer.rollback_antigravity_plugin(man_h2["backup_manifest"], home=home_2)
        self.assertFalse(sdir_q.exists())
        self.assertFalse((proj_q / ".agents" / "plugins" / "traodoi").exists())
        self.assertEqual(p_sc_before, (sdir / "sidecar.json").read_bytes())
        after_q_rb = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertNotIn(sid_q, after_q_rb["sidecars"])
        self.assertNotIn(sid_h2, after_q_rb["sidecars"])
        self.assertEqual({"enabled": True, "projectId": managed_id, "schemaVersion": 1}, after_q_rb["sidecars"][sid_p])

        # 3d. Even if project plugin dir is removed alone, standalone Sidecar STILL blocks R5 downgrade!
        shutil.rmtree(pdir)
        detected_after_plugin_gone = auto_mod.installed_antigravity_plugins(home, config_dir=cfg_dir, projects=[proj])
        kinds_after = {(d["scope"], d["kind"], d.get("key") or d.get("id")) for d in detected_after_plugin_gone}
        self.assertIn(("global", "sidecar_dir", sid_p), kinds_after)
        self.assertIn(("global", "config_sidecar_key", sid_p), kinds_after)
        with self.assertRaises(installer.InstallError):
            installer.restore_claude_hooks(
                settings, installer.command_spec(Path(sys.executable), home, old_rt / "traodoi.py"),
                home=home, config_dir=cfg_dir,
            )
        # Restore project plugin dir for rollback tests below.
        installer.install_antigravity_plugin(
            cmd, scope="project", project=proj, config_dir=cfg_dir,
            backup_dir=root / "bk-sa-restore-pdir", enable_sidecar=True,
        )

        # 3e. Foreign definition colliding with exact target sidecars/<sid_q> or plugins/traodoi MUST NOT be overwritten or deleted!
        cfg_foreign = root / "cfg-foreign"
        (cfg_foreign / "sidecars" / sid_q).mkdir(parents=True)
        foreign_sc = cfg_foreign / "sidecars" / sid_q / "sidecar.json"
        foreign_sc_bytes = json.dumps({"command": "node", "args": ["foreign-worker.mjs"]}).encode("utf-8")
        foreign_sc.write_bytes(foreign_sc_bytes)
        with self.assertRaises(installer.InstallError):
            installer.install_antigravity_plugin(
                cmd, scope="project", project=proj_q, config_dir=cfg_foreign,
                backup_dir=root / "bk-for", enable_sidecar=True,
            )
        self.assertEqual(foreign_sc_bytes, foreign_sc.read_bytes())
        # Foreign replacement at rollback target is ALSO refused by rollback_antigravity_plugin!
        fake_rb_man = dict(
            man_q,
            sidecar_dir=str(cfg_foreign / "sidecars" / sid_q),
            config_file=str(cfg_foreign / "config.json"),
        )
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(fake_rb_man, home=home, allow_active_antigravity=True)
        self.assertEqual(foreign_sc_bytes, foreign_sc.read_bytes())
        # Foreign plugin dir at proj_q/.agents/plugins/traodoi MUST NOT be overwritten!
        foreign_pdir = proj_q / ".agents" / "plugins" / "traodoi"
        foreign_pdir.mkdir(parents=True)
        foreign_pj = foreign_pdir / "plugin.json"
        foreign_pj_bytes = json.dumps({"name": "foreign-other"}).encode("utf-8")
        foreign_pj.write_bytes(foreign_pj_bytes)
        with self.assertRaises(installer.InstallError):
            installer.install_antigravity_plugin(cmd, scope="project", project=proj_q, backup_dir=root / "bk-fp")
        self.assertEqual(foreign_pj_bytes, foreign_pj.read_bytes())

        # Tampered manifest targeting foreign dir, foreign key, or cross-project key mismatch MUST refuse BEFORE deleting anything!
        bad_dir_man = dict(manifest, sidecar_dir=str(cfg_dir / "sidecars" / "other-foreign"))
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(bad_dir_man, home=home)
        bad_key_restore = dict(manifest["config_restore"], sidecar_key="swarm/swarm_board")
        bad_key_man = dict(manifest, config_restore=bad_key_restore)
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(bad_key_man, home=home)
        cross_key_restore = dict(manifest["config_restore"], sidecar_key=sid_q)
        cross_key_man = dict(manifest, config_restore=cross_key_restore)
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(cross_key_man, home=home)
        self.assertTrue(sdir.is_dir())

        # 4. Active AGY work blocks rollback; after close, surgical rollback cleans plugin + standalone sidecar + ONLY owned key,
        #    preserving swarm, postBackupPref, other-foreign, AND leaving native projects/*.json bytes untouched!
        bridge_mod.touch_app(paths, proj, "", pid=os.getpid())
        for a in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths, a, proj, f"{a}-sa")
        owner = owner_mod.OwnerActions(traodoi)
        r_ca = owner.prepare(proj, None, "new", body="AGY standalone gate", participants=("claude", "antigravity"))
        tid = owner.execute(r_ca, confirmation=r_ca["confirmation"])["thread"]
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(manifest["backup_manifest"], home=home)
        self.assertTrue(sdir.is_dir())

        r_close = owner.prepare(proj, tid, "close")
        self.assertEqual("saved", owner.execute(r_close, confirmation=r_close["confirmation"])["status"])
        rb = installer.rollback_antigravity_plugin(manifest["backup_manifest"], home=home)
        self.assertTrue(rb["rolled_back"])
        self.assertFalse(pdir.exists())
        self.assertFalse(sdir.exists())

        restored_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertNotIn(sid_p, restored_cfg["sidecars"])
        self.assertEqual("621bb4bb-392a-455d-9fc7-d048e9f9206b", restored_cfg["sidecars"]["swarm/swarm_board"]["projectId"])
        self.assertEqual({"enabled": True}, restored_cfg["sidecars"]["other-foreign"])
        self.assertEqual({"swarm": {"enabled": True}}, restored_cfg["plugins"])
        self.assertEqual({"theme": "dark", "postBackupPref": True}, restored_cfg["userSettings"])
        self.assertEqual(human_before, human_file.read_bytes())
        self.assertEqual(managed_before, managed_file.read_bytes())
        self.assertEqual([], auto_mod.installed_antigravity_plugins(home, config_dir=cfg_dir, projects=[proj, proj_q]))
        # Now restore_claude_hooks to 4.0.9 succeeds cleanly!
        res_hook = installer.restore_claude_hooks(
            settings, installer.command_spec(Path(sys.executable), home, old_rt / "traodoi.py"),
            home=home, config_dir=cfg_dir,
        )
        self.assertTrue(res_hook["restored"])

    def test_legacy_singleton_sidecar_transition_coexistence_and_foreign_preservation(self):
        """Measured legacy singleton sidecars/traodoi-bridge is reused in-place for same (home, P), never retargeted by Q, and never overwritten if foreign."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home-leg"
        proj_p = root / "TraoDoi-410-TEST-Leg"
        proj_q = root / "Project-Q-Leg"
        cfg_dir = root / "cfg-leg"
        for d in (home, proj_p, proj_q, cfg_dir / "projects"):
            d.mkdir(parents=True, exist_ok=True)

        def _folder_uri(folder: Path) -> str:
            u = folder.resolve().as_uri()
            if os.name == "nt" and len(u) >= 10 and u[9] == ":":
                u = u[:8] + u[8].lower() + "%3A" + u[10:]
            return u

        human_p = "e9e45992-0f70-46dc-99a4-09d2e37575b5"
        managed_leg = "c66222c6-74cd-44f3-9201-507754bfa782"
        managed_new = "d77333d7-85de-55a4-a312-618865c0a893"
        sid_p = installer.standalone_sidecar_id(home, proj_p)
        sid_q = installer.standalone_sidecar_id(home, proj_q)

        # Native projects: human P + BOTH legacy managed project AND per-project managed project -> forward STILL resolves uniquely to human_p!
        (cfg_dir / "projects" / f"{human_p}.json").write_text(json.dumps({
            "id": human_p, "name": "TEST",
            "projectResources": {"resources": [{"folderUri": _folder_uri(proj_p)}]},
        }), encoding="utf-8")
        managed_leg_file = cfg_dir / "projects" / f"{managed_leg}.json"
        managed_leg_file.write_text(json.dumps({
            "id": managed_leg, "name": "traodoi-bridge",
            "projectResources": {"resources": [{"folderUri": _folder_uri(proj_p)}]},
            "sidecar": {"sidecarId": "traodoi-bridge"},
        }), encoding="utf-8")
        (cfg_dir / "projects" / f"{managed_new}.json").write_text(json.dumps({
            "id": managed_new, "name": sid_p,
            "projectResources": {"resources": [{"folderUri": _folder_uri(proj_p)}]},
            "sidecar": {"sidecarId": sid_p},
        }), encoding="utf-8")
        managed_leg_bytes = managed_leg_file.read_bytes()
        self.assertEqual(
            {"status": "unique", "project_id": human_p, "matches": [human_p]},
            agy_mod.resolve_antigravity_project_mapping(proj_p, config_dir=cfg_dir),
        )

        # Seed existing live legacy singleton sidecars/traodoi-bridge owned by (home, proj_p) with platform-migrated config.json.
        cmd = installer.command_spec(Path(sys.executable), home, ROOT / "traodoi.py")
        legacy_dir = cfg_dir / "sidecars" / "traodoi-bridge"
        legacy_dir.mkdir(parents=True)
        (legacy_dir / "sidecar.json").write_text(
            json.dumps(installer.antigravity_sidecar_spec(cmd, project=proj_p), indent=2) + "\n",
            encoding="utf-8",
        )
        cfg_file = cfg_dir / "config.json"
        cfg_file.write_text(json.dumps({
            "sidecars": {
                "swarm/swarm_board": {"enabled": True, "projectId": "keep-swarm"},
                "traodoi-bridge": {"enabled": True, "projectId": managed_leg, "schemaVersion": 1},
            },
        }, indent=2) + "\n", encoding="utf-8")

        # 1. Reinstalling (home, proj_p) reuses legacy "traodoi-bridge" in-place, creates NO duplicate per-project sidecar,
        #    and preserves platform-migrated projectId + schemaVersion!
        man_p = installer.install_antigravity_plugin(
            cmd, scope="project", project=proj_p, config_dir=cfg_dir,
            backup_dir=root / "bk-p-leg", enable_sidecar=True,
        )
        self.assertEqual("traodoi-bridge", man_p["sidecar_id"])
        self.assertFalse((cfg_dir / "sidecars" / sid_p).exists())
        cfg_after_p = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(
            {"enabled": True, "projectId": managed_leg, "schemaVersion": 1},
            cfg_after_p["sidecars"]["traodoi-bridge"],
        )
        self.assertNotIn(sid_p, cfg_after_p["sidecars"])

        # 2. Installing Q in the SAME home leaves P's legacy "traodoi-bridge" 100% untouched and registers Q under sid_q!
        leg_before_q = (legacy_dir / "sidecar.json").read_bytes()
        man_q = installer.install_antigravity_plugin(
            cmd, scope="project", project=proj_q, config_dir=cfg_dir,
            backup_dir=root / "bk-q-leg", enable_sidecar=True,
        )
        self.assertEqual(sid_q, man_q["sidecar_id"])
        self.assertEqual(leg_before_q, (legacy_dir / "sidecar.json").read_bytes())
        cfg_both = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(
            {"enabled": True, "projectId": managed_leg, "schemaVersion": 1},
            cfg_both["sidecars"]["traodoi-bridge"],
        )
        self.assertEqual({"enabled": True}, cfg_both["sidecars"][sid_q])

        # 3. R5 detector detects BOTH legacy "traodoi-bridge" AND Q's per-project sid_q!
        det = auto_mod.installed_antigravity_plugins(home, config_dir=cfg_dir, projects=[proj_p, proj_q])
        det_ids = {(d["kind"], d.get("key") or d.get("id")) for d in det if d["scope"] == "global"}
        self.assertIn(("sidecar_dir", "traodoi-bridge"), det_ids)
        self.assertIn(("config_sidecar_key", "traodoi-bridge"), det_ids)
        self.assertIn(("sidecar_dir", sid_q), det_ids)
        self.assertIn(("config_sidecar_key", sid_q), det_ids)

        # 4. If both legacy "traodoi-bridge" AND per-project sid_p exist for the same (home, P), refuse duplicate Sidecar!
        dup_dir = cfg_dir / "sidecars" / sid_p
        dup_dir.mkdir(parents=True)
        (dup_dir / "sidecar.json").write_text(
            json.dumps(installer.antigravity_sidecar_spec(cmd, project=proj_p), indent=2) + "\n",
            encoding="utf-8",
        )
        with self.assertRaises(installer.InstallError):
            installer.install_antigravity_plugin(
                cmd, scope="project", project=proj_p, config_dir=cfg_dir,
                backup_dir=root / "bk-dup", enable_sidecar=True,
            )
        shutil.rmtree(dup_dir)

        # 5. Roll back Q -> legacy P untouched; roll back P via fresh-install-style legacy manifest -> removes legacy cleanly
        #    while preserving native managed_leg project JSON!
        installer.rollback_antigravity_plugin(man_q["backup_manifest"], home=home)
        self.assertFalse((cfg_dir / "sidecars" / sid_q).exists())
        self.assertEqual(leg_before_q, (legacy_dir / "sidecar.json").read_bytes())
        fresh_leg_man = dict(
            man_p,
            sidecar_existed=False,
            previous_sidecar_backup=None,
            config_restore={**man_p["config_restore"], "previous_sidecar": {"present": False}},
        )
        # Replacing legacy sidecar.json with a foreign tool MUST refuse rollback without deleting it!
        foreign_bytes = json.dumps({"command": "foreign.exe", "args": ["--keep"]}).encode("utf-8")
        (legacy_dir / "sidecar.json").write_bytes(foreign_bytes)
        with self.assertRaises(installer.InstallError):
            installer.rollback_antigravity_plugin(fresh_leg_man, home=home)
        self.assertEqual(foreign_bytes, (legacy_dir / "sidecar.json").read_bytes())
        # Restore genuine TraoDoi legacy spec -> rollback succeeds cleanly and leaves native managed_leg JSON untouched.
        (legacy_dir / "sidecar.json").write_bytes(leg_before_q)
        installer.rollback_antigravity_plugin(fresh_leg_man, home=home)
        self.assertFalse(legacy_dir.exists())
        self.assertEqual(managed_leg_bytes, managed_leg_file.read_bytes())
        self.assertEqual([], auto_mod.installed_antigravity_plugins(home, config_dir=cfg_dir, projects=[proj_p, proj_q]))

        # 6. Foreign tool using legacy "traodoi-bridge" name is NEVER touched when TraoDoi installs (home, proj_p)
        #    under its deterministic sid_p, and is NEVER falsely reported as a TraoDoi R5 blocker!
        cfg_for_leg = root / "cfg-foreign-legacy"
        (cfg_for_leg / "sidecars" / "traodoi-bridge").mkdir(parents=True)
        for_sc = cfg_for_leg / "sidecars" / "traodoi-bridge" / "sidecar.json"
        for_sc.write_bytes(foreign_bytes)
        for_cfg = cfg_for_leg / "config.json"
        for_cfg.write_text(json.dumps({"sidecars": {"traodoi-bridge": {"enabled": True, "foreign": 1}}}) + "\n", encoding="utf-8")
        man_for = installer.install_antigravity_plugin(
            cmd, scope="project", project=proj_p, config_dir=cfg_for_leg,
            backup_dir=root / "bk-for-leg", enable_sidecar=True,
        )
        self.assertEqual(sid_p, man_for["sidecar_id"])
        self.assertEqual(foreign_bytes, for_sc.read_bytes())
        for_cfg_after = json.loads(for_cfg.read_text(encoding="utf-8"))
        self.assertEqual({"enabled": True, "foreign": 1}, for_cfg_after["sidecars"]["traodoi-bridge"])
        self.assertEqual({"enabled": True}, for_cfg_after["sidecars"][sid_p])
        det_for = auto_mod.installed_antigravity_plugins(home, config_dir=cfg_for_leg, projects=[proj_p])
        det_for_keys = {d.get("key") or d.get("id") for d in det_for if d["scope"] == "global"}
        self.assertEqual({sid_p}, det_for_keys)
        installer.rollback_antigravity_plugin(man_for["backup_manifest"], home=home)
        self.assertEqual(foreign_bytes, for_sc.read_bytes())
        self.assertEqual({"enabled": True, "foreign": 1}, json.loads(for_cfg.read_text(encoding="utf-8"))["sidecars"]["traodoi-bridge"])
        self.assertEqual([], auto_mod.installed_antigravity_plugins(home, config_dir=cfg_for_leg, projects=[proj_p]))

    def test_h1d_installer_writes_ready_agent_permissions_keeps_full_loop_opt_in_and_preserves_resolved_permissions(self):
        """H1-d: per-project sidecar.json gets minimal READY agent_permissions only; full-loop list is separate & off by default; rollback/R5/ownership accept platform resolvedPermissions."""
        import traodoi_autonomy as auto_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home"
        proj_p = root / "TraoDoi-410-TEST"
        cfg_dir = root / "gemini-config"
        for d in (home, proj_p, cfg_dir):
            d.mkdir(parents=True)
        cfg_file = cfg_dir / "config.json"
        swarm_entry = {"projectId": "621bb4bb-392a-455d-9fc7-d048e9f9206b", "resolvedPermissions": {}, "schemaVersion": 1}
        cfg_file.write_text(json.dumps({"sidecars": {"swarm/swarm_board": swarm_entry}}, indent=2) + "\n", encoding="utf-8")

        cmd = installer.command_spec(Path(sys.executable), home, ROOT / "traodoi.py")
        man = installer.install_antigravity_plugin(
            cmd, scope="project", project=proj_p, config_dir=cfg_dir,
            backup_dir=root / "bk-h1d-1", enable_sidecar=True,
        )
        sid = man["sidecar_id"]
        sdir = cfg_dir / "sidecars" / sid
        spec = json.loads((sdir / "sidecar.json").read_text(encoding="utf-8"))

        # 1. sidecar.json has minimal READY agent_permissions ONLY (no full-loop grants enabled by default!).
        self.assertIn("agent_permissions", spec)
        ap = spec["agent_permissions"]
        p_hash = hashlib.sha256(bridge_mod.canonical_project(proj_p).encode("utf-8")).hexdigest()
        expected_uri = agy_mod.antigravity_workspace_uri(proj_p)
        expected_dispatch = agy_mod.antigravity_grant_path(home / "launches_v2" / p_hash / "dispatch")
        self.assertEqual([expected_uri], ap["workspace_uris"])
        self.assertEqual(2, len(ap["access_grants"]))
        if os.name == "nt":
            self.assertEqual(r"command(regex:\(Get-Location\)\.Path)", ap["access_grants"][0])
            self.assertRegex(expected_dispatch, r"^[A-Za-z]:/")
            self.assertNotIn("\\", expected_dispatch)
            self.assertEqual(str((home / "launches_v2" / p_hash / "dispatch").resolve()).replace("\\", "/"), expected_dispatch)
        else:
            self.assertEqual("command(regex:^pwd$)", ap["access_grants"][0])
        self.assertEqual(f"write_file({expected_dispatch})", ap["access_grants"][1])
        # Verify full-loop grants are NOT enabled by default!
        joined_default = "\n".join(ap["access_grants"])
        self.assertNotIn("antigravity_drafts", joined_default)
        self.assertNotIn("antigravity_wake_instructions", joined_default)
        self.assertNotIn(" join", joined_default)

        # Cross-platform Windows grant-path formatting check (N3-a: KEEPS drive letter & resolved casing, switches \ to /).
        win_path = agy_mod.antigravity_grant_path(
            r"C:\Users\Admin\.traodoi\launches_v2\9888354f43fc844c819f1b9fc00b61eb551b89d75b88dbdde04c69d2d6a8c965\dispatch",
            platform_name="nt",
        )
        self.assertEqual(
            "C:/Users/Admin/.traodoi/launches_v2/9888354f43fc844c819f1b9fc00b61eb551b89d75b88dbdde04c69d2d6a8c965/dispatch",
            win_path,
        )

        # 2. Separate full-loop list (N4-a/b: Windows emits full-line regex blocking `; | &&`, NEVER literal prefix;
        #    macOS/POSIX retains literal prefix with explicit "chưa đo native trên Mac"; fail-closed on spaces/parens).
        full_grants = installer.antigravity_full_loop_access_grants(cmd, proj_p)
        self.assertEqual(9, len(full_grants))
        expected_drafts = agy_mod.antigravity_grant_path(home / "antigravity_drafts" / p_hash)
        expected_wake = agy_mod.antigravity_grant_path(home / "antigravity_wake_instructions" / p_hash)
        self.assertIn(f"write_file({expected_drafts})", full_grants)
        self.assertIn(f"read_file({expected_wake})", full_grants)
        prefix = [str(sys.executable), "-X", "utf8", str(ROOT / "traodoi.py")]
        for subcmd, grant in zip(installer.ANTIGRAVITY_FULL_LOOP_SUBCOMMANDS, full_grants[:7]):
            emitted = traodoi._antigravity_cli_command([
                *prefix, "--home", str(home), subcmd,
                "--as", "antigravity", "--project", str(proj_p), "--session", "d4ae2cf0",
            ])
            emitted_spaced_proj = traodoi._antigravity_cli_command([
                *prefix, "--home", str(home), subcmd,
                "--as", "antigravity", "--project", str(root / "Project With Space"), "--session", "d4ae2cf0",
            ])
            if os.name == "nt":
                self.assertTrue(grant.startswith("command(regex:") and grant.endswith(")"))
                pat = grant[len("command(regex:"):-1]
                self.assertNotIn("(", pat)
                self.assertNotIn(")", pat)
                rx = re.compile(f"^(?:{pat})$")
                self.assertIsNotNone(rx.match(emitted), f"{subcmd}: {pat} did not match {emitted}")
                self.assertIsNotNone(rx.match(emitted_spaced_proj), f"{subcmd}: {pat} did not match {emitted_spaced_proj}")
                # Reject wrong script, wrong home, wrong subcommands, `& "..."` wrapper, and command chaining (; | && || \n).
                for bad_cmd in (
                    traodoi._antigravity_cli_command([str(sys.executable), "-X", "utf8", str(root / "evil.py"), "--home", str(home), subcmd, "--as", "antigravity"]),
                    traodoi._antigravity_cli_command([*prefix, "--home", str(root / "other-home"), subcmd, "--as", "antigravity"]),
                    traodoi._antigravity_cli_command([*prefix, "--home", str(home), "decide", "--as", "antigravity"]),
                    traodoi._antigravity_cli_command([*prefix, "--home", str(home), "new", "--as", "antigravity"]),
                    traodoi._antigravity_cli_command([*prefix, "--home", str(home), "autonomy", "--as", "antigravity"]),
                    f'& "{sys.executable}" -X utf8 "{ROOT / "traodoi.py"}" --home {home} {subcmd} --as antigravity',
                    emitted + " ; calc.exe",
                    emitted + " | whoami",
                    emitted + " && echo pwn",
                    emitted + " || echo pwn",
                    emitted + "\ncalc.exe",
                ):
                    self.assertIsNone(rx.match(bad_cmd), f"{subcmd}: {pat} falsely matched {bad_cmd!r}")
            else:
                self.assertTrue(grant.startswith("command(") and not grant.startswith("command(regex:"))
                literal_prefix = grant[len("command("):-1]
                self.assertTrue(emitted.startswith(literal_prefix + " "))

        # EXE mode on Windows (normalizing TraoDoi-GUI.exe -> TraoDoi.exe) emits full-line regex with exact escaped tokens;
        # macOS/POSIX keeps literal prefix unchanged.
        exe_cmd = installer.command_spec(Path(r"C:\TraoDoi\app\TraoDoi-GUI.exe"), Path(r"C:\Users\Admin\.traodoi"))
        exe_grants = installer.antigravity_full_loop_access_grants(exe_cmd, proj_p, platform_name="nt")
        self.assertTrue(exe_grants[0].startswith("command(regex:") and exe_grants[0].endswith(")"))
        exe_rx0 = re.compile(f"^(?:{exe_grants[0][len('command(regex:'):-1]})$")
        self.assertIsNotNone(exe_rx0.match(r"C:\TraoDoi\app\TraoDoi.exe --home C:\Users\Admin\.traodoi join --as antigravity --session s1"))
        self.assertIsNone(exe_rx0.match(r"C:\TraoDoi\app\TraoDoi.exe --home C:\Users\Admin\.traodoi decide --as antigravity"))
        self.assertIsNone(exe_rx0.match(r"C:\TraoDoi\app\TraoDoi.exe --home C:\Users\Admin\.traodoi join --as antigravity ; whoami"))
        self.assertIsNone(exe_rx0.match(r'& "C:\TraoDoi\app\TraoDoi.exe" --home C:\Users\Admin\.traodoi join --as antigravity'))
        posix_cmd = installer.CommandSpec(
            executable="/usr/bin/python3",
            prefix_args=("/opt/traodoi/traodoi.py",),
            home="/Users/admin/.traodoi",
        )
        posix_grants = installer.antigravity_full_loop_access_grants(posix_cmd, proj_p, platform_name="posix")
        self.assertEqual("command(/usr/bin/python3 -X utf8 /opt/traodoi/traodoi.py --home /Users/admin/.traodoi join)", posix_grants[0])

        # POSIX paths with spaces (e.g. macOS ~/Library/Application Support/TraoDoi/app/traodoi.py)
        # emit anchored RE2 full-line regex grants without invalid backslash-space escapes.
        posix_spaced_cmd = installer.CommandSpec(
            executable="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3",
            prefix_args=("/Users/My User/Library/Application Support/TraoDoi/app/traodoi.py",),
            home="/Users/My User/.traodoi",
        )
        posix_spaced_grants = installer.antigravity_full_loop_access_grants(posix_spaced_cmd, proj_p, platform_name="posix")
        self.assertEqual(9, len(posix_spaced_grants))
        for subcmd, grant in zip(installer.ANTIGRAVITY_FULL_LOOP_SUBCOMMANDS, posix_spaced_grants[:7]):
            self.assertTrue(grant.startswith("command(regex:^") and grant.endswith("$)"), grant)
            pat = grant[len("command(regex:"):-1]
            self.assertNotIn("\\ ", pat)
            rx = re.compile(pat)
            emitted_mac = traodoi._antigravity_cli_command(
                [str(posix_spaced_cmd.executable), "-X", "utf8", *posix_spaced_cmd.prefix_args,
                 "--home", str(posix_spaced_cmd.home), subcmd, "--as", "antigravity", "--project", "/Users/My User/My Repo"],
                platform_name="posix",
            )
            self.assertIsNotNone(rx.match(emitted_mac))
            for bad_mac in (emitted_mac + "; id", emitted_mac + " | sh", emitted_mac + " && id", emitted_mac + " $(id)", emitted_mac + " `id`", emitted_mac + "\nid"):
                self.assertIsNone(rx.match(bad_mac))
            bad_sub_mac = traodoi._antigravity_cli_command(
                [str(posix_spaced_cmd.executable), "-X", "utf8", *posix_spaced_cmd.prefix_args,
                 "--home", str(posix_spaced_cmd.home), "decide", "--as", "antigravity"],
                platform_name="posix",
            )
            self.assertIsNone(rx.match(bad_sub_mac))

        # Fail-closed when Windows paths contain spaces/parens or POSIX paths contain parens/quotes/metachars.
        for label, bad_cmd, plat in (
            ("win_exe_space", installer.command_spec(Path(r"C:\Program Files\TraoDoi\TraoDoi.exe"), Path(r"C:\Users\Admin\.traodoi")), "nt"),
            ("win_home_space", installer.command_spec(Path(r"C:\TraoDoi\TraoDoi.exe"), Path(r"C:\Users\Nguyen Van A\.traodoi")), "nt"),
            ("win_script_space", installer.command_spec(Path(r"C:\py\python.exe"), Path(r"C:\Users\Admin\.traodoi"), Path(r"C:\My Code\traodoi.py")), "nt"),
            ("win_paren_exe", installer.command_spec(Path(r"C:\Tools(x86)\TraoDoi.exe"), Path(r"C:\Users\Admin\.traodoi")), "nt"),
            ("posix_paren_exe", installer.command_spec(Path("/opt/py(3)/python3"), Path("/Users/admin/.traodoi"), Path("/opt/traodoi/traodoi.py")), "posix"),
            ("posix_quote_script", installer.command_spec(Path("/usr/bin/python3"), Path("/Users/admin/.traodoi"), Path("/opt/it's/traodoi.py")), "posix"),
            ("posix_semicolon_home", installer.command_spec(Path("/usr/bin/python3"), Path("/Users/a;b/.traodoi"), Path("/opt/traodoi/traodoi.py")), "posix"),
        ):
            with self.subTest(bad_full_loop=label):
                with self.assertRaises(installer.InstallError) as ctx:
                    installer.antigravity_full_loop_access_grants(bad_cmd, proj_p, platform_name=plat)
                self.assertIn("không tự nới sang regex", str(ctx.exception))

        # Explicit opt-in includes READY (2) + full-loop (9) = 11 grants; global unscoped sidecar has no agent_permissions.
        spec_opt_in = installer.antigravity_sidecar_spec(cmd, project=proj_p, include_full_loop_permissions=True)
        self.assertEqual(11, len(spec_opt_in["agent_permissions"]["access_grants"]))
        self.assertNotIn("agent_permissions", installer.antigravity_sidecar_spec(cmd, project=None))

        # 3. Ownership, R5, reinstall, and rollback all accept & preserve platform-added resolvedPermissions!
        s_info = installer.inspect_antigravity_sidecar_dir(sdir)
        self.assertTrue(s_info["owned"])
        self.assertEqual(bridge_mod.canonical_project(proj_p), s_info["project"])

        # Simulate Antigravity platform migrating sidecars[sid] with projectId + schemaVersion + resolvedPermissions!
        resolved_perms = {"accessGrants": list(ap["access_grants"]), "workspaceUris": list(ap["workspace_uris"])}
        cfg_data = json.loads(cfg_file.read_text(encoding="utf-8"))
        cfg_data["sidecars"][sid].update({
            "projectId": "managed-h1d-1",
            "resolvedPermissions": resolved_perms,
            "schemaVersion": 1,
        })
        cfg_file.write_text(json.dumps(cfg_data, indent=2) + "\n", encoding="utf-8")

        # Reinstall preserves platform-owned resolvedPermissions + projectId + schemaVersion AND foreign swarm!
        man2 = installer.install_antigravity_plugin(
            cmd, scope="project", project=proj_p, config_dir=cfg_dir,
            backup_dir=root / "bk-h1d-2", enable_sidecar=True,
        )
        cfg_after_re = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(
            {"enabled": True, "projectId": "managed-h1d-1", "resolvedPermissions": resolved_perms, "schemaVersion": 1},
            cfg_after_re["sidecars"][sid],
        )
        self.assertEqual(swarm_entry, cfg_after_re["sidecars"]["swarm/swarm_board"])

        # R5 detects ONLY our sidecar (never swarm/swarm_board with resolvedPermissions).
        det = auto_mod.installed_antigravity_plugins(home, config_dir=cfg_dir, projects=[proj_p])
        det_keys = {d.get("key") or d.get("id") for d in det if d["scope"] == "global"}
        self.assertEqual({sid}, det_keys)

        # Rollback of reinstall restores entry with resolvedPermissions; rollback of initial install removes ONLY our key
        # while keeping swarm/swarm_board (with resolvedPermissions: {}) completely intact!
        installer.rollback_antigravity_plugin(man2["backup_manifest"], home=home)
        cfg_after_rb2 = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(resolved_perms, cfg_after_rb2["sidecars"][sid]["resolvedPermissions"])
        self.assertEqual(swarm_entry, cfg_after_rb2["sidecars"]["swarm/swarm_board"])

        installer.rollback_antigravity_plugin(man["backup_manifest"], home=home)
        self.assertFalse(sdir.exists())
        cfg_after_rb1 = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertNotIn(sid, cfg_after_rb1["sidecars"])
        self.assertEqual(swarm_entry, cfg_after_rb1["sidecars"]["swarm/swarm_board"])
        self.assertEqual([], auto_mod.installed_antigravity_plugins(home, config_dir=cfg_dir, projects=[proj_p]))

    def test_n3c_cli_agy_permissions_read_only_matches_installer_and_fails_closed_on_spaces(self):
        """N3-c: `traodoi.py --home <H> agy-permissions --project <P> [--full-loop]` prints exact installer agent_permissions without writing anything."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "ro-home"
        proj_p = root / "TraoDoi-410-TEST"
        proj_p.mkdir()
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}

        # 1. Subprocess READY-only output matches installer.antigravity_sidecar_spec(..., include_full_loop_permissions=False),
        #    and leaves non-existent `home` untouched (zero writes!).
        proc_ready = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(ROOT / "traodoi.py"),
             "--home", str(home), "agy-permissions", "--project", str(proj_p)],
            capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
        )
        self.assertEqual(0, proc_ready.returncode, proc_ready.stderr)
        self.assertFalse(home.exists())
        out_ready = json.loads(proc_ready.stdout)
        expected_cmd = installer.command_spec(Path(sys.executable), home, ROOT / "traodoi.py")
        expected_ready = installer.antigravity_sidecar_spec(
            expected_cmd, project=proj_p, include_full_loop_permissions=False,
        )["agent_permissions"]
        self.assertEqual(expected_ready, out_ready)
        self.assertEqual(2, len(out_ready["access_grants"]))

        # 2. Subprocess `--full-loop` matches installer.antigravity_sidecar_spec(..., include_full_loop_permissions=True),
        #    still strictly read-only!
        proc_full = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(ROOT / "traodoi.py"),
             "--home", str(home), "agy-permissions", "--project", str(proj_p), "--full-loop"],
            capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
        )
        self.assertEqual(0, proc_full.returncode, proc_full.stderr)
        self.assertFalse(home.exists())
        out_full = json.loads(proc_full.stdout)
        expected_full = installer.antigravity_sidecar_spec(
            expected_cmd, project=proj_p, include_full_loop_permissions=True,
        )["agent_permissions"]
        self.assertEqual(expected_full, out_full)
        self.assertEqual(11, len(out_full["access_grants"]))

        # 3. EXE mode via command_prefix emits exact literal TraoDoi.exe prefix grants without writing!
        buf_exe = io.StringIO()
        traodoi._set_bus(str(home))
        with contextlib.redirect_stdout(buf_exe):
            rc_exe = traodoi.cmd_agy_permissions(SimpleNamespace(
                project=str(proj_p), full_loop=True,
                command_prefix=[r"C:\TraoDoi\app\TraoDoi-GUI.exe" if os.name == "nt" else "/opt/traodoi/TraoDoi"],
            ))
        self.assertEqual(0, rc_exe)
        self.assertFalse(home.exists())
        exe_out = json.loads(buf_exe.getvalue())
        self.assertEqual(11, len(exe_out["access_grants"]))
        if os.name == "nt":
            expected_exe_join = (
                "command(regex:"
                + " ".join(re.escape(t) for t in (r"C:\TraoDoi\app\TraoDoi.exe", "--home", str(home), "join"))
                + r" [^;&|\r\n]+)"
            )
            self.assertIn(expected_exe_join, exe_out["access_grants"])

        # 4. On Windows fail-closed on --home with spaces; on POSIX spaces emit anchored RE2 grants while parens fail-closed.
        spaced_home = root / "home with spaces"
        proc_space = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(ROOT / "traodoi.py"),
             "--home", str(spaced_home), "agy-permissions", "--project", str(proj_p), "--full-loop"],
            capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
        )
        self.assertFalse(spaced_home.exists())
        if os.name == "nt":
            self.assertNotEqual(0, proc_space.returncode)
            self.assertEqual("", proc_space.stdout.strip())
        else:
            self.assertEqual(0, proc_space.returncode, proc_space.stderr)
            spaced_out = json.loads(proc_space.stdout)
            self.assertEqual(11, len(spaced_out["access_grants"]))
            paren_home = root / "home(bad)"
            proc_paren = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(ROOT / "traodoi.py"),
                 "--home", str(paren_home), "agy-permissions", "--project", str(proj_p), "--full-loop"],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
            )
            self.assertNotEqual(0, proc_paren.returncode)
            self.assertEqual("", proc_paren.stdout.strip())
            self.assertFalse(paren_home.exists())

        proc_missing = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(ROOT / "traodoi.py"),
             "--home", str(home), "agy-permissions", "--project", str(root / "does-not-exist")],
            capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
        )
        self.assertNotEqual(0, proc_missing.returncode)


class AntigravityNarrowAllowlistTests(unittest.TestCase):
    """P1: direct argv commands & per-project draft/wake folders strictly for Antigravity; Claude/Codex byte-identical."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.proj_p = self.root / "Project P"
        self.proj_q = self.root / "Project-Q"
        self.proj_p.mkdir()
        self.proj_q.mkdir()
        self.paths = _bind_traodoi_home(self, self.home)
        for p in (self.proj_p, self.proj_q):
            bridge_mod.touch_app(self.paths, p, "", pid=os.getpid())
            for a in agents_mod.AI_AGENTS:
                bridge_mod.bind_session(self.paths, a, p, f"{a}-{p.name.replace(' ', '')}")

    def test_p1_direct_argv_all_seven_subcommands_spaces_and_exe_mode(self):
        """P1(a): Antigravity emits direct argv (no EncodedCommand/pipes/metachars) for all 7 subcommands in source and EXE modes, with Windows & macOS space handling."""
        # 1. Windows & macOS formatting with/without spaces.
        exe_no_space = r"C:\Users\Admin\AppData\Local\TraoDoi\app\TraoDoi.exe"
        exe_with_space = r"C:\Users\Nguyen Van A\AppData\Local\TraoDoi\app\TraoDoi.exe"
        home_with_space = r"C:\Users\Nguyen Van A\.traodoi"
        proj_with_space = r"C:\Users\Nguyen Van A\Desktop\My Project"

        win_clean = traodoi._antigravity_cli_command(
            [exe_no_space, "--home", r"C:\Users\Admin\.traodoi", "join", "--as", "antigravity", "--project", proj_with_space, "--session", "s1"],
            platform_name="nt",
        )
        self.assertTrue(win_clean.startswith(exe_no_space + r" --home C:\Users\Admin\.traodoi join "))
        self.assertIn(f"'{proj_with_space}'", win_clean)
        self.assertNotIn("EncodedCommand", win_clean)
        self.assertNotIn("& ", win_clean)
        self.assertNotIn("|", win_clean)

        win_exe_space = traodoi._antigravity_cli_command(
            [exe_with_space, "--home", home_with_space, "post", "t1"],
            platform_name="nt",
        )
        self.assertTrue(win_exe_space.startswith(f"& '{exe_with_space}' --home '{home_with_space}' post t1"))
        self.assertNotIn("EncodedCommand", win_exe_space)

        mac_space = traodoi._antigravity_cli_command(
            ["/Applications/TraoDoi.app/Contents/MacOS/TraoDoi", "--home", "/Users/My User/.traodoi", "join", "--project", "/Users/My User/My Repo"],
            platform_name="posix",
        )
        self.assertNotIn("& ", mac_space)
        self.assertNotIn("EncodedCommand", mac_space)
        self.assertIn("'/Users/My User/.traodoi'", mac_space)
        self.assertIn("'/Users/My User/My Repo'", mac_space)

        # EXE prefix normalization (TraoDoi-GUI.exe -> TraoDoi.exe) and source prefix (-X utf8).
        exe_pref = traodoi._antigravity_command_prefix(SimpleNamespace(command_prefix=[r"C:\TraoDoi\TraoDoi-GUI.exe"]))
        self.assertEqual([r"C:\TraoDoi\TraoDoi.exe"], exe_pref)
        src_pref = traodoi._antigravity_command_prefix(SimpleNamespace(command_prefix=[sys.executable, str(ROOT / "traodoi.py")]))
        self.assertEqual([sys.executable, "-X", "utf8", str(ROOT / "traodoi.py")], src_pref)

        # 2. Emit ALL 7 subcommands for Antigravity on Project P (with a space in its folder name!):
        #    join (hook), compose (autonomy_context), post & ack (join/read), report (decision+review),
        #    audit-read (AuditDispatcher._wake_bubble), audit-discussion (emit).
        owner = owner_mod.OwnerActions(traodoi)
        r_new = owner.prepare(self.proj_p, None, "new", body="Chủ hỏi tiếng Việt", discussion=True,
                              participants=("claude", "antigravity"))
        tid = owner.execute(r_new, confirmation=r_new["confirmation"])["thread"]
        bridge_mod.touch_app(self.paths, self.proj_p, tid, pid=os.getpid())

        # Subcommand 1 & 7: SessionStart hook emits join + compose directly.
        hook_out = agy_mod.handle_hook(
            self.paths,
            {"hookEventName": "SessionStart", "conversationId": "antigravity-ProjectP", "cwd": str(self.proj_p)},
            core=traodoi,
        )
        sys_msg = hook_out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertNotIn("EncodedCommand", sys_msg)
        self.assertNotIn("powershell.exe", sys_msg)
        self.assertNotIn("| Out-Host", sys_msg)
        join_m = re.search(r"^TRAODOI_JOIN_COMMAND=(.+)$", sys_msg, re.M)
        comp_m = re.search(r"^TRAODOI_COMPOSE_COMMAND=(.+)$", sys_msg, re.M)
        self.assertIsNotNone(join_m)
        self.assertIsNotNone(comp_m)
        self.assertIn(" -X utf8 ", join_m.group(1))
        self.assertIn(" join ", join_m.group(1))
        self.assertIn(" compose ", comp_m.group(1))

        # Execute the real generated join command in PowerShell (on Windows) to prove space + UTF-8 work end-to-end!
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        if os.name == "nt":
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", join_m.group(1)],
                capture_output=True, text=True, encoding="utf-8", timeout=25, env=clean_env,
            )
            self.assertEqual(0, proc.returncode, proc.stderr)
            join_stdout = proc.stdout
        else:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                traodoi.cmd_join(SimpleNamespace(
                    agent="antigravity", project=str(self.proj_p), session="antigravity-ProjectP",
                    bind=False, auto_bind=False, full=False, peek=False, quiet=False,
                    output_writer=None, command_prefix=None,
                ))
            join_stdout = buf.getvalue()
        self.assertIn("Chủ hỏi tiếng Việt", join_stdout)
        self.assertNotIn("powershell.exe", join_stdout)
        post_m = re.search(r"^TRAODOI_POST_COMMAND=(.+)$", join_stdout, re.M)
        cons_m = re.search(r"^TRAODOI_CONSENSUS_COMMAND=(.+)$", join_stdout, re.M)
        reply_m = re.search(r"^TRAODOI_REPLY_FILE=(.+)$", join_stdout, re.M)
        self.assertIsNotNone(post_m)
        self.assertIsNone(cons_m)
        self.assertIsNotNone(reply_m)
        self.assertNotIn("EncodedCommand", post_m.group(1))
        self.assertIn(" post ", post_m.group(1))

        # Peer-only message triggers TRAODOI_ACK_COMMAND (direct argv, no EncodedCommand) and unlocks TRAODOI_CONSENSUS_COMMAND.
        reply_path = Path(reply_m.group(1).strip())
        self.assertTrue(reply_path.parent.is_dir())
        reply_path.write_text("Phản hồi Antigravity bằng tiếng Việt.", encoding="utf-8")
        if os.name == "nt":
            p_post = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", post_m.group(1)],
                capture_output=True, text=True, encoding="utf-8", timeout=25, env=clean_env,
            )
            self.assertEqual(0, p_post.returncode, p_post.stderr)
            self.assertIn("TRAODOI_POST_SAVED ", p_post.stdout)
            # Duplicate post with same frozen --reply-through MUST be rejected!
            p_dup = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", post_m.group(1)],
                capture_output=True, text=True, encoding="utf-8", timeout=25, env=clean_env,
            )
            self.assertNotEqual(0, p_dup.returncode)
        else:
            traodoi.cmd_post(SimpleNamespace(
                thread=tid, sender="antigravity", text=None, file=str(reply_path),
                agree=False, discussion=False, reply_through=1, session="antigravity-ProjectP",
                compose_token=None, attachments=None, attach=None, participants=None,
            ))
        traodoi.cmd_post(SimpleNamespace(
            thread=tid, sender="claude", text="Peer phản biện.", file=None,
            agree=False, discussion=False, reply_through=2, session="claude-ProjectP",
            compose_token=None, attachments=None, attach=None, participants=None,
        ))
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            traodoi.cmd_join(SimpleNamespace(
                agent="antigravity", project=str(self.proj_p), session="antigravity-ProjectP",
                bind=False, auto_bind=False, full=False, peek=False, quiet=False,
                output_writer=None, command_prefix=None,
            ))
        cons_m2 = re.search(r"^TRAODOI_CONSENSUS_COMMAND=(.+)$", buf2.getvalue(), re.M)
        self.assertIsNotNone(cons_m2)
        self.assertNotIn("EncodedCommand", cons_m2.group(1))
        self.assertIn(" post ", cons_m2.group(1))
        self.assertIn(" --agree", cons_m2.group(1))
        ack_out = buf2.getvalue()
        ack_m = re.search(r"^TRAODOI_ACK_COMMAND=(.+)$", ack_out, re.M)
        self.assertIsNotNone(ack_m)
        self.assertIn(" ack ", ack_m.group(1))
        self.assertNotIn("EncodedCommand", ack_m.group(1))
        self.assertNotIn("powershell.exe", ack_out)

        # Subcommand 4 (report) + 5 (audit-read) + 6 (audit-discussion):
        r_dec = owner.prepare(self.proj_p, tid, "decision", body="CHỐT cho Antigravity",
                              plan="Antigravity", assignee="Antigravity",
                              participants=("claude", "antigravity"))
        owner.execute(r_dec, confirmation=r_dec["confirmation"])
        buf_rep = io.StringIO()
        with contextlib.redirect_stdout(buf_rep):
            traodoi.cmd_join(SimpleNamespace(
                agent="antigravity", project=str(self.proj_p), session="antigravity-ProjectP",
                bind=False, auto_bind=False, full=False, peek=False, quiet=False,
                output_writer=None, command_prefix=None,
            ))
        rep_out = buf_rep.getvalue()
        rep_cmd_m = re.search(r"^TRAODOI_REPORT_COMMAND=(.+)$", rep_out, re.M)
        rep_file_m = re.search(r"^TRAODOI_REPORT_FILE=(.+)$", rep_out, re.M)
        self.assertIsNotNone(rep_cmd_m)
        self.assertIsNotNone(rep_file_m)
        self.assertIn(" report ", rep_cmd_m.group(1))
        self.assertNotIn("EncodedCommand", rep_cmd_m.group(1))
        self.assertNotIn("powershell.exe", rep_out)
        self.assertNotIn("_POWERSHELL_COMMAND=", rep_out)

        # Audit N discussion: audit-read wake bubble + audit-discussion emit.
        r_disc = owner.prepare(self.proj_p, tid, "discussion", body="Audit N", audit_level=2,
                               participants=("claude", "antigravity"))
        owner.execute(r_disc, confirmation=r_disc["confirmation"])
        st = audit_mod.audit_state(traodoi._read_events(tid), "discussion")
        pkg = {"request": st["request"], "spec": st["request"], "artifacts": {}}
        dig = audit_mod.package_digest(pkg)
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "audit_round", "from": "app", "origin": st["origin"],
            "audit_round": 1, "cycle": 1, "attempt_id": "att-p1",
            "package": pkg, "input_digest": dig,
            "contexts": {
                "claude": {"session_id": "c-aud", "bootstrap_sha256": "a" * 64, "native_transcript_sha256": "b" * 64},
                "antigravity": {"session_id": "a-aud", "bootstrap_sha256": "c" * 64, "native_transcript_sha256": "d" * 64},
            },
        })
        st_live = audit_mod.audit_state(traodoi._read_events(tid), "discussion")
        task_agy = audit_mod.audit_task(st_live, "antigravity", "a-aud")
        from traodoi_audit_dispatch import AuditDispatcher
        adisp = AuditDispatcher(self.paths, core=traodoi)
        bubble = adisp._wake_bubble(self.proj_p, tid, task_agy)
        wake_path_m = re.search(r'"([^"]+\.txt)"', bubble)
        self.assertIsNotNone(wake_path_m)
        wake_path = Path(wake_path_m.group(1))
        p_hash = hashlib.sha256(bridge_mod.canonical_project(self.proj_p).encode("utf-8")).hexdigest()
        self.assertEqual(p_hash, wake_path.parent.name)
        self.assertEqual("antigravity_wake_instructions", wake_path.parent.parent.name)
        wake_txt = wake_path.read_text(encoding="utf-8")
        self.assertIn("TRAODOI_AUDIT_READ_COMMAND=", wake_txt)
        self.assertIn(" audit-read ", wake_txt)
        self.assertNotIn("TRAODOI_AUDIT_READ_POWERSHELL_COMMAND=", wake_txt)
        self.assertNotIn("EncodedCommand", wake_txt)

        buf_aud = io.StringIO()
        import traodoi_audit_discussion as aud_disc_mod
        with contextlib.redirect_stdout(buf_aud):
            aud_disc_mod.emit(
                traodoi,
                SimpleNamespace(thread=tid, agent="antigravity", project=str(self.proj_p), command_prefix=None),
                task_agy,
            )
        aud_out = buf_aud.getvalue()
        self.assertIn("TRAODOI_AUDIT_FINDINGS_CLEAN_COMMAND=", aud_out)
        self.assertIn(" audit-discussion ", aud_out)
        self.assertNotIn("_POWERSHELL_COMMAND=", aud_out)
        self.assertNotIn("EncodedCommand", aud_out)
        aud_file_m = re.search(r"^TRAODOI_AUDIT_FINDINGS_CLEAN_FILE=(.+)$", aud_out, re.M)
        self.assertIsNotNone(aud_file_m)
        self.assertEqual(self.home / "antigravity_drafts" / p_hash, Path(aud_file_m.group(1).strip()).parent)

    def test_p1_project_isolation_compose_token_dedup_legacy_compat_and_claude_codex_invariance(self):
        """P1(b)(c): P & Q draft/wake dirs disjoint, zero root writes, compose-token dedup, legacy command compatibility, and Claude/Codex byte-identical to d439ace."""
        import traodoi_autonomy as auto_mod
        owner = owner_mod.OwnerActions(traodoi)
        r_p = owner.prepare(self.proj_p, None, "new", body="Work P", discussion=True,
                            participants=("claude", "antigravity"))
        tid_p = owner.execute(r_p, confirmation=r_p["confirmation"])["thread"]
        r_q = owner.prepare(self.proj_q, None, "new", body="Work Q", discussion=True,
                            participants=("claude", "antigravity"))
        tid_q = owner.execute(r_q, confirmation=r_q["confirmation"])["thread"]
        bridge_mod.touch_app(self.paths, self.proj_p, tid_p, pid=os.getpid())
        bridge_mod.touch_app(self.paths, self.proj_q, tid_q, pid=os.getpid())
        p_hash = hashlib.sha256(bridge_mod.canonical_project(self.proj_p).encode("utf-8")).hexdigest()
        q_hash = hashlib.sha256(bridge_mod.canonical_project(self.proj_q).encode("utf-8")).hexdigest()
        self.assertNotEqual(p_hash, q_hash)

        # 1. Draft paths for P and Q live strictly inside their own per-project subfolders (never root ~/.traodoi).
        file_p = Path(traodoi._body_file(tid_p, "antigravity", "post", 1, session="antigravity-ProjectP", project=str(self.proj_p)))
        file_q = Path(traodoi._body_file(tid_q, "antigravity", "post", 1, session="antigravity-Project-Q", project=str(self.proj_q)))
        self.assertEqual(self.home / "antigravity_drafts" / p_hash, file_p.parent)
        self.assertEqual(self.home / "antigravity_drafts" / q_hash, file_q.parent)
        self.assertNotEqual(file_p.parent, file_q.parent)
        # Wake instruction files for P and Q are also isolated per project (canonical hash, case-insensitive on Windows).
        w_p = agy_mod.compact_antigravity_wake(self.paths, "wake P", operation="join", project=str(self.proj_p).upper() if os.name == "nt" else self.proj_p)
        w_q = agy_mod.compact_antigravity_wake(self.paths, "wake Q", operation="join", project=self.proj_q)
        self.assertIn(p_hash, w_p)
        self.assertIn(q_hash, w_q)
        self.assertNotIn(p_hash, w_q)
        # Real queue_antigravity_once wake instruction file also has direct argv compose+join (no EncodedCommand).
        agy_mod.touch_sidecar(self.paths, project=self.proj_p, agentapi_ready=True)
        join_direct = traodoi._agent_command([
            *traodoi._agent_command_prefix(SimpleNamespace(command_prefix=None), "antigravity"),
            "--home", str(self.home), "join", "--as", "antigravity",
            "--project", bridge_mod.canonical_project(self.proj_p), "--session", "antigravity-ProjectP",
        ], "antigravity")
        q_res = agy_mod.queue_antigravity_once(self.paths, self.proj_p, join_command=join_direct)
        self.assertEqual("QUEUED", q_res.status)
        wake_rec = bridge_mod.read_mapping(self.paths.antigravity_wake_file(self.proj_p))
        wake_file_m = re.search(r'"([^"]+\.txt)"', wake_rec["message"])
        self.assertIsNotNone(wake_file_m)
        wake_file_path = Path(wake_file_m.group(1))
        self.assertEqual(self.home / "antigravity_wake_instructions" / p_hash, wake_file_path.parent)
        wake_content = wake_file_path.read_text(encoding="utf-8")
        self.assertIn("TRAODOI_COMPOSE_COMMAND=", wake_content)
        self.assertIn("TRAODOI_JOIN_COMMAND=", wake_content)
        self.assertNotIn("EncodedCommand", wake_content)
        self.assertNotIn("powershell.exe", wake_content)
        self.assertEqual([], list(self.home.glob("reply-*.txt")))

        # Q's session cannot post into P's thread even if it points at a file.
        file_q.parent.mkdir(parents=True, exist_ok=True)
        file_q.write_text("Cross-project attempt", encoding="utf-8")
        with self.assertRaises(SystemExit):
            traodoi.cmd_post(SimpleNamespace(
                thread=tid_p, sender="antigravity", text=None, file=str(file_q),
                agree=False, discussion=False, reply_through=1, session="antigravity-Project-Q",
                compose_token=None, attachments=None, attach=None, participants=None,
            ))

        # 2. Compose token dedup + per-project draft folder under autonomy ON.
        auto_mod.set_enabled(str(self.home), str(self.proj_p), True)
        # First reply consumes user_reply_due so compose is needed for proactive follow-up.
        file_p.parent.mkdir(parents=True, exist_ok=True)
        file_p.write_text("First AGY reply", encoding="utf-8")
        traodoi.cmd_post(SimpleNamespace(
            thread=tid_p, sender="antigravity", text=None, file=str(file_p),
            agree=False, discussion=False, reply_through=1, session="antigravity-ProjectP",
            compose_token=None, attachments=None, attach=None, participants=None,
        ))
        buf_comp = io.StringIO()
        traodoi.cmd_compose(SimpleNamespace(
            agent="antigravity", project=str(self.proj_p), session="antigravity-ProjectP",
            output_writer=buf_comp.write, command_prefix=None,
        ))
        comp_out = buf_comp.getvalue()
        self.assertNotIn("EncodedCommand", comp_out)
        cf_m = re.search(r"^TRAODOI_REPLY_FILE=(.+)$", comp_out, re.M)
        cp_m = re.search(r"^TRAODOI_POST_COMMAND=(.+)$", comp_out, re.M)
        self.assertIsNotNone(cf_m)
        self.assertIsNotNone(cp_m)
        cfile = Path(cf_m.group(1).strip())
        self.assertEqual(self.home / "antigravity_drafts" / p_hash, cfile.parent)
        tok_m = re.search(r"--compose-token\s+([0-9a-f]+)", cp_m.group(1))
        self.assertIsNotNone(tok_m)
        cfile.write_text("Proactive AGY post", encoding="utf-8")
        traodoi.cmd_post(SimpleNamespace(
            thread=tid_p, sender="antigravity", text=None, file=str(cfile),
            agree=False, discussion=False, reply_through=2, session="antigravity-ProjectP",
            compose_token=tok_m.group(1), attachments=None, attach=None, participants=None,
        ))
        # Reusing the same compose token MUST be rejected (dedup preserved).
        with self.assertRaises(SystemExit):
            traodoi.cmd_post(SimpleNamespace(
                thread=tid_p, sender="antigravity", text=None, file=str(cfile),
                agree=False, discussion=False, reply_through=2, session="antigravity-ProjectP",
                compose_token=tok_m.group(1), attachments=None, attach=None, participants=None,
            ))

        # 3. Previously issued legacy -EncodedCommand post pointing to root <home>/reply-legacy.txt still succeeds cleanly!
        traodoi.cmd_post(SimpleNamespace(
            thread=tid_p, sender="claude", text="Need legacy compat reply", file=None,
            agree=False, discussion=False, reply_through=3, session="claude-ProjectP",
            compose_token=None, attachments=None, attach=None, participants=None,
        ))
        legacy_file = self.home / "reply-legacy-compat.txt"
        legacy_file.write_text("Trả lời từ lệnh cũ đang sống", encoding="utf-8")
        legacy_cmd = traodoi._shell_command([
            sys.executable, str(ROOT / "traodoi.py"), "--home", str(self.home),
            "post", tid_p, "--from", "antigravity", "--reply-through", "4",
            "--file", str(legacy_file), "--session", "antigravity-ProjectP",
        ])
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        if os.name == "nt":
            p_leg = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", legacy_cmd],
                capture_output=True, text=True, encoding="utf-8", timeout=25, env=clean_env,
            )
            self.assertEqual(0, p_leg.returncode, p_leg.stderr)
            self.assertIn("TRAODOI_POST_SAVED ", p_leg.stdout)
        else:
            p_leg = subprocess.run(legacy_cmd, shell=True, capture_output=True, text=True, encoding="utf-8", timeout=25, env=clean_env)
            self.assertEqual(0, p_leg.returncode, p_leg.stderr)
            self.assertIn("TRAODOI_POST_SAVED ", p_leg.stdout)

        # 4. Claude and Codex command & file outputs are 100% byte-identical to baseline commit d439ace!
        d439_sha = "d439aceab9537b3f21a4e26f2e90a7ec72218af6"
        try:
            archive = subprocess.check_output(
                ["git", "-C", str(ROOT), "archive", "--format=zip", d439_sha],
                stderr=subprocess.DEVNULL,
            )
        except (OSError, subprocess.CalledProcessError):
            archive = None
        if archive is not None:
            old_src = self.root / "src-d439"
            old_src.mkdir()
            with zipfile.ZipFile(io.BytesIO(archive)) as zf:
                zf.extractall(old_src)
            r_cx = owner.prepare(self.proj_q, None, "new", body="Compare CX", discussion=True,
                                 participants=("claude", "codex"))
            tid_cx = owner.execute(r_cx, confirmation=r_cx["confirmation"])["thread"]
            bridge_mod.touch_app(self.paths, self.proj_q, tid_cx, pid=os.getpid())
            probe = (
                "import argparse, io, json, sys\n"
                "from contextlib import redirect_stdout\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "import traodoi\n"
                "traodoi._set_bus(sys.argv[2])\n"
                "proj, tid = sys.argv[3], sys.argv[4]\n"
                "fixed_prefix = ['python.exe', 'C:/fixed/traodoi.py']\n"
                "out = {}\n"
                "for ag in ('claude', 'codex'):\n"
                "    out[ag + '_ctx'] = traodoi.autonomy_context(proj, ag, ag + '-s', command_prefix=fixed_prefix)\n"
                "    out[ag + '_body'] = traodoi._body_file(tid, ag, 'post', 1, session=ag + '-s')\n"
                "    out[ag + '_rep'] = traodoi._assigned_report_command(\n"
                "        argparse.Namespace(agent=ag, session=ag + '-s', project=proj, command_prefix=fixed_prefix),\n"
                "        tid, 1, 'done')\n"
                "print(json.dumps(out, ensure_ascii=False, sort_keys=True))\n"
            )
            res_old = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", "-c", probe, str(old_src), str(self.home), str(self.proj_q), tid_cx],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
            )
            res_new = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", "-c", probe, str(ROOT), str(self.home), str(self.proj_q), tid_cx],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=clean_env,
            )
            self.assertEqual(0, res_old.returncode, res_old.stderr)
            self.assertEqual(0, res_new.returncode, res_new.stderr)
            self.assertEqual(res_old.stdout, res_new.stdout)

    def test_f2_draft_dir_created_empty_on_emit_and_isolated_per_project(self):
        """F2 (P1): join/compose/audit-emit create ONLY empty per-project antigravity_drafts/<hash> dir; reader never creates/overwrites drafts; Q never creates P's dir."""
        import traodoi_autonomy as auto_mod
        owner = owner_mod.OwnerActions(traodoi)
        r_p = owner.prepare(self.proj_p, None, "new", body="F2 work P", discussion=True,
                            participants=("claude", "antigravity"))
        tid_p = owner.execute(r_p, confirmation=r_p["confirmation"])["thread"]
        r_q = owner.prepare(self.proj_q, None, "new", body="F2 work Q", discussion=True,
                            participants=("claude", "antigravity"))
        tid_q = owner.execute(r_q, confirmation=r_q["confirmation"])["thread"]
        bridge_mod.touch_app(self.paths, self.proj_p, tid_p, pid=os.getpid())
        bridge_mod.touch_app(self.paths, self.proj_q, tid_q, pid=os.getpid())
        p_hash = hashlib.sha256(bridge_mod.canonical_project(self.proj_p).encode("utf-8")).hexdigest()
        q_hash = hashlib.sha256(bridge_mod.canonical_project(self.proj_q).encode("utf-8")).hexdigest()
        dir_p = self.home / "antigravity_drafts" / p_hash
        dir_q = self.home / "antigravity_drafts" / q_hash

        # 1. Pure naming (_body_file / _report_file) and peek=True MUST NOT create any draft directory or file.
        named_p = Path(traodoi._body_file(tid_p, "antigravity", "post", 1, session="antigravity-ProjectP", project=str(self.proj_p)))
        self.assertEqual(dir_p, named_p.parent)
        self.assertFalse(dir_p.exists())
        self.assertFalse(dir_q.exists())
        buf_peek = io.StringIO()
        with contextlib.redirect_stdout(buf_peek):
            traodoi.cmd_read(SimpleNamespace(
                agent="antigravity", project=str(self.proj_p), session="antigravity-ProjectP",
                thread=tid_p, full=False, peek=True, quiet=False,
                output_writer=None, command_prefix=None,
            ))
        self.assertFalse(dir_p.exists())
        self.assertFalse(dir_q.exists())

        # 2. Claude join MUST NOT create antigravity_drafts/ at all.
        buf_cl = io.StringIO()
        with contextlib.redirect_stdout(buf_cl):
            traodoi.cmd_join(SimpleNamespace(
                agent="claude", project=str(self.proj_p), session="claude-ProjectP",
                bind=False, auto_bind=False, full=False, peek=False, quiet=False,
                output_writer=None, command_prefix=None,
            ))
        self.assertFalse((self.home / "antigravity_drafts").exists())

        # 3. Antigravity join on Q creates ONLY dir_q (empty!), NEVER creates dir_p or any draft file!
        buf_jq = io.StringIO()
        with contextlib.redirect_stdout(buf_jq):
            traodoi.cmd_join(SimpleNamespace(
                agent="antigravity", project=str(self.proj_q), session="antigravity-Project-Q",
                bind=False, auto_bind=False, full=False, peek=False, quiet=False,
                output_writer=None, command_prefix=None,
            ))
        self.assertIn("TRAODOI_REPLY_FILE=", buf_jq.getvalue())
        self.assertTrue(dir_q.is_dir())
        self.assertEqual([], list(dir_q.iterdir()))
        self.assertFalse(dir_p.exists())

        # 4. Antigravity join on P creates dir_p (empty!), and writing directly without mkdir succeeds;
        #    a re-read never overwrites an existing draft file.
        buf_jp = io.StringIO()
        with contextlib.redirect_stdout(buf_jp):
            traodoi.cmd_join(SimpleNamespace(
                agent="antigravity", project=str(self.proj_p), session="antigravity-ProjectP",
                bind=False, auto_bind=False, full=False, peek=False, quiet=False,
                output_writer=None, command_prefix=None,
            ))
        reply_m = re.search(r"^TRAODOI_REPLY_FILE=(.+)$", buf_jp.getvalue(), re.M)
        self.assertIsNotNone(reply_m)
        reply_p = Path(reply_m.group(1).strip())
        self.assertEqual(dir_p, reply_p.parent)
        self.assertTrue(dir_p.is_dir())
        self.assertEqual([], list(dir_p.iterdir()))
        reply_p.write_text("Existing AGY draft", encoding="utf-8")
        traodoi.cmd_post(SimpleNamespace(
            thread=tid_p, sender="antigravity", text=None, file=str(reply_p),
            agree=False, discussion=False, reply_through=1, session="antigravity-ProjectP",
            compose_token=None, attachments=None, attach=None, participants=None,
        ))
        self.assertEqual("Existing AGY draft", reply_p.read_text(encoding="utf-8"))

        # 5. Remove dir_p & dir_q; compose for Q creates ONLY dir_q (empty!), NOT dir_p.
        shutil.rmtree(self.home / "antigravity_drafts")
        self.assertFalse(dir_p.exists())
        self.assertFalse(dir_q.exists())
        # First reply on Q so compose can grant proactive turn under autonomy ON.
        dir_q_tmp = self.root / "q-first.txt"
        dir_q_tmp.write_text("First Q reply", encoding="utf-8")
        traodoi.cmd_post(SimpleNamespace(
            thread=tid_q, sender="antigravity", text=None, file=str(dir_q_tmp),
            agree=False, discussion=False, reply_through=1, session="antigravity-Project-Q",
            compose_token=None, attachments=None, attach=None, participants=None,
        ))
        auto_mod.set_enabled(str(self.home), str(self.proj_q), True)
        buf_cq = io.StringIO()
        traodoi.cmd_compose(SimpleNamespace(
            agent="antigravity", project=str(self.proj_q), session="antigravity-Project-Q",
            output_writer=buf_cq.write, command_prefix=None,
        ))
        self.assertIn("TRAODOI_REPLY_FILE=", buf_cq.getvalue())
        self.assertTrue(dir_q.is_dir())
        self.assertEqual([], list(dir_q.iterdir()))
        self.assertFalse(dir_p.exists())

        # 6. Compose for P creates dir_p (empty!).
        auto_mod.set_enabled(str(self.home), str(self.proj_p), True)
        buf_cp = io.StringIO()
        traodoi.cmd_compose(SimpleNamespace(
            agent="antigravity", project=str(self.proj_p), session="antigravity-ProjectP",
            output_writer=buf_cp.write, command_prefix=None,
        ))
        self.assertIn("TRAODOI_REPLY_FILE=", buf_cp.getvalue())
        self.assertTrue(dir_p.is_dir())
        self.assertEqual([], list(dir_p.iterdir()))

    def test_n5b_agy_readiness_warns_foreign_same_home_claude_hooks_without_mutating(self):
        """N5-b: agy-readiness surfaces foreign same-home TraoDoi Claude hooks in warnings without modifying settings.json."""
        src_dir = self.root / "foreign-src"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "traodoi.py").write_text("# foreign source\n", encoding="utf-8")
        (src_dir / "traodoi_version.py").write_text('VERSION = "4.1.0"\n', encoding="utf-8")

        app_dir = self.root / "Local" / "TraoDoi" / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        exe_path = app_dir / "TraoDoi.exe"
        exe_path.write_bytes(b"exe")
        (app_dir / "runtime-manifest.json").write_text(
            json.dumps({"version": "4.1.0", "build_id": "b1", "files": {}}), encoding="utf-8",
        )

        settings_path = self.root / "claude-settings.json"
        foreign_entries = {
            ev: {
                "type": "command",
                "command": r"C:\py314\Scripts\python.exe",
                "args": [str(src_dir / "traodoi.py"), "--home", str(self.home), "hook"],
            }
            for ev in ("SessionStart", "Stop", "UserPromptSubmit", "PreToolUse")
        }
        owned_entries = {
            ev: {
                "type": "command",
                "command": str(exe_path),
                "args": ["--home", str(self.home), "hook"],
            }
            for ev in ("SessionStart", "Stop", "UserPromptSubmit", "PreToolUse")
        }
        other_home_entry = {
            "type": "command",
            "command": r"C:\py314\Scripts\python.exe",
            "args": [str(src_dir / "traodoi.py"), "--home", str(self.root / "other-home"), "hook"],
        }
        non_traodoi_entry = {
            "type": "command",
            "command": r"C:\py314\Scripts\python.exe",
            "args": [str(src_dir / "other_script.py"), "--home", str(self.home), "hook"],
        }
        settings_obj = {
            "hooks": {
                ev: [
                    {"hooks": [foreign_entries[ev], owned_entries[ev]]},
                    *([{"hooks": [other_home_entry, non_traodoi_entry]}] if ev == "SessionStart" else []),
                ]
                for ev in ("SessionStart", "Stop", "UserPromptSubmit", "PreToolUse")
            },
        }
        before_bytes = json.dumps(settings_obj, ensure_ascii=False, indent=2).encode("utf-8")
        settings_path.write_bytes(before_bytes)

        # Configure valid READY sidecar permissions so blockers == [] and ready == True.
        cfg_dir = self.root / "gemini-config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        import install as installer
        import traodoi_antigravity as agy_mod
        cmd = installer.command_spec(exe_path, self.home)
        sc_id = installer.standalone_sidecar_id(self.home, self.proj_p)
        ready_perms = agy_mod.antigravity_ready_permissions(self.home, self.proj_p)
        sc_dir = cfg_dir / "sidecars" / sc_id
        sc_dir.mkdir(parents=True, exist_ok=True)
        (sc_dir / "sidecar.json").write_text(
            json.dumps(installer.antigravity_sidecar_spec(cmd, project=str(self.proj_p))),
            encoding="utf-8",
        )
        (cfg_dir / "config.json").write_text(
            json.dumps({
                "sidecars": {
                    sc_id: {
                        "enabled": True,
                        "projectId": "managed-n5b",
                        "resolvedPermissions": {
                            "workspaceUris": ready_perms["workspace_uris"],
                            "accessGrants": ready_perms["access_grants"],
                        },
                    },
                },
            }),
            encoding="utf-8",
        )
        proj_cfg_dir = cfg_dir / "projects"
        proj_cfg_dir.mkdir(parents=True, exist_ok=True)
        (proj_cfg_dir / "managed-n5b.json").write_text(
            json.dumps({
                "id": "managed-n5b",
                "name": sc_id,
                "projectResources": {"resources": [{"folderUri": ready_perms["workspace_uris"][0]}]},
                "sidecar": {"sidecarId": sc_id},
                "permissionGrants": {"permissionGrants": {"allow": ready_perms["access_grants"]}},
            }),
            encoding="utf-8",
        )

        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            rc = traodoi.main([
                "--home", str(self.home), "agy-readiness",
                "--project", str(self.proj_p),
                "--claude-settings", str(settings_path),
                "--config-dir", str(cfg_dir),
            ])
        self.assertEqual(0, rc, out.getvalue())
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ready"])
        self.assertEqual([], payload["blockers"])
        warnings = payload["warnings"]
        self.assertEqual(4, len(warnings), warnings)
        self.assertEqual(
            {"PreToolUse", "SessionStart", "Stop", "UserPromptSubmit"},
            {w["event"] for w in warnings},
        )
        for w in warnings:
            self.assertEqual("duplicate_foreign_claude_hook", w["kind"])
            self.assertEqual(str(settings_path), w["settings_path"])
            self.assertEqual(str(src_dir / "traodoi.py"), w["target"])
        # Read-only guarantee: settings.json must remain byte-unchanged.
        self.assertEqual(before_bytes, settings_path.read_bytes())

    def test_n5c_remove_standalone_sidecar_cli_backup_restore_and_r5_unblock(self):
        """N5-c: fail-closed standalone sidecar removal CLI with reversible backup manifest, R5 hint, and README contract."""
        from contextlib import redirect_stdout
        import install as installer
        import traodoi_autonomy as auto_mod

        cfg_dir = self.root / "gemini-n5c"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "sidecars" / "foreign-sidecar").mkdir(parents=True, exist_ok=True)
        (cfg_dir / "sidecars" / "foreign-sidecar" / "sidecar.json").write_text(
            json.dumps({"name": "foreign"}), encoding="utf-8",
        )
        proj_cfg_dir = cfg_dir / "projects"
        proj_cfg_dir.mkdir(parents=True, exist_ok=True)
        managed_proj_file = proj_cfg_dir / "orphan-managed.json"
        managed_proj_bytes = json.dumps({"id": "orphan-managed", "name": "platform-created"}).encode("utf-8")
        managed_proj_file.write_bytes(managed_proj_bytes)

        other_home = self.root / "other-home-n5c"
        other_home.mkdir(parents=True, exist_ok=True)
        exe_path = self.root / "Local" / "TraoDoi" / "app" / "TraoDoi.exe"
        exe_path.parent.mkdir(parents=True, exist_ok=True)
        exe_path.write_bytes(b"exe")

        # Seed standalone sidecar for self.home AND a second one for other_home.
        cmd_self = installer.command_spec(exe_path, self.home)
        sc_self = installer.standalone_sidecar_id(self.home, self.proj_p)
        sc_self_dir = cfg_dir / "sidecars" / sc_self
        sc_self_dir.mkdir(parents=True, exist_ok=True)
        sc_self_bytes = (json.dumps(installer.antigravity_sidecar_spec(cmd_self, project=str(self.proj_p)), indent=2) + "\n").encode("utf-8")
        (sc_self_dir / "sidecar.json").write_bytes(sc_self_bytes)

        cmd_other = installer.command_spec(exe_path, other_home)
        sc_other = installer.standalone_sidecar_id(other_home, self.proj_p)
        sc_other_dir = cfg_dir / "sidecars" / sc_other
        sc_other_dir.mkdir(parents=True, exist_ok=True)
        sc_other_bytes = (json.dumps(installer.antigravity_sidecar_spec(cmd_other, project=str(self.proj_p)), indent=2) + "\n").encode("utf-8")
        (sc_other_dir / "sidecar.json").write_bytes(sc_other_bytes)

        (cfg_dir / "config.json").write_text(
            json.dumps({
                "theme": "keep-me",
                "sidecars": {
                    sc_self: {"enabled": True, "projectId": "orphan-managed"},
                    sc_other: {"enabled": True, "projectId": "other-managed"},
                    "foreign-sidecar": {"enabled": True},
                },
            }, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        # 1. R5 downgrade gate blocks <4.1.0 and hints exact agy-plugin commands.
        with self.assertRaises(installer.InstallError) as r5_exc:
            installer._require_safe_downgrade_target(
                self.home, (4, 0, 9), config_dir=cfg_dir, projects=[self.proj_p],
            )
        self.assertEqual("r5_downgrade_blocked", r5_exc.exception.code)
        self.assertIn("agy-plugin --rollback", str(r5_exc.exception))
        self.assertIn("agy-plugin --remove-sidecar", str(r5_exc.exception))

        # 2. Fail-closed checks: foreign ID, wrong home, nonexistent ID, conflicting flags, active AGY work.
        with self.assertRaises(installer.InstallError):
            installer.remove_antigravity_sidecar("foreign-sidecar", home=self.home, config_dir=cfg_dir)
        with self.assertRaises(installer.InstallError):
            installer.remove_antigravity_sidecar(sc_other, home=self.home, config_dir=cfg_dir)
        with self.assertRaises(installer.InstallError):
            installer.remove_antigravity_sidecar("traodoi-bridge-000000000000", home=self.home, config_dir=cfg_dir)
        with self.assertRaises(SystemExit):
            traodoi.main([
                "--home", str(self.home), "agy-plugin",
                "--rollback", "a.json", "--remove-sidecar", sc_self,
            ])

        # Active AGY work must block sidecar removal until closed.
        paths = bridge_mod.RuntimePaths(self.home)
        owner = owner_mod.OwnerActions(traodoi)
        bridge_mod.touch_app(paths, self.proj_p, "", pid=os.getpid())
        for agent in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths, agent, self.proj_p, f"{agent}-n5c")
        req_open = owner.prepare(self.proj_p, None, "new", body="AGY open", participants=("claude", "antigravity"))
        self.assertEqual("saved", owner.execute(req_open, confirmation=req_open["confirmation"])["status"])
        tid = req_open["thread"]
        with self.assertRaises(installer.InstallError):
            installer.remove_antigravity_sidecar(sc_self, home=self.home, config_dir=cfg_dir)
        self.assertTrue(sc_self_dir.is_dir())

        # Close the AGY work so policy guard restores cleanly.
        req_close = owner.prepare(self.proj_p, tid, "close")
        self.assertEqual("saved", owner.execute(req_close, confirmation=req_close["confirmation"])["status"])

        # 3. Run product CLI: agy-plugin --remove-sidecar <id>
        bdir = self.root / "sidecar-remove-backup"
        out = io.StringIO()
        with redirect_stdout(out):
            rc = traodoi.main([
                "--home", str(self.home), "agy-plugin",
                "--remove-sidecar", sc_self,
                "--config-dir", str(cfg_dir),
                "--backup-dir", str(bdir),
            ])
        self.assertEqual(0, rc, out.getvalue())
        res = json.loads(out.getvalue())
        self.assertTrue(res["removed"])
        self.assertTrue(res["sidecar_dir_removed"])
        self.assertTrue(res["config_key_removed"])
        manifest_path = Path(res["backup_manifest"])
        self.assertTrue(manifest_path.is_file())
        self.assertFalse(sc_self_dir.exists())

        # Foreign sidecar, other-home sidecar, unrelated keys, and platform managed project remain untouched!
        self.assertEqual(sc_other_bytes, (sc_other_dir / "sidecar.json").read_bytes())
        self.assertTrue((cfg_dir / "sidecars" / "foreign-sidecar" / "sidecar.json").is_file())
        self.assertEqual(managed_proj_bytes, managed_proj_file.read_bytes())
        after_cfg = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual("keep-me", after_cfg["theme"])
        self.assertNotIn(sc_self, after_cfg["sidecars"])
        self.assertIn(sc_other, after_cfg["sidecars"])
        self.assertIn("foreign-sidecar", after_cfg["sidecars"])

        # R5 blockers are now empty for self.home even with the orphaned platform managed project file!
        blockers = auto_mod.antigravity_downgrade_blockers(self.home, config_dir=cfg_dir, projects=[self.proj_p])
        self.assertFalse(auto_mod.has_downgrade_blockers(blockers), blockers)
        installer._require_safe_downgrade_target(self.home, (4, 0, 9), config_dir=cfg_dir, projects=[self.proj_p])

        # 4. Reversibility: add a post-removal user edit to config.json, then roll back via manifest.
        after_cfg["postRemovalKey"] = "preserve-me"
        (cfg_dir / "config.json").write_text(json.dumps(after_cfg, indent=2) + "\n", encoding="utf-8")
        out_rb = io.StringIO()
        with redirect_stdout(out_rb):
            rc_rb = traodoi.main([
                "--home", str(self.home), "agy-plugin",
                "--rollback", str(manifest_path),
            ])
        self.assertEqual(0, rc_rb, out_rb.getvalue())
        self.assertTrue(sc_self_dir.is_dir())
        self.assertEqual(sc_self_bytes, (sc_self_dir / "sidecar.json").read_bytes())
        restored_cfg = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual("preserve-me", restored_cfg["postRemovalKey"])
        self.assertEqual({"enabled": True, "projectId": "orphan-managed"}, restored_cfg["sidecars"][sc_self])
        self.assertIn(sc_other, restored_cfg["sidecars"])
        self.assertIn("foreign-sidecar", restored_cfg["sidecars"])

        # 5. README documents upgrade path and platform-owned managed projects.
        readme = (Path(__file__).resolve().parent / "README.md").read_text(encoding="utf-8")
        self.assertIn("Nâng cấp khi có trạng thái Antigravity", readme)
        self.assertIn("agy-plugin --rollback", readme)
        self.assertIn("agy-plugin --remove-sidecar", readme)
        self.assertIn("~/.gemini/config/projects/", readme)

    def test_n5d_duplicate_claude_hooks_macos_owned_predicate_and_import_fallback(self):
        """N5-d: macOS legacy/bundle hooks are owned (not warned), foreign same-home source hooks are warned, import failure returns []."""
        from unittest.mock import patch
        import install_mac_app
        import traodoi_autonomy as auto_mod

        mac_home = "/Users/alice/.traodoi"
        other_mac_home = "/Users/alice/.traodoi-other"
        settings_path = self.root / "mac-claude-settings.json"

        mac_legacy_hook = {
            "type": "command",
            "command": "/Library/Frameworks/Python.framework/Versions/3.14/bin/python3",
            "args": ["/Users/alice/Library/Application Support/TraoDoi/app/traodoi.py", "--home", mac_home, "hook"],
        }
        mac_bundle_hook = {
            "type": "command",
            "command": f"/Applications/{install_mac_app.BUNDLE_NAME}/Contents/MacOS/TraoDoi",
            "args": ["--home", mac_home, "hook"],
        }
        mac_foreign_source = {
            "type": "command",
            "command": "/usr/local/bin/python3",
            "args": ["/Users/alice/code/traodoi/traodoi.py", "--home", mac_home, "hook"],
        }
        mac_foreign_source_listen = {
            "type": "command",
            "command": "/opt/homebrew/bin/python3.14",
            "args": ["/Users/alice/dev/traodoi.py", "--home", mac_home, "hook", "--listen"],
        }
        mac_different_home = {
            "type": "command",
            "command": "/usr/local/bin/python3",
            "args": ["/Users/alice/code/traodoi/traodoi.py", "--home", other_mac_home, "hook"],
        }
        mac_other_script = {
            "type": "command",
            "command": "/usr/local/bin/python3",
            "args": ["/Users/alice/code/traodoi/other.py", "--home", mac_home, "hook"],
        }

        settings_bytes = json.dumps({
            "hooks": {
                "SessionStart": [{"hooks": [mac_legacy_hook, mac_bundle_hook, mac_foreign_source, mac_different_home, mac_other_script]}],
                "Stop": [{"hooks": [mac_bundle_hook, mac_foreign_source_listen]}],
            },
        }, ensure_ascii=False, indent=2).encode("utf-8")
        settings_path.write_bytes(settings_bytes)

        # 1. Explicit injected macOS predicate: legacy + bundle owned hooks excluded; foreign same-home source hooks warned; different-home/other-script excluded.
        warnings_injected = auto_mod.check_duplicate_claude_hooks(
            mac_home, claude_settings=settings_path, owned=install_mac_app.owned_hook,
        )
        self.assertEqual(2, len(warnings_injected), warnings_injected)
        self.assertEqual(
            [("SessionStart", mac_foreign_source["args"][0]), ("Stop", mac_foreign_source_listen["args"][0])],
            [(w["event"], w["target"]) for w in warnings_injected],
        )
        for item in warnings_injected:
            self.assertEqual("duplicate_foreign_claude_hook", item["kind"])
            self.assertEqual(str(settings_path), item["settings_path"])

        # 2. Platform selector for darwin automatically resolves install_mac_app.owned_hook.
        warnings_darwin = auto_mod.check_duplicate_claude_hooks(
            mac_home, claude_settings=settings_path, platform_name="darwin",
        )
        self.assertEqual(warnings_injected, warnings_darwin)

        # 3. Clean Mac install (only legacy + bundle hooks) produces zero warnings.
        clean_settings = self.root / "mac-claude-clean.json"
        clean_settings.write_text(
            json.dumps({"hooks": {"SessionStart": [{"hooks": [mac_legacy_hook]}], "Stop": [{"hooks": [mac_bundle_hook]}]}}),
            encoding="utf-8",
        )
        self.assertEqual(
            [],
            auto_mod.check_duplicate_claude_hooks(mac_home, claude_settings=clean_settings, platform_name="darwin"),
        )

        # 4. Import failure for macOS predicate module returns [] safely without raising.
        with patch.dict(sys.modules, {"install_mac_app": None}):
            self.assertEqual(
                [],
                auto_mod.check_duplicate_claude_hooks(mac_home, claude_settings=settings_path, platform_name="darwin"),
            )

        # Read-only guarantee.
        self.assertEqual(settings_bytes, settings_path.read_bytes())

    def test_n6a_chot_plan_and_assignee_choices_and_backend_fail_closed(self):
        """N6-a: CHỐT plan/assignee choices & defaults follow group; backend fails closed on out-of-group plan or assignee."""
        import traodoi_owner as owner_mod

        # 1. Choice lists and defaults across all 4 valid groups.
        self.assertEqual(
            ("Claude", "Antigravity", "Kết hợp cả hai", "Tôi tự quyết"),
            owner_mod.decision_plan_choices(("claude", "antigravity")),
        )
        self.assertEqual("Claude", owner_mod.default_decision_plan(("claude", "antigravity")))
        self.assertEqual(
            ("Claude", "Antigravity", "Claude + Antigravity", "Cả nhóm", "Chưa giao - chỉ ghi nhận"),
            owner_mod.decision_assignee_choices(("claude", "antigravity")),
        )
        self.assertEqual("Claude", owner_mod.default_decision_assignee(("claude", "antigravity")))

        # Legacy Claude + Codex preserves existing Codex-first choices & defaults.
        self.assertEqual(
            ("Codex", "Claude", "Kết hợp cả hai", "Tôi tự quyết"),
            owner_mod.decision_plan_choices(("claude", "codex")),
        )
        self.assertEqual("Codex", owner_mod.default_decision_plan(("claude", "codex")))
        self.assertEqual(
            ("Codex", "Claude", "Cả hai", "Cả nhóm", "Chưa giao - chỉ ghi nhận"),
            owner_mod.decision_assignee_choices(("claude", "codex")),
        )
        self.assertEqual("Codex", owner_mod.default_decision_assignee(("claude", "codex")))

        # Codex + Antigravity
        self.assertEqual(
            ("Codex", "Antigravity", "Kết hợp cả hai", "Tôi tự quyết"),
            owner_mod.decision_plan_choices(("codex", "antigravity")),
        )
        self.assertEqual("Codex", owner_mod.default_decision_plan(("codex", "antigravity")))
        self.assertEqual(
            ("Codex", "Antigravity", "Codex + Antigravity", "Cả nhóm", "Chưa giao - chỉ ghi nhận"),
            owner_mod.decision_assignee_choices(("codex", "antigravity")),
        )
        self.assertEqual("Codex", owner_mod.default_decision_assignee(("codex", "antigravity")))

        # 3-agent group
        self.assertEqual(
            ("Claude", "Codex", "Antigravity", "Kết hợp cả ba", "Tôi tự quyết"),
            owner_mod.decision_plan_choices(("claude", "codex", "antigravity")),
        )
        self.assertEqual("Claude", owner_mod.default_decision_plan(("claude", "codex", "antigravity")))
        self.assertEqual(
            ("Claude", "Codex", "Antigravity", "Cả hai", "Claude + Antigravity",
             "Codex + Antigravity", "Cả ba", "Cả nhóm", "Chưa giao - chỉ ghi nhận"),
            owner_mod.decision_assignee_choices(("claude", "codex", "antigravity")),
        )
        self.assertEqual("Claude", owner_mod.default_decision_assignee(("claude", "codex", "antigravity")))

        # 2. Backend fail-closed validation on C+A, C+X, and 3-agent works.
        paths = bridge_mod.RuntimePaths(self.home)
        owner = owner_mod.OwnerActions(traodoi)
        bridge_mod.touch_app(paths, self.proj_p, "", pid=os.getpid())
        for agent in agents_mod.AI_AGENTS:
            bridge_mod.bind_session(paths, agent, self.proj_p, f"{agent}-n6a")

        # 2a. Claude + Antigravity work
        req_ca = owner.prepare(self.proj_p, None, "new", body="CA N6a", participants=("claude", "antigravity"))
        self.assertEqual("saved", owner.execute(req_ca, confirmation=req_ca["confirmation"])["status"])
        tid_ca = req_ca["thread"]

        # Omitted plan/assignee defaults to Claude/Claude
        dec_ca_default = owner.prepare(self.proj_p, tid_ca, "decision", body="Default CA")
        self.assertEqual("Claude", dec_ca_default["payload"]["plan"])
        self.assertEqual("Claude", dec_ca_default["payload"]["doer"])

        # Out-of-group plan or assignee MUST be rejected fail-closed
        for bad_plan in ("Codex", "Kết hợp cả ba"):
            with self.assertRaises(ValueError):
                owner.prepare(self.proj_p, tid_ca, "decision", body="Bad plan", plan=bad_plan, assignee="Claude")
            with self.assertRaises(ValueError):
                owner_mod.decision_payload("Bad plan", bad_plan, "Claude", {"text": "", "enabled": False},
                                           participants=("claude", "antigravity"))
        for bad_assignee in ("Codex", "Cả hai", "Codex + Antigravity", "Cả ba"):
            with self.assertRaises(ValueError):
                owner.prepare(self.proj_p, tid_ca, "decision", body="Bad assignee", plan="Claude", assignee=bad_assignee)
            with self.assertRaises(ValueError):
                owner_mod.decision_payload("Bad assignee", "Claude", bad_assignee, {"text": "", "enabled": False},
                                           participants=("claude", "antigravity"))

        # Valid C+A combinations succeed
        for good_plan in ("Claude", "Antigravity", "Kết hợp cả hai", "Tôi tự quyết"):
            req_ok = owner.prepare(self.proj_p, tid_ca, "decision", body="OK CA", plan=good_plan, assignee="Cả nhóm")
            self.assertEqual(good_plan, req_ok["payload"]["plan"])
            self.assertEqual(["claude", "antigravity"], req_ok["payload"]["assignees"])

        # 2b. Claude + Codex work
        req_cx = owner.prepare(self.proj_p, None, "new", body="CX N6a", participants=("claude", "codex"))
        self.assertEqual("saved", owner.execute(req_cx, confirmation=req_cx["confirmation"])["status"])
        tid_cx = req_cx["thread"]
        dec_cx_default = owner.prepare(self.proj_p, tid_cx, "decision", body="Default CX")
        self.assertEqual("Codex", dec_cx_default["payload"]["plan"])
        self.assertEqual("Codex", dec_cx_default["payload"]["doer"])
        for bad_plan in ("Antigravity", "Kết hợp cả ba"):
            with self.assertRaises(ValueError):
                owner.prepare(self.proj_p, tid_cx, "decision", body="Bad CX plan", plan=bad_plan, assignee="Codex")

        # 2c. 3-agent work
        req_3 = owner.prepare(self.proj_p, None, "new", body="3A N6a", participants=("claude", "codex", "antigravity"))
        self.assertEqual("saved", owner.execute(req_3, confirmation=req_3["confirmation"])["status"])
        tid_3 = req_3["thread"]
        dec_3_default = owner.prepare(self.proj_p, tid_3, "decision", body="Default 3A")
        self.assertEqual("Claude", dec_3_default["payload"]["plan"])
        self.assertEqual("Claude", dec_3_default["payload"]["doer"])
        with self.assertRaises(ValueError):
            owner.prepare(self.proj_p, tid_3, "decision", body="Bad 3A plan", plan="Kết hợp cả hai", assignee="Cả ba")
        dec_3_ok = owner.prepare(self.proj_p, tid_3, "decision", body="OK 3A", plan="Kết hợp cả ba", assignee="Cả nhóm")
        self.assertEqual("Kết hợp cả ba", dec_3_ok["payload"]["plan"])
        self.assertEqual(["claude", "codex", "antigravity"], dec_3_ok["payload"]["assignees"])

    def test_n6b_launch_mode_ui_filter_and_backend_rejection(self):
        """N6-b: Phiên combobox choices filter by group while backend continues rejecting out-of-group launch modes."""
        from traodoi_launch_dispatch import DESKTOP_LAUNCH_MODES, desktop_launch_modes_for_group
        import traodoi_owner as owner_mod

        ca_labels = tuple(label for label, _ in desktop_launch_modes_for_group(("claude", "antigravity")))
        self.assertEqual(
            ("Phiên hiện tại", "Claude mới", "Antigravity mới", "Claude + Antigravity mới"),
            ca_labels,
        )
        for forbidden in ("Codex mới", "Cả hai mới", "Codex + Antigravity mới", "Cả ba mới"):
            self.assertNotIn(forbidden, ca_labels)

        cx_labels = tuple(label for label, _ in desktop_launch_modes_for_group(("claude", "codex")))
        self.assertEqual(
            ("Phiên hiện tại", "Claude mới", "Codex mới", "Cả hai mới"),
            cx_labels,
        )

        xa_labels = tuple(label for label, _ in desktop_launch_modes_for_group(("codex", "antigravity")))
        self.assertEqual(
            ("Phiên hiện tại", "Codex mới", "Antigravity mới", "Codex + Antigravity mới"),
            xa_labels,
        )

        all_labels = tuple(label for label, _ in desktop_launch_modes_for_group(("claude", "codex", "antigravity")))
        self.assertEqual(tuple(label for label, _ in DESKTOP_LAUNCH_MODES), all_labels)

        # Backend still rejects out-of-group launch_mode for C+A and C+X.
        owner = owner_mod.OwnerActions(traodoi)
        for bad_mode in ("codex", "both", "codex+antigravity", "all"):
            with self.assertRaises(ValueError):
                owner.prepare(
                    self.proj_p, None, "new", body="Bad launch CA",
                    launch_mode=bad_mode, participants=("claude", "antigravity"),
                )
        for bad_mode in ("antigravity", "claude+antigravity", "codex+antigravity", "all"):
            with self.assertRaises(ValueError):
                owner.prepare(
                    self.proj_p, None, "new", body="Bad launch CX",
                    launch_mode=bad_mode, participants=("claude", "codex"),
                )

    def test_n7a_full_access_enable_approval_antidowngrade_readiness_and_disable(self):
        """N7-a: full-access 17 grants, single workspace_uris, approval hash, anti-downgrade guard, readiness, auto-enable pref, and clean disable."""
        import install as installer
        import traodoi_autonomy as auto_mod

        # 1. Auto-enable preference defaults OFF and blocks non-desktop source.
        self.assertFalse(installer.read_antigravity_auto_enable(self.home)["enabled"])
        with self.assertRaises(installer.InstallError):
            installer.write_antigravity_auto_enable(self.home, True, source="telegram")
        self.assertTrue(installer.write_antigravity_auto_enable(self.home, True, source="desktop")["enabled"])
        self.assertTrue(installer.read_antigravity_auto_enable(self.home)["enabled"])
        self.assertFalse(installer.write_antigravity_auto_enable(self.home, False, source="desktop")["enabled"])

        # 2. Fail-closed before ANY disk mutation when path is rejected (spaces on Windows, parens on POSIX).
        bad_exe = self.root / ("Path With Space" if os.name == "nt" else "Path(bad)") / "TraoDoi.exe"
        bad_exe.parent.mkdir(parents=True, exist_ok=True)
        bad_exe.write_bytes(b"exe")
        cfg_dir = self.root / "gemini-n7a"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        orig_cfg = json.dumps({"theme": "keep-n7a"}, indent=2).encode("utf-8")
        (cfg_dir / "config.json").write_bytes(orig_cfg)
        clean_proj = self.root / "proj_clean_n7a"
        clean_proj.mkdir(parents=True, exist_ok=True)
        bad_cmd = installer.command_spec(bad_exe, self.home)
        with self.assertRaises(installer.InstallError):
            installer.enable_antigravity_for_project(bad_cmd, str(clean_proj), config_dir=str(cfg_dir), full_access=True)
        self.assertFalse((clean_proj / ".agents").exists())
        self.assertFalse((cfg_dir / "sidecars").exists())
        self.assertEqual(orig_cfg, (cfg_dir / "config.json").read_bytes())

        # 3. Non-desktop enable is rejected fail-closed.
        app_dir = self.root / "Local" / "TraoDoi" / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        exe_path = app_dir / "TraoDoi.exe"
        exe_path.write_bytes(b"exe")
        (app_dir / "runtime-manifest.json").write_text(
            json.dumps({"version": "4.1.1", "build_id": "b7", "files": {}}), encoding="utf-8",
        )
        cmd = installer.command_spec(exe_path, self.home)
        with self.assertRaises(installer.InstallError):
            installer.enable_antigravity_for_project(cmd, str(clean_proj), config_dir=str(cfg_dir), source="telegram")

        # 4. Enable with full_access=True writes plugin + sidecar (17 grants, single workspace_uris) + fixed backup + approval hash.
        sc_id = installer.standalone_sidecar_id(self.home, clean_proj)
        polls = []
        proj_cfg_dir = cfg_dir / "projects"
        proj_cfg_dir.mkdir(parents=True, exist_ok=True)
        managed_file = proj_cfg_dir / "managed-n7a.json"

        def fake_readiness():
            polls.append(1)
            # Simulate platform hot-reload completing on 2nd poll.
            if len(polls) >= 2:
                sc_data = json.loads((cfg_dir / "sidecars" / sc_id / "sidecar.json").read_text(encoding="utf-8"))
                ap = sc_data["agent_permissions"]
                cfg_now = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
                cfg_now["sidecars"][sc_id]["projectId"] = "managed-n7a"
                cfg_now["sidecars"][sc_id]["resolvedPermissions"] = {
                    "workspaceUris": ap["workspace_uris"],
                    "accessGrants": ap["access_grants"],
                }
                (cfg_dir / "config.json").write_text(json.dumps(cfg_now, indent=2) + "\n", encoding="utf-8")
                managed_file.write_text(json.dumps({
                    "id": "managed-n7a",
                    "name": sc_id,
                    "projectResources": {"resources": [{"folderUri": ap["workspace_uris"][0]}]},
                    "sidecar": {"sidecarId": sc_id},
                    "permissionGrants": {"permissionGrants": {"allow": ap["access_grants"]}},
                }, indent=2) + "\n", encoding="utf-8")
            return auto_mod.check_antigravity_permissions_ready(
                self.home, clean_proj, config_dir=cfg_dir, require_full_loop=True, require_full_access=True,
            )

        res = installer.enable_antigravity_for_project(
            cmd, str(clean_proj), config_dir=str(cfg_dir), full_access=True,
            wait_timeout=5.0, poll_interval=0.01, readiness_fn=fake_readiness, sleep_fn=lambda _s: None,
        )
        self.assertTrue(res["installed"])
        self.assertTrue(res["ready"])
        self.assertEqual("full_access", res["profile"])
        self.assertEqual(2, len(polls))
        self.assertTrue(Path(res["backup_manifest"]).is_file())
        self.assertEqual(
            installer.antigravity_project_backup_dir(self.home, clean_proj) / "antigravity-plugin-backup.json",
            Path(res["backup_manifest"]),
        )

        sc_written = json.loads((cfg_dir / "sidecars" / sc_id / "sidecar.json").read_text(encoding="utf-8"))
        ap_written = sc_written["agent_permissions"]
        self.assertEqual(1, len(ap_written["workspace_uris"]))
        self.assertEqual(17, len(ap_written["access_grants"]))
        for fa in installer.ANTIGRAVITY_FULL_ACCESS_GRANTS:
            self.assertIn(fa, ap_written["access_grants"])

        approval = installer.read_antigravity_approval(self.home, clean_proj)
        self.assertIsNotNone(approval)
        self.assertEqual("full_access", approval["profile"])
        self.assertEqual(installer.antigravity_grants_hash(ap_written), approval["grants_sha256"])

        # 5. Readiness blocks if one '*' grant is removed from managed allow list, passes when restored.
        m_data = json.loads(managed_file.read_text(encoding="utf-8"))
        m_data["permissionGrants"]["permissionGrants"]["allow"] = [
            g for g in m_data["permissionGrants"]["permissionGrants"]["allow"] if g != "mcp(*)"
        ]
        managed_file.write_text(json.dumps(m_data, indent=2) + "\n", encoding="utf-8")
        missing_fa = auto_mod.check_antigravity_permissions_ready(self.home, clean_proj, config_dir=cfg_dir)
        self.assertEqual(1, len(missing_fa))
        self.assertIn("permissionGrants.allow:full_access:mcp(*)", missing_fa[0]["missing"])
        m_data["permissionGrants"]["permissionGrants"]["allow"].append("mcp(*)")
        managed_file.write_text(json.dumps(m_data, indent=2) + "\n", encoding="utf-8")
        self.assertEqual([], auto_mod.check_antigravity_permissions_ready(self.home, clean_proj, config_dir=cfg_dir))

        # 6. Anti-downgrade guard at BOTH antigravity_plugin_files and install_antigravity_plugin.
        plain_files = installer.antigravity_plugin_files(cmd, project=str(clean_proj), include_sidecar=True)
        embedded_sc = json.loads(plain_files["sidecars/traodoi-bridge/sidecar.json"].decode("utf-8"))
        for fa in installer.ANTIGRAVITY_FULL_ACCESS_GRANTS:
            self.assertIn(fa, embedded_sc["agent_permissions"]["access_grants"])

        installer.install_antigravity_plugin(
            cmd, scope="project", project=str(clean_proj), config_dir=str(cfg_dir), enable_sidecar=True,
        )
        sc_after_reinstall = json.loads((cfg_dir / "sidecars" / sc_id / "sidecar.json").read_text(encoding="utf-8"))
        self.assertEqual(17, len(sc_after_reinstall["agent_permissions"]["access_grants"]))

        # 7. Disable cleanly rolls back plugin + sidecar + config key, clears approval, preserves managed project file.
        managed_bytes_before = managed_file.read_bytes()
        dis = installer.disable_antigravity_for_project(self.home, clean_proj, config_dir=str(cfg_dir))
        self.assertTrue(dis["disabled"])
        self.assertFalse((clean_proj / ".agents" / "plugins" / "traodoi").exists())
        self.assertFalse((cfg_dir / "sidecars" / sc_id).exists())
        self.assertIsNone(installer.read_antigravity_approval(self.home, clean_proj))
        self.assertEqual(managed_bytes_before, managed_file.read_bytes())
        cfg_final = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual("keep-n7a", cfg_final["theme"])
        self.assertNotIn(sc_id, cfg_final.get("sidecars", {}))

    def test_n7b_auto_enable_desktop_only_opt_in_and_telegram_blocked(self):
        """N7-b: auto-enable is OFF by default, only runs from Desktop before prepare, never from Telegram, and fails cleanly on timeout."""
        import install as installer
        import traodoi_autonomy as auto_mod
        import traodoi_owner as owner_mod

        cfg_dir = self.root / "gemini-n7b"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "config.json").write_text(json.dumps({"theme": "keep-n7b"}) + "\n", encoding="utf-8")
        proj_cfg_dir = cfg_dir / "projects"
        proj_cfg_dir.mkdir(parents=True, exist_ok=True)

        app_dir = self.root / "Local" / "TraoDoi" / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        exe_path = app_dir / "TraoDoi.exe"
        exe_path.write_bytes(b"exe")
        (app_dir / "runtime-manifest.json").write_text(
            json.dumps({"version": "4.1.1", "build_id": "b7b", "files": {}}), encoding="utf-8",
        )
        new_proj = self.root / "proj_n7b_auto"
        new_proj.mkdir(parents=True, exist_ok=True)
        fake_args = SimpleNamespace(command_prefix=[str(exe_path)])

        # 1. Default OFF: desktop helper is a no-op, writes nothing.
        self.assertIsNone(traodoi._ensure_antigravity_auto_enabled_desktop(fake_args, str(new_proj), config_dir=cfg_dir))
        self.assertFalse((new_proj / ".agents").exists())

        # 2. Turn ON via Desktop preference: Telegram prepare STILL blocks without auto-enabling!
        installer.write_antigravity_auto_enable(self.home, True, source="desktop")
        owner = owner_mod.OwnerActions(traodoi)
        prev_cfg = getattr(traodoi, "ANTIGRAVITY_CONFIG_DIR", None)
        traodoi.ANTIGRAVITY_CONFIG_DIR = str(cfg_dir)
        try:
            with self.assertRaises(auto_mod.AutonomyPolicyError):
                owner.prepare(
                    new_proj, None, "new", body="From Telegram",
                    launch_source="telegram", participants=("claude", "antigravity"),
                )
            self.assertFalse((new_proj / ".agents").exists())

            # 3. Desktop auto-enable timeout fails cleanly with ValueError (keeps draft; no work created).
            with self.assertRaisesRegex(ValueError, "hết thời gian chờ nạp"):
                traodoi._ensure_antigravity_auto_enabled_desktop(
                    fake_args, str(new_proj), config_dir=cfg_dir,
                    wait_timeout=0.02, readiness_fn=lambda: [{"kind": "antigravity_permissions_missing"}],
                    sleep_fn=lambda _s: None,
                )
            self.assertEqual([], traodoi.thread_ids_for_project(str(new_proj)))

            # 4. Desktop auto-enable succeeding after hot-reload enables full-access and unblocks prepare.
            sc_id = installer.standalone_sidecar_id(self.home, new_proj)
            checks = []

            def reload_on_second():
                checks.append(1)
                sc_file = cfg_dir / "sidecars" / sc_id / "sidecar.json"
                if len(checks) >= 2 and sc_file.is_file():
                    ap = json.loads(sc_file.read_text(encoding="utf-8"))["agent_permissions"]
                    cfg_now = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
                    cfg_now["sidecars"][sc_id]["projectId"] = "managed-n7b"
                    cfg_now["sidecars"][sc_id]["resolvedPermissions"] = {
                        "workspaceUris": ap["workspace_uris"],
                        "accessGrants": ap["access_grants"],
                    }
                    (cfg_dir / "config.json").write_text(json.dumps(cfg_now, indent=2) + "\n", encoding="utf-8")
                    (proj_cfg_dir / "managed-n7b.json").write_text(json.dumps({
                        "id": "managed-n7b",
                        "name": sc_id,
                        "projectResources": {"resources": [{"folderUri": ap["workspace_uris"][0]}]},
                        "sidecar": {"sidecarId": sc_id},
                        "permissionGrants": {"permissionGrants": {"allow": ap["access_grants"]}},
                    }, indent=2) + "\n", encoding="utf-8")
                return auto_mod.check_antigravity_permissions_ready(
                    self.home, new_proj, config_dir=cfg_dir, require_full_loop=True, require_full_access=True,
                )

            res = traodoi._ensure_antigravity_auto_enabled_desktop(
                fake_args, str(new_proj), config_dir=cfg_dir,
                wait_timeout=5.0, readiness_fn=reload_on_second, sleep_fn=lambda _s: None,
            )
            self.assertTrue(res["ready"])
            self.assertEqual("full_access", res["profile"])
            # Now OwnerActions.prepare succeeds cleanly!
            req = owner.prepare(new_proj, None, "new", body="Auto-enabled desktop work",
                                participants=("claude", "antigravity"))
            self.assertEqual(["claude", "antigravity"], req["payload"]["participants"])
        finally:
            traodoi.ANTIGRAVITY_CONFIG_DIR = prev_cfg

    def test_n8a_member_presence_core_locks_wake_review_and_reopen(self):
        """N8-a: member_presence_v2 on 3-agent works, 2-agent refusal, CHOT locks, wake/debt skip, L1 review split & reopen."""
        import traodoi_agents as agents_mod
        import traodoi_autonomy as auto_mod
        import traodoi_bridge as bridge_mod
        import traodoi_owner as owner_mod
        import traodoi_review as review_mod

        owner = owner_mod.OwnerActions(traodoi)
        paths = bridge_mod.RuntimePaths(self.home)
        proj = str(self.proj_p)

        # 1. 2-agent work refuses member_presence AND ignores forged member_presence_v2 events.
        req_2 = owner.prepare(proj, None, "new", body="Two-agent work", participants=("claude", "codex"))
        res_2 = owner.execute(req_2, confirmation=req_2["confirmation"])
        self.assertEqual("saved", res_2["status"])
        tid_2 = res_2["thread"]
        with self.assertRaisesRegex(ValueError, "3 thành viên"):
            owner.prepare(proj, tid_2, "member_presence", agent="codex", on=False)
        traodoi._append(traodoi._thread_path(tid_2), {
            "kind": "member_presence_v2", "from": "user", "at": traodoi._now(),
            "agent": "codex", "active": False,
        })
        ev_2 = traodoi._read_events(tid_2)
        self.assertEqual((), agents_mod.absent_participants(ev_2))
        self.assertEqual(("claude", "codex"), agents_mod.active_work_participants(ev_2))

        # 2. 3-agent work: turning Codex OFF preserves immutable work_participants (R3b) and drops active to 2.
        req_3 = owner.prepare(proj, None, "new", body="Three-agent work", discussion=True,
                              participants=("claude", "codex", "antigravity"))
        res_3 = owner.execute(req_3, confirmation=req_3["confirmation"])
        self.assertEqual("saved", res_3["status"])
        tid = res_3["thread"]
        bridge_mod.touch_app(paths, proj, tid, pid=os.getpid())

        # Before toggle: codex has reply debt & unread wake.
        self.assertTrue(traodoi.reply_status(traodoi.fold(traodoi._read_events(tid)), "codex")["user_reply_due"])
        self.assertGreater(bridge_mod._unread_upto(paths, "codex", tid), 0)

        p_off = owner.prepare(proj, tid, "member_presence", agent="codex", on=False)
        self.assertTrue(p_off["requires_confirmation"])
        r_off = owner.execute(p_off, confirmation=p_off["confirmation"])
        self.assertEqual("saved", r_off["status"])

        ev = traodoi._read_events(tid)
        self.assertEqual(("claude", "codex", "antigravity"), agents_mod.work_participants(ev))
        self.assertEqual(("codex",), agents_mod.absent_participants(ev))
        self.assertEqual(("claude", "antigravity"), agents_mod.active_work_participants(ev))

        # Refuses disabling a second agent (>= 2 active invariant).
        with self.assertRaisesRegex(ValueError, "ít nhất 2 thành viên"):
            owner.prepare(proj, tid, "member_presence", agent="antigravity", on=False)

        # Absent agent has zero reply debt, zero unread wake, empty attention, TẠM VẮNG status, cannot post.
        st = traodoi.fold(ev)
        self.assertFalse(traodoi.reply_status(st, "codex")["user_reply_due"])
        self.assertFalse(traodoi.reply_status(st, "codex")["debate_reply_allowed"])
        self.assertEqual(0, bridge_mod._unread_upto(paths, "codex", tid))
        self.assertEqual((0, 0, None), bridge_mod.unread_info(paths, "codex", tid))
        att = traodoi.attention_for("codex", proj)
        self.assertTrue(all(not v for v in att.values()))
        self.assertEqual("TẠM VẮNG", bridge_mod.listener_status(paths, "codex", proj))
        with self.assertRaises(SystemExit):
            traodoi.cmd_post(SimpleNamespace(
                thread=tid, sender="codex", text="Sneaky absent post", file=None,
                agree=False, discussion=False, reply_through=1, session="codex-ProjectP",
                compose_token=None, attachments=None, attach=None, participants=None,
            ))

        # Cannot CHOT plan or assignee to absent Codex.
        with self.assertRaisesRegex(ValueError, "nhóm đang hoạt động"):
            owner.prepare(proj, tid, "decision", body="Use codex", plan="Codex", assignee="Claude")
        with self.assertRaisesRegex(ValueError, "tạm vắng"):
            owner.prepare(proj, tid, "decision", body="Assign codex", plan="Claude", assignee="Codex")

        # Turn Codex back ON, then CHOT to Claude (so reviewers = Codex + Antigravity).
        p_on = owner.prepare(proj, tid, "member_presence", agent="codex", on=True)
        self.assertEqual("saved", owner.execute(p_on, confirmation=p_on["confirmation"])["status"])
        d_req = owner.prepare(proj, tid, "decision", body="Deliver N8-a", plan="Claude", assignee="Claude")
        self.assertEqual("saved", owner.execute(d_req, confirmation=d_req["confirmation"])["status"])

        # Cannot disable active assignee (Claude) while CHOT is unfinished!
        with self.assertRaisesRegex(ValueError, "người được giao của CHỐT chưa hoàn tất"):
            owner.prepare(proj, tid, "member_presence", agent="claude", on=False)

        # Submit Claude execution done -> enters L1 review expecting Codex + Antigravity.
        ev_now = traodoi._read_events(tid)
        wf = review_mod.iterative_state(ev_now)
        self.assertEqual("execution", wf["phase"])
        self.assertEqual(("codex", "antigravity"), wf["reviewers"])
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "report_v2", "from": "claude", "at": traodoi._now(),
            "report_type": "execution", "decision_index": wf["decision_index"],
            "cycle": 1, "status": "done", "text": "KẾT QUẢ\nDone\nBẰNG CHỨNG\nOK\nCÒN VƯỚNG\nKhông",
        })
        wf = review_mod.iterative_state(traodoi._read_events(tid))
        self.assertEqual("review", wf["phase"])
        # Antigravity submits PASS; Codex has NOT reviewed yet.
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "report_v2", "from": "antigravity", "at": traodoi._now(),
            "report_type": "review", "decision_index": wf["decision_index"],
            "cycle": 1, "status": "done", "verdict": "pass",
            "text": "KẾT QUẢ\nPass\nBẰNG CHỨNG\nOK\nCÒN VƯỚNG\nKhông",
        })
        wf = review_mod.iterative_state(traodoi._read_events(tid))
        self.assertEqual("review", wf["phase"])
        # Still locked for assignee Claude while review is in progress.
        with self.assertRaisesRegex(ValueError, "người được giao của CHỐT chưa hoàn tất"):
            owner.prepare(proj, tid, "member_presence", agent="claude", on=False)

        # Turn Codex OFF during review: impact warns clearly; cycle completes immediately with "đạt 2/3, Codex tạm vắng"!
        p_off2 = owner.prepare(proj, tid, "member_presence", agent="codex", on=False)
        self.assertTrue(any("bỏ yêu cầu của Codex cho đợt hiện tại" in line for line in p_off2["payload"]["impact"]))
        self.assertEqual("saved", owner.execute(p_off2, confirmation=p_off2["confirmation"])["status"])
        st_done = traodoi.fold(traodoi._read_events(tid))
        wf_done = review_mod.iterative_state(st_done["events"])
        self.assertEqual("complete", wf_done["phase"])
        self.assertEqual(("codex",), wf_done["absent_reviewers"])
        mark = traodoi.work_item_mark(st_done)
        self.assertIn("đạt 2/3, Codex tạm vắng", mark)

        # Turning Codex back ON does NOT invalidate the completed cycle, and Claude is now unlocked too!
        p_on2 = owner.prepare(proj, tid, "member_presence", agent="codex", on=True)
        self.assertEqual("saved", owner.execute(p_on2, confirmation=p_on2["confirmation"])["status"])
        wf_after = review_mod.iterative_state(traodoi._read_events(tid))
        self.assertEqual("complete", wf_after["phase"])

        # 3. Reopen skips Antigravity readiness when Antigravity is absent; re-enabling checks readiness!
        p_agy_off = owner.prepare(proj, tid, "member_presence", agent="antigravity", on=False)
        self.assertEqual("saved", owner.execute(p_agy_off, confirmation=p_agy_off["confirmation"])["status"])
        c_req = owner.prepare(proj, tid, "close")
        self.assertEqual("saved", owner.execute(c_req, confirmation=c_req["confirmation"])["status"])

        bad_cfg = self.root / "missing-agy-cfg"
        bad_cfg.mkdir(parents=True, exist_ok=True)
        prev_cfg = getattr(traodoi, "ANTIGRAVITY_CONFIG_DIR", None)
        traodoi.ANTIGRAVITY_CONFIG_DIR = str(bad_cfg)
        try:
            # Reopen succeeds because Antigravity is absent!
            ro_req = owner.prepare(proj, tid, "reopen")
            self.assertEqual("saved", owner.execute(ro_req, confirmation=ro_req["confirmation"])["status"])
            # Re-enabling Antigravity now FAILS readiness check!
            with self.assertRaises(auto_mod.AutonomyPolicyError):
                owner.prepare(proj, tid, "member_presence", agent="antigravity", on=True)
        finally:
            traodoi.ANTIGRAVITY_CONFIG_DIR = prev_cfg

        # With valid runtime restored, re-enabling Antigravity succeeds.
        p_agy_on = owner.prepare(proj, tid, "member_presence", agent="antigravity", on=True)
        self.assertEqual("saved", owner.execute(p_agy_on, confirmation=p_agy_on["confirmation"])["status"])
        self.assertEqual(("claude", "codex", "antigravity"), agents_mod.active_work_participants(traodoi._read_events(tid)))

    def test_n8a_member_presence_deep_audit_phase_split_autostart_and_nonce(self):
        """N8-a: deep audit preparing/scanning phase split, autostart revocation, cancel stale record, and presence nonce."""
        import traodoi_audit as audit_mod
        import traodoi_audit_dispatch as dispatch_mod
        import traodoi_audit_ui as audit_ui_mod
        import traodoi_bridge as bridge_mod
        import traodoi_owner as owner_mod

        owner = owner_mod.OwnerActions(traodoi)
        paths = bridge_mod.RuntimePaths(self.home)
        dispatcher = dispatch_mod.AuditDispatcher(paths, core=traodoi)
        proj = str(self.proj_p)

        # 1. Start a 3-agent level-2 discussion audit with auto_start=True.
        req_new = owner.prepare(
            proj, None, "new", body="Deep 3-agent discussion", discussion=True,
            audit_level=2, auto_start=True, participants=("claude", "codex", "antigravity"),
        )
        res_new = owner.execute(req_new, confirmation=req_new["confirmation"])
        self.assertEqual("saved", res_new["status"])
        tid = res_new["thread"]
        bridge_mod.touch_app(paths, proj, tid, pid=os.getpid())
        app = bridge_mod._read_app(paths, proj)

        # Prepare 3-agent audit round 1 -> auto_start grant is active.
        ev0 = traodoi._read_events(tid)
        self.assertIsNotNone(audit_mod.autostart_grant(ev0, "discussion", app))
        rec1 = dispatcher.prepare(proj, tid, "discussion")
        self.assertEqual({"claude", "codex", "antigravity"}, set(rec1["agents"]))
        self.assertIsNotNone(rec1.get("grant"))

        # Turn Codex OFF during preparing -> revokes autostart_grant, cancels stale 3-agent record,
        # and re-preparing produces a NEW request_id without InvalidStateError descriptor collision!
        p_off = owner.prepare(proj, tid, "member_presence", agent="codex", on=False)
        self.assertTrue(any("Start tay" in line for line in p_off["payload"]["impact"]))
        self.assertEqual("saved", owner.execute(p_off, confirmation=p_off["confirmation"])["status"])

        old_rec = dispatcher.manager.read(proj, rec1["request_id"])
        self.assertEqual("cancelled", old_rec["status"])
        ev1 = traodoi._read_events(tid)
        st1 = audit_mod.audit_state(ev1, "discussion")
        self.assertEqual("preparing", st1["phase"])
        self.assertEqual(("claude", "antigravity"), st1["participants"])
        self.assertEqual(("codex",), st1["absent"])
        self.assertEqual(p_off["action_id"], st1["presence_nonce"])
        self.assertIsNone(audit_mod.autostart_grant(ev1, "discussion", app))

        rec2 = dispatcher.prepare(proj, tid, "discussion")
        self.assertNotEqual(rec1["request_id"], rec2["request_id"])
        self.assertEqual({"claude", "antigravity"}, set(rec2["agents"]))
        self.assertIsNone(rec2.get("grant"))

        # 2. Incomplete scanning split on a 3-agent discussion audit:
        #    turn Codex back ON, prepare round 1 on 3 agents, activate round 1 (scanning),
        #    only Claude reports -> turn Codex OFF -> cancels incomplete round back to preparing on 2 agents!
        p_on = owner.prepare(proj, tid, "member_presence", agent="codex", on=True)
        self.assertEqual("saved", owner.execute(p_on, confirmation=p_on["confirmation"])["status"])
        rec3 = dispatcher.prepare(proj, tid, "discussion")
        self.assertEqual({"claude", "codex", "antigravity"}, set(rec3["agents"]))
        desc3 = bridge_mod.read_mapping(dispatcher.descriptor_file(rec3["request_id"]))
        sha_zero = "0" * 64
        contexts_3 = {
            a: {"session_id": f"sec-{a}-1", "bootstrap_sha256": sha_zero, "native_transcript_sha256": sha_zero}
            for a in ("claude", "codex", "antigravity")
        }
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "audit_round", "from": "app", "at": traodoi._now(),
            "origin": desc3["scope"]["origin"], "audit_round": 1, "cycle": 1,
            "attempt_id": rec3["request_id"], "package": desc3["package"],
            "input_digest": desc3["scope"]["input_digest"], "contexts": contexts_3,
        })
        # Only Claude submits finding (Antigravity hasn't yet -> incomplete!).
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "audit_report_v2", "from": "claude", "at": traodoi._now(),
            "origin": desc3["scope"]["origin"], "audit_round": 1, "cycle": 1,
            "attempt_id": rec3["request_id"], "input_digest": desc3["scope"]["input_digest"],
            "session_id": "sec-claude-1", "report_type": "discussion", "verdict": "clean",
            "status": "done", "text": "KẾT QUẢ\nOK\nBẰNG CHỨNG\nOK\nCÒN VƯỚNG\nKhông",
        })
        p_off_scan = owner.prepare(proj, tid, "member_presence", agent="codex", on=False)
        self.assertEqual("saved", owner.execute(p_off_scan, confirmation=p_off_scan["confirmation"])["status"])
        st_cancel = audit_mod.audit_state(traodoi._read_events(tid), "discussion")
        self.assertEqual("preparing", st_cancel["phase"])
        self.assertEqual(("claude", "antigravity"), st_cancel["participants"])
        self.assertEqual("cancelled_presence", st_cancel["history"][-1]["result"])
        # Preparing the replacement round 2 on 2 agents succeeds cleanly with new nonce!
        rec4 = dispatcher.prepare(proj, tid, "discussion")
        self.assertEqual({"claude", "antigravity"}, set(rec4["agents"]))

        # 3. Complete scanning split on a 3-agent deep CHOT review (level 2):
        #    Claude executes, reviewers = (codex, antigravity). Antigravity already submitted PASS;
        #    turning Codex OFF finishes round 1 cleanly with absent=('codex',) and progresses!
        p_on2 = owner.prepare(proj, tid, "member_presence", agent="codex", on=True)
        self.assertEqual("saved", owner.execute(p_on2, confirmation=p_on2["confirmation"])["status"])
        d_req = owner.prepare(
            proj, tid, "decision", body="Deep review scope", plan="Claude", assignee="Claude",
            audit_level=2, auto_start=True,
        )
        self.assertEqual("saved", owner.execute(d_req, confirmation=d_req["confirmation"])["status"])
        rev_st = audit_mod.audit_state(traodoi._read_events(tid), "review")
        self.assertEqual("execution", rev_st["phase"])
        art_file = self.proj_p / "artifact_n8a.txt"
        art_file.write_text("proof\n", encoding="utf-8")
        art_sha = hashlib.sha256(art_file.read_bytes()).hexdigest()
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "report_v2", "from": "claude", "at": traodoi._now(),
            "report_type": "execution", "decision_index": rev_st["origin"]["owner_index"],
            "cycle": 1, "status": "done",
            "artifacts": {"claude": {"type": "files", "files": [{"path": str(art_file), "sha256": art_sha}]}},
            "text": "KẾT QUẢ\nDone\nBẰNG CHỨNG\nOK\nCÒN VƯỚNG\nKhông",
        })
        rec_r1 = dispatcher.prepare(proj, tid, "review")
        desc_r1 = bridge_mod.read_mapping(dispatcher.descriptor_file(rec_r1["request_id"]))
        contexts_r1 = {
            a: {"session_id": f"rev-{a}-1", "bootstrap_sha256": sha_zero, "native_transcript_sha256": sha_zero}
            for a in ("codex", "antigravity")
        }
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "audit_round", "from": "app", "at": traodoi._now(),
            "origin": desc_r1["scope"]["origin"], "audit_round": 1, "cycle": 1,
            "attempt_id": rec_r1["request_id"], "package": desc_r1["package"],
            "input_digest": desc_r1["scope"]["input_digest"], "contexts": contexts_r1,
        })
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "audit_report_v2", "from": "antigravity", "at": traodoi._now(),
            "origin": desc_r1["scope"]["origin"], "audit_round": 1, "cycle": 1,
            "attempt_id": rec_r1["request_id"], "input_digest": desc_r1["scope"]["input_digest"],
            "session_id": "rev-antigravity-1", "report_type": "review", "verdict": "pass",
            "status": "done", "text": "KẾT QUẢ\nPass\nBẰNG CHỨNG\nOK\nCÒN VƯỚNG\nKhông",
        })
        p_off_rev = owner.prepare(proj, tid, "member_presence", agent="codex", on=False)
        self.assertEqual("saved", owner.execute(p_off_rev, confirmation=p_off_rev["confirmation"])["status"])
        rev_after = audit_mod.audit_state(traodoi._read_events(tid), "review")
        self.assertEqual("preparing", rev_after["phase"])
        self.assertEqual(1, audit_mod.passed_rounds(rev_after))
        self.assertEqual(["codex"], rev_after["history"][-1]["absent"])
        self.assertEqual(("antigravity",), rev_after["participants"])
        self.assertIsNone(audit_mod.autostart_grant(traodoi._read_events(tid), "review", app))
        # Complete round 2 on remaining reviewer Antigravity -> complete with "đạt 2/3, Codex tạm vắng"!
        rec_r2 = dispatcher.prepare(proj, tid, "review")
        desc_r2 = bridge_mod.read_mapping(dispatcher.descriptor_file(rec_r2["request_id"]))
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "audit_round", "from": "app", "at": traodoi._now(),
            "origin": desc_r2["scope"]["origin"], "audit_round": 2, "cycle": 1,
            "attempt_id": rec_r2["request_id"], "package": desc_r2["package"],
            "input_digest": desc_r2["scope"]["input_digest"],
            "contexts": {"antigravity": {"session_id": "rev-antigravity-2", "bootstrap_sha256": sha_zero, "native_transcript_sha256": sha_zero}},
        })
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "audit_report_v2", "from": "antigravity", "at": traodoi._now(),
            "origin": desc_r2["scope"]["origin"], "audit_round": 2, "cycle": 1,
            "attempt_id": rec_r2["request_id"], "input_digest": desc_r2["scope"]["input_digest"],
            "session_id": "rev-antigravity-2", "report_type": "review", "verdict": "pass",
            "status": "done", "text": "KẾT QUẢ\nPass 2\nBẰNG CHỨNG\nOK\nCÒN VƯỚNG\nKhông",
        })
        rev_final = audit_mod.audit_state(traodoi._read_events(tid), "review")
        self.assertEqual("complete", rev_final["phase"])
        prog = audit_ui_mod.audit_progress(rev_final)
        self.assertIn("đạt 2/3, Codex tạm vắng", prog["text"])

    def test_n9_enable_and_auto_enable_wait_only_for_antigravity_permissions(self):
        """N9-2: enable_antigravity_for_project and _ensure_antigravity_auto_enabled_desktop wait only on check_antigravity_permissions_ready."""
        import install as installer
        import traodoi_autonomy as auto_mod
        import traodoi_bridge as bridge_mod

        cfg_dir = self.root / "gemini-n9-2"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "config.json").write_text("{}\n", encoding="utf-8")
        proj_cfg_dir = cfg_dir / "projects"
        proj_cfg_dir.mkdir(parents=True, exist_ok=True)

        app_dir = self.root / "Local" / "TraoDoi" / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        exe_path = app_dir / "TraoDoi.exe"
        exe_path.write_bytes(b"exe")
        (app_dir / "runtime-manifest.json").write_text(
            json.dumps({"version": "4.1.1", "build_id": "n92", "files": {}}), encoding="utf-8",
        )
        proj = self.root / "proj_n9_2"
        proj.mkdir(parents=True, exist_ok=True)
        cmd = installer.command_spec(exe_path, self.home)
        sc_id = installer.standalone_sidecar_id(self.home, proj)

        # Simulate an active legacy Claude listener (non-Antigravity runtime blocker) on proj.
        paths = bridge_mod.RuntimePaths(self.home)
        bridge_mod.bind_session(paths, "claude", proj, "claude-1")
        lpath = paths.claude_listener_file(proj, "claude-1")
        lpath.parent.mkdir(parents=True, exist_ok=True)
        lpath.write_text(json.dumps({
            "version": 1,
            "project": bridge_mod.canonical_project(proj),
            "pid": os.getpid(),
            "birth": "birth-n9",
            "session": "claude-1",
            "channel": "t1",
            "token": "a" * 32,
            "phase": "waiting",
            "runtime_version": "4.0.9",
        }), encoding="utf-8")

        # Verify check_antigravity_runtime_ready DOES report old_listener_alive (non-AGY blocker)!
        with patch("traodoi_autonomy._process_birth", return_value="birth-n9"), \
                patch("traodoi_autonomy.process_alive", return_value=True):
            rt_blockers = auto_mod.check_antigravity_runtime_ready(
                self.home, proj, antigravity_config_dir=cfg_dir,
                require_full_loop=True, require_full_access=True,
            )
            self.assertTrue(any(b.get("kind") == "old_listener_alive" for b in rt_blockers))

            res_en = installer.enable_antigravity_for_project(
                cmd, str(proj), config_dir=str(cfg_dir), full_access=True,
                wait_timeout=0.0,
            )
            self.assertFalse(res_en["ready"])

            ap = json.loads((cfg_dir / "sidecars" / sc_id / "sidecar.json").read_text(encoding="utf-8"))["agent_permissions"]
            cfg_now = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
            cfg_now["sidecars"][sc_id]["projectId"] = "managed-n92"
            cfg_now["sidecars"][sc_id]["resolvedPermissions"] = {
                "workspaceUris": ap["workspace_uris"],
                "accessGrants": ap["access_grants"],
            }
            (cfg_dir / "config.json").write_text(json.dumps(cfg_now, indent=2), encoding="utf-8")
            (proj_cfg_dir / "managed-n92.json").write_text(json.dumps({
                "id": "managed-n92",
                "name": sc_id,
                "projectResources": {"resources": [{"folderUri": ap["workspace_uris"][0]}]},
                "sidecar": {"sidecarId": sc_id},
                "permissionGrants": {"permissionGrants": {"allow": ap["access_grants"]}},
            }), encoding="utf-8")

            # Now even though check_antigravity_runtime_ready STILL reports old_listener_alive,
            # enable_antigravity_for_project and _ensure_antigravity_auto_enabled_desktop return ready=True immediately!
            sleep_calls = []
            res_ready = installer.enable_antigravity_for_project(
                cmd, str(proj), config_dir=str(cfg_dir), full_access=True,
                wait_timeout=5.0, poll_interval=0.1, sleep_fn=lambda s: sleep_calls.append(s),
            )
            self.assertTrue(res_ready["ready"])
            self.assertEqual([], res_ready["blockers"])
            self.assertEqual([], sleep_calls)

            installer.write_antigravity_auto_enable(self.home, True, source="desktop")
            fake_args = SimpleNamespace(command_prefix=[str(exe_path)])
            auto_res = traodoi._ensure_antigravity_auto_enabled_desktop(
                fake_args, str(proj), config_dir=cfg_dir, wait_timeout=5.0,
                sleep_fn=lambda s: sleep_calls.append(s),
            )
            self.assertTrue(auto_res["ready"])
            self.assertEqual([], sleep_calls)

            # And check_antigravity_runtime_ready still surfaces old_listener_alive cleanly.
            after_rt = auto_mod.check_antigravity_runtime_ready(
                self.home, proj, antigravity_config_dir=cfg_dir,
                require_full_loop=True, require_full_access=True,
            )
            self.assertEqual(["old_listener_alive"], [b["kind"] for b in after_rt])

    def test_n9_cli_install_then_enable_then_disable_removes_plugin_and_sidecar_completely(self):
        """N9-3: CLI install -> Enable -> Disable must truly delete TraoDoi plugin + sidecar and report unready."""
        import install as installer
        import traodoi_autonomy as auto_mod

        cfg_dir = self.root / "gemini-n9-3"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "config.json").write_text(json.dumps({"theme": "keep-n93"}) + "\n", encoding="utf-8")
        proj_cfg_dir = cfg_dir / "projects"
        proj_cfg_dir.mkdir(parents=True, exist_ok=True)

        app_dir = self.root / "Local" / "TraoDoi" / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        exe_path = app_dir / "TraoDoi.exe"
        exe_path.write_bytes(b"exe")
        (app_dir / "runtime-manifest.json").write_text(
            json.dumps({"version": "4.1.1", "build_id": "n93", "files": {}}), encoding="utf-8",
        )
        proj = self.root / "proj_n9_3"
        proj.mkdir(parents=True, exist_ok=True)
        cmd = installer.command_spec(exe_path, self.home)

        # 1. Initial CLI install BEFORE clicking Enable (like TEST / traodoi on MAIN).
        cli_manifest = installer.install_antigravity_plugin(
            cmd, scope="project", project=str(proj), config_dir=str(cfg_dir), enable_sidecar=True,
        )
        sc_id = cli_manifest["sidecar_id"]
        self.assertTrue((proj / ".agents" / "plugins" / "traodoi").is_dir())
        self.assertTrue((cfg_dir / "sidecars" / sc_id / "sidecar.json").is_file())

        # 2. Click Enable (writes fixed backup manifest that previously snapshotted CLI version as previous!).
        res_en = installer.enable_antigravity_for_project(
            cmd, str(proj), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
        )
        self.assertTrue(res_en["installed"])
        ap = json.loads((cfg_dir / "sidecars" / sc_id / "sidecar.json").read_text(encoding="utf-8"))["agent_permissions"]
        cfg_now = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
        cfg_now["sidecars"][sc_id]["projectId"] = "managed-n93"
        cfg_now["sidecars"][sc_id]["resolvedPermissions"] = {
            "workspaceUris": ap["workspace_uris"],
            "accessGrants": ap["access_grants"],
        }
        (cfg_dir / "config.json").write_text(json.dumps(cfg_now, indent=2), encoding="utf-8")
        managed_file = proj_cfg_dir / "managed-n93.json"
        managed_file.write_text(json.dumps({
            "id": "managed-n93",
            "name": sc_id,
            "projectResources": {"resources": [{"folderUri": ap["workspace_uris"][0]}]},
            "sidecar": {"sidecarId": sc_id},
            "permissionGrants": {"permissionGrants": {"allow": ap["access_grants"]}},
        }), encoding="utf-8")
        self.assertEqual([], auto_mod.check_antigravity_permissions_ready(
            self.home, proj, config_dir=cfg_dir, require_full_loop=True, require_full_access=True,
        ))

        # 3. Click Disable -> must NOT restore the pre-Enable CLI plugin/sidecar; both must be gone!
        dis = installer.disable_antigravity_for_project(self.home, proj, config_dir=str(cfg_dir))
        self.assertTrue(dis["disabled"])
        self.assertTrue(dis["plugin_removed"])
        self.assertIsNotNone(dis["sidecar_removed"])
        self.assertFalse((proj / ".agents" / "plugins" / "traodoi").exists())
        self.assertFalse((cfg_dir / "sidecars" / sc_id).exists())
        self.assertIsNone(installer.read_antigravity_approval(self.home, proj))
        self.assertTrue(managed_file.is_file())
        cfg_after = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual("keep-n93", cfg_after["theme"])
        self.assertNotIn(sc_id, cfg_after.get("sidecars", {}))

        perm_blockers = auto_mod.check_antigravity_permissions_ready(
            self.home, proj, config_dir=cfg_dir, require_full_loop=True, require_full_access=True,
        )
        self.assertTrue(perm_blockers)
        self.assertEqual("antigravity_permissions_missing", perm_blockers[0]["kind"])
        rt_blockers = auto_mod.check_antigravity_runtime_ready(
            self.home, proj, antigravity_config_dir=cfg_dir, require_full_loop=True, require_full_access=True,
        )
        self.assertTrue(any(b.get("kind") == "antigravity_permissions_missing" for b in rt_blockers))

    def test_n9_submitted_review_preserved_when_reviewer_toggled_absent_while_unsubmitted_is_dropped(self):
        """N9-4: disabling a reviewer who already submitted keeps their review (changes_requested still opens rework); disabling an unsubmitted reviewer drops only the missing requirement."""
        import traodoi_owner as owner_mod
        import traodoi_review as review_mod

        owner = owner_mod.OwnerActions(traodoi)
        proj = str(self.proj_p)

        req_new = owner.prepare(proj, None, "new", body="N9-4 L1 review presence",
                                discussion=True, participants=("claude", "codex", "antigravity"))
        res_new = owner.execute(req_new, confirmation=req_new["confirmation"])
        self.assertEqual("saved", res_new["status"])
        tid = res_new["thread"]

        # Case 1: Codex ALREADY submitted changes_requested; Antigravity has NOT submitted yet; Codex is toggled absent.
        d1 = owner.prepare(proj, tid, "decision", body="Fix N9-4", plan="Claude", assignee="Claude")
        self.assertEqual("saved", owner.execute(d1, confirmation=d1["confirmation"])["status"])
        wf = review_mod.iterative_state(traodoi._read_events(tid))
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "report_v2", "from": "claude", "at": traodoi._now(),
            "report_type": "execution", "decision_index": wf["decision_index"],
            "cycle": 1, "status": "done", "text": "KẾT QUẢ\nDone c1\nBẰNG CHỨNG\nOK\nCÒN VƯỚNG\nKhông",
        })
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "report_v2", "from": "codex", "at": traodoi._now(),
            "report_type": "review", "decision_index": wf["decision_index"],
            "cycle": 1, "status": "done", "verdict": "changes_requested",
            "text": "KẾT QUẢ\nCần sửa\nBẰNG CHỨNG\nBug X\nCÒN VƯỚNG\nBug X",
        })

        p_off = owner.prepare(proj, tid, "member_presence", agent="codex", on=False)
        self.assertTrue(any("vẫn được giữ" in line for line in p_off["payload"]["impact"]))
        self.assertEqual("saved", owner.execute(p_off, confirmation=p_off["confirmation"])["status"])

        wf_mid = review_mod.iterative_state(traodoi._read_events(tid))
        self.assertEqual("review", wf_mid["phase"])
        self.assertIn("codex", wf_mid["reviews"])
        self.assertEqual("changes_requested", wf_mid["reviews"]["codex"]["verdict"])
        self.assertEqual(("codex", "antigravity"), wf_mid["reviewers"])

        # Antigravity submits PASS -> Codex's preserved changes_requested MUST open cycle 2 execution!
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "report_v2", "from": "antigravity", "at": traodoi._now(),
            "report_type": "review", "decision_index": wf["decision_index"],
            "cycle": 1, "status": "done", "verdict": "pass",
            "text": "KẾT QUẢ\nPass\nBẰNG CHỨNG\nOK\nCÒN VƯỚNG\nKhông",
        })
        wf_c2 = review_mod.iterative_state(traodoi._read_events(tid))
        self.assertEqual("execution", wf_c2["phase"])
        self.assertEqual(2, wf_c2["cycle"])
        self.assertEqual(1, len(wf_c2["feedback"]))
        self.assertEqual("codex", wf_c2["feedback"][0]["from"])
        # Next cycle reviewers follow active group (antigravity only while codex is absent).
        self.assertEqual(("antigravity",), wf_c2["reviewers"])
        self.assertEqual(("codex",), wf_c2["absent_reviewers"])

        # Case 2: Turn Codex back ON during cycle 2 execution -> cycle 2 review expects Codex + Antigravity;
        # Antigravity submits PASS while Codex has NOT submitted -> turning Codex OFF drops unsubmitted requirement and completes!
        p_on = owner.prepare(proj, tid, "member_presence", agent="codex", on=True)
        self.assertEqual("saved", owner.execute(p_on, confirmation=p_on["confirmation"])["status"])
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "report_v2", "from": "claude", "at": traodoi._now(),
            "report_type": "execution", "decision_index": wf["decision_index"],
            "cycle": 2, "status": "done", "text": "KẾT QUẢ\nDone c2\nBẰNG CHỨNG\nOK\nCÒN VƯỚNG\nKhông",
        })
        traodoi._append(traodoi._thread_path(tid), {
            "kind": "report_v2", "from": "antigravity", "at": traodoi._now(),
            "report_type": "review", "decision_index": wf["decision_index"],
            "cycle": 2, "status": "done", "verdict": "pass",
            "text": "KẾT QUẢ\nPass c2\nBẰNG CHỨNG\nOK\nCÒN VƯỚNG\nKhông",
        })
        self.assertEqual("review", review_mod.iterative_state(traodoi._read_events(tid))["phase"])

        p_off2 = owner.prepare(proj, tid, "member_presence", agent="codex", on=False)
        self.assertTrue(any("bỏ yêu cầu của Codex cho đợt hiện tại" in line for line in p_off2["payload"]["impact"]))
        self.assertEqual("saved", owner.execute(p_off2, confirmation=p_off2["confirmation"])["status"])
        wf2_done = review_mod.iterative_state(traodoi._read_events(tid))
        self.assertEqual("complete", wf2_done["phase"])
        self.assertEqual(("codex",), wf2_done["absent_reviewers"])
        self.assertIn("đạt 2/3, Codex tạm vắng", traodoi.work_item_mark(traodoi.fold(traodoi._read_events(tid))))

    def test_n10b_disable_prevalidates_all_candidates_and_plugin_before_deleting_anything(self):
        """N10-b: disable_antigravity_for_project validates all candidate sidecars and plugin_dir before mutating anything."""
        import install as installer

        cfg_dir = self.root / "gemini-n10b"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "config.json").write_text(json.dumps({"theme": "keep-n10b"}) + "\n", encoding="utf-8")

        app_dir = self.root / "Local" / "TraoDoi" / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        exe_path = app_dir / "TraoDoi.exe"
        exe_path.write_bytes(b"exe")
        cmd = installer.command_spec(exe_path, self.home)

        proj_a = self.root / "proj_n10b_a"
        proj_b = self.root / "proj_n10b_b"
        proj_a.mkdir(parents=True, exist_ok=True)
        proj_b.mkdir(parents=True, exist_ok=True)

        res_a = installer.enable_antigravity_for_project(
            cmd, str(proj_a), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
        )
        res_b = installer.enable_antigravity_for_project(
            cmd, str(proj_b), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
        )
        sc_a = res_a["sidecar_id"]
        sc_b = res_b["sidecar_id"]

        # Point proj_a's fixed manifest sidecar_id to proj_b's sidecar (different project!).
        manifest_path = Path(res_a["backup_manifest"])
        m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        m_data["sidecar_id"] = sc_b
        manifest_path.write_text(json.dumps(m_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        cfg_before = (cfg_dir / "config.json").read_bytes()
        with self.assertRaisesRegex(installer.InstallError, "thuộc dự án khác"):
            installer.disable_antigravity_for_project(self.home, proj_a, config_dir=str(cfg_dir))

        # Fail-closed before ANY mutation: proj_a's own sidecar, plugin, config.json, approval, and proj_b's sidecar ALL remain intact!
        self.assertTrue((cfg_dir / "sidecars" / sc_a / "sidecar.json").is_file())
        self.assertTrue((cfg_dir / "sidecars" / sc_b / "sidecar.json").is_file())
        self.assertTrue((proj_a / ".agents" / "plugins" / "traodoi").is_dir())
        self.assertEqual(cfg_before, (cfg_dir / "config.json").read_bytes())
        self.assertIsNotNone(installer.read_antigravity_approval(self.home, proj_a))

        # Also check foreign plugin_dir fails closed before deleting sc_a!
        m_data["sidecar_id"] = sc_a
        manifest_path.write_text(json.dumps(m_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (proj_a / ".agents" / "plugins" / "traodoi" / "hooks.json").write_text(
            json.dumps({"foreign": True}), encoding="utf-8",
        )
        with self.assertRaisesRegex(installer.InstallError, "không thuộc TraoDoi"):
            installer.disable_antigravity_for_project(self.home, proj_a, config_dir=str(cfg_dir))
        self.assertTrue((cfg_dir / "sidecars" / sc_a / "sidecar.json").is_file())
        self.assertEqual(cfg_before, (cfg_dir / "config.json").read_bytes())
        self.assertIsNotNone(installer.read_antigravity_approval(self.home, proj_a))

    def test_n13_enable_updates_plugin_and_sidecar_in_place_under_locked_directory(self):
        """N13: enable updates CLI-installed plugin and sidecar in-place even when rmtree/rmdir fail with PermissionError."""
        import install as installer

        cfg_dir = self.root / "gemini-n13-inplace"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "config.json").write_text(json.dumps({"theme": "keep-n13"}) + "\n", encoding="utf-8")

        app_dir = self.root / "Local" / "TraoDoi" / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        exe_path = app_dir / "TraoDoi.exe"
        exe_path.write_bytes(b"exe")
        cmd = installer.command_spec(exe_path, self.home)

        proj = self.root / "proj_n13_inplace"
        proj.mkdir(parents=True, exist_ok=True)

        cli_man = installer.install_antigravity_plugin(
            cmd, scope="project", project=str(proj), config_dir=str(cfg_dir), enable_sidecar=True,
        )
        sc_id = cli_man["sidecar_id"]
        sc_dir = cfg_dir / "sidecars" / sc_id
        p_dir = proj / ".agents" / "plugins" / "traodoi"
        stale_file = p_dir / "stale-obsolete.txt"
        stale_file.write_text("old", encoding="utf-8")

        real_rmdir = os.rmdir
        locked_targets = {os.path.normcase(str(sc_dir.resolve())), os.path.normcase(str(p_dir.resolve()))}

        def guarded_rmdir(target, *a, **kw):
            if os.path.normcase(str(Path(target).resolve())) in locked_targets:
                raise PermissionError(f"locked dir: {target}")
            return real_rmdir(target, *a, **kw)

        with patch("shutil.rmtree", side_effect=PermissionError("locked rmtree")), \
             patch("os.rmdir", side_effect=guarded_rmdir):
            res = installer.enable_antigravity_for_project(
                cmd, str(proj), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
            )
            self.assertTrue(res["installed"])
            self.assertFalse(stale_file.exists())
            self.assertTrue((p_dir / "plugin.json").is_file())
            self.assertTrue((p_dir / "hooks.json").is_file())
            self.assertTrue((p_dir / "rules" / "AGENTS.md").is_file())
            sc_data = json.loads((sc_dir / "sidecar.json").read_text(encoding="utf-8"))
            self.assertIn("command(*)", sc_data["agent_permissions"]["access_grants"])
            self.assertIsNotNone(installer.read_antigravity_approval(self.home, proj))

            # Second enable (reuse_existing_backup=True, backup_dir=None) also updates cleanly in-place.
            res2 = installer.enable_antigravity_for_project(
                cmd, str(proj), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
            )
            self.assertTrue(res2["installed"])
            self.assertTrue((sc_dir / "sidecar.json").is_file())

    def test_n13_mid_install_atomic_write_or_config_race_rolls_back_exact_bytes(self):
        """N13: mid-transaction _atomic_write failure or config.json race restores exact prior bytes and leaves no empty dirs."""
        import install as installer

        cfg_dir = self.root / "gemini-n13-tx"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_path = cfg_dir / "config.json"
        cfg_path.write_text(json.dumps({"theme": "keep-n13-tx"}) + "\n", encoding="utf-8")

        app_dir = self.root / "Local" / "TraoDoi" / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        exe_path = app_dir / "TraoDoi.exe"
        exe_path.write_bytes(b"exe")
        cmd = installer.command_spec(exe_path, self.home)

        proj = self.root / "proj_n13_tx"
        proj.mkdir(parents=True, exist_ok=True)
        cli_man = installer.install_antigravity_plugin(
            cmd, scope="project", project=str(proj), config_dir=str(cfg_dir), enable_sidecar=True,
        )
        sc_id = cli_man["sidecar_id"]
        sc_dir = cfg_dir / "sidecars" / sc_id
        p_dir = proj / ".agents" / "plugins" / "traodoi"

        def snap_bytes(directory):
            return {
                p.relative_to(directory).as_posix(): p.read_bytes()
                for p in sorted(directory.rglob("*")) if p.is_file()
            }

        before_plugin = snap_bytes(p_dir)
        before_sidecar = (sc_dir / "sidecar.json").read_bytes()
        before_cfg = cfg_path.read_bytes()

        # Case A: _atomic_write fails on sidecar.json AFTER plugin_dir was already written in-place.
        real_atomic = installer._atomic_write

        def fail_on_sidecar(path, payload):
            if Path(path).name == "sidecar.json":
                raise OSError("boom sidecar atomic_write")
            return real_atomic(path, payload)

        with patch.object(installer, "_atomic_write", side_effect=fail_on_sidecar), \
             self.assertRaisesRegex(OSError, "boom sidecar atomic_write"):
            installer.enable_antigravity_for_project(
                cmd, str(proj), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
            )

        self.assertEqual(before_plugin, snap_bytes(p_dir))
        self.assertEqual(before_sidecar, (sc_dir / "sidecar.json").read_bytes())
        self.assertEqual(before_cfg, cfg_path.read_bytes())
        self.assertFalse((sc_dir / "sidecar.json.tmp").exists())
        self.assertIsNone(installer.read_antigravity_approval(self.home, proj))
        self.assertFalse(installer.antigravity_project_backup_dir(self.home, proj).exists())

        # Case B: external config.json edit races after sidecar.json write -> InstallError rolls back plugin & sidecar while keeping external config edit.
        concurrent_cfg = None

        def mutate_cfg_after_sidecar(path, payload):
            nonlocal concurrent_cfg
            res = real_atomic(path, payload)
            if Path(path).name == "sidecar.json":
                cur = json.loads(cfg_path.read_text(encoding="utf-8"))
                cur["externalEdit"] = True
                concurrent_cfg = (json.dumps(cur, indent=2) + "\n").encode("utf-8")
                cfg_path.write_bytes(concurrent_cfg)
            return res

        with patch.object(installer, "_atomic_write", side_effect=mutate_cfg_after_sidecar), \
             self.assertRaisesRegex(installer.InstallError, "vừa thay đổi sau preflight"):
            installer.install_antigravity_plugin(
                cmd, scope="project", project=str(proj), config_dir=str(cfg_dir),
                backup_dir=None, enable_sidecar=True, include_full_access_permissions=True,
            )

        self.assertEqual(before_plugin, snap_bytes(p_dir))
        self.assertEqual(before_sidecar, (sc_dir / "sidecar.json").read_bytes())
        self.assertEqual(concurrent_cfg, cfg_path.read_bytes())

        # Case C: fresh install failing on sidecar.json leaves NO empty plugin_dir or sidecar_dir behind.
        proj_fresh = self.root / "proj_n13_fresh"
        proj_fresh.mkdir(parents=True, exist_ok=True)
        sc_fresh_dir = cfg_dir / "sidecars" / installer.standalone_sidecar_id(self.home, proj_fresh)
        with patch.object(installer, "_atomic_write", side_effect=fail_on_sidecar), \
             self.assertRaisesRegex(OSError, "boom sidecar atomic_write"):
            installer.enable_antigravity_for_project(
                cmd, str(proj_fresh), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
            )
        self.assertFalse(sc_fresh_dir.exists())
        self.assertFalse((proj_fresh / ".agents" / "plugins" / "traodoi").exists())
        self.assertFalse((proj_fresh / ".agents").exists())
        self.assertEqual(concurrent_cfg, cfg_path.read_bytes())

    def test_n13_rollback_in_place_and_disable_under_locked_directories(self):
        """N13: rollback restores previous plugin/sidecar in-place when dirs are locked, and disable deletes files first and tolerates locked rmdir."""
        import install as installer
        import traodoi_autonomy as auto_mod

        cfg_dir = self.root / "gemini-n13-rb"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "config.json").write_text(json.dumps({"theme": "keep-rb"}) + "\n", encoding="utf-8")

        app_dir = self.root / "Local" / "TraoDoi" / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        exe_path = app_dir / "TraoDoi.exe"
        exe_path.write_bytes(b"exe")
        cmd = installer.command_spec(exe_path, self.home)

        proj = self.root / "proj_n13_rb"
        proj.mkdir(parents=True, exist_ok=True)
        cli_man = installer.install_antigravity_plugin(
            cmd, scope="project", project=str(proj), config_dir=str(cfg_dir), enable_sidecar=True,
        )
        sc_id = cli_man["sidecar_id"]
        sc_dir = cfg_dir / "sidecars" / sc_id
        p_dir = proj / ".agents" / "plugins" / "traodoi"
        cli_sc_bytes = (sc_dir / "sidecar.json").read_bytes()
        cli_rules_bytes = (p_dir / "rules" / "AGENTS.md").read_bytes()

        res_en = installer.enable_antigravity_for_project(
            cmd, str(proj), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
        )
        self.assertNotEqual(cli_sc_bytes, (sc_dir / "sidecar.json").read_bytes())

        real_rmdir = os.rmdir
        locked_targets = {os.path.normcase(str(sc_dir.resolve())), os.path.normcase(str(p_dir.resolve()))}

        def locked_rmdir(target, *a, **kw):
            if os.path.normcase(str(Path(target).resolve())) in locked_targets:
                raise PermissionError(f"locked dir: {target}")
            return real_rmdir(target, *a, **kw)

        # Rollback back to CLI v1 while sidecar_dir and plugin_dir are locked by Antigravity.
        with patch("shutil.rmtree", side_effect=PermissionError("locked rmtree")), \
             patch("os.rmdir", side_effect=locked_rmdir):
            rb = installer.rollback_antigravity_plugin(
                res_en["backup_manifest"], home=self.home, allow_active_antigravity=True,
            )
            self.assertTrue(rb["rolled_back"])
            self.assertEqual(cli_sc_bytes, (sc_dir / "sidecar.json").read_bytes())
            self.assertEqual(cli_rules_bytes, (p_dir / "rules" / "AGENTS.md").read_bytes())

            # Disable while directories remain locked -> deletes files first, updates config/approval cleanly, tolerates locked rmdir.
            dis = installer.disable_antigravity_for_project(
                self.home, proj, config_dir=str(cfg_dir), allow_active_antigravity=True,
            )
            self.assertTrue(dis["disabled"])
            self.assertTrue(dis["plugin_removed"])
            self.assertFalse((sc_dir / "sidecar.json").exists())
            self.assertFalse((p_dir / "plugin.json").exists())
            self.assertFalse((p_dir / "hooks.json").exists())
            self.assertIsNone(installer.read_antigravity_approval(self.home, proj))
            cfg_after = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
            self.assertNotIn(sc_id, cfg_after.get("sidecars", {}))
            self.assertEqual([], auto_mod.installed_antigravity_plugins(self.home, config_dir=cfg_dir, projects=[proj]))

    def test_n13_reenable_after_locked_disable_and_empty_vs_foreign_dirs(self):
        """N13 rework: re-enable succeeds after locked disable leaves empty dirs; empty per-project sidecar dir succeeds (and stays empty on error); foreign file fails closed."""
        import install as installer
        import traodoi_autonomy as auto_mod

        cfg_dir = self.root / "gemini-n13-rework"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "config.json").write_text(json.dumps({"theme": "keep-n13-rw"}) + "\n", encoding="utf-8")
        proj_cfg_dir = cfg_dir / "projects"
        proj_cfg_dir.mkdir(parents=True, exist_ok=True)

        app_dir = self.root / "Local" / "TraoDoi" / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        exe_path = app_dir / "TraoDoi.exe"
        exe_path.write_bytes(b"exe")
        cmd = installer.command_spec(exe_path, self.home)

        # (a) CLI install -> Enable -> Disable with locked os.rmdir -> Re-enable MUST SUCCEED and become READY.
        proj_a = self.root / "proj_n13_rw_a"
        proj_a.mkdir(parents=True, exist_ok=True)
        cli_man = installer.install_antigravity_plugin(
            cmd, scope="project", project=str(proj_a), config_dir=str(cfg_dir), enable_sidecar=True,
        )
        sc_a_id = cli_man["sidecar_id"]
        sc_a_dir = cfg_dir / "sidecars" / sc_a_id
        p_a_dir = proj_a / ".agents" / "plugins" / "traodoi"

        installer.enable_antigravity_for_project(
            cmd, str(proj_a), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
        )

        real_rmdir = os.rmdir
        locked_targets = {os.path.normcase(str(sc_a_dir.resolve())), os.path.normcase(str(p_a_dir.resolve()))}

        def locked_rmdir(target, *a, **kw):
            if os.path.normcase(str(Path(target).resolve())) in locked_targets:
                raise PermissionError(f"locked dir: {target}")
            return real_rmdir(target, *a, **kw)

        with patch("os.rmdir", side_effect=locked_rmdir):
            dis = installer.disable_antigravity_for_project(
                self.home, proj_a, config_dir=str(cfg_dir), allow_active_antigravity=True,
            )
        self.assertTrue(dis["disabled"])
        self.assertTrue(sc_a_dir.is_dir())
        self.assertEqual([], list(sc_a_dir.iterdir()))
        self.assertTrue(p_a_dir.is_dir())
        self.assertEqual([], list(p_a_dir.iterdir()))

        # Re-enable in-place over those remaining empty dirs (patch rmdir/rmtree too!).
        with patch("shutil.rmtree", side_effect=PermissionError("locked rmtree")), \
             patch("os.rmdir", side_effect=locked_rmdir):
            re_en = installer.enable_antigravity_for_project(
                cmd, str(proj_a), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
            )
        self.assertTrue(re_en["installed"])
        expected_sc = json.dumps(
            installer.antigravity_sidecar_spec(
                cmd, project=str(proj_a), include_full_loop_permissions=True, include_full_access_permissions=True,
            ),
            ensure_ascii=False, indent=2,
        ).encode("utf-8") + b"\n"
        self.assertEqual(expected_sc, (sc_a_dir / "sidecar.json").read_bytes())
        expected_plugin_files = installer.antigravity_plugin_files(
            cmd, project=str(proj_a), include_sidecar=False,
            include_full_loop_permissions=True, include_full_access_permissions=True,
        )
        for rel, content in expected_plugin_files.items():
            self.assertEqual(content, (p_a_dir / rel).read_bytes())

        # Populate resolvedPermissions + managed project -> readiness must report READY ([]).
        ap_a = json.loads((sc_a_dir / "sidecar.json").read_text(encoding="utf-8"))["agent_permissions"]
        cfg_now = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
        cfg_now["sidecars"][sc_a_id]["projectId"] = "managed-n13-rw"
        cfg_now["sidecars"][sc_a_id]["resolvedPermissions"] = {
            "workspaceUris": ap_a["workspace_uris"],
            "accessGrants": ap_a["access_grants"],
        }
        (cfg_dir / "config.json").write_text(json.dumps(cfg_now, indent=2) + "\n", encoding="utf-8")
        (proj_cfg_dir / "managed-n13-rw.json").write_text(json.dumps({
            "id": "managed-n13-rw",
            "name": sc_a_id,
            "projectResources": {"resources": [{"folderUri": ap_a["workspace_uris"][0]}]},
            "sidecar": {"sidecarId": sc_a_id},
            "permissionGrants": {"permissionGrants": {"allow": ap_a["access_grants"]}},
        }), encoding="utf-8")
        self.assertEqual([], auto_mod.check_antigravity_permissions_ready(
            self.home, proj_a, config_dir=cfg_dir, require_full_loop=True, require_full_access=True,
        ))

        # (b) Existing CLI plugin + EMPTY per-project sidecar_dir only (exact MAIN 23:10 state) -> mid-install failure keeps plugin bytes & empty sidecar; subsequent Enable succeeds!
        proj_b = self.root / "proj_n13_rw_b"
        proj_b.mkdir(parents=True, exist_ok=True)
        cli_b = installer.install_antigravity_plugin(
            cmd, scope="project", project=str(proj_b), config_dir=str(cfg_dir), enable_sidecar=False,
        )
        self.assertIsNone(cli_b["sidecar_id"])
        p_b_dir = proj_b / ".agents" / "plugins" / "traodoi"
        before_p_b = {
            p.relative_to(p_b_dir).as_posix(): p.read_bytes()
            for p in sorted(p_b_dir.rglob("*")) if p.is_file()
        }
        sc_b_id = installer.standalone_sidecar_id(self.home, proj_b)
        sc_b_dir = cfg_dir / "sidecars" / sc_b_id
        sc_b_dir.mkdir(parents=True, exist_ok=True)

        real_atomic = installer._atomic_write

        def fail_sidecar(path, payload):
            if Path(path).name == "sidecar.json":
                raise OSError("boom sidecar on empty dir")
            return real_atomic(path, payload)

        with patch.object(installer, "_atomic_write", side_effect=fail_sidecar), \
             self.assertRaisesRegex(OSError, "boom sidecar on empty dir"):
            installer.enable_antigravity_for_project(
                cmd, str(proj_b), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
            )
        # Empty sidecar_dir remains an empty dir (not deleted) and existing plugin files are restored to exact prior bytes!
        self.assertTrue(sc_b_dir.is_dir())
        self.assertEqual([], list(sc_b_dir.iterdir()))
        after_fail_p_b = {
            p.relative_to(p_b_dir).as_posix(): p.read_bytes()
            for p in sorted(p_b_dir.rglob("*")) if p.is_file()
        }
        self.assertEqual(before_p_b, after_fail_p_b)

        # Without failure, Enable succeeds cleanly over the empty sidecar_dir!
        en_b = installer.enable_antigravity_for_project(
            cmd, str(proj_b), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
        )
        self.assertTrue(en_b["installed"])
        self.assertTrue((sc_b_dir / "sidecar.json").is_file())
        self.assertTrue((p_b_dir / "plugin.json").is_file())

        # (c) Sidecar dir containing any unrecognized foreign file STILL fails closed without modifying anything!
        proj_c = self.root / "proj_n13_rw_c"
        proj_c.mkdir(parents=True, exist_ok=True)
        sc_c_id = installer.standalone_sidecar_id(self.home, proj_c)
        sc_c_dir = cfg_dir / "sidecars" / sc_c_id
        sc_c_dir.mkdir(parents=True, exist_ok=True)
        foreign_note = sc_c_dir / "foreign-note.txt"
        foreign_note_bytes = b"do not overwrite"
        foreign_note.write_bytes(foreign_note_bytes)
        cfg_before_c = (cfg_dir / "config.json").read_bytes()
        with self.assertRaisesRegex(installer.InstallError, "không thuộc TraoDoi"):
            installer.enable_antigravity_for_project(
                cmd, str(proj_c), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
            )
        self.assertEqual(foreign_note_bytes, foreign_note.read_bytes())
        self.assertEqual(cfg_before_c, (cfg_dir / "config.json").read_bytes())
        self.assertFalse((proj_c / ".agents").exists())
        self.assertIsNone(installer.read_antigravity_approval(self.home, proj_c))

    def test_gui_launcher_normalizes_to_cli_exe_and_repairs_broken_gui_plugin_and_sidecar(self):
        """Desktop TraoDoi-GUI.exe must emit TraoDoi.exe in hooks/sidecar/AGENTS.md and self-heal broken GUI installs."""
        from traodoi_antigravity import resolve_antigravity_sidecar_managed_project
        from traodoi_bridge import canonical_project

        cfg_dir = self.root / "agy_cfg_gui_norm"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        proj = self.root / "proj_gui_norm"
        proj.mkdir(parents=True, exist_ok=True)
        gui_exe = self.root / "app" / "TraoDoi-GUI.exe"
        cli_exe = self.root / "app" / "TraoDoi.exe"

        # 1. traodoi._antigravity_command_spec normalizes TraoDoi-GUI.exe -> sibling TraoDoi.exe.
        with patch.object(traodoi, "BUS", str(self.home)):
            spec = traodoi._antigravity_command_spec(SimpleNamespace(command_prefix=[str(gui_exe)]))
        self.assertEqual(cli_exe.resolve(), Path(spec.executable).resolve())
        self.assertEqual((), spec.prefix_args)

        # 2. Direct install/enable with a TraoDoi-GUI.exe CommandSpec normalizes plugin, AGENTS.md, and sidecar.
        gui_cmd = installer.command_spec(gui_exe, self.home)
        sc_id = installer.standalone_sidecar_id(self.home, proj)
        pdir = proj / ".agents" / "plugins" / "traodoi"
        sdir = cfg_dir / "sidecars" / sc_id

        # Seed a broken v4.1.1 Desktop-written plugin & sidecar pointing to TraoDoi-GUI.exe.
        (pdir / "rules").mkdir(parents=True, exist_ok=True)
        (pdir / "plugin.json").write_text(json.dumps({"name": "traodoi", "version": "4.1.1"}), encoding="utf-8")
        broken_hook = f'"{gui_exe}" --home "{self.home}" agy-hook'
        (pdir / "hooks.json").write_text(json.dumps({
            "traodoi": {
                "SessionStart": [{"type": "command", "command": broken_hook, "timeout": 15}],
                "PreInvocation": [{"type": "command", "command": broken_hook, "timeout": 15}],
            }
        }), encoding="utf-8")
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "sidecar.json").write_text(json.dumps({
            "command": str(gui_exe),
            "args": ["--home", str(self.home), "agy-sidecar", "--project", canonical_project(proj)],
        }), encoding="utf-8")

        # Ownership inspection recognizes the broken GUI install for repair, but readiness MUST NOT accept it!
        p_info = installer.inspect_antigravity_plugin_dir(pdir)
        s_info = installer.inspect_antigravity_sidecar_dir(sdir)
        self.assertTrue(p_info["owned"] and p_info.get("gui_launcher"))
        self.assertTrue(s_info["owned"] and s_info.get("gui_launcher"))
        resolved_before = resolve_antigravity_sidecar_managed_project(self.home, proj, config_dir=cfg_dir)
        self.assertEqual("missing", resolved_before["status"])

        # Re-enabling repairs both plugin and sidecar cleanly to TraoDoi.exe!
        res = installer.enable_antigravity_for_project(
            gui_cmd, str(proj), config_dir=str(cfg_dir), full_access=True, wait_timeout=0.0,
        )
        self.assertTrue(res["installed"])
        hooks_after = json.loads((pdir / "hooks.json").read_text(encoding="utf-8"))
        for entries in hooks_after["traodoi"].values():
            for entry in entries:
                sub_entries = entry.get("hooks") if isinstance(entry, dict) and isinstance(entry.get("hooks"), list) else [entry]
                for sub in sub_entries:
                    self.assertIn("TraoDoi.exe", sub["command"])
                    self.assertNotIn("TraoDoi-GUI.exe", sub["command"])
        agents_md = (pdir / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("TraoDoi.exe", agents_md)
        self.assertNotIn("TraoDoi-GUI.exe", agents_md)
        sidecar_after = json.loads((sdir / "sidecar.json").read_text(encoding="utf-8"))
        self.assertEqual("traodoi.exe", Path(sidecar_after["command"]).name.lower())
        p_after = installer.inspect_antigravity_plugin_dir(pdir)
        s_after = installer.inspect_antigravity_sidecar_dir(sdir)
        self.assertTrue(p_after["owned"] and not p_after.get("gui_launcher"))
        self.assertTrue(s_after["owned"] and not s_after.get("gui_launcher"))


if __name__ == "__main__":
    unittest.main()
