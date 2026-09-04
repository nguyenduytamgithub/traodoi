import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from traodoi_bridge import RuntimePaths, session_lock


class TraoDoiGovernanceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.script = Path(__file__).with_name("traodoi.py")
        self.env = os.environ.copy()
        self.env["TRAODOI_HOME"] = str(self.home)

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
                     "Dung dung runtime", "--from", "user", "--text", "hello")
        self.assertTrue((home / "threads" / "explicit-home.jsonl").is_file())
        self.assertFalse((self.home / "threads" / "explicit-home.jsonl").exists())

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
            ("Chua co viec nao.", "Chưa có việc nào."),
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
