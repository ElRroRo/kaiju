"""Run the baseline explain on one move per acceptance episode and print the
top events (observations for the owner, not a pass mark;).
    python tools/explain_episodes.py [--limit 3]
"""
import datetime as dt, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kaiju import explain  # noqa: E402

MOVES = [("2001-06", "2001-06-27", "Fed cuts rates 25 bp (sixth cut of 2001)"),
         ("2008-09", "2008-09-15", "Lehman Brothers files for bankruptcy"),
         ("2011-08", "2011-08-08", "first trading day after the S&P US downgrade"),
         ("2020-03", "2020-03-16", "Sunday emergency cut to zero, then the crash day"),
         ("2022-06", "2022-06-13", "S&P 500 enters a bear market after the May CPI")]
limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 3
for ep, day, why in MOVES:
    r = explain.explain("S&P 500 index", dt.date.fromisoformat(day), countries=("US",), limit=limit)
    print("## %s: S&P 500 on %s (%s). Rewound to %s" % (ep, day, why, r.get("as_of")))
    for i, e in enumerate(r.get("events", [])[:limit], 1):
        ev = (e.get("evidence") or [{}])[0]
        print("%d. [%s] %s (%s, published %s, score %s)" % (i, e.get("event_type"), e.get("title")[:110],
                                                          ev.get("source"), str(e.get("first_published"))[:16],
                                                          e.get("score")))
    print()
