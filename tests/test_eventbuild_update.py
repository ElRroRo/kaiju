"""The lasting rule build (eventbuild.update): the same rows as a fresh build, one file per quarter, and a night
that changes one quarter rewrites only that quarter's files (2026-12-10: the nightly full copy was 0.9 GB to sync).

Pure ASCII by project convention.
"""

import datetime as _d
import os
import pathlib

import pytest

from kaiju import capture, eventbuild, textstore
from kaiju.textsources import edgar

FIX = pathlib.Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def _filing(i, day, title=None):
    textstore.append("documents", [{"doc_id": "sec:0000000000-20-%06d" % i, "source": "sec_8k", "kind": "8-K",
                                    "title": title or "ACME %d 8-K (items none)" % i, "published_at": day,
                                    "entity_ids": [], "meta": {"company": "ACME"}}])


def _seed():
    for i, day in enumerate([_d.datetime(2020, 3, 2, 21, tzinfo=_d.timezone.utc),
                             _d.datetime(2020, 8, 3, 21, tzinfo=_d.timezone.utc),
                             _d.datetime(2021, 1, 4, 21, tzinfo=_d.timezone.utc)]):
        _filing(i, day)
    edgar.ingest_submission((FIX / "edgar" / "0001104659-25-090368-trim.txt").read_text())
    textstore.append("documents", [
        {"doc_id": "fed:monetary20251029a", "source": "fed_text", "kind": "fomc_statement",
         "published_at": "2025-10-29T18:00:00Z", "title": "FOMC statement", "meta": {"key_date": "2025-10-29"}},
        {"doc_id": "fed:fomcminutes20251029", "source": "fed_text", "kind": "fomc_minutes",
         "published_at": "2025-11-20T04:59:59Z", "title": "Minutes", "meta": {"key_date": "2025-10-29"}}])


EV = "SELECT event_id, parent_event_id, title, date_start, date_end, event_type FROM events ORDER BY 1"
MB = "SELECT event_id, mention_id FROM members ORDER BY 1, 2"
VIEW = "SELECT event_id, n_mentions FROM event_view ORDER BY 1"


def _rows(bid, as_of=None):
    con = textstore.view(as_of, build_id=bid)
    return [con.execute(q).fetchall() for q in (EV, MB, VIEW)]


def _parts(table):
    return sorted(f for f in os.listdir(os.path.join(textstore.root(), table)) if eventbuild._parse_part(f))


def test_update_gives_the_rows_of_a_fresh_build_today_and_in_a_rewind():
    _seed()
    u = eventbuild.update()
    b = eventbuild.build()
    assert u["new_build"] and u["swapped"] and (u["events"], u["members"]) == (b["events"], b["members"])
    for as_of in (None, "2025-11-01", "2020-12-31"):
        assert _rows(u["build_id"], as_of) == _rows(b["build_id"], as_of)
    assert _parts("events") == ["%s.%s.parquet" % (u["build_id"], q) for q in ("2020Q1", "2020Q3", "2021Q1", "2025Q3", "2025Q4")]


def test_a_quiet_night_rewrites_nothing_and_a_new_filing_only_its_quarter():
    _seed()
    first = eventbuild.update()
    d = os.path.join(textstore.root(), "events")
    before = {f: os.stat(os.path.join(d, f)).st_mtime_ns for f in _parts("events")}
    quiet = eventbuild.update()
    assert quiet["build_id"] == first["build_id"] and not quiet["new_build"]
    assert quiet["parts_written"] == quiet["parts_removed"] == 0
    _filing(9, _d.datetime(2020, 8, 20, 21, tzinfo=_d.timezone.utc))
    busy = eventbuild.update()
    assert busy["parts_written"] == 2                                   # 2020Q3 of events and of members
    after = {f: os.stat(os.path.join(d, f)).st_mtime_ns for f in _parts("events")}
    assert [f for f in after if after[f] != before[f]] == ["%s.2020Q3.parquet" % first["build_id"]]
    assert _rows(first["build_id"]) == _rows(eventbuild.build()["build_id"])


def test_a_corrected_old_document_rewrites_its_quarter_and_matches_a_fresh_build():
    _seed()
    first = eventbuild.update()
    _filing(1, _d.datetime(2020, 8, 3, 21, tzinfo=_d.timezone.utc), title="ACME 1 8-K, corrected (items none)")
    again = eventbuild.update()
    assert again["parts_written"] >= 1
    assert _rows(first["build_id"]) == _rows(eventbuild.build()["build_id"])


def test_capture_drops_the_old_copies_and_never_touches_the_quarter_files():
    _seed()
    old = [eventbuild.build()["build_id"] for _ in range(3)]
    line = capture.rebuild_events({})                                    # no build of the lasting kind yet: due
    assert "quarter file" in line
    con = textstore.view()
    bid = con.execute("SELECT build_id FROM meta").fetchone()[0]
    assert bid not in old
    assert {r[0] for r in con.execute("SELECT DISTINCT build_id FROM raw_events").fetchall()} == {bid}
    d = os.path.join(textstore.root(), "members")
    before = {f: os.stat(os.path.join(d, f)).st_mtime_ns for f in _parts("members")}
    eventbuild.build()                                                   # a manual full build becomes the newest
    assert textstore.view().execute("SELECT build_id FROM meta").fetchone()[0] != bid
    _filing(9, _d.datetime(2020, 8, 20, 21, tzinfo=_d.timezone.utc))
    capture.rebuild_events({"x": {"days": [{"new": 1}]}})
    con = textstore.view()
    assert con.execute("SELECT build_id FROM meta").fetchone()[0] == bid  # the lasting build is shown again
    assert {r[0] for r in con.execute("SELECT DISTINCT build_id FROM raw_members").fetchall()} == {bid}
    after = {f: os.stat(os.path.join(d, f)).st_mtime_ns for f in _parts("members")}
    assert [f for f in after if after[f] != before.get(f)] == ["%s.2020Q3.parquet" % bid]


def test_a_first_run_that_dies_before_registering_is_carried_on(monkeypatch):
    _seed()
    real = textstore.register_build

    def dies(*a, **k):
        raise RuntimeError("killed")
    monkeypatch.setattr(textstore, "register_build", dies)
    with pytest.raises(RuntimeError):
        eventbuild.update()
    monkeypatch.setattr(textstore, "register_build", real)
    assert textstore.view().execute("SELECT count(*) FROM events").fetchone()[0] == 0   # nothing shown
    left = _parts("events")
    out = eventbuild.update()
    assert out["new_build"] and out["parts_written"] == 0 and _parts("events") == left
    assert textstore.view().execute("SELECT build_id FROM meta").fetchone()[0] == out["build_id"]
