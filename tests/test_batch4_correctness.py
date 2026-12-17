"""Batch 4 of the release review: rewinds that leaked, labels that ran backwards, rankings and timings."""
import datetime as dt

from kaiju import consensus, propagate, projections


def _row(src, tgt, etype):
    return (src, tgt, etype, "fitted", 0.3, "b", "S", "series", "shock", "Y", "series", "y")


def test_a_response_reads_from_the_shock_to_what_responds():
    out = propagate._pack_hop("shock", _row("shock", "y", "responds_to"))
    back = propagate._pack_hop("y", _row("shock", "y", "responds_to"))
    assert out["direction"] == "is responded to by" and back["direction"] == "responds to"


def test_every_suggested_route_sorts_below_every_sourced_one():
    sourced = {"hops": [{"edge_type": "member_of", "to": "a"}], "has_suggested": False, "weakest": 0.01, "depth": 2}
    guessed = {"hops": [{"edge_type": "supplies_to", "to": "b"}], "has_suggested": True, "weakest": 0.9, "depth": 1}
    assert propagate._rank([guessed, sourced]) == [sourced, guessed]


def test_consensus_coverage_is_counted_as_of_the_scan(monkeypatch):
    seen = {}
    monkeypatch.setattr(consensus, "surprises", lambda as_of=None, catalogue=None: seen.update(as_of=as_of) or [])
    consensus.coverage(catalogue=[], as_of=dt.date(2020, 3, 1))
    assert seen["as_of"] == dt.date(2020, 3, 1)


def test_a_profile_is_worded_in_its_series_own_periods():
    assert projections._sentence(1, 2, 4, unit="week") == "shows up after 1 week, bites hardest at 2 weeks, gone by 4 weeks"
    assert projections._sentence(0, 1, 3).startswith("shows up within the month")


def test_candidate_edges_take_the_estimate_date(monkeypatch):
    calls = []

    class Con:
        def execute(self, sql, args=()):
            calls.append((sql, list(args)))

            class R:
                def fetchall(self):
                    return []
            return R()
    monkeypatch.setattr(projections.ontology, "live_table", lambda con: "edge_layer")
    projections.candidate_edges(Con(), as_of=dt.date(2021, 6, 30))
    assert calls[0][1] == [dt.date(2021, 6, 30)]


def test_the_agents_event_tools_see_the_whole_rewind_day(monkeypatch):
    from kaiju import explain, mcp
    from kaiju.textsources.fed import end_of_day
    seen = {}
    monkeypatch.setattr(mcp, "_state", lambda ctx: {"as_of": "2024-03-13"})
    monkeypatch.setattr(mcp, "_as_of", lambda ctx: dt.date(2024, 3, 13))
    monkeypatch.setattr(mcp, "_stamp", lambda ctx, d: d)
    monkeypatch.setattr(explain, "events", lambda **k: seen.update(k) or {})
    mcp.kaiju_events(object(), q="x")
    assert seen["as_of"] == end_of_day(dt.date(2024, 3, 13))


def test_a_rewound_case_file_finds_a_series_retired_later(monkeypatch):
    from kaiju import mcp, read
    seen = {}
    monkeypatch.setattr(mcp, "_log_open", lambda ctx, **k: None)
    monkeypatch.setattr(mcp, "_state", lambda ctx: {"as_of": "2024-03-13"})
    monkeypatch.setattr(mcp, "_as_of", lambda ctx: dt.date(2024, 3, 13))
    monkeypatch.setattr(read, "catalog", lambda **k: seen.update(k) or [])
    try:
        mcp.kaiju_dossier(object(), 1)
    except ValueError:
        pass
    assert seen["as_of"] == dt.date(2024, 3, 13) and "held_by" not in seen
