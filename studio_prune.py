#!/usr/bin/env python3
"""studio_prune.py - apply a cleaned replay page to its package: set unused screenshots aside, shrink images, refresh the zip.

Workflow: open packages/<name>/index.html -> Edit -> tick parts -> Delete selected -> Save cleaned HTML
(downloads index.cleaned.html), then:

  studio_prune.py packages/<name> --html ~/Downloads/index.cleaned.html [--zip]

Without --html it only sets aside assets that the current index.html / present.html no longer reference.
Unused files are moved to packages/<name>-unused/assets/ (outside the package, so not in the zip), never deleted.

  studio_prune.py packages/<name> --compress --zip     # zip too large for the hosting? (limit: --limit, default 20 MB)

--compress stores every screenshot as a 256-colour PNG at full size (same file names, about 1/3 of the bytes; text and
charts stay sharp, smooth gradients may band slightly). The originals go to packages/<name>-unused/originals/ first.
Already compressed (palette) PNGs are skipped, so running it twice is harmless.
"""
import argparse, html, re, shutil
from pathlib import Path


def referenced(pkg):
    """File names the page or the presentation still point at (also inside escaped data-extras JSON)."""
    names = set()
    for f in ("index.html", "present.html"):
        p = pkg / f
        if p.exists():
            names |= set(re.findall(r"[\w.-]+\.(?:png|jpe?g|gif|webp|mp4|mov|m4a|json)", html.unescape(p.read_text(errors="ignore"))))
    return names


def set_aside_unused(pkg):
    used = referenced(pkg)
    side = pkg.parent / (pkg.name + "-unused") / "assets"
    moved = freed = 0
    for f in sorted((pkg / "assets").glob("*")):
        if f.name not in used:
            side.mkdir(parents=True, exist_ok=True)
            freed += f.stat().st_size
            moved += 1
            shutil.move(str(f), side / f.name)
    print(f"set aside {moved} unused file(s), {freed/1e6:.1f} MB -> {side if moved else '-'}")


def compress(pkg, colors=256):
    """Quantize PNG screenshots in place (full size, same names); originals are backed up outside the package."""
    from PIL import Image
    orig = pkg.parent / (pkg.name + "-unused") / "originals"
    before = after = done = 0
    for f in sorted((pkg / "assets").glob("*.png")):
        size = f.stat().st_size
        before += size
        with Image.open(f) as im:
            if im.mode == "P":                  # already compressed
                after += size
                continue
            rgb = im.convert("RGB")
        orig.mkdir(parents=True, exist_ok=True)
        if not (orig / f.name).exists():
            shutil.copy2(f, orig / f.name)
        tmp = f.with_suffix(".tmp.png")
        rgb.quantize(colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(tmp, optimize=True)
        if tmp.stat().st_size < size:
            tmp.replace(f)
            done += 1
        else:
            tmp.unlink()
        after += f.stat().st_size
    print(f"compressed {done} image(s): {before/1e6:.1f} MB -> {after/1e6:.1f} MB (originals in {orig})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("package", help="package folder containing index.html and assets/")
    ap.add_argument("--html", help="cleaned page saved from the browser; replaces index.html (old one kept as index.original.html)")
    ap.add_argument("--compress", action="store_true", help="store screenshots as 256-colour PNGs (originals backed up)")
    ap.add_argument("--zip", action="store_true", help="rewrite <package>.zip")
    ap.add_argument("--limit", type=float, default=20, help="warn when the zip is larger than this many MB (default 20)")
    a = ap.parse_args()
    pkg = Path(a.package)
    index = pkg / "index.html"
    if a.html:
        src = Path(a.html).expanduser()
        if not src.exists():
            raise SystemExit(f"not found: {src}")
        if not (pkg / "index.original.html").exists():
            shutil.copy(index, pkg / "index.original.html")
        index.write_text(re.sub(r'<base id="savebase"[^>]*>', '', src.read_text()))   # drop the helper the page added so assets/ resolves relatively
    import studio_present
    try:
        studio_present.build(pkg)                  # keep present.html / prompts.md in step with the cleaned log
    except Exception as e:
        print(f"presentation not rebuilt: {e}")
    set_aside_unused(pkg)
    if a.compress:
        compress(pkg)
    if a.zip:
        studio_present.zip_package(pkg, a.limit)


if __name__ == "__main__":
    main()
