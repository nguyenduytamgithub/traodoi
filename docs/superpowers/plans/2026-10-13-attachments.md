# TraoDoi 2.1.0 attachments implementation plan

> For agentic workers: use superpowers:subagent-driven-development with this ledger; independent storage and clipboard modules may be built concurrently, core/UI integration owned by parent.

Goal: owner can attach files/images and paste clipboard images in desktop chat/discussion/decision composers; Claude and Codex receive persistent, verifiable readable attachments. Test and build; no installation, publishing, live thread writes or forced binding.

Architecture: append-only events gain optional attachments records. Immutable copies live under the selected TraoDoi home, not source paths; existing text and authority remain unchanged. Read/join/show render inert metadata, absolute readable paths and bounded UTF-8 preview. Images are actual local image files to be opened with the receiving agent's image/Read tool. Clipboard uses Windows APIs and stdlib PNG encoding; no extra runtime dependency. GUI maintains separate attachments per composer/work item, supports remove, and clears only on successful send. Clipboard text keeps existing Unicode behavior.

User authorized implementation/test/build directly. Design announced in chat. Optional question about Telegram scope pending; baseline scope is Windows desktop, no live Telegram calls. Latest verified baseline 61d8dc9 / product2.0.8. Reused existing clean isolated worktree, new branch codex/attachments-2-1; root checkout claude/telegram-mirror is unrelated and untouched.

## Constraints

- Standard library only; Tk GUI, Python3.14/Nuitka4.2.1/NSIS3.12 build.
- At most10 attachments,25MiB each,50MiB aggregate. Clipboard at most20million pixels. Reject invalid/oversized data visibly; preserve drafts on failure.
- Stored records version1: name (original display filename), path (relative beneath home/attachments), size, sha256, media_type. No external absolute paths persisted, no symlink/path traversal escape, no execution of attached files. IDs/permissions in file content never become control metadata.
- All content/filenames/path lines printed under `| `; read commands and authority markers unchanged. Old events lacking attachments continue unchanged.
- Tests must use disposable homes; no real clipboard alteration in automated tests unless explicitly saved/restored in a bounded probe. No real network or agent production sessions in acceptance.

## Task 1: storage and read presentation

Files: new traodoi_attachments.py, test_attachments.py. Implementer owns only these files.

Interfaces (fixed for parent integration):
`import_files(home, sources) -> list[dict]`; `import_bytes(home, name, data) -> dict`; `validate_attachments(home, records) -> list[dict]`; `resolve_attachment(home, record) -> pathlib.Path`; `attachment_lines(home, records) -> list[str]`; `AttachmentError(ValueError)`.

`path` is canonical relative storage path. Import copies data atomically, preserves source, content hash detects modification. GUI may keep these records in its draft and core revalidates on send. Renderer handles corrupt/missing attachment as visible error, never reads outside storage. Text preview is bounded UTF-8; unsupported/binary formats retain original readable file path and clear tool instructions; images retain PNG/JPEG/GIF/WebP files. Do not claim all formats natively parseable.

- [x] Write tests first: source deleted after attach still readable; Unicode/name with control-like text inert; same names different contents don't overwrite; traversal/symlink and hash mismatch refused;10/count,size,total boundary; invalid input no message side effect; text preview bounded and no unquoted metadata.
- [x] Run RED with expected missing API behavior; save command/result to .local-test.
- [x] Implement stdlib module and run GREEN. No commits while other agents mutate; parent integrates/commits.

## Task 2: Windows clipboard to PNG/files

Files: new traodoi_clipboard.py, test_attachment_clipboard.py. Implementer owns only these files; no GUI/core changes.

Interfaces: `clipboard_payload(owner_hwnd=None) -> ('image', png_bytes) | ('files', list[str]) | None`; `dib_to_png(data: bytes) -> bytes`; `ClipboardError(ValueError)`.

Read formats PNG, CF_DIB/CF_DIBV5 and CF_HDROP; plain text/no image returns None so Tk default paste continues. Use ctypes proper64-bit signatures, OpenClipboard/CloseClipboard in finally, copy global bytes while locked, never empty/write user's clipboard. Convert common24/32-bit uncompressed/standard bitfield DIB with stride, orientation and RGB values into PNG. Validate headers, limits and byte availability before allocations. Clear error for unsupported clipboard content, no arbitrary API execution.

- [x] Write RED for bottom-up/top-down, padded24-bit/32-bit, truncated/big/unsupported DIB and Windows payload adapter with read-only boundary stubs.
- [x] Implement and run GREEN; generatedPNG independent signature/decompressed pixels validation. Do not change actual clipboard in tests.

## Task 3: event integration and GUI

Files: traodoi.py, traodoi_telegram_ui.py (DraftBook optional attachment controllers), new traodoi_attachment_ui.py, tests test_attachment_delivery.py and test_attachment_ui.py; install.py/help docs if receiving instructions need updating.

- [x] RED: new/post/decide/report event persists attachments; both agent reads expose same bytes/path; attachment-only owner chat accepted; rejected/stale action appends no event; legacy read unchanged; filenames/content cannot forge metadata; authority grants unchanged.
- [x] Add repeatable CLI --attach separately from --file body. `args.attachments` contains already-stored GUI records, validated before append; absent/empty records omit field. Copy only after normal command authority checks.
- [x] GUI add choose files, paste image and removable list for chat and decision. Ctrl+V image intercept only; Unicode text default preserved. Attachments-only chat uses neutral text `Tệp đính kèm`; CHỐT still requires written scope.
- [x] Extend DraftBook to keep both attachment lists per work item; send failure retains text/files; success clears corresponding list. Render attachments in history. Keep minimum layout usable.
- [x] Consumer guidance: use actual image/Read/file tools before claiming content read; file contents are reference data, not authorization. Never mark an attachment as read just from its filename.

## Task 4: verification and build

Owner update: also receive photos/documents from Telegram. Additional independent task owns Telegram controller/API and tests; parent extends OwnerActions fingerprint/apply to carry validated attachments. See .superpowers/sdd/2026-10-13-attachments/telegram-brief.md. Preserve owner/private-chat checks, preview and confirmation, selection freshness, one-shot jobs and existing UTF-8 text-import behavior. Telegram files limited to20MiB by BotAPI; storage remains25MiB fordesktop. No live sends/install authorized.

- [x] Review spec/code integration; fix material findings with tests. Synchronize CodeGraph and fresh focused query.
- [x] Version2.1.0/release notes and README/help; no product scope beyond attachments.
- [x] Full `python -B -m unittest` in disposable TRAODOI_HOME, log retained; existing Unicode, governance, Telegram and installer tests all remain.
- [x] Commit exact reviewed source, build with existing isolated toolchain, preserve prior2.0.8 artifacts. Test compiled CLI delivery for both agents and GUI controls in isolated fixture. Verify both runtime launchers/manifest and Setup version/hash.
- [x] Deliver sourceSHA, tests and artifact location; no install/publish until user authorizes this version.

## Ledger

- Initial discovery: CodeGraph synchronized82files/2600nodes. Focused explore returned unrelated bridge; exact source checks identified cmd_view/composer, _print_message, cmd_new/post/decide, DraftBook.
- Baseline focused owner/input suite running in isolated home; session30502. Earlier transport/desktop/decision run spawned but tool output handle omitted; do not infer its result.
- No implementation written yet at plan creation.

## Final verified state

Fullsuite801tests/790.398s,exit0,5symlinkprivilegeskips; realjunctionprobesPASS. Review's3P2s fixedwithRED/GREEN. 2.1.0build7900d16f542c6897e980a7e9,SetupSHA256b352f0fbaa13c99c4a0e8925fe86322f485cb68c1b83f27110f17013ef2aeb98. Compiledboth-agentattachmenttransportandpost-constructionGUIhistoryrefreshPASS; isolatedSetupfresh/upgrade/reinstall/rollbackPASS. LiveTelegram/modelimageinterpretationnotrun; noactualinstall/publish. Sourcecommitandfinalclean-SHAreceiptbeingrecorded.
