"""Daily capture: catch-up, never a silent skip.

Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import capture, settings, textstore

FIX = pathlib.Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    f = tmp_path / "kaiju.local.json"
    f.write_text(json.dumps({"contact": "test@example.org", "sources": {}}))
    monkeypatch.setattr(settings, "PATH", str(f))
    settings._cache["mtime"] = None
    yield tmp_path


def test_catch_up_runs_each_missed_day_once():
    seen = []
    def fake(day, known):
        seen.append(day)
        return "ok", {"new": 0}
    today = dt.date(2026, 11, 3)
    capture.run(today=today, jobs=("sec_8k",), runners={"sec_8k": fake})
    assert seen == [dt.date(2026, 11, 2)]
    seen.clear()
    capture.run(today=dt.date(2026, 11, 6), jobs=("sec_8k",), runners={"sec_8k": fake})
    assert seen == [dt.date(2026, 11, 3), dt.date(2026, 11, 4), dt.date(2026, 11, 5)]


def test_a_failed_day_is_kept_for_the_next_run():
    def boom(day, known):
        raise RuntimeError("EDGAR down")
    rep = capture.run(today=dt.date(2026, 11, 3), jobs=("sec_8k",), runners={"sec_8k": boom})
    assert rep["sec_8k"]["status"] == "transient"   # one night; "failed" only after transient.TRANSIENT_NIGHTS
    assert capture.load_state()["sec_8k"].get("last_ok") is None
    seen = []
    capture.run(today=dt.date(2026, 11, 3), jobs=("sec_8k",),
                runners={"sec_8k": lambda d, k: (seen.append(d) or ("ok", {}))})
    assert seen == [dt.date(2026, 11, 2)]


def test_switched_off_source_is_reported_not_run(tmp_path):
    (tmp_path / "kaiju.local.json").write_text(json.dumps({"sources": {"sec_edgar": False}}))
    settings._cache["mtime"] = None
    rep = capture.run(today=dt.date(2026, 11, 3), jobs=("sec_8k",), runners={"sec_8k": lambda d, k: 1 / 0})
    assert rep["sec_8k"]["status"] == "skipped" and "switched off" in rep["sec_8k"]["reason"]


def test_sec_job_without_contact_says_so(tmp_path):
    (tmp_path / "kaiju.local.json").write_text(json.dumps({"sources": {}}))
    settings._cache["mtime"] = None
    status, info = capture.job_sec_8k(dt.date(2025, 9, 16), set())
    assert status == "skipped" and "contact" in info["reason"]


def test_sec_job_ingests_new_filings_and_skips_known():
    raw = (FIX / "edgar" / "0001104659-25-090368-trim.txt").read_text()
    listing = [{"form": "8-K", "company": "AAR CORP", "cik": "1750",
                "path": "edgar/data/1750/0001104659-25-090368.txt"}]
    from kaiju import spine
    ix = spine.Index(spine.institution_rows())
    st, info = capture.job_sec_8k(dt.date(2025, 9, 16), set(), fetch_list=lambda d: listing,
                                  fetch_sub=lambda p: raw, index=ix)
    assert st == "ok" and info["new"] == 1
    st, info = capture.job_sec_8k(dt.date(2025, 9, 16), capture.known_doc_ids(), fetch_list=lambda d: listing,
                                  fetch_sub=lambda p: raw, index=ix)
    assert info["new"] == 0
    assert textstore.summary()["docs"] == 1


def test_fed_job_takes_only_documents_public_by_the_day():
    pages = {"/monetarypolicy/fomccalendars.htm": (FIX / "fed" / "fomccalendars.html").read_text(),
             "/monetarypolicy/publications/beige-book-default.htm": "<html></html>",
             "/feeds/speeches.xml": "<rss></rss>"}
    stmt = (FIX / "fed" / "monetary20251029a.htm").read_text()
    fetched = []
    def fetch(u):
        fetched.append(u)
        return pages.get(u, stmt)
    st, info = capture.job_fed_text(dt.date(2025, 10, 30), set(), fetch=fetch)
    urls = [u for u in fetched if u.startswith("http")]
    assert all(("2026" not in u) for u in urls)            # nothing from after the day
    assert info["new"] == len(urls) and st in ("ok", "partial")


def test_a_day_is_finished_only_when_it_is_over_in_new_york():
    # 01:43 at UTC+3 on 4 November is 18:43 on 3 November in New York:
    # the 3rd is not over, so it must not be captured yet (found live, SEC 403).
    istanbul_night = dt.datetime(2026, 11, 3, 22, 43, tzinfo=dt.timezone.utc)
    assert capture.today_new_york(istanbul_night) == dt.date(2026, 11, 3)
    assert capture.days_to_run("sec_8k", {}, capture.today_new_york(istanbul_night)) == [dt.date(2026, 11, 2)]
    # 19:30 at UTC+3 the next day: New York's 4th has begun, the 3rd is done.
    evening = dt.datetime(2026, 11, 4, 16, 30, tzinfo=dt.timezone.utc)
    assert capture.days_to_run("sec_8k", {}, capture.today_new_york(evening)) == [dt.date(2026, 11, 3)]


def test_the_capture_takes_the_day_just_ended_once_sec_has_written_its_index():
    # SEC writes a day's index at about 22:00 New York
    before = dt.datetime(2026, 12, 4, 3, 10, tzinfo=dt.timezone.utc)          # 22:10 on 3 December in New York
    after = dt.datetime(2026, 12, 4, 3, 15, tzinfo=dt.timezone.utc)           # 22:15
    assert capture.days_to_run("sec_8k", {}, capture.capture_today(before)) == [dt.date(2026, 12, 2)]
    assert capture.days_to_run("sec_8k", {}, capture.capture_today(after)) == [dt.date(2026, 12, 3)]
    summer = dt.datetime(2026, 7, 7, 2, 20, tzinfo=dt.timezone.utc)           # 22:20 on 6 July (EDT)
    assert capture.capture_today(summer) == dt.date(2026, 7, 7)
    # the local machine's 19:30 UTC+3 run is still at midday in New York: unchanged
    laptop = dt.datetime(2026, 12, 4, 16, 30, tzinfo=dt.timezone.utc)
    assert capture.capture_today(laptop) == capture.today_new_york(laptop) == dt.date(2026, 12, 4)


def test_new_documents_become_events_after_a_capture():
    # Found live: capture stored 654 documents and the map showed 0 events,
    # because nothing ran the event build.
    from kaiju.textsources import fedreg
    results = json.loads((FIX / "fedreg" / "2025-04-07.json").read_text())
    results = results.get("results", results)[:5]
    fedreg.ingest(results)
    report = {"federal_register": {"status": "ok", "days": [{"day": "2025-04-07", "status": "ok", "new": 5}]}}
    line = capture.rebuild_events(report)
    assert line and "5 events" in line
    assert textstore.view().execute("SELECT count(*) FROM events").fetchone()[0] == 5
    # Nothing new and a build exists: no rebuild.
    quiet = {"federal_register": {"status": "nothing_due", "days": []}}
    assert capture.rebuild_events(quiet) is None


def test_an_empty_store_gets_a_first_build_without_error():
    assert capture.rebuild_events({}) is not None


def test_module_text_sources_are_registered_and_key_gated_ones_skip_without_a_key():
    for name in ("xbrl_org", "infofin", "edinet", "dart", "companies_house", "ecb_speeches", "bis_speeches",
                 "boe_text", "boc_text", "fed_transcripts", "sec_periodic", "doj_press", "govinfo", "congress",
                 "openfda", "clinicaltrials", "usitc_hts", "usgs_quakes", "wikipedia_events",
                 "regulations", "europarl", "eurlex", "ted", "legislation_uk", "statcan"):
        assert name in capture.JOBS and name in capture.RUNNERS
        assert capture.SOURCE_OF[name] in __import__("kaiju.source_terms", fromlist=["REGISTRY"]).REGISTRY or \
            capture.SOURCE_OF[name] == "fed_text"
    status, info = capture.RUNNERS["edinet"](dt.date(2026, 11, 3), set())
    assert status == "skipped" and "key" in json.dumps(info).lower()


def test_sources_switched_off_by_the_owner_are_not_in_the_nightly():
    for name in capture.OFF_BY_OWNER:
        assert name not in capture.JOBS and name not in capture.RUNNERS


def test_a_partial_day_with_network_errors_stays_queued_and_is_transient():
    import datetime as _d
    calls = []
    def flaky(day, known):
        calls.append(day)
        return "partial", {"new": 410, "listed": 411, "errors": 1,
                           "first_errors": ["0001-26-1: URLError for https://www.sec.gov/x.txt"]}
    rep = capture.run(today=_d.date(2026, 11, 5), jobs=("sec_periodic",), runners={"sec_periodic": flaky})
    st = capture.load_state()["sec_periodic"]
    assert st.get("last_ok") is None                   # the day is not done
    assert rep["sec_periodic"]["status"] == "transient" and len(calls) == 2   # retried once in the run


def test_a_partial_day_with_permanent_errors_moves_on():
    import datetime as _d
    def gone(day, known):
        return "partial", {"new": 5, "errors": 1, "first_errors": ["x: not a 10-K or 10-Q: 10QSB"]}
    capture.run(today=_d.date(2026, 11, 5), jobs=("sec_periodic",), runners={"sec_periodic": gone})
    assert capture.load_state()["sec_periodic"]["last_ok"] == "2026-11-04"


def test_skeleton_rebuilds_only_the_quarters_that_received_documents(tmp_path, monkeypatch):
    import datetime as dt
    from kaiju import capture, skeleton, textstore
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))

    def doc(i, day):
        return {"doc_id": "fedreg:%d" % i, "source": "federal_register", "kind": "Rule", "title": "r",
                "published_at": day + "T15:00:00Z", "meta": {"agencies": ["Treasury Department"]}}
    textstore.append("documents", [doc(1, "2019-02-01"), doc(2, "2019-05-01")])
    assert capture.rebuild_skeleton(dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc)) is None      # none built yet
    skeleton.build()
    before = {q: open(skeleton.quarter_path(q), "rb").read() for q in skeleton.available_quarters()}
    since = textstore._now()
    assert capture.rebuild_skeleton(since) is None
    textstore.append("documents", [doc(3, "2019-05-02")])
    line = capture.rebuild_skeleton(since)
    assert line.startswith("skeleton: 1 quarters rebuilt (2019Q2)")
    assert open(skeleton.quarter_path("2019Q1"), "rb").read() == before["2019Q1"]
    assert open(skeleton.quarter_path("2019Q2"), "rb").read() != before["2019Q2"]


def test_post_capture_never_fails_capture_runs_unlocked_and_retries_missed_skeleton(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from kaiju import morning, skeleton
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))

    def doc(i, day):
        return {"doc_id": "fedreg:%d" % i, "source": "federal_register", "kind": "Rule", "title": "r",
                "published_at": day + "T15:00:00Z", "meta": {"agencies": ["Treasury Department"]}}

    textstore.append("documents", [doc(1, "2019-02-01")])
    skeleton.build()
    lock_state = {"held": False}

    @contextmanager
    def tracked_lock():
        lock_state["held"] = True
        try:
            yield
        finally:
            lock_state["held"] = False

    monkeypatch.setattr(textstore, "writer_lock", tracked_lock)
    monkeypatch.setattr(capture, "rebuild_events", lambda rep: None)

    # Night 1: capture adds a doc in 2019Q2; skeleton fails AND morning fails; lock must NOT be held; exit code MUST be 0.
    held_during = {}
    def night1_run():
        textstore.append("documents", [doc(2, "2019-05-02")])
        return {"federal_register": {"status": "ok", "days": [{"day": "2019-05-02", "status": "ok", "new": 1}]}}
    real_build = skeleton.build
    def boom_skeleton(quarters=None):
        held_during["skeleton"] = lock_state["held"]
        raise RuntimeError("skeleton boom")
    def boom_morning(day=None, problems=(), night=None):
        held_during["morning"] = lock_state["held"]
        raise RuntimeError("morning boom")

    monkeypatch.setattr(capture, "run", night1_run)
    monkeypatch.setattr(skeleton, "build", boom_skeleton)
    monkeypatch.setattr(morning, "build", boom_morning)
    assert capture.main() == 0
    assert held_during == {"skeleton": False, "morning": False}
    assert "2019Q2" not in skeleton.available_quarters()

    # Night 2: no new docs captured, skeleton works -> missed 2019Q2 from Night 1 MUST be rebuilt!
    monkeypatch.setattr(capture, "run", lambda: {"federal_register": {"status": "nothing_due", "days": []}})
    monkeypatch.setattr(skeleton, "build", real_build)
    monkeypatch.setattr(morning, "build", lambda day=None, problems=(): ("/tmp/x", "morning ok"))
    assert capture.main() == 0
    assert "2019Q2" in skeleton.available_quarters()
