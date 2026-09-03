from __future__ import annotations

import hashlib
import json
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from traodoi_bridge import (  # noqa: E402
    AppLease,
    BindingRegistry,
    RuntimePaths,
    WakeOutbox,
    resolve_app_context,
    try_process_lock,
    wake_has_unread_opponent,
)

_REMINDER = "[TRAODOI_WAKE] Tin moi dang cho; run standalone traodoi join now."


def _valid_payload(payload: Any) -> bool:
    if not isinstance(payload, Mapping) or payload.get("hook_event_name") != "Stop":
        return False
    if not isinstance(payload.get("session_id"), str) or not payload["session_id"].strip():
        return False
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd or not Path(cwd).is_absolute():
        return False
    return payload.get("stop_hook_active") in {None, True, False}


def waiter_lock_path(
    paths: RuntimePaths,
    channel_id: str,
    session_id: str,
    generation: int,
) -> Path:
    identity = json.dumps(
        [channel_id, "claude", session_id, generation],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return paths.home / "waiters" / (hashlib.sha256(identity).hexdigest() + ".lock")


def wait_for_claude_wake(
    payload: Any,
    *,
    paths: RuntimePaths | None = None,
    poll_interval: float = 5.0,
    max_wait: float = 32_390.0,
    clock: Callable[[], float] = time.monotonic,
    wall_clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    process_alive: Callable[[int], bool] | None = None,
) -> bool:
    if not _valid_payload(payload):
        return False
    if poll_interval <= 0 or poll_interval > 5:
        raise ValueError("poll_interval must be greater than zero and at most 5 seconds")
    if max_wait < 0:
        raise ValueError("max_wait must be non-negative")
    paths = RuntimePaths.resolve() if paths is None else paths
    try:
        context = resolve_app_context(paths)
        if context is None:
            return False
        cwd_key = BindingRegistry.canonical_key(
            payload["cwd"], context.channel_id, "claude"
        )
        if cwd_key[0] != context.project_root:
            return False
        registry = BindingRegistry(paths.bindings_path)
        binding = registry.get(context.project_root, context.channel_id, "claude")
        if binding is None or binding["session_id"] != payload["session_id"]:
            return False
        lock_path = waiter_lock_path(
            paths,
            context.channel_id,
            binding["session_id"],
            binding["generation"],
        )
        with try_process_lock(lock_path) as acquired:
            if not acquired:
                return False
            started = clock()
            outbox = WakeOutbox(paths.wake_outbox_path)
            while True:
                current_time = wall_clock()
                if not AppLease.is_live(
                    paths.app_lease_path,
                    now=current_time,
                    process_alive=process_alive,
                ):
                    return False
                current = registry.get(
                    context.project_root, context.channel_id, "claude"
                )
                if (
                    current is None
                    or current["session_id"] != binding["session_id"]
                    or current["generation"] != binding["generation"]
                ):
                    return False
                wake = outbox.pending_wake(
                    context.channel_id,
                    "claude",
                    binding["generation"],
                    now=current_time,
                )
                if wake is not None and wake_has_unread_opponent(paths, "claude", wake):
                    if outbox.mark_dispatched(
                        context.channel_id,
                        "claude",
                        binding["generation"],
                        wake_id=wake["wake_id"],
                        now=current_time,
                    ):
                        return True
                elapsed = clock() - started
                if elapsed >= max_wait:
                    return False
                sleep(min(poll_interval, max_wait - elapsed))
    except Exception:
        return False


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, UnicodeError):
        return 0
    if wait_for_claude_wake(payload):
        sys.stderr.write(_REMINDER + "\n")
        sys.stderr.flush()
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
