"""The store figures quoted in Sections 1 and 2 (store size by part, documents and mentions held).

Run from the repository root against a store (KAIJU_DATA, default ~/kaiju-data):
    python docs/paper/store_stats.py
It only reads.
"""
import os
import subprocess

from kaiju import store, textstore


def du(path):
    """Disk use of a folder, as `du -sh` reports it."""
    out = subprocess.run(["du", "-sh", path], capture_output=True, text=True).stdout.split()
    return out[0] if out else "missing"


def main():
    root = store.ROOT
    print("store", root, du(root))
    for part in ("obs_rev", "obs_flat", "filing_text", "text"):
        print(" ", part, du(os.path.join(root, part)))
    con = textstore.view(events=False)
    try:
        docs = con.execute("SELECT count(*) FROM docs").fetchone()[0]
        mentions = con.execute("SELECT count(*) FROM mentions").fetchone()[0]
    finally:
        con.close()
    print("documents", f"{docs:,}", "mentions", f"{mentions:,}")


if __name__ == "__main__":
    main()
