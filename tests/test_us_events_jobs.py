"""The daily `job_<name>(day, known)` entry points of the us-events text sources, driven with the real-response
fixtures of their own test files. Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import spine
from kaiju.textsources import clinicaltrials, openfda, usgs_quakes, usitc_hts, wikipedia_events

FX = pathlib.Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


IX = spine.Index(spine.institution_rows())


def test_job_openfda():
    fix = json.loads((FX / "openfda" / "enforcement_trim.json").read_text())
    fetch = lambda url: {"meta": {"results": {"total": 3}}, "results": fix[url.split("/")[3]]["results"]}   # fixture is trimmed to 3 of 67
    status, info = openfda.job_openfda(dt.date(2020, 3, 11), set(), fetch=fetch, index=IX)
    assert status == "ok" and info["new"] == 9 and info["errors"] == 0


def test_job_clinicaltrials():
    fix = json.loads((FX / "clinicaltrials" / "studies_trim.json").read_text())

    def fetch(url):
        k = "results" if "AREA%5BResultsFirstPostDate" in url else "registered"
        return {"totalCount": len(fix[k]["studies"]), "studies": fix[k]["studies"]}
    status, info = clinicaltrials.job_clinicaltrials(dt.date(2020, 3, 16), set(), fetch=fetch, index=IX)
    assert status == "ok" and info["new"] == 8


def test_job_usitc_hts():
    lst = json.loads((FX / "usitc_hts" / "releaselist_trim.json").read_text())
    status, info = usitc_hts.job_usitc_hts(dt.date(2026, 10, 30), set(), fetch=lambda u: lst, index=IX)
    assert status == "ok" and info["new"] == 1


def test_job_usgs_waits_for_the_24_hour_lag():
    feats = json.loads((FX / "usgs_quakes" / "events_trim.json").read_text())
    status, info = usgs_quakes.job_usgs_quakes(dt.date(2011, 3, 12), set(), fetch=lambda u: feats)
    assert status == "ok" and info["new"] == 7          # all seven fixture events are long past their lag
    assert info["seen"] == 7


def test_job_wikipedia_events_takes_the_page_two_days_back():
    page = json.loads((FX / "wikipedia_events" / "day_2020-03-16.json").read_text())
    urls = []

    def fetch(url):
        urls.append(url)
        return page
    status, info = wikipedia_events.job_wikipedia_events(dt.date(2020, 3, 18), set(), fetch=fetch)
    assert status == "ok" and info["pages"] == 1 and info["new"] >= 30
    assert "2020+March+16" in urls[0]
