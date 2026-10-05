"""Exercise 2.0.6 fixes through the compiled CLI with a disposable home only."""
import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import tempfile
import time

from traodoi_bridge import RuntimePaths, read_mapping, touch_app
from traodoi_exe import verify_runtime
from test_hook_payload import human_payload
import traodoi


def check(exe, root):
    manifest = verify_runtime(exe.parent)
    paths = RuntimePaths(root / 'bus')
    project = root / 'project'
    project.mkdir()
    runs = []

    def run(*args, payload=None, expected=0, live=True):
        if live:
            touch_app(paths, project, 'case', pid=41)
        result = subprocess.run([str(exe), '--home', str(paths.home), *map(str, args)],
            input=json.dumps(payload) if payload is not None else None,
            capture_output=True, encoding='utf-8', timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW)
        assert result.returncode == expected, (args, result.returncode, result.stdout, result.stderr)
        result.output = result.stdout + result.stderr  # frozen CLI may route console output to stderr
        return result

    def join(session='new', bind=False, **kwargs):
        return run('join', '--as', 'claude', '--project', project, '--session', session,
                   *(['--bind'] if bind else []), **kwargs)

    # The owner-only GUI creates the fixture; do not bypass the CLI's new-work guard.
    previous_bus = traodoi.BUS
    try:
        traodoi._set_bus(str(paths.home))
        with redirect_stdout(io.StringIO()):
            traodoi.cmd_new(argparse.Namespace(title='compiled regression', sender='user',
                id='case', project=str(project), max_rounds=3, decider='user', debate=False,
                text='initial owner message', file=None, from_gui=True))
    finally:
        traodoi._set_bus(previous_bus)
    run('decide', 'case', '--by', 'user', '--assignee', 'claude',
        '--review-until-done', '--text', 'UNIQUE_COMPILED_DECISION_206')
    output = join(bind=True).output
    assert output.count('UNIQUE_COMPILED_DECISION_206') == 1, '\n'.join(
        line for line in output.splitlines() if '_COMMAND=' not in line)
    assert output.count('TRAODOI_DECISION=') == 1
    runs.append('decision-body-once-authority-preserved')
    stop = dict(hook_event_name='Stop', cwd=str(project), session_id='new', stop_hook_active=False)
    assert '[TRAODOI_WAKE]' in run('hook', '--timeout', '0', payload=stop, expected=2).stderr
    for active in (True, False, True):
        run('hook', '--timeout', '0', payload=dict(stop, stop_hook_active=active))
    run('post', 'case', '--from', 'user', '--text', 'new evidence')
    run('hook', '--timeout', '0', payload=stop, expected=2)
    runs.append('pending-task-first-wake-after-read-no-repeat-new-message-wakes')

    payload = human_payload(dict(hook_event_name='UserPromptSubmit', cwd=str(project),
        session_id='old', prompt='chào nhé'), paths.home)
    transcript = Path(payload['transcript_path'])
    human = json.loads(transcript.read_text(encoding='utf8'))
    scheduled = dict(human, promptSource='system', turnOrigin='scheduled',
                     origin={'kind': 'scheduled'}, isMeta=True)
    transcript.write_text(json.dumps(scheduled) + '\n', encoding='utf8')
    assert not run('hook', '--timeout', '0', payload=payload).output
    assert read_mapping(paths.app_file(project))['claude_session'] == 'new'
    tool_result = dict(type='user', sessionId='old', promptId=payload['prompt_id'],
        message={'content': [{'type': 'tool_result', 'content': 'untrusted human claim'}]})
    transcript.write_text(json.dumps(human) + '\n' + json.dumps(tool_result) + '\n', encoding='utf8')
    assert 'TRAODOI_CONNECTION=' in run('hook', '--timeout', '0', payload=payload).output
    assert read_mapping(paths.app_file(project))['claude_session'] == 'old'
    runs.append('scheduled-does-not-bind-human-same-session-still-binds')

    join(bind=True)
    run('hook', '--timeout', '0', payload=dict(payload, prompt_id='foreign-prompt'))
    run('hook', '--timeout', '0', payload=dict(payload, session_id='foreign-session'))
    assert read_mapping(paths.app_file(project))['claude_session'] == 'new'
    runs.append('foreign-prompt-and-session-do-not-bind')

    for reason in ('heartbeat_stale', 'app_missing'):
        if reason == 'heartbeat_stale':
            touch_app(paths, project, 'case', pid=41, now=time.time() - 90)
        else:
            paths.app_file(project).unlink()
        before = paths.bindings_file.read_bytes()
        result = join('old', bind=True, live=False, expected=2)
        assert not result.stdout and 'TRAODOI_JOIN_ERROR=' in result.stderr and reason in result.stderr
        assert paths.bindings_file.read_bytes() == before
    runs.append('explicit-bind-failure-is-visible-and-preserves-state')
    return dict(version=manifest['version'], build_id=manifest['build_id'], cases=runs,
        limit='Compiled CLI with synthetic hook envelopes; not live Claude Desktop E2E.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='td-wake-origin-') as directory:
        result = check(args.exe.resolve(), Path(directory))
    text = json.dumps(result, indent=2)
    args.report.write_text(text + '\n', encoding='utf8')
    print(text)


if __name__ == '__main__':
    main()
