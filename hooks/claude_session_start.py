from __future__ import annotations

import json
import os
import subprocess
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
    resolve_app_context,
)


def _valid_payload(payload: Any) -> bool:
    if not isinstance(payload, Mapping):
        return False
    if payload.get("hook_event_name") != "SessionStart":
        return False
    if not isinstance(payload.get("session_id"), str) or not payload["session_id"].strip():
        return False
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd or not Path(cwd).is_absolute():
        return False
    return payload.get("source") is None or isinstance(payload.get("source"), str)


def _degrade_exact_owner(
    registry: BindingRegistry | None,
    context: Any,
    binding: Mapping[str, Any] | None,
    *,
    checked_at: float,
) -> None:
    """Best-effort health write for only the owner that this hook observed."""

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
                "error": "claude SessionStart adapter failed",
            },
            now=checked_at,
        )
    except Exception:
        pass


def handle_session_start(
    payload: Any,
    *,
    paths: RuntimePaths | None = None,
    now: float | None = None,
    process_alive: Callable[[int], bool] | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Join one exact Claude binding; all invalid/unavailable states are clean no-ops."""

    if not _valid_payload(payload):
        return {}
    paths = RuntimePaths.resolve() if paths is None else paths
    checked_at = time.time() if now is None else float(now)
    context = None
    registry = None
    failure_binding = None
    try:
        context = resolve_app_context(paths)
        if context is None:
            return {}
        cwd_key = BindingRegistry.canonical_key(
            payload["cwd"], context.channel_id, "claude"
        )
        if cwd_key[0] != context.project_root:
            return {}
        registry = BindingRegistry(paths.bindings_path)
        observed_binding = registry.get(
            context.project_root, context.channel_id, "claude"
        )
        if observed_binding is None:
            return {}
        if observed_binding["session_id"] == payload["session_id"]:
            failure_binding = observed_binding
        if not AppLease.is_live(
            paths.app_lease_path,
            now=checked_at,
            process_alive=process_alive,
        ):
            return {}
        environment = os.environ.copy()
        environment["TRAODOI_HOME"] = str(paths.home)
        command = [
            sys.executable,
            str(REPO_ROOT / "traodoi.py"),
            "join",
            "--as",
            "claude",
            "--project",
            context.project_root,
            "--channel",
            context.channel_id,
            "--session",
            payload["session_id"],
            "--json",
        ]
        completed = runner(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=8,
            cwd=str(REPO_ROOT),
            env=environment,
        )
        if completed.returncode != 0 or not completed.stdout.strip():
            _degrade_exact_owner(
                registry, context, failure_binding, checked_at=checked_at
            )
            return {}
        joined = json.loads(completed.stdout)
        if isinstance(joined, dict) and joined.get("status") in {
            "unconfigured",
            "app_inactive",
            "unbound",
            "missing_session",
            "occupied",
        }:
            return {}
        if not isinstance(joined, dict) or joined.get("status") != "joined":
            _degrade_exact_owner(
                registry, context, failure_binding, checked_at=checked_at
            )
            return {}
        channel_data = joined.get("untrusted_channel_data")
        used_binding = (
            channel_data.get("binding") if isinstance(channel_data, dict) else None
        )
        used_generation = (
            used_binding.get("generation") if isinstance(used_binding, dict) else None
        )
        if (
            not isinstance(used_binding, dict)
            or used_binding.get("session_id") != payload["session_id"]
            or isinstance(used_generation, bool)
            or not isinstance(used_generation, int)
            or used_generation <= 0
        ):
            _degrade_exact_owner(
                registry, context, failure_binding, checked_at=checked_at
            )
            return {}
        context_text = json.dumps(
            joined, ensure_ascii=False, separators=(",", ":")
        )
        if len(context_text) > 8_500:
            _degrade_exact_owner(
                registry, context, failure_binding, checked_at=checked_at
            )
            return {}
        hook_result = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": context_text,
            }
        }
        # The join output and cursor are already committed. Receipt health must
        # never suppress that delivered context if its observational write fails.
        try:
            registry.update_adapter_receipt(
                context.project_root,
                context.channel_id,
                "claude",
                expected_session_id=used_binding["session_id"],
                expected_generation=used_generation,
                adapter_receipt={
                    "adapter": "claude_hooks",
                    "session_id": used_binding["session_id"],
                    "generation": used_generation,
                    "verified": True,
                    "healthy": True,
                    "checked_at": checked_at,
                },
                now=checked_at,
            )
        except Exception:
            pass
        return hook_result
    except Exception:
        _degrade_exact_owner(
            registry, context, failure_binding, checked_at=checked_at
        )
        return {}


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, UnicodeError):
        payload = None
    result = handle_session_start(payload)
    sys.stdout.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
