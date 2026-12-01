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
import shutil
import subprocess
import time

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
)
_SHELL_TOOL_NAMES = frozenset({
    "bash",
    "run_command",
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
    "grep",
    "grep_search",
    "glob",
    "find_by_name",
    "list_dir",
    "ls",
    "cat",
    "head",
    "tail",
})
_SAFE_TRAODOI_SUBCOMMANDS = frozenset({
    "join",
    "post",
    "report",
    "ack",
    "audit-read",
    "audit-discussion",
    "compose",
    "blind-reveal-early",
})
_SHELL_CHAIN_RE = re.compile(r"(?:&&|\|\||[;|`]|\$\()")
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
) -> str:
    """Deterministic 16-hex identifier for one blind round."""
    seed = json.dumps(
        {
            "scope": scope,
            "owner_index": owner_index,
            "owner_action_id": owner_action_id or "",
            "cycle": cycle,
            "round": round_num,
            "at": "" if owner_action_id else (at or ""),
        },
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
            if ev.get("owner_intent") == "discussion" and mode == "peer_blind":
                active_group = tuple(a for a in base_group if a not in absent)
                owner_action_id = ev.get("owner_action_id") or ""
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
                    review_tracker = {
                        "decision_index": conv_index,
                        "owner_action_id": ev.get("owner_action_id") or "",
                        "at": ev.get("at") or "",
                        "blind_mode": mode,
                        "blind_auto_fresh_cycle": auto_fresh,
                        "assignees": assignees,
                        "full_reviewers": full_reviewers,
                        "reviewers": full_reviewers,
                        "cycle": 1,
                        "phase": "execution",
                        "executions": {},
                        "reviews": {},
                    }
            continue

        if kind in REPORT_KINDS and review_tracker is not None:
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
            if target is None or target["phase"] == "revealed":
                continue
            target["phase"] = "revealed"
            target["trigger"] = ev.get("trigger")
            target["revealed_agents"] = list(ev.get("revealed_agents") or [])
            target["commit_digests"] = dict(ev.get("commit_digests") or {})
            target["disagreement_matrix"] = ev.get("disagreement_matrix")
            target["revealed_at"] = ev.get("at") or ""
            _refresh_round_lists(target)
            continue

    active = None
    if review_round and review_round["phase"] == "collecting":
        active = review_round
    elif disc_round and disc_round["phase"] == "collecting":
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


def sealed_draft_file(home, blind_id: str, agent: str, purpose: str, *, session: str | None = None) -> Path:
    """Return an opaque draft file path under ``~/.traodoi/sealed_drafts/<token>/``."""
    token_seed = json.dumps([blind_id, agent, session or ""], ensure_ascii=True)
    name_seed = json.dumps([blind_id, agent, purpose, session or ""], ensure_ascii=True)
    folder = sealed_drafts_dir(home, token_seed)
    folder.mkdir(parents=True, exist_ok=True)
    _chmod_private(folder.parent, is_dir=True)
    _chmod_private(folder, is_dir=True)
    key = hashlib.sha256(name_seed.encode("utf-8")).hexdigest()[:24]
    return folder / f"draft-{key}.txt"


def blind_active_sessions_path(home) -> Path:
    return Path(home) / "blind_active_sessions.json"


def _load_active_sessions(home) -> dict:
    path = blind_active_sessions_path(home)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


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
    cleaned = {
        sid: entry
        for sid, entry in table.items()
        if isinstance(entry, dict) and float(entry.get("expires_at", 0)) > now_ts
    }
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


def active_blind_session(home, session_id: str, *, now: float | None = None) -> dict | None:
    """Return active blind entry for ``session_id``, verifying it has not expired or revealed."""
    if not isinstance(session_id, str) or not session_id:
        return None
    now_ts = time.time() if now is None else float(now)
    table = _load_active_sessions(home)
    entry = table.get(session_id)
    if not isinstance(entry, dict):
        return None
    if float(entry.get("expires_at", 0)) <= now_ts:
        clear_blind_active(home, session_id=session_id)
        return None
    # Double-check thread log in case reveal completed without clearing the flag (crash recovery).
    tid = entry.get("thread")
    bid = entry.get("blind_id")
    if tid and bid:
        tpath = Path(home) / "threads" / f"{tid}.jsonl"
        if tpath.is_file():
            try:
                raw = tpath.read_text(encoding="utf-8", errors="replace")
                if '"blind_reveal_v1"' in raw and f'"{bid}"' in raw:
                    for line in raw.splitlines():
                        if '"blind_reveal_v1"' in line and bid in line:
                            try:
                                ev = json.loads(line)
                            except ValueError:
                                continue
                            if ev.get("kind") == "blind_reveal_v1" and ev.get("blind_id") == bid:
                                clear_blind_active(home, blind_id=bid)
                                return None
            except OSError:
                pass
    return entry


def _norm_case(value: str) -> str:
    text = value.replace("\\", "/")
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


def _command_references_protected(command: str, home: Path, cwd: str | None = None) -> str | None:
    """Inspect a shell command for any attempt to read protected TraoDoi directories."""
    cmd_norm = _norm_case(command)
    home_norm = _norm_case(str(home.resolve(strict=False))).rstrip("/")
    home_abs = _norm_case(os.path.abspath(str(home))).rstrip("/")
    home_names = {home_norm, home_abs}

    # Check if this is a clean single TraoDoi CLI invocation with no chaining.
    stripped = command.strip()
    is_clean_traodoi_cli = False
    if not _SHELL_CHAIN_RE.search(stripped):
        lower = cmd_norm.lstrip("& ")
        if ("traodoi.py" in lower or "traodoi.exe" in lower) and any(
            re.search(rf"(?:^|\s){re.escape(sub)}(?:\s|$)", lower)
            for sub in _SAFE_TRAODOI_SUBCOMMANDS
        ):
            # Still verify it does not pass a protected path (threads/sealed_submissions/sealed_index/audit_replies).
            if not any(
                seg in lower
                for seg in (
                    "sealed_submissions",
                    "sealed_index",
                    "audit_replies",
                    "/threads/",
                    "/threads ",
                    ".jsonl",
                )
            ):
                is_clean_traodoi_cli = True
    if is_clean_traodoi_cli:
        return None

    # Block raw TraoDoi history dump commands (e.g. `traodoi show`) while blind-active.
    if ("traodoi.py" in cmd_norm or "traodoi.exe" in cmd_norm) and re.search(
        r"(?:^|\s)show(?:\s|$)", cmd_norm
    ):
        return "traodoi show"

    for sub in _PROTECTED_SUBDIRS:
        # Match explicit home/<sub...> or relative <sub...>/ or ~/.traodoi/<sub...>
        if sub in ("sealed_submissions", "sealed_index", "audit_replies", "antigravity_drafts", "sealed_drafts"):
            if sub in cmd_norm:
                return sub
        else:
            # "threads": block if combined with home, .traodoi, .jsonl, or resolved relative to home
            for hn in home_names:
                if f"{hn}/{sub}" in cmd_norm:
                    return f"{sub}/"
            if re.search(r"(?:\.traodoi|traodoi_home)[^\"'\s]*[/\\]threads(?:\b|[/\\])", command, re.IGNORECASE):
                return "threads/"
            if ".jsonl" in cmd_norm and ("threads" in cmd_norm or ".traodoi" in cmd_norm or any(hn in cmd_norm for hn in home_names)):
                return "threads/*.jsonl"
            if cwd:
                try:
                    cwd_path = Path(cwd)
                    if _path_is_within(cwd_path, home) or _path_is_within(cwd_path, home / "threads"):
                        if re.search(r"(?:^|[\s\"'/\\])threads(?:$|[\s\"'/\\])", command, re.IGNORECASE) or ".jsonl" in cmd_norm:
                            return "threads/"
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

    # Also allow an agent to write/edit its own sealed_drafts/<own_token>/ folder.
    agent = entry.get("agent", "")
    if bid and agent:
        own_sealed_dir = sealed_drafts_dir(home_path, json.dumps([bid, agent, session_id], ensure_ascii=True))
    else:
        own_sealed_dir = None

    tool_lower = (tool_name or "").strip().lower()
    is_write_tool = tool_lower in ("write", "write_file", "edit", "edit_file", "replace_file_content", "multi_replace_file_content")

    fields: list[tuple[str, str]] = []
    if target_path:
        fields.append(("path", str(target_path)))
    if command_line:
        fields.append(("command", str(command_line)))
    if tool_input is not None:
        _extract_strings(tool_input, fields)

    protected_roots = [(sub, home_path / sub) for sub in _PROTECTED_SUBDIRS]

    for key, raw_val in fields:
        # 1. Shell command inspection
        if tool_lower in _SHELL_TOOL_NAMES or key in ("command", "commandline", "cmd", "script"):
            hit = _command_references_protected(raw_val, home_path, cwd=cwd)
            if hit:
                return (
                    True,
                    f"TRAODOI_BLIND_ISOLATION: Phiên đang Rà Mù (blind_id={bid}); "
                    f"cấm lệnh shell chạm vùng niêm phong/kênh ({hit}) trước khi có blind_reveal_v1.",
                )

        # 2. Path / glob / directory inspection
        candidate_texts = [raw_val]
        # Also test path-like tokens inside raw_val (e.g. glob patterns or args)
        for token in re.findall(r"[^\s\"'<>|]+", raw_val):
            if ("/" in token or "\\" in token or token.endswith(".jsonl") or token.endswith(".json")):
                candidate_texts.append(token)
        for text in candidate_texts:
            # Strip trailing glob wildcards for directory containment check
            cleaned = re.sub(r"[*?].*$", "", text).strip().strip("\"'")
            if not cleaned:
                continue
            try:
                p = Path(cleaned).expanduser()
                if not p.is_absolute() and cwd:
                    p = Path(cwd) / p
            except (OSError, ValueError):
                continue
            p_norm = _norm_case(str(p.resolve(strict=False)))
            if is_write_tool and p_norm in own_allowed:
                continue
            if is_write_tool and own_sealed_dir is not None and _path_is_within(p, own_sealed_dir):
                continue
            for sub, root in protected_roots:
                if _path_is_within(p, root):
                    # Allow agent reading/writing ONLY inside its own sealed_drafts/<own_token> dir
                    if sub == "sealed_drafts" and own_sealed_dir is not None and _path_is_within(p, own_sealed_dir):
                        continue
                    return (
                        True,
                        f"TRAODOI_BLIND_ISOLATION: Phiên đang Rà Mù (blind_id={bid}); "
                        f"cấm truy cập {sub}/ trước khi mở niêm phong (blind_reveal_v1).",
                    )
            # Also block direct access to blind_active_sessions.json itself
            if _path_is_within(p, blind_active_sessions_path(home_path)):
                return (
                    True,
                    f"TRAODOI_BLIND_ISOLATION: Phiên đang Rà Mù (blind_id={bid}); "
                    "cấm đọc/sửa blind_active_sessions.json.",
                )
    return False, ""


def _read_sealed_index(home, blind_id: str) -> dict:
    path = sealed_index_path(home, blind_id)
    if not path.is_file():
        return {}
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
    index = _read_sealed_index(home, bid)
    if agent in index:
        raise BlindDuplicateCommitError(
            f"Agent '{agent}' đã có bản niêm phong trong sealed_index của blind_id={bid}; từ chối nộp trùng."
        )

    committed_at = at or _now_iso()
    payload_copy = json.loads(json.dumps(event_payload, ensure_ascii=False))
    payload_sha = compute_payload_sha256(payload_copy)

    sub_dir = sealed_submissions_dir(home, bid)
    sub_dir.mkdir(parents=True, exist_ok=True)
    _chmod_private(sub_dir.parent, is_dir=True)
    _chmod_private(sub_dir, is_dir=True)

    filename = f"{secrets.token_hex(16)}.json"
    sealed_path = sub_dir / filename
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

    index[agent] = {
        "file": filename,
        "payload_sha256": payload_sha,
        "committed_at": committed_at,
    }
    _write_json_private_atomic(sealed_index_path(home, bid), index)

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

    index = _read_sealed_index(home, bid)
    sub_dir = sealed_submissions_dir(home, bid)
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
        if not sealed_path.is_file():
            raise BlindIntegrityError(f"Thiếu tệp niêm phong của '{agent}' ({filename}).")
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


def cleanup_sealed_round(home, blind_id: str) -> None:
    """Remove plaintext sealed files, sealed index, and active session locks for ``blind_id``."""
    clear_blind_active(home, blind_id=blind_id)
    try:
        sub_dir = sealed_submissions_dir(home, blind_id)
        if sub_dir.exists():
            shutil.rmtree(sub_dir, ignore_errors=True)
    except BlindError:
        pass
    try:
        idx = sealed_index_path(home, blind_id)
        idx.unlink(missing_ok=True)
    except (BlindError, OSError):
        pass


def reveal_batch(
    home,
    thread_path,
    events,
    blind_round: dict,
    *,
    trigger: str,
    append_batch_fn,
    at: str | None = None,
) -> tuple[dict, list[dict]]:
    """Verify all committed sealed payloads and atomically reveal them into the thread.

    Caller MUST hold the thread write lock (``_thread_write_transaction``).
    Returns ``(reveal_event, revealed_payloads)``.
    """
    if trigger not in ("all_committed", "owner_early_reveal", "member_absent"):
        raise BlindError(f"trigger mở niêm phong không hợp lệ: {trigger!r}")
    bid = blind_round["blind_id"]

    # Idempotency / crash-recovery: if blind_reveal_v1 already landed, clean up and return it.
    for ev in events or ():
        if isinstance(ev, dict) and ev.get("kind") == "blind_reveal_v1" and ev.get("blind_id") == bid:
            cleanup_sealed_round(home, bid)
            return ev, []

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

    reveal_event = {
        "kind": "blind_reveal_v1",
        "blind_id": bid,
        "scope": blind_round["scope"],
        "origin": dict(blind_round["origin"]),
        "cycle": blind_round["cycle"],
        "round": blind_round["round"],
        "trigger": trigger,
        "revealed_agents": [agent for agent, _, _ in verified],
        "commit_digests": {agent: sha for agent, sha, _ in verified},
        "disagreement_matrix": disagreement,
        "at": revealed_at,
    }

    revealed_payloads: list[dict] = []
    for agent, sha, payload in verified:
        stamped = dict(payload)
        stamped["blind_id"] = bid
        stamped["blind_commit_sha256"] = sha
        revealed_payloads.append(stamped)

    # Atomic durable append: blind_reveal_v1 + all verified payloads in one write.
    append_batch_fn(thread_path, [reveal_event, *revealed_payloads])

    # Cleanup ONLY AFTER durable JSONL write succeeded.
    cleanup_sealed_round(home, bid)
    return reveal_event, revealed_payloads


def reconcile_blind_reveal(
    home,
    thread_path,
    *,
    read_events_fn,
    append_batch_fn,
    at: str | None = None,
) -> list[dict]:
    """Crash recovery: complete any committed-but-unrevealed round and clean stale locks.

    Caller MUST hold the thread write lock (``_thread_write_transaction``).
    """
    events = read_events_fn() or []
    st = blind_state(events)
    revealed: list[dict] = []

    for item in st["history"]:
        if item["phase"] == "revealed":
            # Clean any leftover files/locks if process crashed after JSONL write.
            if (
                sealed_index_path(home, item["blind_id"]).exists()
                or sealed_submissions_dir(home, item["blind_id"]).exists()
            ):
                cleanup_sealed_round(home, item["blind_id"])
            else:
                clear_blind_active(home, blind_id=item["blind_id"])
        elif item["phase"] == "cancelled":
            clear_blind_active(home, blind_id=item["blind_id"])
        elif item["phase"] == "collecting" and item.get("ready_to_reveal"):
            trigger = item.get("reveal_trigger") or "all_committed"
            reveal_ev, _ = reveal_batch(
                home,
                thread_path,
                events,
                item,
                trigger=trigger,
                append_batch_fn=append_batch_fn,
                at=at,
            )
            revealed.append(reveal_ev)
            events = read_events_fn() or []
    return revealed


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
