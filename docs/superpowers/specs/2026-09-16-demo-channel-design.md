# Separate demo and official downloads

The owner explicitly requested implementation and publication: demo versions use `0.x.x`, official versions use `1.x.x`, and the first pair is `0.0.3` / `1.0.3`. Both initially have the same features. Future demo-only feedback belongs to the demo branch; sharing a suffix identifies a release pair, not a permanent guarantee that both branches have identical features. No trial time limit, license, activation or framework is added.

## Chosen design

- Keep private source repository `nguyenduytamgithub/traodoi`. Official development stays on `codex/traodoi-thin-v1`; create `codex/traodoi-demo` in an ignored isolated worktree. Do not merge the old 48-hour branch.
- Keep the existing official downloads repository `nguyenduytamgithub/traodoi-download` and immutable `v1.0.3` assets. Add public `nguyenduytamgithub/traodoi-demo-download`, with only customer documentation and installer assets.
- Each repository has its own stable latest-download URL. Demo's public filename is `TraoDoi-Demo-Setup.exe`; official remains `TraoDoi-Setup.exe`. Public pages explicitly show DEMO / CHÍNH THỨC and their version family. A single mixed releases repository would let GitHub's latest link point at the wrong audience; manual changing tag links would not provide stable URLs.
- Local official publication root remains `D:\TraoDoi-PhatHanh`; demo uses `D:\TraoDoi-PhatHanh\demo`. The publisher rejects promotion across version families into an occupied release root. This distribution guard is independent of installation upgrade behavior.
- Demo embeds version `0.0.3` and a DEMO label in the app title, prominent version, support details and installer display text. The product name, shortcut, runtime directory, home, protocol and agent bindings stay compatible. Do not rename internal launchers or create a second competing live bridge.
- Existing numeric installer rules allow demo `0.0.3` to upgrade to official `1.0.3` and reject official-to-demo downgrade. Demonstrate this with the exact two Setup files in isolated profiles and preserved synthetic history/configuration. Only one installed channel per Windows account; this task does not install demo over the owner's official app.
- Public releases do not provide access control. Channel names describe the audience; no activation mechanism is introduced.

## Verification and rollback

Regression-test cross-channel publication rejection and same-channel demo promotion. Run existing UI/version/build/install tests and the full demo suite. Build with pinned existing tools; verify PE versions, manifest, private artifact checks and exact Setup lifecycle. Check the owner's installed runtime and existing official Setup are unchanged. Push both private branches, publish only the demo assets, and download each channel's public files without authentication to verify distinct versions and hashes.

Keep official runtime and release assets unchanged. A bad demo release can be withdrawn from its own release page without altering official downloads. Retain the candidate, immutable release record, source commit and acceptance evidence. User directly authorized execution and requested no further approval questions; proceed with this bounded design.
