# Stale Agent Binding Recovery Design

## Problem

TraoDoi keeps one Claude session and one Codex task id for each project. Those
values survive GUI and installer restarts. If the user changes Claude account,
opens another agent session, starts the GUI after the agent, or another Codex
task writes the project binding, the saved id can point at an old task. The GUI
then wakes that id while the session the user is looking at receives nothing.

Claude currently makes this circular: `UserPromptSubmit` checks the saved id
before it does any work. A direct prompt in the new live session is therefore
ignored and cannot repair the stale binding. Its later `Stop` hook also exits
before arming the listener.

Codex has no equivalent lifecycle hook. Its installed instruction binds only on
the first turn. If the GUI was closed then, or the binding changes later, a
subsequent direct user turn does not repair it.

## Approved behavior

1. Treat a Claude `UserPromptSubmit` hook as direct evidence that its supplied
   session is the session the user is actively using. While the project GUI and
   selected channel are live, bind that session before rendering advisory
   context.
2. Keep Claude `Stop` exact-session-only. A delayed Stop event from an older
   session must not take ownership back from the newer session.
3. Update the managed Codex instructions so every direct, non-`TRAODOI_WAKE`
   user turn refreshes the current task binding. A wake still uses ordinary
   exact-session `join` and cannot take over a binding.
4. Keep ordinary `join` exact-session-only and do not broadcast a message to
   multiple sessions. Existing JSONL, cursor, reply, decision, and review
   contracts stay unchanged.

## Verification

- A stale Claude binding is replaced by the current `UserPromptSubmit` session,
  which receives non-consuming advisory context.
- A delayed Stop from the displaced Claude session cannot reclaim the binding.
- Generated Codex integration text distinguishes direct turns from wake turns
  and retains the exact `--bind`/non-`--bind` commands.
- Focused tests, the full unit suite, Python compilation, packaged runtime
  verification, and installer build must pass before installation.
