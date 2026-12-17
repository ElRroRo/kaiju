"""The 8-K reading (kaiju.laya8k): what it does when the reader cannot run, how its scores are kept, which filings it
reads, and one check against a real reader when KAIJU_READER_8K_URL names one (skipped otherwise). The reader is
reached here through readers' explicit URL override, served by a stand-in; the local way is in test_readers.py."""
import datetime as dt
import json
import os
import socket

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from kaiju import filing_text as ft, laya8k, readers

DAY = dt.date(2024, 1, 8)
SERIOUS = ("Item 8.01 Other Events. On January 4, 2024, the Company identified a cybersecurity incident in which an "
           "unauthorized third party gained access to certain of its systems and encrypted data. The Company shut down "
           "certain systems and is investigating with outside forensic experts and law enforcement.")
ROUTINE = ("Item 8.01 Other Events. On January 8, 2024, the Company announced that it will hold its annual meeting of "
           "shareholders on May 15, 2024 at its headquarters. A copy of the press release is attached as Exhibit 99.1.")


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(ft.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network in tests")))


def _row(acc, cik, **kw):
    return dict({"doc_id": "sec:" + acc, "source": "sec_8k", "ny_day": DAY, "cik": cik, "company": "Co " + cik, "sic": "6162",
                 "family": "corporate", "code": "8.01", "kind": "other_events", "code_system": "sec_8k_item"}, **kw)


ROWS = [_row("0001-24-000001", "1"), _row("0002-24-000002", "2")]


def _texts():
    os.makedirs(ft._base(), exist_ok=True)
    pq.write_table(pa.table({"accession": ["0001-24-000001", "0002-24-000002"], "text": [SERIOUS, ROUTINE], "status": ["ok", "ok"]}),
                   os.path.join(ft._base(), "2024Q1.parquet"))


def _closed(monkeypatch):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    monkeypatch.delenv("KAIJU_READERS_MODE", raising=False)
    monkeypatch.setenv("KAIJU_READER_8K_URL", "http://127.0.0.1:%d" % port)        # the reader is down


def _reader(monkeypatch, url):
    monkeypatch.delenv("KAIJU_READERS_MODE", raising=False)
    monkeypatch.setenv("KAIJU_READER_8K_URL", url)


def test_when_the_reader_is_down_the_day_gets_no_read_lines_and_a_note(monkeypatch):
    _closed(monkeypatch)
    _texts()
    assert laya8k.checkpoint() is None and laya8k.scores(DAY, ROWS, fetch=False) is None
    got, note = laya8k.rank(DAY, None, rows=lambda a, b, c: ROWS, fetch=False)
    assert got == [] and "was not read" in note and "item codes alone" in note
    laya8k._save(DAY, {"sec:0001-24-000001": 0.9, "sec:0002-24-000002": 0.1}, "some-checkpoint")
    got, note = laya8k.rank(DAY, None, rows=lambda a, b, c: ROWS, fetch=False)        # read before: still the best reading
    assert [x["company"] for x in got] == ["Co 1", "Co 2"] and note is None and [x["read_rank"] for x in got] == [1, 2]


def test_kept_scores_count_only_for_the_same_question_length_and_checkpoint():
    laya8k._save(DAY, {"sec:a": 0.5}, "cp1")
    assert laya8k._load(DAY, "cp1") == {"sec:a": 0.5} and laya8k._load(DAY, None) == {"sec:a": 0.5} and laya8k._load(DAY, "cp2") == {}
    with open(laya8k._path(DAY)) as f:
        d = json.load(f)
    d["key"] = "another question"
    with open(laya8k._path(DAY), "w") as f:
        json.dump(d, f)
    assert laya8k._load(DAY, "cp1") == {}


def test_asset_backed_pools_and_fund_offices_are_not_read():
    rows = ROWS + [_row("0003-24-000003", "3", family="structured_pool"), _row("0004-24-000004", "4", sic="6189"),
                   _row("0005-24-000005", "5", sic="6221"), dict(_row("0006-24-000006", "6"), source="doj_press"),
                   _row("0007-24-000007", "7", sic="7372")]
    assert [r["cik"] for r in laya8k.eligible(rows)] == ["1", "2", "7"]          # 6189 asset-backed, 6221 commodity pool


def test_the_off_mode_says_so_and_still_uses_a_whole_kept_reading():
    _texts()
    got, note = laya8k.rank(DAY, None, rows=lambda a, b, c: ROWS, fetch=False)
    assert got == [] and "off" in note
    laya8k._save(DAY, {"sec:0001-24-000001": 0.9, "sec:0002-24-000002": 0.1}, "kaiju-distill-1")
    got, note = laya8k.rank(DAY, None, rows=lambda a, b, c: ROWS, fetch=False)
    assert [x["company"] for x in got] == ["Co 1", "Co 2"] and note is None


def test_the_real_service_reads_a_cyber_attack_as_more_serious_than_a_meeting_notice(monkeypatch):
    url = os.environ.get("KAIJU_TEST_READER_8K_URL")
    if not url:
        pytest.skip("no real reader named (KAIJU_TEST_READER_8K_URL)")
    _reader(monkeypatch, url)
    if laya8k.checkpoint() is None:
        pytest.skip("the named reader is not running")
    _texts()
    got = laya8k.scores(DAY, ROWS, fetch=False)
    assert got["sec:0001-24-000001"] > got["sec:0002-24-000002"]
    with open(laya8k._path(DAY)) as f:
        assert json.load(f)["checkpoint"] == laya8k.checkpoint()


def _fake(checkpoint, p_by_text, fail=False):
    """A stand-in laya-serve for this test only: /health names `checkpoint`; /decide_batch answers p by the text's start."""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj):
            body = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send({"ready": True, "checkpoint": checkpoint})

        def do_POST(self):
            items = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["items"]
            if fail:                                     # healthy, but every item fails (as serve.py reports a CUDA OOM)
                return self._send({"results": [{"ref": x["ref"], "error": "OutOfMemoryError"} for x in items]})
            self._send({"results": [{"ref": x["ref"], "answers": {"serious": {"noul": p_by_text(x["state"]["text"])}}} for x in items]})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def test_a_day_read_by_another_checkpoint_is_read_again_by_kaijus_own(monkeypatch):
    _texts()
    laya8k._save(DAY, {"sec:0001-24-000001": 0.3, "sec:0002-24-000002": 0.6}, "typed-decisions")  # the old stand-in
    own, own_url = _fake("kaiju-distill-1", lambda t: 0.8 if "cybersecurity" in t else 0.2)
    try:
        _reader(monkeypatch, own_url)
        assert laya8k.checkpoint() == "kaiju-distill-1"
        assert laya8k.scores(DAY, ROWS, fetch=False) == {"sec:0001-24-000001": 0.8, "sec:0002-24-000002": 0.2}
        with open(laya8k._path(DAY)) as f:
            assert json.load(f)["checkpoint"] == "kaiju-distill-1"
        got, note = laya8k.rank(DAY, None, rows=lambda a, b, c: ROWS, fetch=False)
        assert [x["company"] for x in got] == ["Co 1", "Co 2"] and note is None
    finally:
        own.shutdown()


def test_a_failing_reader_keeps_the_whole_kept_reading_and_never_overwrites_it(monkeypatch):
    _texts()
    broken, broken_url = _fake("kaiju-distill-1", lambda t: 0.9, fail=True)
    try:
        _reader(monkeypatch, broken_url)
        assert laya8k.scores(DAY, ROWS, fetch=False) is None                    # nothing kept, nothing read
        got, note = laya8k.rank(DAY, None, rows=lambda a, b, c: ROWS, fetch=False)
        assert got == [] and "failed" in note
        laya8k._save(DAY, {"sec:0001-24-000001": 0.8, "sec:0002-24-000002": 0.2}, "typed-decisions")   # whole, older
        assert laya8k.scores(DAY, ROWS, fetch=False) == {"sec:0001-24-000001": 0.8, "sec:0002-24-000002": 0.2}
        with open(laya8k._path(DAY)) as f:
            assert json.load(f)["checkpoint"] == "typed-decisions"            # not overwritten by a failure
    finally:
        broken.shutdown()


def test_the_hubs_shared_laya_is_never_asked(monkeypatch):
    import urllib.request
    asked = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: asked.append(a) or (_ for _ in ()).throw(OSError("x")))
    for mode in ("off", "local"):
        monkeypatch.setenv("KAIJU_READERS_MODE", mode)
        laya8k.checkpoint()
        laya8k.rank(DAY, None, rows=lambda a, b, c: ROWS, fetch=False)
    assert asked == []


def test_one_day_file_never_holds_two_checkpoints(monkeypatch):
    """Review, 11 December: kept scores from one checkpoint and new ones from another were saved as one reading."""
    _texts()
    laya8k._save(DAY, {"sec:0001-24-000001": 0.9}, "cp-old")
    monkeypatch.setattr(laya8k, "checkpoint", lambda: "cp-old")
    monkeypatch.setattr(laya8k, "_ask", lambda texts: ({d: 0.2 for d in texts}, "cp-new"))
    got, why = laya8k.read_day(DAY, ROWS, fetch=False)
    with open(laya8k._path(DAY)) as f:
        d = json.load(f)
    assert why is None and d["checkpoint"] == "cp-new"
    assert d["scores"] == {"sec:0001-24-000001": 0.2, "sec:0002-24-000002": 0.2} == got
