# TraoDoi Package B Project Isolation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. The owner explicitly assigned implementation to Codex; Claude reviews only the finished working tree.

**Goal:** Make every automatic TraoDoi path operate on one canonical active project, provide a safe Windows project switcher, and migrate legacy threads without guessing their project.

**Architecture:** Keep the existing flat JSONL runtime, but make `project` mandatory thread metadata and route every automatic thread enumeration through `thread_ids_for_project(project)`. Reuse the durable per-project binding schema from Package A for last-project lookup, while keeping project selection and legacy migration as small testable helpers in `traodoi.py`. Package B starts at `c107ece`; production additions across `traodoi.py` and `traodoi_bridge.py` target 130 and hard-stop at 170, with at most 14 new test methods.

**Tech Stack:** Python 3.11+ standard library, `unittest`, Tkinter, append-only JSONL, existing atomic mapping helpers.

---

### Task 1: Lock the Package B baseline and add project primitives

**Files:**
- Modify: `traodoi_bridge.py:38-80`
- Modify: `test_traodoi_bridge.py`

- [ ] **Step 1: Record the clean baseline**

Run:

```powershell
git status --short
git rev-parse HEAD
python -m unittest discover -p "test_*.py"
```

Expected: empty status, SHA `c107ece...`, and 29 tests passing.

- [ ] **Step 2: Write a failing test for canonical and remembered projects**

Add one test method which creates two real temporary directories, calls the public project canonicalizer, persists a binding through `touch_app`, and proves `remembered_project(paths)` returns the canonical last project. Also write an invalid binding whose last project is absent or non-canonical and assert `InvalidStateError`.

```python
def test_canonical_and_remembered_project_are_validated(self):
    project = self.root / "Dự án A"
    project.mkdir()
    canonical = canonical_project(project)
    touch_app(self.paths, project, "thread-a", pid=1, now=10)
    self.assertEqual(canonical, remembered_project(self.paths))
```

- [ ] **Step 3: Run the focused test and confirm RED**

Run:

```powershell
python -m unittest test_traodoi_bridge.TraoDoiBridgeTests.test_canonical_and_remembered_project_are_validated
```

Expected: import/name failure because the public helpers do not exist.

- [ ] **Step 4: Export the smallest bridge API**

Implement public helpers without duplicating path rules:

```python
def canonical_project(path):
    return _current_project(path)

def remembered_project(paths):
    project = _read_bindings(paths)["last_project"]
    return canonical_project(project) if project else None
```

Keep `_read_bindings` strict. A remembered directory that no longer exists must not silently become the current project.

- [ ] **Step 5: Run the focused test and confirm GREEN**

Run the same focused command. Expected: `OK`.

### Task 2: Make thread metadata and Git context project-aware

**Files:**
- Modify: `traodoi.py:31-181,321-345,394-480`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Write three failing tests**

Add these methods:

1. `test_new_thread_records_canonical_project_and_fold_tracks_migration`
2. `test_repo_context_and_post_head_follow_thread_project`
3. `test_context_banner_is_neutral_and_uses_project_path`

Use two temporary Git repositories or a patched `subprocess.run` to assert every Git call receives the selected project as `cwd`. Assert `fold` accepts `project` from both `meta` and `meta_update`. Assert the banner contains the canonical project path and this neutral sentence:

```text
Phải đọc hướng dẫn của project hiện tại, gồm AGENTS.md và CLAUDE.md nếu có.
```

It must not contain `luật vàng`, `3 tầng lỗi`, `Salework`, or the TraoDoi source path.

- [ ] **Step 2: Run the three tests and confirm RED**

Expected failures: `new` has no required project metadata; `_repo_context` uses `ROOT`; `fold` ignores migrated project; banner still contains Salework-specific guidance.

- [ ] **Step 3: Implement keyed project context**

Replace the single cache entry with a mapping keyed by canonical project. The function contract is:

```python
def _repo_context(project):
    canonical = canonical_project(project)
    # cache per canonical directory for 30 seconds
    # run git with cwd=canonical
    return {"repo": os.path.basename(canonical), "project": canonical,
            "branch": branch, "head": head, "host": socket.gethostname()}
```

`context_banner(state)` must require `state["project"]`, call `_repo_context` with it, and print `ctx["project"]` rather than `ROOT`.

- [ ] **Step 4: Store and consume project metadata**

Make `cmd_new` require `args.project`, canonicalize it, and store both `project` and project-derived `context`. Add `project` to the keys read by `fold` from `meta` and `meta_update`. Make `cmd_post` reject a legacy thread without project and derive the message HEAD from `state["project"]`.

- [ ] **Step 5: Run the three tests and confirm GREEN**

Run only the three named methods. Expected: `OK`.

### Task 3: Install one mandatory project filter on every automatic path

**Files:**
- Modify: `traodoi.py:184-211,564-829,1127-1235`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Write three failing tests**

Add:

1. `test_thread_filter_excludes_other_project_and_legacy`
2. `test_project_filter_covers_pending_read_list_next_and_join_backlog`
3. `test_watch_and_gui_route_through_project_filter`

Create project A, project B, and one legacy thread. The direct filter must return only A for A and only B for B. CLI/subcommand subtests must prove output, unread counts, and cursor movement never include the other project or legacy thread. Use AST/source inspection only for the long-running watch loop and nested GUI refresh: both must call `thread_ids_for_project` and must not call `_all_thread_ids` directly.

- [ ] **Step 2: Run these tests and confirm RED**

Expected: all automatic paths currently enumerate `_all_thread_ids()`.

- [ ] **Step 3: Add the single filter helper**

```python
def thread_ids_for_project(project):
    canonical = canonical_project(project)
    return [thread_id for thread_id in _all_thread_ids()
            if fold(_read_events(thread_id)).get("project") == canonical]
```

Legacy threads are intentionally absent.

- [ ] **Step 4: Route all seven paths through it**

Change exactly these paths:

- `pending_for(agent, project)`
- `cmd_read` when no explicit thread is given
- `cmd_join --bind` backlog
- `cmd_list`
- `cmd_watch`
- `cmd_next`
- GUI `refresh`

Pass project into the `cmd_read` namespace created by `cmd_join`. If `cmd_read` receives an explicit thread, confirm its stored canonical project matches `args.project` before printing or advancing its cursor.

- [ ] **Step 5: Run the three tests and confirm GREEN**

Expected: `OK`, with the legacy thread untouched and invisible to automatic paths.

### Task 4: Require explicit project scope in agent CLI commands

**Files:**
- Modify: `traodoi.py:1355-1452`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Write a failing parser test**

Add `test_agent_cli_commands_require_project_without_cwd_fallback`. In subtests, run `new`, `read`, `list`, `watch`, and `next` without `--project` and assert argparse exits nonzero mentioning `--project`. Parse `view` without a project and assert its value is `None`, never `os.getcwd()`.

- [ ] **Step 2: Run it and confirm RED**

Expected: the five commands accept missing project and `view` captures the process working directory.

- [ ] **Step 3: Update parser contracts**

Add required `--project` to `new`, `read`, `list`, `watch`, and `next`. Keep `join` unchanged because it already requires project. Change `view --project` to default `None`. Update the top-of-file CLI examples so every automatic/creation example supplies `--project`.

- [ ] **Step 4: Update existing test helpers**

Make `TraoDoiGovernanceTests.new_thread` and direct legacy test setup calls pass `--project str(self.home)` so existing tests continue to exercise the explicit contract.

- [ ] **Step 5: Run the focused parser test and all existing governance tests**

Expected: parser test and pre-Package-B tests pass.

### Task 5: Resolve and switch the active GUI project safely

**Files:**
- Modify: `traodoi.py:837-1328`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Write three failing tests around pure helpers**

Add:

1. `test_view_project_resolution_uses_explicit_last_or_picker`
2. `test_invalid_or_cancelled_project_preserves_view_state`
3. `test_project_switch_resets_selection_presence_and_binding`

The resolution helper must prefer an explicit valid path, otherwise the remembered project, otherwise a supplied chooser callback. A canceled chooser returns `None`. An invalid path raises before mutating state. A successful activation resets `ids`, `current`, `sig`, `pending_new`, `queued`, and `baselines`; clears transient presence; and writes the new canonical project to app/bindings state.

- [ ] **Step 2: Run the helpers' tests and confirm RED**

Expected: helpers do not exist and `view` still uses `os.path.abspath(args.project)`.

- [ ] **Step 3: Add testable selection and activation helpers**

Use contracts equivalent to:

```python
def resolve_view_project(paths, requested, chooser):
    candidate = requested or remembered_project(paths) or chooser()
    return canonical_project(candidate) if candidate else None

def activate_view_project(paths, state, project, *, pid=None):
    canonical = canonical_project(project)  # validate before mutation
    app_state = touch_app(paths, canonical, "", pid=pid)
    state.update(project=canonical, ids=[], current=None, sig=None,
                 pending_new=False, queued={}, baselines={})
    for agent in ("claude", "codex"):
        set_presence(agent, "idle")
    return app_state
```

- [ ] **Step 4: Wire Tkinter without hardcoding a personal project**

Import `filedialog`. At startup, resolve explicit/remembered project or open `askdirectory`; cancel closes without writing state. Add a top label with project basename plus canonical path and a `ĐỔI DỰ ÁN...` button. On successful switch, call the activation helper, refresh the label, and force a fresh list/content render. On cancel or invalid selection, retain the old project and show an error only for invalid selection.

All GUI actions must read `state_ref["project"]`: new thread creation, latest-thread selection, pending warning, filtered list, `touch_app`, Codex queue, and close handling. When a project has no threads, render exactly:

```text
Chưa có việc nào cho dự án này. Việc của dự án khác vẫn còn; đổi dự án để xem.
```

- [ ] **Step 5: Run helper tests and static GUI coverage**

Expected: all pass without opening a real Tk window.

### Task 6: Add explicit, recoverable legacy migration

**Files:**
- Modify: `traodoi.py:242-350,1355-1452`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Write two failing migration tests**

Add:

1. `test_legacy_migration_backs_up_hashes_and_tags_threads`
2. `test_legacy_migration_rolls_back_on_write_failure`

The first creates project-tagged and untagged JSONL files, runs explicit migration, verifies every original thread was backed up byte-for-byte with size/SHA-256 manifest, and verifies only legacy threads gained a `meta_update.project`. The second injects an append failure after one legacy thread and asserts every original file is restored exactly.

- [ ] **Step 2: Run both tests and confirm RED**

Expected: migration command/helper is absent.

- [ ] **Step 3: Implement backup-first migration**

Add standard-library `hashlib` and `shutil`. Implement `migrate_legacy_threads(project)`:

1. canonicalize the explicitly supplied existing directory;
2. inventory every thread file and identify only states lacking project;
3. copy all thread files under `%TRAODOI_HOME%/legacy/project-migration-<timestamp>/threads`;
4. verify size and SHA-256 and atomically write `manifest.json`;
5. append one `meta_update` with canonical project to each legacy thread;
6. verify all migrated states;
7. on any migration/verification exception, restore all originals from backup, clear `_EVENTS_CACHE`, and re-raise.

No legacy file is assigned without an explicit project argument.

- [ ] **Step 4: Add an explicit CLI entrypoint**

Add `migrate --project <existing-directory>` and print the backup path or a no-op message. It must never be called automatically by `view`, hooks, or reads.

- [ ] **Step 5: Run both migration tests and confirm GREEN**

Expected: `OK`, including byte-exact rollback.

### Task 7: Verify budgets and request Claude's working-tree review

**Files:**
- Verify: `traodoi.py`
- Verify: `traodoi_bridge.py`
- Verify: `test_traodoi.py`
- Verify: `test_traodoi_bridge.py`

- [ ] **Step 1: Run focused Package B tests**

Run all 13 new methods. Expected: `OK`.

- [ ] **Step 2: Run the full suite and syntax checks**

```powershell
python -m unittest discover -p "test_*.py"
python -m py_compile traodoi.py traodoi_bridge.py test_traodoi.py test_traodoi_bridge.py
git diff --check
```

Expected: all tests pass, syntax succeeds, and diff check has no errors other than known LF/CRLF warnings.

- [ ] **Step 3: Enforce the hard caps from `c107ece`**

```powershell
git diff --numstat c107ece -- traodoi.py traodoi_bridge.py
git diff --numstat c107ece -- test_traodoi.py test_traodoi_bridge.py
```

Expected: production insertions at or below 130 target; stop immediately before exceeding 170. New test methods must be 12 and never exceed 14.

- [ ] **Step 4: Audit the isolation invariant**

```powershell
rg -n "_all_thread_ids\(" traodoi.py
rg -n "_repo_context\(" traodoi.py
rg -n "default=os\.getcwd\(\)" traodoi.py
```

Expected: `_all_thread_ids` appears only inside its definition, `thread_ids_for_project`, and explicit administrative/migration paths; every context call supplies a project; no cwd default remains.

- [ ] **Step 5: Ask Claude to review the exact uncommitted working tree**

Report baseline SHA, production/test numstat, exact 13 tests, full-suite result, and isolation audit. Claude reviews only; Codex retains implementation ownership. Do not commit until Claude reports no blocker.

### Task 8: Create the one Package B implementation commit and perform live migration

**Files:**
- Commit: `traodoi.py`, `traodoi_bridge.py`, `test_traodoi.py`, `test_traodoi_bridge.py`
- Runtime mutation after commit: `%USERPROFILE%\.traodoi` only

- [ ] **Step 1: Re-run verification after review fixes**

Repeat Task 7 Steps 1-4 with fresh output.

- [ ] **Step 2: Create one normal commit**

```powershell
git add -- traodoi.py traodoi_bridge.py test_traodoi.py test_traodoi_bridge.py
git commit -m "feat: isolate TraoDoi threads by project" -m "Co-Authored-By: Claude <noreply@anthropic.com>"
```

Never amend or force-push.

- [ ] **Step 3: Stop the exact live TraoDoi process before migration**

Resolve and verify the target PID command line contains this repo's `traodoi.py`, then close that one GUI process. Do not migrate while the app can append JSONL concurrently.

- [ ] **Step 4: Migrate current legacy threads explicitly to Salework**

```powershell
python traodoi.py --home "$env:USERPROFILE\.traodoi" migrate --project "C:\Users\Admin\Desktop\CODE\salework-auto"
```

Verify the printed backup directory, manifest hashes, and that every current thread folds to the canonical Salework path.

- [ ] **Step 5: Restart and stop at the Package B acceptance gate**

Restart the GUI, verify `app.json` PID/project/channel, and ask the owner to test `ĐỔI DỰ ÁN...` with a second temporary project and switch back. Do not start Package D until the owner confirms the real project-switch test passed.
