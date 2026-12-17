"""No page and no agent tool may show the world after its date.

Every read route has a decision: it can be cut at a date, or it is about now by design and says why. A new route without
a decision fails here, and a canary published one minute after T never shows at T and does show later. Pure ASCII."""
import datetime as dt
import inspect

import pytest

from kaiju import mcp, scope, server, settings, textstore

# Routes about now by design: the machine's own state, the owner's own work, or a graph and catalogue that are kept whole.
NOW = {
    "/api/health": "the machine's own state", "/api/readers/status": "what the filing readers are doing now", "/api/setup": "this install's settings and first download", "/api/sources": "the list of sources", "/api/coverage": "what is stored now, for a person deciding what to trust",
    "/api/mornings": "the nights' own reports", "/api/pending": "the owner's queue", "/api/agent-interest": "the owner's queue", "/api/suggested": "the owner's queue",
    "/api/asserted": "the owner's own edges", "/api/retired": "the owner's retirements", "/api/canvas": "the owner's canvases", "/api/canvas/{canvas_id}": "the owner's canvases",
    "/api/canvas/{canvas_id}/drift": "compares a canvas with now on purpose", "/api/canvas/{canvas_id}/falsify": "a canvas's own kill tests", "/api/verdicts": "the owner's verdicts",
    "/api/profile": "response profiles stored with their own as-of", "/api/entities": "graph search", "/api/entities/dense": "graph listing", "/api/scenario": "graph paths",
    "/api/map": "the supply table and trade links as held now, and the page says so",
    "/api/cohorts": "cohort tables with their own year", "/api/credibility": "per-series annotations", "/api/connectedness": "the last stored decomposition, stamped with its own as-of",
    "/api/arcs": "map drawing", "/api/geo": "map drawing", "/api/series": "catalogue search", "/api/judge": "the owner's votes", "/api/calendar": "handled by as_of", "/api/docs": "API docs",
    "/openapi.json": "API docs", "/docs/oauth2-redirect": "API docs"}


def get_routes():
    return [r for r in server.app.routes if "GET" in (getattr(r, "methods", None) or ())]


def test_every_read_route_has_a_decision():
    missing = []
    for r in get_routes():
        if not str(r.path).startswith(("/api", "/openapi", "/docs")):
            continue                                                             # pages hold no data of their own
        if "as_of" not in inspect.signature(r.endpoint).parameters and r.path not in NOW:
            missing.append(r.path)
    assert missing == []


def test_the_now_list_names_only_real_routes():
    real = {r.path for r in get_routes()}
    assert set(NOW) <= real | {"/api/calendar"}


class Ctx:
    """A session as the MCP layer keeps it."""
    class _S:
        pass


@pytest.fixture
def rewound(monkeypatch):
    monkeypatch.setattr(mcp, "_state", lambda ctx: {"as_of": "2020-01-15"})


def test_a_rewound_session_cuts_every_endpoint_it_can_reach(rewound):
    route = next(r for r in server.app.routes if getattr(r, "path", "") == "/api/answer")
    kw = {"day": "2020-01-10", "as_of": "2026-01-01"}
    mcp._rewound_params(None, "/api/answer", route, kw)
    assert kw["as_of"] == "2020-01-15"
    with pytest.raises(ValueError):                                              # a date after the cut is refused
        mcp._rewound_params(None, "/api/answer", route, {"day": "2020-02-01"})
    quarter = next(r for r in server.app.routes if getattr(r, "path", "") == "/api/quarter")
    kw = {"quarter": "2019Q4"}
    mcp._rewound_params(None, "/api/quarter", quarter, kw)
    assert kw["as_of"] == "2020-01-15"


def test_a_rewound_session_is_refused_what_cannot_be_cut(rewound):
    route = next(r for r in server.app.routes if getattr(r, "path", "") == "/api/coverage")
    with pytest.raises(ValueError):
        mcp._rewound_params(None, "/api/coverage", route, {})
    health = next(r for r in server.app.routes if getattr(r, "path", "") == "/api/health")
    mcp._rewound_params(None, "/api/health", health, {})                        # the machine's own state


def test_an_open_session_is_not_touched(monkeypatch):
    monkeypatch.setattr(mcp, "_state", lambda ctx: {"as_of": None})
    kw = {"day": "2030-01-01"}
    mcp._rewound_params(None, "/api/answer", None, kw)
    assert kw == {"day": "2030-01-01"}


T = dt.datetime(2024, 3, 1, 15, 0, tzinfo=dt.timezone.utc)


def doc(i, source, when, ents=()):
    return {"doc_id": i, "source": source, "kind": "k", "url": "u", "title": "T " + i, "published_at": when, "entity_ids": list(ents), "language": "en",
            "chars": 1, "content_hash": i, "raw_kept": False, "meta": "{}"}


@pytest.mark.parametrize("source", sorted(scope.US_TEXT))
def test_a_canary_one_minute_later_stays_hidden_in_every_source(source, tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(settings, "load", lambda: {})
    textstore.append("documents", [doc("old", source, T), doc("canary", source, T + dt.timedelta(minutes=1))])
    textstore.append("mentions", [{"mention_id": "m-" + d, "doc_id": d, "source": source, "published_at": when, "what": "w", "modality": "happened"}
                                  for d, when in (("old", T), ("canary", T + dt.timedelta(minutes=1)))])
    def seen(at):
        con = textstore.view(at, events=False, us_only=True)
        return {r[0] for r in con.execute("SELECT doc_id FROM docs").fetchall()}, {r[0] for r in con.execute("SELECT mention_id FROM mentions").fetchall()}
    assert seen(T) == ({"old"}, {"m-old"})                                       # non-empty before the canary, so an empty page cannot pass
    assert seen(T + dt.timedelta(minutes=2)) == ({"old", "canary"}, {"m-old", "m-canary"})


def test_a_document_whose_date_is_corrected_later_does_not_leak_at_the_early_date(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(settings, "load", lambda: {})
    early, late = T, T + dt.timedelta(days=3)
    first = dict(doc("x", "doj_press", early), recorded_at=T + dt.timedelta(days=1))
    second = dict(doc("x", "doj_press", late), recorded_at=T + dt.timedelta(days=2))
    textstore.append("documents", [first])
    textstore.append("documents", [second])
    con = textstore.view(T + dt.timedelta(days=2), events=False)
    assert con.execute("SELECT count(*) FROM docs").fetchone()[0] == 0           # the corrected date is the truth at every rewind
