"""A quarter's snapshot: bounds, counts against the right years, links with reasons, a stored copy. Pure ASCII."""
import datetime as dt
import json
import os

import pytest

from kaiju import answer, quarter, skeleton, textstore


def test_quarters_and_shifts():
    assert quarter.bounds("2023Q1") == (dt.date(2023, 1, 1), dt.date(2023, 3, 31))
    assert quarter.bounds("2023Q4") == (dt.date(2023, 10, 1), dt.date(2023, 12, 31))
    assert quarter.shift("2023Q1", -1) == "2022Q4" and quarter.shift("2023Q4", 1) == "2024Q1" and quarter.shift("2023Q2", -4) == "2022Q2"
    for bad in ("2023", "2023Q5", "", None, "../x"):
        with pytest.raises(ValueError):
            quarter.bounds(bad)


def _rule(i, day, kind="Rule"):
    return {"doc_id": "fedreg:%s:%d" % (day, i), "source": "federal_register", "kind": kind, "title": "r", "published_at": day + "T15:00:00Z",
            "meta": {"agencies": ["Treasury Department"]}}


def test_counts_compare_with_the_same_quarter_of_covered_years(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    docs = []
    for y, n in ((2016, 40), (2017, 40), (2018, 40), (2019, 160)):
        docs += [_rule(i, "%d-02-%02d" % (y, 1 + i % 27) if i else "%d-01-02" % y) for i in range(n)]
    textstore.append("documents", docs)
    skeleton.build()
    as_of = skeleton.end_of_ny_day(dt.date(2019, 3, 31))
    sources, kinds = quarter.count_tables("2019Q1", as_of)
    assert sources[0]["documents"] == 160 and sources[0]["usual"] == 40.0 and len(sources[0]["earlier_years"]) == 3
    assert kinds["more"] and kinds["more"][0]["documents"] == 160 and kinds["more"][0]["usual"] == 40.0 and not kinds["fewer"]
    # within a quarter the earlier years are scaled to the share of it that has passed
    s2, _ = quarter.count_tables("2019Q1", as_of, fraction=0.9)
    assert s2[0]["usual"] == 36.0
    # a source without earlier years is not compared with zero
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path / "new"))
    textstore.append("documents", docs[-160:])
    skeleton.build()
    s3, k3 = quarter.count_tables("2019Q1", as_of)
    assert s3[0]["usual"] is None and not k3["more"] and k3["looked_at"] == 0


def _snap(q, cell, first, last, subject, rare=()):
    return {"quarter": q, "stories": [{"subject": subject, "members": [{"what": "burst", "cell": cell, "sic3": "283", "sic_label": "Drugs",
            "kind": "reg_fd", "first_day": first, "last_day": last, "peak_day": first, "p": 1e-9}]}], "rare": list(rare)}


def test_links_have_reasons():
    a = _snap("2023Q2", "sec_8k|283|7.01", "2023-04-05", "2023-04-07", ["silicon valley bank"],
              [{"cik": "1", "code": "1.03", "doc_id": "d2", "kind": "bankruptcy", "day": "2023-05-01", "company": "X"}])
    b = _snap("2023Q1", "sec_8k|283|7.01", "2023-03-10", "2023-03-23", ["silicon valley bank", "deposits"],
              [{"cik": "1", "code": "2.04", "doc_id": "d1", "kind": "debt_trigger", "day": "2023-03-20", "company": "X"}])
    ls = quarter.links(a, b, "before")
    assert {x["why"] for x in ls} == {"still running", "same words", "same company"}
    assert next(x for x in ls if x["why"] == "same words")["detail"] == "silicon valley bank"
    far = quarter.links(a, dict(b, quarter="2022Q2"), "year")
    assert {x["why"] for x in far} == {"same notice and industry", "same words"}           # a year apart is not "still running"
    other = _snap("2023Q1", "sec_8k|737|7.01", "2023-03-10", "2023-03-23", ["deposits"])
    assert quarter.links(a, other, "before") == []                                        # one shared word is not a link


def test_a_snapshot_is_stored_reused_and_rebuilt_when_its_quarter_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    textstore.append("documents", [_rule(i, "2019-02-%02d" % (1 + i % 27)) for i in range(30)])
    skeleton.build()
    calls = []
    real = quarter.build

    class Read:
        @staticmethod
        def catalog(**k):
            return []
    monkeypatch.setattr(quarter, "build", lambda q, fetch=True: calls.append(q) or real(q, fetch=False, read=Read))
    s = quarter.get("2019Q1", fetch=False)
    assert s["closed"] and s["to"] == "2019-03-31" and json.loads(json.dumps(s)) == s
    assert quarter.get("2019Q1", fetch=False) == s and calls == ["2019Q1"]
    assert quarter.get("2019Q1") == s and calls == ["2019Q1"] * 2      # built without its text, asked for with it
    textstore.append("documents", [_rule(99, "2019-03-01")])
    skeleton.build(quarters=["2019Q1"])
    assert quarter.get("2019Q1", fetch=False) != s and calls == ["2019Q1"] * 3
    os.makedirs(os.path.join(str(tmp_path), "filing_text", "8k"), exist_ok=True)
    with open(os.path.join(str(tmp_path), "filing_text", "8k", "2019Q1.parquet"), "wb") as f:
        f.write(b"x")                       # the quarter's text arrives
    quarter.get("2019Q1", fetch=False)
    assert calls == ["2019Q1"] * 4
    with pytest.raises(answer.NotCovered):
        real("1990Q1")
    out = quarter.linked("2019Q1")
    assert out["not_linked"] == ["2018Q4", "2018Q1"] and out["links"] == []


def test_period_moves_decides_unit_once_over_whole_span():
    # Like WTI crude in 2020-2021: one negative day in prior year, positive start and end of quarter.
    lo, hi = dt.date(2021, 1, 1), dt.date(2021, 3, 31)
    d, prev_days = dt.date(2020, 4, 1), []
    while d < lo:
        if d.weekday() < 5:
            prev_days.append(d)
        d += dt.timedelta(days=1)
    d, cur_days = lo, []
    while d <= hi:
        if d.weekday() < 5:
            cur_days.append(d)
        d += dt.timedelta(days=1)
    # Series 1: hits -37.63 in prev, starts Q1 at 48.0, ends Q1 at 58.0 (+10 points)
    s1 = {day: 48.0 + (i % 3) * 0.5 for i, day in enumerate(prev_days)}
    s1[prev_days[10]] = -37.63
    s1[prev_days[-1]] = 48.0
    for day in cur_days:
        s1[day] = 58.0
    # Series 2: always positive, starts Q1 at 100.0, ends Q1 at 120.0 (+20% plain, ~18.23% log)
    s2 = {day: 100.0 + (i % 3) * 0.5 for i, day in enumerate(prev_days)}
    s2[prev_days[-1]] = 100.0
    for day in cur_days:
        s2[day] = 120.0

    class Read:
        @staticmethod
        def catalog(source=None, limit=0, as_of=None):
            if source != "yahoo":
                return []
            return [
                {"series_id": 1, "title": "oil", "source": "yahoo", "freq": "D", "unit": "USD"},
                {"series_id": 2, "title": "eq", "source": "yahoo", "freq": "D", "unit": "USD"},
            ]

        @staticmethod
        def panel_as_of(ids, as_of, max_points=0):
            return {1: s1, 2: s2}

    mv = {r["series_id"]: r for r in quarter.period_moves(lo, hi, read=Read)}
    assert mv[1]["change_unit"] == "points"
    assert abs(mv[1]["change"] - 10.0) < 1e-9
    # Verify z uses point change (10.0) / (point sd * sqrt(len(cur))), not log-percent (18.92) / point sd
    import math
    p1 = [s1[b] - s1[a] for a, b in zip(prev_days, prev_days[1:])]
    sd1 = math.sqrt(sum(x * x for x in p1) / len(p1))
    assert abs(mv[1]["z"] - 10.0 / (sd1 * math.sqrt(len(cur_days)))) < 1e-9
    # Plain percent shown for positive series, log change used for z
    assert mv[2]["change_unit"] == "percent"
    assert abs(mv[2]["change"] - 20.0) < 1e-9
    p2 = [100.0 * math.log(s2[b] / s2[a]) for a, b in zip(prev_days, prev_days[1:])]
    sd2 = math.sqrt(sum(x * x for x in p2) / len(p2))
    assert abs(mv[2]["z"] - (100.0 * math.log(120.0 / 100.0)) / (sd2 * math.sqrt(len(cur_days)))) < 1e-9


def test_counts_keep_missing_sources_and_zero_years_for_sparse_sources(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    docs = []
    # federal_register present every year (ensures 2016Q1..2019Q1 skeleton files all exist)
    for y in (2016, 2017, 2018, 2019):
        docs += [_rule(i, "%d-02-%02d" % (y, 1 + i % 27)) for i in range(40)]
    # doj_press present in 2016Q1..2018Q1 (40 each) but missing (0 docs) in 2019Q1
    for y in (2016, 2017, 2018):
        docs += [{"doc_id": "doj:%d:%d" % (y, i), "source": "doj_press", "kind": "press", "title": "t",
                  "published_at": "%d-02-%02dT15:00:00Z" % (y, 1 + i % 27), "meta": {"topics": ["antitrust"]}}
                 for i in range(40)]
    # fdic_failures starts in 2015Q1, has 1 failure in 2016Q1, 0 in 2017Q1, 0 in 2018Q1, and 2 in 2019Q1
    docs.append({"doc_id": "fdic:2015:0", "source": "fdic_failures", "kind": "bank_failure", "title": "b",
                 "published_at": "2015-02-10T15:00:00Z", "meta": {}})
    docs.append({"doc_id": "fdic:2016:0", "source": "fdic_failures", "kind": "bank_failure", "title": "b",
                 "published_at": "2016-02-10T15:00:00Z", "meta": {}})
    for i in range(2):
        docs.append({"doc_id": "fdic:2019:%d" % i, "source": "fdic_failures", "kind": "bank_failure", "title": "b",
                     "published_at": "2019-02-%02dT15:00:00Z" % (10 + i), "meta": {}})
    textstore.append("documents", docs)
    skeleton.build()
    as_of = skeleton.end_of_ny_day(dt.date(2019, 3, 31))
    sources, kinds = quarter.count_tables("2019Q1", as_of)
    by_src = {r["source"]: r for r in sources}
    assert "doj_press" in by_src and by_src["doj_press"]["documents"] == 0 and by_src["doj_press"]["usual"] == 40.0
    assert any(r["source"] == "doj_press" and r["documents"] == 0 for r in kinds["fewer"])
    assert sorted(by_src["fdic_failures"]["earlier_years"]) == [0, 0, 1]
    assert by_src["fdic_failures"]["usual"] == 0.3


def test_period_moves_passes_as_of_to_catalog_and_build_uses_ny_today(tmp_path, monkeypatch):
    seen = []

    class Read:
        @staticmethod
        def catalog(source=None, limit=0, as_of=None):
            seen.append(as_of)
            return []

    lo, hi = dt.date(2021, 1, 1), dt.date(2021, 3, 31)
    quarter.period_moves(lo, hi, read=Read)
    assert seen and all(x == hi for x in seen)

    # At 02:00 UTC on 2021-04-01 it is still 2021-03-31 22:00 in New York, so 2021Q2 has NOT started yet.
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    textstore.append("documents", [_rule(0, "2021-04-01")])
    skeleton.build()
    from kaiju import capture
    ny_calls = []
    monkeypatch.setattr(capture, "today_new_york", lambda: ny_calls.append(1) or dt.date(2021, 3, 31))
    with pytest.raises(answer.NotCovered):
        quarter.build("2021Q2", fetch=False, read=Read)
    assert ny_calls == [1]


def test_quarter_stamp_tracks_prior_quarters_markets_and_open_day_and_uses_unique_tmp(tmp_path, monkeypatch):
    from kaiju import capture
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    textstore.append("documents", [_rule(0, "2021-02-01")])
    skeleton.build()
    monkeypatch.setattr(capture, "today_new_york", lambda: dt.date(2021, 2, 10))
    st1 = quarter._stamp("2021Q1")
    # Open quarter rolls over to next NY day -> stamp must change
    monkeypatch.setattr(capture, "today_new_york", lambda: dt.date(2021, 2, 11))
    st2 = quarter._stamp("2021Q1")
    assert st2 != st1
    # Earlier quarter backfilled (2020Q1) -> stamp must change
    textstore.append("documents", [_rule(1, "2020-02-01")])
    skeleton.build(quarters=["2020Q1"])
    st3 = quarter._stamp("2021Q1")
    assert st3 != st2
    # Market catalog updated -> stamp must change
    (tmp_path / "catalog.parquet").write_bytes(b"mkt")
    st4 = quarter._stamp("2021Q1")
    assert st4 != st3
    # get() writes via a unique temp path (not fixed path(q) + ".tmp")
    replaces = []
    real_replace = quarter.os.replace
    monkeypatch.setattr(quarter.os, "replace", lambda src, dst: (replaces.append(src), real_replace(src, dst))[1])
    monkeypatch.setattr(quarter, "build", lambda q, fetch=True: {"quarter": q, "stamp": quarter._stamp(q)})
    quarter.get("2021Q1", fetch=False, force=True)
    assert len(replaces) == 1 and replaces[0] != quarter.path("2021Q1") + ".tmp"


def _weekdays(a, b):
    out, d = [], a
    while d <= b:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def test_period_industry_ranks_funds_ties_bursts_and_keeps_known_later_apart():
    lo, hi = dt.date(2021, 1, 1), dt.date(2021, 3, 31)
    prev, cur = _weekdays(dt.date(2020, 3, 1), dt.date(2020, 12, 31)), _weekdays(lo, hi)
    def path(start, end, wiggle):
        s = {d: start * (1 + wiggle * (1 if i % 2 else -1)) for i, d in enumerate(prev)}
        s[prev[-1]] = start
        s.update({d: start + (end - start) * (i + 1) / len(cur) for i, d in enumerate(cur)})
        return s
    series = {1: ("S&P 500, close (Yahoo, ^GSPC)", path(100, 110, .01)),
              2: ("VanEck Semiconductor ETF, close (Yahoo, SMH)", path(50, 40, .01)),
              3: ("SPDR S&P Bank ETF, close (Yahoo, KBE)", path(40, 42, .02)),
              4: ("Technology Select Sector SPDR, close (Yahoo, XLK)", path(80, 76, .01))}
    ff = {9: ("Chips", path(100, 80, .01))}

    class Read:
        @staticmethod
        def catalog(source=None, limit=0, as_of=None):
            if source == "yahoo":
                return [{"series_id": k, "title": t, "source": "yahoo", "freq": "D", "unit": "price"} for k, (t, _) in series.items()]
            if source == "french":
                return [{"series_id": 9, "source": "french", "source_code": "IND49D_VW_CHIPS", "last_ref_date": "2021-03-31"}]
            return []

        @staticmethod
        def panel_as_of(ids, as_of, max_points=0):
            if 9 in ids:   # the 49 are daily returns in percent, built from the level path above
                rows = sorted(ff[9][1].items())
                return {9: {d: 100.0 * (b / a - 1.0) for (_, a), (d, b) in zip(rows, rows[1:])}}
            return {k: v for k, (_, v) in series.items() if k in ids}

    got = quarter.period_industry(lo, hi, dt.datetime(2021, 4, 1, 3, 59), ["367", "fedreg:Some Office"], read=Read,
                                  today=dt.date(2026, 12, 4))
    assert [f["ticker"] for f in got["funds"]] == ["SMH", "KBE"]       # industry funds only, the larger move first
    smh = got["funds"][0]
    assert abs(smh["change"] - (-20.0)) < 1e-9 and abs(smh["vs_market"] - (-30.0)) < 1e-9 and smh["z"] < 0
    assert set(got["paths"]) == {"^GSPC", "SMH", "KBE", "XLK"}          # the sector fund a burst ties to is drawn too
    assert got["paths"]["SMH"][-1] == ["2021-03-31", -20.0] and got["paths"]["SMH"][0] == ["2020-12-31", 0.0]
    assert got["drawn"]["XLK"]["title"] == "Technology Select Sector SPDR" and got["drawn"]["XLK"]["industry_fund"] is False
    assert abs(got["drawn"]["XLK"]["change"] - (-5.0)) < 1e-9
    assert got["ties"]["367"]["funds"] == ["SMH", "XLK"] and "fedreg:Some Office" not in got["ties"]
    chips = got["ties"]["367"]["ff49"]
    assert chips["short"] == "Chips" and chips["every_code"] and abs(chips["return"] - (-20.0)) < 1e-6
    quiet = quarter.period_industry(lo, hi, dt.datetime(2021, 4, 1, 3, 59), ["367"], later=False, read=Read)
    assert quiet["later"] is None and quiet["ties"]["367"]["ff49"].get("return") is None   # rewound: nothing known later


def test_sic_ff49_says_when_a_group_is_split():
    assert quarter.sic_ff49("367") == ("Chips", "Electronic Equipment", True)
    short, _name, every = quarter.sic_ff49("650")
    assert short == "RlEst" and every is False
    assert quarter.sic_ff49("999") is None or quarter.sic_ff49("999")[0]


def test_nightly_refresh_takes_the_open_quarter_then_stale_then_never_built():
    qs = ["1999Q4", "2025Q3", "2025Q4", "2026Q1", "2026Q2", "2026Q3", "2026Q4"]
    built = {"2025Q3", "2025Q4", "2026Q2", "2026Q3", "2026Q4"}
    fresh = {"2025Q3", "2026Q2"}
    assert quarter.due(qs, built, fresh, "2026Q4") == ["2026Q4", "2026Q3", "2025Q4", "2026Q1"]
    assert quarter.due(qs, built, fresh, "2026Q4", cap=2) == ["2026Q4", "2026Q3"]
    assert "1999Q4" not in quarter.due(qs, set(), set(), "2026Q4", cap=99)          # before the room's first quarter


def test_a_snapshot_stored_before_the_text_stamp_still_loads(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    st = quarter._stamp("2019Q1")
    st.pop("text")
    os.makedirs(quarter.root(), exist_ok=True)
    with open(quarter.path("2019Q1"), "w") as f:
        json.dump({"quarter": "2019Q1", "stamp": st, "closed": True}, f)
    assert quarter.load("2019Q1") is not None
