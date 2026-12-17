"""Kaiju's UI server. FastAPI on port 8791.

Design decision of 2026-08-16: the first plan named a stdlib
`BaseHTTPRequestHandler`, to match sibling tools. A framework is used
instead, and `perspective-python` shipping an official Starlette handler
(`perspective/handlers/starlette.py`) makes FastAPI Perspective's own supported
integration path rather than a generic preference - so if Kaiju ever needs a
server-side Perspective table, the road is already paved.

**This process never writes the observations.** It reads them as Parquet, through
`kaiju.read`; ingest owns the Parquet and `kaiju_sync.duckdb` (ADR 0001). What it
does write is the user's own record: the settings (Setup), canvases, retirements,
assertions, the agents' queue once a human applies it, and its caches.

Run:  python -m kaiju.server        ->  http://localhost:8791
"""

import contextlib as _contextlib
import datetime as _dt
import functools
import io
import json
import os
import re
import sys

import pyarrow as pa
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from kaiju import (agents, analogue, anomaly, calendar, canvas, cohorts,
                   credibility, entity, nowcast, ontology, pending, profile,
                   connectedness, projections, propagate, read, registry,
                   retire, scenario, transmission, vault, verdict)
from kaiju import scope as _scope
from kaiju import version as _version
from kaiju import viz

HERE = os.path.dirname(os.path.abspath(__file__))
from kaiju import paths as _paths  # noqa: E402
STATIC_DIR = _paths.static()           # beside the package in a checkout, under share/ in a wheel install
PORT = int(os.environ.get("KAIJU_PORT", "8791"))

# --------------------------------------------------------------- agent surface
#
# A design decision mounts the MCP layer INSIDE this process rather than
# beside it, so its tools reach `read`, `ontology` and `anomaly` directly and
# nothing else ever needs a handle on `kaiju_meta.duckdb`. Two consequences are
# wired here and nowhere else:
#
#   - the session manager has to run for the life of the app, or `/mcp`
#     answers the first request and fails the second;
#   - `kaiju.mcp` imports this module lazily (inside `kaiju_api`), so the
#     import here is one-directional and safe.
#
# `json_response=True` is deliberate: it makes every MCP reply a plain JSON
# body rather than an event stream, which is what lets `tools/kaiju_bridge.py`
# be a line-in, line-out relay. A design decision flagged SSE framing as a risk to
# test; this removes the risk instead of testing it.
from kaiju import mcp as _agent_mcp                              # noqa: E402

_MCP_APP = _agent_mcp.http_app("/")


@_contextlib.asynccontextmanager
async def _lifespan(_app):
    from kaiju import readers as _readers
    _readers.reopen()
    try:
        async with _agent_mcp.mcp.session_manager.run():
            yield
    finally:
        _readers.shutdown()                 # whatever reader is still up stops with the server


app = FastAPI(title="Kaiju", docs_url="/api/docs", redoc_url=None,
              lifespan=_lifespan)
app.mount("/mcp", _MCP_APP)

# The server listens on 127.0.0.1 only, but a web page open in the same browser can still reach it: by a
# cross-site POST, or by DNS rebinding (a site whose name is made to resolve to 127.0.0.1, so the browser treats
# Kaiju as that site). Two checks close both. Every request must name this machine in its Host header, which a
# rebinding page cannot fake. Every write outside /mcp must carry an X-Kaiju header, which a cross-site page
# cannot send without a CORS preflight this server never grants. Kaiju's own pages send it. KAIJU_ALLOWED_HOSTS
# (comma-separated) adds host names, for example when another local tool reaches Kaiju under its own name.
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1", "testserver"} | {
    h.strip().lower() for h in os.environ.get("KAIJU_ALLOWED_HOSTS", "").split(",") if h.strip()}
_WRITES = {"POST", "PUT", "PATCH", "DELETE"}


def _host_name(host):
    host = (host or "").strip().lower()
    if host.startswith("["):
        return host.split("]")[0] + "]"
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class _LocalOnly:
    """Pure ASGI, so the streamed /mcp responses pass through untouched."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            headers = {k.lower(): v for k, v in scope.get("headers") or []}
            host = _host_name(headers.get(b"host", b"").decode("latin-1"))
            why = None
            if host and host not in _LOCAL_HOSTS:
                why = ("Kaiju answers only requests addressed to this machine (localhost or 127.0.0.1), not "
                       "to %s. Set KAIJU_ALLOWED_HOSTS to add a name." % host)
            elif (scope.get("method") in _WRITES and not scope.get("path", "").startswith("/mcp")
                    and not headers.get(b"x-kaiju")):
                why = "Changes are made from Kaiju's own pages, which send an X-Kaiju header."
            if why:
                from fastapi.responses import JSONResponse
                await JSONResponse({"detail": why}, status_code=403)(scope, receive, send)
                return
        await self.inner(scope, receive, send)


app.add_middleware(_LocalOnly)


@app.exception_handler(read.StoreNotReady)
async def _store_not_ready(request, exc):
    # A new install before its first download: every route says so the same way, never with a 500.
    from fastapi.responses import JSONResponse
    return JSONResponse({"detail": str(exc)}, status_code=503)


def _remote_health():
    """Colab-routed sources: last success and any outstanding problem (kaiju.remote)."""
    try:
        from . import remote
        return remote.health()
    except Exception as e:      # health must never fail because of this
        return {"error": "%s: %s" % (type(e).__name__, e)}


@app.get("/api/health")
def health():
    """Structured health, never a bare 200.

    The map's sharpest standing principle - health is structured data of the
    expected shape, never a status code - was learned from other people's
    sources. It applies to Kaiju's own surface too: a UI that answered 200
    while the store was empty would be the same lie TCMB's tutorial path tells.
    """
    store = read.store_health()
    return {
        "service": "kaiju",
        "version": _version.VERSION,
        "commit": _version.commit(),
        "port": PORT,
        "as_of_default": _dt.date.today().isoformat(),
        "python": sys.version.split()[0],
        "store": store,
        "remote": _remote_health(),
        "readers": _readers_health(),
        "ok": store["catalog_present"] and store["series"] > 0,
    }


def _readers_health():
    try:
        from kaiju import readers
        s = readers.status()
        return {k: s.get(k) for k in ("mode", "state", "detail", "device", "last_error")}
    except Exception as e:      # health must never fail because of this
        return {"error": "%s: %s" % (type(e).__name__, e)}


@app.get("/api/readers/status")
def api_readers_status():
    """What Kaiju's filing readers are doing now (kaiju.readers): the date page polls it while a day is read."""
    from kaiju import readers
    return readers.status()


def _date(s, name, required=False):
    if not s:
        if required:
            raise HTTPException(400, "%s is required, as an ISO date (YYYY-MM-DD)" % name)
        return None
    try:
        return _dt.date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, "%s must be an ISO date (YYYY-MM-DD), got %r"
                            % (name, s))


@app.get("/api/series")
def series(source: str = None, q: str = None, limit: int = 2000, as_of: str = None):
    """The catalogue. Feeds the picker; never the grid. Rewound, it lists only what Kaiju held by that day."""
    d = _date(as_of, "as_of") if as_of else None
    try:
        rows = read.catalog(source=source, q=q, limit=limit, as_of=d, held_by=d)
    except read.StoreNotReady as e:
        raise HTTPException(503, str(e))
    return {"count": len(rows), "series": rows}


# A design decision forbids scan state outside the store, but it does not
# forbid *memoising* a scan keyed by the store itself - and the map left that
# open as a performance question unanswerable before the scan existed. It
# exists now, and the catalogue went from 4,335 series to five figures.
#
# The key is the catalogue's own modification time, which is honest rather than
# convenient: `export_catalog` calls `flush()` and then rewrites the file, so
# that timestamp moves exactly when the store does and never otherwise. Keying
# on wall-clock minutes would have been the thing a design decision actually forbids,
# because a rewound scan could then return a different answer at 09:00 than at
# 09:05 from identical inputs.
_SCAN_CACHE = {}
# Enough to hold several declared profiles at once, because switching focus
# and switching back is the working pattern this memo now supports.
_SCAN_CACHE_MAX = 12


def _store_version():
    try:
        return os.path.getmtime(read.CATALOG)
    except OSError:
        return 0.0


def _profile_version():
    """What the owner has declared, which is part of what a scan depends on.

    **The memo was keyed on the store alone, and that was wrong the moment a
    profile existed.** Reach is an input to the ranking, so a scan is a
    function of `(store, as_of, profile)` - but the key only carried the
    store's version, and editing `kaiju.local.json` does not touch
    `catalog.parquet`. The effect was that changing your declared interests did
    nothing visible until the next nightly ingest, up to twenty-four hours
    later, while the screen went on serving a ranking weighted for interests
    you no longer held.

    It never bit before because the profile was empty and reach was uniform.
    A design decision's purity is unaffected either way: reach can only ever RAISE
    what is already significant, so this changes the order of the screen and
    never what cleared FDR.

    **Keyed on the CONTENT, not the file's mtime.** Switching focus and
    switching back is the actual working pattern - a month on Australia, then
    back to the US - and an mtime key makes the return trip a fresh
    thirty-second scan even though that exact ranking was computed an hour
    ago. Hashing what was declared means a profile you have used before is
    still in the memo when you come back to it.
    """
    try:
        return json.dumps(profile.load(), sort_keys=True)
    except Exception:
        return ""


def _cached_scan(d, q=0.10, limit=60):
    """One memoised scan, shared by every route that needs one.

    The memo used to live inside `/api/scan`, so `/api/entity` - which needs a
    scan only to filter tiles down to one entity - re-ran the whole thing and
    took 47 seconds per page view. A scan is pure in `(store, as_of)`, which is
    exactly the property that makes sharing it safe.
    """
    key = (d, q, limit, _store_version(), _profile_version())
    hit = _SCAN_CACHE.get(key)
    if hit is not None:
        return hit
    out = None
    if d is None and anomaly.scan is getattr(anomaly, "_orig_scan", None):
        from kaiju import preload as _pl
        out = _pl.load_scan(q=q, limit=limit)
    if out is None:
        out = anomaly.scan(as_of=d, q=q, limit=limit)
    if len(_SCAN_CACHE) >= _SCAN_CACHE_MAX:
        _SCAN_CACHE.clear()     # a new store version invalidates all of it
    _SCAN_CACHE[key] = out
    return out


@app.get("/api/scan")
def api_scan(as_of: str = None, q: float = 0.10, limit: int = 60):
    """The home screen: what just moved that shouldn't have.

    Pure in `(store, as_of)` by a design decision, so moving `as_of` back
    re-runs the whole ranking on what was knowable then rather than filtering
    today's answer.
    """
    try:
        return _cached_scan(_date(as_of, "as_of"), q, limit)
    except read.StoreNotReady as e:
        raise HTTPException(503, str(e))


@app.get("/api/dossier")
def api_dossier(series_id: int, as_of: str = None):
    """The design's assembled dossier, as far as it is built.

    Analogues and their counterweight today; transmission paths and prior notes
    when the ontology and vault indexing exist. What is missing is named in the
    response rather than left out, so the reader is never shown a partial
    dossier that looks complete.
    """
    d = _date(as_of, "as_of")
    try:
        # a series retired after a rewind date was alive then; the case file's title and unit are today's (chapter 14)
        cat = {c["series_id"]: c for c in read.catalog(limit=100000, as_of=d if as_of else None)}
    except read.StoreNotReady as e:
        raise HTTPException(503, str(e))
    meta = cat.get(series_id)
    if not meta:
        raise HTTPException(404, "no series %d" % series_id)

    an = analogue.search(series_id, as_of=d, freq=meta.get("freq"),
                         unit=meta.get("unit"))
    peers = []
    code = meta["source_code"]
    if "." in code:
        leaf = code.rsplit(".", 1)[1]
        peers = [c["series_id"] for c in cat.values()
                 if c["source"] == meta["source"]
                 and c["source_code"].endswith("." + leaf)
                 and c["series_id"] != series_id][:24]
    different = []
    if an["matches"] and peers:
        rows = analogue.whats_different(series_id, an["matches"][0]["from"],
                                        peers, as_of=d)
        for r in rows[:6]:
            m = cat.get(r["series_id"], {})
            different.append({"code": m.get("source_code"),
                              "title": m.get("title"),
                              "distance": r["distance"]})
    # --- transmission, per a design decision as amended by design --------
    # A *sourced coefficient* and a *qualitative reach bucket*, with the basis
    # year on every row. Never a numeric lag: no free I-O source supplies one,
    # and inventing it is the precision this amendment exists to prevent.
    #
    # **This was a third implementation of the same question, and a dead one.**
    # `grep "d.transmission"` over static/index.html returns nothing - the
    # frontend fetches /api/transmission separately and has never read this
    # block. Three copies drifted apart: the dedicated route grew route
    # walking, asserted hoisting and an explanation for a series with no
    # channel, the agent surface grew none of them, and this one grew none of
    # them either. The industry rows below are kept because the dossier's
    # `not_built_yet` note is about them specifically; everything else now
    # comes from the one resolver.
    entities, upstream, downstream = [], [], []
    transmission_routes = []
    transmission_block = {}
    route_error = None
    ocon = ontology.connect()
    try:
        entities = ontology.nodes_for_series(ocon, series_id, as_of=d)
        transmission_block = transmission.for_series(ocon, series_id)
        for e in entities:
            if e["node_type"] != "sector":
                continue
            # How this series is attached decides what the coefficients below
            # are actually about. A series linked as `measures_detail` is a
            # sub-industry of the sector the I-O table describes, and one
            # linked as `measures_partial` sits across two of them. Rendering
            # either one's coefficients without saying so would attribute a
            # whole division's supply chain to a slice of it - the invented
            # precision the decision-7 amendment exists to prevent.
            via = {
                "measures_detail": ("these coefficients describe %s as a "
                                    "whole; this series measures one industry "
                                    "inside it" % (e["code"],)),
                "measures_partial": ("this series straddles more than one "
                                     "industry in the input-output table; %s "
                                     "is one of them" % (e["code"],)),
            }.get(e.get("role"))
            for row in ontology.edges_from(ocon, e["node_id"], "supplies_to"):
                a = (row["layers"].get("derived") or {}).get("value")
                downstream.append({
                    "code": row["code"], "label": row["label"],
                    "coefficient": a, "reach": ontology.reach_bucket(a),
                    "basis": (row["layers"].get("derived") or {}).get("basis"),
                    "via": via, "entity": e["code"],
                    "disagreement": row["disagreement"]})
            tbl = ontology.live_table(ocon)
            rows = ocon.execute("""
                SELECT e.source_id, e.value, e.basis, n.label, n.code
                FROM %s e LEFT JOIN node n ON n.node_id = e.source_id
                WHERE e.target_id = ? AND e.edge_type = 'supplies_to'
                  AND e.layer = 'derived' AND e.superseded_at IS NULL
                ORDER BY e.value DESC LIMIT 12""" % tbl,
                [e["node_id"]]).fetchall()
            for src, val, basis, label, code in rows:
                upstream.append({"code": code, "label": label,
                                 "coefficient": val,
                                 "reach": ontology.reach_bucket(val),
                                 "via": via, "entity": e["code"],
                                 "basis": basis})
        # Whether the graph can say anything at all about this series, which
        # is a different question from whether its own sector has edges.
        try:
            transmission_routes = propagate.paths_from(
                ocon, [e["node_id"] for e in entities], max_depth=2,
                max_paths=8)
        except Exception as exc:
            # A bare swallow here made a BROKEN walk indistinguishable from a
            # genuinely unconnected series, which is the one distinction this
            # panel exists to preserve everywhere else.
            transmission_routes = []
            route_error = "the graph walk failed: %s" % exc
    finally:
        ocon.close()

    notes = []
    try:
        names = [e["label"] or e["code"] for e in entities][:4]
        notes = vault.prior_notes(names, limit=6)
    except Exception:
        notes = []

    missing = {}
    # Only "not built" when there is genuinely nothing - a routes table sitting
    # under the words "not built yet" is the panel arguing with itself.
    if not (upstream or downstream) and not transmission_routes \
            and not transmission_block.get("applies"):
        missing["transmission"] = (route_error or (
            "no input-output edges for this series' entities - run "
            "tools/build_io_edges.py, or the sector may be outside the "
            "countries built so far"))
    return {
        "series": meta,
        "analogues": an,
        "whats_different": different,
        "entities": entities,
        "transmission": transmission_block,
        "prior_notes": notes,
        "not_built_yet": missing,
    }


class CanvasIn(BaseModel):
    title: str
    series_ids: list[int]
    as_of: str = None
    prose: str = ""


@app.get("/api/canvas")
def canvas_list():
    return {"canvases": canvas.listing(),
            "vault": {"root": vault.vault_root(),
                      "available": vault.available()}}


@app.post("/api/canvas")
def canvas_create(body: CanvasIn):
    """Promote a selection to a canvas. It carries the as_of it was born with.

    A design decision: a thesis is a rewind anchor, so the date is part of the
    object rather than a view setting.
    """
    cid = canvas.create(body.title, body.series_ids,
                        as_of=_date(body.as_of, "as_of"), prose=body.prose)
    return canvas.get(cid)


@app.get("/api/canvas/{canvas_id}")
def canvas_get(canvas_id: str):
    c = canvas.get(canvas_id)
    if not c:
        raise HTTPException(404, "no canvas %s" % canvas_id)
    return c


@app.post("/api/canvas/{canvas_id}")
def canvas_update(canvas_id: str, body: CanvasIn):
    c = canvas.update(canvas_id, title=body.title, prose=body.prose,
                      series_ids=body.series_ids)
    if not c:
        raise HTTPException(404, "no canvas %s" % canvas_id)
    return c


@app.get("/api/canvas/{canvas_id}/drift")
def canvas_drift(canvas_id: str, as_of: str = None):
    """What has moved under this thesis since it was written.

    The toggle a design decision describes: the canvas defaults to what its author
    saw, and this is the other half - what today's store says instead, with
    revisions called out because a thesis may rest on a number that no longer
    exists.
    """
    d = canvas.drift(canvas_id, today=_date(as_of, "as_of") if as_of else None)
    if not d:
        raise HTTPException(404, "no canvas %s" % canvas_id)
    return d


@app.get("/api/canvas/{canvas_id}/falsify")
def canvas_falsify(canvas_id: str, max_depth: int = 2):
    """What would have to move, and when, if this thesis is right.

    `drift` looks backwards and this looks forwards, which is what makes a
    canvas falsifiable rather than merely drifted-upon. It is a watch list and
    carries no effect sizes - see `kaiju/scenario.py` on why composing those
    would be inventing precision the store does not hold.
    """
    f = canvas.falsify(canvas_id, max_depth=max_depth)
    if not f:
        raise HTTPException(404, "no canvas %s" % canvas_id)
    return f


@app.get("/api/entities/dense")
def api_entities_dense(limit: int = 400):
    """Entities with enough attached series to be worth opening."""
    return {"entities": entity.listing(limit=limit)}


@app.get("/api/entity/{node_id:path}")
def api_entity(node_id: str, as_of: str = None):
    """Everything Kaiju holds about one entity, assembled and never scored.

    The convergence test leads the page. There is deliberately no composite
    number - see `kaiju/entity.py` on why a country page is exactly where one
    would appear and exactly where it must not.
    """
    day = _date(as_of, "as_of")
    if day is None and entity.dossier is getattr(entity, "_orig_dossier", None):
        from kaiju import preload as _pl
        pre = _pl.load_entity(node_id)
        if pre is not None:
            return pre
    try:
        # The shared memo, not a fresh scan. This page needs one only to filter
        # tiles to this entity, and re-running it cost 47 seconds a view.
        scan = _cached_scan(day)
    except read.StoreNotReady as e:
        raise HTTPException(503, str(e))
    d = entity.dossier(node_id, as_of=day, scan=scan)
    if not d:
        raise HTTPException(404, "no entity %s" % node_id)
    return d


@app.get("/api/scenario")
def api_scenario(node_id: str = Query(...), max_depth: int = 2,
                 max_paths: int = 40):
    """Seed a shock at a node and get back what follows, soonest first.

    A timeline, never a magnitude: no effect size is reported at any depth and
    coefficients are never multiplied along a path.
    """
    con = ontology.connect()
    try:
        return scenario.run(con, [node_id], max_depth=max_depth,
                            max_paths=max_paths)
    finally:
        con.close()


class VerdictIn(BaseModel):
    family: str
    subject: str
    verdict: str
    ref_date: str = None
    scan_as_of: str = None
    note: str = None


@app.get("/api/verdicts")
def api_verdicts():
    """What has been judged, and how far that is from calibrating anything."""
    return {"verdicts": list(verdict.latest().values()),
            "summary": verdict.summary()}


@app.post("/api/verdict")
def api_verdict(body: VerdictIn):
    """Mark a finding as having mattered or not.

    A design decision's missing feedback signal. It is a record and never an input:
    the scan stays a pure function of (store, as_of), so nothing written here
    can change the ranking that produced the tile.
    """
    try:
        return verdict.record(
            body.family, body.subject, body.verdict,
            ref_date=_date(body.ref_date, "ref_date"),
            scan_as_of=_date(body.scan_as_of, "scan_as_of"), note=body.note)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/canvas/{canvas_id}/publish")
def canvas_publish(canvas_id: str):
    """Write the vault projection. Kaiju writes only its own subtree."""
    c = canvas.get(canvas_id)
    if not c:
        raise HTTPException(404, "no canvas %s" % canvas_id)
    cat = {x["series_id"]: x for x in read.catalog(limit=100000)}
    meta = [cat[s] for s in c["series_ids"] if s in cat]
    # The design's export warning fires here, because publishing is the
    # moment a series leaves Kaiju. It warns and never blocks.
    flagged = []
    for m in meta:
        lic = registry.SOURCES.get(m["source"], {}).get("licence", "unstated")
        if lic in ("tos_violation", "internal_only", "unstated"):
            flagged.append({"code": "%s/%s" % (m["source"], m["source_code"]),
                            "licence": lic})
    try:
        path = vault.project(c, drift=canvas.drift(canvas_id),
                             series_meta=meta)
    except vault.VaultError as e:
        raise HTTPException(409, str(e))
    done = canvas.mark_published(canvas_id) or {}
    return {"written": path, "licence_warnings": flagged, "published_at": done.get("published_at")}


@app.get("/api/profile")
def api_profile():
    """What the interest profile covers - checkable, not merely trusted."""
    try:
        cat = read.catalog(limit=100000)
    except read.StoreNotReady as e:
        raise HTTPException(503, str(e))
    return profile.describe(cat)


@app.get("/api/entities")
def api_entities(q: str = None, node_id: str = None, node_type: str = None,
                 limit: int = 40):
    """Search the entity graph, or open one entity's neighbourhood.

    The catalogue answers "which series mention this". This answers "which
    *things* does Kaiju know about", which is the question that leads
    somewhere - an entity has edges and a series does not.
    """
    con = ontology.connect()
    try:
        if node_id:
            return ontology.neighbourhood(con, node_id, limit=limit)
        if not q:
            counts = con.execute(
                "SELECT node_type, count(*) FROM node GROUP BY 1 ORDER BY 2 DESC"
            ).fetchall()
            return {"node_types": [{"node_type": r[0], "count": int(r[1])}
                                   for r in counts],
                    "edge_types": list(ontology.EDGE_TYPES),
                    "layers": list(ontology.LAYERS)}
        types = [node_type] if node_type else None
        return {"query": q,
                "results": ontology.search(con, q, node_types=types,
                                           limit=limit)}
    finally:
        con.close()


@app.get("/api/calendar")
def api_calendar(as_of: str = None, limit: int = 40):
    """What is late, by each series' own rhythm.

    The sharper half of a design decision: staleness says a source has gone
    quiet after several missed periods; this says one is late *now*. A print
    many cycles late is reported separately as apparently discontinued,
    because "late" and "dead" are different claims.
    """
    try:
        cat = read.catalog(limit=100000)
    except read.StoreNotReady as e:
        raise HTTPException(503, str(e))
    # About 40 s over 25,000 series (measured 8 December 2026), and the upkeep
    # screen and the nav count ask for it on every load. Kept until the store
    # syncs or a series is retired or restored, whichever comes first.
    day = _date(as_of, "as_of") or _dt.date.today()
    try:
        retired_stamp = os.path.getmtime(os.path.join(read.ROOT, "retired.parquet"))
    except OSError:
        retired_stamp = None
    key = (str(day), max((c.get("last_sync_at") or "" for c in cat), default=""), len(cat), retired_stamp)
    hit = _CALENDAR_CACHE.get(key)
    if hit is None and as_of is None and calendar.overdue is getattr(calendar, "_orig_overdue", None):
        from kaiju import preload as _pl
        hit = _pl.load_calendar()
        if hit is not None:
            _CALENDAR_CACHE.clear()
            _CALENDAR_CACHE[key] = hit
    if hit is None:
        hit = calendar.overdue(as_of=day, catalogue=cat, limit=100000)
        _CALENDAR_CACHE.clear()
        _CALENDAR_CACHE[key] = hit
    out = dict(hit)
    for k in ("overdue", "apparently_discontinued"):
        if isinstance(out.get(k), list):
            out[k] = out[k][:limit]
    return out


_CALENDAR_CACHE = {}


class AssertRequest(BaseModel):
    source_id: str
    target_id: str
    edge_type: str = "supplies_to"
    note: str = None
    strength: float = None


@app.get("/api/asserted")
def api_asserted(include_retracted: bool = False, limit: int = 200):
    """Every link the owner has claimed. Decision 2's grown overlay, listed.

    Retracted claims are kept and shown on request, because the owner did
    believe them on the day they said so, and a graph that quietly forgets
    that cannot be audited against the reasoning it supported.
    """
    con = ontology.connect()
    try:
        rows = ontology.asserted_edges(con, limit=limit,
                                       include_retracted=include_retracted)
    finally:
        con.close()
    return {"count": len(rows), "asserted": rows,
            "edge_types": list(ontology.EDGE_TYPES),
            "note": "an asserted edge is permanent and leads the transmission "
                    "panel at both ends, without anyone having to remember it"}


@app.post("/api/assert")
def api_assert(req: AssertRequest):
    """Assert a link between two entities.

    **This is the half of the graph that is meant to be yours.** Decision 2
    makes the entity graph a grown overlay rather than a computed one, and
    until now only the computed half had a door: `derived` from the
    input-output table and `fitted` from local projections, with nothing able
    to write the third layer.
    """
    if req.edge_type not in ontology.EDGE_TYPES:
        raise HTTPException(400, "edge_type must be one of %s"
                            % ", ".join(ontology.EDGE_TYPES))
    con = ontology.connect()
    try:
        out = ontology.assert_owner_edge(
            con, req.source_id, req.target_id, req.edge_type,
            note=req.note, strength=req.strength)
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()
    return out


@app.post("/api/assert/retract")
def api_retract(req: AssertRequest):
    """Withdraw a claim. Superseded, never deleted - a design decision."""
    con = ontology.connect()
    try:
        n = ontology.retract(con, req.source_id, req.target_id, req.edge_type)
    finally:
        con.close()
    if not n:
        raise HTTPException(404, "no live assertion on that edge")
    return {"retracted": n, "note": "kept in the graph and visible under "
                                    "rewind; it was true when you said it"}


class RetireRequest(BaseModel):
    series_ids: list = []
    reason: str = None
    note: str = None
    acknowledge: str = None


# A bulk retirement must say what it is. A browser confirm() once retired 2,032
# live series at a click; the typed word used to be checked only in the page.
BULK_RETIRE = 25
BULK_WORDS = ("overdue", "discontinued", "undo")


class CategoryRequest(BaseModel):
    category: str            # "discontinued" | "overdue"
    as_of: str = None
    confirm: bool = False
    # A second, category-specific key for the aggressive sweep. See below.
    acknowledge: str = None


@app.get("/api/retired")
def api_retired():
    """Everything the owner has retired, and how to get it back.

    A retired series is **hidden, not deleted** - a design decision keeps it
    queryable with its history intact, and a design decision is why: a series quiet
    for two years is precisely the one whose archive nobody else is keeping.
    """
    rows = retire.listing()
    return {"count": len(rows), "retired": rows,
            "note": "retired series keep every observation they ever had and "
                    "come back in full with restore; they are excluded from "
                    "the scan, the cross-section, relationships, the nowcast, "
                    "the calendar and the picker, and are no longer fetched"}


@app.post("/api/retire")
def api_retire(req: RetireRequest):
    """Retire specific series."""
    if not req.series_ids:
        raise HTTPException(400, "no series_ids given")
    if len(req.series_ids) > BULK_RETIRE and (req.acknowledge or "").strip().lower() not in BULK_WORDS:
        raise HTTPException(409, "retiring %d series at once needs acknowledge set to one of %s"
                                 % (len(req.series_ids), ", ".join(BULK_WORDS)))
    n = retire.retire(req.series_ids, reason=req.reason or retire.REASON_MANUAL,
                      note=req.note)
    _SCAN_CACHE.clear()
    return {"retired": n, "requested": len(req.series_ids),
            "total_retired": len(retire.retired_ids())}


@app.post("/api/restore")
def api_restore(req: RetireRequest):
    """Bring retired series back. This is why retiring is safe to do freely."""
    if not req.series_ids:
        raise HTTPException(400, "no series_ids given")
    n = retire.restore(req.series_ids)
    _SCAN_CACHE.clear()
    return {"restored": n, "total_retired": len(retire.retired_ids())}


@app.post("/api/retire/category")
def api_retire_category(req: CategoryRequest):
    """Retire everything in a calendar category at once.

    **Two steps on purpose.** Without `confirm`, this answers with the count
    and a sample and changes nothing; with it, it retires them. A design decision
    makes retirement a human act precisely because transport faults impersonate
    death, and a one-click sweep over a hundred series should show its work
    before it runs.

    `discontinued` is the safe sweep: many missed cycles **and** two years of
    silence. `overdue` is the aggressive one - a late print is often just late,
    which is why the two are separate categories rather than one list.
    """
    cat_name = (req.category or "").strip().lower()
    if cat_name not in ("discontinued", "overdue"):
        raise HTTPException(400, "category must be 'discontinued' or 'overdue'")
    # `overdue` needs its category typed back. A browser check drove this
    # screen once, a `confirm()` was accepted, and 2,032 live series went -
    # including every GSW, OFR and PortWatch series, which are daily and were
    # merely a few days between prints. Nothing was lost because retirement is
    # reversible, and that is the only reason it was a scare. A dialog is not a
    # safeguard: anything that can click can accept one.
    if cat_name == "overdue" and req.confirm and req.acknowledge != "overdue":
        raise HTTPException(
            400, "sweeping OVERDUE hides series that are merely late - a daily "
                 "series a few days between prints lands here. Send "
                 "acknowledge='overdue' as well as confirm to mean it.")
    try:
        cat = read.catalog(limit=200000)
    except read.StoreNotReady as e:
        raise HTTPException(503, str(e))
    # limit=0 would truncate the sweep to the screen's page size, which would
    # silently retire the first forty and call it all of them.
    due = calendar.overdue(as_of=_date(req.as_of, "as_of"), catalogue=cat,
                           limit=200000)
    rows = (due["apparently_discontinued"] if cat_name == "discontinued"
            else due["overdue"])
    ids = [r["series_id"] for r in rows]
    reason = (retire.REASON_DISCONTINUED if cat_name == "discontinued"
              else retire.REASON_OVERDUE)
    if not req.confirm:
        return {"category": cat_name, "would_retire": len(ids),
                "confirm_required": True,
                "sample": rows[:12],
                "note": "nothing was changed. Re-send with confirm=true to "
                        "retire these; every one can be restored."}
    n = retire.retire(ids, reason=reason,
                      note="bulk sweep of %s on %s" % (cat_name, due["as_of"]))
    _SCAN_CACHE.clear()
    return {"category": cat_name, "retired": n, "matched": len(ids),
            "total_retired": len(retire.retired_ids())}


@app.get("/api/cohorts")
def api_cohorts(sic2: str = None, metric: str = "revenue", cik: int = None,
                year: int = 2023, start_year: int = 2015):
    """The firm-cohort meso layer, from SEC data read strictly read-only.

    Without arguments, the populated cohorts. With `sic2`, that cohort's
    metric **computed within the cohort only** and carrying its coverage -
    because a median over a cohort that mostly does not report the metric is a
    number without a meaning. With `cik`, one filer's headline figures.
    """
    if cik is not None:
        return cohorts.firm(cik, start_year=start_year)
    if sic2:
        return cohorts.cohort_metric(sic2, metric=metric,
                                     start_year=start_year)
    out = cohorts.cohorts(year=year)
    out["metrics"] = sorted(cohorts.METRICS)
    out["warning"] = ("cohort-specific, never pooled: banks do not report "
                      "Revenues at all and a pre-revenue biotech reporting no "
                      "revenue is correct data, so low coverage is usually a "
                      "fact about the industry rather than a gap")
    return out


@app.get("/api/nowcast")
def api_nowcast(geo: str = None, as_of: str = None, history: int = 60):
    """Kaiju's own nowcast - never a consensus, and always labelled as such.

    Without `geo`, reports what the nowcast can and cannot reach. With `geo`,
    fits that country's activity factor and returns it **with its track
    record**, because a factor whose relationship to the outturn is unknown is
    a number rather than a nowcast.
    """
    try:
        cat = read.catalog(limit=100000)
    except read.StoreNotReady as e:
        raise HTTPException(503, str(e))
    if not geo:
        return nowcast.coverage(cat)
    d = _date(as_of, "as_of")
    fac = nowcast.factor_for(geo, catalogue=cat, as_of=d)
    if not fac.get("factor"):
        return {"geo": geo, "available": False, "why": fac.get("why"),
                "coverage": nowcast.coverage(cat)}
    series = fac.pop("factor")
    tail = sorted(series)[-int(history):]
    fac["available"] = True
    fac["history"] = [{"ref_date": k.isoformat(), "value": series[k]}
                      for k in tail]
    fac["track_record"] = nowcast.track_record(
        geo, catalogue=cat, as_of=d, factor=dict(fac, factor=series))
    return fac


class OpenIn(BaseModel):
    series_id: int
    context: str = "dossier"


@app.post("/api/opened")
def api_opened(body: OpenIn):
    """Log that a series was actually looked at - the design's learned half.

    Opening something is a weak signal of interest, so it is capped well below
    a declaration and decays. It can only ever RAISE reach, and its cap sits
    below the low-reach threshold, so no amount of watching can empty the
    serendipity reserve.
    """
    profile.record_open(body.series_id, body.context)
    return {"ok": True, "series_id": body.series_id,
            "cap": profile.LEARNED_CAP,
            "half_life_days": profile.HALF_LIFE_DAYS}


@app.get("/api/credibility")
def api_credibility(source: str = None, source_code: str = None):
    """Per-series credibility annotations, and Kaiju's refusal to adjudicate.

    One series with `source`+`source_code`; the whole set without. A series
    with an alternative measure carries a *pointer* to it, never a merge.
    """
    con = credibility.connect()
    try:
        if source and source_code:
            one = credibility.for_series(con, source, source_code)
            return {"annotation": one,
                    "uncollectable": credibility.UNCOLLECTABLE}
        return {"annotations": credibility.all_annotations(con),
                "states": list(credibility.STATES),
                "uncollectable": credibility.UNCOLLECTABLE,
                "note": "annotated per series, never per source: one agency's "
                        "industrial production is not disputed the way its "
                        "price index is"}
    finally:
        con.close()


@app.get("/api/connectedness")
def api_connectedness(limit: int = 12):
    """Diebold-Yilmaz connectedness: who sends, who receives, and the trend.

    Served from the stored decomposition. Forecastability, not causation - the
    caveat travels with the payload rather than living in a docstring nobody
    reading the panel will see.
    """
    return connectedness.summary(limit=limit)


@app.get("/api/transmission")
def api_transmission(series_id: int, as_of: str = None):
    """A design decision: the measured response profile on each I-O edge.

    Every row carries a **sourced** coefficient and, where one survived its own
    FDR family, a **measured** profile with onset, peak and decay - never a
    scalar lag. An edge that was tested and did not survive says so rather than
    going quiet, so the reader can tell "no effect found" from "never asked".
    """
    con = ontology.connect()
    try:
        every = ontology.nodes_for_series(con, series_id, as_of=_date(as_of[:10], "as_of") if as_of else None)
        nodes = [n for n in every if n["node_type"] == "sector"]

        # **Walk, do not glance.** Transmission used to mean "supply edges
        # leaving this series' own sector", which only 342 of 12,269 series
        # have. Every macro series is attached to a country and every state
        # series to a region, and both can now reach the rest of the graph -
        # a Colorado finding rolls up to the United States and crosses into
        # whatever the input-output table connects it to.
        routes, route_error = [], None
        try:
            routes = propagate.paths_from(
                con, [n["node_id"] for n in every], max_depth=3, max_paths=40)
        except Exception as exc:
            # Reported, not swallowed. "The walk broke" and "there is nowhere
            # to walk" are different answers and the reader needs to tell them
            # apart - the same rule the FDR verdict follows.
            routes = []
            route_error = "the graph walk failed: %s" % exc
        route_rows = [{
            "code": r["code"], "label": r["label"],
            "node_type": r["node_type"], "depth": r["depth"],
            "weakest": r["weakest"],
            "how": propagate.sentence(r),
            "hops": [{"code": h["code"], "edge_type": h["edge_type"],
                      "direction": h["direction"], "layer": h["layer"],
                      "coefficient": h["coefficient"], "basis": h["basis"]}
                     for h in r["hops"]],
        } for r in routes]

        if not nodes and not route_rows:
            # Say WHY, and say what this series is instead. A blank panel that
            # only reports its own emptiness reads as a fault, and the honest
            # answer is usually "this is not that kind of series".
            places = [n for n in every if n["node_type"] in ("country", "region")]
            where = ", ".join(n["code"] for n in places[:3])
            covered = con.execute("""
                SELECT count(DISTINCT l.series_id) FROM series_link l
                JOIN node n USING (node_id)
                WHERE n.node_type = 'sector' AND l.valid_to > current_date
                """).fetchone()[0]
            return {
                "series_id": series_id, "nodes": [], "upstream": [],
                "downstream": [], "applies": False,
                "note": ("Transmission is a relationship between industries, "
                         "and this series does not measure one" +
                         (" - it measures %s." % where if where else ".") +
                         " An input-output path exists for the %d series that "
                         "do measure an industry, which are industrial "
                         "production and output indices. A price index or an "
                         "exchange rate has no supply chain, so there is "
                         "nothing missing here." % covered),
                "attached_to": [{"code": n["code"], "type": n["node_type"],
                                 "label": n["label"]} for n in every[:6]],
                "routes": [],
            }

        # How the series is attached decides what these coefficients are
        # about. `measures_detail` means the series is one industry inside the
        # division the I-O table describes; `measures_partial` means it
        # straddles two of them and is attached to both - so the rows below are
        # the union of two supply chains. Merging them unlabelled made "other
        # transport equipment" read as the dominant input into motor vehicles.
        # None of the coefficients was wrong; two sectors were being added
        # together without saying so.
        def caption(node):
            return {
                "measures_detail":
                    "these coefficients describe %s as a whole; this series "
                    "measures one industry inside it" % node["code"],
                "measures_partial":
                    "this series straddles more than one industry in the "
                    "input-output table; %s is one of them" % node["code"],
            }.get(node.get("role"))

        def pack(rows, direction, node):
            out = []
            for other, a_ij, basis, label, code, detail in rows:
                d = None
                if detail:
                    try:
                        d = json.loads(detail)
                    except ValueError:
                        d = None
                out.append({
                    "direction": direction,
                    "node_id": other, "code": code, "label": label,
                    "coefficient": a_ij,
                    "reach": ontology.reach_bucket(a_ij),
                    "basis": basis,
                    "entity": node["code"],
                    "via": caption(node),
                    "profile": d,
                    "verdict": (d or {}).get("verdict"),
                    "shape": (d or {}).get("shape"),
                })
            return out

        tbl = ontology.live_table(con)
        up, down = [], []
        for n in nodes:
            up += pack(con.execute("""
                SELECT e.source_id, e.value, e.basis, n.label, n.code, f.detail
                FROM %s e
                LEFT JOIN node n ON n.node_id = e.source_id
                LEFT JOIN %s f ON f.source_id = e.source_id
                     AND f.target_id = e.target_id AND f.layer = 'fitted'
                     AND f.superseded_at IS NULL
                WHERE e.target_id = ? AND e.edge_type = 'supplies_to'
                  AND e.layer = 'derived' AND e.superseded_at IS NULL
                ORDER BY e.value DESC LIMIT 12""" % (tbl, tbl),
                [n["node_id"]]).fetchall(), "upstream", n)
            down += pack(con.execute("""
                SELECT e.target_id, e.value, e.basis, n.label, n.code, f.detail
                FROM %s e
                LEFT JOIN node n ON n.node_id = e.target_id
                LEFT JOIN %s f ON f.source_id = e.source_id
                     AND f.target_id = e.target_id AND f.layer = 'fitted'
                     AND f.superseded_at IS NULL
                WHERE e.source_id = ? AND e.edge_type = 'supplies_to'
                  AND e.layer = 'derived' AND e.superseded_at IS NULL
                ORDER BY e.value DESC LIMIT 12""" % (tbl, tbl),
                [n["node_id"]]).fetchall(), "downstream", n)
        # Asserted edges are queried separately because the two blocks above
        # select `layer = 'derived'`, so an owner's claim with no computed
        # counterpart - which is the common case, and the interesting one -
        # would not appear at all. Decision 2 says an asserted edge resurfaces
        # unprompted; that cannot happen if it is not selected.
        for n in nodes:
            for direction, mine, theirs in (("upstream", "target_id", "source_id"),
                                            ("downstream", "source_id", "target_id")):
                rows = con.execute("""
                    SELECT e.%s, e.value, e.basis, o.label, o.code, e.detail
                    FROM %s e
                    LEFT JOIN node o ON o.node_id = e.%s
                    WHERE e.%s = ? AND e.layer = 'asserted'
                      AND e.edge_type <> 'member_of'
                      AND e.superseded_at IS NULL""" % (theirs, tbl, theirs, mine),
                    [n["node_id"]]).fetchall()
                bag = up if direction == "upstream" else down
                seen = {r["node_id"] for r in bag}
                for packed in pack(rows, direction, n):
                    packed["asserted"] = True
                    note = (packed.get("profile") or {}).get("note")
                    packed["verdict"] = ("your claim: " + note) if note else \
                        "asserted by you"
                    if packed["node_id"] in seen:
                        for existing in bag:
                            if existing["node_id"] == packed["node_id"]:
                                existing["asserted"] = True
                                existing["verdict"] = packed["verdict"]
                    else:
                        bag.insert(0, packed)

        # Hoist every asserted row to the front. Inserting only the NEW ones at
        # index 0 missed the interesting case: an edge the owner asserts is
        # often one the input-output table already carries weakly, so it
        # deduped onto an existing row correctly and then sat at position ten
        # in coefficient order. Decision 2 says an asserted edge resurfaces
        # unprompted, and tenth is not unprompted.
        for bag in (up, down):
            bag.sort(key=lambda r: 0 if r.get("asserted") else 1)

        # The rows above answer one question well and only that one: what an
        # INDUSTRY supplies and is supplied by. 342 of the store's 15,144
        # series measure an industry, so for everything else this route
        # returned the empty version of a correct answer. The macro channels
        # come from the shared resolver, which walks every kind of edge the
        # graph holds rather than `supplies_to` alone.
        other = transmission.for_series(con, series_id)
        macro_channels = {k: v for k, v in (other.get("channels") or {}).items()
                          if k != "supplies_to"}
        applies = bool(up or down or route_rows or macro_channels)
        return {"series_id": series_id, "nodes": nodes,
                "upstream": up, "downstream": down,
                "routes": route_rows,
                "channels": macro_channels,
                "rows": transmission.flatten({"channels": macro_channels},
                                             sort_by="peak"),
                "kinds": other.get("kinds"),
                "route_error": route_error,
                "applies": applies,
                "note": None if applies else other.get("note"),
                "attached_to": [{"code": n["code"], "type": n["node_type"],
                                 "label": n["label"]} for n in every[:6]],
                "method": ("coefficients are sourced and carry a basis year; "
                           "profiles are measured by Jorda local projections, "
                           "each in its own FDR family; the peak horizon is a "
                           "sort key and the sentence is the claim")}
    finally:
        con.close()


# ------------------------------------------------------- the cockpit's second key
#
# A design decision gives the agent surface no apply path at all. These are
# the only routes that can perform a queued write, and they exist on the
# browser side on purpose: a human reads the count AND the sample, which is
# precisely what the browser dialog that lost 2,032 series never showed.


class PendingDecision(BaseModel):
    pending_id: str
    acknowledge: str = None


@app.get("/api/pending")
def api_pending(status: str = "pending", limit: int = 200):
    """Writes an agent has proposed and a human has not yet decided."""
    rows = pending.listing(status=status or None, limit=limit)
    return {"status": status, "count": len(rows), "writes": rows,
            "ops": list(pending.OPS),
            "note": "an agent cannot apply any of these; applying is this "
                    "endpoint and the cockpit screen behind it"}


@app.post("/api/pending/apply")
def api_pending_apply(req: PendingDecision):
    """Perform a queued write. The human half of the two key."""
    item = pending.get(req.pending_id) or {}
    if (item.get("op") == "retire_category" and (item.get("payload") or {}).get("category") == "overdue"
            and (req.acknowledge or "").strip().lower() != "overdue"):
        raise HTTPException(409, 'an overdue sweep needs acknowledge="overdue": it hides series that are merely late')
    ids = (item.get("payload") or {}).get("series_ids") or []
    if (item.get("op") == "retire" and len(ids) > BULK_RETIRE
            and (req.acknowledge or "").strip().lower() not in BULK_WORDS):
        raise HTTPException(409, "retiring %d series at once needs acknowledge= one of: %s"
                                 % (len(ids), ", ".join(BULK_WORDS)))
    try:
        out = pending.apply(req.pending_id, decided_by="owner")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(409, "the write failed: %s" % e)
    _SCAN_CACHE.clear()
    return out


@app.post("/api/pending/bin")
def api_pending_bin(req: PendingDecision):
    """Discard a queued write without performing it."""
    try:
        return pending.bin(req.pending_id, decided_by="owner")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/agent-interest")
def api_agent_interest(days: int = 7):
    """What the agents kept returning to - and it has moved nothing.

    A design decision keeps agent opens out of `series_open`, so this is a proposal
    rather than a signal. Promoting any of it means declaring it in the
    profile, which is the owner's act.
    """
    return agents.interest(days=days)


@app.get("/api/suggested")
def api_suggested(include_superseded: bool = False, limit: int = 200):
    """The fourth layer: claims agents have made, and who made them."""
    con = ontology.connect()
    try:
        rows = ontology.suggested_edges(
            con, limit=limit, include_superseded=include_superseded)
    finally:
        con.close()
    return {"count": len(rows), "suggested": rows,
            "note": "a suggested edge is walked by the transmission panel and "
                    "marked on every route it appears in, and it is ranked "
                    "below every fully-sourced route. Promoting one to the "
                    "asserted layer is a human act."}


@app.get("/api/sources")
def api_sources():
    """The registry, with the design's four axes."""
    return {"sources": registry.summary_rows()}


@app.get("/api/slice.arrow")
def slice_arrow(ids: str = Query(..., description="comma-separated series_ids"),
                as_of: str = None, start: str = None, end: str = None,
                limit: int = 250000):
    """One slice of the store as Arrow IPC bytes.

    Perspective runs client-side, holding its table in browser WASM memory, so
    the slicing happens here and the browser only ever receives what it asked
    for. The row cap is reported in `X-Kaiju-Meta` rather than applied quietly:
    a truncated grid that does not say so is a wrong answer wearing a right
    answer's clothes.
    """
    try:
        wanted = [int(x) for x in ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(400, "ids must be comma-separated integers")
    if not wanted:
        raise HTTPException(400, "ids is empty")
    try:
        tbl, meta = read.slice_table(
            wanted, as_of=_date(as_of, "as_of"), start=_date(start, "start"),
            end=_date(end, "end"), limit=limit)
    except read.StoreNotReady as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))

    sink = io.BytesIO()
    with pa.ipc.new_stream(sink, tbl.schema) as writer:
        writer.write_table(tbl)
    return Response(
        content=sink.getvalue(),
        media_type="application/vnd.apache.arrow.stream",
        headers={"X-Kaiju-Meta": json.dumps(meta),
                 "Access-Control-Expose-Headers": "X-Kaiju-Meta"})


# ------------------------------------------------- concept map test page ()
# Plain on purpose: "build the engine first, and the interface later" (owner).

class OverrideIn(BaseModel):
    kind: str
    payload: dict
    reason: str


def _concept_as_of(as_of):
    """A date (YYYY-MM-DD) means the END of that day, New York time; a full
    ISO timestamp is taken as given. Anything else is a 400."""
    if not as_of:
        return None
    from kaiju.textsources.fed import end_of_day
    try:
        if len(as_of) == 10:
            return end_of_day(_dt.date.fromisoformat(as_of))
        t = _dt.datetime.fromisoformat(as_of.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=_dt.timezone.utc)
    except ValueError:
        raise HTTPException(400, "as_of must be YYYY-MM-DD or an ISO timestamp, got %r" % as_of)


@app.get("/concept")
def concept_page():
    path = os.path.join(STATIC_DIR, "concept.html")
    if not os.path.isfile(path):        # a development page; the public copy leaves it out
        raise HTTPException(404, "This page is not part of this install.")
    return FileResponse(path, headers={"Cache-Control": "no-store, must-revalidate"})


@app.get("/api/concept/summary")
def concept_summary(as_of: str = None, with_corrections: bool = False):
    from kaiju import textstore
    return textstore.summary(_concept_as_of(as_of), with_corrections=with_corrections, us_only=_scope.us_only())


@app.get("/api/concept/events")
def concept_events(q: str = None, start: str = None, end: str = None, as_of: str = None, limit: int = 100):
    from kaiju import explain as _ex
    return _ex.events(q=q, start=_date(start, "start"), end=_date(end, "end"), as_of=_concept_as_of(as_of),
                      limit=limit)


@app.get("/api/concept/event/{event_id:path}")
def concept_event(event_id: str, as_of: str = None, with_corrections: bool = True):
    from kaiju import explain as _ex
    e = _ex.event(event_id, as_of=_concept_as_of(as_of), with_corrections=with_corrections)
    if e is None:
        raise HTTPException(404, "no event %s" % event_id)
    return e


@app.get("/api/concept/concepts")
def concept_concepts(q: str = None, as_of: str = None, limit: int = 100, with_corrections: bool = True):
    """List concepts with label, born_at, member count and top terms, as of date."""
    from kaiju import textstore
    as_of_t = _concept_as_of(as_of)
    con = textstore.view(as_of_t, with_corrections=with_corrections, us_only=_scope.us_only())
    try:
        query = """
            SELECT
                c.concept_id,
                COALESCE(cl.label, c.label) AS label,
                c.born_at,
                (SELECT count(*) FROM concept_members cm WHERE cm.concept_id = c.concept_id) AS member_count,
                COALESCE(cl.top_terms, CAST([] AS VARCHAR[])) AS top_terms
            FROM concepts c
            LEFT JOIN (
                SELECT concept_id, arg_max(label, snapshot_as_of) AS label, arg_max(top_terms, snapshot_as_of) AS top_terms
                FROM concept_labels
                GROUP BY concept_id
            ) cl ON c.concept_id = cl.concept_id
        """
        params = []
        if q and q.strip():
            pat = "%" + q.strip().lower() + "%"
            query += """
                WHERE (
                    lower(c.concept_id) LIKE ?
                    OR lower(COALESCE(cl.label, c.label)) LIKE ?
                    OR lower(COALESCE(array_to_string(cl.top_terms, ' '), '')) LIKE ?
                )
            """
            params.extend([pat, pat, pat])
        query += " ORDER BY member_count DESC, c.born_at DESC, c.concept_id"
        rows = con.execute(query, params).fetchall()
        meta_as_of = con.execute("SELECT as_of FROM meta").fetchone()[0]
        out = []
        for cid, lbl, born, cnt, terms in rows[:limit]:
            out.append({
                "concept_id": cid,
                "label": lbl or cid,
                "born_at": born.isoformat() if born else None,
                "member_count": cnt,
                "n_members": cnt,
                "top_terms": list(terms) if terms is not None else [],
            })
        return {
            "as_of": meta_as_of,
            "concepts": out,
            "total": len(rows),
        }
    finally:
        textstore.done(con)          # releases the read lock now, not at garbage collection


@app.get("/api/concept/concept/{concept_id:path}")
def concept_detail(concept_id: str, as_of: str = None, with_corrections: bool = True,
                   page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=500)):
    """Concept detail with labels, representative phrases, and paged members newest first."""
    from kaiju import textstore
    as_of_t = _concept_as_of(as_of)
    con = textstore.view(as_of_t, with_corrections=with_corrections, us_only=_scope.us_only())
    try:

        head = con.execute("SELECT concept_id, label, born_at FROM concepts WHERE concept_id = ?", [concept_id]).fetchone()
        if not head:
            raise HTTPException(404, "no concept %s" % concept_id)
        cid, base_label, born_at = head

        lbl_row = con.execute("""
            SELECT label, top_terms, representative_phrases
            FROM concept_labels
            WHERE concept_id = ?
            ORDER BY snapshot_as_of DESC
            LIMIT 1
        """, [concept_id]).fetchone()

        cur_label = (lbl_row[0] if lbl_row and lbl_row[0] else base_label) or cid
        top_terms = list(lbl_row[1]) if lbl_row and lbl_row[1] is not None else []
        rep_phrases = list(lbl_row[2]) if lbl_row and lbl_row[2] is not None else []

        distinct_labels = [r[0] for r in con.execute("""
            SELECT DISTINCT label FROM raw_concept_labels
            WHERE concept_id = ? AND snapshot_as_of <= (SELECT t FROM asof_t) AND label IS NOT NULL
        """, [concept_id]).fetchall() if r[0]]
        if cur_label not in distinct_labels:
            distinct_labels.insert(0, cur_label)

        total_members = con.execute("SELECT count(*) FROM concept_members WHERE concept_id = ?", [concept_id]).fetchone()[0]

        offset = (page - 1) * page_size
        member_rows = con.execute("""
            SELECT
                cm.mention_id,
                COALESCE(m.what, '') AS what,
                COALESCE(m.evidence, '') AS evidence,
                COALESCE(m.published_at, cm.assigned_at) AS pub_time,
                d.url,
                d.doc_id,
                m.source,
                m.modality,
                cm.cosine,
                cm.assigned_at
            FROM concept_members cm
            LEFT JOIN mentions m ON cm.mention_id = m.mention_id
            LEFT JOIN docs d ON m.doc_id = d.doc_id
            WHERE cm.concept_id = ?
            ORDER BY pub_time DESC NULLS LAST, cm.mention_id DESC
            LIMIT ? OFFSET ?
        """, [concept_id, page_size, offset]).fetchall()

        members = []
        for mid, what, ev, pub, url, doc_id, src, mod, cos, assigned in member_rows:
            members.append({
                "mention_id": mid,
                "what": what,
                "evidence": ev,
                "published_at": pub.isoformat() if pub else None,
                "url": url,
                "doc_id": doc_id,
                "source": src,
                "modality": mod,
                "cosine": float(cos) if cos is not None else None,
                "assigned_at": assigned.isoformat() if assigned else None,
            })

        meta_as_of = con.execute("SELECT as_of FROM meta").fetchone()[0]
        return {
            "concept_id": cid,
            "label": cur_label,
            "labels": distinct_labels,
            "born_at": born_at.isoformat() if born_at else None,
            "top_terms": top_terms,
            "representative_phrases": rep_phrases,
            "total_members": total_members,
            "page": page,
            "page_size": page_size,
            "members": members,
            "as_of": meta_as_of,
        }
    finally:
        textstore.done(con)          # releases the read lock now, not at garbage collection


@app.get("/api/concept/themes")
def concept_themes(as_of: str = None):
    """List themes with a monthly activity series, reading the existing themes views."""
    from kaiju import textstore
    as_of_t = _concept_as_of(as_of)
    con = textstore.view(as_of_t, us_only=_scope.us_only())
    try:

        has_themes = con.execute("SELECT count(*) FROM themes").fetchone()[0]
        if not has_themes:
            return []

        theme_rows = con.execute("""
            SELECT
                t.theme_id,
                t.name,
                t.description,
                t.seeded,
                (SELECT count(DISTINCT tm.event_id) FROM theme_members tm WHERE tm.theme_id = t.theme_id) AS n_events
            FROM themes t
            ORDER BY t.name, t.theme_id
        """).fetchall()

        activity_rows = con.execute("""
            SELECT
                tm.theme_id,
                COALESCE(
                    strftime(m.published_at, '%Y-%m'),
                    CASE WHEN e.date_start IS NOT NULL AND length(e.date_start) >= 7 THEN substr(e.date_start, 1, 7) ELSE NULL END
                ) AS ym,
                count(DISTINCT COALESCE(mb.mention_id, tm.event_id)) AS cnt
            FROM theme_members tm
            JOIN events e ON tm.event_id = e.event_id
            LEFT JOIN members mb ON tm.event_id = mb.event_id
            LEFT JOIN mentions m ON mb.mention_id = m.mention_id
            WHERE m.published_at IS NOT NULL
               OR (e.date_start IS NOT NULL AND length(e.date_start) >= 7)
            GROUP BY tm.theme_id, ym
            ORDER BY ym
        """).fetchall()

        act_by_theme = {}
        for tid, ym, cnt in activity_rows:
            if ym:
                act_by_theme.setdefault(tid, []).append({"month": ym, "count": cnt})

        out = []
        for tid, name, desc, seeded, n_ev in theme_rows:
            out.append({
                "theme_id": tid,
                "name": name or tid,
                "description": desc or "",
                "seeded": bool(seeded),
                "n_events": n_ev,
                "activity": act_by_theme.get(tid, []),
            })
        return out
    finally:
        textstore.done(con)          # releases the read lock now, not at garbage collection


@app.get("/api/concept/explain")
def concept_explain(series_id: int, date: str, window_days: int = 10, lag_days: int = 3,
                    with_corrections: bool = False, as_of: str = None):
    from kaiju import explain as _ex
    from kaiju.resolve import jurisdictions
    cat = {c["series_id"]: c for c in read.catalog(limit=200000)}
    meta = cat.get(series_id)
    if not meta:
        raise HTTPException(404, "no series %d" % series_id)
    cap = _date(as_of[:10], "as_of") if as_of else None     # a rewound page never looks past its date
    countries, sectors = [], []
    con = ontology.connect()
    try:
        for n in ontology.nodes_for_series(con, series_id, as_of=cap):
            if n["node_type"] == "country" and jurisdictions.country(n["code"]):
                countries.append(jurisdictions.country(n["code"]))
            elif n["node_type"] == "sector":
                sectors.append(n.get("label") or n["code"])
    finally:
        con.close()
    out = _ex.explain(meta.get("title") or str(series_id), _date(date, "date"), countries=countries,
                      sectors=sectors, window_days=window_days, lag_days=lag_days,
                      with_corrections=with_corrections, as_of_cap=cap)
    out["series_id"] = series_id
    return out


@app.get("/answer")
def answer_page(day: str = None, as_of: str = None):
    """The plain text page (1.0.0a1's reading aid) was removed on 8 December 2026: the date page shows everything it
    did. Old links land on the date page for the same day."""
    q = "&".join("%s=%s" % (k, v) for k, v in (("day", day), ("as_of", as_of)) if v)
    return RedirectResponse("/date" + ("?" + q if q else ""), status_code=307)


@app.get("/api/answer")
def api_answer(day: str, as_of: str = None, top: int = 8):
    """What was unusual and public around a New York date: bursts in the filings' own words."""
    from kaiju import answer as _an
    try:
        return _an.cached(_date(day, "day", required=True), as_of=_concept_as_of(as_of), top=max(1, min(int(top), 20)))
    except _an.NotCovered as e:
        raise HTTPException(404, str(e))


@app.get("/api/reader")
def api_reader(day: str, as_of: str = None):
    """The same date read another way: wording that separate publishers share and the past does not, and the day's
    top-level official releases. About 15 seconds the first time, so the page asks for it after the answer."""
    from kaiju import worker as _wk
    return _wk.reader(_date(day, "day", required=True), _concept_as_of(as_of))


def _line_view(x):
    """One of the day's ten lines as the page shows it: what kind, what it says, and where its details are."""
    from kaiju import daygraph as _dg
    return _dg.line_view(x)


@app.get("/setup")
def setup_page():
    """The first-run setup screen (release list E4): folders, sources and keys, agents, the first download."""
    return FileResponse(os.path.join(STATIC_DIR, "setup.html"), headers={"Cache-Control": "no-store, must-revalidate"})


def _setup_guard(request: Request):
    # A web page elsewhere can send a simple POST to localhost; it cannot send a custom header without a CORS
    # preflight this server never grants. So a write to the settings must carry one.
    if request.headers.get("x-kaiju") != "setup":
        raise HTTPException(403, "Settings are changed from Kaiju's own setup screen.")


@app.get("/api/setup")
def api_setup():
    from kaiju import setup as _setup
    return _setup.state()


@app.post("/api/setup")
async def api_setup_save(request: Request):
    from kaiju import setup as _setup
    _setup_guard(request)
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "The settings must be sent as JSON.")
    if not isinstance(body, dict):
        raise HTTPException(400, "The settings must be a JSON object.")
    try:
        return _setup.save(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/setup/readers/prepare")
def api_setup_readers_prepare(request: Request):
    """Install Kaiju's readers on this computer in the background (their own Python, then both models)."""
    from kaiju import readers_setup as _rs
    _setup_guard(request)
    _rs.prepare()
    return _rs.state()


@app.post("/api/setup/download")
def api_setup_download(request: Request):
    from kaiju import setup as _setup
    _setup_guard(request)
    try:
        return _setup.start()
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.get("/date")
def date_page():
    """The date room (redesign round 1, take A): the ten lines, the day's graph, the markets."""
    return FileResponse(os.path.join(STATIC_DIR, "date.html"), headers={"Cache-Control": "no-store, must-revalidate"})


# The v1 screens (redesign rounds 1-4, every one rated 10 by the owner, 2026-10-31 to 11-01; accepted set in
# the accepted v1 designs). Same design files, fed live by static/v1/live.js.
V1_PAGES = {"today": "today.html", "explore": "explore.html", "entities": "entity.html", "spillover": "spill.html",
            "canvases": "canvases.html", "upkeep": "upkeep.html", "agents": "agents.html", "series": "series.html"}


@app.get("/manual")
def manual_page():
    """The manual: docs/manual/*.md as one page (kaiju/manual.py)."""
    from fastapi.responses import HTMLResponse
    from kaiju import manual
    return HTMLResponse(manual.render(), headers={"Cache-Control": "no-store, must-revalidate"})


def _v1_page(name):
    def page():
        return FileResponse(os.path.join(STATIC_DIR, "v1", name), headers={"Cache-Control": "no-store, must-revalidate"})
    return page


for _route, _file in V1_PAGES.items():
    app.add_api_route("/" + _route, _v1_page(_file), methods=["GET"], include_in_schema=False)


@app.get("/api/stories")
def api_stories(day: str, phrases: str, as_of: str = None):
    """Over months (the date page's fourth view): the day's wording phrases, `|`-separated as the page took them from
    /api/daygraph, followed week by week through 8-K text from a year before the day to a year after, never past
    as_of. Built once in the background (about two minutes) and kept; {"state": "running"} until then."""
    import re as _re
    from kaiju import stories as _st
    d, a_of = _date(day, "day", required=True), _concept_as_of(as_of)
    ph = [p.strip().lower() for p in phrases.split("|") if p.strip()]
    if not ph or len(ph) > _st.MAX_PHRASES or any(len(p) > 80 or len(p.split()) > 6 or not _re.fullmatch(r"[a-z][a-z' &-]*", p) for p in ph):
        raise HTTPException(400, "phrases must be 1 to %d wording phrases from the day, separated by |" % _st.MAX_PHRASES)
    return _st.get(d, ph, a_of or _dt.datetime.now(_dt.timezone.utc))


@app.get("/api/daygraph")
def api_daygraph(day: str, as_of: str = None):
    """One day for the date room: the ten lines as the blind tests scored them, the day's graph (kaiju/daygraph.py),
    the market moves and the rest. The answer and the day reader run side by side, as the plain page asks for them."""
    import concurrent.futures as _cf
    from kaiju import answer as _an, daygraph as _dg, dayreader as _dr, moves as _mv, worker as _wk
    d, a_of = _date(day, "day", required=True), _concept_as_of(as_of)
    if (a_of is None
            and _an.cached is getattr(_an, "_orig_cached", None)
            and _wk.reader is getattr(_wk, "_orig_reader", None)
            and _mv.moves is getattr(_mv, "_orig_moves", None)):
        from kaiju import preload as _pl
        pre = _pl.load_daygraph(d)
        if pre is not None:
            return pre

    def _get_answer():
        if _an.cached is getattr(_an, "_orig_cached", None):
            return _an.cached(d, as_of=a_of, top=20, include_moves=False)
        return _an.cached(d, as_of=a_of, top=20)

    with _cf.ThreadPoolExecutor(2) as ex:
        fa, fr = ex.submit(_get_answer), ex.submit(_wk.reader, d, a_of)
        try:
            found = fa.result()
        except _an.NotCovered as e:
            raise HTTPException(404, str(e))
        try:
            reader = fr.result()
        except Exception as e:      # one failed reader leaves the date page without its read, never without its day
            reader = {"day": d.isoformat(), "stories": [], "releases": [], "units": {}, "not_read": 0, "small": [],
                      "read_note": "The day's reader failed (%s); these lines come from item codes alone."
                                   % str(e)[:120]}
    # Fama-French industries are published two months later: shown as "known later", and never on a rewound page
    from kaiju import ff49 as _ff
    with _cf.ThreadPoolExecutor(2) as ex:
        fl = ex.submit(_dr.lines, d, as_of=a_of, found=found, reader=reader)
        fm = ex.submit(_mv.moves, d, as_of=a_of, top=5000)
        later = _ff.day(d) if a_of is None else None
        got = fl.result()
        mv = fm.result()
    view = _dg.day_view(d, got, [_line_view(x) for x in got["lines"]], mv, later=later)
    view["mentions"] = [dict(_line_view(x), why=((x.get("members") or [{}])[0]).get("why")) for x in got.get("mentions") or []]
    return view


@app.get("/api/map")
def api_map():
    """The whole map for the date room: the US industries of the supply table, who supplies whom, the trade partners
    and the series that measure each industry (kaiju/wholemap.py). The graph as Kaiju holds it now."""
    from kaiju import wholemap as _wm
    if _wm.public is getattr(_wm, "_orig_public", None):
        from kaiju import preload as _pl
        pre = _pl.load_map()
        if pre is not None:
            return pre
    return _wm.public()


@app.get("/api/lines")
def api_lines(day: str, as_of: str = None):
    """The day in ten lines, in the fixed order the blind tests scored (`dayreader.lines`). Built from the answer and
    the day reader, so the page asks for it after those two: then both are remembered and this takes a moment."""
    from kaiju import answer as _an, dayreader as _dr, worker as _wk
    d, a_of = _date(day, "day", required=True), _concept_as_of(as_of)
    try:
        if _an.cached is getattr(_an, "_orig_cached", None):
            found = _an.cached(d, as_of=a_of, top=20, include_moves=False)
        else:
            found = _an.cached(d, as_of=a_of, top=20)
    except _an.NotCovered as e:
        raise HTTPException(404, str(e))
    got = _dr.lines(d, as_of=a_of, found=found, reader=_wk.reader(d, a_of))
    return {"day": got["day"], "as_of": found.get("as_of"), "lines": [_line_view(x) for x in got["lines"]],
            "mentions": [_line_view(x) for x in got.get("mentions") or []], "read_note": got.get("read_note")}


@app.get("/quarter")
def quarter_page():
    path = os.path.join(STATIC_DIR, "quarter.html")
    return FileResponse(path, headers={"Cache-Control": "no-store, must-revalidate"})


class VoteIn(BaseModel):
    kind: str
    id: str
    vote: str
    note: str = ""


@app.get("/judge")
def judge_page():
    path = os.path.join(STATIC_DIR, "judge.html")
    if not os.path.isfile(path):        # a development page; the public copy leaves it out
        raise HTTPException(404, "This page is not part of this install.")
    return FileResponse(path, headers={"Cache-Control": "no-store, must-revalidate"})


@app.get("/api/judge")
def api_judge(kind: str):
    """The items the plan's gates ask the owner to judge, with the votes so far; never which side is the model's."""
    from kaiju import judge as _jd
    try:
        return dict(_jd.page(kind), result=_jd.result(kind))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/judge")
def api_judge_vote(body: VoteIn):
    """One vote, appended. Only the cockpit votes; agents have no tool for this."""
    from kaiju import judge as _jd
    try:
        _jd.vote(body.kind, body.id, body.vote, body.note)
        return _jd.result(body.kind)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/mornings")
def api_mornings():
    """The stored morning lists (newest first) with each night's report over all three runs, and the clean nights in a row."""
    from kaiju import morning as _mo
    from kaiju import nightreport as _nr
    nights, streak = _mo.nights()
    by_day = dict(nights)
    return {"mornings": [{"day": d, "problems": p, "night": by_day.get(d)} for d, p in _mo.stored()], "clean_nights": streak,
            "last_lines": _nr.lines(nights[0][1]) if nights and nights[0][1] else []}


@app.get("/api/coverage")
def api_coverage():
    """Every US text source: first and newest day, documents, months with nothing, and whether it was checked."""
    from kaiju import coverage as _cv
    return {"sources": _cv.table()}


@app.get("/api/market-series")
def api_market_series(as_of: str = None):
    """The daily market series the answer page can look up."""
    from kaiju import moves as _mv
    return {"series": _mv.market_series(_date(as_of[:10], "as_of") if as_of else None)}


@app.get("/api/series-moves")
def api_series_moves(series_id: int, as_of: str = None, top: int = 15):
    """The largest daily moves of one market series, each against its own usual day, as known at `as_of`."""
    from kaiju import moves as _mv
    try:
        return _mv.series_moves(series_id, as_of=_concept_as_of(as_of), top=max(1, min(int(top), 50)))
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.get("/api/quarter")
def api_quarter(quarter: str, build: bool = False, as_of: str = None):
    """One quarter as a snapshot, with its links. Without `build`, only what is stored is shown. A closed
    quarter is shown as it was known when it ended, so a rewound reader can only open quarters that had ended by then."""
    from kaiju import answer as _an
    from kaiju import quarter as _sn
    try:
        _lo, hi = _sn.bounds(quarter)
        if as_of and hi > _concept_as_of(as_of).date():
            raise _an.NotCovered("%s had not ended by %s" % (quarter, as_of[:10]))
        if not build:
            snap = _sn.load(quarter, allow_open_stale=True)
            if snap is None:
                if not os.path.exists(_sn.skeleton.quarter_path(quarter)):
                    raise _an.NotCovered("no US text is stored for %s" % quarter)
                return {"quarter": quarter, "stored": False}
            out = dict(_sn.linked(quarter, snapshot=snap), stored=True)
        else:
            out = dict(_sn.linked(quarter), stored=True)
        try:
            lo, end = _dt.date.fromisoformat(out["from"]), _dt.date.fromisoformat(out["to"])
            sics = [m.get("sic3") for st in out["stories"] for m in st["members"]]
            sics_t = tuple(sorted(set(map(str, sics))))
            pre_ind = None
            if not as_of and _sn.period_industry is getattr(_sn, "_orig_period_industry", None):
                from kaiju import preload as _pl
                pre_ind = _pl.load_quarter_industry(quarter, lo, end, out["as_of"], sics_t)
            if pre_ind is not None:
                out["industry"] = pre_ind
            else:
                from kaiju import moves as _mv
                out["industry"] = _quarter_industry(lo, end, out["as_of"], sics_t, not as_of,
                                                    (_dt.date.today().isoformat(), tuple(_mv.market_stamp())))
        except Exception as e:                                   # the snapshot stands without it
            out["industry"] = {"error": "industry moves could not be read: %s" % str(e)[:160]}
        return out
    except ValueError as e:
        raise HTTPException(404 if isinstance(e, _an.NotCovered) else 400, str(e))


@functools.lru_cache(maxsize=16)
def _quarter_industry(lo, end, as_of, sics, later, _stamp=None):
    from kaiju import quarter as _sn
    return _sn.period_industry(lo, end, _dt.datetime.fromisoformat(as_of), sics, later=later)


@app.get("/api/quarters")
def api_quarters(year: int = None, as_of: str = None):
    """Which quarters have text, and which snapshots are stored; with `year`, that year's stored quarters together."""
    from kaiju import quarter as _sn
    cut = _concept_as_of(as_of).date() if as_of else None
    ended = lambda q: cut is None or _sn.bounds(q)[1] <= cut
    if year is not None:
        if cut is not None and _dt.date(year, 12, 31) > cut:
            raise HTTPException(404, "%d had not ended by %s" % (year, as_of[:10]))
        return _sn.year(year)
    qs = [q for q in _sn.skeleton.available_quarters() if ended(q)]
    return {"quarters": qs, "stored": [q for q in qs if _sn.load(q, allow_open_stale=True)]}


@app.post("/api/concept/override")
def concept_override(body: OverrideIn):
    """The owner's correction (merge, split, rename, reject), kept as a dated override."""
    from kaiju import textstore
    if not (body.reason or "").strip():
        raise HTTPException(400, "a correction needs a reason")
    try:
        oid = textstore.add_override(body.kind, body.payload, body.reason, author="owner (cockpit)")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"override_id": oid}


@app.get("/favicon.ico")
def favicon():
    """Answered rather than 404'd, so a real console error is never lost in the
    noise of a browser asking for an icon."""
    return Response(status_code=204)


@app.get("/")
def index():
    from kaiju import setup as _setup
    if _setup.needed():
        from fastapi.responses import RedirectResponse
        return RedirectResponse("/setup", status_code=307)
    # The date page is the front door; the old cockpit's seven tabs are
    # the v1 screens now (/today, /explore, ...), and its hidden case view is /series?id=.
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/date", status_code=307)


@app.get("/api/spark")
def api_spark(ids: str, as_of: str = None, dated: bool = False, points: int = None):
    """Tails of series, for the inline shape on each tile.

    The page already holds the scan result, so it sends the ids back rather
    than making the server run the scan twice.
    """
    try:
        wanted = [int(x) for x in ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(400, "ids must be comma-separated integers")
    try:
        if dated:     # [[date, value], ...] for charts with a real time axis (the v1 screens)
            return {"series": viz.dated(wanted, as_of=_date(as_of, "as_of"), points=min(int(points or 120), 2000))}
        if as_of is None and viz.spark is getattr(viz, "_orig_spark", None):
            from kaiju import preload as _pl
            pre, missing = _pl.load_sparks_checked(wanted)
            if not missing:
                return {"series": pre}
            if pre:
                merged = dict(pre)
                merged.update(viz.spark(missing, as_of=None))
                return {"series": merged}
        return {"series": viz.spark(wanted, as_of=_date(as_of, "as_of"))}
    except read.StoreNotReady as e:
        raise HTTPException(503, str(e))


@app.get("/api/arcs")
def api_arcs(ids: str, limit: int = 80):
    """Links between the economies the current findings sit in.

    The map could shade a country and say nothing about what connects it to
    the one beside it, which is most of what the store now knows. This returns
    the edges **between economies that are actually on screen**, so the map
    stays driven by the scan rather than becoming a picture of the whole world
    that is true on any day and informative on none.

    Two layers, and they mean different things:

      `derived`  the input-output table's share of one economy's input bill
                 sourced from the other - structure, published by Eurostat
      `fitted`   a measured co-movement between series in the two economies,
                 with its own correlation and its own break test
      `asserted` the owner staked their name on this link

    An arc carrying both is a connection that is structurally real *and*
    visible in the data. An arc with only `fitted` is co-movement the table has
    no path for, which a design decision calls a finding in its own right.
    """
    try:
        wanted = [int(x) for x in ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(400, "ids must be comma-separated integers")
    if not wanted:
        return {"arcs": [], "note": "no findings, so no links"}

    con = ontology.connect()
    try:
        rows = con.execute("""
            SELECT DISTINCT n.code FROM series_link l
            JOIN node n USING (node_id)
            WHERE n.node_type = 'country' AND l.valid_to > current_date
              AND l.series_id IN (%s)""" % ",".join(str(i) for i in wanted)
        ).fetchall()
        here = {r[0] for r in rows}
        # Country NAMES, so a tooltip can say "Germany" rather than "DEU". The
        # arcs endpoint stripped the `country:` prefix off a node id and never
        # looked the node up at all.
        names = {r[0]: r[1] for r in con.execute(
            "SELECT code, label FROM node WHERE node_type = 'country'"
        ).fetchall()}
        if len(here) < 2:
            return {"arcs": [], "countries": sorted(here),
                    "note": "the findings on screen sit in fewer than two "
                            "economies, so there is nothing to draw between"}
        placeholders = ",".join("?" for _ in here)
        tbl = ontology.live_table(con)
        edges = con.execute("""
            SELECT substr(e.source_id, 9), substr(e.target_id, 9),
                   e.edge_type, e.layer, e.value, e.basis, e.detail
            FROM %s e
            WHERE e.superseded_at IS NULL
              AND e.source_id LIKE 'country:%%'
              AND e.target_id LIKE 'country:%%'
              AND substr(e.source_id, 9) IN (%s)
              AND substr(e.target_id, 9) IN (%s)
              AND e.edge_type IN ('supplies_to', 'exposed_to')
            """ % (tbl, placeholders, placeholders),
            sorted(here) + sorted(here)).fetchall()
    finally:
        con.close()

    def _info(value, basis, detail):
        info = {"value": value, "basis": basis}
        if detail:
            try:
                d = json.loads(detail)
                info["verdict"] = d.get("verdict")
                info["broken"] = bool(d.get("broken_now"))
                info["r"] = d.get("r")
                # A country-to-country co-movement is between two SERIES, and
                # `promote_relationships.py` records which families they were.
                # Without these the arc says two places co-move and never what
                # about them co-moves.
                info["families"] = [d.get("a_family"), d.get("b_family")]
            except ValueError:
                pass
        return info

    # `supplies_to` is DIRECTED - Germany supplying Austria is not the same
    # fact as Austria supplying Germany, and 27 pairs carry both - so it keys
    # on the ordered pair. `exposed_to` is a symmetric co-movement and has no
    # direction to key on.
    #
    # Keying them the same way was the bug: an undirected fitted edge keyed
    # sorted() only ever met its structural counterpart when the SUPPLIER
    # happened to sort first, so 56 of the 147 pairs that carry both layers
    # were drawn as two arcs - one thin "structure", one "measured" - instead
    # of the one thick "both" the class exists to show. An undirected layer
    # therefore attaches to every directed arc over the same unordered pair,
    # and only stands alone when the table has no path at all.
    merged, loose = {}, []
    for src, tgt, etype, layer, value, basis, detail in edges:
        if src == tgt:
            continue
        info = _info(value, basis, detail)
        if etype == "supplies_to":
            arc = merged.setdefault((src, tgt), {
                "from": src, "to": tgt, "directed": True, "layers": {}})
            arc["layers"][layer] = info
        else:
            loose.append((tuple(sorted((src, tgt))), layer, info))

    structural = list(merged)
    for pair, layer, info in loose:
        hosts = [k for k in structural if tuple(sorted(k)) == pair]
        if not hosts:
            arc = merged.setdefault(pair, {
                "from": pair[0], "to": pair[1], "directed": False, "layers": {}})
            hosts = [pair]
        for k in hosts:
            merged[k]["layers"].setdefault(layer, info)

    out = list(merged.values())
    for a in out:
        L = a["layers"]
        # `asserted` is the owner's own hand and outranks everything measured
        # or derived. It was being scored at strength 0 and drawn as anonymous
        # structure, which is the one layer ordering Kaiju never gets wrong
        # anywhere else.
        a["strength"] = max([(L.get(k) or {}).get("value") or 0
                             for k in ("asserted", "derived", "fitted")])
        a["asserted"] = "asserted" in L
        a["both"] = ("derived" in L or "asserted" in L) and "fitted" in L
        a["broken"] = any(l.get("broken") for l in L.values())
    out.sort(key=lambda a: (-1 if a["broken"] else 0,
                            -1 if a["asserted"] else 0, -a["strength"]))
    for a in out:
        a["from_name"] = names.get(a["from"]) or a["from"]
        a["to_name"] = names.get(a["to"]) or a["to"]
    return {"arcs": out[:limit], "countries": sorted(here),
            "note": "structure is the input-output share; measured is a fitted "
                    "correlation with its own break test; asserted is the "
                    "owner's own hand. An arc with only a measured layer is "
                    "co-movement the table has no path for."}


@app.get("/api/geo")
def api_geo(ids: str = "", nodes: str = ""):
    """Where a set of findings is, keyed for the map.

    Driven entirely by the scan's own output: the map has nothing of its own
    to say, and an empty scan means an empty map.

    `nodes` carries the findings that are about an ENTITY rather than a series.
    The convergence family reports in entities by construction, so before this
    existed the one family whose findings are literally per-country contributed
    nothing at all to the country map, and eight economies were silently
    missing from it every day.
    """
    try:
        wanted = [int(x) for x in ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(400, "ids must be comma-separated integers")
    want_nodes = [x.strip() for x in nodes.split(",") if x.strip()]
    return viz.geo(wanted, node_ids=want_nodes)


# Created rather than tested for: mounting conditionally meant a server started
# before the directory existed served 404s for the whole of its life, with the
# page shell loading fine and only the module imports failing.
os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _open_browser_when_ready(port):
    """Wait for this server's health endpoint and open it in the default browser (pure stdlib; no shell/PowerShell)."""
    import threading
    import time
    import urllib.request
    import webbrowser

    url = "http://127.0.0.1:%d" % port
    health = url + "/api/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _watch():
        for _ in range(120):
            try:
                with opener.open(health, timeout=3) as r:
                    if r.status == 200:
                        webbrowser.open(url)
                        return
            except Exception:
                pass
            time.sleep(1)

    t = threading.Thread(target=_watch, daemon=True, name="kaiju-open-browser")
    t.start()
    return t


def main():
    import uvicorn

    from kaiju import worker as _wk
    _wk.enable()                # the day reader gets a process of its own, so it does not share one interpreter with the answer
    if os.environ.get("KAIJU_OPEN_BROWSER") == "1" and not os.environ.get("KAIJU_NO_BROWSER"):
        _open_browser_when_ready(PORT)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="info")


if __name__ == "__main__":
    main()
