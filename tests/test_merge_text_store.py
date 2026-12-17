"""Merging a filled store: only new documents, nothing touched, rerun adds nothing. Pure ASCII."""
import json
import os

from kaiju import backfill, textstore as ts
from tools import merge_text_store as m


def _doc(i, **kw):
    return dict({"doc_id": "d%d" % i, "source": "federal_register", "published_at": "2019-01-0%dT00:00:00Z" % (i + 1),
                 "title": "t%d" % i, "meta": {"a": i}}, **kw)


def _mention(i):
    return {"mention_id": "d%d#doc" % i, "doc_id": "d%d" % i, "source": "federal_register",
            "published_at": "2019-01-0%dT00:00:00Z" % (i + 1), "what": "w%d" % i, "extractor": "rule:document"}


def test_merge_adds_only_new_documents_with_their_mentions(tmp_path, monkeypatch):
    here, there = tmp_path / "here", tmp_path / "there"
    monkeypatch.setenv("KAIJU_DATA", str(there))
    ts.append("documents", [_doc(0, title="other version"), _doc(1), _doc(2)])
    ts.append("documents", [_doc(2, title="second version")])          # two versions of one new document
    ts.append("mentions", [_mention(0), _mention(1), _mention(2)])
    os.makedirs(os.path.join(ts.root(), "cache", "federal_register"))
    open(os.path.join(ts.root(), "cache", "federal_register", "x.gz"), "w").write("new")
    json.dump({"federal_register": {"days": {"2019-01-01": {"status": "ok"}, "2019-01-02": {"status": "ok"},
                                             "2019-01-03": {"status": "failed"}}}},
              open(os.path.join(ts.root(), "backfill_state.json"), "w"))
    other = ts.root()
    monkeypatch.setenv("KAIJU_DATA", str(here))
    ts.append("documents", [_doc(0)])
    ts.append("mentions", [_mention(0)])
    backfill.save_state({"federal_register": {"days": {"2019-01-01": {"status": "partial"},
                                                       "2019-01-03": {"status": "ok", "mine": 1}}}})
    dry = m.merge(other, dry_run=True, log=lambda s: None)
    assert dry["new_documents"] == 2 and ts.view().execute("SELECT count(*) FROM raw_documents").fetchone()[0] == 1
    out = m.merge(other, log=lambda s: None)
    assert out == {"new_documents": 2, "mentions_rows": 2, "documents_rows": 3, "cache_files": 1}
    con = ts.view()
    assert con.execute("SELECT title FROM docs ORDER BY doc_id").fetchall()[0] == ("t0",)            # ours is untouched
    assert con.execute("SELECT count(*) FROM docs").fetchone()[0] == 3
    assert con.execute("SELECT count(*) FROM mentions").fetchone()[0] == 3
    days = backfill.load_state()["federal_register"]["days"]
    assert days["2019-01-01"]["status"] == "ok" and days["2019-01-02"]["status"] == "ok"
    assert days["2019-01-03"] == {"status": "ok", "mine": 1}
    again = m.merge(other, log=lambda s: None)
    assert again["new_documents"] == 0 and again["documents_rows"] == 0 and again["cache_files"] == 0


def test_a_run_that_died_after_the_mentions_does_not_copy_them_twice(tmp_path, monkeypatch):
    here, there = tmp_path / "here", tmp_path / "there"
    monkeypatch.setenv("KAIJU_DATA", str(there))
    ts.append("documents", [_doc(1)])
    ts.append("mentions", [_mention(1)])
    other = ts.root()
    monkeypatch.setenv("KAIJU_DATA", str(here))
    real = m._copy_new

    def dies(o, table, *a):
        if table == "documents":
            raise KeyboardInterrupt
        return real(o, table, *a)
    monkeypatch.setattr(m, "_copy_new", dies)
    try:
        m.merge(other, log=lambda s: None)
    except KeyboardInterrupt:
        pass
    monkeypatch.setattr(m, "_copy_new", real)
    m.merge(other, log=lambda s: None)
    con = ts.view()
    assert con.execute("SELECT count(*) FROM raw_mentions").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM raw_documents").fetchone()[0] == 1


def test_merge_only_writes_backfill_state_for_sources_present_in_other(tmp_path, monkeypatch):
    here, there = tmp_path / "here", tmp_path / "there"
    monkeypatch.setenv("KAIJU_DATA", str(there))
    ts.append("documents", [_doc(1)])
    with open(os.path.join(ts.root(), "backfill_state.json"), "w") as f:
        json.dump({"federal_register": {"days": {"2019-01-02": {"status": "ok"}}}}, f)
    other = ts.root()

    monkeypatch.setenv("KAIJU_DATA", str(here))
    backfill.save_state({"sec_8k": {"days": {"2019-01-01": {"status": "ok"}}}})
    real_save = backfill.save_state
    saved_sources = []

    def concurrent_save(state, source=None):
        saved_sources.append(source)
        # Simulate concurrent sec_8k backfill advancing while merge writes federal_register
        if source == "federal_register":
            real_save({"sec_8k": {"days": {"2019-01-01": {"status": "ok"}, "2019-01-02": {"status": "ok"}}}}, "sec_8k")
        real_save(state, source)

    monkeypatch.setattr(backfill, "save_state", concurrent_save)
    m.merge(other, log=lambda s: None)
    assert saved_sources == ["federal_register"]
    assert "2019-01-02" in backfill.load_state()["sec_8k"]["days"]
