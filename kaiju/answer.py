"""What happened around a date, from the skeleton, the burst finder and the words of the filings.

`answer(day)` runs the burst finder for a New York date, describes the strongest findings with the filings' own
words, and merges findings that are about one thing (the same phrase in five industries is one story). Nothing
published after `as_of` is used. No cause is claimed: a finding is "unusual and public by then".

Ranking is fixed before any test: by the finding's p-value, smallest first; a story takes its strongest member's
place. Mechanical findings are listed apart, never ranked. Pure ASCII by project convention.
"""
import datetime as _dt
import json
import threading

from . import contrast, filing_text, textstore
from .skeleton import OFFICE_SOURCES as _OFFICE

N_DESCRIBE = 12             # findings described with text; more would not be read
N_ORDINARY = 150
MIN_ORDINARY = 20
LOOKBACK_DAYS = 90          # calendar days of ordinary filings before the window
GUARD_DAYS = 14             # the fortnight before the window is left out: a story already running is not "ordinary"


def _date(x):
    return x if isinstance(x, _dt.date) and not isinstance(x, _dt.datetime) else _dt.date.fromisoformat(str(x)[:10])


def end_of_day(day):
    from .textsources.fed import end_of_day as e
    return e(_date(day))


def _docs(doc_ids, as_of):
    """Title, link, company and summary of documents, as they stood at `as_of`."""
    if not doc_ids:
        return {}
    con = textstore.view(as_of, events=False)
    rows = con.execute("SELECT doc_id, source, title, url, published_at, meta FROM (SELECT * FROM raw_documents "
                       "WHERE doc_id IN (SELECT unnest(?::VARCHAR[])) QUALIFY %s) "
                       "WHERE published_at <= (SELECT t FROM asof_t)" % textstore.DOC_LATEST, [sorted(doc_ids)]).fetchall()
    textstore.done(con)       # and its read lock
    out = {}
    for d, source, title, url, pub, meta in rows:
        m = json.loads(meta or "{}")
        out[d] = {"source": source, "title": title, "url": url, "published_at": pub.isoformat(),
                  "company": m.get("company") or m.get("firm") or m.get("sponsor"), "cik": m.get("cik"),
                  "summary": m.get("abstract") or m.get("summary") or m.get("teaser")}
    return out


def _texts(rows, meta, fetch, edgar_limit):
    """Filing text for SEC rows; title and summary for every other source. Every row is read in one go: a quarter
    file is one large read however many filings are taken from it."""
    rows = list({r["doc_id"]: r for r in rows}.values())
    sec = [dict(r, cik=r.get("cik") or (meta.get(r["doc_id"]) or {}).get("cik")) for r in rows if r["source"] == "sec_8k"]
    out, missing = filing_text.texts(sec, edgar_limit=edgar_limit, fetch=fetch) if sec else ({}, {})
    for r in rows:
        if r["source"] != "sec_8k":
            m = meta.get(r["doc_id"])
            if m:
                out[r["doc_id"]] = "%s. %s" % (m["title"] or "", m["summary"] or "")
            else:
                missing[r["doc_id"]] = "no stored text"
    return out, missing


def _ordinary(sk, ep, as_of):
    """Filings of the same cell before the window; of the same code in any industry when the cell is too quiet."""
    first = _date(ep["window"][0])
    rows = sk(first - _dt.timedelta(days=GUARD_DAYS + LOOKBACK_DAYS), first - _dt.timedelta(days=GUARD_DAYS + 1), as_of,
              code_system=ep["code_system"], code=ep["code"])
    cell = [r for r in rows if r.get("cell") == ep.get("cell")] if ep.get("cell") else []
    use, what = (cell, "same industry and code") if len(cell) >= MIN_ORDINARY else (rows, "same code, all industries")
    use = sorted(use, key=lambda r: (str(r["published_at"]), r["doc_id"]), reverse=True)
    seen, out = set(ep["doc_ids"]), []
    for r in use:
        if r["doc_id"] not in seen:
            seen.add(r["doc_id"])
            out.append(r)
        if len(out) >= N_ORDINARY:
            break
    return out, what


def _quotes_single(item, text, m):
    quotes = []
    for s in contrast.sentences(text):
        if 60 <= len(s) <= 420 and not contrast.BOILER.search(s) and not s.lower().startswith("item "):
            quotes.append({"doc_id": item["doc_id"], "company": m.get("company") or item.get("company"),
                           "published_at": m.get("published_at"), "url": m.get("url"), "quote": s})
        if len(quotes) == 2:
            break
    return quotes


def describe_all(findings, sk, as_of, fetch=True, edgar_limit=60):
    """Give every finding its `about`: a burst its phrases and quotes, a single filing its title and opening."""
    plan, rows = [], []
    for f in findings:
        if f["what"] == "burst":
            first, last = _date(f["window"][0]), _date(f["window"][1])
            mine = {r["doc_id"]: r for r in sk(first, last, as_of, code_system=f["code_system"], code=f["code"],
                                               doc_ids=set(f["doc_ids"]))}
            ordinary, what = _ordinary(sk, f, as_of)
            ordinary = {r["doc_id"]: r for r in ordinary}
            plan.append((f, mine, ordinary, what))
            rows += list(mine.values()) + list(ordinary.values())
        else:
            r = {"doc_id": f["doc_id"], "source": f.get("source") or "sec_8k", "ny_day": f["ny_day"], "cik": f.get("cik")}
            plan.append((f, {r["doc_id"]: r}, {}, None))
            rows.append(r)
    meta = _docs({r["doc_id"] for r in rows}, as_of)
    must = {d for f, mine, _o, _w in plan for d in mine}
    text, miss = _texts([r for r in rows if r["doc_id"] in must], meta, fetch, edgar_limit)
    more, _ = _texts([r for r in rows if r["doc_id"] not in must], meta, fetch, 0)      # ordinary ones: no EDGAR calls
    text.update(more)
    for f, mine, ordinary, what in plan:
        lost = [miss[d] for d in mine if d in miss]
        if f["what"] == "burst":
            about = contrast.describe({d: text[d] for d in mine if d in text}, {d: text[d] for d in ordinary if d in text}, meta)
            about["compared_with"] = what
            for qu in about["quotes"]:              # an agency's document names no company: show the office
                qu["company"] = qu["company"] or (mine.get(qu["doc_id"]) or {}).get("company")
        else:
            m = meta.get(f["doc_id"]) or {}
            about = {"title": m.get("title"), "url": m.get("url"), "published_at": m.get("published_at"),
                     "quotes": _quotes_single(f, text.get(f["doc_id"]), m)}
        about.update(not_read=len(lost), not_read_reasons=sorted(set(lost))[:3])
        f["about"] = about


def _subject(f):
    ph = (f.get("about") or {}).get("phrases") or []
    return [p["phrase"] for p in ph[:3] if p["in_group"] >= 0.25 * max(1, p["of_group"]) and p["in_ordinary"] <= 0.05 * max(1, p["of_ordinary"])]


def merge_stories(findings):
    """Findings whose leading phrases name the same thing become one story, in the strongest one's place."""
    stories = []
    for f in findings:
        mine = _subject(f)
        for s in stories:
            if mine and any(len(a.split()) > 1 and a in b or len(b.split()) > 1 and b in a for a in mine for b in s["subject"]):
                s["members"].append(f)
                s["subject"] = list(dict.fromkeys(s["subject"] + mine))[:6]
                break
        else:
            stories.append({"subject": mine, "members": [f]})
    return stories


class NotCovered(ValueError):
    """The date is outside what the skeleton holds."""


_CACHE, _CACHE_MAX = {}, 64
_CACHE_LOCK = threading.Lock()


def _stamp():
    """Changes whenever documents, skeleton, market data, or readings change, so a cached answer is never stale."""
    import glob
    import os
    base = os.path.dirname(textstore.root())
    paths = (
        os.path.join(textstore.root(), "documents"),
        os.path.join(base, "skeleton", "codes"),
        os.path.join(base, "catalog.parquet"),
        os.path.join(base, "retired.parquet"),
        os.path.join(base, "readings"),
    )
    out = [os.stat(p).st_mtime_ns if os.path.exists(p) else 0 for p in paths]
    rfiles = sorted(glob.glob(os.path.join(base, "readings", "*", "*.parquet")))
    out.append((len(rfiles), max((os.stat(p).st_mtime_ns for p in rfiles), default=0)))
    # the filing text and the 8-K reader's scores: a folder's time moves when a file is added, replaced or removed,
    # so a day first read without its text is read again once the text (or a reading) arrives
    text_dirs = [os.path.join(textstore.root(), "cache", "sec"), os.path.join(base, "filing_text", "8k")]
    text_dirs += sorted(glob.glob(os.path.join(base, "laya", "8k", "*")))
    out.append(tuple(os.stat(p).st_mtime_ns if os.path.isdir(p) else 0 for p in text_dirs))
    from . import moves
    out.append(tuple(moves.market_stamp(base)))
    return tuple(out)


def cached(day, as_of=None, top=5, include_moves=True):
    """`answer`, remembered while the store is unchanged. A date `as_of` (a rewound session) means its end."""
    day = _date(day)
    from . import coverage
    why = coverage.refuse(day)
    if why:
        raise NotCovered(why)
    if as_of is not None and not isinstance(as_of, _dt.datetime):
        as_of = end_of_day(as_of)
    as_of = min(x for x in (as_of, end_of_day(day)) if x is not None)
    key = (day, as_of, top, _stamp())
    with _CACHE_LOCK:
        out = _CACHE.get(key)
    if out is None:
        out = answer(day, as_of=as_of, top=top)
        try:
            out["gaps"] = coverage.gaps_on(day)
        except Exception as e:              # the answer stands without the coverage line
            out["gaps"], out["gaps_note"] = [], str(e)[:120]
        try:
            from . import readings
            readings.attach(out)
        except Exception as e:              # the readings are an extra; the answer stands without them
            out["readings_note"] = str(e)[:120]
        with _CACHE_LOCK:                   # the server reads days on several threads at once
            while len(_CACHE) >= _CACHE_MAX:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[key] = out
    if include_moves and "moves" not in out:
        try:
            from . import moves
            out["moves"] = moves.moves(day, as_of=as_of)
        except Exception as e:              # no market store (a text-only copy) must not hide the documents
            out["moves"] = {"day": None, "moves": [], "looked_at": 0, "note": "market data could not be read: %s" % str(e)[:120]}
    return out


_orig_cached = cached


def _market_date(as_of, close_tz="America/New_York", close_hm=(16, 15)):
    """The last date whose daily bar was finished at `as_of` (US close: 16:15 New York)."""
    from . import moves
    return moves.bar_date(as_of, close_tz=close_tz, close_hm=close_hm)


def answer(day, as_of=None, top=5, fetch=True, finder=None, skeleton=None):
    """The answer page's data. `finder` and `skeleton` can be passed in (tests)."""
    if finder is None:
        from . import bursts
        finder = bursts.find
    if skeleton is None:
        from . import skeleton as _sk
        skeleton = _sk.rows
    day = _date(day)
    as_of = as_of or end_of_day(day)
    found, sk = finder(day, as_of=as_of), skeleton
    pool = found.get("candidates") or found["episodes"]           # near-misses too, each marked not significant
    live = [dict(e, what="burst", office=e.get("source") in _OFFICE) for e in pool if not e.get("mechanical")]
    rare = [dict(r, what="rare") for r in found.get("rare") or []]
    # many companies' bursts and rare filings first; one office's batch of notices after them
    ranked = sorted(live + rare, key=lambda f: (bool(f.get("office")), f["p"], f["what"], str(f.get("code")), str(f.get("cell") or f.get("doc_id"))))
    # every rare filing is described too: near-miss bursts must not push them out of the day reader's lines (they did)
    chosen = ranked[:N_DESCRIBE] + [f for f in ranked[N_DESCRIBE:] if f["what"] == "rare"]
    describe_all(chosen, sk, as_of, fetch=fetch)
    stories = merge_stories(chosen)
    return {"day": day.isoformat(), "as_of": as_of.isoformat(), "significant": any(e.get("significant") and not e["office"] for e in live),
            "stories": stories[:top], "more": max(0, len(stories) - top), "undescribed": max(0, len(ranked) - len(chosen)),
            "mechanical": [e for e in pool if e.get("mechanical")], "tested": found.get("tested"),
            "note": found.get("note") or "", "not_covered": found.get("not_covered") or [],
            "rule": "Unusual and public by the date shown. Not a claim about causes."}
