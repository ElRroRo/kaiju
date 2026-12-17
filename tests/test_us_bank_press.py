"""US official bank-and-policy text sources (snapshot plan W1):
fdic_failures, fdic_press, fed_press, treasury_press.

All fixtures are real responses fetched 2026-11-24 and trimmed.
Pure ASCII by project convention.
"""

import datetime as dt
import gzip
import json
import pathlib

import pytest

from kaiju import backfill, capture, net, source_terms, textstore
from kaiju.textsources import fdic_failures, fdic_press, fed_press, treasury_press

FX = pathlib.Path(__file__).parent / "fixtures"
UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


# ---- 1. fdic_failures -------------------------------------------------------

def test_fdic_failures_rows_and_rewind():
    payload = json.loads((FX / "fdic_failures" / "mar_may_2023.json").read_text())
    recs = [x["data"] for x in payload["data"]]
    docs, ments = fdic_failures.rows_for(recs)
    assert len(docs) == len(ments) == 3

    by_cert = {d["meta"]["cert"]: d for d in docs}
    svb = by_cert[24735]
    assert svb["source"] == "fdic_failures"
    assert svb["kind"] == "bank_failure"
    assert svb["entity_ids"] == ["inst:fdic"]
    assert svb["raw_kept"] is False
    # 2023-03-10 is EST (UTC-5): 23:59:59 ET == 2023-03-11 04:59:59 UTC
    assert svb["published_at"] == dt.datetime(2023, 3, 11, 4, 59, 59, tzinfo=UTC)
    assert svb["meta"]["bank_name"] == "SILICON VALLEY BANK"
    assert svb["meta"]["cityst"] == "SANTA CLARA, CA"
    later = svb["meta"]["later"]
    assert later["acquirer"] == "FIRST-CITIZENS BANK & TRUST COMPANY" and later["resolution_code"] == "PA"
    for d in docs:                              # nothing learned after the failure day is in what a rewind reads
        m = next(x for x in ments if x["doc_id"] == d["doc_id"])
        read = json.dumps([d["title"], {k: v for k, v in d["meta"].items() if k != "later"}, m["what"], m["evidence"],
                           m["entity_text"]], default=str).upper()
        assert "FIRST-CITIZENS" not in read and "FLAGSTAR" not in read and "JPMORGAN" not in read
        assert "COST" not in read and "ACQUIRER" not in read and "BRIDGE" not in read
    assert svb["meta"]["assets_thousands"] == 209026000
    assert svb["meta"]["deposits_thousands"] == 175378000

    sig = by_cert[57053]
    # 2023-03-12 is EDT (UTC-4, DST started 2am): 23:59:59 ET == 2023-03-13 03:59:59 UTC
    assert sig["published_at"] == dt.datetime(2023, 3, 13, 3, 59, 59, tzinfo=UTC)
    assert sig["meta"]["bank_name"] == "SIGNATURE BANK"

    m_svb = next(m for m in ments if m["doc_id"] == svb["doc_id"])
    assert m_svb["mention_id"] == svb["doc_id"] + "#doc"
    assert m_svb["entity_id"] == "inst:fdic"
    assert m_svb["event_type"] == "bank_failure"
    assert m_svb["happened_on"] == "2023-03-10"

    fdic_failures.ingest(recs)
    assert textstore.summary("2023-03-11T04:59:58Z")["docs"] == 0
    assert textstore.summary("2023-03-11T04:59:59Z")["docs"] == 1
    assert textstore.summary("2023-03-13T04:00:00Z")["docs"] == 2


def test_fdic_failures_fetch_range_and_history_dedup():
    payload = json.loads((FX / "fdic_failures" / "mar_may_2023.json").read_text())
    calls = []

    def fake_fetch(url):
        calls.append(url)
        return payload

    res = fdic_failures.history(dt.date(2023, 3, 1), dt.date(2023, 5, 31), fetch=fake_fetch)
    assert res["new"] == 3 and res["errors"] == 0 and len(calls) == 1
    known = {r[0] for r in textstore.view(events=False).execute("SELECT doc_id FROM docs").fetchall()}
    res2 = fdic_failures.history(dt.date(2023, 3, 1), dt.date(2023, 5, 31), known=known, fetch=fake_fetch)
    assert res2["new"] == 0

    with pytest.raises(ValueError):
        fdic_failures.fetch_range(dt.date(2023, 3, 1), dt.date(2023, 3, 31), fetch=lambda u: {"oops": 1})

    st, info = fdic_failures.job_fdic_failures(dt.date(2023, 3, 15), set(), fetch=fake_fetch)
    assert st == "ok" and info["new"] == 3


# ---- 2. fdic_press ----------------------------------------------------------

def test_fdic_press_index_and_pages():
    idx_html = (FX / "fdic_press" / "index_2023_trim.html").read_text()
    entries = fdic_press.parse_year_index(idx_html, 2023)
    assert len(entries) == 11
    # Featured 2026 nav link must not be picked up in 2023 listing.
    assert all("/2023/" in e["url"] for e in entries)
    urls = {e["url"] for e in entries}
    assert "https://www.fdic.gov/news/press-releases/2023/pr23016.html" in urls
    assert "https://www.fdic.gov/news/press-releases/2023/pr23017.html" in urls
    assert "https://www.fdic.gov/news/press-releases/2023/pr23018.html" in urls

    p16 = fdic_press.parse_page((FX / "fdic_press" / "pr23016.html").read_text())
    assert p16["joint_release"] is False
    assert "Deposit Insurance National Bank of Santa Clara" in p16["summary"]
    assert "Share on Facebook" not in p16["text"]
    assert "Silicon Valley Bank" in p16["text"]

    p17 = fdic_press.parse_page((FX / "fdic_press" / "pr23017.html").read_text())
    assert p17["joint_release"] is True
    assert "Janet L. Yellen" in p17["text"]

    p18 = fdic_press.parse_page((FX / "fdic_press" / "pr23018.html").read_text())
    assert "Signature Bridge Bank" in p18["text"]


def test_fdic_press_history_caches_text_and_respects_time_rule():
    idx_html = (FX / "fdic_press" / "index_2023_trim.html").read_text()
    pages = {
        "https://www.fdic.gov/news/press-releases/2023": idx_html,
        "https://www.fdic.gov/news/press-releases/2023/pr23016.html": (FX / "fdic_press" / "pr23016.html").read_text(),
        "https://www.fdic.gov/news/press-releases/2023/pr23017.html": (FX / "fdic_press" / "pr23017.html").read_text(),
        "https://www.fdic.gov/news/press-releases/2023/pr23018.html": (FX / "fdic_press" / "pr23018.html").read_text(),
    }
    res = fdic_press.history(dt.date(2023, 3, 10), dt.date(2023, 3, 12), fetch=lambda u: pages[u])
    assert res["new"] == 3 and res["errors"] == 0

    con = textstore.view(events=False)
    rows = {r[0]: r for r in con.execute(
        "SELECT doc_id, kind, published_at, raw_kept, entity_ids FROM docs WHERE source='fdic_press'"
    ).fetchall()}
    assert rows["fdic_press:2023_pr23016"][1] == "press_release"
    assert rows["fdic_press:2023_pr23016"][2] == dt.datetime(2023, 3, 11, 4, 59, 59, tzinfo=UTC)
    assert rows["fdic_press:2023_pr23016"][3] is True
    assert list(rows["fdic_press:2023_pr23016"][4]) == ["inst:fdic"]
    assert rows["fdic_press:2023_pr23017"][1] == "joint_release"

    cached = gzip.open(pathlib.Path(textstore.root()) / "cache" / "fdic_press" / "2023_pr23016.txt.gz", "rt").read()
    assert "Silicon Valley Bank" in cached

    m_joint = con.execute("SELECT event_type, entity_id FROM mentions WHERE doc_id='fdic_press:2023_pr23017'").fetchone()
    assert m_joint == ("fdic_joint_release", "inst:fdic")

    # Pre-2018 range returns cleanly without hitting network.
    res_old = fdic_press.history(dt.date(2008, 9, 1), dt.date(2008, 9, 30), fetch=lambda u: 1 / 0)
    assert res_old["new"] == 0 and res_old["errors"] == 0

    # Daily capture job skips already known docs.
    known = set(rows)
    st, info = fdic_press.job_fdic_press(dt.date(2023, 3, 12), known, fetch=lambda u: pages[u], lookback_days=2)
    assert st == "ok" and info["new"] == 0


# ---- 3. fed_press -----------------------------------------------------------

def test_fed_press_parses_both_eras_and_release_times():
    idx23 = fed_press.parse_year_index((FX / "fed_press" / "index_2023_trim.html").read_text(), 2023)
    assert len(idx23) >= 10
    btfp = next(e for e in idx23 if e["url"].endswith("monetary20230312a.htm"))
    assert btfp["date"] == dt.date(2023, 3, 12)
    assert btfp["kind"] == "monetary"
    assert btfp["category"] == "Monetary Policy"

    idx01 = fed_press.parse_year_index((FX / "fed_press" / "index_2001_trim.html").read_text(), 2001)
    assert len(idx01) == 6
    assert {e["kind"] for e in idx01} == {"enforcement", "orders", "other"}

    # Exact release time: 6:15 p.m. EDT on 2023-03-12 -> 22:15:00 UTC.
    p_btfp = fed_press.parse_page((FX / "fed_press" / "monetary20230312a.htm").read_text(), dt.date(2023, 3, 12))
    assert p_btfp["published_at"] == dt.datetime(2023, 3, 12, 22, 15, 0, tzinfo=UTC)
    assert p_btfp["time_basis"] == "release_time"
    assert "Bank Term Funding Program" in p_btfp["text"]

    p_joint = fed_press.parse_page((FX / "fed_press" / "monetary20230312b.htm").read_text(), dt.date(2023, 3, 12))
    assert p_joint["published_at"] == dt.datetime(2023, 3, 12, 22, 15, 0, tzinfo=UTC)

    # "For immediate release" -> end of day ET.
    p_06 = fed_press.parse_page((FX / "fed_press" / "bcreg20061229a.htm").read_text(), dt.date(2006, 12, 29))
    assert p_06["published_at"] == dt.datetime(2006, 12, 30, 4, 59, 59, tzinfo=UTC)
    assert p_06["time_basis"] == "end_of_day_et"

    p_01 = fed_press.parse_page((FX / "fed_press" / "bhc20010212.htm").read_text(), dt.date(2001, 2, 12))
    assert p_01["published_at"] == dt.datetime(2001, 2, 13, 4, 59, 59, tzinfo=UTC)
    assert "MetLife" in p_01["text"]


def test_fed_press_skips_fed_text_urls_and_handles_offsite():
    idx23 = (FX / "fed_press" / "index_2023_trim.html").read_text()
    # Pretend fed_text already stored monetary20230312b.htm.
    textstore.append("documents", [{
        "doc_id": "fed:monetary20230312b", "source": "fed_text", "kind": "fomc_statement",
        "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20230312b.htm",
        "title": "Existing", "published_at": dt.datetime(2023, 3, 12, 22, 15, tzinfo=UTC),
        "recorded_at": textstore._now(), "entity_ids": ["inst:us-fed"], "language": "en",
        "chars": 10, "content_hash": "a" * 64, "raw_kept": False, "meta": {},
    }])

    pages = {
        "https://www.federalreserve.gov/newsevents/pressreleases/2023-press.htm": idx23,
        "https://www.federalreserve.gov/newsevents/pressreleases/monetary20230312a.htm": (
            FX / "fed_press" / "monetary20230312a.htm"
        ).read_text(),
    }
    res = fed_press.history(dt.date(2023, 3, 12), dt.date(2023, 3, 12), fetch=lambda u: pages[u])
    assert res["new"] == 1 and res["skipped_fed_text"] == 1 and res["errors"] == 0

    con = textstore.view(events=False)
    row = con.execute(
        "SELECT doc_id, kind, published_at, raw_kept, entity_ids FROM docs WHERE source='fed_press'"
    ).fetchone()
    assert row[0] == "fed_press:monetary20230312a"
    assert row[1] == "monetary"
    assert row[2] == dt.datetime(2023, 3, 12, 22, 15, 0, tzinfo=UTC)
    assert row[3] is True
    assert list(row[4]) == ["inst:us-fed"]

    cached = gzip.open(pathlib.Path(textstore.root()) / "cache" / "fed_press" / "monetary20230312a.txt.gz", "rt").read()
    assert "Bank Term Funding Program" in cached

    ment = con.execute("SELECT event_type, entity_id FROM mentions WHERE source='fed_press'").fetchone()
    assert ment == ("fed_monetary_policy", "inst:us-fed")

    # Off-site link (kansascityfed.org in index_2023_trim.html) must not be fetched.
    kc_entry = next(e for e in fed_press.parse_year_index(idx23, 2023) if "kansascityfed.org" in e["url"])
    res_kc = fed_press.history(kc_entry["date"], kc_entry["date"], fetch=lambda u: idx23 if "2023-press" in u else 1 / 0)
    assert res_kc["new"] == 1 and res_kc["errors"] == 0
    off = con.execute("SELECT raw_kept FROM docs WHERE url = ?", [kc_entry["url"]]).fetchone()
    assert off[0] is False


# ---- 4. treasury_press ------------------------------------------------------

def test_treasury_press_never_uses_early_cms_datetime_and_caches_text():
    manifest = json.loads((FX / "treasury_press" / "manifest_trim.json").read_text())
    shard = json.loads((FX / "treasury_press" / "shard_2026_2023_trim.json").read_text())
    jy1337 = (FX / "treasury_press" / "jy1337.html").read_text()

    assert len(treasury_press.shards_for(manifest, dt.date(2023, 3, 12), dt.date(2023, 3, 12))) == 1

    def fake_json(url):
        if url.endswith("manifest.json"):
            return manifest
        return shard

    res = treasury_press.history(
        dt.date(2023, 3, 12), dt.date(2023, 3, 12),
        fetch_json=fake_json, fetch_html=lambda u: jy1337,
    )
    assert res["new"] == 3 and res["errors"] == 0

    con = textstore.view(events=False)
    rows = {r[0]: r for r in con.execute(
        "SELECT doc_id, kind, published_at, raw_kept, entity_ids, meta FROM docs WHERE source='treasury_press'"
    ).fetchall()}
    joint = rows["treasury:jy1337"]
    # CMS datetime is 2023-03-12T17:47:47Z (early vs 6:15 p.m. EDT = 22:15Z).
    # published_at MUST be end of day ET: 2023-03-13T03:59:59Z.
    assert joint[1] == "press_release"
    assert joint[2] == dt.datetime(2023, 3, 13, 3, 59, 59, tzinfo=UTC)
    assert joint[3] is True
    assert list(joint[4]) == ["inst:us-treasury"]
    meta = json.loads(joint[5])
    assert meta["cms_datetime"] == "2023-03-12T17:47:47Z"
    assert "Janet L. Yellen" in meta["summary"]

    fsoc = rows["treasury:jy1338"]
    assert fsoc[1] == "readout"
    m_fsoc = con.execute("SELECT event_type, entity_id FROM mentions WHERE doc_id='treasury:jy1338'").fetchone()
    assert m_fsoc == ("treasury_readout", "inst:us-treasury")

    cached = gzip.open(pathlib.Path(textstore.root()) / "cache" / "treasury_press" / "jy1337.txt.gz", "rt").read()
    assert "Silicon Valley Bank" in cached

    # Daily capture job skips known docs.
    st, info = treasury_press.job_treasury_press(
        dt.date(2023, 3, 12), set(rows), fetch_json=fake_json, fetch_html=lambda u: jy1337, lookback_days=0
    )
    assert st == "ok" and info["new"] == 0


# ---- 5. registration --------------------------------------------------------

def test_all_four_sources_registered_in_terms_capture_backfill_and_net():
    names = ("fdic_failures", "fdic_press", "fed_press", "treasury_press")
    for n in names:
        e = source_terms.entry(n)
        assert e is not None and e["tier"] == "A" and e.get("terms_url") and e.get("terms_quote") and e.get("licence")
        assert n in capture.JOBS and n in capture.RUNNERS and capture.SOURCE_OF[n] == n
        assert n in backfill.RANGE_RUNNERS and n in backfill.SOURCES
    assert net.HOST_SPACING["www.fdic.gov"] >= 1.0
    assert "api.fdic.gov" in net.HOST_SPACING
    assert "www.federalreserve.gov" in net.HOST_SPACING
    assert "home.treasury.gov" in net.HOST_SPACING
