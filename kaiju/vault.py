"""The vault projection, and the containment discipline around it.

A design decision: on publish, Kaiju writes a projection into the Obsidian
vault - prose, the `as_of`, wiki-links for the entities touched, and a
`kaiju://canvas/<id>` link back to the live object.

**The division of labour is the point.** The vault is the permanent, portable,
searchable record that **survives Kaiju**; Kaiju is the live instrument. A
thesis must stay readable when nothing is running on port 8791, and a written
record that requires an app to be alive is not a record.

**Containment.** Kaiju reads the whole vault and writes only
a `Kaiju/` folder inside your notes folder. The same discipline Kaiju applies to every outside store
it reads, and it is enforced here rather than remembered: `_safe_path` refuses
to write outside the subtree, so a bug in a title cannot escape it.

Pure ASCII by project convention.
"""

import datetime as _dt
import os
import re

# The vault root is the directory holding `.obsidian`, not its parent; canvases
# publish into its Kaiju/ subtree.
# The folder canvases publish to: KAIJU_VAULT, then `notes_dir` in settings,
# then a private house default. With none, publishing says so instead of
# writing somewhere the user never chose.
from . import settings as _settings
VAULT = _settings.notes_dir() or ""     # at import; kept for old callers


def _vault():
    """Read on every call, so a folder chosen in setup applies without a restart."""
    return _settings.notes_dir() or ""
SUBTREE = "Kaiju"


class VaultError(Exception):
    pass


def vault_root():
    return _vault()


def available():
    return bool(_vault()) and os.path.isdir(_vault())


def _slug(title):
    s = re.sub(r"[^A-Za-z0-9 _-]", "", title or "untitled").strip()
    s = re.sub(r"\s+", " ", s)
    return (s or "untitled")[:80]


def _safe_path(filename):
    """Resolve inside Kaiju's own subtree, or refuse.

    Enforced rather than trusted: a title containing `..` must not be able to
    write into the rest of somebody's research vault.
    """
    base = os.path.abspath(os.path.join(_vault(), SUBTREE))
    target = os.path.abspath(os.path.join(base, filename))
    if os.path.commonpath([base, target]) != base:
        raise VaultError("refusing to write outside %s" % base)
    return target


def project(canvas, drift=None, series_meta=None, entities=None):
    """Write a canvas into the vault. Returns the path written.

    The projection is deliberately plain markdown with no Kaiju-specific
    syntax beyond one link back, because its job is to still make sense in ten
    years with Kaiju long gone.
    """
    if not available():
        raise VaultError("no notes folder is set: choose one in setup (notes_dir) or set KAIJU_VAULT" if not _vault() else "no folder at %s" % _vault())
    name = "%s - %s.md" % (canvas["as_of"], _slug(canvas["title"]))
    path = _safe_path(name)
    os.makedirs(os.path.dirname(path), exist_ok=True)

    lines = [
        "---",
        "kaiju_canvas: %s" % canvas["canvas_id"],
        "as_of: %s" % canvas["as_of"],
        "published: %s" % _dt.date.today().isoformat(),
        "---",
        "",
        "# %s" % (canvas["title"] or "Untitled"),
        "",
        "*Written against the world as Kaiju knew it on **%s**.*"
        % canvas["as_of"],
        "",
    ]
    if canvas.get("prose"):
        lines += [canvas["prose"], ""]

    if series_meta:
        lines += ["## Series this rests on", ""]
        for m in series_meta:
            lines.append("- `%s/%s` - %s" % (m.get("source"),
                                             m.get("source_code"),
                                             m.get("title") or ""))
        lines.append("")

    if entities:
        lines += ["## Entities", "",
                  " ".join("[[%s]]" % e for e in entities), ""]

    if drift:
        lines += ["## Drift since writing", "",
                  "%s." % drift["headline"], ""]
        for s in drift["series"]:
            if s["n_revised"] or s["n_new_periods"]:
                lines.append("- `%s`: %d revised, %d new periods"
                             % (s["code"], s["n_revised"], s["n_new_periods"]))
        lines.append("")

    lines += [
        "---",
        "",
        "Live version: `kaiju://canvas/%s` (Kaiju, port 8791). This file is "
        "the permanent record and is meant to stand on its own without it."
        % canvas["canvas_id"],
        "",
    ]

    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    os.replace(tmp, path)
    return path


def prior_notes(entities, limit=20):
    """Read-only search of the whole vault for notes touching these entities.

    This is what makes the design's "prior notes touching these
    entities" real rather than aspirational. Read-only, and it never leaves the
    vault directory.
    """
    if not available() or not entities:
        return []
    # Word boundaries, and nothing shorter than four characters. Matching bare
    # substrings made the country code "DE" hit almost every note in the vault,
    # which is worse than returning nothing: it buries the real matches.
    needles = [e.lower().strip() for e in entities
               if e and len(e.strip()) >= 4]
    if not needles:
        return []
    pats = [(n, re.compile(r"\b" + re.escape(n) + r"\b")) for n in needles]
    hits = []
    for base, dirs, files in os.walk(_vault()):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if not f.endswith(".md"):
                continue
            p = os.path.join(base, f)
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    text = fh.read(200000).lower()
            except OSError:
                continue
            matched = [n for n, rx in pats if rx.search(text)]
            if matched:
                hits.append({"path": os.path.relpath(p, _vault()),
                             "matched": matched})
            if len(hits) >= limit:
                return hits
    return hits
