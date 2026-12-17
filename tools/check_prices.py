"""Alpha 1 checklist A4, on the stored prices and not on fakes: how far the 90 daily market series reach, and whether
they behave. Reads only.

    python tools/check_prices.py

1. every Yahoo series reaches the last finished close of its own market (a holiday abroad may hold one back a few days);
2. `moves` on 13 March 2023 finds KRE significant, as it stood then;
3. a split or a restatement is never seen before its vintage: for every (series, day) with more than one vintage the value
   seen the day after the first vintage is that vintage's, not the latest one's.
Pure ASCII.
"""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kaiju import bursts, moves, read  # noqa: E402


def main():
    import duckdb
    bad = 0
    today = dt.date.today()
    last_trading = next(d for d in (today - dt.timedelta(days=i) for i in range(1, 10)) if bursts.is_trading_day(d))
    cat = {c["series_id"]: c for c in read.catalog(source="yahoo", limit=10000)}
    panel = read.panel_as_of(sorted(cat), today, max_points=30)
    late = []
    for sid, v in panel.items():
        newest = max(v) if v else None
        if newest is None or (last_trading - newest).days > 7:
            late.append((cat[sid]["title"][:40], str(newest)))
    print("series %d, last US trading day %s, behind by more than a week: %d %s" % (len(cat), last_trading, len(late), late[:5]))
    bad += len(late)
    m = moves.moves("2023-03-13")
    kre = [x for x in m["moves"] if "KRE" in x["title"]]
    print("13 March 2023: KRE %s, significant %s, %d of %d series significant" % (
        round(kre[0]["change"], 2) if kre else None, kre[0]["significant"] if kre else None, m["significant"], m["looked_at"]))
    bad += not (kre and kre[0]["significant"])
    con = duckdb.connect()
    con.execute("SET memory_limit='1GB'")
    import glob
    base = os.environ.get("KAIJU_DATA") or os.path.expanduser("~/kaiju-data")
    fs = glob.glob(os.path.join(base, "obs_rev", "source=yahoo", "**", "*.parquet"), recursive=True)
    rows = con.execute("""SELECT series_id, ref_date, count(DISTINCT vintage_date) n, min(vintage_date) a, max(vintage_date) b
                          FROM read_parquet(?, union_by_name=true) GROUP BY 1, 2 HAVING n > 1 ORDER BY hash(series_id, ref_date) LIMIT 400""", [fs]).fetchall()
    wrong = 0
    for sid, d, _n, first, _last in rows:
        got = read.panel_as_of([sid], first, max_points=5000).get(sid, {}).get(d)
        want = con.execute("SELECT value FROM read_parquet(?, union_by_name=true) WHERE series_id = ? AND ref_date = ? AND vintage_date <= ? ORDER BY vintage_date DESC, ingested_at DESC LIMIT 1",
                           [fs, sid, d, first]).fetchone()[0]
        wrong += got != want
    print("restated prices sampled %d, seen too early %d" % (len(rows), wrong))
    bad += wrong
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
