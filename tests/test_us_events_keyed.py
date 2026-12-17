"""The key-gated us-events sources: Regulations.gov, USPTO ODP, CourtListener, NASA FIRMS.

The fixtures are DOCUMENTATION-SHAPED, not real responses (see tests/fixtures/us_events_keyed/README.txt): every one
of these services refuses a request without a key, and none is configured. These tests prove the parsers, the timing
rules and the clean skip; they are not evidence that a live service answers this way.
Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import settings, spine, textstore
from kaiju import net
from kaiju.adapters import Context, MissingKey as AdapterMissingKey, firms
from kaiju.textsources import apikeyed, courtlistener, regulations, uspto

FX = pathlib.Path(__file__).parent / "fixtures" / "us_events_keyed"


def load(name):
    return json.loads((FX / name).read_text())


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(settings, "PATH", str(tmp_path / "none.json"))      # no keys unless a test writes some
    for k in ("KAIJU_FIRMS",):
        monkeypatch.delenv(k, raising=False)


def with_key(tmp_path, monkeypatch, **keys):
    f = tmp_path / "kaiju.local.json"
    f.write_text(json.dumps({"keys": keys}))
    monkeypatch.setattr(settings, "PATH", str(f))
    settings._cache["mtime"] = None


# ---- skipping cleanly without a key --------------------------------------------------

def test_every_keyed_text_source_skips_with_the_signup_page_when_there_is_no_key():
    day = dt.date(2020, 3, 17)
    for job, name in ((regulations.job_regulations, "regulations"), (uspto.job_uspto, "uspto"),
                      (courtlistener.job_courtlistener, "courtlistener")):
        status, info = job(day, set())
        assert status == "skipped" and name in info["reason"] and "kaiju.local.json" in info["reason"]
    for hist in (regulations.history, uspto.history, courtlistener.history):
        with pytest.raises(apikeyed.MissingKey):
            hist(day, day)


def test_courtlistener_and_uspto_ignore_the_shared_api_data_gov_key(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, api_data_gov="shared")
    with pytest.raises(apikeyed.MissingKey):
        apikeyed.strict_key_for("uspto")
    assert apikeyed.key_for("regulations") == "shared"          # but Regulations.gov IS an api.data.gov service
    with_key(tmp_path, monkeypatch, uspto="u-key")
    assert apikeyed.strict_key_for("uspto") == "u-key"


def test_firms_without_a_key_falls_back_to_the_public_7_day_file(monkeypatch):
    # Since 2026-11-05: no MAP_KEY -> the keyless public 7-day CSV (same columns).
    seen = []
    def fake(url, timeout=0):
        seen.append(url)
        return (b"latitude,longitude,acq_date,confidence,frp\n1,2,2026-11-03,90,5.0\n3,4,2026-11-03,50,1.0\n", {})
    monkeypatch.setattr(net, "get", fake)
    ctx = Context(None)
    ss = {s.code: s for s in firms.fetch(ctx)}
    assert seen == [firms.PUBLIC_7D]
    assert ss["FIRMS_MODIS_DETECTIONS"].obs == {dt.date(2026, 11, 3): 2.0}
    assert ss["FIRMS_MODIS_DETECTIONS_HIGHCONF"].obs == {dt.date(2026, 11, 3): 1.0}
    assert any("keyless" in n[1] for n in ctx.notes)


# ---- Regulations.gov ------------------------------------------------------------------

def test_regulations_rows_time_and_event_types():
    docs, ments = regulations.rows_for(load("regulations_docshape.json")["data"])
    assert len(docs) == 3
    assert {d["published_at"] for d in docs} == {dt.datetime(2020, 3, 17, 3, 59, 59, tzinfo=dt.timezone.utc)}
    assert [m["event_type"] for m in ments] == ["rule_proposed", "rule_final", "agency_notice"]
    assert docs[0]["url"] == "https://www.regulations.gov/document/SEC-2020-0001-0001" and docs[0]["title"] == "Amendments to Regulation S-X"


def test_a_failed_regulations_day_stays_queued_and_says_why(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, api_data_gov="k")

    def down(url):
        raise RuntimeError("HTTP 503 for https://api.regulations.gov/v4/documents")
    status, info = regulations.job_regulations(dt.date(2026, 11, 9), set(), fetch=down)
    assert status == "failed" and info["new"] == 0
    assert "HTTP 503" in info["error"] and info["first_errors"] == [info["error"]]


def test_regulations_fetch_day_pages_checks_the_count_and_a_changed_payload_raises():
    p = load("regulations_docshape.json")
    assert len(regulations.fetch_day(dt.date(2020, 3, 16), fetch=lambda u: p)) == 3
    short = dict(p, meta=dict(p["meta"], totalElements=9))
    with pytest.raises(ValueError):
        regulations.fetch_day(dt.date(2020, 3, 16), fetch=lambda u: short)
    with pytest.raises(ValueError):
        regulations.fetch_day(dt.date(2020, 3, 16), fetch=lambda u: {"errors": []})
    with pytest.raises(ValueError):
        regulations.posted_day({})


def test_regulations_history_skips_known(tmp_path):
    p = load("regulations_docshape.json")
    day = dt.date(2020, 3, 16)
    assert regulations.history(day, day, fetch=lambda u: p)["new"] == 3
    assert regulations.history(day, day, known={"regs:SEC-2020-0001-0001"}, fetch=lambda u: p)["new"] == 2


# ---- USPTO ----------------------------------------------------------------------------

def test_uspto_rows_time_and_only_resolved_filter():
    recs = load("uspto_docshape.json")["patentFileWrapperDataBag"]
    docs, ments = uspto.rows_for(recs)
    assert [d["doc_id"] for d in docs] == ["uspto:10590123", "uspto:10590124"]
    assert docs[0]["published_at"] == dt.datetime(2020, 3, 18, 3, 59, 59, tzinfo=dt.timezone.utc)
    assert ments[0]["event_type"] == "patent_granted" and docs[0]["url"].endswith("US10590123")
    ix = spine.Index(spine.institution_rows())
    docs, _ = uspto.rows_for(recs, index=ix, only_resolved=True)
    assert docs == []                                            # neither applicant is in this small test spine
    with pytest.raises(ValueError):
        uspto.patent_number({"applicationMetaData": {}})


def test_uspto_history_asks_only_tuesdays_and_checks_the_count():
    p = load("uspto_docshape.json")
    urls = []

    def fetch(u):
        urls.append(u)
        return p
    res = uspto.history(dt.date(2020, 3, 15), dt.date(2020, 3, 21), fetch=fetch, only_resolved=False)
    assert len(urls) == 1 and "2020-03-17%3A2020-03-17" in urls[0] and res["new"] == 2
    bad = dict(p, count=5)
    with pytest.raises(ValueError):
        uspto.fetch_day(dt.date(2020, 3, 17), fetch=lambda u: bad)
    with pytest.raises(ValueError):
        uspto.check_payload({"message": "Unauthorized"})


# ---- CourtListener --------------------------------------------------------------------

def test_courtlistener_dates_an_opinion_seven_days_after_the_end_of_its_filing_day():
    docs, ments = courtlistener.rows_for(load("courtlistener_docshape.json")["results"])
    assert {d["published_at"] for d in docs} == {dt.datetime(2020, 3, 24, 3, 59, 59, tzinfo=dt.timezone.utc)}
    assert docs[0]["url"] == "https://www.courtlistener.com/opinion/4700001/acme-corp-v-smith/"
    assert docs[0]["meta"]["court_id"] == "ca2" and ments[0]["event_type"] == "court_opinion"


def test_courtlistener_follows_next_and_job_takes_the_day_seven_days_back(tmp_path, monkeypatch):
    p = load("courtlistener_docshape.json")
    pages = [dict(p, results=p["results"][:1], next="https://www.courtlistener.com/api/rest/v4/search/?cursor=x"),
             dict(p, results=p["results"][1:])]
    calls = []

    def fetch(u):
        calls.append(u)
        return pages[len(calls) - 1]
    assert len(courtlistener.fetch_day(dt.date(2020, 3, 16), fetch=fetch)) == 2 and "cursor=x" in calls[1]
    with_key(tmp_path, monkeypatch, courtlistener="tok")
    urls = []
    status, info = courtlistener.job_courtlistener(dt.date(2020, 3, 23), set(), fetch=lambda u: (urls.append(u), p)[1])
    assert status == "ok" and info["new"] == 2 and "filed_after=2020-03-16" in urls[0]
    with pytest.raises(ValueError):
        courtlistener.check_payload({"detail": "x"})


# ---- NASA FIRMS -----------------------------------------------------------------------

def test_firms_csv_is_aggregated_per_day_and_an_error_body_raises():
    got = firms.parse_csv((FX / "firms_docshape.csv").read_text())
    assert got[dt.date(2020, 3, 16)] == [3, 2, 95.75] and got[dt.date(2020, 3, 17)] == [1, 1, 4.0]
    s = {x.code: x for x in firms.to_series(got)}
    assert s["FIRMS_MODIS_DETECTIONS"].obs[dt.date(2020, 3, 16)] == 3.0 and s["FIRMS_MODIS_FRP_MW"].revising
    with pytest.raises(net.NetError):
        firms.parse_csv("Invalid MAP_KEY.")
    with pytest.raises(net.NetError):
        firms.parse_csv("latitude,acq_date,confidence,frp\n1,not-a-date,50,1\n")


def test_firms_uses_the_archive_for_old_days_and_the_episode_windows_for_backfill():
    today = dt.date(2026, 11, 5)
    assert firms.product_for(dt.date(2026, 11, 1), today) == "MODIS_NRT" and firms.product_for(dt.date(2020, 3, 1), today) == "MODIS_SP"
    days = firms.episode_days(today)
    assert min(days) == dt.date(2001, 2, 1) and dt.date(2020, 3, 16) in days and dt.date(2008, 9, 15) in days   # 2001-06 minus 120 days
    assert max(days) <= today - dt.timedelta(days=1) and len(days) > 800


def test_firms_fetch_never_leaks_the_key_in_an_error(tmp_path, monkeypatch):
    def boom(url, timeout=0):
        raise net.NetError("HTTP 400 for %s" % url, status=400)
    monkeypatch.setattr(net, "get", boom)
    ctx = Context(None, keys={"firms": "SECRETKEY123"})
    with pytest.raises(net.NetError) as e:
        list(firms.fetch(ctx))
    # The keyed call fails (400), the fallback to the public file fails too; no
    # error text, the note included, may carry the key.
    assert "SECRETKEY123" not in str(e.value)
    assert all("SECRETKEY123" not in n[1] for n in ctx.notes)


def test_courtlistener_keeps_the_pages_it_got_when_a_later_page_is_rate_limited():
    from kaiju.textsources import courtlistener
    calls = []
    def fake(url):
        calls.append(url)
        if len(calls) == 1:
            return {"count": 40, "next": "https://x/next", "results": [{"id": 1}, {"id": 2}]}
        raise net.NetError("HTTP 429 for https://x/next", status=429)
    out = courtlistener.fetch_day(dt.date(2026, 11, 3), fetch=fake)
    assert [r["id"] for r in out] == [1, 2] and len(calls) == 2


def test_courtlistener_job_loads_spine_index_when_omitted(tmp_path, monkeypatch):
    from kaiju import spine
    with_key(tmp_path, monkeypatch, courtlistener="tok")
    seen = []
    fake_ix = object()
    monkeypatch.setattr(spine, "load_index", lambda: seen.append("loaded") or fake_ix)
    monkeypatch.setattr(courtlistener, "history", lambda a, b, known=(), fetch=None, index=None: (
        seen.append(index), {"new": 0, "seen": 0, "errors": []})[1])
    status, _ = courtlistener.job_courtlistener(dt.date(2020, 3, 23), set(), fetch=lambda u: {"results": []})
    assert status == "ok" and seen == ["loaded", fake_ix]
