"""Real-shaped Claude human envelopes for isolated hook/EXE fixtures only."""
import json
from pathlib import Path
import uuid


def human_payload(payload, directory):
    if payload.get('hook_event_name') != 'UserPromptSubmit':
        return payload
    payload = dict(payload)
    if 'transcript_path' in payload or 'prompt_id' in payload:
        return payload
    prompt_id = str(uuid.uuid4())
    path = Path(directory) / ('human-' + prompt_id + '.jsonl')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(type='user', sessionId=payload['session_id'],
        promptId=prompt_id, promptSource='sdk', turnOrigin='human', origin={'kind': 'human'},
        message={'role': 'user', 'content': payload.get('prompt', '')})) + '\n', encoding='utf8')
    return dict(payload, prompt_id=prompt_id, transcript_path=str(path))
