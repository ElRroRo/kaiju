"""Tests for Kaiju's causal online events builder v2 (kaiju/events2.py).

Pure ASCII by project convention.
"""

import datetime as dt
import numpy as np
import pyarrow as pa
import pytest

from kaiju import events2
from kaiju import textstore as ts

UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    yield tmp_path


def _unit_vec(dim, base_idx, noise=0.0):
    """Generate a deterministic unit vector with primary weight on base_idx."""
    v = np.zeros(dim, dtype=np.float32)
    v[base_idx] = 1.0
    if noise != 0.0:
        v += np.float32(noise)
    norm = float(np.linalg.norm(v))
    return (v / norm).tolist()


def _make_table(rows):
    """Build a pyarrow Table matching mentions_parquet schema."""
    schema = pa.schema([
        ("mention_id", pa.string()),
        ("published_at", pa.timestamp("us", tz="UTC")),
        ("entity_id", pa.string()),
        ("entity_text", pa.string()),
        ("doc_id", pa.string()),
        ("counterparty", pa.string()),
        ("entities", pa.list_(pa.string())),
        ("event_type", pa.string()),
        ("item", pa.string()),
        ("vec", pa.list_(pa.float32())),
        ("what", pa.string()),
        ("evidence", pa.string()),
    ])
    cols = {n: [] for n in schema.names}
    for r in rows:
        for f in schema:
            val = r.get(f.name)
            if pa.types.is_timestamp(f.type) and val is not None:
                val = ts._ts(val)
            cols[f.name].append(val)
    return pa.Table.from_pydict(cols, schema=schema)


def test_no_lookahead_midday():
    """No lookahead at mid-day T:
    An event appears at the end of the day its last member was decided,
    stamped with that day's end. A build cut at mid-day T equals the
    full build viewed at mid-day T.
    """
    dim = 8
    # Day 1: 2025-01-10
    m_day1 = [
        {"mention_id": "m1", "published_at": "2025-01-10T10:00:00Z", "entity_id": "F1",
         "item": "1.01", "event_type": "material_agreement_entered",
         "vec": _unit_vec(dim, 0), "what": "F1 credit facility agreement"},
        {"mention_id": "m2", "published_at": "2025-01-10T10:05:00Z", "entity_id": "F1",
         "item": "1.01", "event_type": "material_agreement_entered",
         "vec": _unit_vec(dim, 0), "what": "F1 credit facility details"},
    ]
    # Day 2: 2025-01-15 (mentions at 10:00:00 UTC)
    m_day2 = [
        {"mention_id": "m3", "published_at": "2025-01-15T10:00:00Z", "entity_id": "F2",
         "item": "5.02", "event_type": "officer_or_director_change",
         "vec": _unit_vec(dim, 1), "what": "F2 appointed new CEO"},
    ]
    # Day 3: 2025-01-20
    m_day3 = [
        {"mention_id": "m4", "published_at": "2025-01-20T10:00:00Z", "entity_id": "F3",
         "item": "2.02", "event_type": "results_of_operations",
         "vec": _unit_vec(dim, 2), "what": "F3 Q4 earnings results"},
    ]

    t_midday = "2025-01-15T12:00:00Z"

    # Build 1: cut at mid-day T (Day 2 is incomplete; complete_through only covers Day 1)
    res1 = events2.build(_make_table(m_day1 + m_day2), complete_through=dt.date(2025, 1, 14))
    con1 = ts.view(as_of=t_midday, build_id=res1["build_id"])
    e1 = con1.execute("SELECT event_id FROM events ORDER BY event_id").fetchall()
    m1 = con1.execute("SELECT event_id, mention_id FROM members ORDER BY event_id, mention_id").fetchall()

    # Build 2: saw full timeline through Day 3
    res2 = events2.build(_make_table(m_day1 + m_day2 + m_day3), complete_through=dt.date(2025, 1, 25))
    con2 = ts.view(as_of=t_midday, build_id=res2["build_id"])
    e2 = con2.execute("SELECT event_id FROM events ORDER BY event_id").fetchall()
    m2 = con2.execute("SELECT event_id, mention_id FROM members ORDER BY event_id, mention_id").fetchall()

    # Neither build shows Day 2's event at mid-day T
    assert e1 == e2, "events at mid-day T must be identical between cut and full build"
    assert m1 == m2, "members at mid-day T must be identical between cut and full build"
    assert len(e1) == 1, "only Day 1 event should be visible at mid-day of Day 2"
    assert len(m1) == 2, "only Day 1 members (m1, m2) should be visible"

    # Once Day 2 ends (at 23:59:59Z), Day 2 event becomes visible in full build
    con2_day2_end = ts.view(as_of="2025-01-15T23:59:59Z", build_id=res2["build_id"])
    e2_end = con2_day2_end.execute("SELECT event_id FROM events ORDER BY event_id").fetchall()
    assert len(e2_end) == 2, "Day 2 event becomes visible at Day 2 end"


def test_two_sided_deal_merges_through_entity_link():
    """A two-sided deal merges through the entity link:
    Acquirer and target filings within window_days naming each other
    in counterparty with high cosine merge into one event.
    """
    dim = 8
    rows = [
        {
            "mention_id": "m_acq",
            "published_at": "2025-03-01T14:00:00Z",
            "entity_id": "co:acquirer",
            "entity_text": "Acquirer Inc",
            "counterparty": "co:target",
            "event_type": "acquisition_or_disposition",
            "vec": _unit_vec(dim, 0, 0.01),
            "what": "Acquirer Inc to acquire Target Corp for 2B USD",
        },
        {
            "mention_id": "m_tgt",
            "published_at": "2025-03-02T09:00:00Z",
            "entity_id": "co:target",
            "entity_text": "Target Corp",
            "counterparty": "co:acquirer",
            "event_type": "acquisition_or_disposition",
            "vec": _unit_vec(dim, 0, 0.02),
            "what": "Target Corp enters merger agreement with Acquirer Inc",
        },
    ]
    res = events2.build(_make_table(rows), complete_through=dt.date(2025, 3, 5))
    con = ts.view(build_id=res["build_id"])

    # Query parent events (parent_event_id IS NULL)
    parents = con.execute("SELECT event_id, parent_event_id, date_start, date_end FROM events WHERE parent_event_id IS NULL").fetchall()
    assert len(parents) == 1, "both sides of the deal must merge into a single parent event"
    parent_id = parents[0][0]

    # Verify both mentions are members of child parts of this same parent event
    mem_events = con.execute("""
        SELECT m.mention_id, e.event_id, e.parent_event_id
        FROM members m
        JOIN events e USING (event_id)
        WHERE m.mention_id IN ('m_acq', 'm_tgt')
    """).fetchall()
    assert len(mem_events) == 2
    for mid, child_eid, p_id in mem_events:
        assert p_id == parent_id, "mention %s must belong to child part of deal parent %s" % (mid, parent_id)


def test_cross_filer_without_link_never_merges():
    """A cross-filer pair without an entity link never merges:
    Even with identical vectors (cosine = 1.0) and matching event_type,
    conservative grouping refuses any merge between distinct filers
    without an entity link.
    """
    dim = 8
    rows = [
        {
            "mention_id": "m_co1",
            "published_at": "2025-04-10T10:00:00Z",
            "entity_id": "co:alpha",
            "entity_text": "Alpha Corp",
            "counterparty": None,
            "entities": [],
            "event_type": "acquisition_or_disposition",
            "vec": _unit_vec(dim, 0),
            "what": "Alpha Corp announces divestiture",
        },
        {
            "mention_id": "m_co2",
            "published_at": "2025-04-10T10:30:00Z",
            "entity_id": "co:beta",
            "entity_text": "Beta Corp",
            "counterparty": None,
            "entities": [],
            "event_type": "acquisition_or_disposition",
            "vec": _unit_vec(dim, 0),  # cosine = 1.0
            "what": "Beta Corp announces divestiture",
        },
    ]

    # Run with default rule_decide
    res = events2.build(_make_table(rows), complete_through=dt.date(2025, 4, 15))
    con = ts.view(build_id=res["build_id"])
    parent_events = con.execute("SELECT event_id FROM events WHERE parent_event_id IS NULL").fetchall()
    assert len(parent_events) == 2, "cross-filer pair with no link must never merge"

    # Also verify that even with an aggressive custom decider claiming same_event=True,
    # conservative grouping blocks the merge because there is no entity link!
    def aggressive_decider(a, b):
        return (True, False, 0.99)

    res_agg = events2.build(_make_table(rows), decide=aggressive_decider, complete_through=dt.date(2025, 4, 15))
    con_agg = ts.view(build_id=res_agg["build_id"])
    parent_agg = con_agg.execute("SELECT event_id FROM events WHERE parent_event_id IS NULL").fetchall()
    assert len(parent_agg) == 2, "conservative grouping must refuse merge of different filers without entity link"


def test_nested_parts():
    """Nested parts:
    Within an event, same_part edges distinguish parts as child events
    with parent_event_id linking them to the parent announcement event.
    """
    dim = 8
    # One filing (doc_1) with multiple items: Item 1.01 and Item 5.02
    rows = [
        {
            "mention_id": "m_deal1",
            "doc_id": "sec:0001-25-001",
            "published_at": "2025-05-01T12:00:00Z",
            "entity_id": "co:omega",
            "item": "1.01",
            "event_type": "material_agreement_entered",
            "vec": _unit_vec(dim, 0, 0.01),
            "what": "Omega Corp enters material agreement",
        },
        {
            "mention_id": "m_deal2",
            "doc_id": "sec:0001-25-001",
            "published_at": "2025-05-01T12:01:00Z",
            "entity_id": "co:omega",
            "item": "1.01",
            "event_type": "material_agreement_entered",
            "vec": _unit_vec(dim, 0, 0.02),
            "what": "Omega Corp material agreement pricing terms",
        },
        {
            "mention_id": "m_officer",
            "doc_id": "sec:0001-25-001",
            "published_at": "2025-05-01T12:02:00Z",
            "entity_id": "co:omega",
            "item": "5.02",
            "event_type": "officer_or_director_change",
            "vec": _unit_vec(dim, 1),
            "what": "Omega Corp CFO appointment",
        },
    ]

    res = events2.build(_make_table(rows), complete_through=dt.date(2025, 5, 2))
    con = ts.view(build_id=res["build_id"])

    # Expect 1 parent event (the 8-K filing)
    parents = con.execute("SELECT event_id, parent_event_id FROM events WHERE parent_event_id IS NULL").fetchall()
    assert len(parents) == 1
    parent_id = parents[0][0]

    # Expect 2 child part events: one for Item 1.01 (m_deal1, m_deal2) and one for Item 5.02 (m_officer)
    children = con.execute("SELECT event_id, parent_event_id FROM events WHERE parent_event_id IS NOT NULL ORDER BY event_id").fetchall()
    assert len(children) == 2
    for child_id, p_id in children:
        assert p_id == parent_id

    # Verify member assignments: m_deal1 and m_deal2 share part 1; m_officer has part 2
    mem_p = con.execute("SELECT mention_id, event_id FROM members ORDER BY mention_id").fetchall()
    mem_dict = dict(mem_p)
    assert mem_dict["m_deal1"] == mem_dict["m_deal2"]
    assert mem_dict["m_deal1"] != mem_dict["m_officer"]


def test_custom_decider_plugged_in():
    """A custom decider can be plugged in as the decider argument."""
    dim = 4
    rows = [
        {"mention_id": "m1", "published_at": "2025-06-01T10:00:00Z", "entity_id": "E1",
         "what": "KEYWORD_MERGE happening 1", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m2", "published_at": "2025-06-01T10:05:00Z", "entity_id": "E1",
         "what": "KEYWORD_MERGE happening 2", "vec": _unit_vec(dim, 1)},
        {"mention_id": "m3", "published_at": "2025-06-01T10:10:00Z", "entity_id": "E1",
         "what": "OTHER unmerged", "vec": _unit_vec(dim, 2)},
    ]

    def keyword_decider(a, b):
        if "KEYWORD_MERGE" in a.get("what", "") and "KEYWORD_MERGE" in b.get("what", ""):
            return True, True, 0.95
        return False, False, 0.0

    res = events2.build(_make_table(rows), decide=keyword_decider, complete_through=dt.date(2025, 6, 2))
    con = ts.view(build_id=res["build_id"])

    # m1 and m2 merge; m3 is separate
    e_rows = con.execute("SELECT event_id FROM events ORDER BY event_id").fetchall()
    assert len(e_rows) == 2, "custom decider should group m1 and m2 together, m3 separately"


def test_determinism():
    """Determinism: running build twice on identical input produces
    identical event IDs, member assignments, and counts.
    """
    dim = 4
    rows = [
        {"mention_id": "m1", "published_at": "2025-07-01T10:00:00Z", "entity_id": "E1",
         "item": "1.01", "event_type": "material_agreement_entered", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m2", "published_at": "2025-07-01T11:00:00Z", "entity_id": "E1",
         "item": "1.01", "event_type": "material_agreement_entered", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m3", "published_at": "2025-07-02T10:00:00Z", "entity_id": "E2",
         "item": "2.02", "event_type": "results_of_operations", "vec": _unit_vec(dim, 1)},
    ]
    tbl = _make_table(rows)

    res1 = events2.build(tbl, complete_through=dt.date(2025, 7, 5))
    con1 = ts.view(build_id=res1["build_id"])
    e1 = con1.execute("SELECT event_id, parent_event_id, date_start, date_end, event_type FROM events ORDER BY event_id").fetchall()
    m1 = con1.execute("SELECT event_id, mention_id FROM members ORDER BY event_id, mention_id").fetchall()

    res2 = events2.build(tbl, complete_through=dt.date(2025, 7, 5))
    con2 = ts.view(build_id=res2["build_id"])
    e2 = con2.execute("SELECT event_id, parent_event_id, date_start, date_end, event_type FROM events ORDER BY event_id").fetchall()
    m2 = con2.execute("SELECT event_id, mention_id FROM members ORDER BY event_id, mention_id").fetchall()

    assert e1 == e2, "event rows must be identical across runs"
    assert m1 == m2, "member rows must be identical across runs"
    assert res1["events"] == res2["events"]
    assert res1["members"] == res2["members"]


def test_later_mention_joins_existing_event():
    """A mention published later that joins an existing event is a new
    member row at its own time.
    """
    dim = 4
    rows = [
        # Day 1: F1 files
        {"mention_id": "m_day1", "published_at": "2025-08-01T10:00:00Z", "entity_id": "F1",
         "counterparty": "F2", "event_type": "acquisition_or_disposition", "vec": _unit_vec(dim, 0)},
        # Day 3: F2 files on the same deal
        {"mention_id": "m_day3", "published_at": "2025-08-03T15:00:00Z", "entity_id": "F2",
         "counterparty": "F1", "event_type": "acquisition_or_disposition", "vec": _unit_vec(dim, 0)},
    ]
    tbl = _make_table(rows)
    res = events2.build(tbl, complete_through=dt.date(2025, 8, 5))

    # Viewed at end of Day 1: only m_day1 is member
    con_day1 = ts.view(as_of="2025-08-01T23:59:59Z", build_id=res["build_id"])
    mems_day1 = con_day1.execute("SELECT mention_id FROM members").fetchall()
    assert mems_day1 == [("m_day1",)]

    # Viewed after Day 3: both mentions are members
    con_day3 = ts.view(as_of="2025-08-03T23:59:59Z", build_id=res["build_id"])
    mems_day3 = con_day3.execute("SELECT mention_id FROM members ORDER BY mention_id").fetchall()
    assert mems_day3 == [("m_day1",), ("m_day3",)]


def test_candidate_window_days_barrier():
    """Mentions separated by more than window_days do not form candidate pairs."""
    dim = 4
    rows = [
        {"mention_id": "m1", "published_at": "2025-09-01T10:00:00Z", "entity_id": "F1",
         "item": "1.01", "event_type": "material_agreement_entered", "vec": _unit_vec(dim, 0)},
        # 10 days later (> default window_days of 5)
        {"mention_id": "m2", "published_at": "2025-09-11T10:00:00Z", "entity_id": "F1",
         "item": "1.01", "event_type": "material_agreement_entered", "vec": _unit_vec(dim, 0)},
    ]
    tbl = _make_table(rows)
    res = events2.build(tbl, complete_through=dt.date(2025, 9, 15))
    con = ts.view(build_id=res["build_id"])

    # Separated by 10 days, so they do NOT merge into one event
    parent_events = con.execute("SELECT event_id FROM events WHERE parent_event_id IS NULL").fetchall()
    assert len(parent_events) == 2
