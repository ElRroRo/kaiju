"""Explain what moved: baseline ranking, rewind-honest.

Pure ASCII by project convention.
"""

import datetime as dt

import pytest

from kaiju import eventbuild, explain, spine, textstore


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    spine.save(spine.institution_rows())
    textstore.append("documents", [
        {"doc_id": "fed:monetary20251029a", "source": "fed_text", "kind": "fomc_statement",
         "published_at": "2025-10-29T18:00:00Z", "title": "Federal Reserve issues FOMC statement: rate cut",
         "meta": {"key_date": "2025-10-29"}, "url": "https://www.federalreserve.gov/x"},
        {"doc_id": "fed:fomcminutes20251029", "source": "fed_text", "kind": "fomc_minutes",
         "published_at": "2025-11-20T04:59:59Z", "title": "Minutes", "meta": {"key_date": "2025-10-29"}}])
    eventbuild.build()


def test_rate_move_is_explained_by_the_fomc_decision():
    r = explain.explain("Secured Overnight Financing Rate (SOFR)", dt.date(2025, 10, 30), countries=["US"])
    top = r["events"][0]
    assert top["event_id"] == "E:fomc:2025-10-29" and top["why"]["place"] == 1.0 and top["why"]["kind"] == 1.0
    assert r["causal_only"] is True


def test_rewind_does_not_see_documents_published_after_the_lag():
    r = explain.explain("SOFR", dt.date(2025, 10, 30), countries=["US"], lag_days=3)
    ev = r["events"][0]
    assert ev["n_mentions"] == 1                    # the minutes (Nov 20) are not visible
    assert all("fomcminutes" not in m["url"] if m["url"] else True for m in ev["evidence"])


def test_unrelated_series_gets_nothing_from_the_fed_event():
    r = explain.explain("Feed maize, Bordeaux", dt.date(2025, 10, 30), countries=["FR"])
    assert r["events"] == [] or r["events"][0]["why"]["place"] == 0.0


def test_rewind_cap_never_looks_past_the_session_date():
    r = explain.explain("SOFR", dt.date(2025, 10, 29), countries=["US"], lag_days=30, as_of_cap=dt.date(2025, 10, 28))
    assert r["events"] == []                         # the statement (Oct 29, 18:00 UTC) was not public on Oct 28


def test_events_search_and_event_detail():
    found = explain.events(q="FOMC statement")
    assert any(e["event_id"] == "E:fomc:2025-10-29" for e in found["events"])
    e = explain.event("E:fomc:2025-10-29")
    assert e["mentions"][0]["source"] == "fed_text" and e["mentions"][0]["extractor"] == "rule:document"
    assert explain.event("E:none") is None


def test_tied_scores_come_back_in_a_fixed_order(monkeypatch, tmp_path):
    """Most scores tie; the order of tied events must not depend on the order rows arrive in."""
    import datetime as _d
    for order in (range(12), reversed(range(12))):
        root = tmp_path / ("a%d" % len(list(tmp_path.iterdir())))
        root.mkdir()
        monkeypatch.setenv("KAIJU_DATA", str(root))
        for i in order:
            textstore.append("documents", [{"doc_id": "gdelt:x%02d" % i, "source": "federal_register", "kind": "Rule",
                                            "title": "Bank capital rule %02d" % i, "entity_ids": [],
                                            "published_at": _d.datetime(2019, 5, 6, 15, tzinfo=_d.timezone.utc), "meta": {}}])
        eventbuild.build()
        got = [e["event_id"] for e in explain.events(start="2019-05-01", end="2019-05-10", limit=5)["events"]]
        assert got == ["E:gdelt:x%02d" % i for i in range(5)]
        ids = [e["event_id"] for e in explain.explain("Bank capital", "2019-05-07")["events"]]
        assert ids == sorted(ids) and len(ids) == 10
