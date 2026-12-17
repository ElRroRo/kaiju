"""Over months (kaiju/stories.py): which phrases a day follows, the weekly table built from 8-K text with Kaiju's own
matcher, the as_of cut, and the route's guard on what it accepts."""

import datetime as dt
import os
import sys

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from kaiju import filing_text, server, stories  # noqa: E402


def test_pick_phrases_takes_significant_groups_whole_then_each_lead():
    wording = [{"phrases": ["banking system"], "significant": False},
               {"phrases": ["silicon valley bank", "bank svb"], "significant": True},
               {"phrases": ["light of recent", "recent industry events"], "significant": False},
               {"phrases": ["bank svb"], "significant": False}]
    assert stories.pick_phrases(wording) == ["silicon valley bank", "bank svb", "banking system", "light of recent"]
    assert stories.pick_phrases(wording, limit=2) == ["silicon valley bank", "bank svb"]


@pytest.fixture
def texts(tmp_path, monkeypatch):
    rows = [  # accession, cik, company, sic, published_at, text
        ("a1", 1, "Biotech One", "2834", "2023-03-13T12:00:00+00:00", "Our cash is held at Silicon\nValley Bank, N.A."),
        ("a2", 2, "Bank Two", "6022", "2023-03-14T12:00:00+00:00", "We have no exposure to silicon valley bank."),
        ("a3", 1, "Biotech One", "2834", "2023-03-20T12:00:00+00:00", "An update on Silicon Valley Bank."),
        ("a4", 3, "Other", "7372", "2023-03-15T12:00:00+00:00", "A silicon wafer from the valley. Bank holiday."),
        ("a5", 2, "Bank Two", "6022", "2023-06-01T12:00:00+00:00", "silicon valley bank, again; and the banking system"),
    ]
    path = tmp_path / "2023Q1.parquet"
    cols = list(zip(*rows))
    pq.write_table(pa.table({"accession": cols[0], "cik": cols[1], "company": cols[2], "sic": cols[3], "published_at": cols[4],
                             "items": ["[]"] * len(rows), "text": cols[5]}), str(path))
    monkeypatch.setattr(filing_text, "quarter_file", lambda q, fetch=True: str(path) if q in ("2023Q1", "2023Q2") else None)
    return path


def test_build_counts_weeks_firsts_and_respects_as_of(texts):
    out = stories.build(dt.date(2023, 3, 13), ["silicon valley bank", "banking system"],
                        dt.datetime(2023, 3, 31, tzinfo=dt.timezone.utc))
    svb = out["wordings"][0]
    w13 = out["weeks"].index("2023-03-13")
    assert svb["counts"][w13] == 2 and svb["counts"][w13 + 1] == 1          # the line break joins, the wafer does not
    assert svb["joins"][w13] == 2 and svb["joins"][w13 + 1] == 0            # Biotech One's second filing is a repeat
    assert svb["companies"] == 2 and svb["filings"] == 3
    assert out["wordings"][1]["filings"] == 0                               # June is past as_of
    assert out["weeks"][-1] <= "2023-03-31"
    assert {f["g"] for f in out["filings"]} == {"Drugs and chemicals", "Banks"}
    assert "2022Q2" in out["missing_quarters"]


def test_route_refuses_anything_but_wording_phrases():
    c = TestClient(server.app)
    assert c.get("/api/stories", params={"day": "2023-03-13", "phrases": "x'); DROP TABLE"}).status_code == 400
    assert c.get("/api/stories", params={"day": "2023-03-13", "phrases": "|".join(["a b"] * 11)}).status_code == 400
