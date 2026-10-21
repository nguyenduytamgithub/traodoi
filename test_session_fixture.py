"""Upgrade existing positive CLI fixtures to the explicit sender-session contract.

Only test harnesses import this. Negative/missing-session tests call the real CLI
directly (test_reply_session) so no production validation is bypassed.
"""
import json
import os
from pathlib import Path

import traodoi_bridge as bridge


def session_args(home, argv):
    args = list(argv)
    if not args or '--session' in args or '--compose-token' in args:
        return args
    operation = args[0]
    flag = '--from' if operation in ('post', 'ack') else '--for'
    if operation not in ('post', 'ack', 'next') or flag not in args or '--peek' in args:
        return args
    agent = args[args.index(flag)+1]
    if agent not in ('claude','codex'):
        return args
    if operation in ('post','ack'):
        path = Path(home)/'threads'/(args[1]+'.jsonl')
        if not path.is_file():
            return args
        project = json.loads(path.read_text(encoding='utf-8').splitlines()[0])['project']
        channel = args[1]
    else:
        if '--project' not in args:
            return args
        project = args[args.index('--project')+1]
        channel = ''
        for path in (Path(home)/'threads').glob('*.jsonl'):
            if json.loads(path.read_text(encoding='utf-8').splitlines()[0]).get('project') == bridge.canonical_project(project):
                channel = path.stem
                break
    paths = bridge.RuntimePaths(Path(home))
    state = bridge._read_app(paths, project)
    session = state.get(agent+'_session') or agent+'-1'
    if not state:
        bridge.touch_app(paths,project,channel,pid=os.getpid())
    if not state.get(agent+'_session'):
        bridge.bind_session(paths,agent,project,session)
    return [*args,'--session',session]
