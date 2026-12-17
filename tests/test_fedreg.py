"""Federal Register adapter (#50). Fixture: the real 2025-04-07 issue (first 40 documents).

Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import spine, textstore
from kaiju.textsources import fedreg

FIX = json.loads((pathlib.Path(__file__).parent / "fixtures" / "fedreg" / "2025-04-07.json").read_text())["results"]


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_the_reciprocal_tariff_order_is_a_tariff_change_by_the_white_house():
    ix = spine.Index(spine.institution_rows())
    docs, ms = fedreg.rows_for(FIX, index=ix)
    eo = next(m for m in ms if "Reciprocal Tariff" in m["what"])
    assert eo["event_type"] == "tariff_change" and eo["entity_id"] == "inst:us-gov"
    assert eo["published_at"] == dt.datetime(2025, 4, 8, 3, 59, 59, tzinfo=dt.timezone.utc)   # end of day ET


def test_proposed_rules_are_pending_and_rewind_waits_for_the_day_to_end():
    fedreg.ingest(FIX, index=spine.Index(spine.institution_rows()))
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM mentions WHERE modality='pending'").fetchone()[0] >= 1
    assert textstore.summary("2025-04-07T20:00:00Z")["docs"] == 0
    assert textstore.summary("2025-04-08T04:00:00Z")["docs"] == len(FIX)


def test_routine_trade_remedies_and_ice_are_not_tariff_changes():
    assert fedreg.event_type({"title": "Certain Steel Nails From Taiwan: Preliminary Results of Antidumping Duty"}) == "trade_remedy"
    assert fedreg.event_type({"title": "Interest Rate Paid on Cash Deposited to Secure U.S. Immigration and Customs "
                                       "Enforcement Bonds", "type": "Notice"}) == "regulatory_notice"
    assert fedreg.event_type({"title": "Regulating Imports With a Reciprocal Tariff",
                              "type": "Presidential Document"}) == "tariff_change"
    assert fedreg.event_type({"title": "Agency Information Collection Activities; Special Tariff Treatment",
                              "agencies": [{"name": "U.S. Customs and Border Protection"}]}) == "paperwork_notice"


def test_utility_tariffs_are_not_trade_tariffs():
    assert fedreg.event_type({"title": "Electronic Tariff Filings; Notice of Changes", "type": "Notice",
                              "agencies": [{"name": "Federal Energy Regulatory Commission"}]}) == "regulatory_notice"
    assert fedreg.event_type({"title": "Regulating Imports With a Reciprocal Tariff", "type": "Presidential Document",
                              "agencies": [{"name": "Executive Office of the President"}]}) == "tariff_change"
