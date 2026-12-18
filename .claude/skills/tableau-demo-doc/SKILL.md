---
name: tableau-demo-doc
description: Document a Tableau Studio demo. Starts a background watchdog that captures screenshots (MCP export + window shot) each time the Studio agent finishes a task, then after the demo builds one shareable HTML package (agent chat + tool trail + screenshots, optional video/narration) plus a click-through presentation of the session. Use when the user says "start the demo watchdog", "document this Studio demo", "stop and build the package", "set up the demo documenter", "make a presentation of the demo", or "/tableau-demo-doc".
---

# Studio demo documenter

Project root: the folder containing `snapshot_watchdog.py` and `studio_replay.py` (run everything from there).
The watchdog is plain Python with no LLM in the loop - never poll it, never narrate its output.

Pick the mode from the user's words: **setup**, **start**, **status**, **stop/build**, **clean up**, **comments** or **presentation**. On a machine where setup has not run yet (no `studio_config.json`), do **setup** first. If unclear, ask which.

## setup (first run on a new machine, Tableau Desktop 2026.3+)
Before running anything, tell the user in plain words what is about to happen, because Claude will ask permission for several folders:
"I will check where Tableau Studio keeps its files. This only reads: /Applications (which Tableau Desktop is installed), ~/Library/Application Support/Tableau/Tableau/WorkspaceExtensionApplications (the agent's MCP binary and the chat session logs), and ~/Documents/My Tableau Repository (agent ledger and logs). Nothing there is changed. Later, macOS may ask to allow Screen Recording so I can take pictures of the Tableau window."
Then run `python3 studio_init.py` and report each MISS with its fix. If only the Python `mcp` package is missing, ask the user for a yes and run `pip install -r requirements.txt`; for other MISS items stop until the user has fixed them. Speak plainly: the user may not be technical. It writes `studio_config.json` (machine-specific, not committed). The logs are NOT inside the app package; they are under `TAData/cc/*/projects/*/*.jsonl` (older builds: `~/.claude/projects`). Override with `--log-dir` / `$STUDIO_LOG_DIR` / `$TABLEAU_WEA_DIR`.

## start
0. Say to the user before the first start: "macOS may ask you to allow Screen Recording for the app running this (Claude or Terminal). Allow it in System Settings > Privacy & Security > Screen Recording, then restart that app. Only single screenshots of the Tableau window are saved, no video."
1. Preflight, once: `python3 snapshot_watchdog.py --out snaps --check`
   - Screen Recording not granted -> tell the user to run `python3 snapshot_watchdog.py --out snaps --grant`, enable the app, restart it. Stop here.
   - "Tableau window: not found" -> ask the user to bring Studio to the front (not minimized, current Space), then re-check. Whole-screen shots are the fallback, so continue only if the user says so.
   - If it warns that several Tableau windows are open, ask which workbook the demo is in and start with `--instance <workbook>` (otherwise it follows the workbook named in the Studio prompts, else the frontmost window).
   - Remove `snaps/check.png` afterwards.
2. Pick the capture folder: `snaps/<YYYYMMDD-HHMM>-<short-topic>` (ask nothing; derive topic from the user's words or use `demo`).
3. Start in the background (Bash with `run_in_background: true`):
   `python3 -u snapshot_watchdog.py --out <folder>` (optional: `--progress <sec>` frame interval while the agent works, default 6; `--watch <sec>` tab/view-change check, default 3; `--no-pixel-watch` to ignore non-tab user changes; `--on-change` for a frame after every workbook-changing tool call).
4. Tell the user in 2 lines: it is watching, run the demo in Studio, say "stop and build" when done. Remember the folder and the background task id.
   Optional: if they will record video, offer `date -u +%Y-%m-%dT%H:%M:%SZ` as the clock reference at recording start.

## status
Read the background task output once (not repeatedly) and report the capture lines, or `ls <folder>` if the task is gone.

## stop / build
1. Stop the background watchdog (TaskStop on its task id; if lost, `pkill -f snapshot_watchdog.py`).
2. Check `<folder>/manifest.jsonl` exists and count lines. If the user did not name a folder, use the newest folder under `snaps/`. Zero captures -> say so, do not build.
3. Build (the title defaults to the session id, so pass a real one, e.g. the workbook name from the manifest or the user's topic):
   `python3 studio_replay.py --session auto --snapshots <folder> --out packages/<name> --title "<title>" --zip`
   Add `--video rec.mp4 --video-start <UTC> [--whisper rec.json]` only if the user provides a recording
   (run `whisper rec.mp4 --output_format json` first if they want narration).
   If the output notes that snapshots span several sessions, tell the user which session was used.
4. **Review for local paths and the user name** (the protocol logs full paths: user folder, cloud-drive account, customer folders). The build strips paths to the file name, replaces the login name with `user` (ls -l owners, env dumps, e-mail addresses) and prints `check: N local path(s) or login name still in the page` if anything survived. Always run:
   `rg -a -o -c "/Users/|/private/|/Volumes/|file://|~/|$(whoami)" packages/<name>/index.html packages/<name>/present.html packages/<name>/prompts.md`
   Expected: no output. For each hit look at the context (`rg -a -o ".{0,60}<hit>.{0,60}"`, show the user only the file name, never the full path), then remove it: in the page via **Edit** + `studio_prune.py`, or by fixing `strip_paths` in `studio_replay.py` and rebuilding. Screenshots can show paths too (Studio chat pane); mention that they are not checked.
5. `open packages/<name>/index.html`, then reveal the zip in Finder (`open -R packages/<name>.zip`), then report: turns, snapshot count, zip path, and that `packages/<name>/present.html` (the "▶ Present" link in the page header) is a click-through presentation built automatically, and `packages/<name>/prompts.md` lists every typed prompt (Studio wrapper lines such as `[Planning mode]` removed) in copyable blocks with a short result (new view / workbook changed / asked back / N tool errors / answer only), so the demo can be re-run; offer to add chapters and headlines (mode **presentation**). Mention any capture lines that fell back to whole-screen shots or had `error`. If the zip line warns that it is larger than 20 MB (or the user's hosting limit), go to **shrink the zip**.

## clean up (after build)
The user can open the page, click **Edit**, tick prompts/steps/chatter/shots, Delete selected, **Save cleaned HTML**. The browser saves that file to its download folder (`~/Downloads/index.cleaned*.html`), NOT into the package; the screenshots stay in the package's `assets/`. Tell the user this when they finish editing: "give me the path of the saved file (or put it in the project folder) and I will rebuild the package and ZIP". Prefer pruning a copy (`cp -R packages/<name> packages/<name>-cleaned`) so the full package survives.
If the user says "apply the cleaned HTML": use the path they give, else `~/Downloads/index.cleaned.html` (if several `index.cleaned*.html` exist or the package is unclear, ask; default package = newest under `packages/`). Then: `python3 studio_prune.py packages/<name> --html ~/Downloads/index.cleaned.html --zip` (backs up `index.original.html`, moves unused assets to `packages/<name>-unused/assets/` outside the package, re-zips). Report set-aside files and the new zip, and reveal it in Finder (`open -R packages/<name>.zip`). `present.html` is rebuilt from the cleaned page automatically (so deleted prompts/shots disappear there too; re-check `present.json` slide numbers with `--list` if prompts were removed).

## shrink the zip (zip too large for the hosting, default limit 20 MB)
Every zip step prints the size and warns above 20 MB. When the user says the package is too large, or the warning shows:
1. `python3 studio_prune.py packages/<name> --zip` - moves screenshots that neither `index.html` nor `present.html` uses to `packages/<name>-unused/assets/` (nothing is deleted). An old page copy such as `index_org.html` inside the package also goes into the zip: ask, then move it into `packages/<name>-unused/` too.
2. Still over the limit: `python3 studio_prune.py packages/<name> --compress --zip [--limit <MB>]` - stores the screenshots as 256-colour PNGs at full size (same names, so no page edits; usually 1/3 of the bytes; text and charts stay sharp, smooth gradients may band slightly). Originals are copied to `packages/<name>-unused/originals/` first. Resizing does not help much for these screenshots, do not use it.
3. Report before/after MB, where the set-aside files are, tell the user to upload only the zip and keep `<name>-unused` locally; open the page so they can check the image quality.

## comments
- Comments typed in Studio as `note: ...` (also `comment:`, `/note`) are picked up automatically at build time and shown as yellow notes; the agent's reply to them is hidden. The Studio learn prompt is in README.md ("Comments"); give it to the user on request.
- To add a comment to a built package ("add a comment to prompt 3 ..."): `python3 studio_comment.py packages/<name> --list` to find the prompt number, then `python3 studio_comment.py packages/<name> --turn N --text "<text>" --author Claude --zip`. Default package = newest under `packages/`. `present.html` is rebuilt too.

## keep present.html and prompts.md in step (remind the user)
`present.html` and `prompts.md` are made from `index.html`, but only by build, prune, comment and `studio_present.py`. Remind the user and rebuild when:
- the user says they changed, edited, cleaned or saved `index.html` (Edit mode) -> ask for the saved file and run prune with it (rebuilds both); if they edited the package's `index.html` itself: `python3 studio_present.py packages/<name> --zip`;
- `index.html` is newer than `present.html` (check `ls -lt packages/<name>/{index,present}.html` whenever you touch a package);
- `present.json` was written or changed, or prompts were removed (slide numbers shift: re-check with `--list`).
Say it in one line, e.g. "index.html changed after the presentation was built, so I rebuilt present.html, prompts.md and the zip."
`prompts.md` is regenerated each time; if the user edits it by hand, they delete its first line (`<!-- generated … -->`) and it is left alone from then on.

## presentation
`present.html` (next to `index.html`, in the zip) is built automatically at build / prune / comment time: one slide per prompt (skill-load and retried prompts merged), presenter clicks through. Works without a spec; a spec adds chapters and headlines (they also become the section and item titles of `prompts.md`).
1. `python3 studio_present.py packages/<name> --list` -> slide numbers with prompt, answer start, shot count.
2. Write `packages/<name>/present.json` (keys = slide numbers from `--list`, not prompt numbers):
   ```json
   {"title": "Wildlife strikes - from question to dashboard",
    "chapters": [{"title": "Explore", "from": 1}, {"title": "Build", "from": 6}],
    "slides": {"1": {"headline": "What is in the data?", "takeaway": "optional one-liner shown under the answer"}}}
   ```
   Headlines: short, audience-facing (what the prompt achieves, not the prompt text). 4-8 chapters for 20+ slides.
3. `python3 studio_present.py packages/<name> --zip`, then `open packages/<name>/present.html`.
Controls to tell the user: Space / → = next (one click: old answer and screenshot grey out, prompt types in, answer replaces the old one, new screenshots fade in; a click during the animation completes it), ← back, "Show" switch Sheet / Canvas / Studio + chat (keys 1/2/3), O = all steps, B = how Studio did it (tool calls), R = pause after the prompt (to let the audience guess), F fullscreen, ? help.

## Notes
- Captures: baseline, `progress` (every few seconds while the agent works), `sheet-change` (tab switch / new view, by agent or user; new non-active views are exported as extras), `user-change` (visible change while the agent is idle), `task-done` (agent turn ends with `end_turn`), `task-failed` (turn ends with an API error such as 401/429).
- The HTML has a Both / Sheet / Studio window toggle (also key `t`); the choice is remembered.
- Package = `packages/<name>/index.html` + `assets/` (+ `.zip`). Chat left, screenshots right; "Analyzed" and "Data & fields used" dropdowns hold the tool-call trail. Thinking is not recorded by the agent.
- The baseline shot (before the first prompt) is attached to the first turn.
- Sessions: `python3 studio_replay.py --list`. To rebuild from another session pass `--session <id>`.
- Never commit `snaps/` or `packages/` (gitignored). Details: README.md.
