"""The whole map: the US economy as Eurostat FIGARO's input-output table draws it, and where one day sits on it.

The map holds 62 US industries and who supplies whom between them (`supplies_to`, derived: the share of the buyer's
intermediate input bill), the countries that trade with the US in the same table, and the market series Kaiju places in
each country. On a date, the day's filers are placed on the industries and the day's market moves on the countries.

**This bends a rule, on the owner's word (4 December 2026), for display only.** Kaiju joins at the company level and
never code system to code system (crosswalk.py). A filer carries an SEC SIC code; the supply table is keyed by NACE.
The owner chose to place filers on the supply chain anyway, through the US Census Bureau's 1987 SIC to 2002 NAICS
concordance (sic_naics_census.csv) and crosswalk's own NAICS to FIGARO table, shown on screen as an approximation.
Nothing here writes to the graph, attaches a series to a sector, or feeds a test of the lines or the transmission layer.

The structure is the graph as Kaiju holds it now, not as it was known on a rewound date; the page says so.
Pure ASCII.
"""
import csv
import functools
import os
import re
import time
from collections import Counter, defaultdict

from . import crosswalk, ontology

CONC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sic_naics_census.csv")
TICKER = re.compile(r"\(Yahoo, ([^)]+)\)")

# NAICS 2002 codes that crosswalk.NAICS_TO_NACE does not reach (it was written for FRED's industrial production, which
# stops at finance), and the chemicals split inside 325, which crosswalk keeps as a straddle. Display only: these never
# attach a series to a sector. Targets are NACE divisions; crosswalk.figaro_industry resolves them onto FIGARO groups.
EXTRA = {
    "3251": ("C20",), "3252": ("C20",), "3253": ("C20",), "3255": ("C20",), "3256": ("C20",), "3259": ("C20",),
    "334611": ("C18",), "334612": ("C18",),
    "421": ("G46",), "422": ("G46",), "447": ("G47",),
    "485": ("H49",), "487": ("H49",), "491": ("H53",), "493": ("H52",),
    "514": ("J63",), "516": ("J63",),
    "531": ("L68",), "532": ("N77",), "533": ("N77",),
    "5411": ("M69",), "5412": ("M69",), "5413": ("M71",), "5414": ("M74",), "5415": ("J62",), "5416": ("M70",),
    "5417": ("M72",), "5418": ("M73",), "5419": ("M74",), "54191": ("M73",), "54194": ("M75",),
    "551": ("M70",),
    "5611": ("N82",), "5612": ("N81",), "5613": ("N78",), "5614": ("N82",), "5615": ("N79",), "5616": ("N80",),
    "5617": ("N81",), "5619": ("N82",), "562": ("E38",),
    "61": ("P85",), "621": ("Q86",), "622": ("Q86",), "623": ("Q87",), "624": ("Q88",),
    "711": ("R90",), "712": ("R91",), "7131": ("R93",), "7132": ("R92",), "7139": ("R93",),
    "721": ("I",), "722": ("I",),
    "811": ("S95",), "8111": ("G45",), "8113": ("C33",), "812": ("S96",), "813": ("S94",), "814": ("T",),
    "92": ("O84",),
}
_TABLE = dict(crosswalk.NAICS_TO_NACE, **EXTRA)

# Where the concordance splits an SEC code evenly and the filers under it are plainly one side. SEC's 7372 is where
# software companies file; the concordance also sends 7372 to disc reproduction (334611), half and half.
PREFER = {"7372": "J58"}

# Columns read left to right along the chain: raw materials, making, moving and selling, then services and the state.
COLUMNS = (("Raw materials, energy, building", "ABDEF"), ("Manufacturing", "C"),
           ("Trade, transport, media", "GHIJ"), ("Finance, business, public", "KLMNOPQRSTU"))

SHORT = {
    "A01": "Crops and livestock", "A02": "Forestry and logging", "A03": "Fishing", "B": "Mining and quarrying",
    "D35": "Electricity and gas", "E36": "Water supply", "E37-39": "Waste and sewerage", "F": "Construction",
    "C10-12": "Food, drink, tobacco", "C13-15": "Textiles and clothing", "C16": "Wood products", "C17": "Paper",
    "C18": "Printing", "C19": "Refined petroleum", "C20": "Chemicals", "C21": "Pharmaceuticals",
    "C22": "Rubber and plastics", "C23": "Glass, cement, stone", "C24": "Basic metals", "C25": "Metal products",
    "C26": "Computers, electronics", "C27": "Electrical equipment", "C28": "Machinery", "C29": "Motor vehicles",
    "C30": "Aircraft, ships, rail", "C31_32": "Furniture, other goods", "C33": "Machine repair",
    "G45": "Car dealers and repair", "G46": "Wholesale", "G47": "Retail", "H49": "Rail, road, pipelines",
    "H50": "Shipping", "H51": "Airlines", "H52": "Warehousing", "H53": "Post and couriers",
    "I": "Hotels and restaurants", "J58": "Publishing, software", "J59_60": "Film and broadcasting",
    "J61": "Telecoms", "J62_63": "IT and data services",
    "K64": "Banking and lending", "K65": "Insurance", "K66": "Other finance", "L": "Real estate",
    "M69_70": "Law, accounting, HQs", "M71": "Engineering, testing", "M72": "Research",
    "M73": "Advertising", "M74_75": "Other professional", "N77": "Rental and leasing", "N78": "Employment agencies",
    "N79": "Travel agencies", "N80-82": "Business support", "O84": "Government",
    "P85": "Education", "Q86": "Health care", "Q87_88": "Care and social work", "R90-92": "Arts and gambling",
    "R93": "Sport and recreation", "S94": "Membership groups", "S95": "Repair of goods", "S96": "Personal services",
}
US = "country:USA"

# The home country of each Yahoo market series the graph places nowhere (the graph's own `located_in` wins where it
# exists). Indices sit where they trade; a currency pair sits with its non-dollar side. The euro pairs and the Euro Stoxx
# have no single country and stay off; sector funds sit on the industries instead. Display only, like the rest.
HOME = {
    "^GSPC": "USA", "^NDX": "USA", "^DJI": "USA", "^RUT": "USA", "^VIX": "USA", "^VVIX": "USA", "^MOVE": "USA",
    "TLT": "USA", "HYG": "USA", "LQD": "USA", "DX-Y.NYB": "USA",
    "^GDAXI": "DEU", "^FCHI": "FRA", "^FTSE": "GBR", "FTSEMIB.MI": "ITA", "^IBEX": "ESP", "^N225": "JPN", "^HSI": "HKG",
    "000001.SS": "CHN", "^KS11": "KOR", "^TWII": "TWN", "^BSESN": "IND", "^BVSP": "BRA", "^MXX": "MEX", "XU100.IS": "TUR",
    "^AXJO": "AUS", "^GSPTSE": "CAN", "^J203.JO": "ZAF",
    "GBPUSD=X": "GBR", "USDJPY=X": "JPN", "USDCNY=X": "CHN", "USDCHF=X": "CHE", "AUDUSD=X": "AUS", "USDCAD=X": "CAN",
    "USDTRY=X": "TUR", "USDBRL=X": "BRA", "USDMXN=X": "MEX", "USDINR=X": "IND", "USDKRW=X": "KOR", "USDZAR=X": "ZAF",
}


def _con():
    return ontology.connect()


def _store_cache(empty=lambda v: not v, ttl=6 * 3600):
    """Cache a table read from the store, once per process, but never an empty one and never for more than `ttl`.

    An empty one is what a new install reads before its first refit has built the graph; cached, the map stayed
    empty until the server restarted. The time limit lets a weekly refit's new graph show up the same day.
    A refresh also clears `shares`, which is computed from these tables."""
    def wrap(fn):
        memo = {}

        @functools.wraps(fn)
        def inner():
            hit = memo.get("v")
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
            v = fn()
            if not empty(v):
                memo["v"] = (time.time(), v)
            if fn.__name__ in ("_sectors", "_filers"):
                shares.cache_clear()
            return v
        inner.cache_clear = memo.clear
        return inner
    return wrap


@_store_cache()
def _sectors():
    """{code: label} for the US industries the supply table carries, without manufacturing's total."""
    con = _con()
    try:
        rows = con.execute("SELECT node_id, label FROM node WHERE node_type = 'sector' AND node_id LIKE 'sector:US.%'").fetchall()
    finally:
        con.close()
    return {nid.split(".", 1)[1]: lab for nid, lab in rows if nid != "sector:US.C"}


@functools.lru_cache(maxsize=None)
def _conc():
    """{4-digit SIC: [2002 NAICS, ...]} from the Census concordance."""
    out = defaultdict(list)
    with open(CONC) as f:
        for row in csv.reader(x for x in f if not x.startswith("#")):
            if row and row[0] != "sic":
                out[row[0]].append(row[1])
    return dict(out)


@_store_cache()
def _filers():
    """{4-digit SIC: SEC filers in the text store carrying it}, so a fund vote counts companies, not code-list rows
    (software is one code among publishing's six but most of J58's filers). Empty when there is no text store."""
    try:
        from . import textstore as ts
        if not ts._has("entities"):
            return {}
        con = ts.connect()
        try:
            rows = con.execute(
                "SELECT sc, count(*) FROM (SELECT entity_id, any_value(sic) AS sc FROM read_parquet('%s') "
                "WHERE entity_id LIKE 'cik:%%' GROUP BY 1) WHERE sc IS NOT NULL GROUP BY 1" % ts._glob("entities")
            ).fetchall()
        finally:
            ts.done(con)
        return {str(s): int(n) for s, n in rows}
    except Exception:
        return {}


def _targets(naics):
    for n in range(len(naics), 0, -1):
        hit = _TABLE.get(naics[:n])
        if hit:
            return hit
    return ()


@functools.lru_cache(maxsize=8192)
def shares(sic):
    """{FIGARO code: share} for a SIC code, largest first. Four digits read the concordance's own rows; two or three
    digits (a group, or an SEC code the 1987 list does not hold) pool every code that starts with them. A row that
    straddles two industries counts half to each. Rows that reach no industry on the table are left out."""
    s = str(sic or "").strip()
    if not s.isdigit():
        return {}
    conc, avail = _conc(), _sectors()
    rows = conc.get(s) if len(s) == 4 else None
    if not rows:
        for k in (min(len(s), 3), 2):
            rows = [n for c, ns in conc.items() if c.startswith(s[:k]) for n in ns]
            if rows:
                break
    w = Counter()
    for n in rows or []:
        hits = {crosswalk.figaro_industry(x, avail) for x in _targets(n)} - {None}
        for h in hits:
            w[h] += 1.0 / len(hits)
    tot = sum(w.values())
    return {k: w[k] / tot for k in sorted(w, key=lambda k: (-w[k], k))} if tot else {}


def place(sic):
    """The one industry a SIC code is drawn on: its largest share, or None."""
    s = str(sic or "").strip()
    return PREFER.get(s) or next(iter(shares(s)), None)


@_store_cache(empty=lambda v: not (v or {}).get("industries"))
def structure():
    """The map itself, once per process: industries, supply links, trade partners, and which series sit where."""
    from . import daygraph, read
    sec = _sectors()
    con = _con()
    try:
        tbl = ontology.live_table(con)
        ed = con.execute("""SELECT source_id, target_id, value, basis FROM %s
                            WHERE edge_type = 'supplies_to' AND layer = 'derived' AND superseded_at IS NULL
                              AND source_id LIKE 'sector:US.%%' AND target_id LIKE 'sector:US.%%'""" % tbl).fetchall()
        tr = con.execute("""SELECT e.source_id, e.target_id, e.value, e.basis, s.label, t.label FROM %s e
                            JOIN node s ON s.node_id = e.source_id JOIN node t ON t.node_id = e.target_id
                            WHERE e.edge_type = 'supplies_to' AND e.layer = 'derived' AND e.superseded_at IS NULL
                              AND (e.source_id = ? OR e.target_id = ?)""" % tbl, [US, US]).fetchall()
        links = con.execute("""SELECT series_id, node_id, role FROM series_link WHERE valid_to > current_date
                               AND (role = 'located_in' OR (node_id LIKE 'sector:US.%' AND role LIKE 'measures%'))""").fetchall()
        names = dict(con.execute("SELECT node_id, label FROM node WHERE node_type = 'country'").fetchall())
    finally:
        con.close()
    code = lambda nid: nid.split(".", 1)[1]
    edges = [{"a": code(a), "b": code(b), "v": round(v, 4)} for a, b, v, _ in ed
             if v and code(a) in sec and code(b) in sec]
    basis = Counter(b for *_, b in ed).most_common(1)
    partners = {}
    for a, b, v, bas, la, lb in tr:
        far, lab = (a, la) if b == US else (b, lb)
        p = partners.setdefault(far, {"id": far, "label": lab, "to_us": None, "from_us": None})
        p["to_us" if b == US else "from_us"] = round(v, 4)
    located, measures = {}, defaultdict(list)
    for sid, nid, role in links:
        if role == "located_in":
            located[sid] = US if nid == "country:US" else nid
        elif code(nid) in sec:
            measures[code(nid)].append(sid)
    want = {s for ss in measures.values() for s in ss}
    titles = {c["series_id"]: c.get("title") for c in read.catalog(limit=100000) if c["series_id"] in want}
    # An industry's fund: the fund daygraph's SIC table gives at least half of the companies drawn on it (each SIC
    # code weighs 1 + its SEC filers). The industry fund (daygraph.fine) is tried first, the sector fund
    # (daygraph.fund) is the one that stands in.
    funds, fines, placed, nf = defaultdict(Counter), defaultdict(Counter), Counter(), _filers()
    for s in _conc():
        p, f, g, w = place(s), daygraph.fund(s), daygraph.fine(s), 1 + nf.get(s, 0)
        placed[p] += w
        if p and f:
            funds[p][f] += w
        if p and g:
            fines[p][g] += w
    vote = lambda tally, c: next((f for f, n in tally[c].most_common(1) if n >= placed[c] / 2), None)
    pick = lambda c: vote(fines, c) or vote(funds, c)
    broad = lambda c: (lambda f: f if f != pick(c) else None)(vote(funds, c))
    inds = []
    for c in sorted(sec):
        col = next(i for i, (_, letters) in enumerate(COLUMNS) if c[0] in letters)
        ms = sorted({s for s in measures.get(c, [])}, key=lambda s: titles.get(s) or "")
        inds.append({"code": c, "label": sec[c], "short": SHORT.get(c, sec[c]), "col": col,
                     "fund": pick(c), "fund_broad": broad(c),
                     "series": [{"series_id": s, "title": titles.get(s)} for s in ms if titles.get(s)]})
    return {"industries": inds, "edges": edges, "basis": basis[0][0] if basis else None,
            "columns": [c for c, _ in COLUMNS],
            "partners": sorted(partners.values(), key=lambda p: -(p["to_us"] or 0) - (p["from_us"] or 0)),
            "country_names": names, "located": located}


def public():
    """What /api/map serves: the structure without the series-to-country index the overlay uses."""
    s = structure()
    return {k: v for k, v in s.items() if k not in ("located", "country_names")}


def overlay(lines, owners, moves, industry=()):
    """Where one day sits on the map. `lines`: [(line id, [doc ids])]; `owners`: daygraph.who(...); `moves`: every
    market move of the day; `industry`: the industry family's moves (funds only, never a country's).
    Each company counts once per industry, on the one industry its SIC code is drawn on."""
    ind, seen = {}, set()
    for lid, docs in lines:
        mine = set()
        for d in docs:
            for cik, name, sic in owners.get(d, []):
                p = place(sic)
                if not p or (lid, cik) in mine:
                    continue
                mine.add((lid, cik))
                x = ind.setdefault(p, {"n": 0, "lines": {}, "names": []})
                x["lines"][lid] = x["lines"].get(lid, 0) + 1
                if (p, cik) not in seen:
                    seen.add((p, cik))
                    x["n"] += 1
                    if len(x["names"]) < 30:
                        x["names"].append(name)
    st = structure()
    loc, cn = st["located"], st["country_names"]
    funds, countries = {}, defaultdict(list)
    for m in moves:
        t = TICKER.search(m.get("title") or "")
        v = {"series_id": m["series_id"], "title": m.get("title"), "z": m.get("z"), "significant": bool(m.get("significant")),
             "value": m.get("value"), "unit": m.get("unit"), "change": m.get("change")}
        if t:
            funds[t.group(1)] = v
        c = loc.get(m["series_id"]) or (t and HOME.get(t.group(1)) and "country:" + HOME[t.group(1)])
        if c:
            countries[c].append(v)
    for m in industry:
        t = TICKER.search(m.get("title") or "")
        if t:
            funds[t.group(1)] = {k: m.get(k) for k in ("series_id", "title", "z", "value", "unit", "change")}
            funds[t.group(1)]["significant"] = bool(m.get("significant"))
    out = {}
    for c, ms in countries.items():
        ms.sort(key=lambda v: -abs(v["z"] or 0))
        out[c] = {"label": cn.get(c, c), "n": len(ms), "significant": sum(v["significant"] for v in ms), "moves": ms[:8]}
    return {"industries": ind, "funds": funds, "countries": out}


_orig_public = public
