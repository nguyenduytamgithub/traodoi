"""Classify a Claude prompt by its local transcript envelope, never its text."""
import json
from pathlib import Path
import time


def claude_prompt_origin(payload):
    """Return human/background/unknown for this exact session and prompt.

    Claude writes transcripts asynchronously. Retry briefly, read a bounded tail,
    and refuse an automatic handover if the current envelope is unavailable.
    A historical human row, tool result or quoted JSON cannot authorize a bind.
    """
    session, prompt_id = payload.get('session_id'), payload.get('prompt_id')
    filename = payload.get('transcript_path')
    if not all(isinstance(value, str) and value for value in (session, prompt_id, filename)):
        return 'unknown'
    for attempt in range(6):
        try:
            with Path(filename).open('rb') as stream:
                stream.seek(0, 2)
                start = max(0, stream.tell() - 1024 * 1024)
                stream.seek(start)
                if start:
                    stream.readline()  # discard a possibly partial first record
                lines = stream.read().splitlines()
            for line in reversed(lines):
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if (not isinstance(row, dict) or row.get('type') != 'user'
                        or row.get('sessionId') != session or row.get('promptId') != prompt_id):
                    continue
                message = row.get('message')
                content = message.get('content') if isinstance(message, dict) else None
                if (isinstance(content, list) and content
                        and all(isinstance(item, dict) and item.get('type') == 'tool_result'
                                for item in content)):
                    continue  # tool responses reuse promptId, but are not submitted prompts
                origin = row.get('origin')
                kind = origin.get('kind') if isinstance(origin, dict) else None
                turn = row.get('turnOrigin')
                if (row.get('isMeta') is True or row.get('promptSource') == 'system'
                        or any(value not in (None, 'human') for value in (kind, turn))):
                    return 'background'
                if 'human' in (kind, turn):
                    return 'human'
                return 'unknown'
        except (OSError, ValueError):
            pass
        if attempt < 5:
            time.sleep(0.1)
    return 'unknown'
