"""Fama-French 49: exact SIC lookup, and the day's industries read as known later. Pure ASCII."""
import datetime as dt
import random

from kaiju import daygraph, ff49, moves


def test_a_filer_joins_its_industry_by_its_own_sic_code():
    assert len(ff49.table()) == 49
    assert ff49.of_sic("2834")[1] == "Drugs" and ff49.of_sic("6022")[1] == "Banks" and ff49.of_sic("3674")[1] == "Chips"
    assert ff49.of_sic("7372")[1] == "Softw" and ff49.of_sic("0100")[1] == "Agric"
    assert ff49.of_sic("6189") is None and ff49.of_sic("99") is None and ff49.of_sic(None) is None and ff49.of_sic("x") is None
    assert ff49.code("Fin") == "IND49D_VW_FIN"


class _Read:
    def __init__(self, data, last):
        self.data, self.last = data, last

    def catalog(self, source=None, limit=0, as_of=None):
        return [{"series_id": i, "source_code": ff49.code(s), "last_ref_date": self.last, "source": "french"}
                for i, s in enumerate(self.data)] if source == "french" else []

    def panel_as_of(self, ids, as_of, max_points=0):
        names = list(self.data)
        return {i: self.data[names[i]] for i in ids}


def _returns(n, end, seed, last=0.0):
    r, out, d = random.Random(seed), {}, end
    days = []
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    for x in days[::-1]:
        out[x] = r.gauss(0, 1.0)
    out[days[0]] = last
    return out


def test_the_day_is_read_known_later_with_its_own_test_and_says_when_it_is_not_published():
    end = dt.date(2019, 5, 10)
    data = {"Chips": _returns(1700, end, 1, last=-12.0), "Banks": _returns(1700, end, 2), "Softw": _returns(1700, end, 3)}
    r = ff49.day(end, read=_Read(data, end), today=dt.date(2019, 12, 1))
    assert r["looked_at"] == 3 and r["basis"] == ff49.BASIS
    chips = r["industries"]["Chips"]
    assert chips["return"] == -12.0 and chips["significant"] and chips["z"] < -5
    later = ff49.day(end + dt.timedelta(days=3), read=_Read(data, end), today=dt.date(2019, 12, 1))
    assert later["industries"] == {} and "not published yet" in later["note"]
    node = daygraph._later_of({"3674": 2, "6022": 1, "6189": 4}, r)
    assert node["short"] == "Chips" and node["companies"] == 2 and node["of"] == 7 and node["return"] == -12.0


def test_an_index_from_returns_makes_a_return_the_change():
    rows = [(dt.date(2019, 1, 1), 1.0), (dt.date(2019, 1, 2), -2.0), (dt.date(2019, 1, 3), None)]
    idx = ff49._index(rows)
    assert len(idx) == 2 and abs(moves.shown(idx[0][1], idx[1][1], "percent") + 2.0) < 1e-9
