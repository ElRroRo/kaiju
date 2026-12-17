"""Kaiju's own copy of SEC's financial statement data sets (kaiju/fsds.py): which
rows a quarter keeps, the contact rule, the cohort queries reading it, and the
setup screen's handling of it. The zip here is a hand-written fixture in SEC's
real layout (header lines copied from 2026q3.zip), not downloaded data."""

import json
import os
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import cohorts, fsds, settings, setup, store  # noqa: E402

SUB_HEAD = ("adsh\tcik\tname\tsic\tcountryba\tstprba\tcityba\tzipba\tbas1\tbas2\tbaph\tcountryma\tstprma\tcityma"
            "\tzipma\tmas1\tmas2\tcountryinc\tstprinc\tein\tformer\tchanged\tafs\twksi\tfye\tform\tperiod\tfy\tfp"
            "\tfiled\taccepted\tprevrpt\tdetail\tinstance\tnciks\taciks")
NUM_HEAD = "adsh\ttag\tversion\tddate\tqtrs\tuom\tsegments\tcoreg\tvalue\tfootnote"


def _sub(adsh, cik, name, sic, fy, form="10-K"):
    f = dict.fromkeys(SUB_HEAD.split("\t"), "")
    f.update(adsh=adsh, cik=str(cik), name=name, sic=sic, form=form, fy=str(fy), fp="FY", period="%d1231" % fy,
             filed="%d0215" % (fy + 1), accepted="%d-02-15 16:05:00.0" % (fy + 1), prevrpt="0", detail="1",
             nciks="1", fye="1231", wksi="0")
    return "\t".join(f[k] for k in SUB_HEAD.split("\t"))


def _num(adsh, tag, ddate, value, qtrs="4", segments="", coreg=""):
    return "\t".join([adsh, tag, "us-gaap/2024", ddate, qtrs, "USD", segments, coreg, value, ""])


@pytest.fixture
def store_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "statements_warehouse", lambda: "")
    return tmp_path


def _quarter_zip(tmp_path, quarter, subs, nums):
    p = tmp_path / ("%s.zip" % quarter)
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("sub.txt", "\n".join([SUB_HEAD] + subs) + "\n")
        z.writestr("num.txt", "\n".join([NUM_HEAD] + nums) + "\n")
        z.writestr("pre.txt", "unused\n")
    return str(p)


def test_quarter_list_stops_at_the_last_finished_quarter():
    import datetime as dt
    assert fsds.quarter_list("2025q3", today=dt.date(2026, 2, 1)) == ["2025q3", "2025q4"]
    assert fsds.quarter_list("2025q3", today=dt.date(2026, 4, 1)) == ["2025q3", "2025q4", "2026q1"]


def test_convert_keeps_cohort_tags_without_segments(store_dir):
    z = _quarter_zip(store_dir, "2025q1",
                     [_sub("a-1", 11, "ALPHA", "2834", 2024), _sub("a-2", 22, "BETA", "2834", 2024)],
                     [_num("a-1", "Revenues", "20241231", "100.0"),
                      _num("a-1", "Revenues", "20241231", "60.0", segments="ProductOrService=Drugs;"),
                      _num("a-1", "AccountsPayableCurrent", "20241231", "5.0", qtrs="0"),
                      _num("a-2", "Assets", "20241231", "900.0", qtrs="0"),
                      _num("a-2", "NetIncomeLoss", "20241231", "-3.5")])
    n_sub, n_num = fsds.convert(z, "2025q1")
    assert (n_sub, n_num) == (2, 3)            # the segment row and the untracked tag are dropped
    import duckdb
    root = fsds.root()
    rows = duckdb.connect().execute(
        "SELECT adsh, tag, value, qtrs, coreg FROM read_parquet(?) ORDER BY 1, 2",
        [os.path.join(root, "num", "year=2025", "2025q1.parquet")]).fetchall()
    assert rows == [("a-1", "Revenues", 100.0, 4, None), ("a-2", "Assets", 900.0, 0, None),
                    ("a-2", "NetIncomeLoss", -3.5, 4, None)]


def test_cohorts_read_kaijus_own_copy(store_dir):
    assert not cohorts.available()
    assert "python -m kaiju.fsds" in cohorts.cohort_metric("28")["why"]
    subs = [_sub("c-%d" % i, 100 + i, "CO%d" % i, "2834", 2024) for i in range(6)]
    nums = [_num("c-%d" % i, "Revenues", "20241231", str(10.0 * (i + 1))) for i in range(5)]
    fsds.convert(_quarter_zip(store_dir, "2025q1", subs, nums), "2025q1")
    fsds._save_manifest({"2025q1": {"tags": fsds.tags()}})
    out = cohorts.cohort_metric("28", "revenue", start_year=2024)
    assert out["available"] and "held by Kaiju" in out["source"]
    y = out["years"][0]
    assert (y["fiscal_year"], y["filers"], y["reporting"], y["median"]) == (2024, 6, 5, 30.0)
    assert cohorts.firm(103, start_year=2024)["years"][0]["metrics"]["revenue"] == 40.0


def test_download_refuses_without_a_contact(store_dir, monkeypatch):
    monkeypatch.setattr(settings, "contact", lambda: None)
    with pytest.raises(RuntimeError, match="contact"):
        fsds.run()


def test_setup_lists_statements_and_waits_for_a_contact(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PATH", str(tmp_path / "kaiju.local.json"))
    monkeypatch.setattr(settings, "_cache", {"mtime": None, "data": {}})
    monkeypatch.delenv("KAIJU_CONTACT", raising=False)
    rows = {r["id"]: r for r in setup._sources()}
    st = rows["sec_fsds"]
    assert st["on"] and st["needs_contact"] and not setup.ready(st)
    assert rows["sec_13f"]["needs_contact"] and not setup.ready(rows["sec_13f"])
    settings.save({"contact": "someone@example.org"})
    assert setup.ready({r["id"]: r for r in setup._sources()}["sec_fsds"])


def test_parse_statements_reads_the_last_line():
    assert setup.parse_statements("2009q2: ...\nfetched 3, failed 0, held 70\n", "", 0) == \
        {"state": "done", "quarters": 70}
    r = setup.parse_statements("fetched 2, failed 1, held 69\n", "", 1)
    assert r["state"] == "done" and r["quarters"] == 69 and "1 quarters failed" in r["why"]
    r = setup.parse_statements("", "SEC refuses automated requests that do not name a contact (403).", 2)
    assert r["state"] == "failed" and "contact" in r["why"]
