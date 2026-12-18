#!/usr/bin/env python3
"""studio_replay.py - turn a Tableau Studio (TableauAgent) session into a scrollable HTML replay.

Sources combined:
  1. Session transcript  ~/.claude/projects/<...TableauAgent-versions-X...>/<session>.jsonl
     (timestamped prompts, replies, MCP tool calls = the authoritative "what happened")
  2. Screen recording (optional) -> frames cut at the moment each change landed
  3. Whisper transcript (optional) -> spoken narration shown on the same timeline
  4. Live snapshots folder (optional) -> PNGs from snapshot_daemon.py, used instead of video frames

Usage:
  studio_replay.py --list
  studio_replay.py --session <id|path|auto> --out demo_pkg [--video rec.mp4 --video-start 2026-11-04T15:18:00Z]
                   [--whisper rec.json] [--snapshots snaps/] [--title "..."]
"""
import argparse, bisect, html, json, re, shutil, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

import studio_logs
LOG_DIR = None  # set from --log-dir
# Tools whose success means the workbook visibly changed -> take a snapshot after them.
MUTATING = re.compile(r"__(apply-|add-field|remove-field|add-worksheet|add-dashboard|add-storyboard|"
                      r"bind-template|build-worksheets|compose-story|delete-sheet|format-|refine-|"
                      r"set-member-colors|sort-worksheet|undo|redo|author-|show-me|write-cached)")
SETTLE_SECONDS = 2.0   # let Tableau finish rendering before grabbing the frame


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def find_sessions():
    return studio_logs.find_sessions(LOG_DIR)[0]


def resolve_session(arg):
    p = Path(arg)
    if p.exists():
        return p
    for f in find_sessions():
        if f.stem.startswith(arg):
            return f
    sys.exit(f"session not found: {arg}")


def strip_context(text):
    """Pull the <live-tableau-context> header out of the prompt; return (ctx dict, clean prompt)."""
    ctx = {}
    m = re.search(r"<live-tableau-context>(.*?)</live-tableau-context>", text, re.S)
    if m:
        for line in m.group(1).strip().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                ctx[k.strip()] = v.strip()
        text = text.replace(m.group(0), "")
    text = re.sub(r"^\s*\[Skills\][^\n]*\n*", "", text)          # Studio's injected skill hint, not the user's words
    return ctx, text.strip()


COMMENT_RE = re.compile(r"^\s*/?(?:note|comment)\s*[:\-]\s*(.+)$", re.I | re.S)   # "note: ..." typed in Studio = a comment


def short_result(content, limit=4000):
    if isinstance(content, list):
        content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    content = str(content or "")
    return content if len(content) <= limit else content[:limit] + f"... [{len(content)} chars]"


# Local paths -> file name only ("/Users/me/My Drive/x/Shot 1.png" -> "Shot 1.png"): the directory part (user name,
# cloud-drive account, customer folders) is removed, whatever follows the last "/" is kept. Folder names may contain
# spaces; a bare "/Users/me" without a trailing file keeps only its last part.
_PATH_DIR = re.compile(r"(?:file://)?(?:~|/(?:Users|private|var|tmp|Volumes|home|opt|Applications|Library|System|usr))"
                       r"(?:/(?:[^/\s\"'<>\[\]()`|;,]|(?<=[^/\s]) (?=[^/\s]))+)*/")
KEEP_PATHS = False   # --keep-paths
try:                 # the login name also shows up outside paths (ls -l owners, env dumps, e-mail addresses)
    import getpass
    _LOGIN = re.compile(rf"\b{re.escape(getpass.getuser())}\b") if len(getpass.getuser()) >= 3 else None
except Exception:
    _LOGIN = None


def strip_paths(v):
    """Recursively strip local directory prefixes from every string in a parsed log record."""
    if KEEP_PATHS:
        return v
    if isinstance(v, str):
        v = _PATH_DIR.sub("", v) if "/" in v else v
        return _LOGIN.sub("user", v) if _LOGIN else v
    if isinstance(v, list):
        return [strip_paths(x) for x in v]
    if isinstance(v, dict):
        return {k: strip_paths(x) for k, x in v.items()}
    return v


def parse_session(path):
    """-> list of turns: {t0, t1, ctx, prompt, events:[{kind,ts,...}], snap_ts:[...]}"""
    turns, cur, calls = [], None, {}
    for line in path.open():
        try:
            r = strip_paths(json.loads(line))
        except json.JSONDecodeError:
            continue
        typ, t = r.get("type"), ts(r.get("timestamp"))
        msg = r.get("message") or {}
        content = msg.get("content")
        if typ == "user" and isinstance(content, str) and "<live-tableau-context>" in content or \
           typ == "user" and isinstance(content, str) and not content.startswith("<"):
            ctx, prompt = strip_context(content)
            cm = COMMENT_RE.match(prompt)
            cur = {"t0": t, "t1": t, "ctx": ctx, "prompt": prompt, "events": [], "snap_ts": [],
                   "comment": cm.group(1).strip() if cm else None}
            turns.append(cur)
        elif cur is None or t is None:
            continue
        elif typ == "assistant" and r.get("isApiErrorMessage"):
            cur["apierr"] = "".join(b.get("text", "") for b in content if isinstance(b, dict))[:200] if isinstance(content, list) else "API error"
            continue        # GA logs store 401/429 gateway errors as assistant text; not an answer
        elif typ == "assistant" and isinstance(content, list):
            for b in content:
                if b.get("type") == "text" and b.get("text", "").strip():
                    cur["events"].append({"kind": "say", "ts": t, "text": b["text"]})
                elif b.get("type") == "tool_use":
                    ev = {"kind": "tool", "ts": t, "name": b["name"], "input": b.get("input", {}), "result": None}
                    calls[b["id"]] = ev
                    cur["events"].append(ev)
        elif typ == "user" and isinstance(content, list):
            for b in content:
                if b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                    ev = calls[b["tool_use_id"]]
                    ev["result"] = short_result(b.get("content"), 40000 if ev["name"] == "Read" else 4000)
                    ev["error"] = bool(b.get("is_error"))
                    ev["done"] = t
                    if MUTATING.search(ev["name"]) and not ev["error"]:
                        cur["snap_ts"].append(t)
        if t and cur:
            cur["t1"] = max(cur["t1"], t)
    return turns


def load_whisper(path):
    d = json.loads(Path(path).read_text())
    return [{"start": s["start"], "end": s["end"], "text": s["text"].strip()} for s in d.get("segments", [])]


def grab_frame(video, sec, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{max(sec, 0):.2f}", "-i", str(video),
                    "-frames:v", "1", "-vf", "scale='min(1600,iw)':-2", "-q:v", "3", str(dest)], check=True)


def nearest_snapshot(snaps, when):
    """snaps: sorted list of (datetime, Path); return the first one at/after `when`, else the last."""
    if not snaps:
        return None
    i = bisect.bisect_left([s[0] for s in snaps], when)
    return snaps[min(i, len(snaps) - 1)][1]


DATA_TOOLS = re.compile(r"__(get-summary-data|get-worksheet-underlying-data|query-datasource|get-view-data|"
                        r"get-datasource-metadata|list-available-fields|search-workbook-fields|resolve-field|"
                        r"get-datasource-info|list-workbook-datasources|get-custom-view-data)")


def load_manifest(folder):
    """snapshot_watchdog output -> list of {ts, mcp, screen, sheet, trigger} sorted by time."""
    out = []
    mf = Path(folder) / "manifest.jsonl"
    if mf.exists():
        for line in mf.open():
            r = json.loads(line)
            out.append({"ts": ts(r["ts"]), "mcp": r.get("mcp_img"), "screen": r.get("screen_img"),
                        "sheet": r.get("sheet"), "trigger": r.get("trigger"), "detail": r.get("detail", ""),
                        "extras": r.get("extras") or [], "dir": Path(folder)})
    return sorted(out, key=lambda r: r["ts"])


def dedupe_frames(manifest, tol=0.35):
    """Drop mid-task 'progress' frames that look the same as the last kept one: window left of the chat pane unchanged
    (mean grey diff on a small thumbnail below `tol`) and same sheet export. Other triggers are always kept. Needs Pillow."""
    try:
        from PIL import Image, ImageChops, ImageStat
    except ImportError:
        print("note: Pillow not installed - keeping every frame (pip install pillow to collapse duplicates)")
        return manifest
    kept, last = [], None
    for m in manifest:
        thumb = None
        if m["screen"] and (m["dir"] / m["screen"]).exists():
            try:
                im = Image.open(m["dir"] / m["screen"]).convert("L")
                thumb = im.crop((0, 0, int(im.width * 0.72), im.height)).resize((160, 100))   # mask the Studio chat pane
            except Exception:
                thumb = None
        same = (last is not None and thumb is not None and m["trigger"] == "progress" and not m["extras"]
                and last["mcp"] == m["mcp"] and last["sheet"] == m["sheet"]
                and ImageStat.Stat(ImageChops.difference(thumb, last["thumb"])).mean[0] < tol)
        if same:
            continue
        kept.append(m)
        last = {"thumb": thumb, "mcp": m["mcp"], "sheet": m["sheet"]} if thumb is not None else None
    if len(kept) < len(manifest):
        print(f"de-duplicated: {len(manifest)} -> {len(kept)} frames (--keep-all to keep every one)")
    return kept


def session_from_manifest(folder):
    """--session auto: the Studio session the watchdog saw most often (falls back to the newest session)."""
    mf = Path(folder) / "manifest.jsonl"
    ids = [json.loads(l).get("session") for l in mf.open()] if mf.exists() else []
    ids = [i for i in ids if i]
    if not ids:
        print("manifest names no session - using the newest Studio session")
        return find_sessions()[0]
    best = max(set(ids), key=ids.count)
    if len(set(ids)) > 1:
        print(f"note: snapshots span {len(set(ids))} sessions {sorted(set(i[:8] for i in ids))}; using {best[:8]}")
    return resolve_session(best)


def build(args):
    if args.session == "auto":
        if not args.snapshots:
            sys.exit("--session auto needs --snapshots")
        session = session_from_manifest(args.snapshots)
    else:
        session = resolve_session(args.session.split(",")[0])
    turns = parse_session(session)
    for extra in (args.session.split(",")[1:] if args.session != "auto" else []):   # --session a,b: one chat continued in another
        turns += parse_session(resolve_session(extra))
    turns.sort(key=lambda t: t["t0"])
    out = Path(args.out)
    (out / "assets").mkdir(parents=True, exist_ok=True)
    video_start = ts(args.video_start) if args.video_start else None
    video = Path(args.video) if args.video else None
    whisper = load_whisper(args.whisper) if args.whisper else []
    manifest = sorted([m for d in args.snapshots.split(",") for m in load_manifest(d)], key=lambda m: m["ts"]) if args.snapshots else []
    if manifest and not args.keep_all:
        manifest = dedupe_frames(manifest)
    if video and not video_start:
        sys.exit("--video needs --video-start (UTC ISO time at which the recording began)")

    n = 0
    for ti, turn in enumerate(turns):
        turn["shots"] = []
        if manifest:  # watchdog snapshots: everything captured between this prompt and the next one
            end = turns[ti + 1]["t0"] if ti + 1 < len(turns) else datetime.max.replace(tzinfo=timezone.utc)
            start = datetime.min.replace(tzinfo=timezone.utc) if ti == 0 else turn["t0"]  # first turn also gets the "before" baseline
            for m in manifest:
                if start <= m["ts"] < end:
                    shot = {"ts": m["ts"], "trigger": m["trigger"], "sheet": m["sheet"], "mcp": None, "screen": None,
                            "detail": m["detail"], "extras": [],
                            "video_sec": (m["ts"].timestamp() - video_start.timestamp()) if video_start else None}
                    for key in ("mcp", "screen"):
                        if m[key] and (m["dir"] / m[key]).exists():
                            shutil.copy(m["dir"] / m[key], out / "assets" / m[key])
                            shot[key] = m[key]
                    for x in m["extras"]:
                        if (m["dir"] / x["img"]).exists():
                            shutil.copy(m["dir"] / x["img"], out / "assets" / x["img"])
                            shot["extras"].append(x)
                    turn["shots"].append(shot)
                    n += 1
        elif video:  # fallback: cut frames from the recording after each workbook-changing tool call
            pruned = []
            for m in sorted(set(turn["snap_ts"])) or [turn["t1"]]:
                if not pruned or (m - pruned[-1]).total_seconds() > 3:
                    pruned.append(m)
            for m in pruned:
                n += 1
                name = f"shot_{n:03d}.jpg"
                grab_frame(video, m.timestamp() + SETTLE_SECONDS - video_start.timestamp(), out / "assets" / name)
                turn["shots"].append({"ts": m, "trigger": "change", "sheet": None, "mcp": None, "screen": name,
                                      "video_sec": m.timestamp() - video_start.timestamp()})
    if video:
        shutil.copy(video, out / "assets" / video.name)
    page = render(turns, args.title or session.stem, video.name if video else None, whisper, video_start)
    (out / "index.html").write_text(page)
    print(f"{len(turns)} turns, {n} snapshots -> {out/'index.html'}")
    left = sorted(set(re.findall(r"(?:/Users/|/private/|/Volumes/|~/)[^\s\"'<>]{0,60}", page)))
    if _LOGIN and _LOGIN.search(page):
        left.append("<login name>")
    if left and not KEEP_PATHS:
        print(f"check: {len(left)} local path(s) or login name still in the page, e.g. {left[:3]}")
    try:
        import studio_present
        studio_present.build(out)
    except Exception as e:                       # the replay page is the main product; never fail the build here
        print(f"presentation not built: {e}")
    if args.zip:
        import studio_present
        studio_present.zip_package(out)          # prints the size; warns above 20 MB (studio_prune.py --compress)


# ----------------------------------------------------------------------------------------- HTML
CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2430;--mut:#6b7585;--acc:#0b6fd6;--line:#e3e7ee}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{padding:14px 24px;background:#10233d;color:#fff;display:flex;gap:16px;align-items:baseline}
header h1{font-size:17px;margin:0}header span{opacity:.7;font-size:12px}
#mode{margin-left:auto;display:flex;border:1px solid #ffffff55;border-radius:8px;overflow:hidden;align-self:center}
#mode button{background:none;border:0;color:#fff;opacity:.7;padding:4px 12px;font:12px -apple-system,sans-serif;cursor:pointer}#mode button.on{background:#ffffff30;opacity:1;font-weight:600}
.shot.progress{border-left:4px solid #c9d3e3}.shot.sheet-change{border-left:4px solid #2e9e5b}.shot.user-change{border-left:4px solid #f0a800}
.turn,details.tool,details.group,.msg,.shot,.voice{position:relative}
.sel{display:none;position:absolute;top:5px;right:7px;z-index:3;width:17px;height:17px;cursor:pointer;accent-color:#d93025}
.turn>.sel{right:auto;left:-4px;top:-8px;width:19px;height:19px}.shot>.sel{background:#fff}
body.edit .sel{display:block}body.edit .picked{outline:2px solid #d93025;outline-offset:1px;background-image:linear-gradient(#d9302512,#d9302512)}
body.edit header h1{outline:2px dashed #ffffff88;outline-offset:3px;padding:0 4px;border-radius:3px;cursor:text}body.edit .shot:hover{border-color:transparent}.del{display:none!important}
#present{color:#fff;text-decoration:none;border:1px solid #ffffff55;border-radius:8px;padding:4px 12px;font:12px -apple-system,sans-serif;opacity:.8;margin-right:6px}#present:hover{opacity:1}
body.edit #present{display:none}
#edit{background:none;border:1px solid #ffffff55;color:#fff;border-radius:8px;padding:4px 12px;font:12px -apple-system,sans-serif;cursor:pointer;opacity:.8}
body.edit #edit{background:#d93025;border-color:#d93025;opacity:1}
#bar{display:none;position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:9;background:#10233d;color:#fff;border-radius:12px;
 padding:8px 12px;gap:8px;align-items:center;box-shadow:0 6px 24px #0006;font-size:13px}body.edit #bar{display:flex}
#bar button{background:#ffffff22;border:0;color:#fff;border-radius:8px;padding:5px 12px;font:12px -apple-system,sans-serif;cursor:pointer}
#bar button:disabled{opacity:.35;cursor:default}#bar #del:not(:disabled){background:#d93025}#bar #save{background:#0b6fd6}
body.m-mcp .shot img.screen,body.m-screen .shot img.mcp{display:none}
#extras{display:flex;gap:8px;flex-wrap:wrap;justify-content:center}#extras figure{margin:0;max-width:30%;text-align:center}
#extras img{max-width:100%;border-radius:6px;box-shadow:0 1px 8px #0003;background:#fff}#extras figcaption{font-size:11px;color:var(--mut)}
main{display:grid;grid-template-columns:minmax(380px,40%) 1fr;height:calc(100vh - 50px)}
#chat{overflow-y:auto;padding:18px 20px;scroll-behavior:smooth}
#stage{padding:14px;display:flex;flex-direction:column;gap:8px;border-left:1px solid var(--line);background:#e9edf3;overflow:auto}
#imgs{display:flex;gap:10px;flex:1;min-height:0;align-items:flex-start;flex-wrap:wrap;justify-content:center}
#imgs figure{margin:0;flex:1 1 320px;text-align:center}#imgs figcaption{font-size:11px;color:var(--mut);margin-top:3px}
#imgs img{max-width:100%;max-height:calc(100vh - 170px);object-fit:contain;border-radius:8px;box-shadow:0 2px 14px #0003;background:#fff}
#stage video{max-width:100%;max-height:30vh;align-self:center}
#cap{color:var(--mut);font-size:12px;text-align:center}
.turn{margin-bottom:26px}.msg{padding:9px 13px;border-radius:12px;margin:6px 0;max-width:94%;white-space:pre-wrap;word-wrap:break-word}
.user{background:var(--acc);color:#fff;margin-left:auto;border-bottom-right-radius:3px}
.md{white-space:normal}.md p{margin:0 0 8px}.md p:last-child,.md ul:last-child,.md ol:last-child{margin-bottom:0}.md ul,.md ol{margin:0 0 8px;padding-left:22px}.md li{margin:3px 0}.md code{font:12px ui-monospace,Menlo,monospace;background:#eef2f8;padding:1px 4px;border-radius:4px}
.chatter{margin:4px 0 4px 26px;padding:2px 0 2px 12px;border-left:3px solid #c9d3e3;border-radius:0;max-width:86%;font-size:12.5px;color:var(--mut);background:none}
.chatter p{margin:0 0 4px}
.final{border-left:4px solid var(--acc)}.lbl{font:600 10px/1.2 -apple-system,Segoe UI,sans-serif;text-transform:uppercase;letter-spacing:.06em;color:var(--acc);margin-bottom:5px}
.say{background:var(--card);border:1px solid var(--line);border-bottom-left-radius:3px}
.meta,.ctx{font-size:11px;color:var(--mut);margin:0 4px 4px}
details.group{margin:6px 0;border:1px solid var(--line);border-radius:10px;background:#fff}
details.group>summary{cursor:pointer;padding:6px 12px;font-size:12px;color:var(--mut);font-weight:600}
details.group[open]>summary{border-bottom:1px solid var(--line)}
.tool{font:12px ui-monospace,Menlo,monospace;background:#eef2f8;border:1px solid var(--line);border-radius:8px;margin:5px 8px;padding:0}
.tool summary{cursor:pointer;padding:4px 10px}.tool.mut summary{background:#e4f4e8}.tool.err summary{background:#fde8e8}
.tool summary b{font-weight:600;color:#33415c}.tool pre{margin:0;padding:8px 10px;overflow:auto;max-height:340px;border-top:1px solid var(--line);white-space:pre-wrap}
.shot{margin:8px 0;border:2px solid transparent;border-radius:8px;cursor:pointer;background:#fff;overflow:hidden;max-width:94%;box-shadow:0 1px 4px #0002}
.shot .pair{display:flex;gap:2px}.shot img{width:100%;min-width:0;display:block;flex:1}
.shot .cap{font-size:11px;color:var(--mut);padding:3px 8px}.shot.on,.shot:hover{border-color:var(--acc)}
.voice{border-left:3px solid #f0a800;padding:3px 10px;color:#5a4300;background:#fff8e1;font-style:italic;margin:4px 0;font-size:13px}

/* ---- flow: you -> behind the scenes -> answer ---- */
.turn{margin-bottom:34px;padding-top:14px;border-top:2px solid #cfd6e2}.turn:first-child{border-top:0;padding-top:0}
.thead{display:flex;align-items:center;gap:8px;margin:0 2px 6px}.thead .ctx{margin:0}
.num{background:#10233d;color:#fff;border-radius:50%;width:22px;height:22px;display:inline-flex;align-items:center;justify-content:center;font:600 11px -apple-system,sans-serif}
.user{max-width:100%;margin:4px 0 10px;background:#10233d;border-radius:10px;font-size:15px;font-weight:500}
.user .lbl{color:#9ec5f5}
.say.final{max-width:100%;margin:12px 0;background:#fff;border:1px solid #b9d3f2;border-left:5px solid var(--acc);border-radius:10px;font-size:14.5px;box-shadow:0 1px 6px #0b6fd622}
.final .lbl{color:var(--acc)}.apierr{margin:12px 0;padding:8px 12px;background:#fff4f2;border:1px solid #f0c4bc;border-radius:8px;color:#a33;font-size:13px}
.work{margin:4px 0 4px 12px;padding:4px 0 4px 14px;border-left:2px dashed #b7c0cf}
.wlbl{font:600 10px/1.2 -apple-system,Segoe UI,sans-serif;text-transform:uppercase;letter-spacing:.08em;color:#8a94a6;margin:2px 0 6px}
.work details.group{background:#f0f2f6;border:1px dashed #c4ccd9;box-shadow:none;max-width:92%}
.work details.group>summary{font-weight:500;font-size:11.5px}
.work .chatter{margin:4px 0;border-left:3px solid #c9d3e3;font-style:italic}
.shot{max-width:100%}
.film{margin:8px 0;padding:6px 8px 8px;background:#fff;border:1px solid var(--line);border-radius:10px}
.flbl{font:600 10px/1.2 -apple-system,Segoe UI,sans-serif;text-transform:uppercase;letter-spacing:.06em;color:#8a94a6;margin-bottom:6px}
.strip{display:flex;flex-wrap:wrap;gap:3px;max-height:230px;overflow-y:auto;padding:2px}
.film .shot{margin:0;width:46px;height:30px;max-width:none;border-width:2px;border-radius:4px;box-shadow:none;background:#e9edf3;flex:none;border-left-width:2px}
.film .shot .pair{height:100%}.film .shot img{width:100%;height:100%;object-fit:cover;object-position:top left}
.film .shot img{display:none}.film img.only{display:block}
body:not(.m-screen) .film img.mcp,body.m-screen .film img.screen{display:block}
.film .shot.progress{border-color:#dfe5ee}.film .shot.sheet-change{border-color:#2e9e5b}.film .shot.user-change{border-color:#f0a800}
.film .shot.task-done{border-color:#0b6fd6}.film .shot.task-failed{border-color:#d93025}
.film .shot.on,.film .shot:hover{border-color:var(--acc);outline:2px solid #0b6fd655;z-index:1}
.film .shot>.sel{width:13px;height:13px;top:1px;right:1px}
#pop{display:none;position:fixed;z-index:20;pointer-events:none;background:#fff;border:2px solid var(--acc);border-radius:8px;box-shadow:0 8px 30px #0006;padding:4px;width:min(560px,50vw)}
#pop img{display:block;width:100%;border-radius:4px}#pop div{font-size:11px;color:var(--mut);padding:3px 4px 0}
.comment{background:#fff6c9;border:1px solid #f0d34a;border-left:6px solid #f0a800;border-radius:6px;padding:8px 12px;margin:12px 0 12px 20px;max-width:90%;box-shadow:2px 2px 0 #f0d34a55;position:relative}
.comment .lbl{color:#8a5a00}.comment .ctext{white-space:pre-wrap;color:#3d2f00;font-size:14px}
.cturn{border-top:0;padding-top:0;margin-bottom:18px}
.addc{display:block;margin:6px 0 0 auto;background:none;border:1px dashed #c4ccd9;color:var(--mut);border-radius:6px;font:11px -apple-system,sans-serif;padding:2px 9px;cursor:pointer;opacity:.0}
.turn:hover .addc{opacity:1}.addc:hover{border-color:#f0a800;color:#8a5a00;background:#fff6c9}
"""
JS = """
const shots=[...document.querySelectorAll('.shot')],box=document.getElementById('imgs'),cap=document.getElementById('cap'),vid=document.getElementById('vid'),ex=document.getElementById('extras');
let mode=localStorage.getItem('studioMode')||'both',cur=null;
function show(el){cur=el;shots.forEach(i=>i.classList.toggle('on',i===el));box.innerHTML='';ex.innerHTML='';
  const kinds=[['mcp','Sheet (MCP export)'],['screen','Studio window']].filter(([k])=>mode==='both'||mode===k);
  let any=false;kinds.forEach(([k,l])=>{if(el.dataset[k]){any=true;const f=document.createElement('figure');
    f.innerHTML='<img src="assets/'+el.dataset[k]+'"><figcaption>'+l+'</figcaption>';box.appendChild(f)}});
  if(!any){const k=el.dataset.mcp?'mcp':'screen',f=document.createElement('figure');   // chosen view missing: show the other one
    f.innerHTML='<img src="assets/'+el.dataset[k]+'"><figcaption>'+(k==='mcp'?'Sheet (MCP export)':'Studio window')+' (no '+(mode==='mcp'?'sheet export':'window shot')+' for this frame)</figcaption>';box.appendChild(f)}
  if(mode!=='screen')JSON.parse(el.dataset.extras||'[]').forEach(x=>{const f=document.createElement('figure');
    f.innerHTML='<img src="assets/'+x.i+'"><figcaption>New view: '+x.n+'</figcaption>';ex.appendChild(f)});
  cap.textContent=el.dataset.cap.replace(/&middot;/g,'\u00b7')}
function setMode(m){mode=m;localStorage.setItem('studioMode',m);document.body.classList.remove('m-both','m-mcp','m-screen');document.body.classList.add('m-'+m);
  document.querySelectorAll('#mode button').forEach(b=>b.classList.toggle('on',b.dataset.m===m));if(cur)show(cur)}
document.querySelectorAll('#mode button').forEach(b=>b.addEventListener('click',()=>setMode(b.dataset.m)));
document.addEventListener('keydown',e=>{if(e.key==='t'&&!e.metaKey&&!e.ctrlKey){setMode({both:'mcp',mcp:'screen',screen:'both'}[mode])}});
shots.forEach(i=>i.addEventListener('click',()=>{show(i);if(vid&&i.dataset.t)vid.currentTime=+i.dataset.t}));
const io=new IntersectionObserver(es=>{es.forEach(e=>{if(e.isIntersecting)show(e.target)})},{root:document.getElementById('chat'),rootMargin:'-35% 0px -55% 0px'});
shots.forEach(i=>io.observe(i));
// ---- edit mode: select parts of the log, delete (undo-able), save a cleaned copy of this page
const bar={cnt:document.getElementById('cnt'),del:document.getElementById('del'),undo:document.getElementById('undo')},hist=[];
const items=[...document.querySelectorAll('.turn,details.tool,details.group,.chatter,.say,.shot,.voice,.comment')];
function upd(){const n=document.querySelectorAll('.picked').length;bar.cnt.textContent=n+' selected';bar.del.disabled=!n;bar.undo.disabled=!hist.length}
items.forEach(el=>{const c=document.createElement('input');c.type='checkbox';c.className='sel';c.title='select';
  c.addEventListener('click',e=>e.stopPropagation());c.addEventListener('change',()=>{el.classList.toggle('picked',c.checked);upd()});el.prepend(c)});
function clearPicks(){document.querySelectorAll('.picked').forEach(e=>{e.classList.remove('picked');e.querySelector(':scope>.sel').checked=false})}
const h1=document.querySelector('header h1');   // Edit mode: the page title is editable too
function titleEdit(on){h1.contentEditable=on?'true':'false';if(!on)document.title=h1.textContent.trim()||document.title}
h1.addEventListener('input',()=>{document.title=h1.textContent.trim()||document.title});
h1.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();h1.blur()}});
document.getElementById('edit').addEventListener('click',()=>{document.body.classList.toggle('edit');const on=document.body.classList.contains('edit');titleEdit(on);if(!on)clearPicks();upd()});
document.getElementById('done').addEventListener('click',()=>{document.body.classList.remove('edit');titleEdit(false);clearPicks();upd()});
bar.del.addEventListener('click',()=>{const ps=[...document.querySelectorAll('.picked')];ps.forEach(e=>e.classList.add('del'));hist.push(ps);clearPicks();upd()});
bar.undo.addEventListener('click',()=>{(hist.pop()||[]).forEach(e=>e.classList.remove('del'));upd()});
document.getElementById('save').addEventListener('click',()=>{const d=document.documentElement.cloneNode(true);
  d.querySelectorAll('.del,.sel,#pop').forEach(e=>e.remove());d.querySelectorAll('.picked,.on').forEach(e=>e.classList.remove('picked','on'));
  if(!d.querySelector('base')){const b=document.createElement('base');b.id='savebase';b.href=location.href;d.querySelector('head').prepend(b)}   // keeps assets/ working when the file is opened from Downloads; studio_prune removes it
  d.querySelector('body').className='';const h=d.querySelector('header h1');if(h){h.removeAttribute('contenteditable');d.querySelector('title').textContent=h.textContent.trim()}const n=d.querySelectorAll('.turn').length,sp=d.querySelector('header span');
  if(sp)sp.textContent=n+' prompts \u00b7 replay of a Tableau Studio session';
  const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['<!doctype html>'+d.outerHTML],{type:'text/html'}));
  a.download='index.cleaned.html';a.click()});
// ---- comments: "+ comment" under each prompt; saved with "Save cleaned HTML" (Edit -> Save)
function mkComment(text){const d=document.createElement('div');d.className='comment';
  const l=document.createElement('div');l.className='lbl';l.textContent='\U0001F4AC Comment \u00b7 '+new Date().toISOString().slice(0,16).replace('T',' ');
  const t=document.createElement('div');t.className='ctext';t.textContent=text;d.append(l,t);return d}
document.querySelectorAll('.addc').forEach(b=>b.addEventListener('click',()=>{const t=prompt('Comment:');
  if(t&&t.trim()){b.before(mkComment(t.trim()));alert('Added. To keep it: Edit -> Save cleaned HTML (see README, "Comments").')}}));
// ---- hover over an icon in the strip: large preview next to the pointer
const pop=document.createElement('div');pop.id='pop';document.body.appendChild(pop);
function popFor(el,ev){const k=mode==='screen'?(el.dataset.screen?'screen':'mcp'):(el.dataset.mcp?'mcp':'screen');
  pop.innerHTML='<img src="assets/'+el.dataset[k]+'"><div>'+el.dataset.cap.replace(/&middot;/g,'\u00b7')+'</div>';pop.style.display='block';
  const place=()=>{const r=el.getBoundingClientRect(),w=pop.offsetWidth,h=pop.offsetHeight;
    let x=r.right+12;if(x+w>innerWidth-8)x=Math.max(8,r.left-w-12);
    pop.style.left=x+'px';pop.style.top=Math.max(8,Math.min(innerHeight-h-8,r.top+r.height/2-h/2))+'px'};
  place();pop.querySelector('img').onload=place}
document.querySelectorAll('.film .shot').forEach(t=>{t.addEventListener('mouseenter',e=>popFor(t,e));t.addEventListener('mouseleave',()=>{pop.style.display='none'})});
document.getElementById('chat').addEventListener('scroll',()=>{pop.style.display='none'});
setMode(mode);if(shots[0])show(shots[0]);
document.querySelectorAll('.voice[data-t]').forEach(v=>v.addEventListener('click',()=>{if(vid)vid.currentTime=+v.dataset.t}));
"""


def tool_label(ev):
    """Human label like Studio's own 'Analyzed' list: 'Reading file', 'Searching fields', ..."""
    n, i = ev["name"], ev["input"]
    short = n.replace("mcp__tableau-desktop__", "").replace("mcp__", "")
    if n == "Read":
        return "Reading file", Path(i.get("file_path", "")).name
    if n in ("Write", "Edit"):
        return ("Writing file" if n == "Write" else "Editing file"), Path(i.get("file_path", "")).name
    if n == "Skill":
        return "Loading skill", i.get("skill", "")
    if n == "Bash":
        return "Running command", (i.get("command", "")[:60])
    if n == "ToolSearch":
        return "Looking up tools", i.get("query", "")[:60]
    return short.replace("-", " ").capitalize(), ""


def fmt_tool(ev):
    label, sub = tool_label(ev)
    if ev["name"] == "Read":  # show the file the way Studio does: the content itself
        body = f"{ev['input'].get('file_path', '')}\n\n{ev.get('result') or ''}"
    else:
        arg = json.dumps(ev["input"], ensure_ascii=False)
        body = f"INPUT\n{arg[:2000]}" + (f"\n\nRESULT\n{ev['result']}" if ev.get("result") else "")
    cls = "tool" + (" mut" if MUTATING.search(ev["name"]) else "") + (" err" if ev.get("error") else "")
    return (f'<details class="{cls}"><summary>{html.escape(label)} <b>{html.escape(sub)}</b> '
            f'<small>{ev["ts"]:%H:%M:%S}</small></summary><pre>{html.escape(body)}</pre></details>')


def md(text):
    """Minimal, safe markdown for agent replies: paragraphs, **bold**, *italic*, `code`, bullets, numbered lists, headings."""
    def inline(t):
        t = html.escape(t)
        t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        return re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<i>\1</i>", t)
    out, items, kind = [], [], None

    def flush():
        nonlocal items, kind
        if items:
            out.append(f"<{kind}>" + "".join(f"<li>{i}</li>" for i in items) + f"</{kind}>")
        items, kind = [], None
    para = []
    def flush_para():
        nonlocal para
        if para:
            out.append("<p>" + "<br>".join(para) + "</p>")
        para = []
    for line in text.splitlines():
        b = re.match(r"\s*[-*\u2022]\s+(.*)", line)
        n = re.match(r"\s*\d+[.)]\s+(.*)", line)
        h = re.match(r"#{1,6}\s+(.*)", line)
        if b or n:
            flush_para()
            k = "ul" if b else "ol"
            if kind and kind != k:
                flush()
            kind = k
            items.append(inline((b or n).group(1)))
        elif items and line.startswith("   ") and line.strip():  # continuation of a list item
            items[-1] += " " + inline(line.strip())
        elif not line.strip():
            flush(); flush_para()
        elif h:
            flush(); flush_para(); out.append(f"<p><b>{inline(h.group(1))}</b></p>")
        else:
            flush(); para.append(inline(line))
    flush(); flush_para()
    return "".join(out)


TRIGGER_LABEL = {"task-done": "task done", "progress": "while working", "sheet-change": "view change",
                 "user-change": "user action", "baseline": "before", "change": "workbook change"}


def esc_name(t):
    """Sheet names from logs/MCP may already be HTML-escaped (once or twice): decode fully, then escape once."""
    for _ in range(3):
        u = html.unescape(t)
        if u == t:
            break
        t = u
    return html.escape(t)


def shot_html(s, thumb=False):
    if not (s["mcp"] or s["screen"]):
        return ""
    t = f' data-t="{s["video_sec"]:.1f}"' if s["video_sec"] is not None else ""
    kinds = [k for k in ("mcp", "screen") if s[k]]
    imgs = "".join(f'<img class="{k}{" only" if len(kinds) == 1 else ""}" loading="lazy" src="assets/{s[k]}">' for k in kinds)
    trig = TRIGGER_LABEL.get(s["trigger"], s["trigger"] or "")
    cap = f'{s["ts"]:%H:%M:%S} UTC &middot; {html.escape(trig)}' + (f' &middot; {html.escape(s["detail"])}' if s.get("detail") else "") \
        + (f' &middot; {esc_name(s["sheet"])}' if s["sheet"] else "")
    extras = html.escape(json.dumps([{"n": x["name"], "i": x["img"]} for x in s.get("extras", [])]), quote=True)
    if thumb:   # compact icon for the timeline: no caption line, time/trigger on hover
        return (f'<div class="shot {html.escape(s["trigger"] or "")}" '
                f'data-mcp="{s["mcp"] or ""}" data-screen="{s["screen"] or ""}" data-extras="{extras}" '
                f'data-cap="{html.escape(cap, quote=True)}"{t}><div class="pair">{imgs}</div></div>')
    return (f'<div class="shot {html.escape(s["trigger"] or "")}" data-mcp="{s["mcp"] or ""}" data-screen="{s["screen"] or ""}" '
            f'data-extras="{extras}" data-cap="{html.escape(cap, quote=True)}"{t}>'
            f'<div class="pair">{imgs}</div><div class="cap">{cap}</div></div>')


FILM_MIN = 4   # this many screenshots (or more) under one prompt -> compact icon strip instead of full cards


def shots_block(turn):
    """Screenshots of one prompt: full cards when there are few, a strip of small icons when there are many."""
    ss = [x for x in turn.get("shots", []) if x["mcp"] or x["screen"]]
    if len(ss) < FILM_MIN:
        return "".join(shot_html(x) for x in ss)
    return (f'<div class="film"><div class="flbl">{len(ss)} screenshots &middot; hover for a large preview, click to view on the right</div>'
            f'<div class="strip">{"".join(shot_html(x, True) for x in ss)}</div></div>')


def comment_html(text, who="Comment", when=""):
    return (f'<div class="comment"><div class="lbl">&#128172; {html.escape(who)}{" &middot; " + html.escape(when) if when else ""}</div>'
            f'<div class="ctext">{html.escape(text)}</div></div>')


def render(turns, title, video_name, whisper, video_start):
    parts, n = [], 0
    for turn in turns:
        t0 = turn["t0"]
        shots = shots_block(turn)
        if turn.get("comment"):          # typed in Studio as "note: ..." -> a highlighted comment, the agent's "noted" reply is hidden
            parts.append('<section class="turn cturn">' + comment_html(turn["comment"], "Comment from the demo", f"{t0:%H:%M:%S} UTC")
                         + shots + "</section>")
            continue
        n += 1
        tools = [e for e in turn["events"] if e["kind"] == "tool"]
        data = [e for e in tools if DATA_TOOLS.search(e["name"]) and e.get("result")]
        says = [e for e in turn["events"] if e["kind"] == "say"]
        body = [f'<div class="thead"><span class="num">{n}</span><span class="ctx">{t0:%H:%M:%S} UTC &middot; sheet: '
                f'{esc_name(turn["ctx"].get("active-sheet-name", "?"))}</span></div>',
                f'<div class="msg user"><div class="lbl">You asked</div>{html.escape(turn["prompt"])}</div>']
        work = []
        if tools:
            nmut = sum(bool(MUTATING.search(e["name"])) for e in tools)
            work.append(f'<details class="group"><summary>Analyzed &middot; {len(tools)} steps, {nmut} changed the workbook</summary>'
                        + "".join(fmt_tool(e) for e in tools) + "</details>")
        if data:
            work.append(f'<details class="group"><summary>Data &amp; fields used &middot; {len(data)} lookups</summary>'
                        + "".join(fmt_tool(e) for e in data) + "</details>")
        for e in says[:-1]:  # earlier text = agent chatter between steps
            work.append(f'<div class="msg md chatter">{md(e["text"])}</div>')
        if work:
            body.append('<div class="work"><div class="wlbl">Behind the scenes</div>' + "".join(work) + "</div>")
        if says:                                  # the last text = the answer to the prompt
            body.append(f'<div class="msg md say final"><div class="lbl">Answer</div>{md(says[-1]["text"])}</div>')
        if turn.get("apierr") and not says:
            body.append(f'<div class="msg apierr">No answer was recorded: the agent hit an API error ({html.escape(turn["apierr"])}).</div>')
        body.append(shots)
        if video_start and whisper:
            lo, hi = (t0 - video_start).total_seconds(), (turn["t1"] - video_start).total_seconds()
            body += [f'<div class="voice" data-t="{w["start"]:.1f}">&#127908; {html.escape(w["text"])}</div>'
                     for w in whisper if lo <= w["start"] < hi]
        body.append('<button class="addc" title="add a comment to this prompt">+ comment</button>')
        parts.append('<section class="turn">' + "\n".join(body) + "</section>")
    vid = f'<video id="vid" controls src="assets/{video_name}"></video>' if video_name else ""
    return (f"<!doctype html><meta charset=utf-8><title>{html.escape(title)}</title><style>{CSS}</style>"
            f'<header><h1>{html.escape(title)}</h1><span>{n} prompts &middot; replay of a Tableau Studio session</span>'
            f'<div id="mode" role="group" aria-label="Screenshot view"><button data-m="both">Both</button>'
            f'<button data-m="mcp">Sheet</button><button data-m="screen">Studio window</button></div>'
            f'<a id="present" href="present.html" title="click-through presentation of this session">&#9654; Present</a>'
            f'<button id="edit" title="select parts of the log and delete them">Edit</button></header>'
            f'<main><div id="chat">{"".join(parts)}</div><div id="stage"><div id="imgs"></div>'
            f'<div id="extras"></div><div id="cap"></div>{vid}</div></main>'
            f'<div id="bar"><span id="cnt">0 selected</span><button id="del" disabled>Delete selected</button>'
            f'<button id="undo" disabled>Undo</button><button id="save">Save cleaned HTML</button><button id="done">Done</button></div>'
            f'<script>{JS}</script>')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="list recent Studio sessions")
    ap.add_argument("--session", help="session id/path, 'auto', or 'id1,id2' to join a chat with its continuation"),  ap.add_argument("--out", default="demo_pkg")
    ap.add_argument("--video"), ap.add_argument("--video-start"), ap.add_argument("--whisper")
    ap.add_argument("--snapshots"), ap.add_argument("--title")
    ap.add_argument("--keep-all", action="store_true", help="do not collapse near-identical mid-task frames")
    ap.add_argument("--zip", action="store_true", help="also write <out>.zip for sharing")
    ap.add_argument("--log-dir", help="folder with Studio session *.jsonl (default: auto-detect)")
    ap.add_argument("--keep-paths", action="store_true", help="keep full local file paths and the login name (default: file name only, login name -> user)")
    a = ap.parse_args()
    global LOG_DIR, KEEP_PATHS
    LOG_DIR = a.log_dir
    KEEP_PATHS = a.keep_paths
    if a.list:
        for f in find_sessions()[:15]:
            turns = parse_session(f)
            first = turns[0]["prompt"].splitlines()[0][:70] if turns else "-"
            print(f"{f.stem[:8]}  {datetime.fromtimestamp(f.stat().st_mtime):%m-%d %H:%M}  {len(turns):>2} prompts  {first}")
        return
    if not a.session:
        ap.error("--session or --list required")
    build(a)


if __name__ == "__main__":
    main()
