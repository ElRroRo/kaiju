import datetime as dt
import hashlib
import json
import os
import subprocess
import sys

from kaiju import skeleton, textstore


def _doc(doc_id, source, kind, published_at, recorded_at, meta, entity_ids=None):
    return {
        "doc_id": doc_id,
        "source": source,
        "kind": kind,
        "url": "https://example.test/" + doc_id,
        "title": doc_id,
        "published_at": published_at,
        "recorded_at": recorded_at,
        "entity_ids": entity_ids or [],
        "language": "en",
        "chars": 10,
        "content_hash": "h-" + doc_id,
        "raw_kept": False,
        "meta": meta,
    }


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(65536)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def test_build_ny_quarter_boundary_and_doc_latest(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    # 2017-07-01T02:00:00Z is 2017-06-30 22:00 EDT -> NY quarter 2017Q2, NOT 2017Q3!
    t0 = dt.datetime(2017, 7, 1, 2, 0, 0, tzinfo=dt.timezone.utc)
    rec1 = dt.datetime(2017, 7, 1, 3, 0, 0, tzinfo=dt.timezone.utc)
    rec2 = dt.datetime(2017, 7, 2, 3, 0, 0, tzinfo=dt.timezone.utc)

    # First version has item 7.01; later recorded_at supersedes it with 2.02 + 9.01.
    textstore.append("documents", [
        _doc("sec:1", "sec_8k", "8-K", t0, rec1,
             {"cik": "0000123456", "company": "ACME CORP", "sic": "2834", "items": ["7.01"],
              "time_basis": "acceptance"}, ["cik:123456"]),
    ])
    textstore.append("documents", [
        _doc("sec:1", "sec_8k", "8-K", t0, rec2,
             {"cik": "0000123456", "company": "ACME CORP", "sic": "2834", "items": ["2.02", "9.01"],
              "time_basis": "acceptance"}, ["cik:123456"]),
        _doc("fda:1", "openfda", "recall_food",
             dt.datetime(2017, 7, 1, 16, 0, 0, tzinfo=dt.timezone.utc), rec2,
             {"classification": "Class I", "firm": "Fresh   Farms LLC", "time_basis": "report_date"}),
    ])

    res = skeleton.build()
    assert res["quarters"] == ["2017Q2", "2017Q3"]
    assert res["docs"] == 2
    assert res["rows"] == 2

    q2 = skeleton.read_codes(start_day="2017-04-01", end_day="2017-06-30").to_pylist()
    assert len(q2) == 1
    assert q2[0]["doc_id"] == "sec:1"
    assert q2[0]["code"] == "2.02"
    assert q2[0]["family"] == "results"
    assert q2[0]["cik"] == "123456"
    assert q2[0]["sic"] == "2834"
    assert q2[0]["entity"] == "cik:123456"
    assert q2[0]["ny_day"] == dt.date(2017, 6, 30)
    assert q2[0]["catalogue_version"] == "1"

    q3 = skeleton.read_codes(start_day="2017-07-01", end_day="2017-09-30").to_pylist()
    assert len(q3) == 1
    assert q3[0]["code"] == "Class I"
    assert q3[0]["company"] == "Fresh Farms LLC"


def test_byte_identical_rebuild(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    rec = dt.datetime(2017, 5, 10, 0, 0, 0, tzinfo=dt.timezone.utc)
    docs = [
        _doc("sec:b", "sec_8k", "8-K", dt.datetime(2017, 5, 2, 15, 0, tzinfo=dt.timezone.utc), rec,
             {"cik": "2", "company": "BETA", "sic": "6021", "items": ["8.01", "1.01"]}),
        _doc("sec:a", "sec_8k", "8-K", dt.datetime(2017, 5, 2, 14, 0, tzinfo=dt.timezone.utc), rec,
             {"cik": "1", "company": "ALPHA", "sic": "6021", "items": ["1.03"]}),
    ]
    textstore.append("documents", docs)
    skeleton.build(quarters=["2017Q2"])
    h1_codes = _sha256(skeleton.quarter_path("2017Q2"))
    h1_cube = _sha256(skeleton.cube_path("2017Q2"))

    # Rebuild again and also after appending the same docs in reverse order.
    skeleton.build(quarters=["2017Q2"])
    assert _sha256(skeleton.quarter_path("2017Q2")) == h1_codes
    assert _sha256(skeleton.cube_path("2017Q2")) == h1_cube

    textstore.append("documents", list(reversed(docs)))
    skeleton.build(quarters=["2017Q2"])
    assert _sha256(skeleton.quarter_path("2017Q2")) == h1_codes
    assert _sha256(skeleton.cube_path("2017Q2")) == h1_cube


def test_touched_includes_old_and_new_quarter_on_redate(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    r1 = dt.datetime(2017, 5, 1, 0, 0, tzinfo=dt.timezone.utc)
    r2 = dt.datetime(2017, 8, 1, 0, 0, tzinfo=dt.timezone.utc)
    textstore.append("documents", [
        _doc("sec:redate", "sec_8k", "8-K",
             dt.datetime(2017, 6, 30, 18, 0, tzinfo=dt.timezone.utc), r1,
             {"cik": "10", "company": "MOVE INC", "sic": "7370", "items": ["7.01"]}),
    ])
    skeleton.build()
    assert len(skeleton.read_codes(start_day="2017-04-01", end_day="2017-06-30")) == 1

    # Later version re-dates the document into 2017Q3.
    textstore.append("documents", [
        _doc("sec:redate", "sec_8k", "8-K",
             dt.datetime(2017, 7, 3, 18, 0, tzinfo=dt.timezone.utc), r2,
             {"cik": "10", "company": "MOVE INC", "sic": "7370", "items": ["7.01"]}),
    ])
    qs = skeleton.touched(dt.datetime(2017, 6, 1, 0, 0, tzinfo=dt.timezone.utc))
    assert qs == ["2017Q2", "2017Q3"]
    skeleton.build(quarters=qs)
    assert len(skeleton.read_codes(start_day="2017-04-01", end_day="2017-06-30")) == 0
    assert len(skeleton.read_codes(start_day="2017-07-01", end_day="2017-09-30")) == 1


def test_replay_published_at_strictly_bounded(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    rec = dt.datetime(2017, 5, 10, 0, 0, tzinfo=dt.timezone.utc)
    t_before = dt.datetime(2017, 5, 5, 14, 0, 0, tzinfo=dt.timezone.utc)
    t_after = dt.datetime(2017, 5, 5, 14, 1, 0, tzinfo=dt.timezone.utc)
    textstore.append("documents", [
        _doc("sec:early", "sec_8k", "8-K", t_before, rec, {"cik": "1", "company": "A", "sic": "2834", "items": ["7.01"]}),
        _doc("sec:late", "sec_8k", "8-K", t_after, rec, {"cik": "2", "company": "B", "sic": "2834", "items": ["7.01"]}),
    ])
    skeleton.build()
    got = skeleton.read_codes(start_day="2017-05-01", end_day="2017-05-10", as_of=t_before).to_pylist()
    assert [r["doc_id"] for r in got] == ["sec:early"]
    got2 = skeleton.read_codes(start_day="2017-05-01", end_day="2017-05-10", as_of=t_after).to_pylist()
    assert [r["doc_id"] for r in got2] == ["sec:early", "sec:late"]


def test_cli_build_and_status(tmp_path):
    env = dict(os.environ, KAIJU_DATA=str(tmp_path))
    rec = dt.datetime(2017, 5, 10, 0, 0, tzinfo=dt.timezone.utc)
    old = os.environ.get("KAIJU_DATA")
    os.environ["KAIJU_DATA"] = str(tmp_path)
    try:
        textstore.append("documents", [
            _doc("sec:cli", "sec_8k", "8-K", dt.datetime(2017, 5, 3, 15, 0, tzinfo=dt.timezone.utc), rec,
                 {"cik": "1", "company": "CLI CO", "sic": "7372", "items": ["2.02"]}),
        ])
    finally:
        if old is None:
            os.environ.pop("KAIJU_DATA", None)
        else:
            os.environ["KAIJU_DATA"] = old

    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p1 = subprocess.run([sys.executable, "-m", "kaiju.skeleton", "build"],
                        cwd=repo, env=env, capture_output=True, text=True, check=True)
    out1 = json.loads(p1.stdout)
    assert out1["quarters"] == ["2017Q2"]
    assert out1["rows"] == 1

    p2 = subprocess.run([sys.executable, "-m", "kaiju.skeleton", "status"],
                        cwd=repo, env=env, capture_output=True, text=True, check=True)
    out2 = json.loads(p2.stdout)
    assert out2["quarters"] == 1
    assert out2["rows"] == 1
    assert out2["catalogue_versions"] == ["1"]
