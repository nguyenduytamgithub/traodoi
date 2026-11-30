"""Owner-granted macOS card adapter. No keyboard, typing or permission bypass.

The OS client is the Python.app process running TraoDoi. Claude's Computer use
permission does not grant that client Accessibility access.
"""
import ctypes
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from traodoi_bridge import InvalidStateError, read_mapping


_LOCAL_ID = re.compile(r'local_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')


def _folder(value):
    if not isinstance(value, str) or not value or not Path(value).is_absolute():
        return None
    return str(Path(value).resolve())


def _extra_folders(row):
    extras = []
    for key in ('additionalDirectories', 'additionalWorkingDirectories', 'workspaceFolders'):
        items = row.get(key)
        if isinstance(items, list):
            for entry in items:
                folder = _folder(entry) if isinstance(entry, str) else None
                if folder:
                    extras.append(folder)
    return extras


def parent_context(session, project, *, data_root=None):
    """Identify one current normal-folder parent, without changing its metadata."""
    project = _folder(str(project))
    if not project or not isinstance(session, str) or not session:
        return None
    root = (Path(data_root) if data_root is not None else
            Path.home() / 'Library/Application Support/Claude/claude-code-sessions')
    try:
        files = list(root.glob('*/*/local_*.json'))
        if not files or len(files) > 4096:
            return None
        rows = []
        for path in files:
            if path.stat().st_size > 16*1024*1024:
                return None
            row = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(row, dict):
                return None
            if row.get('isArchived') is not True:
                rows.append(row)
        parents = [row for row in rows if row.get('cliSessionId') == session]
        if len(parents) != 1:
            return None
        parent = parents[0]
        title, local_id = parent.get('title'), parent.get('sessionId')
        cwd = _folder(parent.get('cwd'))
        origin = _folder(parent.get('originCwd', parent.get('cwd')))
        cwd_match = (cwd == project and origin == project)
        extra_match = (cwd is not None and project in _extra_folders(parent))
        if (parent.get('isArchived') is not False or not isinstance(title, str) or not title.strip()
                or not isinstance(local_id, str) or not _LOCAL_ID.fullmatch(local_id)
                or parent.get('worktreePath') or not (cwd_match or extra_match)
                or sum(row.get('title') == title for row in rows) != 1):
            return None
        group_origin = origin or cwd
        group = Path(group_origin).name
        for row in rows:
            row_origin = _folder(row.get('originCwd') or row.get('cwd'))
            if row_origin and Path(row_origin).name == group and row_origin != group_origin:
                group = None
                break
        return dict(title=title, local_id=local_id, group=group)
    except (OSError, ValueError, TypeError):
        return None


def console_unlocked(data, uid):
    """Require known-unlocked state; absence or ambiguity is never an idle grant.

    IOConsoleLocked/IOConsoleUsers were observed on the installed macOS 26
    IORegistry root. If the OS stops exposing this shape, fail closed.
    """
    if (not isinstance(data, dict) or data.get('IOConsoleLocked') is not False
            or not isinstance(data.get('IOConsoleUsers'), list)):
        return False
    matches = [row for row in data['IOConsoleUsers'] if isinstance(row, dict)
        and type(row.get('kCGSSessionUserIDKey')) is int and row['kCGSSessionUserIDKey'] == uid
        and row.get('kCGSSessionOnConsoleKey') is True and row.get('kCGSessionLoginDoneKey') is True]
    return len(matches) == 1


_CG = None


def idle_seconds():
    """CoreGraphics combined-session input idle time; no input event is posted."""
    global _CG
    if sys.platform != 'darwin':
        return None
    try:
        if _CG is None:
            _CG = ctypes.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
            function = _CG.CGEventSourceSecondsSinceLastEventType
            function.argtypes = [ctypes.c_int, ctypes.c_uint32]
            function.restype = ctypes.c_double
        # CGEventTypes.h: combined session=0; any input event=(uint32_t)~0.
        value = float(_CG.CGEventSourceSecondsSinceLastEventType(0, 0xffffffff))
        return value if math.isfinite(value) and value >= 0 else None
    except (OSError, AttributeError, ValueError):
        return None


def _walk(node, parents=(), *, native_only=False):
    yield node, parents
    for child in node.get('children', []):
        if native_only and child.get('role') == 'AXWebArea':
            continue  # Embedded MCP/web content is never a native Start card.
        yield from _walk(child, parents+(node,), native_only=native_only)


def _view(root):
    views = []
    for node, _ in _walk(root):
        if node.get('role') != 'AXWebArea':
            continue
        url = node.get('url') or ''
        match = re.fullmatch(r'(?:https://)?claude\.ai/epitaxy/(local_[0-9a-f-]{36})', url)
        if match and _LOCAL_ID.fullmatch(match[1]):
            views.append((node, match[1], (node.get('name') or '').removesuffix(' - Claude Code')))
    return views[0] if len(views) == 1 else None


def _row(view, title):
    found = []
    # "Awaiting input": the parent's turn ended with a next-step box (Claude 5.11492.5, CHỐT #327 Mac runtime).
    pattern = re.compile(re.escape(title) + r'(?: (?:Running|Unread response|Done|Working|Awaiting input))*'
        r'(?: Started by (?:Claude|Codex) from .+)?')
    for node, parents in _walk(view, native_only=True):
        if not parents or node.get('role') != 'AXButton' or not pattern.fullmatch(node.get('name') or ''):
            continue
        siblings = parents[-1].get('children', [])
        index = next((i for i, item in enumerate(siblings) if item is node), -1)
        if 0 <= index < len(siblings)-1:
            following = siblings[index+1]
            controls = [item for item,_ in _walk(following,native_only=True)
                        if item.get('role') in ('AXButton','AXPopUpButton')]
            if len(controls) == 1 and controls[0].get('name') == 'More options for '+title:
                found.append(node)
    return found[0] if len(found) == 1 else None


def _cards(view, title, api):
    matches = []
    roles = ('AXButton', 'AXPopUpButton')
    for parent, _ in _walk(view, native_only=True):
        if parent.get('role') != 'AXGroup':
            continue
        # One direct sibling envelope only. Never merge controls from separate
        # nested panels, even when an unknown panel contains just one Start.
        buttons = [item for item in parent.get('children', []) if item.get('role') in roles]
        names = [item.get('name') for item in buttons]
        if names == [title, 'Dismiss suggestion '+title, 'Options', 'Do it here', 'Start']:
            if buttons[-1].get('enabled') is True:
                matches.append(buttons[-1])
    # The grouped Windows/desktop renderer can expose cards as flat siblings.
    for group, _ in _walk(view, native_only=True):
        # CHỐT #327 W3: one card shows as "1 suggested task" (singular); both forms are card groups.
        if group.get('role') != 'AXGroup' or not re.fullmatch(r'\d+ suggested tasks?', group.get('name') or ''):
            continue
        buttons = [item for item in group.get('children', []) if item.get('role') in roles]
        for index, node in enumerate(buttons):
            if node.get('name') != title:
                continue
            following = buttons[index+1:index+5]
            names = [item.get('name') for item in following]
            if names == ['Dismiss suggestion '+title, 'Options', 'Do it here', 'Start']:
                start = following[names.index('Start')]
                if start.get('enabled') is True:
                    matches.append(start)
    unique = []
    for node in matches:
        if not any(api.same(node['ref'], other['ref']) for other in unique):
            unique.append(node)
    return unique


def _pane(view, title, local_id):
    """CHỐT #327 W2: the parent chat's own pane, or None.

    Claude 5.11492 wraps each chat in a "Primary pane"/"Secondary pane" group whose header button
    is "<title>, rename session". The Primary pane is the parent only while the view URL is the
    parent's local ID too; a split's Secondary pane is proven by its header (titles are unique,
    parent_context). Without pane groups the whole view is the parent only by URL.
    """
    root, shown = view[0], view[1]
    panes = [node for node, _ in _walk(root, native_only=True)
             if node.get('role') == 'AXGroup' and node.get('name') in ('Primary pane', 'Secondary pane')]
    if not panes:
        return root if shown == local_id else None
    header = title + ', rename session'
    found = [pane for pane in panes if any(node.get('role') == 'AXButton' and node.get('name') == header
             for node, _ in _walk(pane, native_only=True))]
    if len(found) != 1 or found[0].get('name') == 'Primary pane' and shown != local_id:
        return None
    return found[0]


def _later(pane):
    buttons = [node for node, _ in _walk(pane, native_only=True)
               if node.get('role') == 'AXButton' and node.get('name') == 'Load later messages']
    return buttons[0] if len(buttons) == 1 else None


def _bottom(pane):
    """The element to scroll into view to reach the end of the pane's loaded messages.

    Claude's web scroller exposes no AX scroll bar on macOS (measured 14/11, 5.11492.5), only
    AXScrollToVisible on elements: the "Load later messages" button when present, else the last
    element before the pane's Prompt field.
    """
    later = _later(pane)
    if later is not None:
        return later
    # Measured 14/11 18:50 (5.11492.5, runtime r3don2): a pane left above its end shows "Scroll to bottom";
    # after it come the session side panel and the Prompt, so "the last element before the Prompt" is no
    # message. The pane's own button brings the message list to its end (pressed, not scrolled into view).
    down = [node for node, _ in _walk(pane, native_only=True)
            if node.get('role') == 'AXButton' and node.get('name') == 'Scroll to bottom']
    if len(down) == 1:
        return down[0]
    last = None
    for node, _ in _walk(pane, native_only=True):
        if node.get('role') in ('AXTextArea', 'AXTextField') and node.get('name') == 'Prompt':
            break
        if node is not pane and node.get('ref') is not None:
            last = node
    return last


class _Abort(Exception):
    def __init__(self, status, reason):
        self.status, self.reason = status, reason


class _Skip(Exception):
    """Path B: the owner acted after the helper did, so the screen stays as the owner has it."""
    def __init__(self, reason):
        self.reason = reason


def _console():
    import plistlib
    from xml.parsers.expat import ExpatError
    try:
        result = subprocess.run(['/usr/sbin/ioreg', '-n', 'Root', '-d1', '-a'],
            capture_output=True, timeout=3)
        return result.returncode == 0 and console_unlocked(plistlib.loads(result.stdout), os.getuid())
    except (OSError, ValueError, subprocess.SubprocessError, plistlib.InvalidFileException, ExpatError):
        return False


def run(params, api, *, idle=idle_seconds, console=_console, clock=time.time, sleep=time.sleep):
    """One product-authorized native action; api is the external UI boundary.

    The caller holds the project lock and validates the complete owner grant
    and parent tool transcript. This child rechecks the frozen file fences and
    the still-live controller before creating a durable intent.
    """
    # CHỐT #327 path B ("Bấm ngay", the owner's per-request choice): no 120 s idle gate. A preferred
    # quiet gap before each view/focus change and the press, inside one budget per attempt
    # (budget_until, fixed by the controller); then go on. Without valid numbers: the idle path.
    force = (params.get('force') is True and all(type(params.get(key)) in (int, float)
             and math.isfinite(params[key]) for key in ('quiet', 'budget_until')))
    out = dict(status='manual', reason='', navigated=False, group_expanded=False,
        group_restored=None, view_restored=None, draft_kept=None, focus_restored=None,
        foreground_restored=None, build=getattr(api, 'build', None), path='B' if force else 'idle',
        waited=None, input_seen=False, restore_skipped=None, scrolled=False, web_ax=None, web_ax_restored=None)
    mode = params.get('mode')
    intent = Path(params['intent_file']) if params.get('intent_file') else None
    written = False
    last_idle = acted = None
    left = dict(front=None, focus=None, foreign=None)
    started = clock()
    old_view = old_draft = old_focus = old_front = None
    expanded_group = None

    def readable():
        if console() is not True or api.front_blocked() is not False:
            raise _Abort('busy', 'console_or_modal_unavailable')
        value = idle()
        if type(value) not in (float, int) or not math.isfinite(value):
            raise _Abort('busy', 'user_input_or_idle_unknown')
        return value

    def guard(label=''):
        nonlocal last_idle
        if mode == 'open':
            if console() is not True or api.front_blocked() is not False:
                raise _Abort('busy', 'console_or_modal_unavailable')
            return
        value = readable()
        if force:
            if label.startswith('restore'):
                # Give the screen back only while the owner stayed away since the helper first acted.
                if acted is not None and value < clock() - acted:
                    out['input_seen'] = True
                    raise _Skip('user_active:' + label)
                return
            if label == 'watch':
                return
            while value < params['quiet'] and clock() < params['budget_until']:
                out['input_seen'] = True
                sleep(0.1)
                value = readable()
            if value < params['quiet']:
                out['input_seen'] = True
            out['waited'] = round(clock() - started, 1)
            return
        if value < params['min_idle'] or last_idle is not None and value+0.001 < last_idle:
            raise _Abort('busy', 'user_input_or_idle_unknown')
        last_idle = value

    def controller_identity():
        app = read_mapping(params['app_file'])
        controller = params.get('controller_pid')
        if (type(controller) is not int or controller <= 0 or controller != os.getppid()
                or app.get('pid') != controller):
            raise _Abort('manual', 'controller_changed')
        os.kill(controller, 0)
        for key, value in params['app_expected'].items():
            if app.get(key, 0 if key == 'binding_revision' else None) != value:
                raise _Abort('manual', 'binding_changed')

    def fence():
        if mode == 'open':
            return
        if intent.exists() and not written:
            raise _Abort('uncertain', 'intent_already_exists')
        if (type(params.get('deadline')) not in (int, float) or not math.isfinite(params['deadline'])
                or clock() >= params['deadline']):
            raise _Abort('manual', 'deadline')
        if Path(params['ready_file']).exists():
            raise _Abort('manual', 'ready_arrived')
        controller_identity()

    def restore_fence(label):
        # READY/deadline govern Start; restoration still belongs to the same live controller/binding.
        if mode == 'open':
            return
        try:
            controller_identity()
        except _Abort as error:
            raise _Skip(error.reason + ':' + label) from error
        except (InvalidStateError, OSError, ValueError) as error:
            raise _Skip('controller_unavailable:' + label) from error

    def snapshot():
        root = api.snapshot()
        windows = [node for node, _ in _walk(root) if node.get('role') == 'AXWindow']
        if len(windows) != 1 or windows[0].get('minimized') is not False:
            raise _Abort('manual', 'window_unavailable')
        for node, _ in _walk(root):
            if (node.get('role') in ('AXSheet', 'AXDialog')
                    or 'Dialog' in (node.get('subrole') or '')
                    or node.get('modal') is True
                    or node.get('role') in ('AXButton', 'AXPopUpButton') and node.get('name') in (
                        'Trust workspace', 'Trust this workspace', 'Allow once', 'Allow', 'Grant access')):
                raise _Abort('manual', 'security_or_modal_dialog')
        view = _view(root)
        if not view:
            raise _Abort('manual', 'native_view_unknown')
        return view

    def draft(view):
        fields = [node for node, _ in _walk(view, native_only=True)
            if node.get('role') in ('AXTextArea', 'AXTextField') and node.get('name') == 'Prompt']
        if len(fields) != 1:
            return None
        value = api.value(fields[0]['ref'])
        return hashlib.sha256(value.rstrip('\r\n').encode()).hexdigest() if isinstance(value, str) else None

    def leave(target=None):
        # What the helper itself left after its own action; restore gives back only what still matches.
        # CHỐT #327 (Codex 18:11 #2): accept only a state the helper's own action can create (Claude in front,
        # focus inside Claude, the state the helper just gave back) or the state before it, unchanged.
        # Anything else came from elsewhere, or cannot be verified: give nothing back afterwards.
        front, focus = api.front(), api.focus()
        before_front = left['front'] if left['front'] is not None else old_front
        before_focus = left['focus'] if left['focus'] is not None else old_focus
        def ours(now, before):
            return now is not None and (api.claude_owned(now) or api.same(now, before)
                                        or target is not None and api.same(now, target))
        if old_front is not None and not ours(front, before_front):
            left['foreign'] = left['foreign'] or 'foreground'
        if old_focus is not None and not ours(focus, before_focus):
            left['foreign'] = left['foreign'] or 'focus'
        left.update(front=front, focus=focus)

    def final(label):
        # Right before an action, after every wait and every UI read: the hard stops again, never a wait.
        if force:
            readable()
        else:
            guard(label)

    def prepared(make):
        # CHỐT #360 (2): every native lookup that can wait (an element's action list, whether an attribute can
        # be set) runs here, before the caller's last checks; the call given back only performs the prepared
        # action. A failed lookup is raised by that call, exactly where the action itself used to fail.
        try:
            return make()
        except (OSError, ValueError) as error:
            failure = error  # the name bound by "except" is cleared when the block ends
            def fail():
                raise failure
            return fail

    def act(label, find, commit=None):
        # CHỐT #327 (Codex 16:37 and 18:11 #1): the possibly waiting guard first; then read the target again;
        # then the non-waiting checks and READY/deadline/binding, with nothing slow left before the press.
        nonlocal acted
        guard(label)
        view = snapshot()
        node = find(view)
        if node is None:
            raise _Abort('manual', 'target_changed:' + label)
        go = prepared(lambda: api.prepare(node['ref']))
        final(label)
        fence()
        if commit:
            commit()
        if acted is None and label in ('expand_group', 'open_parent'):
            acted = clock()
        go()
        leave()
        return view

    def press(node, label):
        # Restore steps only: they never wait (guard returns or stops) and run after Start, when READY is expected.
        # CHỐT #360 (2): prepare first; then "still what the helper left" and the guard; then the prepared press.
        go = prepared(lambda: api.prepare(node['ref']))
        mine(label)
        guard(label)
        restore_fence(label)
        go()
        leave()

    def mine(label):
        if left['foreign']:
            raise _Skip('changed:' + left['foreign'])
        if left['front'] is not None and not api.same(api.front(), left['front']):
            raise _Skip('changed:foreground')
        if left['focus'] is not None and not api.same(api.focus(), left['focus']):
            raise _Skip('changed:focus')

    def same_card(view, ref):
        pane = pane_of(view)
        again = _cards(pane, params['card_title'], api) if pane is not None else []
        return again[0] if len(again) == 1 and api.same(again[0]['ref'], ref) else None

    def ready_view():
        # After the opt-in Electron builds AXPress asynchronously (~2.5 s measured): wait a bounded time.
        for _ in range(25):
            try:
                view = snapshot()
                if out['web_ax'] in ('kept', 'not_needed') or api.pressable(view[0]):
                    return view
            except _Abort as error:
                if error.reason != 'native_view_unknown' or out['web_ax'] != 'enabled':
                    raise
            guard('watch')
            sleep(0.25)
        raise _Abort('manual', 'press_unavailable')

    def pane_of(view):
        return _pane(view, params['parent_title'], params['parent_local_id'])

    def find_cards(view):
        """The card is looked for only inside the parent's own pane: read; if absent, scroll that
        pane to its end and read again; then at most three "Load later messages" of that same
        pane, each followed by a scroll and a fresh read. None: the parent pane is not shown."""
        pane = pane_of(view)
        if pane is None:
            return view, None
        matches = _cards(pane, params['card_title'], api)
        steps = 0
        while not matches and steps < 4:
            if steps:
                if _later(pane) is None:
                    break
                act('load_later', lambda seen: _later(pane_of(seen)) if pane_of(seen) is not None else None)
                sleep(0.9)
                view = snapshot()
                pane = pane_of(view)
                if pane is None:
                    return view, None
            if _bottom(pane) is not None:
                # CHỐT #327 (Codex 18:11 #1): a scroll is an action too: wait, read, check, fence, then scroll.
                guard('scroll_pane')
                view = snapshot()
                pane = pane_of(view)
                if pane is None:
                    return view, None
                target = _bottom(pane)
                if target is not None:
                    button = target.get('role') == 'AXButton' and target.get('name') == 'Scroll to bottom'
                    go = prepared(lambda: api.prepare(target['ref'], 'AXPress' if button else 'AXScrollToVisible'))
                    final('scroll_pane')
                    fence()
                    go()
                    out['scrolled'] = True
                    sleep(0.6)
                    view = snapshot()
                    pane = pane_of(view)
                    if pane is None:
                        return view, None
            matches = _cards(pane, params['card_title'], api)
            steps += 1
        return view, matches

    def wait_view(prior, target, label):
        """Read the exact view for at most two seconds; a foreign view is never a no-op."""
        restoring = label.startswith('restore')
        until = clock() + 2
        while True:
            view = snapshot()
            if view[1] == target:
                leave()  # An asynchronous row action may only now have moved Claude's own focus/front.
            mine(label)
            guard(label if restoring else 'watch')
            if not restoring:
                fence()
            if view[1] == target:
                return view
            if view[1] != prior:
                raise _Skip('changed:view') if restoring else _Abort('manual', 'view_changed:' + label)
            if clock() >= until:
                return view
            sleep(0.1)

    def press_row(prior, target, title, label, previous_ref=None):
        """One prepared navigation press, valid only while the exact prior view/unique row survives."""
        restoring = label.startswith('restore')

        def row(view, ref=None):
            if view[1] == target:
                return None  # The preceding press finished during a wait or native lookup.
            if view[1] != prior:
                raise _Skip('changed:view') if restoring else _Abort('manual', 'view_changed:' + label)
            node = _row(view[0], title)
            if node is None or ref is not None and not api.same(node['ref'], ref):
                raise _Skip('changed:' + label) if restoring else _Abort('manual', 'target_changed:' + label)
            return node

        guard(label)
        node = row(snapshot(), previous_ref)
        if node is None:
            return
        mine(label)
        go = prepared(lambda: api.prepare(node['ref']))
        again = row(snapshot(), node['ref'])
        if again is None:
            leave()
        mine(label)
        if restoring:
            guard(label)  # READY is expected after Start; restore retains its ownership/input checks.
            restore_fence(label)
        else:
            final(label)
            fence()  # As in act(): nothing slow remains between the last hard stops and the action.
        if again is not None:
            go()
            leave()
            return node['ref']

    def show_parent(view):
        nonlocal expanded_group
        parent = _row(view[0], params['parent_title'])
        if parent is None and params.get('parent_group'):
            group = params['parent_group']
            def header(seen):
                buttons = [node for node, _ in _walk(seen[0], native_only=True) if node.get('role') == 'AXButton']
                headers = [node for node in buttons if node.get('name') == group and node.get('expanded') is False]
                return (headers[0] if len(headers) == 1
                        and sum(node.get('name') == 'New session in '+group for node in buttons) == 1 else None)
            if header(view) is not None:
                def expanding():
                    nonlocal expanded_group
                    expanded_group = group
                act('expand_group', header, expanding)
                out['group_expanded'] = True
                view = snapshot()
                parent = _row(view[0], params['parent_title'])
        if parent is None:
            raise _Abort('manual', 'parent_row_ambiguous')
        prior = view[1]
        pressed = act('open_parent', lambda seen: _row(seen[0], params['parent_title']),
            lambda: out.update(navigated=True))
        parent_ref = _row(pressed[0], params['parent_title'])['ref']
        view = wait_view(prior, params['parent_local_id'], 'open_parent')
        if view[1] != params['parent_local_id']:
            press_row(prior, params['parent_local_id'], params['parent_title'], 'open_parent', parent_ref)
            view = wait_view(prior, params['parent_local_id'], 'open_parent')
        if view[1] != params['parent_local_id']:
            raise _Abort('manual', 'parent_not_shown')
        return view

    def restore():
        # CHỐT #327 (Codex 16:37): nothing to give back when the helper changed nothing; otherwise give back
        # only the states that still match what the helper itself left (another program may have moved
        # the view, the focus or the front app without any input), and record why when it stops.
        if acted is None:
            return
        if out['navigated'] and mode != 'open' and old_view:
            try:
                view = snapshot()
                if view[1] != params['parent_local_id']:
                    raise _Skip('changed:view')
                if _row(view[0], old_view[2]):
                    back_ref = press_row(params['parent_local_id'], old_view[1], old_view[2], 'restore_view')
                    view = wait_view(params['parent_local_id'], old_view[1], 'restore_view')
                    if view[1] == params['parent_local_id'] and back_ref is not None:
                        press_row(params['parent_local_id'], old_view[1], old_view[2], 'restore_view', back_ref)
                        wait_view(params['parent_local_id'], old_view[1], 'restore_view')
            finally:
                view = snapshot()
                # A successful AXPress is not proof of a restored view, or of its draft.
                out['view_restored'] = view[1] == old_view[1]
                out['draft_kept'] = out['view_restored'] and old_draft is not None and draft(view[0]) == old_draft
        if expanded_group:
            view = snapshot()
            groups = [node for node, _ in _walk(view[0], native_only=True)
                if node.get('role') == 'AXButton' and node.get('name') == expanded_group]
            if len(groups) == 1 and groups[0].get('expanded') is True:
                press(groups[0], 'restore_group')
                out['group_restored'] = any(node.get('name') == expanded_group and node.get('expanded') is False
                    for node, _ in _walk(snapshot()[0], native_only=True))
            else:
                out['group_restored'] = False
        if mode != 'open' and old_front is not None:
            if old_focus is not None:
                go = (prepared(lambda: api.prepare_focus(old_focus))
                      if not api.same(api.focus(), old_focus) else None)
                mine('restore_focus')
                guard('restore_focus')
                restore_fence('restore_focus')
                if go:
                    go()
                out['focus_restored'] = api.same(api.focus(), old_focus)
                leave(old_focus)
            go = (prepared(lambda: api.prepare_front(old_front))
                  if not api.same(api.front(), old_front) else None)
            mine('restore_foreground')
            guard('restore_foreground')
            restore_fence('restore_foreground')
            if go:
                go()
            out['foreground_restored'] = api.same(api.front(), old_front)

    try:
        if mode not in ('start', 'open') or not params.get('parent_title') or not _LOCAL_ID.fullmatch(params.get('parent_local_id') or ''):
            raise _Abort('manual', 'parent_requires_normal_project_folder')
        if mode == 'start':
            ready = Path(params['ready_file'])
            if (intent is None or not intent.is_absolute() or not ready.is_absolute()
                    or intent.name != 'start-intent.json' or ready.name != 'ready.json'
                    or intent.parent != ready.parent or params.get('min_idle') != 120):
                raise _Abort('manual', 'invalid_request_paths')
            fence()
        if not api.trusted():
            raise _Abort('manual', 'Cần cấp quyền Trợ năng cho Python đang chạy TraoDoi.')
        guard('start')
        old_front, old_focus = api.front(), api.focus()
        # CHỐT #327 M3 (measured 14/11 15:04, Claude 5.11492.5, fixture chat): with Electron's web AX opt-in off
        # the view is readable but no web button offers AXPress. Look first; opt in only when the flag is
        # known to be False and AXPress is really missing, for this one action, and put it back afterwards.
        # A flag already on (another assistive client) is kept; an unreadable flag is never written.
        # Codex 18:11 #3: only the measured case (an unreadable view is not it), only for a run that can act
        # (checked before any write), and only right after the hard stops and READY/deadline/binding.
        flag = api.web_accessibility()
        first = snapshot()
        if mode == 'open':
            acts = first[1] != params['parent_local_id']
        else:
            acts = True
            if pane_of(first) is None:
                if first[1] == params['parent_local_id']:
                    raise _Abort('manual', 'parent_pane_unknown')
                if (not params.get('allow_nav') or not _row(first[0], first[2])
                        or old_front is None or old_focus is None):
                    raise _Abort('manual', 'safe_return_view_unknown')
        ready = not acts or api.pressable(first[0])
        if not acts:
            pass
        elif ready:
            out['web_ax'] = 'not_needed'
        elif flag is True:
            out['web_ax'] = 'kept'
        elif flag is False:
            final('web_ax')
            fence()
            out['web_ax'] = 'enabled' if api.set_web_accessibility(True) is True else 'unavailable'
        else:
            out['web_ax'] = 'unknown'
            raise _Abort('manual', 'web_ax_unknown')
        view = first if ready else ready_view()
        old_view = view
        if mode == 'open':
            if view[1] != params['parent_local_id']:
                view = show_parent(view)
            go = prepared(api.prepare_activate)
            guard()
            go()
            out.update(status='opened', reason='')
        else:
            view, matches = find_cards(view)
            if matches is None and view[1] != params['parent_local_id']:
                # The parent chat is not shown in any pane: open it from the sidebar, then look again.
                if (not params.get('allow_nav') or not _row(view[0], view[2])
                        or old_front is None or old_focus is None):
                    raise _Abort('manual', 'safe_return_view_unknown')
                old_draft = draft(view[0])
                if old_draft is None:
                    raise _Abort('manual', 'draft_unreadable')
                view = show_parent(view)
                fence()
                view, matches = find_cards(view)
            if matches is None:
                raise _Abort('manual', 'parent_changed' if out['navigated'] else 'parent_pane_unknown')
            if not matches:
                raise _Abort('manual', 'card_not_visible')
            if len(matches) != 1:
                raise _Abort('manual', 'native_card_not_unique')
            # CHỐT #327 (Codex 16:37, 18:11 #1): the possibly waiting guard first; then the slow read of the
            # exact card; then the hard stops and READY/deadline/binding, right before the intent.
            guard('invoke')
            card = same_card(snapshot(), matches[0]['ref'])
            if card is None:
                raise _Abort('manual', 'card_changed:invoke')
            if not api.pressable(card):
                raise _Abort('manual', 'press_unavailable')  # never write an intent that cannot be pressed
            final('invoke')
            fence()
            record = dict(at=clock(), card_title=params['card_title'], request_id=params['request_id'],
                attempt_id=params['attempt_id'], build=out['build'], navigated=out['navigated'])
            with intent.open('x', encoding='utf-8') as stream:
                json.dump(record, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            written = True
            # After the fsync: never wait again; read the card, then every check once more, then press.
            # A change keeps the intent (uncertain): nothing is pressed and nothing is ever retried.
            card = same_card(snapshot(), matches[0]['ref'])
            if card is None:
                raise _Abort('uncertain', 'card_changed:invoke_after_intent')
            # CHỐT #360 (2): the Start action is prepared here, with the slow card read and before the last
            # checks; after them only the prepared AXPress runs.
            go = prepared(lambda: api.prepare(card['ref']))
            final('invoke_after_intent')
            fence()
            if acted is None:
                acted = clock()
            go()
            leave()
            out.update(status='invoked', reason='')
    except _Skip as skip:
        out.update(status='uncertain' if written else 'manual', reason=skip.reason)
    except _Abort as error:
        out.update(status='uncertain' if written else error.status, reason=error.reason)
    except Exception as error:
        out.update(status='uncertain' if intent is not None and intent.exists() else 'manual',
                   reason=type(error).__name__)
    finally:
        try:
            if out['navigated'] or expanded_group or written:
                restore()
        except _Skip as skip:
            out['restore_skipped'] = skip.reason
        except _Abort as error:
            out.update(status='uncertain' if written else 'manual', reason=error.reason)
        except Exception as error:
            out.update(status='uncertain' if written else 'manual', reason=type(error).__name__)
        if out['web_ax'] == 'enabled':
            # Put back only the flag this action set, and only while it still reads True.
            try:
                if api.web_accessibility() is True:
                    out['web_ax_restored'] = (api.set_web_accessibility(False) is True
                                              and api.web_accessibility() is False)
                else:
                    out['web_ax_restored'] = 'changed'
            except Exception:
                out['web_ax_restored'] = False
    return out


class _Api:
    """Small read/AXPress client. Never prompts for Accessibility permission."""
    def __init__(self):
        if sys.platform != 'darwin':
            raise OSError('macOS required')
        self.cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        self.ax = ctypes.CDLL('/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices')
        p, i, l = ctypes.c_void_p, ctypes.c_int, ctypes.c_long
        self.owned, self.strings = [], {}
        def signature(lib, name, args, result):
            fn = getattr(lib, name)
            fn.argtypes, fn.restype = args, result
        for name, args, result in (
            ('CFStringCreateWithBytes', [p,p,l,ctypes.c_uint32,ctypes.c_bool],p),
            ('CFStringGetLength',[p],l), ('CFStringGetCString',[p,p,l,ctypes.c_uint32],ctypes.c_bool),
            ('CFGetTypeID',[p],ctypes.c_ulong), ('CFArrayGetCount',[p],l),
            ('CFArrayGetValueAtIndex',[p,l],p), ('CFBooleanGetValue',[p],ctypes.c_bool),
            ('CFURLGetString',[p],p), ('CFEqual',[p,p],ctypes.c_bool), ('CFRelease',[p],None)):
            signature(self.cf,name,args,result)
        for name in ('CFStringGetTypeID','CFArrayGetTypeID','CFBooleanGetTypeID','CFURLGetTypeID'):
            signature(self.cf,name,[],ctypes.c_ulong)
        for name,args,result in (
            ('AXIsProcessTrusted',[],ctypes.c_bool), ('AXUIElementCreateApplication',[i],p),
            ('AXUIElementCreateSystemWide',[],p), ('AXUIElementGetPid',[p,ctypes.POINTER(i)],i),
            ('AXUIElementSetMessagingTimeout',[p,ctypes.c_float],i),
            ('AXUIElementCopyAttributeValue',[p,p,ctypes.POINTER(p)],i),
            ('AXUIElementCopyActionNames',[p,ctypes.POINTER(p)],i),
            ('AXUIElementIsAttributeSettable',[p,p,ctypes.POINTER(ctypes.c_bool)],i),
            ('AXUIElementSetAttributeValue',[p,p,p],i), ('AXUIElementPerformAction',[p,p],i)):
            signature(self.ax,name,args,result)
        self.system = self.keep(self.ax.AXUIElementCreateSystemWide())
        self.ax.AXUIElementSetMessagingTimeout(self.system, ctypes.c_float(1))
        self.app, self.build = None, None
        import plistlib
        from xml.parsers.expat import ExpatError
        try:
            info = plistlib.loads(Path('/Applications/Claude.app/Contents/Info.plist').read_bytes())
            self.build = str(info.get('CFBundleVersion') or info.get('CFBundleShortVersionString') or '')
        except (OSError, ValueError, plistlib.InvalidFileException, ExpatError):
            pass

    def __enter__(self): return self
    def __exit__(self, *_): self.close()

    def keep(self, ref):
        if ref:
            self.owned.append(ref)
        return ref

    def close(self):
        for ref in reversed(self.owned):
            self.cf.CFRelease(ref)
        self.owned.clear()

    def string(self, text):
        if text not in self.strings:
            raw = text.encode('utf-8')
            self.strings[text] = self.keep(self.cf.CFStringCreateWithBytes(None,raw,len(raw),0x08000100,False))
        return self.strings[text]

    def text(self, ref, limit=1024):
        if not ref or self.cf.CFGetTypeID(ref) != self.cf.CFStringGetTypeID():
            return None
        length = self.cf.CFStringGetLength(ref)
        if length < 0 or length > limit:
            return None
        buffer = ctypes.create_string_buffer(length*4+1)
        return buffer.value.decode('utf-8') if self.cf.CFStringGetCString(ref,buffer,len(buffer),0x08000100) else None

    def attribute(self, ref, name):
        value = ctypes.c_void_p()
        if self.ax.AXUIElementCopyAttributeValue(ref,self.string(name),ctypes.byref(value)):
            return None
        return self.keep(value.value)

    def boolean(self, ref, name):
        value = self.attribute(ref,name)
        if value and self.cf.CFGetTypeID(value) == self.cf.CFBooleanGetTypeID():
            return bool(self.cf.CFBooleanGetValue(value))
        return None

    def array(self, ref):
        if not ref or self.cf.CFGetTypeID(ref) != self.cf.CFArrayGetTypeID():
            return []
        size = self.cf.CFArrayGetCount(ref)
        if not 0 <= size <= 8000:
            raise ValueError('AX array limit')
        return [self.cf.CFArrayGetValueAtIndex(ref,index) for index in range(size)]

    def trusted(self): return bool(self.ax.AXIsProcessTrusted())

    def same(self, left, right):
        if isinstance(left, tuple) or isinstance(right, tuple):
            return left is not None and left == right
        return bool(left and right and self.cf.CFEqual(left,right))

    # CHỐT #327 M1: macOS 26 answers -25204 for the system-wide AXFocusedApplication/
    # AXFocusedUIElement (measured 13-14/11). LaunchServices names the front app; that app's own
    # AX element gives its focused window and element. Save and restore use this same path.
    def _front_pid(self):
        """The LaunchServices front application's PID, or None when unknown."""
        try:
            asn = subprocess.run(['/usr/bin/lsappinfo','front'],capture_output=True,text=True,timeout=3)
            name = (asn.stdout or '').strip()
            if asn.returncode or not re.fullmatch(r'ASN:0x[0-9a-fA-F]+-0x[0-9a-fA-F]+:',name):
                return None
            info = subprocess.run(['/usr/bin/lsappinfo','info','-only','pid',name],
                capture_output=True,text=True,timeout=3)
            if info.returncode:
                return None
            text = info.stdout or ''
            match = re.fullmatch(r'"pid"=([1-9][0-9]*)',text.strip())
            if match:
                return int(match[1])
            matches = re.findall(r'(?m)^\s*pid\s*=\s*([1-9][0-9]*)(?:\s|$)',text)
            return int(matches[0]) if len(matches) == 1 else None
        except (OSError,ValueError,subprocess.SubprocessError):
            return None

    def _app_of(self, pid):
        ref = self.keep(self.ax.AXUIElementCreateApplication(pid))
        self.ax.AXUIElementSetMessagingTimeout(ref,ctypes.c_float(1))
        return ref

    def front(self):
        pid = self._front_pid()
        return ('app',pid) if pid else None

    def focus(self):
        pid = self._front_pid()
        if not pid:
            return None
        ref = self.attribute(self._app_of(pid),'AXFocusedUIElement')
        return ref if self._front_pid() == pid else None

    def value(self, ref): return self.text(self.attribute(ref,'AXValue'),1024*1024)

    def _pid(self, ref):
        value = ctypes.c_int()
        return value.value if ref and not self.ax.AXUIElementGetPid(ref,ctypes.byref(value)) else None

    def _processes(self):
        result = subprocess.run(['/bin/ps','-A','-o','uid=,pid=,comm='],capture_output=True,text=True,timeout=3)
        if result.returncode:
            raise OSError('process inventory unavailable')
        rows = []
        for line in result.stdout.splitlines():
            parts = line.strip().split(None,2)
            if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
                rows.append((int(parts[0]),int(parts[1]),parts[2]))
        return rows

    def front_blocked(self):
        """True unless one same-user front app has a valid focused window known not to be modal,
        and LaunchServices still names the same app after reading it."""
        pid = self._front_pid()
        if not pid:
            return True
        rows = [row for row in self._processes() if row[1] == pid and row[0] == os.getuid()]
        if len(rows) != 1 or Path(rows[0][2]).name in (
                'SecurityAgent','loginwindow','CoreServicesUIAgent','authorizationhost','System Settings'):
            return True
        window = self.attribute(self._app_of(pid),'AXFocusedWindow')
        if window is None or self.boolean(window,'AXModal') is not False:
            return True
        return self._front_pid() != pid

    def _claude(self):
        if self.app is None:
            rows = [row for row in self._processes() if row[0] == os.getuid()
                and row[2] == '/Applications/Claude.app/Contents/MacOS/Claude']
            if len(rows) != 1:
                raise ValueError('Claude main process is not unique')
            self.claude_pid = rows[0][1]
            self.app = self.keep(self.ax.AXUIElementCreateApplication(rows[0][1]))
            self.ax.AXUIElementSetMessagingTimeout(self.app,ctypes.c_float(1))
        return self.app

    def snapshot(self):
        count = 0
        def walk(ref, depth=0):
            nonlocal count
            count += 1
            if count > 8000 or depth > 80:
                raise ValueError('AX tree limit')
            role = self.text(self.attribute(ref,'AXRole'))
            node = dict(ref=ref,role=role,children=[])
            if role not in ('AXStaticText','AXTextArea','AXTextField'):
                node['name'] = self.text(self.attribute(ref,'AXTitle')) or self.text(self.attribute(ref,'AXDescription')) or ''
            elif role in ('AXTextArea','AXTextField'):
                node['name'] = self.text(self.attribute(ref,'AXDescription')) or self.text(self.attribute(ref,'AXTitle')) or ''
            for key,attr in (('enabled','AXEnabled'),('expanded','AXExpanded'),('minimized','AXMinimized'),('modal','AXModal')):
                node[key] = self.boolean(ref,attr)
            node['subrole'] = self.text(self.attribute(ref,'AXSubrole'))
            if role == 'AXWebArea':
                url = self.attribute(ref,'AXURL')
                node['url'] = (self.text(self.cf.CFURLGetString(url),4096)
                    if url and self.cf.CFGetTypeID(url) == self.cf.CFURLGetTypeID() else self.text(url,4096))
            if role not in ('AXMenuBar','AXStaticText','AXTextArea','AXTextField'):
                node['children'] = [walk(child,depth+1) for child in self.array(self.attribute(ref,'AXChildren'))]
            return node
        return walk(self._claude())

    def prepare(self, ref, action='AXPress'):
        """CHỐT #360 (2): read the element's action list now (a lookup that can wait); the call given back
        only performs the already prepared action, so nothing slow sits between the caller's last checks
        and the action."""
        actions = ctypes.c_void_p()
        if self.ax.AXUIElementCopyActionNames(ref,ctypes.byref(actions)):
            raise ValueError('AX actions unavailable')
        if action not in [self.text(item) for item in self.array(self.keep(actions.value))]:
            raise ValueError(action+' unavailable')
        name = self.string(action)
        def perform():
            if self.ax.AXUIElementPerformAction(ref,name):
                raise OSError(action+' failed')
        return perform

    def press(self, ref): self.prepare(ref)()

    def _prepare_true(self, ref, name):
        """Check that the attribute can be set now; the call given back only sets it."""
        allowed = ctypes.c_bool()
        key = self.string(name)
        if (not ref or self.ax.AXUIElementIsAttributeSettable(ref,key,ctypes.byref(allowed))
                or not allowed.value):
            raise ValueError('AX attribute is not settable')
        value = ctypes.c_void_p.in_dll(self.cf,'kCFBooleanTrue')
        def perform():
            if self.ax.AXUIElementSetAttributeValue(ref,key,value):
                raise OSError('AX attribute failed')
        return perform

    def _set_true(self, ref, name): self._prepare_true(ref,name)()

    def prepare_focus(self, ref): return self._prepare_true(ref,'AXFocused')

    def restore_focus(self, ref): self.prepare_focus(ref)()

    def claude_owned(self, token):
        """CHỐT #327 (Codex 18:11 #2): True only for Claude's own front-app token or an AX element of Claude."""
        try:
            self._claude()
        except (OSError, ValueError):
            return False
        pid = getattr(self, 'claude_pid', None)
        if not pid:
            return False
        if isinstance(token, tuple):
            return token == ('app', pid)
        return bool(token) and self._pid(token) == pid

    # CHỐT #327 M3: Electron's documented assistive-client opt-in; it changes no macOS permission.
    def web_accessibility(self): return self.boolean(self._claude(),'AXManualAccessibility')

    def set_web_accessibility(self, value):
        flag = ctypes.c_void_p.in_dll(self.cf,'kCFBooleanTrue' if value else 'kCFBooleanFalse')
        return not self.ax.AXUIElementSetAttributeValue(self._claude(),self.string('AXManualAccessibility'),flag)

    def actions(self, ref):
        names = ctypes.c_void_p()
        if self.ax.AXUIElementCopyActionNames(ref,ctypes.byref(names)):
            return []
        return [self.text(item) for item in self.array(self.keep(names.value))]

    def pressable(self, node):
        """True when a button in this subtree (or the node itself) offers AXPress."""
        return any(item.get('role') in ('AXButton','AXPopUpButton') and 'AXPress' in self.actions(item['ref'])
                   for item, _ in _walk(node, native_only=True))

    def prepare_front(self, token):
        if not (isinstance(token,tuple) and len(token) == 2 and token[0] == 'app'
                and type(token[1]) is int and token[1] > 0):
            raise ValueError('front token unknown')
        return self._prepare_true(self._app_of(token[1]),'AXFrontmost')

    def restore_front(self, token): self.prepare_front(token)()

    def prepare_activate(self): return self._prepare_true(self._claude(),'AXFrontmost')

    def activate(self): self.prepare_activate()()

    def scroll_to_visible(self, ref):
        """Scroll one element into view (no focus, no input)."""
        self.prepare(ref,'AXScrollToVisible')()


def run_helper(params, *, runner=subprocess.run, timeout=90):
    value = dict(params, controller_pid=os.getpid())
    env = {key:value for key,value in os.environ.items() if key not in (
        'CLAUDE_CODE_MESSAGING_TOKEN','CLAUDE_CODE_MESSAGING_SOCKET','CLAUDE_CODE_SESSION_ID','CLAUDE_PID','CODEX_THREAD_ID')}
    env['TRAODOI_AUTOSTART_PARAMS'] = base64.b64encode(json.dumps(value,ensure_ascii=False).encode()).decode()
    compiled = bool(globals().get('__compiled__')) or getattr(sys, 'frozen', False)
    command = ([os.path.abspath(sys.argv[0]), '--mac-autostart-helper'] if compiled
               else [sys.executable, str(Path(__file__).resolve()), '--helper'])
    try:
        result = runner(command,
            stdin=subprocess.DEVNULL,capture_output=True,timeout=timeout,env=env)
        answer = json.loads(result.stdout.decode('utf-8').strip()) if result.returncode == 0 else None
        if isinstance(answer,dict) and isinstance(answer.get('status'),str):
            return answer
    except (OSError,ValueError,subprocess.SubprocessError) as error:
        return dict(status='lost',reason=type(error).__name__)
    return dict(status='lost',reason='no_answer')


def helper_main():
    try:
        params = json.loads(base64.b64decode(os.environ.pop('TRAODOI_AUTOSTART_PARAMS',''),validate=True))
        with _Api() as api:
            result = run(params,api)
    except Exception as error:
        result = dict(status='manual',reason=type(error).__name__)
    print(json.dumps(result,ensure_ascii=False))
    return 0


if __name__ == '__main__':
    if sys.argv[1:] != ['--helper']:
        raise SystemExit('helper only')
    raise SystemExit(helper_main())
