"""A quarter as a snapshot, and how it connects to the snapshots around it (snapshot plan 4.4 and 4.6).

The map is not one continuous picture: a snapshot is looked at on its own, and continuity is made by links drawn from
recorded things (the same industry and notice, the same words, the same company), each with its reason. A quarter is
read as it was known when it ended, so a rebuilt snapshot of a closed quarter does not change unless the store or the
rules did. What it holds:

- `sources`:  documents stored, against the quarter before and the same quarter of the three years before;
- `kinds`:    the notices that came far more or far less often than in those years;
- `stories`:  the bursts of the quarter (kaiju.bursts on every trading day, FDR-controlled), in the filings' words;
- `rare`:     its rarest single filings;
- `moves`:    the largest changes of market series over the quarter;
- `links`:    stories that were already running in the quarter before, that came back from a year earlier, or that
              share a company with a rare filing of the quarter before.

    python -m kaiju.quarter build 2023Q1 [--no-text] [--force]
    python -m kaiju.quarter refresh [--cap N]     the open quarter and stored ones gone out of date (nightly)

Pure ASCII by project convention.
"""
import collections
import datetime as _dt
import json
import math
import os
import re
import sys
import uuid

import duckdb

from . import answer, bursts, capture, moves, scope, skeleton, textstore

VERSION = "7"              # 7: round 2 of event finding (routine 8-K items ranked below in bursts._rank_rare)
TOP_STORIES = 14
BUSY = 50                 # documents a quarter from which an almost empty earlier year is a hole, not a fact
SETTLED_DAYS = 30
TOP_RARE = 14
YEARS_BACK = 3
MIN_KIND = 20
MIN_COVER = 0.2
FIRST_SHOWN = "2001Q1"    # the quarter room lists quarters from here: 8-K words are kept from 2001 (filing_text); the skeletons before hold almost nothing
REFRESH_CAP = 8


def root():
    return os.path.join(os.path.dirname(textstore.root()), "quarters")


def path(q):
    return os.path.join(root(), q + ".json")


def bounds(q):
    m = re.fullmatch(r"(\d{4})Q([1-4])", q or "")
    if not m:
        raise ValueError("a snapshot is named like 2023Q1, not %r" % (q,))
    y, k = int(m.group(1)), int(m.group(2))
    lo = _dt.date(y, 3 * k - 2, 1)
    hi = (_dt.date(y + (k == 4), 3 * k % 12 + 1, 1)) - _dt.timedelta(days=1)
    return lo, hi


def shift(q, n):
    lo, _ = bounds(q)
    i = lo.year * 4 + (lo.month - 1) // 3 + n
    return "%dQ%d" % (i // 4, i % 4 + 1)


# ---- counts ---------------------------------------------------------------------------------------------------

def _counts(q, as_of=None):
    """{(source, code, kind): documents} and {source: documents} of one quarter."""
    p = skeleton.quarter_path(q)
    if not os.path.exists(p):
        return {}, {}
    con = duckdb.connect()
    try:
        con.execute("SET memory_limit='1GB'")
        con.execute("SET TimeZone='UTC'")
        w, a = ("WHERE published_at <= ?", [p, as_of]) if as_of is not None else ("", [p])
        kinds = {(s, c, k): n for s, c, k, n in con.execute(
            "SELECT source, code, max(kind), count(DISTINCT doc_id) FROM read_parquet(?) %s GROUP BY 1, 2" % w, a).fetchall()}
        src = dict(con.execute("SELECT source, count(DISTINCT doc_id) FROM read_parquet(?) %s GROUP BY 1" % w, a).fetchall())
    finally:
        con.close()
    return {k: v for k, v in kinds.items() if scope.visible_source(k[0])}, {k: v for k, v in src.items() if scope.visible_source(k)}


def _source_first_days(q, as_of):
    """{source: earliest ny_day} across stored skeleton quarters up to `q`, by `as_of`."""
    qs = [x for x in skeleton.available_quarters("codes") if x <= q]
    if not qs:
        return {}
    paths = [skeleton.quarter_path(x) for x in qs]
    con = duckdb.connect()
    try:
        con.execute("SET memory_limit='1GB'")
        con.execute("SET TimeZone='UTC'")
        rows = con.execute("SELECT source, min(ny_day) FROM read_parquet(?) WHERE published_at <= ? GROUP BY 1", [paths, as_of]).fetchall()
    finally:
        con.close()
    return {s: d for s, d in rows if scope.visible_source(s) and d is not None}


def count_tables(q, as_of, fraction=1.0):
    """(sources, kinds). Earlier quarters are scaled by `fraction` (the share of this quarter that has passed) and an
    earlier year counts for a source when that quarter is stored and the source was already present by then."""
    kinds, src = _counts(q, as_of)
    before = _counts(shift(q, -1))[1]
    past_qs = [shift(q, -4 * k) for k in range(1, YEARS_BACK + 1)]
    past = [_counts(pq) for pq in past_qs]
    first_days = _source_first_days(q, as_of)
    all_sources = sorted(set(src) | set(before) | {s for p in past for s in p[1]}, key=lambda s: (-src.get(s, 0), s))
    sources, covered = [], {}
    for s in all_sources:
        first = first_days.get(s)
        n = src.get(s, 0)
        # an earlier year counts when the source was stored from its first week on; a busy source that shows almost nothing
        # then is a hole in the store, while a sparse one (bank failures) may really have had none
        cov = [os.path.exists(skeleton.quarter_path(pq)) and first is not None and first <= bounds(pq)[0] + _dt.timedelta(days=7)
               and (n < BUSY or p[1].get(s, 0) >= MIN_COVER * n / max(fraction, 0.05)) for pq, p in zip(past_qs, past)]
        covered[s] = cov
        ok = [p[1].get(s, 0) for p, c in zip(past, cov) if c]
        b = before.get(s, 0)
        sources.append({"source": s, "documents": n, "quarter_before": b, "earlier_years": ok,
                        "usual": round(fraction * sum(ok) / len(ok), 1) if ok else None})
    usual_src = {r["source"]: len(r["earlier_years"]) for r in sources}
    names = {}
    for (s, c, k) in kinds:
        names[(s, c)] = k
    rows = []
    pk = [{(s, c): n for (s, c, _k), n in p[0].items()} for p in past]
    now = {(s, c): n for (s, c, _k), n in kinds.items()}
    for key in set(now) | {k for p in pk for k in p}:
        s, c = key
        if not usual_src.get(s):
            continue
        ys = [p.get(key, 0) for p, is_cov in zip(pk, covered.get(s, ())) if is_cov]
        if len(ys) < 2:
            continue
        mean = fraction * sum(ys) / len(ys)
        n = now.get(key, 0)
        if max(n, mean) < MIN_KIND:
            continue
        var = mean + (0.10 * mean) ** 2 + (sum((fraction * y - mean) ** 2 for y in ys) / len(ys))
        z = (n - mean) / math.sqrt(max(var, 1.0))
        rows.append({"source": s, "code": c, "kind": names.get(key) or next((k for p in past for (a, b, k) in p[0] if (a, b) == key), c),
                     "documents": n, "usual": round(mean, 1), "years": len(ys), "z": round(z, 2)})
    up = sorted([r for r in rows if r["z"] >= 2], key=lambda r: (-r["z"], r["source"], r["code"]))[:10]
    down = sorted([r for r in rows if r["z"] <= -2], key=lambda r: (r["z"], r["source"], r["code"]))[:6]
    return sources, {"more": up, "fewer": down, "looked_at": len(rows)}


# ---- bursts ---------------------------------------------------------------------------------------------------

def _as_burst(e):
    return {"what": "burst", "cell": "%s|%s|%s" % (e["source"], e["sic3"], e["code"]), "source": e["source"],
            "code_system": e["code_system"], "code": e["code"], "kind": e["kind"], "sic3": e["sic3"], "sic_label": e["sic_label"],
            "window": e["peak_window"], "peak_day": e["peak_day"], "first_day": e["first_day"], "last_day": e["last_day"],
            "days_fired": e["days_fired"], "companies": e["companies"], "expected": e["expected"], "p": e["p"], "q": e["q"],
            "mechanical": e["mechanical"], "significant": True, "office": e["source"] in skeleton.OFFICE_SOURCES, "doc_ids": e["doc_ids"]}


def rare_of(daily, top=TOP_RARE):
    best, seen = [], collections.Counter()
    rows = sorted((dict(r, what="rare", day=d["day"]) for d in daily for r in d["rare"]), key=lambda r: (r["p"], r["day"], r["doc_id"]))
    docs = set()
    for r in rows:
        who = r.get("cik") or r.get("company") or r["doc_id"]
        if r["doc_id"] in docs or seen[who] >= 2 or seen[("code", r["code"])] >= 5:
            continue
        docs.add(r["doc_id"])
        seen[who] += 1
        seen[("code", r["code"])] += 1
        best.append(r)
        if len(best) == top:
            break
    return best


def period_moves(lo, hi, top=12, read=None):
    """Largest changes of daily market series over the quarter, in units of what is usual for that many days. A
    description of size, not a significance test."""
    if read is None:
        from . import read
    cat = {}
    for src in moves.SOURCES:
        for c in read.catalog(source=src, limit=100000, as_of=hi):
            if (c.get("freq") or "").upper().startswith("D") and moves.family(c) == "market":
                cat[c["series_id"]] = c
    if not cat:
        return []
    out = []
    for sid, v in read.panel_as_of(sorted(cat), hi, max_points=moves.LOOKBACK + 120).items():
        rows = sorted((d, float(x)) for d, x in v.items() if d <= hi and x is not None and math.isfinite(float(x)))
        prev = [r for r in rows if r[0] < lo]
        cur = [r for r in rows if r[0] >= lo]
        if len(prev) < moves.MIN_HISTORY or len(cur) < 5 or (lo - prev[-1][0]).days > 10 or (hi - cur[-1][0]).days > 10:
            continue
        c = cat[sid]
        window = prev[-(moves.LOOKBACK + 1):]
        use_log = not moves._is_rate(c.get("unit")) and all(x > 0 for _, x in window + cur)
        unit = "percent" if use_log else "points"
        past = [100.0 * math.log(b / a) if use_log else b - a for (_, a), (_, b) in zip(window, window[1:])]
        delta = 100.0 * math.log(cur[-1][1] / prev[-1][1]) if use_log else cur[-1][1] - prev[-1][1]
        sd = math.sqrt(sum(x * x for x in past) / len(past))
        if sd <= 0:
            continue
        out.append({"series_id": sid, "title": c.get("title"), "source": c.get("source"), "from": prev[-1][1], "to": cur[-1][1],
                    "change": moves.shown(prev[-1][1], cur[-1][1], unit), "change_unit": unit, "z": delta / (sd * math.sqrt(len(cur)))})
    out.sort(key=lambda r: (-abs(r["z"]), r["series_id"]))
    return out[:top]


# ---- industries over the quarter (read when shown, never stored in the snapshot) ---------------------------------

INDUSTRY_NOTE = ("Each fund's change over the quarter, in units of what is usual for that many days in its year before "
                 "(times usual). A description of size, not a significance test, like the market moves.")


def _size(prev, cur, window):
    """(change in percent, times usual) of a positive daily series over the quarter, or None."""
    past = [100.0 * math.log(b / a) for (_, a), (_, b) in zip(window, window[1:])]
    if len(past) < moves.MIN_HISTORY:
        return None
    sd = math.sqrt(sum(x * x for x in past) / len(past))
    if sd <= 0:
        return None
    delta = 100.0 * math.log(cur[-1][1] / prev[-1][1])
    return 100.0 * (cur[-1][1] / prev[-1][1] - 1.0), delta / (sd * math.sqrt(len(cur)))


def sic_ff49(sic3):
    """The Fama-French industry of a 3-digit SIC group: (short, name, every code agrees), or None."""
    from . import ff49
    got = collections.Counter(ff49.of_sic("%s%d" % (sic3, k)) for k in range(10))
    got.pop(None, None)
    if not got:
        return None
    (num, short, name), n = sorted(got.items(), key=lambda kv: (-kv[1], kv[0][0]))[0]
    return short, name, n == 10


def period_industry(lo, hi, as_of, sic3s=(), later=True, read=None, today=None):
    """The quarter's industries as known at its end: the industry funds ranked by size, the day-by-day path of the
    S&P 500 and of every fund a burst's industry ties to, and (only when `later`, i.e. not rewound) the Fama-French 49
    over the quarter, which were published about two months after it."""
    if read is None:
        from . import read
    from . import daygraph, ff49
    from .adapters import yahoo
    sic3s = sorted({s for s in sic3s if str(s).isdigit() and len(str(s)) == 3})
    cat, by_t = {}, {}
    for c in read.catalog(source="yahoo", limit=100000, as_of=as_of):
        t = moves.TICKER.search(c.get("title") or "")
        if t and (c.get("freq") or "").upper().startswith("D"):
            cat[c["series_id"]], by_t[t.group(1)] = c, c["series_id"]
    ties = {s: {"funds": daygraph.funds(s), "ff49": None} for s in sic3s}
    want = set(yahoo.INDUSTRY) | {"^GSPC"} | {f for t in ties.values() for f in t["funds"]}
    ids = sorted(by_t[t] for t in want if t in by_t)
    panel = read.panel_as_of(ids, as_of, max_points=moves.LOOKBACK + 140) if ids else {}
    funds, paths, drawn = [], {}, {}
    sp = None
    for t in sorted(want):
        sid = by_t.get(t)
        rows = sorted((d, float(x)) for d, x in (panel.get(sid) or {}).items()
                      if d <= hi and x is not None and math.isfinite(float(x)) and float(x) > 0)
        prev, cur = [r for r in rows if r[0] < lo], [r for r in rows if r[0] >= lo]
        if len(prev) < moves.MIN_HISTORY or len(cur) < 5 or (lo - prev[-1][0]).days > 10 or (hi - cur[-1][0]).days > 10:
            continue
        # the first point is the last close before the quarter, at 0: the base every later point is measured from
        paths[t] = [[prev[-1][0].isoformat(), 0.0]] + [[d.isoformat(), round(100.0 * (x / prev[-1][1] - 1.0), 3)]
                                                        for d, x in cur]
        got = _size(prev, cur, prev[-(moves.LOOKBACK + 1):])
        drawn[t] = {"title": yahoo.UNIVERSE.get(t), "change": got and got[0], "z": got and got[1],
                    "industry_fund": t in yahoo.INDUSTRY}
        if t == "^GSPC":
            sp = got and got[0]
        elif got and t in yahoo.INDUSTRY:
            funds.append({"ticker": t, "title": yahoo.INDUSTRY[t], "series_id": sid, "change": got[0], "z": got[1]})
    for f in funds:
        f["vs_market"] = None if sp is None else f["change"] - sp
    funds.sort(key=lambda r: (-abs(r["z"]), r["ticker"]))
    for s, t in ties.items():
        t["funds"] = [f for f in t["funds"] if f in paths]
        got = sic_ff49(s)
        t["ff49"] = got and {"short": got[0], "name": got[1], "every_code": got[2]}
    out = {"funds": funds, "market": sp, "paths": paths, "drawn": drawn, "ties": ties, "note": INDUSTRY_NOTE,
           "as_of": as_of.isoformat() if hasattr(as_of, "isoformat") else str(as_of), "later": None}
    if later:
        out["later"] = period_ff49(lo, hi, read=read, today=today)
        for t in ties.values():
            if t["ff49"]:
                t["ff49"].update((out["later"]["industries"] or {}).get(t["ff49"]["short"]) or {})
    return out


def period_ff49(lo, hi, read=None, today=None):
    """The 49 industries over the quarter as published later: compounded return and times usual, read as known now."""
    if read is None:
        from . import read
    from . import ff49
    today = today or capture.today_new_york()
    cat = {c["series_id"]: c for c in read.catalog(source="french", limit=100000)
           if str(c.get("source_code") or "").startswith(ff49.PREFIX)}
    empty = {"industries": {}, "basis": ff49.BASIS, "through": None}
    if not cat:
        return dict(empty, note="Kaiju does not hold the Fama-French daily industries")
    through = max((str(c.get("last_ref_date"))[:10] for c in cat.values() if c.get("last_ref_date")), default=None)
    empty["through"] = through
    if through is not None and through < lo.isoformat():
        return dict(empty, note="the Fama-French daily industries reach %s; this quarter is not published yet" % through)
    span = int((today - lo).days * 252 / 365) + moves.LOOKBACK + 60
    panel = read.panel_as_of(sorted(cat), today, max_points=max(span, 600))
    by_code = {str(c["source_code"]): sid for sid, c in cat.items()}
    out = {}
    for num, short, name, _r in ff49.table():
        v = panel.get(by_code.get(ff49.code(short)))
        if not v:
            continue
        lvl = ff49._index(sorted((d, float(x)) for d, x in v.items() if d <= hi and x is not None))
        prev, cur = [r for r in lvl if r[0] < lo], [r for r in lvl if r[0] >= lo]
        if len(prev) < moves.MIN_HISTORY or len(cur) < 5:
            continue
        got = _size(prev, cur, prev[-(moves.LOOKBACK + 1):])
        if got:
            out[short] = {"short": short, "name": name, "number": num, "return": got[0], "z": got[1],
                          "days": len(cur), "last": cur[-1][0].isoformat()}
    if not out:
        return dict(empty, note="no Fama-French industry has this quarter yet")
    part = through is not None and through < hi.isoformat()
    return dict(empty, industries=out, partial=part,
                note=("published through %s only, so the quarter is not complete" % through) if part else None)


# ---- links ----------------------------------------------------------------------------------------------------

def _cells(snap):
    return {m["cell"]: m for s in snap["stories"] for m in s["members"] if m["what"] == "burst"}


def _phrases(story):
    return {p for p in story["subject"] if len(p.split()) > 1}


def links(snap, other, how):
    """Links from a story of `snap` back to `other` (an earlier snapshot), each with its reason."""
    out = []
    theirs = _cells(other)
    for i, s in enumerate(snap["stories"]):
        for m in s["members"]:
            o = theirs.get(m.get("cell"))
            if o:
                gap = (_dt.date.fromisoformat(m["first_day"]) - _dt.date.fromisoformat(o["last_day"])).days
                kind = "still running" if how == "before" and gap <= 14 else "same notice and industry"
                out.append({"story": i, "to": other["quarter"], "why": kind, "detail": "%s, %s; last on %s" % (
                    m["sic_label"] or m["sic3"], (m["kind"] or "").replace("_", " "), o["last_day"]), "day": o["peak_day"]})
        mine = _phrases(s)
        for t in other["stories"]:
            same = sorted(a for a in mine for b in _phrases(t) if a == b)
            if same:
                day = next((m["peak_day"] for m in t["members"] if m["what"] == "burst"), None)
                out.append({"story": i, "to": other["quarter"], "why": "same words", "detail": ", ".join(same[:3]), "day": day})
    if how == "before":
        mine = {r["cik"]: r for r in snap["rare"] if r.get("cik")}
        for r in other["rare"]:
            m = mine.get(r.get("cik")) if r.get("cik") else None
            if m and (m["code"], m["doc_id"]) != (r["code"], r["doc_id"]):
                out.append({"story": None, "to": other["quarter"], "why": "same company", "day": r["day"], "detail": "%s: %s on %s, then %s on %s" % (
                    m["company"], (r["kind"] or "").replace("_", " "), r["day"], (m["kind"] or "").replace("_", " "), m["day"])})
    seen, uniq = set(), []
    for x in out:
        k = (x["story"], x["to"], x["why"], x["detail"])
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    return uniq


# ---- build ----------------------------------------------------------------------------------------------------

def _file_sig(p):
    if not os.path.exists(p):
        return None
    st = os.stat(p)
    return [st.st_size, st.st_mtime_ns]


def _stamp(q, end=None):
    """What a stored snapshot depends on: the rules, its last day, the skeleton files of `q` and of the quarters it is
    compared with and, while the quarter is young, the market files (they change every night; an old quarter's prices do not)."""
    _lo, hi = bounds(q)
    today = capture.today_new_york()
    end = end if end is not None else min(hi, today)
    qs = [q, shift(q, -1)] + [shift(q, -4 * k) for k in range(1, YEARS_BACK + 1)]
    base = os.path.dirname(textstore.root())
    text = os.path.join(base, "filing_text", "8k", q + ".parquet")
    return {
        "version": VERSION,
        "end": end.isoformat(),
        # whether the quarter's filing text is on disk, by size: reading a quarter touches its file's time (the least
        # recently used one goes first), so a time here would rebuild the quarter after every read
        "text": os.path.getsize(text) if os.path.exists(text) else None,
        "quarters": {qq: _file_sig(skeleton.quarter_path(qq)) for qq in qs},
        "market": dict({name: _file_sig(os.path.join(base, name)) for name in ("catalog.parquet", "retired.parquet")},
                       observations=moves.market_stamp(base)) if (today - hi).days < SETTLED_DAYS else None,
    }


def build(q, fetch=True, today=None, read=None):
    """Build one quarter's snapshot (without links)."""
    lo, hi = bounds(q)
    if not os.path.exists(skeleton.quarter_path(q)):
        raise answer.NotCovered("no US text is stored for %s" % q)
    today = today or capture.today_new_york()
    end = min(hi, today)
    if end < lo:
        raise answer.NotCovered("%s has not started" % q)
    as_of = skeleton.end_of_ny_day(end)
    daily = bursts.find_range(lo, end)
    eps = [_as_burst(e) for e in bursts.merge_episodes(daily)]
    # many companies' bursts first: one office's batch of notices must not push them out
    live = sorted((e for e in eps if not e["mechanical"]), key=lambda e: e["office"])[:TOP_STORIES]
    rare = rare_of(daily)
    for r in rare:
        r["ny_day"] = r.get("ny_day") or r["day"]
    answer.describe_all(live + rare, skeleton.rows, as_of, fetch=fetch)
    for e in live:
        e["filings"] = len(e["doc_ids"])
    stories = answer.merge_stories(live)
    sources, kinds = count_tables(q, as_of, fraction=((end - lo).days + 1) / ((hi - lo).days + 1))
    gaps = collections.Counter(x for d in daily for x in d.get("not_covered") or [])
    try:
        mv = period_moves(lo, end, read=read)
    except Exception as e:
        mv, sources = [], sources + [{"source": "market data", "error": str(e)[:120]}]
    return {"quarter": q, "from": lo.isoformat(), "to": end.isoformat(), "closed": end == hi, "as_of": as_of.isoformat(),
            "stamp": _stamp(q, end=end), "fetched": bool(fetch), "trading_days": len(daily), "tested": sum(d["tested"] for d in daily),
            "stories": stories, "mechanical": [e for e in eps if e["mechanical"]], "rare": rare, "sources": sources, "kinds": kinds,
            "moves": mv, "not_covered": {k: n for k, n in gaps.items()},
            "rule": "Unusual and public in the quarter. Links say that two things share something recorded, not that one caused the other."}


def load(q, allow_open_stale=False):
    """Load stored snapshot `q` when its stamp matches.

    When `allow_open_stale=True` and the snapshot is an open quarter of the
    current rule VERSION whose stamp moved only because a new day or nightly
    price landed, return it marked `stale=True` and `built_through=to` so the
    UI can show last night's snapshot immediately instead of `not built`.
    """
    try:
        with open(path(q), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        return None
    now, kept = _stamp(q), dict(s.get("stamp") or {})
    if "text" not in kept:
        now.pop("text", None)               # stored before the text was part of the stamp: judged as it was then
    if kept == now:
        return s
    if allow_open_stale and not s.get("closed") and (s.get("stamp") or {}).get("version") == VERSION and s.get("to"):
        return dict(s, stale=True, built_through=s.get("to"))
    return None


def get(q, fetch=True, force=False):
    """The stored snapshot, built when missing or out of date."""
    s = None if force else load(q)
    if s is not None and fetch and s.get("fetched") is False:
        s = None                            # built without fetching its text; asked for with it
    if s is None:
        s = json.loads(json.dumps(build(q, fetch=fetch), default=str))
        os.makedirs(root(), exist_ok=True)
        tmp = "%s.%d.%s.tmp" % (path(q), os.getpid(), uuid.uuid4().hex[:8])
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(s, f)
            os.replace(tmp, path(q))
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
    return s


def linked(q, build_others=False, fetch=True, snapshot=None):
    """A snapshot with its links to the quarter before and the same quarter a year before, where those are stored."""
    s = snapshot if snapshot is not None else get(q, fetch=fetch)
    out = dict(s, links=[], linked_to=[], not_linked=[])
    for other, how in ((shift(q, -1), "before"), (shift(q, -4), "year")):
        o = load(other)
        if o is None and build_others and os.path.exists(skeleton.quarter_path(other)):
            o = get(other, fetch=fetch)
        if o is None:
            out["not_linked"].append(other)
            continue
        out["linked_to"].append(other)
        out["links"] += links(s, o, how)
    return out


def year(y):
    """The four stored quarters of one year, side by side; quarters not built yet are named, never guessed."""
    qs = ["%sQ%d" % (int(y), k) for k in (1, 2, 3, 4)]
    have = {q: load(q) for q in qs}
    stories = []
    for q, s in have.items():
        for i, st in enumerate(s["stories"] if s else []):
            p = min(m["p"] for m in st["members"])
            stories.append({"quarter": q, "story": i, "subject": st["subject"], "p": p, "first": st["members"][0]})
    stories.sort(key=lambda r: (r["p"], r["quarter"]))
    return {"year": int(y), "quarters": {q: bool(s) for q, s in have.items()}, "stories": stories,
            "rare": sorted((r for s in have.values() if s for r in s["rare"]), key=lambda r: r["p"])[:TOP_RARE],
            "links": [l for q in qs if have[q] and load(shift(q, -1)) for l in links(have[q], load(shift(q, -1)), "before")]}


def due(quarters, built, fresh, open_q, cap=REFRESH_CAP):
    """Quarters a nightly refresh rebuilds, newest first: the open one always, then any stored snapshot gone out of
    date, then any never built; at most `cap`. `built` and `fresh` are sets of quarter names."""
    order = sorted((q for q in quarters if q >= FIRST_SHOWN), reverse=True)
    first = [q for q in order if q == open_q]
    stale = [q for q in order if q != open_q and q in built and q not in fresh]
    never = [q for q in order if q != open_q and q not in built]
    return (first + stale + never)[:cap]


def refresh(cap=REFRESH_CAP, fetch=True, log=print):
    """Rebuild what `due` names; one failure is logged and does not stop the rest. Returns the quarters rebuilt."""
    qs = skeleton.available_quarters()
    built = {q for q in qs if os.path.exists(path(q))}
    fresh = {q for q in built if load(q) is not None}
    today = capture.today_new_york()
    open_q = "%dQ%d" % (today.year, (today.month - 1) // 3 + 1)
    done = []
    for q in due(qs, built, fresh, open_q, cap):
        t = _dt.datetime.now()
        try:
            s = get(q, fetch=fetch, force=True)
        except Exception as e:                                    # keep going: the next quarter may build
            log("%s: FAILED %s" % (q, str(e)[:200]))
            continue
        done.append(q)
        log("%s: %d stories, %d rare, %.0f s" % (q, len(s["stories"]), len(s["rare"]), (_dt.datetime.now() - t).total_seconds()))
    return done


def main(argv):
    if argv and argv[0] == "refresh":
        cap = int(argv[argv.index("--cap") + 1]) if "--cap" in argv else REFRESH_CAP
        done = refresh(cap=cap, log=lambda m: print(m, flush=True))
        print("refreshed %d quarter%s" % (len(done), "" if len(done) == 1 else "s"), flush=True)
        return 0
    if len(argv) < 2 or argv[0] != "build":
        print(__doc__)
        return 2
    for q in [a for a in argv[1:] if not a.startswith("--")]:
        t = _dt.datetime.now()
        s = get(q, fetch="--no-text" not in argv, force="--force" in argv)
        print("%s: %d stories, %d rare, %d market moves, %.0f s" % (q, len(s["stories"]), len(s["rare"]), len(s["moves"]),
                                                                    (_dt.datetime.now() - t).total_seconds()), flush=True)
    return 0


_orig_period_industry = period_industry


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
