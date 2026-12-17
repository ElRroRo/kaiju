"""The fourth yardstick: an outturn against what was actually forecast.

A design decision is explicit that this one is **best-effort only** - real
consensus (Bloomberg, Econoday, Reuters polls) is paid, so Kaiju uses the free
forecasts that exist and **labels every tile with whose expectation it is**, so
it can never be mistaken for a market expectation.

The research wave was blunt about how thin this is, and the honesty matters
more than the coverage: for roughly 150 economies, the IMF WEO twice a year is
the entire free forecast literature, and even inside covered economies the OECD
Economic Outlook is semi-annual, so a monthly scan has **no free consensus
between releases**. This module therefore covers what it covers and says so.

**What it does not do is invent a nowcast and call it consensus.** A univariate
model fitted to the same series would be measuring the series against itself -
which the own-history yardstick already does, better and without pretending it
is somebody's expectation. The nowcast (`kaiju/nowcast.py`) is a separate layer and
is not used here as a consensus.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import read

# Forecast concept -> the actual series that outturns it, by source and the
# code fragment that identifies it. Both sides must be a genuine measurement of
# the same thing; anything looser would be comparing two different questions.
CONCEPTS = {
    "GDPV_ANNPCT": {"label": "real GDP growth",
                    "worldbank": "NY_GDP_MKTP_KD_ZG"},
    "CPI_YTYPCT": {"label": "consumer price inflation",
                   "worldbank": "FP_CPI_TOTL_ZG"},
    "UNR": {"label": "unemployment rate",
            "worldbank": "SL_UEM_TOTL_ZS"},
}


# Edition order comes from OECD's own numbering ("Economic Outlook No 114"),
# so it is read rather than assumed. `current` is the newest.
def _edition_rank(label):
    if label == "current":
        return 10 ** 6
    try:
        return int(label.replace("eo", ""))
    except ValueError:
        return -1


def _forecast_index(catalogue):
    """{(iso3, concept): {edition: series_id}} across every held edition."""
    out = {}
    for c in catalogue:
        if c["source"] != "oecd_eo":
            continue
        parts = c["source_code"].split(".")
        if len(parts) != 3:
            continue
        out.setdefault((parts[0], parts[1]), {})[parts[2]] = c["series_id"]
    return out


def _actual_index(catalogue):
    """{(iso3, concept): series_id} for the outturn that answers it."""
    out = {}
    by_frag = {}
    for concept, m in CONCEPTS.items():
        by_frag[m["worldbank"]] = concept
    for c in catalogue:
        if c["source"] != "worldbank":
            continue
        parts = c["source_code"].split(".", 1)
        if len(parts) != 2:
            continue
        iso3, frag = parts
        concept = by_frag.get(frag)
        if concept:
            out[(iso3, concept)] = c["series_id"]
    return out


# Three prior errors is the floor for saying anything about a distribution at
# all, and it is genuinely thin: Kaiju holds six editions, so the ex-ante record
# is a handful of years deep and grows by two a year. Every row says how thin.
MIN_HISTORY = 3
THIN_BELOW = 8
# Pooled across countries (while every country's own record is short): misses
# from other countries before the pool says anything, and the smallest typical
# annual move a ruler may have, in the indicator's own points.
MIN_POOL = 12
SCALE_FLOOR = 0.1
# Equal misses must tie. Scaled errors that are equal in exact arithmetic
# differ in the 15th digit, and a bare `>=` then ranks them by rounding noise.
TIE = 1.0 - 1e-9


def surprises(as_of=None, catalogue=None, min_history=MIN_HISTORY):
    """Outturns that differed from the forecast on the books at the time.

    The error distribution is the country's own past forecast errors, so
    "missed by 0.4pp" is scored against how well this forecaster has done for
    this country before - not against an assumed normal. Until a country has
    `MIN_HISTORY` of its own, the miss is scored against the other countries'
    misses on the same indicator, each scaled by its own country's typical
    move; every row says which (`pooled`, `basis`).
    """
    as_of = as_of or _dt.date.today()
    cat = catalogue or read.catalog(limit=100000)
    fc = _forecast_index(cat)
    ac = _actual_index(cat)
    pairs = [(k, fc[k], ac[k]) for k in fc if k in ac]
    if not pairs:
        return []

    ids = sorted({sid for _k, eds, a in pairs
                  for sid in list(eds.values()) + [a]})
    # include_future so a forecast's forward years are visible; the vintage
    # filter still hides anything Kaiju had not ingested by `as_of`.
    panel = read.panel_as_of(ids, as_of, include_future=True)

    # Pass 1: every (country, concept)'s ex-ante forecast errors, and the
    # scale its own outturns usually move by.
    records = []
    for (iso3, concept), editions, aid in pairs:
        a = panel.get(aid) or {}
        if not a:
            continue
        # **Each edition's publication year is derived from its own horizon.**
        # OECD names its editions but does not date them, and every edition
        # Kaiju holds ends exactly two calendar years after it was published -
        # so `max year - 2` is read off the data rather than invented. Marking
        # it any more precisely would be fabricating a publication date, which
        # is the one thing a vintage must never be.
        by_year = {}
        for label, sid in editions.items():
            vals = panel.get(sid) or {}
            if not vals:
                continue
            pub_year = max(d.year for d in vals) - 2
            for d, v in vals.items():
                # Ex-ante only: the year must be later than the year the
                # edition was published. Anything else is that edition's own
                # backcast, and scoring an outturn against a backcast measures
                # two agencies disagreeing rather than anyone being surprised.
                if d.year <= pub_year:
                    continue
                prev = by_year.get(d)
                # The earliest edition that projected the year is the most
                # genuinely ex-ante statement Kaiju holds about it.
                if prev is None or _edition_rank(label) < prev[1]:
                    by_year[d] = (v, _edition_rank(label), label, pub_year)

        common = sorted(d for d in by_year if d in a)
        if not common:
            continue
        errors = [a[d] - by_year[d][0] for d in common]
        records.append({"iso3": iso3, "concept": concept, "aid": aid,
                        "editions": editions, "by_year": by_year, "a": a,
                        "common": common, "errors": errors,
                        "scale": _typical_move(a)})

    # Pass 2, the pool: each concept's errors across every country, each scaled
    # by that country's own typical annual move, so Turkey's inflation misses
    # are not measured on Switzerland's ruler.
    pooled = {}
    for r in records:
        for d, e in zip(r["common"], r["errors"]):
            pooled.setdefault(r["concept"], []).append(
                (r["iso3"], d, e / r["scale"]))

    out = []
    for r in records:
        iso3, concept, common = r["iso3"], r["concept"], r["common"]
        err, latest = r["errors"][-1], common[-1]
        hist = r["errors"][:-1]
        by_year = r["by_year"]
        if len(hist) >= min_history:
            dev = abs(err)
            n = len(hist)
            at_least = sum(1 for e in hist if abs(e) >= dev * TIE)
            basis = ("judged against this country's own %d earlier misses"
                     % n)
            thin = n < THIN_BELOW
        else:
            # **Not enough of the country's own record yet** - OECD serves
            # archived editions only from EO 114 (2023), so no country has more
            # than two ex-ante years before ~2028. Until then the miss is judged
            # against every OTHER country's misses on the same indicator, each
            # scaled by its own country's typical annual move (owner,
            # 2026-10-31). The country's own misses are excluded, so a country
            # is never its own baseline twice.
            others = [z for c, _d, z in pooled.get(concept, []) if c != iso3]
            if len(others) < MIN_POOL:
                continue
            dev = abs(err / r["scale"])
            n = len(others)
            at_least = sum(1 for z in others if abs(z) >= dev * TIE)
            n_countries = len({c for c, _d, _z in pooled[concept]
                               if c != iso3})
            basis = ("judged against %d misses across %d other countries, "
                     "each scaled by its country's typical annual move - this "
                     "country's own record is too short yet"
                     % (n, n_countries))
            thin = True
        p = (1.0 + at_least) / (1.0 + n)
        out.append({
            "country": iso3,
            "concept": concept,
            "label": CONCEPTS[concept]["label"],
            "actual_series_id": r["aid"],
            "forecast_series_id": r["editions"].get(by_year[latest][2]),
            "ref_date": latest.isoformat(),
            "actual": r["a"][latest],
            "forecast": by_year[latest][0],
            "error": err,
            "p": p,
            "n_history": n,
            "thin_history": thin,
            "pooled": len(hist) < min_history,
            "basis": basis,
            # The label a design decision insists on: whose expectation this is.
            "edition": by_year[latest][2],
            "edition_published": by_year[latest][3],
            "source_label": "OECD Economic Outlook No %s, projected before the "
                            "year began - a published forecast, not a market "
                            "expectation; %s"
                            % (by_year[latest][2].replace("eo", ""), basis),
        })
    out.sort(key=lambda r: (r["p"], -abs(r["error"])))
    return out


def _typical_move(actuals):
    """Median absolute year-on-year change of an outturn series: its ruler.

    Floored so a series that barely moves cannot turn a rounding-sized miss
    into an outlier - the same disease `_robust_z` guards against.
    """
    ds = sorted(actuals)
    moves = [abs(actuals[ds[i]] - actuals[ds[i - 1]])
             for i in range(1, len(ds))
             if actuals[ds[i]] is not None and actuals[ds[i - 1]] is not None]
    if not moves:
        return SCALE_FLOOR
    moves.sort()
    mid = len(moves) // 2
    med = (moves[mid] if len(moves) % 2
           else (moves[mid - 1] + moves[mid]) / 2.0)
    return max(med, SCALE_FLOOR)


def coverage(catalogue=None, as_of=None):
    """How much of the store this yardstick can reach, stated plainly (as it stood at `as_of`, when given)."""
    cat = catalogue if catalogue is not None else read.catalog(limit=100000, as_of=as_of, held_by=as_of)
    fc, ac = _forecast_index(cat), _actual_index(cat)
    matched = set(fc) & set(ac)
    n_exante = len(surprises(as_of=as_of, catalogue=cat))
    return {
        "forecast_series": len(fc),
        "matched_pairs": len(matched),
        "pairs_with_exante_history": n_exante,
        "why_empty": (None if n_exante else
                      "no year is both projected ex-ante by a held edition and "
                      "answered by an outturn yet, even pooled across "
                      "countries - more editions or more outturns are needed, "
                      "and neither can be hurried"),
        "countries": sorted({c for c, _ in matched}),
        "note": ("free forecasts are semi-annual and cover a minority of "
                 "economies; between releases this yardstick has nothing to "
                 "say, and says nothing rather than substituting a model"),
    }
