"""The concept map's store must never let a rewind see the future.

Every test runs against its own empty temporary store (never ~/kaiju-data).
Pure ASCII by project convention.
"""

import datetime as dt
import json

import pytest

from kaiju import textstore as ts

UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    yield tmp_path


def d(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=UTC)


def seed():
    ts.append("documents", [
        {"doc_id": "D1", "source": "fed", "published_at": "2025-10-29T18:00:00", "title": "FOMC statement"},
        {"doc_id": "D2", "source": "fed", "published_at": "2025-11-19T19:00:00", "title": "FOMC minutes"},
        {"doc_id": "D3", "source": "gdelt", "published_at": "2025-10-29T19:30:00", "title": "Fed cuts rates"},
    ])
    ts.append("mentions", [
        {"mention_id": "D1#1", "doc_id": "D1", "source": "fed", "published_at": "2025-10-29T18:00:00",
         "what": "FOMC cut the federal funds target range by 25 bp.", "modality": "happened", "extractor": "test"},
        {"mention_id": "D3#1", "doc_id": "D3", "source": "gdelt", "published_at": "2025-10-29T19:30:00",
         "what": "Fed cut rates.", "modality": "happened", "extractor": "test"},
        {"mention_id": "D2#1", "doc_id": "D2", "source": "fed", "published_at": "2025-11-19T19:00:00",
         "what": "Two members dissented from the October decision.", "modality": "happened", "extractor": "test"},
    ])
    b = ts.start_build("test-builder", "1", causal=True)
    ts.append("events", [
        {"event_id": "E1", "build_id": b, "title": "FOMC a design decision25-10-29", "date_start": "2025-10-29"},
        {"event_id": "E1a", "parent_event_id": "E1", "build_id": b, "title": "Dissents", "date_start": "2025-10-29"},
    ])
    ts.append("members", [
        {"event_id": "E1", "mention_id": "D1#1", "build_id": b, "valid_from": "2025-10-29T18:00:00"},
        {"event_id": "E1", "mention_id": "D3#1", "build_id": b, "valid_from": "2025-10-29T19:30:00"},
        {"event_id": "E1a", "mention_id": "D2#1", "build_id": b, "valid_from": "2025-11-19T19:00:00"},
    ])
    return b


def test_rewind_hides_later_documents_and_mentions():
    seed()
    s = ts.summary("2025-10-29T18:30:00")
    assert s["docs"] == 1 and s["mentions"] == 1          # the GDELT story and the minutes are later
    s = ts.summary("2025-11-30")
    assert s["docs"] == 3 and s["mentions"] == 3


def test_event_membership_is_point_in_time_and_parts_need_members():
    seed()
    con = ts.view("2025-10-30")
    ev = dict(con.execute("SELECT event_id, n_mentions FROM event_view").fetchall())
    assert ev == {"E1": 2}                                # the dissent part does not exist yet
    con = ts.view("2025-11-30")
    ev = dict(con.execute("SELECT event_id, n_mentions FROM event_view").fetchall())
    assert ev == {"E1": 2, "E1a": 1}
    parent = con.execute("SELECT parent_event_id FROM events WHERE event_id='E1a'").fetchone()[0]
    assert parent == "E1"


def test_non_causal_build_is_hidden_from_rewinds_but_shown_today():
    seed()
    b2 = ts.start_build("batch-grouper", "1", causal=False, note="saw the whole corpus")
    ts.append("events", [{"event_id": "X1", "build_id": b2, "title": "batch event"}])
    ts.append("members", [{"event_id": "X1", "mention_id": "D1#1", "build_id": b2, "valid_from": "2025-10-29T18:00:00"}])
    past = ts.summary("2025-11-30")
    today = ts.summary()
    assert past["build_id"] != b2                         # rewind refuses the hindsight build
    assert today["build_id"] == b2                        # today shows the latest build


def test_corrections_are_point_in_time_unless_asked():
    seed()
    ts.add_override("rename", {"event": "E1", "title": "October cut"}, reason="clearer")
    con = ts.view("2025-11-30")                           # correction made today, after T
    assert con.execute("SELECT title FROM events WHERE event_id='E1'").fetchone()[0] == "FOMC a design decision25-10-29"
    con = ts.view("2025-11-30", with_corrections=True)
    assert con.execute("SELECT title FROM events WHERE event_id='E1'").fetchone()[0] == "October cut"
    assert con.execute("SELECT with_corrections FROM meta").fetchone()[0] is True


def test_merge_split_reject():
    seed()
    ts.add_override("merge", {"into": "E1", "events": ["E1a"]}, reason="dissent belongs to the decision")
    con = ts.view(with_corrections=True)
    assert dict(con.execute("SELECT event_id, n_mentions FROM event_view").fetchall()) == {"E1": 3}
    ts.add_override("split", {"from": "E1", "mentions": ["D3#1"], "new_event": "E2", "title": "news"}, reason="test")
    con = ts.view(with_corrections=True)
    got = dict(con.execute("SELECT event_id, n_mentions FROM event_view").fetchall())
    assert got == {"E1": 2, "E2": 1}
    ts.add_override("reject", {"mention": "D3#1"}, reason="test")
    con = ts.view(with_corrections=True)
    assert dict(con.execute("SELECT event_id, n_mentions FROM event_view").fetchall()) == {"E1": 2}


def test_theme_snapshot_is_the_latest_at_or_before_as_of():
    b = seed()
    ts.append("themes", [
        {"theme_id": "T1", "snapshot_as_of": "2025-10-31", "name": "Fed easing", "build_id": b},
        {"theme_id": "T1", "snapshot_as_of": "2025-12-31", "name": "Fed easing cycle", "build_id": b},
    ])
    ts.append("theme_members", [
        {"theme_id": "T1", "snapshot_as_of": "2025-10-31", "event_id": "E1", "build_id": b},
        {"theme_id": "T1", "snapshot_as_of": "2025-12-31", "event_id": "E1", "build_id": b},
    ])
    assert ts.view("2025-11-15").execute("SELECT name FROM themes").fetchone()[0] == "Fed easing"
    assert ts.view("2026-01-15").execute("SELECT name FROM themes").fetchone()[0] == "Fed easing cycle"
    assert ts.view("2025-10-01").execute("SELECT count(*) FROM themes").fetchone()[0] == 0


def test_empty_store_and_bad_input():
    assert ts.summary()["mentions"] == 0
    with pytest.raises(ValueError):
        ts.append("mentions", [{"mention_id": "x", "typo_column": 1}])
    with pytest.raises(ValueError):
        ts.add_override("delete_everything", {}, reason="no")


def test_amounts_and_payload_round_trip_as_json():
    seed()
    ts.append("mentions", [{"mention_id": "D1#2", "doc_id": "D1", "source": "fed",
                            "published_at": "2025-10-29T18:00:00",
                            "amounts": [{"value": 3.75, "unit": "percent", "of": "upper bound"}]}])
    raw = ts.view().execute("SELECT amounts FROM mentions WHERE mention_id='D1#2'").fetchone()[0]
    assert json.loads(raw)[0]["value"] == 3.75


def test_batch_writes_one_part_per_table_and_compact_keeps_rows(tmp_store):
    import os
    with ts.batch():
        for i in range(50):
            ts.append("documents", [{"doc_id": "B%d" % i, "source": "x", "published_at": "2025-01-01"}])
    parts = [f for f in os.listdir(os.path.join(ts.root(), "documents")) if f.endswith(".parquet")]
    assert len(parts) == 1 and ts.summary()["docs"] == 50
    for i in range(5):
        ts.append("documents", [{"doc_id": "C%d" % i, "source": "x", "published_at": "2025-01-01"}])
    ts.compact("documents")
    parts = [f for f in os.listdir(os.path.join(ts.root(), "documents")) if f.endswith(".parquet")]
    assert len(parts) == 1 and ts.summary()["docs"] == 55


def test_re_extraction_keeps_the_latest_row_per_mention(tmp_store):
    seed()
    ts.append("mentions", [{"mention_id": "D1#1", "doc_id": "D1", "source": "fed", "published_at": "2025-10-29T18:00:00",
                            "what": "corrected", "extractor": "test", "extractor_version": "2"}])
    con = ts.view()
    rows = con.execute("SELECT what, extractor_version FROM mentions WHERE mention_id='D1#1'").fetchall()
    assert rows == [("corrected", "2")]


def test_a_corrected_publication_date_replaces_the_early_one_at_every_rewind(tmp_store):
    """The version is chosen first, then the date filter: the 2026-11-23 replay bug."""
    ts.append("documents", [{"doc_id": "D9", "source": "sec_8k", "published_at": "2023-03-01T00:00:00",
                             "recorded_at": "2026-11-04T00:00:00", "title": "early", "content_hash": "a"}])
    ts.append("documents", [{"doc_id": "D9", "source": "sec_8k", "published_at": "2023-03-10T00:00:00",
                             "recorded_at": "2026-11-05T00:00:00", "title": "corrected", "content_hash": "b"}])
    for at, what in (("2026-11-04T00:00:00", "early"), ("2026-11-05T00:00:00", "corrected")):
        ts.append("mentions", [{"mention_id": "D9#1", "doc_id": "D9", "source": "sec_8k", "recorded_at": at,
                                "published_at": "2023-03-01T00:00:00" if what == "early" else "2023-03-10T00:00:00",
                                "what": what, "extractor": "test", "extractor_version": "1"}])
    between = ts.view("2023-03-05")
    assert between.execute("SELECT count(*) FROM raw_documents").fetchone() == (2,)    # the rows are there
    assert between.execute("SELECT title FROM docs").fetchall() == []
    assert between.execute("SELECT what FROM mentions").fetchall() == []
    after = ts.view("2023-03-11")
    assert after.execute("SELECT title FROM docs").fetchall() == [("corrected",)]
    assert after.execute("SELECT what FROM mentions").fetchall() == [("corrected",)]


@pytest.mark.parametrize("hashes", [("aa", "bb"), ("bb", "aa")])
def test_tied_versions_resolve_by_content_hash_whatever_order_they_were_written(tmp_store, hashes):
    for title, h in zip(("one", "two"), hashes):
        ts.append("documents", [{"doc_id": "D8", "source": "fed", "published_at": "2023-03-01T00:00:00",
                                 "recorded_at": "2026-11-04T00:00:00", "title": title, "content_hash": h}])
    want = "one" if hashes[0] == "bb" else "two"
    assert ts.view().execute("SELECT title FROM docs").fetchall() == [(want,)]


def test_prune_keeps_the_newest_builds_and_their_rows(tmp_store):
    import time
    seed()
    ids = []
    for i in range(4):
        b = ts.start_build("rule", "1", causal=True)
        ts.append("events", [{"event_id": "E%d" % i, "build_id": b, "title": "t"}])
        ts.append("members", [{"event_id": "E%d" % i, "mention_id": "D1#1", "build_id": b,
                               "valid_from": "2025-10-29T18:00:00"}])
        ids.append(b)
        time.sleep(0.01)
    dropped = ts.prune_builds(keep=2)
    assert set(dropped) == {ids[0], ids[1]}
    con = ts.view()
    left = {r[0] for r in con.execute("SELECT DISTINCT build_id FROM raw_events").fetchall()}
    assert ids[2] in left and ids[3] in left and ids[0] not in left
    assert con.execute("SELECT build_id FROM meta").fetchone()[0] == ids[3]


def test_writer_lock_is_exclusive_across_processes_and_reentrant(tmp_path, monkeypatch):
    import subprocess, sys, time
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    with ts.writer_lock():
        with ts.writer_lock():          # re-entrant in one process
            pass
        code = ("import os,time; os.environ['KAIJU_DATA']=%r\n"
                "from kaiju import textstore\nt=time.time()\n"
                "with textstore.writer_lock(): print(round(time.time()-t,1))") % str(tmp_path)
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        time.sleep(1.0)
        assert p.poll() is None                  # still waiting for the lock
    out = p.communicate(timeout=10)[0]
    assert float(out.strip()) >= 0.5           # it waited (its clock starts after its imports)


def test_compaction_streams_the_same_rows_in_the_same_order(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    for i in range(7):
        ts.append("documents", [{"doc_id": "d%d" % i, "source": "x", "published_at": "2020-01-01T00:00:00Z",
                                        "recorded_at": "2020-01-02T00:00:00Z"}])
    monkeypatch.setattr(ts, "_ROWS_PER_GROUP", 2)
    before = ts.view().execute("SELECT doc_id FROM raw_documents").fetchall()
    assert ts.compact("documents") == 1
    con = ts.view()
    assert con.execute("SELECT doc_id FROM raw_documents").fetchall() == before and len(before) == 7


def test_view_without_events_still_reads_documents(tmp_path, monkeypatch):
    from kaiju import eventbuild
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    ts.append("documents", [{"doc_id": "d1", "source": "x", "published_at": "2020-01-01T00:00:00Z", "title": "t"}])
    eventbuild.build()
    count = "SELECT (SELECT count(*) FROM docs), (SELECT count(*) FROM events), (SELECT count(*) FROM members)"
    assert ts.view().execute(count).fetchone() == (1, 1, 1)
    assert ts.view(events=False).execute(count).fetchone() == (1, 0, 0)


# ---- the read lock and the swap (the compaction race, plan section 17; the reviewer's design review, 6 December 2026) ----

def _events(n, start=0):
    b = ts.start_build("race-builder", "1", causal=False)
    ts.append("events", [{"event_id": "R%d" % i, "build_id": b, "title": "x", "date_start": "2025-10-29"}
                         for i in range(start, start + n)])


def _parts(table):
    import os
    d = os.path.join(ts.root(), table)
    return sorted(f for f in os.listdir(d) if f.endswith(".parquet"))


def _child(code, store):
    import os
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                            env=dict(os.environ, PYTHONPATH=root, KAIJU_DATA=str(store)))


def test_a_compaction_waits_for_another_process_in_the_middle_of_its_queries(tmp_store):
    import threading
    _events(3)
    _events(4, 3)
    p = _child("import sys; from kaiju import textstore as ts; c = ts.view(); q = 'SELECT count(*) FROM raw_events'; "
               "print(c.execute(q).fetchone()[0], flush=True); sys.stdin.readline(); "
               "print(c.execute(q).fetchone()[0], flush=True)", tmp_store)
    try:
        assert p.stdout.readline().strip() == "7"
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", ts.compact("events", timeout=20)))
        t.start()
        t.join(0.5)
        assert t.is_alive() and len(_parts("events")) == 2      # rewritten; the swap waits for the reader
        p.stdin.write("go\n")
        p.stdin.flush()
        assert p.stdout.readline().strip() == "7"               # neither a vanished file nor rows twice
        p.wait(20)
        t.join(20)
        assert out["r"] == 1 and len(_parts("events")) == 1
    finally:
        p.kill()


def test_readers_that_hold_on_or_die_leave_the_parts_or_let_go(tmp_store):
    import os
    _events(2)
    _events(2, 2)
    p = _child("import time; from kaiju import textstore as ts; c = ts.view(); "
               "c.execute('SELECT count(*) FROM raw_events').fetchone(); print('held', flush=True); time.sleep(60)", tmp_store)
    try:
        assert p.stdout.readline().strip() == "held"
        assert ts.compact("events", timeout=0.3) == 2           # timed out: the parts stay, no scratch file
        assert len(_parts("events")) == 2 and not os.path.exists(os.path.join(ts.root(), "events", "_compact.tmp"))
        p.kill()
        p.wait(10)
        assert ts.compact("events", timeout=5) == 1             # the kernel released the lock with the process
    finally:
        p.kill()


def test_this_process_s_own_idle_connection_does_not_hold_off_its_compaction(tmp_store):
    _events(2)
    _events(2, 2)
    con = ts.view()                                             # as a test, or a job, may still hold one
    assert con.execute("SELECT count(*) FROM raw_events").fetchone()[0] == 4
    assert ts.compact("events", timeout=0.5) == 1
    assert con.execute("SELECT count(*) FROM raw_events").fetchone()[0] == 4
    assert ts.view(events=False).execute("SELECT count(*) FROM raw_builds").fetchone()[0] == 2   # a one-line reader


def test_readers_never_fail_or_count_twice_while_a_writer_appends_and_compacts(tmp_store):
    import os
    _events(5)
    stop = os.path.join(str(tmp_store), "stop")
    code = ("import os; from kaiju import textstore as ts\n"
            "k = 0\n"
            "while not os.path.exists(%r):\n"
            "    try:\n"
            "        c = ts.view(); n, u = c.execute('SELECT count(*), count(DISTINCT event_id) FROM raw_events').fetchone()\n"
            "        ts.done(c); k += 1\n"
            "        if n != u: print('TWICE', n, u, flush=True)\n"
            "        if k == 1: print('ready', flush=True)\n"
            "    except Exception as e: print('ERROR', repr(e)[:120], flush=True)\n"
            "print('READS', k, flush=True)\n" % stop)
    kids = [_child(code, tmp_store) for _ in range(3)]
    try:
        assert all(p.stdout.readline().strip() == "ready" for p in kids)      # all three reading before any compaction
        for i in range(25):
            _events(2, 100 + 2 * i)
            assert ts.compact("events", timeout=20) == 1
        open(stop, "w").close()
        lines = [x for p in kids for x in p.communicate(timeout=60)[0].splitlines()]
    finally:
        for p in kids:
            p.kill()
    bad = [x for x in lines if not x.startswith("READS")]
    assert not bad, bad[:3]
    assert sum(int(x.split()[1]) for x in lines if x.startswith("READS")) > 3 * 5


def test_a_connection_the_collector_frees_during_the_swap_cannot_end_it(tmp_store):
    import gc
    _events(1)

    class Holder:
        pass
    h = Holder()
    h.self, h.con = h, ts.connect()                         # only a reference cycle keeps it
    del h
    gc.disable()
    try:
        with ts._swap(2.0):
            gc.collect()                                    # its finalizer runs on the swapping thread
    finally:
        gc.enable()
    assert ts._locks == {}                                  # given back once, no ValueError, nothing left open


def test_a_prune_that_cannot_finish_a_table_keeps_the_builds_registered(tmp_store, monkeypatch):
    import os
    import time
    ids = []
    for i in range(3):
        b = ts.start_build("rule", "1", causal=True)
        ts.append("events", [{"event_id": "E%d" % i, "build_id": b, "title": "t"}])
        ts.append("themes", [{"theme_id": "t:%d" % i, "build_id": b, "name": "x"}])
        ids.append(b)
        time.sleep(0.01)
    real = ts._replace_parts

    def themes_held(d, tmp, final, parts, timeout, what):
        if os.path.basename(d) == "themes":
            if tmp:                                             # None when the prune only removes whole parts
                os.remove(tmp)
            return False                                    # as if readers held it past the timeout
        return real(d, tmp, final, parts, timeout, what)
    monkeypatch.setattr(ts, "_replace_parts", themes_held)
    assert ts.prune_builds(keep=1) == []
    builds = lambda: {r[0] for r in ts.view().execute("SELECT build_id FROM raw_builds").fetchall()}
    assert builds() == set(ids)                             # still registered: the next prune finds them
    monkeypatch.setattr(ts, "_replace_parts", real)
    assert set(ts.prune_builds(keep=1)) == {ids[0], ids[1]}
    con = ts.view()
    assert {r[0] for r in con.execute("SELECT DISTINCT build_id FROM raw_themes").fetchall()} == {ids[2]}
    assert builds() == {ids[2]}


def test_done_lets_go_while_the_reading_process_lives_on(tmp_store):
    _events(2)
    _events(2, 2)
    p = _child("import sys; from kaiju import textstore as ts; c = ts.view(); "
               "c.execute('SELECT count(*) FROM raw_events').fetchone(); print('held', flush=True); sys.stdin.readline(); "
               "ts.done(c); print('done', flush=True); sys.stdin.readline()", tmp_store)
    try:
        assert p.stdout.readline().strip() == "held"
        assert ts.compact("events", timeout=0.3) == 2
        p.stdin.write("x\n")
        p.stdin.flush()
        assert p.stdout.readline().strip() == "done"
        assert ts.compact("events", timeout=5) == 1        # the process is still alive
        assert p.poll() is None
    finally:
        p.kill()
