"""Caches that must notice new filing text, survive several threads, and not forget what was read before."""
import os
import threading

from kaiju import answer, plaw, read


def test_new_filing_text_changes_the_answer_stamp(tmp_path, monkeypatch):
    from kaiju import textstore
    monkeypatch.setattr(textstore, "root", lambda: str(tmp_path / "text"))
    before = answer._stamp()
    os.makedirs(tmp_path / "filing_text" / "8k")
    assert answer._stamp() != before
    mid = answer._stamp()
    os.makedirs(tmp_path / "laya" / "8k" / "2023")
    assert answer._stamp() != mid


def test_the_answer_cache_survives_many_threads(monkeypatch):
    from kaiju import coverage
    monkeypatch.setattr(coverage, "refuse", lambda d: None)
    monkeypatch.setattr(coverage, "gaps_on", lambda d: [])
    monkeypatch.setattr(answer, "_stamp", lambda: ("s",))
    monkeypatch.setattr(answer, "answer", lambda day, as_of=None, top=5: {"day": str(day), "stories": [], "as_of": "x"})
    monkeypatch.setattr(answer, "_CACHE_MAX", 4)
    import kaiju.readings as rd
    monkeypatch.setattr(rd, "attach", lambda out: out)
    errors = []

    def work(i):
        try:
            for k in range(40):
                answer.cached("2024-03-%02d" % (1 + (i * 7 + k) % 28), include_moves=False)
        except Exception as e:      # an eviction under another thread's feet raised KeyError or RuntimeError
            errors.append(repr(e))
    ts = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors and len(answer._CACHE) <= 4


def test_a_failed_law_lookup_is_not_repeated(monkeypatch):
    from kaiju.textsources import apikeyed
    asked = []
    monkeypatch.setattr(plaw, "load", lambda: {})
    monkeypatch.setattr(plaw, "_MISSED", set())
    monkeypatch.setattr(apikeyed, "key_for", lambda s: "k")
    monkeypatch.setattr(apikeyed, "get_json", lambda *a, **k: asked.append(1) or (_ for _ in ()).throw(OSError("down")))
    assert plaw.pages("PLAW-118publ1", fetch=True) is None
    assert plaw.pages("PLAW-118publ1", fetch=True) is None and len(asked) == 1


def test_no_govinfo_key_means_no_request(monkeypatch):
    from kaiju.textsources import apikeyed
    monkeypatch.setattr(plaw, "load", lambda: {})
    monkeypatch.setattr(plaw, "_MISSED", set())
    monkeypatch.setattr(apikeyed, "key_for", lambda s: (_ for _ in ()).throw(apikeyed.MissingKey("none")))
    monkeypatch.setattr(apikeyed, "get_json", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no request")))
    assert plaw.pages("PLAW-118publ2", fetch=True) is None


def test_a_failed_read_keeps_the_retired_list(tmp_path, monkeypatch):
    import pyarrow as pa
    import pyarrow.parquet as pq
    monkeypatch.setattr(read, "ROOT", str(tmp_path))
    monkeypatch.setattr(read, "_retired_cache", (None, frozenset()))
    p = tmp_path / "retired.parquet"
    pq.write_table(pa.table({"series_id": [1, 2]}), p)
    assert read.retired_ids() == frozenset({1, 2})
    p.write_bytes(b"torn")                          # caught mid-write
    os.utime(p, (1, 1))
    assert read.retired_ids() == frozenset({1, 2})
    assert read._retired_cache[0] != os.path.getmtime(p)    # and read again next time, not cached as empty
