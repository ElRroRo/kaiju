"""Text sources of batch world-rest: European Parliament, EUR-Lex, TED, legislation.gov.uk, Statistics Canada.

Every fixture under tests/fixtures/{europarl,eurlex,ted,legislation_uk,statcan} is a real response saved
2026-11-05 (TED: trimmed of its per-notice link lists; the other files whole). Tests that edit a payload
(a wrong shape, a different date) start from that real payload.

Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import settings, textstore
from kaiju.textsources import europarl, eurlex, legislation_uk, statcan, ted

FIX = pathlib.Path(__file__).parent / "fixtures"
UTC = dt.timezone.utc


def jload(*p):
    return json.loads(FIX.joinpath(*p).read_text(encoding="utf-8"))


def tload(*p):
    return FIX.joinpath(*p).read_text(encoding="utf-8", errors="replace")


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(settings, "keys", lambda: {})


def stored(source):
    return textstore.view().execute("SELECT count(*) FROM raw_documents WHERE source=?", [source]).fetchone()[0]


# ---- European Parliament ----------------------------------------------------------

def test_europarl_parse_dates_and_titles():
    items = europarl.parse(jload("europarl", "adopted-2020-03.json"))
    assert [i["id"].rsplit("/", 1)[-1] for i in items] == ["TA-9-2020-0040", "TA-9-2020-0041", "TA-9-2020-0043", "TA-9-2020-0042"]
    assert items[1]["date"] == dt.date(2020, 3, 26)
    assert items[1]["title"].startswith("Allocation of slots at Community airports")
    assert items[0]["adopts"] == ["eli/dl/doc/B-9-2020-0124"]


def test_europarl_time_is_the_file_issue_instant_not_the_vote_day():
    # vote 2020-03-26, file put online 2020-03-31T12:55+02:00 (real): the text was not readable on the 26th
    item = europarl.parse(jload("europarl", "adopted-2020-03.json"))[1]
    assert europarl.published_at(item) == dt.datetime(2020, 3, 31, 10, 55, tzinfo=UTC)
    docs, ms = europarl.rows_for([item])
    assert docs[0]["meta"]["time_basis"] == "issued" and docs[0]["url"].endswith("TA-9-2020-0041_EN.html")
    assert ms[0]["event_type"] == "legislative_act" and ms[0]["entity_type"] == "legislature"


def test_europarl_old_import_stamp_falls_back_to_end_of_sitting_day():
    # for 2011 texts the API says issued=2024-10-29 (a bulk re-import): far past the 90-day window
    item = dict(europarl.parse(jload("europarl", "adopted-2020-03.json"))[1])
    item["issued"] = dt.datetime(2024, 10, 29, 15, 51, tzinfo=UTC)
    assert europarl.published_at(item) == dt.datetime(2020, 3, 26, 22, 59, 59, tzinfo=UTC)     # Brussels CET
    item["issued"] = None
    assert europarl.published_at(item) == dt.datetime(2020, 3, 26, 22, 59, 59, tzinfo=UTC)


def test_europarl_wrong_shape_raises_but_an_empty_window_is_an_answer():
    with pytest.raises(ValueError):
        europarl.parse({"error": "x"})
    p = jload("europarl", "adopted-2020-03.json")
    del p["data"][0]["document_date"]
    with pytest.raises(ValueError):
        europarl.parse(p)
    assert europarl.parse({"data": []}) == []


def test_europarl_history_skips_known_and_stores_once():
    page = jload("europarl", "adopted-2020-03.json")
    res = europarl.history(dt.date(2020, 3, 1), dt.date(2020, 3, 31), fetch=lambda url: page)
    assert res["new"] == 4 and res["first"] == dt.date(2020, 3, 10) and res["last"] == dt.date(2020, 3, 26)
    assert stored("europarl") == 4
    again = europarl.history(dt.date(2020, 3, 1), dt.date(2020, 3, 31), known={"europarl:TA-9-2020-0040"}, fetch=lambda url: page)
    assert again["new"] == 3
    empty = europarl.history(dt.date(2008, 9, 1), dt.date(2008, 10, 31), fetch=lambda url: {"data": []})
    assert empty["new"] == 0 and empty["first"] is None


# ---- EUR-Lex ----------------------------------------------------------------------

def test_eurlex_parse_and_time_is_the_oj_publication_day():
    acts = eurlex.parse(jload("eurlex", "sparql-2020-03-02-03.json"))
    assert len(acts) == 12 and acts[0]["celex"] == "32020D0286"
    assert acts[0]["date"] == dt.date(2020, 2, 27) and acts[0]["pub"] == dt.date(2020, 3, 2)      # signed 27 Feb, in the OJ 2 Mar
    docs, ms = eurlex.rows_for(acts[:1])
    assert docs[0]["published_at"] == dt.datetime(2020, 3, 2, 22, 59, 59, tzinfo=UTC)
    assert docs[0]["kind"] == "decision" and docs[0]["meta"]["act_date"] == "2020-02-27"
    assert docs[0]["url"] == "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32020D0286"
    assert ms[0]["event_type"] == "legislative_act"
    assert {eurlex.kind_of(a["type"]) for a in acts} == {"decision", "directive", "regulation"}


def test_eurlex_corrigenda_are_not_acts():
    payload = jload("eurlex", "sparql-2020-03-02-03.json")
    row = dict(payload["results"]["bindings"][0])
    row["celex"] = dict(row["celex"], value="32020R0100R(01)")
    payload["results"]["bindings"].append(row)
    assert len(eurlex.parse(payload)) == 12


def test_eurlex_wrong_shape_raises():
    with pytest.raises(ValueError):
        eurlex.parse({"boolean": True})
    with pytest.raises(ValueError):
        eurlex.parse("<html>blocked</html>")
    empty = {"head": {}, "results": {"bindings": []}}
    assert eurlex.parse(empty) == []                     # a weekend window


def test_eurlex_history_pages_until_a_short_page(monkeypatch):
    payload = jload("eurlex", "sparql-2020-03-02-03.json")
    monkeypatch.setattr(eurlex, "PAGE", 12)
    calls = []

    def fetch(q):
        calls.append(q)
        return payload if "OFFSET 0" in q else {"head": {}, "results": {"bindings": []}}
    res = eurlex.history(dt.date(2020, 3, 2), dt.date(2020, 3, 3), fetch=fetch)
    assert res["new"] == 12 and len(calls) == 2 and res["first"] == dt.date(2020, 3, 2)
    assert stored("eurlex") == 12
    again = eurlex.history(dt.date(2020, 3, 2), dt.date(2020, 3, 3), known={"eurlex:32020D0286"}, fetch=fetch)
    assert again["new"] == 11


# ---- TED --------------------------------------------------------------------------

def test_ted_floor_is_per_currency_and_value_is_kept_raw():
    ns = ted.parse(jload("ted", "search-2020-03-02.json"))
    assert len(ns) == 28
    kept = [n for n in ns if ted.keep(n)]
    assert len(kept) == 8
    ron = next(n for n in ns if n["publication-number"] == "100827-2020")
    assert ted.keep(ron) is True                                          # RON 2.67 bn clears the RON floor of 500 m
    assert ted.keep({"total-value": 150e6, "total-value-cur": ["HUF"]}) is False      # 150 m forints is ~EUR 0.4 m
    assert ted.keep({"total-value": 150e6, "total-value-cur": ["EUR"]}) is True
    assert ted.keep({"total-value": 5e9, "total-value-cur": ["XXX"]}) is False        # a currency we have no floor for
    assert ted.keep({"total-value-cur": ["EUR"]}) is False


def test_ted_rows_time_title_and_type():
    ron = next(n for n in ted.parse(jload("ted", "search-2020-03-02.json")) if n["publication-number"] == "100827-2020")
    docs, ms = ted.rows_for([ron])
    d = docs[0]
    assert d["doc_id"] == "ted:100827-2020" and d["published_at"] == dt.datetime(2020, 3, 2, 22, 59, 59, tzinfo=UTC)
    assert d["title"] == "Romania-Bucharest: Construction work for highways, roads"
    assert d["meta"]["total_value"] == 2671075471.0 and d["meta"]["currency"] == "RON"
    assert ms[0]["event_type"] == "contract_award" and ted.event_type("cn-standard") == "public_tender"
    assert ted.event_type("pin-only") == "tender_notice"


def test_ted_wrong_shape_raises_and_a_short_answer_is_not_trusted():
    with pytest.raises(ValueError):
        ted.parse({"error": "Too Many Requests"})
    page = jload("ted", "search-2020-03-02.json")
    lying = dict(page, totalNoticeCount=100)
    with pytest.raises(ValueError):
        ted.fetch_range(dt.date(2020, 3, 2), dt.date(2020, 3, 2),
                        fetch=lambda body: lying if body["page"] == 1 else dict(lying, notices=[]))


def test_ted_history_counts_what_the_floor_drops():
    page = jload("ted", "search-2020-03-02.json")
    res = ted.history(dt.date(2020, 3, 2), dt.date(2020, 3, 2), fetch=lambda body: page)
    assert res["new"] == 8 and res["dropped_below_floor"] == 20
    assert stored("ted") == 8


# ---- legislation.gov.uk -----------------------------------------------------------

def test_legislation_made_date_is_the_creation_date_not_the_import_date():
    items = legislation_uk.parse(tload("legislation_uk", "types-2020-p3.csv"))
    assert len(items) == 40
    si = next(i for i in items if i["path"] == "uksi/2020/1649")
    assert si["created"] == dt.date(2020, 12, 29)
    assert legislation_uk.made_date(si) == (dt.date(2020, 12, 29), "creation_date")


def test_legislation_time_uses_the_feed_instant_when_close_else_end_of_day():
    items = legislation_uk.parse(tload("legislation_uk", "types-2020-p3.csv"))
    si = next(i for i in items if i["path"] == "uksi/2020/1649")        # made 29 Dec, online 30 Dec 11:59 UTC
    assert legislation_uk.published_at(si) == dt.datetime(2020, 12, 30, 11, 59, 11, 58353, tzinfo=UTC)
    old = legislation_uk.parse(tload("legislation_uk", "types-2008-p1.csv"))[0]      # ukpga/2008/33, PUBLISHED midnight
    assert old["path"] == "ukpga/2008/33"
    assert legislation_uk.published_at(old) == dt.datetime(2008, 12, 18, 23, 59, 59, tzinfo=UTC)
    far = dict(si, published=dt.datetime(2023, 5, 17, 13, 58, tzinfo=UTC))        # imported years later
    assert legislation_uk.published_at(far) == dt.datetime(2020, 12, 29, 23, 59, 59, tzinfo=UTC)


def test_legislation_undated_items_use_published_only_inside_their_own_year():
    items = legislation_uk.parse(tload("legislation_uk", "types-2020-p3.csv"))
    fallback = [i for i in items if legislation_uk.made_date(i)[1] == "feed_published_fallback"]
    assert [i["path"] for i in fallback] == ["uksi/2020/1640", "wsi/2020/1633"]
    assert legislation_uk.made_date(fallback[0])[0] == dt.date(2020, 12, 23)
    imported = dict(fallback[0], published=dt.datetime(2023, 5, 17, 13, 58, tzinfo=UTC))
    assert legislation_uk.made_date(imported) == (None, "undated")
    with pytest.raises(ValueError):
        legislation_uk.rows_for([imported])


def test_legislation_wrong_shape_raises():
    with pytest.raises(ValueError):
        legislation_uk.parse("<html><body>Bad gateway</body></html>")


def test_legislation_history_reads_the_year_and_keeps_the_range():
    page = tload("legislation_uk", "types-2020-p3.csv")
    calls = []

    def fetch(url):
        calls.append(url)
        return page
    res = legislation_uk.history(dt.date(2020, 12, 28), dt.date(2020, 12, 31), fetch=fetch)
    assert res["new"] == 4 and res["seen"] == 40 and res["undated"] == 0 and len(calls) == 1
    assert "/ukpga+ukla+asp+anaw+asc+mwa+nia+uksi+ssi+wsi+nisr+nisi+ukcm+aosp/2020/data.csv" in calls[0]
    assert stored("legislation_uk") == 4


# ---- Statistics Canada ------------------------------------------------------------

@pytest.mark.parametrize("name,day,title", [
    ("dq010615a-eng.htm", dt.date(2001, 6, 15), "Consumer Price Index"),
    ("dq080915a-eng.htm", dt.date(2008, 9, 15), "National balance sheet accounts"),
    ("dq200310a-eng.htm", dt.date(2020, 3, 10), "Securities statistics, fourth quarter 2019"),
])
def test_statcan_three_page_templates(name, day, title):
    info = statcan.parse(tload("statcan", name), day)
    assert info["title"] == title and info["page_date"] == day


def test_statcan_summary_time_and_ids():
    day = dt.date(2020, 3, 10)
    info = statcan.parse(tload("statcan", "dq200310a-eng.htm"), day)
    assert info["summary"].startswith("Net issuances in the form of debt securities")
    info.update({"day": day, "letter": "a"})
    docs, ms = statcan.rows_for([info])
    assert docs[0]["doc_id"] == "statcan:200310a"
    assert docs[0]["url"] == "https://www150.statcan.gc.ca/n1/daily-quotidien/200310/dq200310a-eng.htm"
    assert docs[0]["published_at"] == dt.datetime(2020, 3, 11, 3, 59, 59, tzinfo=UTC)       # end of day, Toronto (EDT)
    assert ms[0]["event_type"] == "data_release"


def test_statcan_a_page_for_another_day_raises():
    with pytest.raises(ValueError):
        statcan.parse(tload("statcan", "dq200310a-eng.htm"), dt.date(2020, 3, 11))
    with pytest.raises(ValueError):
        statcan.parse("<html><body>Not found</body></html>", dt.date(2020, 3, 10))


def test_statcan_fetch_day_walks_letters_until_the_first_missing():
    page = tload("statcan", "dq200310a-eng.htm")
    asked = []

    def fetch(url):
        asked.append(url)
        return page if url.endswith(("a-eng.htm", "b-eng.htm")) else None
    got = statcan.fetch_day(dt.date(2020, 3, 10), fetch=fetch)
    assert [g["letter"] for g in got] == ["a", "b"] and len(asked) == 3
    assert statcan.fetch_day(dt.date(2020, 3, 10), fetch=lambda u: None) == []                 # a holiday
    again = statcan.fetch_day(dt.date(2020, 3, 10), known={"statcan:200310a"}, fetch=fetch)
    assert [g["letter"] for g in again] == ["b"]


def test_statcan_history_skips_weekends_and_stores_once():
    page = tload("statcan", "dq200310a-eng.htm")
    asked = []

    def fetch(url):
        asked.append(url)
        return page if "/200310/" in url and url.endswith("a-eng.htm") else None
    res = statcan.history(dt.date(2020, 3, 7), dt.date(2020, 3, 10), fetch=fetch)       # Sat..Tue
    assert res["new"] == 1 and res["days_with_new_issue"] == 1
    assert not any("/200307/" in u or "/200308/" in u for u in asked)
    assert stored("statcan") == 1


def test_europarl_tolerates_plain_uris_in_is_realized_by():
    from kaiju.textsources import europarl
    payload = {"data": [{"id": "eli/dl/doc/TA-9-2022-0237", "document_date": "2022-06-08",
                         "title_dcterms": {"en": "A title"},
                         "is_realized_by": ["eli/dl/doc/TA-9-2022-0237/ENG", {"language": "x/ENG", "title": {"en": "T"}}]}]}
    out = europarl.parse(payload)
    assert len(out) == 1 and out[0]["title"]


def test_europarl_reads_a_date_given_as_a_list():
    from kaiju.textsources import europarl
    payload = {"data": [{"id": "eli/dl/doc/TA-9-2022-0240", "document_date": ["2022-06-09"],
                         "title_dcterms": {"en": "A title"}, "is_realized_by": []}]}
    import datetime as _d
    assert europarl.parse(payload)[0]["date"] == _d.date(2022, 6, 9)
