#!/usr/bin/env python3
"""Turn a built replay package into a click-through presentation (present.html).

  python3 studio_present.py packages/<name> [--spec present.json] [--title T] [--list] [--zip]

Reads the package's index.html (so edits made with Edit mode / studio_prune are respected), merges
"skill loaded" pseudo-prompts and retried prompts into one slide per real exchange, and writes
packages/<name>/present.html next to assets/ (same folder, so screenshots resolve; zip it with the package).

Optional spec (JSON, written by Claude or by hand; every key optional):
  {"title": "...", "chapters": [{"from": 1, "title": "Ask the data"}, ...],
   "slides": {"3": {"headline": "...", "takeaway": "..."}}}      # keys and "from" = slide number 1..N (see --list)
Without --spec, packages/<name>/present.json is used if it exists.
studio_replay.py, studio_prune.py and studio_comment.py call build() so present.html follows index.html.
build() also writes packages/<name>/prompts.md (every typed prompt to copy + a short result); a prompts.md
without the "generated" first line was edited by hand and is left alone.
"""
import argparse, html, json, re, sys
from pathlib import Path

SKILL_RE = re.compile(r"^\s*Skill\s+/\S+\s+is already loaded", re.I)


def txt(h):
    return html.unescape(re.sub(r"<[^>]+>", "", h)).strip()


def parse(src):
    page = src.read_text()
    title = txt(re.search(r"<h1>(.*?)</h1>", page, re.S).group(1)) if "<h1>" in page else src.parent.name
    turns = []
    for sec in re.split(r'<section class="(?:turn|turn cturn)"', page)[1:]:
        sec = sec.split("</section>")[0]
        num = re.search(r'<span class="num">(\d+)</span>', sec)
        u = re.search(r'class="msg user"><div class="lbl">[^<]*</div>(.*?)</div>\n?<div class="work"|class="msg user"><div class="lbl">[^<]*</div>(.*?)</div>', sec, re.S)
        if not u:
            continue
        prompt = u.group(1) or u.group(2)
        f = re.search(r'<div class="msg md say final"><div class="lbl">[^<]*</div>(.*?)</div>\n', sec, re.S)
        shots = []
        for m in re.finditer(r'<div class="shot ([\w-]+)" data-mcp="([^"]*)" data-screen="([^"]*)" data-extras="([^"]*)" data-cap="([^"]*)"', sec):
            try:
                extras = json.loads(html.unescape(m.group(4)))
            except Exception:
                extras = []
            shots.append({"kind": m.group(1), "mcp": m.group(2), "screen": m.group(3),
                          "extras": [{"n": e.get("n", ""), "i": e["i"]} for e in extras if e.get("i")],
                          "cap": html.unescape(m.group(5))})
        tools = [{"t": txt(t), "err": "err" in c} for c, t in re.findall(r'<details class="tool( [\w ]*)?"><summary>(.*?) <small>', sec, re.S)
                 if True] if False else []
        for m in re.finditer(r'<details class="(tool[^"]*)"><summary>(.*?)<small>', sec, re.S):
            tools.append({"t": txt(m.group(2)), "err": "err" in m.group(1)})
        chatter = [txt(c) for c in re.findall(r'<div class="msg md chatter">(.*?)</div>', sec, re.S)]
        comments = [txt(c) for c in re.findall(r'<div class="ctext">(.*?)</div>', sec, re.S)]
        ctx = txt(re.search(r'<span class="ctx">(.*?)</span>', sec).group(1)) if re.search(r'<span class="ctx">', sec) else ""
        turns.append({"n": int(num.group(1)) if num else len(turns) + 1, "ctx": ctx, "prompt": prompt.strip(),
                      "answer": (f.group(1).strip() if f else ""), "shots": shots, "tools": tools,
                      "chatter": chatter, "comments": comments})
    return title, turns


def merge(turns):
    """One slide per real exchange: skill-load pseudo prompts and retried identical prompts fold into their neighbour."""
    out = []
    i = 0
    while i < len(turns):
        t = dict(turns[i])
        t["ns"] = [t["n"]]
        # identical prompt repeated right after an answerless attempt -> keep only the retry
        if not t["answer"] and i + 1 < len(turns) and txt(turns[i + 1]["prompt"]) == txt(t["prompt"]):
            nxt = dict(turns[i + 1])
            nxt["shots"] = t["shots"] + nxt["shots"]
            nxt["comments"] = t["comments"] + nxt["comments"]
            nxt["tools"] = t["tools"] + nxt["tools"]
            nxt["chatter"] = t["chatter"] + nxt["chatter"]
            nxt["ns"] = t["ns"] + [nxt["n"]]
            nxt["n"] = t["n"]
            turns[i + 1] = nxt
            i += 1
            continue
        # follow-up turns that are only "skill loaded" continue the current exchange
        while i + 1 < len(turns) and SKILL_RE.match(txt(turns[i + 1]["prompt"])):
            nx = turns[i + 1]
            t["shots"] += nx["shots"]
            t["comments"] += nx["comments"]
            t["tools"] += nx["tools"]
            t["chatter"] += nx["chatter"]
            if nx["answer"]:
                t["answer"] = nx["answer"]
            t["ns"].append(nx["n"])
            i += 1
        out.append(t)
        i += 1
    return out


def tail(answer):
    """The part of an answer the next prompt most likely replies to: its last block(s)."""
    blocks = re.findall(r"<(?:p|ul|ol)>.*?</(?:p|ul|ol)>", answer, re.S)
    if not blocks:
        return ""
    pick = blocks[-1:]
    if blocks[-1].startswith(("<ul", "<ol")) and len(blocks) > 1:
        pick = blocks[-2:]
    return "".join(pick)


def build_data(title, turns, spec):
    slides = merge(turns)
    chapters = sorted(spec.get("chapters", []), key=lambda c: c["from"]) or [{"from": 1, "title": "Session"}]
    data = []
    prev = None
    for k, t in enumerate(slides):
        sp = spec.get("slides", {}).get(str(k + 1), {})
        ch = max((i for i, c in enumerate(chapters) if c["from"] <= k + 1), default=0)
        pt = txt(t["prompt"])
        data.append({
            "i": k, "n": t["n"], "ch": ch, "headline": sp.get("headline") or (pt.split("\n")[0][:80] or f"Prompt {t['n']}"),
            "takeaway": sp.get("takeaway", ""), "prompt": t["prompt"], "short": len(pt) <= 40,
            "answer": t["answer"], "bridge": tail(prev["answer"]) if prev else "", "shots": t["shots"],
            "tools": t["tools"][:60], "chatter": t["chatter"], "comments": t["comments"], "ctx": t["ctx"]})
        prev = t
    return {"title": spec.get("title") or title, "chapters": [c["title"] for c in chapters],
            "chfrom": [c["from"] for c in chapters], "slides": data}


WRAP_RE = re.compile(r"^\s*\[(?:Planning mode|Executing your plan|Skills|Plan mode|Auto[- ]run)[^\]\n]*\][^\n]*\n?", re.I | re.M)
MUTATE_RE = re.compile(r"^(Apply|Add|Set|Format|Author|Build|Bind|Rename|Delete|Sort|Refine|Compose|Show me|Remove|Write|Scaffold|Run dashboard)", re.I)
PROMPTS_MARK = "<!-- generated by studio_present.py at every build; delete this line to keep your own edits -->"


def result_line(s):
    """One short line: what the prompt led to (new view / changed / asked back / errors / answer only)."""
    bits = []
    views = []
    for sh in s["shots"]:
        m = re.search(r"new views?:?\s*(.+?)\s*(?:·|$)", html.unescape(sh.get("cap", "")), re.I)
        if m and m.group(1).strip() not in views:
            views.append(m.group(1).strip())
    if views:
        bits.append("new view: " + ", ".join(views[:4]) + (" …" if len(views) > 4 else ""))
    tools = [t["t"] for t in s["tools"]]
    if any(MUTATE_RE.match(t) for t in tools) and not views:
        bits.append("workbook changed")
    files = sorted({m.group(1) for t in tools for m in [re.match(r"Writ\w* (?:file )?(\S+)", t)] if m})
    if files:
        bits.append("files: " + ", ".join(files[:3]))
    errs = sum(t["err"] for t in s["tools"])
    if errs:
        bits.append(f"{errs} tool error{'s' * (errs > 1)}")
    ans = txt(re.sub(r"</(?:p|li|h\d)>|<br\s*/?>", " ", s["answer"]))
    if not ans:
        bits.append("no answer (stopped or API error)")
    elif ans.rstrip().endswith("?"):
        bits.append("asked back")
    if not tools and ans:
        bits.append("answer only")
    first = re.split(r"(?<=[.!?])\s", ans.strip(), maxsplit=1)[0] if ans else ""
    if len(first) > 140:
        first = first[:140].rsplit(" ", 1)[0] + " …"
    return "; ".join(bits) or "done", first


def write_prompts(pkg, data):
    """<pkg>/prompts.md: every typed prompt (Studio wrapper lines removed) in a copyable block plus a short result."""
    p = Path(pkg) / "prompts.md"
    if p.exists() and PROMPTS_MARK not in p.read_text():
        print(f"prompts: {p} was edited by hand, left as is")
        return
    out = [PROMPTS_MARK, f"# Prompts: {data['title']}", "",
           "Copy each block into Studio in this order. *Result* says what the prompt led to in the recorded run.", ""]
    ch = None
    for s in data["slides"]:
        if s["ch"] != ch and len(data["chapters"]) > 1:
            ch = s["ch"]
            out += [f"## {data['chapters'][ch]}", ""]
        pr = WRAP_RE.sub("", txt(s["prompt"])).strip()
        res, first = result_line(s)
        out += [f"### {s['i'] + 1}. {s['headline']}", "", "```text", pr, "```", "",
                f"*Result:* {res}" + (f". {first}" if first else "").replace("..", "."), ""]
    p.write_text("\n".join(out))
    print(f"prompts: {len(data['slides'])} -> {p}")


def build(pkg, spec_path=None, title=None, source="index.html", out="present.html"):
    """Write <pkg>/present.html from <pkg>/index.html; returns the slide data."""
    pkg = Path(pkg)
    sp = Path(spec_path) if spec_path else pkg / "present.json"
    spec = json.loads(sp.read_text()) if sp.exists() else {}
    if title:
        spec["title"] = title
    page_title, turns = parse(pkg / source)
    data = build_data(page_title, turns, spec)
    tpl = (Path(__file__).parent / "present_template.html").read_text()
    page = tpl.replace("__TITLE__", html.escape(data["title"])).replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    (pkg / out).write_text(page)
    print(f"presentation: {len(turns)} prompts -> {len(data['slides'])} slides, {len(data['chapters'])} chapters -> {pkg / out}")
    if out == "present.html":
        write_prompts(pkg, data)
    return data


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("package")
    ap.add_argument("--source", default="index.html")
    ap.add_argument("--spec", help="JSON with chapters / headlines (default: <package>/present.json)")
    ap.add_argument("--title")
    ap.add_argument("--out", default="present.html")
    ap.add_argument("--list", action="store_true", help="print slide numbers with their prompt and answer start (to write a spec)")
    ap.add_argument("--zip", action="store_true", help="rewrite <package>.zip")
    a = ap.parse_args()
    pkg = Path(a.package)
    data = build(pkg, a.spec, a.title, a.source, a.out)
    if a.list:
        for s in data["slides"]:
            print(f"{s['i']+1:>3} [{data['chapters'][s['ch']]}] {len(s['shots'])} shot(s)")
            print(f"      prompt: {txt(s['prompt'])[:160]!r}")
            print(f"      answer: {txt(s['answer'])[:200]!r}")
    if a.zip:
        zip_package(pkg)


def zip_note(z, limit=20):
    """Print the zip path and size; warn above the hosting limit (MB)."""
    mb = Path(z).stat().st_size / 1e6
    print(f"zip -> {z} ({mb:.1f} MB)")
    if limit and mb > limit:
        print(f"zip is larger than {limit:g} MB: shrink it with  python3 studio_prune.py {Path(z).with_suffix('')} --compress --zip")


def zip_package(pkg, limit=20):
    """Rewrite <pkg>.zip, leaving the index.original.html backup out of it."""
    import shutil
    pkg = Path(pkg)
    bak, tmp = pkg / "index.original.html", pkg.parent / (pkg.name + ".original.html.tmp")
    if bak.exists():
        shutil.move(bak, tmp)
    try:
        z = shutil.make_archive(str(pkg), "zip", pkg.parent, pkg.name)
    finally:
        if tmp.exists():
            shutil.move(tmp, bak)
    zip_note(z, limit)


if __name__ == "__main__":
    main()
