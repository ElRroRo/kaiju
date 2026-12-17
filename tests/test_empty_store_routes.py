"""A new install, before its first download, gets an answer from every screen's data route, never a 500."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests import _tmproot  # noqa: E402

ROUTES = ["/api/health", "/api/retired", "/api/calendar", "/api/entity/country:USA", "/api/entities/dense",
          "/api/daygraph?day=2024-03-13", "/api/map", "/api/quarters", "/api/scan", "/api/series", "/api/geo",
          "/api/connectedness", "/api/pending", "/api/canvas", "/api/readers/status", "/api/mornings"]


@pytest.fixture
def empty(tmp_path, monkeypatch):
    root = str(tmp_path / "data")
    _tmproot.use(root)
    monkeypatch.setenv("KAIJU_DATA", root)
    monkeypatch.setenv("KAIJU_READERS", "off")
    from kaiju import filing_text
    monkeypatch.setattr(filing_text, "remote", lambda: None)         # a public install: no quarter files to fetch
    from kaiju import server
    from fastapi.testclient import TestClient
    return TestClient(server.app, raise_server_exceptions=False)


@pytest.mark.parametrize("route", ROUTES)
def test_no_route_fails_on_an_empty_store(empty, route):
    r = empty.get(route)
    assert r.status_code != 500, (route, r.text[:300])


def test_with_no_remote_a_missing_quarter_is_not_downloaded(tmp_path, monkeypatch):
    import subprocess
    from kaiju import filing_text
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(filing_text, "remote", lambda: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no download")))
    assert filing_text.quarter_file("2023Q1") is None


def test_a_day_with_no_filing_text_says_so(monkeypatch):
    import datetime as dt
    from kaiju import filing_text, laya8k
    monkeypatch.setattr(laya8k, "checkpoint", lambda: "cp")
    monkeypatch.setattr(laya8k, "_load", lambda day, cp: {})
    monkeypatch.setattr(filing_text, "texts", lambda rows, **kw: ({}, [r["doc_id"] for r in rows]))
    sc, why = laya8k.read_day(dt.date(2023, 3, 13), [{"doc_id": "8k:1"}], fetch=False)
    assert sc is None and "filing text" in why


def test_a_failed_day_reader_leaves_the_date_page_its_day(empty, monkeypatch):
    from kaiju import worker, dayreader
    seen = {}
    monkeypatch.setattr(worker, "reader", lambda d, a=None: (_ for _ in ()).throw(RuntimeError("boom")))
    real = dayreader.lines

    def spy(d, as_of=None, found=None, reader=None):
        seen["reader"] = reader
        return real(d, as_of=as_of, found=found, reader=reader)
    monkeypatch.setattr(dayreader, "lines", spy)
    r = empty.get("/api/daygraph?day=2024-03-13")
    assert r.status_code != 500, r.text[:300]
    assert "reader" in seen and "boom" in seen["reader"]["read_note"]     # the fallback was used, not skipped


def test_the_sec_contact_applies_without_a_restart(monkeypatch):
    from kaiju import net, settings
    monkeypatch.setattr(settings, "contact", lambda: None)
    assert net.UA == "kaiju (macro research)"
    monkeypatch.setattr(settings, "contact", lambda: "someone@example.org")
    assert "someone@example.org" in net.UA and "someone@example.org" in net._user_agent()


def test_the_company_list_asks_for_a_contact_first(monkeypatch):
    from kaiju import companies, settings, spine
    monkeypatch.setattr(settings, "contact", lambda: None)
    monkeypatch.setattr(spine, "fetch_company_tickers", lambda: (_ for _ in ()).throw(AssertionError("no SEC call")))
    with pytest.raises(RuntimeError, match="contact"):
        companies.refresh()
