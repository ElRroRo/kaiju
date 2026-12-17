"""Tests for bitemporal Yahoo daily price history backfill (task W2).

Fixtures in tests/fixtures/yahoo_history/ are real Yahoo v8 chart JSON
responses fetched 2026-11-24 and trimmed to the relevant windows (KRE, XLE,
XLF, NVDA, ^AXJO). Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import duckdb
import pytest

from kaiju import read, settings, store, yahoo_history as yh

FX_DIR = pathlib.Path(__file__).parent / "fixtures" / "yahoo_history"


def _fx(name):
    return json.loads((FX_DIR / name).read_text())


def _wire_store(tmp_path, monkeypatch):
    """Point store and read modules at an isolated tmp_path store."""
    root = str(tmp_path)
    monkeypatch.setattr(store, "ROOT", root)
    monkeypatch.setattr(store, "SYNC_DB", str(tmp_path / "kaiju_sync.duckdb"))
    monkeypatch.setattr(store, "CATALOG", str(tmp_path / "catalog.parquet"))
    monkeypatch.setattr(store, "SOURCES_PARQUET", str(tmp_path / "sources.parquet"))
    monkeypatch.setattr(read, "ROOT", root)
    monkeypatch.setattr(read, "CATALOG", str(tmp_path / "catalog.parquet"))
    store._pending.clear()
    store._primed.clear()
    store._horizon.clear()
    read._retired_cache = (None, frozenset())


def _enable_yahoo(tmp_path, monkeypatch, enabled=True):
    f = tmp_path / "kaiju.local.json"
    f.write_text(json.dumps({"sources": {"yahoo": enabled}}))
    monkeypatch.setattr(settings, "PATH", str(f))
    settings._cache["mtime"] = None


def test_parse_chart_uses_exchange_timezone_and_drops_today():
    """Sydney (^AXJO) bars land on Australia/Sydney trading days, not UTC."""
    closes, splits = yh.parse_chart(_fx("axjo_trim.json"), "^AXJO", today=dt.date(2026, 11, 24))
    assert splits == []
    # 2026-11-16..20 and 2026-11-23 are trading days in Sydney; 2026-11-24 is dropped.
    assert dt.date(2026, 11, 23) in closes
    assert dt.date(2026, 11, 20) in closes
    assert dt.date(2026, 11, 24) not in closes


def test_parse_chart_rejects_error_or_empty():
    from kaiju import net
    with pytest.raises(net.NetError):
        yh.parse_chart({"chart": {"result": None, "error": {"code": "Not Found"}}}, "BAD")
    with pytest.raises(net.NetError):
        yh.parse_chart({"chart": {"result": []}}, "BAD")


def test_split_vintages_reconstruct_unadjusted_close_and_restatement():
    """Pre-split dates get un-split as-quoted close at ref_date and split-adjusted close at split_date."""
    # NVDA: 10:1 split on 2024-06-10 (and 4:1 on 2021-07-20)
    nvda_c, nvda_s = yh.parse_chart(_fx("nvda_trim.json"), "NVDA", today=dt.date(2026, 11, 24))
    assert any(d == dt.date(2024, 6, 10) and r == pytest.approx(10.0) for d, r in nvda_s)
    triples = yh.build_vintages(nvda_c, nvda_s, today=dt.date(2026, 11, 24))
    by_rv = {(r, v): val for r, v, val in triples}
    # 2024-06-07 closed at $1208.88 before the 10-for-1 split on 2024-06-10.
    assert by_rv[(dt.date(2024, 6, 7), dt.date(2024, 6, 7))] == pytest.approx(1208.88, abs=0.01)
    assert by_rv[(dt.date(2024, 6, 7), dt.date(2024, 6, 10))] == pytest.approx(120.888, abs=0.001)
    # 2024-06-10 is post-split: single vintage on 2024-06-10, unadjusted for dividends.
    assert by_rv[(dt.date(2024, 6, 10), dt.date(2024, 6, 10))] == pytest.approx(121.79, abs=0.01)
    assert (dt.date(2024, 6, 10), dt.date(2024, 6, 11)) not in by_rv

    # XLE (in Kaiju universe): 2:1 split on 2025-12-05
    xle_c, xle_s = yh.parse_chart(_fx("xle_trim.json"), "XLE", today=dt.date(2026, 11, 24))
    xle_t = {(r, v): val for r, v, val in yh.build_vintages(xle_c, xle_s, today=dt.date(2026, 11, 24))}
    assert xle_t[(dt.date(2025, 12, 4), dt.date(2025, 12, 4))] == pytest.approx(92.22, abs=0.01)
    assert xle_t[(dt.date(2025, 12, 4), dt.date(2025, 12, 5))] == pytest.approx(46.11, abs=0.01)

    # XLF (in Kaiju universe): 1231:1000 spinoff split on 2016-09-19
    xlf_c, xlf_s = yh.parse_chart(_fx("xlf_trim.json"), "XLF", today=dt.date(2026, 11, 24))
    xlf_t = {(r, v): val for r, v, val in yh.build_vintages(xlf_c, xlf_s, today=dt.date(2026, 11, 24))}
    assert xlf_t[(dt.date(2016, 9, 16), dt.date(2016, 9, 16))] == pytest.approx(23.62, abs=0.01)
    assert xlf_t[(dt.date(2016, 9, 16), dt.date(2016, 9, 19))] == pytest.approx(19.1877, abs=0.001)


def test_replay_before_and_after_as_of_and_vintage_kind(tmp_path, monkeypatch):
    """At as_of=2023-03-14, rewind shows <= 2023-03-14 closes and none after, marked observed."""
    _wire_store(tmp_path, monkeypatch)
    _enable_yahoo(tmp_path, monkeypatch, True)
    payloads = {"KRE": _fx("kre_trim.json"), "XLE": _fx("xle_trim.json"), "XLF": _fx("xlf_trim.json")}
    res = yh.load(tickers=["KRE", "XLE", "XLF"], fetch=lambda t, s, e: payloads[t],
                  today=dt.date(2026, 11, 24), log=lambda *a: None)
    assert res["loaded"] == 3 and not res["errors"]

    cat = {c["source_code"]: c["series_id"] for c in read.catalog(source="yahoo")}
    kre_id, xle_id, xlf_id = cat["YF_KRE"], cat["YF_XLE"], cat["YF_XLF"]

    # Replay at 2023-03-14: sees 03-08..14 and NONE of 03-15..17.
    obs = read.observations([kre_id, xle_id, xlf_id], as_of=dt.date(2023, 3, 14),
                            start=dt.date(2023, 3, 8), end=dt.date(2023, 3, 17))
    kre_days = [d for d, _ in obs["series"][str(kre_id)]["obs"]]
    assert kre_days == ["2023-03-08", "2023-03-09", "2023-03-10", "2023-03-13", "2023-03-14"]

    # Split case on replay: XLE at 2023-03-14 is pre-2025-12-05 split (~2x post-split close).
    xle_2023 = dict(obs["series"][str(xle_id)]["obs"])
    obs_now = read.observations([xle_id], as_of=dt.date(2026, 11, 24),
                                start=dt.date(2023, 3, 8), end=dt.date(2023, 3, 17))
    xle_now = dict(obs_now["series"][str(xle_id)]["obs"])
    assert xle_2023["2023-03-13"] == pytest.approx(2.0 * xle_now["2023-03-13"], rel=1e-6)

    # XLF at 2016-09-16 (before 2016-09-19 spinoff) vs 2016-09-19 (after)
    xlf_pre = read.observations([xlf_id], as_of=dt.date(2016, 9, 16))
    xlf_post = read.observations([xlf_id], as_of=dt.date(2016, 9, 19))
    assert dict(xlf_pre["series"][str(xlf_id)]["obs"])["2016-09-16"] == pytest.approx(23.62, abs=0.01)
    assert dict(xlf_post["series"][str(xlf_id)]["obs"])["2016-09-16"] == pytest.approx(19.1877, abs=0.001)

    # Every back-loaded row is marked vintage_kind='observed' with ingested_at in 2026 (loaded later).
    con = duckdb.connect()
    kinds, min_ing = con.execute(
        "SELECT list(DISTINCT vintage_kind), min(CAST(ingested_at AS DATE)) "
        "FROM read_parquet(?, hive_partitioning=true)",
        [str(tmp_path / "obs_rev" / "**" / "*.parquet")]).fetchone()
    assert kinds == ["observed"]
    assert min_ing >= dt.date(2026, 1, 1)


def test_preserves_existing_days_and_closes_pre_first_seen_gap(tmp_path, monkeypatch):
    """Back-loading must not change the 35 days already held, and leaves no pre-first_seen gap."""
    _wire_store(tmp_path, monkeypatch)
    _enable_yahoo(tmp_path, monkeypatch, True)

    # Seed existing KRE data as if Yahoo started on 2026-11-04 with 1mo lookback + live capture.
    con = store.connect()
    sid = store.series_id(con, "yahoo", "YF_KRE", title="SPDR S&P Regional Banking, close (Yahoo, KRE)",
                          unit="price", freq="D", revising=True)
    con.execute("UPDATE series SET first_seen = DATE '2026-11-04' WHERE series_id = ?", [sid])
    # Put sentinel values on 2026-10-20 (pre-first_seen, vintage 2026-11-04) and 2026-11-10 (live).
    store.ingest(con, "yahoo", "YF_KRE", {dt.date(2026, 10, 20): 55.1234}, revising=True,
                 vintage_kind=store.OBSERVED, vintage_date=dt.date(2026, 11, 4))
    store.ingest(con, "yahoo", "YF_KRE", {dt.date(2026, 11, 10): 60.9876}, revising=True,
                 vintage_kind=store.OBSERVED, vintage_date=dt.date(2026, 11, 11))
    store.flush("yahoo")
    store.export_catalog(con)
    con.close()

    res = yh.load(tickers=["KRE"], fetch=lambda t, s, e: _fx("kre_trim.json"),
                  today=dt.date(2026, 11, 24), log=lambda *a: None)
    assert res["loaded"] == 1

    # At as_of=2026-11-24, both pre-existing sentinel values are 100% preserved.
    now_obs = dict(read.observations([sid], as_of=dt.date(2026, 11, 24))["series"][str(sid)]["obs"])
    assert now_obs["2026-10-20"] == pytest.approx(55.1234)
    assert now_obs["2026-11-10"] == pytest.approx(60.9876)
    # Historical 2023 dates were also loaded.
    assert "2023-03-13" in now_obs
    # Rewinding to 2026-10-20 sees the 2026-10-20 close (no 1-month hole) with the sentinel value.
    oct_obs = dict(read.observations([sid], as_of=dt.date(2026, 10, 20))["series"][str(sid)]["obs"])
    assert oct_obs["2026-10-20"] == pytest.approx(55.1234)
    assert "2026-11-10" not in oct_obs
    # No spurious revision was created on 2026-10-20.
    revs = read.revisions(dt.date(2026, 11, 24), series_ids=[sid])
    assert revs == []


def test_idempotent_rerun_and_dry_run(tmp_path, monkeypatch):
    """Dry-run writes nothing; a rerun (normal or --force) adds zero rows."""
    _wire_store(tmp_path, monkeypatch)
    _enable_yahoo(tmp_path, monkeypatch, True)
    calls = []

    def fake_fetch(t, s, e):
        calls.append(t)
        return _fx("kre_trim.json")

    # Dry run makes no network calls and creates no observation parquet files.
    dry = yh.load(tickers=["KRE"], dry_run=True, fetch=fake_fetch, today=dt.date(2026, 11, 24), log=lambda *a: None)
    assert dry["dry_run"] is True and dry["would_fetch"] == ["KRE"]
    assert calls == []
    assert not list((tmp_path / "obs_rev").glob("**/*.parquet")) if (tmp_path / "obs_rev").exists() else True

    # First real run loads rows.
    r1 = yh.load(tickers=["KRE"], fetch=fake_fetch, today=dt.date(2026, 11, 24), log=lambda *a: None)
    assert r1["loaded"] == 1 and r1["rows_added"] > 0 and len(calls) == 1

    # Second run resumes and skips already-done ticker without fetching.
    r2 = yh.load(tickers=["KRE"], fetch=fake_fetch, today=dt.date(2026, 11, 24), log=lambda *a: None)
    assert r2["skipped_done"] == 1 and r2["rows_added"] == 0 and len(calls) == 1

    # Forced rerun re-fetches but appends 0 rows to obs_rev.
    r3 = yh.load(tickers=["KRE"], force=True, fetch=fake_fetch, today=dt.date(2026, 11, 24), log=lambda *a: None)
    assert r3["rows_added"] == 0 and len(calls) == 2


def test_tier_c_gate_blocks_when_yahoo_disabled(tmp_path, monkeypatch):
    _wire_store(tmp_path, monkeypatch)
    _enable_yahoo(tmp_path, monkeypatch, False)
    res = yh.load(tickers=["KRE"], today=dt.date(2026, 11, 24), log=lambda *a: None)
    assert res["disabled"] is True and res["loaded"] == 0


def test_resume_after_partial_failure_and_world_as_of_matches(tmp_path, monkeypatch):
    """A failed ticker is retried on resume while completed tickers are skipped."""
    _wire_store(tmp_path, monkeypatch)
    _enable_yahoo(tmp_path, monkeypatch, True)
    payloads = {"KRE": _fx("kre_trim.json"), "XLF": _fx("xlf_trim.json")}
    fail_once = {"XLF": True}
    calls = []

    def flaky(t, s, e):
        calls.append(t)
        if fail_once.get(t):
            fail_once[t] = False
            raise RuntimeError("transient 503")
        return payloads[t]

    r1 = yh.load(tickers=["KRE", "XLF"], fetch=flaky, today=dt.date(2026, 11, 24), log=lambda *a: None)
    assert r1["loaded"] == 1 and len(r1["errors"]) == 1
    assert calls == ["KRE", "XLF"]

    r2 = yh.load(tickers=["KRE", "XLF"], fetch=flaky, today=dt.date(2026, 11, 24), log=lambda *a: None)
    assert r2["loaded"] == 1 and r2["skipped_done"] == 1 and not r2["errors"]
    assert calls == ["KRE", "XLF", "XLF"]

    # Check store.world_as_of and read.slice_table agree on 2023-03-14 cutoff.
    con = store.connect()
    try:
        w = store.world_as_of(con, dt.date(2023, 3, 14))
    finally:
        con.close()
    assert w and all(d <= dt.date(2023, 3, 14) for _sid, d, _v in w)
    cat = {c["source_code"]: c["series_id"] for c in read.catalog(source="yahoo")}
    tbl, meta = read.slice_table([cat["YF_KRE"]], as_of=dt.date(2023, 3, 14),
                                 start=dt.date(2023, 3, 8), end=dt.date(2023, 3, 17))
    assert tbl.num_rows == 5 and meta["as_of"] == "2023-03-14"

    # CLI --dry-run exits 0 and writes nothing new.
    assert yh.main(["--dry-run", "--tickers", "KRE,XLF"]) == 0

