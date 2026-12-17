"""Readings of a burst's filings: counts by company, quotes that carry the burst's phrases. Pure ASCII."""
import pyarrow as pa
import pyarrow.parquet as pq

from kaiju import readings


def _shard(path, rows):
    cols = {k: [r[i] for r in rows] for i, k in enumerate(("doc", "sid", "start", "end", "p_yes", "p_group", "p_mod"))}
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(cols), path)


def _one(i, n):
    return [1.0 if k == i else 0.0 for k in range(n)]


def test_counts_are_companies_and_quotes_carry_the_phrase(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    G, M = len(readings.GROUPS), len(readings.MODS)
    shock, deal = readings.GROUPS.index("shock"), readings.GROUPS.index("deal")
    t1 = "The Company holds deposits at Silicon Valley Bank, which closed. Something else entirely happened here today."
    cut = t1.index("Something")
    rows = [("A-1", "s00001", 0, cut - 1, 0.9, _one(shock, G), _one(0, M)),
            ("A-1", "s00002", cut, len(t1), 0.99, _one(deal, G), _one(0, M)),
            ("A-2", "s00001", 0, cut - 1, 0.8, _one(shock, G), _one(1, M)),
            ("A-3", "s00001", 0, cut - 1, 0.1, _one(shock, G), _one(0, M)),       # read, nothing happened
            ("O-1", "s00001", 0, 10, 0.95, _one(deal, G), _one(0, M)),
            ("A-2", "s00002", cut, len(t1), 0.97, _one(deal, G), _one(2, M))]       # expected: not said to have happened
    _shard(tmp_path / "readings" / "v7" / "2023Q1-000.parquet", rows)
    r = readings.summarise(["A-1", "A-2", "A-3", "A-9"], ["O-1"], {a: t1 for a in ("A-1", "A-2", "A-3")},
                           {"A-1": "One", "A-2": "Two", "A-3": "Three"}, ["silicon valley bank"])
    assert (r["read"], r["of"]) == (3, 4)
    k = {x["group"]: x for x in r["kinds"]}
    assert (k["shock"]["in_burst"], k["shock"]["of_burst"], k["shock"]["in_ordinary"]) == (2, 3, 0)
    assert (k["deal"]["in_burst"], k["deal"]["in_ordinary"], k["deal"]["of_ordinary"]) == (1, 1, 1)
    assert r["kinds"][0]["group"] == "shock" and not any(x["stands_out"] for x in r["kinds"])      # one ordinary filing read: too few to say
    assert [q["company"] for q in r["quotes"]] == ["One"] and "Silicon Valley Bank" in r["quotes"][0]["quote"]   # same words once


def test_nothing_read_is_none_not_zero(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    assert readings.summarise(["A-1"], [], {}, {}) is None
    assert readings.load(["A-1"]) == {}


def test_attach_handles_quotes_past_60k_and_missing_about(tmp_path, monkeypatch):
    import datetime as dt
    import os
    from kaiju import answer, filing_text as ft
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(ft.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    quote = "The company entered into an emergency credit agreement following bank closure."
    body = ("x" * 70_000) + quote + (" y" * 100)
    os.makedirs(ft._base(), exist_ok=True)
    pq.write_table(pa.table({"accession": ["0001-23-1"], "text": [body], "status": ["ok"]}),
                   os.path.join(ft._base(), "2023Q1.parquet"))
    G, M = len(readings.GROUPS), len(readings.MODS)
    fin = readings.GROUPS.index("financing")
    _shard(tmp_path / "readings" / "v7" / "2023Q1-000.parquet",
           [("0001-23-1", "s00001", 70_000, 70_000 + len(quote), 0.95, _one(fin, G), _one(0, M))])
    monkeypatch.setattr(answer, "_ordinary", lambda rows, f, as_of: ([], "none"))
    rows_fn = lambda *a, **k: [{"doc_id": "sec:0001-23-1", "cik": "1", "company": "Acme Corp", "ny_day": dt.date(2023, 3, 10)}]
    out = {"as_of": "2023-03-10T23:59:59+00:00", "stories": [{"members": [
        {"what": "burst", "source": "sec_8k", "code_system": "sec_8k_item", "code": "1.01",
         "window": ["2023-03-10", "2023-03-10"], "doc_ids": ["sec:0001-23-1"]}
    ]}]}
    readings.attach(out, rows=rows_fn)
    rd = out["stories"][0]["members"][0]["about"]["reading"]
    assert rd["quotes"] and rd["quotes"][0]["quote"] == quote
    assert rd["ordinary_read"] == 0
