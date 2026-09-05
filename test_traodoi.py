import argparse
import ast
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import traodoi
from traodoi_bridge import InvalidStateError, RuntimePaths, session_lock


class TraoDoiGovernanceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.script = Path(__file__).with_name("traodoi.py")
        self.env = os.environ.copy()
        self.env["TRAODOI_HOME"] = str(self.home)
        traodoi._set_bus(self.home)

    def run_cli(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, str(self.script), *args],
            cwd=self.script.parent,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if success and result.returncode != 0:
            self.fail(result.stdout + result.stderr)
        if not success and result.returncode == 0:
            self.fail("Lenh le ra phai bi tu choi: " + result.stdout)
        return result

    def app(self, channel, claude=None, codex=None):
        (self.home / "app.json").write_text(json.dumps({"pid": 123,
            "heartbeat_at": time.time(), "project": str(self.home), "channel": channel,
            "claude_session": claude, "codex_session": codex}), encoding="utf-8")

    def hook(self, payload, *extra):
        command = [sys.executable, str(self.script), "--home", str(self.home), "hook", *extra]
        return subprocess.run(command, input=json.dumps(payload), capture_output=True,
            text=True, encoding="utf-8", env=self.env, cwd=self.script.parent)

    def test_default_home_is_user_traodoi_not_local_app_data(self):
        env = self.env.copy(); env.pop("TRAODOI_HOME", None)
        env.update(USERPROFILE=str(self.home / "User"), LOCALAPPDATA=str(self.home / "ignored"))
        result = subprocess.run([sys.executable, "-c", "import traodoi; print(traodoi.BUS)"],
            cwd=self.script.parent, env=env, capture_output=True, text=True,
            encoding="utf-8", check=True)
        self.assertEqual(str(self.home / "User" / ".traodoi"), result.stdout.strip())

    def test_explicit_home_wins_over_environment(self):
        home = self.home / "explicit"
        self.run_cli("--home", str(home), "new", "--id", "explicit-home", "--title",
                     "Dung dung runtime", "--from", "user", "--project", str(self.home),
                     "--text", "hello")
        self.assertTrue((home / "threads" / "explicit-home.jsonl").is_file())
        self.assertFalse((self.home / "threads" / "explicit-home.jsonl").exists())

    def test_new_thread_records_canonical_project_and_fold_tracks_migration(self):
        project_a = self.home / "Dự án A"
        project_b = self.home / "Dự án B"
        project_a.mkdir()
        project_b.mkdir()
        traodoi.cmd_new(argparse.Namespace(
            title="Project scoped", sender="user", id="project-scoped",
            max_rounds=None, decider=None, debate=False, text="hello",
            file=None, project=str(project_a),
        ))

        state = traodoi.fold(traodoi._read_events("project-scoped"))
        self.assertEqual(os.path.normcase(str(project_a.resolve())), state["project"])

        traodoi._append(traodoi._thread_path("project-scoped"), {
            "kind": "meta_update", "project": os.path.normcase(str(project_b.resolve())),
        })
        traodoi._EVENTS_CACHE.clear()
        migrated = traodoi.fold(traodoi._read_events("project-scoped"))
        self.assertEqual(os.path.normcase(str(project_b.resolve())), migrated["project"])

    def test_repo_context_and_post_head_follow_thread_project(self):
        project_a = self.home / "repo-a"
        project_b = self.home / "repo-b"
        project_a.mkdir()
        project_b.mkdir()
        canonical_a = os.path.normcase(str(project_a.resolve()))
        canonical_b = os.path.normcase(str(project_b.resolve()))
        calls = []

        def fake_git(argv, *, cwd, **_kwargs):
            canonical = os.path.normcase(str(Path(cwd).resolve()))
            calls.append((tuple(argv), canonical))
            if argv[-2:] == ("branch", "--show-current"):
                output = "branch-a\n" if canonical == canonical_a else "branch-b\n"
            else:
                output = "aaaaaaa\n" if canonical == canonical_a else "bbbbbbb\n"
            return subprocess.CompletedProcess(argv, 0, stdout=output)

        traodoi._CTX_CACHE.clear()
        with patch("subprocess.run", side_effect=fake_git):
            context_a = traodoi._repo_context(project_a)
            context_b = traodoi._repo_context(project_b)

        self.assertEqual(("branch-a", "aaaaaaa"),
                         (context_a["branch"], context_a["head"]))
        self.assertEqual(("branch-b", "bbbbbbb"),
                         (context_b["branch"], context_b["head"]))
        self.assertEqual({canonical_a, canonical_b}, {cwd for _argv, cwd in calls})

        with patch.object(traodoi, "_repo_context", return_value={
            "repo": "repo-a", "project": canonical_a,
            "branch": "branch-a", "head": "post-head", "host": "test",
        }):
            traodoi.cmd_new(argparse.Namespace(
                title="Post context", sender="user", id="post-context",
                max_rounds=None, decider=None, debate=False, text="first",
                file=None, project=str(project_a),
            ))
            traodoi.cmd_post(argparse.Namespace(
                thread="post-context", sender="user", agree=False,
                text="second", file=None,
            ))
        self.assertEqual("post-head", self.events("post-context")[-1]["head"])

    def test_context_banner_is_neutral_and_uses_project_path(self):
        project = self.home / "repo"
        project.mkdir()
        canonical = os.path.normcase(str(project.resolve()))
        with patch.object(traodoi, "_repo_context", return_value={
            "repo": "repo", "project": canonical,
            "branch": "main", "head": "abc1234", "host": "test",
        }):
            banner = traodoi.context_banner({"project": canonical, "context": {}})

        self.assertIn(canonical, banner)
        self.assertIn(
            "Phải đọc hướng dẫn của project hiện tại, gồm AGENTS.md và CLAUDE.md nếu có.",
            banner,
        )
        for forbidden in ("luat vang", "3 tang loi", "Salework",
                          str(self.script.resolve().parent)):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, banner)

    def test_thread_filter_excludes_other_project_and_legacy(self):
        project_a = self.home / "A"
        project_b = self.home / "B"
        project_a.mkdir()
        project_b.mkdir()
        self.direct_thread("thread-a", project_a)
        self.direct_thread("thread-b", project_b)
        traodoi._append(traodoi._thread_path("legacy"), {
            "kind": "meta", "id": "legacy", "title": "Legacy",
        })

        self.assertEqual(["thread-a"], traodoi.thread_ids_for_project(project_a))
        self.assertEqual(["thread-b"], traodoi.thread_ids_for_project(project_b))

    def test_project_filter_covers_pending_read_list_next_and_join_backlog(self):
        project_a = self.home / "A"
        project_b = self.home / "B"
        project_a.mkdir()
        project_b.mkdir()
        self.direct_thread("a-one", project_a, text="message-a-one")
        self.direct_thread("a-two", project_a, text="message-a-two")
        self.direct_thread("b-one", project_b, text="message-b")
        traodoi._append(traodoi._thread_path("legacy"), {
            "kind": "meta", "id": "legacy", "title": "Legacy",
        })
        traodoi._append(traodoi._thread_path("legacy"), {
            "kind": "message", "from": "user", "at": traodoi._now(),
            "text": "message-legacy", "round": 1,
        })

        self.assertEqual(2, traodoi.pending_for("codex", project_a)[0])

        listed = io.StringIO()
        with redirect_stdout(listed):
            traodoi.cmd_list(argparse.Namespace(
                project=str(project_a), open_only=False,
            ))
        self.assertIn("a-one", listed.getvalue())
        self.assertIn("a-two", listed.getvalue())
        self.assertNotIn("b-one", listed.getvalue())
        self.assertNotIn("legacy", listed.getvalue())

        read = io.StringIO()
        with redirect_stdout(read):
            traodoi.cmd_read(argparse.Namespace(
                agent="codex", project=str(project_a), thread=None,
                peek=False, quiet=False, full=False,
            ))
        self.assertIn("message-a-one", read.getvalue())
        self.assertIn("message-a-two", read.getvalue())
        self.assertNotIn("message-b", read.getvalue())
        self.assertNotIn("message-legacy", read.getvalue())
        cursor = json.loads((self.home / "cursors" / "codex.json").read_text(
            encoding="utf-8"
        ))
        self.assertEqual({"a-one", "a-two"}, set(cursor))

        traodoi.cmd_post(argparse.Namespace(
            thread="a-two", sender="user", agree=False,
            text="next-a", file=None,
        ))
        next_output = io.StringIO()
        with redirect_stdout(next_output):
            traodoi.cmd_next(argparse.Namespace(
                agent="codex", project=str(project_a), interval=0,
                timeout=1, quiet=True,
            ))
        self.assertIn("next-a", next_output.getvalue())
        self.assertNotIn("message-b", next_output.getvalue())

        paths = RuntimePaths(self.home)
        traodoi.touch_app(paths, project_a, "a-one", pid=123)
        traodoi.bind_session(paths, "claude", project_a, "claude-a")
        joined = io.StringIO()
        with redirect_stdout(joined):
            traodoi.cmd_join(argparse.Namespace(
                agent="claude", project=str(project_a), session="claude-a",
                bind=True,
            ))
        self.assertIn("a-two", joined.getvalue())
        self.assertNotIn("b-one", joined.getvalue())
        self.assertNotIn("legacy", joined.getvalue())

    def test_watch_and_gui_route_through_project_filter(self):
        tree = ast.parse(self.script.read_text(encoding="utf-8"))
        functions = {
            node.name: node for node in tree.body
            if isinstance(node, ast.FunctionDef)
        }
        watch_source = ast.unparse(functions["cmd_watch"])
        view_source = ast.unparse(functions["cmd_view"])

        self.assertIn("thread_ids_for_project(args.project)", watch_source)
        self.assertNotIn("_all_thread_ids()", watch_source)
        self.assertIn("thread_ids_for_project(state_ref['project'])", view_source)

    def test_agent_cli_commands_require_project_without_cwd_fallback(self):
        commands = (
            ("new", "--title", "Scoped", "--from", "user", "--text", "hello"),
            ("read", "--for", "codex"),
            ("list",),
            ("watch", "--for", "codex", "--once"),
            ("next", "--for", "codex", "--timeout", "1"),
        )
        for command in commands:
            with self.subTest(command=command[0]):
                result = self.run_cli(*command, success=False)
                self.assertIn("--project", result.stdout + result.stderr)

        view_args = traodoi.build_parser().parse_args(["view"])
        self.assertIsNone(view_args.project)

    def test_view_project_resolution_uses_explicit_last_or_picker(self):
        project_a = self.home / "A"
        project_b = self.home / "B"
        project_c = self.home / "C"
        for project in (project_a, project_b, project_c):
            project.mkdir()
        paths = RuntimePaths(self.home / "bus")
        traodoi.touch_app(paths, project_a, "a", pid=1)
        chooser_calls = []

        explicit = traodoi.resolve_view_project(
            paths, str(project_b), lambda: chooser_calls.append(True)
        )
        remembered = traodoi.resolve_view_project(
            paths, None, lambda: chooser_calls.append(True)
        )
        picked = traodoi.resolve_view_project(
            RuntimePaths(self.home / "empty-bus"), None, lambda: str(project_c)
        )

        self.assertEqual(os.path.normcase(str(project_b.resolve())), explicit)
        self.assertEqual(os.path.normcase(str(project_a.resolve())), remembered)
        self.assertEqual(os.path.normcase(str(project_c.resolve())), picked)
        self.assertEqual([], chooser_calls)

    def test_invalid_or_cancelled_project_preserves_view_state(self):
        paths = RuntimePaths(self.home / "bus")
        original = {
            "project": "old", "ids": ["a"], "current": "a", "sig": (1,),
            "pending_new": True, "queued": {"a": 1}, "baselines": {"a": 1},
        }
        state = dict(original)

        self.assertIsNone(traodoi.resolve_view_project(paths, None, lambda: ""))
        self.assertEqual(original, state)
        with self.assertRaises(InvalidStateError):
            traodoi.activate_view_project(
                paths, state, self.home / "missing-project", pid=2
            )
        self.assertEqual(original, state)
        self.assertFalse((paths.home / "app.json").exists())

    def test_project_switch_resets_selection_presence_and_binding(self):
        project_a = self.home / "A"
        project_b = self.home / "B"
        project_a.mkdir()
        project_b.mkdir()
        paths = RuntimePaths(self.home)
        traodoi.touch_app(paths, project_a, "thread-a", pid=1)
        traodoi.bind_session(paths, "claude", project_a, "claude-a")
        traodoi.set_presence("claude", "thinking", "thread-a")
        traodoi.set_presence("codex", "thinking", "thread-a")
        state = {
            "project": os.path.normcase(str(project_a.resolve())),
            "ids": ["thread-a"], "current": "thread-a", "sig": (1,),
            "pending_new": True, "queued": {"thread-a": 1},
            "baselines": {"thread-a": 1},
        }

        app_state = traodoi.activate_view_project(
            paths, state, project_b, pid=2
        )
        canonical_b = os.path.normcase(str(project_b.resolve()))

        self.assertEqual(canonical_b, state["project"])
        self.assertEqual([], state["ids"])
        self.assertIsNone(state["current"])
        self.assertIsNone(state["sig"])
        self.assertFalse(state["pending_new"])
        self.assertEqual({}, state["queued"])
        self.assertEqual({}, state["baselines"])
        self.assertEqual(canonical_b, app_state["project"])
        self.assertEqual((None, None),
                         (app_state["claude_session"], app_state["codex_session"]))
        self.assertEqual("", app_state["channel"])
        for agent in ("claude", "codex"):
            with self.subTest(agent=agent):
                presence = traodoi.get_presence(agent)
                self.assertEqual("idle", presence["state"])
                self.assertEqual("", presence["thread"])

    def test_legacy_migration_backs_up_hashes_and_tags_threads(self):
        target = self.home / "Salework"
        other = self.home / "Other"
        target.mkdir()
        other.mkdir()
        traodoi._ensure_dirs()
        for thread_id in ("legacy-a", "legacy-b"):
            traodoi._append(traodoi._thread_path(thread_id), {
                "kind": "meta", "id": thread_id, "title": thread_id,
            })
        self.direct_thread("scoped", other)
        originals = {
            path.name: path.read_bytes()
            for path in sorted((self.home / "threads").glob("*.jsonl"))
        }

        result = traodoi.migrate_legacy_threads(target)
        backup = Path(result["backup"])
        manifest = json.loads((backup / "manifest.json").read_text(
            encoding="utf-8"
        ))
        canonical = os.path.normcase(str(target.resolve()))

        self.assertEqual(2, result["migrated"])
        self.assertEqual(len(originals), manifest["file_count"])
        self.assertEqual(sum(map(len, originals.values())), manifest["total_bytes"])
        self.assertEqual(set(originals), set(manifest["files"]))
        for name, original in originals.items():
            with self.subTest(name=name):
                self.assertEqual(original, (backup / "threads" / name).read_bytes())
                self.assertEqual(len(original), manifest["files"][name]["bytes"])
                self.assertEqual(hashlib.sha256(original).hexdigest(),
                                 manifest["files"][name]["sha256"])
        for thread_id in ("legacy-a", "legacy-b"):
            events = traodoi._read_events(thread_id)
            self.assertEqual(
                {"kind": "meta_update", "project": canonical}, events[-1]
            )
            self.assertEqual(canonical, traodoi.fold(events)["project"])
        self.assertEqual(originals["scoped.jsonl"],
                         (self.home / "threads" / "scoped.jsonl").read_bytes())

    def test_legacy_migration_rolls_back_on_write_failure(self):
        target = self.home / "Salework"
        target.mkdir()
        traodoi._ensure_dirs()
        for thread_id in ("legacy-a", "legacy-b"):
            traodoi._append(traodoi._thread_path(thread_id), {
                "kind": "meta", "id": thread_id, "title": thread_id,
            })
        originals = {
            path.name: path.read_bytes()
            for path in sorted((self.home / "threads").glob("*.jsonl"))
        }
        real_append = traodoi._append
        append_count = 0

        def fail_after_one(path, record):
            nonlocal append_count
            append_count += 1
            if append_count == 2:
                raise OSError("injected append failure")
            real_append(path, record)

        with patch.object(traodoi, "_append", side_effect=fail_after_one):
            with self.assertRaisesRegex(OSError, "injected append failure"):
                traodoi.migrate_legacy_threads(target)

        for name, original in originals.items():
            with self.subTest(name=name):
                self.assertEqual(
                    original, (self.home / "threads" / name).read_bytes()
                )
        self.assertEqual([], traodoi.thread_ids_for_project(target))

    def test_legacy_notice_is_truthful_in_list_read_and_gui(self):
        project = self.home / "Salework"
        project.mkdir()
        traodoi._ensure_dirs()
        for thread_id in ("legacy-a", "legacy-b"):
            traodoi._append(traodoi._thread_path(thread_id), {
                "kind": "meta", "id": thread_id, "title": thread_id,
            })
        expected = ("Có 2 việc chưa gắn dự án. Chạy lệnh migrate với đường dẫn "
                    "dự án để gắn.")

        listed = io.StringIO()
        with redirect_stdout(listed):
            traodoi.cmd_list(argparse.Namespace(
                project=str(project), open_only=False,
            ))
        read = io.StringIO()
        with redirect_stdout(read):
            traodoi.cmd_read(argparse.Namespace(
                agent="codex", project=str(project), thread=None,
                peek=False, quiet=False, full=False,
            ))

        self.assertIn(expected, listed.getvalue())
        self.assertIn(expected, read.getvalue())
        self.assertEqual(expected, traodoi.legacy_notice())
        tree = ast.parse(self.script.read_text(encoding="utf-8"))
        view = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                    and node.name == "cmd_view")
        self.assertIn("legacy_notice()", ast.unparse(view))

    def test_user_visible_copy_uses_vietnamese_diacritics(self):
        tree = ast.parse(self.script.read_text(encoding="utf-8"))
        functions = {
            node.name: node for node in tree.body
            if isinstance(node, ast.FunctionDef)
        }
        visible_copy = "\n".join(
            node.value
            for function_name in ("cmd_view", "cmd_join")
            for node in ast.walk(functions[function_name])
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )
        replacements = (
            ("Khong co tkinter tren may nay.", "Không có tkinter trên máy này."),
            ("Trao doi - Claude / Codex", "Trao đổi - Claude / Codex"),
            ("Cac viec", "Các việc"),
            ("An viec da xong", "Ẩn việc đã xong"),
            ("Ban noi (ca Claude va Codex deu nghe)", "Bạn nói (cả Claude và Codex đều nghe)"),
            ("Dang gui...", "Đang gửi..."),
            ("LOI: viec nay DA DONG", "LỖI: việc này ĐÃ ĐÓNG"),
            ("LOI: chua chon viec nao", "LỖI: chưa chọn việc nào"),
            ("Da gui. Hai agent se thay o luot doc ke tiep.", "Đã gửi. Hai agent sẽ thấy ở lượt đọc kế tiếp."),
            ("Da mo viec moi tu tin cua ban.", "Đã mở việc mới từ tin của bạn."),
            ("DA BAT che do VIEC MOI", "ĐÃ BẬT chế độ VIỆC MỚI"),
            ("Da huy che do viec moi", "Đã hủy chế độ việc mới"),
            ("Viec moi", "Việc mới"),
            ("CHOT", "CHỐT"),
            ("CHOT: chon phuong an va giao viec", "CHỐT: chọn phương án và giao việc"),
            ("LAM THEO phuong an cua:", "LÀM THEO phương án của:"),
            ("Ket hop ca hai", "Kết hợp cả hai"),
            ("Toi tu quyet", "Tôi tự quyết"),
            ("Ca hai", "Cả hai"),
            ("Chua giao - chi ghi nhan", "Chưa giao - chỉ ghi nhận"),
            ("Chua chon viec nao.", "Chưa chọn việc nào."),
            ("Nhap ly do / pham vi truoc khi chot.", "Nhập lý do / phạm vi trước khi chốt."),
            ("LAM THEO: phuong an cua ", "LÀM THEO: phương án của "),
            ("Da chot: theo ", "Đã chốt: theo "),
            ("Viec van hien o day de ban xem lai.", "Việc vẫn hiện ở đây để bạn xem lại."),
            ("Da CHO PHEP 2 dua trao doi.", "Đã CHO PHÉP hai đứa trao đổi."),
            ("Da DONG quyen trao doi.", "Đã ĐÓNG quyền trao đổi."),
            ("CHO 2 DUA TRAO DOI", "CHO HAI ĐỨA TRAO ĐỔI"),
            ("Da cho them 3 luot (gio toi da ", "Đã cho thêm 3 lượt (giờ tối đa "),
            ("Viec da mo lai.", "Việc đã mở lại."),
            ("CHO THEM 3 LUOT", "CHO THÊM 3 LƯỢT"),
            ("CHO CHOT", "CHỜ CHỐT"),
            ("DANG MO", "ĐANG MỞ"),
            ("DONG Y", "ĐỒNG Ý"),
            ("DUNG TRAO DOI", "DỪNG TRAO ĐỔI"),
            ("Chua co viec nao cho du an nay.",
             "Chưa có việc nào cho dự án này."),
            ("toi da ", "tối đa "),
            (" vong/ben  |  nguoi chot: ", " vòng/bên  |  người chốt: "),
            ("CHUA duoc phep phan bien nhau; chung chi tra loi ban", "CHƯA được phép phản biện nhau; chúng chỉ trả lời bạn"),
            ("HET VONG PHAN BIEN", "HẾT VÒNG PHẢN BIỆN"),
            ("dang cho nguoi chot", "đang chờ người chốt"),
            ("dang suy nghi", "đang suy nghĩ"),
            ("CAC VIEC KHAC DANG CHO (chi tom tat):", "CÁC VIỆC KHÁC ĐANG CHỜ (chỉ tóm tắt):"),
            ("tin chua doc", "tin chưa đọc"),
            ("LOI: ", "LỖI: "),
            ("GUI", "GỬI"),
        )
        for unaccented, accented in replacements:
            with self.subTest(unaccented=unaccented):
                self.assertNotIn(unaccented, visible_copy)
                self.assertIn(accented, visible_copy)

        cli_copy = "\n".join(
            node.value
            for function_name in (
                "cmd_new",
                "cmd_post",
                "cmd_decide",
                "cmd_extend",
                "cmd_config",
                "build_parser",
            )
            for node in ast.walk(functions[function_name])
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )
        cli_replacements = (
            ("Da tao thread", "Đã tạo thread"),
            ("HET ", "HẾT "),
            (" VONG CA HAI BEN -> cho ", " VÒNG CẢ HAI BÊN -> chờ "),
            ("' chot.", "' chốt."),
            ("chot boi ", "chốt bởi "),
            ("Da mo lai viec (truoc do la ", "Đã mở lại việc (trước đó là "),
            ("Da luu:", "Đã lưu:"),
            ("0 = cho mai mai", "0 = chờ mãi mãi"),
        )
        for unaccented, accented in cli_replacements:
            with self.subTest(cli_unaccented=unaccented):
                self.assertNotIn(unaccented, cli_copy)
                self.assertIn(accented, cli_copy)

    def test_join_prints_one_bound_channel_once(self):
        self.new_thread("auto-brief"); self.app("auto-brief", codex="codex-1")
        args = ("join", "--as", "claude", "--project", str(self.home), "--session", "claude-1")
        first, second = self.run_cli(*args, "--bind"), self.run_cli(*args)
        self.assertIn("Chu du an mo viec", first.stdout); self.assertEqual("", second.stdout)
        app = json.loads((self.home / "app.json").read_text(encoding="utf-8"))
        self.assertEqual("claude-1", app["claude_session"])

    def test_new_session_gets_full_selected_thread_and_other_unread_counts(self):
        self.new_thread("selected"); self.app("selected")
        base = ("join", "--as", "claude", "--project", str(self.home), "--session")
        self.run_cli(*base, "old", "--bind")
        self.new_thread("other-open")
        self.run_cli("post", "other-open", "--from", "user", "--text", "tin hai")
        brief = self.run_cli(*base, "new", "--bind")
        self.assertIn("Chu du an mo viec", brief.stdout)
        self.assertIn("other-open: 2 tin chưa đọc", brief.stdout)
        cursor = json.loads((self.home / "cursors/claude.json").read_text(encoding="utf-8"))
        self.assertNotIn("other-open", cursor)

    def test_session_start_hook_auto_briefs_claude(self):
        self.new_thread("hook-brief"); self.app("hook-brief")
        payload = {"hook_event_name": "SessionStart", "cwd": str(self.home), "session_id": "hook"}
        result = self.hook(payload)
        self.assertEqual(0, result.returncode); self.assertIn("Chu du an mo viec", result.stdout)
        self.run_cli("post", "hook-brief", "--from", "user", "--text", "wake")
        payload.update(hook_event_name="Stop", stop_hook_active=False)
        stopped = self.hook(payload)
        self.assertEqual(2, stopped.returncode); self.assertIn("join --as claude", stopped.stderr)

    def test_async_start_ignores_history_then_wakes_for_later_post(self):
        self.new_thread("listen"); self.app("listen")
        payload = json.dumps({"hook_event_name": "SessionStart", "cwd": str(self.home),
                              "session_id": "claude-listen"})
        command = [sys.executable, str(self.script), "--home", str(self.home),
                   "hook", "--listen", "--timeout", "2"]
        listener = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", env=self.env, cwd=self.script.parent)
        listener.stdin.write(payload); listener.stdin.close(); time.sleep(.2)
        self.assertIsNone(listener.poll(), "old history caused a startup wake")
        self.run_cli("post", "listen", "--from", "user", "--text", "new batch")
        listener.wait(timeout=3); error = listener.stderr.read(); listener.stderr.close()
        self.assertEqual(2, listener.returncode); self.assertIn("join --as claude", error)

    def test_active_stop_ignores_backlog_and_rearms_for_next_post(self):
        self.new_thread("rearm"); self.app("rearm", claude="claude-rearm")
        payload = {"hook_event_name": "Stop", "cwd": str(self.home),
                   "session_id": "claude-rearm", "stop_hook_active": False}
        first_wake = self.hook(payload, "--timeout", "0")
        self.assertEqual(2, first_wake.returncode)
        self.run_cli("join", "--as", "claude", "--project", str(self.home),
                     "--session", "claude-rearm")
        self.run_cli("post", "rearm", "--from", "user", "--text", "arrived mid-turn")

        payload["stop_hook_active"] = True
        command = [sys.executable, str(self.script), "--home", str(self.home),
                   "hook", "--timeout", "2"]
        waiter = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", env=self.env,
            cwd=self.script.parent)
        def cleanup_waiter():
            if waiter.poll() is None:
                waiter.kill(); waiter.wait(timeout=3)
            waiter.stderr.close()
        self.addCleanup(cleanup_waiter)
        waiter.stdin.write(json.dumps(payload)); waiter.stdin.close()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            probe = session_lock(RuntimePaths(self.home), "claude-rearm")
            if probe is None:
                break
            probe.close(); time.sleep(.01)
        else:
            self.fail("active Stop did not acquire its session lock")
        self.assertIsNone(
            waiter.poll(), "backlog made the active Stop exit instead of re-arming"
        )
        self.run_cli("post", "rearm", "--from", "user", "--text", "next batch")
        waiter.wait(timeout=3); error = waiter.stderr.read()
        self.assertEqual(2, waiter.returncode); self.assertIn("join --as claude", error)
        joined = self.run_cli("join", "--as", "claude", "--project", str(self.home),
                              "--session", "claude-rearm")
        self.assertIn("arrived mid-turn", joined.stdout)
        self.assertIn("next batch", joined.stdout)

    def new_thread(self, thread_id, *, max_rounds="3", decider="user"):
        self.run_cli(
            "new",
            "--id",
            thread_id,
            "--project",
            str(self.home),
            "--title",
            "Kiem thu quan tri",
            "--from",
            "user",
            "--decider",
            decider,
            "--max-rounds",
            max_rounds,
            "--debate",
            "--text",
            "Chu du an mo viec",
        )

    def direct_thread(self, thread_id, project, *, text="hello"):
        traodoi.cmd_new(argparse.Namespace(
            title=thread_id, sender="user", id=thread_id,
            max_rounds=None, decider=None, debate=False,
            text=text, file=None, project=str(project),
        ))

    def events(self, thread_id):
        path = self.home / "threads" / f"{thread_id}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_agent_agree_waits_for_user_decider_instead_of_closing(self):
        self.new_thread("agent-agree")

        result = self.run_cli(
            "post",
            "agent-agree",
            "--from",
            "claude",
            "--agree",
            "--text",
            "Da kiem chung va dong y",
        )

        self.assertIn("cho nguoi chot", result.stdout.lower())
        show = self.run_cli("show", "agent-agree")
        self.assertIn("[open]", show.stdout)
        self.assertTrue(self.events("agent-agree")[-1]["agree"])

    def test_each_agent_can_answer_user_once_after_round_limit(self):
        self.new_thread("free-after-limit", max_rounds="1")
        for sender in ("claude", "codex"):
            self.run_cli(
                "post",
                "free-after-limit",
                "--from",
                sender,
                "--text",
                f"Tra loi dau cua {sender}",
            )
        for sender in ("claude", "codex"):
            self.run_cli(
                "post",
                "free-after-limit",
                "--from",
                sender,
                "--text",
                f"Phan bien cua {sender}",
            )
        self.assertIn("[awaiting_decision]", self.run_cli("show", "free-after-limit").stdout)
        self.run_cli(
            "post",
            "free-after-limit",
            "--from",
            "user",
            "--text",
            "Chu du an hoi them",
        )

        for sender in ("claude", "codex"):
            self.run_cli(
                "post",
                "free-after-limit",
                "--from",
                sender,
                "--text",
                f"Tra loi them cua {sender}",
            )
        denied = self.run_cli(
            "post",
            "free-after-limit",
            "--from",
            "codex",
            "--text",
            "Khong duoc loi dung luot mien phi",
            success=False,
        )

        self.assertIn("awaiting_decision", denied.stdout + denied.stderr)
        replies = [
            event
            for event in self.events("free-after-limit")
            if event.get("text", "").startswith("Tra loi them")
        ]
        self.assertEqual(2, len(replies))
        self.assertTrue(all(event["counts_round"] is False for event in replies))

    def test_closed_thread_still_blocks_agent_free_reply(self):
        self.new_thread("closed-is-absolute")
        self.run_cli(
            "decide",
            "closed-is-absolute",
            "--by",
            "user",
            "--text",
            "Chu du an chot",
        )

        denied = self.run_cli(
            "post",
            "closed-is-absolute",
            "--from",
            "codex",
            "--text",
            "Khong duoc noi sau khi dong",
            success=False,
        )

        self.assertIn("Thread da dong", denied.stdout + denied.stderr)

    def test_only_decider_agent_can_decide_but_user_keeps_override(self):
        self.new_thread("user-decides", decider="user")
        denied = self.run_cli(
            "decide",
            "user-decides",
            "--by",
            "claude",
            "--text",
            "Agent khong co quyen chot",
            success=False,
        )
        self.assertIn("nguoi chot", (denied.stdout + denied.stderr).lower())
        self.assertIn("[open]", self.run_cli("show", "user-decides").stdout)

        self.new_thread("agent-decides", decider="claude")
        self.run_cli(
            "decide",
            "agent-decides",
            "--by",
            "claude",
            "--text",
            "Dung nguoi chot",
        )
        self.assertIn("[closed]", self.run_cli("show", "agent-decides").stdout)

        self.new_thread("user-overrides", decider="claude")
        self.run_cli(
            "decide",
            "user-overrides",
            "--by",
            "user",
            "--text",
            "Chu du an luon co quyen chot",
        )
        self.assertIn("[closed]", self.run_cli("show", "user-overrides").stdout)

    def test_only_user_can_allow_debate_or_extend_rounds(self):
        self.run_cli(
            "new",
            "--id",
            "operator-controls",
            "--project",
            str(self.home),
            "--title",
            "Kiem thu quyen dieu phoi",
            "--from",
            "user",
            "--text",
            "Chua cho phep tranh luan",
        )

        for command in ("allow", "extend"):
            with self.subTest(command=command):
                denied = self.run_cli(
                    command,
                    "operator-controls",
                    success=False,
                )
                self.assertIn("--by", denied.stdout + denied.stderr)
                denied = self.run_cli(
                    command,
                    "operator-controls",
                    "--by",
                    "claude",
                    success=False,
                )
                self.assertIn("chu du an", (denied.stdout + denied.stderr).lower())

        self.run_cli("allow", "operator-controls", "--by", "user")
        self.run_cli(
            "extend",
            "operator-controls",
            "--by",
            "user",
            "--rounds",
            "2",
        )
        show = self.run_cli("show", "operator-controls")
        self.assertIn("gioi han: 5 vong/ben", show.stdout)

    def test_agent_cannot_create_thread_with_itself_as_decider(self):
        denied = self.run_cli(
            "new",
            "--id",
            "self-decider",
            "--project",
            str(self.home),
            "--title",
            "Agent khong tu dat quyen chot",
            "--from",
            "claude",
            "--decider",
            "claude",
            "--text",
            "Tu mo viec",
            success=False,
        )

        self.assertIn("chu du an", (denied.stdout + denied.stderr).lower())
        self.assertFalse((self.home / "threads" / "self-decider.jsonl").exists())

        self.run_cli(
            "new",
            "--id",
            "user-appoints-agent",
            "--project",
            str(self.home),
            "--title",
            "Chu du an dat nguoi chot",
            "--from",
            "user",
            "--decider",
            "claude",
            "--text",
            "Chu du an mo viec",
        )
        self.assertIn(
            "nguoi chot: claude",
            self.run_cli("show", "user-appoints-agent").stdout.lower(),
        )


if __name__ == "__main__":
    unittest.main()
