"""Page counts of signed laws, from GovInfo's package summary (event finding, round 2).

    python tools/plaw_pages.py [--limit N]

The store keeps a law's title only (about 200 characters), so it cannot tell the 888-page omnibus of 18 December 2015
from the 2-page act signed beside it. GovInfo's summary of each PLAW package says how many pages it has. A law's
length is fixed when it is published, so using it on any day the law itself is visible is not look-ahead.

Writes KAIJU_DATA/govinfo/plaw_pages.json, {"PLAW-114publ113": 888, ...}, saving every 200 laws; a rerun fetches only
the laws not yet in it. Needs the api.data.gov key (kaiju.local.json keys.govinfo or keys.api_data_gov); requests are
spaced by kaiju.net as for every GovInfo call. Pure ASCII.
"""
import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kaiju import plaw, textstore  # noqa: E402
from kaiju.textsources import apikeyed  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    con = textstore.view(dt.datetime.now(dt.timezone.utc), events=False)
    ids = sorted({r[0].split(":", 1)[1] for r in con.execute(
        "SELECT doc_id FROM raw_documents WHERE source = 'govinfo' AND kind = 'PLAW'").fetchall()})
    have = plaw.load()
    todo = [p for p in ids if p not in have]
    if a.limit:
        todo = todo[:a.limit]
    print("%d laws in the store, %d with pages, %d to fetch" % (len(ids), len(have), len(todo)), flush=True)
    bad = 0
    for i, p in enumerate(todo, 1):
        try:
            d = apikeyed.get_json("govinfo", "https://api.govinfo.gov/packages/%s/summary" % p)
            have[p] = int(d.get("pages") or 0)
        except Exception as e:                      # one law's summary failing never stops the rest
            bad += 1
            print("failed %s: %s" % (p, str(e)[:120]), flush=True)
        if i % 200 == 0:
            plaw.save(have)
            print("%d of %d" % (i, len(todo)), flush=True)
    plaw.save(have)
    print("done: %d with pages, %d failed" % (len(have), bad))
    return 0


if __name__ == "__main__":
    sys.exit(main())
