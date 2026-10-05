"""Exercise the official compiled bridge in isolated homes, without live agents."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from datetime import datetime, timezone

from traodoi_bridge import RuntimePaths, append_jsonl, bind_session, canonical_project, read_mapping, session_lock, touch_app
from test_hook_payload import human_payload


def check_worktree_handover(executable, root):
    project = root / 'git project'
    worktree = root / 'linked worktree'
    def git(*args):
        subprocess.run(['git', *map(str, args)], check=True, capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    git('init', project)
    git('-C', project, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
        'commit', '--allow-empty', '-m', 'fixture')
    git('-C', project, 'worktree', 'add', '--detach', worktree)
    paths = RuntimePaths(root / 'worktree-bus')
    touch_app(paths, project, '')
    command = [str(executable), '--home', str(paths.home)]
    def run(*args, payload=None, expected_code=0):
        if payload:
            payload = json.dumps(human_payload(json.loads(payload), paths.home))
        result = subprocess.run([*command, *args], input=payload, capture_output=True,
            encoding='utf-8', timeout=12, cwd=worktree, creationflags=subprocess.CREATE_NO_WINDOW)
        assert result.returncode == expected_code, (result.returncode, result.stderr)
        return result.stdout + result.stderr
    results = []
    for agent in ('claude', 'codex'):
        bind_session(paths, agent, project, 'old')
        if agent == 'claude':
            out = run('hook', payload=json.dumps(dict(cwd=str(worktree), session_id='new',
                       hook_event_name='UserPromptSubmit', prompt='chào nhé')))
        else:
            out = run('join', '--as', agent, '--project', str(worktree), '--session', 'new', '--auto-bind')
        assert 'TRAODOI_CONNECTION=' in out
        for _ in range(3):
            touch_app(paths, project, '')
            assert read_mapping(paths.app_file(project))[agent + '_session'] == 'new'
            assert read_mapping(paths.bindings_file)['projects'][canonical_project(project)][agent + '_session'] == 'new'
        assert not run('join', '--as', agent, '--project', str(worktree), '--session', 'old')
        results.append(dict(agent=agent, case='direct-worktree-no-unread-persistent', result='pass'))
    before = paths.bindings_file.read_bytes()
    assert not run('hook', payload=json.dumps(dict(cwd=str(worktree), session_id='old',
        hook_event_name='UserPromptSubmit', prompt='<task-notification>finished</task-notification>')))
    assert before == paths.bindings_file.read_bytes()
    second = root / 'second live worktree'
    git('-C', project, 'worktree', 'add', '--detach', second)
    touch_app(paths, second, '')
    before = paths.bindings_file.read_bytes()
    assert 'TRAODOI_JOIN_ERROR=' in run('join', '--as', 'claude', '--project', str(worktree),
                                       '--session', 'other', '--bind', expected_code=2)
    assert before == paths.bindings_file.read_bytes()
    results.append(dict(case='worktree-background-and-ambiguity-refused', result='pass'))
    return results


def check(executable, root):
    """No GUI/trial backend: this harness is for official builds only."""
    manifest = json.loads((executable.parent / 'runtime-manifest.json').read_text(encoding='utf-8'))
    assert int(manifest['version'].split('.')[0]) >= 1, 'Run native DEMO separately on its test machine'
    results = []
    for agent in ('codex', 'claude'):
        for first in ('greeting', 'work'):
            project = root / f'{agent}-{first}' / 'Project có dấu'
            project.mkdir(parents=True)
            paths = RuntimePaths(project.parent / 'bus')
            session = f'accept-{agent}-{first}'
            touch_app(paths, project, '', pid=os.getpid())
            command = [str(executable), '--home', str(paths.home)]

            def run(*args, payload=None):
                if payload:
                    payload = json.dumps(human_payload(json.loads(payload), paths.home))
                result = subprocess.run([*command, *args], input=payload, capture_output=True,
                    encoding='utf-8', timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
                assert result.returncode == 0, (result.returncode, result.stderr)
                return result.stdout + result.stderr

            def work():
                append_jsonl(paths.home / 'threads/first.jsonl', {
                    'kind': 'meta', 'id': 'first', 'title': 'First work', 'max_rounds': 3,
                    'decider': 'user', 'opener': 'user', 'debate_allowed': False,
                    'project': os.path.normcase(str(project.resolve())),
                    'created_at': datetime.now(timezone.utc).isoformat(),
                })
                append_jsonl(paths.home / 'threads/first.jsonl', {
                    'kind': 'message', 'from': 'user', 'text': 'first app message',
                    'round': 1, 'agree': False, 'reply_protocol': 2,
                    'at': datetime.now(timezone.utc).isoformat(),
                })
                touch_app(paths, project, 'first', pid=os.getpid())

            if first == 'work':
                work()
            payload = dict(cwd=str(project), session_id=session)
            if agent == 'codex':
                greeting = run('join', '--as', agent, '--project', str(project),
                               '--session', session, '--auto-bind')
            else:
                greeting = run('hook', payload=json.dumps(dict(payload,
                    hook_event_name='UserPromptSubmit', prompt='hello')))
            assert read_mapping(paths.app_file(project))[agent + '_session'] == session
            if first == 'greeting':
                assert 'TRAODOI_CONNECTION=' in greeting
                assert not (paths.home / 'cursors' / (agent + '.json')).exists()
            if agent == 'claude':
                process = subprocess.Popen([*command, 'hook', '--timeout', '8'],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding='utf-8', creationflags=subprocess.CREATE_NO_WINDOW)
                try:
                    process.stdin.write(json.dumps(dict(payload, hook_event_name='Stop')))
                    process.stdin.close()
                    process.stdin = None
                    if first == 'greeting':
                        deadline = time.monotonic() + 5
                        while True:
                            assert process.poll() is None, 'Listener exited before first work'
                            holder = session_lock(paths, session)
                            if holder is None:
                                break
                            holder.close()
                            assert time.monotonic() < deadline, 'Listener failed to arm'
                            time.sleep(0.02)
                        work()
                    stdout, stderr = process.communicate(timeout=10)
                    assert process.returncode == 2, (process.returncode, stdout, stderr)
                    assert '[TRAODOI_WAKE]' in stderr and 'traodoi.py' not in stderr
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()
                delivered = run('join', '--as', agent, '--project', str(project), '--session', session)
            elif first == 'greeting':
                work()
                delivered = run('join', '--as', agent, '--project', str(project), '--session', session)
            else:
                delivered = greeting
            assert 'USER_REPLY_DUE=YES' in delivered and 'first app message' in delivered
            assert read_mapping(paths.home / 'cursors' / (agent + '.json')) == {'first': 1}
            results.append(dict(agent=agent, first=first, result='pass'))
            # Transfer to a second session and replay the exact background envelope
            # observed on the old desktop. Neither a notification nor an old join
            # may reclaim the new receiver. A real greeting may switch back.
            replacement = session + '-new'
            if agent == 'claude':
                replacement_greeting = run('hook', payload=json.dumps(dict(payload,
                    session_id=replacement, hook_event_name='UserPromptSubmit', prompt='chào nhé')))
                context = json.loads(replacement_greeting)['hookSpecificOutput']['additionalContext']
                assert '| first app message' in context
                assert 'TRAODOI_DECISION=' not in context and 'TRAODOI_POST_COMMAND=' not in context
                command_line = next(s.split('=', 1)[1] for s in context.splitlines()
                                    if s.startswith('TRAODOI_JOIN_COMMAND='))
                consumed = subprocess.run(command_line, capture_output=True, encoding='utf-8',
                                          timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
                assert consumed.returncode == 0, consumed.stderr
                assert 'USER_REPLY_DUE=YES' in consumed.stdout + consumed.stderr
                for prompt in ('<task-notification>\n<summary>Watcher completed</summary>\n</task-notification>',
                               '[TRAODOI_WAKE] Read the channel'):
                    assert not run('hook', payload=json.dumps(dict(payload,
                        hook_event_name='UserPromptSubmit', prompt=prompt)))
                    assert read_mapping(paths.app_file(project))['claude_session'] == replacement
            else:
                assert 'TRAODOI_CONNECTION=' in run('join', '--as', agent, '--project', str(project),
                                                    '--session', replacement, '--bind')
            assert not run('join', '--as', agent, '--project', str(project), '--session', session)
            assert read_mapping(paths.app_file(project))[agent + '_session'] == replacement
            if agent == 'claude':
                run('hook', payload=json.dumps(dict(payload,
                    hook_event_name='UserPromptSubmit', prompt='chào lại')))
            else:
                run('join', '--as', agent, '--project', str(project), '--session', session, '--bind')
            assert read_mapping(paths.app_file(project))[agent + '_session'] == session
            results.append(dict(agent=agent, first=first, case='handover-and-background', result='pass'))
    results.extend(check_worktree_handover(executable, root))
    return dict(version=manifest['version'], build_id=manifest['build_id'], cases=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, required=True)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='td-first-') as directory:
        result = check(args.exe.resolve(), Path(directory))
    output = json.dumps(result, indent=2)
    if args.report:
        args.report.write_text(output + '\n', encoding='utf-8')
    print(output)


if __name__ == '__main__':
    main()
