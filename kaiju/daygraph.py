"""The day's graph: the ten lines, the companies and industries they reach, and the market series that moved.

Every edge is one of three kinds, and the page draws them differently:
- `filed`: a line's documents were filed by companies of this industry (SEC SIC code of the filer). Counted, not guessed.
- `shared`: two lines hold the same document or the same company that day.
- `fund`: an industry and the fund Kaiju prices for it. This is Kaiju's own table (SIC to fund), an approximation
  stated on the page: a SIC code is not a fund's holding list. An industry fund (FINE3/FINE2: semiconductors to SMH,
  software to IGV, ...) comes first; where it has no price that day (before it existed) the sector fund stands in.

Market moves that no table ties to an industry (Treasury yields, volatility indices, coins) are kept, unlinked, so a
day whose market story is rates still shows it. Pure ASCII.
"""
import collections
import re

# One sector fund per industry. Three-digit SIC first, then two-digit. Funds are the ones Kaiju prices (adapters/yahoo).
FUND3 = {
    "602": "KRE", "603": "KRE", "671": "KRE", "283": "XLV", "384": "XLV", "385": "XLV", "382": "XLV", "737": "XLK",
    "357": "XLK", "366": "XLK", "367": "XLK", "481": "XLC", "483": "XLC", "484": "XLC", "489": "XLC", "271": "XLC",
    "272": "XLC", "781": "XLC", "650": "XLRE", "651": "XLRE", "653": "XLRE", "655": "XLRE", "679": "XLRE",
    "677": None, "738": "XLI", "873": "XLV",
}
FUND2 = {
    "13": "XLE", "29": "XLE", "49": "XLU", "60": "XLF", "61": "XLF", "62": "XLF", "63": "XLF", "64": "XLF", "67": "XLF",
    "80": "XLV", "10": "XLB", "12": "XLB", "14": "XLB", "24": "XLB", "26": "XLB", "28": "XLB", "32": "XLB", "33": "XLB",
    "15": "XLI", "16": "XLI", "17": "XLI", "34": "XLI", "35": "XLI", "37": "XLI", "40": "XLI", "41": "XLI", "42": "XLI",
    "44": "XLI", "45": "XLI", "47": "XLI", "50": "XLI", "87": "XLI", "20": "XLP", "21": "XLP", "51": "XLP", "54": "XLP",
    "22": "XLY", "23": "XLY", "25": "XLY", "30": "XLY", "31": "XLY", "39": "XLY", "52": "XLY", "53": "XLY", "55": "XLY",
    "56": "XLY", "57": "XLY", "58": "XLY", "59": "XLY", "70": "XLY", "79": "XLY", "27": "XLC", "48": "XLC", "78": "XLC",
    "36": "XLK", "38": "XLK", "73": "XLI", "46": "XLE",
}
# Industry funds (adapters/yahoo.INDUSTRY), 2026-12-04: finer than the sector funds above, tried first.
FINE3 = {
    "367": "SMH", "737": "IGV", "283": "XBI", "873": "XBI", "131": "XOP", "132": "XOP", "138": "OIH",
    "152": "ITB", "153": "ITB", "372": "ITA", "376": "ITA", "104": "GDX",
}
FINE2 = {
    "10": "XME", "12": "XME", "33": "XME", "40": "IYT", "42": "IYT", "44": "IYT", "45": "IYT", "47": "IYT",
    "52": "XRT", "53": "XRT", "55": "XRT", "56": "XRT", "57": "XRT", "59": "XRT", "63": "KIE", "64": "KIE",
}
TICKER = re.compile(r"\(Yahoo, ([^)]+)\)")
MAX_INDUSTRIES = 16
MAX_UNLINKED = 6


def fund(sic):
    """The sector fund for a SIC code, or None."""
    s = str(sic or "")
    if s[:3] in FUND3:
        return FUND3[s[:3]]
    return FUND2.get(s[:2])


def fine(sic):
    """The industry fund for a SIC code, or None."""
    s = str(sic or "")
    return FINE3.get(s[:3]) or FINE2.get(s[:2])


def funds(sic):
    """The funds for a SIC code, finest first: [industry fund, sector fund], without gaps or repeats."""
    out = []
    for f in (fine(sic), fund(sic)):
        if f and f not in out:
            out.append(f)
    return out


def _key(sic, sic_label):
    """The industry a SIC code is drawn as: its three digits when Kaiju names them, else its two-digit major group, so
    two codes that would show the same name are one node."""
    if not sic:
        return None
    s3 = str(sic)[:3]
    return s3 if not sic_label(s3).endswith(")") else s3[:2]


def docs(x):
    """The documents one line stands for."""
    if x["line"] == "release":
        return [x["doc_id"]]
    if x["line"] in ("phrase", "group"):
        return list(x.get("doc_ids") or [])
    m = (x.get("members") or [{}])[0]
    return list(m.get("doc_ids") or ([m["doc_id"]] if m.get("doc_id") else []))


def who(doc_ids):
    """{doc_id: [(cik, name, sic), ...]} from the text store: the companies a document is filed for."""
    from kaiju import textstore as ts
    ids = sorted(set(doc_ids))
    if not ids or not ts._has("documents"):
        return {}
    con = ts.connect()                          # reads the documents and entities parts
    ent = ""
    if ts._has("entities"):
        ent = (" LEFT JOIN (SELECT entity_id, any_value(name) AS nm, any_value(sic) AS sc FROM read_parquet('%s') "
               "GROUP BY 1) e ON e.entity_id = d.eid" % ts._glob("entities"))
    sel = "d.doc_id, d.eid, e.nm, e.sc" if ent else "d.doc_id, d.eid, NULL, NULL"
    rows = con.execute("SELECT %s FROM (SELECT doc_id, unnest(entity_ids) AS eid FROM read_parquet('%s') "
                       "WHERE doc_id IN (SELECT unnest(?))) d%s" % (sel, ts._glob("documents"), ent), [ids]).fetchall()
    out = collections.defaultdict(list)
    for d, eid, nm, sc in rows:
        if eid and eid.startswith("cik:"):
            out[d].append((eid[4:], nm, sc))
    return dict(out)


def build(lines, views, moves, owners, sic_label, industry=()):
    """The graph. `lines`: dayreader.lines(...)["lines"]; `views`: the same lines as /api/lines shows them; `moves`:
    every market move of the day (moves.moves(top=large)["moves"]); `industry`: the industry family's moves
    (moves.moves(...)["industry"]["moves"]); `owners`: who(...) for every line's documents; `sic_label`:
    catalogue.sic_label."""
    nodes, edges = [], []
    by_ticker = {}
    for m in list(moves) + list(industry):
        t = TICKER.search(m.get("title") or "")
        if t:
            by_ticker[t.group(1)] = m
    priced = set(by_ticker)
    per_line = []
    for i, (x, v) in enumerate(zip(lines, views), 1):
        ds = docs(x)
        comp = {}
        for d in ds:
            for cik, nm, sc in owners.get(d, []):
                comp.setdefault(cik, (nm, sc))
        per_line.append((ds, comp))
        nodes.append(dict(v, id="L%d" % i, type="line", n_docs=len(ds), n_companies=len(comp)))
    # industries: count companies per (line, sic3); keep the largest, fold the rest into one node
    tally = collections.Counter()
    by = collections.defaultdict(lambda: collections.defaultdict(list))
    sics = collections.defaultdict(dict)
    for i, (ds, comp) in enumerate(per_line, 1):
        for cik, (nm, sc) in comp.items():
            k = _key(sc, sic_label)
            by[k]["L%d" % i].append((cik, nm))
            sics[k][cik] = sc
            tally[k] += 1
    # a line of its own (one rare filing) keeps its industry on the graph; the long tail of a wording story folds first
    small = {k for k, ls in by.items() if k and any(len(per_line[int(l[1:]) - 1][1]) <= 3 for l in ls)}
    keep = sorted((k for k in tally if k), key=lambda k: (k not in small, -tally[k], k))[:MAX_INDUSTRIES]
    rest = [k for k in tally if k not in keep]
    for k in keep:
        names = {}
        for lst in by[k].values():
            names.update(dict(lst))
        fs = funds(k)
        f = next((t for t in fs if t in priced), fs[0] if fs else None)
        nodes.append({"id": "i:" + k, "type": "industry", "sic3": k, "label": re.sub(r" \(SIC \d+\)$", "", sic_label(k)), "fund": f,
                      "sics": dict(collections.Counter(str(x) for x in sics[k].values() if x).most_common()),
                      "ciks": sorted(sics[k]),
                      "companies": sorted(names.values(), key=lambda s: (s or "").lower())[:40], "n": len(names)})
        for lid, lst in by[k].items():
            edges.append({"a": lid, "b": "i:" + k, "kind": "filed", "n": len(lst),
                          "names": sorted({nm for _, nm in lst}, key=lambda s: (s or "").lower())[:8]})
    if rest:
        names = {}
        for k in rest:
            for lst in by[k].values():
                names.update(dict(lst))
        nodes.append({"id": "i:other", "type": "industry", "sic3": None, "fund": None,
                      "label": "%d more industries" % len([k for k in rest if k]) if any(rest) else "industry not known",
                      "companies": sorted(names.values(), key=lambda s: (s or "").lower())[:40], "n": len(names)})
        agg = collections.Counter()
        for k in rest:
            for lid, lst in by[k].items():
                agg[lid] += len(lst)
        for lid, n in agg.items():
            edges.append({"a": lid, "b": "i:other", "kind": "filed", "n": n, "names": []})
    # lines that hold the same document or the same company
    for i in range(len(per_line)):
        for j in range(i + 1, len(per_line)):
            sd = set(per_line[i][0]) & set(per_line[j][0])
            sc = set(per_line[i][1]) & set(per_line[j][1])
            if sd or sc:
                edges.append({"a": "L%d" % (i + 1), "b": "L%d" % (j + 1), "kind": "shared", "n": max(len(sd), len(sc)),
                              "docs": len(sd), "companies": len(sc)})
    # market series: the funds the industries point to (moved or not), then the day's significant unlinked moves
    wanted = []
    for nd in nodes:
        if nd["type"] == "industry" and nd.get("fund") and nd["fund"] not in wanted:
            wanted.append(nd["fund"])
    for t in wanted:
        m = by_ticker.get(t)
        if m is None:
            continue
        nodes.append({"id": "s:%s" % m["series_id"], "type": "series", "ticker": t, "label": m["title"], "z": m["z"],
                      "significant": bool(m.get("significant")), "change": m.get("change"), "unit": m.get("unit"),
                      "value": m.get("value"), "linked": True})
        for nd in nodes:
            if nd["type"] == "industry" and nd.get("fund") == t:
                edges.append({"a": nd["id"], "b": "s:%s" % m["series_id"], "kind": "fund"})
    linked = {"s:%s" % by_ticker[t]["series_id"] for t in wanted if t in by_ticker}
    # the market family first, so an industry fund never pushes a market move off the graph
    loose = [m for fam in (moves, industry) for m in sorted(fam, key=lambda m: -abs(m["z"]))
             if m.get("significant") and "s:%s" % m["series_id"] not in linked]
    for m in loose[:MAX_UNLINKED]:
        t = TICKER.search(m.get("title") or "")
        nodes.append({"id": "s:%s" % m["series_id"], "type": "series", "ticker": t.group(1) if t else None,
                      "label": m["title"], "z": m["z"], "significant": True, "change": m.get("change"),
                      "unit": m.get("unit"), "value": m.get("value"), "linked": False})
    return {"nodes": nodes, "edges": edges, "unlinked_more": max(0, len(loose) - MAX_UNLINKED)}


def chain(day_a, day_b):
    """Edges between two days' lines: the same company, the same document, or two shared wording phrases.
    Each day is [(line_id, docs, ciks, phrases)]."""
    out = []
    for la, da, ca, pa in day_a:
        for lb, db, cb, pb in day_b:
            sd, sc, sp = set(da) & set(db), set(ca) & set(cb), set(pa) & set(pb)
            if sd or sc or len(sp) >= 2:
                out.append({"a": la, "b": lb, "docs": len(sd), "companies": len(sc), "phrases": sorted(sp)[:4]})
    return out


def _detail(x):
    """What the side panel shows for one line."""
    m = (x.get("members") or [{}])[0]
    ab = m.get("about") or {}
    qs = x.get("quotes") or ab.get("quotes") or []
    qs = [{"quote": q.get("quote"), "company": q.get("company"), "url": q.get("url"), "at": q.get("published_at")} for q in qs[:4]]
    if x["line"] == "release":
        return {"text": (x.get("text") or "")[:600], "echoed_by": x.get("echoed_by"), "kind": x.get("kind")}
    if x["line"] in ("phrase", "group"):
        return {"phrases": x.get("phrases"), "count": x.get("count"), "of": x.get("of"), "expected": x.get("expected"),
                "by_source": x.get("by_source"), "quotes": qs}
    if x["line"] == "burst":
        return {"sic_label": m.get("sic_label"), "companies": m.get("companies"), "expected": m.get("expected"),
                "window": m.get("window"), "code": m.get("code"), "kind": m.get("kind"), "quotes": qs}
    return {"why": m.get("why"), "title": ab.get("title"), "code": m.get("code"), "kind": m.get("kind"), "quotes": qs}


def _phrases(x):
    return (x.get("phrases") if x["line"] in ("phrase", "group") else x.get("subject") if x["line"] == "burst" else None) or []


MOVE_FIELDS = ("series_id", "title", "source", "unit", "value", "previous", "change", "change_unit", "z", "p", "q",
               "significant", "largest_in", "days")

_FORM = re.compile(r"(?:attached|furnished|filed) (?:hereto |herewith )?as exhibit|exhibit 99", re.I)


def line_view(x):
    """One of the day's ten lines as the page shows it: what kind, what it says, and where its details are."""
    first = (x.get("members") or [{}])[0]
    key = x.get("doc_id") if x["line"] == "release" else (x.get("doc_ids") or [None])[0] if x["line"] in ("phrase", "group") else \
        first.get("doc_id") or (first.get("doc_ids") or [None])[0]
    about = first.get("about") or {}
    quotes = x.get("quotes") or about.get("quotes") or []
    # The line shows one sentence: the first that is not form language ("attached as Exhibit 99.1", an item's title).
    from . import contrast as _ct
    q = next((q for q in quotes if not any(p.search(q.get("quote") or "") for p in (_FORM, _ct.BOILER, _ct.FORM_WORDS))),
             quotes[0] if quotes else {})
    if x["line"] == "release":
        label, url = x.get("title") or "", x.get("url")
    elif x["line"] in ("phrase", "group"):
        label, url = ", ".join((x.get("phrases") or [])[:3]), q.get("url")
    elif x["line"] == "burst":
        label = ", ".join((x.get("subject") or [])[:3]) or "%s: %s %s" % (first.get("sic_label") or "", first.get("code") or "", (first.get("kind") or "").replace("_", " "))
        url = q.get("url")
    else:
        label, url = "%s: %s" % (first.get("company") or "", (first.get("kind") or "").replace("_", " ")), about.get("url") or q.get("url")
    return {"line": x["line"], "key": key, "source": x.get("source") or first.get("source"), "label": label, "url": url,
            "quote": q.get("quote"), "company": q.get("company") or first.get("company"), "companies": first.get("companies"),
            "significant": bool(x.get("significant") or first.get("significant")), "published_at": x.get("published_at") or q.get("published_at")}


def _later_of(sics, later):
    """The Fama-French industry most of a node's companies file under, with its known-later move, or None."""
    from kaiju import ff49
    tally = collections.Counter()
    for sc, n in (sics or {}).items():
        f = ff49.of_sic(sc)
        if f:
            tally[f[1]] += n
    if not tally:
        return None
    short, n = sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    x = (later.get("industries") or {}).get(short)
    return dict({k: x[k] for k in ("short", "name", "return", "z", "q", "significant", "series_id")} if x else
                {"short": short, "name": next(t[2] for t in ff49.table() if t[1] == short)}, companies=n,
                of=sum(sics.values()))


def day_view(day, got, views, moves, owners=None, sic_label=None, later=None):
    """Everything the date room shows for one day. `got`: dayreader.lines(...); `views`: its lines as /api/lines shows
    them; `moves`: moves.moves(day, top=large); `later`: ff49.day(day), the Fama-French industries known later (None on
    a rewound page). Each line carries `keys` (documents, companies, wording) so a page can link one day's lines to
    the next day's the way `chain` does."""
    if sic_label is None:
        from kaiju.catalogue import sic_label
    lines, a, r = got["lines"], got["answer"], got["reader"]
    if owners is None:
        owners = who([d for x in lines for d in docs(x)])
    ind = moves.get("industry") or {}
    g = build(lines, views, moves.get("moves") or [], owners, sic_label, ind.get("moves") or [])
    for nd, x in zip(g["nodes"], lines):
        nd["detail"] = _detail(x)
        nd["keys"] = {"docs": docs(x), "ciks": sorted({c for d in docs(x) for c, _, _ in owners.get(d, [])}), "phrases": _phrases(x)}
    from kaiju import companies, wholemap
    try:
        caps, caps_on = companies.of_ciks({c for nd in g["nodes"] if nd["type"] == "industry" for c in nd.get("ciks") or []})
    except Exception:
        caps, caps_on = {}, None
    fvm = ((moves.get("industry") or {}).get("finviz") or {})
    for nd in g["nodes"]:
        if nd["type"] == "industry":
            mine = [caps[c] for c in nd.get("ciks", []) if c in caps]
            fvi = collections.Counter(r["finviz_industry"] for r in mine if r.get("finviz_industry"))
            if fvi:
                name, n = sorted(fvi.items(), key=lambda kv: (-kv[1], kv[0]))[0]
                mv = (fvm.get("by_name") or {}).get(name)
                nd["finviz"] = dict({"industry": name, "companies": n, "of": len(nd.get("ciks", [])),
                                     "tested": bool(fvm.get("tested"))}, **(mv or {}))
            big = [caps[c] for c in nd.pop("ciks", []) if c in caps and caps[c].get("match") == "ticker and name"
                   and caps[c].get("market_cap")]
            big.sort(key=lambda r: -r["market_cap"])
            nd["largest"] = [{"name": r["name"], "ticker": r["ticker"], "market_cap": r["market_cap"]} for r in big[:5]]
    for nd in g["nodes"]:
        if nd["type"] == "industry" and nd["id"] != "i:other":
            nd["figaro"] = wholemap.place(nd["id"][2:])
            if later is not None:
                nd["later"] = _later_of(nd.get("sics"), later)
    on_map = wholemap.overlay([(nd["id"], nd["keys"]["docs"]) for nd in g["nodes"] if nd["type"] == "line"], owners,
                              moves.get("moves") or [], ind.get("moves") or [])
    rare = []
    for s in a["stories"]:
        m = s["members"][0]
        if m["what"] == "rare":
            rare.append({"company": m.get("company"), "kind": (m.get("kind") or "").replace("_", " "), "code": m.get("code"),
                         "why": m.get("why"), "url": (m.get("about") or {}).get("url"), "p": m.get("p")})
    return {"day": str(day), "as_of": a.get("as_of"), "market_day": moves.get("day"), "looked_at": moves.get("looked_at"),
            "moves_note": moves.get("note"), "moves_significant": moves.get("significant"), "graph": g,
            "moves": [{k: m.get(k) for k in MOVE_FIELDS} for m in (moves.get("moves") or [])[:14]],
            "industry": {"moves": [{k: m.get(k) for k in MOVE_FIELDS} for m in (ind.get("moves") or [])],
                         "looked_at": ind.get("looked_at") or 0, "significant": ind.get("significant") or 0,
                         "note": ind.get("note"), "basis": ind.get("basis"),
                         "finviz": {k: v for k, v in (ind.get("finviz") or {}).items() if k not in ("moves", "by_name")} | {
                             "moves": [{k: m.get(k) for k in MOVE_FIELDS} for m in ((ind.get("finviz") or {}).get("moves") or [])[:10]]}},
            "releases": [{k: x.get(k) for k in ("title", "url", "source", "kind", "published_at", "echoed_by")} for x in r["releases"]],
            "wording": [{"phrases": s.get("phrases"), "count": s.get("count"), "of": s.get("of"), "expected": s.get("expected"),
                         "significant": s.get("significant"), "score": s.get("score")} for s in r["stories"]],
            "rare": rare[:40], "rare_total": len(rare), "units": r.get("units"), "not_read": r.get("not_read"), "read_note": got.get("read_note"),
            "unread": got.get("unread"), "map": on_map,
            "caps_on": caps_on,
            "later": None if later is None else {
                k: later.get(k) for k in ("basis", "note", "through", "significant", "looked_at")} | {
                "industries": sorted(later.get("industries", {}).values(), key=lambda x: (-abs(x["z"]), x["short"]))[:12]}}
