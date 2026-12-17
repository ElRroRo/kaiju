"""Over months: how a day's wordings grew and faded in 8-K text, week by week (the date page's fourth view; design
round approved 2026-12-08 at 8/10, the design notes

For one day: the phrases of its wording lines (daygraph "wording"), followed through every 8-K from a year before to a
year after the day, never past `as_of`. A filing counts for a phrase when Kaiju's own matcher finds it
(contrast.present: the first 4,000 words, clause by clause), exactly as on the day itself.

Cost, measured on the 2023-03-13 wordings (8 phrases, 9 quarters, 2 threads): about two minutes and 3.5 GB at most
before streaming; so a day is computed once, in the background, when first asked for, and kept as JSON under
<data>/stories/. Each word of a phrase must appear (DuckDB `contains`) before the matcher reads a filing: a superset,
because the matcher joins words across line breaks and a plain search does not.

Descriptive only: counts, first appearances, industries. No significance test is made or claimed here.
"""

import datetime as _dt
import hashlib
import json
import os
import re
import threading

from . import contrast, filing_text

WEEKS = 52
MAX_PHRASES = 10
GROUP = {"60": "Banks", "61": "Lenders, not banks", "62": "Brokers and exchanges", "63": "Insurers", "64": "Insurers",
         "67": "Funds, trusts and shells", "28": "Drugs and chemicals", "73": "Software and services",
         "38": "Instruments and devices", "36": "Electronics", "35": "Machinery and computers", "80": "Health services",
         "37": "Vehicles and aircraft", "48": "Telecoms", "49": "Utilities", "13": "Oil and gas", "50": "Wholesale",
         "51": "Wholesale", "65": "Real estate", "87": "Engineering and research", "20": "Food and drink",
         "33": "Metals", "45": "Airlines", "53": "Retail", "54": "Retail", "56": "Retail", "58": "Restaurants", "59": "Retail",
         "70": "Hotels and leisure", "79": "Hotels and leisure", "47": "Transport services", "40": "Transport services",
         "42": "Transport services", "44": "Transport services", "10": "Mining", "12": "Mining", "29": "Oil and gas"}


def group(sic):
    return GROUP.get((sic or "")[:2], "Everything else")


def monday(d):
    return d - _dt.timedelta(days=d.weekday())


def root():
    return os.path.join(os.environ.get("KAIJU_DATA") or os.path.expanduser("~/kaiju-data"), "stories")


def pick_phrases(wording, limit=MAX_PHRASES):
    """The phrases to follow from the day graph's `wording` list: every phrase of a significant group first, then the
    lead phrase of each other group, in the graph's own order; no repeats."""
    out = []
    for w in wording or []:
        if w.get("significant"):
            out += [p for p in w.get("phrases") or [] if p not in out]
    for w in wording or []:
        if not w.get("significant") and w.get("phrases") and w["phrases"][0] not in out:
            out.append(w["phrases"][0])
    return out[:limit]


def _quarters(lo, hi):
    q, out = filing_text.quarter_of(lo), []
    while q <= filing_text.quarter_of(hi):
        out.append(q)
        y, n = int(q[:4]), int(q[5])
        q = "%dQ%d" % (y + (n == 4), 1 if n == 4 else n + 1)
    return out


def build(day, phrases, as_of, threads=2, log=None):
    """The over-months table for `phrases` around `day`, from filings public by `as_of` (an aware datetime)."""
    import duckdb
    lo = monday(day - _dt.timedelta(weeks=WEEKS))
    as_of = as_of.astimezone(_dt.timezone.utc)
    hi = min(day + _dt.timedelta(weeks=WEEKS), as_of.date())
    weeks = []
    w = lo
    while w <= hi:
        weeks.append(w)
        w += _dt.timedelta(weeks=1)
    wi = {w: i for i, w in enumerate(weeks)}
    have, missing = [], []
    for q in _quarters(lo, hi):
        f = filing_text.quarter_file(q, fetch=False)
        (have if f else missing).append((q, f))
    filings, seen = [], set()
    if have and phrases:
        con = duckdb.connect()
        con.execute("SET threads=%d" % threads)
        con.execute("SET memory_limit='1500MB'")
        con.execute("SET enable_progress_bar=false")
        # Combine all phrases into ONE case-insensitive RE2 regex over left(text, 100000)
        # (avoids allocating lower() on every 100k-char filing and runs a single automaton pass instead of N passes).
        # Straight and curly apostrophes both match; words join across any non-letter run (`[^A-Za-z]+`).
        # Exact superset of the 100,000-character window; `contrast.present` decides.
        pats = []
        for p in phrases:
            w_pats = []
            for w in p.split():
                toks = re.findall(r"[a-z]+|['&-]", w)
                if toks:
                    w_pats.append("".join("['\u2018\u2019]" if t == "'" else re.escape(t) for t in toks))
            if w_pats:
                pats.append("[^A-Za-z]+".join(w_pats))
        pat = "(?i)(?:" + "|".join(pats) + ")" if pats else None
        lo_sql = (lo - _dt.timedelta(days=1)).isoformat()
        cur = con.execute(
            "SELECT accession, cik, company, sic, published_at, items, s FROM "
            "(SELECT accession, cik, company, sic, published_at, items, left(text, 100000) AS s "
            "FROM read_parquet(?) WHERE published_at >= ? AND published_at <= ?) WHERE "
            + ("regexp_matches(s, ?)" if pat else "FALSE"),
            [[f for _, f in have], lo_sql, as_of.isoformat()] + ([pat] if pat else []))
        index = contrast.lookup(phrases)
        while True:
            batch = cur.fetchmany(500)
            if not batch:
                break
            for acc, cik, co, sic, pub, items, text in batch:
                if acc in seen:
                    continue
                d = _dt.date.fromisoformat(str(pub)[:10])
                wk = wi.get(monday(d))
                if wk is None:
                    continue
                hit = contrast.present(text or "", index)
                if not hit:
                    continue
                seen.add(acc)
                filings.append({"w": wk, "day": str(d), "co": co, "cik": cik, "g": group(sic),
                                "url": "https://www.sec.gov/Archives/edgar/data/%s/%s/" % (cik, acc.replace("-", "")),
                                "ph": sorted(phrases.index(p) for p in hit)})
        con.close()
    filings.sort(key=lambda f: (f["day"], f["co"] or ""))
    rows = []
    for k, p in enumerate(phrases):
        counts, joins, firms = [0] * len(weeks), [0] * len(weeks), set()
        for f in filings:
            if k in f["ph"]:
                counts[f["w"]] += 1
                if f["cik"] not in firms:
                    firms.add(f["cik"])
                    joins[f["w"]] += 1
        rows.append({"phrase": p, "counts": counts, "joins": joins, "filings": sum(counts), "companies": len(firms)})
    return {"day": str(day), "as_of": as_of.isoformat(), "weeks": [str(w) for w in weeks], "wordings": rows,
            "filings": filings, "missing_quarters": [q for q, _ in missing],
            "source": "8-K text (SEC EDGAR), matched with Kaiju's phrase matcher (first 4,000 words of each filing)",
            "built": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}


def _key(day, phrases, as_of):
    h = hashlib.sha1(json.dumps([str(day), phrases, as_of.date().isoformat()]).encode()).hexdigest()[:12]
    return os.path.join(root(), "%s_%s.json" % (day, h))


_lock = threading.Lock()
_running = {}


def get(day, phrases, as_of):
    """{"state": "ready", ...table} from the cache, or {"state": "running"} while a background build runs (started here
    when none is); {"state": "failed", "why"} when the last build failed."""
    path = _key(day, phrases, as_of)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return dict(json.load(f), state="ready")
    with _lock:
        r = _running.get(path)
        if r and r.get("failed"):
            _running.pop(path)
            return {"state": "failed", "why": r["failed"]}
        if not r:
            r = _running[path] = {"started": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
            threading.Thread(target=_run, args=(path, day, phrases, as_of, r), daemon=True).start()
    return {"state": "running", "started": r["started"], "phrases": phrases}


def _run(path, day, phrases, as_of, r):
    try:
        out = build(day, phrases, as_of)
        os.makedirs(root(), exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, separators=(",", ":"))
        os.replace(tmp, path)
        with _lock:
            _running.pop(path, None)
    except Exception as e:
        with _lock:
            r["failed"] = "%s: %s" % (type(e).__name__, e)
