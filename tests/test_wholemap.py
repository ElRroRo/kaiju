"""The whole map: filers placed on the supply table through the Census concordance, and one day's overlay. Pure ASCII."""
import pytest

from kaiju import wholemap

US_CODES = ["A01", "B", "C20", "C21", "C26", "C18", "J58", "J62_63", "K64", "K65", "K66", "L", "M69_70", "N77", "S94", "Q86", "I", "R90-92", "S96", "D35"]


@pytest.fixture
def table(monkeypatch):
    monkeypatch.setattr(wholemap, "_sectors", lambda: {c: c for c in US_CODES})
    wholemap.shares.cache_clear()
    yield
    wholemap.shares.cache_clear()


def test_filers_land_where_the_concordance_sends_them(table):
    assert wholemap.place("2834") == "C21"            # pharmaceutical preparations
    assert wholemap.place("6022") == "K64"            # state commercial banks
    assert wholemap.place("2821") == "C20"            # plastics materials: chemicals, not the 325 straddle
    assert wholemap.place("4911") == "D35"
    assert wholemap.place("602") == "K64"             # a three-digit group pools its codes
    assert wholemap.place("0000") is None and wholemap.shares("") == {}


def test_software_filers_are_publishers_not_disc_pressers(table):
    assert wholemap.shares("7372") == {"C18": 0.5, "J58": 0.5}   # the concordance's own even split
    assert wholemap.place("7372") == "J58"


def test_an_sec_code_missing_from_the_1987_list_pools_its_group(table):
    s = wholemap.shares("6770")                       # blank checks: SEC's own code
    assert s and abs(sum(s.values()) - 1) < 1e-9 and set(s) <= set(US_CODES)


def test_the_overlay_counts_each_company_once_per_industry(monkeypatch, table):
    monkeypatch.setattr(wholemap, "structure", lambda: {"located": {11: "country:USA"}, "country_names": {"country:ESP": "Spain", "country:USA": "United States"}})
    owners = {"d1": [("1", "DRUGCO", "2834")], "d2": [("1", "DRUGCO", "2834"), ("2", "BANKCO", "6022")], "d3": [("3", "SHELL", "0000")]}
    moves = [{"series_id": 11, "title": "US Treasury par yield, 1Y", "z": -8.7, "significant": True},
             {"series_id": 12, "title": "IBEX 35, close (Yahoo, ^IBEX)", "z": -3.4, "significant": False},
             {"series_id": 13, "title": "SPDR S&P Regional Banking, close (Yahoo, KRE)", "z": -7.6, "significant": True},
             {"series_id": 14, "title": "EUR/USD, close (Yahoo, EURUSD=X)", "z": 1.0, "significant": False}]
    got = wholemap.overlay([("L1", ["d1", "d2"]), ("L2", ["d2", "d3"])], owners, moves)
    assert got["industries"]["C21"] == {"n": 1, "lines": {"L1": 1, "L2": 1}, "names": ["DRUGCO"]}
    assert got["industries"]["K64"]["n"] == 1 and set(got["industries"]) == {"C21", "K64"}   # no SIC, no place
    assert got["funds"]["KRE"]["series_id"] == 13
    assert set(got["countries"]) == {"country:USA", "country:ESP"}                          # the euro pair has no home
    assert got["countries"]["country:ESP"]["label"] == "Spain" and got["countries"]["country:USA"]["significant"] == 1


def test_an_empty_map_is_not_kept_and_fills_in_once_the_graph_exists(monkeypatch):
    calls = []

    def fake():
        calls.append(1)
        return {} if len(calls) == 1 else {"C21": "Pharmaceuticals"}
    cached = wholemap._store_cache()(fake)
    assert cached() == {}                       # a new install before its first refit
    assert cached() == {"C21": "Pharmaceuticals"}  # read again, not served from a cached empty map
    assert cached() == {"C21": "Pharmaceuticals"} and len(calls) == 2   # now kept
