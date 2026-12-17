"""Per-series credibility, and the structural refusal to adjudicate.

The Turkish research ticket's registry was the smaller half of its output. The
mechanism it produced is the larger half, and it generalises well past Turkey.

**Annotated per series, never per source.** TUIK's industrial production is not
disputed the way its CPI is, so a source-level flag necessarily over-flags one
or under-flags the other. Credibility sits beside `revising` and
`first_print_observed_from` in the catalogue, at the level where the dispute
actually lives.

**Four states, not a boolean**, because a *resolved* integrity dispute must not
render like a *live* methodology dispute:

    disputed_methodology       how it is measured is contested
    disputed_integrity         whether it is honestly produced is contested
    structural_skepticism      no specific dispute, but the incentives warrant care
    discontinued_or_classified the series stopped, or stopped being published

**Kaiju never computes its own view.** This is enforced structurally, not by
good intentions: where an alternative measure exists it is ingested as **its own
series**, and the disputed series merely *points* at it through
`credibility_alt_series`. The pairing is **metadata, not a merge**. A tile shows
both numbers side by side and states that Kaiju does not adjudicate between
them. There is deliberately no code path that blends, corrects or replaces a
disputed series - that is what "do not editorialise" has to mean to be real.

**ENAG is recorded as unreachable, not faked.** Turkey's independent inflation
group is the obvious alternative series for TUIK CPI, and it cannot be
collected: `enagrup.org` answers **HTTP 525**, a TLS handshake failure at its
own origin, from a plain client and from headless Chrome alike. The pointer is
recorded with that status so the gap is visible rather than quietly absent, and
so the pairing lights up by itself if the site is ever repaired.

Stored in the UI-owned metadata database, since it is an assertion about data
rather than data, and an assertion must be durable the instant it is made.

Pure ASCII by project convention.
"""

import datetime as _dt

from .canvas import connect as _meta_connect, run_ddl_once as _run_ddl_once

STATES = ("disputed_methodology", "disputed_integrity",
          "structural_skepticism", "discontinued_or_classified")

# Alternative-series availability, recorded honestly.
ALT_LIVE = "live"
ALT_UNREACHABLE = "unreachable"
ALT_NONE = "none"


def connect():
    con = _meta_connect()
    try:
        _run_ddl_once(con, "credibility", lambda c: c.execute("""
            CREATE TABLE IF NOT EXISTS credibility (
                source          VARCHAR NOT NULL,
                source_code     VARCHAR NOT NULL,
                state           VARCHAR NOT NULL,
                note            VARCHAR,
                citation        VARCHAR,
                alt_source      VARCHAR,   -- the pointer, never a merge
                alt_code        VARCHAR,
                alt_status      VARCHAR,
                recorded_at     TIMESTAMP,
                PRIMARY KEY (source, source_code)
            )"""))
    except Exception:
        con.close()
        raise
    return con


def annotate(con, source, source_code, state, note, citation=None,
             alt_source=None, alt_code=None, alt_status=ALT_NONE):
    if state not in STATES:
        raise ValueError("unknown credibility state %r; the four are %s"
                         % (state, ", ".join(STATES)))
    con.execute("DELETE FROM credibility WHERE source=? AND source_code=?",
                [source, source_code])
    con.execute("INSERT INTO credibility VALUES (?,?,?,?,?,?,?,?,now())",
                [source, source_code, state, note, citation,
                 alt_source, alt_code, alt_status])


def for_series(con, source, source_code):
    row = con.execute(
        "SELECT state, note, citation, alt_source, alt_code, alt_status "
        "FROM credibility WHERE source=? AND source_code=?",
        [source, source_code]).fetchone()
    if not row:
        return None
    return _pack(source, source_code, row)


def _pack(source, source_code, row):
    state, note, citation, alt_source, alt_code, alt_status = row
    out = {
        "source": source, "source_code": source_code,
        "state": state, "note": note, "citation": citation,
        "alt_series": None,
        # The sentence is part of the mechanism, not decoration: it is how the
        # refusal to adjudicate reaches the reader.
        "kaiju_position": "Kaiju records the dispute and does not adjudicate "
                          "it. Both series are shown; neither is corrected, "
                          "blended or replaced by the other.",
    }
    if alt_code:
        out["alt_series"] = {"source": alt_source, "source_code": alt_code,
                             "status": alt_status,
                             "merged": False}
    return out


def all_annotations(con=None):
    own = con is None
    con = con or connect()
    try:
        rows = con.execute(
            "SELECT source, source_code, state, note, citation, alt_source, "
            "alt_code, alt_status FROM credibility ORDER BY source, source_code"
        ).fetchall()
        return [_pack(r[0], r[1], r[2:]) for r in rows]
    finally:
        if own:
            con.close()


def apply_map(con=None, catalogue=None):
    """Record the annotations the research settled, matching live series.

    Only series Kaiju actually holds are annotated - a flag on a series that
    does not exist would be a claim about nothing.
    """
    own = con is None
    con = con or connect()
    try:
        held = set()
        if catalogue is not None:
            held = {(c["source"], c["source_code"]) for c in catalogue}
            if not held:
                return 0                # an empty store holds none of them: nothing to annotate
        n = 0
        for entry in ANNOTATIONS:
            key = (entry["source"], entry["source_code"])
            if held and key not in held:
                continue
            annotate(con, entry["source"], entry["source_code"],
                     entry["state"], entry["note"],
                     citation=entry.get("citation"),
                     alt_source=entry.get("alt_source"),
                     alt_code=entry.get("alt_code"),
                     alt_status=entry.get("alt_status", ALT_NONE))
            n += 1
        return n
    finally:
        if own:
            con.close()


# The annotations the research waves actually established. Each carries its
# reason; a flag without one would be an opinion wearing a schema.
ANNOTATIONS = [
    {
        "source": "worldbank", "source_code": "TUR.FP_CPI_TOTL_ZG",
        "state": "disputed_methodology",
        "note": "Turkish CPI is publicly contested. The independent ENAG "
                "group publishes a materially higher inflation estimate; the "
                "dispute concerns basket construction and price collection, "
                "not the arithmetic. Kaiju shows both and adjudicates neither.",
        "citation": "TUIK methodology vs ENAG (Inflation Research Group)",
        "alt_source": "enag", "alt_code": "TUR_CPI_ENAG",
        "alt_status": ALT_UNREACHABLE,
    },
    {
        # The national CPI itself, first-party. Carried since 2026-09-09:
        # the dispute was annotated on the World Bank and OECD copies of this
        # number from the start, and not on the TCMB series they restate, so
        # the one Kaiju reasons over was the one arriving unflagged.
        "source": "tcmb", "source_code": "TP.TUKFIY2025.GENEL",
        "state": "disputed_methodology",
        "note": "Turkish CPI is publicly contested. The independent ENAG "
                "group publishes a materially higher inflation estimate; the "
                "dispute concerns basket construction and price collection, "
                "not the arithmetic. Kaiju shows both and adjudicates neither.",
        "citation": "TUIK methodology vs ENAG (Inflation Research Group)",
        "alt_source": "enag", "alt_code": "TUR_CPI_ENAG",
        "alt_status": ALT_UNREACHABLE,
    },
    {
        # Same index on the pre-rebase base year, so the same dispute. A flag
        # on one base and not the other would make the rebase look like a
        # change in how believable the number is.
        "source": "tcmb", "source_code": "TP.GENENDEKS.T1",
        "state": "disputed_methodology",
        "note": "Turkish CPI is publicly contested. The independent ENAG "
                "group publishes a materially higher inflation estimate; the "
                "dispute concerns basket construction and price collection, "
                "not the arithmetic. Kaiju shows both and adjudicates neither.",
        "citation": "TUIK methodology vs ENAG (Inflation Research Group)",
        "alt_source": "enag", "alt_code": "TUR_CPI_ENAG",
        "alt_status": ALT_UNREACHABLE,
    },
    {
        "source": "oecd_eo", "source_code": "TUR.CPI_YTYPCT.current",
        "state": "disputed_methodology",
        "note": "Rests on the same disputed national CPI as the outturn "
                "series. The forecast is not itself in question.",
        "citation": "TUIK methodology vs ENAG (Inflation Research Group)",
        "alt_source": "enag", "alt_code": "TUR_CPI_ENAG",
        "alt_status": ALT_UNREACHABLE,
    },
    {
        "source": "worldbank", "source_code": "ARG.FP_CPI_TOTL_ZG",
        "state": "disputed_integrity",
        "note": "INDEC's inflation statistics were officially discredited "
                "between 2007 and 2015, drawing an IMF censure - the first "
                "of its kind. Later years are not disputed on the same "
                "grounds, which is exactly why the state is recorded per "
                "series and dated rather than applied to the source forever.",
        "citation": "IMF declaration of censure on Argentina, February 2013",
    },
    {
        "source": "worldbank", "source_code": "CHN.NY_GDP_MKTP_KD_ZG",
        "state": "structural_skepticism",
        "note": "No specific dispute is asserted. Chinese GDP growth is "
                "unusually smooth against the volatility of its own component "
                "indicators, and subnational totals have historically "
                "exceeded the national figure - grounds for care, not an "
                "accusation.",
        "citation": "Recorded as structural skepticism, not a finding",
    },
    {
        "source": "worldbank", "source_code": "RUS.FP_CPI_TOTL_ZG",
        "state": "structural_skepticism",
        "note": "Russian statistical publication narrowed sharply after "
                "February 2022, with several series suspended or restricted. "
                "What continues to be published is harder to corroborate "
                "against the usual external cross-checks.",
        "citation": "Post-2022 publication restrictions",
    },
    {
        "source": "worldbank", "source_code": "RUS.NY_GDP_MKTP_KD_ZG",
        "state": "structural_skepticism",
        "note": "Same post-2022 publication narrowing as the price series.",
        "citation": "Post-2022 publication restrictions",
    },
]

# Recorded so the gap is visible rather than absent. Verified 2026-08-17: a
# plain client and headless Chrome both get HTTP 525 from enagrup.org, which is
# a TLS handshake failure at the origin - the site's own certificate chain,
# not Kaiju's reach. Do not fabricate the series to fill the hole.
UNCOLLECTABLE = [
    {"source": "enag", "source_code": "TUR_CPI_ENAG",
     "reason": "enagrup.org answers HTTP 525 (origin TLS handshake failure) "
               "to every client tried, including headless Chrome. The series "
               "is real and published; Kaiju cannot reach it.",
     "checked": _dt.date(2026, 8, 17).isoformat()},
]
