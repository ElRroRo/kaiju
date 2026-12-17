"""FDA press announcements: three generations of page, the feed, the list, and the archive tool.

Fixtures are real pages fetched 2026-11-24 and trimmed. Pure ASCII by project convention.
"""

import datetime as dt
import gzip
import pathlib

import pytest

from kaiju import backfill, capture, catalogue, net, source_terms, textstore
from kaiju.textsources import fda_press
try:
    from tools import fda_archive
except ImportError:                 # the public copy leaves the one-off archive loader out
    fda_archive = None
needs_archive = pytest.mark.skipif(fda_archive is None, reason="tools/fda_archive.py is not in this copy")

FX = pathlib.Path(__file__).parent / "fixtures" / "fda_press"
UTC = dt.timezone.utc


def page(name):
    return (FX / name).read_text()


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


@pytest.mark.parametrize("name,title,date,start,end", [
    ("ucm149557.html", "FDA Clears Rapid Test for Avian Influenza A Virus in Humans", dt.date(2009, 4, 7),
     "The U.S. Food and Drug Administration today cleared", "Sunnyvale, Calif."),
    ("ucm568923.html", "FDA announces comprehensive regulatory plan to shift trajectory of tobacco-related disease, death",
     dt.date(2017, 7, 28), "The U.S. Food and Drug Administration today announced a new comprehensive plan", "regulating tobacco products."),
    ("live.html", "FDA Approves First Treatment for Limb-Girdle Muscular Dystrophy Type 2I/R9", dt.date(2026, 11, 23),
     "The U.S. Food and Drug Administration today approved Welgemda", ""),
])
def test_three_generations_of_page(name, title, date, start, end):
    p = fda_press.parse_page(page(name))
    assert (p["title"], p["date"]) == (title, date)
    assert p["text"].startswith(start) and end in p["text"][-200:]
    assert p["summary"].startswith(start)
    assert "Inquiries" not in p["text"] and "301-796" not in p["text"]


def test_not_a_dated_release_is_not_stored():
    assert fda_press.parse_page("<html><title>Press Announcements | FDA</title><p>Archive</p></html>") is None
    assert fda_press.row_for("https://www.fda.gov/news-events/press-announcements/x-y-z", "<title>T | FDA</title>For Immediate Release: soon") is None


def test_spanish_version_is_not_a_second_event():
    es = ("<title>La FDA aprueba la primera vacuna contra el COVID-19 | FDA</title><h1>x</h1><p>For Immediate Release:</p><p>August 23, 2021</p>"
          "<p>La Administracion de Alimentos y Medicamentos de los Estados Unidos aprobo hoy la primera vacuna contra el COVID-19 para la "
          "prevencion de la enfermedad en las personas de 16 anos o mas.</p>")
    assert fda_press.parse_page(es)["date"] == dt.date(2021, 8, 23)
    assert fda_press.row_for("https://www.fda.gov/news-events/press-announcements/la-fda-aprueba", es) is None


@pytest.mark.parametrize("title,body", [
    ("FDA \u66f4\u65b0\u5065\u5eb7\u5ba3\u7a31", "FDA \u4eca\u5929\u66f4\u65b0\u4e86\u5065\u5eb7\u5ba3\u7a31 (Food and Drug Administration). " * 3 + "\u66f4\u65b0\u4e86\u5065\u5eb7" * 30),
    ("A FDA divulga recomendacoes para reduzir o risco", "A FDA divulga hoje recomendacoes para reduzir o risco da transmissao do virus por meio de produtos. " * 5),
    ("FDA Mengalami Kemajuan di Era Baru", "FDA mengalami kemajuan di era baru keamanan pangan yang lebih cerdas dan memfinalisasi aturan dasar. " * 5)])
def test_other_translations_are_not_stored(title, body):
    page_html = "<title>%s | FDA</title><p>For Immediate Release:</p><p>August 23, 2021</p><p>%s</p>" % (title, body)
    assert fda_press.parse_page(page_html)["date"] == dt.date(2021, 8, 23)
    assert fda_press.row_for("https://www.fda.gov/news-events/press-announcements/x-y", page_html) is None


def test_split_release_line_and_commissioner_statement():
    for line in ("<strong>For&nbsp;Immediate <span>Release</span>:</strong> May 14, 2013", "For Immediate&#160; Release: May 14, 2013".replace("&#160;", "\xa0")):
        assert fda_press.parse_page("<title>T</title><p>%s</p><p>%s</p>" % (line, "The agency approved it. " * 9))["date"] == dt.date(2013, 5, 14)
    st = ("<title>FDA Commissioner Removes Breast Cancer Indication from Avastin Label</title><h2>COMMISSIONER STATEMENT</h2>"
          "<p>FDA Commissioner Removes Breast Cancer Indication from Avastin Label</p><p>Date: November 18, 2011</p><p>%s</p>"
          % ("FDA Commissioner Margaret Hamburg is revoking the approval of the indication. " * 5))
    p = fda_press.parse_page(st)
    assert p["date"] == dt.date(2011, 11, 18) and p["text"].startswith("FDA Commissioner Margaret Hamburg is revoking")
    assert fda_press.parse_page("<title>T</title><h2>COMMISSIONER STATEMENT</h2><p>On November 18, 2011 it ended.</p>") is None


@needs_archive
def test_one_release_under_two_titles_is_stored_once():
    body = " ".join("word%s the agency approved the first of %s tests." % (chr(97 + i), chr(98 + i)) for i in range(20))
    pages = {"ucm1": _release("July 10, 2009", title="FDA approves Gadavist").replace("The U.S. Food", body + " The U.S. Food"),
             "other-name-of-it": _release("July 10, 2009", title="FDA approves imaging agent").replace("The U.S. Food", body + " The U.S. Food")}
    found = {"ucm1": ("20100101000000", "o", "https://www.fda.gov/NewsEvents/Newsroom/PressAnnouncements/ucm1.htm"),
             "other-name-of-it": ("20190601000000", "o", "https://www.fda.gov/news-events/press-announcements/other-name-of-it")}
    rows, count = fda_archive.plan(found, set(), set(), pages.get)
    assert [r[0] for r in rows] == [found["ucm1"][2]] and count["same text as another release of the day"] == 1 and count["new"] == 1
    rows, count = fda_archive.plan(found, {"fda_press:ucm1"}, {fda_press.same_release("FDA approves Gadavist", "2009-07-10")}, pages.get)
    assert rows == [] and count["already stored"] == 1                                       # a second run adds nothing


@needs_archive
def test_the_move_to_the_new_site_shifted_some_dates():
    link = "https://www.fda.gov/news-events/press-announcements/%s"
    old = "https://www.fda.gov/NewsEvents/Newsroom/PressAnnouncements/ucm1.htm"
    pages = {"ucm1": _release("June 15, 2018"), "same-title-day-before": _release("June 14, 2018"), "same-title-month-later": _release("July 14, 2018"),
             "new-site-only-a": _release("June 1, 2019", title="FDA Infant Update"), "new-site-only-b": _release("June 2, 2019", title="FDA Infant Update")}
    found = {k: ("20190701000000", "o", old if k == "ucm1" else link % k) for k in pages}
    rows, count = fda_archive.plan(found, set(), set(), pages.get)
    assert sorted(fda_press.slug_for(r[0]) for r in rows) == ["new-site-only-a", "new-site-only-b", "same-title-month-later", "ucm1"]
    assert count["second address of a release"] == 1
    made = [fda_press.row_for(r[0], r[1], keep_text=False, text_as_of=r[2])[0] for r in rows]
    again, count = fda_archive.plan(found, {d["doc_id"] for d in made}, {fda_press.same_release(d["title"], d["meta"]["date"]) for d in made}, pages.get)
    assert again == [] and count["already stored"] == 4


def test_contacts_and_labels():
    p = fda_press.parse_page("<title>T</title><p class='release-type'>FDA News Release FDA approves a statement test</p><p>For Immediate Release: May 20, 2014</p>"
                             "<p>Media Inquires: A. Person, 301-796-4763; a.person@fda.hhs.gov, and many more words in the same long line of contacts</p>"
                             "<p>a.person@fda.hhs.gov</p><p>%s</p>" % ("The agency approved it. " * 9))
    assert p["release_type"] == "FDA News Release" and p["text"].startswith("The agency approved it.")


def test_periodic_lists_are_roundups():
    assert fda_press._kind("FDA News Release", "FDA Consumer Health Information Updates") == "roundup"
    assert fda_press._kind("FDA News Release", "FDA Approves First Roundup") == "press_release"


def test_row_time_rule_and_text(tmp_path):
    url = "https://www.fda.gov/news-events/press-announcements/limb-girdle"
    doc, m = fda_press.row_for(url, page("live.html"), text_as_of="20261124000000")
    assert doc["published_at"] == dt.datetime(2026, 11, 24, 4, 59, 59, tzinfo=UTC)          # 23:59:59 New York, EST
    assert doc["doc_id"] == "fda_press:limb-girdle" and doc["kind"] == "press_release" and doc["entity_ids"] == ["inst:fda"]
    assert doc["meta"]["text_as_of"] == "20261124000000" and m["event_type"] == "fda_press_release"
    kept = gzip.open(pathlib.Path(textstore.root()) / "cache" / "fda_press" / "limb-girdle.txt.gz", "rt").read()
    assert kept.startswith("The U.S. Food and Drug Administration today approved Welgemda")
    assert catalogue.SOURCE_DEFAULTS["fda_press"][0] == "fda_press"


def test_statements_and_roundups_keep_their_kind():
    assert [fda_press._kind(x) for x in ("FDA Statement", "FDA Roundup", "FDA In Brief", "FDA News Release", "Press Release")] == [
        "statement", "roundup", "roundup", "press_release", "press_release"]


def test_dates_and_addresses():
    for s in ("Jan. 28, 2009", "January 28, 2009", "January 28 2009", "Immediate Release: Jan 28, 2009"):
        assert fda_press.parse_date(s) == dt.date(2009, 1, 28), s
    assert fda_press.parse_date("Sept. 3, 2014") == dt.date(2014, 9, 3)
    assert fda_press.parse_date("February 30, 2009") is None
    assert fda_press.slug_for("http://www.fda.gov:80/NewsEvents/Newsroom/PressAnnouncements/2009/UCM149557.htm") == "ucm149557"
    assert fda_press.slug_for("https://www.fda.gov/news-events/press-announcements/a-b-c?utm=1") == "a-b-c"


def _release(date_html, title="FDA Approves New Indication for Crestor", extra=""):
    return ("<html><head><title>%s</title></head><body><p>For Immediate Release: %s</p>%s<p>FDA Approves New Indication for Crestor</p>"
            "<p>%s</p></body></html>" % (title, date_html, extra, "The U.S. Food and Drug Administration approved a new indication. " * 8))


def test_dates_as_fda_typed_them():
    for s, d in (("Feb.9, 2010", (2010, 2, 9)), ("<strong>Nov.&nbsp; 30</strong>, 2010", (2010, 11, 30)), ("Sept.30, 2009", (2009, 9, 30)),
                 ("Sept. 16. 2010", (2010, 9, 16))):
        assert fda_press.parse_page(_release(s))["date"] == dt.date(*d), s
    far = _release("<p>Media Inquiries: A. Person, 301-796-2805, Trade Inquiries: B. Person, 240-402-1407</p>", extra="<p>On Aug. 24, 2011, it began.</p>")
    assert fda_press.parse_page(far) is None                                                 # a date in the news is not the release's date


def test_empty_title_takes_the_heading_in_the_body():
    p = fda_press.parse_page(_release("July 10, 2009", title=""))
    assert p["title"] == "FDA Approves New Indication for Crestor" and p["text"].startswith("The U.S. Food and Drug")


def test_date_later_than_the_archive_copy_uses_the_copy():
    url = "https://www.fda.gov/NewsEvents/Newsroom/PressAnnouncements/ucm236538.htm"
    doc, m = fda_press.row_for(url, _release("Dec. 15, 2010"), keep_text=False, text_as_of="20101212223638")
    assert doc["meta"]["date"] == "2010-12-12" and doc["meta"]["stated_date"] == "2010-12-15" and doc["meta"]["time_basis"] == "archive_copy"
    assert doc["published_at"] == dt.datetime(2010, 12, 13, 4, 59, 59, tzinfo=UTC)
    doc, m = fda_press.row_for(url, _release("Dec. 15, 2011"), keep_text=False, text_as_of="20101212223638")
    assert doc["meta"]["date"] == "2011-12-15"                                               # a year off: the plan refuses it
    doc, m = fda_press.row_for(url, _release("Dec. 10, 2010"), keep_text=False, text_as_of="20101212223638")
    assert doc["meta"]["time_basis"] == "end_of_day_et" and "stated_date" not in doc["meta"]


def test_feed_list_and_daily_job():
    r = fda_press.parse_rss(page("rss.xml"))
    assert len(r) == 2 and r[0]["date"] == dt.date(2026, 11, 23) and r[0]["url"].startswith("https://")
    rows = fda_press.parse_listing(page("listing.html"))
    assert len(rows) >= 5 and rows[0]["title"].startswith("FDA Approves First Treatment for Limb-Girdle")
    asked = []

    def fetch(u):
        asked.append(u)
        return page("rss.xml") if u == fda_press.RSS else page("live.html")
    st, info = fda_press.job_fda_press(dt.date(2026, 11, 24), set(), fetch=fetch)
    assert st == "ok" and info["new"] == 2 and len(asked) == 3
    con = textstore.view(dt.datetime.now(UTC), events=False)
    known = {x[0] for x in con.execute("SELECT doc_id FROM raw_documents WHERE source='fda_press'").fetchall()}
    con.close()
    assert len(known) == 2
    asked.clear()
    st, info = fda_press.job_fda_press(dt.date(2026, 11, 24), known, fetch=fetch)
    assert info["new"] == 0 and asked == [fda_press.RSS]                                    # nothing is fetched twice
    st, info = fda_press.job_fda_press(dt.date(2026, 11, 24), set(), fetch=lambda u: page("rss.xml") if u == fda_press.RSS else 1 / 0)
    assert st == "partial" and info["errors"] == 2


def test_history_stops_at_the_start_date():
    asked = []

    def fetch(u):
        asked.append(u)
        return page("listing.html") if "fda-newsroom" in u else page("live.html")
    res = fda_press.history(dt.date(2026, 11, 23), dt.date(2026, 11, 23), fetch=fetch)
    assert res["listed"] == 2 and res["new"] == 2 and sum("fda-newsroom" in u for u in asked) <= 2


def test_registered_and_polite():
    assert "fda_press" in capture.RUNNERS and "fda_press" in backfill.RANGE_RUNNERS
    e = source_terms.REGISTRY["fda_press"]
    assert e["tier"] == "A" and "public domain" in e["terms_quote"]
    assert net.HOST_SPACING["www.fda.gov"] >= 30 and net.HOST_SPACING["web.archive.org"] >= 5
    assert "@" not in fda_press.GENERIC["User-Agent"] and "kaiju" not in fda_press.GENERIC["User-Agent"].lower()


@needs_archive
def test_archive_addresses_keep_the_earliest_copy():
    got = fda_archive.addresses([
        "k1 20100101000000 http://www.fda.gov/NewsEvents/Newsroom/PressAnnouncements/2009/ucm149557.htm",
        "k2 20090801000000 http://www.fda.gov:80/NewsEvents/Newsroom/PressAnnouncements/ucm149557.htm",
        "k3 20100101000000 http://www.fda.gov/NewsEvents/Newsroom/PressAnnouncements/2009/default.htm",
        "k4 20241023142342 https://www.fda.gov/news-events/press-announcements/some-long-release-name?utm_x=1",
        "k5 20241023142342 https://www.fda.gov/news-events/press-announcements/some-long-release-name%22",
        "k6 20241023142342 https://www.fda.gov/news-events/press-announcements/fda", "broken"])
    assert sorted(got) == ["some-long-release-name", "ucm149557"]
    assert got["ucm149557"][0] == "20090801000000" and got["ucm149557"][2].startswith("https://www.fda.gov/NewsEvents/")
    assert got["some-long-release-name"][2] == "https://www.fda.gov/news-events/press-announcements/some-long-release-name"


@needs_archive
def test_archive_plan_drops_second_addresses_and_impossible_dates():
    old = ("20180101000000", "o", "https://www.fda.gov/NewsEvents/Newsroom/PressAnnouncements/ucm568923.htm")
    new = ("20190601000000", "o", "https://www.fda.gov/news-events/press-announcements/fda-announces-plan")
    early = ("20170101000000", "o", "https://www.fda.gov/news-events/press-announcements/dated-after-its-copy")
    found = {"ucm568923": old, "fda-announces-plan": new, "dated-after-its-copy": early, "not-there-yet": new}
    rows, count = fda_archive.plan(found, set(), set(), lambda s: None if s == "not-there-yet" else page("ucm568923.html"))
    assert [r[0] for r in rows] == [old[2]]
    assert count["second address of a release"] == 1 and count["date after its own archive copy"] == 1 and count["not fetched"] == 1
    rows, count = fda_archive.plan(found, {"fda_press:ucm568923"}, {fda_press.same_release(
        "FDA announces comprehensive regulatory plan to shift trajectory of tobacco-related disease, death", "2017-07-28")},
        lambda s: page("ucm568923.html"))
    assert rows == [] and count["already stored"] == 1                                       # a second run adds nothing
