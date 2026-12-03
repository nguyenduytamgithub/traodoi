"""Event-derived independent audit progress, without IO, grants or dispatch.

Only the command/dispatch boundary can establish native identity, owner intent
and current on-disk artifacts. Valid-looking synthetic events are not runtime
proof. This fold records their checked identities; it never creates a round,
changes a binding, replays an execution grant or sends a message by itself.
"""
import copy
import hashlib
import json
import re

from traodoi_agents import (AI_AGENTS, AUDIT_REPORT_KINDS, CONVERSATION_KINDS,
    DECISION_KINDS, LEGACY_AI_AGENTS, MESSAGE_KINDS, REPORT_KINDS,
    decision_group, decision_roles, derive_reviewers, normalize_group,
    session_key, work_participants)

_AGENTS=AI_AGENTS
# SPEC V6.5 H: owner Discussion scopes stamped with this policy keep one round open as an
# exchange until all auditors accept one digest. Scopes without the field are 4.0.1 legacy.
# exchange_v2 carries explicit participants including Antigravity so legacy readers refuse it locally.
EXCHANGE_POLICY='exchange_v1'
EXCHANGE_POLICY_V2='exchange_v2'
EXCHANGE_POLICIES=frozenset((EXCHANGE_POLICY,EXCHANGE_POLICY_V2))
# SPEC 4.0.5 V2 C: deep CHỐT review levels 2/3 stamped with this policy count only rounds that
# end in PASS; changes_requested repairs inside the round. Scopes without the field keep 4.0.4.
# pass_rounds_v2 carries explicit participants including Antigravity so legacy readers refuse it locally.
REVIEW_PASS_POLICY='pass_rounds_v1'
REVIEW_PASS_POLICY_V2='pass_rounds_v2'
REVIEW_PASS_POLICIES=frozenset((REVIEW_PASS_POLICY,REVIEW_PASS_POLICY_V2))
ITERATIVE_POLICIES=frozenset(('iterative_v1','iterative_v2'))
_SHA=re.compile(r'[0-9a-f]{64}\Z')
_ID=re.compile(r'[A-Za-z0-9_-]{1,128}\Z')


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
        separators=(',',':'),allow_nan=False).encode('utf-8')).hexdigest()


def package_digest(package):
    if (not isinstance(package,dict) or set(package)!={'request','spec','artifacts'}
            or any(not isinstance(package[key],str) or not package[key].strip()
                   for key in ('request','spec')) or not isinstance(package['artifacts'],dict)):
        raise ValueError('Audit input needs the original request, SPEC and complete artifact map.')
    return _digest(package)


def _id(value):return isinstance(value,str) and _ID.fullmatch(value) is not None
def _sha(value):return isinstance(value,str) and _SHA.fullmatch(value) is not None
def _integer(value):return type(value) is int


def normalize_level(value):
    if (type(value) is int and value in (1,2,3)) or value=='N':return value
    raise ValueError('Mức rà phải là thường (1), 2, 3 hoặc N.')


def _origin(state,event):
    value=event.get('origin')
    return (isinstance(value,dict) and set(value)==set(state['origin'])
        and all(type(value[key]) is type(expected) and value[key]==expected
                for key,expected in state['origin'].items()))


def _owner_of(events,origin):
    index=0
    for event in events:
        if event.get('kind') in CONVERSATION_KINDS:
            index+=1
            if index==origin['owner_index']:
                return event if event.get('owner_action_id')==origin['owner_action_id'] else None
    return None


def autostart_grant(events,kind,app):
    """SPEC V6.5 A / 4.1.0: the owner's auto-Start grant for the current scope, or None (manual).

    Pins sessions (and revisions when recorded) of every selected member in the
    confirmed group. Stop, close/terminal, a new origin, the owner's off switch,
    any member session change, or a pinned revision bump revoke it. Legacy 2-agent
    events without auto_start_revisions preserve same-SID refresh compatibility.
    Peer text, autonomy or wakes can never create it.
    """
    state=audit_state(events,kind)
    if not state or state['audit_stopped'] or state['phase'] in _TERMINAL:return None
    if state.get('presence_changed'):return None
    owner=_owner_of(events,state['origin'])
    if not owner or owner.get('from')!='user' or owner.get('auto_start') is not True:return None
    pair=owner.get('auto_start_pair')
    group=state.get('origin_active') or state.get('group') or state['participants']
    expected_keys={session_key(agent) for agent in group}
    if (not isinstance(pair,dict) or set(pair)!=expected_keys or not isinstance(app,dict)
            or any(app.get(key)!=value for key,value in pair.items())):
        return None
    revisions=owner.get('auto_start_revisions')
    if revisions is not None:
        reopened=next((event for event in reversed(events)
            if event.get('kind')=='audit_reopen' and event.get('from')=='user'
            and _origin(state,event) and _id(event.get('owner_action_id'))
            and _sha(event.get('owner_action_hash')) and 'auto_start_revisions' in event),None)
        if reopened is not None:
            revisions=reopened['auto_start_revisions']
        if not isinstance(revisions,dict) or not revisions:
            return None
        for key,expected in revisions.items():
            if key not in ('binding_revision','antigravity_binding_revision') or type(expected) is not int or expected<0:
                return None
            if app.get(key,0)!=expected:
                return None
    if any(event.get('kind')=='audit_autostart' and event.get('from')=='user' and event.get('on') is False
            and _origin(state,event) for event in events):
        return None
    # CHỐT #327 (G): "Bấm ngay" belongs to this same owner event, so every revocation above covers it.
    grant=dict(origin=copy.deepcopy(state['origin']),pair=dict(pair),force=owner.get('force_start') is True)
    if revisions is not None:
        grant['revisions']=dict(revisions)
    return grant


def _new(event,index,kind,closed,*,active_group=None):
    try:level=normalize_level(event.get('audit_level',1))
    except ValueError:return None
    if level==1 or not _id(event.get('owner_action_id')):
        return None
    try:owner_digest=_digest(event)
    except (ValueError,TypeError):return None
    if kind=='review':
        if event.get('review_policy') not in ITERATIVE_POLICIES:
            return None
        assignees,participants=decision_roles(event)
        if not assignees or not participants:
            return None
        group=decision_group(event)
        if group is None:
            return None
        # Only an absent key is legacy; a present key must be a valid policy on level 2/3.
        # null, other values or the key on level N are refused, never guessed.
        policy=event['audit_review_policy'] if 'audit_review_policy' in event else None
        if 'audit_review_policy' in event and (policy not in REVIEW_PASS_POLICIES or level not in (2,3)):
            return None
        origin_active=group
        absent=()
        if len(group)==3 and active_group and len(active_group)>=2 and set(active_group).issubset(set(group)):
            if all(agent in active_group for agent in assignees):
                derived=derive_reviewers(assignees,active_group)
                if derived:
                    participants=derived
                    origin_active=tuple(active_group)
                    absent=tuple(agent for agent in group if agent not in origin_active)
    else:
        assignees=()
        policy=event.get('discussion_policy')
        if policy not in (None,*EXCHANGE_POLICIES):
            return None  # An unknown policy is refused, never guessed as legacy or exchange.
        if 'participants' in event:
            participants=normalize_group(event['participants'])
            if participants is None:
                return None
        else:
            if policy==EXCHANGE_POLICY_V2:
                return None
            participants=LEGACY_AI_AGENTS
        group=participants
        origin_active=group
        absent=()
        if len(group)==3 and active_group and len(active_group)>=2 and set(active_group).issubset(set(group)):
            participants=tuple(active_group)
            origin_active=tuple(active_group)
            absent=tuple(agent for agent in group if agent not in origin_active)
    from traodoi_blind import BlindError as _BlindError, normalize_auto_fresh_cycle as _norm_fresh, normalize_blind_mode as _norm_blind
    from traodoi_review import _safe_max_auto_cycles
    try:
        blind_mode = _norm_blind(event.get('blind_mode'), scope=kind)
    except _BlindError:
        blind_mode = 'off'
    try:
        blind_auto_fresh_cycle = _norm_fresh(event.get('blind_auto_fresh_cycle')) if blind_mode != 'off' else None
    except _BlindError:
        blind_auto_fresh_cycle = 2 if blind_mode != 'off' else None
    max_auto_cycles = _safe_max_auto_cycles(event.get('max_auto_cycles')) if kind == 'review' else None
    return dict(kind=kind,level=level,origin=dict(kind=kind,owner_index=index,
        owner_action_id=event['owner_action_id'],owner_digest=owner_digest),
        request=event.get('text',''),participants=participants,group=group,origin_active=origin_active,
        absent=absent,next_absent=None,next_participants=None,presence_nonce=None,presence_changed=False,
        assignees=assignees,
        audit_round=0,cycle=1,phase='cancelled' if closed else 'execution' if kind=='review' else 'preparing',
        executions={},artifacts={},findings={},initial_findings={},confirmations={},contexts={},used_sessions=[],
        pass_streak=0,pass_digest=None,accepted_digest=None,accepted_candidate=None,candidate_digest=None,
        package=None,input_digest=None,attempt_id=None,history=[],trigger=event,audit_stopped=False,
        policy=policy,exchange_revision=0,exchange_log=[],
        blind_mode=blind_mode,blind_auto_fresh_cycle=blind_auto_fresh_cycle,
        sealed_commits=[],disagreement_matrix=None,review_compared=False,
        max_auto_cycles=max_auto_cycles,cycle_limit_reached=False,cycle_limit_note=None,
        churn_paused=False,churn_warning=None,accepted_by_owner=False)


def _exchange(state):
    return state.get('policy') in EXCHANGE_POLICIES


def passed_rounds(state):
    """Rounds ended by a PASS of every reviewer; a changes_requested attempt never ends a round."""
    return sum(1 for item in state['history'] if item['result']=='pass')


def _room(state):
    if state['level']=='N':return True
    if _exchange(state):
        # Only rounds all auditors agreed on count against levels 2/3.
        return sum(1 for item in state['history'] if item['result']=='accepted')<state['level']
    if state.get('policy') in REVIEW_PASS_POLICIES:
        return passed_rounds(state)<state['level']
    return state['audit_round']<state['level']


def _bound(state,event):
    return (_origin(state,event)
        and _integer(event.get('audit_round')) and event['audit_round']==state['audit_round']
        and event.get('attempt_id')==state['attempt_id'])


def _session(state,event):
    return (event.get('from') in state['participants']
        and event.get('session_id')==state['contexts'].get(event['from'],{}).get('session_id'))


def _start(state,event):
    if (state['phase']!='preparing' or not _room(state) or event.get('from')!='app'
            or not _origin(state,event) or not _integer(event.get('audit_round'))
            or event['audit_round']!=state['audit_round']+1
            or not _integer(event.get('cycle')) or event['cycle']!=state['cycle']
            or not _id(event.get('attempt_id'))
            or any(item['attempt_id']==event['attempt_id'] for item in state['history'])):
        return
    package=event.get('package')
    try:
        valid=(package_digest(package)==event.get('input_digest')
            and package['request']==state['request']
            and (state['kind']!='review' or package['artifacts']==state['artifacts']))
    except (ValueError,TypeError):
        return
    contexts=event.get('contexts')
    if not valid or not isinstance(contexts,dict) or set(contexts)!=set(state['participants']):
        return
    sessions=[]
    for item in contexts.values():
        if (not isinstance(item,dict) or not _id(item.get('session_id'))
                or not _sha(item.get('bootstrap_sha256')) or not _sha(item.get('native_transcript_sha256'))
                or item['session_id'] in state['used_sessions'] or item['session_id'] in sessions):
            return
        sessions.append(item['session_id'])
    state.update(audit_round=event['audit_round'],attempt_id=event['attempt_id'],phase='scanning',
        contexts=copy.deepcopy(contexts),package=copy.deepcopy(package),input_digest=event['input_digest'],
        candidate=copy.deepcopy(package),candidate_digest=event['input_digest'],findings={},initial_findings={},confirmations={},
        sealed_commits=[],disagreement_matrix=None,review_compared=False,
        used_sessions=[*state['used_sessions'],*sessions],trigger=event,exchange_revision=1,exchange_log=[])


def _review_finished(state):
    passed=all(state['findings'][who]['verdict']=='pass' for who in state['participants'])
    entry=dict(audit_round=state['audit_round'],attempt_id=state['attempt_id'],
        cycle=state['cycle'],input_digest=state['input_digest'],result='pass' if passed else 'changes_requested')
    if state.get('absent'):
        entry['absent']=list(state['absent'])
    if isinstance(state.get('disagreement_matrix'), dict):
        entry['disagreement_matrix']=copy.deepcopy(state['disagreement_matrix'])
    state['history'].append(entry)
    if not passed:
        if state.get('max_auto_cycles') is not None and state['cycle'] >= state['max_auto_cycles']:
            state.update(
                pass_streak=0,
                pass_digest=None,
                phase='needs_user',
                cycle_limit_reached=True,
                cycle_limit_note=(
                    f"Đã chạm trần {state['max_auto_cycles']} vòng review tự động "
                    f"(vòng {state['cycle']}); dừng chờ Chủ chọn +2 vòng hoặc Chấp nhận & Dừng."
                ),
            )
            return
        if state.get('next_participants'):
            state['participants']=state['next_participants']
            state['absent']=state.get('next_absent',())
            state['next_participants']=None
            state['next_absent']=None
        state.update(pass_streak=0,pass_digest=None,cycle=state['cycle']+1,
            phase='execution',executions={},artifacts={},review_compared=False)
        return
    same=state['pass_digest']==state['input_digest']
    state['pass_streak']=state['pass_streak']+1 if same else 1
    state['pass_digest']=state['input_digest']
    state['phase']=('complete' if state['pass_streak']>=2 else 'preparing') if state['level']=='N' else (
        'preparing' if _room(state) else 'complete')
    if state['phase']=='preparing' and state.get('next_participants'):
        state['participants']=state['next_participants']
        state['absent']=state.get('next_absent',())
        state['next_participants']=None
        state['next_absent']=None
    if state['audit_stopped']:state['phase']='stopped'


def _execution(state,event):
    agent=event.get('from')
    if (state['kind']!='review' or state['phase']!='execution' or agent not in state['assignees']
            or agent in state['executions'] or event.get('report_type')!='execution'
            or not _integer(event.get('decision_index')) or event['decision_index']!=state['origin']['owner_index']
            or not _integer(event.get('cycle')) or event['cycle']!=state['cycle'] or 'verdict' in event):
        return
    if event.get('status')=='needs_user':
        state['phase']='needs_user'
        state['trigger']=event
        return
    artifacts=event.get('artifacts')
    if event.get('status')!='done' or not isinstance(artifacts,dict) or set(artifacts)!={agent}:
        return
    state['executions'][agent]=copy.deepcopy(event)
    state['trigger']=event
    if len(state['executions'])==len(state['assignees']):
        state['artifacts']={who:state['executions'][who]['artifacts'][who] for who in state['assignees']}
        churn_hit=next(
            (rep.get('churn_warning') for rep in state['executions'].values()
             if isinstance(rep.get('churn_warning'), dict)),
            None,
        )
        if churn_hit is not None and state.get('max_auto_cycles') is not None and state['cycle']>=3:
            state.update(phase='needs_user',churn_paused=True,churn_warning=churn_hit)
        else:
            state['phase']='stopped' if state['audit_stopped'] else 'preparing' if _room(state) else 'exhausted'


def _report(state,event,*,blind_by_id=None):
    agent=event.get('from')
    if (state['phase']!='scanning' or not _bound(state,event) or not _session(state,event)
            or not _integer(event.get('cycle')) or event['cycle']!=state['cycle']
            or event.get('input_digest')!=state['input_digest'] or agent in state['findings']
            or not isinstance(event.get('text'),str) or not event['text'].strip()):
        return
    ev_bid=event.get('blind_id')
    if ev_bid:
        bround=(blind_by_id or {}).get(ev_bid)
        if bround is None or bround.get('phase')!='revealed' or not bround.get('reveal_complete'):
            return
    verdict=event.get('verdict')
    if verdict=='needs_user':
        state['findings'][agent]=copy.deepcopy(event)
        state['phase']='needs_user'
        state['trigger']=event
        return
    if verdict not in (('clean','issues') if state['kind']=='discussion' else ('pass','changes_requested')):
        return
    state['findings'][agent]=copy.deepcopy(event)
    state['trigger']=event
    if len(state['findings'])==len(state['participants']):
        from traodoi_blind import build_disagreement_matrix
        records=[(who, '', state['findings'][who]) for who in state['participants'] if who in state['findings']]
        matrix=build_disagreement_matrix(state['kind'], records)
        state['disagreement_matrix']=matrix
        if state['kind']=='review':
            if (state.get('blind_mode') in ('peer_blind', 'strict_blind')
                    and matrix.get('has_disagreement')
                    and not state.get('review_compared')):
                state['initial_findings']=copy.deepcopy(state['findings'])
                state['confirmations']={}
                state['phase']='comparing'
            else:
                _review_finished(state)
        else:
            state['phase']='comparing'


def _log_confirmations(state):
    for who in state['participants']:
        if who in state['confirmations']:
            state['exchange_log'].append(copy.deepcopy(state['confirmations'][who]))


def _finish_confirm(state):
    exchange=_exchange(state)
    accepted=all(state['confirmations'][who]['status']=='accepted' for who in state['participants'])
    if exchange and not accepted:
        # A dispute opens the next exchange of the SAME round: no history, no quota.
        _log_confirmations(state)
        state['confirmations']={}
        state['exchange_revision']+=1
        return
    clean=all(state['findings'][who]['verdict']=='clean' for who in state['participants'] if who in state['findings'])
    unchanged=(state['accepted_digest']==state['input_digest']==state['candidate_digest'])
    entry=dict(audit_round=state['audit_round'],attempt_id=state['attempt_id'],
        cycle=state['cycle'],input_digest=state['input_digest'],candidate_digest=state['candidate_digest'],
        result='accepted' if accepted else 'disputed',clean=clean)
    if exchange:entry['exchanges']=state['exchange_revision']
    if state.get('absent'):entry['absent']=list(state['absent'])
    state['history'].append(entry)
    if accepted:
        state['accepted_digest']=state['candidate_digest']
        state['accepted_candidate']=copy.deepcopy(state.get('candidate'))
    if state['level']=='N':state['phase']='complete' if accepted and clean and unchanged else 'preparing'
    else:state['phase']='preparing' if _room(state) else 'complete' if accepted else 'exhausted'
    if not accepted and not exchange and state['phase']=='preparing':
        state['candidate']=copy.deepcopy(state.get('accepted_candidate'))
        state['candidate_digest']=state['accepted_digest']
    if state['phase']=='preparing' and state.get('next_participants'):
        state['participants']=state['next_participants']
        state['absent']=state.get('next_absent',())
        state['next_participants']=None
        state['next_absent']=None


def _finalize_review_confirm(state):
    for who in state['participants']:
        if who in state['findings'] and who in state['confirmations']:
            state['findings'][who]['verdict']=state['confirmations'][who]['verdict']
    from traodoi_blind import build_disagreement_matrix
    records=[(who, '', state['findings'][who]) for who in state['participants'] if who in state['findings']]
    state['disagreement_matrix']=build_disagreement_matrix('review', records)
    state['review_compared']=True
    _review_finished(state)


def _confirm_review(state,event):
    agent=event.get('from')
    if (state['kind']!='review' or state['phase']!='comparing' or not _bound(state,event)
            or not _session(state,event) or agent in state['confirmations']
            or event.get('verdict') not in ('pass','changes_requested','needs_user')
            or not isinstance(event.get('text'),str) or not event['text'].strip()):
        return
    state['confirmations'][agent]=copy.deepcopy(event)
    state['trigger']=event
    if event['verdict']=='needs_user':
        state['phase']='needs_user'
        return
    if len(state['confirmations'])!=len(state['participants']):return
    _finalize_review_confirm(state)


def _confirm(state,event):
    if state['kind']=='review':
        _confirm_review(state,event)
        return
    agent=event.get('from')
    exchange=_exchange(state)
    if (state['kind']!='discussion' or state['phase']!='comparing' or not _bound(state,event)
            or not _session(state,event) or event.get('candidate_digest')!=state['candidate_digest']
            or (exchange and event.get('exchange_revision')!=state['exchange_revision'])
            or agent in state['confirmations'] or event.get('status') not in ('accepted','disputed','needs_user')
            or not isinstance(event.get('text'),str) or not event['text'].strip()):
        return
    state['confirmations'][agent]=copy.deepcopy(event)
    state['trigger']=event
    if event['status']=='needs_user':
        state['phase']='needs_user'
        return
    if len(state['confirmations'])!=len(state['participants']):return
    _finish_confirm(state)


def _apply_presence(state,event,active_group,active):
    """Apply an owner ``member_presence_v2`` transition to an active audit."""
    state['presence_changed']=True
    if _id(event.get('owner_action_id')):
        state['presence_nonce']=event['owner_action_id']
    new_absent=tuple(agent for agent in state['group'] if agent not in active_group)
    if state['kind']=='discussion':
        new_participants=tuple(active_group)
    else:
        if any(agent not in active_group for agent in state['assignees']):
            state['absent']=new_absent
            state['phase']='needs_user'
            state['trigger']=event
            return
        new_participants=derive_reviewers(state['assignees'],active_group)
    if not new_participants:
        state['absent']=new_absent
        state['phase']='needs_user'
        state['trigger']=event
        return
    phase=state['phase']
    if phase in ('execution','preparing'):
        state['absent']=new_absent
        state['participants']=new_participants
        state['next_participants']=None
        state['next_absent']=None
        if phase=='preparing':
            state['trigger']=event
        return
    if phase=='scanning':
        if not active:
            state['absent']=new_absent
            state['next_absent']=None
            if (set(new_participants).issubset(set(state['participants']))
                    and all(who in state['findings'] for who in new_participants)):
                state['findings']={who:state['findings'][who] for who in new_participants}
                state['participants']=new_participants
                state['next_participants']=None
                state['trigger']=event
                if state['kind']=='review':_review_finished(state)
                else:state['phase']='comparing'
            else:
                entry=dict(audit_round=state['audit_round'],attempt_id=state['attempt_id'],
                    cycle=state['cycle'],input_digest=state['input_digest'],
                    result='cancelled_presence',absent=list(state['absent']))
                state['history'].append(entry)
                saved_cand=copy.deepcopy(state.get('accepted_candidate'))
                next_phase='stopped' if state['audit_stopped'] else 'preparing'
                state.update(phase=next_phase,participants=new_participants,next_participants=None,
                    next_absent=None,contexts={},findings={},confirmations={},attempt_id=None,
                    package=None,input_digest=None,candidate=saved_cand,
                    candidate_digest=state['accepted_digest'],
                    exchange_revision=0,exchange_log=[],trigger=event)
        else:
            state['next_participants']=new_participants
            state['next_absent']=new_absent
            state['trigger']=event
        return
    if phase=='comparing':
        if not active:
            state['absent']=new_absent
            state['next_absent']=None
            if (set(new_participants).issubset(set(state['participants']))
                    and all(who in state['confirmations'] for who in new_participants)):
                state['confirmations']={who:state['confirmations'][who] for who in new_participants}
                state['findings']={who:state['findings'][who] for who in new_participants if who in state['findings']}
                state['participants']=new_participants
                state['next_participants']=None
                state['trigger']=event
                if state['kind']=='review':_finalize_review_confirm(state)
                else:_finish_confirm(state)
            else:
                entry=dict(audit_round=state['audit_round'],attempt_id=state['attempt_id'],
                    cycle=state['cycle'],input_digest=state['input_digest'],
                    result='cancelled_presence',absent=list(state['absent']))
                state['history'].append(entry)
                saved_cand=copy.deepcopy(state.get('accepted_candidate'))
                next_phase='stopped' if state['audit_stopped'] else 'preparing'
                state.update(phase=next_phase,participants=new_participants,next_participants=None,
                    next_absent=None,contexts={},findings={},confirmations={},attempt_id=None,
                    package=None,input_digest=None,candidate=saved_cand,
                    candidate_digest=state['accepted_digest'],
                    exchange_revision=0,exchange_log=[],trigger=event)
        else:
            state['next_participants']=new_participants
            state['next_absent']=new_absent
            state['trigger']=event


_TERMINAL=('cancelled','stopped','needs_user','complete','exhausted','artifact_changed')


def audit_state(events,kind):
    """Reconstruct one owner scope. Normal1 and legacy events stay untouched."""
    if kind not in ('discussion','review'):raise ValueError('Unknown audit scope')
    events=list(events or ())
    blind_by_id=None
    if any(isinstance(e,dict) and e.get('blind_id') for e in events):
        from traodoi_blind import blind_state as _blind_state
        blind_by_id={
            item['blind_id']:item
            for item in (_blind_state(events).get('history') or ())
            if isinstance(item,dict) and item.get('blind_id')
        }
    base_group=work_participants(events)
    absent=set()
    state,index,closed=None,0,False
    for event in events:
        if not isinstance(event,dict):continue
        event_kind=event.get('kind')
        if event_kind in CONVERSATION_KINDS:index+=1
        if event_kind=='member_presence_v2' and event.get('from')=='user' and len(base_group)==3:
            agent=event.get('agent')
            active=event.get('active')
            if agent in base_group and type(active) is bool:
                changed=False
                if not active:
                    if agent not in absent and len(base_group)-len(absent|{agent})>=2:
                        absent.add(agent)
                        changed=True
                else:
                    if agent in absent:
                        absent.discard(agent)
                        changed=True
                if changed and state and state['phase'] not in _TERMINAL:
                    active_group=tuple(who for who in base_group if who not in absent)
                    _apply_presence(state,event,active_group,active)
            continue
        if event_kind=='meta_update':
            if 'status' in event:
                closed=event['status']=='closed'
                # SPEC V6.5 E: closing keeps a terminal verdict; only an active audit is cancelled.
                if closed and state and state['phase'] not in _TERMINAL:state['phase']='cancelled'
            if (not closed and state and kind=='discussion'
                    and (event.get('debate_allowed') is False or event.get('debate_allowed_v2') is False)
                    and state['phase'] not in ('cancelled','stopped','needs_user','complete','exhausted','artifact_changed')):
                state.update(phase='stopped',audit_stopped=True,trigger=event)
            continue
        if event.get('from')=='user' and event_kind in CONVERSATION_KINDS:
            discussion=event_kind in MESSAGE_KINDS and event.get('owner_intent')=='discussion'
            starts=event_kind in DECISION_KINDS if kind=='review' else discussion
            active_group=tuple(who for who in base_group if who not in absent) if len(base_group)==3 else None
            if starts:state=_new(event,index,kind,closed,active_group=active_group)
            # SPEC V6.5 E: an ordinary owner chat/decision stops only an ACTIVE discussion audit.
            elif state and kind=='discussion' and state['phase'] not in _TERMINAL:state['phase']='cancelled'
            continue
        if (state and event_kind=='audit_invalidate'
                and state['phase'] not in ('cancelled','stopped','needs_user','artifact_changed')
                and event.get('from')=='app' and _bound(state,event)
                and event.get('input_digest')==state['input_digest']
                and _sha(event.get('observed_digest')) and event['observed_digest']!=state['input_digest']
                and isinstance(event.get('text'),str) and event['text'].strip()):
            # A read-only observation can withdraw stale acceptance, but cannot
            # create execution/rework authority or pretend to review the new map.
            state.update(phase='artifact_changed',pass_streak=0,pass_digest=None,accepted_digest=None,
                invalidation=copy.deepcopy(event),trigger=event)
            continue
        if (state and event_kind=='review_cycles_extend' and event.get('from')=='user'
                and state['kind']=='review'
                and (event.get('decision_index')==state['origin']['owner_index'] or _origin(state,event))):
            if event.get('accept_stop') is True and state['phase'] in ('needs_user','execution','preparing','scanning','comparing'):
                state.update(phase='complete',accepted_by_owner=True,cycle_limit_reached=False,
                    cycle_limit_note=None,churn_paused=False,trigger=event)
            elif event.get('clear_churn') is True and state['phase']=='needs_user' and state.get('churn_paused'):
                next_phase='stopped' if state['audit_stopped'] else 'preparing' if _room(state) else 'exhausted'
                state.update(phase=next_phase,churn_paused=False,trigger=event)
            elif type(event.get('add_cycles')) is int and 1<=event['add_cycles']<=10:
                state['max_auto_cycles']=(state.get('max_auto_cycles') or state['cycle'])+event['add_cycles']
                if state['phase']=='needs_user' and state.get('cycle_limit_reached'):
                    if state.get('next_participants'):
                        state['participants']=state['next_participants']
                        state['absent']=state.get('next_absent',())
                        state['next_participants']=None
                        state['next_absent']=None
                    state.update(cycle=state['cycle']+1,phase='execution',executions={},artifacts={},
                        cycle_limit_reached=False,cycle_limit_note=None,review_compared=False,trigger=event)
            continue
        if not state or state['phase'] in ('cancelled','stopped','needs_user','complete','exhausted','artifact_changed'):
            continue
        if event_kind=='blind_commit_v1':
            origin_ev=event.get('origin')
            who=event.get('from')
            if (state['phase']=='scanning' and isinstance(origin_ev,dict)
                    and origin_ev.get('attempt_id')==state['attempt_id']
                    and who in state['participants']
                    and who not in state.get('sealed_commits',())):
                state.setdefault('sealed_commits',[]).append(who)
        elif event_kind=='audit_stop' and event.get('from')=='user' and _origin(state,event):
            state['audit_stopped']=True
            if state['kind']=='discussion' or state['phase'] not in ('execution','scanning'):
                state['phase']='stopped'
            state['trigger']=event
        elif event_kind in REPORT_KINDS:_execution(state,event)
        elif event_kind=='audit_round':_start(state,event)
        elif event_kind in AUDIT_REPORT_KINDS:_report(state,event,blind_by_id=blind_by_id)
        elif event_kind=='audit_confirm':_confirm(state,event)
        elif (event_kind=='audit_candidate' and state['kind']=='discussion' and state['phase']=='comparing'
                and event.get('from')=='app' and _bound(state,event)
                and (not _exchange(state) or event.get('exchange_revision')==state['exchange_revision'])):
            package=event.get('package')
            try:
                valid=(package_digest(package)==event.get('candidate_digest') and package['request']==state['request'])
            except (ValueError,TypeError):valid=False
            if valid and event['candidate_digest']!=state['candidate_digest']:
                if _exchange(state):
                    # A new candidate ends this exchange: earlier answers are kept as log only.
                    _log_confirmations(state)
                    # SPEC V6.5 H: keep each proposal readable (content and argument), not a digest only.
                    state['exchange_log'].append(dict(kind='audit_candidate',proposed_by=event.get('proposed_by'),
                        candidate_digest=event['candidate_digest'],exchange_revision=state['exchange_revision'],
                        package=copy.deepcopy(package),text=event.get('text',''),
                        attachments=copy.deepcopy(event.get('attachments',[]))))
                    state['exchange_revision']+=1
                state.update(candidate=copy.deepcopy(package),candidate_digest=event['candidate_digest'],confirmations={},trigger=event)
    return state


def private_input(state,agent):
    """First input contains no peer conclusions or previous conversation."""
    if (not state or agent not in state['participants'] or state['package'] is None
            or state['phase'] not in ('scanning','comparing')):
        return None
    value={key:copy.deepcopy(state[key]) for key in
        ('origin','audit_round','attempt_id','cycle','package','input_digest')}
    if agent in state['findings']:
        value['peer_findings']={who:copy.deepcopy(report) for who,report in state['findings'].items() if who!=agent}
        if isinstance(state.get('disagreement_matrix'), dict):
            value['disagreement_matrix']=copy.deepcopy(state['disagreement_matrix'])
        if state['kind']=='discussion':
            value.update(candidate=copy.deepcopy(state['candidate']),candidate_digest=state['candidate_digest'])
            if _exchange(state):
                value.update(exchange_revision=state['exchange_revision'],
                    exchange_log=copy.deepcopy(state['exchange_log']))
    return value


def audit_task(state,agent,session):
    """A checked secondary recipient's obligation; never a product grant.

    task_key is an independent receipt identity, not a message cursor or evidence
    of delivery. The caller must check/store it before a real transport attempt.
    """
    if not state or agent not in state['participants'] or state['contexts'].get(agent,{}).get('session_id')!=session:
        return None
    if state['phase']=='scanning' and agent not in state['findings'] and agent not in state.get('sealed_commits',()):
        role='first'
    elif (state['kind'] in ('discussion','review') and state['phase']=='comparing'
            and agent in state['findings'] and agent not in state['confirmations']):
        role='compare'
    else:return None
    value={key:copy.deepcopy(state[key]) for key in
        ('origin','audit_round','attempt_id','cycle','input_digest')}
    value.update(agent=agent,session_id=session,role=role,authority='read_only')
    if role=='compare' and _exchange(state):
        # Each exchange of one round is a distinct obligation even on an unchanged candidate.
        value['exchange_revision']=state['exchange_revision']
    value['task_key']=_digest([value,state['candidate_digest'] if role=='compare' else None])
    value['input']=private_input(state,agent)
    return value
