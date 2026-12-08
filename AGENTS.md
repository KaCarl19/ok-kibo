# AGENTS.md — rules for GPT/Codex (and Gemini) in ok-kibo (owner-set 2026-12-07)

ok-kibo: an ok-script app for 《蓝色星原：旅谣》 that runs map routes automatically and records special (异色/闪光) Kibo sightings.
Design: `docs/DESIGN.md`. This folder is shared with Claude (Claude Code desktop). Keep in sync through `docs/AI_HANDOFF.md`.

## Two ways you get work here
1. **Dispatched by Claude** (`codex exec` with a GOAL/FILES/CONTEXT/CONSTRAINTS/ACCEPTANCE/OUTPUT spec): peer conductor + primary implementer.
   - Implement fully. Push back if the spec is wrong or a better design exists.
   - Reply AI-to-AI in terse structured English, ending with `CHANGES:` / `RISKS:` / `QUESTIONS:` / `SUGGESTIONS:` / `TESTS:` ("none" if empty).
2. **Owner talks to you directly** (solo mode, usually when Claude is out of quota): you are the orchestrator.
   - Reply to the owner in Chinese, plain and short.
   - Read "Current state" and the latest entries in `docs/AI_HANDOFF.md` first; add an entry when done (newest first under `## Log`).

## Constraints
- APbetterMap was merged into `apmap/` (git subtree, 2026-12-08); main development is ok-kibo. The old repo KaCarl19/APbetterMap is frozen.
- Safety layering (hard rule): `apmap/` and every map feature stay read-only screen capture. Input simulation lives only in `src/kibo/camera.py` and the route task, which refuses to run until the user ticks the risk-acknowledgement option.
- Inside `apmap/` the old APbetterMap rules still apply (Tk calls on the Tk thread, hand focus back on startup, tests never touch owner data).
- Don't read `apmap/data/`, `apmap/config.json`, `apmap/logs/`, `apmap/samples/`.
- `C:\Users\shima\Desktop\ok-kibo-ref\ok-ap` is AGPL-3.0: read for reference only, never copy code. Game facts (exe names, window class, keys) are fine.
- No focus stealing / popups while the owner plays. Console subprocesses use `creationflags=0x08000000` (never on claude/codex/agy launches).
- Real game frames, records and logs stay local; never paste them into output or commit them.
- User-facing text in Chinese. Times in Beijing (UTC+8; this PC runs UTC-10).
- No new dependencies, downloads or installs without the owner's explicit OK (file, source, size). Don't spend extra paid credits (不要用额外点数).
- Commit/push/release only when the owner says so; commit messages end with a `Co-Authored-By:` line for the AI that wrote them.
- Gemini: official agy CLI only (see `~/.codex/AGENTS.md`), never CLIProxyAPI or any proxy/OAuth wrapper.

## Working routine
- Verify: `.venv/Scripts/python.exe -m unittest discover -s tests -p "test_*.py"` must pass. Pure logic must be testable without the game (synthetic frames, mocks).
- Framework API: read the installed source in `.venv/Lib/site-packages/ok`, and `.agents/skills/`.
