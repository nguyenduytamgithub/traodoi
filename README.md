# TraoDoi

TraoDoi is a standalone repository for the local agent discussion channel and
its connected bridge. It targets Python 3.14 and uses only the standard
library.

Runtime state is local. The bridge resolves its home from `TRAODOI_HOME` when
set, otherwise from `%LOCALAPPDATA%\TraoDoi`; conversation files live below the
home at `bus\`. The repository does not use Firebase.

This project is independent from the business automation project. Developing
or running TraoDoi must not modify that project's source files or runtime
state.

Run the test suite with:

```powershell
python -m unittest discover -p "test_*.py"
```

## Connected workflow (Task 4)

1. Open `MO_TRAODOI.vbs` (or run `python traodoi.py view`). The GUI owns the
   live app lease; closing it makes joins and wakes safe no-ops.
2. While the GUI is open, bind a real project/channel/session. This also saves
   the opt-in app context:

   ```powershell
   python traodoi.py bind --as codex --project C:\path\to\project --channel main --session <thread-id>
   python traodoi.py bind --as claude --project C:\path\to\project --channel main --session <session-id>
   ```

3. At the beginning of a bound chat, run `join`. Codex discovers its session
   from `CODEX_THREAD_ID`; Claude uses `CLAUDE_SESSION_ID` only when that
   variable is present. `--session` is always available explicitly:

   ```powershell
   python traodoi.py join --as codex --session <thread-id>
   python traodoi.py join --as claude --session <session-id> --json
   ```

   The default join context is safely bounded. Complete messages that do not
   fit remain unread for the next join; one individually oversized message is
   stored exactly in `delivery_artifacts\` and represented by a digest/path.
   Use `--full` only for an explicit interactive export, never from a hook.

4. In **Việc mới**, choose **Tiếp tục phiên hiện tại** to keep the active
   bindings, or **Phiên sạch** to issue one-use clean-join tokens. A different
   chat without a token cannot steal a binding; after choosing clean mode,
   open a new Claude/Codex chat.
5. Inspect truth with `status --project ... --channel ...`. `unbind` requires
   the exact session and generation, so a stale chat cannot disconnect its
   replacement.

`CONNECTED` is intentionally strict: the GUI lease must be live, the binding
must be enabled and fresh, and an adapter receipt must be fresh, verified,
healthy, and match the current session plus generation. `BUSY` additionally
requires a fresh `thinking` presence observation; stale presence does not keep
an agent busy.
Until the Task 5 adapters write such a receipt, a successful manual bind/join
normally shows `DEGRADED` rather than pretending to be connected.

Known rollout limits:

- A blank Codex task still needs its first real user prompt before `join` can
  run in that task.
- Claude long-idle delivery remains unverified until the Task 6 acceptance
  run, so the truthful label stays `DEGRADED` where that capability is not
  verified.
- Task 4 does not spawn Claude/Codex chats and does not install adapters,
  daemons, scheduled tasks, or polling jobs.
