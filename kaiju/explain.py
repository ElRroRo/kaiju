"""Explain what moved: the dated events around a move, ranked, as of a date.

The map's acceptance test (#57) is this function on the paper's five episodes.
Baseline (v1) and meaning-based (v2) rankings:

Input: a description of the series that moved (title, optional unit and category,
the countries and sectors it belongs to, which the caller reads from the ontology),
the date of the move, a window, and how long after the move Kaiju may look (`lag_days`).
The answer is computed through `textstore.view(when + lag)`, so a rewound
question sees only documents public by then, and only causal event builds.

Rankings (`ranking` parameter):
- **v1 (Baseline)**:
  - place: boost for events in one of the series' countries;
  - topic: literal word overlap between series title and event words;
  - kind: prior linking series families to event types;
  - time: rational decay from move date.
- **v2 (Meaning-based,)**:
  - concept relevance: cosine similarity between series description embedding
    (title, unit, category) and concept centroids at as_of (mean of member vectors
    visible at as_of);
  - filer relevance: transmission overlap of filer SIC/sector with series sectors
    via explicit sector mapping table;
  - time proximity: rational decay from move date.
  - score = w_c * concept + w_f * filer + w_t * time. Default weights: 0.50, 0.30, 0.20.
  - fallback: if no vector store is available, falls back to v1 and states so in
    `ranking_used`.

Pure ASCII by project convention.
"""

import collections
import datetime as _dt
import os
import re

import numpy as np
import zoneinfo

from . import scope, spine, textstore

_NY = zoneinfo.ZoneInfo("America/New_York")

STOP = set("""a an the of and or for in on to by with from at as is are was were be been this that its it
index rate rates price prices total series monthly weekly daily annual percent sa nsa us u s united states
change level per average all close closing open yahoo""".split())

KIND_PRIORS = [
    (r"\b(sofr|fund|treasury|yield|bond|rate|libor|repo|bill|note)\b",
     {"policy_rate_decision": 1.0, "policy_dissent": 0.6, "balance_sheet_decision": 0.7, "forward_guidance": 0.8,
      "inflation_assessment": 0.4, "market_operations": 0.5}),
    (r"\b(crude|oil|brent|wti|gasoline|diesel|gas|lng|coal|energy)\b",
     {"energy_supply_shock": 1.0, "geopolitical_conflict": 0.8, "sanctions": 0.6, "commodity_price_move": 0.8}),
    (r"\b(employ|payroll|jobless|unemploy|claims|labor|labour|wage)\b",
     {"layoff": 0.8, "plant_closure": 0.7, "labor_market_assessment": 0.9, "government_shutdown": 0.6,
      "shutdown_impact": 0.6}),
    (r"\b(cpi|inflation|pce|ppi|deflator)\b",
     {"inflation_assessment": 1.0, "tariff_impact": 0.7, "tariff_change": 0.7, "input_cost_change": 0.6,
      "pricing_change": 0.6}),
    (r"\b(equity|stock|s&p|nasdaq|dow|russell|index|vix|volatility)\b",
     {"policy_rate_decision": 0.6, "results_of_operations": 0.3, "geopolitical_conflict": 0.5, "market_move": 0.8,
      "tariff_change": 0.8, "trade_policy": 0.7, "sanctions": 0.5, "national_emergency": 0.5,
      "executive_action": 0.3}),
]

# Weights for v2 ranking (w_c: concept relevance, w_f: filer relevance, w_t: time proximity).
# Documented rationale:
# - w_c (0.50): Semantic alignment carries the primary explanatory weight; a macro move is
#   explained by what happened conceptually rather than word overlap.
# - w_f (0.30): Replaces flat place boost to ensure events from transmitting sectors (e.g., banks
#   for rates) rank above unrelated filers.
# - w_t (0.20): Temporal proximity penalizes distant events while allowing high-relevance events
#   within the window to surface.
DEFAULT_WEIGHTS = {
    "w_c": 0.50,
    "w_f": 0.30,
    "w_t": 0.20,
}

# Explicit mapping of series domain / patterns to target SIC divisions and sectors.
# (ranking by meaning): replaces flat geographic "place" score
# with sector transmission relevance.
SERIES_SECTOR_MAP = [
    # Rates and credit: Monetary policy, interbank benchmarks (SOFR, Libor), sovereign yields,
    # and corporate credit spreads transmit through depository institutions (SIC 60), credit
    # institutions (SIC 61), broker-dealers (SIC 62), insurance carriers (SIC 63), and
    # regulators / central banks (inst:us-fed, inst:sec, inst:us-treasury, inst:fdic, inst:occ).
    (
        r"\b(sofr|rate|rates|yield|yields|bond|bonds|treasury|treasuries|libor|fed\s+funds|credit|spread|spreads|mortgage|bill|bills|note|notes|repo)\b",
        {
            "sic_divisions": {"H"},
            "sic2_prefixes": {"60", "61", "62", "63", "64", "65", "67"},
            "sectors": {"Depository institutions", "Security and commodity brokers", "Insurance carriers", "Holding and investment offices", "Real estate", "Finance"},
            "institution_kinds": {"central_bank", "regulator", "government"},
            "all_sectors": False,
        },
    ),
    # Energy prices: Crude oil (Brent, WTI), natural gas, refined petroleum, and thermal coal
    # transmit directly through mining and oil & gas extraction (SIC 10-14, especially SIC 13),
    # petroleum refining (SIC 29), and energy utilities / pipelines (SIC 49).
    (
        r"\b(crude|oil|brent|wti|petroleum|gas|natural\s+gas|gasoline|diesel|fuel|coal|energy|lng)\b",
        {
            "sic_divisions": {"B"},
            "sic2_prefixes": {"10", "12", "13", "14", "29", "49"},
            "sectors": {"Oil and gas extraction", "Utilities", "Chemicals and pharmaceuticals", "Mining"},
            "institution_kinds": {"agency", "other"},
            "all_sectors": False,
        },
    ),
    # Equity indices and equities: Broad market equity benchmarks (S&P 500, Dow, Nasdaq, Russell, VIX)
    # and individual equity series (Yahoo series) aggregate firms across commercial sectors,
    # weighted by capitalization / size proxy from the entity spine when present, else equal weights.
    (
        r"(\b(equity|equities|stock|stocks|s&p|sp500|nasdaq|dow|russell|index|indices|vix|volatility)\b|\(yahoo,\s*[^)]+\))",
        {
            "sic_divisions": set(),
            "sic2_prefixes": set(),
            "sectors": set(),
            "institution_kinds": {"regulator", "central_bank", "government"},
            "all_sectors": True,
        },
    ),
    # Inflation and consumer prices: CPI, PCE, and PPI measure consumer basket and wholesale
    # price pressures across food, energy, manufacturing (SIC 20-39), and retail trade (SIC 50-59).
    (
        r"\b(cpi|inflation|pce|ppi|deflator|cost\s+of\s+living)\b",
        {
            "sic_divisions": {"D", "G"},
            "sic2_prefixes": {"20", "28", "50", "51", "53", "54", "58"},
            "sectors": {"Food products", "Chemicals and pharmaceuticals", "General merchandise stores", "Food stores", "Eating and drinking places"},
            "institution_kinds": {"agency", "central_bank", "government"},
            "all_sectors": False,
        },
    ),
    # Labor and employment: Nonfarm payrolls, unemployment claims, and wage indices reflect
    # macroeconomic labor market conditions spanning all industries.
    (
        r"\b(employ|employment|payroll|payrolls|jobless|unemploy|unemployment|claims|labor|labour|wage|wages)\b",
        {
            "sic_divisions": set(),
            "sic2_prefixes": set(),
            "sectors": set(),
            "institution_kinds": {"agency", "government"},
            "all_sectors": True,
        },
    ),
    # Industrial production: Manufacturing output, factory orders, and capacity utilization
    # transmit to industrial machinery (SIC 35), electronics (SIC 36), and transport equipment (SIC 37).
    (
        r"\b(industrial\s+production|manufacturing|factory|capacity\s+utilization|durable\s+goods)\b",
        {
            "sic_divisions": {"D"},
            "sic2_prefixes": {"35", "36", "37", "38"},
            "sectors": {"Industrial machinery", "Electronic equipment", "Transportation equipment", "Instruments"},
            "institution_kinds": {"agency", "government"},
            "all_sectors": False,
        },
    ),
    # Agriculture and food commodities: Agricultural crop yields and livestock prices map to
    # agriculture (SIC 01-09) and food processing (SIC 20).
    (
        r"\b(corn|wheat|soybean|grain|livestock|cattle|agriculture|crop|crops)\b",
        {
            "sic_divisions": {"A"},
            "sic2_prefixes": {"01", "02", "07", "20"},
            "sectors": {"Food products", "Agriculture"},
            "institution_kinds": {"agency"},
            "all_sectors": False,
        },
    ),
]

# Pluggable vector store and text embedder
embed_text = None
vector_store = None


def _words(text):
    return {w for w in re.findall(r"[a-z][a-z0-9&]+", (text or "").lower()) if w not in STOP and len(w) > 2}


def _sic_to_division(sic):
    try:
        code = int(str(sic)[:2])
    except (ValueError, TypeError):
        return None
    if 1 <= code <= 9:
        return "A"
    if 10 <= code <= 14:
        return "B"
    if 15 <= code <= 17:
        return "C"
    if 20 <= code <= 39:
        return "D"
    if 40 <= code <= 49:
        return "E"
    if 50 <= code <= 51:
        return "F"
    if 52 <= code <= 59:
        return "G"
    if 60 <= code <= 67:
        return "H"
    if 70 <= code <= 89:
        return "I"
    if 91 <= code <= 99:
        return "J"
    return None


def _calc_filer_weight(ent, all_sectors, target_sic_divisions, target_sic2_prefixes,
                       target_sectors, target_institution_kinds):
    if not ent:
        return 0.0
    if all_sectors:
        base = 1.0
    else:
        base = 0.0
        sic = str(ent.get("sic") or "").strip()
        sector = str(ent.get("sector") or "").strip().lower()
        kind = str(ent.get("kind") or "").strip().lower()
        eid = str(ent.get("entity_id") or "")

        # 1. Check SIC-2 prefix match
        if sic and len(sic) >= 2 and sic[:2] in target_sic2_prefixes:
            base = 1.0
        # 2. Check SIC division match
        elif sic and _sic_to_division(sic) in target_sic_divisions:
            base = 1.0
        # 3. Check sector name match
        elif sector and sector in target_sectors:
            base = 1.0
        # 4. Check institution kind match
        elif kind and kind in target_institution_kinds:
            base = 1.0
        # 5. Check well-known institutions by identifier
        elif not sic and target_institution_kinds & {"central_bank", "regulator", "government"}:
            if (eid.startswith("inst:us-fed") or eid.startswith("inst:ecb") or
                eid.startswith("inst:boe") or eid.startswith("inst:boj") or
                eid.startswith("inst:sec") or eid.startswith("inst:fdic") or
                eid.startswith("inst:occ") or eid.startswith("inst:us-treasury") or
                eid.startswith("inst:us-gov")):
                base = 1.0

    # Bring size proxy from spine if present, else equal weights (1.0)
    size_proxy = ent.get("size") or ent.get("size_proxy") or ent.get("market_cap")
    if size_proxy is not None:
        try:
            sz = float(size_proxy)
            size_factor = max(0.1, min(sz, 10.0))
        except (ValueError, TypeError):
            size_factor = 1.0
    else:
        size_factor = 1.0

    return base * size_factor


def _resolve_vector_store(vstore_arg, con):
    """Resolve vector store to a dict or lookup object `mention_id -> np.ndarray`."""
    if vstore_arg is None:
        vstore_arg = globals().get("vector_store")
    if vstore_arg is not None:
        if isinstance(vstore_arg, dict):
            return {k: np.asarray(v, dtype=np.float32) for k, v in vstore_arg.items() if v is not None}
        if hasattr(vstore_arg, "to_pydict"):
            d = vstore_arg.to_pydict()
            return {m: np.asarray(v, dtype=np.float32) for m, v in zip(d["mention_id"], d["vec"]) if v is not None}
        if hasattr(vstore_arg, "to_dict"):
            return {r["mention_id"]: np.asarray(r["vec"], dtype=np.float32) for r in vstore_arg.to_dict(orient="records") if r.get("vec") is not None}
        if isinstance(vstore_arg, str):
            import duckdb
            res = duckdb.execute("SELECT mention_id, vec FROM read_parquet(?)", [vstore_arg]).fetchall()
            return {m: np.asarray(v, dtype=np.float32) for m, v in res if v is not None}
        if hasattr(vstore_arg, "get"):
            return vstore_arg

    # Check textstore root for vectors.parquet
    vpath = os.path.join(textstore.root(), "vectors.parquet")
    if os.path.exists(vpath):
        import duckdb
        res = duckdb.execute("SELECT mention_id, vec FROM read_parquet(?)", [vpath]).fetchall()
        return {m: np.asarray(v, dtype=np.float32) for m, v in res if v is not None}

    # Check textstore root for vectors/*.parquet
    vdir = os.path.join(textstore.root(), "vectors")
    if os.path.isdir(vdir) and any(f.endswith(".parquet") for f in os.listdir(vdir)):
        import duckdb
        res = duckdb.execute("SELECT mention_id, vec FROM read_parquet(?)", [os.path.join(vdir, "*.parquet")]).fetchall()
        return {m: np.asarray(v, dtype=np.float32) for m, v in res if v is not None}

    # Check if raw_mentions has a populated vec column
    try:
        res = con.execute("SELECT mention_id, vec FROM raw_mentions WHERE vec IS NOT NULL").fetchall()
        if res:
            return {m: np.asarray(v, dtype=np.float32) for m, v in res if v is not None}
    except Exception:
        pass

    return None


def _get_vec(vstore, mid):
    if vstore is None or mid is None:
        return None
    v = vstore.get(mid)
    if v is None:
        return None
    return np.asarray(v, dtype=np.float32)


def events(q=None, start=None, end=None, as_of=None, limit=50, causal_only=None):
    """Search events by words in their titles and mentions, as of a moment."""
    qw = _words(q) if q else set()
    day = _dt.timedelta(days=1)
    lo = _dt.date.fromisoformat(str(start)) - day if start else None
    hi = _dt.date.fromisoformat(str(end)) + day if end else None
    narrowed = lo is not None or hi is not None
    con = textstore.view(as_of, causal_only=causal_only, us_only=scope.us_only(), window=(lo, hi) if narrowed else None,
                         words=None if narrowed else sorted(qw))
    narrowed = narrowed or bool(qw)
    # The date test is the same as below, made here so an open-ended search does not bring every event into
    # Python; the word test only drops rows that hold none of the words as plain text.
    having, args = [], []
    if start:
        having.append("CAST(min(m.published_at) AS DATE) >= ?")
        args.append(_dt.date.fromisoformat(str(start)))
    if end:
        having.append("CAST(min(m.published_at) AS DATE) <= ?")
        args.append(_dt.date.fromisoformat(str(end)))
    if qw:
        having.append("(%s)" % " OR ".join(
            ["contains(lower(concat_ws(' | ', ev.title, string_agg(m.what, ' | '))), ?)"] * len(qw)))
        args += sorted(qw)
    rows = con.execute("""
        SELECT ev.event_id, ev.title, ev.event_type, ev.parent_event_id, count(*) AS n_mentions,
               min(m.published_at) AS first_pub,
               string_agg(m.what, ' | ' ORDER BY m.published_at, m.mention_id) AS whats
        FROM events ev JOIN members mb USING (event_id) JOIN %s m USING (mention_id)
        GROUP BY 1, 2, 3, 4 %s""" % ("wmentions" if narrowed else "mentions",
                                     "HAVING " + " AND ".join(having) if having else ""), args).fetchall()
    out = []
    for eid, title, etype, parent, n, first, whats in rows:
        if start and first.date() < _dt.date.fromisoformat(str(start)):
            continue
        if end and first.date() > _dt.date.fromisoformat(str(end)):
            continue
        if qw and not (qw & (_words(title) | _words(whats))):
            continue
        out.append({"event_id": eid, "title": title, "event_type": etype, "parent_event_id": parent,
                    "n_mentions": n, "first_published": first.isoformat()})
    # Parents (an 8-K, a Beige Book edition) hold no mentions of their own, so
    # they are added from their matched parts.
    have = {r["event_id"] for r in out}
    parents = {}
    for r in out:
        pid = r["parent_event_id"]
        if pid and pid not in have:
            p = parents.setdefault(pid, {"event_id": pid, "n_mentions": 0, "first_published": r["first_published"],
                                         "parent_event_id": None, "parts_matched": 0})
            p["n_mentions"] += r["n_mentions"]
            p["parts_matched"] += 1
            p["first_published"] = min(p["first_published"], r["first_published"])
    if parents:
        for eid, title, etype in con.execute("SELECT event_id, title, event_type FROM events WHERE list_contains(?, event_id)",
                                             [list(parents)]).fetchall():
            parents[eid].update(title=title, event_type=etype)
        out += [p for p in parents.values() if "title" in p]
    out.sort(key=lambda r: r["event_id"])
    out.sort(key=lambda r: r["first_published"], reverse=True)       # newest first; ties in id order
    return {"as_of": con.execute("SELECT as_of FROM meta").fetchone()[0], "events": out[:limit], "total": len(out)}


def event(event_id, as_of=None, causal_only=None, with_corrections=False):
    """One event with its parts and every mention's evidence and link."""
    con = textstore.view(as_of, causal_only=causal_only, with_corrections=with_corrections, only_events=[event_id], us_only=scope.us_only())
    head = con.execute("SELECT event_id, title, event_type, parent_event_id, date_start, n_mentions "
                       "FROM event_view WHERE event_id = ?", [event_id]).fetchone()
    if not head:
        return None
    parts = [r[0] for r in con.execute("SELECT event_id FROM events WHERE parent_event_id = ?", [event_id]).fetchall()]
    ids = [event_id] + parts
    mentions = con.execute("""
        SELECT mb.event_id, m.mention_id, m.what, m.modality, m.evidence, m.published_at, d.url, d.source,
               m.extractor
        FROM members mb JOIN wmentions m USING (mention_id) JOIN wdocs d ON d.doc_id = m.doc_id
        WHERE list_contains(?, mb.event_id) ORDER BY m.published_at, m.mention_id""", [ids]).fetchall()
    return {"event_id": head[0], "title": head[1], "event_type": head[2], "parent_event_id": head[3],
            "date": head[4], "parts": parts,
            "mentions": [{"event_id": r[0], "mention_id": r[1], "what": r[2], "modality": r[3], "evidence": r[4],
                          "published_at": r[5].isoformat(), "url": r[6], "source": r[7], "extractor": r[8]}
                         for r in mentions],
            "as_of": con.execute("SELECT as_of FROM meta").fetchone()[0]}


def kind_prior(series_title):
    pri = {}
    t = (series_title or "").lower()
    for pat, table in KIND_PRIORS:
        if re.search(pat, t):
            for k, v in table.items():
                pri[k] = max(pri.get(k, 0.0), v)
    return pri


_YAHOO_TICKER = re.compile(r"\(Yahoo, ([^)]+)\)\s*$")


def corporate_actions(con, series_title, when, window_days):
    """Ex-dividends and splits of a Yahoo price series' ticker, from the day `window_days` before the move to
    the move day. Returns [] for a series that is not a Yahoo price. The view `con` already hides anything
    not yet public, and an action after the move cannot explain it, so the window stops at `when`."""
    m = _YAHOO_TICKER.search(series_title or "")
    if not m:
        return []
    lo = when - _dt.timedelta(days=window_days)
    rows = con.execute("""
        SELECT d.doc_id, d.kind, json_extract_string(d.meta, '$.ex_date'),
               CAST(json_extract(d.meta, '$.amount') AS DOUBLE), json_extract_string(d.meta, '$.ratio'),
               d.title, d.url
        FROM (SELECT * FROM (SELECT * FROM raw_documents WHERE source = 'yahoo_actions' QUALIFY %s)
              WHERE published_at <= (SELECT t FROM asof_t)) d
        WHERE json_extract_string(d.meta, '$.ticker') = ?
          AND json_extract_string(d.meta, '$.ex_date') BETWEEN ? AND ?
        ORDER BY 3""" % textstore.DOC_LATEST, [m.group(1), lo.isoformat(), when.isoformat()]).fetchall()
    return [{"doc_id": i, "action": k, "ex_date": ex, "amount_per_share": amt if k == "dividend" else None,
             "split_ratio": ratio, "on_move_day": ex == when.isoformat(), "title": t, "url": u}
            for i, k, ex, amt, ratio, t, u in rows]


def explain(series_title, when, countries=(), sectors=(), window_days=10, lag_days=3, limit=10,
            with_corrections=False, as_of_cap=None, ranking="v1", unit=None, category=None,
            embed_fn=None, vector_store=None, weights=None):
    """Rank events around a move on `when` (a date). Returns a dict with as_of and ranked events.

    `as_of_cap` (a date) is a rewound session's date: the view never looks past
    it, even when `when + lag_days` would.

    `ranking` selects the ranking engine:
    - 'v1': Baseline ranking (kind prior and word topic overlap, boosted by geographic place).
    - 'v2': Meaning ranking (concept relevance to series embedding + filer SIC transmission
            overlap + time proximity;). If no vector store or embedder is present,
            it falls back to 'v1' and states so in `ranking_used`.
    """
    if ranking not in ("v1", "v2"):
        raise ValueError("unknown ranking %r; known: 'v1', 'v2'" % (ranking,))

    when = when if isinstance(when, _dt.date) else _dt.date.fromisoformat(str(when))
    # The view ends at the END of the last window day, New York time: date-only
    # documents are stamped 23:59:59 ET, so a midnight-UTC cut dropped every
    # one of them on the window's last day (bug hunt, finding 5).
    from .textsources.fed import end_of_day
    as_of = end_of_day(when + _dt.timedelta(days=lag_days))
    if as_of_cap is not None:
        if not isinstance(as_of_cap, _dt.date):
            as_of_cap = _dt.date.fromisoformat(str(as_of_cap)[:10])
        as_of = min(as_of, end_of_day(as_of_cap))
    lo = when - _dt.timedelta(days=window_days)
    hi = when + _dt.timedelta(days=lag_days)
    # a day of slack each side: the filter below is in New York days
    con = textstore.view(as_of, with_corrections=with_corrections, us_only=scope.us_only(),
                         window=(lo - _dt.timedelta(days=1), hi + _dt.timedelta(days=2)))

    rows = con.execute("""
        SELECT ev.event_id, ev.title, ev.event_type, ev.parent_event_id,
               m.mention_id, m.what, m.macro_link, m.entity_id, m.published_at, d.url, d.source,
               en.country, m.places, en.sic, en.sector, en.kind
        FROM events ev
        JOIN members mb ON mb.event_id = ev.event_id
        JOIN wmentions m ON m.mention_id = mb.mention_id
        JOIN wdocs d ON d.doc_id = m.doc_id
        LEFT JOIN (
            SELECT entity_id, any_value(country) AS country, any_value(sic) AS sic,
                   any_value(sector) AS sector, any_value(kind) AS kind
            FROM raw_entities GROUP BY 1
        ) en ON en.entity_id = m.entity_id
        WHERE CAST(timezone('America/New_York', m.published_at) AS DATE) BETWEEN ? AND ?
        ORDER BY m.published_at, ev.event_id, m.mention_id""", [lo, hi]).fetchall()
    meta = con.execute("SELECT * FROM meta").fetchone()
    want_c = {c.upper() for c in countries}
    sw = _words(series_title) | {w for s in sectors for w in _words(s)}
    pri = kind_prior(series_title)

    seed_map = {r["entity_id"]: r for r in spine.SEED_INSTITUTIONS}

    events = {}
    for (eid, title, etype, parent, mid, what, macro, ent, pub, url, src, country, places, sic, sector, kind) in rows:
        e = events.setdefault(eid, {"event_id": eid, "title": title, "event_type": etype, "parent_event_id": parent,
                                    "mentions": [], "countries": set(), "words": set(), "first": pub,
                                    "entities": []})
        e["mentions"].append({"mention_id": mid, "what": what, "published_at": pub.isoformat(), "url": url,
                              "source": src, "entity_id": ent})
        if country:
            e["countries"].add(country.upper())
        for pl in places or []:             # a headline names countries, not companies
            if pl and len(pl) == 2:
                e["countries"].add(pl.upper())
        e["words"] |= _words(title) | _words(what) | _words(macro)
        e["first"] = min(e["first"], pub)
        if ent:
            inst = seed_map.get(ent)
            ent_kind = kind or (inst.get("kind") if inst else None)
            ent_country = country or (inst.get("country") if inst else None)
            e["entities"].append({
                "entity_id": ent,
                "country": ent_country,
                "sic": sic,
                "sector": sector,
                "kind": ent_kind,
            })

    # Decide ranking mode: check for vector store and embedder
    vstore = None
    embedder = None
    ranking_used = ranking
    if ranking == "v2":
        vstore = _resolve_vector_store(vector_store, con)
        embedder = embed_fn or embed_text
        if vstore is None or embedder is None:
            ranking_used = "v1 (no vector store)"

    ranked = []
    if ranking_used == "v2":
        # ----- V2: Meaning-based ranking (concept relevance + filer relevance + time) -----
        cfg_w = dict(DEFAULT_WEIGHTS, **(weights or {}))
        w_c = float(cfg_w["w_c"])
        w_f = float(cfg_w["w_f"])
        w_t = float(cfg_w["w_t"])

        # 1. Embed query series description
        desc_parts = [series_title]
        if category:
            desc_parts.append(str(category))
        if unit:
            desc_parts.append(str(unit))
        query_text = " ".join(desc_parts).strip()
        q_raw = embedder([query_text])
        q_vec = np.asarray(q_raw[0] if len(q_raw.shape) > 1 else q_raw, dtype=np.float32)
        q_norm = float(np.linalg.norm(q_vec))
        if q_norm > 0:
            q_vec = q_vec / q_norm

        # 2. Concept centroids visible at as_of
        cm_rows = con.execute("SELECT concept_id, mention_id FROM concept_members WHERE concept_id IS NOT NULL").fetchall()
        concept_to_mids = collections.defaultdict(list)
        mid_to_concepts = collections.defaultdict(set)
        for cid, mid in cm_rows:
            concept_to_mids[cid].append(mid)
            mid_to_concepts[mid].add(cid)

        concept_scores = {}
        for cid, mids in concept_to_mids.items():
            vecs = []
            for mid in mids:
                v = _get_vec(vstore, mid)
                if v is not None:
                    vecs.append(v)
            if vecs:
                centroid = np.mean(vecs, axis=0)
                c_norm = float(np.linalg.norm(centroid))
                if c_norm > 0:
                    centroid = centroid / c_norm
                    cos = float(np.dot(q_vec, centroid))
                    concept_scores[cid] = max(0.0, cos)

        # 3. Match series sectors
        series_str = ("%s %s" % (series_title, category or "")).lower()
        target_sic_divisions = set()
        target_sic2_prefixes = set()
        target_sectors = set(s.lower() for s in (sectors or ()))
        target_institution_kinds = set()
        all_sectors = False

        matched_any = False
        for pat, mapping in SERIES_SECTOR_MAP:
            if re.search(pat, series_str):
                matched_any = True
                if mapping.get("all_sectors"):
                    all_sectors = True
                target_sic_divisions |= mapping.get("sic_divisions", set())
                target_sic2_prefixes |= mapping.get("sic2_prefixes", set())
                target_sectors |= set(s.lower() for s in mapping.get("sectors", set()))
                target_institution_kinds |= mapping.get("institution_kinds", set())

        if not matched_any and not sectors:
            all_sectors = True

        if sectors and not all_sectors:
            target_sectors |= set(s.lower() for s in sectors)

        # 4. Score each candidate event
        for e in events.values():
            if e["event_type"] in ("ex_dividend", "stock_split"):
                continue        # corporate actions listed apart, never causes

            e_mids = [m["mention_id"] for m in e["mentions"]]
            e_concepts = set()
            for mid in e_mids:
                e_concepts.update(mid_to_concepts.get(mid, ()))

            if e_concepts:
                c_scores = [concept_scores.get(cid, 0.0) for cid in e_concepts]
                concept_rel = max(c_scores) if c_scores else 0.0
                matched_concepts = sorted(e_concepts)
            else:
                concept_rel = 0.0
                matched_concepts = []

            if e["entities"]:
                f_scores = [
                    _calc_filer_weight(ent, all_sectors, target_sic_divisions, target_sic2_prefixes,
                                       target_sectors, target_institution_kinds)
                    for ent in e["entities"]
                ]
                filer_rel = max(f_scores) if f_scores else 0.0
            else:
                filer_rel = 0.0

            days = abs((e["first"].astimezone(_NY).date() - when).days)
            time_w = 1.0 / (1.0 + days / 3.0)

            # Skip events with neither concept nor filer relevance
            if concept_rel <= 0.0 and filer_rel <= 0.0:
                continue

            score = w_c * concept_rel + w_f * filer_rel + w_t * time_w

            ranked.append({
                "event_id": e["event_id"], "title": e["title"], "event_type": e["event_type"],
                "parent_event_id": e["parent_event_id"], "first_published": e["first"].isoformat(),
                "score": round(score, 4),
                "why": {
                    "concept": round(concept_rel, 4),
                    "filer": round(filer_rel, 4),
                    "time": round(time_w, 4),
                    "days_from_move": days,
                },
                "score_parts": {
                    "concept_relevance": round(concept_rel, 4),
                    "filer_relevance": round(filer_rel, 4),
                    "time_proximity": round(time_w, 4),
                    "w_c": w_c,
                    "w_f": w_f,
                    "w_t": w_t,
                },
                "concepts": matched_concepts,
                "n_mentions": len(e["mentions"]),
                "evidence": e["mentions"][:5],
            })

    else:
        # ----- V1: Baseline ranking (kind prior and word topic overlap, place boost, time decay) -----
        for e in events.values():
            place = 1.0 if (want_c and e["countries"] & want_c) else 0.0
            topic = len(sw & e["words"]) / max(1, len(sw)) if sw else 0.0
            kind = pri.get(e["event_type"], 0.0)
            days = abs((e["first"].astimezone(_NY).date() - when).days)     # New York days, like the window
            time_w = 1.0 / (1.0 + days / 3.0)
            if e["event_type"] in ("ex_dividend", "stock_split"):
                continue        # listed apart as `corporate_actions`, never a "cause"
            relevance = 0.6 * kind + 0.4 * topic
            if relevance <= 0:
                continue
            score = relevance * (0.5 + 0.5 * place) * time_w
            ranked.append({
                "event_id": e["event_id"], "title": e["title"], "event_type": e["event_type"],
                "parent_event_id": e["parent_event_id"], "first_published": e["first"].isoformat(),
                "score": round(score, 4),
                "why": {"place": place, "topic": round(topic, 3), "kind": kind, "days_from_move": days},
                "score_parts": {"place": place, "topic": round(topic, 3), "kind": kind, "days_from_move": days},
                "n_mentions": len(e["mentions"]), "evidence": e["mentions"][:5],
            })

    # Ties are common (the score has few distinct values), so they need a fixed order: the same question
    # twice shared only 21 of 40 answers on 2026-11-24. Earliest first, then the id.
    ranked.sort(key=lambda r: (-r["score"], r["first_published"], r["event_id"]))
    own = kind_prior(series_title).get("market_move", 0) > 0
    coverage = [r for r in ranked if own and r["event_type"] == "market_move"]
    ranked = [r for r in ranked if not (own and r["event_type"] == "market_move")]

    note = (
        "Meaning ranking v2 (concept relevance to series embedding, filer SIC transmission, decayed by time). "
        "Score = w_c * concept + w_f * filer + w_t * time."
        if ranking_used == "v2" else
        "Baseline ranking (kind prior and topic, boosted by place, decayed by time). Not a causal "
        "claim: these are the dated events Kaiju knew of around the move. An empty list means no "
        "relevant event is in the store yet, not that nothing happened. For a Yahoo price series, "
        "`corporate_actions` lists its ex-dividends and splits up to the move day (price is the "
        "unadjusted close, so an ex-dividend or split shows in the level on its ex-date)."
    )

    return {
        "series": series_title, "move_date": when.isoformat(), "as_of": meta[0],
        "with_corrections": meta[1], "causal_only": meta[2], "build_id": meta[3],
        "ranking_used": ranking_used,
        "window": [lo.isoformat(), hi.isoformat()],
        "events": ranked[:limit],
        "coverage_of_the_move": coverage[:limit],
        "corporate_actions": corporate_actions(con, series_title, when, window_days),
        "note": note,
    }
