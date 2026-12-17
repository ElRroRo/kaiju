"""Slice 2 tests: no duplicate moves, dayreader press cache + memoised reference,
smallgroup disk cache, stories 100k-window prefilter parity, open-quarter stale load.

Pure ASCII by project convention.
"""
import collections
import datetime as dt
import json
import os
import time

import pyarrow as pa
import pyarrow.parquet as pq
from fastapi.testclient import TestClient

from kaiju import (
    answer,
    capture,
    contrast,
    daygraph,
    dayreader,
    filing_text,
    moves,
    quarter,
    server,
    skeleton,
    smallgroup,
    stories,
    textstore,
    worker,
)


def _close_num(a, b, rel=1e-9):
    if a == b:
        return True
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= rel * max(1.0, abs(a), abs(b))
    return False


def _assert_parity(got, ref, path="root"):
    """Owner parity rule: floats within relative 1e-9; every displayed number, ranking, and flag identical."""
    assert type(got) is type(ref), "%s: type %r != %r" % (path, type(got), type(ref))
    if isinstance(ref, dict):
        assert list(got.keys()) == list(ref.keys()), "%s keys: %r != %r" % (path, list(got), list(ref))
        for k in ref:
            _assert_parity(got[k], ref[k], "%s.%s" % (path, k))
    elif isinstance(ref, list):
        assert len(got) == len(ref), "%s len: %d != %d" % (path, len(got), len(ref))
        for i, (g, r) in enumerate(zip(got, ref)):
            _assert_parity(g, r, "%s[%d]" % (path, i))
    elif isinstance(ref, float):
        assert _close_num(got, ref), "%s: %r != %r" % (path, got, ref)
    else:
        assert got == ref, "%s: %r != %r" % (path, got, ref)


def test_answer_cached_include_moves_and_daygraph_single_moves_call(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    answer._CACHE.clear()
    day = dt.date(2018, 5, 16)
    ans_calls = []
    mv_calls = []

    def fake_answer(d, as_of=None, top=5, **kw):
        ans_calls.append(d)
        return {
            "day": d.isoformat(),
            "as_of": (as_of or answer.end_of_day(d)).isoformat(),
            "significant": False,
            "stories": [{"members": [{"what": "rare", "doc_id": "sec:1", "company": "OWENS",
                                      "kind": "exit_costs", "about": {"url": "u1", "quotes": []}}]}],
        }

    def fake_moves(d, as_of=None, top=12, **kw):
        mv_calls.append((d, top))
        return {"day": d.isoformat(), "moves": [
            {"series_id": 7, "title": "Materials Select Sector SPDR, close (Yahoo, XLB)",
             "z": -3.1, "significant": True}], "looked_at": 90, "significant": 1}

    from kaiju import coverage, ff49, readings, wholemap
    monkeypatch.setattr(coverage, "refuse", lambda d: None)
    monkeypatch.setattr(coverage, "gaps_on", lambda d: [])
    monkeypatch.setattr(readings, "attach", lambda out: None)
    monkeypatch.setattr(answer, "answer", fake_answer)
    monkeypatch.setattr(moves, "moves", fake_moves)
    monkeypatch.setattr(worker, "reader", lambda d, x=None: {
        "stories": [], "releases": [{"doc_id": "treasury:9", "source": "treasury_press",
                                     "title": "Treasury sanctions", "url": "u2"}],
        "units": {"sec_8k": 3},
    })
    monkeypatch.setattr(dayreader, "lines", lambda d, as_of=None, found=None, reader=None: {
        "day": d.isoformat(),
        "lines": [dict(reader["releases"][0], line="release"), dict(found["stories"][0], line="rare")],
        "answer": found, "reader": reader,
    })
    monkeypatch.setattr(daygraph, "who", lambda ids: {"sec:1": [("812074", "OWENS", "3221")]})
    monkeypatch.setattr(ff49, "day", lambda d: None)
    monkeypatch.setattr(wholemap, "overlay", lambda *a, **k: {"industries": {}, "funds": {}, "countries": []})

    # /api/daygraph should compute moves.moves ONCE (for top=5000), not inside answer.cached
    r = TestClient(server.app).get("/api/daygraph?day=2018-05-16")
    assert r.status_code == 200
    assert len(ans_calls) == 1
    assert mv_calls == [(day, 5000)]

    # Calling answer.cached with include_moves=True later reuses cached answer and populates moves lazily
    out = answer.cached(day, top=20, include_moves=True)
    assert len(ans_calls) == 1
    assert len(mv_calls) == 2 and mv_calls[-1] == (day, 12)
    assert out["moves"]["day"] == "2018-05-16"


def test_dayreader_reference_memoisation_and_invalidation(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    dayreader._REF_CACHE.clear()
    import duckdb
    f = str(tmp_path / "q.parquet")
    duckdb.connect().execute(
        "COPY (SELECT 'a'||i AS accession, 'ok' AS status, "
        "'The Marlowe tariff applies. Item '||i AS text FROM range(6) t(i)) "
        "TO '%s' (FORMAT parquet)" % f.replace("\\", "/")
    )
    monkeypatch.setattr(dayreader.filing_text, "quarter_file", lambda q, fetch=True: f)

    r1 = dayreader.reference("2019Q1")
    r2 = dayreader.reference("2019Q1")
    assert r1 == r2 and r1[0] == 6 and r1[1]["marlowe tariff applies"] == 6
    assert r1 is r2  # served from _REF_CACHE

    # Overwrite parquet with different content -> cache invalidates automatically
    p = os.path.join(dayreader.root(), "2019Q1.parquet")
    pq.write_table(pa.table({
        "phrase": ["new phrase only"],
        "n": pa.array([4], pa.int32()),
        "filings": pa.array([10], pa.int32()),
    }), p)
    r3 = dayreader.reference("2019Q1")
    assert r3[0] == 10 and "new phrase only" in r3[1] and "marlowe tariff applies" not in r3[1]


def test_dayreader_press_month_cache_parity_and_invalidation(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    dayreader._REF_CACHE.clear()
    dayreader._PRESS_VALID_CACHE.clear()

    # Build press docs across 2025-11 .. 2026-03 including exact UTC month boundary timestamps
    docs = []
    idx = 0
    for ym, days in (
        ("2025-11", [10, 20, 30]),
        ("2025-12", [1, 15, 28]),
        ("2026-01", [1, 10, 25]),
        ("2026-02", [5, 14, 28]),
        ("2026-03", [1, 8, 12]),
    ):
        for d in days:
            idx += 1
            ts = "%s-%02dT00:00:00Z" % (ym, d) if d == 1 else "%s-%02dT15:30:00Z" % (ym, d)
            docs.append({
                "doc_id": "fedreg:%d" % idx,
                "source": "federal_register",
                "kind": "Notice",
                "title": "Routine regulatory filing %d" % idx,
                "published_at": ts,
                "meta": {"abstract": "standard compliance paperwork and harborview notice"},
            })
            docs.append({
                "doc_id": "doj:%d" % idx,
                "source": "doj_press",
                "kind": "press_release",
                "title": "Department announces settlement %d" % idx,
                "published_at": ts,
                "meta": {"teaser": "antitrust enforcement action", "components": ["Antitrust Division"]},
            })
    # Add a newer duplicate doc_id to exercise DOC_LATEST deduplication
    docs.append({
        "doc_id": "fedreg:4",
        "source": "federal_register",
        "kind": "Notice",
        "title": "Updated regulatory filing 4",
        "published_at": "2025-12-01T00:00:00Z",
        "recorded_at": dt.datetime(2026, 4, 1, tzinfo=dt.timezone.utc),
        "meta": {"abstract": "revised compliance wording"},
    })
    textstore.append("documents", docs)

    day = dt.date(2026, 3, 20)
    as_of = answer.end_of_day(day)
    lo = answer.end_of_day(dayreader.before(day, 1) - dt.timedelta(days=130))
    hi = answer.end_of_day(dayreader.before(day, dayreader.RECENT_TO))

    cand_keys = {"harborview notice", "compliance paperwork", "antitrust enforcement", "revised compliance wording"}
    multi = {"antitrust enforcement", "regulatory filing"}
    ask = contrast.lookup(cand_keys | multi)

    # Reference: legacy _press scan
    old_docs = dayreader._press(lo, hi, as_of)
    ref_np = collections.Counter()
    ref_dfp = collections.defaultdict(collections.Counter)
    ref_dfnew = collections.defaultdict(collections.Counter)
    for p in old_docs:
        ref_np[p["source"]] += 1
        got = contrast.present(p["text"], ask)
        ref_dfp[p["source"]].update(got & cand_keys)
        ref_dfnew[p["source"]].update(got & multi)

    # New: monthly press-phrase cache (cold build + warm reuse)
    np1, dfp1, dfn1 = dayreader._old_press_counts(lo, hi, as_of, ask, cand_keys, multi)
    np2, dfp2, dfn2 = dayreader._old_press_counts(lo, hi, as_of, ask, cand_keys, multi)
    assert dict(np1) == dict(ref_np)
    assert {k: dict(v) for k, v in dfp1.items()} == {k: dict(v) for k, v in ref_dfp.items()}
    assert {k: dict(v) for k, v in dfn1.items()} == {k: dict(v) for k, v in ref_dfnew.items()}
    assert dict(np2) == dict(ref_np)
    assert os.path.exists(os.path.join(dayreader.root(), "press_2026-01.parquet"))

    # Backfill into 2026-01 -> must auto-invalidate and match updated legacy scan
    time.sleep(0.02)
    textstore.append("documents", [{
        "doc_id": "fedreg:backfill1",
        "source": "federal_register",
        "kind": "Notice",
        "title": "Backfilled harborview notice",
        "published_at": "2026-01-18T12:00:00Z",
        "meta": {"abstract": "harborview notice"},
    }])
    np3, dfp3, dfn3 = dayreader._old_press_counts(lo, hi, as_of, ask, cand_keys, multi)
    assert np3["federal_register"] == ref_np["federal_register"] + 1
    assert dfp3["federal_register"]["harborview notice"] == ref_dfp["federal_register"]["harborview notice"] + 1

    # Appending a doc in 2026-04 must NOT rebuild 2026-01 cache file
    p_jan = os.path.join(dayreader.root(), "press_2026-01.parquet")
    mt_before = os.stat(p_jan).st_mtime_ns
    time.sleep(0.02)
    textstore.append("documents", [{
        "doc_id": "fedreg:apr1",
        "source": "federal_register",
        "kind": "Notice",
        "title": "April notice",
        "published_at": "2026-04-05T12:00:00Z",
        "meta": {},
    }])
    dayreader._old_press_counts(lo, hi, as_of, ask, cand_keys, multi)
    assert os.stat(p_jan).st_mtime_ns == mt_before


def test_smallgroup_disk_cache_hit_invalidation_and_offline_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    day = dt.date(2024, 6, 24)
    st = {
        "what": "phrase", "phrases": ["dealer management system", "cdk global"],
        "by_source": {"sec_8k": 4}, "significant": False, "count": 4, "of": 900,
        "labels": ["CO%d" % i for i in range(4)],
        "doc_ids": ["sec:%d" % i for i in range(4)],
        "quotes": [{"company": "CO0", "quote": "cdk attack halted operations", "doc_id": "sec:0", "url": None}],
    }
    calls = []
    cp_state = {"cp": "laya-v1"}

    class FakeResp:
        def __init__(self, payload):
            self._b = json.dumps(payload).encode()
        def read(self):
            return self._b
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=10):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url.endswith("/health"):
            if cp_state["cp"] is None:
                raise OSError("down")
            return FakeResp({"ready": True, "checkpoint": cp_state["cp"]})
        body = json.loads(req.data.decode())
        calls.append(len(body["items"]))
        return FakeResp({"results": [{"ref": it["ref"], "answers": {"news": {"noul": 0.62}}} for it in body["items"]]})

    from kaiju import readers
    monkeypatch.delenv("KAIJU_READERS_MODE", raising=False)
    monkeypatch.setenv("KAIJU_READER_SG_URL", "http://fake-reader")
    monkeypatch.setattr(readers.urllib.request, "urlopen", fake_urlopen)

    # Cold call scores via HTTP and writes disk cache
    got1, note1 = smallgroup.pick([st], day=day)
    assert got1 is not None and got1["group_p"] == 0.62 and note1 is None
    assert calls == [1]
    assert os.path.exists(smallgroup._path(day))

    # Warm call hits disk cache: zero HTTP /decide_batch calls
    got2, note2 = smallgroup.pick([st], day=day)
    assert got2 == got1 and note2 is None and calls == [1]

    # When Laya is down, complete disk cache still serves without error
    cp_state["cp"] = None
    got3, note3 = smallgroup.pick([st], day=day)
    assert got3 == got1 and note3 is None and calls == [1]

    # When checkpoint changes, cache invalidates and re-scores
    cp_state["cp"] = "laya-v2"
    got4, note4 = smallgroup.pick([st], day=day)
    assert got4 == got1 and note4 is None and calls == [1, 1]


def test_stories_prefilter_keeps_100k_window_and_exact_counts(tmp_path, monkeypatch):
    # Place a phrase past 60,000 chars (inside 100k window, well past 40k)
    pad = "ordinary corporate filing filler. " * 2200  # ~74,800 chars? wait: 4000 words cap!
    # Keep under 4000 words while > 50,000 chars (long non-word whitespace/padding) so contrast.present sees it
    long_gap = (" " * 55000)
    rows = [
        ("a1", 1, "Alpha Corp", "2834", "2023-03-13T12:00:00+00:00",
         "Intro." + long_gap + "Our deposits at Silicon\nValley Bank remain accessible."),
        ("a2", 2, "Beta Bank", "6022", "2023-03-14T12:00:00+00:00",
         "The company's credit facility was expanded."),
        ("a3", 3, "Gamma Inc", "7372", "2022-01-05T12:00:00+00:00",
         "Silicon Valley Bank before window."),  # before lo
        ("a4", 4, "Delta LLC", "6022", "2023-06-15T12:00:00+00:00",
         "Silicon Valley Bank after as_of."),    # after as_of
    ]
    path = tmp_path / "2023Q1.parquet"
    cols = list(zip(*rows))
    pq.write_table(pa.table({
        "accession": cols[0], "cik": cols[1], "company": cols[2], "sic": cols[3],
        "published_at": cols[4], "items": ["[]"] * len(rows), "text": cols[5],
    }), str(path))
    monkeypatch.setattr(filing_text, "quarter_file", lambda q, fetch=True: str(path) if q == "2023Q1" else None)

    out = stories.build(dt.date(2023, 3, 13), ["silicon valley bank", "company's credit"],
                        dt.datetime(2023, 3, 31, tzinfo=dt.timezone.utc))
    assert out["wordings"][0]["filings"] == 1  # found past 55k chars inside 100k window
    assert out["wordings"][1]["filings"] == 1  # apostrophe phrase matched
    assert len(out["filings"]) == 2


def test_open_quarter_served_as_built_through_after_midnight(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    docs = [{"doc_id": "fedreg:2019-02-%02d:%d" % (1 + i % 18, i), "source": "federal_register",
             "kind": "Rule", "title": "r", "published_at": "2019-02-%02dT15:00:00Z" % (1 + i % 18),
             "meta": {"agencies": ["Treasury Department"]}} for i in range(25)]
    textstore.append("documents", docs)
    skeleton.build()

    class EmptyRead:
        @staticmethod
        def catalog(**k):
            return []

    orig_build = quarter.build
    monkeypatch.setattr(capture, "today_new_york", lambda: dt.date(2019, 2, 20))
    monkeypatch.setattr(quarter, "build", lambda q, fetch=True: orig_build(q, fetch=False, read=EmptyRead))
    snap = quarter.get("2019Q1")
    assert not snap["closed"] and snap["to"] == "2019-02-20"

    # Simulate midnight passing in New York -> strict load() returns None, allow_open_stale returns usable snapshot
    monkeypatch.setattr(capture, "today_new_york", lambda: dt.date(2019, 2, 21))
    assert quarter.load("2019Q1") is None
    usable = quarter.load("2019Q1", allow_open_stale=True)
    assert usable is not None and usable["stale"] is True and usable["built_through"] == "2019-02-20"

    # /api/quarter and /api/quarters serve it without rebuilding
    def fail_build(*a, **k):
        raise AssertionError("api_quarter must not rebuild when build=False")
    monkeypatch.setattr(quarter, "build", fail_build)
    client = TestClient(server.app)
    r_list = client.get("/api/quarters").json()
    assert "2019Q1" in r_list["stored"]
    r_one = client.get("/api/quarter?quarter=2019Q1").json()
    assert r_one["stored"] is True and r_one["stale"] is True and r_one["built_through"] == "2019-02-20"

    # Closed quarters remain strictly stamp-checked even with allow_open_stale=True
    monkeypatch.setattr(capture, "today_new_york", lambda: dt.date(2019, 4, 15))
    monkeypatch.setattr(quarter, "build", lambda q, fetch=True: orig_build(q, fetch=False, read=EmptyRead))
    closed = quarter.get("2019Q1", force=True)
    assert closed["closed"] is True
    textstore.append("documents", [{"doc_id": "fedreg:late", "source": "federal_register",
                                    "kind": "Rule", "title": "late", "published_at": "2019-03-10T15:00:00Z",
                                    "meta": {"agencies": ["Treasury Department"]}}])
    skeleton.build(quarters=["2019Q1"])
    assert quarter.load("2019Q1", allow_open_stale=True) is None
