"""Exercise the compiled protocol with isolated homes; never install or use live data.

Usage: python accept_discussion_exe.py <absolute path to TraoDoi.exe>
"""
import base64
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from traodoi_bridge import RuntimePaths, bind_session, touch_app


CONSENSUS = """Giải thích trước khối, ký tự $ ` & vẫn là nội dung.
CHỐT: Giữ snapshot.
BẰNG CHỨNG: Kiểm EXE thật.
ĐÃ LOẠI: Tự nâng mốc.
CHƯA CHẮC: Chưa kiểm bản đã cài.
CHỦ DỰ ÁN CẦN LÀM: Review.
"""


def metadata(output, name):
    return next(line.split("=", 1)[1] for line in output.splitlines()
                if line.startswith(name + "="))


def main():
    exe = Path(sys.argv[1]).resolve(strict=True)
    subprocess.run([str(exe), "--exe-verify-runtime", str(exe.parent)], check=True)
    with tempfile.TemporaryDirectory(prefix="traodoi-discussion-accept-") as temporary:
        home = Path(temporary) / "Nhà $x & O'Brien"
        (home / "threads").mkdir(parents=True)
        path = home / "threads" / "acceptance.jsonl"
        project = os.path.normcase(str(home.resolve()))
        initial = [
            {"kind": "meta", "id": "acceptance", "title": "Isolated acceptance",
             "project": project, "debate_allowed": False, "max_rounds": 3,
             "decider": "user", "opener": "user"},
            {"kind": "message", "from": "user", "reply_protocol": 2, "owner_intent": "discussion",
             "text": "[THẢO LUẬN] Kiểm runtime", "at": datetime.now().astimezone().isoformat()},
        ]
        path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in initial),
                        encoding="utf-8")
        paths = RuntimePaths(home)
        touch_app(paths, home, "acceptance", pid=os.getpid())
        bind_session(paths, "codex", home, "codex-1")
        bind_session(paths, "claude", home, "claude-1")
        env = {**os.environ, "TRAODOI_HOME": str(home), "PYTHONIOENCODING": "utf-8"}

        def run(*args, success=True):
            result = subprocess.run([str(exe), "--home", str(home), *args], env=env,
                                    capture_output=True, text=True, encoding="utf-8", timeout=20)
            assert (result.returncode == 0) == success, result.stdout + result.stderr
            # The compiled reader deliberately delivers protocol output on stderr.
            return result.stdout + result.stderr

        def generated(command, success=True):
            encoded = base64.b64encode(command.encode("utf-16le")).decode("ascii")
            result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                                     "-EncodedCommand", encoded], env=env,
                                    capture_output=True, text=True, encoding="utf-8", timeout=20)
            assert (result.returncode == 0) == success, result.stdout + result.stderr
            return result.stdout + result.stderr

        def read():
            return run(
                "next", "--for", "codex", "--project", str(home), "--session", "codex-1",
                "--timeout", "1", "--quiet",
            )

        def events():
            return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

        first = read()
        body = 'Tiếng Việt\nC$: $(throw "INJECTED") ` & | ; "\'\nDòng cuối'
        reply_file = Path(metadata(first, "TRAODOI_REPLY_FILE"))
        reply_file.write_text(body, encoding="utf-8-sig")
        normal = metadata(first, "TRAODOI_POST_COMMAND")
        inner = base64.b64decode(normal.rsplit(" ", 1)[1]).decode("utf-16le")
        assert str(exe) in inner and "--text" not in inner
        posted = generated(normal)
        assert "TRAODOI_POST_SAVED" in posted
        assert events()[-1]["text"] == body
        assert json.loads(metadata(posted, "TRAODOI_POST_STATE"))["saved_through"] == 1
        before = path.read_bytes()
        generated(normal, success=False)
        assert path.read_bytes() == before

        # A fresh external message must remain actionable after an older agreement.
        run("post", "acceptance", "--from", "user", "--discussion", "--text", "[THẢO LUẬN] Tiếp tục")
        snapshot = read()
        assert "TRAODOI_CONSENSUS_COMMAND=" not in snapshot
        run("post", "acceptance", "--from", "claude", "--session", "claude-1", "--reply-through", "3",
            "--text", "Phản ví dụ mới đến sau snapshot")
        Path(metadata(snapshot, "TRAODOI_REPLY_FILE")).write_text(CONSENSUS, encoding="utf-8")
        before_stale = path.read_bytes()
        run("post", "acceptance", "--from", "codex", "--session", "codex-1", "--reply-through", "3", "--agree", "--text", CONSENSUS, success=False)
        assert path.read_bytes() == before_stale
        agreed = generated(metadata(snapshot, "TRAODOI_POST_COMMAND"))
        state = json.loads(metadata(agreed, "TRAODOI_POST_STATE"))
        assert state["discussion_active"] and state["debate_reply_allowed"]
        final = read()
        final_file = Path(metadata(final, "TRAODOI_REPLY_FILE"))
        final_file.write_text("CHỐT: thiếu bốn mục", encoding="utf-8")
        before = path.read_bytes()
        generated(metadata(final, "TRAODOI_CONSENSUS_COMMAND"), success=False)
        assert path.read_bytes() == before
        final_file.write_text(CONSENSUS, encoding="utf-8")
        agreed = generated(metadata(final, "TRAODOI_CONSENSUS_COMMAND"))
        state = json.loads(metadata(agreed, "TRAODOI_POST_STATE"))
        assert state["discussion_active"] and state["status"] == "open"

        run("decide", "acceptance", "--by", "user", "--assignee", "codex",
            "--text", "Quyết định chỉ trong dữ liệu nghiệm thu")
        decision = read()
        assert "TRAODOI_DECISION=acceptance:" in decision
        report_command = metadata(decision, "TRAODOI_REPORT_COMMAND")
        report_file = Path(metadata(decision, "TRAODOI_REPORT_FILE"))
        report_file.write_text("Đã kiểm $ ` &", encoding="utf-8")
        assert "TRAODOI_REPORT_SAVED" in generated(report_command)
        assert "TRAODOI_DECISION=" not in read()

        # Start another isolated thread and race actual compiled processes.
        race = home / "threads" / "race.jsonl"
        race.write_text(path.read_text(encoding="utf-8").splitlines()[0] + "\n" +
                        json.dumps(initial[1], ensure_ascii=False) + "\n", encoding="utf-8")
        command = [str(exe), "--home", str(home), "post", "race", "--from", "codex",
                   "--session", "codex-1", "--reply-through", "1", "--file", str(reply_file)]
        children = [subprocess.Popen(command, env=env, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE) for _ in range(6)]
        for child in children:
            child.communicate(timeout=20)
        assert sum(child.returncode == 0 for child in children) == 1
        records = [json.loads(line) for line in race.read_text(encoding="utf-8").splitlines()]
        assert sum(e.get("from") == "codex" for e in records) == 1
        print("EXE acceptance PASS: file/shell round trip, replay rejection, stale peer debate,")
        print("structured consensus, report authority, and six-process serialization.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
