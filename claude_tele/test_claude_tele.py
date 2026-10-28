import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_tele as ct  # noqa: E402

SID_A = "aaaaaaaa-1111-2222-3333-444444444444"
SID_B = "bbbbbbbb-1111-2222-3333-444444444444"


class FakeTelegram:
    def __init__(self, fail=None):
        self.calls = []
        self.next_id = 100
        self.fail = fail or {}   # method -> list of TgError to raise in order
        self.updates = []

    def call(self, method, params=None, timeout=20):
        self.calls.append((method, params or {}))
        queue = self.fail.get(method)
        if queue:
            raise queue.pop(0)
        if method == "sendMessage":
            self.next_id += 1
            return {"message_id": self.next_id}
        if method == "getUpdates":
            updates, self.updates = self.updates, []
            return updates
        return True

    def sent(self):
        return [p for m, p in self.calls if m == "sendMessage"]

    def reactions(self):
        return [p["reaction"][0]["emoji"] for m, p in self.calls if m == "setMessageReaction"]


def balanced(html_text):
    for tag in ("b", "i", "s", "code", "pre", "blockquote", "a"):
        opens = len(re.findall(rf"<{tag}(\s[^>]*)?>", html_text))
        if opens != html_text.count(f"</{tag}>"):
            return False
    return True


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = ct.Home(Path(self.tmp.name) / "home").ensure()
        self.project = Path(self.tmp.name) / "salework-auto"
        (self.project / ".worktrees" / "wt1").mkdir(parents=True)
        self.cfg = {"chat_id": 42, "user_id": 7, "projects": [str(self.project)], "token_dpapi": "x"}
        ct.write_json(self.home.config, self.cfg)

    def tearDown(self):
        self.tmp.cleanup()

    def transcript(self, rows):
        path = Path(self.tmp.name) / f"t{time.time_ns()}.jsonl"
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        return str(path)


_ids = iter(range(10_000_000))


def _uid(prefix):
    return f"{prefix}{next(_ids)}"


def user(text, uuid=None, kind="human"):
    row = {"type": "user", "message": {"role": "user", "content": text}, "uuid": uuid or _uid("u")}
    if kind:
        row["origin"] = {"kind": kind}
    return row


def wake(text):
    return user("<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n"
                "<system-reminder>\nStop hook blocking error from command \"Stop\": " + text, kind="task-notification")


def queued(text):
    return {"type": "attachment", "uuid": _uid("q"),
            "attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": "human"}}}


def tool_result():
    return {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}, "uuid": _uid("r")}


def text(t, uuid=None, stop="end_turn"):
    return {"type": "assistant", "uuid": uuid or _uid("a"),
            "message": {"content": [{"type": "text", "text": t}], "stop_reason": stop}}


def tool_use():
    return {"type": "assistant", "uuid": _uid("t"),
            "message": {"content": [{"type": "tool_use", "name": "Bash"}], "stop_reason": "tool_use"}}


class RenderTests(unittest.TestCase):
    def test_table_becomes_bullets(self):
        units = ct.md_units("| Việc | Trạng thái |\n|---|---|\n| Bản sửa | **Chốt được ngay**: test |")
        self.assertEqual(units[0], "<i>Việc — Trạng thái</i>")
        self.assertEqual(units[1], "• <b>Bản sửa</b> — <b>Chốt được ngay</b>: test")

    def test_wide_table_lists_columns(self):
        units = ct.md_units("| A | B | C |\n|---|---|---|\n| x | 1 | 2 |")
        self.assertEqual(units, ["• <b>x</b>", "    <i>B</i>: 1", "    <i>C</i>: 2"])

    def test_code_block_is_separate_message_and_escaped(self):
        md = "Trước\n\n```text\nLÀM THEO: SPEC #57 <x> & y\n```\n\nSau"
        msgs = ct.render_reply(md, [], "HDR")
        self.assertEqual([m["kind"] for m in msgs], ["text", "code", "text"])
        self.assertTrue(msgs[0]["html"].startswith("HDR\nTrước"))
        self.assertEqual(msgs[1]["html"],
                         '<pre><code class="language-text">LÀM THEO: SPEC #57 &lt;x&gt; &amp; y</code></pre>')

    def test_code_first_reply_keeps_code_message_pure(self):
        msgs = ct.render_reply("```\nabc\n```", [], "HDR")
        self.assertEqual(msgs, [{"kind": "text", "html": "HDR"}, {"kind": "code", "html": "<pre>abc</pre>"}])

    def test_inline_rules(self):
        self.assertEqual(ct.inline("gọi `_map_primary` và snake_case_name"),
                         "gọi <code>_map_primary</code> và snake_case_name")
        self.assertEqual(ct.inline("[docs](https://x.y/a?b=1&c=2) và [f.py](src/f.py:3)"),
                         '<a href="https://x.y/a?b=1&amp;c=2">docs</a> và f.py')
        self.assertEqual(ct.inline("*nghiêng* **đậm** ~~gạch~~ 2 * 3 * 4"),
                         "<i>nghiêng</i> <b>đậm</b> <s>gạch</s> 2 * 3 * 4")
        self.assertEqual(ct.inline("a < b && c > d"), "a &lt; b &amp;&amp; c &gt; d")

    def test_headings_lists_quotes(self):
        units = ct.md_units("## Tiêu đề C#\n- mục\n  - con\n1. một\n- [x] xong\n> trích\n> dẫn\n---")
        self.assertEqual(units, ["<b>Tiêu đề C#</b>", "• mục", "   ◦ con", "1. một", "☑ xong",
                                 "<blockquote>trích\ndẫn</blockquote>", "──────────"])

    def test_long_text_splits_balanced(self):
        md = "\n".join(f"- **mục {i}** " + "chữ " * 60 for i in range(80))
        msgs = ct.render_reply(md, [], "HDR")
        self.assertGreater(len(msgs), 2)
        for m in msgs:
            self.assertLessEqual(len(m["html"]), ct.MSG_LIMIT)
            self.assertTrue(balanced(m["html"]), m["html"][:80])
        joined = "".join(ct.html_to_plain(m["html"]) for m in msgs)
        self.assertIn("mục 79", joined)

    def test_long_code_splits_without_loss(self):
        code = "\n".join(f"line {i} <&>" for i in range(1500))
        msgs = ct.code_messages("bash", code)
        self.assertGreater(len(msgs), 1)
        for m in msgs:
            self.assertLessEqual(len(m), ct.MSG_LIMIT)
            self.assertTrue(balanced(m))
        restored = "\n".join(ct.html_to_plain(m) for m in msgs)
        self.assertEqual(restored, code)

    def test_single_huge_line(self):
        msgs = ct.code_messages("", "x" * 9000)
        self.assertEqual("".join(ct.html_to_plain(m) for m in msgs), "x" * 9000)
        msgs = ct.render_reply("y" * 9000, [], "H")
        self.assertTrue(all(len(m["html"]) <= ct.MSG_LIMIT for m in msgs))
        self.assertEqual(sum(ct.html_to_plain(m["html"]).count("y") for m in msgs), 9000)

    def test_progress_is_collapsed_first(self):
        msgs = ct.render_reply("Kết luận", ["Đang đọc <log>", "```\nraw\n```"], "HDR")
        self.assertEqual(msgs[0]["kind"], "progress")
        self.assertTrue(msgs[0]["html"].startswith("<blockquote expandable><b>Diễn biến</b>\n"))
        self.assertIn("&lt;log&gt;", msgs[0]["html"])
        self.assertEqual(msgs[1]["html"], "HDR\nKết luận")


class TranscriptTests(Base):
    def test_turn_entries_keep_conversation_drop_tools(self):
        rows = [user("cũ"), text("cũ"), user("hỏi đi"), text("Đang xem", stop="tool_use"), tool_use(),
                tool_result(), queued("thêm ý này"),
                {"type": "assistant", "isSidechain": True, "message": {"content": [{"type": "text", "text": "sub"}]}},
                text("Phần 1"), {"type": "custom-title", "customTitle": "Chào nha"}]
        turn = ct.extract_turn(rows)
        self.assertEqual([(e["kind"], e["text"]) for e in turn["entries"]],
                         [("user", "hỏi đi"), ("claude", "Đang xem"), ("user", "thêm ý này"), ("claude", "Phần 1")])
        self.assertTrue(turn["ended_text"])
        self.assertEqual(turn["title"], "Chào nha")

    def test_wakes_are_not_user_lines(self):
        self.assertEqual(ct.row_entries(wake("[TRAODOI_WAKE] Run: x")), [])
        self.assertEqual(ct.row_entries(wake("[TELEGRAM] Chủ dự án nhắn")), [])
        self.assertEqual(ct.row_entries(user("<scheduled-task x>", kind=None)), [])
        self.assertEqual(ct.row_entries(user("gõ tay", kind=None))[0]["text"], "gõ tay")

    def test_last_text_marked_end_even_if_tool_follows_nothing(self):
        path = self.transcript([user("hỏi"), text("Đang làm", stop="tool_use"), tool_use()])
        reply = ct.collect_reply({"transcript_path": path}, wait=0, sleep=lambda s: None)
        self.assertEqual([e["text"] for e in reply["entries"]], ["hỏi", "Đang làm"])

    def test_hint_used_when_transcript_lags(self):
        path = self.transcript([user("hỏi"), text("Đang làm", stop="tool_use"), tool_use(), tool_result()])
        reply = ct.collect_reply({"transcript_path": path, "last_assistant_message": "Xong rồi"},
                                 wait=0, sleep=lambda s: None)
        self.assertEqual([(e["text"], e.get("end")) for e in reply["entries"]],
                         [("hỏi", None), ("Đang làm", False), ("Xong rồi", True)])

    def test_next_turn_already_started_still_finds_stopped_turn(self):
        # Stop của lượt "gõ trên máy" chạy khi lượt TraoDoi kế tiếp đã ghi prompt vào transcript
        rows = [user("lượt trước"), text("trả lời trước"), user("ko có gì ngăn cả"), text("Bỏ hết chỗ dừng"),
                wake("[TRAODOI_WAKE] Run: join"), tool_use()]
        path = self.transcript(rows)
        reply = ct.collect_reply({"transcript_path": path, "last_assistant_message": "Bỏ hết chỗ dừng"},
                                 wait=0, sleep=lambda s: None)
        self.assertEqual(ct.turn_origin(reply["prompt"]), "pc")
        self.assertEqual([e["text"] for e in reply["entries"]], ["ko có gì ngăn cả", "Bỏ hết chỗ dừng"])
        anchored = ct.extract_turn(ct.read_tail_rows(path), prompt_id=None)
        self.assertEqual(ct.turn_origin(anchored["prompt"]), "traodoi")  # không neo thì lấy nhầm lượt mới

    def test_prompt_id_anchor(self):
        first = user("một")
        first["promptId"] = "p1"
        rows = [first, text("đáp một"), user("hai"), text("đáp hai")]
        turn = ct.extract_turn(rows, prompt_id="p1")
        self.assertEqual([e["text"] for e in turn["entries"]], ["một", "đáp một"])

    def test_origins(self):
        self.assertEqual(ct.turn_origin(user("chào")), "pc")
        self.assertEqual(ct.turn_origin(wake("[TELEGRAM] Chủ")), "telegram")
        self.assertEqual(ct.turn_origin(wake("[TRAODOI_WAKE] Run")), "traodoi")
        self.assertEqual(ct.turn_origin(user("<task-notification>\n<summary>x</summary>")), "background")
        self.assertEqual(ct.turn_origin(user("<scheduled-task name=x>")), "scheduled")


class OutboxTests(Base):
    def test_flush_in_order_maps_messages_and_replies_first_only(self):
        tg = FakeTelegram()
        ct.enqueue_reply(self.home, SID_A, [{"kind": "text", "html": "1"}, {"kind": "code", "html": "<pre>2</pre>"}],
                         reply_to=9)
        self.assertTrue(ct.flush_outbox(self.home, tg, self.cfg, sleep=lambda s: None))
        sent = tg.sent()
        self.assertEqual([p["text"] for p in sent], ["1", "<pre>2</pre>"])
        self.assertEqual(sent[0]["reply_parameters"]["message_id"], 9)
        self.assertNotIn("reply_parameters", sent[1])
        self.assertEqual(ct.read_json(self.home.msgmap)["map"], {"101": SID_A, "102": SID_A})
        self.assertEqual(list(self.home.outbox.glob("*.json")), [])

    def test_parse_error_falls_back_to_plain(self):
        tg = FakeTelegram(fail={"sendMessage": [ct.TgError(400, "Bad Request: can't parse entities")]})
        ct.enqueue_reply(self.home, SID_A, [{"kind": "text", "html": "<b>a &amp; b"}])
        self.assertTrue(ct.flush_outbox(self.home, tg, self.cfg, sleep=lambda s: None))
        self.assertEqual(tg.sent()[-1]["text"], "a & b")
        self.assertNotIn("parse_mode", tg.sent()[-1])

    def test_network_error_keeps_job_for_retry(self):
        tg = FakeTelegram(fail={"sendMessage": [ct.TgError(0, "URLError")]})
        ct.enqueue_reply(self.home, SID_A, [{"kind": "text", "html": "1"}, {"kind": "text", "html": "2"}])
        self.assertFalse(ct.flush_outbox(self.home, tg, self.cfg, sleep=lambda s: None))
        self.assertEqual(len(list(self.home.outbox.glob("*.json"))), 1)
        self.assertTrue(ct.flush_outbox(self.home, tg, self.cfg, sleep=lambda s: None))
        self.assertEqual([p["text"] for p in tg.sent()], ["1", "1", "2"])


class ForwardTests(Base):
    def payload(self, path, sid=SID_A):
        return {"session_id": sid, "cwd": str(self.project), "transcript_path": path,
                "hook_event_name": "Stop"}

    def test_forward_sends_conversation_sets_target_and_dedupes(self):
        path = self.transcript([user("cho lệnh"), text("**Tóm tắt**\n\n```\nSPEC\n```"),
                                {"type": "custom-title", "customTitle": "Chào nha"}])
        tg = FakeTelegram()
        self.assertEqual(ct.forward_turn(self.home, self.cfg, self.payload(path), tg=tg, sleep=lambda s: None), "sent")
        sent = tg.sent()
        self.assertEqual([p["text"] for p in sent],
                         ["🧑 <b>Bạn</b> (trên máy)\ncho lệnh", "🤖 <b>Claude</b>\n<b>Tóm tắt</b>", "<pre>SPEC</pre>"])
        self.assertEqual([p.get("disable_notification", False) for p in sent], [True, False, False])
        state = ct.read_json(self.home.sessions)
        self.assertEqual(state["target"], SID_A)
        self.assertEqual(state["sessions"][SID_A]["title"], "Chào nha")
        self.assertEqual(ct.forward_turn(self.home, self.cfg, self.payload(path), tg=tg, sleep=lambda s: None),
                         "duplicate")
        self.assertEqual(len(tg.sent()), 3)
        self.assertEqual((self.home.last / f"{SID_A}.md").read_text(encoding="utf-8"), "**Tóm tắt**\n\n```\nSPEC\n```")

    def test_intermediate_text_is_silent(self):
        path = self.transcript([user("làm đi"), text("Đang đọc", stop="tool_use"), tool_use(), tool_result(),
                                text("Xong")])
        tg = FakeTelegram()
        ct.forward_turn(self.home, self.cfg, self.payload(path), tg=tg, sleep=lambda s: None)
        self.assertEqual([(p["text"].split("\n")[-1], p.get("disable_notification", False)) for p in tg.sent()],
                         [("làm đi", True), ("Đang đọc", True), ("Xong", False)])

    def test_reply_threads_first_claude_message_once(self):
        ct.touch_session(self.home, SID_A, reply_to=555)
        path = self.transcript([wake("[TELEGRAM] Chủ dự án nhắn"), text("Đang làm", stop="tool_use"), tool_use(),
                                text("Đã làm")])
        tg = FakeTelegram()
        ct.forward_turn(self.home, self.cfg, self.payload(path), tg=tg, sleep=lambda s: None)
        sent = tg.sent()
        self.assertEqual(len(sent), 2)  # lời Telegram của chủ không lặp lại
        self.assertEqual(sent[0]["reply_parameters"]["message_id"], 555)
        self.assertNotIn("reply_parameters", sent[1])

    def test_pc_turn_does_not_steal_telegram_thread(self):
        ct.touch_session(self.home, SID_A, reply_to=555)
        path = self.transcript([user("gõ trên máy"), text("Trả lời máy")])
        tg = FakeTelegram()
        ct.forward_turn(self.home, self.cfg, self.payload(path), tg=tg, sleep=lambda s: None)
        self.assertTrue(all("reply_parameters" not in p for p in tg.sent()))

    def test_revoked_token_stops_daemon_respawn(self):
        ct.write_json(self.home.state / "fatal.json",
                      {"code": 401, "config_mtime": self.home.config.stat().st_mtime})
        self.assertFalse(ct.ensure_daemon(self.home, wait=0))
        self.assertFalse((self.home.state / "daemon_spawn.json").exists())

    def test_scheduled_turns_are_not_forwarded(self):
        path = self.transcript([user("<scheduled-task name='x'>", kind=None), text("ok")])
        tg = FakeTelegram()
        self.assertEqual(ct.forward_turn(self.home, self.cfg, self.payload(path), tg=tg), "scheduled")
        self.assertEqual(tg.sent(), [])

    def test_session_title_shown_only_with_two_active_sessions(self):
        ct.touch_session(self.home, SID_A, title="Chào nha", last_stop=time.time())
        self.assertEqual(ct.session_tag(self.home, SID_A), "")
        ct.touch_session(self.home, SID_B, title="Khác", last_stop=time.time())
        self.assertEqual(ct.session_tag(self.home, SID_A), "Chào nha")


class DiscoveryTests(Base):
    def test_discovers_active_project_session_only(self):
        root = Path(self.tmp.name) / "projects"
        enc = re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(str(self.project)))
        mine, wt, other = root / enc, root / (enc + "--worktrees-wt1"), root / (enc + "-copy")
        for folder in (mine, wt, other):
            folder.mkdir(parents=True)
        rows = lambda cwd: "\n".join(json.dumps(r, ensure_ascii=False) for r in [
            {"type": "user", "cwd": cwd, "message": {"content": "x"}}, {"type": "custom-title", "customTitle": "Chào"}])
        (mine / f"{SID_A}.jsonl").write_text(rows(str(self.project)), encoding="utf-8")
        (wt / f"{SID_B}.jsonl").write_text(rows(str(self.project / ".worktrees" / "wt1")), encoding="utf-8")
        (other / "cccccccc-1111-2222-3333-444444444444.jsonl").write_text(rows(str(self.project) + "-copy"),
                                                                       encoding="utf-8")
        old = mine / "dddddddd-1111-2222-3333-444444444444.jsonl"
        old.write_text(rows(str(self.project)), encoding="utf-8")
        os.utime(old, (time.time() - 3600, time.time() - 3600))
        added = ct.discover_sessions(self.home, self.cfg, projects_root=root)
        self.assertEqual(sorted(added), sorted([SID_A, SID_B]))
        info = ct.read_json(self.home.sessions)["sessions"][SID_A]
        self.assertEqual((info["title"], info["transcript"]), ("Chào", str(mine / f"{SID_A}.jsonl")))
        self.assertEqual(ct.discover_sessions(self.home, self.cfg, projects_root=root), [])

    def test_active_transcript_counts_as_busy(self):
        path = self.transcript([user("x")])
        ct.update_json(self.home, self.home.sessions, lambda d: d.update(
            sessions={SID_A: {"title": "A", "transcript": path, "last_stop": time.time() - 999}}, target=SID_A))
        tg = FakeTelegram()
        router = ct.Router(self.home, self.cfg, tg)
        router.on_message({"message_id": 3, "chat": {"id": 42, "type": "private"}, "from": {"id": 7},
                           "text": "chào", "date": 0})
        self.assertEqual(tg.reactions(), ["👀"])
        self.assertIn("đang làm lượt trước", tg.sent()[-1]["text"])


class ReviewFixTests(Base):
    """Ca tái hiện cho các lỗi tìm được khi rà soát 13/10."""

    def test_same_final_text_in_later_turn_is_sent(self):
        first = {"keys": ["uuid-1", ct._text_key("Đã xong.")], "kind": "claude", "text": "Đã xong.", "end": True}
        hint = {"keys": [ct._text_key("Đã xong.")], "kind": "claude", "text": "Đã xong.", "end": True}
        self.assertEqual(len(ct.claim_entries(self.home, SID_A, [first])), 1)
        self.assertEqual(ct.claim_entries(self.home, SID_A, [hint]), [])  # cùng lượt: bản hook trùng bản transcript
        claims = ct.read_json(self.home.state / "claims.json")
        claims["_recent"][SID_A] = {k: v - ct.TEXT_KEY_TTL - 1 for k, v in claims["_recent"][SID_A].items()}
        ct.write_json(self.home.state / "claims.json", claims)
        later = {"keys": ["uuid-2", ct._text_key("Đã xong.")], "kind": "claude", "text": "Đã xong.", "end": True}
        self.assertEqual(len(ct.claim_entries(self.home, SID_A, [later])), 1)
        self.assertEqual(ct.claim_entries(self.home, SID_A, [first]), [])  # uuid nhớ lâu

    def test_old_sessions_pruned_from_claims(self):
        ct.claim_entries(self.home, SID_B, [{"keys": ["k1"], "kind": "user", "text": "x"}])
        claims = ct.read_json(self.home.state / "claims.json")
        claims["_seen"][SID_B] -= 8 * 86400
        ct.write_json(self.home.state / "claims.json", claims)
        ct.claim_entries(self.home, SID_A, [{"keys": ["k2"], "kind": "user", "text": "y"}])
        self.assertNotIn(SID_B, ct.read_json(self.home.state / "claims.json"))

    def test_wake_returns_2_even_if_followup_fails(self):
        ct.enqueue_inbound(self.home, SID_A, {"text": "làm đi", "message_id": 5})
        original = ct.touch_session
        ct.touch_session = lambda *a, **k: (_ for _ in ()).throw(TimeoutError("lock busy: state"))
        err = io.StringIO()
        try:
            with redirect_stderr(err):
                code = ct.listen(self.home, SID_A, seconds=5, tg=FakeTelegram(), cfg=self.cfg,
                                 parent=False, poll=False, tick=0.01)
        finally:
            ct.touch_session = original
        self.assertEqual(code, 2)
        self.assertIn("làm đi", err.getvalue())

    def test_hook_wrapper_exits_0_when_script_missing(self):
        import subprocess
        settings = ct.merge_hooks({}, sys.executable, str(Path(self.tmp.name) / "gone" / "claude_tele.py"), "h")
        args = settings["hooks"]["Stop"][0]["hooks"][0]["args"]
        self.assertEqual(args[0], "-c")
        proc = subprocess.run([sys.executable] + args, input=b"{}", capture_output=True, timeout=30)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        real = settings_real = ct.merge_hooks({}, sys.executable, str(Path(ct.__file__).resolve()), "h")
        args = real["hooks"]["SessionStart"][0]["hooks"][0]["args"]
        args[args.index("--home") + 1] = str(self.home.root)
        proc = subprocess.run([sys.executable] + args, input=b"{}", capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0)  # script thật chạy qua lớp bọc, payload rỗng -> thoát 0
        self.assertTrue(settings_real)

    def test_background_turn_does_not_steal_target(self):
        ct.update_json(self.home, self.home.sessions, lambda d: d.update(
            sessions={SID_A: {"title": "A"}}, target=SID_A))
        path = self.transcript([wake("[TRAODOI_WAKE] Run: join"), text("Không có tin mới")])
        ct.forward_turn(self.home, self.cfg, {"session_id": SID_B, "cwd": str(self.project),
                                              "transcript_path": path, "hook_event_name": "Stop"},
                        tg=FakeTelegram(), sleep=lambda s: None)
        self.assertEqual(ct.read_json(self.home.sessions)["target"], SID_A)

    def test_move_button_moves_messages_of_replied_session(self):
        ct.update_json(self.home, self.home.sessions, lambda d: d.update(
            sessions={SID_A: {"title": "A"}, SID_B: {"title": "B"}, "cccccccc-0000-0000-0000-000000000000": {}},
            target=SID_A))
        ct.enqueue_inbound(self.home, SID_B, {"text": "gửi B", "message_id": 77})
        ct.enqueue_inbound(self.home, SID_A, {"text": "của A", "message_id": 78})
        router = ct.Router(self.home, self.cfg, FakeTelegram())
        router.on_callback({"id": "q", "data": "mv:cccccccc-0000-0000-0000-000000000000", "from": {"id": 7},
                            "message": {"chat": {"id": 42}, "reply_to_message": {"message_id": 77}}})
        self.assertEqual(ct.pending_inbound(self.home, SID_B), [])
        self.assertEqual(len(ct.pending_inbound(self.home, SID_A)), 1)
        self.assertEqual(len(ct.pending_inbound(self.home, "cccccccc-0000-0000-0000-000000000000")), 1)

    def test_ensure_daemon_waits_for_launch_in_flight(self):
        import threading
        ct.write_json(self.home.state / "daemon_spawn.json", {"t": time.time()})
        holder = self.home.lock("poller")
        threading.Timer(0.5, holder.try_acquire).start()
        try:
            self.assertTrue(ct.ensure_daemon(self.home, wait=3))
        finally:
            time.sleep(0.1)
            holder.release()

    def test_outbox_names_unique(self):
        for _ in range(50):
            ct.enqueue_reply(self.home, SID_A, [{"kind": "text", "html": "x"}])
        self.assertEqual(len(list(self.home.outbox.glob("*.json"))), 50)

    def test_http_client_errors_become_tg_errors(self):
        import http.client
        import urllib.request
        original = urllib.request.urlopen
        urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(http.client.IncompleteRead(b"x"))
        try:
            with self.assertRaises(ct.TgError) as ctx:
                ct.Telegram("1:abc").call("getMe")
        finally:
            urllib.request.urlopen = original
        self.assertEqual(ctx.exception.code, 0)


class MirrorTests(Base):
    def test_live_mirror_streams_then_stop_sends_nothing_new(self):
        path = Path(self.transcript([user("cũ"), text("cũ")]))
        ct.touch_session(self.home, SID_A, transcript=str(path), last_stop=time.time())
        tg = FakeTelegram()
        mirror = ct.Mirror(self.home, self.cfg, tg)
        mirror.scan()  # lần đầu: chỉ ghi mốc, không gửi lịch sử cũ
        self.assertEqual(tg.sent(), [])
        q, a1, a2 = queued("chen giữa lượt"), text("Đang vá", stop="tool_use"), text("Xong hết")
        with path.open("a", encoding="utf-8") as f:
            for row in (user("vá đi"), a1, tool_use(), tool_result(), q):
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.write(json.dumps(a2, ensure_ascii=False)[:20])  # dòng đang ghi dở
        mirror.scan()
        self.assertEqual([p["text"].split("\n")[-1] for p in tg.sent()], ["vá đi", "Đang vá", "chen giữa lượt"])
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(a2, ensure_ascii=False)[20:] + "\n")
        mirror.scan()
        self.assertEqual(tg.sent()[-1]["text"], "🤖 <b>Claude</b>\nXong hết")
        self.assertNotIn("disable_notification", tg.sent()[-1])
        payload = {"session_id": SID_A, "cwd": str(self.project), "transcript_path": str(path),
                   "hook_event_name": "Stop", "last_assistant_message": "Xong hết"}
        self.assertEqual(ct.forward_turn(self.home, self.cfg, payload, tg=tg, sleep=lambda s: None), "duplicate")
        self.assertEqual(len(tg.sent()), 4)
        state = ct.read_json(self.home.state / "mirror.json")
        self.assertEqual(state[SID_A]["offset"], path.stat().st_size)

    def test_stop_before_mirror_then_mirror_skips(self):
        path = Path(self.transcript([user("x"), text("x")]))
        ct.touch_session(self.home, SID_A, transcript=str(path), last_stop=time.time())
        tg = FakeTelegram()
        mirror = ct.Mirror(self.home, self.cfg, tg)
        mirror.scan()
        with path.open("a", encoding="utf-8") as f:
            for row in (user("hỏi"), text("đáp")):
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        payload = {"session_id": SID_A, "cwd": str(self.project), "transcript_path": str(path),
                   "hook_event_name": "Stop"}
        ct.forward_turn(self.home, self.cfg, payload, tg=tg, sleep=lambda s: None)
        mirror.scan()
        self.assertEqual([p["text"].split("\n")[-1] for p in tg.sent()], ["hỏi", "đáp"])


class InboundTests(Base):
    def test_consume_is_once(self):
        ct.enqueue_inbound(self.home, SID_A, {"text": "a", "message_id": 1})
        ct.enqueue_inbound(self.home, SID_A, {"text": "b", "message_id": 2})
        self.assertEqual([i["text"] for i in ct.consume_inbound(self.home, SID_A)], ["a", "b"])
        self.assertEqual(ct.consume_inbound(self.home, SID_A), [])

    def test_wake_text(self):
        body = ct.wake_text([{"text": "sửa đi", "quote": "tin cũ", "files": [r"C:\f\a.jpg"], "date": 0},
                             {"text": "thêm", "date": 0}])
        self.assertTrue(body.startswith("[TELEGRAM]"))
        self.assertIn("(Đang trả lời tin: «tin cũ»)\nsửa đi", body)
        self.assertIn(r"[Tệp đính kèm: C:\f\a.jpg — dùng Read để xem]", body)
        self.assertEqual(body.count("--- Tin lúc"), 2)

    def test_listen_delivers_with_exit_2(self):
        ct.enqueue_inbound(self.home, SID_A, {"text": "làm tiếp", "message_id": 5})
        err = io.StringIO()
        tg = FakeTelegram()
        with redirect_stderr(err):
            code = ct.listen(self.home, SID_A, seconds=5, tg=tg, cfg=self.cfg, parent=False, poll=False, tick=0.01)
        self.assertEqual(code, 2)
        self.assertIn("làm tiếp", err.getvalue())
        self.assertEqual(tg.reactions(), ["✍"])
        info = ct.read_json(self.home.sessions)["sessions"][SID_A]
        self.assertEqual(info["reply_to"], 5)
        self.assertGreater(info["busy_since"], 0)

    def test_listen_superseded_or_parent_gone_exits_quietly(self):
        import threading
        result = {}

        def run():
            result["code"] = ct.listen(self.home, SID_A, seconds=5, parent=False, poll=False, tick=0.01)
        t = threading.Thread(target=run)
        t.start()
        time.sleep(0.2)
        self.assertTrue(ct.listener_alive(self.home, SID_A))
        ct.write_json(self.home.listeners / f"{SID_A}.owner.json", {"token": "newer"})
        t.join(3)
        self.assertEqual(result["code"], 0)
        ct.enqueue_inbound(self.home, SID_A, {"text": "x", "message_id": 1})
        dead_parent = (999999, 1)
        self.assertEqual(ct.listen(self.home, SID_A, seconds=2, parent=dead_parent, poll=False, tick=0.01), 0)
        self.assertEqual(len(ct.pending_inbound(self.home, SID_A)), 1)  # tin vẫn giữ cho phiên sống


class RouterTests(Base):
    def setUp(self):
        super().setUp()
        self.tg = FakeTelegram()
        self.router = ct.Router(self.home, self.cfg, self.tg)
        ct.update_json(self.home, self.home.sessions, lambda d: d.update(
            sessions={SID_A: {"title": "A", "last_stop": time.time()}, SID_B: {"title": "B", "last_stop": 1}},
            target=SID_A))

    def msg(self, text, mid=10, chat=42, user_id=7, **extra):
        return {"message_id": mid, "chat": {"id": chat, "type": "private"}, "from": {"id": user_id},
                "text": text, "date": 0, **extra}

    def test_stranger_ignored(self):
        self.router.on_message(self.msg("hack", chat=1, user_id=1))
        self.router.on_message(self.msg("hack", user_id=8))
        self.assertEqual(ct.pending_inbound(self.home, SID_A), [])
        self.assertEqual(self.tg.calls, [])

    def test_plain_message_goes_to_target_and_reply_goes_to_mapped_session(self):
        ct.remember_messages(self.home, SID_B, [77])
        self.router.on_message(self.msg("cho A"))
        self.router.on_message(self.msg("cho B", mid=11, reply_to_message={"message_id": 77, "text": "tin B"}))
        self.assertEqual(len(ct.pending_inbound(self.home, SID_A)), 1)
        item = ct.read_json(ct.pending_inbound(self.home, SID_B)[0])
        self.assertEqual((item["text"], item["quote"]), ("cho B", "tin B"))

    def test_ack_variants(self):
        self.router.on_message(self.msg("ngủ?"))
        self.assertEqual(self.tg.reactions(), ["😴"])
        self.assertIn("chưa nghe", self.tg.sent()[-1]["text"])
        ct.touch_session(self.home, SID_A, busy_since=time.time() + 5)
        self.router.on_message(self.msg("bận?", mid=12))
        self.router.on_message(self.msg("bận nữa?", mid=13))
        self.assertEqual(self.tg.reactions()[-2:], ["👀", "👀"])
        self.assertEqual(sum("đang làm lượt trước" in p["text"] for p in self.tg.sent()), 1)

    def test_commands(self):
        ct.enqueue_inbound(self.home, SID_A, {"text": "x", "message_id": 1})
        self.router.on_message(self.msg("/huy"))
        self.assertEqual(ct.pending_inbound(self.home, SID_A), [])
        self.router.on_message(self.msg("/phien@claudegpt_claude_bot"))
        sent = self.tg.sent()[-1]
        self.assertIn("✅ A", sent["text"])
        self.assertEqual(sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"], f"use:{SID_B}")
        self.router.on_callback({"id": "q", "data": f"use:{SID_B}", "from": {"id": 7},
                                 "message": {"chat": {"id": 42}}})
        self.assertEqual(ct.read_json(self.home.sessions)["target"], SID_B)
        self.router.on_callback({"id": "q", "data": f"use:{SID_A}", "from": {"id": 8},
                                 "message": {"chat": {"id": 42}}})
        self.assertEqual(ct.read_json(self.home.sessions)["target"], SID_B)

    def test_move_pending_to_live_session(self):
        ct.enqueue_inbound(self.home, SID_A, {"text": "x", "message_id": 1})
        self.router.on_callback({"id": "q", "data": f"mv:{SID_B}", "from": {"id": 7},
                                 "message": {"chat": {"id": 42}}})
        self.assertEqual(ct.pending_inbound(self.home, SID_A), [])
        self.assertEqual(len(ct.pending_inbound(self.home, SID_B)), 1)

    def test_poll_once_advances_offset(self):
        self.tg.updates = [{"update_id": 5, "message": self.msg("chào")}]
        self.assertEqual(self.router.poll_once(timeout=0), 1)
        self.assertEqual(ct.read_json(self.home.offset)["offset"], 6)


class HookAndInstallTests(Base):
    def test_hook_ignores_other_projects_and_subagents(self):
        for payload in ({"cwd": r"C:\other", "session_id": SID_A, "hook_event_name": "SessionStart"},
                        {"cwd": str(self.project), "session_id": SID_A, "hook_event_name": "SessionStart",
                         "agent_id": "x"}):
            sys.stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()))
            out = io.StringIO()
            try:
                from contextlib import redirect_stdout
                with redirect_stdout(out):
                    self.assertEqual(ct.cmd_hook(type("A", (), {"home": str(self.home.root), "listen": False})()), 0)
            finally:
                sys.stdin = sys.__stdin__
            self.assertEqual(out.getvalue(), "")
        self.assertFalse(self.home.sessions.exists())

    def test_worktree_inside_project_matches(self):
        self.assertTrue(ct.in_projects(self.cfg, str(self.project / ".worktrees" / "wt1")))
        self.assertFalse(ct.in_projects(self.cfg, str(self.project) + "-copy"))

    def test_merge_hooks_idempotent_and_keeps_others(self):
        traodoi = {"type": "command", "command": "TraoDoi.exe", "args": ["hook"], "asyncRewake": True}
        settings = {"hooks": {"Stop": [{"hooks": [traodoi]}]}, "theme": "dark"}
        for _ in range(2):
            settings = ct.merge_hooks(settings, "python.exe", r"C:\x\claude_tele.py", r"C:\h")
        self.assertEqual(settings["hooks"]["Stop"][0]["hooks"], [traodoi])
        self.assertEqual(len(settings["hooks"]["Stop"]), 2)
        self.assertEqual(len(settings["hooks"]["SessionStart"]), 1)
        listen = settings["hooks"]["Stop"][1]["hooks"][0]
        self.assertTrue(listen["asyncRewake"])
        self.assertEqual(listen["args"][-2:], ["hook", "--listen"])
        cleaned = ct.remove_hooks(settings)
        self.assertEqual(cleaned["hooks"], {"Stop": [{"hooks": [traodoi]}]})
        self.assertEqual(cleaned["theme"], "dark")

    def test_session_start_has_no_listener(self):
        # Claude Code giữ tin đầu tiên tới khi hook SessionStart xong, kể cả asyncRewake:
        # bộ nghe 72 giờ ở SessionStart làm phiên mới treo (sự cố 2026-10-28).
        settings = ct.merge_hooks({}, "python.exe", r"C:\x\claude_tele.py", r"C:\h")
        start = [h for group in settings["hooks"]["SessionStart"] for h in group["hooks"]]
        self.assertEqual([h["args"][-1] for h in start], ["hook"])
        self.assertFalse(any(h.get("asyncRewake") or h.get("async") for h in start))

    def test_stale_session_start_listen_hook_returns_at_once(self):
        # Máy còn settings cũ (SessionStart --listen) vẫn không được treo phiên.
        from unittest import mock
        payload = {"cwd": str(self.project), "session_id": SID_A, "hook_event_name": "SessionStart"}
        sys.stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()))
        try:
            with mock.patch.object(ct, "listen", side_effect=AssertionError("SessionStart không được nghe")):
                self.assertEqual(ct.cmd_hook(type("A", (), {"home": str(self.home.root), "listen": True})()), 0)
        finally:
            sys.stdin = sys.__stdin__

    @unittest.skipUnless(os.name == "nt", "DPAPI chỉ có trên Windows")
    def test_dpapi_roundtrip(self):
        token = "123456:ABCdef_ghijklmnopqrstuvwxyz0123456789"
        protected = ct.protect_token(token)
        self.assertNotIn("ABCdef", protected)
        self.assertEqual(ct.config_token({"token_dpapi": protected}), token)

    def test_token_redacted(self):
        tg = ct.Telegram("123:SECRET")
        self.assertEqual(tg._redact("url /bot123:SECRET/getMe"), "url /bot<token>/getMe")


if __name__ == "__main__":
    unittest.main()
