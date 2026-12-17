"""Regression tests for the 2026-11-03 bug hunt on branch concept-map.

Pure ASCII by project convention.
"""

import datetime as dt
import json

import pytest

from kaiju import capture, explain, settings, textstore as ts
from kaiju.adapters import agrifood, yahoo


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    yield tmp_path


def seed_parent_child():
    ts.append("documents", [{"doc_id": "D1", "source": "x", "published_at": "2025-01-02T12:00:00Z"}])
    ts.append("mentions", [{"mention_id": "M1", "doc_id": "D1", "source": "x", "published_at": "2025-01-02T12:00:00Z",
                            "what": "a"},
                           {"mention_id": "M2", "doc_id": "D1", "source": "x", "published_at": "2025-01-02T12:00:00Z",
                            "what": "b"}])
    b = ts.start_build("t", "1", causal=True)
    ts.append("events", [{"event_id": "P", "build_id": b, "title": "Parent"},
                         {"event_id": "C1", "parent_event_id": "P", "build_id": b, "title": "Child 1"},
                         {"event_id": "C2", "parent_event_id": "P", "build_id": b, "title": "Child 2"}])
    ts.append("members", [{"event_id": "C1", "mention_id": "M1", "build_id": b, "valid_from": "2025-01-02T12:00:00Z"},
                          {"event_id": "C2", "mention_id": "M2", "build_id": b, "valid_from": "2025-01-02T12:00:00Z"}])


def test_1_malformed_override_is_refused_and_never_breaks_reads():
    seed_parent_child()
    with pytest.raises(ValueError):
        ts.add_override("merge", {"into": "C1"}, reason="bad")
    # One written before validation existed is skipped, not fatal.
    ts.append("overrides", [{"override_id": "O-old", "kind": "merge", "payload": {"into": "C1"},
                             "reason": "legacy", "author": "x", "created_at": "2025-01-01T00:00:00Z"}])
    assert ts.summary(with_corrections=True)["events"] >= 1


def test_2_merge_into_a_new_id_keeps_the_event():
    seed_parent_child()
    ts.add_override("merge", {"into": "C_new", "events": ["C1", "C2"]}, reason="same")
    con = ts.view(with_corrections=True)
    got = dict(con.execute("SELECT event_id, n_mentions FROM event_view").fetchall())
    assert got.get("C_new") == 2 and "C1" not in got


def test_3_rejecting_a_parent_rejects_its_parts():
    seed_parent_child()
    ts.add_override("reject", {"event": "P"}, reason="bad")
    con = ts.view(with_corrections=True)
    assert con.execute("SELECT count(*) FROM events").fetchone()[0] == 0


def test_4_merging_a_parent_into_its_part_makes_no_cycle():
    seed_parent_child()
    ts.add_override("merge", {"into": "C1", "events": ["P"]}, reason="x")
    con = ts.view(with_corrections=True)
    parent = con.execute("SELECT parent_event_id FROM events WHERE event_id='C1'").fetchone()[0]
    assert parent != "C1"


def test_5_explain_sees_end_of_day_documents_on_the_last_window_day():
    from kaiju import eventbuild, spine
    from kaiju.textsources.fed import end_of_day
    spine.save(spine.institution_rows())
    ts.append("documents", [{"doc_id": "fed:x", "source": "fed_text", "kind": "fomc_statement",
                             "published_at": end_of_day(dt.date(2025, 11, 1)), "title": "FOMC statement",
                             "meta": {"key_date": "2025-11-01"}}])
    eventbuild.build()
    r = explain.explain("SOFR", dt.date(2025, 10, 29), countries=["US"], lag_days=3)
    assert any(e["event_id"] == "E:fomc:2025-11-01" for e in r["events"])


def test_6_as_of_cap_accepts_a_string():
    r = explain.explain("SOFR", "2025-10-29", countries=["US"], as_of_cap="2025-10-28")
    assert r["events"] == []


def test_7_event_search_lists_parent_announcements(monkeypatch):
    monkeypatch.setattr('kaiju.settings.load', lambda: {'text_scope': 'all'})       # a test source outside the US alpha
    seed_parent_child()
    got = {e["event_id"] for e in explain.events()["events"]}
    assert {"P", "C1", "C2"} <= got


def test_8_both_decimal_conventions():
    assert agrifood.parse_price("€1.234,56") == 1234.56
    assert agrifood.parse_price("€1,234.56") == 1234.56
    assert agrifood.parse_price("€293,29") == 293.29


def test_13_yahoo_drops_the_forming_bar():
    pd = pytest.importorskip("pandas")
    idx = pd.to_datetime(["2026-11-02", "2026-11-03"])
    frame = pd.DataFrame({("Close", "CL=F"): [60.0, 61.5], ("Close", "GC=F"): [4000.0, 4010.0]}, index=idx)
    series, _ = yahoo.frames_to_series(frame, ["CL=F", "GC=F"], today=dt.date(2026, 11, 3))
    assert all(dt.date(2026, 11, 3) not in s.obs for s in series)


def test_15_days_beyond_catch_up_are_recorded_as_missed(tmp_path, monkeypatch):
    f = tmp_path / "kaiju.local.json"
    f.write_text(json.dumps({"sources": {}, "contact": "t@example.org"}))
    monkeypatch.setattr(settings, "PATH", str(f))
    settings._cache["mtime"] = None
    ok = lambda d, k: ("ok", {})
    capture.run(today=dt.date(2026, 10, 1), jobs=("fed_text",), runners={"fed_text": ok})
    rep = capture.run(today=dt.date(2026, 11, 3), jobs=("fed_text",), runners={"fed_text": ok})
    assert rep["fed_text"]["days"][0]["status"] == "missed"


def test_17_prune_drops_build_records_too():
    seed_parent_child()
    for _ in range(3):
        ts.start_build("t", "1", causal=True)
    ts.prune_builds(keep=1)
    con = ts.view()
    assert con.execute("SELECT count(*) FROM raw_builds WHERE builder='t'").fetchone()[0] == 1
