"""Exercise the official compiled bridge in isolated homes, without live agents."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from datetime import datetime, timezone

from traodoi_bridge import RuntimePaths, append_jsonl, read_mapping, session_lock, touch_app


def check(executable, root):
    """No GUI/trial backend: this acceptance harness is for official 1.x only."""
    manifest = json.loads((executable.parent / 'runtime-manifest.json').read_text(encoding='utf-8'))
    assert manifest['version'].startswith('1.'), 'Run native DEMO separately on its test machine'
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
                               '--session', session, '--bind')
            else:
                greeting = run('hook', payload=json.dumps(dict(payload,
                    hook_event_name='UserPromptSubmit', prompt='hello')))
            assert read_mapping(paths.app_file(project))[agent + '_session'] == session
            if first == 'greeting':
                assert not greeting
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
