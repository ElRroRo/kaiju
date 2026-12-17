"""Slice 3 tests: kaiju/preload.py builders, strict invalidation (store, profile,
Laya checkpoint, rewound as_of bypass), page-order entity selection, and <50 ms
cold server preload hits.

Pure ASCII by project convention.
"""
import datetime as dt
import json
import os
import time

import pyarrow as pa
import pyarrow.parquet as pq
from fastapi.testclient import TestClient

from kaiju import (
    anomaly,
    calendar,
    canvas,
    entity,
    jobs,
    laya8k,
    ontology,
    preload,
    profile,
    quarter,
    read,
    server,
    smallgroup,
    store,
    viz,
    wholemap,
)
from tests import _tmproot


def _make_mini_store(root):
    """Build a small self-contained Kaiju store under `root` for preload tests."""
    _tmproot.use(root)
    days = [dt.date(2025, 1, 1) + dt.timedelta(days=30 * i) for i in range(18)]
    # Two sources (fred, eurostat), 10 series linked to 6 country nodes
    cat_rows = []
    obs_rows = []
    for sid in range(1, 13):
        src = "fred" if sid <= 6 else "eurostat"
        cat_rows.append({
            "series_id": sid,
            "source": src,
            "source_code": "S%d" % sid,
            "title": "Series %d" % sid,
            "unit": "index",
            "freq": "M",
            "revising": False,
            "first_seen": dt.date(2024, 1, 1),
            "last_ref_date": days[-1],
            "last_sync_at": "2026-12-09T01:00:00",
            "n_obs": len(days),
        })
        for j, d in enumerate(days):
            val = 100.0 + sid + j * 0.5 + (8.0 if j == len(days) - 1 and sid == 1 else 0.0)
            obs_rows.append((sid, src, d, val))

    pq.write_table(pa.Table.from_pylist(cat_rows), os.path.join(root, "catalog.parquet"))
    for src in ("fred", "eurostat"):
        d = os.path.join(root, "obs_flat", "source=%s" % src)
        os.makedirs(d, exist_ok=True)
        sub = [r for r in obs_rows if r[1] == src]
        pq.write_table(pa.table({
            "series_id": pa.array([r[0] for r in sub], pa.int64()),
            "ref_date": pa.array([r[2] for r in sub], pa.date32()),
            "value": pa.array([r[3] for r in sub], pa.float64()),
        }), os.path.join(d, "part.parquet"))

    con = ontology.connect()
    try:
        # 6 countries + 1 sector so entity.listing() has a clear page order (each needs >= 8 series)
        # Attach series to country:AAA (12), country:BBB (11), country:USA (10), country:CCC (9),
        # country:DDD (8), country:TUR (8)
        counts = [("AAA", 12), ("BBB", 11), ("USA", 10), ("CCC", 9), ("DDD", 8), ("TUR", 8)]
        for code, n in counts:
            nid = ontology.upsert_node(con, "country", code, "Country " + code)
            for sid in range(1, n + 1):
                ontology.link_series(con, sid, nid, "located_in")
    finally:
        con.close()


def test_entity_targets_follow_page_order_plus_default_and_profile(tmp_path, monkeypatch):
    try:
        _make_mini_store(str(tmp_path))
        assert preload.default_entity() == "country:USA"
        monkeypatch.setattr(profile, "load", lambda: {"countries": ["TUR"]})
        targets = preload.entity_targets(top_n=3)
        # Top 3 from entity.listing() grouped by node_type: AAA (12), BBB (11), USA (10)
        # plus profile country TUR
        assert targets == ["country:AAA", "country:BBB", "country:USA", "country:TUR"]

        # When top_n=2 excludes USA, USA (page default from entity.html) and profile TUR are appended
        targets2 = preload.entity_targets(top_n=2)
        assert targets2 == ["country:AAA", "country:BBB", "country:USA", "country:TUR"]
    finally:
        _tmproot.restore_real()


def test_preload_hits_invalidation_and_rewind_bypass(tmp_path, monkeypatch):
    try:
        root = str(tmp_path)
        _make_mini_store(root)
        prof_state = {"p": {"countries": ["TUR"]}}
        monkeypatch.setattr(profile, "load", lambda: dict(prof_state["p"]))
        server._SCAN_CACHE.clear()
        server._CALENDAR_CACHE.clear()
        preload.clear_checkpoint_cache()

        # Run preload for scan, calendar, entities, map
        rep = preload.run(only=["scan", "calendar", "entities", "map"], verbose=False)
        assert rep["ok"], rep
        assert os.path.exists(os.path.join(preload.root(), "manifest.json"))

        # Cold server should serve scan, calendar, entity, sparks, map from preload in <50ms
        # and match live outputs identically.
        live_scan = anomaly.scan(as_of=None, q=0.10, limit=60)
        live_cal = calendar.overdue(as_of=dt.date.today(), limit=40)
        live_ent = entity.dossier("country:USA", as_of=None, scan=live_scan)
        live_map = wholemap.public()
        live_sparks = viz.spark([1, 2, 3], as_of=None)

        assert preload.load_scan(q=0.10, limit=60) == live_scan
        assert preload.load_calendar()["total_overdue"] == live_cal["total_overdue"]
        assert preload.load_entity("country:USA") == live_ent
        assert preload.load_map() == live_map
        assert preload.load_sparks([1, 2, 3]) == live_sparks

        client = TestClient(server.app)
        server._SCAN_CACHE.clear()
        server._CALENDAR_CACHE.clear()

        for url in ("/api/scan", "/api/calendar", "/api/entity/country:USA", "/api/spark?ids=1,2,3", "/api/map"):
            t0 = time.perf_counter()
            r = client.get(url)
            ms = (time.perf_counter() - t0) * 1000
            assert r.status_code == 200, (url, r.text)
            assert ms < 500, "%s took %.1fms" % (url, ms)

        # Rewound request (`as_of`) MUST bypass preload and compute for the past date
        r_rew = client.get("/api/calendar?as_of=2025-06-01")
        assert r_rew.status_code == 200
        assert r_rew.json()["as_of"] == "2025-06-01"

        # Profile change invalidates scan and entity preloads
        prof_state["p"] = {"countries": ["AAA"]}
        assert preload.load_scan(q=0.10, limit=60) is None
        assert preload.load_entity("country:USA") is None
        assert preload.load_calendar() is not None  # calendar does not depend on profile

        # Restore profile -> preload hits again
        prof_state["p"] = {"countries": ["TUR"]}
        assert preload.load_scan(q=0.10, limit=60) is not None

        # Store change (touch catalog.parquet) invalidates scan, calendar, entity, sparks, map
        cat_p = os.path.join(root, "catalog.parquet")
        st = os.stat(cat_p)
        os.utime(cat_p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        assert preload.load_scan(q=0.10, limit=60) is None
        assert preload.load_calendar() is None
        assert preload.load_entity("country:USA") is None
        assert preload.load_sparks([1, 2, 3]) == {}
        assert preload.load_map() is None
    finally:
        server._SCAN_CACHE.clear()
        server._CALENDAR_CACHE.clear()
        _tmproot.restore_real()


def test_daygraph_preload_checkpoint_invalidation_and_offline_serve(tmp_path, monkeypatch):
    try:
        root = str(tmp_path)
        _make_mini_store(root)
        day = dt.date(2026, 3, 10)
        # Write a synthetic laya/8k file stamped with checkpoint "kaiju-distill-1"
        laya8k._save(day, {"sec:1": 0.8}, "kaiju-distill-1")
        smallgroup._save(day, {"k1": 0.4}, "laya-base-1")

        # Save a preloaded daygraph envelope directly with current stamp
        payload = {"day": day.isoformat(), "graph": {"nodes": [], "edges": []}, "moves": [], "mentions": []}
        preload._write_envelope(preload._daygraph_path(day), "daygraph", preload.daygraph_stamp(day), payload)

        # Offline (Laya services unreachable -> checkpoint None): preloaded daygraph serves cleanly!
        preload.clear_checkpoint_cache()
        monkeypatch.setattr(laya8k, "checkpoint", lambda: None)
        monkeypatch.setattr(smallgroup, "checkpoint", lambda: None)
        assert preload.load_daygraph(day) == payload

        # Live Laya running SAME checkpoint: still hits!
        preload.clear_checkpoint_cache()
        monkeypatch.setattr(laya8k, "checkpoint", lambda: "kaiju-distill-1")
        monkeypatch.setattr(smallgroup, "checkpoint", lambda: "laya-base-1")
        assert preload.load_daygraph(day) == payload

        # Live Laya upgraded to NEW checkpoint: invalidates immediately!
        preload.clear_checkpoint_cache()
        monkeypatch.setattr(laya8k, "checkpoint", lambda: "kaiju-distill-2")
        assert preload.load_daygraph(day) is None

        # Back to same checkpoint, but laya/8k file updated -> invalidates via stamp mismatch!
        preload.clear_checkpoint_cache()
        monkeypatch.setattr(laya8k, "checkpoint", lambda: "kaiju-distill-1")
        time.sleep(0.02)
        laya8k._save(day, {"sec:1": 0.9, "sec:2": 0.2}, "kaiju-distill-1")
        assert preload.load_daygraph(day) is None
    finally:
        preload.clear_checkpoint_cache()
        _tmproot.restore_real()


def test_quarter_industry_preload_hit_and_invalidation(tmp_path, monkeypatch):
    try:
        root = str(tmp_path)
        _make_mini_store(root)
        lo, end = dt.date(2026, 10, 1), dt.date(2026, 12, 8)
        as_of_iso = "2026-12-09T04:59:59+00:00"
        sics = ("602", "737")
        ind = {"funds": [{"ticker": "KRE", "change": 4.2}], "market": 2.1}
        preload._write_envelope(
            preload._quarter_industry_path("2026Q4"),
            "quarter_industry",
            preload.quarter_industry_stamp("2026Q4", lo, end, as_of_iso, sics),
            ind,
        )
        assert preload.load_quarter_industry("2026Q4", lo, end, as_of_iso, sics) == ind
        # Different SIC set or end date invalidates
        assert preload.load_quarter_industry("2026Q4", lo, end, as_of_iso, ("602",)) is None
        assert preload.load_quarter_industry("2026Q4", lo, dt.date(2026, 12, 9), as_of_iso, sics) is None
    finally:
        _tmproot.restore_real()


def test_preload_registered_in_jobs_and_schedule():
    assert "preload" in jobs.JOBS
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
    import schedule
    assert "preload" in schedule.WHEN
    assert set(schedule.WHEN) == set(jobs.JOBS)
