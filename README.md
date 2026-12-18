# Tableau Studio Demo Documenter

Turn a Tableau Studio agent demo into **one shareable HTML page**: the full agent chat, every step it took, and screenshots
of what it looked like - no manual screenshots, no video editing.

**Example:** open [`examples/wildlife-strikes-demo/index.html`](examples/wildlife-strikes-demo/index.html) in a browser
(a real run: 9 prompts, 10 captures).

## Get started (no coding needed)
You need a Mac with **Tableau Desktop 2026.3 or later** and [Claude Code](https://claude.com/claude-code).

1. **Download this folder.** On GitHub click **Code > Download ZIP** and unzip it (or `git clone` it).
2. **Open the folder in Claude Code** (File > Open folder, or `cd` into it and run `claude`). If Claude asks whether to trust the folder or allow the `tableau-desktop` tool, say yes.
3. **Type:** `set up the demo documenter`. Claude explains which folders it will look at (read-only) and checks your machine. If it asks to install the small `mcp` Python package, say yes.
4. **Allow Screen Recording** if macOS asks (System Settings > Privacy & Security > Screen Recording), then restart the app and say `start the demo watchdog` again.
5. **Run your demo in Tableau Studio.** Claude is quiet while it works.
6. **Type:** `stop and build`. Your page opens in the browser (`packages/<name>/index.html`, plus a zip to share).

Check the page before you share it: it can contain workbook or customer data. Click **Edit** in the page to remove parts.

---

## What you get
- Chat on the left; scrolling swaps the screenshot on the right. Agent chatter between steps is muted, the final answer to each prompt is highlighted.
- Per prompt: an **Analyzed** dropdown (every tool call with input and result; workbook-changing ones in green) and a **Data & fields used** dropdown.
- Screenshots in two flavors: the **sheet** exported through the Tableau MCP (clean, full resolution) and the **Studio window** (agent pane, chat, selections).
  A header toggle switches **Both / Sheet / Studio window** (key `t` cycles; remembered).
- **Clear flow**: numbered prompts, the agent's work tucked into a muted "Behind the scenes" lane, one highlighted Answer, plus yellow comments.
- **Comments**: type `note: ...` in Studio, click **+ comment** in the page, or add them from Claude; they show as yellow notes in the flow (see [Comments](#comments)).
- **De-duplicated frames**: at build time, mid-task frames whose window (chat pane masked) and sheet export look the same as the last kept one are dropped (needs Pillow; `--keep-all` keeps everything).
- **Icon strip**: when a prompt has 4+ screenshots (long agent runs) they appear as a compact strip of small icons (hover for a large preview with time and trigger, click to view on the right) instead of full-size cards.
- **Edit mode**: tick prompts, steps, chatter, screenshots; delete them (undo available); click the page title to rename it; save a cleaned page.
- Optional: your screen recording and Whisper narration, synced to the chat.
- **Presentation** (`present.html`, the **▶ Present** link in the header): one slide per prompt to click through in front of an audience (see [Presenting the session](#presenting-the-session)).
- **Prompt list** (`prompts.md`): all prompts to copy and paste, each with a short result (see [Prompt list](#prompt-list)).

## How it works
Studio's agent (`TableauAgent`) is Claude-based and writes a timestamped transcript of every session: prompts, replies,
every MCP tool call and result - but no images. With Tableau Desktop 2026.3 (GA) these logs are **not inside the app package**.
The agent is a downloaded extension under `~/Library/Application Support/Tableau/Tableau/WorkspaceExtensionApplications/`:
sessions live in `TAData/cc/<chat-id>/projects/*/<session-id>.jsonl`, the MCP server in `TableauAgent/versions/<ver>/bin/tableau-mcp-desktop`.
(Pre-GA builds wrote to `~/.claude/projects/...`; `studio_logs.py` still falls back to that.)
A small background **watchdog** takes the pictures; `studio_replay.py` joins both by timestamp. The watchdog is a plain script, no LLM,
so it costs nothing while it runs.

## Requirements
- macOS with Tableau Studio / Desktop (the build that bundles `TableauAgent` and `tableau-mcp-desktop`)
- Python 3.10+ and `pip install -r requirements.txt` (the `mcp` package)
- Screen Recording permission for the app you launch the watchdog from (Terminal, iTerm, VS Code, Claude...)
- For the skill: [Claude Code](https://claude.com/claude-code) opened in this folder
- Optional: OBS (video), `whisper` and `ffmpeg` (narration, frame cutting)

## First run on a new machine
```bash
python3 studio_init.py            # explains what it reads, checks paths, writes studio_config.json
python3 studio_init.py --explain  # only the explanation
```
It is **read-only** and tells you which folders it touches and why. If Claude asks for folder access, these are the ones:

| Folder | Why | Access |
|---|---|---|
| `/Applications` | find the installed Tableau Desktop and its version | read |
| `~/Library/Application Support/Tableau/Tableau/WorkspaceExtensionApplications` | the agent's MCP binary (`TableauAgent/versions/*/bin`) and the session logs (`TAData/cc`) | read |
| `~/Documents/My Tableau Repository` | `Tableau Agent/logs/ask-ledger.jsonl` and `Logs/`, for diagnostics | read |
| Screen Recording (System Settings) | save a picture of the Tableau window | granted to the app that runs Python |
| your `--out` folder | snapshots and the built page | write |

When you start the watchdog, macOS may ask you to allow **Screen Recording** (System Settings > Privacy & Security > Screen Recording) for the app that runs it: enable it, then restart that app. Only single screenshots of the Tableau window are saved, no video. The watchdog prints this notice at startup, and the skill should say it to the user before the first start.

Nothing in Tableau's folders is modified. Override locations with `--log-dir` / `$STUDIO_LOG_DIR` (sessions) or `$TABLEAU_WEA_DIR` (the WorkspaceExtensionApplications folder).

## Quick start (as a Claude skill)
In Claude Code, in this folder:

1. **"start the demo watchdog"** (or `/tableau-demo-doc`). It checks permissions and the Tableau window, then watches in the background.
2. Run your demo in Studio.
3. **"stop and build"** -> `packages/<name>/index.html` and a `.zip`, opened in your browser.
4. Optional **clean-up**: in the page click **Edit**, tick what to remove, **Delete selected**, **Save cleaned HTML**; then say
   **"apply the cleaned HTML"** (the skill looks for `~/Downloads/index.cleaned.html`) to update the package and zip.
5. Optional **presentation**: say **"make a presentation of the demo"**; Claude adds chapters and headlines and opens `present.html`.

The skill is [`.claude/skills/tableau-demo-doc/SKILL.md`](.claude/skills/tableau-demo-doc/SKILL.md).

## Quick start (command line)
```bash
python3 snapshot_watchdog.py --out snaps --check     # permissions + Tableau window + test shot
python3 snapshot_watchdog.py --out snaps/demo1       # run during the demo, Ctrl-C afterwards
python3 studio_replay.py --session auto --snapshots snaps/demo1 --out packages/demo1 --title "My demo" --zip
open packages/demo1/index.html
```
`python3 studio_replay.py --list` shows recent sessions. With video: add `--video rec.mp4 --video-start 2026-11-05T15:18:00Z`
(UTC time the recording began) and `--whisper rec.json` (from `whisper rec.mp4 --output_format json`).

## When screenshots are taken
| Trigger | When |
|---|---|
| `baseline` | once, at start |
| `task-done` | the agent ends a turn and Tableau is IDLE |
| `progress` | every `--progress` s (default 6) while the agent works, so in-between steps show up |
| `sheet-change` | tab switch or new / renamed / removed view, by agent or user (checked every `--watch` s, default 3); new views that are not active are exported too |
| `user-change` | the window changed while the agent is idle (e.g. the user clicked a filter); `--no-pixel-watch` turns it off |
| `change` | after each workbook-changing tool call (only with `--on-change`) |

Mid-task, the MCP export runs only if Tableau is idle at that moment; otherwise the last known sheet image is reused. Identical images are stored once.
The watchdog uses its own read-only MCP connection (`run-tableau-desktop-mcp.sh`), so it needs no extra setup.

## Cleaning up after the build
Open the page, click **Edit**, tick parts, **Delete selected**, **Save cleaned HTML**.

Note: the browser saves `index.cleaned.html` into its **download folder** (usually `~/Downloads`), not into the package. The screenshots stay in the package's `assets/` folder; the saved file still shows them because it points back at the package. To get a clean, shareable package again, tell Claude where the cleaned file is ("apply the cleaned HTML at ~/Downloads/index.cleaned (4).html"), or drop it into the project folder. Claude then rebuilds the package and ZIP. By hand:
```bash
cp -R packages/<name> packages/<name>-cleaned     # optional: keep the original package
python3 studio_prune.py packages/<name>-cleaned --html ~/Downloads/index.cleaned.html --zip
```
This replaces `index.html` (the old one is kept as `index.original.html`, never zipped), deletes screenshots nothing references any more and rewrites the zip.

## Comments
Add your own remarks to the page, highlighted as yellow notes in the flow. Three ways:

1. **During the demo, in Studio.** Teach the Studio agent a tiny "note" habit once per session by pasting this prompt:
   ```text
   Learn this rule for this conversation: whenever one of my messages starts with "note:", it is a comment for the
   demo documentation, not a task. Do not call any tools and do not analyze anything. Reply with exactly one word: "Noted."
   ```
   Then type `note: this is where it picks the right chart` at any moment. The message lands in the session log, the build
   shows it as a comment (the agent's "Noted." reply is hidden) and the screenshots around it stay attached.
   (`comment:` and `/note` work too.) If Studio lets you save the rule as a reusable skill, use the same text.
2. **In the page.** Hover a prompt and click **+ comment**, type, then **Edit -> Save cleaned HTML** and apply it as in
   *Cleaning up* (`studio_prune.py --html ...`).
3. **From Claude / the command line**, on an existing package:
   ```bash
   python3 studio_comment.py packages/<name> --list
   python3 studio_comment.py packages/<name> --turn 3 --text "Agent picked the wrong measure" --author Claude --zip
   ```
   In Claude Code just say "add a comment to prompt 3 of the <name> package: ...".

## Presenting the session
Every build (and every prune / comment) also writes `packages/<name>/present.html`: one slide per prompt (skill-load and
retried prompts are merged), with the prompt, the final answer and the screenshots of that step. Open it from the
**▶ Present** link in the page header. It is in the zip too.

One click (Space, →, or the big button) plays a step: the old answer and screenshot grey out, the new prompt is typed in,
the answer replaces the old one, then the new screenshots fade in. Clicking during the animation completes it.

| Key | Action |
|---|---|
| Space / → / PgDn | next step (← back, PgUp previous prompt, Home / End) |
| 1 / 2 / 3 (or the **Show** switch, `t` cycles) | Sheet / Canvas (cropped Studio canvas) / Studio + chat |
| O | all steps (overview) |
| B | how Studio did it: the tool calls of this step |
| R | pause after the prompt (let the audience guess before the answer) |
| F, ? | fullscreen, help |

Chapters and headlines come from an optional `packages/<name>/present.json` (keys are slide numbers from `--list`):
```json
{"title": "Wildlife strikes - from question to dashboard",
 "chapters": [{"from": 1, "title": "Explore"}, {"from": 6, "title": "Build"}],
 "slides": {"1": {"headline": "What is in the data?", "takeaway": "optional one-liner"}}}
```
```bash
python3 studio_present.py packages/<name> --list      # slide numbers, prompts, shot counts
python3 studio_present.py packages/<name> --zip       # rebuild present.html (uses present.json) and the zip
```
In Claude Code just say "make a presentation of the <name> package"; Claude writes the spec for you.

**Zip too large for your hosting?** Every zip step prints its size and warns above 20 MB. Then run
`python3 studio_prune.py packages/<name> --compress --zip`: unused screenshots move to `packages/<name>-unused/assets/`,
the others become 256-colour PNGs at full size (same names, about a third of the bytes; originals in
`packages/<name>-unused/originals/`). A 40 MB package came down to 9 MB this way. Keep `<name>-unused` locally; upload only the zip.

**Edited `index.html` by hand?** `present.html` does not follow by itself. Apply the saved page with `studio_prune.py`
(rebuilds everything), or run `python3 studio_present.py packages/<name> --zip`. Claude reminds you when it notices.

## Prompt list
Each presenter build also writes `packages/<name>/prompts.md`: every typed prompt in a copyable block (Studio's
`[Planning mode]` / `[Executing your plan]` / `[Skills]` lines removed), in order, under the chapter titles, each with a
short result: *new view …*, *workbook changed*, *asked back*, *N tool errors*, *answer only*, plus the first sentence
of the answer. Handy for re-running the demo. To keep your own edits, delete the file's first line (`<!-- generated … -->`);
it is then never overwritten.

## Files
| File | Purpose |
|---|---|
| `snapshot_watchdog.py` | background capture (window shot + MCP export) |
| `studio_replay.py` | builds the HTML package from session log + snapshots (+ video, narration) |
| `studio_prune.py` | applies a cleaned page to the package, sets unused screenshots aside, `--compress` shrinks the images |
| `studio_comment.py` | adds a highlighted comment to a built package |
| `studio_present.py`, `present_template.html` | builds the click-through presentation `present.html` and the prompt list `prompts.md` from a package (+ optional `present.json`) |
| `studio_init.py` | first-run check of paths and permissions, writes `studio_config.json` |
| `studio_logs.py` | finds the Studio session log (`--log-dir` / `$STUDIO_LOG_DIR`, Tableau app data `TAData/cc` (GA), running `TableauAgent` process, folder names, content sniffing; honors `$CLAUDE_CONFIG_DIR`) |
| `macperms.py` | Screen Recording check and window lookup (stdlib only) |
| `run-tableau-desktop-mcp.sh`, `.mcp.json` | launch / register the bundled `tableau-desktop` MCP server |
| `sample/`, `examples/` | fake-data test page and a real example run |

## Good to know
- **Privacy:** transcripts and screenshots can contain customer or workbook data. Review the page (use Edit to remove parts) before sharing it.
- **Local paths:** the Studio log records full file paths (your user folder, cloud-drive account, customer folders). The build keeps only the file name (`/Users/me/My Drive/ACME/shot.png` -> `shot.png`), replaces your login name with `user` (it also appears in `ls -l` output and e-mail addresses) and warns if anything survived; `--keep-paths` turns both off. Screenshots are not changed, so check them for paths shown in the Studio chat.
- **Thinking is not available:** the agent log stores only encrypted or empty thinking blocks; the tool-call trail is the visible reasoning.
- **Window not found:** if Studio is minimized or on another Space, shots fall back to the whole screen and the watchdog says so.
- **Several Tableau windows:** with more than one Tableau open, the watchdog binds the MCP export and the window shot to the instance whose workbook your Studio prompts come from (and follows you if you prompt in another window). Pin one with `--instance Book2` (workbook name, MCP session id or pid). `--check` warns when several are open.
- **Several sessions:** `--session auto` uses the session seen most often in the snapshots and tells you if there were others.
- **Permission:** if `--check` says Screen Recording is not granted, run `--grant`, enable the app in System Settings, **restart that app**, re-check.

## Status
Tested live: log discovery, task-done and sheet captures with both screenshot types, build, toggle, markdown rendering, Edit mode in a browser,
pruning. Newer and only lightly tested: mid-task `progress` frames, `user-change` detection and extra-view export on long demos;
log discovery beyond the first two strategies.
Ideas: crop helper, clock-sync helper, per-turn workbook XML diff, direct-save from the page.
