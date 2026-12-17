"""Small parsing rules in the source adapters."""
import datetime as dt

import pytest

from kaiju import net
from kaiju.adapters import tcmb, unctad, usda


def test_a_marketing_year_is_not_march():
    assert usda._period({"year": "2024", "reference_period_desc": "MARKETING YEAR"}) is None
    assert usda._period({"year": "2024", "reference_period_desc": "MAR"}) == dt.date(2024, 3, 1)


def test_tcmb_month_year_and_thousands_commas():
    assert tcmb._date("01-2026") == dt.date(2026, 1, 1)
    assert tcmb._date("2026-1") == dt.date(2026, 1, 1)
    assert tcmb._date("15-03-2026") == dt.date(2026, 3, 15)
    assert tcmb._number("12,5") == 12.5 and tcmb._number("1,234.5") == 1234.5 and tcmb._number("7") == 7.0


@pytest.mark.parametrize("member", ["../x.csv", "a/b.csv", "", "/etc/passwd"])
def test_an_archive_member_must_be_a_plain_name(member):
    with pytest.raises(net.NetError, match="plain file name"):
        unctad.extract_7z(b"not used", member)
