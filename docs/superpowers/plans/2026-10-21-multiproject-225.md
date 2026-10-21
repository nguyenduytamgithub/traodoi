# TraoDoi 2.2.5 execution plan

> Execute inline with superpowers:executing-plans. Owner decision 15, cycle 1; Codex implements and Claude reviews. No internal delegation or additional approval stage.

**Goal:** Meet the exact SPEC SHA256 45899360eb1758d1e23a2e31cac762bb792429c92de89d7eea808f43b3c147c6.

**Architecture:** Keep the existing per-project GUI, session hooks, JSON storage and Windows file locks. Scope presence, serialize short shared-map commits and extend the existing resolver only for non-Git ancestors.

**Tech stack:** Existing Python standard library, unittest, Nuitka and NSIS. No new dependency, service, storage or framework.

## Constraints

- Baseline is the 229-file official 2.2.4 snapshot, verified before overlay into this new worktree. Existing worktrees remain untouched.
- No commit or push is needed for identity: preserve source/build SHA256 manifests. Owner authorized source, tests, build and installation on May_Chinh only.
- Never stop Salework workers or reset live history, bindings, cursors, configuration or Windows protections.
- Native runtime acceptance requires owner greetings and test tokens in three fixture project pairs. Source tests and wake intent alone cannot satisfy it.

## Checklist and acceptance map

- [x] Verify SPEC and 229-file baseline; create isolated codex/traodoi-multiproject-225 worktree.
- [x] Start baseline full suite; stopped only own test process before source edits after prolonged run. This is INTERRUPTED, not PASS; RED controls below establish baseline defects.
- [x] Add `test_multiproject_runtime.py`: real JSON, processes for cursor output boundary, controlled schedule for bindings, non-Git ancestor/session boundaries, presence and semantic warning isolation. Run RED on 2.2.4.
- [x] B1 in `traodoi.py`: `set_presence(..., project=...)` and `get_presence(..., project=...)`, all writers/readers pass their canonical project; ignore unscoped legacy records for project-specific status. Preserve observations for both agents and warnings.
- [x] B2 in `traodoi.py`: retain full cursor for rendering/backlog, compute delivered updates separately; `_save_cursor` commits updates after output success under the existing short file lock, reading the current map and taking max per delivered key.
- [x] B3 in `traodoi_bridge.py`: `_remember_binding` uses one shared-map lock; `touch_app` heartbeat does not select last_project, activation and explicit binding do. Keep thread and process locking, without holding shared-map locks during listeners or output.
- [x] B4 in `traodoi_bridge.py`: exact known scope wins, preserve Git contracts, choose nearest canonical known non-Git ancestor; only direct verified bind may choose a new owner, ordinary/background resolution requires existing session ownership. Separate child scope blocks borrowing its parent, including offline child.
- [x] Run GREEN regressions and affected existing suites; then VERSION 2.2.5, CHANGELOG and concise HUONG-DAN.md usage. Do not refactor unrelated code.
- [ ] Fresh full suite on final candidate; source manifest and build from an immutable short-path snapshot with existing build tooling.
- [ ] Verify compiled fixture behavior and release hashes. Back up installed 2.2.4 and live data/config, install 2.2.5 via established installer; verify rollback runtime and data preservation by event/prefix, allowing valid concurrent progress.
- [ ] Three native Desktop pairs: owner greetings, distinct simultaneous tokens, minimize/switch, busy/idle, reopen one GUI, replace one session; prove correct receiving transcripts and channel replies, dispatch timing and no cross-project effects.
- [ ] Freeze final artifact map, self-check logs, report body and evidence_v1 JSON. Run generated report check, submit matching report once; await Claude's independent review. No completion claim before all required criteria and current-cycle pass.

## Test commands

```powershell
python -B -m unittest test_multiproject_runtime -v
python -B -m unittest test_traodoi_bridge test_traodoi test_hook_worktree test_wake_origin_regressions test_reply_session test_worktree_diagnostics
python -B -m unittest discover -p 'test_*.py'
```

## Evidence and continuation

External evidence directory: `C:/Users/Admin/.codex/visualizations/2026/10/21/01a15c82-6e93-7da2-bc16-9ac81592c6bf/traodoi-multiproject-investigation`.
Frozen decision and generated report commands: `execution-grant-15-cycle1.txt` there. Keep the plan checkbox state and execution-state.json current; resume from those plus source manifest and fresh CodeGraph query, not conversational recollection.
