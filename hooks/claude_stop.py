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
    reconcile_recipient_wakes,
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


def _degrade_exact_owner(
    registry: BindingRegistry | None,
    context: Any,
    binding: Mapping[str, Any] | None,
    *,
    checked_at: float,
) -> None:
    if registry is None or context is None or binding is None:
        return
    try:
        registry.update_adapter_receipt(
            context.project_root,
            context.channel_id,
            "claude",
            expected_session_id=binding["session_id"],
            expected_generation=binding["generation"],
            adapter_receipt={
                "adapter": "claude_hooks",
                "session_id": binding["session_id"],
                "generation": binding["generation"],
                "verified": False,
                "healthy": False,
                "checked_at": checked_at,
                "error": "claude Stop adapter failed",
            },
            now=checked_at,
        )
    except Exception:
        pass


def _mark_known_wake_failed(
    outbox: WakeOutbox | None,
    context: Any,
    binding: Mapping[str, Any] | None,
    wake: Mapping[str, Any] | None,
    dispatch: Mapping[str, Any] | None,
    *,
    checked_at: float,
) -> None:
    """Record a certain pre-reminder failure without retrying in this process."""

    if outbox is None or context is None or binding is None or wake is None:
        return
    try:
        owned = dispatch
        if owned is None:
            owned = outbox.begin_dispatch(
                context.channel_id,
                "claude",
                binding["generation"],
                project_root=context.project_root,
                wake_id=wake["wake_id"],
                now=checked_at,
            )
        if owned is not None:
            outbox.mark_failed(
                context.channel_id,
                "claude",
                binding["generation"],
                project_root=context.project_root,
                wake_id=wake["wake_id"],
                dispatch_id=owned["dispatch_id"],
                error="claude Stop adapter failed",
                now=checked_at,
            )
    except Exception:
        pass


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
    on_wake: Callable[[], None] | None = None,
) -> bool:
    if not _valid_payload(payload):
        return False
    if poll_interval <= 0 or poll_interval > 5:
        raise ValueError("poll_interval must be greater than zero and at most 5 seconds")
    if max_wait < 0:
        raise ValueError("max_wait must be non-negative")
    paths = RuntimePaths.resolve() if paths is None else paths
    context = None
    registry = None
    binding = None
    outbox = None
    wake = None
    dispatch = None
    current_time = time.time()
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
            outbox = WakeOutbox(
                paths.wake_outbox_path,
                default_project_root=context.project_root,
            )
            while True:
                current_time = wall_clock()
                if not AppLease.is_live(
                    paths.app_lease_path,
                    now=current_time,
                    process_alive=process_alive,
                ):
                    return False
                reconcile_recipient_wakes(
                    paths,
                    project_root=context.project_root,
                    channel_id=context.channel_id,
                    agents=("claude",),
                    now=current_time,
                    process_alive=process_alive,
                )
                with registry.endpoint_guard(
                    context.project_root, context.channel_id, "claude"
                ):
                    current = registry.get(
                        context.project_root, context.channel_id, "claude"
                    )
                    if (
                        current is None
                        or current["session_id"] != binding["session_id"]
                        or current["generation"] != binding["generation"]
                    ):
                        return False
                    if not AppLease.is_live(
                        paths.app_lease_path,
                        now=current_time,
                        process_alive=process_alive,
                    ):
                        return False
                    wake = outbox.pending_wake(
                        context.channel_id,
                        "claude",
                        binding["generation"],
                        project_root=context.project_root,
                        now=current_time,
                    )
                    if wake is not None and wake_has_unread_opponent(
                        paths, "claude", wake
                    ):
                        dispatch = outbox.begin_dispatch(
                            context.channel_id,
                            "claude",
                            binding["generation"],
                            project_root=context.project_root,
                            wake_id=wake["wake_id"],
                            now=current_time,
                        )
                        if dispatch is not None and outbox.mark_dispatched(
                            context.channel_id,
                            "claude",
                            binding["generation"],
                            project_root=context.project_root,
                            wake_id=wake["wake_id"],
                            dispatch_id=dispatch["dispatch_id"],
                            now=current_time,
                        ):
                            if on_wake is not None:
                                on_wake()
                            return True
                        dispatch = None
                elapsed = clock() - started
                if elapsed >= max_wait:
                    return False
                sleep(min(poll_interval, max_wait - elapsed))
    except Exception:
        _degrade_exact_owner(
            registry, context, binding, checked_at=current_time
        )
        _mark_known_wake_failed(
            outbox,
            context,
            binding,
            wake,
            dispatch,
            checked_at=current_time,
        )
        return False


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, UnicodeError):
        return 0
    def emit_reminder() -> None:
        sys.stderr.write(_REMINDER + "\n")
        sys.stderr.flush()

    if wait_for_claude_wake(payload, on_wake=emit_reminder):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
