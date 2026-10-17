"""SPEC111 CLI acceptance against one supplied runtime, using disposable homes.

Usage: python -B accept_111_exe.py --exe C:/exact/runtime/TraoDoi.exe
           --output C:/new/acceptance-directory

The output directory must not exist. It retains fixtures, commands, actual
stdout/stderr and receipt.json. run_suite(prefix, output) permits an explicitly
labelled source rehearsal; only main() verifies and accepts a runtime EXE.
These scripted protocol probes do not stand in for the actual two-agent
awareness, blind reciprocal review, GUI/Telegram or installed-machine checks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import unittest


BODY = ("KẾT QUẢ: Đã kiểm tra bản fixture được chỉ định.\n"
        "BẰNG CHỨNG: Đọc lại artifact; kết quả tiến trình kiểm lưu trong log.\n"
        "CÒN VƯỚNG: Không còn trong phạm vi cô lập đã kiểm.")
REVIEW = (BODY + "\nTỰ KIỂM: Reviewer tự chạy subprocess kiểm SHA256; log đính kèm.\n"
          "PHẢN VÍ DỤ: Peer cũng đọc/ghi artifact này; hợp đồng GUI/Telegram đích "
          "không được subprocess CLI cô lập kiểm. Đã xét dữ liệu đổi và lệnh cũ.\n"
          "CHƯA CHỨNG MINH: GUI/Telegram và cài máy nằm ngoài probe này; "
          "cần nghiệm thu riêng nếu mức giao yêu cầu.")
LAUNCHER = re.compile(r"powershell\.exe -NoProfile -NonInteractive -EncodedCommand [A-Za-z0-9+/=]+\Z")
GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def metadata(output):
    return dict(line.split("=", 1) for line in output.splitlines()
                if line.startswith(("TRAODOI_", "USER_REPLY_DUE=", "DEBATE_REPLY_ALLOWED="))
                and "=" in line)


class Acceptance111(unittest.TestCase):
    """Independent subprocess/readback probes, without importing product code."""
    command_prefix = None
    output_root = None
    runs = None
    runtime_identity = None
    legacy_exe = None

    def setUp(self):
        # Keep Windows generated body/attachment paths below MAX_PATH even if
        # unittest method names describe the complete behavior.
        self.root = self.output_root / hashlib.sha256(self._testMethodName.encode()).hexdigest()[:8]
        self.root.mkdir()
        self.serial = 0
        self.home = self.root / "Nhà thử $x & O'Brien"
        (self.home / "threads").mkdir(parents=True)
        self.env = dict(os.environ, TRAODOI_HOME=str(self.home),
                        PYTHONUTF8="1", PYTHONIOENCODING="utf-8")

    def invoke(self, argv, *, success=True, label="cli"):
        self.serial += 1
        stem = self.root / (f"{self.serial:03d}-" + label)
        write_json(stem.with_suffix(".argv.json"), argv)
        result = subprocess.run(argv, cwd=self.root, env=self.env, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=60,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        stem.with_suffix(".stdout").write_text(result.stdout, encoding="utf-8")
        stem.with_suffix(".stderr").write_text(result.stderr, encoding="utf-8")
        output = result.stdout + result.stderr
        self.runs.append(dict(test=self._testMethodName, label=stem.name,
                              exit=result.returncode, expected_success=success))
        self.assertEqual(success, result.returncode == 0, output)
        if not success:
            self.assertNotRegex(output, r"TRAODOI_(POST|REPORT|ACK)_SAVED")
        return output

    def cli(self, *args, success=True):
        return self.invoke([*self.command_prefix, "--home", str(self.home), *map(str, args)],
                           success=success)

    def fixture(self, name, *, decision=False, assignee="codex", enhanced=True):
        project = self.root / name
        project.mkdir()
        canonical = os.path.normcase(str(project.resolve()))
        thread = name
        path = self.history(thread)
        path.write_text(json.dumps(dict(kind="meta", id=thread, title="SPEC111 disposable",
            project=canonical, opener="user", decider="user", context={},
            debate_allowed=False, created_at="2026-10-17T00:00:00+07:00")) + "\n", encoding="utf-8")
        # A synthetic local app fixture, with this still-running harness as PID.
        # No GUI, network, model or production app is started or inspected.
        app = dict(pid=os.getpid(), heartbeat_at=time.time(), project=canonical,
                   channel=thread, claude_session=name + "-claude", codex_session=name + "-codex",
                   binding_revision=1)
        app_path = self.home / "apps" / (hashlib.sha256(canonical.encode()).hexdigest() + ".json")
        write_json(app_path, app)
        binding_path = self.home / "bindings.json"
        bindings = json.loads(binding_path.read_text(encoding="utf-8")) if binding_path.exists() else dict(version=1, last_project=None, projects={})
        bindings["last_project"] = canonical
        bindings["projects"][canonical] = {a + "_session": name + "-" + a for a in ("claude", "codex")}
        write_json(binding_path, bindings)
        if decision:
            extra = ["--review-contract", "evidence_v1"] if enhanced else []
            self.cli("decide", thread, "--by", "user", "--assignee", assignee,
                     "--review-until-done", *extra, "--text", "Chỉ kiểm fixture cô lập.")
        return project, thread, app_path

    def history(self, thread):
        return self.home / "threads" / (thread + ".jsonl")

    def events(self, thread):
        return [json.loads(line) for line in self.history(thread).read_text(encoding="utf-8").splitlines()]

    def join(self, project, agent="codex", session=None):
        return metadata(self.cli("join", "--as", agent, "--project", project,
                                 "--session", session or project.name + "-" + agent))

    def generated(self, flags, key, *, body=BODY, submission=None, success=True, shell="powershell"):
        command = flags[key]
        self.assertRegex(command, LAUNCHER)
        file_key = "TRAODOI_REPLY_FILE" if key == "TRAODOI_POST_COMMAND" else key.replace("_COMMAND", "_FILE")
        body_path = Path(flags[file_key])
        self.assertTrue(body_path.resolve().is_relative_to(self.home.resolve()))
        body_path.write_text(body, encoding="utf-8")
        if submission is not None:
            submission_path = Path(flags[key.replace("_COMMAND", "_SUBMISSION_FILE")])
            self.assertTrue(submission_path.resolve().is_relative_to(self.home.resolve()))
            write_json(submission_path, submission)
        before = {p: p.read_bytes() for p in (self.home / "threads").glob("*.jsonl")}
        # Execute the complete generated string unchanged exactly once. Never
        # decode/reconstruct it or substitute a frozen index/token/digest.
        argv = ([str(GIT_BASH), "-c", command] if shell == "bash" else
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command])
        output = self.invoke(argv, success=success, label="generated-" + shell)
        if not success:
            self.assertEqual(before, {p: p.read_bytes() for p in (self.home / "threads").glob("*.jsonl")},
                             "Rejected generated action changed thread history")
        return output

    def artifact(self, name):
        path = self.root / (name + "-artifact.txt")
        path.write_text("Bản bàn giao fixture " + name + "\n", encoding="utf-8")
        return {"type": "files", "files": [{"path": str(path.resolve()), "sha256": sha256(path)}]}

    def self_check(self, artifact, name):
        """Record a real separate verifier process, not a hardcoded green log."""
        path = self.root / (name + "-own-check.log")
        item = artifact["files"][0]
        program = ("import hashlib,pathlib,sys; p=pathlib.Path(sys.argv[1]); "
                   "actual=hashlib.sha256(p.read_bytes()).hexdigest(); "
                   "print(str(p),actual); assert actual==sys.argv[2]; print('SHA256 PASS')")
        output = self.invoke([sys.executable, "-B", "-c", program, item["path"], item["sha256"]], label="own-check")
        path.write_text(output, encoding="utf-8")
        return path

    def execute(self, project, thread, artifact, agent="codex"):
        flags = self.join(project, agent)
        output = self.generated(flags, "TRAODOI_REPORT_COMMAND", submission={"artifacts": {agent: artifact}})
        self.assertIn(f"TRAODOI_REPORT_SAVED thread={thread} from={agent} decision=1", output)
        event = self.events(thread)[-1]
        self.assertEqual("execution", event["report_type"])
        self.assertEqual({agent}, set(event["artifacts"]))
        return event

    def test_execution_refuses_missing_changed_and_dirty_artifacts(self):
        # A missing validator or stale identity check would accept these reports.
        for case in ("absent", "changed", "missing", "dirty-git", "changed-head"):
            with self.subTest(case=case):
                project, thread, _ = self.fixture(case, decision=True)
                artifact = self.artifact(case)
                submission = {"artifacts": {"codex": artifact}}
                if case == "absent":
                    submission = {}
                elif case in ("changed", "missing"):
                    path = Path(artifact["files"][0]["path"])
                    path.write_text("changed", encoding="utf-8") if case == "changed" else path.unlink()
                else:
                    checkout = self.root / (case + "-git")
                    checkout.mkdir()
                    for args in (("init",), ("config", "user.email", "fixture@example.invalid"),
                                 ("config", "user.name", "Disposable fixture")):
                        self.invoke(["git", "-C", str(checkout), *args], label="git-fixture")
                    tracked = checkout / "artifact.txt"
                    tracked.write_text("one\n", encoding="utf-8")
                    self.invoke(["git", "-C", str(checkout), "add", "artifact.txt"], label="git-fixture")
                    self.invoke(["git", "-C", str(checkout), "commit", "-m", "fixture"], label="git-fixture")
                    commit = self.invoke(["git", "-C", str(checkout), "rev-parse", "HEAD"], label="git-fixture").strip()
                    submission = {"artifacts": {"codex": dict(type="git", path=str(checkout.resolve()), commit=commit, clean=True)}}
                    tracked.write_text("two\n", encoding="utf-8")
                    if case == "changed-head":
                        self.invoke(["git", "-C", str(checkout), "commit", "-am", "fixture changed"], label="git-fixture")
                self.generated(self.join(project), "TRAODOI_REPORT_COMMAND", submission=submission, success=False)
                self.assertFalse(any(e.get("report_type") == "execution" for e in self.events(thread)))

    def test_pass_refuses_missing_evidence_subsections_identity_and_level(self):
        for case in ("three-sections", "empty-counterexample", "no-level", "bad-level", "no-log", "missing-log", "changed-artifact", "wrong-identity"):
            with self.subTest(case=case):
                project, thread, _ = self.fixture(case, decision=True)
                artifact = self.artifact(case)
                self.execute(project, thread, artifact)
                flags = self.join(project, "claude")
                evidence = self.self_check(artifact, case)
                submission = dict(artifacts=json.loads(flags["TRAODOI_REVIEW_ARTIFACTS"]),
                                  verification_level="co_lap", attach=[str(evidence)])
                if case == "no-level": del submission["verification_level"]
                if case == "bad-level": submission["verification_level"] = "pretend"
                if case == "no-log": submission.pop("attach")
                if case == "missing-log": evidence.unlink()
                if case == "changed-artifact": Path(artifact["files"][0]["path"]).write_text("new bytes", encoding="utf-8")
                if case == "wrong-identity": submission["artifacts"] = {"codex": self.artifact("other")}
                body = BODY if case == "three-sections" else REVIEW
                if case == "empty-counterexample":
                    body = BODY + "\nTỰ KIỂM: Own subprocess log.\nPHẢN VÍ DỤ:\nCHƯA CHỨNG MINH: Outside scope GUI."
                self.generated(flags, "TRAODOI_REVIEW_COMMAND", body=body,
                               submission=submission, success=False)
                self.assertFalse(any(e.get("report_type") == "review" for e in self.events(thread)))

    def test_valid_pass_preserves_declared_source_and_runtime_levels(self):
        for level, shell in (("nguon", "powershell"), ("runtime", "bash")):
            with self.subTest(level=level):
                project, thread, _ = self.fixture(level, decision=True)
                artifact = self.artifact(level)
                self.execute(project, thread, artifact)
                flags = self.join(project, "claude")
                evidence = self.self_check(artifact, level)
                output = self.generated(flags, "TRAODOI_REVIEW_COMMAND", body=REVIEW, shell=shell,
                    submission=dict(artifacts=json.loads(flags["TRAODOI_REVIEW_ARTIFACTS"]),
                                    verification_level=level, attach=[str(evidence)]))
                self.assertIn(f"TRAODOI_REPORT_SAVED thread={thread} from=claude decision=1", output)
                stored = self.events(thread)[-1]
                self.assertEqual(level, stored["verification_level"])
                self.assertEqual(flags["TRAODOI_REVIEW_ARTIFACT_DIGEST"], stored["artifact_digest"])
                self.assertEqual("pass", stored["verdict"])
                self.assertEqual(1, len(stored["attachments"]))
                record = stored["attachments"][0]
                self.assertEqual(sha256(evidence), sha256(self.home / record["path"]))
                self.assertEqual(record["sha256"], sha256(self.home / record["path"]))
        # This asserts protocol level identity, not that the scripted reviewer
        # performed all runtime acceptance required for the actual product.

    def test_both_executor_review_requires_complete_current_cycle_map(self):
        project, thread, _ = self.fixture("both", decision=True, assignee="both")
        artifacts = {agent: self.artifact(agent) for agent in ("codex", "claude")}
        for agent in artifacts:
            self.execute(project, thread, artifacts[agent], agent)
        flags = self.join(project, "codex")
        self.assertEqual({"codex", "claude"}, set(json.loads(flags["TRAODOI_REVIEW_ARTIFACTS"])))
        evidence = self.self_check(artifacts["codex"], "both")
        self.generated(flags, "TRAODOI_REVIEW_COMMAND", body=REVIEW, success=False,
            submission=dict(artifacts={"codex": artifacts["codex"]}, verification_level="co_lap", attach=[str(evidence)]))
        # A distinct wrong-cycle CLI invocation must also leave history intact.
        before = self.history(thread).read_bytes()
        body_file = self.root / "wrong-cycle.txt"
        body_file.write_text(REVIEW, encoding="utf-8")
        submission_file = self.root / "wrong-cycle.json"
        write_json(submission_file, dict(artifacts=artifacts, verification_level="co_lap", attach=[str(evidence)]))
        self.cli("report", thread, "--from", "codex", "--decision-index", "1", "--cycle", "2",
                 "--status", "done", "--review", "--verdict", "pass", "--file", body_file,
                 "--submission-file", submission_file, success=False)
        self.assertEqual(before, self.history(thread).read_bytes())
        # Never retry the rejected launcher; request freshly generated metadata.
        fresh = self.join(project, "claude")
        self.generated(fresh, "TRAODOI_REVIEW_COMMAND", body=REVIEW,
            submission=dict(artifacts=json.loads(fresh["TRAODOI_REVIEW_ARTIFACTS"]),
                            verification_level="co_lap", attach=[str(evidence)]))
        stored = self.events(thread)[-1]
        self.assertEqual({"codex", "claude"}, set(stored["artifacts"]))

    def test_legacy_generated_report_needs_no_new_submission(self):
        project, thread, _ = self.fixture("legacy", decision=True, enhanced=False)
        flags = self.join(project)
        self.assertNotIn("TRAODOI_REPORT_SUBMISSION_FILE", flags)
        self.generated(flags, "TRAODOI_REPORT_COMMAND", shell="bash")
        review = self.join(project, "claude")
        self.assertNotIn("TRAODOI_REVIEW_SUBMISSION_FILE", review)
        self.generated(review, "TRAODOI_REVIEW_COMMAND", body=BODY)
        self.assertEqual("pass", self.events(thread)[-1]["verdict"])

    def test_legacy_frozen_launcher_survives_private_runtime_upgrade(self):
        """A launcher actually minted by 2.1.1 must work after runtime replacement."""
        if not self.legacy_exe or not self.runtime_identity or self.runtime_identity.get("kind") != "verified-exe":
            self.skipTest("Optional actual legacy EXE upgrade matrix; source rehearsal cannot prove it")
        old_exe = Path(self.legacy_exe).resolve(strict=True)
        new_exe = Path(self.runtime_identity["exe"]).resolve(strict=True)
        self.assertEqual(old_exe.name, new_exe.name)
        old_manifest = json.loads((old_exe.parent / "runtime-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual("2.1.1", old_manifest["version"], "--legacy-exe must identify the supplied actual 2.1.1 runtime")
        old_identity = dict(exe=str(old_exe), exe_sha256=sha256(old_exe),
            manifest_sha256=sha256(old_exe.parent / "runtime-manifest.json"),
            version=old_manifest["version"], build_id=old_manifest["build_id"])
        self.assertNotEqual(old_identity["exe_sha256"], self.runtime_identity["exe_sha256"],
                            "Upgrade probe needs distinct actual old/new EXE bytes")
        self.assertNotEqual(old_identity["build_id"], self.runtime_identity["build_id"],
                            "Upgrade probe needs distinct actual old/new build identities")
        private_app = self.root / "private-app"
        staged_new = self.root / "private-app-new"
        retained_old = self.root / "private-app-legacy"
        # Source runtimes are only read. Every copy/rename target is checked
        # against the new disposable test root; no installed file is replaced.
        for target in (private_app, staged_new, retained_old):
            self.assertTrue(target.resolve().is_relative_to(self.root.resolve()))
            self.assertFalse(target.exists())
        shutil.copytree(old_exe.parent, private_app)
        copied_exe = private_app / old_exe.name
        self.assertEqual(old_identity["exe_sha256"], sha256(copied_exe))
        self.invoke([str(copied_exe), "--exe-verify-runtime", str(private_app)], label="legacy-private-verify")
        self.command_prefix = [str(copied_exe)]
        project, thread, app_path = self.fixture("frozen-upgrade", decision=True, enhanced=False)
        # Actual 2.1.1 accepts exactly its six original app fields. Build this
        # faithful pre-upgrade fixture before the old EXE's first join; history
        # and grants are never rewritten.
        old_app = json.loads(app_path.read_text(encoding="utf-8"))
        old_app.pop("binding_revision")
        self.assertEqual({"pid", "heartbeat_at", "project", "channel", "claude_session", "codex_session"}, set(old_app))
        write_json(app_path, old_app)
        flags = self.join(project)
        self.assertIn("TRAODOI_REPORT_COMMAND", flags)
        self.assertNotIn("TRAODOI_REPORT_SUBMISSION_FILE", flags)
        command = flags["TRAODOI_REPORT_COMMAND"]
        self.assertRegex(command, LAUNCHER)
        command_path = self.root / "held-2.1.1-command.txt"
        command_path.write_text(command, encoding="utf-8")
        command_sha = sha256(command_path)
        before_events = self.events(thread)
        decision = next(e for e in before_events if e.get("kind") == "decision")
        self.assertEqual("iterative_v1", decision["review_policy"])
        self.assertNotIn("review_contract", decision)
        self.assertFalse(any(e.get("report_type") for e in before_events))

        shutil.copytree(new_exe.parent, staged_new)
        self.assertEqual(self.runtime_identity["exe_sha256"], sha256(staged_new / new_exe.name))
        self.invoke([str(staged_new / new_exe.name), "--exe-verify-runtime", str(staged_new)], label="new-private-verify")
        # Retain the complete old copy for inspection rather than deleting it.
        for target in (private_app, staged_new, retained_old):
            self.assertTrue(target.resolve().is_relative_to(self.root.resolve()))
        private_app.rename(retained_old)
        staged_new.rename(private_app)
        self.assertEqual(self.runtime_identity["exe_sha256"], sha256(copied_exe))
        self.assertEqual(command_sha, sha256(command_path))
        self.assertEqual(command, command_path.read_text(encoding="utf-8"))
        self.assertEqual(before_events, self.events(thread))
        output = self.generated(flags, "TRAODOI_REPORT_COMMAND", body=BODY)
        self.assertIn(f"TRAODOI_REPORT_SAVED thread={thread} from=codex decision=1 status=done", output)
        reports = [e for e in self.events(thread) if e.get("report_type")]
        self.assertEqual(1, len(reports))
        self.assertEqual("execution", reports[0]["report_type"])
        self.assertEqual(1, reports[0]["decision_index"])
        self.assertEqual(1, reports[0]["cycle"])
        self.assertEqual(BODY, reports[0]["text"])
        self.assertEqual("done", reports[0]["status"])
        self.assertEqual(old_identity["exe_sha256"], sha256(old_exe))
        self.assertEqual(old_identity["manifest_sha256"], sha256(old_exe.parent / "runtime-manifest.json"))
        self.assertEqual(command_sha, sha256(command_path))
        receipt = dict(status="pass", old=old_identity, new=self.runtime_identity,
            private_app=str(private_app), retained_old=str(retained_old),
            command_sha256=command_sha, command_file=str(command_path), report=reports[0],
            limits="Actual old EXE generated launcher executed once against a privately replaced new runtime; no installed runtime or live home was modified.")
        write_json(self.root / "frozen-upgrade-receipt.json", receipt)

    def policy(self, project, enabled):
        return metadata(self.cli("autonomy", "--project", project, "--by", "user", "--on" if enabled else "--off"))

    def compose(self, project, agent="codex", session=None, success=True):
        return metadata(self.cli("compose", "--as", agent, "--project", project,
                                 "--session", session or project.name + "-" + agent, success=success))

    def preserved(self):
        paths = [self.home / "bindings.json", *(self.home / "cursors").glob("*.json")]
        return {str(p): p.read_bytes() for p in paths if p.is_file()}

    def test_on_after_chat_and_chot_preserves_execution_and_review_debt(self):
        for phase in ("chat", "execution", "review"):
            with self.subTest(phase=phase):
                project, thread, _ = self.fixture(phase, decision=phase != "chat")
                if phase == "chat": self.cli("post", thread, "--from", "user", "--text", "Owner Chat")
                if phase == "review": self.execute(project, thread, self.artifact(phase))
                self.join(project)
                saved = self.preserved()
                decisions_reports = [e for e in self.events(thread) if e.get("kind") == "decision" or e.get("report_type")]
                self.compose(project, session="diagnostic-before-on", success=False)
                self.policy(project, True)
                flags = self.compose(project, session="new-diagnostic")
                output = self.generated(flags, "TRAODOI_POST_COMMAND", body="Bằng chứng mới: yêu cầu peer điều tra chỉ đọc.")
                self.assertIn(f"TRAODOI_POST_SAVED thread={thread} from=codex", output)
                self.assertEqual(saved, self.preserved())
                self.assertEqual(decisions_reports, [e for e in self.events(thread) if e.get("kind") == "decision" or e.get("report_type")])
                message = self.events(thread)[-1]
                self.assertEqual("read_only", message["scope"])
                self.assertEqual("codex", message["from"])
                self.assertEqual("new-diagnostic", message["source_session"])
                self.assertNotIn("owner_intent", message)
                peer = self.join(project, "claude")
                if phase == "review": self.assertIn("TRAODOI_REVIEW_COMMAND", peer)
                if phase == "execution": self.assertIn("TRAODOI_REPORT_COMMAND", self.join(project))

    def test_off_stop_and_off_on_invalidate_unposted_grants(self):
        for case in ("off", "off-on", "stop", "stop-owner-resume"):
            with self.subTest(case=case):
                project, thread, _ = self.fixture(case)
                self.policy(project, True)
                flags = self.compose(project)
                if case.startswith("off"):
                    self.policy(project, False)
                    if case == "off-on": self.policy(project, True)
                else:
                    self.cli("allow", thread, "--by", "user", "--off")
                    self.compose(project, session="stopped-diagnostic", success=False)
                    if case == "stop-owner-resume":
                        self.cli("post", thread, "--from", "user", "--text", "Owner resumes discussion")
                self.generated(flags, "TRAODOI_POST_COMMAND", body="Stale request must not post", success=False)
                if case == "stop-owner-resume":
                    fresh = self.compose(project, session="resumed-diagnostic")
                    self.generated(fresh, "TRAODOI_POST_COMMAND", body="Fresh read-only request after owner resume")

    def test_closed_work_concurrent_requests_create_one_readonly_incident(self):
        project, old, app_path = self.fixture("closed", decision=True)
        self.cli("close", old, "--by", "user")
        old_bytes = self.history(old).read_bytes()
        self.policy(project, True)
        # Main cursors already exist; neither diagnostic sender may seize them.
        for agent in ("codex", "claude"):
            write_json(self.home / "cursors" / (agent + ".json"), {old: 1})
        saved = self.preserved()
        processes = []
        for agent in ("codex", "claude"):
            argv = [*self.command_prefix, "--home", str(self.home), "compose", "--as", agent,
                    "--project", str(project), "--session", "diagnostic-" + agent]
            processes.append((agent, argv, subprocess.Popen(argv, env=self.env, cwd=self.root,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))))
        flags = {}
        for agent, argv, process in processes:
            out, err = process.communicate(timeout=60)
            write_json(self.root / ("race-" + agent + ".argv.json"), argv)
            (self.root / ("race-" + agent + ".stdout")).write_text(out, encoding="utf-8")
            (self.root / ("race-" + agent + ".stderr")).write_text(err, encoding="utf-8")
            self.assertEqual(0, process.returncode, out + err)
            self.runs.append(dict(test=self._testMethodName, label="race-" + agent, exit=process.returncode, expected_success=True))
            flags[agent] = metadata(out + err)
            self.assertNotIn("TRAODOI_DECISION", flags[agent])
        incidents = [p for p in (self.home / "threads").glob("*.jsonl") if p != self.history(old)]
        self.assertEqual(1, len(incidents))
        incident = incidents[0].stem
        self.assertEqual(incident, json.loads(app_path.read_text(encoding="utf-8"))["channel"])
        self.assertEqual(old_bytes, self.history(old).read_bytes())
        self.assertEqual(saved, self.preserved())
        events = self.events(incident)
        self.assertIn(events[0]["opener"], ("codex", "claude"))
        self.assertIn("incident_origin", events[0])
        self.assertFalse(any(e.get("from") == "user" or e.get("kind") == "decision" for e in events))
        # Use only one of the independently granted launchers; the other remains
        # unposted, rather than treating concurrent grants as permission to loop.
        self.generated(flags["codex"], "TRAODOI_POST_COMMAND", body="Concurrent incident diagnostic evidence")
        self.assertEqual("read_only", self.events(incident)[-1]["scope"])
        self.assertEqual(saved, self.preserved())
        narrow = self.join(project, session="unbound-fresh-session")
        for key in ("TRAODOI_DECISION", "TRAODOI_REPORT_COMMAND", "TRAODOI_REVIEW_COMMAND", "TRAODOI_REWORK"):
            self.assertNotIn(key, narrow)
        self.assertEqual(saved, self.preserved())
        peer = self.join(project, "claude")
        self.assertIn("TRAODOI_POST_COMMAND", peer)
        self.assertNotIn("TRAODOI_DECISION", peer)

    def test_wrong_project_stale_app_and_nonowner_policy_refuse_without_binding(self):
        project, thread, app_path = self.fixture("scope", decision=True)
        self.policy(project, True)
        self.join(project)
        saved = self.preserved()
        wrong = self.root / "unrelated-project"
        wrong.mkdir()
        self.policy(wrong, True)
        self.compose(wrong, session="scope-codex", success=False)
        self.cli("autonomy", "--project", project, "--by", "codex", "--off", success=False)
        app = json.loads(app_path.read_text(encoding="utf-8"))
        app["heartbeat_at"] = time.time() - 3600
        write_json(app_path, app)
        self.compose(project, session="diagnostic-stale", success=False)
        self.assertEqual(saved, self.preserved())
        self.assertEqual(1, len([e for e in self.events(thread) if e.get("kind") == "decision"]))


def run_suite(command_prefix, output, *, identity=None, legacy_exe=None):
    """Run a bounded matrix; every file write stays under new output directory."""
    output = Path(output).resolve()
    if len(str(output)) > 110:
        raise ValueError("Use an output path at most 110 characters long (Windows generated file paths)")
    output.mkdir(parents=True, exist_ok=False)
    class SuppliedRuntimeAcceptance(Acceptance111):
        pass
    SuppliedRuntimeAcceptance.command_prefix = [str(p) for p in command_prefix]
    SuppliedRuntimeAcceptance.output_root = output
    SuppliedRuntimeAcceptance.runs = []
    SuppliedRuntimeAcceptance.runtime_identity = identity
    SuppliedRuntimeAcceptance.legacy_exe = str(legacy_exe) if legacy_exe else None
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SuppliedRuntimeAcceptance)
    if identity and identity.get("kind") == "verified-exe":
        def exact_runtime_remains_unchanged():
            exe = Path(identity["exe"])
            manifest_path = exe.parent / "runtime-manifest.json"
            if sha256(exe) != identity["exe_sha256"] or sha256(manifest_path) != identity["manifest_sha256"]:
                raise AssertionError("Supplied EXE/manifest changed during acceptance")
            verification = subprocess.run([str(exe), "--exe-verify-runtime", str(exe.parent)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            (output / "runtime-final-verification.stdout").write_text(verification.stdout, encoding="utf-8")
            (output / "runtime-final-verification.stderr").write_text(verification.stderr, encoding="utf-8")
            if verification.returncode:
                raise AssertionError("Supplied runtime failed final manifest verification: " + verification.stdout + verification.stderr)
        suite.addTest(unittest.FunctionTestCase(exact_runtime_remains_unchanged))
        write_json(output / "runtime-manifest.snapshot.json", json.loads(
            (Path(identity["exe"]).parent / "runtime-manifest.json").read_text(encoding="utf-8")))
    started = time.monotonic()
    with (output / "unittest.log").open("w", encoding="utf-8") as log:
        result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    receipt = dict(status="pass" if result.wasSuccessful() else "fail", tests=result.testsRun,
        failures=len(result.failures), errors=len(result.errors), skipped=len(result.skipped),
        identity=identity or dict(kind="source-rehearsal", command_prefix=list(command_prefix)),
        legacy_exe=str(legacy_exe) if legacy_exe else None,
        runs=SuppliedRuntimeAcceptance.runs, elapsed_seconds=round(time.monotonic() - started, 3),
        limits="Disposable CLI protocol acceptance only. Actual Claude/Codex awareness and blind reciprocal review, GUI/Telegram and installed runtime acceptance remain separate required checks. Declared verification_level probes validate identity/storage, not substantive reviewer quality.")
    write_json(output / "receipt.json", receipt)
    print((output / "unittest.log").read_text(encoding="utf-8"))
    print(json.dumps(dict(status=receipt["status"], tests=result.testsRun,
        failures=receipt["failures"], errors=receipt["errors"], skipped=receipt["skipped"], subprocesses=len(receipt["runs"]),
        receipt=str(output / "receipt.json"), identity=receipt["identity"]), ensure_ascii=False))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--legacy-exe", type=Path,
                        help="Optional actual 2.1.1 TraoDoi.exe; copied privately to test held-launcher upgrade")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if os.name != "nt" or not GIT_BASH.is_file():
        parser.error("Windows PowerShell and Git Bash are required")
    if not args.exe.is_absolute() or not args.output.is_absolute():
        parser.error("--exe and --output must be absolute paths")
    exe = args.exe.resolve(strict=True)
    legacy_exe = None
    if args.legacy_exe:
        if not args.legacy_exe.is_absolute():
            parser.error("--legacy-exe must be an absolute path")
        legacy_exe = args.legacy_exe.resolve(strict=True)
        if legacy_exe.name != exe.name:
            parser.error("--legacy-exe and --exe must have the same runtime executable filename")
    verified = subprocess.run([str(exe), "--exe-verify-runtime", str(exe.parent)], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=60,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if verified.returncode:
        parser.error("Exact supplied runtime failed manifest verification: " + verified.stdout + verified.stderr)
    manifest_path = exe.parent / "runtime-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    identity = dict(kind="verified-exe", exe=str(exe), exe_sha256=sha256(exe),
                    manifest_sha256=sha256(manifest_path), version=manifest.get("version"),
                    build_id=manifest.get("build_id"))
    return 0 if run_suite([str(exe)], args.output, identity=identity, legacy_exe=legacy_exe).wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
