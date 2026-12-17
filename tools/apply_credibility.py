"""Record the per-series credibility annotations the research established.

Rerunnable, and it only annotates series the store actually holds - a flag on
a series that does not exist would be a claim about nothing.

Usage:  python tools/apply_credibility.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import credibility, read  # noqa: E402


def main():
    cat = read.catalog(limit=100000)
    con = credibility.connect()
    try:
        n = credibility.apply_map(con, catalogue=cat)
        print("annotated %d held series" % n)
        for a in credibility.all_annotations(con):
            alt = a["alt_series"]
            print("  %-9s %-26s %-24s %s"
                  % (a["source"], a["source_code"], a["state"],
                     ("alt %s [%s], pointer only"
                      % (alt["source_code"], alt["status"])) if alt else ""))
    finally:
        con.close()
    if credibility.UNCOLLECTABLE:
        print("\nrecorded as uncollectable rather than faked:")
        for u in credibility.UNCOLLECTABLE:
            print("  %s/%s - %s" % (u["source"], u["source_code"], u["reason"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
