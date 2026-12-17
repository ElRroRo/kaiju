"""Tests for Kaiju's causal online themes engine.

Pure ASCII by project convention.
"""

from collections import Counter
import datetime as dt
import json
import shutil
import tempfile

import numpy as np
import pyarrow as pa
import pytest

from kaiju import concepts
from kaiju import textstore as ts
from kaiju import themes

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


def test_no_lookahead_month_end_and_mid_month():
    """A build cut at T equals the full build viewed at T, both mid-month and at month end."""
    dim = 8
    # Month 1 (Jan 2025):
    # Two concepts form in Jan:
    # C1: dim 0 (steel tariff)
    # C2: dim 0 with small noise (customs duties)
    # Cosine between C1 and C2 is ~0.7-0.9 >= tau_theme (0.6), so they merge into Theme 1.
    m_jan = [
        # Concept 1: steel tariffs
        {"mention_id": "m1", "published_at": "2025-01-10T10:00:00Z", "entity_id": "F1",
         "vec": _unit_vec(dim, 0, 0.0), "what": "Tariff on steel", "evidence": "Item 8.01"},
        {"mention_id": "m2", "published_at": "2025-01-12T10:00:00Z", "entity_id": "F2",
         "vec": _unit_vec(dim, 0, 0.01), "what": "Tariff steel update", "evidence": "Item 8.01"},
        # Concept 2: customs duties
        {"mention_id": "m3", "published_at": "2025-01-15T10:00:00Z", "entity_id": "F1",
         "vec": _unit_vec(dim, 0, 0.35), "what": "Customs duties on steel imports", "evidence": "Item 8.01"},
        {"mention_id": "m4", "published_at": "2025-01-18T10:00:00Z", "entity_id": "F2",
         "vec": _unit_vec(dim, 0, 0.36), "what": "Customs duties tariffs", "evidence": "Item 8.01"},
    ]

    # Month 2 (Feb 2025):
    # Future mentions:
    # Concepts 3 and 4 form executive turnover:
    # C3: dim 2 (CFO departure)
    # C4: dim 2 with noise (CEO departure)
    m_feb = [
        {"mention_id": "m5", "published_at": "2025-02-05T10:00:00Z", "entity_id": "F3",
         "vec": _unit_vec(dim, 2, 0.0), "what": "CFO resigned", "evidence": "Item 5.02"},
        {"mention_id": "m6", "published_at": "2025-02-08T10:00:00Z", "entity_id": "F4",
         "vec": _unit_vec(dim, 2, 0.01), "what": "CFO departure", "evidence": "Item 5.02"},
        {"mention_id": "m7", "published_at": "2025-02-10T10:00:00Z", "entity_id": "F3",
         "vec": _unit_vec(dim, 2, 0.35), "what": "CEO retired", "evidence": "Item 5.02"},
        {"mention_id": "m8", "published_at": "2025-02-12T10:00:00Z", "entity_id": "F4",
         "vec": _unit_vec(dim, 2, 0.36), "what": "Chief executive officer transition", "evidence": "Item 5.02"},
    ]

    c_params = {
        "tau_assign": 0.95,
        "tau_birth": 0.85,
        "min_members": 2,
        "min_filers": 2,
        "buffer_days": 90,
    }
    t_params = {
        "tau_theme": 0.60,
        "min_concepts": 2,
        "min_months": 3,
    }

    # Build 1: cut at mid-month Feb (2025-02-15 12:00:00)
    # January is completed (because m5-m8 are in Feb). February is NOT completed yet.
    table_cut = _make_table(m_jan + m_feb)
    c_res_cut = concepts.build(table_cut, params=c_params, complete_through=dt.date(2025, 2, 15))
    t_res_cut = themes.build(table_cut, concepts_build_id=c_res_cut["build_id"], params=t_params,
                             complete_through=dt.date(2025, 2, 15))

    # Build 2: full build completed through February 28
    # Later mention in March to ensure February is closed
    m_mar = [
        {"mention_id": "m9", "published_at": "2025-03-05T10:00:00Z", "entity_id": "F1",
         "vec": _unit_vec(dim, 5, 0.0), "what": "Unrelated topic", "evidence": "Item 8.01"},
    ]
    table_full = _make_table(m_jan + m_feb + m_mar)
    c_res_full = concepts.build(table_full, params=c_params, complete_through=dt.date(2025, 2, 28))
    t_res_full = themes.build(table_full, concepts_build_id=c_res_full["build_id"], params=t_params,
                              complete_through=dt.date(2025, 2, 28))

    # Check 1: Mid-month rewind at 2025-02-15T12:00:00Z
    t_mid = "2025-02-15T12:00:00Z"
    con_cut_mid = ts.view(as_of=t_mid, build_id=t_res_cut["build_id"])
    con_full_mid = ts.view(as_of=t_mid, build_id=t_res_full["build_id"])

    themes_cut_mid = con_cut_mid.execute("SELECT theme_id, snapshot_as_of, name FROM themes ORDER BY theme_id").fetchall()
    themes_full_mid = con_full_mid.execute("SELECT theme_id, snapshot_as_of, name FROM themes ORDER BY theme_id").fetchall()
    members_cut_mid = con_cut_mid.execute("SELECT theme_id, concept_id FROM theme_members ORDER BY theme_id, concept_id").fetchall()
    members_full_mid = con_full_mid.execute("SELECT theme_id, concept_id FROM theme_members ORDER BY theme_id, concept_id").fetchall()

    assert themes_cut_mid == themes_full_mid, "mid-month view must be identical between cut and full build"
    assert members_cut_mid == members_full_mid, "mid-month members must be identical between cut and full build"
    assert len(themes_cut_mid) == 1, "at mid-Feb, only Jan snapshot should be visible (Feb is not completed)"
    assert themes_cut_mid[0][0] == "t:000001"

    # Check 2: Month-end rewind at 2025-01-31T23:59:59Z
    t_month_end = "2025-01-31T23:59:59Z"
    con_cut_end = ts.view(as_of=t_month_end, build_id=t_res_cut["build_id"])
    con_full_end = ts.view(as_of=t_month_end, build_id=t_res_full["build_id"])

    themes_cut_end = con_cut_end.execute("SELECT theme_id, snapshot_as_of, name FROM themes ORDER BY theme_id").fetchall()
    themes_full_end = con_full_end.execute("SELECT theme_id, snapshot_as_of, name FROM themes ORDER BY theme_id").fetchall()
    assert themes_cut_end == themes_full_end
    assert len(themes_cut_end) == 1

    # Check 3: Full build viewed at Feb 28 shows both Theme 1 and Theme 2
    con_full_today = ts.view(as_of="2025-02-28T23:59:59Z", build_id=t_res_full["build_id"])
    themes_today = con_full_today.execute("SELECT theme_id FROM themes ORDER BY theme_id").fetchall()
    assert [r[0] for r in themes_today] == ["t:000001", "t:000002"]


def test_stable_ids_across_snapshots():
    """Theme IDs remain stable across consecutive snapshots when member overlap is >= 0.5."""
    dim = 8

    def norm_vec(arr):
        v = np.array(arr, dtype=np.float32)
        return (v / np.linalg.norm(v)).tolist()

    v1 = norm_vec([1, 0, 0, 0, 0, 0, 0, 0])
    v2 = norm_vec([0.7, 0.7, 0, 0, 0, 0, 0, 0])
    v3 = norm_vec([0.8, 0.4, 0.4, 0, 0, 0, 0, 0])
    v4 = norm_vec([0, 0, 0, 0, 1, 0, 0, 0])
    v5 = norm_vec([0, 0, 0, 0, 0.7, 0.7, 0, 0])

    # Month 1 (Jan 2025):
    # C1 (v1) and C2 (v2) form theme t:000001
    m_jan = [
        {"mention_id": "m1", "published_at": "2025-01-05T00:00:00Z", "entity_id": "E1", "vec": v1, "what": "Tariff steel 1"},
        {"mention_id": "m2", "published_at": "2025-01-06T00:00:00Z", "entity_id": "E2", "vec": v1, "what": "Tariff steel 1"},
        {"mention_id": "m3", "published_at": "2025-01-10T00:00:00Z", "entity_id": "E1", "vec": v2, "what": "Tariff steel 2"},
        {"mention_id": "m4", "published_at": "2025-01-11T00:00:00Z", "entity_id": "E2", "vec": v2, "what": "Tariff steel 2"},
    ]
    # Month 2 (Feb 2025):
    # C3 (v3) joins the tariff cluster -> {C1, C2, C3} has Jaccard = 2/3 >= 0.5 with {C1, C2}.
    # And C4 (v4) + C5 (v5) form a brand new topic (Theme 2).
    m_feb = [
        {"mention_id": "m5", "published_at": "2025-02-05T00:00:00Z", "entity_id": "E1", "vec": v3, "what": "Tariff steel 3"},
        {"mention_id": "m6", "published_at": "2025-02-06T00:00:00Z", "entity_id": "E2", "vec": v3, "what": "Tariff steel 3"},
        {"mention_id": "m7", "published_at": "2025-02-10T00:00:00Z", "entity_id": "E3", "vec": v4, "what": "Energy renewables 1"},
        {"mention_id": "m8", "published_at": "2025-02-11T00:00:00Z", "entity_id": "E4", "vec": v4, "what": "Energy renewables 1"},
        {"mention_id": "m9", "published_at": "2025-02-15T00:00:00Z", "entity_id": "E3", "vec": v5, "what": "Energy renewables 2"},
        {"mention_id": "m10", "published_at": "2025-02-16T00:00:00Z", "entity_id": "E4", "vec": v5, "what": "Energy renewables 2"},
    ]

    c_params = {"tau_assign": 0.90, "tau_birth": 0.90, "min_members": 2, "min_filers": 2, "buffer_days": 90}
    t_params = {"tau_theme": 0.60, "min_concepts": 2, "min_months": 3}

    table = _make_table(m_jan + m_feb)
    c_res = concepts.build(table, params=c_params, complete_through=dt.date(2025, 2, 28))
    t_res = themes.build(table, concepts_build_id=c_res["build_id"], params=t_params,
                         complete_through=dt.date(2025, 2, 28))

    # Query snapshot 1 (end of Jan 2025)
    con_jan = ts.view(as_of="2025-01-31T23:59:59Z", build_id=t_res["build_id"])
    t_jan = con_jan.execute("SELECT theme_id FROM themes ORDER BY theme_id").fetchall()
    assert [r[0] for r in t_jan] == ["t:000001"]
    m_jan_cids = sorted(r[0] for r in con_jan.execute("SELECT concept_id FROM theme_members WHERE theme_id='t:000001'").fetchall())
    assert m_jan_cids == ["c:000001", "c:000002"]

    # Query snapshot 2 (end of Feb 2025)
    con_feb = ts.view(as_of="2025-02-28T23:59:59Z", build_id=t_res["build_id"])
    t_feb = con_feb.execute("SELECT theme_id FROM themes ORDER BY theme_id").fetchall()
    assert [r[0] for r in t_feb] == ["t:000001", "t:000002"]

    # In Feb, t:000001 preserved its ID and now includes c:000003
    m_feb_cids_t1 = sorted(r[0] for r in con_feb.execute("SELECT concept_id FROM theme_members WHERE theme_id='t:000001'").fetchall())
    assert m_feb_cids_t1 == ["c:000001", "c:000002", "c:000003"]

    # t:000002 has new concepts
    m_feb_cids_t2 = sorted(r[0] for r in con_feb.execute("SELECT concept_id FROM theme_members WHERE theme_id='t:000002'").fetchall())
    assert m_feb_cids_t2 == ["c:000004", "c:000005"]


def test_theme_overrides_applied_on_read_and_survive_rebuild():
    """theme_merge, theme_rename, and theme_reject are applied on read and survive a rebuild."""
    dim = 8
    # Month 1: 3 distinct themes (pairs of concepts at dim 0, dim 2, dim 4)
    data = [
        # Theme 1: dim 0
        {"mention_id": "m1", "published_at": "2025-01-01T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m2", "published_at": "2025-01-02T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m3", "published_at": "2025-01-03T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0, 0.3)},
        {"mention_id": "m4", "published_at": "2025-01-04T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0, 0.3)},
        # Theme 2: dim 2
        {"mention_id": "m5", "published_at": "2025-01-05T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 2)},
        {"mention_id": "m6", "published_at": "2025-01-06T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 2)},
        {"mention_id": "m7", "published_at": "2025-01-07T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 2, 0.3)},
        {"mention_id": "m8", "published_at": "2025-01-08T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 2, 0.3)},
        # Theme 3: dim 4
        {"mention_id": "m9", "published_at": "2025-01-09T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 4)},
        {"mention_id": "m10", "published_at": "2025-01-10T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 4)},
        {"mention_id": "m11", "published_at": "2025-01-11T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 4, 0.3)},
        {"mention_id": "m12", "published_at": "2025-01-12T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 4, 0.3)},
    ]
    c_params = {"tau_assign": 0.95, "tau_birth": 0.85, "min_members": 2, "min_filers": 2, "buffer_days": 90}
    t_params = {"tau_theme": 0.60, "min_concepts": 2, "min_months": 3}

    table = _make_table(data)
    c_res = concepts.build(table, params=c_params, complete_through=dt.date(2025, 1, 31))
    t_res1 = themes.build(table, concepts_build_id=c_res["build_id"], params=t_params,
                          complete_through=dt.date(2025, 1, 31))

    con1 = ts.view(build_id=t_res1["build_id"])
    init_themes = [r[0] for r in con1.execute("SELECT theme_id FROM themes ORDER BY theme_id").fetchall()]
    assert init_themes == ["t:000001", "t:000002", "t:000003"]

    # Apply overrides:
    # 1. Rename t:000001
    ts.add_override("theme_rename", {"theme": "t:000001", "name": "Global Trade Wars"}, reason="owner preference")
    # 2. Merge t:000002 into t:000001
    ts.add_override("theme_merge", {"into": "t:000001", "themes": ["t:000002"]}, reason="macro consolidation")
    # 3. Reject t:000003
    ts.add_override("theme_reject", {"theme": "t:000003"}, reason="noisy cluster")

    # Read with corrections
    con_corr = ts.view(with_corrections=True, build_id=t_res1["build_id"])
    corr_themes = [r[0] for r in con_corr.execute("SELECT theme_id FROM themes ORDER BY theme_id").fetchall()]
    assert corr_themes == ["t:000001"], "t:000002 merged and t:000003 rejected"

    # Check renamed
    lbl = con_corr.execute("SELECT name FROM themes WHERE theme_id='t:000001'").fetchone()[0]
    assert lbl == "Global Trade Wars"

    # Check merged members
    members_t1 = sorted(r[0] for r in con_corr.execute("SELECT concept_id FROM theme_members WHERE theme_id='t:000001'").fetchall())
    assert members_t1 == ["c:000001", "c:000002", "c:000003", "c:000004"]

    # Rebuild themes (e.g. nightly rebuild)
    t_res2 = themes.build(table, concepts_build_id=c_res["build_id"], params=t_params,
                          complete_through=dt.date(2025, 1, 31))
    con_rebuilt = ts.view(with_corrections=True, build_id=t_res2["build_id"])

    rebuilt_themes = [r[0] for r in con_rebuilt.execute("SELECT theme_id FROM themes ORDER BY theme_id").fetchall()]
    assert rebuilt_themes == ["t:000001"]
    assert con_rebuilt.execute("SELECT name FROM themes WHERE theme_id='t:000001'").fetchone()[0] == "Global Trade Wars"
    rebuilt_m = sorted(r[0] for r in con_rebuilt.execute("SELECT concept_id FROM theme_members WHERE theme_id='t:000001'").fetchall())
    assert rebuilt_m == ["c:000001", "c:000002", "c:000003", "c:000004"]


def test_activity_counts_per_month():
    """activity JSON accurately records member mention assignments per month."""
    dim = 4
    # Concept 1 (dim 0): 2 mentions in Jan, 1 in Feb
    # Concept 2 (dim 0 with 0.3 noise): 1 mention in Jan, 3 in Feb
    # Together in theme t:000001: Jan total = 3, Feb total = 4
    data = [
        # Concept 1 founders (Jan)
        {"mention_id": "m1", "published_at": "2025-01-05T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m2", "published_at": "2025-01-06T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0)},
        # Concept 2 founders (Jan)
        {"mention_id": "m3", "published_at": "2025-01-07T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0, 0.3)},
        {"mention_id": "m4", "published_at": "2025-01-08T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0, 0.3)},
        # Feb assignments to Concept 1
        {"mention_id": "m5", "published_at": "2025-02-10T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
        # Feb assignments to Concept 2
        {"mention_id": "m6", "published_at": "2025-02-12T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0, 0.3)},
        {"mention_id": "m7", "published_at": "2025-02-14T00:00:00Z", "entity_id": "E3", "vec": _unit_vec(dim, 0, 0.3)},
    ]
    c_params = {"tau_assign": 0.95, "tau_birth": 0.85, "min_members": 2, "min_filers": 2, "buffer_days": 90}
    t_params = {"tau_theme": 0.60, "min_concepts": 2, "min_months": 3}

    table = _make_table(data)
    c_res = concepts.build(table, params=c_params, complete_through=dt.date(2025, 2, 28))
    t_res = themes.build(table, concepts_build_id=c_res["build_id"], params=t_params,
                         complete_through=dt.date(2025, 2, 28))

    # Check Jan snapshot: only Jan activity (4 mentions: m1, m2, m3, m4)
    con_jan = ts.view(as_of="2025-01-31T23:59:59Z", build_id=t_res["build_id"])
    act_jan_raw = con_jan.execute("SELECT activity FROM themes WHERE theme_id='t:000001'").fetchone()[0]
    act_jan = json.loads(act_jan_raw)
    assert act_jan == {"2025-01": 4}

    # Check Feb snapshot: Jan activity (4) + Feb activity (3)
    con_feb = ts.view(as_of="2025-02-28T23:59:59Z", build_id=t_res["build_id"])
    act_feb_raw = con_feb.execute("SELECT activity FROM themes WHERE theme_id='t:000001'").fetchone()[0]
    act_feb = json.loads(act_feb_raw)
    assert act_feb == {"2025-01": 4, "2025-02": 3}


def test_determinism_same_input_gives_same_ids():
    """Identical input produces identical theme IDs, snapshots, and memberships."""
    dim = 4
    data = [
        {"mention_id": "m1", "published_at": "2025-01-01T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0), "what": "Tariff"},
        {"mention_id": "m2", "published_at": "2025-01-02T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0), "what": "Tariff"},
        {"mention_id": "m3", "published_at": "2025-01-03T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0, 0.3), "what": "Customs"},
        {"mention_id": "m4", "published_at": "2025-01-04T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0, 0.3), "what": "Customs"},
    ]
    c_params = {"tau_assign": 0.95, "tau_birth": 0.85, "min_members": 2, "min_filers": 2, "buffer_days": 90}
    t_params = {"tau_theme": 0.60, "min_concepts": 2, "min_months": 3}
    table = _make_table(data)

    tmp1 = tempfile.mkdtemp()
    tmp2 = tempfile.mkdtemp()
    try:
        import os
        os.environ["KAIJU_DATA"] = tmp1
        c_res1 = concepts.build(table, params=c_params, complete_through=dt.date(2025, 1, 31))
        t_res1 = themes.build(table, concepts_build_id=c_res1["build_id"], params=t_params, complete_through=dt.date(2025, 1, 31))
        con1 = ts.view(build_id=t_res1["build_id"])
        th1 = con1.execute("SELECT theme_id, snapshot_as_of, name, labels, activity FROM themes ORDER BY theme_id").fetchall()
        tm1 = con1.execute("SELECT theme_id, concept_id FROM theme_members ORDER BY theme_id, concept_id").fetchall()

        os.environ["KAIJU_DATA"] = tmp2
        c_res2 = concepts.build(table, params=c_params, complete_through=dt.date(2025, 1, 31))
        t_res2 = themes.build(table, concepts_build_id=c_res2["build_id"], params=t_params, complete_through=dt.date(2025, 1, 31))
        con2 = ts.view(build_id=t_res2["build_id"])
        th2 = con2.execute("SELECT theme_id, snapshot_as_of, name, labels, activity FROM themes ORDER BY theme_id").fetchall()
        tm2 = con2.execute("SELECT theme_id, concept_id FROM theme_members ORDER BY theme_id, concept_id").fetchall()

        assert th1 == th2, "themes must be strictly identical across runs"
        assert tm1 == tm2, "theme members must be strictly identical across runs"
    finally:
        shutil.rmtree(tmp1, ignore_errors=True)
        shutil.rmtree(tmp2, ignore_errors=True)


def test_single_concept_persistence_qualification():
    """A theme requires at least min_concepts concepts or one concept spanning >= min_months distinct months."""
    dim = 4
    # Single concept (dim 0):
    # Jan: 2 mentions
    # Feb: 1 mention
    # At end of Feb: 2 distinct months < min_months=3, and 1 concept < min_concepts=2 -> NO theme
    m_jan_feb = [
        {"mention_id": "m1", "published_at": "2025-01-05T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m2", "published_at": "2025-01-06T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0)},
        {"mention_id": "m3", "published_at": "2025-02-10T00:00:00Z", "entity_id": "E1", "vec": _unit_vec(dim, 0)},
    ]
    c_params = {"tau_assign": 0.95, "tau_birth": 0.85, "min_members": 2, "min_filers": 2, "buffer_days": 90}
    t_params = {"tau_theme": 0.60, "min_concepts": 2, "min_months": 3}

    table1 = _make_table(m_jan_feb)
    c_res1 = concepts.build(table1, params=c_params, complete_through=dt.date(2025, 2, 28))
    t_res1 = themes.build(table1, concepts_build_id=c_res1["build_id"], params=t_params,
                          complete_through=dt.date(2025, 2, 28))
    con1 = ts.view(as_of="2025-02-28T23:59:59Z", build_id=t_res1["build_id"])
    assert con1.execute("SELECT count(*) FROM themes").fetchone()[0] == 0, "must not form a theme with 1 concept across only 2 months"

    # Add 1 mention in March: now the single concept spans 3 distinct months (Jan, Feb, Mar) >= min_months=3
    m_mar = [
        {"mention_id": "m4", "published_at": "2025-03-15T00:00:00Z", "entity_id": "E2", "vec": _unit_vec(dim, 0)},
    ]
    table2 = _make_table(m_jan_feb + m_mar)
    c_res2 = concepts.build(table2, params=c_params, complete_through=dt.date(2025, 3, 31))
    t_res2 = themes.build(table2, concepts_build_id=c_res2["build_id"], params=t_params,
                          complete_through=dt.date(2025, 3, 31))
    con2 = ts.view(as_of="2025-03-31T23:59:59Z", build_id=t_res2["build_id"])
    assert con2.execute("SELECT count(*) FROM themes").fetchone()[0] == 1, "must form a theme once single concept reaches 3 distinct months"
    theme_row = con2.execute("SELECT theme_id, activity FROM themes").fetchone()
    assert theme_row[0] == "t:000001"
    act = json.loads(theme_row[1])
    assert act == {"2025-01": 2, "2025-02": 1, "2025-03": 1}
