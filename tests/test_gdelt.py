"""GDELT GKG records as headline-level mentions (#52). Pure ASCII by project convention."""

import datetime as dt
import io
import zipfile

import pytest

from kaiju import eventbuild, explain, textstore
from kaiju.textsources import gdelt


def gkg_zip(rows):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.gkg.csv", "\n".join("\t".join(r) for r in rows))
    return buf.getvalue()


def row(gid, date, title, themes, loc="1#United States#US#US##38#-97#US"):
    r = [""] * 27
    r[0], r[1], r[3], r[4] = gid, date, "example.com", "https://example.com/" + gid
    r[8], r[10], r[15] = themes, loc, "-4.2,1,5"
    r[26] = "<PAGE_TITLE>%s</PAGE_TITLE>" % title
    return r


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_parse_keeps_economic_titled_records_only():
    data = gkg_zip([row("1", "20250402210000", "Trump announces sweeping reciprocal tariffs", "TAX_TARIFF,10;ECON_TRADE,4"),
                    row("2", "20250402210000", "Local team wins final", "SPORTS,3"),
                    row("3", "20250402210000", "", "TAX_TARIFF,1")])
    recs = gdelt.parse_gkg(data)
    assert [r["gkg_id"] for r in recs] == ["1"] and recs[0]["event_type"] == "tariff_change"
    assert recs[0]["countries_fips"] == ["US"]


def test_headline_explains_the_next_day_equity_fall(monkeypatch):
    monkeypatch.setattr('kaiju.settings.load', lambda: {'text_scope': 'all'})       # GDELT is outside the US alpha
    data = gkg_zip([row("1", "20250402210000", "Trump announces sweeping reciprocal tariffs", "TAX_TARIFF,10")])
    n = gdelt.ingest_day(dt.date(2025, 4, 2), step_minutes=1440, fetch=lambda u: data)
    assert n == 1
    eventbuild.build()
    r = explain.explain("S&P 500, close (Yahoo, ^GSPC)", dt.date(2025, 4, 3), countries=["US"])
    top = r["events"][0]
    assert top["event_type"] == "tariff_change" and top["why"]["place"] == 1.0
    assert textstore.summary("2025-04-02T20:59:59Z")["docs"] == 0


def test_holdings_spam_is_dropped_and_copies_share_an_event():
    assert gdelt.is_spam("Wells Fargo & Company MN Has $1.24 Billion Position in iShares S&P 500 Value ETF")
    assert gdelt.is_spam("Hurlow Wealth Management Group Inc. Increases Position in Vanguard S&P 500 ETF")
    assert not gdelt.is_spam("S&P 500 sees worst day since 2020 after Trump's sweeping tariff announcement")
    t = "S&P 500 sees worst day since 2020 after Trump's sweeping tariff announcement"
    data = gkg_zip([row("1", "20250404000000", t, "TAX_TARIFF,1"), row("2", "20250404010000", t, "TAX_TARIFF,1")])
    gdelt.ingest_day(dt.date(2025, 4, 4), step_minutes=1440, fetch=lambda u: data)
    eventbuild.build()
    con = textstore.view()
    assert con.execute("SELECT count(*), max(n_mentions) FROM event_view").fetchone() == (1, 2)


def test_collapse_keeps_one_record_per_day_and_headline_and_drops_single_outlet():
    def rec(i, date, title, outlet):
        return {"gkg_id": "g%d" % i, "date": date, "outlet": outlet, "url": "u%d" % i, "title": title,
                "themes": [], "orgs": [], "countries_fips": ["US"], "tone": "0", "event_type": "market_move"}
    recs = [rec(1, "20200316140000", "Stocks plunge as Fed cuts rates", "a.com"),
            rec(2, "20200316120000", "Stocks plunge as Fed cuts rates!", "b.com"),
            rec(3, "20200316150000", "Stocks plunge as Fed cuts rates", "a.com"),
            rec(4, "20200316150000", "Local fair cancelled", "c.com"),
            rec(5, "20200317010000", "Stocks plunge as Fed cuts rates", "a.com")]
    out = gdelt.collapse_copies(recs)
    assert [(r["gkg_id"], r["copies"], r["n_outlets"]) for r in out] == [("g2", 3, 2)]
    docs, _ = gdelt.rows_for(out)
    assert docs[0]["meta"]["copies"] == 3 and docs[0]["meta"]["n_outlets"] == 2
