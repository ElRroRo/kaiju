"""Vendor IBM Plex, so Kaiju has a voice of its own and still works offline.

`system-ui` resolves to Segoe UI on this machine - the typeface every Windows
application already uses. That is a large part of why an otherwise dense,
considered screen reads as generic: nothing about the lettering says this tool
was built for anything in particular.

IBM Plex is licensed under the SIL Open Font License and was drawn for
technical and institutional work, which is what this is. Two families do two
jobs and never swap:

  **Plex Mono**  identifiers, figures, codes, labels - anything that is *data*
  **Plex Sans**  titles and reasoning - anything that is *language*

Latin subsets only, four files, about 70 KB in total. Set beside the 7 MB of
Perspective already vendored, the offline guarantee costs nothing.

Usage:  python tools/vendor_fonts.py [--force]
"""

import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEST = os.path.join(os.path.dirname(HERE), "static", "vendor", "fonts")

CDN = "https://cdn.jsdelivr.net/npm/@fontsource/%s@5.0.0/files/%s"
FILES = [
    ("ibm-plex-sans", "ibm-plex-sans-latin-400-normal.woff2"),
    ("ibm-plex-sans", "ibm-plex-sans-latin-600-normal.woff2"),
    ("ibm-plex-mono", "ibm-plex-mono-latin-400-normal.woff2"),
    ("ibm-plex-mono", "ibm-plex-mono-latin-600-normal.woff2"),
]
LICENSE = "https://cdn.jsdelivr.net/npm/@fontsource/ibm-plex-sans@5.0.0/LICENSE"


def fetch(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": "kaiju/1.0 (private research)"})
    with urllib.request.urlopen(req, timeout=120) as r:
        if r.status != 200:
            raise RuntimeError("%s -> HTTP %s" % (url, r.status))
        return r.read()


def main(force=False):
    os.makedirs(DEST, exist_ok=True)
    total = 0
    for pkg, name in FILES:
        path = os.path.join(DEST, name)
        if os.path.isfile(path) and os.path.getsize(path) > 0 and not force:
            total += os.path.getsize(path)
            print("  have %-44s %7d" % (name, os.path.getsize(path)))
            continue
        body = fetch(CDN % (pkg, name))
        # Assert the shape rather than the status: a CDN that answers 200 with
        # an HTML error page would otherwise be installed as a font.
        if body[:4] != b"wOF2":
            raise RuntimeError("%s is not WOFF2 (starts %r)" % (name, body[:8]))
        with open(path, "wb") as fh:
            fh.write(body)
        total += len(body)
        print("  GET  %-44s %7d" % (name, len(body)))

    lic = os.path.join(DEST, "LICENSE.txt")
    if not os.path.isfile(lic) or force:
        # The licence ships beside the fonts. An OFL font without its licence
        # text is not actually licensed.
        with open(lic, "wb") as fh:
            fh.write(fetch(LICENSE))
        print("  GET  LICENSE.txt")
    print("vendored IBM Plex, %.1f KB, into %s" % (total / 1024.0, DEST))
    return 0


if __name__ == "__main__":
    sys.exit(main("--force" in sys.argv))
