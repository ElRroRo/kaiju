"""Tests for Kaiju's causal online concept engine.

Pure ASCII by project convention.
"""

import datetime as dt
import shutil
import tempfile

import numpy as np
import pyarrow as pa
import pytest

from kaiju import concepts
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


def _build_complete(table, **kw):
    """A build whose last day is complete (so its final day is decided)."""
    import pyarrow.compute as pc
    last = pc.max(table.column("published_at")).as_py()
    last = ts._ts(last).date() if not isinstance(last, dt.date) or isinstance(last, dt.datetime) else last
    return concepts.build(table, complete_through=last, **kw)


def _make_table(rows):
    """Build a pyarrow Table matching mentions_parquet schema."""
    schema = pa.schema([
        ("mention_id", pa.string()),
        ("published_at", pa.timestamp("us", tz="UTC")),
        ("entity_id", pa.string()),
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


def test_no_lookahead():
    """Rewind to T shows identical concepts and memberships whether build
    saw only mentions up to T or the whole timeline."""
    dim = 8
    # Month 1: 2025-01-10 to 2025-01-20
    # 4 mentions on topic A (dim 0) with 2 distinct filers (F1, F2)
    m_past = [
        {"mention_id": "m1", "published_at": "2025-01-10T10:00:00Z", "entity_id": "F1",
         "vec": _unit_vec(dim, 0, 0.01), "what": "Tariff on steel", "evidence": "Item 8.01"},
        {"mention_id": "m2", "published_at": "2025-01-12T10:00:00Z", "entity_id": "F2",
         "vec": _unit_vec(dim, 0, 0.02), "what": "Import duty on steel", "evidence": "Item 7.01"},
        {"mention_id": "m3", "published_at": "2025-01-15T10:00:00Z", "entity_id": "F1",
         "vec": _unit_vec(dim, 0, 0.01), "what": "Tariff duties steel", "evidence": "Item 8.01"},
        {"mention_id": "m4", "published_at": "2025-01-18T10:00:00Z", "entity_id": "F2",
         "vec": _unit_vec(dim, 0, 0.02), "what": "Customs duties on steel imports", "evidence": "Item 8.01"},
    ]

    # Month 2: 2025-02-05 to 2025-02-20
    # Future mentions: 2 join topic A, and 4 form topic B (dim 1)
    m_future = [
        {"mention_id": "m5", "published_at": "2025-02-05T10:00:00Z", "entity_id": "F3",
         "vec": _unit_vec(dim, 0, 0.01), "what": "Steel tariffs continue", "evidence": "Item 8.01"},
        {"mention_id": "m6", "published_at": "2025-02-08T10:00:00Z", "entity_id": "F1",
         "vec": _unit_vec(dim, 0, 0.01), "what": "Steel duties update", "evidence": "Item 8.01"},
        {"mention_id": "m7", "published_at": "2025-02-10T10:00:00Z", "entity_id": "F4",
         "vec": _unit_vec(dim, 1, 0.01), "what": "CFO resigned", "evidence": "Item 5.02"},
        {"mention_id": "m8", "published_at": "2025-02-12T10:00:00Z", "entity_id": "F5",
         "vec": _unit_vec(dim, 1, 0.02), "what": "Chief financial officer departure", "evidence": "Item 5.02"},
        {"mention_id": "m9", "published_at": "2025-02-15T10:00:00Z", "entity_id": "F4",
         "vec": _unit_vec(dim, 1, 0.01), "what": "CFO transition announced", "evidence": "Item 5.02"},
        {"mention_id": "m10", "published_at": "2025-02-18T10:00:00Z", "entity_id": "F5",
         "vec": _unit_vec(dim, 1, 0.02), "what": "Executive officer change CFO", "evidence": "Item 5.02"},
    ]

    params = {
        "tau_assign": 0.75,
        "tau_birth": 0.80,
        "birth_every": 4,
        "min_members": 3,
        "min_filers": 2,
        "buffer_days": 90,
    }

    t_cutoff = "2025-01-31T23:59:59Z"

    # Build 1: saw only past mentions up to T
    res1 = concepts.build(_make_table(m_past), params=params, complete_through=dt.date(2025, 1, 31))
    con1 = ts.view(as_of=t_cutoff, build_id=res1["build_id"])
    c1 = con1.execute("SELECT concept_id, born_at FROM concepts ORDER BY concept_id").fetchall()
    m1 = con1.execute("SELECT concept_id, mention_id, assigned_at FROM concept_members ORDER BY concept_id, mention_id").fetchall()

    # Build 2: saw the full timeline
    res2 = concepts.build(_make_table(m_past + m_future), params=params, complete_through=dt.date(2025, 2, 28))
    con2 = ts.view(as_of=t_cutoff, build_id=res2["build_id"])
    c2 = con2.execute("SELECT concept_id, born_at FROM concepts ORDER BY concept_id").fetchall()
    m2 = con2.execute("SELECT concept_id, mention_id, assigned_at FROM concept_members ORDER BY concept_id, mention_id").fetchall()

    # THE TEST: rewind to T produces IDENTICAL concepts and memberships
    assert c1 == c2, "concepts at T must be identical between past-only and full build"
    assert m1 == m2, "memberships at T must be identical between past-only and full build"
    assert len(c1) == 1
    assert len(m1) == 4

    # Future build at today shows topic B and future members
    con2_today = ts.view(build_id=res2["build_id"])
    c2_today = con2_today.execute("SELECT concept_id FROM concepts ORDER BY concept_id").fetchall()
    assert len(c2_today) == 2, "full build today must show both topic A and topic B"


def test_permanent_ids_across_later_batches():
    """Concept IDs must be permanent and never reused."""
    dim = 4
    # Batch 1 forms c:000001
    b1 = [
        {"mention_id": "m1", "published_at": "2025-01-01T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m2", "published_at": "2025-01-02T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m3", "published_at": "2025-01-03T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
    ]
    # Batch 2 forms c:000002
    b2 = [
        {"mention_id": "m4", "published_at": "2025-01-10T00:00:00Z", "entity_id": "E3", "vec": _unit_vec(dim, 1)},
        {"mention_id": "m5", "published_at": "2025-01-11T00:00:00Z", "entity_id": "E4", "vec": _unit_vec(dim, 1)},
        {"mention_id": "m6", "published_at": "2025-01-12T00:00:00Z", "entity_id": "E3", "vec": _unit_vec(dim, 1)},
    ]
    params = {"tau_assign": 0.8, "tau_birth": 0.8, "birth_every": 3, "min_members": 3, "min_filers": 2}
    res = _build_complete(_make_table(b1 + b2), params=params)
    con = ts.view(build_id=res["build_id"])
    c_ids = [r[0] for r in con.execute("SELECT concept_id FROM concepts ORDER BY concept_id").fetchall()]
    assert c_ids == ["c:000001", "c:000002"]

    # Members of b1 point strictly to c:000001
    m_b1 = con.execute("SELECT concept_id FROM concept_members WHERE mention_id IN ('m1', 'm2', 'm3')").fetchall()
    assert all(r[0] == "c:000001" for r in m_b1)

    # Members of b2 point strictly to c:000002
    m_b2 = con.execute("SELECT concept_id FROM concept_members WHERE mention_id IN ('m4', 'm5', 'm6')").fetchall()
    assert all(r[0] == "c:000002" for r in m_b2)


def test_birth_needs_min_filers_distinct_filers():
    """A cluster needs at least min_filers distinct filers to form a concept."""
    dim = 4
    # 4 mentions, but all from the SAME entity E1
    single_filer = [
        {"mention_id": "m1", "published_at": "2025-01-01T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m2", "published_at": "2025-01-02T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m3", "published_at": "2025-01-03T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m4", "published_at": "2025-01-04T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
    ]
    params = {"tau_assign": 0.8, "tau_birth": 0.8, "birth_every": 4, "min_members": 3, "min_filers": 2}
    res1 = _build_complete(_make_table(single_filer), params=params)
    con1 = ts.view(build_id=res1["build_id"])
    assert con1.execute("SELECT count(*) FROM concepts").fetchone()[0] == 0, "must not form concept with only 1 filer"

    # Now add a mention from entity E2
    multi_filer = single_filer + [
        {"mention_id": "m5", "published_at": "2025-01-05T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0)},
    ]
    res2 = _build_complete(_make_table(multi_filer), params=params)
    con2 = ts.view(build_id=res2["build_id"])
    assert con2.execute("SELECT count(*) FROM concepts").fetchone()[0] == 1, "must form concept once second filer joins"


def test_born_at_is_never_before_its_members():
    """born_at must equal max(published_at) of founding members (late, never early)."""
    dim = 4
    dates = ["2025-01-05T12:00:00Z", "2025-01-10T15:30:00Z", "2025-01-20T08:00:00Z"]
    rows = [
        {"mention_id": "m1", "published_at": dates[0], "entity_id": "E1", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m2", "published_at": dates[1], "entity_id": "E2", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m3", "published_at": dates[2], "entity_id": "E3", "vec": _unit_vec(dim, 0)},
    ]
    params = {"tau_assign": 0.8, "tau_birth": 0.8, "birth_every": 3, "min_members": 3, "min_filers": 2}
    res = _build_complete(_make_table(rows), params=params)
    con = ts.view(build_id=res["build_id"])
    born_at = con.execute("SELECT born_at FROM concepts WHERE concept_id='c:000001'").fetchone()[0]
    expected_born = ts._ts(dates[2])
    # born_at is the end of the day the concept formed: never before any member
    assert born_at >= expected_born
    assert born_at == dt.datetime(expected_born.year, expected_born.month, expected_born.day, 23, 59, 59,
                                  tzinfo=dt.timezone.utc)

    # All founding members assigned_at equals born_at
    assigned_times = con.execute("SELECT assigned_at FROM concept_members WHERE concept_id='c:000001'").fetchall()
    assert all(r[0] == born_at for r in assigned_times)   # founders are assigned when the concept forms


def test_four_overrides_applied_on_read_and_surviving_rebuild():
    """The four overrides (merge, split, rename, reject) are applied on read
    and survive a rebuild."""
    dim = 4
    # Create 4 distinct concepts
    data = [
        # c:000001
        {"mention_id": "m1", "published_at": "2025-01-01T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0), "what": "T1"},
        {"mention_id": "m2", "published_at": "2025-01-02T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0), "what": "T1"},
        # c:000002
        {"mention_id": "m3", "published_at": "2025-01-03T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 1), "what": "T2"},
        {"mention_id": "m4", "published_at": "2025-01-04T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 1), "what": "T2"},
        # c:000003
        {"mention_id": "m5", "published_at": "2025-01-05T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 2), "what": "T3"},
        {"mention_id": "m6", "published_at": "2025-01-06T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 2), "what": "T3"},
        # c:000004
        {"mention_id": "m7", "published_at": "2025-01-07T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 3), "what": "T4"},
        {"mention_id": "m8", "published_at": "2025-01-08T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 3), "what": "T4"},
    ]
    params = {"tau_assign": 0.8, "tau_birth": 0.8, "birth_every": 2, "min_members": 2, "min_filers": 2}
    table = _make_table(data)

    # Initial build
    res1 = _build_complete(table, params=params)
    con = ts.view(build_id=res1["build_id"])
    assert con.execute("SELECT count(*) FROM concepts").fetchone()[0] == 4

    # Add the four overrides
    ts.add_override("concept_merge", {"into": "c:000001", "concepts": ["c:000002"]}, reason="same economic theme")
    ts.add_override("concept_rename", {"concept": "c:000001", "label": "Consolidated Theme"}, reason="owner preference")
    ts.add_override("concept_split", {"from": "c:000003", "mentions": ["m6"], "new_concept": "c:split-1", "label": "Split Off"}, reason="separate topic")
    ts.add_override("concept_reject", {"concept": "c:000004"}, reason="noisy cluster")

    # Read with corrections
    con_corr = ts.view(with_corrections=True, build_id=res1["build_id"])

    # 1. merge check
    c_ids = [r[0] for r in con_corr.execute("SELECT concept_id FROM concepts ORDER BY concept_id").fetchall()]
    assert "c:000002" not in c_ids, "merged concept c:000002 must not exist"
    m_c1 = [r[0] for r in con_corr.execute("SELECT mention_id FROM concept_members WHERE concept_id='c:000001' ORDER BY mention_id").fetchall()]
    assert m_c1 == ["m1", "m2", "m3", "m4"], "c:000001 must contain merged members"

    # 2. rename check
    lbl = con_corr.execute("SELECT label FROM concepts WHERE concept_id='c:000001'").fetchone()[0]
    assert lbl == "Consolidated Theme"

    # 3. split check
    assert "c:split-1" in c_ids
    split_m = [r[0] for r in con_corr.execute("SELECT mention_id FROM concept_members WHERE concept_id='c:split-1'").fetchall()]
    assert split_m == ["m6"]

    # 4. reject check
    assert "c:000004" not in c_ids
    rej_m = con_corr.execute("SELECT count(*) FROM concept_members WHERE concept_id='c:000004'").fetchone()[0]
    assert rej_m == 0

    # REBUILD: simulate running build again (e.g. nightly rerun)
    res2 = _build_complete(table, params=params)
    con_rebuilt = ts.view(with_corrections=True, build_id=res2["build_id"])

    # Verify overrides survived the rebuild
    c_ids_rebuilt = [r[0] for r in con_rebuilt.execute("SELECT concept_id FROM concepts ORDER BY concept_id").fetchall()]
    assert "c:000002" not in c_ids_rebuilt
    assert "c:000004" not in c_ids_rebuilt
    assert "c:split-1" in c_ids_rebuilt
    assert con_rebuilt.execute("SELECT label FROM concepts WHERE concept_id='c:000001'").fetchone()[0] == "Consolidated Theme"
    assert [r[0] for r in con_rebuilt.execute("SELECT mention_id FROM concept_members WHERE concept_id='c:000001' ORDER BY mention_id").fetchall()] == ["m1", "m2", "m3", "m4"]


def test_labels_use_only_members_assigned_by_snapshot_date():
    """Labels in concept_labels must use only members assigned by snapshot_as_of."""
    dim = 4
    # Month 1: 3 mentions on topic A with trade tariff vocabulary
    m_jan = [
        {"mention_id": "m1", "published_at": "2025-01-10T10:00:00Z", "entity_id": "E1",
         "vec": _unit_vec(dim, 0, 0.01), "what": "Tariff imposed on foreign imports", "evidence": "Item 8.01"},
        {"mention_id": "m2", "published_at": "2025-01-15T10:00:00Z", "entity_id": "E2",
         "vec": _unit_vec(dim, 0, 0.02), "what": "Customs duties on trade imports", "evidence": "Item 8.01"},
        {"mention_id": "m3", "published_at": "2025-01-20T10:00:00Z", "entity_id": "E1",
         "vec": _unit_vec(dim, 0, 0.01), "what": "Tariff duty increase", "evidence": "Item 8.01"},
    ]
    # Month 2: 1 more mention on topic A with semiconductor vocabulary
    m_feb = [
        {"mention_id": "m4", "published_at": "2025-02-15T10:00:00Z", "entity_id": "E3",
         "vec": _unit_vec(dim, 0, 0.01), "what": "Semiconductor microchip supply bottleneck", "evidence": "Item 8.01"},
    ]
    params = {"tau_assign": 0.75, "tau_birth": 0.80, "birth_every": 3, "min_members": 2, "min_filers": 2}
    res = concepts.build(_make_table(m_jan + m_feb), params=params, snapshot_every="M",
                         complete_through=dt.date(2025, 2, 28))   # February declared complete

    # Rewind to end of January
    con_jan = ts.view(as_of="2025-01-31T23:59:59Z", build_id=res["build_id"])
    jan_snap = con_jan.execute("SELECT top_terms, representative_phrases FROM concept_labels WHERE concept_id='c:000001'").fetchone()
    assert jan_snap is not None
    jan_terms, jan_phrases = jan_snap
    # January terms must include tariff/customs/imports
    assert any("tariff" in t or "import" in t or "duties" in t for t in jan_terms)
    # January snapshot must NOT contain February words
    assert not any("semiconductor" in t or "microchip" in t for t in jan_terms)

    # Rewind to end of February
    con_feb = ts.view(as_of="2025-02-28T23:59:59Z", build_id=res["build_id"])
    feb_snap = con_feb.execute("SELECT top_terms, representative_phrases FROM concept_labels WHERE concept_id='c:000001'").fetchone()
    feb_terms, feb_phrases = feb_snap
    # February snapshot includes February words and phrases
    assert any("semiconductor" in t or "microchip" in t or "bottleneck" in t for t in feb_terms)
    assert any("semiconductor" in p.lower() for p in feb_phrases)


def test_determinism_same_input_gives_same_ids():
    """Identical input produces identical concept IDs, assignments and labels."""
    dim = 4
    data = [
        {"mention_id": "m1", "published_at": "2025-01-01T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0), "what": "Alfa"},
        {"mention_id": "m2", "published_at": "2025-01-02T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0), "what": "Bravo"},
        {"mention_id": "m3", "published_at": "2025-01-03T00:00:00Z", "entity_id": "E3", "vec": _unit_vec(dim, 1), "what": "Charlie"},
        {"mention_id": "m4", "published_at": "2025-01-04T00:00:00Z", "entity_id": "E4", "vec": _unit_vec(dim, 1), "what": "Delta"},
    ]
    params = {"tau_assign": 0.8, "tau_birth": 0.8, "birth_every": 2, "min_members": 2, "min_filers": 2}
    table = _make_table(data)

    tmp_dir1 = tempfile.mkdtemp()
    tmp_dir2 = tempfile.mkdtemp()
    try:
        import os
        os.environ["KAIJU_DATA"] = tmp_dir1
        res1 = _build_complete(table, params=params)
        con1 = ts.view(build_id=res1["build_id"])
        c1 = con1.execute("SELECT concept_id, born_at, label FROM concepts ORDER BY concept_id").fetchall()
        m1 = con1.execute("SELECT concept_id, mention_id, assigned_at, cosine FROM concept_members ORDER BY concept_id, mention_id").fetchall()

        os.environ["KAIJU_DATA"] = tmp_dir2
        res2 = _build_complete(table, params=params)
        con2 = ts.view(build_id=res2["build_id"])
        c2 = con2.execute("SELECT concept_id, born_at, label FROM concepts ORDER BY concept_id").fetchall()
        m2 = con2.execute("SELECT concept_id, mention_id, assigned_at, cosine FROM concept_members ORDER BY concept_id, mention_id").fetchall()

        assert c1 == c2, "concepts must be identical across runs"
        assert m1 == m2, "memberships must be identical across runs"
    finally:
        shutil.rmtree(tmp_dir1, ignore_errors=True)
        shutil.rmtree(tmp_dir2, ignore_errors=True)


def test_outlier_buffer_expiration():
    """Mentions older than buffer_days that never formed a concept are recorded as unassigned."""
    dim = 4
    # Outlier mention at Day 0
    # Then regular mentions at Day 100 (> 90 days)
    data = [
        {"mention_id": "m_outlier", "published_at": "2025-01-01T00:00:00Z", "entity_id": "E1",
         "vec": _unit_vec(dim, 3), "what": "Isolated event"},
        {"mention_id": "m1", "published_at": "2025-04-20T00:00:00Z", "entity_id": "E1",
         "vec": _unit_vec(dim, 0), "what": "Main stream"},
        {"mention_id": "m2", "published_at": "2025-04-21T00:00:00Z", "entity_id": "E2",
         "vec": _unit_vec(dim, 0), "what": "Main stream"},
    ]
    params = {"tau_assign": 0.8, "tau_birth": 0.8, "birth_every": 2, "min_members": 2, "min_filers": 2, "buffer_days": 90}
    res = _build_complete(_make_table(data), params=params)
    assert res["unassigned"] >= 1

    con = ts.view(build_id=res["build_id"])
    # In concept_members view, only assigned members appear
    assigned = [r[0] for r in con.execute("SELECT mention_id FROM concept_members").fetchall()]
    assert "m_outlier" not in assigned
    assert set(assigned) == {"m1", "m2"}

    # In raw_concept_members, m_outlier is recorded with concept_id NULL
    unassigned_row = con.execute("SELECT mention_id, concept_id FROM raw_concept_members WHERE mention_id='m_outlier'").fetchone()
    assert unassigned_row is not None
    assert unassigned_row[1] is None


def test_no_lookahead_mid_day_and_mid_month():
    """The case the first version failed: a rewind to a time inside a day and inside a month.
    A concept whose members all exist by T is still NOT knowable at T if it forms at the end
    of T's day; a build that stops at T must not show it either."""
    dim = 8
    rows = [{"mention_id": "a%d" % i, "published_at": "2025-03-10T%02d:00:00Z" % (8 + i),
             "entity_id": "F%d" % (i % 3), "vec": _unit_vec(dim, 2, 0.01 * (i + 1)),
             "what": "plant closure", "evidence": "closed the plant"} for i in range(6)]
    later = [{"mention_id": "z1", "published_at": "2025-03-11T09:00:00Z", "entity_id": "F9",
              "vec": _unit_vec(dim, 5, 0.0), "what": "x", "evidence": "x"}]
    params = {"tau_assign": 0.9, "tau_birth": 0.9, "min_members": 5, "min_filers": 2, "buffer_days": 90}
    t = "2025-03-10T15:30:00Z"
    cut = concepts.build(_make_table(rows), params=params)              # stops at T: its day is not over
    full = concepts.build(_make_table(rows + later), params=params, complete_through=dt.date(2025, 3, 11))
    q = "SELECT concept_id, born_at FROM concepts ORDER BY 1"
    qm = "SELECT concept_id, mention_id, assigned_at FROM concept_members ORDER BY 1, 2"
    a, b = ts.view(as_of=t, build_id=cut["build_id"]), ts.view(as_of=t, build_id=full["build_id"])
    assert a.execute(q).fetchall() == b.execute(q).fetchall() == []
    assert a.execute(qm).fetchall() == b.execute(qm).fetchall()
    born = ts.view(build_id=full["build_id"]).execute(q).fetchall()
    assert len(born) == 1 and ts._ts(born[0][1]) == dt.datetime(2025, 3, 10, 23, 59, 59, tzinfo=dt.timezone.utc)
