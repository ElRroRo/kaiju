"""The answer for a date: bursts described in the filings' own words, stories merged, nothing after as_of. Pure ASCII."""
import datetime as dt
import random

import pytest

from kaiju import answer, filing_text, textstore as ts

DAY = dt.date(2019, 5, 10)
W = ("amber basin cedar delta ember fjord glade harbor island jungle kettle lagoon meadow nickel orchard pepper quarry "
     "river saddle timber umbrella valley willow yellow zephyr anchor bridge candle dragon engine").split()


def _own(i):
    r = random.Random(i)
    return " ".join(r.choice(W) for _ in range(50)) + ". "


@pytest.fixture
def world(tmp_path, monkeypatch):
    """30 ordinary filings per industry before, a burst of 10 in two industries on DAY about one bank."""
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    docs, rows, texts = [], [], {}

    def add(i, sic, day, text, hour=12):
        d = "sec:0000000000-19-%06d" % i
        pub = dt.datetime(day.year, day.month, day.day, hour + 4, tzinfo=dt.timezone.utc)
        docs.append({"doc_id": d, "source": "sec_8k", "kind": "8-K", "title": "Co %d 8-K (items 7.01)" % i, "published_at": pub,
                     "url": "https://x/%d" % i, "meta": {"company": "Company %d" % i, "cik": str(i), "items": ["7.01"]}})
        rows.append({"doc_id": d, "source": "sec_8k", "code_system": "8-K", "code": "7.01", "cell": "283|7.01" if sic == 2834 else "737|7.01",
                     "cik": str(i), "company": "Company %d" % i, "ny_day": day, "published_at": pub})
        texts[d] = text
    n = 0
    for sic in (2834, 7372):
        for k in range(30):
            n += 1
            add(n, sic, DAY - dt.timedelta(days=20 + k), "The Company gives an update. " + _own(n))
        for k in range(10):
            n += 1
            add(n, sic, DAY, "The Company gives an update. " + _own(n) + "The Company held deposits at Northfield Trust Bank, "
                "which regulators closed today, and expects no material effect.")
    ts.append("documents", docs)
    monkeypatch.setattr(filing_text, "texts", lambda fs, **k: ({f["doc_id"]: texts[f["doc_id"]] for f in fs}, {}))

    def sk(lo, hi, as_of, code_system=None, code=None, doc_ids=None):
        return [r for r in rows if lo <= r["ny_day"] <= hi and r["published_at"] <= as_of and (code is None or r["code"] == code)
                and (doc_ids is None or r["doc_id"] in doc_ids)]

    def finder(day, as_of=None):
        assert day == DAY
        eps = []
        for cell, p in (("283|7.01", 1e-9), ("737|7.01", 1e-6)):
            ids = [r["doc_id"] for r in rows if r["cell"] == cell and r["ny_day"] == DAY and r["published_at"] <= as_of]
            eps.append({"cell": cell, "code_system": "8-K", "code": "7.01", "kind": "unspecified", "window": [DAY, DAY], "companies": len(ids),
                        "expected": 1.0, "p": p, "q": p * 100, "mechanical": None, "doc_ids": ids})
        eps.append(dict(eps[0], cell="618|6.02", mechanical="asset-backed issuers", p=1e-30))
        return {"day": day, "episodes": eps, "rare": [{"doc_id": rows[-1]["doc_id"], "ny_day": DAY, "company": "Company 80", "code": "1.03",
                "kind": "bankruptcy or receivership", "p": 1e-3, "why": "rare"}], "significant": True, "tested": 100}
    return finder, sk


def test_two_industries_one_story_with_quotes(world):
    finder, sk = world
    a = answer.answer(DAY, finder=finder, skeleton=sk)
    s = a["stories"][0]
    assert len(s["members"]) == 2 and any("northfield trust bank" in x for x in s["subject"])
    about = s["members"][0]["about"]
    assert about["phrases"][0]["in_ordinary"] == 0 and about["compared_with"] == "same industry and code"
    assert all("Northfield Trust Bank" in q["quote"] and q["url"] for q in about["quotes"]) and len(about["quotes"]) == 5
    assert [m["cell"] for m in a["mechanical"]] == ["618|6.02"]              # shown, not ranked
    assert a["stories"][1]["members"][0]["what"] == "rare"
    assert "Not a claim about causes" in a["rule"]


def test_nothing_after_as_of_is_used(world):
    finder, sk = world
    early = dt.datetime(2019, 5, 10, 9, tzinfo=dt.timezone.utc)              # before the filings
    a = answer.answer(DAY, as_of=early, finder=lambda d, as_of=None: {"episodes": [], "rare": [], "significant": False}, skeleton=sk)
    assert a["stories"] == [] and a["significant"] is False
    assert answer._docs(["sec:0000000000-19-000031"], early) == {}


def test_same_question_same_answer(world):
    import json
    finder, sk = world
    one, two = (json.dumps(answer.answer(DAY, finder=finder, skeleton=sk), default=str) for _ in range(2))
    assert one == two


def test_the_route_and_its_cache(world, monkeypatch):
    from fastapi.testclient import TestClient
    from kaiju import server
    finder, sk = world
    calls = []
    real = answer.answer
    monkeypatch.setattr(answer, "answer", lambda d, **k: calls.append(k["as_of"]) or real(d, finder=finder, skeleton=sk, **k))
    answer._CACHE.clear()
    c = TestClient(server.app)
    one = c.get("/api/answer", params={"day": "2019-05-10"})
    assert one.status_code == 200 and one.json()["stories"][0]["members"][0]["what"] == "burst"
    assert c.get("/api/answer", params={"day": "2019-05-10"}).json() == one.json() and len(calls) == 1
    c.get("/api/answer", params={"day": "2019-05-10", "as_of": "2019-05-09"})         # rewound: its own answer
    assert len(calls) == 2 and calls[1] == answer.end_of_day(dt.date(2019, 5, 9))
    c.get("/api/answer", params={"day": "2019-05-10", "as_of": "2020-01-01"})         # a later view changes nothing
    assert len(calls) == 2
    ts.append("documents", [{"doc_id": "x", "source": "federal_register", "published_at": "2019-05-01T00:00:00Z"}])
    c.get("/api/answer", params={"day": "2019-05-10"})                                # the store changed
    assert len(calls) == 3
    assert c.get("/api/answer", params={"day": "nonsense"}).status_code == 400


def test_a_story_already_running_is_not_ordinary(world):
    """The day before the burst's window belongs to the same story; it must not be the comparison."""
    finder, sk = world
    ep = finder(DAY, as_of=answer.end_of_day(DAY))["episodes"][0]
    rows, _what = answer._ordinary(sk, ep, answer.end_of_day(DAY))
    assert rows and all(r["ny_day"] <= DAY - dt.timedelta(days=answer.GUARD_DAYS + 1) for r in rows)


def test_a_close_counts_only_after_the_close():
    u = dt.timezone.utc
    assert answer._market_date(dt.datetime(2023, 3, 13, 20, 14, tzinfo=u)) == dt.date(2023, 3, 12)     # 16:14 EDT
    assert answer._market_date(dt.datetime(2023, 3, 13, 20, 15, tzinfo=u)) == dt.date(2023, 3, 13)
    assert answer._market_date(dt.datetime(2023, 1, 13, 21, 14, tzinfo=u)) == dt.date(2023, 1, 12)     # 16:14 EST


def test_stamp_changes_on_market_and_readings_updates(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    s0 = answer._stamp()
    (tmp_path / "catalog.parquet").write_bytes(b"v1")
    s1 = answer._stamp()
    assert s1 != s0
    rd = tmp_path / "readings" / "v7"
    rd.mkdir(parents=True)
    (rd / "2023Q1-000.parquet").write_bytes(b"r1")
    s2 = answer._stamp()
    assert s2 != s1


def test_cached_passes_exact_datetime_cut_to_moves(tmp_path, monkeypatch):
    from kaiju import moves, readings
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    answer._CACHE.clear()
    seen = []
    monkeypatch.setattr(answer, "answer", lambda d, as_of=None, top=5: {"day": d.isoformat(), "as_of": as_of.isoformat(), "stories": []})
    monkeypatch.setattr(moves, "moves", lambda d, as_of=None: seen.append(as_of) or {"day": None, "moves": [], "looked_at": 0, "note": "none"})
    monkeypatch.setattr(readings, "attach", lambda out: out)
    cut = dt.datetime(2023, 3, 13, 21, 0, tzinfo=dt.timezone.utc)
    answer.cached(dt.date(2023, 3, 13), as_of=cut)
    assert seen == [cut]


def test_a_mechanical_burst_alone_is_not_a_finding(world):
    finder, sk = world
    mech = [dict(e, significant=True) for e in finder(DAY, as_of=answer.end_of_day(DAY))["episodes"] if e.get("mechanical")]
    a = answer.answer(DAY, finder=lambda d, as_of=None: {"episodes": mech, "rare": [], "significant": len(mech)}, skeleton=sk)
    assert mech and a["significant"] is False and a["mechanical"] and not a["stories"]


def test_one_offices_batch_raises_no_alarm_and_stands_after_companies(monkeypatch):
    def ep(source, p, sic):
        return {"source": source, "code_system": "x", "code": "c", "kind": "k", "sic3": sic, "sic_label": sic, "companies": 9, "expected": 1.0, "p": p, "q": 0.001, "window": ["2019-06-14", "2019-06-14"],
                "significant": True, "mechanical": False, "cell": "%s|%s|c" % (source, sic), "doc_ids": ["sec:1"], "peak_day": "2019-06-14"}
    finder = lambda day, as_of: {"episodes": [], "candidates": [ep("federal_register", 1e-12, "fedreg:X"), ep("sec_8k", 1e-5, "131")], "rare": [], "tested": 5, "not_covered": []}
    monkeypatch.setattr(answer, "describe_all", lambda findings, sk, as_of, fetch=True, edgar_limit=60: [f.update(about={"phrases": [], "quotes": []}) for f in findings])
    a = answer.answer("2019-06-14", finder=finder, skeleton=lambda *x, **k: [])
    assert a["significant"] is True and [s["members"][0]["source"] for s in a["stories"]] == ["sec_8k", "federal_register"]
    only = {"episodes": [], "candidates": [ep("doj_press", 1e-12, "doj")], "rare": [], "tested": 5, "not_covered": []}
    b = answer.answer("2019-06-14", finder=lambda day, as_of: only, skeleton=lambda *x, **k: [])
    assert b["significant"] is False and b["stories"][0]["members"][0]["office"] is True
