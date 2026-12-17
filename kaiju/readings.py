"""What the trained student read in a burst's filings (snapshot plan Phase 3: v7 on request).

`tools/run_score_quarter.py score` writes one row per judged sentence (accession, sentence offsets, p_yes, group and
modality probabilities) to parquet shards; a copy of them lives under `<data>/readings/<run>/`. This module turns them
into what a reader wants: in how many of the burst's companies a sentence reports each kind of happening, against the
ordinary filings when those were read too, and the sentences themselves. The model names kinds of statement; it does
not say what caused what, and nothing here changes which burst was found or how it ranks.
Pure ASCII by project convention.
"""
import glob
import os

from . import textstore

GROUPS = ["none", "results", "demand_prices_costs", "outlook", "deal", "financing", "people_governance",
          "legal_regulatory", "operations", "shock", "macro_view", "status_report"]
MODS = ["happened", "announced", "expected", "projection", "view", "pending", "denied"]
SAID = {"happened", "announced"}
YES = 0.5
N_QUOTES = 4
STANDS_OUT = 0.15
SCORE_MAX_CHARS = 120_000


def root():
    return os.path.join(os.path.dirname(textstore.root()), "readings")


def files():
    return sorted(glob.glob(os.path.join(root(), "*", "*.parquet")))


def load(accessions):
    """{accession: [(start, end, p_yes, group, modality)]} for sentences called happenings; every accession that was
    read is a key, also when the model called nothing in it a happening. Newest run wins when several read one."""
    fs = files()
    if not fs or not accessions:
        return {}
    import duckdb
    con = duckdb.connect()
    con.execute("SET memory_limit='1GB'")
    out, done = {}, set()
    try:
        for d in sorted({os.path.dirname(f) for f in fs}, key=os.path.getmtime, reverse=True):
            want = sorted(set(accessions) - done)
            if not want:
                break
            rows = con.execute("""SELECT doc, "start", "end", p_yes, p_group, p_mod FROM read_parquet(?)
                                  WHERE doc IN (SELECT unnest(?::VARCHAR[])) ORDER BY doc, "start" """,
                               [sorted(glob.glob(os.path.join(d, "*.parquet"))), want]).fetchall()
            for doc, a, b, y, g, m in rows:
                got = out.setdefault(doc, [])
                done.add(doc)
                if y >= YES:
                    got.append((a, b, y, GROUPS[1 + max(range(len(g) - 1), key=lambda i: g[1 + i])],
                                MODS[max(range(len(m)), key=lambda i: m[i])]))
    finally:
        con.close()
    return out


def _by_company(reads, who):
    """{group: companies with a statement that it happened or was announced}, and the companies read."""
    groups, seen = {}, set()
    for acc, sents in reads.items():
        c = who.get(acc) or acc
        seen.add(c)
        for _a, _b, _y, g, m in sents:
            if m in SAID:
                groups.setdefault(g, set()).add(c)
    return groups, seen


def summarise(mine, ordinary, texts, who, phrases=()):
    """`mine`, `ordinary`: accession lists; texts: {accession: text}; who: {accession: company}.
    None when none of the burst's filings has been read."""
    got = load(list(mine) + list(ordinary))
    read = {a: got[a] for a in mine if a in got}
    if not read:
        return None
    base = {a: got[a] for a in ordinary if a in got}
    g1, c1 = _by_company(read, who)
    g0, c0 = _by_company(base, who)
    kinds = sorted(({"group": g, "in_burst": len(v), "of_burst": len(c1), "in_ordinary": len(g0.get(g, ())), "of_ordinary": len(c0)}
                    for g, v in g1.items()), key=lambda r: (-(r["in_burst"] / r["of_burst"] - (r["in_ordinary"] / r["of_ordinary"]
                                                                                            if r["of_ordinary"] else 0)), r["group"]))
    for r in kinds:                     # a kind every ordinary filing also reports says nothing about the burst
        gap = r["in_burst"] / r["of_burst"] - (r["in_ordinary"] / r["of_ordinary"] if r["of_ordinary"] else 0)
        r["stands_out"] = bool(r["in_burst"] >= 2 and gap >= STANDS_OUT and r["of_ordinary"] >= 10)
    low = [p.lower() for p in phrases]
    cand = []
    for acc, sents in read.items():
        t = texts.get(acc) or ""
        for a, b, y, g, m in sents:
            s = " ".join(t[a:b].split())
            if 40 <= len(s) <= 500:
                cand.append((-sum(p in s.lower() for p in low), -y, acc, a, s, g, m))
    quotes, seen, said = [], set(), set()
    for hits, y, acc, _a, s, g, m in sorted(cand):
        c = who.get(acc) or acc
        if c in seen or s.lower() in said or (low and not hits):
            continue
        seen.add(c)
        said.add(s.lower())
        quotes.append({"doc_id": "sec:" + acc, "company": c, "quote": s, "group": g, "modality": m, "p": round(-y, 3)})
        if len(quotes) == N_QUOTES:
            break
    return {"read": len(read), "of": len(list(mine)), "ordinary_read": len(c0), "kinds": kinds, "quotes": quotes}


def attach(out, rows=None):
    """Add `about["reading"]` to every burst of an answer whose filings were read. Never raises on a missing store."""
    if not files():
        return out
    from . import answer, filing_text, skeleton
    rows = rows or skeleton.rows
    as_of = answer._dt.datetime.fromisoformat(out["as_of"])
    for s in out["stories"]:
        for f in s["members"]:
            if f["what"] != "burst" or f["source"] != "sec_8k":
                continue
            first, last = answer._date(f["window"][0]), answer._date(f["window"][1])
            mine = [r for r in rows(first, last, as_of, code_system=f["code_system"], code=f["code"], doc_ids=set(f["doc_ids"]))]
            ordinary, _ = answer._ordinary(rows, f, as_of)
            who = {r["doc_id"][4:]: r.get("company") or r["doc_id"] for r in mine + ordinary}
            text, _ = filing_text.texts(list({r["doc_id"]: r for r in mine}.values()), edgar_limit=0, max_chars=SCORE_MAX_CHARS,
                                        fetch=False)     # an answer is never held up by a quarter download
            rd = summarise(sorted({r["doc_id"][4:] for r in mine}), sorted({r["doc_id"][4:] for r in ordinary}),
                           {k[4:]: v for k, v in text.items()}, who,
                           [p["phrase"] for p in (f.get("about") or {}).get("phrases") or []])
            if rd:
                if f.get("about") is None:
                    f["about"] = {}
                f["about"]["reading"] = rd
    return out


def wanted(stories_or_bursts, rows, as_of):
    """The accessions a scoring run needs for these bursts: their filings and the ordinary ones they are compared with."""
    from . import answer
    acc, qs = set(), set()
    for f in stories_or_bursts:
        if f["what"] != "burst" or f["source"] != "sec_8k":
            continue
        first, last = answer._date(f["window"][0]), answer._date(f["window"][1])
        mine = rows(first, last, as_of, code_system=f["code_system"], code=f["code"], doc_ids=set(f["doc_ids"]))
        ordinary, _ = answer._ordinary(rows, f, as_of)
        for r in list(mine) + list(ordinary):
            acc.add(r["doc_id"][4:])
            d = answer._date(r["ny_day"])
            qs.add("%dQ%d" % (d.year, (d.month - 1) // 3 + 1))
    return sorted(acc), sorted(qs)
