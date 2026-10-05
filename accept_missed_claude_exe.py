"""Check missed-Claude recovery through a verified EXE and disposable homes only."""
import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import traceback

import traodoi
import traodoi_bridge as bridge
from traodoi_exe import verify_runtime


NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def require(condition, message):
    if not condition:
        raise AssertionError(message)


class Fixture:
    """Source helpers create fixtures; only the supplied EXE executes hook behavior."""

    def __init__(self, exe, root):
        self.exe, self.root = exe, root
        self.project = root / 'root project'
        self.project.mkdir(parents=True)
        self.paths = bridge.RuntimePaths(root / 'bus')
        self.session, self.channel = 'existing-owner', 'case'
        self.children = []
        self.observations = {}
        self.env = dict(os.environ, TRAODOI_HOME=str(self.paths.home))
        self.touch()
        previous_bus = traodoi.BUS
        try:
            traodoi._set_bus(str(self.paths.home))
            with redirect_stdout(io.StringIO()):
                traodoi.cmd_new(argparse.Namespace(title='compiled missed-Claude fixture',
                    sender='user', id=self.channel, project=str(self.project), max_rounds=3,
                    decider='user', debate=False, text='initial fixture message', file=None,
                    from_gui=True))
        finally:
            traodoi._set_bus(previous_bus)
        self.touch()
        self.bind(self.session)

    def touch(self, *, stale=False):
        bridge.touch_app(self.paths, self.project, self.channel, pid=os.getpid(),
                         now=time.time() - 90 if stale else None)

    def bind(self, session):
        bridge.bind_session(self.paths, 'claude', self.project, session)

    def owner(self):
        return bridge.read_mapping(self.paths.app_file(self.project)).get('claude_session')

    def run(self, *args, payload=None, expected=0):
        result = subprocess.run([str(self.exe), '--home', str(self.paths.home), *map(str, args)],
            input=json.dumps(payload) if payload is not None else None,
            cwd=self.project, env=self.env, capture_output=True, encoding='utf-8',
            errors='replace', timeout=20, creationflags=NO_WINDOW)
        result.output = result.stdout + result.stderr
        if expected is not None:
            require(result.returncode == expected,
                    f'{args}: expected exit {expected}, got {result.returncode}; {result.output[-2000:]}')
        return result

    def hook(self, payload, *, expected=0, timeout=0):
        return self.run('hook', '--timeout', timeout, payload=payload, expected=expected)

    def stop(self, *, cwd=None, active=True):
        return dict(hook_event_name='Stop', cwd=str(cwd or self.project),
                    session_id=self.session, stop_hook_active=active)

    def prime_receipt(self):
        # Notification is not consumption: leave message 1 unread so a lost
        # receipt really would cause an incorrect replay after app recovery.
        cursor_dir = self.paths.home / 'cursors'
        cursor_dir.mkdir(exist_ok=True)
        for agent, sentinel in (('claude', 7), ('codex', 9)):
            (cursor_dir / (agent + '.json')).write_text(
                json.dumps({self.channel: 0, 'unrelated-preserved': sentinel}), encoding='utf-8')
        require('[TRAODOI_WAKE]' in self.hook(self.stop(active=False), expected=2).output,
                'initial unread message must produce a wake receipt')
        self.hook(self.stop())

    def snapshot(self):
        cursor_dir = self.paths.home / 'cursors'
        return (self.paths.bindings_file.read_bytes(),
                {p.name: p.read_bytes() for p in cursor_dir.glob('*.json')})

    def rows(self):
        path = self.paths.home / 'hook-diagnostics.jsonl'
        if not path.exists():
            return []
        rows = []
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # A writer may still be completing its final line.
        return rows

    def start_listener(self, payload=None):
        child = subprocess.Popen([str(self.exe), '--home', str(self.paths.home),
            'hook', '--timeout', '20', '--listen'], cwd=self.project, env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
        self.children.append(child)
        child.stdin.write(json.dumps(payload or self.stop()))
        child.stdin.close()
        child.stdin = None
        return child

    def wait_phase(self, child, phase, *, reason=None):
        deadline = time.monotonic() + 7
        while time.monotonic() < deadline:
            matches = [r for r in self.rows() if r.get('pid') == child.pid
                       and r.get('phase') == phase
                       and (reason is None or r.get('reason') == reason)]
            if matches:
                self.observations.setdefault('listener_transitions', []).append(
                    {k: matches[-1].get(k) for k in ('phase', 'reason', 'app_pid')})
                return matches[-1]
            if child.poll() is not None:
                out, err = child.communicate(timeout=2)
                raise AssertionError(f'listener exited {child.returncode} before {phase}/{reason}: {out + err}')
            time.sleep(0.05)
        raise AssertionError(f'listener never reached {phase}/{reason} within 7 seconds')

    def keep_waiting(self, child, seconds=0.3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            require(child.poll() is None,
                    f'listener exited {child.returncode} instead of retaining its owner')
            time.sleep(0.05)

    def finish_new_message(self, child, before):
        self.run('post', self.channel, '--from', 'user', '--text', 'new message after app restart')
        out, err = child.communicate(timeout=8)
        require(child.returncode == 2 and '[TRAODOI_WAKE]' in out + err,
                f'new message must wake exact owner with exit 2; got {child.returncode}: {out + err}')
        require(self.owner() == self.session, 'listener changed the existing owner')
        require(self.snapshot() == before, 'recovery modified bindings or consuming cursors')
        receipt = bridge.read_mapping(self.paths.claude_wake_file(self.project))
        require(receipt.get('upto') == 2, f'restart replayed the old message: receipt={receipt}')
        self.observations['wake_exit'] = child.returncode
        self.observations['wake_upto'] = receipt['upto']

    def delayed_submit(self, *, scheduled=False):
        transcript = self.root / 'desktop transcript.jsonl'
        transcript.write_text('', encoding='utf-8')
        payload = dict(hook_event_name='UserPromptSubmit', cwd=str(self.project),
                       session_id='human-window', prompt_id='exact-desktop-prompt',
                       transcript_path=str(transcript), prompt='ordinary fixture greeting')
        result = self.hook(payload)
        require('TRAODOI_CONNECTION=' not in result.output,
                'empty transcript must not authorize a connection')
        require(self.owner() == self.session, 'submit bound before its human envelope existed')
        require(transcript.read_bytes() == b'', 'submit modified the transcript fixture')
        # Model the actual ordering: the row cannot be written until submit returns.
        row = dict(type='user', sessionId='human-window', promptId='exact-desktop-prompt',
                   promptSource='system' if scheduled else 'sdk',
                   turnOrigin='scheduled' if scheduled else 'human',
                   origin={'kind': 'scheduled' if scheduled else 'human'},
                   isMeta=scheduled, message={'role': 'user', 'content': payload['prompt']})
        transcript.write_text(json.dumps(row) + '\n', encoding='utf-8')
        self.observations['transcript_written_after_submit_exit'] = True
        return payload

    @staticmethod
    def later(payload, event='PreToolUse', **changes):
        return dict(payload, hook_event_name=event, prompt=None, **changes)

    def worktree(self):
        def git(*args):
            subprocess.run(['git', '-c', 'core.hooksPath=' + str(self.root / 'no-hooks'),
                '-c', 'commit.gpgsign=false', *map(str, args)], check=True,
                capture_output=True, encoding='utf-8', errors='replace', timeout=20,
                creationflags=NO_WINDOW)
        git('init', self.project)
        git('-C', self.project, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
            'commit', '--allow-empty', '-m', 'disposable acceptance fixture')
        child = self.project / '.worktrees' / 'child project'
        git('-C', self.project, 'worktree', 'add', '--detach', child)
        return child

    def close(self):
        # Never enumerate/kill processes by name. Only reap children created above.
        for child in self.children:
            if child.poll() is None:
                child.terminate()
            try:
                child.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate(timeout=3)


def listener_stale_missing_restart(f):
    """Catches the old immediate return when bound_channel temporarily becomes None."""
    f.prime_receipt()
    before = f.snapshot()
    child = f.start_listener()
    f.wait_phase(child, 'waiting')
    f.touch(stale=True)
    f.wait_phase(child, 'unbound', reason='heartbeat_stale')
    f.keep_waiting(child)
    f.paths.app_file(f.project).unlink()
    f.wait_phase(child, 'unbound', reason='app_missing')
    f.keep_waiting(child)
    require(f.snapshot() == before, 'offline transitions changed bindings/cursors')
    f.touch()
    f.wait_phase(child, 'app_resumed')
    f.keep_waiting(child)
    f.finish_new_message(child, before)


def listener_starts_missing_without_replay(f):
    """Catches failure to recover persisted ownership or its prior wake receipt."""
    f.prime_receipt()
    before = f.snapshot()
    f.paths.app_file(f.project).unlink()
    child = f.start_listener()
    f.wait_phase(child, 'waiting')
    f.keep_waiting(child)
    f.touch()
    f.wait_phase(child, 'app_resumed')
    f.keep_waiting(child)
    f.finish_new_message(child, before)


def deferred_human_pretool_and_no_replay(f):
    """Catches missing deferred verification and replay of a consumed identity."""
    payload = f.delayed_submit()
    result = f.hook(f.later(payload))
    require(f.owner() == 'human-window', 'PreToolUse did not bind the exact delayed human envelope')
    value = json.loads(result.output)['hookSpecificOutput']
    require(value['hookEventName'] == 'PreToolUse', 'wrong hook response envelope')
    context = value['additionalContext']
    require('TRAODOI_CONNECTION=' in context and 'TRAODOI_JOIN_COMMAND=' in context,
            'verified human did not receive connection/join advisory')
    require('TRAODOI_DECISION=' not in context, 'connection advisory granted execution')
    f.bind('newer-owner')
    replay = f.hook(f.later(payload))
    require(f.owner() == 'newer-owner' and not replay.output, 'consumed identity reclaimed a later owner')


def deferred_wrong_identity_never_binds(f):
    """Catches accepting a pending prompt through a different ID/session/path/agent."""
    payload = f.delayed_submit()
    for changes in ({'prompt_id': 'foreign'}, {'prompt_id': None}, {'session_id': 'foreign'},
                    {'transcript_path': str(f.root / 'foreign.jsonl')}, {'agent_id': 'child-agent'}):
        wrong = f.later(payload)
        wrong.update(changes)
        result = f.hook(wrong)
        require(f.owner() == f.session and not result.output, f'foreign identity bound: {changes}')


def deferred_scheduled_never_binds(f):
    """Catches authorizing SDK-looking text whose exact envelope is scheduled."""
    payload = f.delayed_submit(scheduled=True)
    result = f.hook(f.later(payload))
    require(f.owner() == f.session and not result.output, 'scheduled envelope replaced the owner')


def deferred_human_cannot_overtake_owner(f):
    """Catches a delayed human receipt reclaiming a newer window binding."""
    payload = f.delayed_submit()
    f.bind('newer-owner')
    result = f.hook(f.later(payload))
    require(f.owner() == 'newer-owner' and not result.output, 'pending identity overtook a newer owner')


def deferred_no_tool_stop_fallback(f):
    """Catches a human turn with no tools never being connected after submit."""
    payload = f.delayed_submit()
    result = f.hook(f.later(payload, 'Stop', stop_hook_active=False), expected=2)
    require(f.owner() == 'human-window' and '[TRAODOI_WAKE]' in result.output,
            'no-tool Stop did not bind and request one join')
    result = f.hook(f.later(payload, 'Stop', stop_hook_active=True))
    require(not result.output, 'no-tool Stop fallback emitted duplicate wake')


def worktree_stale_root_diagnostic(f):
    """Catches logging app_missing at the child instead of the stale owned root."""
    child = f.worktree()
    f.touch(stale=True)
    before = f.snapshot()
    f.hook(f.stop(cwd=child), timeout=0)
    stale = [r for r in f.rows() if r.get('phase') == 'unbound'
             and r.get('reason') == 'heartbeat_stale']
    require(stale, 'stale root was not diagnosed as heartbeat_stale')
    root = bridge.canonical_project(f.project)
    require(stale[-1].get('project') == root and stale[-1].get('app_pid') == os.getpid(),
            'diagnostic did not identify the actual root app')
    require(any(r.get('hook_cwd') == str(child) and r.get('project') == root for r in f.rows()),
            'diagnostic lost hook cwd versus resolved root')
    require(f.snapshot() == before, 'diagnosis changed bindings or cursors')
    f.observations['root_reason'] = stale[-1]['reason']


def compose_refusal(f, reason):
    child = f.worktree()
    f.touch(stale=True) if reason == 'heartbeat_stale' else f.paths.app_file(f.project).unlink()
    before = f.snapshot()
    thread = f.paths.home / 'threads' / (f.channel + '.jsonl')
    thread_before = thread.read_bytes()
    result = f.run('compose', '--as', 'claude', '--project', child, '--session', f.session, expected=None)
    require(result.returncode != 0, 'offline compose unexpectedly granted a proactive turn')
    require(reason in result.output and bridge.canonical_project(f.project) in result.output,
            f'compose omitted actual root/reason {reason}: {result.output}')
    require('TRAODOI_POST_COMMAND=' not in result.output, 'offline compose offered a post command')
    require(f.snapshot() == before and thread.read_bytes() == thread_before,
            'refused compose wrote bindings, cursors or thread events')
    f.observations['compose_reason'] = reason


def check(exe, root):
    manifest = verify_runtime(exe.parent)
    cases = [listener_stale_missing_restart, listener_starts_missing_without_replay,
             deferred_human_pretool_and_no_replay, deferred_wrong_identity_never_binds,
             deferred_scheduled_never_binds, deferred_human_cannot_overtake_owner,
             deferred_no_tool_stop_fallback, worktree_stale_root_diagnostic]
    named = [(case.__name__, case) for case in cases] + [
        ('worktree_compose_stale_refusal', lambda f: compose_refusal(f, 'heartbeat_stale')),
        ('worktree_compose_missing_refusal', lambda f: compose_refusal(f, 'app_missing'))]
    results = []
    for name, case in named:
        fixture = None
        started = time.monotonic()
        result = dict(name=name, passed=False)
        try:
            fixture = Fixture(exe, root / name)
            case(fixture)
            result['passed'] = True
        except Exception as exc:
            result.update(error_type=type(exc).__name__, error=str(exc), traceback=traceback.format_exc())
        finally:
            if fixture is not None:
                fixture.close()
                result['observations'] = fixture.observations
            result['seconds'] = round(time.monotonic() - started, 3)
        results.append(result)
        print(('PASS ' if result['passed'] else 'FAIL ') + name, flush=True)
    return dict(version=manifest['version'], build_id=manifest['build_id'], exe=str(exe),
                passed=all(case['passed'] for case in results), cases=results,
                limit='Actual compiled CLI with synthetic desktop envelopes and disposable homes; '
                      'no live Claude Desktop turn, GUI outage, installation or user-state mutation.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='td-missed-claude-') as directory:
        result = check(args.exe.resolve(strict=True), Path(directory))
    text = json.dumps(result, ensure_ascii=False, indent=2)
    args.report.write_text(text + '\n', encoding='utf-8')
    print(text)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
