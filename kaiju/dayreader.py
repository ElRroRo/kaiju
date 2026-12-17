"""What one day's US documents say that the past did not: phrases shared by separate publishers, and official releases.

The burst finder counts codes, so it cannot see one agency act that a few companies answer in free-form items. This
reader counts words instead. Its units are companies (the day's 8-K text, near-copies counted once), and publishers'
offices (Federal Reserve, Treasury, FDIC and FDA releases; one unit per DOJ office and per Federal Register agency, so a
batch of templated notices is one voice). A phrase is a candidate when at least three units use it, or a company and
the Fed, the Treasury, the FDIC or the FDA do. Its expected count is the day's number of units times its document rate in the
past: 8-Ks of trading days -25 to -4, the previous quarter, the same quarter a year earlier (the highest of the three),
and the publisher's own past year. Everyday wording (over 2% of any reference) is dropped. The score is the Poisson
deviance k*ln(k/mu) - (k - mu) with mu never under 0.25. Phrases used by the same units are one story.

The day's few top-level official releases are listed too, by a fixed order of kinds and by how many companies repeat
their new wording that day. `lines` puts both beside the code bursts and the rare filings in one fixed order. Nothing published after `as_of` is
used. No model, no randomness: samples are ordered by a hash of the document id. Pure ASCII by project convention.
"""
import collections
import datetime as _dt
import hashlib
import json
import math
import os
import re
import sys
import threading

import duckdb

from . import answer, bursts, contrast, filing_text, plaw, quarter, skeleton, smallgroup, textstore

CHARS = 12000                   # the first part of a filing: the news, not a 400-page exhibit
REF_N = 2000
RECENT_N, RECENT_FROM, RECENT_TO = 800, 25, 4        # trading days before the day; the last three may be the story itself
MAX_RATE = 0.02
MAX_PRESS_RATE = 0.05
MIN_LIFT = 10.0                 # earnings seasons triple everyday wording; a story multiplies it
MU_FLOOR = 0.25
THRESHOLD = 25.0                # 60 calm days of 2013 Q2, 2017 Q2 and 2019 Q3: 4 alarms, one of them real (0.7 a fortnight)
AUTHORITY = ("fed_press", "treasury_press", "fdic_press", "fda_press")
PRESS = AUTHORITY + ("doj_press", "federal_register")
PHRASES = contrast.phrases.__wrapped__               # no cache: thousands of texts a call
SLOTS = {"phrase": 2, "burst": 2, "release": 3}       # lines a day's answer gives each reader; rare filings take the rest
RARE_FIRST, READ = 3, 1      # in what is left: the 3 rarest codes, then the filing read as most serious (kaiju.laya8k), then codes
                             # again (2 read lines added nothing on development and the second was serious 3 times in 16: a reviewer, 4 Dec)
SMALL_MAX, GROUP = 40, 1     # small-group candidates kept a day; lines for the best of them, after the releases (smallgroup.BAR)
LINES = 10
MENTIONS = 5    # below the ten, apart from them: the next companies in the read order (owner, 6 December 2026: "must
                # read 10, honorable mention 5"). On the 8 days where the read line decides, the student read order
                # (kaiju-distill-1) places the event company 2, 22, 2, 162, 4, 11, 1, 1: the ten catch 3, the five 2 more.
# the order of kinds is a judgement made before the second blind test: acts first, remarks and routine last
ORDER = {("fed_press", "monetary"): 0, ("fed_press", "banking_regulation"): 0, ("fed_press", "enforcement"): 1, ("fed_press", "orders"): 2,
         ("treasury_press", "press_release"): 1, ("federal_register", "Presidential Document"): 1.5, ("doj_press", "press_release"): 1.5,
         ("fda_press", "roundup"): 4}
# Acts a press collector leaves to another section of the store: the Fed's own decision (its statements are kept as
# `fed_text`, so `fed_press` skips them). They are listed, never counted as anyone's wording.
POLICY = {"fed_text": ("fomc_statement", "monetary_release")}
ORDER.update({("fed_text", "fomc_statement"): 0, ("fed_text", "monetary_release"): 0})
# December 2026 (event finding, slice 2): official acts the store held and no reader read. Signed laws (govinfo PLAW,
# dated the day of signing) and bank failures are listed like the Fed's statements; the DOJ's national divisions and
# the Federal Register's significant rules were stored as wording already and are now admitted to the release lines.
# Their order was set by kind, authority and scale before any test of it; the order of the kinds above is unchanged.
POLICY.update({"fdic_failures": ("bank_failure",), "govinfo": ("PLAW",)})
ORDER.update({("govinfo", "PLAW"): 1, ("federal_register", "Rule"): 2, ("federal_register", "Proposed Rule"): 2.25})
# Round 2: a signed law's length (GovInfo pages, kaiju/plaw.py). On 18 December 2015 thirteen laws tied at tier 1 and
# two of 2 and 3 pages took the lines from the 888-page omnibus that repealed the crude-oil export ban; on 16 July 2014
# a land-into-trust act took Treasury's line on the Russia sanctions. Under LAW_PAGES a law waits 3 tiers.
LAW_PAGES = 20
DOJ_DIVISIONS = ("Antitrust Division",)                          # with the Attorney General's offices: 1.5
DOJ_NATIONAL = ("Criminal Division", "Civil Division", "Tax Division", "Environment and Natural Resources Division",
                "Energy and Natural Resources Division", "National Security Division (NSD)", "National Fraud Enforcement Division")
DOJ_SECTIONS = ("ENRD - ",)                                      # sections filed without their division: 2.0
FAILURE_ORDER = ((1_000_000, 0.5), (100_000, 1.5), (0, 2.5))     # a bank failure by assets in thousands: $1B+, $100M+, smaller
# routine in the new kinds only (+3, like ROUTINE): one person's case, a ceremonial law, an annual renewal or permit
CASE = re.compile(r"\b(?:sentenced|pleads? guilty|pleaded guilty|convicts?|convicted|indicted|arrested|charged|extradited)\b", re.I)
SCALE = re.compile(r"\b(?:billion|bank|banks|corp|corporation|inc|llc|plc|company|companies|firms|manufacturers|"
                   r"price[- ]fixing|cartel|antitrust|bid[- ]rigging|merger|acquisition)\b", re.I)
CEREMONY = re.compile(r"post office|postal service|to designate|designating|to rename|renaming|commemorative coin|gold medal|"
                      r"memorial|heritage area", re.I)                       # naming laws and rules
RENEWAL = re.compile(r"continuation of the national emergency|marine mammals|migratory bird|incidental take", re.I)  # every year
SAME_KIND = 2                                                    # release lines from one new kind, while others wait
NEW_KINDS = {("govinfo", "PLAW"), ("fdic_failures", "bank_failure"), ("federal_register", "Rule"), ("federal_register", "Proposed Rule")}
ORDER_BY_SOURCE = {"fdic_press": 1, "fda_press": 1.25}            # FDA: fixed before any test, after the money authorities' acts
ROUTINE = re.compile(r"auction|refunding|minutes of|meeting of the|fed challenge|readout|daily treasury|approval of (?:application|proposal)|"
                     r"announces approval|capital data|\b(?:day|week|month)\b(?:,? \d{4})?$|testif|testimony|remarks|term deposits|discount rate action|"
                     r"facebook|advisory council|schedule for|excerpts|designation of|travel", re.I)
DOJ_TOP = ("Office of the Attorney General", "Office of the Deputy Attorney General", "Office of the Associate Attorney General")


def root():
    return os.path.join(os.path.dirname(textstore.root()), "phrases")


def _md5(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()


_REF_LOCK = threading.Lock()
_REF_CACHE = {}
_PRESS_LOCKS = {}
_PRESS_VALID_CACHE = {}
_PRESS_VER = b"1"


def reference(q, fetch=True):
    """(filings, {phrase: filings that use it}) for a fixed sample of a quarter's 8-Ks; None when its text cannot be had.
    Phrases of a single filing are not kept. Stored in <data>/phrases/<q>.parquet; built once (about 15 s)."""
    path = os.path.join(root(), q + ".parquet")
    if not os.path.exists(path):
        f = filing_text.quarter_file(q, fetch=fetch)
        if not f:
            return None
        con = duckdb.connect()
        con.execute("SET memory_limit='1GB'")
        rows = con.execute("SELECT left(text, %d) FROM read_parquet(?) WHERE status = 'ok' AND text IS NOT NULL "
                           "ORDER BY md5(accession) LIMIT %d" % (CHARS, REF_N), [f]).fetchall()
        con.close()
        c = collections.Counter()
        for (t,) in rows:
            c.update(PHRASES(t))
        import pyarrow as pa
        import pyarrow.parquet as pq
        ph = sorted(p for p, n in c.items() if n >= 2)
        os.makedirs(root(), exist_ok=True)
        tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
        pq.write_table(pa.table({"phrase": ph, "n": pa.array([c[p] for p in ph], pa.int32()), "filings": pa.array([len(rows)] * len(ph), pa.int32())}), tmp)
        os.replace(tmp, path)
    apath = os.path.abspath(path)
    st = os.stat(apath)
    key = (apath, st.st_mtime_ns, st.st_size)
    with _REF_LOCK:
        hit = _REF_CACHE.get(key)
    if hit is not None:
        return hit
    import pyarrow.parquet as pq
    tbl = pq.read_table(apath, columns=["phrase", "n", "filings"])
    if tbl.num_rows == 0:
        res = None
    else:
        n = int(tbl["filings"][0].as_py())
        d = dict(zip(tbl["phrase"].to_pylist(), tbl["n"].to_pylist()))
        res = (n, d) if n else None
    with _REF_LOCK:
        if len(_REF_CACHE) >= 32:
            _REF_CACHE.pop(next(iter(_REF_CACHE)))
        _REF_CACHE[key] = res
    return res


def before(day, n):
    """The n-th US trading day before `day`."""
    while n:
        day -= _dt.timedelta(days=1)
        n -= bursts.is_trading_day(day)
    return day


def _sec_texts(rows, fetch):
    out, _ = filing_text.texts(rows, edgar_limit=60 if fetch else 0, fetch=fetch)
    return {d: t[:CHARS] for d, t in out.items()}


def _press(lo, hi, as_of):
    """Official documents in (lo, hi], as they stood at `as_of`."""
    if not textstore._has("documents"):
        return []
    T = textstore._ts(as_of) or textstore._now()
    con = textstore.connect()
    try:
        con.execute("SET TimeZone='UTC'")
        con.execute("SET memory_limit='2GB'")
        rows = con.execute(
            "SELECT doc_id, source, kind, title, meta, url, published_at FROM ("
            "SELECT doc_id, source, kind, title, meta, url, published_at, recorded_at, content_hash "
            "FROM read_parquet(?, union_by_name=true) "
            "WHERE published_at > ? AND published_at <= ? AND source IN (SELECT unnest(?::VARCHAR[])) "
            "QUALIFY %s) WHERE published_at <= ? ORDER BY doc_id" % textstore.DOC_LATEST,
            [textstore._glob("documents"), lo, hi, list(PRESS), T]).fetchall()
    finally:
        textstore.done(con)       # and its read lock
    out = []
    for d, s, k, title, meta, url, pub in rows:
        m = json.loads(meta or "{}")
        if s == "federal_register":
            ag = m.get("agencies") or []
            office = (ag[-1].get("name") if isinstance(ag[-1], dict) else str(ag[-1])) if ag else d
        elif s == "doj_press":
            office = (m.get("components") or [d])[0]
        else:
            office = d
        out.append({"doc_id": d, "source": s, "kind": k, "title": title or "", "url": url, "published_at": pub.isoformat(), "office": str(office),
                    "offices": len(m.get("components") or []), "components": m.get("components") or [],
                    "significant": str(m.get("significant")).lower() in ("true", "1"),
                    "text": "%s. %s" % (title or "", m.get("abstract") or m.get("summary") or m.get("teaser") or "")})
    return out


_orig_press = _press


def _docs_files():
    d = os.path.join(textstore.root(), "documents")
    if not os.path.isdir(d):
        return []
    out = []
    with os.scandir(d) as it:
        for e in it:
            if e.name.endswith(".parquet"):
                out.append((e.path, e.stat().st_mtime_ns))
    return out


def _press_texts_ranges(ranges, as_of_t):
    """[(source, text)] for press docs in any (lo, hi] range with published_at <= as_of_t."""
    if not ranges or not textstore._has("documents"):
        return []
    conds, args = [], [textstore._glob("documents")]
    for rlo, rhi in ranges:
        conds.append("(published_at > ? AND published_at <= ?)")
        args += [rlo, rhi]
    args += [list(PRESS), as_of_t]
    con = textstore.connect()
    try:
        con.execute("SET TimeZone='UTC'")
        con.execute("SET memory_limit='2GB'")
        rows = con.execute(
            "SELECT source, title, meta FROM ("
            "SELECT doc_id, source, title, meta, published_at, recorded_at, content_hash "
            "FROM read_parquet(?, union_by_name=true) "
            "WHERE (%s) AND source IN (SELECT unnest(?::VARCHAR[])) "
            "QUALIFY %s) WHERE published_at <= ?" % (" OR ".join(conds), textstore.DOC_LATEST),
            args).fetchall()
    finally:
        textstore.done(con)
    out = []
    for s, title, meta in rows:
        m = json.loads(meta or "{}") if meta else {}
        out.append((s, "%s. %s" % (title or "", m.get("abstract") or m.get("summary") or m.get("teaser") or "")))
    return out


def _month_partition(lo_t, hi_t):
    """Partition (lo_t, hi_t] into complete UTC calendar months and at most two boundary ranges."""
    if lo_t >= hi_t:
        return [], []
    y, m = lo_t.year, lo_t.month
    first_start = _dt.datetime(y, m, 1, tzinfo=_dt.timezone.utc)
    if lo_t > first_start:
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    months = []
    while True:
        m_lo = _dt.datetime(y, m, 1, tzinfo=_dt.timezone.utc)
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        m_hi = _dt.datetime(ny, nm, 1, tzinfo=_dt.timezone.utc)
        if m_hi > hi_t:
            break
        months.append(("%04d-%02d" % (y, m), m_lo, m_hi))
        y, m = ny, nm
    if not months:
        return [], [(lo_t, hi_t)]
    rem = []
    if lo_t < months[0][1]:
        rem.append((lo_t, months[0][1]))
    if months[-1][2] < hi_t:
        rem.append((months[-1][2], hi_t))
    return months, rem


def _press_month_lock(ym):
    with _REF_LOCK:
        return _PRESS_LOCKS.setdefault(ym, threading.Lock())


def _press_month_valid(path, m_lo, m_hi, doc_files):
    if not os.path.exists(path):
        return False
    docs_count = len(doc_files)
    docs_max = max((mt for _, mt in doc_files), default=0)
    ckey = (os.path.abspath(path), docs_count, docs_max)
    with _REF_LOCK:
        if _PRESS_VALID_CACHE.get(ckey):
            return True
    import pyarrow.parquet as pq
    try:
        meta = pq.read_metadata(path).metadata or {}
        if meta.get(b"kaiju_press_ver") != _PRESS_VER:
            return False
        saved_count = int(meta.get(b"kaiju_docs_count", b"-1"))
        saved_mtime = int(meta.get(b"kaiju_docs_mtime_ns", b"-1"))
    except Exception:
        return False
    if docs_count < saved_count or saved_mtime < 0:
        return False
    newer = [p for p, mt in doc_files if mt > saved_mtime]
    if newer:
        con = textstore.connect()
        try:
            con.execute("SET TimeZone='UTC'")
            hit = con.execute(
                "SELECT 1 FROM read_parquet(?, union_by_name=true) "
                "WHERE source IN (SELECT unnest(?::VARCHAR[])) AND published_at > ? AND published_at <= ? LIMIT 1",
                [newer, list(PRESS), m_lo, m_hi]).fetchone()
        finally:
            textstore.done(con)
        if hit is not None:
            return False
    with _REF_LOCK:
        if len(_PRESS_VALID_CACHE) >= 256:
            _PRESS_VALID_CACHE.clear()
        _PRESS_VALID_CACHE[ckey] = True
    return True


def _ensure_press_month(ym, m_lo, m_hi, doc_files):
    """Ensure `<data>/phrases/press_<YYYY-MM>.parquet` is built and valid; returns its path or None if unwritable."""
    path = os.path.join(root(), "press_%s.parquet" % ym)
    if _press_month_valid(path, m_lo, m_hi, doc_files):
        return path
    with _press_month_lock(ym):
        if _press_month_valid(path, m_lo, m_hi, doc_files):
            return path
        rows = _press_texts_ranges([(m_lo, m_hi)], m_hi)
        np_m = collections.Counter()
        cnt = collections.Counter()
        for s, txt in rows:
            np_m[s] += 1
            for ph in PHRASES(txt):
                cnt[(s, ph)] += 1
        import pyarrow as pa
        import pyarrow.parquet as pq
        sources, phrases, ns = [], [], []
        for s, n_doc in sorted(np_m.items()):
            sources.append(s)
            phrases.append("")
            ns.append(n_doc)
        for (s, ph), n_ph in sorted(cnt.items()):
            sources.append(s)
            phrases.append(ph)
            ns.append(n_ph)
        docs_count = len(doc_files)
        docs_max = max((mt for _, mt in doc_files), default=0)
        schema = pa.schema([("source", pa.string()), ("phrase", pa.string()), ("n", pa.int32())], metadata={
            b"kaiju_press_ver": _PRESS_VER,
            b"kaiju_docs_count": str(docs_count).encode(),
            b"kaiju_docs_mtime_ns": str(docs_max).encode(),
        })
        tbl = pa.table({"source": pa.array(sources, pa.string()), "phrase": pa.array(phrases, pa.string()),
                        "n": pa.array(ns, pa.int32())}, schema=schema)
        try:
            os.makedirs(root(), exist_ok=True)
            tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
            pq.write_table(tbl, tmp)
            os.replace(tmp, path)
        except OSError:
            return None
        ckey = (os.path.abspath(path), docs_count, docs_max)
        with _REF_LOCK:
            _PRESS_VALID_CACHE[ckey] = True
        return path


def _old_press_counts(lo, hi, as_of, ask, cand_keys, multi):
    """(np_, dfp, dfnew) over official press docs in (lo, min(hi, as_of)] using monthly phrase caches."""
    np_ = collections.Counter()
    dfp = collections.defaultdict(collections.Counter)
    dfnew = collections.defaultdict(collections.Counter)
    lo_t = textstore._ts(lo)
    hi_t = min(textstore._ts(hi), textstore._ts(as_of) or textstore._now())
    if lo_t >= hi_t or not textstore._has("documents"):
        return np_, dfp, dfnew
    months, rem = _month_partition(lo_t, hi_t)
    doc_files = _docs_files() if months else []
    cached_paths = []
    for ym, m_lo, m_hi in months:
        p = _ensure_press_month(ym, m_lo, m_hi, doc_files)
        if p is not None:
            cached_paths.append(p)
        else:
            rem.append((m_lo, m_hi))
    if cached_paths:
        import pyarrow as pa
        want = sorted(set(cand_keys) | set(multi))
        con = duckdb.connect()
        try:
            con.execute("SET memory_limit='1GB'")
            if want:
                con.register("_want_p", pa.table({"phrase": pa.array(want, pa.string())}))
                qrows = con.execute(
                    "SELECT source, phrase, CAST(sum(n) AS BIGINT) FROM read_parquet(?) "
                    "WHERE phrase = '' OR phrase IN (SELECT phrase FROM _want_p) GROUP BY 1, 2",
                    [cached_paths]).fetchall()
            else:
                qrows = con.execute(
                    "SELECT source, phrase, CAST(sum(n) AS BIGINT) FROM read_parquet(?) "
                    "WHERE phrase = '' GROUP BY 1, 2",
                    [cached_paths]).fetchall()
        finally:
            con.close()
        for s, ph, cnt in qrows:
            cnt = int(cnt)
            if ph == "":
                np_[s] += cnt
            else:
                if ph in cand_keys:
                    dfp[s][ph] += cnt
                if ph in multi:
                    dfnew[s][ph] += cnt
    if rem:
        for s, txt in _press_texts_ranges(rem, hi_t):
            np_[s] += 1
            got = contrast.present(txt, ask)
            dfp[s].update(got & cand_keys)
            dfnew[s].update(got & multi)
    return np_, dfp, dfnew


def _address(url):
    """A Board address without its scheme of the year: a statement is kept under two of them."""
    from .textsources import fed
    return re.sub(r"[^0-9a-z]", "", fed.slug_for(url or "").lower())


def _policy(lo, hi, as_of, press=()):
    """Official acts in (lo, hi] that no press collector holds (`POLICY`), shaped like press documents but with no office.
    One that `press` already has at the same address is left out, or the day would list it twice."""
    if not textstore._has("documents"):
        return []
    have = {_address(p["url"]) for p in press if p["source"] == "fed_press"}
    T = textstore._ts(as_of) or textstore._now()
    con = textstore.connect()
    try:
        con.execute("SET TimeZone='UTC'")
        con.execute("SET memory_limit='1GB'")
        rows = con.execute(
            "SELECT doc_id, source, kind, title, meta, url, published_at FROM ("
            "SELECT doc_id, source, kind, title, meta, url, published_at, recorded_at, content_hash "
            "FROM read_parquet(?, union_by_name=true) "
            "WHERE published_at > ? AND published_at <= ? AND source IN (SELECT unnest(?::VARCHAR[])) "
            "QUALIFY %s) WHERE published_at <= ? ORDER BY doc_id" % textstore.DOC_LATEST,
            [textstore._glob("documents"), lo, hi, list(POLICY), T]).fetchall()
    finally:
        textstore.done(con)       # and its read lock
    out = []
    for d, s, k, title, meta, url, pub in rows:
        if k not in POLICY[s] or (s == "fed_text" and _address(url) in have):
            continue
        m = json.loads(meta or "{}") if s != "fed_text" else {}
        try:
            assets = int(float(m.get("assets_thousands") or 0))
        except (TypeError, ValueError):
            assets = 0
        body = _fed_body(d) if s == "fed_text" else (m.get("summary") or "")
        out.append({"doc_id": d, "source": s, "kind": k, "title": title or "", "url": url, "published_at": pub.isoformat(), "office": d, "offices": 0, "components": [],
                    "assets_thousands": assets, "text": "%s. %s" % (title or "", body), "pages": plaw.pages(d) if k == "PLAW" else None})
    return out


def _fed_body(doc_id):
    """The first sentences of a Fed statement, from the text kept with it."""
    import gzip
    path = os.path.join(textstore.root(), "cache", "fed", doc_id.split(":", 1)[1] + ".txt.gz")
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            lines = [l.strip() for l in f.read(20000).splitlines()]
    except OSError:
        return ""
    return " ".join(l for l in lines if len(l) > 80 and not contrast.BOILER.search(l))[:700]


def units(day, as_of, press, fetch=True, rows=None):
    """{unit: {type, phrases, label, docs, text}} of everything that became public between the last trading day and `day`."""
    prev = before(day, 1)
    recs = {r["doc_id"]: r for r in (rows or skeleton.rows)(prev + _dt.timedelta(days=1), day, as_of) if r["source"] == "sec_8k"}
    tx = _sec_texts(list(recs.values()), fetch)
    co = collections.defaultdict(list)
    for d in sorted(tx):
        co[str(recs[d].get("cik") or d)].append(d)
    text = {c: "\n\n".join(tx[d] for d in ds) for c, ds in co.items()}
    out = {}
    for g in contrast.collapse(text):
        docs = [d for c in g for d in co[c]]
        out[("sec_8k", g[0])] = {"type": "sec_8k", "phrases": PHRASES(text[g[0]]), "label": recs[docs[0]].get("company") or docs[0],
                                 "docs": docs, "text": text[g[0]]}
    by = collections.defaultdict(list)
    for p in press:
        by[(p["source"], p["office"])].append(p)
    for (s, o), ps in by.items():
        out[(s, o)] = {"type": s, "phrases": frozenset().union(*(PHRASES(p["text"]) for p in ps)), "label": ps[0]["title"], "docs": [p["doc_id"] for p in ps],
                       "text": " ".join(p["text"] for p in ps), "press": ps}
    return out, len(recs) - len(tx)


def read(day, as_of=None, top=5, fetch=True, refs=None, rows=None, press=None, old=None):
    """Phrase stories and official releases of a date, best first."""
    day = answer._date(day)
    as_of = _as_of(as_of, day)                              # a later as_of must not show later releases
    rows = rows or skeleton.rows
    given = press is not None
    if press is None:
        press = _press(answer.end_of_day(before(day, 1)), as_of, as_of)
    us, not_read = units(day, as_of, press, fetch=fetch, rows=rows)
    n = collections.Counter(u["type"] for u in us.values())
    cand = collections.defaultdict(set)
    for k, u in us.items():
        for p in u["phrases"]:
            cand[p].add(k)

    def wanted(ks):
        t = {k[0] for k in ks}
        return (len(ks) >= 3 and (t & set(AUTHORITY) or "sec_8k" in t)) or (len(ks) == 2 and "sec_8k" in t and t & set(AUTHORITY))
    cand = {p: ks for p, ks in cand.items() if wanted(ks)}
    today = [p for p in press if _admit(p)]                 # the day's top-level releases and their wordings
    policy = [] if given else _policy(answer.end_of_day(before(day, 1)), as_of, as_of, press)
    if fetch:
        for p in policy:
            if p["kind"] == "PLAW" and p["pages"] is None:
                p["pages"] = plaw.pages(p["doc_id"], fetch=True)       # a law signed since tools/plaw_pages.py last ran
    fresh = {p["doc_id"]: {x for x in PHRASES(p["text"]) if " " in x} for p in today}
    today, fresh = today + policy, dict(fresh, **{p["doc_id"]: set() for p in policy})
    ask = contrast.lookup(set(cand) | set().union(*fresh.values()) if fresh else set(cand))
    if refs is None:
        q = filing_text.quarter_of(day)
        refs = [r for r in (reference(quarter.shift(q, -1), fetch), reference(quarter.shift(q, -4), fetch)) if r]
        recent = {r["doc_id"]: r for r in rows(before(day, RECENT_FROM), before(day, RECENT_TO), as_of) if r["source"] == "sec_8k"}
        keep = [recent[d] for d in sorted(recent, key=_md5)[:RECENT_N]]
        c = collections.Counter()
        tx = _sec_texts(keep, False)
        for t in tx.values():
            c.update(contrast.present(t, ask) & cand.keys())
        if tx:
            refs.append((len(tx), c))
    multi = set().union(*fresh.values()) if fresh else set()
    if old is None and _press is _orig_press:
        np_, dfp, dfnew = _old_press_counts(
            answer.end_of_day(before(day, 1) - _dt.timedelta(days=365)),
            answer.end_of_day(before(day, RECENT_TO)), as_of, ask, cand.keys(), multi)
    else:
        if old is None:
            old = _press(answer.end_of_day(before(day, 1) - _dt.timedelta(days=365)), answer.end_of_day(before(day, RECENT_TO)), as_of)
        np_, dfp, dfnew = collections.Counter(), collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)
        for p in old:
            np_[p["source"]] += 1
            got = contrast.present(p["text"], ask)
            dfp[p["source"]].update(got & cand.keys())
            dfnew[p["source"]].update(got & multi)
    found = []
    for p, ks in cand.items():
        rates = [c.get(p, 0) / N for N, c in refs]
        if any(r > MAX_RATE for r in rates) or any(dfp[s][p] > MAX_PRESS_RATE * np_[s] for s in PRESS if np_[s] >= 100):
            continue
        mu = n["sec_8k"] * max([(c.get(p, 0) + 0.5) / (N + 1) for N, c in refs] or [0.0])
        mu += sum(n[s] * (dfp[s][p] + 0.5) / (np_[s] + 1) for s in PRESS if n[s] and np_[s])
        mu, k = max(MU_FLOOR, mu), len(ks)
        if k >= MIN_LIFT * mu:
            found.append((k * math.log(k / mu) - (k - mu), p, k, mu))
    found.sort(key=lambda r: (-r[0], -len(r[1].split()), r[1]))
    out = []
    for score, p, k, mu in found[:400]:
        for s in out:
            if len(cand[p] & s["units"]) >= 0.6 * min(k, len(s["units"])):
                if len(s["phrases"]) < 40:
                    s["phrases"].append(p)
                break
        else:
            out.append({"score": score, "phrases": [p], "units": set(cand[p]), "expected": mu})
    def story(s):
        ks = sorted(s["units"])
        ph = contrast._fold(s["phrases"], {p: cand[p] for p in s["phrases"]})[:6]
        docs = {d: us[k] for k in ks for d in us[k]["docs"]}
        return {"what": "phrase", "score": round(s["score"], 2), "significant": s["score"] >= THRESHOLD, "phrases": ph, "count": len(ks), "of": len(us),
                "expected": round(s["expected"], 2), "by_source": dict(collections.Counter(k[0] for k in ks)), "labels": [us[k]["label"] for k in ks],
                "doc_ids": sorted(docs), "quotes": _quotes(ks, us, ph)}
    res = [story(s) for s in out[:top]]
    small = []                                  # small groups of companies under the alarm (smallgroup.py), all of them
    for s in out:
        if len(small) >= SMALL_MAX:
            break
        by = collections.Counter(k[0] for k in s["units"])
        if s["score"] < THRESHOLD and set(by) == {"sec_8k"} and by["sec_8k"] >= smallgroup.MIN_COMPANIES:
            x = story(s)
            if smallgroup.eligible(x):
                small.append(x)
    return {"day": day.isoformat(), "as_of": as_of.isoformat(), "stories": res, "units": dict(n), "not_read": not_read,
            "releases": _rank(us, today, fresh, dfnew, refs)[:top], "references": [r[0] for r in refs], "candidates": len(cand), "small": small,
            "rule": "Words that separate publishers share today and that the past does not. They say what is new, not what caused what."}


def _quotes(ks, us, phrases):
    """A sentence per unit that carries the story's phrases: official documents first (at most 2), then companies (3)."""
    out, ph = [], {"phrases": [{"phrase": p} for p in phrases]}
    for official, limit in ((True, 2), (False, 3)):
        part = {"%s|%s" % k: us[k] for k in ks if (k[0] != "sec_8k") is official}
        for q in contrast.quotes({d: u["text"] for d, u in part.items()}, {d: {"company": u["label"]} for d, u in part.items()}, ph, limit=limit):
            u = part[q["doc_id"]]
            out.append({"doc_id": u["docs"][0], "source": u["type"], "company": q["company"], "quote": q["quote"],
                        "url": (u.get("press") or [{}])[0].get("url")})
    return out


def _division(c):
    return (c in DOJ_DIVISIONS or c in DOJ_NATIONAL or c.startswith(DOJ_SECTIONS)
            or any(c.startswith(x.split(" Division")[0].split(" (")[0] + " - ") for x in DOJ_NATIONAL))


def _admit(p):
    if p["source"] in AUTHORITY or p["source"] in POLICY:
        return True
    if p["source"] == "federal_register":
        return p["kind"] == "Presidential Document" or (p["kind"] in ("Rule", "Proposed Rule") and p.get("significant"))
    return p["source"] == "doj_press" and any(c in DOJ_TOP or _division(c) for c in p["components"])


def _order(p):
    """A release's place by kind (lower first), before the echo lift; routine items 3 later."""
    s, k, title = p["source"], p["kind"], p.get("title") or ""
    if s == "fdic_failures":
        a = p.get("assets_thousands") or 0
        return next(o for floor, o in FAILURE_ORDER if a >= floor)
    if s == "doj_press" and not any(c in DOJ_TOP for c in p.get("components") or []):
        top = any(c in DOJ_DIVISIONS for c in p.get("components") or [])
        return (1.5 if top else 2.0) + (3 if (CASE.search(title) and not SCALE.search(title)) or ROUTINE.search(title) else 0)
    rank = ORDER.get((s, k), ORDER_BY_SOURCE.get(s, 3)) + (3 if ROUTINE.search(title) else 0)
    if (s, k) == ("govinfo", "PLAW") and p.get("pages"):
        n = p["pages"]                                  # longer laws first; a short one waits (unknown length: tier 1 as before)
        rank += -0.1 * math.log10(n / LAW_PAGES) if n >= LAW_PAGES else 3
    if (s, k) in (("govinfo", "PLAW"), ("federal_register", "Rule"), ("federal_register", "Proposed Rule")) and CEREMONY.search(title):
        rank += 3
    if (s, k) in (("govinfo", "PLAW"), ("federal_register", "Rule"), ("federal_register", "Proposed Rule"),
                  ("federal_register", "Presidential Document")) and RENEWAL.search(title):
        rank += 3
    return rank


def _releases(us, press, old, refs):
    """`_rank` from the documents themselves: `press` of the day, `old` the past year's."""
    today = [p for p in press if _admit(p)]
    fresh = {p["doc_id"]: {x for x in PHRASES(p["text"]) if " " in x} for p in today}
    ask, df = contrast.lookup(set().union(*fresh.values()) if fresh else ()), collections.defaultdict(collections.Counter)
    for p in old:
        df[p["source"]].update(contrast.present(p["text"], ask))
    return _rank(us, today, fresh, df, refs)


def _same_failure(r, kept):
    """An FDIC release and a bank-failure record of one bank (SVB, 10 March 2023: "FDIC Creates a Deposit Insurance
    National Bank of Santa Clara to Protect Insured Depositors of Silicon Valley Bank" and "SILICON VALLEY BANK (SANTA
    CLARA, CA, CERT 24735)"): the bank's full name, as whole words, in the release's title."""
    def name(x):
        return x["title"].split(" (")[0].strip().lower()
    def names(x, y):
        n = name(y)
        return len(n.split()) >= 2 and re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(n), x["title"].lower())
    if r["source"] == "fdic_press":
        return any(k["source"] == "fdic_failures" and names(r, k) for k in kept)
    if r["source"] == "fdic_failures":
        return any(k["source"] == "fdic_press" and names(k, r) for k in kept)
    return False

def _rank(us, today, fresh, df, refs):
    """The day's top-level releases: by kind, moved up by the companies that repeat their new wording. `fresh`: each
    release's own multi-word phrases; `df`: how many of the past year's releases of that publisher carry them."""
    sec = [u["phrases"] for u in us.values() if u["type"] == "sec_8k"]
    out, seen = [], []
    for p in today:
        new = {x for x in fresh[p["doc_id"]] if df[p["source"]][x] <= 1 and all(c.get(x, 0) <= 0.002 * N for N, c in refs)}
        echo = sum(len(new & ph) >= 2 for ph in sec)
        rank = _order(p)
        out.append(dict({k: p[k] for k in ("doc_id", "source", "kind", "title", "url", "published_at")}, what="release", text=p["text"][:600],
                        top_office=p["source"] != "doj_press" or any(c in DOJ_TOP for c in p.get("components") or []),
                        echoed_by=echo, order=round(rank - math.log2(1 + echo), 2)))
    out.sort(key=lambda r: (r["order"], r["doc_id"]))
    kept, later, n = [], [], collections.Counter()
    for r in out:
        w = set(contrast.words(r["title"])) - contrast.STOP
        if w and any(len(w & s) >= 0.8 * min(len(w), len(s)) for s in seen):
            continue                                    # the same release posted twice
        if _same_failure(r, kept + later):
            continue                                    # one bank failure, one line: the better ranked of the two
        seen.append(w)
        key = (r["source"], r["kind"]) if (r["source"], r["kind"]) in NEW_KINDS else None
        if key is None and r["source"] == "doj_press" and not r.get("top_office", True):
            key = ("doj_press", "division")
        n[key] += 1
        (kept if key is None or n[key] <= SAME_KIND else later).append(r)
    return kept + later                                 # a day of 30 signed laws or 8 rules does not take every line


_CACHE, _CACHE_MAX = {}, 64
_CACHE_LOCK = threading.Lock()


def cached(day, as_of=None, fetch=True):
    """`read`, remembered while the store is unchanged; without the units' own texts."""
    day = answer._date(day)
    if as_of is not None and not isinstance(as_of, _dt.datetime):
        as_of = answer.end_of_day(as_of)
    as_of = min(x for x in (as_of, answer.end_of_day(day)) if x is not None)
    key = (day, as_of, answer._stamp())
    with _CACHE_LOCK:
        out = _CACHE.get(key)
    if out is None:
        out = read(day, as_of=as_of, fetch=fetch)
        qs = [q for x in out["stories"] + out.get("small", []) for q in x["quotes"] if not q["url"]]
        url = {d: m.get("url") for d, m in answer._docs({q["doc_id"] for q in qs}, as_of).items()}
        for q in qs:
            q["url"] = url.get(q["doc_id"])
        with _CACHE_LOCK:                   # several threads read days at once; never evict under another's feet
            while len(_CACHE) >= _CACHE_MAX:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[key] = out
    return out


def lines(day, as_of=None, fetch=True, found=None, reader=None, read_by=None, group_by=None):
    """The answer in ten lines; see _lines. The 8-K reading and the small-group question share one reader, kept up
    for the whole day (kaiju.readers)."""
    from . import readers
    with readers.session_scope():
        return _lines(day, as_of=as_of, fetch=fetch, found=found, reader=reader, read_by=read_by, group_by=group_by)


def _lines(day, as_of=None, fetch=True, found=None, reader=None, read_by=None, group_by=None):
    """The answer in ten lines, one fixed order: phrase stories that pass the threshold, significant code bursts,
    official releases, and rare filings (one line a company) in what is left. Then `mentions`, apart from the ten:
    up to MENTIONS more companies in the read order, none on the ten lines by company or by filing."""
    day = answer._date(day)
    if read_by is None:
        from .laya8k import rank as read_by
    rank, memo = read_by, {}

    def read_by(d, a_of, fetch=True):                                  # one reading serves the read line and the mentions
        if (d, a_of) not in memo:
            memo[d, a_of] = rank(d, a_of, fetch=fetch)
        return memo[d, a_of]

    a = found or answer.answer(day, as_of=as_of, top=60, fetch=fetch)
    r = reader or read(day, as_of=as_of, fetch=fetch)
    out = [dict(s, line="phrase") for s in r["stories"] if s["significant"]][:SLOTS["phrase"]]
    sig = [s for s in a["stories"] if any(m["what"] == "burst" and m.get("significant") and not m.get("office") for m in s["members"])]
    told = {d for s in out for d in s["doc_ids"]}
    sig = [s for s in sig if not set(s["members"][0]["doc_ids"]) & told]            # the same filings, already told in words
    out += [dict(s, line="burst") for s in sig[:SLOTS["burst"]]]
    rel = [x for x in r["releases"] if x["doc_id"] not in told]                      # the release a phrase line already tells
    out += [dict(x, line="release") for x in rel[:SLOTS["release"]]]               # (a 4th when phrases and bursts were quiet found
                                                                                    # nothing on development and cost a firm event)
    seen, rare = set(), []
    for s in a["stories"]:
        if s["members"][0]["what"] == "rare" and _who(s) not in seen:
            seen.add(_who(s))
            rare.append(dict(s, line="rare"))
    first = rare[:min(RARE_FIRST, LINES - len(out))]
    out += first
    shown = {_who(s) for s in first}            # a read line skips the companies on the list so far, not those below the tenth line
    by_text, note = _read_lines(day, a, as_of, out, shown, min(READ, LINES - len(out)), fetch, read_by) if READ and len(out) < LINES else ([], None)
    reader_note = note                          # what the 8-K reader itself could not read (kept apart for `unread`)
    out += by_text
    # a few companies with the same new wording: after the read line (a reviewer, review turn 5: before it, a busy day lost the
    # read line), and never over filings the list already tells
    told = {d for s in out for d in _docs(s)}
    small = [s for s in r.get("small") or [] if not set(s.get("doc_ids") or []) & told]
    if group_by is None:
        group, group_note = smallgroup.pick(small, day=day) if GROUP and len(out) < LINES else (None, None)
    else:
        group, group_note = group_by(small) if GROUP and len(out) < LINES else (None, None)
    if group:
        out.append(dict(group, line="group"))
    read_who = {_who(s) for s in by_text}
    out += [s for s in rare[len(first):] if _who(s) not in read_who][:max(0, LINES - len(out))]
    ten = out[:LINES]
    more = []
    if MENTIONS:
        on_ten = {_who(s) for s in ten if s["line"] in ("rare", "read")} | {
            str(m["cik"]) for s in ten for m in s.get("members") or [] if isinstance(m, dict) and m.get("cik")}
        on_ten |= {f for c in list(on_ten) if c.isdigit() for f in (str(int(c)), str(int(c)).zfill(10))}   # any CIK spelling
        try:
            more, more_note = _read_lines(day, a, as_of, ten, on_ten, MENTIONS, fetch, read_by)
            more = [dict(s, line="mention") for s in more]
            reader_note = reader_note or more_note
        except Exception:                       # the mentions never take the ten lines down with them (review, 6 December)
            more, more_note = [], "The honorable mentions could not be read."
        note = note or more_note
    unread = (["8k"] if reader_note else []) + (["smallgroup"] if group_note else [])     # which reader left it unread
    return {"day": day.isoformat(), "lines": ten, "mentions": more, "reader": r, "answer": a,
            "read_note": " ".join(x for x in (note, group_note) if x) or None, "unread": unread}


def _who(story):
    m = story["members"][0]
    return str(m.get("cik") or m.get("company") or m["doc_id"])


def _as_of(as_of, day):
    """`as_of` as an aware time, never after the day's end: None is the day's end; a date (or "YYYY-MM-DD") is that
    date's end; a time without a zone is UTC (textstore's rule)."""
    if as_of is None or as_of == "":
        t = answer.end_of_day(day)
    elif isinstance(as_of, _dt.date) and not isinstance(as_of, _dt.datetime):
        t = answer.end_of_day(as_of)
    elif isinstance(as_of, str) and len(as_of) <= 10:
        t = answer.end_of_day(_dt.date.fromisoformat(as_of))
    else:
        t = textstore._ts(as_of)
    return min(t, answer.end_of_day(day))


def _docs(s):
    """The documents a line tells, whatever its shape (phrase story, answer story, release)."""
    got = list(s.get("doc_ids") or [])
    for m in s.get("members") or []:
        got += [m["doc_id"]] if m.get("doc_id") else list(m.get("doc_ids") or [])
    return got + ([s["doc_id"]] if s.get("doc_id") else [])


def _read_lines(day, a, as_of, out, seen, k, fetch, read_by=None):
    """Up to `k` companies whose 8-K Laya reads as a serious negative surprise (kaiju.laya8k), in the story shape of a
    rare filing, line "read"; none already shown, by company or by filing. `read_by(day, as_of, fetch=)` -> (ranked,
    note) replaces the reading (tests)."""
    if read_by is None:
        from .laya8k import rank as read_by
    as_of = _as_of(a.get("as_of") or as_of, day)
    told = {d for x in out for d in (x.get("doc_ids") or [])} | {d for x in out for m in x.get("members") or [] for d in (m.get("doc_ids") or [m.get("doc_id")])}
    got, note = read_by(day, as_of, fetch=fetch)
    picks = []
    for x in got:
        who = str(x.get("cik") or x.get("company") or x["doc_id"])
        if who in seen or x["doc_id"] in told:
            continue
        seen.add(who)
        picks.append(dict(x, what="rare", p=0.0, why="Placed %d of the day's %d companies by how strongly the opening of its 8-K reads as a serious "
                                                     "negative surprise (fraud, a cyber attack, a default, a restatement, an investigation...)%s. Read by "
                                                     "Laya, a local decision model: a ranking among the day's filings, not a probability, and not tested "
                                                     "as a threshold." % (x["read_rank"], x["of"], ", then weighted up for the company's size" if x["size_mult"] > 1 else "")))
        if len(picks) >= k:
            break
    if not picks:
        return [], note
    answer.describe_all(picks, skeleton.rows, as_of, fetch=fetch)
    return [dict(s, line="read") for s in answer.merge_stories(picks)][:k], note


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "reference":
        for q in sys.argv[2:]:
            r = reference(q)
            print(q, r and (r[0], len(r[1])))
    else:
        raise SystemExit("python -m kaiju.dayreader reference 2023Q1 ...")
