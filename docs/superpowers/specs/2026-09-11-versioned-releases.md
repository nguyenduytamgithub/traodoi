# TraoDoi versioned releases

Approved by the owner on 2026-09-11: implement the proposed release/version design, push the current branch, and leave installation and final live testing to the owner.

- Release 1.0.1 includes the verified shortcut retry fix and this version/release work.
- One Python module owns the semantic version, release date and release notes. The GUI, source installer, runtime manifest, CLI/GUI EXE properties and Setup properties consume it.
- The main window title contains `TraoDoi v1.0.1 — <project>`. A prominent version label remains visible at the top, with a version-information dialog and a copy-support-information action. Full build identifiers belong in this dialog.
- Before interactive installation modifies state, show current and incoming versions. Same-version repair is permitted; an incoming older version is rejected before runtime, shortcuts or user configuration change. Historical installers built before this guard cannot retroactively acquire it.
- Published releases use immutable version directories, each with Setup and metadata. `current/TraoDoi-Setup.exe` is the stable handoff path. Publishing identical bytes is idempotent; publishing different bytes under an existing version or promoting an older release fails without replacing current.
- Only promote verified build output after source, package and isolated installation tests pass. Keep old known Desktop installers in a separate legacy archive, retaining their original bytes and hashes. A clearly named Desktop setup shortcut points at the stable current path.
- Preserve all live application files, history, bindings and agent integration during this task. The owner performs installation and the final live conversation test.
- Work and push on `codex/traodoi-thin-v1`. Investigate recovered Git remotes first; if none exists, the owner authorizes a new private GitHub repository. Do not publish binaries or private machine evidence into Git history.

Implementation uses standard-library Python, Tkinter, the existing Nuitka 4.2.1 / Python 3.14 / Zig 0.16 build and NSIS 3.12. No online updater or background service is in scope.
