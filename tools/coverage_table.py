"""Print the concept map's coverage, read from the live text store: documents
per source and episode window, totals per source, events in the latest build.
    python tools/coverage_table.py            (Markdown table to stdout)
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kaiju import backfill, textstore  # noqa: E402

cov = backfill.coverage()
con = textstore.view()
eps = list(cov)
sources = sorted({s for c in cov.values() for s in c} |
                 {r[0] for r in con.execute("SELECT DISTINCT source FROM docs").fetchall()})
totals = dict(con.execute("SELECT source, count(*) FROM docs GROUP BY source").fetchall())
first = dict(con.execute("SELECT source, min(published_at)::DATE FROM docs GROUP BY source").fetchall())
print("| Source | " + " | ".join(eps) + " | All in store | Earliest |")
print("|---|" + "---:|" * len(eps) + "---:|---|")
for s in sources:
    print("| %s | %s | %s | %s |" % (s, " | ".join("{:,}".format(cov[e].get(s, 0)) for e in eps),
                                     "{:,}".format(totals.get(s, 0)), first.get(s)))
print("| **Total** | %s | %s | |" % (" | ".join("{:,}".format(sum(cov[e].values())) for e in eps),
                                     "{:,}".format(sum(totals.values()))))
s = textstore.summary() if hasattr(textstore, "summary") else {}
print()
print("Store summary:", {k: v for k, v in s.items() if k in ("docs", "mentions", "events", "members", "build_id")})
