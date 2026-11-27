#!/usr/bin/env python3
"""studio_init.py - first-run check for the Tableau Studio demo-doc tooling on a new machine.

READ-ONLY. It looks at (and says why before it does):
  /Applications                                     which Tableau Desktop is installed
  ~/Library/Application Support/Tableau/...         the Studio agent (bin/, manifest) and its session logs (TAData/cc)
  ~/Documents/My Tableau Repository/                agent ledger + MCP logs
  Screen Recording permission                       needed only for real-window screenshots
It writes one file: studio_config.json next to this script (resolved paths). Nothing else is modified.

  python3 studio_init.py            # explain, check, write studio_config.json
  python3 studio_init.py --explain  # only print what will be touched and why
"""
import argparse, glob, importlib.util, json, os, shutil, subprocess, sys
from pathlib import Path

import studio_logs

HERE = Path(__file__).resolve().parent
HOME = Path.home()
REPO = HOME / "Documents/My Tableau Repository"

EXPLAIN = """\
What this check reads (all read-only), and why Claude may ask you to allow each folder:

  1. /Applications
       to find the installed Tableau Desktop (e.g. 'Tableau Desktop (Apple silicon) 2026.3') and its version.
  2. ~/Library/Application Support/Tableau/Tableau/WorkspaceExtensionApplications
       the Studio agent is a downloaded extension, NOT inside the app bundle. We look for
       TableauAgent/versions/<ver>/bin/tableau-mcp-desktop (the MCP server we talk to Tableau with)
       and TAData/cc/*/projects/*/*.jsonl (the chat session logs the watchdog and replay read).
  3. ~/Documents/My Tableau Repository
       Tableau Agent/logs/ask-ledger.jsonl and Logs/ (agent + MCP logs, used for diagnostics only).
  4. Screen Recording (System Settings > Privacy & Security)
       only to save a picture of the Tableau window. Granted to the app that runs Python (Claude, Terminal).

Writes: studio_config.json in this folder, and later the --out folder you choose for snapshots/replays.
"""


def ok(b):
    return "OK  " if b else "MISS"


def desktop_apps():
    return sorted(glob.glob("/Applications/Tableau Desktop*.app") + glob.glob("/Applications/Tableau*.app"))


def agent_versions():
    out = []
    for r in studio_logs.app_data_roots():
        out += [v for v in (r / "TableauAgent/versions").glob("*") if v.is_dir()]
    return sorted(out, key=lambda p: [int(x) if x.isdigit() else 0 for x in p.name.replace("-", ".").split(".")])


def have_mod(n):
    return importlib.util.find_spec(n) is not None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--explain", action="store_true")
    a = ap.parse_args()
    print(EXPLAIN)
    if a.explain:
        return
    cfg, problems = {}, []

    apps = desktop_apps()
    print(f"[{ok(apps)}] Tableau Desktop: {', '.join(Path(p).name for p in apps) or 'not found in /Applications'}")
    cfg["desktop_apps"] = apps

    vers = agent_versions()
    mcp = next((v / "bin/tableau-mcp-desktop" for v in reversed(vers) if (v / "bin/tableau-mcp-desktop").exists()), None)
    print(f"[{ok(vers)}] Studio agent versions: {', '.join(v.name for v in vers) or 'none (open Studio once so it downloads)'}")
    print(f"[{ok(mcp)}] MCP binary: {mcp or 'tableau-mcp-desktop not found'}")
    cfg["agent_version"] = vers[-1].name if vers else None
    cfg["mcp_binary"] = str(mcp) if mcp else None
    if not mcp:
        problems.append("agent/MCP binary missing - start Tableau Desktop 2026.3+ and open Studio once")

    sessions, how = studio_logs.find_sessions()
    print(f"[{ok(sessions)}] session logs: {len(sessions)} found via {how}")
    cfg["session_logs_via"] = how
    cfg["newest_session"] = str(sessions[0]) if sessions else None
    cfg["log_dir_override"] = None
    if not sessions:
        problems.append("no session logs yet - run one prompt in Studio, or set STUDIO_LOG_DIR / --log-dir")

    led = REPO / "Tableau Agent/logs/ask-ledger.jsonl"
    print(f"[{ok(led.exists())}] ask ledger: {led}")
    cfg["ask_ledger"] = str(led) if led.exists() else None
    print(f"[{ok((REPO / 'Logs').is_dir())}] MCP logs dir: {REPO / 'Logs'}")

    launcher = HERE / "run-tableau-desktop-mcp.sh"
    print(f"[{ok(launcher.exists())}] launcher: {launcher}")
    ext = HOME / "Library/Application Support/Tableau/Tableau/ExternalApi"
    inst = sorted(ext.glob("*.json")) if ext.is_dir() else []
    print(f"[{ok(inst)}] running Desktop instances (External Client API): {len(inst)}")

    print(f"[{ok(have_mod('mcp'))}] python 'mcp' package  (pip install mcp)")
    print(f"[{ok(shutil.which('ffmpeg'))}] ffmpeg (only for --video)")
    print(f"[{ok(have_mod('whisper') or have_mod('faster_whisper'))}] whisper (only for --whisper narration)")
    if not have_mod("mcp"):
        problems.append("pip install mcp")

    try:
        import macperms
        sr = macperms.screen_recording_ok() if hasattr(macperms, "screen_recording_ok") else None
        print(f"[{ok(sr) if sr is not None else 'INFO'}] Screen Recording: "
              f"{'granted' if sr else 'run: python3 snapshot_watchdog.py --out /tmp/x --check' if sr is None else 'NOT granted'}")
    except Exception as e:
        print(f"[INFO] Screen Recording not checked ({e})")

    (HERE / "studio_config.json").write_text(json.dumps(cfg, indent=2))
    print(f"\nWrote {HERE / 'studio_config.json'}")
    print("Problems:" if problems else "All required pieces found.")
    for p in problems:
        print("  -", p)


if __name__ == "__main__":
    main()
