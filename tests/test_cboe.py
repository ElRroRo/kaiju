"""Cboe index history adapter, against the first and last rows of the REAL files.

Pure ASCII by project convention.
"""

import datetime as dt
import pathlib

import pytest

from kaiju import net, settings
from kaiju.adapters import cboe

FX = pathlib.Path(__file__).parent / "fixtures" / "cboe"


def _read(name):
    return (FX / name).read_text().replace("\r", "")


def test_ohlc_file_stores_the_close(monkeypatch):
    monkeypatch.setattr(cboe, "MIN_ROWS", 5)
    obs = cboe.parse(_read("VIX_History.csv"), "VIX")
    assert obs[dt.date(1990, 1, 2)] == 17.24 and obs[dt.date(1990, 1, 9)] == 22.2
    assert obs[dt.date(2026, 11, 3)] == 20.83                  # CLOSE, not the 21.66 open or 21.91 high
    assert len(obs) == 10


def test_single_column_file(monkeypatch):
    monkeypatch.setattr(cboe, "MIN_ROWS", 3)
    obs = cboe.parse(_read("VVIX_History.csv"), "VVIX")
    assert obs[dt.date(2006, 3, 6)] == 71.73
    assert max(obs) == dt.date(2026, 11, 3) and obs[max(obs)] == 107.4


def test_changed_header_or_short_file_raises():
    with pytest.raises(net.NetError):
        cboe.parse("DATE,OPEN,CLOSE\n01/02/1990,1,2\n", "VIX")
    with pytest.raises(net.NetError):
        cboe.parse("DATE,VVIX\n03/06/2006,71.7\n", "SKEW")     # wrong symbol column
    with pytest.raises(net.NetError):
        cboe.parse(_read("VIX_History.csv"), "VIX")            # only 10 rows, below the 100-row floor
    with pytest.raises(net.NetError):
        cboe.parse("", "VIX")


def test_cboe_is_off_by_default_and_recommended():
    from kaiju import source_terms
    assert "cboe" in source_terms.DEFAULT_OFF
    card = source_terms.setup_card("cboe")
    assert card["default_on"] is False and card["flair"] == source_terms.RECOMMENDED_LABEL
    assert "store" in card["terms_quote"]


def test_adapter_fails_when_no_file_answers(monkeypatch):
    def boom(url, **kw):
        raise net.NetError("HTTP 403", status=403, url=url)
    monkeypatch.setattr(cboe.net, "get", boom)

    class Ctx:
        def note(self, *a):
            pass
    with pytest.raises(net.NetError):
        list(cboe.fetch(Ctx()))
