"""Incremental conversation rendering for the project window (GĐ2).

Each timeline event becomes a header (role label in its colour, local time,
message type, "Sao chép" link) and a body whose ``` blocks get their own copy
link. Long bodies fold. A later render of the same work item that only adds
events inserts just those events before the footer, so the reader's position
and the earlier text stay untouched.
"""
from __future__ import annotations

import hashlib

import traodoi_view_ui as view

_MARK = 'conv_footer'  # Start of the status footer; events are inserted here.


def _event_key(event):
    kind = event.get('kind')
    if kind == 'blind_commit_v1':
        digest = str(event.get('payload_sha256') or '')
    elif kind == 'blind_reveal_v1':
        digest = hashlib.sha256(
            f"{event.get('blind_id')}|{event.get('trigger')}|{event.get('revealed_agents')}".encode('utf-8')
        ).hexdigest()
    else:
        digest = hashlib.sha256(str(event.get('text') or '').encode('utf-8')).hexdigest()
    return (event.get('from'), event.get('at'), kind, event.get('round'), digest)


class ConversationView:
    def __init__(self, text, fonts, colors, *, copy, kind_label=None, extra_lines=None, now=None):
        self.text, self.fonts, self.copy = text, fonts, copy
        self.kind_label = kind_label
        self.extra_lines = extra_lines or (lambda _event: [])
        self.now = now
        self.thread = self.header = self.footer = None
        self.keys, self.messages, self.blocks, self.folds = [], [], [], {}
        self._hidden_lines = {}
        text.configure(font=fonts['read'])
        self.apply_colors(colors)
        text.tag_bind('link', '<Enter>', lambda _e: text.configure(cursor='hand2'))
        text.tag_bind('link', '<Leave>', lambda _e: text.configure(cursor=''))

    def apply_colors(self, colors):
        text, fonts = self.text, self.fonts
        text.configure(background=colors['bg'], foreground=colors['fg'],
                       insertbackground=colors['fg'], selectbackground=colors['select'],
                       selectforeground=colors['fg'], inactiveselectbackground=colors['select'])
        text.tag_configure('head', font=fonts['head'], foreground=colors['fg'])
        text.tag_configure('meta', font=fonts['meta'], foreground=colors['muted'])
        text.tag_configure('body', font=fonts['read'], foreground=colors['fg'], lmargin1=4, lmargin2=4)
        text.tag_configure('code', font=fonts['mono'], background=colors['code_bg'],
                           foreground=colors['code_fg'], lmargin1=14, lmargin2=14, rmargin=8)
        text.tag_configure('link', font=fonts['meta'], foreground=colors['link'], underline=True)
        text.tag_configure('warn', font=fonts['read_bold'], foreground=colors['warn'])
        for role in ('claude', 'codex', 'antigravity', 'user', 'other'):
            if role in colors:
                text.tag_configure('role_' + role, font=fonts['read_bold'], foreground=colors[role])
        text.tag_configure('gap', font=fonts['meta'])
        text.tag_raise('link')

    # -- public ---------------------------------------------------------
    def render(self, thread_id, header_lines, events, footer_lines):
        """Draw a work item. Returns 'full', 'append', 'footer' or 'none'."""
        keys = [_event_key(event) for event in events]
        header, footer = list(header_lines), list(footer_lines)
        known = len(self.keys)
        if (thread_id != self.thread or header != self.header
                or len(keys) < known or keys[:known] != self.keys):
            self._full(thread_id, header, events, keys, footer)
            return 'full'
        if len(keys) > known:
            self._edit(lambda: (self._emit_events(events[known:], start=known), self._write_footer(footer)))
            self.keys, self.footer = keys, footer
            return 'append'
        if footer != self.footer:
            self._edit(lambda: self._write_footer(footer))
            self.footer = footer
            return 'footer'
        return 'none'

    def copy_message(self, index):
        self.copy(self.messages[index])

    def copy_block(self, index, block):
        self.copy(self.blocks[index][block])

    def is_folded(self, index):
        tag = self.folds.get(index)
        return bool(tag) and str(self.text.tag_cget(tag, 'elide')) in ('1', 'true')

    def toggle_fold(self, index):
        tag = self.folds.get(index)
        if not tag:
            return
        folded = self.is_folded(index)
        self.text.tag_configure(tag, elide=not folded)
        link = f'foldlink{index}'
        ranges = self.text.tag_ranges(link)
        if ranges:
            hidden = self._hidden_lines.get(index, 0)
            label = 'Thu gọn' if folded else f'Xem thêm ({hidden} dòng)'
            self._edit(lambda: (self.text.delete(ranges[0], ranges[1]),
                                self.text.insert(ranges[0], label, ('link', link))))

    # -- internals ------------------------------------------------------
    def _edit(self, action):
        self.text.configure(state='normal')
        try:
            action()
        finally:
            self.text.configure(state='disabled')

    def _full(self, thread_id, header, events, keys, footer):
        def draw():
            self.text.delete('1.0', 'end')
            for tag in [t for t in self.text.tag_names() if t.startswith(('copymsg', 'copyblk', 'fold'))]:
                self.text.tag_delete(tag)
            self.messages, self.blocks, self.folds, self._hidden_lines = [], [], {}, {}
            for number, line in enumerate(header):
                self.text.insert('end', line + '\n', 'head' if number == 0 else 'meta')
            self.text.insert('end', '\n', 'gap')
            self.text.mark_set(_MARK, 'end-1c')
            self._emit_events(events, start=0)
            self._write_footer(footer)
        self._edit(draw)
        self.thread, self.header, self.keys, self.footer = thread_id, header, keys, footer

    def _put(self, chunk, *tags):
        self.text.mark_gravity(_MARK, 'right')
        self.text.insert(_MARK, chunk, tags)

    def _link(self, label, tag, command):
        self.text.tag_bind(tag, '<Button-1>', lambda _e: (command(), 'break')[1])
        self._put(label, 'link', tag)

    def _emit_events(self, events, *, start):
        for offset, event in enumerate(events):
            index = start + offset
            ev_kind = event.get('kind')
            if ev_kind == 'blind_commit_v1':
                from traodoi_blind import format_blind_commit_line
                message = format_blind_commit_line(event)
            elif ev_kind == 'blind_reveal_v1':
                from traodoi_blind import format_blind_reveal_block
                message = format_blind_reveal_block(event)
            else:
                message = str(event.get('text') or '')
            role, label, when, kind = view.header_parts(event, now=self.now)
            if self.kind_label:
                kind = self.kind_label(event)
            self.messages.append(message)
            self.blocks.append([])
            self._put(label, 'role_' + role)
            self._put(f'  ·  {when}  ·  {kind}   ', 'meta')
            self._link('Sao chép', f'copymsg{index}', lambda i=index: self.copy_message(i))
            self._put('\n')
            body_start = self.text.index(_MARK)
            if ev_kind == 'blind_reveal_v1' and isinstance(event.get('disagreement_matrix'), dict) and event['disagreement_matrix'].get('has_disagreement'):
                self._put(message.rstrip() + '\n', 'warn')
            else:
                # Split the ORIGINAL text: a block's copy must keep every character (an
                # unclosed fence runs to the end, trailing spaces/newlines included).
                # Only the display drops trailing blank lines.
                for kind_name, content in view.split_message_blocks(message):
                    if kind_name == 'code':
                        number = len(self.blocks[index])
                        self.blocks[index].append(content)
                        self._link('Sao chép khối', f'copyblk{index}_{number}',
                                   lambda i=index, n=number: self.copy_block(i, n))
                        self._put('\n')
                        self._put(content.rstrip('\n') + '\n', 'code')
                    else:
                        self._put(content.rstrip() + '\n', 'body')
            for line in self.extra_lines(event):
                self._put(line + '\n', 'meta')
            fold = view.fold_point(message.rstrip())
            if fold:
                keep, total = fold
                hidden_from = self.text.index(f'{body_start} + {keep} lines linestart')
                tag = f'fold{index}'
                self.text.tag_add(tag, hidden_from, _MARK)
                self.text.tag_configure(tag, elide=True)
                self.folds[index] = tag
                self._hidden_lines[index] = total - keep
                self._link(f'Xem thêm ({total - keep} dòng)', f'foldlink{index}',
                           lambda i=index: self.toggle_fold(i))
                self._put('\n')
            self._put('\n', 'gap')

    def _write_footer(self, footer):
        # Stop before Tk's final newline: a range ending at 'end' makes Tk also delete
        # the newline just before the mark, which ate the gap/body end of the last message.
        self.text.delete(_MARK, 'end-1c')
        self.text.mark_gravity(_MARK, 'left')
        for line in footer:
            text, tag = (line if isinstance(line, tuple) else (line, 'warn'))
            self.text.insert('end', text + '\n', tag)
