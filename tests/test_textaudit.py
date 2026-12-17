"""The text-store audit: time rules and integrity, on temporary stores only.

Pure ASCII by project convention.
"""

import datetime as dt
import gzip
import importlib.util
import os

import pytest

from kaiju import textaudit, textstore as ts

UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    yield tmp_path


def T(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=UTC)


def classes(source, doc_id, published, recorded, meta):
    return {c for c, _ in textaudit.check_document(source, doc_id, T(published), T(recorded), meta,
                                                   now=T("2026-01-01T00:00:00"))}


def test_clean_end_of_day_page_passes():
    # ECB: a date-only speech is public at the END of that day in Frankfurt (22:59:59 UTC in winter).
    assert classes("ecb_speeches", "ecb:a", "2020-02-05T22:59:59", "2026-01-01T00:00:00", {"date": "2020-02-05"}) == set()


def test_published_before_its_stated_day_is_hard_early():
    got = classes("ecb_speeches", "ecb:a", "2020-02-04T22:59:59", "2026-01-01T00:00:00", {"date": "2020-02-05"})
    assert "early_vs_date" in got


def test_published_inside_stated_day_breaks_only_the_end_of_day_rule():
    got = classes("ecb_speeches", "ecb:a", "2020-02-05T12:00:00", "2026-01-01T00:00:00", {"date": "2020-02-05"})
    assert got == {"rule_date"}


def test_shifted_rule_cbs_is_end_of_next_day_utc():
    ok = classes("cbs_speeches", "cbs:a", "2011-05-21T23:59:59", "2026-01-01T00:00:00", {"speech_date": "2011-05-20"})
    assert ok == set()
    soft = classes("cbs_speeches", "cbs:a", "2011-05-20T23:59:59", "2026-01-01T00:00:00", {"speech_date": "2011-05-20"})
    assert soft == {"rule_speech_date"}
    hard = classes("cbs_speeches", "cbs:a", "2011-05-19T23:59:59", "2026-01-01T00:00:00", {"speech_date": "2011-05-20"})
    assert hard == {"early_vs_speech_date"}


def test_instant_rule_and_sec_acceptance():
    meta = {"accepted_local": "2020-05-07T16:57:21-04:00", "time_basis": "acceptance"}
    assert classes("sec_8k", "sec:0000002178-20-000059", "2020-05-07T20:57:21", "2026-01-01T00:00:00", meta) == set()
    got = classes("sec_8k", "sec:0000002178-20-000059", "2020-05-07T20:00:00", "2026-01-01T00:00:00", meta)
    assert {"early_vs_accepted_local", "acceptance_not_equal"} <= got


def test_sec_index_day_does_not_use_the_header_date():
    # Under index_day the header's accepted_local is a later reprocessing date: not a stated time.
    meta = {"accepted_local": "2001-02-07T23:59:59-05:00", "time_basis": "index_day"}
    assert classes("sec_8k", "sec:0000950117-01-000218", "2001-02-06T04:59:59", "2026-01-01T00:00:00", meta) == set()


def test_sec_accession_year():
    meta = {"time_basis": "index_day"}
    assert "late_vs_accession_year" in classes("sec_8k", "sec:0000897101-00-001136", "2001-02-22T04:59:59", "2026-01-01T00:00:00", meta)
    assert "early_vs_accession_year" in classes("sec_8k", "sec:0000897101-05-001136", "2004-02-22T04:59:59", "2026-01-01T00:00:00", meta)


def test_before_source_start_and_after_recorded():
    got = classes("doj_press", "doj:a", "2008-12-31T04:59:59", "2026-01-01T00:00:00", {})
    assert got == {"before_source_start"}
    assert classes("fed_text", "fed:a", "2020-01-02T00:00:00", "2020-01-01T00:00:00", {}) == {"after_recorded"}


def test_end_of_day_published_ahead_of_same_day_fetch_is_benign():
    got = classes("federal_register", "fedreg:a", "2025-11-04T04:59:59", "2025-11-03T22:45:15", {})
    assert got == {"after_recorded_end_of_day_same_day"}


def test_usgs_origin_plus_day_and_gdelt_file_stamp():
    assert classes("usgs_quakes", "usgs:a", "2022-03-03T12:52:07", "2026-01-01T00:00:00", {"origin_time": "2022-03-02T12:52:07+00:00"}) == set()
    assert "early_vs_origin_time" in classes("usgs_quakes", "usgs:a", "2022-03-02T10:00:00", "2026-01-01T00:00:00",
                                             {"origin_time": "2022-03-02T12:52:07+00:00"})
    assert "early_vs_file_stamp" in classes("gdelt", "gdelt:20200311190000-84", "2020-03-11T18:00:00", "2026-01-01T00:00:00", {})


def test_unparseable_stated_date_is_reported_not_raised():
    assert "unparseable_date" in classes("ecb_speeches", "ecb:a", "2020-02-05T22:59:59", "2026-01-01T00:00:00", {"date": "n/a"})


def _doc(doc_id, source="ecb_speeches", title="t", pub="2020-02-05T22:59:59", rec="2026-01-01T00:00:00", meta=None, raw_kept=False):
    return {"doc_id": doc_id, "source": source, "kind": "k", "url": "u", "title": title, "published_at": T(pub),
            "recorded_at": T(rec), "entity_ids": [], "language": "en", "chars": 1, "content_hash": "h",
            "raw_kept": raw_kept, "meta": meta or {"date": pub[:10]}}


def _mention(doc, mid=None, what=None):
    return {"mention_id": mid or doc["doc_id"] + "#doc", "doc_id": doc["doc_id"], "source": doc["source"],
            "published_at": doc["published_at"], "recorded_at": doc["recorded_at"], "what": what or doc["title"],
            "event_type": "x", "extractor": "rule:document"}


def test_time_audit_on_a_temp_store_counts_by_source():
    good, bad = _doc("ecb:good"), _doc("ecb:bad", pub="2020-02-04T22:59:59", meta={"date": "2020-02-05"})
    ts.append("documents", [good, bad])
    ts.append("mentions", [_mention(good), dict(_mention(bad), published_at=T("2020-02-04T23:00:00"))])
    res = textaudit.time_audit(now=T("2026-06-01T00:00:00"))
    c = res["ecb_speeches"]["classes"]
    assert res["ecb_speeches"]["documents"] == 2
    assert c["early_vs_date"]["count"] == 1 and c["early_vs_date"]["examples"][0]["doc_id"] == "ecb:bad"
    assert "mention_time_differs" not in c or c["mention_time_differs"]["count"] == 1


def test_integrity_duplicates_ties_orphans_and_cache(tmp_store):
    a = _doc("sec:0000000001-20-000001", source="sec_8k", pub="2020-05-07T20:57:21",
             meta={"time_basis": "acceptance", "accepted_local": "2020-05-07T16:57:21-04:00"}, raw_kept=True)
    a2 = dict(a, recorded_at=T("2026-02-01T00:00:00"))                 # a re-run: resolved by the view
    t1, t2 = _doc("doj:x", source="doj_press", title="English", pub="2020-02-05T04:59:59"), _doc("doj:x", source="doj_press", title="Chinese", pub="2020-02-05T04:59:59")
    orphan = _doc("ecb:nomention")
    ts.append("documents", [a, a2, t1, t2, orphan])
    ts.append("mentions", [_mention(a), _mention(a2), _mention(t1)])
    ts.append("mentions", [dict(_mention(a), mention_id="gone#doc", doc_id="missing:doc")])
    os.makedirs(os.path.join(str(tmp_store), "text", "cache", "sec"))
    with gzip.open(os.path.join(str(tmp_store), "text", "cache", "sec", "stray.txt.gz"), "wt") as f:
        f.write("x")
    res = textaudit.integrity(examples=3)
    dc = res["duplicates"]["document_classes"]
    assert dc["sec_8k"]["same_thing"]["ids"] == 1
    assert dc["doj_press"]["tie_unresolved"]["ids"] == 1 or dc["doj_press"].get("id_collision", {}).get("ids") == 1
    assert ("ecb_speeches", 1) in [tuple(x) for x in res["orphans"]["documents_without_mention"]]
    assert ("sec_8k", 1) not in [tuple(x) for x in res["orphans"]["documents_without_mention"]]
    assert res["cache"]["sec"]["files_without_document"] == 1
    assert res["cache"]["sec"]["raw_kept_without_file"] == 1            # the document claims a file that is not there


def _load(name):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "tools", name + ".py")
    if not os.path.isfile(path):                  # the public copy leaves the one-off repair tools out
        pytest.skip("tools/%s.py is not in this copy" % name)
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_fix_id_collisions_plan_keeps_english_and_splits_others():
    fx = _load("fix_id_collisions")
    en, zh = _doc("doj:x", source="doj_press", title="English title", pub="2020-02-05T04:59:59"), _doc("doj:x", source="doj_press", title="中文", pub="2020-02-05T04:59:59")
    g1, g2 = _doc("gdelt:2020-1", source="gdelt", title="Headline A", pub="2020-03-11T19:00:00", meta={}), _doc("gdelt:2020-1", source="gdelt", title="Headline B", pub="2020-03-11T19:00:00", meta={})
    ts.append("documents", [en, zh, g1, g2])
    ts.append("mentions", [_mention(en), _mention(zh), _mention(g1), _mention(g2)])
    docs, ments, summary = fx.plan(ts.view())
    ids = sorted(d["doc_id"] for d in docs)
    assert ids == ["doj:x", "gdelt:2020-1", "gdelt:2020-1~2"]       # translation left out, collision split
    assert [d["title"] for d in docs if d["doc_id"] == "doj:x"] == ["English title"]
    assert sorted(m["mention_id"] for m in ments) == ["doj:x#doc", "gdelt:2020-1#doc", "gdelt:2020-1~2#doc"]
    assert summary["doj_press:translation_left_out"] == 1


def test_fix_text_times_moves_only_genuine_late_publication():
    fx = _load("fix_text_times")

    def uk(i, made, feed, pub):
        return _doc("legislation_uk:" + i, source="legislation_uk", pub=pub,
                    meta={"made": made, "made_basis": "creation_date", "feed_published": feed})
    real = uk("a", "2020-05-13", "2020-06-04T00:00:00+00:00", "2020-05-13T22:59:59")
    bulk = uk("b", "2008-08-28", "2010-10-15T00:00:00+00:00", "2008-08-28T22:59:59")
    fine = uk("c", "2020-05-13", "2020-05-14T00:00:00+00:00", "2020-05-14T00:00:00")
    ts.append("documents", [real, bulk, fine])
    ts.append("mentions", [_mention(real), _mention(bulk), _mention(fine)])
    docs, ments = fx.plan(ts.view())
    assert [d["doc_id"] for d in docs] == ["legislation_uk:a"]
    assert docs[0]["published_at"] == T("2020-06-04T00:00:00") and ments[0]["published_at"] == docs[0]["published_at"]
