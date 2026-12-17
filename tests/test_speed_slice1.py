"""Parity and concurrency tests for Slice 1 (core store and read-path speed-ups).

Pure offline fixtures in a temporary directory; never touches ~/kaiju-data.
Verifies exact parity against the unoptimised paths for:
  - read.catalog() cache (filters, wildcards, retirement, invalidation)
  - read.panel_as_of() / slice_table() source partition pruning and Arrow ID join
  - read.recent_dates() / arrival_dates() / calendar.overdue() SQL rewrite
  - ontology edge_live materialisation, self-healing, and rewind preservation
  - canvas.connect() ref-counted shared connection under concurrent threads
Pure ASCII by project convention.
"""

import concurrent.futures
import datetime as dt
import os
import sys
import tempfile

import duckdb

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _tmproot  # noqa: E402
from kaiju import (calendar, canvas, ontology, propagate, read, retire,  # noqa: E402
                   scenario, store, transmission)


def _build_fixture_store(root):
    """Build a small multi-source store with revising, flat, promoted and retired series."""
    _tmproot.use(root)
    con = store.connect()
    try:
        # Source A: revising monthly series with multiple vintages/arrivals
        base = dt.date(2024, 1, 1)
        m_dates = [dt.date(2024 + (i // 12), (i % 12) + 1, 1) for i in range(18)]
        for k, code in enumerate(("A.ON_TIME", "A.LATE", "A.DEAD")):
            if code == "A.ON_TIME":
                obs1 = {d: 100.0 + i + k for i, d in enumerate(m_dates[:12])}
                store.ingest(con, "src_a", code, obs1, title="Alpha %s" % code, unit="idx", freq="M",
                             revising=True, vintage_date=dt.date(2025, 1, 15))
                for step in range(12, 18):
                    vdate = m_dates[step] + dt.timedelta(days=15)
                    store.ingest(con, "src_a", code, {m_dates[step]: 100.0 + step + k},
                                 title="Alpha %s" % code, unit="idx", freq="M",
                                 revising=True, vintage_date=vdate)
            elif code == "A.LATE":
                obs = {d: 50.0 + i for i, d in enumerate(m_dates[:10])}
                store.ingest(con, "src_a", code, obs, title="Alpha %s" % code, unit="idx", freq="M",
                             revising=True, vintage_date=dt.date(2024, 11, 10))
            else:
                old_dates = [dt.date(2018 + (i // 12), (i % 12) + 1, 1) for i in range(12)]
                store.ingest(con, "src_a", code, {d: 10.0 + i for i, d in enumerate(old_dates)},
                             title="Alpha %s" % code, unit="idx", freq="M",
                             revising=True, vintage_date=dt.date(2019, 2, 1))

        # Source B: flat monthly + flat daily series
        store.ingest(con, "src_b", "B.FLAT_M", {d: 1.0 + i for i, d in enumerate(m_dates[:14])},
                     title="Beta flat monthly", unit="idx", freq="M", revising=False)
        d_dates = [dt.date(2025, 5, 1) + dt.timedelta(days=i) for i in range(40)]
        store.ingest(con, "src_b", "B.FLAT_D", {d: 200.0 + i for i, d in enumerate(d_dates)},
                     title="Beta flat daily", unit="usd", freq="D", revising=False)

        # Source C: another source to exercise partition pruning
        store.ingest(con, "src_c", "C.ONLY", {d: 5.0 + i for i, d in enumerate(m_dates[:12])},
                     title="Gamma_special_name", unit="pct", freq="M", revising=True,
                     vintage_date=dt.date(2025, 1, 5))

        store.flush()
        store.export_catalog(con)
    finally:
        con.close()


def test_catalog_cache_parity_and_invalidation():
    with tempfile.TemporaryDirectory(prefix="kaiju-s1-cat-") as root:
        try:
            _build_fixture_store(root)
            all_rows = read.catalog(limit=100, include_retired=True)
            assert len(all_rows) == 6
            # Mutating returned dict must not pollute cache
            all_rows[0]["title"] = "MUTATED"
            assert read.catalog(limit=100, include_retired=True)[0]["title"] != "MUTATED"

            # Source filter, substring filter, wildcard filter
            assert [r["source_code"] for r in read.catalog(source="src_b")] == ["B.FLAT_D", "B.FLAT_M"]
            assert [r["source_code"] for r in read.catalog(q="beta flat")] == ["B.FLAT_D", "B.FLAT_M"]
            assert [r["source_code"] for r in read.catalog(q="Gamma_special%")] == ["C.ONLY"]

            # Retire one series and verify retirement exclusion + as_of rewind
            sid_c = [r["series_id"] for r in all_rows if r["source_code"] == "C.ONLY"][0]
            retire.retire([sid_c], reason=retire.REASON_MANUAL, note="test")
            vis = [r["source_code"] for r in read.catalog(limit=100)]
            assert "C.ONLY" not in vis and len(vis) == 5
            # Rewound before retirement keeps C.ONLY
            past = [r["source_code"] for r in read.catalog(limit=100, as_of=dt.date(2020, 1, 1))]
            assert "C.ONLY" in past
        finally:
            _tmproot.restore_real()


def test_partition_pruning_and_calendar_sql_parity():
    with tempfile.TemporaryDirectory(prefix="kaiju-s1-cal-") as root:
        try:
            _build_fixture_store(root)
            cat = read.catalog(limit=100)
            ids = [c["series_id"] for c in cat]
            as_of = dt.date(2025, 7, 1)

            # Compare pruned vs unpruned panel_as_of
            subset = [c["series_id"] for c in cat if c["source"] == "src_a"]
            pruned = read.panel_as_of(subset, as_of, max_points=60)
            orig_sc = read._source_clause
            try:
                read._source_clause = lambda _ids: ""
                unpruned = read.panel_as_of(subset, as_of, max_points=60)
            finally:
                read._source_clause = orig_sc
            assert pruned == unpruned

            # Force Arrow temp-table path (lower threshold temporarily) and verify parity
            orig_max = read._ID_INLINE_MAX
            try:
                read._ID_INLINE_MAX = 2
                arrow_panel = read.panel_as_of(ids, as_of, max_points=60)
                arrow_vm = read.vintage_map(ids, as_of)
            finally:
                read._ID_INLINE_MAX = orig_max
            inline_panel = read.panel_as_of(ids, as_of, max_points=60)
            inline_vm = read.vintage_map(ids, as_of)
            assert arrow_panel == inline_panel
            assert arrow_vm == inline_vm

            # Parity: recent_dates matches panel_as_of keys
            rec = read.recent_dates(ids, as_of, max_points=60)
            expected_dates = {sid: sorted(obs) for sid, obs in inline_panel.items() if obs}
            assert rec == expected_dates

            # Parity: arrival_dates matches legacy vintage_map logic
            arr_new = read.arrival_dates(ids, as_of)
            arr_old = {}
            for sid, by_ref in inline_vm.items():
                firsts = sorted(set(by_ref.values()))
                if len(firsts) > 1:
                    arr_old[sid] = firsts[1:]
            assert arr_new == arr_old

            # Full calendar.overdue() parity on both live and rewound dates
            for check_day in (dt.date(2025, 7, 1), dt.date(2025, 3, 1)):
                got = calendar.overdue(as_of=check_day, catalogue=cat, limit=100)
                # Compute reference using legacy panel_as_of + vintage_map
                ref_panel = read.panel_as_of(ids, check_day, max_points=60)
                ref_vm = read.vintage_map(ids, check_day)
                ref_came = {sid: sorted(set(by_ref.values()))[1:]
                            for sid, by_ref in ref_vm.items() if len(set(by_ref.values())) > 1}
                by_id = {c["series_id"]: c for c in cat}
                ref_out, ref_dead = [], []
                for sid, obs in ref_panel.items():
                    if not obs:
                        continue
                    exp = calendar.expectation(list(obs), as_of=check_day, arrivals=ref_came.get(sid))
                    if not exp.get("known"):
                        continue
                    meta = by_id.get(sid, {})
                    if exp.get("apparently_discontinued"):
                        ref_dead.append({"series_id": sid, "source": meta.get("source"),
                                         "code": meta.get("source_code"), "title": meta.get("title"),
                                         "last_ref_date": exp["last_ref_date"], "days_late": exp["days_late"]})
                    elif exp["overdue"]:
                        ref_out.append({"series_id": sid, "source": meta.get("source"),
                                        "code": meta.get("source_code"), "title": meta.get("title"),
                                        "freq": meta.get("freq"), "last_ref_date": exp["last_ref_date"],
                                        "next_due": exp["next_due"], "days_late": exp["days_late"],
                                        "typical_gap_days": exp["typical_gap_days"], "basis": exp["basis"]})
                ref_out.sort(key=lambda r: -r["days_late"])
                ref_dead.sort(key=lambda r: -r["days_late"])
                assert got["checked"] == len(ref_panel)
                assert got["overdue"] == ref_out
                assert got["apparently_discontinued"] == ref_dead
        finally:
            _tmproot.restore_real()


def test_edge_live_parity_rewind_and_self_healing():
    with tempfile.TemporaryDirectory(prefix="kaiju-s1-ont-") as root:
        try:
            _tmproot.use(root)
            con = ontology.connect()
            try:
                assert ontology.live_table(con) == "edge_live"
                ontology.upsert_nodes(con, [
                    ("country", "DEU", "Germany"),
                    ("country", "FRA", "France"),
                    ("country", "ITA", "Italy"),
                    ("indicator", "DEU.prices", "DEU prices"),
                    ("indicator", "FRA.prices", "FRA prices"),
                ])
                ontology.link_many(con, [
                    (1, "country:DEU", "located_in"),
                    (1, "indicator:DEU.prices", "measures"),
                ])
                # Batch insert derived + fitted edges, then supersede one via assert_edges
                ontology.assert_edges(con, [
                    ("country:DEU", "country:FRA", "supplies_to", "derived", 0.08, "2020", None),
                    ("country:DEU", "country:ITA", "supplies_to", "derived", 0.05, "2020", None),
                    ("indicator:DEU.prices", "indicator:FRA.prices", "transmits_to", "fitted", 0.4, "v1",
                     '{"shape":{"onset":1,"peak":2,"decay":4,"peak_beta":0.4,"sentence":"v1"}}'),
                ])
                ontology.assert_edges(con, [
                    ("indicator:DEU.prices", "indicator:FRA.prices", "transmits_to", "fitted", 0.6, "v2",
                     '{"shape":{"onset":2,"peak":3,"decay":5,"peak_beta":0.6,"sentence":"v2"}}'),
                ])
                # Single assert, suggest, promote, retract
                ontology.suggest_edge(con, "country:FRA", "country:ITA", "supplies_to", "agent-x", note="guess")
                ontology.promote_suggested(con, "country:FRA", "country:ITA", "supplies_to")
                ontology.assert_owner_edge(con, "country:ITA", "country:DEU", "supplies_to",
                                           note="temp", strength=0.1)
                ontology.retract(con, "country:ITA", "country:DEU", "supplies_to")

                # Verify edge_layer kept full history (superseded rows preserved)
                tot_layer = con.execute("SELECT count(*) FROM edge_layer").fetchone()[0]
                live_layer = con.execute(
                    "SELECT source_id, target_id, edge_type, layer, value, basis, detail "
                    "FROM edge_layer WHERE superseded_at IS NULL "
                    "ORDER BY 1,2,3,4").fetchall()
                live_mat = con.execute(
                    "SELECT source_id, target_id, edge_type, layer, value, basis, detail "
                    "FROM edge_live ORDER BY 1,2,3,4").fetchall()
                assert tot_layer > len(live_layer), "history must be preserved in edge_layer"
                assert live_mat == live_layer

                # Parity between edge_live and edge_layer across readers
                t_live = transmission.for_series(con, 1)
                s_live = scenario.run(con, ["country:DEU"])
                p_live = propagate.paths_from(con, ["country:DEU"])
                n_live = ontology.neighbourhood(con, "country:DEU")
                con._live_edges = "edge_layer"
                assert transmission.for_series(con, 1) == t_live
                assert scenario.run(con, ["country:DEU"]) == s_live
                assert propagate.paths_from(con, ["country:DEU"]) == p_live
                assert ontology.neighbourhood(con, "country:DEU") == n_live
                con._live_edges = "edge_live"

                # Rewind on edge_layer still sees a superseded row when created_at < as_of <= superseded_at
                con.execute(
                    "UPDATE edge_layer SET created_at = TIMESTAMP '2022-01-01 00:00:00', "
                    "superseded_at = TIMESTAMP '2023-06-01 00:00:00' "
                    "WHERE source_id='country:ITA' AND target_id='country:DEU' AND layer='asserted'")
                rw = propagate.paths_from(con, ["country:ITA"], as_of="2023-01-01")
                assert any(r["target"] == "country:DEU" for r in rw), rw
            finally:
                con.close()

            # Pool must be completely closed after con.close()
            assert not canvas._POOL, canvas._POOL

            # Simulate an external script mutating edge_layer directly (bypassing ontology.py)
            raw = duckdb.connect(canvas.META_DB)
            try:
                raw.execute(
                    "INSERT INTO edge_layer (source_id, target_id, edge_type, layer, value, basis, "
                    "created_at, superseded_at, detail) "
                    "VALUES ('country:FRA','country:DEU','supplies_to','derived',0.12,'ext',now(),NULL,NULL)")
            finally:
                raw.close()

            # Next ontology.connect() must detect the drift and self-heal edge_live
            con2 = ontology.connect()
            try:
                got = con2.execute(
                    "SELECT value FROM edge_live WHERE source_id='country:FRA' AND target_id='country:DEU'"
                ).fetchone()
                assert got and abs(got[0] - 0.12) < 1e-9, got
            finally:
                con2.close()
            assert not canvas._POOL
        finally:
            _tmproot.restore_real()


def test_meta_connection_concurrent_threads_no_conflict():
    with tempfile.TemporaryDirectory(prefix="kaiju-s1-conc-") as root:
        try:
            _build_fixture_store(root)
            cat = read.catalog(limit=10)
            sids = [c["series_id"] for c in cat[:2]]
            cid = canvas.create("Parallel thesis", sids, as_of=dt.date(2025, 6, 1), prose="test")
            ocon = ontology.connect()
            try:
                ontology.upsert_nodes(ocon, [("country", "USA", "United States")])
                ontology.link_many(ocon, [(sids[0], "country:USA", "located_in")])
            finally:
                ocon.close()

            def worker(i):
                if i % 3 == 0:
                    return canvas.get(cid)
                if i % 3 == 1:
                    return canvas.falsify(cid)
                c = ontology.connect()
                try:
                    return ontology.neighbourhood(c, "country:USA")
                finally:
                    c.close()

            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
                results = list(ex.map(worker, range(30)))
            assert all(results)
            # Every connection released -> external duckdb.connect succeeds cleanly
            assert not canvas._POOL
            raw = duckdb.connect(canvas.META_DB, read_only=True)
            assert raw.execute("SELECT count(*) FROM canvas").fetchone()[0] == 1
            raw.close()
        finally:
            _tmproot.restore_real()


def test_edge_live_detects_in_place_id_rename_without_rebuild():
    """Even if an external writer mutates source_id/target_id in place (leaving
    row counts and timestamps unchanged), `_edge_layer_sig`'s live key hash
    detects the drift and rebuilds `edge_live` on the next open."""
    with tempfile.TemporaryDirectory(prefix="kaiju-s1-rename-") as root:
        try:
            _build_fixture_store(root)
            con = ontology.connect()
            try:
                ontology.upsert_nodes(con, [
                    ("country", "AAA", "Alpha"),
                    ("country", "BBB", "Beta"),
                    ("country", "AAA2", "Alpha Renamed"),
                ])
                ontology.assert_edge(con, "country:AAA", "country:BBB",
                                     "supplies_to", "derived", 0.25, basis="test")
            finally:
                con.close()

            # Mutate source_id directly in edge_layer via raw DuckDB (simulating an old external tool)
            raw = duckdb.connect(canvas.META_DB)
            try:
                raw.execute("UPDATE edge_layer SET source_id = 'country:AAA2' "
                            "WHERE source_id = 'country:AAA'")
            finally:
                raw.close()

            # Re-open through ontology.connect(): live_hash mismatch must trigger rebuild_edge_live
            con2 = ontology.connect()
            try:
                live = con2.execute(
                    "SELECT source_id, target_id, value FROM edge_live").fetchall()
                assert live == [("country:AAA2", "country:BBB", 0.25)], live
            finally:
                con2.close()
        finally:
            _tmproot.restore_real()


def test_no_unrebuilt_direct_edge_layer_writes():
    """Static guard: any function outside `kaiju/ontology.py` that directly mutates
    `edge_layer` (INSERT/UPDATE/DELETE) must also call `rebuild_edge_live`."""
    import ast
    import re

    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mut_re = re.compile(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+edge_layer\b", re.I)
    offenders = []
    for folder in ("kaiju", "tools"):
        base = os.path.join(repo, folder)
        for dp, _dirs, files in os.walk(base):
            for fn in sorted(files):
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dp, fn)
                rel = os.path.relpath(path, repo).replace("\\", "/")
                if rel == "kaiju/ontology.py":
                    continue
                src = open(path, encoding="utf-8").read()
                if not mut_re.search(src):
                    continue
                tree = ast.parse(src, filename=rel)
                lines = src.splitlines()
                # Check every function/async-function that contains a mutation on edge_layer
                checked_lines = set()
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        seg = "\n".join(lines[node.lineno - 1:node.end_lineno])
                        if mut_re.search(seg):
                            checked_lines.update(range(node.lineno, node.end_lineno + 1))
                            if "rebuild_edge_live(" not in seg:
                                offenders.append("%s:%d (%s)" % (rel, node.lineno, node.name))
                # Also flag top-level mutations outside any function without rebuild_edge_live
                for idx, ln in enumerate(lines, 1):
                    if idx not in checked_lines and mut_re.search(ln):
                        if "rebuild_edge_live(" not in src:
                            offenders.append("%s:%d (<module>)" % (rel, idx))
    assert not offenders, "Direct edge_layer writes without rebuild_edge_live: %s" % offenders
