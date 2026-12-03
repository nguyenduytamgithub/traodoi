"""Blind Commit-Reveal & Evidence-First Audit engine for TraoDoi v4.2.

Pure state machine (`blind_state`) plus sealed on-disk storage, SHA-256
tamper verification, atomic batch reveal, crash recovery, disagreement
matrix synthesis, and PreToolUse hard-isolation guards.

Zero third-party dependencies (Python stdlib only). Preserves full Option A
backwards compatibility with 4.1.1 threads that contain no blind events.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import time
from urllib.parse import unquote, urlparse

from traodoi_agents import (
    AGENT_DISPLAY,
    AI_AGENTS,
    CONVERSATION_KINDS,
    DECISION_KINDS,
    LEGACY_AI_AGENTS,
    MESSAGE_KINDS,
    PRESENCE_KINDS,
    REPORT_KINDS,
    decision_roles,
    derive_reviewers,
    work_participants,
)
from traodoi_bridge import canonical_project, read_mapping, write_mapping_atomic
from traodoi_review import ITERATIVE_POLICIES

BLIND_MODES = ("off", "peer_blind", "strict_blind")
DISCUSSION_BLIND_MODES = ("off", "peer_blind")
REVIEW_BLIND_MODES = ("off", "peer_blind", "strict_blind")
BLIND_LABELS = {
    "off": "Tắt",
    "peer_blind": "Ẩn nhau",
    "strict_blind": "Mù toàn phần",
}
BLIND_EVENT_KINDS = ("blind_commit_v1", "blind_reveal_v1")
DEFAULT_AUTO_FRESH_CYCLE = 2
DEFAULT_SESSION_TTL_SECONDS = 7200

_SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
_SEALED_FILENAME_RE = re.compile(r"^[0-9a-f]{32}\.json\Z")
_DRAFT_DIR_NAME_RE = re.compile(r"^[0-9a-f]{32}\Z")
_DRAFT_REGISTRY_NAME_RE = re.compile(r"^\.round-([0-9a-f]{16})\.json\Z")
_BLIND_ID_RE = re.compile(r"^[0-9a-f]{16}\Z")
_VERDICT_LABELS = {
    "pass": "ĐẠT",
    "changes_requested": "CẦN SỬA",
    "needs_user": "CẦN CHỦ",
}
_TRIGGER_LABELS = {
    "all_committed": "đủ tất cả thành viên",
    "owner_early_reveal": "chủ mở niêm phong sớm",
    "member_absent": "thành viên tạm vắng",
}
_PROTECTED_SUBDIRS = (
    "threads",
    "sealed_submissions",
    "sealed_index",
    "sealed_drafts",
    "audit_replies",
    "antigravity_drafts",
    "attachments",
)
_SHELL_TOOL_NAMES = frozenset({
    "bash",
    "run_command",
    "shell_exec",
    "send_command_input",
    "powershell",
    "shell",
    "terminal",
    "exec_command",
    "command",
    "cmd",
})
_READ_TOOL_NAMES = frozenset({
    "read",
    "read_file",
    "view_file",
    "view_file_outline",
    "view_code_item",
    "view_content_chunk",
    "read_url_content",
    "read_notebook",
    "read_resource",
    "open_browser_url",
    "read_browser_page",
    "grep",
    "grep_search",
    "glob",
    "find",
    "find_by_name",
    "find_all_references",
    "list_dir",
    "list_directory",
    "code_search",
    "read_terminal",
    "start_search",
    "ls",
    "cat",
    "head",
    "tail",
})
_SEARCH_TOOL_TOKENS = ("grep", "glob", "search", "find", "list", "ls")
_SAFE_HOME_DIAGNOSTIC_FILES = ("hook-diagnostics.jsonl",)
_RECURSIVE_SHELL_RE = re.compile(
    r"(?:"
    r"(?:^|\s)-[a-zA-Z]*[rR][a-zA-Z]*(?:\s|$)"
    r"|--recursive\b"
    r"|-recurse\b"
    r"|\bget-childitem\b"
    r"|\bgci\b"
    r"|\bselect-string\b"
    r"|\bfindstr\b[^\r\n]*[/\-]s\b"
    r"|\bdir\b[^\r\n]*\/s\b"
    r"|\bgrep\b[^\r\n]*(?:\s-[a-zA-Z]*[rR]|--recursive)"
    r"|\brg\b|\bripgrep\b|\bfd\b|\bag\b|\bfind\b"
    r"|\bos\.walk\b|\brglob\b"
    r")",
    re.IGNORECASE,
)
_SAFE_TRAODOI_SUBCOMMANDS = frozenset({
    "join",
    "post",
    "report",
    "ack",
    "audit-read",
    "audit-discussion",
    "audit-review-confirm",
    "compose",
})
_BLOCKED_TRAODOI_SUBCOMMANDS = frozenset({
    "show",
    "blind-reveal-early",
    "member-presence",
    "review-extend",
    "close",
    "reopen",
    "decide",
    "allow",
    "new",
    "watch",
    "next",
    "list",
})
_AGENT_IDENTITY_FLAGS = frozenset({"--as", "--from", "--agent"})
_SHELL_CHAIN_RE = re.compile(r"(?:&&|\|\||[;|`]|\$\(|[\r\n])")
_PYTHON_BIN_RE = re.compile(
    r"^(?:pythonw?|python3(?:\.\d+)?|pyw?)(?:\.(?:exe|com|bat|cmd))?\Z",
    re.IGNORECASE,
)
_TRAODOI_BIN_NAMES = frozenset({"traodoi", "traodoi.exe", "traodoi.py"})
_READONLY_REPO_TOOLS = frozenset({
    "git", "git.exe",
    "grep", "grep.exe", "egrep", "fgrep", "rg", "rg.exe",
    "sed", "sed.exe",
    "cat", "head", "tail", "wc", "diff", "nl", "uniq", "cut", "tr", "stat", "file",
    "ls", "dir", "findstr", "findstr.exe", "select-string", "get-content", "gc",
})
_READONLY_GIT_SUBCOMMANDS = frozenset({
    "log",
    "show",
    "diff",
    "status",
    "rev-parse",
    "ls-files",
    "cat-file",
    "blame",
    "grep",
    "branch",
    "tag",
    "shortlog",
    "describe",
    "ls-tree",
    "merge-base",
    "rev-list",
})
_GIT_ALLOWED_GLOBAL_FLAGS = frozenset({
    "-C",
    "--no-pager",
    "--no-optional-locks",
})
_GIT_ALLOWED_SHORT_FLAGS = frozenset({
    "-n", "-e", "-i", "-w", "-l", "-H", "-h", "-I", "-F", "-E", "-G", "-P",
    "-v", "-q", "-s", "-u", "-p", "-a", "-r", "-t", "-z", "-S", "-M", "-L",
    "-A", "-B", "-C", "-U", "-W", "-b",
})
_GIT_VALUE_SHORT_FLAGS = frozenset({"-e", "-A", "-B", "-C", "-U", "-S", "-G", "-L"})
_GIT_SAFE_SHORT_BUNDLE_RE = re.compile(r"^-[nlihwIFEGvqsuabrtz]+\Z")
_GIT_SAFE_COUNT_FLAG_RE = re.compile(r"^-(?:[nUABC]?\d+)\Z")
_GIT_ALLOWED_LONG_FLAGS = frozenset({
    "--oneline", "--stat", "--numstat", "--shortstat", "--name-only", "--name-status",
    "--short", "--porcelain", "--cached", "--staged", "--no-patch", "--no-color", "--color",
    "--no-ext-diff", "--no-textconv", "--line-number", "--ignore-case", "--fixed-strings",
    "--extended-regexp", "--basic-regexp", "--perl-regexp", "--word-regexp", "--invert-match",
    "--count", "--files-with-matches", "--files-without-match", "--full-name", "--no-index",
    "--untracked", "--all", "--graph", "--decorate", "--abbrev-commit", "--no-merges",
    "--first-parent", "--reverse", "--follow", "--patch", "--unified", "--context",
    "--before-context", "--after-context", "--max-count", "--format", "--pretty", "--since",
    "--until", "--author", "--grep", "--abbrev-ref", "--show-toplevel", "--git-common-dir",
    "--verify", "--quiet", "--verbose", "--raw", "--summary", "--check", "--word-diff",
    "--ignore-all-space", "--ignore-space-change", "--no-prefix", "--src-prefix", "--dst-prefix",
})
_SED_ALLOWED_FLAGS = frozenset({
    "-n", "-E", "-r", "-s", "-u", "-z", "-e", "--quiet", "--silent", "--expression",
})
_GREP_ALLOWED_SHORT_FLAGS = frozenset({
    "-e", "-A", "-B", "-C", "-m", "-g", "-t", "-T", "-d", "-U",
})
_GREP_VALUE_SHORT_FLAGS = frozenset({"-e", "-A", "-B", "-C", "-m", "-g", "-t", "-T", "-d"})
_GREP_SAFE_SHORT_BUNDLE_RE = re.compile(r"^-[nivclLHhowxFEGPqsabIrRSu]+\Z")
_GREP_SAFE_COUNT_FLAG_RE = re.compile(r"^-[ABCm]\d+\Z")
_GREP_ALLOWED_LONG_FLAGS = frozenset({
    "--line-number", "--ignore-case", "--invert-match", "--count", "--files-with-matches",
    "--files-without-match", "--with-filename", "--no-filename", "--only-matching",
    "--word-regexp", "--line-regexp", "--fixed-strings", "--extended-regexp", "--basic-regexp",
    "--perl-regexp", "--quiet", "--silent", "--no-messages", "--text", "--byte-offset",
    "--color", "--colour", "--no-heading", "--heading", "--column", "--smart-case",
    "--case-sensitive", "--hidden", "--no-ignore", "--glob", "--type", "--type-not",
    "--max-count", "--max-depth", "--context", "--before-context", "--after-context",
    "--regexp", "--multiline", "--vimgrep", "--json", "--stats",
})
_SHELL_OR_INTERPRETER_STEMS = frozenset({
    "sh", "bash", "zsh", "dash", "ash", "ksh", "csh", "tcsh", "fish",
    "cmd", "powershell", "pwsh",
    "python", "pythonw", "python3", "py", "pyw",
    "env", "perl", "ruby", "node", "awk", "gawk", "nawk", "mawk",
    "xargs", "timeout", "nohup", "nice", "start-process", "eval", "exec",
    "cscript", "wscript", "mshta", "rundll32", "busybox",
})
_EXEC_EXT_RE = re.compile(r"\.(?:exe|com|bat|cmd)\Z", re.IGNORECASE)
_SED_SAFE_PRINT_EXPR_RE = re.compile(
    r"^\s*(?:\d+(?:,\d+|,\$)?|\$|/(?:\\.|[^/\r\n])+/)\s*[pqd=]"
    r"(?:\s*;\s*(?:\d+(?:,\d+|,\$)?|\$|/(?:\\.|[^/\r\n])+/)\s*[pqd=])*\s*\Z"
)
_TRAODOI_CLI_MENTION_RE = re.compile(
    r"(?:^|[\s\"'/,\\()@:=;&|])(?:traodoi(?:\.py|\.exe)?)(?:$|[\s\"'/,\\()@:=;&|])"
    r"|(?:-m\s+[\"']?traodoi\b)",
    re.IGNORECASE,
)
_ISSUE_CLEAN_MARKERS = (
    "không có",
    "khong co",
    "không còn",
    "khong con",
    "không vướng",
    "khong vuong",
    "none",
    "n/a",
    "không.",
    "khong.",
    "0 lỗi",
    "0 loi",
)


class BlindError(ValueError):
    """Base error for blind commit-reveal operations."""


class BlindIntegrityError(BlindError):
    """Raised when a sealed submission is missing, malformed, or tampered."""


class BlindDuplicateCommitError(BlindError):
    """Raised when an agent attempts to commit twice in the same blind round."""


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def normalize_blind_mode(value, *, scope: str = "review") -> str:
    """Validate and normalize ``blind_mode`` for ``discussion`` or ``review``."""
    if value is None or value == "":
        return "off"
    if not isinstance(value, str):
        raise BlindError("Chế độ rà mù không hợp lệ.")
    mode = value.strip()
    allowed = DISCUSSION_BLIND_MODES if scope == "discussion" else REVIEW_BLIND_MODES
    if mode not in allowed:
        if scope == "discussion" and mode == "strict_blind":
            raise BlindError("Thảo luận chỉ hỗ trợ rà mù 'off' hoặc 'peer_blind' (Ẩn nhau).")
        raise BlindError(f"Chế độ rà mù không hợp lệ: {value!r}")
    return mode


def normalize_auto_fresh_cycle(value) -> int:
    """Validate ``blind_auto_fresh_cycle`` (default 2)."""
    if value is None:
        return DEFAULT_AUTO_FRESH_CYCLE
    if type(value) is not int or value < 1:
        raise BlindError("blind_auto_fresh_cycle phải là số nguyên >= 1.")
    return value


def make_blind_id(
    scope: str,
    owner_index: int,
    owner_action_id: str = "",
    *,
    cycle: int = 1,
    round_num: int = 1,
    at: str = "",
    attempt_id: str | None = None,
) -> str:
    """Deterministic 16-hex identifier for one blind round."""
    payload = {
        "scope": scope,
        "owner_index": owner_index,
        "owner_action_id": owner_action_id or "",
        "cycle": cycle,
        "round": round_num,
        "at": "" if owner_action_id else (at or ""),
    }
    if attempt_id:
        payload["attempt_id"] = str(attempt_id)
    seed = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def canonical_payload_bytes(event_payload: dict) -> bytes:
    """Canonical UTF-8 JSON bytes hashed for commit-reveal tamper checks."""
    if not isinstance(event_payload, dict):
        raise BlindError("Payload bài nộp kín phải là dict.")
    return json.dumps(
        event_payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def compute_payload_sha256(event_payload: dict) -> str:
    """Return 64-hex SHA-256 of ``event_payload``."""
    return hashlib.sha256(canonical_payload_bytes(event_payload)).hexdigest()


def _chmod_private(path: Path, *, is_dir: bool = False) -> None:
    if os.name == "nt":
        return
    try:
        os.chmod(path, 0o700 if is_dir else 0o600)
    except OSError:
        pass


def _write_json_private_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _chmod_private(path.parent, is_dir=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    raw = (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        mode = 0o600 if os.name != "nt" else 0o666
        fd = os.open(str(tmp), flags, mode)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        _chmod_private(tmp, is_dir=False)
        os.replace(tmp, path)
        _chmod_private(path, is_dir=False)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _refresh_round_lists(item: dict) -> None:
    expected = tuple(item["expected_agents"])
    commits = item["commits"]
    item["committed_agents"] = [a for a in expected if a in commits]
    item["waiting_agents"] = [a for a in expected if a not in commits]
    if item["phase"] == "collecting" and expected and all(a in commits for a in expected):
        item["ready_to_reveal"] = True
        if not item.get("reveal_trigger"):
            item["reveal_trigger"] = "all_committed"
    else:
        item["ready_to_reveal"] = False
        if item["phase"] != "collecting":
            item["reveal_trigger"] = None


def blind_state(events) -> dict:
    """Pure event-sourced state machine for blind commit-reveal rounds.

    Performs zero I/O. Returns::

        {
            "discussion": <latest discussion blind round or None>,
            "review": <latest review blind round or None>,
            "active": <currently collecting round (review or discussion) or None>,
            "history": [<all blind rounds in chronological order>],
        }
    """
    events = list(events or ())
    base_group = work_participants(events, fallback=LEGACY_AI_AGENTS)
    absent: set[str] = set()
    status = "open"
    conv_index = 0

    disc_round = None
    review_round = None
    review_tracker = None
    owner_blind_meta: dict[int, dict] = {}
    history: list[dict] = []
    by_id: dict[str, dict] = {}

    def _register_round(item: dict) -> dict:
        history.append(item)
        by_id[item["blind_id"]] = item
        return item

    def _start_review_collecting(tracker: dict, trigger_at: str) -> dict:
        nonlocal review_round
        active_group = tuple(a for a in base_group if a not in absent)
        eff_reviewers = tracker["full_reviewers"]
        absent_revs: tuple[str, ...] = ()
        if len(base_group) == 3 and absent and all(a in active_group for a in tracker["assignees"]):
            derived = derive_reviewers(tracker["assignees"], active_group)
            if derived:
                eff_reviewers = derived
                absent_revs = tuple(r for r in tracker["full_reviewers"] if r not in derived)
        cycle = tracker["cycle"]
        bid = make_blind_id(
            "review",
            tracker["decision_index"],
            tracker["owner_action_id"],
            cycle=cycle,
            round_num=1,
            at=tracker["at"],
        )
        auto_fresh = tracker["blind_auto_fresh_cycle"]
        item = {
            "blind_id": bid,
            "scope": "review",
            "blind_mode": tracker["blind_mode"],
            "blind_auto_fresh_cycle": auto_fresh,
            "fresh_context_recommended": bool(cycle >= auto_fresh),
            "origin": {
                "kind": "review",
                "owner_index": tracker["decision_index"],
                "owner_action_id": tracker["owner_action_id"],
            },
            "decision_index": tracker["decision_index"],
            "cycle": cycle,
            "round": 1,
            "phase": "collecting" if status == "open" else "cancelled",
            "expected_agents": list(eff_reviewers),
            "absent_agents": list(absent_revs),
            "commits": {},
            "committed_agents": [],
            "waiting_agents": list(eff_reviewers),
            "ready_to_reveal": False,
            "reveal_trigger": None,
            "trigger": None,
            "revealed_agents": [],
            "commit_digests": {},
            "disagreement_matrix": None,
            "started_at": trigger_at,
            "revealed_at": None,
        }
        review_round = _register_round(item)
        return review_round

    for ev in events:
        if not isinstance(ev, dict):
            continue
        kind = ev.get("kind")
        if kind in CONVERSATION_KINDS:
            conv_index += 1

        if kind == "meta_update" and "status" in ev:
            status = ev["status"]
            if status == "closed":
                if disc_round and disc_round["phase"] == "collecting":
                    disc_round["phase"] = "cancelled"
                    _refresh_round_lists(disc_round)
                if review_round and review_round["phase"] == "collecting":
                    review_round["phase"] = "cancelled"
                    _refresh_round_lists(review_round)
                if review_tracker is not None:
                    review_tracker["phase"] = "cancelled"
            continue

        if kind in PRESENCE_KINDS and ev.get("from") == "user" and len(base_group) == 3:
            agent = ev.get("agent")
            active = ev.get("active")
            if agent in base_group and type(active) is bool:
                changed = False
                if not active:
                    if agent not in absent and len(base_group) - len(absent | {agent}) >= 2:
                        absent.add(agent)
                        changed = True
                else:
                    if agent in absent:
                        absent.discard(agent)
                        changed = True
                if changed and not active:
                    for active_round in (disc_round, review_round):
                        if (
                            active_round is not None
                            and active_round["phase"] == "collecting"
                            and agent in active_round["expected_agents"]
                            and agent not in active_round["commits"]
                        ):
                            remaining = [a for a in active_round["expected_agents"] if a != agent]
                            if remaining:
                                active_round["expected_agents"] = remaining
                                if agent not in active_round["absent_agents"]:
                                    active_round["absent_agents"].append(agent)
                                _refresh_round_lists(active_round)
                                if active_round["ready_to_reveal"]:
                                    active_round["reveal_trigger"] = "member_absent"
                    if (
                        review_tracker is not None
                        and review_tracker["phase"] == "review"
                        and agent in review_tracker["reviewers"]
                        and agent not in review_tracker["reviews"]
                        and not (
                            review_round is not None
                            and review_round.get("cycle") == review_tracker.get("cycle")
                            and agent in review_round.get("commits", {})
                        )
                    ):
                        remaining = tuple(r for r in review_tracker["reviewers"] if r != agent)
                        if remaining:
                            review_tracker["reviewers"] = remaining
            continue

        if kind in MESSAGE_KINDS and ev.get("from") == "user":
            if disc_round and disc_round["phase"] == "collecting":
                disc_round["phase"] = "cancelled"
                _refresh_round_lists(disc_round)
            mode = ev.get("blind_mode")
            is_n_round = "audit_level" in ev and not (type(ev.get("audit_level")) is int and ev.get("audit_level") == 1)
            if ev.get("owner_intent") == "discussion" and mode == "peer_blind":
                owner_action_id = ev.get("owner_action_id") or ""
                owner_blind_meta[conv_index] = {
                    "scope": "discussion",
                    "blind_mode": "peer_blind",
                    "blind_auto_fresh_cycle": DEFAULT_AUTO_FRESH_CYCLE,
                    "owner_action_id": owner_action_id,
                    "at": ev.get("at") or "",
                    "audit_level": ev.get("audit_level", 1),
                }
                if is_n_round:
                    continue
                active_group = tuple(a for a in base_group if a not in absent)
                bid = make_blind_id(
                    "discussion",
                    conv_index,
                    owner_action_id,
                    cycle=1,
                    round_num=1,
                    at=ev.get("at") or "",
                )
                item = {
                    "blind_id": bid,
                    "scope": "discussion",
                    "blind_mode": "peer_blind",
                    "blind_auto_fresh_cycle": DEFAULT_AUTO_FRESH_CYCLE,
                    "fresh_context_recommended": False,
                    "origin": {
                        "kind": "discussion",
                        "owner_index": conv_index,
                        "owner_action_id": owner_action_id,
                    },
                    "decision_index": None,
                    "cycle": 1,
                    "round": 1,
                    "phase": "collecting" if status == "open" else "cancelled",
                    "expected_agents": list(active_group),
                    "absent_agents": sorted(absent),
                    "commits": {},
                    "committed_agents": [],
                    "waiting_agents": list(active_group),
                    "ready_to_reveal": False,
                    "reveal_trigger": None,
                    "trigger": None,
                    "revealed_agents": [],
                    "commit_digests": {},
                    "disagreement_matrix": None,
                    "started_at": ev.get("at") or "",
                    "revealed_at": None,
                }
                disc_round = _register_round(item)
            continue

        if kind in DECISION_KINDS and ev.get("from") == "user":
            if disc_round and disc_round["phase"] == "collecting":
                disc_round["phase"] = "cancelled"
                _refresh_round_lists(disc_round)
            if review_round and review_round["phase"] == "collecting":
                review_round["phase"] = "cancelled"
                _refresh_round_lists(review_round)
            review_tracker = None
            mode = ev.get("blind_mode")
            is_n_round = "audit_level" in ev and not (type(ev.get("audit_level")) is int and ev.get("audit_level") == 1)
            if (
                mode in ("peer_blind", "strict_blind")
                and ev.get("review_policy") in ITERATIVE_POLICIES
                and status == "open"
            ):
                assignees, full_reviewers = decision_roles(ev)
                if assignees and full_reviewers:
                    raw_fresh = ev.get("blind_auto_fresh_cycle")
                    auto_fresh = (
                        raw_fresh
                        if type(raw_fresh) is int and raw_fresh >= 1
                        else DEFAULT_AUTO_FRESH_CYCLE
                    )
                    raw_cap = ev.get("max_auto_cycles")
                    max_cap = raw_cap if type(raw_cap) is int and 1 <= raw_cap <= 20 else None
                    owner_blind_meta[conv_index] = {
                        "scope": "review",
                        "blind_mode": mode,
                        "blind_auto_fresh_cycle": auto_fresh,
                        "owner_action_id": ev.get("owner_action_id") or "",
                        "at": ev.get("at") or "",
                        "audit_level": ev.get("audit_level", 1),
                        "max_auto_cycles": max_cap,
                    }
                    if is_n_round:
                        continue
                    review_tracker = {
                        "decision_index": conv_index,
                        "owner_action_id": ev.get("owner_action_id") or "",
                        "at": ev.get("at") or "",
                        "blind_mode": mode,
                        "blind_auto_fresh_cycle": auto_fresh,
                        "max_auto_cycles": max_cap,
                        "cycle_limit_reached": False,
                        "assignees": assignees,
                        "full_reviewers": full_reviewers,
                        "reviewers": full_reviewers,
                        "cycle": 1,
                        "phase": "execution",
                        "executions": {},
                        "reviews": {},
                    }
            continue

        if kind == "audit_round" and ev.get("from") == "app":
            origin = ev.get("origin")
            contexts = ev.get("contexts")
            attempt_id = ev.get("attempt_id")
            if isinstance(origin, dict) and isinstance(contexts, dict) and isinstance(attempt_id, str) and attempt_id:
                owner_index = origin.get("owner_index")
                meta = owner_blind_meta.get(owner_index)
                if (
                    meta
                    and meta.get("scope") == origin.get("kind")
                    and meta.get("blind_mode") in ("peer_blind", "strict_blind")
                ):
                    cycle_n = ev.get("cycle") if type(ev.get("cycle")) is int else 1
                    round_n = ev.get("audit_round") if type(ev.get("audit_round")) is int else 1
                    bid = make_blind_id(
                        meta["scope"],
                        owner_index,
                        meta.get("owner_action_id") or "",
                        cycle=cycle_n,
                        round_num=round_n,
                        at=meta.get("at") or "",
                        attempt_id=attempt_id,
                    )
                    expected_agents = sorted(contexts.keys())
                    auto_fresh = meta.get("blind_auto_fresh_cycle", DEFAULT_AUTO_FRESH_CYCLE)
                    item = {
                        "blind_id": bid,
                        "scope": meta["scope"],
                        "blind_mode": meta["blind_mode"],
                        "blind_auto_fresh_cycle": auto_fresh,
                        "fresh_context_recommended": bool(meta["scope"] == "review" and cycle_n >= auto_fresh),
                        "origin": {
                            "kind": meta["scope"],
                            "owner_index": owner_index,
                            "owner_action_id": meta.get("owner_action_id") or "",
                            "attempt_id": attempt_id,
                            "audit_round": round_n,
                        },
                        "decision_index": owner_index if meta["scope"] == "review" else None,
                        "attempt_id": attempt_id,
                        "audit_round": round_n,
                        "cycle": cycle_n,
                        "round": round_n,
                        "phase": "collecting" if status == "open" else "cancelled",
                        "expected_agents": expected_agents,
                        "absent_agents": [],
                        "commits": {},
                        "committed_agents": [],
                        "waiting_agents": list(expected_agents),
                        "ready_to_reveal": False,
                        "reveal_trigger": None,
                        "trigger": None,
                        "revealed_agents": [],
                        "commit_digests": {},
                        "disagreement_matrix": None,
                        "started_at": ev.get("at") or "",
                        "revealed_at": None,
                    }
                    if meta["scope"] == "discussion":
                        if disc_round and disc_round["phase"] == "collecting":
                            disc_round["phase"] = "cancelled"
                            _refresh_round_lists(disc_round)
                        registered = _register_round(item)
                        disc_round = registered
                    else:
                        if review_round and review_round["phase"] == "collecting":
                            review_round["phase"] = "cancelled"
                            _refresh_round_lists(review_round)
                        registered = _register_round(item)
                        review_round = registered
            continue

        if kind == "audit_stop" and ev.get("from") == "user":
            stop_origin = ev.get("origin")
            if isinstance(stop_origin, dict):
                stop_idx = stop_origin.get("owner_index")
                stop_kind = stop_origin.get("kind")
                if stop_kind == "discussion" and disc_round and disc_round["phase"] == "collecting":
                    if (disc_round.get("origin") or {}).get("owner_index") == stop_idx:
                        disc_round["phase"] = "cancelled"
                        _refresh_round_lists(disc_round)
                elif stop_kind == "review" and review_round and review_round["phase"] == "collecting":
                    if (review_round.get("origin") or {}).get("owner_index") == stop_idx:
                        review_round["phase"] = "cancelled"
                        _refresh_round_lists(review_round)
            continue

        if kind == "review_cycles_extend" and ev.get("from") == "user":
            ext_didx = ev.get("decision_index")
            ext_origin = ev.get("origin") if isinstance(ev.get("origin"), dict) else None
            if ev.get("accept_stop") is True:
                if review_round and review_round["phase"] == "collecting":
                    r_origin = review_round.get("origin") if isinstance(review_round.get("origin"), dict) else None
                    if ext_origin is not None and r_origin is not None:
                        ext_aid = ext_origin.get("owner_action_id")
                        r_aid = r_origin.get("owner_action_id")
                        matches_round = (
                            ext_origin.get("owner_index") is not None
                            and ext_origin.get("owner_index") == r_origin.get("owner_index")
                            and (not ext_aid or not r_aid or ext_aid == r_aid)
                        )
                    else:
                        matches_round = (
                            ext_didx is not None
                            and review_round.get("decision_index") == ext_didx
                        )
                    if matches_round:
                        review_round["phase"] = "cancelled"
                        _refresh_round_lists(review_round)
                if review_tracker is not None and ext_didx == review_tracker["decision_index"]:
                    review_tracker["phase"] = "complete"
                    review_tracker["churn_paused"] = False
            elif review_tracker is not None and ext_didx == review_tracker["decision_index"]:
                if (
                    ev.get("clear_churn") is True
                    and review_tracker["phase"] == "needs_user"
                    and review_tracker.get("churn_paused")
                ):
                    review_tracker["churn_paused"] = False
                    review_tracker["phase"] = "review"
                    active_group = tuple(a for a in base_group if a not in absent)
                    eff = review_tracker["full_reviewers"]
                    if len(base_group) == 3 and absent and all(a in active_group for a in review_tracker["assignees"]):
                        eff = derive_reviewers(review_tracker["assignees"], active_group) or eff
                    review_tracker["reviewers"] = eff
                    review_tracker["reviews"] = {}
                    _start_review_collecting(review_tracker, ev.get("at") or "")
                elif (
                    type(ev.get("add_cycles")) is int
                    and 1 <= ev["add_cycles"] <= 10
                ):
                    review_tracker["max_auto_cycles"] = (
                        review_tracker.get("max_auto_cycles") or review_tracker["cycle"]
                    ) + ev["add_cycles"]
                    if review_tracker["phase"] == "needs_user" and review_tracker.get("cycle_limit_reached"):
                        review_tracker["cycle"] += 1
                        review_tracker["phase"] = "execution"
                        review_tracker["executions"] = {}
                        review_tracker["reviews"] = {}
                        review_tracker["cycle_limit_reached"] = False
            continue

        if kind in MESSAGE_KINDS and ev.get("from") != "user":
            continue

        if kind in REPORT_KINDS:
            if review_tracker is None:
                continue
            if (
                type(ev.get("decision_index")) is not int
                or ev["decision_index"] != review_tracker["decision_index"]
                or type(ev.get("cycle")) is not int
                or ev["cycle"] != review_tracker["cycle"]
            ):
                continue
            agent = ev.get("from")
            rtype = ev.get("report_type")
            if review_tracker["phase"] == "execution":
                if (
                    rtype != "execution"
                    or agent not in review_tracker["assignees"]
                    or agent in review_tracker["executions"]
                    or "verdict" in ev
                ):
                    continue
                if ev.get("status") == "needs_user":
                    review_tracker["phase"] = "needs_user"
                    continue
                if ev.get("status") != "done":
                    continue
                review_tracker["executions"][agent] = ev
                if len(review_tracker["executions"]) == len(review_tracker["assignees"]):
                    has_churn = any(
                        isinstance(rep.get("churn_warning"), dict)
                        for rep in review_tracker["executions"].values()
                    )
                    if (
                        has_churn
                        and review_tracker.get("max_auto_cycles") is not None
                        and review_tracker["cycle"] >= 3
                    ):
                        review_tracker["phase"] = "needs_user"
                        review_tracker["churn_paused"] = True
                    else:
                        review_tracker["phase"] = "review"
                        active_group = tuple(a for a in base_group if a not in absent)
                        eff = review_tracker["full_reviewers"]
                        if len(base_group) == 3 and absent and all(a in active_group for a in review_tracker["assignees"]):
                            eff = derive_reviewers(review_tracker["assignees"], active_group) or eff
                        review_tracker["reviewers"] = eff
                        review_tracker["reviews"] = {}
                        _start_review_collecting(review_tracker, ev.get("at") or "")
                continue
            if review_tracker["phase"] == "review":
                if (
                    rtype != "review"
                    or agent not in review_tracker["reviewers"]
                    or agent in review_tracker["reviews"]
                ):
                    continue
                if ev.get("status") == "needs_user" and ev.get("verdict") == "needs_user":
                    review_tracker["reviews"][agent] = ev
                    review_tracker["phase"] = "needs_user"
                    continue
                if ev.get("status") == "done" and ev.get("verdict") in ("pass", "changes_requested"):
                    review_tracker["reviews"][agent] = ev
                    if all(r in review_tracker["reviews"] for r in review_tracker["reviewers"]):
                        has_changes = any(
                            review_tracker["reviews"][r].get("verdict") == "changes_requested"
                            for r in review_tracker["reviewers"]
                        )
                        if has_changes:
                            if (
                                review_tracker.get("max_auto_cycles") is not None
                                and review_tracker["cycle"] >= review_tracker["max_auto_cycles"]
                            ):
                                review_tracker["phase"] = "needs_user"
                                review_tracker["cycle_limit_reached"] = True
                            else:
                                review_tracker["cycle"] += 1
                                review_tracker["phase"] = "execution"
                                review_tracker["executions"] = {}
                                review_tracker["reviews"] = {}
                        else:
                            review_tracker["phase"] = "complete"
                continue

        if kind == "blind_commit_v1":
            bid = ev.get("blind_id")
            agent = ev.get("from")
            sha = ev.get("payload_sha256")
            target = by_id.get(bid)
            if (
                target is None
                or target["phase"] != "collecting"
                or ev.get("scope") != target["scope"]
                or ev.get("cycle") != target["cycle"]
                or ev.get("round") != target["round"]
                or agent not in target["expected_agents"]
                or agent in target["commits"]
                or not isinstance(sha, str)
                or not _SHA256_RE.fullmatch(sha)
            ):
                continue
            target["commits"][agent] = {
                "payload_sha256": sha,
                "at": ev.get("at") or "",
            }
            _refresh_round_lists(target)
            continue

        if kind == "blind_reveal_v1":
            bid = ev.get("blind_id")
            target = by_id.get(bid)
            if target is None:
                continue
            target["reveal_marker_count"] = target.get("reveal_marker_count", 0) + 1
            if target.get("reveal_marker_seen"):
                continue
            target["reveal_marker_seen"] = True
            target["reveal_event"] = ev
            target["phase"] = "revealed"
            target["trigger"] = ev.get("trigger")
            target["revealed_agents"] = list(ev.get("revealed_agents") or [])
            target["commit_digests"] = dict(ev.get("commit_digests") or {})
            target["disagreement_matrix"] = ev.get("disagreement_matrix")
            target["revealed_at"] = ev.get("at") or ""
            _refresh_round_lists(target)
            continue

    # Post-pass: verify that every blind_reveal_v1 actually has EXACTLY one reveal marker
    # and EXACTLY one canonical-SHA256-verified payload record per revealed agent (matching
    # both the stamped digest and original blind_commit_v1 receipt, with no missing, tampered,
    # duplicate, or unexpected payload rows). Hold phase="revealing" otherwise so reader,
    # fold, and reconcile stay 100% synchronized.
    for item in history:
        if item.get("reveal_marker_seen"):
            bid = item["blind_id"]
            expected_revealed = list(item.get("revealed_agents") or [])
            commit_digests = item.get("commit_digests") or {}
            commits = item.get("commits") or {}
            marker_count = item.get("reveal_marker_count", 1)
            effective_digests = dict(commit_digests)
            digest_header_mismatch: list[str] = []
            for a in expected_revealed:
                c_sha = (commits.get(a) or {}).get("payload_sha256")
                r_sha = commit_digests.get(a)
                if isinstance(c_sha, str) and _SHA256_RE.fullmatch(c_sha):
                    if isinstance(r_sha, str) and r_sha != c_sha:
                        digest_header_mismatch.append(a)
                    effective_digests[a] = c_sha
            insp = _inspect_revealed_payloads(events, bid, commit_digests=effective_digests)
            missing = [
                a for a in expected_revealed
                if insp["valid_counts"].get(a, 0) == 0
            ]
            invalid = list(insp["invalid_agents"])
            for a in digest_header_mismatch:
                if a not in invalid:
                    invalid.append(a)
            duplicates = list(insp["duplicate_agents"])
            unexpected = [
                a for a in insp["total_counts"]
                if a not in expected_revealed
            ]
            count_mismatch = insp["total_rows"] != len(expected_revealed)
            marker_bad = marker_count != 1
            has_problem = bool(
                missing or invalid or duplicates or unexpected or count_mismatch or marker_bad
            )
            item["revealed_payload_agents"] = {
                a: sha
                for a, sha in insp["valid_digests"].items()
                if insp["valid_counts"].get(a, 0) == 1 and insp["total_counts"].get(a, 0) == 1
            }
            item["missing_payload_agents"] = missing
            item["invalid_payload_agents"] = invalid
            item["duplicate_payload_agents"] = duplicates
            item["unexpected_payload_agents"] = unexpected
            if has_problem:
                item["phase"] = "revealing"
                item["ready_to_reveal"] = True
                item["reveal_complete"] = False
            else:
                item["phase"] = "revealed"
                item["ready_to_reveal"] = False
                item["reveal_complete"] = True
        else:
            item.setdefault("revealed_payload_agents", {})
            item.setdefault("missing_payload_agents", [])
            item.setdefault("invalid_payload_agents", [])
            item.setdefault("duplicate_payload_agents", [])
            item.setdefault("unexpected_payload_agents", [])
            item.setdefault("reveal_complete", False)

    active = None
    if review_round and review_round["phase"] in ("collecting", "revealing"):
        active = review_round
    elif disc_round and disc_round["phase"] in ("collecting", "revealing"):
        active = disc_round

    return {
        "discussion": disc_round,
        "review": review_round,
        "active": active,
        "history": history,
    }


def active_blind(events, scope: str | None = None) -> dict | None:
    """Return the active collecting blind round (optionally filtered by scope)."""
    st = blind_state(events)
    if scope in ("discussion", "review"):
        item = st.get(scope)
        return item if item and item.get("phase") == "collecting" else None
    return st.get("active")


def sealed_submissions_dir(home, blind_id: str) -> Path:
    if not isinstance(blind_id, str) or not _BLIND_ID_RE.fullmatch(blind_id):
        raise BlindError(f"blind_id không hợp lệ: {blind_id!r}")
    return Path(home) / "sealed_submissions" / blind_id


def sealed_index_path(home, blind_id: str) -> Path:
    if not isinstance(blind_id, str) or not _BLIND_ID_RE.fullmatch(blind_id):
        raise BlindError(f"blind_id không hợp lệ: {blind_id!r}")
    return Path(home) / "sealed_index" / f"{blind_id}.json"


def sealed_drafts_dir(home, token: str) -> Path:
    safe = hashlib.sha256(str(token).encode("utf-8")).hexdigest()[:32]
    return Path(home) / "sealed_drafts" / safe


def _is_link_or_reparse(path: Path) -> bool:
    """Return True if ``path`` is a symlink, Windows NTFS junction, or any other reparse point."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
        isjunction_fn = getattr(os.path, "isjunction", None)
        if callable(isjunction_fn) and isjunction_fn(path):
            return True
        st = os.lstat(path)
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if reparse_flag and (getattr(st, "st_file_attributes", 0) & reparse_flag):
            return True
        if stat.S_ISLNK(st.st_mode):
            return True
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def _is_real_dir_within(path: Path, expected_parent: Path) -> bool:
    """Return True iff ``path`` is a real (non-symlink, non-junction) directory directly under ``expected_parent``."""
    try:
        if _is_link_or_reparse(expected_parent) or _is_link_or_reparse(path):
            return False
        if not path.is_dir():
            return False
        parent_res = expected_parent.resolve(strict=True)
        path_res = path.resolve(strict=True)
        if path_res.parent != parent_res:
            return False
        if os.name == "nt":
            return path_res.name.lower() == path.name.lower()
        return path_res.name == path.name
    except OSError:
        return False


def _is_safe_regular_single_link_file(path: Path, expected_parent: Path | None = None) -> bool:
    """Return True iff ``path`` is a regular, non-reparse, single-hardlink (``st_nlink == 1``) file inside ``expected_parent``."""
    try:
        if _is_link_or_reparse(path):
            return False
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode):
            return False
        if int(getattr(st, "st_nlink", 0)) != 1:
            return False
        if expected_parent is not None:
            if _is_link_or_reparse(expected_parent):
                return False
            parent_res = expected_parent.resolve(strict=True)
            path_res = path.resolve(strict=True)
            if path_res.parent != parent_res:
                return False
            if os.name == "nt":
                return path_res.name.lower() == path.name.lower()
            return path_res.name == path.name
        return True
    except OSError:
        return False


def _resolve_home_dir(home) -> Path:
    """Resolve the caller-chosen TraoDoi home once so an owner-linked home (junction/symlink) works normally."""
    p = Path(home)
    try:
        return p.resolve(strict=False)
    except OSError:
        return Path(os.path.abspath(str(p)))


def _verify_sealed_index_location(
    home, blind_id: str, *, allow_missing_parent: bool = False,
) -> tuple[Path | None, bool]:
    """Verify ``home/sealed_index/<blind_id>.json`` and its parent dir are real, non-link paths inside resolved ``home``."""
    try:
        idx = sealed_index_path(home, blind_id)
    except BlindError:
        return None, False
    home_res = _resolve_home_dir(home)
    idx_dir = idx.parent
    try:
        if _is_link_or_reparse(idx_dir) or _is_link_or_reparse(idx):
            return idx, False
        if idx_dir.exists():
            if not _is_real_dir_within(idx_dir, home_res):
                return idx, False
        elif not allow_missing_parent:
            return idx, False
        if idx.exists():
            if not _is_safe_regular_single_link_file(idx, expected_parent=idx_dir):
                return idx, False
        return idx, True
    except OSError:
        return idx, False


def _unsafe_draft_entry_relpaths(draft_dir: Path, dname: str) -> list[str]:
    """Return sorted home-relative paths of unsafe entries inside ``draft_dir`` (empty if all entries are safe)."""
    unsafe: set[str] = set()
    stack: list[tuple[Path, str]] = [(draft_dir, f"sealed_drafts/{dname}")]
    while stack:
        current, rel_prefix = stack.pop()
        try:
            entries = list(current.iterdir())
        except OSError:
            unsafe.add(rel_prefix)
            continue
        for entry in entries:
            entry_rel = f"{rel_prefix}/{entry.name}"
            try:
                if _is_link_or_reparse(entry):
                    unsafe.add(entry_rel)
                    continue
                st = os.lstat(entry)
                if stat.S_ISDIR(st.st_mode):
                    if not _is_real_dir_within(entry, current):
                        unsafe.add(entry_rel)
                    else:
                        stack.append((entry, entry_rel))
                elif stat.S_ISREG(st.st_mode):
                    if not _is_safe_regular_single_link_file(entry, expected_parent=current):
                        unsafe.add(entry_rel)
                else:
                    unsafe.add(entry_rel)
            except OSError:
                unsafe.add(entry_rel)
    return sorted(unsafe)


def _has_unsafe_draft_entries(draft_dir: Path) -> bool:
    """Return True if ``draft_dir`` contains any link, reparse point, hardlinked/non-regular file, or unreadable entry."""
    return bool(_unsafe_draft_entry_relpaths(draft_dir, draft_dir.name))


def _lexical_path_within(candidate: Path, base: Path) -> bool:
    cand_abs = os.path.normcase(os.path.abspath(str(candidate)))
    base_abs = os.path.normcase(os.path.abspath(str(base)))
    if cand_abs == base_abs:
        return True
    return cand_abs.startswith(base_abs.rstrip("\\/") + os.sep)


def verify_blind_draft_read_path(home, file_path) -> None:
    """If ``file_path`` targets ``home/sealed_drafts``, verify every dir segment and ``st_nlink == 1`` before reading."""
    if not file_path:
        return
    home_path = Path(home)
    home_res = _resolve_home_dir(home)
    drafts_root = home_path / "sealed_drafts"
    cand = Path(file_path)

    matched_root: Path | None = None
    if _lexical_path_within(cand, drafts_root):
        matched_root = Path(os.path.abspath(str(drafts_root)))
    else:
        try:
            if home_res.exists():
                res_drafts = home_res / "sealed_drafts"
                if _lexical_path_within(cand, res_drafts):
                    matched_root = res_drafts
                elif drafts_root.exists() and not _is_link_or_reparse(drafts_root):
                    res_cand = cand.resolve(strict=False)
                    if _lexical_path_within(res_cand, drafts_root.resolve(strict=True)):
                        matched_root = drafts_root.resolve(strict=True)
        except OSError:
            pass
    if matched_root is None:
        return

    cand_abs = Path(os.path.abspath(str(cand)))
    try:
        rel_label = Path(os.path.relpath(str(cand_abs), str(matched_root.parent))).as_posix()
    except ValueError:
        try:
            rel_label = Path(os.path.relpath(str(cand_abs), os.path.abspath(str(home_path)))).as_posix()
        except ValueError:
            rel_label = str(cand)

    if _is_link_or_reparse(drafts_root) or not _is_real_dir_within(drafts_root, home_res):
        raise BlindError(f"Thư mục sealed_drafts không hợp lệ hoặc là liên kết ngoài phạm vi: {rel_label}")

    try:
        rel_parts = cand_abs.relative_to(matched_root).parts
    except ValueError:
        try:
            rel_parts = cand.resolve(strict=False).relative_to(drafts_root.resolve(strict=True)).parts
        except (OSError, ValueError) as exc:
            raise BlindError(f"Đường dẫn tệp nháp kín nằm ngoài sealed_drafts: {rel_label}") from exc

    if not rel_parts:
        raise BlindError(f"Đường dẫn tệp nháp kín không phải tệp thường: {rel_label}")

    current = drafts_root
    for seg in rel_parts[:-1]:
        nxt = current / seg
        if not _is_real_dir_within(nxt, current):
            raise BlindError(f"Thư mục chứa tệp nháp kín là liên kết/junction không hợp lệ: {rel_label}")
        current = nxt

    leaf = current / rel_parts[-1]
    if _is_link_or_reparse(leaf):
        raise BlindError(f"Tệp nháp kín là liên kết/junction không hợp lệ: {rel_label}")
    try:
        exists = leaf.exists()
    except OSError as exc:
        raise BlindError(f"Không thể xác minh tệp nháp kín: {rel_label}: {exc}") from exc
    if not exists:
        return
    if not _is_safe_regular_single_link_file(leaf, expected_parent=current):
        raise BlindError(f"Tệp nháp kín không phải tệp thường đơn liên kết (st_nlink=1): {rel_label}")


def _sealed_draft_registry_path(home, blind_id: str) -> Path:
    if not isinstance(blind_id, str) or not _BLIND_ID_RE.fullmatch(blind_id):
        raise BlindError(f"blind_id không hợp lệ: {blind_id!r}")
    return Path(home) / "sealed_drafts" / f".round-{blind_id}.json"


def _read_sealed_draft_registry(home, blind_id: str) -> tuple[set[str], bool]:
    """Return ``(tracked_dir_names, readable_ok)`` for ``blind_id``; fail closed on mismatch or malformed entries."""
    try:
        reg_path = _sealed_draft_registry_path(home, blind_id)
    except BlindError:
        return set(), False
    try:
        home_res = _resolve_home_dir(home)
        if _is_link_or_reparse(reg_path.parent) or _is_link_or_reparse(reg_path):
            return set(), False
        if reg_path.parent.exists() and not _is_real_dir_within(reg_path.parent, home_res):
            return set(), False
        if not reg_path.exists():
            return set(), True
        if not _is_safe_regular_single_link_file(reg_path, expected_parent=reg_path.parent):
            return set(), False
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return set(), False
        if data.get("blind_id") != blind_id:
            return set(), False
        raw_dirs = data.get("dirs")
        if not isinstance(raw_dirs, list):
            return set(), False
        dirs: set[str] = set()
        for item in raw_dirs:
            if not isinstance(item, str) or not _DRAFT_DIR_NAME_RE.fullmatch(item):
                return set(), False
            dirs.add(item)
        return dirs, True
    except (OSError, ValueError):
        return set(), False


def _record_sealed_draft_dirs(home, blind_id: str, dir_names) -> bool:
    """Persist ``dir_names`` into the round draft registry and readback-verify before returning True."""
    names: set[str] = set()
    for n in dir_names or ():
        if not isinstance(n, str) or not _DRAFT_DIR_NAME_RE.fullmatch(n):
            return False
        names.add(n)
    if not names:
        return True
    try:
        reg_path = _sealed_draft_registry_path(home, blind_id)
    except BlindError:
        return False
    home_res = _resolve_home_dir(home)
    if _is_link_or_reparse(reg_path.parent) or _is_link_or_reparse(reg_path):
        return False
    if reg_path.parent.exists() and not _is_real_dir_within(reg_path.parent, home_res):
        return False
    existing, ok = _read_sealed_draft_registry(home, blind_id)
    if not ok:
        return False
    merged = existing | names
    if merged == existing and reg_path.is_file():
        return True
    try:
        reg_path.parent.mkdir(parents=True, exist_ok=True)
        home_res = _resolve_home_dir(home)
        if not _is_real_dir_within(reg_path.parent, home_res):
            return False
        if reg_path.exists() and not _is_safe_regular_single_link_file(reg_path, expected_parent=reg_path.parent):
            return False
        _write_json_private_atomic(reg_path, {"blind_id": blind_id, "dirs": sorted(merged)})
    except OSError:
        return False
    rb_dirs, rb_ok = _read_sealed_draft_registry(home, blind_id)
    return rb_ok and merged.issubset(rb_dirs)


def sealed_draft_file(home, blind_id: str, agent: str, purpose: str, *, session: str | None = None) -> Path:
    """Return an opaque draft file path under ``~/.traodoi/sealed_drafts/<token>/``."""
    if not isinstance(blind_id, str) or not _BLIND_ID_RE.fullmatch(blind_id):
        raise BlindError(f"blind_id không hợp lệ: {blind_id!r}")
    _, reg_ok = _read_sealed_draft_registry(home, blind_id)
    if not reg_ok:
        raise BlindError(f"Không thể xác minh sổ theo dõi bền vững thư mục nháp kín ({blind_id}).")
    token_seed = json.dumps([blind_id, agent, session or ""], ensure_ascii=True)
    name_seed = json.dumps([blind_id, agent, purpose, session or ""], ensure_ascii=True)
    home_res = _resolve_home_dir(home)
    folder = sealed_drafts_dir(home, token_seed)
    if _is_link_or_reparse(folder.parent) or _is_link_or_reparse(folder):
        raise BlindError(f"Thư mục nháp kín là liên kết/junction không hợp lệ ({blind_id}).")
    if folder.parent.exists() and not _is_real_dir_within(folder.parent, home_res):
        raise BlindError(f"Thư mục sealed_drafts không phải thư mục thực trong home ({blind_id}).")
    if folder.name in _dirs_owned_by_other_verified_registries(home, blind_id):
        raise BlindError(f"Xung đột quyền sở hữu thư mục nháp kín ({blind_id}).")
    try:
        folder.parent.mkdir(parents=True, exist_ok=True)
        home_res = _resolve_home_dir(home)
        if _is_link_or_reparse(folder.parent) or _is_link_or_reparse(folder):
            raise BlindError(f"Thư mục nháp kín là liên kết/junction không hợp lệ ({blind_id}).")
        if not _is_real_dir_within(folder.parent, home_res):
            raise BlindError(f"Thư mục sealed_drafts không phải thư mục thực trong home ({blind_id}).")
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BlindError(f"Không thể tạo thư mục nháp kín ({blind_id}): {exc}") from exc
    if not _is_real_dir_within(folder, folder.parent):
        raise BlindError(f"Thư mục nháp kín không phải thư mục thực trong sealed_drafts ({blind_id}).")
    _chmod_private(folder.parent, is_dir=True)
    _chmod_private(folder, is_dir=True)
    marker = folder / ".blind_id"
    try:
        if _is_link_or_reparse(marker):
            raise BlindError(f"Dấu nhận diện thư mục nháp kín không hợp lệ ({blind_id}).")
        if not marker.exists():
            marker.write_text(str(blind_id), encoding="utf-8")
            _chmod_private(marker)
        else:
            marker_bid, marker_ok = _read_draft_marker_blind_id(marker)
            if not marker_ok or marker_bid != blind_id:
                raise BlindError(f"Dấu nhận diện thư mục nháp kín không khớp hoặc hỏng ({blind_id}).")
    except OSError as exc:
        raise BlindError(f"Không thể ghi dấu nhận diện thư mục nháp kín ({blind_id}): {exc}") from exc
    if not _record_sealed_draft_dirs(home, blind_id, (folder.name,)):
        raise BlindError(f"Không thể lưu sổ theo dõi bền vững thư mục nháp kín ({blind_id}).")
    key = hashlib.sha256(name_seed.encode("utf-8")).hexdigest()[:24]
    draft_path = folder / f"draft-{key}.txt"
    for candidate in (draft_path, folder / f"draft-{key}.txt.json"):
        rel = f"sealed_drafts/{folder.name}/{candidate.name}"
        if _is_link_or_reparse(candidate):
            raise BlindError(f"Đường dẫn tệp nháp kín là liên kết/junction không hợp lệ: {rel} ({blind_id}).")
        try:
            cand_exists = candidate.exists()
        except OSError as exc:
            raise BlindError(f"Không thể xác minh tệp nháp kín: {rel} ({blind_id}): {exc}") from exc
        if cand_exists and not _is_safe_regular_single_link_file(candidate, expected_parent=folder):
            raise BlindError(
                f"Tệp nháp kín không phải tệp thường đơn liên kết (st_nlink=1): {rel} ({blind_id})."
            )
    return draft_path


def blind_active_sessions_path(home) -> Path:
    return Path(home) / "blind_active_sessions.json"


def _load_active_sessions_strict(home) -> tuple[dict, bool]:
    path = blind_active_sessions_path(home)
    home_res = _resolve_home_dir(home)
    if _is_link_or_reparse(path):
        return {}, True
    if not path.exists():
        return {}, False
    if not _is_safe_regular_single_link_file(path, expected_parent=home_res):
        return {}, True
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}, True
        return data, False
    except (OSError, ValueError):
        return {}, True


def _load_active_sessions(home) -> dict:
    table, _corrupt = _load_active_sessions_strict(home)
    return table


def _any_sealed_index_present(home) -> bool:
    home_path = Path(home)
    home_res = _resolve_home_dir(home)
    idx_dir = home_path / "sealed_index"
    if _is_link_or_reparse(idx_dir):
        return True
    if not idx_dir.exists():
        return False
    if not _is_real_dir_within(idx_dir, home_res):
        return True
    try:
        for p in idx_dir.iterdir():
            if _is_link_or_reparse(p):
                return True
            if p.is_file() and p.suffix == ".json":
                return True
        return False
    except OSError:
        return True


def _any_blind_protection_artifact_present(home) -> bool:
    """Return True if any sealed index, sealed submission, or blind draft/registry/unverified artifact remains on disk.

    Used as the fail-closed fallback in ``active_blind_session`` whenever ``blind_active_sessions.json`` is
    corrupted, unreadable, or rejected (e.g. non-single-link or reparse), including during the collecting phase
    before the first submission has written a ``sealed_index`` entry.
    """
    if _any_sealed_index_present(home):
        return True
    home_path = Path(home)
    home_res = _resolve_home_dir(home)
    for subdir_name in ("sealed_submissions", "sealed_drafts"):
        sub_dir = home_path / subdir_name
        if _is_link_or_reparse(sub_dir):
            return True
        try:
            if not sub_dir.exists():
                continue
            if not _is_real_dir_within(sub_dir, home_res):
                return True
            for _entry in sub_dir.iterdir():
                return True
        except OSError:
            return True
    return False


def _read_jsonl_events_tolerant(path) -> list[dict]:
    """Read valid JSON object lines from a JSONL file, skipping torn JSON or mid-UTF-8 lines."""
    p = Path(path)
    events: list[dict] = []
    with p.open("rb") as handle:
        for raw_bytes in handle:
            raw_bytes = raw_bytes.strip()
            if not raw_bytes:
                continue
            try:
                parsed = json.loads(raw_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                continue
            if isinstance(parsed, dict):
                events.append(parsed)
    return events


def _sanitize_trailing_partial_jsonl(path) -> bool:
    """Repair a torn trailing JSONL line (missing LF / mid-JSON / mid-UTF-8) under thread lock.

    Returns True if the file tail was modified, False otherwise.
    """
    if not path:
        return False
    p = Path(path)
    try:
        st = os.stat(p)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_size == 0:
        return False
    with p.open("r+b") as handle:
        handle.seek(-1, os.SEEK_END)
        if handle.read(1) == b"\n":
            return False
        size = st.st_size
        chunk_size = 65536
        pos = size
        last_nl = -1
        while pos > 0:
            read_start = max(0, pos - chunk_size)
            handle.seek(read_start)
            chunk = handle.read(pos - read_start)
            idx = chunk.rfind(b"\n")
            if idx != -1:
                last_nl = read_start + idx
                break
            pos = read_start
        tail_start = last_nl + 1
        handle.seek(tail_start)
        tail = handle.read(size - tail_start)
        valid = False
        if tail.strip():
            try:
                parsed = json.loads(tail.decode("utf-8"))
                valid = isinstance(parsed, dict)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                valid = False
        if valid:
            handle.seek(0, os.SEEK_END)
            handle.write(b"\n")
        else:
            handle.truncate(tail_start)
        handle.flush()
        os.fsync(handle.fileno())
    return True


def _read_draft_marker_blind_id(marker: Path) -> tuple[str | None, bool]:
    """Read legacy ``.blind_id`` marker safely; return ``(blind_id_or_None, ok)``.

    Returns ``(None, True)`` if no marker entry exists; ``(None, False)`` on symlink/junction,
    reparse point, hardlink (``st_nlink != 1``), non-file entry, ``OSError``, ``UnicodeError``,
    or malformed non-16-hex content so callers fail closed without raising.
    """
    try:
        if _is_link_or_reparse(marker):
            return None, False
        if not marker.exists():
            return None, True
        if not _is_safe_regular_single_link_file(marker, expected_parent=marker.parent):
            return None, False
        raw = marker.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None, False
    if not _BLIND_ID_RE.fullmatch(raw):
        return None, False
    return raw, True


def _dirs_owned_by_other_verified_registries(home, blind_id: str) -> set[str]:
    """Return 32-hex draft dir names claimed by a verified registry of another round (``other_bid != blind_id``).

    Only registries that pass full ``_read_sealed_draft_registry`` validation contribute.
    Corrupt/unreadable registries contribute nothing so ambiguous directories fail closed.
    """
    home_path = Path(home)
    home_res = _resolve_home_dir(home)
    drafts_root = home_path / "sealed_drafts"
    owned: set[str] = set()
    try:
        if _is_link_or_reparse(drafts_root) or not drafts_root.is_dir():
            return owned
        if not _is_real_dir_within(drafts_root, home_res):
            return owned
        for entry in drafts_root.iterdir():
            m = _DRAFT_REGISTRY_NAME_RE.fullmatch(entry.name)
            if not m:
                continue
            other_bid = m.group(1)
            if other_bid == blind_id:
                continue
            other_dirs, other_ok = _read_sealed_draft_registry(home, other_bid)
            if other_ok:
                owned.update(other_dirs)
    except OSError:
        return set()
    return owned


def _classify_draft_dir_ownership(
    child: Path,
    blind_id: str,
    tracked_dirs: set[str],
    other_owned: set[str],
) -> str:
    """Classify a draft entry under ``sealed_drafts/`` relative to ``blind_id``.

    Returns one of ``'owned_target'``, ``'owned_other'``, ``'unrelated'``,
    ``'conflict'``, or ``'unverified'``.
    """
    dname = child.name
    in_target = dname in tracked_dirs
    in_other = dname in other_owned
    try:
        is_reparse = _is_link_or_reparse(child)
        exists = True if is_reparse else child.exists()
    except OSError:
        return "unverified"
    if not exists:
        return "unrelated"
    if is_reparse:
        return "unverified" if (in_target or not in_other) else "owned_other"
    if in_target and in_other:
        return "conflict"
    try:
        if not child.is_dir():
            return "unverified" if in_target else "unrelated"
    except OSError:
        return "unverified"
    if not _is_real_dir_within(child, child.parent):
        return "unverified" if (in_target or not in_other) else "owned_other"
    marker_bid, marker_ok = _read_draft_marker_blind_id(child / ".blind_id")
    if in_target:
        if not marker_ok:
            return "unverified"
        if marker_bid is not None and marker_bid != blind_id:
            return "conflict"
        if _has_unsafe_draft_entries(child):
            return "unverified"
        return "owned_target"
    if in_other:
        if marker_ok and marker_bid == blind_id:
            return "conflict"
        return "owned_other"
    if not marker_ok:
        return "unverified"
    if marker_bid == blind_id:
        if not _DRAFT_DIR_NAME_RE.fullmatch(dname) or _has_unsafe_draft_entries(child):
            return "unverified"
        return "owned_target"
    if marker_bid is not None:
        return "owned_other"
    return "unrelated"


def _candidate_draft_dir_names(drafts_root: Path, tracked_dirs: set[str]) -> tuple[set[str], bool]:
    """Return ``(candidate_names, scan_ok)`` combining ``tracked_dirs`` and subdirectories/links under ``drafts_root``."""
    names: set[str] = set(tracked_dirs)
    try:
        if _is_link_or_reparse(drafts_root):
            return names, False
        if drafts_root.is_dir():
            for child in drafts_root.iterdir():
                try:
                    if child.is_dir() or _is_link_or_reparse(child):
                        names.add(child.name)
                except OSError:
                    return names, False
    except OSError:
        return names, False
    return names, True


def list_unverified_blind_draft_paths(
    home, blind_id: str, *, include_remaining_target: bool = True,
) -> list[str]:
    """Return home-relative POSIX paths of unverified/conflicting (first) and remaining blocking artifacts."""
    unverified: set[str] = set()
    remaining: set[str] = set()
    try:
        if not isinstance(blind_id, str) or not _BLIND_ID_RE.fullmatch(blind_id):
            return []
        home_path = Path(home)
        home_res = _resolve_home_dir(home)
        drafts_root = home_path / "sealed_drafts"
        tracked_dirs, reg_ok = _read_sealed_draft_registry(home, blind_id)
        if not reg_ok:
            unverified.add(f"sealed_drafts/.round-{blind_id}.json")
        other_owned = _dirs_owned_by_other_verified_registries(home, blind_id)
        try:
            idx_path, idx_ok = _verify_sealed_index_location(home, blind_id, allow_missing_parent=True)
            if not idx_ok:
                idx_dir = home_path / "sealed_index"
                if _is_link_or_reparse(idx_dir) or (idx_dir.exists() and not _is_real_dir_within(idx_dir, home_res)):
                    unverified.add("sealed_index")
                else:
                    unverified.add(f"sealed_index/{blind_id}.json")
            elif include_remaining_target and idx_path is not None and idx_path.exists():
                remaining.add(f"sealed_index/{blind_id}.json")
        except (BlindError, OSError):
            unverified.add("sealed_index")
        try:
            sub_dir = sealed_submissions_dir(home, blind_id)
            if (
                _is_link_or_reparse(sub_dir.parent)
                or _is_link_or_reparse(sub_dir)
                or (sub_dir.parent.exists() and not _is_real_dir_within(sub_dir.parent, home_res))
                or (sub_dir.exists() and not _is_real_dir_within(sub_dir, sub_dir.parent))
            ):
                unverified.add(f"sealed_submissions/{blind_id}")
            elif include_remaining_target and sub_dir.exists():
                remaining.add(f"sealed_submissions/{blind_id}")
        except (BlindError, OSError):
            if include_remaining_target:
                remaining.add(f"sealed_submissions/{blind_id}")
        cand_names, scan_ok = _candidate_draft_dir_names(drafts_root, tracked_dirs)
        if not scan_ok:
            unverified.add("sealed_drafts")
        for dname in cand_names:
            child = drafts_root / dname
            status = _classify_draft_dir_ownership(child, blind_id, tracked_dirs, other_owned)
            if status in ("conflict", "unverified"):
                unsafe_children = (
                    _unsafe_draft_entry_relpaths(child, dname)
                    if status == "unverified" and not _is_link_or_reparse(child) and _is_real_dir_within(child, drafts_root)
                    else []
                )
                if unsafe_children:
                    unverified.update(unsafe_children)
                else:
                    unverified.add(f"sealed_drafts/{dname}")
            elif status == "owned_target" and include_remaining_target:
                remaining.add(f"sealed_drafts/{dname}")
    except OSError:
        unverified.add("sealed_drafts")
    ordered = sorted(unverified)
    for item in sorted(remaining):
        if item not in unverified:
            ordered.append(item)
    return ordered


def _has_sealed_artifacts_on_disk(home, blind_id: str, *, include_index: bool = True) -> bool:
    """Return True if any sealed payload, draft, conflict, or (optionally) index/registry for ``blind_id`` remains.

    Fails closed (returns True) on ``OSError``, ``UnicodeError``, ownership conflict, symlink/junction,
    hardlinked file, or unreadable registry/marker so unknown cleanup state never drops isolation or crashes callers.
    Corrupt markers or links inside draft directories proven by a verified registry to belong exclusively
    to another round are ignored for ``blind_id`` so unrelated projects in a shared home do not deadlock each other.
    """
    home_path = Path(home)
    home_res = _resolve_home_dir(home)
    try:
        sub_dir = sealed_submissions_dir(home, blind_id)
        if (
            _is_link_or_reparse(sub_dir.parent)
            or _is_link_or_reparse(sub_dir)
            or (sub_dir.parent.exists() and not _is_real_dir_within(sub_dir.parent, home_res))
            or sub_dir.exists()
        ):
            return True
    except BlindError:
        return False
    except OSError:
        return True
    if include_index:
        try:
            idx_path, idx_ok = _verify_sealed_index_location(home, blind_id, allow_missing_parent=True)
            if not idx_ok or (idx_path is not None and idx_path.exists()):
                return True
        except OSError:
            return True
    drafts_root = home_path / "sealed_drafts"
    if _is_link_or_reparse(drafts_root) or (drafts_root.exists() and not _is_real_dir_within(drafts_root, home_res)):
        return True
    tracked_dirs, reg_ok = _read_sealed_draft_registry(home, blind_id)
    if not reg_ok:
        return True
    if include_index:
        try:
            if _sealed_draft_registry_path(home, blind_id).exists():
                return True
        except BlindError:
            pass
        except OSError:
            return True
    other_owned = _dirs_owned_by_other_verified_registries(home, blind_id)
    cand_names, scan_ok = _candidate_draft_dir_names(drafts_root, tracked_dirs)
    if not scan_ok:
        return True
    for dname in cand_names:
        status = _classify_draft_dir_ownership(drafts_root / dname, blind_id, tracked_dirs, other_owned)
        if status in ("owned_target", "conflict", "unverified"):
            return True
    return False


def _thread_reveal_status(home, thread_id: str | None, blind_id: str | None) -> str:
    """Return 'revealed', 'collecting', or 'unknown' for ``(thread_id, blind_id)``."""
    if not blind_id:
        return "unknown"
    has_sealed_on_disk = _has_sealed_artifacts_on_disk(home, blind_id, include_index=True)
    if thread_id:
        tpath = Path(home) / "threads" / f"{thread_id}.jsonl"
        if tpath.is_file():
            try:
                events = _read_jsonl_events_tolerant(tpath)
                st = blind_state(events)
                for item in st["history"]:
                    if item.get("blind_id") == blind_id:
                        if item.get("phase") == "revealed" and item.get("reveal_complete", True):
                            return "revealed"
                        if item.get("phase") == "cancelled":
                            # Fail closed if cancelled round still has plaintext sealed files on disk.
                            return "collecting" if has_sealed_on_disk else "revealed"
                        return "collecting"
                # Fallback for synthetic fixtures that append blind_reveal_v1 directly
                # without an opening discussion/decision event.
                markers = [
                    ev for ev in events
                    if isinstance(ev, dict) and ev.get("kind") == "blind_reveal_v1" and ev.get("blind_id") == blind_id
                ]
                if markers:
                    if len(markers) != 1:
                        return "collecting"
                    ev = markers[0]
                    commit_digests = ev.get("commit_digests") or {}
                    if not has_sealed_on_disk or not commit_digests:
                        return "revealed"
                    expected = list(ev.get("revealed_agents") or [])
                    insp = _inspect_revealed_payloads(events, blind_id, commit_digests=commit_digests)
                    if (
                        not insp["invalid_agents"]
                        and not insp["duplicate_agents"]
                        and insp["total_rows"] == len(expected)
                        and all(insp["valid_counts"].get(a, 0) == 1 for a in expected)
                    ):
                        return "revealed"
                    return "collecting"
            except OSError:
                return "collecting"
    return "collecting" if has_sealed_on_disk else "unknown"


def mark_blind_active(
    home,
    session_id: str,
    *,
    project: str,
    thread: str,
    blind_id: str,
    agent: str,
    scope: str = "review",
    ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
    now: float | None = None,
) -> dict:
    """Register ``session_id`` as blind-active for PreToolUse hard-isolation."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise BlindError("session_id không hợp lệ.")
    if not _BLIND_ID_RE.fullmatch(blind_id):
        raise BlindError("blind_id không hợp lệ.")
    now_ts = time.time() if now is None else float(now)
    table = _load_active_sessions(home)
    cleaned = {}
    for sid, prev in table.items():
        if not isinstance(prev, dict):
            continue
        if float(prev.get("expires_at", 0)) > now_ts:
            cleaned[sid] = prev
        elif _thread_reveal_status(home, prev.get("thread"), prev.get("blind_id")) == "collecting":
            # Round is still collecting on disk; keep lock active instead of dropping after TTL.
            cleaned[sid] = prev
    entry = {
        "project": canonical_project(project) if project else "",
        "thread": str(thread),
        "blind_id": blind_id,
        "agent": str(agent),
        "scope": str(scope),
        "expires_at": now_ts + max(60, int(ttl_seconds)),
    }
    cleaned[session_id] = entry
    _write_json_private_atomic(blind_active_sessions_path(home), cleaned)
    return entry


def clear_blind_active(
    home,
    *,
    blind_id: str | None = None,
    session_id: str | None = None,
    thread: str | None = None,
) -> int:
    """Remove matching entries from ``blind_active_sessions.json``."""
    path = blind_active_sessions_path(home)
    if not path.is_file():
        return 0
    table = _load_active_sessions(home)
    if not table:
        return 0
    kept = {}
    removed = 0
    for sid, entry in table.items():
        if not isinstance(entry, dict):
            removed += 1
            continue
        match = False
        if session_id is not None and sid == session_id:
            match = True
        if blind_id is not None and entry.get("blind_id") == blind_id:
            match = True
        if thread is not None and entry.get("thread") == thread:
            match = True
        if match:
            removed += 1
        else:
            kept[sid] = entry
    if removed:
        _write_json_private_atomic(path, kept)
    return removed


def _is_cancelled_round_in_thread(home, thread_id: str | None, blind_id: str | None) -> bool:
    """Return True iff ``thread_id`` JSONL records ``blind_id`` with ``phase == 'cancelled'``."""
    if not thread_id or not blind_id:
        return False
    tpath = Path(home) / "threads" / f"{thread_id}.jsonl"
    if not tpath.is_file():
        return False
    try:
        events = _read_jsonl_events_tolerant(tpath)
        st = blind_state(events)
        for item in st["history"]:
            if item.get("blind_id") == blind_id:
                return item.get("phase") == "cancelled"
    except OSError:
        return False
    return False


def reconcile_cancelled_session_round(home, session_id: str) -> bool:
    """Retry cleanup for a session whose recorded blind round is already ``cancelled`` in its thread."""
    if not isinstance(session_id, str) or not session_id:
        return False
    table, corrupt = _load_active_sessions_strict(home)
    if corrupt:
        return False
    entry = table.get(session_id)
    if not isinstance(entry, dict):
        return False
    tid = entry.get("thread")
    bid = entry.get("blind_id")
    if tid and bid and _is_cancelled_round_in_thread(home, tid, bid):
        return cleanup_sealed_round(home, bid)
    return False


def active_blind_session(home, session_id: str, *, now: float | None = None) -> dict | None:
    """Return active blind entry for ``session_id``, failing closed while a round is collecting."""
    if not isinstance(session_id, str) or not session_id:
        return None
    now_ts = time.time() if now is None else float(now)
    table, corrupt = _load_active_sessions_strict(home)
    if corrupt:
        # Fail closed when blind_active_sessions.json is corrupted/rejected and any blind index,
        # submission, draft, registry, or unverified storage artifact still exists on disk
        # (including during collecting before the first sealed_index is written).
        if _any_blind_protection_artifact_present(home):
            return {
                "project": "",
                "thread": "",
                "blind_id": "corrupt_fail_closed",
                "agent": "",
                "scope": "review",
                "expires_at": now_ts + DEFAULT_SESSION_TTL_SECONDS,
            }
        return None
    entry = table.get(session_id)
    if not isinstance(entry, dict):
        return None
    tid = entry.get("thread")
    bid = entry.get("blind_id")
    reveal_status = _thread_reveal_status(home, tid, bid)
    if reveal_status == "revealed":
        clear_blind_active(home, blind_id=bid)
        return None
    if float(entry.get("expires_at", 0)) <= now_ts:
        if reveal_status == "collecting":
            # Round is still collecting past TTL (e.g. >2h review): keep isolation active and renew TTL.
            renewed = dict(entry, expires_at=now_ts + DEFAULT_SESSION_TTL_SECONDS)
            table[session_id] = renewed
            try:
                _write_json_private_atomic(blind_active_sessions_path(home), table)
            except OSError:
                pass
            return renewed
        clear_blind_active(home, session_id=session_id)
        return None
    return entry


def _strip_win_extended_prefix(value: str) -> str:
    text = value.replace("\\", "/")
    if text.startswith("//?/UNC/") or text.startswith("//?/unc/"):
        return "//" + text[8:]
    if text.startswith("//?/"):
        return text[4:]
    return text


def _norm_case(value: str) -> str:
    text = _strip_win_extended_prefix(value)
    return text.casefold() if os.name == "nt" else text


def _path_is_within(candidate: Path, root: Path) -> bool:
    try:
        cand_res = _norm_case(str(candidate.resolve(strict=False)))
        root_res = _norm_case(str(root.resolve(strict=False)))
        if cand_res == root_res or cand_res.startswith(root_res.rstrip("/") + "/"):
            return True
    except (OSError, RuntimeError, ValueError):
        pass
    cand_abs = _norm_case(os.path.abspath(str(candidate)))
    root_abs = _norm_case(os.path.abspath(str(root)))
    return cand_abs == root_abs or cand_abs.startswith(root_abs.rstrip("/") + "/")


def _extract_strings(value, out: list[tuple[str, str]], key: str = "") -> None:
    if isinstance(value, str):
        if value.strip():
            out.append((key.lower(), value))
    elif isinstance(value, dict):
        for k, v in value.items():
            _extract_strings(v, out, str(k))
    elif isinstance(value, (list, tuple)):
        for item in value:
            _extract_strings(item, out, key)


def _extract_file_url_path(value: str) -> str | None:
    """Convert a ``file://`` URI into a local filesystem path string, or return None."""
    text = (value or "").strip().strip("\"'")
    if not text.lower().startswith("file://"):
        return None
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    if parsed.scheme.lower() != "file":
        return None
    raw_path = unquote(parsed.path or "")
    if parsed.netloc and parsed.netloc.lower() not in ("", "localhost"):
        # UNC file://server/share/path -> //server/share/path
        raw_path = f"//{parsed.netloc}{raw_path}"
    elif re.match(r"^/[A-Za-z]:/", raw_path):
        # Windows file:///C:/... -> C:/...
        raw_path = raw_path[1:]
    return raw_path or None


def _split_shell_tokens(command: str) -> list[str]:
    """Split a shell command into unquoted tokens while preserving Windows backslashes."""
    try:
        raw_tokens = shlex.split(command, posix=False)
    except ValueError:
        raw_tokens = re.findall(r'"[^"]*"|\'[^\']*\'|\S+', command)
    out: list[str] = []
    for tok in raw_tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
            out.append(tok[1:-1])
        else:
            out.append(tok)
    return out


def _normalize_flag_token(tok: str) -> str:
    """Normalize shell quote concatenation & backslash escapes in tokens (e.g. ``--''by``, ``--"by"``, ``--b\\y`` -> ``--by``)."""
    if not isinstance(tok, str) or not tok:
        return ""
    cleaned = tok.replace("'", "").replace('"', "")
    if "\\" not in cleaned:
        return cleaned
    if re.match(r"^[A-Za-z]:[/\\]", cleaned) or cleaned.startswith("\\\\"):
        return cleaned
    if re.search(r"[/\\]traodoi\.(?:py|exe)\Z", cleaned, re.IGNORECASE):
        return cleaned
    return re.sub(r"\\([A-Za-z0-9_=-])", r"\1", cleaned)


def _abbreviated_sensitive_flag(flag_cf: str) -> str | None:
    """Return canonical flag name if ``flag_cf`` abbreviates --by/--from/--as/--agent."""
    flag_cf = _normalize_flag_token(flag_cf).casefold()
    if not flag_cf.startswith("--") or len(flag_cf) < 3:
        return None
    for canon in ("--by", "--from", "--as", "--agent"):
        if canon.startswith(flag_cf) and flag_cf != canon:
            return canon
    return None


def _shell_scan_words(command: str) -> list[str]:
    """Extract normalized words via both contiguous shell-unquoting (catches ``--''by``) and quote-splitting (catches ``-O"python``)."""
    if not isinstance(command, str) or not command:
        return []
    out: list[str] = []
    # Pass 1: contiguous shell words (do NOT split on quotes inside a word so `--''by` / `-""-by` stay one token).
    for raw in re.findall(r"[^\s,()\[\]{};|&<>`\r\n]+", command):
        norm = _normalize_flag_token(raw)
        if norm:
            out.append(norm)
    # Pass 2: quote-delimited words (catches tokens glued after a quote like `-O"python` or `--ope="python`).
    for raw in re.findall(r"[^\s\"',()\[\]{}@`;&|<>=]+", command):
        norm = _normalize_flag_token(raw)
        if norm:
            out.append(norm)
    return out


def _contains_interpreter_or_shell_token(command: str) -> bool:
    """Return True if any token anywhere in ``command`` names a Python interpreter or shell/launcher (with or without .exe/.com/.bat/.cmd)."""
    for word in _shell_scan_words(command):
        base = Path(_strip_win_extended_prefix(word)).name.casefold()
        if not base:
            continue
        stem = _EXEC_EXT_RE.sub("", base)
        if _PYTHON_BIN_RE.fullmatch(base) or stem in _SHELL_OR_INTERPRETER_STEMS:
            return True
    return False


def _git_segment_is_readonly(toks: list[str]) -> bool:
    """Strict allowlist for read-only git segments (exact global flags, subcommand, and subcommand flags)."""
    git_subcmd = None
    idx = 1
    # 1. Global options before subcommand: ONLY `-C <dir>`, `--no-pager`, `--no-optional-locks`.
    while idx < len(toks):
        t = toks[idx]
        if t == "-C":
            if idx + 1 >= len(toks):
                return False
            idx += 2
            continue
        if t in _GIT_ALLOWED_GLOBAL_FLAGS:
            idx += 1
            continue
        if t.startswith("-"):
            return False
        git_subcmd = t.casefold()
        idx += 1
        break
    if git_subcmd not in _READONLY_GIT_SUBCOMMANDS:
        return False
    # 2. Subcommand flags before `--` (after `--`, tokens are pathspecs).
    after_dd = False
    while idx < len(toks):
        t = toks[idx]
        if after_dd:
            idx += 1
            continue
        if t == "--":
            after_dd = True
            idx += 1
            continue
        if t.startswith("--"):
            fp = t.casefold().split("=", 1)[0]
            if fp not in _GIT_ALLOWED_LONG_FLAGS:
                return False
            idx += 1
            continue
        if t.startswith("-") and len(t) > 1:
            if t in _GIT_ALLOWED_SHORT_FLAGS:
                if t in _GIT_VALUE_SHORT_FLAGS:
                    if idx + 1 >= len(toks):
                        return False
                    idx += 2
                    continue
                if t == "-n" and git_subcmd in ("log", "rev-list", "shortlog") and idx + 1 < len(toks) and toks[idx + 1].isdigit():
                    idx += 2
                    continue
                idx += 1
                continue
            if _GIT_SAFE_COUNT_FLAG_RE.fullmatch(t) or _GIT_SAFE_SHORT_BUNDLE_RE.fullmatch(t):
                idx += 1
                continue
            return False
        idx += 1
    return True


def _sed_segment_is_readonly(toks: list[str]) -> bool:
    """Strict allowlist for read-only sed segments (exact flags + pure line-printing expressions only)."""
    saw_explicit_e = False
    exprs: list[str] = []
    idx = 1
    while idx < len(toks):
        t = toks[idx]
        if t == "--":
            idx += 1
            break
        if t.startswith("-") and len(t) > 1:
            if t in ("-e", "--expression"):
                saw_explicit_e = True
                if idx + 1 >= len(toks):
                    return False
                exprs.append(toks[idx + 1])
                idx += 2
                continue
            if t.startswith("--expression="):
                saw_explicit_e = True
                exprs.append(t.split("=", 1)[1])
                idx += 1
                continue
            if t in _SED_ALLOWED_FLAGS:
                idx += 1
                continue
            # Reject ALL bundled or unknown flags (`-ne`, `-nE`, `-i`, `-f`, `--ex=`, `--expr`, etc.).
            return False
        if not saw_explicit_e and not exprs:
            exprs.append(t)
        idx += 1
    return bool(exprs) and all(_SED_SAFE_PRINT_EXPR_RE.fullmatch(expr) for expr in exprs)


def _grep_segment_is_readonly(toks: list[str]) -> bool:
    """Strict allowlist for read-only grep/egrep/fgrep/rg segments (rejects --pre, -f, etc.)."""
    after_dd = False
    idx = 1
    while idx < len(toks):
        t = toks[idx]
        if after_dd:
            idx += 1
            continue
        if t == "--":
            after_dd = True
            idx += 1
            continue
        if t.startswith("--"):
            fp = t.casefold().split("=", 1)[0]
            if fp not in _GREP_ALLOWED_LONG_FLAGS:
                return False
            idx += 1
            continue
        if t.startswith("-") and len(t) > 1:
            if t in _GREP_ALLOWED_SHORT_FLAGS:
                if t in _GREP_VALUE_SHORT_FLAGS:
                    if idx + 1 >= len(toks):
                        return False
                    idx += 2
                    continue
                idx += 1
                continue
            if _GREP_SAFE_COUNT_FLAG_RE.fullmatch(t) or _GREP_SAFE_SHORT_BUNDLE_RE.fullmatch(t):
                idx += 1
                continue
            return False
        idx += 1
    return True


def _extract_traodoi_cli_rest(tokens: list[str]) -> list[str] | None:
    """If ``tokens`` invokes TraoDoi CLI directly or via Python, return remaining args; else None."""
    if not tokens:
        return None
    start = 0
    while start < len(tokens) and (
        tokens[start] == "&"
        or (
            "=" in tokens[start]
            and not tokens[start].startswith("-")
            and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tokens[start])
        )
    ):
        start += 1
    if start >= len(tokens):
        return None
    toks = tokens[start:]
    first_name = Path(_strip_win_extended_prefix(toks[0])).name.casefold()
    if first_name in _TRAODOI_BIN_NAMES:
        return toks[1:]
    if _PYTHON_BIN_RE.fullmatch(first_name):
        idx = 1
        while idx < len(toks):
            t = toks[idx]
            if t == "-m":
                if idx + 1 < len(toks) and toks[idx + 1].casefold() == "traodoi":
                    return toks[idx + 2 :]
                return None
            if t == "-c":
                return None
            if t in ("-X", "-W"):
                idx += 2
                continue
            if t.startswith("-"):
                idx += 1
                continue
            break
        if idx < len(toks):
            script_name = Path(_strip_win_extended_prefix(toks[idx])).name.casefold()
            if script_name == "traodoi.py":
                return toks[idx + 1 :]
    return None


def _has_embedded_traodoi_invocation(command: str) -> bool:
    """Return True if ``command`` contains a TraoDoi CLI invocation with a blocked subcommand or sensitive flag."""
    words = [
        _normalize_flag_token(w)
        for w in re.findall(r"[^\s,()\[\]{};|&<>`\r\n]+", command or "")
        if _normalize_flag_token(w)
    ]
    quote_words = [
        _normalize_flag_token(w)
        for w in re.findall(r"[^\s\"',()\[\]{}@`;&|<>]+", command or "")
        if _normalize_flag_token(w)
    ]
    for wlist in (words, quote_words):
        for idx, w in enumerate(wlist):
            w_cf = w.casefold()
            base = Path(_strip_win_extended_prefix(w)).name.casefold()
            is_cli = base in _TRAODOI_BIN_NAMES or (
                idx > 0 and wlist[idx - 1].casefold() == "-m" and w_cf == "traodoi"
            )
            if not is_cli:
                continue
            # Inspect tokens following the TraoDoi binary/module mention.
            j = idx + 1
            seen_subcmd = False
            while j < len(wlist):
                nxt = wlist[j]
                nxt_cf = nxt.casefold()
                flag_part = nxt_cf.split("=", 1)[0] if nxt_cf.startswith("--") else nxt_cf
                if flag_part in ("--by", "--from", "--as", "--agent") or _abbreviated_sensitive_flag(flag_part) is not None:
                    return True
                if nxt_cf == "--home":
                    j += 2
                    continue
                if nxt_cf.startswith("--home="):
                    j += 1
                    continue
                if not seen_subcmd and not nxt.startswith("-"):
                    seen_subcmd = True
                    if nxt_cf in _BLOCKED_TRAODOI_SUBCOMMANDS:
                        return True
                j += 1
    return False


def _is_readonly_repo_command(command: str) -> bool:
    """Return True iff every shell segment is an allowlisted read-only repo tool with no exec/sensitive flags."""
    if not isinstance(command, str) or not command.strip():
        return False
    # Never exempt command substitution, subshells, I/O redirection (`<`/`>`),
    # any interpreter/shell word anywhere in the command, or embedded TraoDoi CLI invocations.
    if re.search(r"\$\(|`|^\s*\(|[<>]", command):
        return False
    if _contains_interpreter_or_shell_token(command):
        return False
    if _has_embedded_traodoi_invocation(command):
        return False
    segments = [seg.strip() for seg in re.split(r"(?:&&|\|\||[;|&|\r\n])", command) if seg.strip()]
    if not segments:
        return False
    for seg in segments:
        toks = _split_shell_tokens(seg)
        if not toks:
            return False
        first_name = Path(_strip_win_extended_prefix(toks[0])).name.casefold()
        if first_name not in _READONLY_REPO_TOOLS:
            return False
        if first_name in ("git", "git.exe"):
            if not _git_segment_is_readonly(toks):
                return False
        elif first_name in ("sed", "sed.exe"):
            if not _sed_segment_is_readonly(toks):
                return False
        elif first_name in ("grep", "grep.exe", "egrep", "fgrep", "rg", "rg.exe"):
            if not _grep_segment_is_readonly(toks):
                return False
    # Never exempt commands containing sensitive TraoDoi identity/owner flags (exact, abbreviated, escaped, or quote-split).
    for norm_tok in _shell_scan_words(command):
        tok_cf = norm_tok.casefold()
        flag_part = tok_cf.split("=", 1)[0] if tok_cf.startswith("--") else tok_cf
        if flag_part in ("--by", "--from", "--as", "--agent") or _abbreviated_sensitive_flag(flag_part) is not None:
            return False
    return True


def _inspect_wrapped_traodoi_command(
    command: str,
    *,
    session_agent: str | None = None,
) -> str | None:
    """Fail-closed fallback for wrapped/indirect TraoDoi CLI calls (cmd /c, powershell, bash -c, sed/git, Start-Process, etc.)."""
    if not isinstance(command, str) or not _TRAODOI_CLI_MENTION_RE.search(command):
        return None
    if _is_readonly_repo_command(command):
        return None
    expected_agent_cf = (session_agent or "").strip().casefold()
    # Scan both contiguous shell-unquoted words (catches `--''by`, `-"by"`) and quote-split words (catches `-O"python`).
    word_lists = (
        [_normalize_flag_token(w) for w in re.findall(r"[^\s,()\[\]{};|&<>`\r\n]+", command) if _normalize_flag_token(w)],
        [_normalize_flag_token(w) for w in re.findall(r"[^\s\"',()\[\]{}@`;&|<>]+", command) if _normalize_flag_token(w)],
    )
    for words in word_lists:
        i = 0
        while i < len(words):
            tok = words[i]
            tok_cf = tok.casefold()
            flag_part = tok_cf.split("=", 1)[0] if tok_cf.startswith("--") else tok_cf
            if flag_part == "--by":
                return "traodoi --by (owner-only)"
            abbrev = _abbreviated_sensitive_flag(flag_part)
            if abbrev is not None:
                return f"traodoi abbreviated flag ({flag_part} -> {abbrev})"
            if tok_cf in _AGENT_IDENTITY_FLAGS:
                if i + 1 >= len(words):
                    return f"traodoi incomplete {tok_cf}"
                ident_cf = words[i + 1].strip().casefold()
                if ident_cf == "user":
                    return "traodoi --from user (owner-only)"
                if expected_agent_cf and ident_cf != expected_agent_cf:
                    return f"traodoi cross-agent ({ident_cf})"
                i += 2
                continue
            if any(tok_cf.startswith(f + "=") for f in _AGENT_IDENTITY_FLAGS):
                ident_cf = tok.split("=", 1)[1].strip().casefold()
                if ident_cf == "user":
                    return "traodoi --from user (owner-only)"
                if expected_agent_cf and ident_cf != expected_agent_cf:
                    return f"traodoi cross-agent ({ident_cf})"
                i += 1
                continue
            if tok_cf in _BLOCKED_TRAODOI_SUBCOMMANDS:
                return f"traodoi {tok_cf}"
            i += 1
    return None


def _inspect_traodoi_cli_segment(
    rest: list[str],
    *,
    session_agent: str | None = None,
) -> str | None:
    """Return deny reason if a TraoDoi CLI arg vector uses blocked subcommand, owner flag, abbrev, or cross-agent."""
    expected_agent_cf = (session_agent or "").strip().casefold()
    subcmd = None
    i = 0
    while i < len(rest):
        tok = _normalize_flag_token(rest[i])
        tok_cf = tok.casefold()
        flag_part = tok_cf.split("=", 1)[0] if tok_cf.startswith("--") else tok_cf
        if flag_part == "--by":
            return "traodoi --by (owner-only)"
        abbrev = _abbreviated_sensitive_flag(flag_part)
        if abbrev is not None:
            return f"traodoi abbreviated flag ({flag_part} -> {abbrev})"
        if tok_cf in _AGENT_IDENTITY_FLAGS:
            if i + 1 >= len(rest):
                return f"traodoi incomplete {tok_cf}"
            ident_cf = _normalize_flag_token(rest[i + 1]).strip().casefold()
            if ident_cf == "user":
                return "traodoi --from user (owner-only)"
            if expected_agent_cf and ident_cf != expected_agent_cf:
                return f"traodoi cross-agent ({ident_cf})"
            i += 2
            continue
        if any(tok_cf.startswith(f + "=") for f in _AGENT_IDENTITY_FLAGS):
            ident_cf = tok.split("=", 1)[1].strip().casefold()
            if ident_cf == "user":
                return "traodoi --from user (owner-only)"
            if expected_agent_cf and ident_cf != expected_agent_cf:
                return f"traodoi cross-agent ({ident_cf})"
            i += 1
            continue
        if tok_cf == "--home":
            i += 2
            continue
        if tok_cf.startswith("--home="):
            i += 1
            continue
        if subcmd is None and not tok.startswith("-"):
            subcmd = tok_cf
            i += 1
            continue
        i += 1
    if subcmd in _BLOCKED_TRAODOI_SUBCOMMANDS:
        return f"traodoi {subcmd}"
    return None


def _is_clean_traodoi_cli_command(
    command: str,
    home: Path,
    *,
    own_sealed_dir: Path | None = None,
    session_agent: str | None = None,
) -> bool:
    """Return True iff ``command`` is a single clean TraoDoi CLI call (no chaining/pipes/protected targets)."""
    if not isinstance(command, str):
        return False
    raw = command.strip()
    if not raw or _SHELL_CHAIN_RE.search(raw):
        return False
    tokens = _split_shell_tokens(raw)
    if not tokens:
        return False
    check_toks = tokens[1:] if tokens[0] == "&" else tokens
    for tok in check_toks:
        if tok in ("&&", "||", ";", "|", "&", ">", ">>", "<", "<<", "2>&1", "1>&2") or (
            any(ch in tok for ch in (";", "|", "`", "\n", "\r", ">", "<"))
        ):
            return False
    rest = _extract_traodoi_cli_rest(tokens)
    if rest is None:
        return False
    if _inspect_traodoi_cli_segment(rest, session_agent=session_agent) is not None:
        return False

    # Walk rest to locate the subcommand (allowing leading `--home <dir>`).
    subcmd = None
    arg_pairs: list[tuple[str | None, str]] = []
    expected_agent_cf = (session_agent or "").strip().casefold()
    i = 0
    while i < len(rest):
        tok = rest[i]
        tok_cf = tok.casefold()
        flag_part = tok_cf.split("=", 1)[0] if tok_cf.startswith("--") else tok_cf
        if flag_part == "--by" or _abbreviated_sensitive_flag(flag_part) is not None:
            return False
        if tok_cf in _AGENT_IDENTITY_FLAGS:
            if i + 1 >= len(rest):
                return False
            ident = rest[i + 1]
            ident_cf = ident.strip().casefold()
            if ident_cf == "user":
                return False
            if expected_agent_cf and ident_cf != expected_agent_cf:
                return False
            arg_pairs.append((tok_cf, ident))
            i += 2
            continue
        if any(tok_cf.startswith(f + "=") for f in _AGENT_IDENTITY_FLAGS):
            flag_part, ident = tok.split("=", 1)
            ident_cf = ident.strip().casefold()
            if ident_cf == "user":
                return False
            if expected_agent_cf and ident_cf != expected_agent_cf:
                return False
            arg_pairs.append((flag_part.casefold(), ident))
            i += 1
            continue
        if tok_cf == "--home":
            if i + 1 >= len(rest):
                return False
            arg_pairs.append(("--home", rest[i + 1]))
            i += 2
            continue
        if tok_cf.startswith("--home="):
            arg_pairs.append(("--home", tok.split("=", 1)[1]))
            i += 1
            continue
        if subcmd is None and not tok.startswith("-"):
            subcmd = tok_cf
            i += 1
            continue
        arg_pairs.append((None, tok))
        i += 1

    if subcmd not in _SAFE_TRAODOI_SUBCOMMANDS:
        return False

    protected_roots = [(sub, home / sub) for sub in _PROTECTED_SUBDIRS]
    active_sessions_file = blind_active_sessions_path(home)
    for flag, val in arg_pairs:
        norm_val = _norm_case(val)
        if flag == "--home":
            # `--home` itself may point to TRAODOI_HOME, never inside a protected subdir.
            try:
                hp = Path(_strip_win_extended_prefix(val)).expanduser()
            except (OSError, ValueError):
                return False
            for _sub, root in protected_roots:
                if _path_is_within(hp, root):
                    return False
            continue
        if ".jsonl" in norm_val or "blind_active_sessions" in norm_val:
            return False
        if any(seg in norm_val for seg in ("sealed_submissions", "sealed_index", "audit_replies", "/threads/", "/threads", "attachments")):
            return False
        # Inspect path-like args to ensure they do not target protected subdirs (except own_sealed_dir).
        if "/" in val or "\\" in val or val.lower().startswith("file://"):
            decoded = _extract_file_url_path(val) or _strip_win_extended_prefix(val)
            try:
                p = Path(decoded).expanduser()
            except (OSError, ValueError):
                continue
            if _path_is_within(p, active_sessions_file):
                return False
            for sub, root in protected_roots:
                if _path_is_within(p, root):
                    if sub == "sealed_drafts" and own_sealed_dir is not None and _path_is_within(p, own_sealed_dir):
                        continue
                    return False
    return True


def _resolve_shell_path_token(raw_token: str, cwd: str | None = None) -> Path | None:
    """Resolve a path-like shell token (including ~ / %USERPROFILE% / file:// / wildcards)."""
    text = (raw_token or "").strip().strip("\"'")
    if not text:
        return None
    file_url = _extract_file_url_path(text)
    if file_url is not None:
        text = file_url
    else:
        text = _strip_win_extended_prefix(text)
    # Expand common user-home shell variables before path resolution
    user_home = str(Path.home())
    text = re.sub(
        r"^(?:\$env:userprofile|%userprofile%|\$home)(?=$|[/\\])",
        lambda _m: user_home,
        text,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"[*?].*$", "", text).strip().strip("\"'")
    if not cleaned:
        return None
    # Strip trailing separator unless it's a root like "/" or "C:/"
    if len(cleaned) > 3 and cleaned.endswith(("/", "\\")):
        cleaned = cleaned.rstrip("/\\")
    try:
        p = Path(cleaned).expanduser()
        if not p.is_absolute():
            if not cwd:
                return None
            p = Path(cwd) / p
        return p
    except (OSError, ValueError):
        return None


def _command_references_protected(
    command: str,
    home: Path,
    cwd: str | None = None,
    *,
    own_sealed_dir: Path | None = None,
    session_agent: str | None = None,
) -> str | None:
    """Inspect a shell command for any attempt to read protected TraoDoi directories or home root."""
    if _is_clean_traodoi_cli_command(
        command, home, own_sealed_dir=own_sealed_dir, session_agent=session_agent
    ):
        return None

    cmd_norm = _norm_case(command)
    home_norm = _norm_case(str(home.resolve(strict=False))).rstrip("/")
    home_abs = _norm_case(os.path.abspath(str(home))).rstrip("/")
    home_names = {h for h in (home_norm, home_abs) if h}

    # Block owner-only, reveal-triggering, history-dump, abbreviated-flag, or cross-agent
    # TraoDoi CLI invocations while blind-active (direct segments + wrapped/indirect fallback
    # so cmd /c, powershell -Command, bash -c, env, timeout, $(...), Start-Process, and
    # `python -m traodoi` cannot bypass isolation, while read-only repo tools like
    # `grep -n allow traodoi.py` or `git show HEAD:traodoi.py` remain allowed).
    for seg in re.split(r"(?:&&|\|\||[;|&|\r\n])", command or ""):
        seg_tokens = _split_shell_tokens(seg.strip())
        rest = _extract_traodoi_cli_rest(seg_tokens)
        if rest is not None:
            cli_hit = _inspect_traodoi_cli_segment(rest, session_agent=session_agent)
            if cli_hit:
                return cli_hit
    wrapped_hit = _inspect_wrapped_traodoi_command(command or "", session_agent=session_agent)
    if wrapped_hit:
        return wrapped_hit

    for sub in _PROTECTED_SUBDIRS:
        if sub in ("sealed_submissions", "sealed_index", "audit_replies", "antigravity_drafts", "sealed_drafts", "attachments"):
            if sub in cmd_norm:
                return sub
        else:
            # "threads": block explicit home/threads or .traodoi/threads or threads/*.jsonl
            for hn in home_names:
                if f"{hn}/{sub}" in cmd_norm:
                    return f"{sub}/"
            if re.search(r"(?:\.traodoi|traodoi_home)[^\"'\s]*[/\\]threads(?:\b|[/\\])", command, re.IGNORECASE):
                return "threads/"
            if ".jsonl" in cmd_norm and "threads" in cmd_norm:
                return "threads/*.jsonl"
            if cwd:
                try:
                    cwd_path = Path(cwd)
                    if _path_is_within(cwd_path, home) or _path_is_within(cwd_path, home / "threads"):
                        if re.search(r"(?:^|[\s\"'/\\])threads(?:$|[\s\"'/\\])", command, re.IGNORECASE) or (
                            ".jsonl" in cmd_norm
                            and not any(safe in cmd_norm for safe in _SAFE_HOME_DIAGNOSTIC_FILES)
                        ):
                            return "threads/"
                except (OSError, ValueError):
                    pass

    # Block any non-TraoDoi shell command targeting TRAODOI_HOME root (including recursive searches
    # like `grep -rn <home>`, `Get-ChildItem -Recurse <home>`, or home path aliases ~/.traodoi,
    # %USERPROFILE%\.traodoi, $env:USERPROFILE\.traodoi), except non-recursive reads of explicitly
    # allowlisted diagnostic files (e.g. hook-diagnostics.jsonl).
    is_recursive_shell = bool(_RECURSIVE_SHELL_RE.search(command))
    mentions_home = any(hn in cmd_norm for hn in home_names) or bool(
        re.search(
            r"(?:~|\$home|%userprofile%|\$env:userprofile|\$traodoi_home|%traodoi_home%)[/\\]?\.traodoi\b",
            command,
            re.IGNORECASE,
        )
        or re.search(r"(?:^|[\s\"'/\\])\.traodoi(?:$|[\s\"'/\\])", command, re.IGNORECASE)
    )
    if mentions_home:
        targets_only_safe_diag = (
            not is_recursive_shell
            and any(safe in cmd_norm for safe in _SAFE_HOME_DIAGNOSTIC_FILES)
            and not any(sub in cmd_norm for sub in _PROTECTED_SUBDIRS)
            and "*" not in command
            and "?" not in command
        )
        if not targets_only_safe_diag:
            return "TRAODOI_HOME/"

    # Block recursive shell searches rooted at TRAODOI_HOME or any ANCESTOR of TRAODOI_HOME
    # (e.g. `grep -rn CANARY <parent>`, `Get-ChildItem -Recurse <parent>`, `findstr /s <parent>\*`, `rg <parent>`).
    if is_recursive_shell:
        tokens = _split_shell_tokens(command)
        explicit_path_seen = False
        for tok in tokens[1:]:
            if not tok or tok.startswith("-") or (len(tok) == 2 and tok.startswith("/")):
                continue
            looks_like_path = (
                "/" in tok
                or "\\" in tok
                or tok in (".", "..", "~")
                or tok.startswith(("~/", "~\\", "$HOME", "$home", "%USERPROFILE%", "$env:USERPROFILE"))
                or tok.lower().startswith("file://")
            )
            if not looks_like_path:
                continue
            explicit_path_seen = True
            p = _resolve_shell_path_token(tok, cwd=cwd)
            if p is not None and _path_is_within(home, p):
                return "ancestor_of_TRAODOI_HOME"
        if not explicit_path_seen and cwd:
            try:
                if _path_is_within(home, Path(cwd)):
                    return "ancestor_of_TRAODOI_HOME"
            except (OSError, ValueError):
                pass

    return None


def is_blind_read_blocked(
    home,
    session_id: str,
    *,
    tool_name: str = "",
    tool_input=None,
    target_path: str | None = None,
    command_line: str | None = None,
    cwd: str | None = None,
    own_draft_paths: tuple[str, ...] = (),
    now: float | None = None,
) -> tuple[bool, str]:
    """Return ``(True, reason)`` if a PreToolUse invocation violates blind isolation."""
    entry = active_blind_session(home, session_id, now=now)
    if entry is None:
        return False, ""
    home_path = Path(home)
    bid = entry.get("blind_id", "")
    own_allowed = set()
    for p in own_draft_paths or ():
        if p:
            try:
                own_allowed.add(_norm_case(str(Path(p).resolve(strict=False))))
            except (OSError, ValueError):
                own_allowed.add(_norm_case(os.path.abspath(str(p))))

    agent = entry.get("agent", "")
    if bid and agent and bid != "corrupt_fail_closed":
        own_sealed_dir = sealed_drafts_dir(home_path, json.dumps([bid, agent, session_id], ensure_ascii=True))
    else:
        own_sealed_dir = None

    tool_lower = (tool_name or "").strip().lower()
    is_write_tool = tool_lower in ("write", "write_file", "edit", "edit_file", "replace_file_content", "multi_replace_file_content")
    is_search_or_dir_tool = (
        tool_lower in ("grep", "grep_search", "glob", "find", "find_by_name", "find_all_references", "list_dir", "list_directory", "code_search", "ls")
        or any(tok in tool_lower for tok in _SEARCH_TOOL_TOKENS)
    )

    fields: list[tuple[str, str]] = []
    if target_path:
        fields.append(("path", str(target_path)))
    if command_line:
        fields.append(("command", str(command_line)))
    if tool_input is not None:
        _extract_strings(tool_input, fields)

    protected_roots = [(sub, home_path / sub) for sub in _PROTECTED_SUBDIRS]
    home_norm_res = _norm_case(str(home_path.resolve(strict=False))).rstrip("/")

    for key, raw_val in fields:
        # 1. Shell command inspection
        is_shell_field = (
            tool_lower in _SHELL_TOOL_NAMES
            or key in ("command", "commandline", "cmd", "script")
            or (tool_lower == "send_command_input" and key == "input")
        )
        if is_shell_field:
            # Clean, unchained TraoDoi CLI calls (`join`/`report`/`post`/`ack`) for the same
            # agent pass both shell and token checks so blind reviewers can always submit.
            if _is_clean_traodoi_cli_command(
                raw_val, home_path, own_sealed_dir=own_sealed_dir, session_agent=agent
            ):
                continue
            hit = _command_references_protected(
                raw_val, home_path, cwd=cwd, own_sealed_dir=own_sealed_dir, session_agent=agent
            )
            if hit:
                return (
                    True,
                    f"TRAODOI_BLIND_ISOLATION: Phiên đang Rà Mù (blind_id={bid}); "
                    f"cấm lệnh shell chạm vùng niêm phong/kênh ({hit}) trước khi có blind_reveal_v1.",
                )

        # 2. Path / file:// URL / glob / directory inspection
        candidate_texts = [raw_val]
        for token in re.findall(r"[^\s\"'<>|]+", raw_val):
            if (
                "/" in token
                or "\\" in token
                or token.endswith(".jsonl")
                or token.endswith(".json")
                or token.lower().startswith("file://")
            ):
                candidate_texts.append(token)
        for text in candidate_texts:
            file_url_decoded = _extract_file_url_path(text)
            if file_url_decoded is not None:
                unprefixed = _strip_win_extended_prefix(file_url_decoded)
            else:
                unprefixed = _strip_win_extended_prefix(text.strip().strip("\"'"))
            cleaned = re.sub(r"[*?].*$", "", unprefixed).strip().strip("\"'")
            if not cleaned:
                continue
            try:
                p = Path(cleaned).expanduser()
                if not p.is_absolute() and cwd:
                    p = Path(cwd) / p
            except (OSError, ValueError):
                continue
            p_norm = _norm_case(str(p.resolve(strict=False))).rstrip("/")
            if is_write_tool and p_norm in own_allowed:
                continue
            if is_write_tool and own_sealed_dir is not None and _path_is_within(p, own_sealed_dir):
                continue
            # Block direct target on TRAODOI_HOME root itself, or any recursive/directory search
            # starting at an ancestor of TRAODOI_HOME (e.g. Grep/start_search path=<home> or parent).
            if not is_write_tool:
                if p_norm == home_norm_res or (is_search_or_dir_tool and _path_is_within(home_path, p)):
                    return (
                        True,
                        f"TRAODOI_BLIND_ISOLATION: Phiên đang Rà Mù (blind_id={bid}); "
                        "cấm tìm kiếm/liệt kê từ gốc TRAODOI_HOME hoặc thư mục cha trước khi có blind_reveal_v1.",
                    )
            for sub, root in protected_roots:
                if _path_is_within(p, root):
                    if sub == "sealed_drafts" and own_sealed_dir is not None and _path_is_within(p, own_sealed_dir):
                        continue
                    return (
                        True,
                        f"TRAODOI_BLIND_ISOLATION: Phiên đang Rà Mù (blind_id={bid}); "
                        f"cấm truy cập {sub}/ trước khi mở niêm phong (blind_reveal_v1).",
                    )
            if _path_is_within(p, blind_active_sessions_path(home_path)):
                return (
                    True,
                    f"TRAODOI_BLIND_ISOLATION: Phiên đang Rà Mù (blind_id={bid}); "
                    "cấm đọc/sửa blind_active_sessions.json.",
                )
    return False, ""


def _read_sealed_index(home, blind_id: str) -> dict:
    path, ok = _verify_sealed_index_location(home, blind_id, allow_missing_parent=True)
    if not ok or path is None:
        raise BlindIntegrityError(
            f"Thư mục hoặc tệp sealed_index không hợp lệ / là liên kết ngoài phạm vi ({blind_id})."
        )
    if not path.exists():
        return {}
    if not _is_safe_regular_single_link_file(path, expected_parent=path.parent):
        raise BlindIntegrityError(
            f"Tệp sealed_index không phải tệp thường đơn liên kết ({blind_id})."
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise BlindIntegrityError(f"sealed_index hỏng cho blind_id={blind_id}")
        return data
    except (OSError, ValueError) as exc:
        raise BlindIntegrityError(f"Không đọc được sealed_index cho blind_id={blind_id}: {exc}") from exc


def seal_submission(
    home,
    thread_path,
    events,
    blind_round: dict,
    agent: str,
    event_payload: dict,
    *,
    append_fn,
    at: str | None = None,
) -> tuple[dict, bool]:
    """Seal an agent's submission on disk and append ONLY ``blind_commit_v1``.

    Caller MUST hold the thread write lock (``_thread_write_transaction``).
    Returns ``(commit_event, all_committed_now)``.
    """
    if not isinstance(blind_round, dict) or blind_round.get("phase") != "collecting":
        raise BlindError("Đợt rà mù không còn ở pha nộp kín (collecting).")
    if agent not in blind_round.get("expected_agents", ()):
        raise BlindError(f"Agent '{agent}' không nằm trong danh sách chờ nộp kín của đợt này.")

    bid = blind_round["blind_id"]
    if agent in blind_round.get("commits", {}):
        raise BlindDuplicateCommitError(
            f"Agent '{agent}' đã nộp kín trong đợt blind_id={bid}; từ chối nộp trùng."
        )
    payload_copy = json.loads(json.dumps(event_payload, ensure_ascii=False))
    payload_sha = compute_payload_sha256(payload_copy)

    home_res = _resolve_home_dir(home)
    index = _read_sealed_index(home, bid)
    if agent in index:
        # Crash recovery: a prior seal_submission wrote sealed_index before failing to append
        # blind_commit_v1 to the thread JSONL. Verify the persisted sealed record; if it matches
        # this retry payload, finish appending the single missing blind_commit_v1 receipt cleanly.
        idx_entry = index.get(agent)
        filename = idx_entry.get("file") if isinstance(idx_entry, dict) else None
        idx_sha = idx_entry.get("payload_sha256") if isinstance(idx_entry, dict) else None
        sub_dir_rec = sealed_submissions_dir(home, bid)
        sealed_path = (
            sub_dir_rec / filename
            if (
                isinstance(filename, str)
                and _SEALED_FILENAME_RE.fullmatch(filename)
                and _is_real_dir_within(sub_dir_rec.parent, home_res)
                and _is_real_dir_within(sub_dir_rec, sub_dir_rec.parent)
            )
            else None
        )
        if (
            sealed_path is not None
            and _is_safe_regular_single_link_file(sealed_path, expected_parent=sub_dir_rec)
            and isinstance(idx_sha, str)
            and _SHA256_RE.fullmatch(idx_sha)
        ):
            try:
                existing_rec = json.loads(sealed_path.read_text(encoding="utf-8"))
                existing_payload = existing_rec.get("event_payload") if isinstance(existing_rec, dict) else None
                if (
                    isinstance(existing_payload, dict)
                    and secrets.compare_digest(compute_payload_sha256(existing_payload), idx_sha)
                    and secrets.compare_digest(idx_sha, payload_sha)
                ):
                    committed_at = str(idx_entry.get("committed_at") or at or _now_iso())
                    commit_event = {
                        "kind": "blind_commit_v1",
                        "blind_id": bid,
                        "scope": blind_round["scope"],
                        "origin": dict(blind_round["origin"]),
                        "cycle": blind_round["cycle"],
                        "round": blind_round["round"],
                        "from": agent,
                        "payload_sha256": idx_sha,
                        "at": committed_at,
                    }
                    append_fn(thread_path, commit_event)
                    committed_after = set(blind_round.get("commits", ())) | {agent}
                    all_committed_now = bool(blind_round["expected_agents"]) and all(
                        a in committed_after for a in blind_round["expected_agents"]
                    )
                    return commit_event, all_committed_now
            except (OSError, ValueError):
                pass
        raise BlindDuplicateCommitError(
            f"Agent '{agent}' đã có bản niêm phong trong sealed_index của blind_id={bid}; từ chối nộp trùng."
        )

    committed_at = at or _now_iso()

    sub_dir = sealed_submissions_dir(home, bid)
    if _is_link_or_reparse(sub_dir.parent) or _is_link_or_reparse(sub_dir):
        raise BlindError(f"Thư mục niêm phong là liên kết/junction không hợp lệ ({bid}).")
    if sub_dir.parent.exists() and not _is_real_dir_within(sub_dir.parent, home_res):
        raise BlindError(f"Thư mục sealed_submissions không phải thư mục thực trong home ({bid}).")
    idx_path, idx_ok = _verify_sealed_index_location(home, bid, allow_missing_parent=True)
    if not idx_ok or idx_path is None:
        raise BlindIntegrityError(
            f"Thư mục hoặc tệp sealed_index không hợp lệ / là liên kết ngoài phạm vi ({bid})."
        )
    try:
        sub_dir.parent.mkdir(parents=True, exist_ok=True)
        home_res = _resolve_home_dir(home)
        if _is_link_or_reparse(sub_dir.parent) or _is_link_or_reparse(sub_dir):
            raise BlindError(f"Thư mục niêm phong là liên kết/junction không hợp lệ ({bid}).")
        if not _is_real_dir_within(sub_dir.parent, home_res):
            raise BlindError(f"Thư mục sealed_submissions không phải thư mục thực trong home ({bid}).")
        sub_dir.mkdir(parents=True, exist_ok=True)
        idx_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BlindError(f"Không thể tạo thư mục niêm phong ({bid}): {exc}") from exc
    if not _is_real_dir_within(sub_dir, sub_dir.parent):
        raise BlindError(f"Thư mục niêm phong không phải thư mục thực trong sealed_submissions ({bid}).")
    idx_path, idx_ok = _verify_sealed_index_location(home, bid, allow_missing_parent=False)
    if not idx_ok or idx_path is None:
        raise BlindIntegrityError(
            f"Thư mục hoặc tệp sealed_index không hợp lệ / là liên kết ngoài phạm vi ({bid})."
        )
    _chmod_private(sub_dir.parent, is_dir=True)
    _chmod_private(sub_dir, is_dir=True)
    _chmod_private(idx_path.parent, is_dir=True)

    filename = f"{secrets.token_hex(16)}.json"
    sealed_path = sub_dir / filename
    if _is_link_or_reparse(sealed_path) or sealed_path.exists():
        raise BlindIntegrityError(f"Đường dẫn tệp niêm phong xung đột hoặc không hợp lệ ({bid}).")
    sealed_record = {
        "blind_id": bid,
        "agent": agent,
        "scope": blind_round["scope"],
        "origin": dict(blind_round["origin"]),
        "cycle": blind_round["cycle"],
        "round": blind_round["round"],
        "payload_sha256": payload_sha,
        "event_payload": payload_copy,
        "committed_at": committed_at,
    }
    _write_json_private_atomic(sealed_path, sealed_record)

    idx_path, idx_ok = _verify_sealed_index_location(home, bid, allow_missing_parent=False)
    if not idx_ok or idx_path is None:
        raise BlindIntegrityError(
            f"Thư mục hoặc tệp sealed_index không hợp lệ / là liên kết ngoài phạm vi ({bid})."
        )
    index[agent] = {
        "file": filename,
        "payload_sha256": payload_sha,
        "committed_at": committed_at,
    }
    _write_json_private_atomic(idx_path, index)

    commit_event = {
        "kind": "blind_commit_v1",
        "blind_id": bid,
        "scope": blind_round["scope"],
        "origin": dict(blind_round["origin"]),
        "cycle": blind_round["cycle"],
        "round": blind_round["round"],
        "from": agent,
        "payload_sha256": payload_sha,
        "at": committed_at,
    }
    _sanitize_trailing_partial_jsonl(thread_path)
    append_fn(thread_path, commit_event)

    committed_after = set(blind_round.get("commits", ())) | {agent}
    all_committed_now = bool(blind_round["expected_agents"]) and all(
        a in committed_after for a in blind_round["expected_agents"]
    )
    return commit_event, all_committed_now


def verify_sealed_integrity(
    home,
    blind_round: dict,
    *,
    agents: list[str] | tuple[str, ...] | None = None,
) -> list[tuple[str, str, dict]]:
    """Verify every sealed file against ``blind_commit_v1.payload_sha256`` (fail-closed)."""
    bid = blind_round["blind_id"]
    commits = blind_round.get("commits") or {}
    if agents is None:
        ordered = [a for a in blind_round.get("expected_agents", ()) if a in commits]
        for a in sorted(commits):
            if a not in ordered:
                ordered.append(a)
    else:
        ordered = list(agents)

    if not ordered:
        return []

    home_res = _resolve_home_dir(home)
    index = _read_sealed_index(home, bid)
    sub_dir = sealed_submissions_dir(home, bid)
    if not _is_real_dir_within(sub_dir.parent, home_res) or not _is_real_dir_within(sub_dir, sub_dir.parent):
        raise BlindIntegrityError(
            f"Thư mục sealed_submissions không hợp lệ / là liên kết ngoài phạm vi ({bid})."
        )
    verified: list[tuple[str, str, dict]] = []

    for agent in ordered:
        commit_info = commits.get(agent)
        if not isinstance(commit_info, dict):
            raise BlindIntegrityError(f"Thiếu biên nhận blind_commit_v1 cho '{agent}' (blind_id={bid}).")
        expected_sha = commit_info.get("payload_sha256")
        if not isinstance(expected_sha, str) or not _SHA256_RE.fullmatch(expected_sha):
            raise BlindIntegrityError(f"payload_sha256 không hợp lệ cho '{agent}' (blind_id={bid}).")
        idx_entry = index.get(agent)
        if not isinstance(idx_entry, dict):
            raise BlindIntegrityError(f"Thiếu mục sealed_index cho '{agent}' (blind_id={bid}).")
        filename = idx_entry.get("file")
        if not isinstance(filename, str) or not _SEALED_FILENAME_RE.fullmatch(filename):
            raise BlindIntegrityError(f"Tên tệp niêm phong không hợp lệ cho '{agent}': {filename!r}")
        if idx_entry.get("payload_sha256") != expected_sha:
            raise BlindIntegrityError(f"SHA-256 trong sealed_index không khớp blind_commit_v1 cho '{agent}'.")

        sealed_path = sub_dir / filename
        if not sealed_path.exists():
            raise BlindIntegrityError(f"Thiếu tệp niêm phong của '{agent}' ({filename}).")
        if not _is_safe_regular_single_link_file(sealed_path, expected_parent=sub_dir):
            raise BlindIntegrityError(
                f"Tệp niêm phong của '{agent}' không phải tệp thường đơn liên kết ({filename})."
            )
        try:
            record = json.loads(sealed_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BlindIntegrityError(f"Không đọc được tệp niêm phong của '{agent}': {exc}") from exc
        if not isinstance(record, dict):
            raise BlindIntegrityError(f"Tệp niêm phong của '{agent}' không phải JSON object.")
        if record.get("blind_id") != bid or record.get("agent") != agent:
            raise BlindIntegrityError(f"Siêu dữ liệu niêm phong bị lệch cho '{agent}'.")
        event_payload = record.get("event_payload")
        if not isinstance(event_payload, dict):
            raise BlindIntegrityError(f"event_payload niêm phong bị hỏng cho '{agent}'.")
        actual_sha = compute_payload_sha256(event_payload)
        if (
            not secrets.compare_digest(actual_sha, expected_sha)
            or not secrets.compare_digest(str(record.get("payload_sha256") or ""), expected_sha)
        ):
            raise BlindIntegrityError(
                f"Phát hiện sửa trộm tệp niêm phong của '{agent}' (blind_id={bid}): "
                f"SHA-256 thực tế {actual_sha[:12]} != cam kết {expected_sha[:12]}."
            )
        verified.append((agent, expected_sha, event_payload))
    return verified


def _extract_section(text: str, heading_name: str) -> str:
    """Extract content under a top-level section heading such as CÒN VƯỚNG or CHỐT."""
    lines = str(text or "").splitlines()
    collecting = False
    collected: list[str] = []
    target_re = re.compile(rf"^(?:#{{1,6}}\s+)?{re.escape(heading_name)}\s*(?::\s*(.*))?$")
    any_heading_re = re.compile(
        r"^(?:#{1,6}\s+)?(?:KẾT QUẢ|BẰNG CHỨNG|CÒN VƯỚNG|TỰ KIỂM|PHẢN VÍ DỤ|CHƯA CHỨNG MINH|"
        r"CHỐT|ĐÃ LOẠI|CHƯA CHẮC|CHỦ DỰ ÁN CẦN LÀM)\s*(?::.*)?$"
    )
    for line in lines:
        stripped = line.strip()
        m = target_re.match(stripped)
        if m:
            collecting = True
            inline = (m.group(1) or "").strip()
            if inline:
                collected.append(inline)
            continue
        if collecting and any_heading_re.match(stripped):
            break
        if collecting and stripped:
            collected.append(stripped)
    return " ".join(collected).strip()


def _is_nonempty_issue(text: str) -> bool:
    norm = text.strip().lower()
    if not norm:
        return False
    for clean in _ISSUE_CLEAN_MARKERS:
        if norm == clean or norm.startswith(clean + " ") or norm.startswith(clean + "."):
            return False
    return True


def build_disagreement_matrix(
    scope: str,
    revealed_records: list[tuple[str, str, dict]],
) -> dict:
    """Build structured disagreement matrix for ``blind_reveal_v1`` (Invariant I3)."""
    if scope == "review":
        verdicts: dict[str, str] = {}
        findings: dict[str, str] = {}
        for agent, _sha, payload in revealed_records:
            v = payload.get("verdict")
            if isinstance(v, str) and v:
                verdicts[agent] = v
            issue_text = _extract_section(payload.get("text", ""), "CÒN VƯỚNG")
            if _is_nonempty_issue(issue_text):
                findings[agent] = issue_text[:200]
        distinct = set(verdicts.values())
        verdict_diff = len(distinct) > 1
        one_sided_finding = len(revealed_records) > 1 and 0 < len(findings) < len(revealed_records)
        has_disagreement = bool(verdict_diff or one_sided_finding)
        parts = [
            f"{a.upper()}={_VERDICT_LABELS.get(v, v.upper())}"
            for a, v in verdicts.items()
        ]
        if verdict_diff:
            summary = "Lệch phán quyết: " + " vs ".join(parts)
        elif one_sided_finding:
            flagged = ", ".join(a.upper() for a in findings)
            summary = (
                f"Cùng phán quyết ({', '.join(parts)}) nhưng phát hiện chéo lệch: "
                f"chỉ {flagged} nêu vướng mắc — cần đối chất bằng bằng chứng thật."
            )
        elif parts:
            summary = "Đồng thuận phán quyết: " + ", ".join(parts)
        else:
            summary = "Chưa có phán quyết nào được mở."
        return {
            "has_disagreement": has_disagreement,
            "verdicts": verdicts,
            "unique_findings": findings,
            "summary": summary,
        }

    # Discussion scope
    stances: dict[str, str] = {}
    for agent, _sha, payload in revealed_records:
        text = str(payload.get("text") or "").strip()
        chot = _extract_section(text, "CHỐT")
        first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        stances[agent] = (chot or first_line)[:160]
    normalized_stances = {re.sub(r"\s+", " ", s.lower()) for s in stances.values() if s}
    has_disagreement = len(stances) > 1 and len(normalized_stances) > 1
    if len(stances) <= 1:
        summary = "Đã mở bài nộp kín độc lập (" + (", ".join(a.upper() for a in stances) or "trống") + ")."
    elif has_disagreement:
        summary = (
            "Các thành viên đưa nhận định độc lập khác nhau ("
            + ", ".join(a.upper() for a in stances)
            + ") — đối chiếu bằng chứng trước khi đồng thuận."
        )
    else:
        summary = "Các thành viên độc lập trùng hướng kết luận (" + ", ".join(a.upper() for a in stances) + ")."
    return {
        "has_disagreement": has_disagreement,
        "stances": stances,
        "summary": summary,
    }


def _remove_tree_best_effort(root: Path, *, expected_parent: Path | None = None) -> bool:
    """Best-effort recursive deletion inside real directories only; refuses symlinks, junctions, and reparse points."""
    try:
        if _is_link_or_reparse(root):
            return False
        if not root.exists():
            return True
    except OSError:
        return False
    if expected_parent is not None:
        try:
            if _is_link_or_reparse(expected_parent):
                return False
            if root.is_dir():
                if not _is_real_dir_within(root, expected_parent):
                    return False
            else:
                if root.resolve(strict=True).parent != expected_parent.resolve(strict=True):
                    return False
        except OSError:
            return False
    if root.is_file():
        if not _is_safe_regular_single_link_file(root, expected_parent=expected_parent):
            return False
        try:
            root.unlink(missing_ok=True)
        except OSError:
            return False
        try:
            return not root.exists()
        except OSError:
            return False
    if not root.is_dir():
        return False
    all_ok = True
    try:
        children = list(root.iterdir())
    except OSError:
        return False
    for child in children:
        if _is_link_or_reparse(child):
            all_ok = False
            continue
        if not _remove_tree_best_effort(child, expected_parent=root):
            all_ok = False
    if not all_ok:
        return False
    try:
        root.rmdir()
    except OSError:
        pass
    try:
        return not root.exists()
    except OSError:
        return False


def _remove_draft_dir_keep_marker_until_empty(draft_dir: Path, blind_id: str) -> bool:
    """Remove a real blind draft dir inside ``sealed_drafts``, refusing junctions/symlinks/hardlinks and restoring ``.blind_id`` if ``rmdir`` fails."""
    if not _is_real_dir_within(draft_dir, draft_dir.parent):
        return False
    if _has_unsafe_draft_entries(draft_dir):
        return False
    try:
        entries = list(draft_dir.iterdir())
    except OSError:
        return False
    for entry in entries:
        if entry.name == ".blind_id":
            continue
        if _is_link_or_reparse(entry):
            return False
        _remove_tree_best_effort(entry, expected_parent=draft_dir)
    try:
        remaining = [e.name for e in draft_dir.iterdir()]
    except OSError:
        return False
    if any(name != ".blind_id" for name in remaining):
        return False
    marker = draft_dir / ".blind_id"
    if _is_link_or_reparse(marker) or (
        marker.exists() and not _is_safe_regular_single_link_file(marker, expected_parent=draft_dir)
    ):
        return False
    try:
        marker.unlink(missing_ok=True)
    except OSError:
        return False
    try:
        draft_dir.rmdir()
    except OSError:
        try:
            if _is_real_dir_within(draft_dir, draft_dir.parent) and not marker.exists():
                marker.write_text(str(blind_id), encoding="utf-8")
                _chmod_private(marker)
        except OSError:
            pass
        return False
    try:
        if draft_dir.exists():
            try:
                if _is_real_dir_within(draft_dir, draft_dir.parent) and not marker.exists():
                    marker.write_text(str(blind_id), encoding="utf-8")
                    _chmod_private(marker)
            except OSError:
                pass
            return False
        return True
    except OSError:
        return False


def cleanup_sealed_round(home, blind_id: str) -> bool:
    """Delete sealed payloads/drafts first, then unlink registry/index & clear blind lock ONLY after readback confirms clean.

    Returns True iff all sealed submissions, tracked draft directories, draft registry, and sealed index
    were removed and the blind session lock was cleared. If any sealed file or draft directory remains
    locked (e.g. open Windows handle, directory ``PermissionError``, or interrupted cleanup across restart)
    or any storage boundary (``sealed_submissions``, ``sealed_index``, ``sealed_drafts``, draft files) is
    unverified/reparse/hardlinked, keeps durable draft tracking, ``sealed_index``, and
    ``blind_active_sessions`` intact and returns False.
    """
    cleanup_unknown = False
    all_clean = True
    home_path = Path(home)
    home_res = _resolve_home_dir(home)
    try:
        sub_dir = sealed_submissions_dir(home, blind_id)
        reg_path = _sealed_draft_registry_path(home, blind_id)
    except BlindError:
        return False

    idx, idx_ok = _verify_sealed_index_location(home, blind_id, allow_missing_parent=True)
    if not idx_ok or idx is None:
        # sealed_index dir or index file is a link/reparse/hardlink/outside home:
        # fail closed WITHOUT touching sealed payloads, drafts, registry, index, or lock.
        return False

    try:
        if (
            _is_link_or_reparse(sub_dir.parent)
            or _is_link_or_reparse(sub_dir)
            or (sub_dir.parent.exists() and not _is_real_dir_within(sub_dir.parent, home_res))
        ):
            cleanup_unknown = True
        elif sub_dir.exists():
            if not _is_real_dir_within(sub_dir, sub_dir.parent):
                cleanup_unknown = True
            elif not _remove_tree_best_effort(sub_dir, expected_parent=sub_dir.parent):
                all_clean = False
    except OSError:
        cleanup_unknown = True

    drafts_root = home_path / "sealed_drafts"
    tracked_names, reg_ok = _read_sealed_draft_registry(home, blind_id)
    if not reg_ok:
        # Registry is corrupt, wrong-round, or has malformed entries: fail closed WITHOUT
        # touching draft dirs, markers, registry, sealed_index, or active session lock.
        return False
    matched_dirs: dict[str, Path] = {}
    other_owned = _dirs_owned_by_other_verified_registries(home, blind_id)
    cand_names, scan_ok = _candidate_draft_dir_names(drafts_root, tracked_names)
    if not scan_ok:
        cleanup_unknown = True
    for dname in sorted(cand_names):
        cand = drafts_root / dname
        status = _classify_draft_dir_ownership(cand, blind_id, tracked_names, other_owned)
        if status == "owned_target":
            matched_dirs[dname] = cand
        elif status in ("conflict", "unverified"):
            cleanup_unknown = True

    # Ensure every known draft dir is durably recorded & readback-verified BEFORE touching any
    # draft folder or unlinking any .blind_id marker. If persisting fails, stop immediately so
    # markers, folders, sealed_index, and active session lock stay intact.
    if matched_dirs:
        if not _record_sealed_draft_dirs(home, blind_id, matched_dirs.keys()):
            return False
        for child in matched_dirs.values():
            if not _remove_draft_dir_keep_marker_until_empty(child, blind_id):
                all_clean = False

    # Readback gate: NEVER remove registry, sealed_index, or active session lock while any payload/draft remains.
    if not all_clean or cleanup_unknown or _has_sealed_artifacts_on_disk(home, blind_id, include_index=False):
        return False

    if (
        _is_link_or_reparse(reg_path.parent)
        or _is_link_or_reparse(reg_path)
        or (reg_path.parent.exists() and not _is_real_dir_within(reg_path.parent, home_res))
        or (reg_path.exists() and not _is_safe_regular_single_link_file(reg_path, expected_parent=reg_path.parent))
    ):
        return False
    try:
        reg_path.unlink(missing_ok=True)
        if reg_path.exists():
            return False
    except OSError:
        return False

    idx_check, idx_ok_before_unlink = _verify_sealed_index_location(home, blind_id, allow_missing_parent=True)
    if not idx_ok_before_unlink or idx_check is None:
        return False
    try:
        idx.unlink(missing_ok=True)
        if idx.exists():
            return False
    except OSError:
        return False

    if _has_sealed_artifacts_on_disk(home, blind_id, include_index=True):
        return False

    clear_blind_active(home, blind_id=blind_id)
    return True


def _recompute_revealed_payload_sha256(ev: dict) -> str:
    """Recompute canonical SHA-256 of a persisted revealed payload (stripping reveal stamps only)."""
    body = {k: v for k, v in ev.items() if k not in ("blind_id", "blind_commit_sha256")}
    return compute_payload_sha256(body)


def _inspect_revealed_payloads(
    events,
    blind_id: str,
    commit_digests: dict[str, str] | None = None,
) -> dict:
    """Inspect all persisted non-blind payload rows for ``blind_id`` with canonical SHA-256 verification.

    Never trusts the stored ``blind_commit_sha256`` label alone: recomputes
    ``compute_payload_sha256`` over every persisted payload body and counts exact
    occurrences per agent so missing, tampered, duplicate, or unexpected rows
    are detected identically across reader, fold, and reconcile.
    """
    valid_counts: dict[str, int] = {}
    total_counts: dict[str, int] = {}
    valid_digests: dict[str, str] = {}
    invalid_agents: list[str] = []
    duplicate_agents: list[str] = []
    unexpected_agents: list[str] = []
    total_rows = 0

    for ev in events or ():
        if not (
            isinstance(ev, dict)
            and ev.get("blind_id") == blind_id
            and ev.get("kind") not in BLIND_EVENT_KINDS
        ):
            continue
        total_rows += 1
        agent = ev.get("from")
        if not isinstance(agent, str) or not agent:
            if "<unknown>" not in invalid_agents:
                invalid_agents.append("<unknown>")
            continue
        total_counts[agent] = total_counts.get(agent, 0) + 1
        stamped_sha = ev.get("blind_commit_sha256")
        if not isinstance(stamped_sha, str) or not _SHA256_RE.fullmatch(stamped_sha):
            if agent not in invalid_agents:
                invalid_agents.append(agent)
            if commit_digests is not None and agent not in commit_digests:
                if agent not in unexpected_agents:
                    unexpected_agents.append(agent)
            continue
        expected_sha = (commit_digests or {}).get(agent)
        if commit_digests is not None and agent not in commit_digests:
            if agent not in unexpected_agents:
                unexpected_agents.append(agent)
            if agent not in invalid_agents:
                invalid_agents.append(agent)
            continue
        actual_sha = _recompute_revealed_payload_sha256(ev)
        digest_ok = secrets.compare_digest(actual_sha, stamped_sha) and (
            expected_sha is None or secrets.compare_digest(actual_sha, expected_sha)
        )
        if digest_ok:
            valid_counts[agent] = valid_counts.get(agent, 0) + 1
            valid_digests[agent] = actual_sha
        else:
            if agent not in invalid_agents:
                invalid_agents.append(agent)

    for agent, cnt in total_counts.items():
        if cnt > 1 and agent not in duplicate_agents:
            duplicate_agents.append(agent)

    return {
        "total_rows": total_rows,
        "total_counts": total_counts,
        "valid_counts": valid_counts,
        "valid_digests": valid_digests,
        "invalid_agents": invalid_agents,
        "duplicate_agents": duplicate_agents,
        "unexpected_agents": unexpected_agents,
    }


def _revealed_payload_agents_in_events(
    events,
    blind_id: str,
    commit_digests: dict[str, str] | None = None,
) -> dict[str, str]:
    """Return map of agents having exactly one canonical-SHA256-verified payload for ``blind_id``."""
    insp = _inspect_revealed_payloads(events, blind_id, commit_digests=commit_digests)
    return {
        agent: sha
        for agent, sha in insp["valid_digests"].items()
        if insp["valid_counts"].get(agent, 0) == 1 and insp["total_counts"].get(agent, 0) == 1
    }


def _readback_thread_events(thread_path, read_events_fn=None) -> list[dict] | None:
    """Read persisted events back from disk (and reader callback if provided) for durability checks."""
    if thread_path:
        p = Path(thread_path)
        if p.is_file():
            return _read_jsonl_events_tolerant(p)
    if read_events_fn is not None:
        return list(read_events_fn() or ())
    return None


def _verify_commit_receipts_persisted(
    thread_path,
    blind_id: str,
    expected_commits: list[dict],
    *,
    read_events_fn=None,
) -> None:
    """Fail closed if any recovered blind_commit_v1 receipt is not readable after append."""
    if not expected_commits:
        return
    sources: list[list[dict]] = []
    if thread_path and Path(thread_path).is_file():
        sources.append(_read_jsonl_events_tolerant(thread_path))
    if read_events_fn is not None:
        sources.append(list(read_events_fn() or ()))
    if not sources:
        return
    for evs in sources:
        present: dict[str, str] = {}
        for ev in evs:
            if (
                isinstance(ev, dict)
                and ev.get("kind") == "blind_commit_v1"
                and ev.get("blind_id") == blind_id
                and isinstance(ev.get("from"), str)
                and isinstance(ev.get("payload_sha256"), str)
            ):
                present[ev["from"]] = ev["payload_sha256"]
        missing = [
            rec["from"]
            for rec in expected_commits
            if present.get(rec["from"]) != rec["payload_sha256"]
        ]
        if missing:
            raise BlindIntegrityError(
                f"Biên nhận blind_commit_v1 chưa đọc lại được sau khi hồi phục cho: {', '.join(missing)} (blind_id={blind_id})."
            )


def _verify_reveal_persisted(
    thread_path,
    blind_id: str,
    expected_agents: list[str],
    commit_digests: dict[str, str],
    *,
    read_events_fn=None,
) -> None:
    """Fail closed before cleanup unless marker + exact 1 canonical-SHA256-verified payload per agent is readable."""
    sources: list[list[dict]] = []
    if thread_path and Path(thread_path).is_file():
        sources.append(_read_jsonl_events_tolerant(thread_path))
    if read_events_fn is not None:
        sources.append(list(read_events_fn() or ()))
    if not sources:
        return
    expected_set = set(expected_agents)
    for evs in sources:
        marker_count = sum(
            1 for ev in evs
            if isinstance(ev, dict) and ev.get("kind") == "blind_reveal_v1" and ev.get("blind_id") == blind_id
        )
        if marker_count != 1:
            raise BlindIntegrityError(
                f"Marker blind_reveal_v1 bất thường (số lượng={marker_count}, blind_id={blind_id}); giữ nguyên nguồn niêm phong."
            )
        insp = _inspect_revealed_payloads(evs, blind_id, commit_digests=commit_digests)
        missing = [a for a in expected_agents if insp["valid_counts"].get(a, 0) == 0]
        invalid = insp["invalid_agents"]
        duplicates = insp["duplicate_agents"]
        unexpected = [a for a in insp["total_counts"] if a not in expected_set]
        if (
            missing
            or invalid
            or duplicates
            or unexpected
            or insp["total_rows"] != len(expected_agents)
        ):
            details = []
            if missing:
                details.append(f"thiếu={','.join(missing)}")
            if invalid:
                details.append(f"sai_SHA={','.join(invalid)}")
            if duplicates:
                details.append(f"trùng={','.join(duplicates)}")
            if unexpected:
                details.append(f"dư_agent={','.join(unexpected)}")
            if insp["total_rows"] != len(expected_agents):
                details.append(f"số_bản_ghi={insp['total_rows']}!={len(expected_agents)}")
            raise BlindIntegrityError(
                f"Kiểm đọc lại sau mở niêm phong thất bại ({'; '.join(details)}, blind_id={blind_id}); giữ nguyên nguồn niêm phong."
            )


def reveal_batch(
    home,
    thread_path,
    events,
    blind_round: dict,
    *,
    trigger: str,
    append_batch_fn,
    read_events_fn=None,
    at: str | None = None,
) -> tuple[dict, list[dict]]:
    """Verify all committed sealed payloads and atomically reveal them into the thread.

    Caller MUST hold the thread write lock (``_thread_write_transaction``).
    Returns ``(reveal_event, revealed_payloads)``.
    """
    if trigger not in ("all_committed", "owner_early_reveal", "member_absent"):
        raise BlindError(f"trigger mở niêm phong không hợp lệ: {trigger!r}")
    bid = blind_round["blind_id"]
    present_payloads = _revealed_payload_agents_in_events(events, bid)

    # Idempotency & mid-batch crash recovery: if blind_reveal_v1 already landed in JSONL,
    # check whether EVERY committed payload also landed before cleaning up sealed storage.
    existing_reveals = [
        ev for ev in (events or ())
        if isinstance(ev, dict) and ev.get("kind") == "blind_reveal_v1" and ev.get("blind_id") == bid
    ]
    if len(existing_reveals) > 1:
        raise BlindIntegrityError(
            f"Phát hiện nhiều marker blind_reveal_v1 trùng ({len(existing_reveals)}, blind_id={bid}); giữ nguyên nguồn niêm phong."
        )
    existing_reveal = existing_reveals[0] if existing_reveals else None
    if existing_reveal is not None:
        expected_revealed = list(existing_reveal.get("revealed_agents") or [])
        commit_digests = existing_reveal.get("commit_digests") or {}
        insp = _inspect_revealed_payloads(events, bid, commit_digests=commit_digests)
        unexpected = [a for a in insp["total_counts"] if a not in set(expected_revealed)]
        if insp["invalid_agents"] or insp["duplicate_agents"] or unexpected:
            raise BlindIntegrityError(
                f"Phát hiện bài đã mở bị sửa đổi hoặc ghi trùng trong JSONL "
                f"(sai_SHA={insp['invalid_agents']}, trùng={insp['duplicate_agents']}, dư={unexpected}, blind_id={bid}); "
                "giữ nguyên nguồn niêm phong."
            )
        missing_agents = [
            a for a in expected_revealed
            if insp["valid_counts"].get(a, 0) == 0
        ]
        if not missing_agents:
            _verify_reveal_persisted(
                thread_path, bid, expected_revealed, commit_digests, read_events_fn=read_events_fn,
            )
            cleanup_sealed_round(home, bid)
            return existing_reveal, []
        # Partial reveal crash: marker persisted, one or more payloads missing -> recover missing
        # payloads ONLY (do NOT duplicate blind_reveal_v1) and clean up ONLY AFTER verified readback.
        verified_missing = verify_sealed_integrity(home, blind_round, agents=missing_agents)
        recovered_payloads: list[dict] = []
        for agent, sha, payload in verified_missing:
            stamped = dict(payload)
            stamped["blind_id"] = bid
            stamped["blind_commit_sha256"] = sha
            recovered_payloads.append(stamped)
        _sanitize_trailing_partial_jsonl(thread_path)
        append_batch_fn(thread_path, recovered_payloads)
        _verify_reveal_persisted(
            thread_path, bid, expected_revealed, commit_digests, read_events_fn=read_events_fn,
        )
        cleanup_sealed_round(home, bid)
        return existing_reveal, recovered_payloads

    commits = blind_round.get("commits") or {}
    expected = list(blind_round.get("expected_agents") or [])
    if trigger in ("all_committed", "member_absent"):
        missing = [a for a in expected if a not in commits]
        if missing:
            raise BlindError(
                f"Chưa đủ bài nộp kín để mở ({trigger}); còn chờ: {', '.join(missing)}."
            )
        agents_to_reveal = expected
    else:
        agents_to_reveal = [a for a in expected if a in commits]
        for a in sorted(commits):
            if a not in agents_to_reveal:
                agents_to_reveal.append(a)

    # Fail-closed SHA-256 verification BEFORE mutating thread JSONL.
    verified = verify_sealed_integrity(home, blind_round, agents=agents_to_reveal)
    disagreement = build_disagreement_matrix(blind_round["scope"], verified)
    revealed_at = at or _now_iso()

    revealed_agents = [agent for agent, _, _ in verified]
    commit_digests = {agent: sha for agent, sha, _ in verified}
    reveal_event = {
        "kind": "blind_reveal_v1",
        "blind_id": bid,
        "scope": blind_round["scope"],
        "origin": dict(blind_round["origin"]),
        "cycle": blind_round["cycle"],
        "round": blind_round["round"],
        "trigger": trigger,
        "revealed_agents": revealed_agents,
        "commit_digests": commit_digests,
        "disagreement_matrix": disagreement,
        "at": revealed_at,
    }

    pre_insp = _inspect_revealed_payloads(events, bid, commit_digests=commit_digests)
    if pre_insp["invalid_agents"] or pre_insp["duplicate_agents"] or pre_insp["unexpected_agents"]:
        raise BlindIntegrityError(
            f"Phát hiện bài đã mở bị hỏng/trùng/dư trước khi mở niêm phong "
            f"(sai_SHA={pre_insp['invalid_agents']}, trùng={pre_insp['duplicate_agents']}, dư={pre_insp['unexpected_agents']}, blind_id={bid}); "
            "giữ nguyên nguồn niêm phong."
        )

    revealed_payloads: list[dict] = []
    for agent, sha, payload in verified:
        if present_payloads.get(agent) == sha:
            continue
        stamped = dict(payload)
        stamped["blind_id"] = bid
        stamped["blind_commit_sha256"] = sha
        revealed_payloads.append(stamped)

    # Atomic durable append: blind_reveal_v1 + all verified payloads in one write.
    _sanitize_trailing_partial_jsonl(thread_path)
    append_batch_fn(thread_path, [reveal_event, *revealed_payloads])

    # Cleanup ONLY AFTER readback verifies marker + every payload is readable with matching SHA-256.
    _verify_reveal_persisted(
        thread_path, bid, revealed_agents, commit_digests, read_events_fn=read_events_fn,
    )
    cleanup_sealed_round(home, bid)
    return reveal_event, revealed_payloads


def _recover_interrupted_commits(
    home,
    thread_path,
    item: dict,
    *,
    append_batch_fn,
    read_events_fn=None,
    at: str | None = None,
) -> list[dict]:
    """Recover sealed_index entries whose blind_commit_v1 receipt crashed before JSONL append."""
    bid = item["blind_id"]
    idx_path, idx_ok = _verify_sealed_index_location(home, bid, allow_missing_parent=True)
    if not idx_ok:
        raise BlindIntegrityError(
            f"Thư mục hoặc tệp sealed_index không hợp lệ / là liên kết ngoài phạm vi ({bid})."
        )
    if idx_path is None or not idx_path.exists():
        return []
    index = _read_sealed_index(home, bid)
    commits = item.get("commits") or {}
    home_res = _resolve_home_dir(home)
    sub_dir = sealed_submissions_dir(home, bid)
    recovered: list[dict] = []
    for agent in item.get("expected_agents") or ():
        if agent in commits or agent not in index:
            continue
        if not _is_real_dir_within(sub_dir.parent, home_res) or not _is_real_dir_within(sub_dir, sub_dir.parent):
            raise BlindIntegrityError(
                f"Thư mục sealed_submissions không hợp lệ / là liên kết ngoài phạm vi ({bid})."
            )
        idx_entry = index.get(agent)
        if not isinstance(idx_entry, dict):
            continue
        filename = idx_entry.get("file")
        expected_sha = idx_entry.get("payload_sha256")
        if (
            not isinstance(filename, str)
            or not _SEALED_FILENAME_RE.fullmatch(filename)
            or not isinstance(expected_sha, str)
            or not _SHA256_RE.fullmatch(expected_sha)
        ):
            continue
        sealed_path = sub_dir / filename
        if not _is_safe_regular_single_link_file(sealed_path, expected_parent=sub_dir):
            continue
        try:
            record = json.loads(sealed_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        event_payload = record.get("event_payload") if isinstance(record, dict) else None
        if not isinstance(event_payload, dict):
            continue
        if not secrets.compare_digest(compute_payload_sha256(event_payload), expected_sha):
            continue
        commit_event = {
            "kind": "blind_commit_v1",
            "blind_id": bid,
            "scope": item["scope"],
            "origin": dict(item["origin"]),
            "cycle": item["cycle"],
            "round": item["round"],
            "from": agent,
            "payload_sha256": expected_sha,
            "at": str(idx_entry.get("committed_at") or at or _now_iso()),
        }
        recovered.append(commit_event)
    if recovered:
        _sanitize_trailing_partial_jsonl(thread_path)
        append_batch_fn(thread_path, recovered)
        _verify_commit_receipts_persisted(
            thread_path, bid, recovered, read_events_fn=read_events_fn,
        )
    return recovered


def reconcile_blind_reveal(
    home,
    thread_path,
    *,
    read_events_fn,
    append_batch_fn,
    at: str | None = None,
) -> list[dict]:
    """Crash recovery: complete interrupted commits, interrupted reveals, and stale locks.

    Caller MUST hold the thread write lock (``_thread_write_transaction``).
    """
    events = read_events_fn() or []
    st = blind_state(events)
    recovered_events: list[dict] = []

    # Pass 1: recover any sealed_index commit that crashed before blind_commit_v1 landed in JSONL.
    any_commit_recovered = False
    for item in st["history"]:
        if item["phase"] == "collecting":
            commits_rec = _recover_interrupted_commits(
                home,
                thread_path,
                item,
                append_batch_fn=append_batch_fn,
                read_events_fn=read_events_fn,
                at=at,
            )
            if commits_rec:
                recovered_events.extend(commits_rec)
                any_commit_recovered = True
    if any_commit_recovered:
        events = read_events_fn() or []
        st = blind_state(events)

    # Pass 2: recover interrupted reveals (marker landed, payloads missing), reveal ready rounds,
    # and clean up ONLY rounds verified completely revealed in JSONL.
    for item in st["history"]:
        if item["phase"] == "revealing":
            trigger = item.get("trigger") or item.get("reveal_trigger") or "all_committed"
            reveal_ev, _ = reveal_batch(
                home,
                thread_path,
                events,
                item,
                trigger=trigger,
                append_batch_fn=append_batch_fn,
                read_events_fn=read_events_fn,
                at=at,
            )
            recovered_events.append(reveal_ev)
            events = read_events_fn() or []
        elif item["phase"] == "revealed" and item.get("reveal_complete", True):
            if _has_sealed_artifacts_on_disk(home, item["blind_id"], include_index=True):
                _verify_reveal_persisted(
                    thread_path,
                    item["blind_id"],
                    list(item.get("revealed_agents") or ()),
                    dict(item.get("commit_digests") or {}),
                    read_events_fn=read_events_fn,
                )
                cleanup_sealed_round(home, item["blind_id"])
            else:
                clear_blind_active(home, blind_id=item["blind_id"])
        elif item["phase"] == "cancelled":
            cleanup_sealed_round(home, item["blind_id"])
        elif item["phase"] == "collecting" and item.get("ready_to_reveal"):
            trigger = item.get("reveal_trigger") or "all_committed"
            reveal_ev, _ = reveal_batch(
                home,
                thread_path,
                events,
                item,
                trigger=trigger,
                append_batch_fn=append_batch_fn,
                read_events_fn=read_events_fn,
                at=at,
            )
            recovered_events.append(reveal_ev)
            events = read_events_fn() or []
    return recovered_events


def render_strict_blind_package(decision_event: dict, executions: dict) -> str:
    """Build sanitized review input for ``strict_blind`` (Invariant I2).

    Includes ONLY original CHỐT criteria and verified artifact/commit/diff facts.
    NEVER includes any Executor prose (``execution['text']``).
    """
    lines = [
        "=== GÓI KIỂM CHỨNG ĐỘC LẬP (STRICT BLIND — ĐÃ ẨN VĂN XUÔI EXECUTOR) ===",
        "Chú ý: Văn xuôi giải thích của Executor đã bị ẩn để chống hiệu ứng mỏ neo.",
        "Hãy tự đọc mã nguồn/diff và chạy kiểm chứng độc lập đối chiếu với CHỐT gốc bên dưới.",
    ]
    for agent in sorted(executions or ()):
        rep = executions[agent] or {}
        art = (rep.get("artifacts") or {}).get(agent)
        if not isinstance(art, dict):
            continue
        lines.append(f"- Artifact của {agent.upper()}:")
        if art.get("type") == "git":
            repo_path = art.get("path", "")
            commit = art.get("commit", "")
            lines.append(f"  type=git | path={repo_path} | commit={commit} | clean={art.get('clean')}")
            if repo_path and commit:
                try:
                    proc = subprocess.run(
                        ["git", "--no-optional-locks", "-C", repo_path, "show", "--stat", "--format=", commit],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=15,
                        check=False,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if proc.returncode == 0 and proc.stdout.strip():
                        stat_lines = proc.stdout.strip().splitlines()[:40]
                        lines.append("  git diff --stat:")
                        for sl in stat_lines:
                            lines.append("    " + sl)
                except (OSError, subprocess.SubprocessError):
                    pass
        elif art.get("type") == "files":
            files = art.get("files") or []
            lines.append(f"  type=files | count={len(files)}")
            for fitem in files[:40]:
                lines.append(f"    {fitem.get('path')} (sha256={fitem.get('sha256')})")
    lines.append("=== HẾT GÓI STRICT BLIND ===")
    return "\n".join(lines)


def format_blind_progress(blind_round: dict) -> str:
    """Format single-line progress banner for CLI/GUI/Telegram."""
    mode = blind_round.get("blind_mode", "off")
    label = BLIND_LABELS.get(mode, mode)
    committed = ", ".join(AGENT_DISPLAY.get(a, a.upper()) for a in blind_round.get("committed_agents", ())) or "chưa có"
    waiting = ", ".join(AGENT_DISPLAY.get(a, a.upper()) for a in blind_round.get("waiting_agents", ())) or "không còn"
    return f"🔒 RÀ MÙ ({mode} / {label}): Đã nộp kín [{committed}] · Đang chờ [{waiting}]"


def format_blind_commit_line(event: dict, *, committed_count: int | None = None, total_count: int | None = None) -> str:
    """Zero-leak commit receipt line for GUI/Telegram/CLI."""
    sender = event.get("from", "?")
    actor = AGENT_DISPLAY.get(sender, str(sender).upper())
    sha = str(event.get("payload_sha256") or "")[:12]
    count_part = f" ({committed_count}/{total_count})" if committed_count is not None and total_count else ""
    return f"🔒 {actor} đã nộp kín{count_part} · SHA-256: {sha}…"


def format_blind_reveal_block(event: dict) -> str:
    """Format reveal banner + disagreement matrix summary."""
    trigger = _TRIGGER_LABELS.get(event.get("trigger"), str(event.get("trigger") or ""))
    agents = ", ".join(AGENT_DISPLAY.get(a, a.upper()) for a in (event.get("revealed_agents") or [])) or "không có"
    lines = [f"🔓 ĐÃ MỞ NIÊM PHONG ĐỒNG LOẠT ({trigger}) · Thành viên: {agents}"]
    dm = event.get("disagreement_matrix")
    if isinstance(dm, dict):
        prefix = "⚠️ BẢNG ĐỐI CHẤT BẤT ĐỒNG: " if dm.get("has_disagreement") else "✓ Đối chiếu sau mở: "
        lines.append(prefix + str(dm.get("summary") or ""))
        findings = dm.get("unique_findings")
        if isinstance(findings, dict) and findings:
            for a, note in findings.items():
                lines.append(f"  • {a.upper()}: {note}")
    return "\n".join(lines)
