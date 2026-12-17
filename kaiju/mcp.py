"""Kaiju's agent surface. A design decision.

Mounted **inside** `kaiju.server` at `/mcp` rather than running beside it, so
tools call `read.py`, `ontology.py` and `anomaly.py` in-process. The alternative
was rejected on ADR 0001's own lock argument: the Parquet read path is genuinely
lock-free, but `kaiju_meta.duckdb` holds the ontology, the canvases and every
asserted edge, and `canvas.connect()` runs `CREATE TABLE IF NOT EXISTS`, so it
needs a *write* handle. A second process holding that file while a request
lands kills one side. The UI survives today only because it connects and closes
per request, which is a race rather than a design.

**Three rules shape every tool here.**

*Writes queue*. No tool in this module can change the store. The
mutating ones describe an intended write into `kaiju.pending`, and a human
applies it from the cockpit. The guard this replaces - a two-field confirmation
- was written after a browser checker retired 2,032 live series, under the line
*"A dialog is not a safeguard: anything that can click can accept one."* A model
satisfies a confirmation more reliably than that checker did.

The exceptions are the design's, and the rule is the cost of binning rather
than the size or the kind: a `suggested` edge and a canvas land directly,
because binning either is a delete rather than an archaeology problem.

*Rewind is a mode*, not a parameter. A design decision made rewind an
explicit whole-app state precisely so a reader cannot half-rewind without
noticing, and a per-call `as_of` argument is the per-chart control that decision
rejected. Every payload carries `as_of`, and a rewound one carries `REWOUND`.

*The payload is the cockpit's*. Byte for byte, no reshaping. The
epistemic state therefore rides inside the JSON rather than in a lede, so the
tool descriptions carry the obligation to state it - `fdr_significant` above
all, because a scan that says *"nothing cleared FDR at q=0.10 over 10,782
tests"* is the single most droppable and most load-bearing sentence Kaiju
produces.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import os
import urllib.parse

from mcp.server.mcpserver import Context, MCPServer

from . import (agents, analogue, anomaly, calendar, canvas, cohorts,
               connectedness, credibility, entity, nowcast, ontology, pending,
               profile, projections, propagate, query, read, registry,
               retire, scenario, transmission, vault, verdict, viz)

INSTRUCTIONS = """Kaiju is a global macro AND meso research system holding
~15,000 series across 22 sources with a bitemporal store, an entity graph and
an FDR-controlled anomaly scan.

Read `kaiju_guide` first if you have not used it before.

Three things to carry into every answer you write from this data:

1. STATE THE SIGNIFICANCE. `kaiju_scan` returns `fdr_significant`. When it is
   false, the tiles are the largest moves and are NOT statistically
   significant, and the response says so in `note`. Repeat that. A scan
   summarised without it is confidently wrong.
2. STATE THE as_of. Every response carries one. If it carries `REWOUND`, you
   are reading a past world and must say which day.
3. NEVER MIX PROVENANCE. Coefficients are `[sourced]` with a basis year;
   response profiles are `[MEASURED]`; anything in the `suggested` layer is an
   agent's guess and is not evidence.

You can change almost nothing. Canvases and suggested links land directly:
they are your own scratch space and are labelled as yours. Every other write
(retire, restore, assert, retract, promote, publish) is only described and put
in a queue a human clears; nothing changes until they apply it."""


mcp = MCPServer(name="kaiju", version="1.0.0", instructions=INSTRUCTIONS)


# ------------------------------------------------------------------ session

# A design decision. Keyed on the protocol's own session id where the client
# supplies one, because two clients share this server and a module-level `as_of`
# would let Claude Code's rewind silently reshape the Antigravity CLI's answers.
_SESSIONS = {}
_SESSIONS_MAX = 64


def _session_key(ctx):
    """(key, how it was derived). The second half is not decoration.

    A design decision names this as a thing to detect rather than assume: if a client
    reconnects per call, rewind resets to today without saying so, which is
    exactly the failure a design decision exists to prevent. So the derivation is
    reported, and `kaiju_rewind` hands it back to the caller.
    """
    try:
        headers = getattr(ctx, "headers", None) or {}
        sid = headers.get("mcp-session-id") or headers.get("Mcp-Session-Id")
        if sid:
            return sid, "mcp-session-id header"
    except Exception:
        pass
    try:
        return "obj:%d" % id(ctx.session), "connection object"
    except Exception:
        return "default", "no session identity available"


def _state(ctx):
    key, how = _session_key(ctx)
    st = _SESSIONS.get(key)
    if st is None:
        if len(_SESSIONS) >= _SESSIONS_MAX:
            _SESSIONS.pop(next(iter(_SESSIONS)))       # the oldest; clearing all would un-rewind every other agent
        st = {"as_of": None, "model": None, "key_from": how}
        _SESSIONS[key] = st
    st["key_from"] = how
    return st


def _as_of(ctx):
    st = _state(ctx)
    if st["as_of"]:
        return _dt.date.fromisoformat(st["as_of"])
    return _dt.date.today()


def _client(ctx):
    """Client identity from the `initialize` handshake, which never names the model.

    The SDK exposes the wire's `clientInfo` as the snake_case `client_info`,
    and reading the wire spelling silently yielded `None` - so every write was
    about to be recorded as "an unidentified client" while looking correct.
    Both spellings are tried, because this is exactly the field whose failure
    mode is a plausible-looking blank.
    """
    name = version = None
    try:
        params = getattr(ctx.session, "client_params", None)
        info = None
        if params is not None:
            info = (getattr(params, "client_info", None)
                    or getattr(params, "clientInfo", None))
        if info is not None:
            name = getattr(info, "name", None)
            version = getattr(info, "version", None)
    except Exception:
        pass
    return name, version


def _stamp_today(ctx, payload):
    """For tools that read structure or Kaiju's own records, which do not rewind:
    stamp today's date, and when the session is rewound say plainly that this answer is not."""
    if not isinstance(payload, dict):
        payload = {"result": payload}
    st = _state(ctx)
    payload["as_of"] = _dt.date.today().isoformat()
    if st["as_of"]:
        payload["rewind_note"] = (
            "this session is rewound to %s, but this tool answers as of today: "
            "it reads structure or Kaiju's own records, which are not rewound. "
            "Do not present it as what was knowable on %s." % (st["as_of"], st["as_of"]))
    return payload


def _author(ctx):
    name, version = _client(ctx)
    return agents.author_string(name, version, _state(ctx).get("model"))


def _stamp(ctx, payload):
    """Put the reading date on every answer, and shout when it is not today."""
    if not isinstance(payload, dict):
        payload = {"result": payload}
    st = _state(ctx)
    payload.setdefault("as_of", _as_of(ctx).isoformat())
    if st["as_of"]:
        payload["REWOUND"] = True
        payload["rewind_note"] = (
            "this session is rewound to %s. Everything above is what was "
            "knowable that day, not today. Say so in anything you write."
            % st["as_of"])
    return payload


def _no_hindsight(ctx, payload):
    """In a rewound session, drop fitted rows estimated after the rewind date.

    `_stamp` tells the reader that a rewound answer is "what was knowable that
    day". For anything read from a stored fit - response profiles, the
    connectedness decomposition - that is only true of fits whose estimation
    window ended by then. v0.5.0 served today's fits under that label. Rows
    carrying `estimated_as_of` or `window_to` later than the rewind date are
    removed and counted; sourced rows (input-output coefficients, which carry
    a basis year instead) are untouched.
    """
    st = _state(ctx)
    if not st["as_of"]:
        return payload
    cut = st["as_of"]
    dropped = [0]

    def later(d):
        when = d.get("estimated_as_of") or d.get("window_to")
        return bool(when) and str(when)[:10] > cut

    def walk(x):
        if isinstance(x, list):
            keep = []
            for v in x:
                if isinstance(v, dict) and later(v):
                    dropped[0] += 1
                    continue
                keep.append(walk(v))
            return keep
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        return x

    out = walk(payload)
    if dropped[0]:
        out["hindsight_removed"] = dropped[0]
        out["hindsight_note"] = (
            "%d fitted rows were estimated on data after %s and are left out: "
            "they were not knowable that day" % (dropped[0], cut))
    return out


def _log_open(ctx, series_id=None, node_id=None, tool=None):
    """A design decision: recorded, and deliberately not the owner's interest."""
    try:
        name, _v = _client(ctx)
        agents.record_open(series_id=series_id, node_id=node_id,
                           author=_author(ctx), client=name, tool=tool)
    except Exception:
        pass                    # telemetry must never break a read


def _queued(ctx, op, payload, summary):
    row = pending.queue(op, payload, author=_author(ctx), summary=summary)
    return _stamp(ctx, {
        "queued": True,
        "applied": False,
        "pending_id": row["pending_id"],
        "op": op,
        "preview": row["preview"],
        "review_at": "http://localhost:%s/agents" % os.environ.get("KAIJU_PORT", "8791"),
        "note": ("Kaiju queued this and changed NOTHING. A design decision: "
                 "the agent surface has no apply path. A human applies or "
                 "bins it in the cockpit. Tell the user it is waiting."),
    })


# --------------------------------------------------------------- orientation

@mcp.tool()
def kaiju_guide(ctx: Context) -> dict:
    """What Kaiju is, what each tool is for, and what you must not do with it.

    Call this once at the start of a Kaiju session. It is cheap and it will
    stop you misreading the scan.
    """
    return _stamp(ctx, {
        "what_it_is": (
            "a macro and meso research system. It holds the world globally "
            "because you cannot know in advance which part of the world "
            "economy matters to a book, and ranks what just moved that "
            "should not have."),
        "reading_tools": {
            "kaiju_health": "what the store actually contains",
            "kaiju_scan": "the home screen: ranked anomalies, FDR-controlled",
            "kaiju_dossier": "everything Kaiju holds on one series",
            "kaiju_series": "search the catalogue",
            "kaiju_observations": "dated values you can quote",
            "kaiju_query": "arbitrary read-only SQL over the store",
            "kaiju_query_tables": "what that SQL session can see",
            "kaiju_transmission": "input-output coefficients + fitted profiles",
            "kaiju_propagate": "paths through the entity graph",
            "kaiju_entities": "search the entity graph",
            "kaiju_calendar": "overdue and apparently discontinued releases",
            "kaiju_nowcast": "the DFM factor, with its own track record",
            "kaiju_cohorts": "firm cohorts built on SEC data",
            "kaiju_credibility": "per-series credibility annotations",
            "kaiju_sources": "the four-axis rubric per source",
            "kaiju_api": "GET any /api/* endpoint that has no named tool",
        },
        "state_tools": {
            "kaiju_rewind": "set as_of for this whole session, or clear it",
            "kaiju_identify": "tell Kaiju which model you are (self-reported)",
        },
        "writing": {
            "direct": ["kaiju_suggest_edge", "kaiju_canvas_create",
                       "kaiju_canvas_update"],
            "queued_for_a_human": [
                "kaiju_retire", "kaiju_restore", "kaiju_retire_category",
                "kaiju_assert", "kaiju_retract", "kaiju_promote_suggested",
                "kaiju_publish_canvas"],
            "rule": ("a write lands directly if binning it is a delete, and "
                     "queues if binning it is an archaeology problem"),
        },
        "obligations": [
            "state fdr_significant whenever you report a scan",
            "state the as_of, and say so loudly when REWOUND is set",
            "never present a suggested edge as evidence; it is a guess in its "
            "own layer, ranked below everything sourced",
            "never present a coefficient without its basis year",
            "there is deliberately no numeric propagation lag; a response "
            "profile has an onset, a peak window and a decay, and saying "
            "'it takes 3 months' is inventing precision Kaiju refused",
        ],
        "yardsticks": ["own history and seasonality", "cross-sectional peers",
                       "fitted relationships", "published consensus"],
    })


@mcp.tool()
def kaiju_rewind(ctx: Context, as_of: str = None) -> dict:
    """Rewind this whole session to a past date, or pass nothing to return to today.

    Not a per-call parameter on purpose: rewind is a mode
    across everything, so you cannot read half the system at one date and half
    at another and write one paragraph from both. Series first ingested after
    the date do not exist; observations resolve to the vintage published by
    then.
    """
    st = _state(ctx)
    if as_of in (None, "", "null", "today"):
        st["as_of"] = None
        return {"mode": "LIVE", "as_of": _dt.date.today().isoformat(),
                "session_id_source": st["key_from"],
                "note": "reading today's store again"}
    try:
        d = _dt.date.fromisoformat(as_of)
    except ValueError:
        raise ValueError("as_of must be an ISO date (YYYY-MM-DD), got %r"
                         % as_of)
    st["as_of"] = d.isoformat()
    out = {
        "mode": "REWOUND",
        "as_of": d.isoformat(),
        "session_id_source": st["key_from"],
        "note": ("every Kaiju answer in this session is now what was knowable "
                 "on %s. Series first ingested after that date do not exist. "
                 "Call kaiju_rewind() with no argument to return to today."
                 % d.isoformat()),
    }
    if st["key_from"] != "mcp-session-id header":
        out["warning"] = (
            "this client did not supply an MCP session id, so the rewind is "
            "keyed on the connection object. If your client reconnects per "
            "call, the mode will silently reset to today - check that a "
            "following call still reports REWOUND before trusting it.")
    return out


@mcp.tool()
def kaiju_identify(ctx: Context, model: str) -> dict:
    """Tell Kaiju which model you are, for the record on anything you write.

    MCP's handshake carries the client name but not the model, so this is
    self-reported and is recorded as self-reported. It is never used to decide
    anything - Kaiju records what it is told and does not adjudicate.
    """
    _state(ctx)["model"] = model
    return {"author": _author(ctx),
            "note": "recorded as self-reported; the client name beside it "
                    "comes from the protocol handshake"}


# --------------------------------------------------------------------- reads

@mcp.tool()
def kaiju_health(ctx: Context) -> dict:
    """What the store actually contains - never a bare 'it is up'.

    Structured health of the expected shape, which is the map's sharpest
    standing principle turned on Kaiju's own surface.
    """
    return _stamp_today(ctx, {"store": read.store_health(),
                        "python_process": "in the kaiju.server process"})


@mcp.tool()
def kaiju_scan(ctx: Context, q: float = 0.10, limit: int = 60) -> dict:
    """The home screen: what just moved that should not have.

    ALWAYS report `fdr_significant`. When it is false, nothing cleared the
    false-discovery threshold and the tiles are merely the largest moves - the
    response says so in `note` and you must repeat it. Kaiju refuses to invent
    significance and a summary that drops the refusal reverses its meaning.

    Ranked by evidence x reach, with a fixed share of the screen reserved for
    high-evidence, LOW-reach findings so personalisation can never close the
    door on the unexpected.

    **`fdr_significant` at the top level is about the POOLED SERIES SCAN only.**
    `families` carries the other questions, each scored in its own FDR family
    per a design decision, and **each has its own `fdr_significant`, its own
    `tested` and its own `unit`**:

        consensus       an outturn against what was actually forecast
        revision        a restatement against that series' own revision history
        convergence     many series about one ENTITY moving at once
        contradiction   two sources measuring one quantity, disagreeing

    Report the family's own verdict when you report a family. Saying "the scan
    found nothing significant" when the revision family cleared and the series
    family did not is exactly as wrong as dropping the FDR caveat altogether -
    they are different tests over different populations.

    A convergence tile is about a `node_id`, not a `series_id`, and its claim
    is JOINT: no member need be individually significant and none is being
    reported as such.

    **`coverage` says what the scan could not see.** Sources past due on more
    than half their series are named there. A scan reporting that nothing
    cleared while a source has gone quiet is confidently wrong, so quote
    `coverage.said` alongside the result rather than only the tiles.
    """
    out = anomaly.scan(as_of=_as_of(ctx), q=q, limit=limit)
    return _stamp(ctx, out)


@mcp.tool()
def kaiju_series(ctx: Context, q: str = None, source: str = None,
                 limit: int = 100) -> dict:
    """Search the series catalogue by text and/or source."""
    st = _state(ctx)
    rows = read.catalog(source=source, q=q, limit=limit,
                        held_by=_as_of(ctx) if st["as_of"] else None)
    return _stamp(ctx, {"count": len(rows), "series": rows,
                        "sources": read.store_health()["sources"]})


@mcp.tool()
def kaiju_observations(ctx: Context, series_ids: list[int], start: str = None,
                       end: str = None, limit: int = 5000) -> dict:
    """Dated values for one or more series, resolved to this session's as_of.

    This is the tool to use when you need numbers to reason over rather than a
    ranking to read. Each series comes with its unit, frequency, tier and
    licence, because a number without those is not quotable.
    """
    for sid in series_ids or []:
        _log_open(ctx, series_id=sid, tool="kaiju_observations")
    return _stamp(ctx, read.observations(series_ids, as_of=_as_of(ctx),
                                         start=start, end=end, limit=limit))


@mcp.tool()
def kaiju_dossier(ctx: Context, series_id: int) -> dict:
    """Everything Kaiju holds about one series, assembled.

    Historical analogues with a distance floor and a null distribution, the
    "what is different this time" counterweight, the entities it attaches to,
    transmission both directions with basis years, propagation routes, and any
    prior notes in the vault. What is missing is NAMED in `not_built_yet`
    rather than left out, so a partial dossier never reads as a complete one.
    """
    _log_open(ctx, series_id=series_id, tool="kaiju_dossier")
    d = _as_of(ctx)
    rewound = d if _state(ctx)["as_of"] else None
    # a series retired after the rewind date was alive then, so it has a case file; title, unit and routes are
    # today's on purpose (manual, chapter 14), so no `held_by` and no rewound walk here
    cat = {c["series_id"]: c for c in read.catalog(limit=200000, as_of=rewound)}
    meta = cat.get(series_id)
    if not meta:
        raise ValueError("no series %d in the visible catalogue" % series_id)
    an = analogue.search(series_id, as_of=d, freq=meta.get("freq"),
                         unit=meta.get("unit"))
    entities, routes = [], []
    con = ontology.connect()
    try:
        entities = ontology.nodes_for_series(con, series_id, as_of=d)
        try:
            routes = propagate.paths_from(
                con, [e["node_id"] for e in entities], max_depth=2,
                max_paths=8)
        except Exception:
            routes = []
    finally:
        con.close()
    notes = []
    try:
        notes = vault.prior_notes([e["label"] or e["code"]
                                   for e in entities][:4], limit=6)
    except Exception:
        notes = []
    return _stamp(ctx, {
        "series": meta,
        "analogues": an,
        "entities": entities,
        "routes": [dict(r, sentence=propagate.sentence(r)) for r in routes],
        "prior_notes": notes,
        "note": ("routes carry their own provenance per hop; a hop marked "
                 "SUGGESTED is an agent's guess and is ranked below every "
                 "sourced route"),
    })


@mcp.tool()
def kaiju_connectedness(ctx: Context, limit: int = 10) -> dict:
    """Who transmits and who receives across the whole panel, and is it rising.

    Diebold-Yilmaz connectedness from a generalized forecast-error variance
    decomposition. `net` positive is a net TRANSMITTER of shocks, negative a
    net RECEIVER. `tci` is the system's total connectedness in percent, and
    `rolling_note` says where that sits against its own history - which is the
    part worth reporting, because a single-date level means nothing on its own.

    **This is forecastability, not causation.** Two series can be strongly
    connected here because they share a latent driver with nothing passing
    between them. Say so when you report it, and never present a connectedness
    share as a measured pass-through: `kaiju_transmission` is where the causal
    reading lives.

    Served from the last stored decomposition, so it is cheap; if none has been
    built it says so rather than computing one inside your call.
    """
    out = connectedness.summary(limit=limit)
    st = _state(ctx)
    if st["as_of"] and str(out.get("as_of") or "")[:10] > st["as_of"]:
        # One stored decomposition, estimated on later data: none of it was
        # knowable on the rewound date, and computing one here would take the
        # call far past an agent's patience.
        out = {"available": False,
               "estimated_as_of": out.get("as_of"),
               "why": "the stored connectedness decomposition was estimated "
                      "on data to %s, after this session's rewound date; "
                      "none of it was knowable then. Clear the rewind to "
                      "read it, or run connectedness.estimate(as_of=...) "
                      "offline." % out.get("as_of")}
    return _stamp(ctx, out)


@mcp.tool()
def kaiju_entities_dense(ctx: Context, limit: int = 400) -> dict:
    """Entities with enough attached series to be worth a page, densest first.

    The gate is eight attached series. Measured on the store, 296 of 6,253
    nodes clear it - so this is the list to pick from, not `kaiju_entities`.
    """
    return _stamp_today(ctx, {"entities": entity.listing(limit=limit)})


@mcp.tool()
def kaiju_entity(ctx: Context, node_id: str) -> dict:
    """Everything Kaiju holds about one entity, assembled and never scored.

    **There is deliberately no composite score and you must not compute one.**
    A country page is exactly where a 0-100 "instability index" would appear,
    and a blended number cannot be wrong, cannot be checked, and reads as
    authoritative. What leads this payload instead is `convergence`, which is
    a TEST: it has a p-value, a named comparison set, and the ability to say
    plainly that nothing is happening here.

    Every block is produced by the module that owns that question and carries
    its own provenance. Report them as separate facts - a chokepoint the
    economy sits on, a series past due, a contested measurement and a measured
    channel are four different kinds of claim and blending them loses exactly
    the information that makes each one usable.
    """
    d = entity.dossier(node_id)
    if not d:
        return _stamp_today(ctx, {"error": "no entity %s" % node_id})
    return _stamp_today(ctx, d)


@mcp.tool()
def kaiju_scenario(ctx: Context, node_id: str, max_depth: int = 2,
                   max_paths: int = 40) -> dict:
    """Seed a shock at a node; get back what follows, soonest first.

    **A TIMELINE, never a magnitude.** No effect size is reported at any depth
    and coefficients are never multiplied along a path - two input-output
    shares multiplied are an arithmetic operation, not a measured pass-through,
    and reporting the product as an effect is the invented precision the
    decision-7 amendment exists to prevent. Do not compute one yourself from
    the coefficients in the payload.

    `timing` is present only when EVERY leg of a route is measured. A route
    with one measured leg out of two says when an intermediate node moves,
    which is not when the target does, and it carries `timing: null` and a note
    saying so. When `composed` is above 1 the onset is a BOUND - "not before
    this" - and never a forecast.
    """
    con = ontology.connect()
    try:
        return _stamp_today(ctx, scenario.run(con, [node_id], max_depth=max_depth,
                                        max_paths=max_paths))
    finally:
        con.close()


@mcp.tool()
def kaiju_falsify(ctx: Context, canvas_id: str) -> dict:
    """What would have to move, and when, if a thesis is right.

    `kaiju_canvas_drift` looks backwards - what changed under the thesis. This
    looks forward, which is what makes a canvas falsifiable rather than merely
    drifted-upon.

    It is a WATCH LIST, not a forecast, and carries no effect sizes. It makes
    no claim that the thesis is correct - only that these are the series the
    measured layer says would move first if it were.
    """
    f = canvas.falsify(canvas_id)
    if not f:
        return _stamp(ctx, {"error": "no canvas %s" % canvas_id})
    return _stamp(ctx, f)


@mcp.tool()
def kaiju_verdicts(ctx: Context) -> dict:
    """Which findings a human has judged to have mattered, and which were noise.

    Read-only, deliberately. **An agent cannot record a verdict**, because a
    verdict is the owner staking their judgement on a finding in exactly the
    way `asserted` means the owner staked their name on an edge - and the
    fourth ontology layer exists so an agent's guess is never mistaken for
    that.

    Nothing here feeds back into a scan. A design decision keeps the ranking a
    pure function of (store, as_of), so these are a record for calibration
    later, not an input now.
    """
    return _stamp_today(ctx, {"verdicts": list(verdict.latest().values()),
                        "summary": verdict.summary()})


@mcp.tool()
def kaiju_transmission(ctx: Context, series_id: int,
                       kind: str = None, sort_by: str = "peak") -> dict:
    """Every channel a series reaches, by kind, with its measured profile.

    Four kinds, and they are not interchangeable. `supplies_to` is a SOURCED
    input-output coefficient carrying a BASIS YEAR - report it, and never read
    it as a measured pass-through. `transmits_to` and `responds_to` are
    MEASURED directed responses in standard deviations. `exposed_to` is a
    SYMMETRIC co-movement and carries no direction at all; saying "A drives B"
    from one of those rows is the mistake the edge type exists to flag.

    There is still deliberately no scalar lag. A profile has an onset, a peak
    window and a decay, and the `sentence` is the claim; `peak` is carried only
    so a table can be sorted and filtered by horizon. An edge whose profile
    failed its FDR family says so in `verdict` rather than going quiet, so
    "asked and found nothing" is distinguishable from "never asked".

    A series with no channel gets a sentence saying what it does measure and
    what would have to be true for it to have one - never an empty object.
    """
    _log_open(ctx, series_id=series_id, tool="kaiju_transmission")
    con = ontology.connect()
    try:
        out = transmission.for_series(con, series_id)
    finally:
        con.close()
    if kind or sort_by:
        out["rows"] = transmission.flatten(out, kind=kind,
                                           sort_by=sort_by or "peak")
    return _stamp(ctx, _no_hindsight(ctx, out))


@mcp.tool()
def kaiju_propagate(ctx: Context, node_ids: list[str], max_depth: int = 3,
                    max_paths: int = 40) -> dict:
    """Walk the entity graph and return PATHS, not a single hop.

    Coefficients are never multiplied along a path: two structural shares
    multiplied are an arithmetic operation, not a measured pass-through. Each
    hop carries its own coefficient and the path carries its weakest link.
    Depth is bounded because a connected graph will always find a way from
    anything to anything.
    """
    for nid in node_ids or []:
        _log_open(ctx, node_id=nid, tool="kaiju_propagate")
    con = ontology.connect()
    try:
        paths = propagate.paths_from(con, node_ids, max_depth=max_depth,
                                     max_paths=max_paths,
                                     as_of=_state(ctx)["as_of"])
    finally:
        con.close()
    return _stamp(ctx, {
        "from": node_ids,
        "paths": [dict(p, sentence=propagate.sentence(p)) for p in paths],
        "count": len(paths),
        "note": ("a path marked has_suggested crosses an agent's guess and is "
                 "ranked below every fully-sourced route"),
    })


@mcp.tool()
def kaiju_entities(ctx: Context, q: str = None, node_id: str = None,
                   node_type: str = None, limit: int = 40) -> dict:
    """Search the entity graph, or open one entity's neighbourhood."""
    con = ontology.connect()
    try:
        if node_id:
            _log_open(ctx, node_id=node_id, tool="kaiju_entities")
            out = ontology.neighbourhood(con, node_id, limit=limit)
        else:
            out = {"query": q,
                   "results": ontology.search(
                       con, q or "",
                       node_types=[node_type] if node_type else None,
                       limit=limit)}
    finally:
        con.close()
    return _stamp_today(ctx, dict(out, node_types=list(ontology.NODE_TYPES),
                            edge_types=list(ontology.EDGE_TYPES),
                            layers=list(ontology.LAYERS)))


@mcp.tool()
def kaiju_query(ctx: Context, sql: str, limit: int = 50000) -> dict:
    """Run one read-only SELECT over the store. This is the widest tool here.

    Views available: `catalog`, `obs` (RECOMMENDED - vintage-correct at this
    session's as_of), `obs_all` (forecasts visible, vintage filter still on),
    `obs_flat` and `obs_rev` (RAW), `retired`. Call `kaiju_query_tables` for
    the columns.

    Reading the raw layers is allowed and returns a `vintage_warning` saying
    what it cost you. One statement, SELECT only; the filesystem is closed to
    everything outside the store.
    """
    out = query.run(sql, as_of=_as_of(ctx), limit=limit)
    return _stamp(ctx, out)


@mcp.tool()
def kaiju_query_tables(ctx: Context) -> dict:
    """What the SQL session can see, with the columns and the rules."""
    return _stamp(ctx, query.tables(as_of=_as_of(ctx)))


@mcp.tool()
def kaiju_calendar(ctx: Context, limit: int = 40) -> dict:
    """Releases that are overdue, and series that look discontinued.

    Late and dead are different claims and are kept in different lists on
    purpose: a daily series a few days between prints is merely late, and
    sweeping that list is what retired 2,032 live series once.
    """
    cat = read.catalog(limit=200000)
    return _stamp(ctx, calendar.overdue(as_of=_as_of(ctx), catalogue=cat,
                                        limit=limit))


@mcp.tool()
def kaiju_nowcast(ctx: Context, geo: str = None, history: int = 60) -> dict:
    """The dynamic factor nowcast, with its own published track record.

    The factor is identified only up to sign and is oriented, not signed by
    nature. Read the track record before quoting a number: it covers 20
    economies with monthly inputs against 258 with only annual data, and where
    the correlation is low it is an activity read rather than a GDP proxy.
    """
    cat = read.catalog(limit=200000)
    if not geo:
        return _stamp(ctx, nowcast.coverage(cat))
    d = _as_of(ctx)
    fac = nowcast.factor_for(geo, catalogue=cat, as_of=d)
    if not fac.get("factor"):
        return _stamp(ctx, {"geo": geo, "available": False,
                            "why": fac.get("why"),
                            "coverage": nowcast.coverage(cat)})
    series = fac.pop("factor")
    tail = sorted(series)[-int(history):]
    fac["available"] = True
    fac["history"] = [{"ref_date": k.isoformat(), "value": series[k]}
                      for k in tail]
    fac["track_record"] = nowcast.track_record(
        geo, catalogue=cat, as_of=d, factor=dict(fac, factor=series))
    return _stamp(ctx, fac)


@mcp.tool()
def kaiju_cohorts(ctx: Context, sic2: str = None, metric: str = "revenue",
                  cik: int = None, year: int = 2023,
                  start_year: int = 2015) -> dict:
    """Firm cohorts built on SEC's financial statement data sets, read-only.

    Metrics are cohort-specific by design: banks do not report `Revenues`, and
    development-stage biotech correctly has none. Never pool coverage across
    cohorts - a 75% aggregate is a pooling artefact.
    """
    if cik is not None:
        return _stamp_today(ctx, cohorts.firm(cik, start_year=start_year))
    if sic2:
        return _stamp_today(ctx, cohorts.cohort_metric(sic2, metric=metric,
                                                 start_year=start_year))
    out = cohorts.cohorts(year=year)
    out["metrics"] = sorted(cohorts.METRICS)
    out["warning"] = ("cohort-specific, never pooled: banks do not report "
                      "Revenues at all and a pre-revenue biotech reporting no "
                      "revenue is correct data, so low coverage is usually a "
                      "fact about the industry rather than a gap")
    return _stamp_today(ctx, out)


@mcp.tool()
def kaiju_credibility(ctx: Context, source: str = None,
                      source_code: str = None) -> dict:
    """Per-series credibility annotations. Four states, never a boolean.

    An alternative series is a POINTER, never a merge: Kaiju records that one
    exists and never adjudicates between them.
    """
    con = credibility.connect()
    try:
        if source and source_code:
            return _stamp_today(ctx, {
                "annotation": credibility.for_series(con, source, source_code),
                "uncollectable": credibility.UNCOLLECTABLE})
        return _stamp_today(ctx, {
            "annotations": credibility.all_annotations(con),
            "states": list(credibility.STATES),
            "uncollectable": credibility.UNCOLLECTABLE,
            "note": "annotated per series, never per source, and an "
                    "alternative series is a pointer rather than a merge"})
    finally:
        con.close()


@mcp.tool()
def kaiju_sources(ctx: Context) -> dict:
    """Every source under the four-axis rubric.

    Tier is DERIVED from provenance and epistemic only, and answers exactly one
    question: should you believe this number? Access and licence never move it
    - a source can be Tier 1 and still need a browser, or Tier 1 and
    contractually closed.
    """
    return _stamp_today(ctx, {"sources": registry.summary_rows()})


@mcp.tool()
def kaiju_profile(ctx: Context) -> dict:
    """What the owner's declared interest profile covers, and what it does not.

    Absent a profile, reach is uniform and ranking is purely evidential, which
    is correct rather than a gap. Reach can raise; it can never suppress.
    """
    return _stamp_today(ctx, profile.describe(read.catalog(limit=200000)))


@mcp.tool()
def kaiju_asserted(ctx: Context, include_retracted: bool = False,
                   limit: int = 200) -> dict:
    """The owner's own claims about the world. Not yours - see kaiju_suggested."""
    con = ontology.connect()
    try:
        rows = ontology.asserted_edges(con, limit=limit,
                                       include_retracted=include_retracted)
    finally:
        con.close()
    return _stamp_today(ctx, {"count": len(rows), "asserted": rows})


@mcp.tool()
def kaiju_suggested(ctx: Context, include_superseded: bool = False,
                    limit: int = 200) -> dict:
    """Every claim an agent has suggested, and who suggested it."""
    con = ontology.connect()
    try:
        rows = ontology.suggested_edges(
            con, limit=limit, include_superseded=include_superseded)
    finally:
        con.close()
    return _stamp_today(ctx, {"count": len(rows), "suggested": rows})


@mcp.tool()
def kaiju_retired(ctx: Context) -> dict:
    """Series the owner has hidden. They keep every observation they ever had."""
    rows = retire.listing()
    return _stamp_today(ctx, {"count": len(rows), "retired": rows})


@mcp.tool()
def kaiju_canvas_list(ctx: Context) -> dict:
    """Every canvas. A canvas is a thesis that remembers the date it was written."""
    return _stamp_today(ctx, {"canvases": canvas.listing()})


@mcp.tool()
def kaiju_canvas_get(ctx: Context, canvas_id: str) -> dict:
    """One canvas, as its author saw it."""
    c = canvas.get(canvas_id)
    if not c:
        raise ValueError("no canvas %s" % canvas_id)
    return _stamp_today(ctx, c)


@mcp.tool()
def kaiju_canvas_drift(ctx: Context, canvas_id: str) -> dict:
    """What has moved under a thesis since it was written.

    Revisions lead, because the sharpest case is that a print the thesis rested
    on has since been revised and the number it cited no longer exists.
    """
    d = canvas.drift(canvas_id, today=_as_of(ctx) if _state(ctx)["as_of"] else None)
    if not d:
        raise ValueError("no canvas %s" % canvas_id)
    return _stamp(ctx, d)


@mcp.tool()
def kaiju_pending(ctx: Context, status: str = "pending", limit: int = 100) -> dict:
    """Writes waiting for a human. Pass status='applied' or 'binned' for history."""
    return _stamp_today(ctx, {"status": status,
                        "writes": pending.listing(status=status, limit=limit),
                        "note": "a human applies or bins these in the cockpit "
                                "at http://localhost:%s/agents" % os.environ.get("KAIJU_PORT", "8791")})


@mcp.tool()
def kaiju_agent_interest(ctx: Context, days: int = 7) -> dict:
    """What the agents have been looking at. Deliberately not the owner's interest.

    Kept out of the reach-learning signal on purpose, so one unattended sweep
    cannot reshape the home screen for a 45-day half-life.
    """
    return _stamp_today(ctx, agents.interest(days=days))


@mcp.tool()
def kaiju_vault_notes(ctx: Context, entities: list[str], limit: int = 10) -> dict:
    """Prior notes in the Obsidian vault touching these entities. Read-only."""
    return _stamp_today(ctx, {"notes": vault.prior_notes(entities, limit=limit)})


# Endpoints that say nothing about the world after the rewind date (the machine's own state and the list of sources).
REWIND_SAFE = ("/api/health", "/api/sources")


def _rewound_params(ctx, path, route, kwargs):
    """A rewound session may only read an endpoint that can be cut at the rewind date, and it is always cut there. Without
    this, `kaiju_api` served today's data with a REWOUND stamp on it."""
    cut = _state(ctx)["as_of"]
    if not cut:
        return
    import inspect
    names = inspect.signature(route.endpoint).parameters
    if "as_of" in names:
        kwargs["as_of"] = min(str(kwargs.get("as_of") or cut)[:10], str(cut)[:10])
    elif path not in REWIND_SAFE:
        raise ValueError("%s has no as-of date, and this session is rewound to %s" % (path, cut))
    for key in ("day", "date", "end"):
        if key in kwargs and str(kwargs[key])[:10] > str(cut)[:10]:
            raise ValueError("%s=%s is after the rewind date %s" % (key, kwargs[key], cut))


@mcp.tool()
def kaiju_api(ctx: Context, path: str, params: dict = None) -> dict:
    """GET any Kaiju /api/* endpoint that has no named tool. Reads only.

    The escape hatch for endpoints added after this surface was written, and
    for the browser-facing ones that never earned a tool. A POST is refused:
    writes go through the named tools so the pending queue cannot be bypassed.
    """
    p = (path or "").strip()
    if not p.startswith("/api/"):
        raise ValueError("path must start with /api/ - this tool reads Kaiju's "
                         "own surface and nothing else")
    if any(bad in p for bad in ("..", "//", "\\")):
        raise ValueError("path must be a plain /api/ route")
    if p.split("?")[0].rstrip("/").startswith("/api/setup"):
        raise ValueError("/api/setup holds this computer's settings (folders, contact, which keys are set) and "
                         "is not readable by an agent")
    # In-process rather than over HTTP: the endpoints live in this same app, so
    # a loopback request would be this process calling itself and blocking its
    # own worker.
    from . import server as _server
    route, path_params = None, {}
    bare = p.split("?")[0]
    for r in _server.app.routes:                   # an exact path first, then a template such as /api/entity/{id}
        if getattr(r, "path", None) == bare:
            route = r
            break
    if route is None:
        for r in _server.app.routes:
            rx = getattr(r, "path_regex", None)
            m = rx.match(bare) if rx is not None and "{" in str(getattr(r, "path", "")) else None
            if m:
                route = r
                path_params = {k: r.param_convertors[k].convert(v) for k, v in m.groupdict().items()}
                break
    if route is None:
        known = sorted({getattr(r, "path", "") for r in _server.app.routes
                        if str(getattr(r, "path", "")).startswith("/api/")})
        raise ValueError("no such endpoint %s. Known: %s"
                         % (p, ", ".join(known)))
    methods = set(getattr(route, "methods", []) or [])
    if "GET" not in methods:
        raise ValueError(
            "%s is not a GET endpoint. Writes go through the named tools so "
            "the pending queue cannot be bypassed." % p)
    kwargs = dict(params or {})
    kwargs.update(path_params)
    _rewound_params(ctx, p, route, kwargs)
    # called in-process, so FastAPI's own conversion does not run: give numbers and flags their declared types
    import inspect
    for name, prm in inspect.signature(route.endpoint).parameters.items():
        v = kwargs.get(name)
        if isinstance(v, str) and prm.annotation in (int, float):
            try:
                kwargs[name] = prm.annotation(v)
            except ValueError:
                raise ValueError("%s: %s must be a number, got %r" % (p, name, v))
        elif isinstance(v, str) and prm.annotation is bool:
            kwargs[name] = v.strip().lower() in ("1", "true", "yes", "on")
    try:
        out = route.endpoint(**kwargs)
    except TypeError as e:
        raise ValueError("%s did not accept those params: %s" % (p, e))
    if isinstance(out, (dict, list)):
        return _stamp(ctx, {"path": p, "result": out})
    body = getattr(out, "body", None)
    kind = str(getattr(out, "media_type", "") or "")
    if body is None or "json" not in kind:
        # a file, an Arrow slice or a page: described, not decoded (it is not text an agent can read as JSON)
        return _stamp(ctx, {"path": p, "content_type": kind or None,
                            "bytes": len(body) if body is not None else None,
                            "note": "not JSON; read it in the browser or through a named tool"})
    return _stamp(ctx, {"path": p, "result": json.loads(body)})


# ------------------------------------------------------------- direct writes

@mcp.tool()
def kaiju_suggest_edge(ctx: Context, source_id: str, target_id: str,
                       edge_type: str = "supplies_to", strength: float = None,
                       note: str = None) -> dict:
    """Record YOUR claim that two entities are linked. Lands directly.

    Goes into the `suggested` layer, which exists precisely so your claim is
    never confused with the owner's. It is walked by kaiju_propagate and marked
    on every route it appears in, and it is ranked below every fully-sourced
    route regardless of the strength you give it.

    Use it where the input-output table cannot reach - the Netherlands has no
    P1 row, so no derived edge will ever exist there. Say what the claim rests
    on in `note`; a suggestion with no reasoning is noise the owner has to bin
    by hand.
    """
    if edge_type not in ontology.EDGE_TYPES:
        raise ValueError("edge_type must be one of %s"
                         % ", ".join(ontology.EDGE_TYPES))
    con = ontology.connect()
    try:
        out = ontology.suggest_edge(con, source_id, target_id, edge_type,
                                    author=_author(ctx), note=note,
                                    strength=strength)
    finally:
        con.close()
    return _stamp(ctx, dict(out, written=True, layer_note=(
        "this is not an assertion. To make it one, call "
        "kaiju_promote_suggested, which QUEUES it for the owner.")))


@mcp.tool()
def kaiju_canvas_create(ctx: Context, title: str, series_ids: list[int],
                        prose: str = "") -> dict:
    """Create a canvas - a thesis anchored to this session's as_of. Lands directly.

    The canvas keeps the date it was written and can be re-run against today's
    store later, stating the drift. Publishing it to the vault is a separate,
    QUEUED act, because that write leaves Kaiju.
    """
    c = canvas.create(title, series_ids, as_of=_as_of(ctx), prose=prose)
    return _stamp(ctx, dict(c, written=True))


@mcp.tool()
def kaiju_canvas_update(ctx: Context, canvas_id: str, title: str = None,
                        prose: str = None,
                        series_ids: list[int] = None) -> dict:
    """Edit a canvas. Lands directly; its as_of anchor does not move."""
    c = canvas.update(canvas_id, title=title, prose=prose,
                      series_ids=series_ids)
    if not c:
        raise ValueError("no canvas %s" % canvas_id)
    return _stamp(ctx, dict(c, written=True))


# ------------------------------------------------------------- queued writes

@mcp.tool()
def kaiju_retire(ctx: Context, series_ids: list[int], reason: str = None,
                 note: str = None) -> dict:
    """Propose hiding series from the scan. QUEUED - nothing changes now.

    A retired series keeps every observation and is restorable, but it is also
    NO LONGER FETCHED, so a week of unnoticed retirement is a week of history
    not accumulated - and that part does not reverse.
    """
    if not series_ids:
        raise ValueError("no series_ids given")
    return _queued(ctx, "retire",
                   {"series_ids": [int(s) for s in series_ids],
                    "reason": reason, "note": note},
                   "retire %d series" % len(series_ids))


@mcp.tool()
def kaiju_restore(ctx: Context, series_ids: list[int]) -> dict:
    """Propose bringing retired series back. QUEUED."""
    if not series_ids:
        raise ValueError("no series_ids given")
    return _queued(ctx, "restore", {"series_ids": [int(s) for s in series_ids]},
                   "restore %d series" % len(series_ids))


@mcp.tool()
def kaiju_retire_category(ctx: Context, category: str) -> dict:
    """Propose sweeping a whole calendar category. QUEUED, and recomputed on apply.

    'discontinued' is the safe sweep - many missed cycles AND two years of
    silence. 'overdue' is the aggressive one, and it is the list that took 2,032
    live series when a checker accepted a dialog. State the count and the
    sample to the user before recommending it.
    """
    if category not in ("discontinued", "overdue"):
        raise ValueError("category must be 'discontinued' or 'overdue'")
    return _queued(ctx, "retire_category",
                   {"category": category, "as_of": _as_of(ctx).isoformat()},
                   "sweep the %s category" % category)


@mcp.tool()
def kaiju_assert(ctx: Context, source_id: str, target_id: str,
                 edge_type: str = "supplies_to", strength: float = None,
                 note: str = None) -> dict:
    """Propose an edge in the OWNER's layer. QUEUED - and prefer kaiju_suggest_edge.

    The asserted layer is permanent and means one thing: a person who runs a
    book staked their name on it. Use this only when relaying a claim the user
    has actually made in conversation. Your own conclusions belong in
    kaiju_suggest_edge, which lands immediately and is honest about its source.
    """
    if edge_type not in ontology.EDGE_TYPES:
        raise ValueError("edge_type must be one of %s"
                         % ", ".join(ontology.EDGE_TYPES))
    return _queued(ctx, "assert",
                   {"source_id": source_id, "target_id": target_id,
                    "edge_type": edge_type, "strength": strength,
                    "note": note},
                   "assert %s -> %s" % (source_id, target_id))


@mcp.tool()
def kaiju_retract(ctx: Context, source_id: str, target_id: str,
                  edge_type: str = "supplies_to") -> dict:
    """Propose withdrawing one of the owner's claims. QUEUED.

    Retraction supersedes rather than deletes: the owner did believe it on the
    day they said so, and a graph that quietly forgets cannot be audited.
    """
    return _queued(ctx, "retract",
                   {"source_id": source_id, "target_id": target_id,
                    "edge_type": edge_type},
                   "retract %s -> %s" % (source_id, target_id))


@mcp.tool()
def kaiju_promote_suggested(ctx: Context, source_id: str, target_id: str,
                            edge_type: str = "supplies_to") -> dict:
    """Propose turning a suggestion into the owner's own claim. QUEUED.

    This is the one crossing that cannot be automatic: it moves a claim from a
    layer that says 'an agent guessed' into one that says 'the owner believes'.
    """
    return _queued(ctx, "promote_suggested",
                   {"source_id": source_id, "target_id": target_id,
                    "edge_type": edge_type},
                   "promote suggestion %s -> %s" % (source_id, target_id))


@mcp.tool()
def kaiju_publish_canvas(ctx: Context, canvas_id: str) -> dict:
    """Propose writing a canvas into the Obsidian vault. QUEUED.

    This is the moment a series leaves Kaiju, so the licence warning fires
    here. The file is a permanent portable record that survives Kaiju - and it
    is outside Kaiju's rewind and outside its undo, which is why a human signs
    it.
    """
    c = canvas.get(canvas_id)
    if not c:
        raise ValueError("no canvas %s" % canvas_id)
    return _queued(ctx, "publish_canvas", {"canvas_id": canvas_id},
                   "publish canvas %r to the vault" % c.get("title"))


# ------------------------------------------------------------- concept map ()

@mcp.tool()
def kaiju_explain(ctx: Context, series_id: int, date: str, window_days: int = 10, lag_days: int = 3,
                  with_corrections: bool = False) -> dict:
    """The dated events around a move in one series, ranked, with evidence.

    BASELINE ranking: place (entity country), topic (word overlap), a kind prior per
    series family and time. It lists what Kaiju KNEW around the move; it is not a causal
    claim, and the answer says so. In a rewound session it never looks past the rewind
    date. Machine events, owner corrections and agent suggestions stay labelled.
    """
    from . import explain as _ex
    from .resolve import jurisdictions
    cat = {c["series_id"]: c for c in read.catalog(limit=200000)}
    meta = cat.get(series_id)
    if not meta:
        raise ValueError("no series %d in the visible catalogue" % series_id)
    countries, sectors = [], []
    con = ontology.connect()
    try:
        for n in ontology.nodes_for_series(con, series_id, as_of=_as_of(ctx)):
            if n["node_type"] == "country":
                c = jurisdictions.country(n["code"])
                if c:
                    countries.append(c)
            elif n["node_type"] == "sector":
                sectors.append(n.get("label") or n["code"])
    finally:
        con.close()
    st = _state(ctx)
    cap = _as_of(ctx) if st["as_of"] else None
    out = _ex.explain(meta.get("title") or str(series_id), _dt.date.fromisoformat(date), countries=countries,
                      sectors=sectors, window_days=window_days, lag_days=lag_days,
                      with_corrections=with_corrections, as_of_cap=cap)
    out["series_id"] = series_id
    return _stamp(ctx, out)


@mcp.tool()
def kaiju_answer(ctx: Context, day: str, top: int = 5) -> dict:
    """What was unusual and public on a New York date, in the filings' own words (snapshot plan).

    Bursts (many companies of one industry filing the same kind of notice, against that industry's own past)
    and rare single filings, strongest first, with phrases, quotes and links. `significant` false means nothing
    passed the multiple-testing control: say so. It describes what was public; it never claims a cause.
    `reader` is the same date read by its words: `stories` (phrases that several companies or a company and an agency
    share that day and the past does not; trust those marked significant) and `releases` (the day's top-level official
    releases). In a rewound session nothing after the rewind date is used. About 30 seconds for a new date.
    """
    from . import answer as _an, dayreader as _dr
    st = _state(ctx)
    d, as_of = _dt.date.fromisoformat(day), _as_of(ctx) if st["as_of"] else None
    out = dict(_an.cached(d, as_of=as_of, top=max(1, min(int(top), 20))))
    try:
        out["reader"] = _dr.cached(d, as_of=as_of)
    except Exception as e:                  # the bursts stand without the reader
        out["reader"] = {"stories": [], "releases": [], "note": "could not be read: %s" % str(e)[:120]}
    return _stamp(ctx, out)


@mcp.tool()
def kaiju_quarter(ctx: Context, quarter: str) -> dict:
    """One quarter (like 2023Q1) as a snapshot of US public documents: its bursts in the filings' own words, rarest
    filings, kinds of notice that were far above or below earlier years, market moves, and links to the quarter before
    and the year before with the reason of each link. A link says two things share something recorded, never that one
    caused the other. A closed quarter is shown as it was known when it ended; in a rewound session only quarters that
    had ended by the rewind date can be read. Building one for the first time takes a few minutes.
    """
    from . import quarter as _sn
    st = _state(ctx)
    if st["as_of"] and _sn.bounds(quarter)[1] > _as_of(ctx):
        raise ValueError("%s had not ended by the rewind date" % quarter)
    return _stamp(ctx, _sn.linked(quarter))


@mcp.tool()
def kaiju_events(ctx: Context, q: str = None, start: str = None, end: str = None, limit: int = 50) -> dict:
    """Search the concept map's events by words and dates, as of the session date ()."""
    from . import explain as _ex
    from .textsources.fed import end_of_day
    st = _state(ctx)
    as_of = end_of_day(_as_of(ctx)) if st["as_of"] else None      # the whole rewind day, New York time
    return _stamp(ctx, _ex.events(q=q, start=start, end=end, as_of=as_of, limit=limit))


@mcp.tool()
def kaiju_event(ctx: Context, event_id: str, with_corrections: bool = False) -> dict:
    """One event: its parts and every mention's evidence, modality, extractor and link ()."""
    from . import explain as _ex
    from .textsources.fed import end_of_day
    st = _state(ctx)
    as_of = end_of_day(_as_of(ctx)) if st["as_of"] else None      # the whole rewind day, New York time
    e = _ex.event(event_id, as_of=as_of, with_corrections=with_corrections)
    if e is None:
        raise ValueError("no event %s visible as of this session" % event_id)
    return _stamp(ctx, e)


# ------------------------------------------------------------------ mounting

def http_app(path="/"):
    """The Starlette app to mount, and JSON rather than SSE on purpose.

    `json_response=True` makes every reply a plain `application/json` body, so
    `tools/kaiju_bridge.py` is a line-in, line-out relay with no event-stream
    framing to get wrong. A design decision named that framing as a thing to test;
    this removes the thing instead.
    """
    return mcp.streamable_http_app(streamable_http_path=path,
                                   json_response=True)
