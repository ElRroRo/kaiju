import datetime as dt
import json

from kaiju import bursts, cohorts, skeleton, textstore


def _sec_doc(doc_id, cik, company, sic, items, pub_utc, rec_utc=None):
    return {
        "doc_id": doc_id,
        "source": "sec_8k",
        "kind": "8-K",
        "url": "https://sec.example/" + doc_id,
        "title": doc_id,
        "published_at": pub_utc,
        "recorded_at": rec_utc or pub_utc,
        "entity_ids": ["cik:%s" % cik],
        "language": "en",
        "chars": 100,
        "content_hash": "h-" + doc_id,
        "raw_kept": False,
        "meta": {"cik": str(cik), "company": company, "sic": sic, "items": items, "time_basis": "acceptance"},
    }


def _other_doc(doc_id, source, kind, pub_utc, meta):
    return {
        "doc_id": doc_id,
        "source": source,
        "kind": kind,
        "url": "https://example.test/" + doc_id,
        "title": doc_id,
        "published_at": pub_utc,
        "recorded_at": pub_utc,
        "entity_ids": [],
        "language": "en",
        "chars": 50,
        "content_hash": "h-" + doc_id,
        "raw_kept": False,
        "meta": meta,
    }


def _utc(y, m, d, hh=15, mm=0):
    return dt.datetime(y, m, d, hh, mm, 0, tzinfo=dt.timezone.utc)


def _seed_background(docs, start_year=2012, end_year=2017, sic="2834", n_filers=40):
    """Add steady background activity so active-filer denominators are populated."""
    idx = 0
    for yr in range(start_year, end_year + 1):
        for mo in (1, 4, 7, 10):
            if yr == end_year and mo > 5:
                continue
            for c in range(1, n_filers + 1):
                idx += 1
                day = min(1 + (c % 20), 25)
                d = dt.date(yr, mo, day)
                while not bursts.is_trading_day(d):
                    d += dt.timedelta(days=1)
                docs.append(_sec_doc(
                    "bg:%d" % idx, c, "CO %d" % c, sic, ["8.01"],
                    _utc(d.year, d.month, d.day, 15, 0),
                ))


def test_empty_and_quiet_day(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(cohorts, "available", lambda: False)
    r_empty = bursts.find("2017-05-10")
    assert r_empty["tested"] == 0
    assert r_empty["significant"] == 0
    assert r_empty["episodes"] == []
    assert "nothing unusual" in r_empty["note"]

    docs = []
    _seed_background(docs, 2015, 2017, sic="2834", n_filers=20)
    docs.append(_sec_doc("q:1", 1, "CO 1", "2834", ["7.01"], _utc(2017, 5, 10, 15, 0)))
    textstore.append("documents", docs)
    skeleton.build()

    r_quiet = bursts.find("2017-05-10")
    assert r_quiet["tested"] > 0
    assert r_quiet["significant"] == 0
    assert r_quiet["episodes"] == []
    assert r_quiet["note"] == "nothing unusual"


def test_replay_filing_one_minute_after_as_of_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(cohorts, "available", lambda: False)
    docs = []
    _seed_background(docs, 2014, 2017, sic="2834", n_filers=30)
    # 12 firms file 7.01 BEFORE 14:00 UTC on 2017-05-10.
    for c in range(1, 13):
        docs.append(_sec_doc("early:%d" % c, c, "CO %d" % c, "2834", ["7.01"], _utc(2017, 5, 10, 13, 30)))
    textstore.append("documents", docs)
    skeleton.build()

    as_of = _utc(2017, 5, 10, 14, 0)
    before = bursts.find("2017-05-10", as_of=as_of)

    # Now add a huge burst + rare bankruptcy 1 minute AFTER as_of.
    late = [
        _sec_doc("late:%d" % c, 100 + c, "LATE %d" % c, "6021", ["1.03"], _utc(2017, 5, 10, 14, 1))
        for c in range(1, 20)
    ]
    textstore.append("documents", late)
    skeleton.build(quarters=["2017Q2"])

    after = bursts.find("2017-05-10", as_of=as_of)
    assert after == before

    # One minute later (14:01 UTC), the new burst IS visible.
    later = bursts.find("2017-05-10", as_of=_utc(2017, 5, 10, 14, 1))
    assert any(e["sic3"] == "602" and e["code"] == "1.03" for e in later["episodes"])


def test_seasonality_suppresses_recurring_annual_earnings_peak(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(cohorts, "available", lambda: False)
    docs = []
    _seed_background(docs, 2012, 2017, sic="2834", n_filers=30)
    # Every May 10 (or nearest trading day) from 2012..2017, 15 companies file 2.02.
    for yr in range(2012, 2018):
        d = dt.date(yr, 5, 10)
        while not bursts.is_trading_day(d):
            d -= dt.timedelta(days=1)
        for c in range(1, 16):
            docs.append(_sec_doc("earn:%d:%d" % (yr, c), c, "CO %d" % c, "2834", ["2.02"],
                                 _utc(d.year, d.month, d.day, 15, 0)))
    textstore.append("documents", docs)
    skeleton.build()

    res = bursts.find("2017-05-10")
    assert not any(e["sic3"] == "283" and e["code"] == "2.02" for e in res["episodes"])


def test_cadence_filter_labels_day_of_week_repeater_without_hiding(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(cohorts, "available", lambda: False)
    docs = []
    _seed_background(docs, 2014, 2017, sic="7372", n_filers=30)
    # Code 2.03 has existed since 2014 (not a new code).
    docs.append(_sec_doc("old203", 1, "CO 1", "7372", ["2.03"], _utc(2014, 2, 6, 15, 0)))
    # 12 Thursdays in trailing year have 2 filings of 2.03 (100% on Thursdays),
    # then Thursday 2017-05-11 spikes to 18 filings.
    cur = dt.date(2016, 10, 6)  # Thursday
    n = 0
    for wk in range(12):
        d = cur + dt.timedelta(days=7 * wk)
        if bursts.is_trading_day(d):
            for c in (1, 2):
                n += 1
                docs.append(_sec_doc("thu:%d" % n, c, "CO %d" % c, "7372", ["2.03"],
                                     _utc(d.year, d.month, d.day, 15, 0)))
    # Burst on Thursday 2017-05-11.
    for c in range(1, 19):
        docs.append(_sec_doc("spike:%d" % c, c, "CO %d" % c, "7372", ["2.03"], _utc(2017, 5, 11, 15, 0)))
    textstore.append("documents", docs)
    skeleton.build()

    res = bursts.find("2017-05-11")
    hits = [e for e in res["episodes"] if e["sic3"] == "737" and e["code"] == "2.03"]
    assert len(hits) == 1
    assert hits[0]["mechanical"] == "day_of_week_cadence"


def test_new_code_filter_and_shock_code_exemption(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(cohorts, "available", lambda: False)
    docs = []
    _seed_background(docs, 2015, 2017, sic="7372", n_filers=30)
    # Non-shock code 5.08 appears for the first time in 2017-04 (within 1 year) -> mechanical.
    # Shock code 1.05 (cyber) ALSO appears for the first time in 2017-04 -> NOT mechanical!
    for c in range(1, 16):
        docs.append(_sec_doc("new508:%d" % c, c, "CO %d" % c, "7372", ["5.08"], _utc(2017, 5, 10, 15, 0)))
        docs.append(_sec_doc("new105:%d" % c, c, "CO %d" % c, "7372", ["1.05"], _utc(2017, 5, 10, 15, 0)))
    textstore.append("documents", docs)
    skeleton.build()

    res = bursts.find("2017-05-10")
    by_code = {e["code"]: e for e in res["episodes"] if e["sic3"] == "737"}
    assert by_code["5.08"]["mechanical"] == "new_code_first_year"
    assert by_code["1.05"]["mechanical"] is None


def test_mechanical_sic_is_labelled_and_never_hidden(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(cohorts, "available", lambda: False)
    docs = []
    _seed_background(docs, 2015, 2017, sic="6189", n_filers=30)
    for c in range(1, 20):
        docs.append(_sec_doc("abs:%d" % c, c, "TRUST %d" % c, "6189", ["8.01"], _utc(2017, 5, 10, 15, 0)))
    textstore.append("documents", docs)
    skeleton.build()

    res = bursts.find("2017-05-10")
    hits = [e for e in res["episodes"] if e["sic3"] == "618" and e["code"] == "8.01"]
    assert len(hits) == 1
    assert hits[0]["mechanical"] == "asset_backed_securities"
    assert "nothing unusual" in res["note"]


def test_by_fdr_and_determinism_and_find_range_parity(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(cohorts, "available", lambda: False)
    # Direct unit test of BY FDR monotonicity & conservatism.
    q = bursts.by_qvalues([1e-6, 0.04, 0.20, 0.50, 1.0])
    assert q[0] < 0.01
    assert q[1] > 0.10  # 0.04 does NOT clear BY across 5 tests (c_5 = 2.283)

    docs = []
    _seed_background(docs, 2014, 2017, sic="2834", n_filers=30)
    for c in range(1, 16):
        docs.append(_sec_doc("b:%d" % c, c, "DRUG %d" % c, "2834", ["7.01"], _utc(2017, 5, 10, 15, 0)))
    textstore.append("documents", docs)
    skeleton.build()

    r1 = bursts.find("2017-05-10")
    r2 = bursts.find("2017-05-10")
    assert json.dumps(r1, sort_keys=True) == json.dumps(r2, sort_keys=True)

    rng = bursts.find_range("2017-05-09", "2017-05-11")
    assert [r["day"] for r in rng] == ["2017-05-09", "2017-05-10", "2017-05-11"]
    for item in rng:
        assert item == bursts.find(item["day"])


def test_rare_diversity_cap_and_non_sec_bursts(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(cohorts, "available", lambda: False)
    docs = []
    _seed_background(docs, 2015, 2017, sic="2834", n_filers=30)
    # 5 bankruptcies + 1 restatement + 1 emergency FedReg rule + 1 FDA Class I recall.
    for c in range(1, 6):
        docs.append(_sec_doc("bk:%d" % c, c, "TINY %d" % c, "2834", ["1.03"], _utc(2017, 5, 10, 15, 0)))
    docs.append(_sec_doc("rst:1", 10, "BIG RESTATE", "2834", ["4.02"], _utc(2017, 5, 10, 15, 0)))
    docs.append(_other_doc("fr:emerg", "federal_register", "Rule", _utc(2017, 5, 10, 15, 0),
                           {"action": "Emergency rule.", "agencies": ["Securities and Exchange Commission"]}))
    # 12 distinct food firms with Class I recalls -> non-SEC openFDA burst!
    for i in range(1, 13):
        docs.append(_other_doc("fda:%d" % i, "openfda", "recall_food", _utc(2017, 5, 10, 15, 0),
                               {"classification": "Class I", "firm": "Food Co %d" % i}))
    textstore.append("documents", docs)
    skeleton.build()

    res = bursts.find("2017-05-10")
    # Rare list caps 1.03 at RARE_PER_CODE_CAP (2) so 4.02 and emergency rule also appear.
    rare_codes = [r["code"] for r in res["rare"]]
    assert rare_codes.count("1.03") <= bursts.RARE_PER_CODE_CAP
    assert "4.02" in rare_codes
    assert "rule_emergency" in rare_codes

    # openFDA burst fires cleanly.
    fda_eps = [e for e in res["episodes"] if e["source"] == "openfda"]
    assert len(fda_eps) == 1
    assert fda_eps[0]["code"] == "Class I"
    assert fda_eps[0]["companies"] == 12
    assert fda_eps[0]["mechanical"] is None


def _topic_day(i, day, topic):
    return _other_doc("doj:%s:%d" % (day, i), "doj_press", "press_release", "%sT20:00:00Z" % day, {"topic": [topic], "components": []})


def test_a_source_whose_past_is_not_stored_is_not_covered(tmp_path, monkeypatch):
    """DOJ on the half-filled live store: two weeks of releases and nothing before looked like 106 against 0.5."""
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path / "gap"))
    day = dt.date(2019, 6, 14)
    days = bursts.trading_days_between(day - dt.timedelta(days=13), day)
    old = [_topic_day(0, "2012-01-03", "Drug Trafficking")]
    recent = [_topic_day(i, d.isoformat(), "Drug Trafficking") for d in days for i in range(10)]
    textstore.append("documents", old + recent)
    skeleton.build()
    out = bursts.find(day)
    assert out["not_covered"] and not out["episodes"] and not out["rare"]
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path / "full"))
    past = [_topic_day(i, d.isoformat(), "Drug Trafficking")
            for d in bursts.trading_days_between(day - dt.timedelta(days=200), days[0] - dt.timedelta(days=1)) for i in range(10)]
    textstore.append("documents", old + past + recent)
    skeleton.build()
    out = bursts.find(day)
    assert out["not_covered"] == [] and not [e for e in out["episodes"] if e["mechanical"] is None]


def test_rare_takes_one_filing_a_company_and_the_filings_since_the_last_trading_day(tmp_path, monkeypatch):
    """14 Jan 2019: one company's merger closing took 4 of the 10 rare lines and pushed PG&E's 1.03 out. A filing of
    a market holiday (Memorial Day, 29 May 2017) belongs to the next trading day, as in the day reader."""
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(cohorts, "available", lambda: False)
    docs = []
    _seed_background(docs, 2015, 2017, sic="2834", n_filers=30)
    docs.append(_sec_doc("merge:1", 50, "BUSY HOLDINGS", "2834", ["5.01", "3.03", "3.01", "1.02"], _utc(2017, 5, 30, 15, 0)))
    docs.append(_sec_doc("bk:holiday", 60, "HOLIDAY FILER", "2834", ["1.03"], _utc(2017, 5, 29, 15, 0)))
    textstore.append("documents", docs)
    skeleton.build()
    res = bursts.find("2017-05-30")
    who = [r["company"] for r in res["rare"]]
    assert who.count("BUSY HOLDINGS") == 1
    assert "HOLIDAY FILER" in who and all(r["cik"] for r in res["rare"])


def test_a_joint_filing_borrows_the_size_of_the_cik_that_files_under_the_same_name(tmp_path, monkeypatch):
    """PG&E Corp's Chapter 11 notice (14 Jan 2019) was stored under the utility's CIK, which files no XBRL assets."""
    import os
    import pyarrow as pa
    import pyarrow.parquet as pq
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(cohorts, "available", lambda: False)
    docs = []
    _seed_background(docs, 2015, 2017, sic="2834", n_filers=30)
    docs.append(_sec_doc("parent:1", 900, "BIG UTILITY CORP", "4911", ["8.01"], _utc(2016, 3, 1, 15, 0)))
    docs.append(_sec_doc("joint:1", 901, "BIG UTILITY CORP", "4911", ["1.03"], _utc(2017, 5, 30, 15, 0)))
    docs.append(_sec_doc("small:1", 902, "SMALL CO", "2834", ["1.03"], _utc(2017, 5, 30, 15, 0)))
    textstore.append("documents", docs)
    skeleton.build()
    os.makedirs(os.path.dirname(skeleton.xbrl_assets_path()), exist_ok=True)
    pq.write_table(pa.table({"cik": pa.array([900], pa.int64()), "filed": pa.array([20170301], pa.int32()), "assets": [7.0e10]}),
                   skeleton.xbrl_assets_path())
    bursts._name_partners.cache_clear()
    rare = bursts.find("2017-05-30")["rare"]
    assert rare[0]["company"] == "BIG UTILITY CORP" and "by CIK 900" in rare[0]["why"]
