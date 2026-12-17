"""The interest profile, and the door it must never be able to close.

A design decision: a declared profile - tickers, sectors, countries,
currencies, themes, and **no position sizes** - plus implicit learning from what
actually gets opened, plus **a hard serendipity budget**. The budget is not a
nicety. Kaiju exists because you cannot know in advance which part of the world
economy matters to your book, so personalisation is useful right up until it
quietly closes the door the system was built to hold open.

The reserve is enforced in `anomaly.scan`, not here: a fixed share of the home
screen goes to high-evidence, **low-reach** findings before anything else is
placed. This module only says how *interesting* a series is; it has no way to
suppress anything, which is deliberate.

**The profile is personal and is never committed.** It lives in
`kaiju.local.json`, already gitignored, under a `profile` key:

    {"profile": {
       "countries":  ["TUR", "USA", "DEU"],
       "regions":    ["US.TX"],
       "sectors":    ["DE.C29", "C26"],
       "currencies": ["TRY", "EUR"],
       "themes":     ["semiconductors"],
       "series":     ["dol_eta539/NY.IC"]
     }}

Absent or empty, every series has equal reach and the reserve has nothing to
protect against - which is the correct behaviour on day one, not a degraded one.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import math
import os

from . import ontology
from .canvas import connect as _meta_connect, run_ddl_once as _run_ddl_once

LOCAL_CONFIG = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "kaiju.local.json")

# What a match is worth. A series *measuring* a declared entity is squarely
# what was asked for; one merely located in a declared country is adjacent.
ROLE_WEIGHT = {"measures": 1.0, "located_in": 0.6}

KINDS = {"countries": "country", "regions": "region", "sectors": "sector",
         "currencies": "currency", "themes": "theme"}


# --- the learned half of decision 6 ------------------------------------------
# "A declared profile PLUS implicit learning from what actually gets opened."
# Opening something is a weak, honest signal of interest - far weaker than
# declaring it, which is why it is capped well below a declaration and decays.

# How long an open keeps mattering. Interest moves; a series opened once last
# spring should not shape today's ranking.
HALF_LIFE_DAYS = 45.0
# The most that learned behaviour alone can contribute. A declaration is worth
# 1.0; watching can never reach that, and can never reach the 0.34 threshold
# that the serendipity reserve uses to decide what counts as low reach - so
# **learning can never evict a low-reach finding from its reserved slots.**
LEARNED_CAP = 0.30


def opens_connect():
    con = _meta_connect()
    try:
        _run_ddl_once(con, "series_open", lambda c: c.execute("""
            CREATE TABLE IF NOT EXISTS series_open (
                series_id  INTEGER NOT NULL,
                opened_at  TIMESTAMP NOT NULL,
                context    VARCHAR
            )"""))
    except Exception:
        con.close()
        raise
    return con


def record_open(series_id, context="dossier", con=None):
    """Log that a series was actually looked at. The only input to learning."""
    own = con is None
    con = con or opens_connect()
    try:
        con.execute("INSERT INTO series_open VALUES (?, now(), ?)",
                    [int(series_id), context])
        return True
    finally:
        if own:
            con.close()


def learned_scores(con=None, now=None):
    """{series_id: 0..LEARNED_CAP} from what has actually been opened.

    Exponential decay by recency, then normalised against the most-opened
    series so the scale is relative to this user's own behaviour rather than
    to an absolute count that would mean nothing on day two.
    """
    own = con is None
    con = con or opens_connect()
    try:
        rows = con.execute(
            "SELECT series_id, opened_at FROM series_open").fetchall()
    finally:
        if own:
            con.close()
    if not rows:
        return {}
    now = now or _dt.datetime.now()
    weights = {}
    for sid, at in rows:
        try:
            age = max(0.0, (now - at).total_seconds() / 86400.0)
        except TypeError:
            continue
        weights[sid] = weights.get(sid, 0.0) + math.exp(
            -age * math.log(2.0) / HALF_LIFE_DAYS)
    top = max(weights.values())
    if top <= 0:
        return {}
    return {sid: LEARNED_CAP * (w / top) for sid, w in weights.items()}


def load(path=None):
    try:
        with open(path or LOCAL_CONFIG, encoding="utf-8") as fh:
            return (json.load(fh) or {}).get("profile") or {}
    except (OSError, ValueError):
        return {}


def declared_nodes(profile):
    """The node ids a profile names, whether or not they exist in the graph."""
    out = set()
    for key, node_type in KINDS.items():
        for code in profile.get(key) or []:
            out.add(ontology.node_id(node_type, code))
    return out


def reach_map(catalogue, profile=None, con=None):
    """{series_id: 0..1}. Absent a profile, an empty map, meaning uniform reach.

    Returning `{}` rather than a map of ones matters: `scan` treats an absent
    map as "everything is equally interesting", so an unconfigured Kaiju ranks
    purely on evidence.
    """
    profile = load() if profile is None else profile
    learned = learned_scores()
    if not profile and not learned:
        return {}
    wanted = declared_nodes(profile or {})
    explicit = set(profile.get("series") or [])

    own = con is None
    con = con or ontology.connect()
    try:
        rows = con.execute(
            "SELECT series_id, node_id, role FROM series_link "
            "WHERE valid_to > current_date").fetchall()
    finally:
        if own:
            con.close()

    scores = {}
    for sid, node, role in rows:
        if node in wanted:
            scores[sid] = max(scores.get(sid, 0.0),
                              ROLE_WEIGHT.get(role, 0.5))
    if explicit:
        for c in catalogue:
            code = "%s/%s" % (c["source"], c["source_code"])
            if code in explicit or c["source_code"] in explicit:
                scores[c["series_id"]] = 1.0
    # Learning raises, and only raises. It is folded in with `max`, never
    # summed and never subtracted, so no amount of watching can lower the
    # reach of something the owner declared - or of anything else.
    for sid, w in learned.items():
        scores[sid] = max(scores.get(sid, 0.0), w)
    # Everything unmatched is genuinely low reach rather than missing, which is
    # what gives the serendipity reserve something to reserve *for*.
    for c in catalogue:
        scores.setdefault(c["series_id"], 0.0)
    return scores


def describe(catalogue, profile=None, con=None):
    """What the profile actually covers, so it can be checked rather than trusted."""
    profile = load() if profile is None else profile
    learned = learned_scores()
    if not profile and not learned:
        return {"configured": False, "learned_series": 0,
                "note": "no profile in kaiju.local.json and nothing opened "
                        "yet; every series has equal reach and ranking is "
                        "purely on evidence"}
    reach = reach_map(catalogue, profile=profile or {}, con=con)
    high = [s for s, v in reach.items() if v >= 0.34]
    return {
        "configured": bool(profile),
        "learned_series": len(learned),
        "learned_cap": LEARNED_CAP,
        "learned_half_life_days": HALF_LIFE_DAYS,
        "declared": {k: list((profile or {}).get(k) or []) for k in KINDS},
        "explicit_series": len((profile or {}).get("series") or []),
        "series_in_reach": len(high),
        "series_total": len(reach),
        "note": ("reach raises what is already significant; it can never "
                 "suppress a finding, and a fixed share of the home screen is "
                 "reserved for low-reach items regardless. Learning from what "
                 "is opened is capped below the low-reach threshold, so it "
                 "can never empty those reserved slots."),
    }
