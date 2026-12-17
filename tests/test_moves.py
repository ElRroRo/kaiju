"""Market moves on a date: past only, weekends, rates in points, FDR. Pure ASCII."""
import datetime as dt
import random

from kaiju import moves


class Fake:
    def __init__(self, data, units=None):
        self.data, self.units, self.asked, self.cat_as_of = data, units or {}, [], []

    def catalog(self, source=None, limit=0, as_of=None):
        self.cat_as_of.append(as_of)
        return [{"series_id": i, "title": "s%d" % i, "source": "yahoo", "freq": "D", "unit": self.units.get(i, "price")}
                for i in self.data] if source == "yahoo" else []

    def panel_as_of(self, ids, as_of, max_points=0):
        self.asked.append(as_of)
        return {i: {d: v for d, v in self.data[i].items() if d <= as_of} for i in ids}


def _days(n, end):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= dt.timedelta(days=1)
    return out[::-1]


def _world(shock):
    end = dt.date(2019, 5, 10)                               # a Friday
    r = random.Random(1)
    data = {}
    for i in range(20):
        v, s = 100.0, {}
        for d in _days(300, end):
            v *= 1 + r.gauss(0, 0.01)
            s[d] = v
        data[i] = s
    if shock:
        data[3][end] = data[3][_days(2, end)[0]] * 0.85
    return data, end


def test_a_crash_is_first_and_significant_and_a_quiet_day_says_so():
    data, end = _world(True)
    m = moves.moves(end, read=Fake(data))
    assert m["moves"][0]["series_id"] == 3 and m["moves"][0]["significant"] and m["moves"][0]["largest_in"]
    assert abs(m["moves"][0]["change"] + 15) < 1e-9 and m["moves"][0]["change_unit"] == "percent"      # plain percent, not log
    quiet, end = _world(False)
    q = moves.moves(end, read=Fake(quiet))
    assert not any(r["significant"] for r in q["moves"]) and "no series" in q["note"]


def test_a_weekend_shows_friday_and_a_rewind_sees_nothing_later():
    data, end = _world(True)
    f = Fake(data)
    assert moves.moves(end + dt.timedelta(days=2), read=f)["day"] == "2019-05-10"
    early = moves.moves(end, as_of=end - dt.timedelta(days=1), read=f)
    assert early["day"] == "2019-05-09" and f.asked[-1] == dt.date(2019, 5, 9)
    assert not any(r["series_id"] == 3 and r["significant"] for r in early["moves"])


def test_rates_move_in_points_and_stale_series_are_left_out():
    data, end = _world(False)
    data[5] = {d: 2.0 + 0.001 * k for k, d in enumerate(_days(300, end))}
    data[5][end] = 1.0
    for d in list(data[7]):
        if (end - d).days <= 4:
            del data[7][d]
    m = moves.moves(end, read=Fake(data, {5: "percent"}))
    assert m["moves"][0]["series_id"] == 5 and m["moves"][0]["change_unit"] == "points"
    assert m["looked_at"] == 19


def test_crypto_weekend_holiday_and_lagged_sources_carry_their_own_date():
    data, fri = _world(False)                                # 2019-05-10 (Friday)
    sun = fri + dt.timedelta(days=2)                         # 2019-05-12 (Sunday)
    # 24/7 crypto series trades every calendar day through Sunday
    r = random.Random(2)
    v, crypto = 5000.0, {}
    for k in range(320, -1, -1):
        v *= 1 + r.gauss(0, 0.02)
        crypto[sun - dt.timedelta(days=k)] = v
    data[99] = crypto
    m_sun = moves.moves(sun, read=Fake(data))
    assert m_sun["day"] == fri.isoformat()
    assert m_sun["looked_at"] == 21
    assert all(row["date"] == fri.isoformat() for row in m_sun["moves"])

    # Monday: 14 Yahoo series have Monday close, 6 lagged (e.g. Treasury/CBOE) stay at Friday (3 cal days prior)
    mon = fri + dt.timedelta(days=3)                         # 2019-05-13 (Monday)
    for i in range(14):
        data[i][mon] = data[i][fri] * (1.08 if i == 1 else 1.001)
    data[99][mon] = data[99][sun] * 1.01
    m_mon = moves.moves(mon, top=30, read=Fake(data))
    assert m_mon["day"] == mon.isoformat()
    assert m_mon["looked_at"] == 21
    by_id = {row["series_id"]: row for row in m_mon["moves"]}
    assert by_id[1]["date"] == mon.isoformat()
    assert by_id[15]["date"] == fri.isoformat()

    # US holiday (Memorial Day 2019-05-27): even if 4 foreign series have data, day stays prior US trading day
    hol = dt.date(2019, 5, 27)                               # Memorial Day (not a NYSE trading day)
    prev_fri = dt.date(2019, 5, 24)
    hol_data = {}
    for i in range(20):
        v, s = 100.0, {}
        for d in _days(300, prev_fri):
            v *= 1 + r.gauss(0, 0.01)
            s[d] = v
        if i < 4:
            s[hol] = v * 1.01
        hol_data[i] = s
    m_hol = moves.moves(hol, read=Fake(hol_data))
    assert m_hol["day"] == prev_fri.isoformat()
    assert m_hol["looked_at"] == 20


def test_short_history_reports_insufficient_history_instead_of_no_series_moved():
    end = dt.date(2019, 5, 10)
    short = {0: {d: 100.0 + k for k, d in enumerate(_days(20, end))}}
    m = moves.moves(end, read=Fake(short))
    assert m["day"] == end.isoformat()
    assert m["looked_at"] == 0
    assert "no series moved" not in m["note"]
    assert "history" in m["note"]


def test_catalog_receives_as_of_cut():
    data, end = _world(False)
    f = Fake(data)
    cut = end - dt.timedelta(days=1)
    moves.moves(end, as_of=cut, read=f)
    assert f.cat_as_of and all(x == cut for x in f.cat_as_of)


def test_unfinished_crypto_fx_and_futures_bars_are_never_served_at_intraday_cut():
    mon = dt.date(2023, 3, 13)                               # Monday (EDT = UTC-4)
    fri = dt.date(2023, 3, 10)
    sun = dt.date(2023, 3, 12)
    r = random.Random(7)
    data, titles, codes = {}, {}, {}
    # 15 US equity series
    for i in range(15):
        v, s = 100.0, {}
        for d in _days(260, mon):
            v *= 1 + r.gauss(0, 0.01)
            s[d] = v
        data[i], titles[i], codes[i] = s, "Equity %d, close (Yahoo, EQ%d)" % (i, i), "YF_EQ%d" % i
    # 24/7 crypto series (BTC-USD) with Monday bar (not finished until 2023-03-14 00:00 UTC)
    v, crypto = 20000.0, {}
    for k in range(300, -1, -1):
        v *= 1 + r.gauss(0, 0.02)
        crypto[mon - dt.timedelta(days=k)] = v
    crypto[mon] = 99999.0                                    # sentinel unfinished bar
    data[90], titles[90], codes[90] = crypto, "Bitcoin (USD), close (Yahoo, BTC-USD)", "YF_BTC_USD"
    # FX series (EURUSD=X) with Monday bar (London midnight close)
    fx = dict(data[0])
    fx[mon] = 9.9999
    data[91], titles[91], codes[91] = fx, "EUR/USD, close (Yahoo, EURUSD=X)", "YF_EURUSD_FX"
    # Futures series (CL=F) with Monday bar (17:00 ET close)
    fut = dict(data[1])
    fut[mon] = 777.0
    data[92], titles[92], codes[92] = fut, "WTI crude oil futures, close (Yahoo, CL=F)", "YF_CL_FUT"

    class RichFake(Fake):
        def catalog(self, source=None, limit=0, as_of=None):
            if source != "yahoo":
                return []
            return [{"series_id": i, "source_code": codes[i], "title": titles[i], "source": "yahoo", "freq": "D", "unit": "price"}
                    for i in self.data]

    u = dt.timezone.utc
    # 16:30 EDT (20:30 UTC): US equities closed; futures (17:00 ET), FX (00:00 London), crypto (00:00 UTC) NOT finished
    m1 = moves.moves(mon, as_of=dt.datetime(2023, 3, 13, 20, 30, tzinfo=u), top=50, read=RichFake(data))
    by1 = {row["series_id"]: row for row in m1["moves"]}
    assert by1[0]["date"] == mon.isoformat()
    assert by1[90]["date"] == sun.isoformat() and by1[90]["value"] != 99999.0
    assert by1[91]["date"] == fri.isoformat() and by1[91]["value"] != 9.9999
    assert by1[92]["date"] == fri.isoformat() and by1[92]["value"] != 777.0

    # 17:00 EDT (21:00 UTC): futures finished, crypto and FX still NOT finished
    m2 = moves.moves(mon, as_of=dt.datetime(2023, 3, 13, 21, 0, tzinfo=u), top=50, read=RichFake(data))
    by2 = {row["series_id"]: row for row in m2["moves"]}
    assert by2[92]["date"] == mon.isoformat() and by2[92]["value"] == 777.0
    assert by2[90]["date"] == sun.isoformat() and by2[90]["value"] != 99999.0
    assert by2[91]["date"] == fri.isoformat() and by2[91]["value"] != 9.9999

    # 20:00 EDT (2023-03-14 00:00 UTC): all bars finished
    m3 = moves.moves(mon, as_of=dt.datetime(2023, 3, 14, 0, 0, tzinfo=u), top=50, read=RichFake(data))
    by3 = {row["series_id"]: row for row in m3["moves"]}
    assert by3[90]["date"] == mon.isoformat() and by3[90]["value"] == 99999.0
    assert by3[91]["date"] == mon.isoformat() and by3[91]["value"] == 9.9999


def test_a_changed_price_file_changes_the_stamp(tmp_path):
    import os
    d = tmp_path / "obs_rev" / "source=yahoo"
    d.mkdir(parents=True)
    assert moves.market_stamp(str(tmp_path)) == [0, 0]
    (d / "a.parquet").write_bytes(b"1")
    one = moves.market_stamp(str(tmp_path))
    os.utime(d / "a.parquet", ns=(one[1] + 10_000_000, one[1] + 10_000_000))    # NTFS keeps 100 ns, not 1
    two = moves.market_stamp(str(tmp_path))
    (d / "b.parquet").write_bytes(b"2")
    assert one != two and moves.market_stamp(str(tmp_path))[0] == 2
    (tmp_path / "obs_rev" / "source=agrifood").mkdir()
    (tmp_path / "obs_rev" / "source=agrifood" / "c.parquet").write_bytes(b"3")
    assert moves.market_stamp(str(tmp_path))[0] == 2          # only the sources the moves read


def test_the_answer_and_the_quarter_stamp_notice_a_price(tmp_path, monkeypatch):
    from kaiju import answer, quarter, textstore
    (tmp_path / "text").mkdir()
    monkeypatch.setattr(textstore, "root", lambda: str(tmp_path / "text"))
    d = tmp_path / "obs_rev" / "source=yahoo"
    d.mkdir(parents=True)
    a0, q0 = answer._stamp(), quarter._stamp("2026Q4")
    (d / "new.parquet").write_bytes(b"1")
    assert answer._stamp() != a0
    if q0["market"] is not None:
        assert quarter._stamp("2026Q4")["market"] != q0["market"]


class _SeriesRead:
    """A fake reader holding one series with two spikes, for series_moves."""

    @staticmethod
    def catalog(source=None, limit=0, as_of=None):
        return [{"series_id": 7, "title": "Test ETF (Yahoo)", "source": source, "source_code": "YF_T", "unit": "USD", "freq": "D"}] if source == "yahoo" else []

    @staticmethod
    def panel_as_of(ids, as_of, max_points=1200, include_future=False):
        start, v, out = dt.date(2020, 1, 1), 100.0, {}
        for i in range(400):
            d = start + dt.timedelta(days=i)
            step = 0.2 if i % 2 else -0.2
            if i in (200, 300):
                step = 9.0 if i == 200 else -20.0
            v = v + step
            if d <= as_of:
                out[d] = v
        return {7: out}


def test_the_largest_moves_of_one_series_in_order_and_never_after_the_cut():
    full = moves.series_moves(7, as_of=dt.date(2021, 2, 4), read=_SeriesRead)
    # the first spike was bigger against its own past; the second is judged against a year that already held it
    assert [r["date"] for r in full["moves"][:2]] == ["2020-07-19", "2020-10-27"]
    assert full["moves"][1]["z"] < 0 < full["moves"][0]["z"]
    cut = moves.series_moves(7, as_of=dt.date(2020, 9, 1), read=_SeriesRead)
    assert cut["moves"][0]["date"] == "2020-07-19" and all(r["date"] <= "2020-09-01" for r in cut["moves"])
    assert cut["looked_at"] < full["looked_at"]


def test_an_unknown_series_is_an_error():
    import pytest
    with pytest.raises(ValueError):
        moves.series_moves(99, read=_SeriesRead)


class _Titled(Fake):
    """Fake with Yahoo titles, so the industry funds (adapters/yahoo.INDUSTRY) are told apart by ticker."""
    def __init__(self, data, titles):
        super().__init__(data)
        self.titles = titles

    def catalog(self, source=None, limit=0, as_of=None):
        rows = super().catalog(source, limit, as_of)
        for r in rows:
            r["title"] = self.titles[r["series_id"]]
        return rows


def _walk(n, end, seed, shock=0.0):
    r, v, s = random.Random(seed), 100.0, {}
    days = _days(n, end)
    for d in days:
        v *= 1 + r.gauss(0, 0.01)
        s[d] = v
    s[days[-1]] = s[days[-2]] * (1 + shock)
    return s


def test_industry_funds_are_their_own_family_and_change_nothing_in_the_market_list():
    end = dt.date(2019, 5, 10)
    market = {i: _walk(300, end, i) for i in range(20)}
    titles = {i: "m%d, close (Yahoo, M%d)" % (i, i) for i in range(20)}
    alone = moves.moves(end, read=_Titled(dict(market), titles))
    data, t2 = dict(market), dict(titles)
    for k, tk in enumerate(("SMH", "IGV", "XBI")):
        data[100 + k] = _walk(1700, end, 100 + k, shock=-0.12 if tk == "SMH" else 0.0)
        t2[100 + k] = "%s, close (Yahoo, %s)" % (tk, tk)
    both = moves.moves(end, read=_Titled(data, t2))
    strip = lambda r: [(m["series_id"], round(m["z"], 9), round(m["q"], 9), m["significant"]) for m in r["moves"]]
    assert strip(both) == strip(alone) and both["looked_at"] == alone["looked_at"] == 20
    ind = both["industry"]
    assert ind["looked_at"] == 3 and ind["basis"] == moves.INDUSTRY_BASIS
    top = ind["moves"][0]
    assert top["series_id"] == 100 and top["significant"] and top["days"] == moves.INDUSTRY_LOOKBACK_P
    assert top["p"] == 1 / (moves.INDUSTRY_LOOKBACK_P + 1) and top["largest_in"] == moves.INDUSTRY_LOOKBACK_P


def test_one_scaled_ranks_standardised_moves_and_needs_a_year_and_more():
    end = dt.date(2019, 5, 10)
    s = _walk(1700, end, 7, shock=0.0)
    m = moves.one_scaled(list(s.items()), end, False)
    assert m and 0 < m["p"] <= 1 and m["days"] == moves.INDUSTRY_LOOKBACK_P
    assert moves.one_scaled(list(_walk(moves.LOOKBACK + 50, end, 7).items()), end, False) is None
