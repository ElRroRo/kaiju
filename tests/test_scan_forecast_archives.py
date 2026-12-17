"""SPF and Livingston are vintage-only forecast archives: the anomaly scan must not
read their curves as time series (closeout audit C4, 2026-11-05).

Before this, Livingston T-bond and prime-rate "moves" reached the scan's tiles
with z up to 9.7. The scan now leaves every forecast-archive source out of every
yardstick and reports how many series it left out.

Pure ASCII by project convention.
"""

import datetime as dt

from kaiju import anomaly, read, registry


def _meta(sid, source):
    return {"series_id": sid, "source": source, "source_code": "S%d" % sid, "title": "t%d" % sid,
            "unit": "index", "freq": "M", "revising": True, "first_seen": None,
            "last_ref_date": None, "last_sync_at": None, "n_obs": 100}


def test_registry_marks_exactly_the_vintage_only_forecast_sources():
    assert registry.FORECAST_ARCHIVES == {"spf", "livingston"}
    assert registry.is_forecast_archive("spf") and registry.is_forecast_archive("livingston")
    assert not registry.is_forecast_archive("fred")
    assert {"spf", "livingston"} <= set(registry.SOURCES)


def test_scan_never_asks_for_forecast_archive_series(monkeypatch):
    cat = [_meta(1, "fred"), _meta(2, "spf"), _meta(3, "livingston"), _meta(4, "spf")]
    asked = []

    def fake_catalog(**kw):
        return cat

    def fake_panel(ids, as_of, **kw):
        asked.append(sorted(ids))
        return {}

    monkeypatch.setattr(read, "catalog", fake_catalog)
    monkeypatch.setattr(read, "panel_as_of", fake_panel)
    monkeypatch.setattr(read, "vintage_map", lambda ids, as_of: {})     # no store on a fresh install
    out = anomaly.scan(as_of=dt.date(2026, 10, 15), limit=5)
    assert asked == [[1]]
    assert out["forecast_archives_excluded"] == 3


def test_nothing_clearing_fdr_reports_no_survivors(monkeypatch):
    """When nothing clears FDR the scan shows the largest moves, but none of them is a survivor (five-episode test,
    2026-12-10: the count used to read 180 with fdr_significant false)."""
    cat = [_meta(i, "fred") for i in range(1, 6)]
    days = [dt.date(2010, 1, 1) + dt.timedelta(days=30 * k) for k in range(120)]
    import random
    rng = random.Random(7)
    panel = {i: {d: 100.0 + rng.gauss(0, 1) for d in days} for i in range(1, 6)}
    panel[1][days[-1]] = 400.0                      # one large move, so there are candidates
    monkeypatch.setattr(read, "catalog", lambda **kw: cat)
    monkeypatch.setattr(read, "panel_as_of", lambda ids, as_of, **kw: {i: panel[i] for i in ids})
    monkeypatch.setattr(read, "vintage_map", lambda ids, as_of: {})
    monkeypatch.setattr(anomaly, "weighted_bh", lambda cands, q: [])
    out = anomaly.scan(as_of=days[-1], limit=5)
    assert out["fdr_significant"] is False
    assert out["surviving"] == 0
    assert out["shown"] >= 1
