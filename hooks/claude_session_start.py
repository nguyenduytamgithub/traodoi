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
    try:
        context = resolve_app_context(paths)
        if context is None:
            return {}
        cwd_key = BindingRegistry.canonical_key(
            payload["cwd"], context.channel_id, "claude"
        )
        if cwd_key[0] != context.project_root:
            return {}
        if not AppLease.is_live(
            paths.app_lease_path,
            now=checked_at,
            process_alive=process_alive,
        ):
            return {}
        registry = BindingRegistry(paths.bindings_path)
        if registry.get(context.project_root, context.channel_id, "claude") is None:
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
            return {}
        joined = json.loads(completed.stdout)
        if not isinstance(joined, dict) or joined.get("status") != "joined":
            return {}
        context_text = json.dumps(
            joined, ensure_ascii=False, separators=(",", ":")
        )
        if len(context_text) > 8_500:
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
            binding = registry.get(context.project_root, context.channel_id, "claude")
            if binding is not None and binding["session_id"] == payload["session_id"]:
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
