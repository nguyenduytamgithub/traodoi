"""Exercise actual Claude hook processes in disposable data, never live sessions."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from traodoi_bridge import RuntimePaths, bind_session, canonical_project, touch_app


def run_suite(command):
    with tempfile.TemporaryDirectory(prefix='traodoi-wake-') as temp:
        home=Path(temp)
        env=dict(os.environ,TRAODOI_HOME=temp)
        paths=RuntimePaths(home)
        history=home/'threads/work.jsonl'
        history.parent.mkdir()
        history.write_text(json.dumps(dict(kind='meta',id='work',title='Wake fixture',
            project=canonical_project(home),decider='user',max_rounds=3))+'\n',encoding='utf-8')
        def post(text):
            with history.open('a',encoding='utf-8') as stream:
                stream.write(json.dumps({'kind':'message','from':'user','text':text,'reply_protocol':2})+'\n')
        touch_app(paths,home,'work',pid=os.getpid())
        bind_session(paths,'claude',home,'fixture-session')
        log=home/'hook-diagnostics.jsonl'
        def hook(active,expected,cwd=None,reason=None):
            touch_app(paths,home,'work',pid=os.getpid())
            result=subprocess.run([*command,'--home',temp,'hook','--timeout','0'],env=env,
                input=json.dumps(dict(hook_event_name='Stop',cwd=str(cwd or temp),session_id='fixture-session',stop_hook_active=active)),
                capture_output=True,text=True,encoding='utf-8',timeout=20)
            assert result.returncode==expected,(result.returncode,result.stdout,result.stderr)
            assert ('[TRAODOI_WAKE]' in result.stderr)==(expected==2)
            rows=[json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
            assert rows[-1]['phase']=='exit' and rows[-1]['code']==expected
            assert rows[-1]['reason']==(reason or ('wake' if expected==2 else 'timeout'))
        post('first')
        hook(True,0) # Upgrade without a receipt retains legacy behavior.
        hook(False,2)
        hook(True,2,reason='stop_reminder') # SPEC V6.5 G: one reminder per notified snapshot.
        hook(True,0) # No join/ACK: same delivered message must not repeat.
        valid=json.loads(paths.claude_wake_file(home).read_text(encoding='utf-8'))
        post('before join unread')
        for state in ('{broken',json.dumps(dict(valid,session='foreign')),json.dumps(dict(valid,channel='foreign'))):
            paths.claude_wake_file(home).write_text(state,encoding='utf-8')
            hook(True,0)
        paths.claude_wake_file(home).write_text(json.dumps(valid),encoding='utf-8')
        hook(True,2)
        hook(True,2,reason='stop_reminder')
        hook(True,0)
        joined=subprocess.run([*command,'--home',temp,'join','--as','claude','--project',temp,
            '--session','fixture-session'],env=env,capture_output=True,text=True,encoding='utf-8',timeout=20)
        assert joined.returncode==0 and 'first' in joined.stdout+joined.stderr and 'before join unread' in joined.stdout+joined.stderr
        post('arrived mid-turn')
        hook(True,2) # Must not depend on any later post.
        hook(True,2,reason='stop_reminder')
        hook(True,0)
        post('newer unread after broken receipt')
        paths.claude_wake_file(home).write_text('{broken',encoding='utf-8')
        hook(True,2) # Consumed cursor prevents broken receipt from hiding unread arrival.
        hook(True,2,reason='stop_reminder')
        hook(True,0)
        malformed=subprocess.run([*command,'--home',temp,'hook','--timeout','0'],env=env,
            input='{PRIVATE_PROMPT_SENTINEL',capture_output=True,text=True,encoding='utf-8',timeout=20)
        assert (malformed.returncode,malformed.stdout,malformed.stderr)==(0,'','')
        logged=log.read_text(encoding='utf-8')
        rows=[json.loads(line) for line in logged.splitlines()]
        assert rows[-1]['reason']=='exception' and rows[-2]['error_type']=='JSONDecodeError'
        assert 'PRIVATE_PROMPT_SENTINEL' not in logged
        def git(*args): subprocess.run(['git',*args],check=True,capture_output=True)
        git('init',temp)
        git('-C',temp,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
            'commit','--allow-empty','-m','fixture')
        worktree=home/'.worktrees/linked project'
        git('-C',temp,'worktree','add','--detach',str(worktree))
        before=paths.bindings_file.read_bytes()
        post('linked cwd arrival')
        hook(False,2,worktree)
        joined=subprocess.run([*command,'--home',temp,'join','--as','claude','--project',str(worktree),
            '--session','fixture-session','--bind'],env=env,capture_output=True,text=True,encoding='utf-8',timeout=20)
        assert joined.returncode==0 and 'linked cwd arrival' in joined.stdout+joined.stderr
        assert paths.bindings_file.read_bytes()==before
    print('PASS: actual hook wake, no-repeat, receipts, safe diagnostics and linked-worktree hook/join')


if __name__=='__main__':
    exe=Path(sys.argv[1]).resolve(strict=True)
    assert exe.suffix.lower()=='.exe'
    verified=subprocess.run([str(exe),'--exe-verify-runtime',str(exe.parent)],capture_output=True,timeout=30)
    assert verified.returncode==0
    run_suite([str(exe)])
