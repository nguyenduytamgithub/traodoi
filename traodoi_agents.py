"""Shared agent registry and owner-selected group / role rules (Claude, Codex, Antigravity).

Pure logic with zero IO or external imports so core, bridge, review, audit,
launch, GUI and Telegram share one deterministic source of truth while
keeping 100% backwards compatibility with legacy 2-agent histories and readers.
"""
from __future__ import annotations

from collections.abc import Mapping


AI_AGENTS = ('claude', 'codex', 'antigravity')
LEGACY_AI_AGENTS = ('claude', 'codex')
ALL_ACTORS = (*AI_AGENTS, 'user')

# Option A v2 event kinds: pure 2-agent (Claude+Codex) threads keep emitting
# legacy kinds so f215/2d readers continue working byte-identically; groups
# involving Antigravity emit *_v2 kinds so legacy readers locally ignore/refuse
# them without mutating cursors, downgrading N, or issuing permissions.
MESSAGE_KINDS = ('message', 'message_v2')
DECISION_KINDS = ('decision', 'decision_v2')
CONVERSATION_KINDS = (*MESSAGE_KINDS, *DECISION_KINDS)
REPORT_KINDS = ('report', 'report_v2')
AUDIT_REPORT_KINDS = ('audit_report', 'audit_report_v2')
PRESENCE_KINDS = ('member_presence_v2',)
ALL_REPORT_KINDS = (*REPORT_KINDS, *AUDIT_REPORT_KINDS)
HISTORY_KINDS = (*CONVERSATION_KINDS, *ALL_REPORT_KINDS)

AGENT_DISPLAY = {
    'claude': 'Claude',
    'codex': 'Codex',
    'antigravity': 'Antigravity',
}
AGENT_LABELS = {
    'claude': 'CLAUDE',
    'codex': 'CODEX',
    'antigravity': 'ANTIGRAVITY',
    'user': 'BẠN',
}

VALID_PARTICIPANT_GROUPS = (
    ('claude', 'codex'),
    ('claude', 'antigravity'),
    ('codex', 'antigravity'),
    ('claude', 'codex', 'antigravity'),
)

PARTICIPANT_GROUP_CHOICES = (
    ('Claude + Codex', ('claude', 'codex')),
    ('Claude + Antigravity', ('claude', 'antigravity')),
    ('Codex + Antigravity', ('codex', 'antigravity')),
    ('Cả ba', ('claude', 'codex', 'antigravity')),
)

_GROUP_ALIAS_MAP = {
    'both': ('claude', 'codex'),
    'claude+codex': ('claude', 'codex'),
    'codex+claude': ('claude', 'codex'),
    'claude+antigravity': ('claude', 'antigravity'),
    'antigravity+claude': ('claude', 'antigravity'),
    'codex+antigravity': ('codex', 'antigravity'),
    'antigravity+codex': ('codex', 'antigravity'),
    'all': ('claude', 'codex', 'antigravity'),
    'claude+codex+antigravity': ('claude', 'codex', 'antigravity'),
    'Claude + Codex': ('claude', 'codex'),
    'Claude + Antigravity': ('claude', 'antigravity'),
    'Codex + Antigravity': ('codex', 'antigravity'),
    'Cả ba': ('claude', 'codex', 'antigravity'),
    'Cả ba (Claude + Codex + Antigravity)': ('claude', 'codex', 'antigravity'),
}

_ASSIGNEE_MAP = {
    'none': (),
    'claude': ('claude',),
    'codex': ('codex',),
    'antigravity': ('antigravity',),
    'scoped:claude': ('claude',),
    'scoped:codex': ('codex',),
    'both': ('claude', 'codex'),
    'claude+codex': ('claude', 'codex'),
    'codex+claude': ('claude', 'codex'),
    'claude+antigravity': ('claude', 'antigravity'),
    'antigravity+claude': ('claude', 'antigravity'),
    'codex+antigravity': ('codex', 'antigravity'),
    'antigravity+codex': ('codex', 'antigravity'),
    'all': ('claude', 'codex', 'antigravity'),
}

ASSIGNEE_CHOICES = (
    'codex',
    'claude',
    'antigravity',
    'both',
    'claude+codex',
    'claude+antigravity',
    'codex+antigravity',
    'all',
    'none',
)

GROUP_CLI_CHOICES = (
    'claude+codex',
    'claude+antigravity',
    'codex+antigravity',
    'all',
    'both',
)


def session_key(agent: str) -> str:
    return f'{agent}_session'


def uses_antigravity(participants) -> bool:
    return bool(participants and 'antigravity' in participants)


def message_kind_for(participants) -> str:
    return 'message_v2' if uses_antigravity(participants) else 'message'


def decision_kind_for(participants) -> str:
    return 'decision_v2' if uses_antigravity(participants) else 'decision'


def report_kind_for(participants, *, audit: bool = False) -> str:
    if audit:
        return 'audit_report_v2' if uses_antigravity(participants) else 'audit_report'
    return 'report_v2' if uses_antigravity(participants) else 'report'


def peers(agent: str, participants=AI_AGENTS) -> tuple[str, ...]:
    return tuple(a for a in participants if a in AI_AGENTS and a != agent)


def format_group_label(participants) -> str:
    norm = normalize_group(participants)
    if norm is None:
        return ''
    for label, group in PARTICIPANT_GROUP_CHOICES:
        if group == norm:
            return label
    return ' + '.join(AGENT_DISPLAY[a] for a in norm)


def format_group_token(participants) -> str:
    norm = normalize_group(participants)
    if norm is None:
        return ''
    if norm == AI_AGENTS:
        return 'all'
    return '+'.join(norm)


def normalize_participants(value) -> tuple[str, ...] | None:
    """Validate 1..3 unique valid AI agents and return canonical order."""
    if not isinstance(value, (list, tuple)) or not value:
        return None
    if any(not isinstance(item, str) or item not in AI_AGENTS for item in value):
        return None
    seen = set(value)
    if len(seen) != len(value):
        return None
    return tuple(agent for agent in AI_AGENTS if agent in seen)


def normalize_group(value) -> tuple[str, ...] | None:
    """Validate one of the four owner-selected groups (2 or 3 unique agents).

    Rejects unknown agents, duplicates, single-agent sets and empty values.
    Preserves legacy alias meanings: ``both`` is strictly Claude+Codex and
    ``all`` is strictly all three.
    """
    if isinstance(value, str):
        key = value.strip()
        if key in _GROUP_ALIAS_MAP:
            return _GROUP_ALIAS_MAP[key]
        if ',' in key or '+' in key:
            sep = '+' if '+' in key else ','
            parts = [part.strip().lower() for part in key.split(sep)]
            if any(not part for part in parts):
                return None
            norm = normalize_participants(parts)
            return norm if norm and len(norm) >= 2 else None
        return None
    norm = normalize_participants(value)
    if norm is None or len(norm) < 2:
        return None
    return norm


def active_participants(app_state=None) -> tuple[str, ...]:
    """Diagnostic/readiness helper returning bound agents; NEVER use to pick/expand a work group."""
    if isinstance(app_state, Mapping):
        bound = tuple(agent for agent in AI_AGENTS if app_state.get(session_key(agent)))
        if len(bound) >= 2:
            return bound
    return LEGACY_AI_AGENTS


def parse_assignees(value) -> tuple[str, ...] | None:
    if isinstance(value, str):
        if value in _ASSIGNEE_MAP:
            return _ASSIGNEE_MAP[value]
        if '+' in value:
            parts = [part.strip().lower() for part in value.split('+')]
            if any(not part for part in parts):
                return None
            return normalize_participants(parts)
        return None
    if isinstance(value, (list, tuple)):
        if not value:
            return ()
        return normalize_participants(value)
    return None


def resolve_assignee_for_group(assignee_token, participants) -> tuple[str, ...] | None:
    """Resolve an assignee choice (including UI 'Cả nhóm' / 'group') for a group.

    Legacy ``both`` always stays Claude+Codex and ``all`` always stays all
    three; only explicit ``group`` / ``Cả nhóm`` expands to ``participants``.
    Returns None if invalid or if any assignee falls outside ``participants``.
    """
    group = normalize_group(participants)
    if group is None:
        return None
    if assignee_token in ('group', 'Cả nhóm'):
        return group
    parsed = parse_assignees(assignee_token)
    if parsed is None:
        return None
    if not parsed:
        return ()
    if any(agent not in group for agent in parsed):
        return None
    return parsed


def encode_event_assignee(assignees: tuple[str, ...], participants: tuple[str, ...]) -> str:
    """Encode persisted ``assignee`` field for Option A backwards safety.

    - Pure Claude+Codex keeps exact legacy values (``claude``, ``codex``,
      ``both``, ``none``).
    - Groups involving Antigravity NEVER emit ``claude``, ``codex`` or ``both``
      in the legacy ``assignee`` key, so legacy 4.0.9/4.0.10 readers refuse/
      ignore the 3-agent or Antigravity-pair decision locally instead of
      silently downgrading it to 2-agent or issuing missing-agent grants.
    """
    if not assignees:
        return 'none'
    if participants == LEGACY_AI_AGENTS:
        return 'both' if len(assignees) == 2 else assignees[0]
    if assignees == AI_AGENTS:
        return 'all'
    if len(assignees) == 2:
        return '+'.join(assignees)
    if assignees[0] == 'antigravity':
        return 'antigravity'
    return f'scoped:{assignees[0]}'


def derive_reviewers(assignees: tuple[str, ...], participants=None) -> tuple[str, ...]:
    if not assignees:
        return ()
    if participants is None:
        pool = AI_AGENTS if 'antigravity' in assignees else LEGACY_AI_AGENTS
    else:
        norm = normalize_group(participants)
        if norm is None:
            return ()
        if any(agent not in norm for agent in assignees):
            return ()
        pool = norm
    if len(assignees) == 1:
        return tuple(agent for agent in pool if agent != assignees[0])
    return pool


def decision_roles(event) -> tuple[tuple[str, ...] | None, tuple[str, ...] | None]:
    """Derive canonical (assignees, reviewers) for a decision event.

    Strictly validates explicit ``participants`` / ``assignees`` / ``reviewers``
    so unknown agents, duplicates, out-of-group assignees or mismatched reviewer
    sets are rejected rather than silently guessed. Legacy 2-agent events
    without those fields keep their exact original semantics.
    """
    if not isinstance(event, Mapping):
        return None, None
    has_participants = 'participants' in event
    group = None
    if has_participants:
        group = normalize_group(event.get('participants'))
        if group is None:
            return None, None
    if 'assignees' in event or 'reviewers' in event:
        assignees = parse_assignees(event.get('assignees'))
        raw_reviewers = event.get('reviewers')
        if raw_reviewers == [] or raw_reviewers == ():
            reviewers = ()
        else:
            reviewers = normalize_participants(raw_reviewers)
        if assignees is None or reviewers is None:
            return None, None
        if group is not None:
            if any(agent not in group for agent in assignees):
                return None, None
            expected = derive_reviewers(assignees, group)
            if reviewers != expected:
                return None, None
        return assignees, reviewers
    assignees = parse_assignees(event.get('assignee'))
    if assignees is None:
        return None, None
    if group is not None:
        if any(agent not in group for agent in assignees):
            return None, None
        return assignees, derive_reviewers(assignees, group)
    return assignees, derive_reviewers(assignees, None)


def decision_group(event) -> tuple[str, ...] | None:
    """Return the frozen participant group for a decision event."""
    if not isinstance(event, Mapping):
        return None
    if 'participants' in event:
        return normalize_group(event.get('participants'))
    assignees, reviewers = decision_roles(event)
    if assignees is None or reviewers is None:
        return None
    union = set(assignees) | set(reviewers)
    if len(union) >= 2:
        return tuple(agent for agent in AI_AGENTS if agent in union)
    return LEGACY_AI_AGENTS


def work_participants(events, *, fallback=LEGACY_AI_AGENTS) -> tuple[str, ...]:
    """Return the immutable per-work participant group from thread meta.

    Real works start with a ``meta`` event: if ``meta`` carries valid
    ``participants``, that group is locked for the work's lifetime; if ``meta``
    omits ``participants``, it is a legacy work and stays ``Claude+Codex``.
    Synthetic event lists without ``meta`` fall back to owner events.
    """
    if not events:
        return fallback
    for event in events:
        if not isinstance(event, Mapping):
            continue
        if event.get('kind') == 'meta':
            if 'participants' in event:
                group = normalize_group(event.get('participants'))
                if group is not None:
                    return group
            return fallback
    return _owner_event_participants(events, fallback=fallback)


def _owner_event_participants(events, *, fallback=LEGACY_AI_AGENTS) -> tuple[str, ...]:
    latest_group = None
    for event in events:
        if not isinstance(event, Mapping):
            continue
        kind = event.get('kind')
        if kind in DECISION_KINDS and event.get('from') == 'user':
            if 'participants' in event:
                group = normalize_group(event.get('participants'))
                if group is not None:
                    latest_group = group
            else:
                inferred = decision_group(event)
                if inferred is not None:
                    latest_group = inferred
        elif kind in MESSAGE_KINDS and event.get('from') == 'user' and 'participants' in event:
            group = normalize_group(event.get('participants'))
            if group is not None:
                latest_group = group
    return latest_group or fallback


def thread_participants(events, *, fallback=LEGACY_AI_AGENTS) -> tuple[str, ...]:
    """Return the frozen participant group of a work (locked on thread meta).

    Never expands based on live bindings and never mutates an existing work's
    group from later events once thread meta establishes it.
    """
    return work_participants(events, fallback=fallback)


def absent_participants(events, *, fallback=LEGACY_AI_AGENTS) -> tuple[str, ...]:
    """Return agents currently marked absent via owner ``member_presence_v2`` events.

    Only applies to 3-agent works (``Cả ba``) and strictly preserves at least
    two active participants at all times (fail-closed on invalid/forged events).
    Never mutates ``work_participants(events)``.
    """
    base = work_participants(events, fallback=fallback)
    if len(base) < 3 or not events:
        return ()
    absent: set[str] = set()
    for event in events:
        if not isinstance(event, Mapping):
            continue
        if event.get('kind') != 'member_presence_v2' or event.get('from') != 'user':
            continue
        agent = event.get('agent')
        active = event.get('active')
        if agent not in base or type(active) is not bool:
            continue
        if not active:
            if len(base) - len(absent | {agent}) >= 2:
                absent.add(agent)
        else:
            absent.discard(agent)
    return tuple(agent for agent in base if agent in absent)


def active_work_participants(events, *, fallback=LEGACY_AI_AGENTS) -> tuple[str, ...]:
    """Return the currently active subset of ``work_participants(events)`` (>= 2 agents)."""
    base = work_participants(events, fallback=fallback)
    absent = set(absent_participants(events, fallback=fallback))
    if not absent:
        return base
    return tuple(agent for agent in base if agent not in absent)


def format_absent_summary(absent) -> str:
    """Short Vietnamese summary of absent agents with diacritics."""
    items = [AGENT_DISPLAY[agent] for agent in AI_AGENTS if agent in (absent or ())]
    if not items:
        return ''
    return ', '.join(f'{name} tạm vắng' for name in items)


def is_assigned(event, agent: str) -> bool:
    if agent not in AI_AGENTS:
        return False
    assignees, _ = decision_roles(event)
    return bool(assignees and agent in assignees)
