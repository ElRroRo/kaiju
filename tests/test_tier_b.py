"""Tier B batch: Coin Metrics, Manifold, Drewry WCI, Freightos FBX, EEX auctions, SHFE, Global Fishing Watch, and
the CBS academic speeches dataset.

Fixtures under tests/fixtures/{coinmetrics,manifold,drewry,fbx,eex,shfe,cbs_speeches} are REAL responses saved
2026-11-05, trimmed (cbs_speeches: 7 rows of the 686 MB CSV with text cut to 600 characters; shfe: three products of
the 2020-03-16 file; drewry and fbx: the article and the two data script blocks). The one exception is
tests/fixtures/gfw/events_stats_docs_example.json: it is the example response printed in Global Fishing Watch's own
documentation, not a live capture (no token exists here). Expected numbers were read off the raw files with grep,
python json and openpyxl before the parsers were run.

Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import adapters, net, registry, source_terms, textstore
from kaiju.adapters import coinmetrics, drewry, eex, fbx, gfw, manifold, shfe
from kaiju.textsources import cbs_speeches as cbs

FX = pathlib.Path(__file__).parent / "fixtures"
FAR = dt.date(2030, 1, 1)           # "today" far away: nothing is dropped as still forming


def jload(*p):
    return json.loads((FX.joinpath(*p)).read_text(encoding="utf-8"))


def text(*p):
    return FX.joinpath(*p).read_text(encoding="utf-8")


# ------------------------------------------------------------------- Coin Metrics
def test_coinmetrics_parses_two_assets_and_skips_status_keys():
    out, nxt = coinmetrics.parse(jload("coinmetrics", "asset_metrics_2020_03.json"), FAR)
    assert nxt is None
    assert out[("btc", "PriceUSD")][dt.date(2020, 3, 11)] == 7939.34133477499
    assert out[("btc", "TxCnt")][dt.date(2020, 3, 11)] == 290284.0
    assert out[("eth", "AdrActCnt")][dt.date(2020, 3, 11)] == 348052.0
    assert out[("eth", "PriceUSD")][dt.date(2020, 3, 11)] == 194.236009351257
    assert not any("status" in m for _, m in out)           # FlowInExUSD-status is a flag, not a metric
    assert len(out[("btc", "PriceUSD")]) == 3


def test_coinmetrics_null_values_are_absent_not_zero():
    out, _ = coinmetrics.parse(jload("coinmetrics", "asset_metrics_btc_2009.json"), FAR)
    assert ("btc", "PriceUSD") not in out                    # no market price in January 2009
    assert out[("btc", "AdrActCnt")][dt.date(2009, 1, 12)] == 101.0
    assert out[("btc", "TxCnt")][dt.date(2009, 1, 3)] == 0.0  # a true zero stays a zero


def test_coinmetrics_drops_today_and_later():
    out, _ = coinmetrics.parse(jload("coinmetrics", "asset_metrics_2020_03.json"), dt.date(2020, 3, 13))
    assert max(out[("btc", "PriceUSD")]) == dt.date(2020, 3, 12)


def test_coinmetrics_error_and_empty_raise():
    with pytest.raises(net.NetError):
        coinmetrics.parse({"error": {"type": "bad_parameter", "message": "Bad parameter 'assets'."}}, FAR)
    with pytest.raises(net.NetError):
        coinmetrics.parse({"nothing": 1}, FAR)
    with pytest.raises(net.NetError):                        # rows but not one readable value
        coinmetrics.parse({"data": [{"asset": "btc", "time": "2020-03-11T00:00:00.000000000Z", "PriceUSD": None}]}, FAR)


def test_coinmetrics_fetch_yields_series_codes(monkeypatch):
    page = jload("coinmetrics", "asset_metrics_2020_03.json")
    monkeypatch.setattr(net, "get_json", lambda url, **kw: (page, {}))
    monkeypatch.setattr(coinmetrics, "ASSETS", ("btc",))
    got = {s.code: s for s in coinmetrics.fetch(adapters.Context(None, backfill=True))}
    assert "CM_BTC_PRICEUSD" in got and "CM_BTC_VOLUME_REPORTED_SPOT_USD_1D" in got
    assert got["CM_BTC_PRICEUSD"].revising and got["CM_BTC_PRICEUSD"].revision_window_days == 14


# --------------------------------------------------------------------- Manifold
def test_manifold_daily_close_is_the_last_trade_of_the_utc_day():
    bets = manifold.parse_bets(jload("manifold", "bets_asc_25.json"))
    assert len(bets) == 25
    obs = manifold.daily_close(bets, FAR)
    assert obs[dt.date(2022, 4, 8)] == 0.37126253730624365        # 4 trades that day: the last one
    assert obs[dt.date(2022, 4, 28)] == 0.5127349281890825
    assert len(obs) == 11                                         # days with a trade, no carry-forward
    assert dt.date(2022, 4, 10) not in obs


def test_manifold_today_dropped_and_redemptions_skipped():
    rows = jload("manifold", "bets_asc_25.json")
    obs = manifold.daily_close(manifold.parse_bets(rows), dt.date(2022, 4, 28))
    assert max(obs) == dt.date(2022, 4, 25)
    rows[0]["isRedemption"] = True
    assert len(manifold.parse_bets(rows)) == 24


def test_manifold_market_parse_and_errors():
    q, created = manifold.parse_market(jload("manifold", "market.json"))
    assert q == "Will there be a recession in the US within the next 12 months?"
    assert created == dt.date(2022, 4, 8)
    with pytest.raises(net.NetError):
        manifold.parse_market({"message": "Contract not found"})          # the real 404 body
    with pytest.raises(net.NetError):
        manifold.parse_bets({"message": "Contract not found"})


def test_manifold_fetch_backfill_and_empty_market_raises(monkeypatch):
    mk, bets = jload("manifold", "market.json"), jload("manifold", "bets_asc_25.json")

    def fake(url, **kw):
        return (mk, {}) if "/market/" in url else (bets, {})
    monkeypatch.setattr(net, "get_json", fake)
    monkeypatch.setattr(manifold, "MARKETS", ("QcDI0yu0TeWZxJlIVuSs",))
    s = list(manifold.fetch(adapters.Context(None, backfill=True)))
    assert [x.code for x in s] == ["MANIFOLD_QCDI0YU0TEWZXJLIVUSS"] and len(s[0].obs) == 11
    monkeypatch.setattr(net, "get_json", lambda url, **kw: ((mk, {})[0], {}) if "/market/" in url else ([], {}))
    with pytest.raises(net.NetError):
        list(manifold.fetch(adapters.Context(None, backfill=True)))


# ----------------------------------------------------------------------- Drewry
def test_drewry_headline_and_lanes():
    day, vals = drewry.parse(text("drewry", "wci_article_trim.html"))
    assert day == dt.date(2026, 10, 29)                                # a Thursday
    assert vals["DREWRY_WCI_COMPOSITE"] == 4429.0
    assert vals["DREWRY_WCI_SHANGHAI_LOSANGELES"] == 7514.0
    assert vals["DREWRY_WCI_SHANGHAI_NEWYORK"] == 9631.0
    assert vals["DREWRY_WCI_SHANGHAI_ROTTERDAM"] == 3686.0
    assert vals["DREWRY_WCI_SHANGHAI_GENOA"] == 4151.0
    assert len(vals) == 5


def test_drewry_changed_page_raises():
    page = text("drewry", "wci_article_trim.html")
    with pytest.raises(net.NetError):
        drewry.parse("<html><body>Please register and login to access this content.</body></html>")
    with pytest.raises(net.NetError):                                   # date present, headline sentence gone
        drewry.parse(page.replace("World Container Index (WCI)", "the index"))
    with pytest.raises(net.NetError):                                   # headline present, date line gone
        drewry.parse(page.replace("Our detailed assessment for", "Our view for"))


def test_drewry_stale_page_raises(monkeypatch):
    page = text("drewry", "wci_article_trim.html").encode()
    monkeypatch.setattr(net, "get", lambda url, **kw: (page, {}))
    real_parse = drewry.parse
    monkeypatch.setattr(drewry, "parse", lambda p: (dt.date.today() - dt.timedelta(days=60), real_parse(p)[1]))
    with pytest.raises(net.NetError):
        list(drewry.fetch(adapters.Context(None)))
    monkeypatch.setattr(drewry, "parse", lambda p: (dt.date.today() - dt.timedelta(days=3), real_parse(p)[1]))
    assert len(list(drewry.fetch(adapters.Context(None)))) == 5


# -------------------------------------------------------------------------- FBX
def test_fbx_global_chart_and_ticker():
    page = text("fbx", "main_trim.html")
    glob = fbx.parse_chart(page, "FBX")
    assert len(glob) == 13 and max(glob) == dt.date(2026, 10, 30) and min(glob) == dt.date(2026, 8, 7)
    assert glob[dt.date(2026, 10, 30)] == 3513.4
    tick = fbx.parse_ticker(page)
    assert tick["FBX"] == 3513.0 and tick["FBX01"] == 8340.0 and tick["FBX26"] == 2406.0 and len(tick) == 13


def test_fbx_lane_page_and_wrong_ticker_raises():
    lane = text("fbx", "fbx01_trim.html")
    obs = fbx.parse_chart(lane, "FBX01")
    assert obs[dt.date(2026, 8, 7)] == 6826.4 and obs[dt.date(2026, 10, 30)] == 8340.2
    with pytest.raises(net.NetError):
        fbx.parse_chart(lane, "FBX02")                                  # a lane page read as the wrong lane
    with pytest.raises(net.NetError):
        fbx.parse_chart("<html>login wall</html>", "FBX")
    with pytest.raises(net.NetError):
        fbx.parse_ticker("<html>login wall</html>")


def test_fbx_fetch_cross_check(monkeypatch):
    main, lane = text("fbx", "main_trim.html"), text("fbx", "fbx01_trim.html")
    monkeypatch.setattr(fbx, "LANES", {"FBX01": fbx.LANES["FBX01"]})
    monkeypatch.setattr(fbx, "_get", lambda url: main if url == fbx.MAIN else lane)
    got = {s.code: s for s in fbx.fetch(adapters.Context(None))}
    assert set(got) == {"FBX_GLOBAL", "FBX01"} and got["FBX01"].obs[dt.date(2026, 10, 30)] == 8340.2
    bad = lane.replace('"value":8340.2}', '"value":9999.9}')
    monkeypatch.setattr(fbx, "_get", lambda url: main if url == fbx.MAIN else bad)
    with pytest.raises(net.NetError):                                   # the lane page disagrees with the ticker
        list(fbx.fetch(adapters.Context(None)))


# -------------------------------------------------------------------------- EEX
def test_eex_xlsx_2026():
    out = eex.parse((FX / "eex" / "auction_report_2026.xlsx").read_bytes(), "xlsx")
    assert out["EEX_EUA_EU_PRICE"][dt.date(2026, 11, 5)] == 90.01
    assert out["EEX_EUA_EU_VOLUME"][dt.date(2026, 11, 5)] == 2791500.0
    assert out["EEX_EUA_EU_COVER"][dt.date(2026, 11, 5)] == 1.55
    assert out["EEX_EUA_EU_BIDDERS"][dt.date(2026, 11, 5)] == 26.0
    assert out["EEX_EUA_EU_PRICE"][dt.date(2026, 11, 3)] == 90.16
    assert out["EEX_EUA_PL_PRICE"][dt.date(2026, 1, 7)] == 86.27
    assert len(out["EEX_EUA_EU_PRICE"]) > 100


def test_eex_xls_2019_has_no_status_column():
    out = eex.parse((FX / "eex" / "auction_report_2019.xls").read_bytes(), "xls")
    assert out["EEX_EUA_EU_PRICE"][dt.date(2019, 1, 7)] == 23.01
    assert out["EEX_EUA_EU_VOLUME"][dt.date(2019, 1, 7)] == 2495000.0
    assert out["EEX_EUA_EU_COVER"][dt.date(2019, 1, 7)] == 2.41
    assert min(out["EEX_EUA_EU_PRICE"]) == dt.date(2019, 1, 7) and max(out["EEX_EUA_EU_PRICE"]).year == 2019


def test_eex_changed_workbook_raises():
    with pytest.raises(Exception):
        eex.parse(b"<html>not a workbook</html>", "xlsx")
    assert eex.ext_for(2019) == "xls" and eex.ext_for(2020) == "xlsx"


# ------------------------------------------------------------------------- SHFE
def test_shfe_2002_first_file_dominant_contract_and_sums():
    out = shfe.parse_day((FX / "shfe" / "kx20020107.dat").read_bytes())
    assert set(out) == {"CU", "AL", "RU"}                        # the 2002 product set
    assert out["CU"] == (15280.0, 69702.0, 165170.0)             # dominant 0205, volume and OI over the 12 months
    assert out["AL"] == (13470.0, 8690.0, 49690.0)
    assert out["RU"] == (6605.0, 714.0, 2512.0)


def test_shfe_2020_skips_subtotals_total_and_reads_the_big_months():
    out = shfe.parse_day((FX / "shfe" / "kx20200316_trim.dat").read_bytes())
    assert set(out) == {"CU", "SC", "AU"}
    assert out["CU"] == (43110.0, 212673.0, 410560.0)
    assert out["SC"] == (256.2, 151216.0, 104486.0)
    assert out["AU"] == (346.44, 247187.0, 290559.0)


def test_shfe_changed_file_raises():
    with pytest.raises(net.NetError):
        shfe.parse_day(b"<html>404</html>")
    with pytest.raises(net.NetError):
        shfe.parse_day(json.dumps({"o_msg": "no data"}).encode())
    rows = jload("shfe", "kx20200316_trim.dat")
    for r in rows["o_curinstrument"]:
        r["PRODUCTID"] = "x"                                      # every row unrecognisable
    with pytest.raises(net.NetError):
        shfe.parse_day(json.dumps(rows).encode())


def test_shfe_fetch_treats_404_as_a_holiday_and_other_errors_as_errors(monkeypatch):
    good = (FX / "shfe" / "kx20200316_trim.dat").read_bytes()
    calls = []

    def fake(url, **kw):
        calls.append(url)
        if url.endswith("%s.dat" % (dt.date.today() - dt.timedelta(days=1)).strftime("kx%Y%m%d")):
            raise net.NetError("HTTP 404", status=404)
        return good, {}
    monkeypatch.setattr(net, "get", fake)
    s = {x.code: x for x in shfe.fetch(adapters.Context(None))}
    assert "SHFE_CU_SETTLE" in s and "SHFE_CU_OI" in s and "SHFE_SC_VOLUME" in s
    monkeypatch.setattr(net, "get", lambda url, **kw: (_ for _ in ()).throw(net.NetError("HTTP 500", status=500)))
    with pytest.raises(net.NetError):
        list(shfe.fetch(adapters.Context(None)))
    monkeypatch.setattr(net, "get", lambda url, **kw: (_ for _ in ()).throw(net.NetError("HTTP 404", status=404)))
    with pytest.raises(net.NetError):                              # every day a 404: never a quiet empty success
        list(shfe.fetch(adapters.Context(None)))


# -------------------------------------------------------------------------- GFW
def test_gfw_documentation_example_parses_and_drops_the_incomplete_month():
    obs = gfw.parse(jload("gfw", "events_stats_docs_example.json"), dt.date(2023, 1, 1))
    assert len(obs) == 5 and obs[dt.date(2018, 1, 1)] == 4486.0 and dt.date(2023, 1, 1) not in obs
    assert len(gfw.parse(jload("gfw", "events_stats_docs_example.json"), FAR)) == 6


def test_gfw_errors_raise_and_missing_key_skips():
    with pytest.raises(net.NetError):
        gfw.parse({"error": "invalid token"}, FAR)                  # the real 401 body
    with pytest.raises(net.NetError):
        gfw.parse({"numEvents": 0, "timeseries": []}, FAR)
    with pytest.raises(adapters.MissingKey):
        list(gfw.fetch(adapters.Context(None)))


def test_gfw_fetch_with_a_key(monkeypatch):
    monkeypatch.setattr(gfw, "_post", lambda token, ds, start, end: jload("gfw", "events_stats_docs_example.json"))
    got = list(gfw.fetch(adapters.Context(None, keys={"gfw": "T"})))
    assert [s.code for s in got] == [c for c, _, _ in gfw.EVENTS] and all(s.revising for s in got)


# ----------------------------------------------------------------- CBS speeches
@pytest.fixture
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    return tmp_path


def _rows():
    with open(FX / "cbs_speeches" / "cbs_trim.csv", newline="", encoding="utf-8") as f:
        return list(cbs.iter_rows(f))


def test_cbs_takes_non_bis_rows_and_skips_banks_held_elsewhere():
    rows = _rows()
    assert sorted(r["CentralBank"] for r in rows) == sorted(
        ["Federal Reserve Bank of Atlanta", "Monetary Authority of Singapore", "National Bank of Belgium",
         "Reserve Bank of India"])                          # 7 rows in the file: 1 BIS, 1 ECB and 1 BoE are skipped
    assert all(r["Source"] in ("CB websites", "Archives") for r in rows)


def test_cbs_published_at_is_end_of_the_next_day_utc():
    atl = [r for r in _rows() if r["CentralBank"].endswith("Atlanta")][0]
    assert atl["_date"] == dt.date(2008, 1, 7)
    assert cbs.published_at(atl["_date"]) == dt.datetime(2008, 1, 8, 23, 59, 59, tzinfo=dt.timezone.utc)
    # later than the end of the speech date in the furthest-ahead and furthest-behind zones
    assert cbs.published_at(dt.date(2008, 1, 7)) > dt.datetime(2008, 1, 7, 9, 59, 59, tzinfo=dt.timezone.utc)
    assert cbs.published_at(dt.date(2008, 1, 7)) > dt.datetime(2008, 1, 8, 11, 59, 59, tzinfo=dt.timezone.utc)


def test_cbs_rows_for_keeps_text_only_without_a_link(tmp_store):
    docs, mentions = cbs.rows_for(_rows())
    by_bank = {d["meta"]["central_bank"]: d for d in docs}
    arch = by_bank["National Bank of Belgium"]
    assert arch["url"] is None and arch["raw_kept"] is True and arch["meta"]["source_class"] == "Archives"
    atl = by_bank["Federal Reserve Bank of Atlanta"]
    assert atl["url"].startswith("https://www.atlantafed.org/") and atl["raw_kept"] is False and atl["chars"] > 0
    cached = list(tmp_store.rglob("*.txt.gz"))
    assert len(cached) == 1 and cached[0].parent.name == "cbs_speeches"      # only the linkless archive row
    assert len(docs) == len(mentions) == 4 and all(m["mention_id"].endswith("#doc") for m in mentions)
    assert len({d["doc_id"] for d in docs}) == 4


def test_cbs_history_window_known_ids_and_idempotence(tmp_store):
    path = str(FX / "cbs_speeches" / "cbs_trim.csv")
    r = cbs.history(dt.date(2008, 1, 1), dt.date(2008, 1, 31), fetch=lambda: path)
    assert r["in_range"] == 1 and r["new"] == 1 and r["file_rows_taken"] == 4
    ids = {x["doc_id"] for x in _docs_of(textstore)}
    again = cbs.history(dt.date(2008, 1, 1), dt.date(2008, 1, 31), known=ids, fetch=lambda: path)
    assert again["in_range"] == 1 and again["new"] == 0
    wide = cbs.history(dt.date(2000, 1, 1), dt.date(2030, 1, 1), known=ids, fetch=lambda: path)
    assert wide["new"] == 3


def _docs_of(ts):
    con = ts.view()
    return [{"doc_id": d} for (d,) in con.execute("SELECT doc_id FROM docs WHERE source='cbs_speeches'").fetchall()]


def test_cbs_changed_or_empty_file_raises(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("URL,Title\nx,y\n", encoding="utf-8")
    with open(bad, newline="", encoding="utf-8") as f, pytest.raises(ValueError):
        list(cbs.iter_rows(f))
    header_only = tmp_path / "h.csv"
    header_only.write_text(",".join(cbs.COLUMNS) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        cbs.history(dt.date(2000, 1, 1), dt.date(2030, 1, 1), fetch=lambda: str(header_only))
    short = tmp_path / "s.csv"
    short.write_text(",".join(cbs.COLUMNS) + "\na,b,c\n", encoding="utf-8")
    with open(short, newline="", encoding="utf-8") as f, pytest.raises(ValueError):
        list(cbs.iter_rows(f))
    badd = tmp_path / "d.csv"
    badd.write_text(",".join(cbs.COLUMNS) + "\n" + ",".join(["u", "", "t", "", "not-a-date", "a", "r", "", "Bank of Italy", "ITA", "x", "", "", "English", "CB websites"]) + "\n", encoding="utf-8")
    with open(badd, newline="", encoding="utf-8") as f, pytest.raises(ValueError):
        list(cbs.iter_rows(f))


# ------------------------------------------------------------------- registries
def test_every_built_source_is_registered_with_terms():
    adapters.load_all()
    for sid in ("coinmetrics", "manifold", "drewry_wci", "fbx", "eex", "shfe", "gfw"):
        assert sid in adapters.ADAPTERS and sid in registry.SOURCES and sid in source_terms.REGISTRY, sid
        assert source_terms.REGISTRY[sid]["tier"] == "B" and source_terms.REGISTRY[sid]["licence"]
    assert source_terms.REGISTRY["cbs_speeches"]["tier"] == "B" and source_terms.REGISTRY["cbs_speeches"]["kind"] == "text"


def test_deferred_sources_carry_their_reason_and_tier_c_terms():
    for sid in ("global_trade_alert", "coingecko"):
        e = source_terms.REGISTRY[sid]
        assert e["tier"] == "C" and e["terms_quote"] and sid in source_terms.DEFAULT_OFF
    assert "403" in source_terms.REGISTRY["opensky"]["licence"]


def test_manifold_quiet_night_is_unchanged_not_dead(monkeypatch):
    """6-8 December 2026: every market answered, none had traded in four days, and the runner read the empty
    result as a dead source. A quiet night is now marked unchanged, with the reason."""
    from kaiju import adapters
    market = jload("manifold", "market.json")
    monkeypatch.setattr(manifold.net, "get_json", lambda url, **kw: (dict(market, isResolved=True), {})
                        if "/market/" in url else ([], {}))
    ctx = adapters.Context(None, backfill=False)
    assert list(manifold.fetch(ctx)) == []
    assert "none traded" in ctx.unchanged_reason and "%d resolved" % len(manifold.MARKETS) in ctx.unchanged_reason
