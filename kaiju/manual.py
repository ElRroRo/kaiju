"""The manual: docs/manual/*.md rendered as one page at /manual, with a table of contents.

Owner, 8 December 2026: "Kaiju needs a very detailed manual about basically everything. Literally what every single
thing means and how it is supposed to be read." One file per screen, in reading order (the file names sort), plain
Markdown so it reads the same on GitHub. Every heading gets a stable anchor, so a screen can link to the section about
one of its panels (/manual#date-the-markets).
"""

import glob
import html
import os
import re

from markdown_it import MarkdownIt

HERE = os.path.dirname(os.path.abspath(__file__))
from . import paths as _paths  # noqa: E402
DIR = _paths.manual()
NAV = [("Date", "/date"), ("Quarter", "/quarter"), ("Today", "/today"), ("Explore", "/explore"), ("Entities", "/entities"),
       ("Spillover", "/spillover"), ("Canvases", "/canvases"), ("Upkeep", "/upkeep"), ("Agents", "/agents"), ("Manual", "/manual")]


def slug(text):
    s = re.sub(r"<[^>]+>", "", text).lower()
    s = re.sub(r"&[a-z]+;|&#\d+;", "", s)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def render():
    md = MarkdownIt("commonmark", {"html": False, "typographer": False}).enable("table")
    files = sorted(glob.glob(os.path.join(DIR, "*.md")))
    body, toc, seen = [], [], set()
    for f in files:
        part = md.render(open(f, encoding="utf-8").read())

        def anchor(m):
            level, inner = m.group(1), m.group(2)
            a = slug(inner) or "section"
            while a in seen:
                a += "-2"
            seen.add(a)
            if level in ("1", "2"):
                toc.append((level, a, re.sub(r"<[^>]+>", "", inner)))
            return '<h%s id="%s"><a class="hl" href="#%s">%s</a></h%s>' % (level, a, a, inner, level)
        body.append('<section class="mpart">%s</section>' % re.sub(r"<h([1-3])>(.*?)</h\1>", anchor, part))
    items = "".join('<li class="l%s"><a href="#%s">%s</a></li>' % (lv, a, t) for lv, a, t in toc)
    nav = "".join('<a href="%s"%s>%s</a>' % (h, ' aria-current="page"' if t == "Manual" else "", t) for t, h in NAV)
    return PAGE.replace("{{NAV}}", nav).replace("{{TOC}}", items).replace("{{BODY}}", "".join(body)) \
               .replace("{{N}}", str(len(files)))


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kaiju manual</title>
<link rel="stylesheet" href="/static/v1/core.css"><link rel="stylesheet" href="/static/manual.css"></head>
<body class="manual">
<header class="top"><h1><a href="/date" style="color:inherit;text-decoration:none">Kaiju</a></h1><nav class="nav">{{NAV}}</nav>
<div class="verdict"><b>Manual</b>: what every screen shows and how to read it.</div><div class="sp"></div>
<span id="mqn" class="mqn"></span><input id="mq" type="search" placeholder="Find in the manual" aria-label="Find in the manual"></header>
<div class="mwrap"><aside class="mtoc"><ol>{{TOC}}</ol></aside><main class="mbody" id="mbody">{{BODY}}</main></div>
<script>
// Find: shows only the parts of the manual that contain the words typed, each with its chapter and section headings,
// so a term can be looked up across the whole manual. Each heading starts a part that runs to the next heading.
const q = document.getElementById("mq"), note = document.getElementById("mqn");
const ALIAS = {sigma: "σ", "σ": "sigma"};
const blocks = []; let h1 = null, h2 = null;
for (const el of document.querySelectorAll(".mbody > section > *")) {
  if (/^H[123]$/.test(el.tagName)) {
    if (el.tagName === "H1") { h1 = el; h2 = null; } else if (el.tagName === "H2") h2 = el;
    blocks.push({head: el, els: [], up: el.tagName === "H1" ? [] : el.tagName === "H2" ? [h1] : [h1, h2].filter(Boolean)});
  } else if (blocks.length) blocks[blocks.length - 1].els.push(el);
}
const text = (b) => (b.head.textContent + " " + b.els.map((e) => e.textContent).join(" ")).toLowerCase();
q.addEventListener("input", () => {
  const w = q.value.trim().toLowerCase(), alt = ALIAS[w];
  const all = document.querySelectorAll(".mbody > section > *");
  if (!w) { all.forEach((e) => (e.hidden = false)); note.textContent = ""; return; }
  all.forEach((e) => (e.hidden = true));
  let n = 0;
  for (const b of blocks) { const t = text(b);
    if (t.includes(w) || (alt && t.includes(alt))) { n++; b.head.hidden = false; b.els.forEach((e) => (e.hidden = false)); b.up.forEach((e) => e && (e.hidden = false)); } }
  note.textContent = n ? n + (n === 1 ? " part" : " parts") + " mention \u201c" + q.value.trim() + "\u201d" : "Nothing in the manual mentions \u201c" + q.value.trim() + "\u201d";
  scrollTo(0, 0);
});
addEventListener("keydown", (e) => { if (e.key === "/" && document.activeElement !== q) { e.preventDefault(); q.focus(); }
  if (e.key === "Escape" && document.activeElement === q) { q.value = ""; q.dispatchEvent(new Event("input")); } });
</script></body></html>"""
