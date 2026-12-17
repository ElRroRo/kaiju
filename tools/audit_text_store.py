"""Audit the text store (read-only): time rules per source, then integrity.

    python tools/audit_text_store.py [--json out.json] [--examples 5]

Reads ~/kaiju-data/text (or $KAIJU_DATA/text) and writes nothing to it. The
checks live in kaiju/textaudit.py; the fixes are separate scripts with --dry-run.
Pure ASCII by project convention.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kaiju import textaudit  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", help="write the full result here")
    ap.add_argument("--examples", type=int, default=5)
    a = ap.parse_args()
    res = textaudit.run(a.examples)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(res, f, indent=1, default=str)
    print("store", res["store"], "as_of", res["as_of"])
    print("\nTIME AUDIT")
    for src, r in sorted(res["time"].items()):
        print("%-18s %8d docs" % (src, r["documents"]))
        for cls, c in sorted(r["classes"].items()):
            print("    %-36s %8d  e.g. %s" % (cls, c["count"], c["examples"][0] if c["examples"] else ""))
    print("\nINTEGRITY")
    print(json.dumps(res["integrity"], indent=1, default=str))


if __name__ == "__main__":
    main()
