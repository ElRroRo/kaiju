"""BIS central bankers' speeches (cb-text). Fixtures are real: a trimmed slice of the yearly CSVs (7 speeches,
1996-2022, text cut to 700 characters), the first three cards of the live listing page, and the head of one
speech page.

Pure ASCII by project convention.
"""

import datetime as dt
import io
import pathlib
import zipfile

import pytest

from kaiju import textstore
from kaiju.textsources import bis

FX = pathlib.Path(__file__).parent / "fixtures" / "bis_speeches"
CSV = (FX / "speeches_trim.csv").read_text(encoding="utf-8")
LISTING = (FX / "listing_trim.html").read_text(encoding="utf-8")
PAGE = (FX / "speech_page_head.html").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def _zip_of(text, name="speeches_x.csv"):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(name, text)
    return b.getvalue()


def test_review_code_gives_the_posting_date_across_centuries():
    assert bis.code_date("r090623c") == dt.date(2009, 6, 23)
    assert bis.code_date("r970211a") == dt.date(1997, 2, 11)
    assert bis.code_date("r010405d") == dt.date(2001, 4, 5)
    assert bis.review_code("https://www.bis.org/review/r090623c.pdf") == "r090623c"


def test_published_at_is_the_day_after_the_later_of_speech_and_review_code_in_basel_time():
    rows = {bis.review_code(s["url"]): s for s in bis.parse_csv(CSV)}
    when, basis = bis.published_at(rows["r010405d"])        # speech 2001-04-03, code 2001-04-05 -> 04-06 end of day
    assert when == dt.datetime(2001, 4, 6, 21, 59, 59, tzinfo=dt.timezone.utc) and basis == "review_code+1d"   # CEST
    when, _ = bis.published_at(rows["r970211a"])            # a 1996 speech posted in February 1997
    assert when.year == 1997 and when.month == 2 and when.day == 12 and when.hour == 22        # CET: 23:59 -> 22:59Z


def test_ingest_keeps_summary_and_link_not_text_and_attributes_the_institution():
    bis.ingest(bis.parse_csv(CSV))
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE source='bis_speeches'").fetchone()[0] == 7
    assert con.execute("SELECT count(*) FROM docs WHERE raw_kept").fetchone()[0] == 0
    assert con.execute("SELECT min(chars) FROM docs").fetchone()[0] > 0
    assert con.execute("SELECT count(*) FROM mentions WHERE event_type='central_bank_speech'").fetchone()[0] == 7
    # a description that names the Swiss National Bank only resolves to nobody we know; one naming the ECB would resolve
    assert bis.institution_in("Speech by Mr X, President of the European Central Bank, at Y.")[0] == "inst:ecb"
    assert bis.institution_in("Governor of the Swiss National Bank")[0] is None


def test_history_reads_the_year_before_and_skips_known():
    calls = []

    def fetch(year):
        calls.append(year)
        return _zip_of(CSV)

    res = bis.history(dt.date(2009, 6, 1), dt.date(2009, 6, 30), fetch=fetch)
    assert calls == [2008, 2009]                  # the previous year's file can hold a January posting
    assert res["new"] == 1 and res["errors"] == 0          # r090623c (posted 2009-06-23), once, not twice
    known = {"bis:r090623c"}
    assert bis.history(dt.date(2009, 6, 1), dt.date(2009, 6, 30), known=known, fetch=fetch)["new"] == 0


def test_a_bad_year_is_reported_not_swallowed():
    res = bis.history(dt.date(2009, 6, 1), dt.date(2009, 6, 30), fetch=lambda y: b"not a zip")
    assert res["errors"] == 2 and res["new"] == 0


def test_changed_or_empty_files_raise():
    with pytest.raises(ValueError):
        bis.parse_csv("")
    with pytest.raises(ValueError):
        bis.parse_csv("url,title,description,date,text,author\n")
    with pytest.raises(ValueError):
        bis.parse_csv("<html>blocked</html>")
    with pytest.raises(ValueError):
        bis.parse_listing("<html>no cards</html>")
    with pytest.raises(ValueError):
        bis.page_time("<html></html>")


def test_listing_cards_and_page_time():
    cards = bis.parse_listing(LISTING)
    assert len(cards) == 3 and all(c["date"] == dt.date(2026, 11, 3) for c in cards[:2])
    assert cards[0]["url"].startswith("https://www.bis.org/speeches/2026")
    assert bis.page_time(PAGE) == dt.datetime(2026, 11, 3, 12, 0, tzinfo=dt.timezone.utc)   # 13:00+0100


def test_daily_job_uses_the_exact_page_time_and_skips_known():

    def fetch(url):
        return LISTING if url.startswith(bis.LISTING) else PAGE

    status, info = bis.job_bis_speeches(dt.date(2026, 11, 3), set(), fetch=fetch, pages=1)
    assert status == "ok" and info["new"] == 3
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE published_at = TIMESTAMPTZ '2026-11-03 12:00:00+00'").fetchone()[0] == 3
    known = {"bis:" + c["url"].rsplit("/", 1)[-1] for c in bis.parse_listing(LISTING)}
    assert bis.job_bis_speeches(dt.date(2026, 11, 3), known, fetch=fetch, pages=1)[1]["new"] == 0
