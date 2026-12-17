"""Rule-built events: nested 8-Ks, FOMC meetings joining statement and minutes.

Pure ASCII by project convention.
"""

import pathlib

import pytest

from kaiju import eventbuild, textstore
from kaiju.textsources import edgar

FIX = pathlib.Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_8k_is_an_event_with_item_parts():
    edgar.ingest_submission((FIX / "edgar" / "0001104659-25-090368-trim.txt").read_text())
    r = eventbuild.build()
    con = textstore.view("2025-09-17")
    ev = {e[0]: e[1] for e in con.execute("SELECT event_id, parent_event_id FROM events").fetchall()}
    parent = "E:sec:0001104659-25-090368"
    assert ev[parent] is None and ev[parent + ":shareholder_vote"] == parent
    assert r["build_id"] == con.execute("SELECT build_id FROM meta").fetchone()[0]   # causal: shown in rewind


def test_fomc_meeting_joins_statement_and_later_minutes():
    textstore.append("documents", [
        {"doc_id": "fed:monetary20251029a", "source": "fed_text", "kind": "fomc_statement",
         "published_at": "2025-10-29T18:00:00Z", "title": "FOMC statement", "meta": {"key_date": "2025-10-29"}},
        {"doc_id": "fed:fomcminutes20251029", "source": "fed_text", "kind": "fomc_minutes",
         "published_at": "2025-11-20T04:59:59Z", "title": "Minutes", "meta": {"key_date": "2025-10-29"}}])
    eventbuild.build()
    n = "SELECT n_mentions FROM event_view WHERE event_id = 'E:fomc:2025-10-29'"
    assert textstore.view("2025-11-01").execute(n).fetchone()[0] == 1      # minutes not yet public
    assert textstore.view("2025-11-21").execute(n).fetchone()[0] == 2


def test_documents_without_mentions_from_any_source_become_events():
    import datetime as _d
    textstore.append("documents", [{"doc_id": "sec:0000000000-01-000001", "source": "sec_periodic", "kind": "10-K",
                                    "title": "ACME 10-K for period 20001231",
                                    "published_at": _d.datetime(2001, 3, 30, 21, tzinfo=_d.timezone.utc),
                                    "entity_ids": [], "meta": {"company": "ACME"}}])
    out = eventbuild.build()
    con = textstore.view()
    et = con.execute("SELECT event_type FROM events WHERE event_id = 'E:sec:0000000000-01-000001'").fetchone()
    assert et == ("periodic_report",) and out["doc_mentions_added"] >= 1


def test_8k_without_item_codes_still_becomes_an_event():
    # The 2026-11-05 audit found 3,517 header-only 8-Ks whose only mention was the
    # document-level one: stored, mentioned, and in no event.
    import datetime as _d
    textstore.append("documents", [{"doc_id": "sec:0000000000-20-000001", "source": "sec_8k", "kind": "8-K",
                                    "title": "ACME 8-K (items none)",
                                    "published_at": _d.datetime(2020, 3, 30, 21, tzinfo=_d.timezone.utc),
                                    "entity_ids": [], "meta": {"company": "ACME", "items": [], "header_only": True}}])
    eventbuild.build()
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM events WHERE event_id = 'E:sec:0000000000-20-000001'").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM mentions m WHERE doc_id = 'sec:0000000000-20-000001' "
                       "AND NOT EXISTS (SELECT 1 FROM members x WHERE x.mention_id = m.mention_id)").fetchone()[0] == 0


def _filings(n):
    import datetime as _d
    for i in range(n):
        textstore.append("documents", [{"doc_id": "sec:0000000000-20-%06d" % i, "source": "sec_8k", "kind": "8-K",
                                        "title": "ACME %d 8-K (items none)" % i,
                                        "published_at": _d.datetime(2020, 3, 1 + i, 21, tzinfo=_d.timezone.utc),
                                        "entity_ids": [], "meta": {"company": "ACME"}}])


def test_a_build_that_dies_halfway_is_never_shown_and_is_pruned(monkeypatch):
    """The rows are written in chunks, so a crash leaves some behind: the map must
    keep showing the last whole build, and the next prune must clear the rest."""
    _filings(3)
    good = eventbuild.build()["build_id"]
    monkeypatch.setattr(eventbuild._Out, "CHUNK", 1)
    real, calls = textstore.append, []

    def dies(table, rows):
        calls.append(table)
        if calls.count("members") == 2:
            raise RuntimeError("out of memory")
        return real(table, rows)
    monkeypatch.setattr(textstore, "append", dies)
    with pytest.raises(RuntimeError):
        eventbuild.build()
    monkeypatch.setattr(textstore, "append", real)
    con = textstore.view()
    assert con.execute("SELECT count(DISTINCT build_id) FROM raw_members").fetchone()[0] == 2     # rows were left
    assert con.execute("SELECT build_id FROM meta").fetchone()[0] == good
    assert con.execute("SELECT count(*) FROM events").fetchone()[0] == 3
    dropped = textstore.prune_builds(keep=3)
    con = textstore.view()
    assert len(dropped) == 1 and good not in dropped
    assert con.execute("SELECT DISTINCT build_id FROM raw_members").fetchall() == [(good,)]


def test_chunked_build_gives_the_same_rows(monkeypatch):
    _filings(4)
    edgar.ingest_submission((FIX / "edgar" / "0001104659-25-090368-trim.txt").read_text())
    a = eventbuild.build()
    monkeypatch.setattr(eventbuild._Out, "CHUNK", 1)
    b = eventbuild.build()
    assert (a["events"], a["members"]) == (b["events"], b["members"])
    con = textstore.view()
    q = "SELECT event_id, parent_event_id, title, date_start, event_type FROM raw_events WHERE build_id = ? ORDER BY 1"
    assert con.execute(q, [a["build_id"]]).fetchall() == con.execute(q, [b["build_id"]]).fetchall()
