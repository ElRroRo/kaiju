"""The day's graph: edges are counted from the filers, never guessed (kaiju/daygraph.py)."""
from kaiju import catalogue, daygraph


def _line(kind, **kw):
    return dict({"line": kind}, **kw)


def test_build_counts_companies_by_industry_and_ties_funds():
    lines = [_line("phrase", doc_ids=["d1", "d2", "d3"]), _line("release", doc_id="r1"),
             _line("rare", members=[{"doc_id": "d4", "what": "rare"}])]
    views = [{"line": x["line"], "label": x["line"]} for x in lines]
    owners = {"d1": [("1", "Pharma A", "2834")], "d2": [("2", "Pharma B", "2836")], "d3": [("3", "Bank C", "6022")],
              "d4": [("3", "Bank C", "6022")]}
    moves = [{"series_id": 7, "title": "SPDR S&P Regional Banking, close (Yahoo, KRE)", "z": -7.6, "significant": True},
             {"series_id": 8, "title": "Health Care Select Sector SPDR, close (Yahoo, XLV)", "z": 0.8, "significant": False},
             {"series_id": 12, "title": "US Treasury par yield, 1Y", "z": -8.7, "significant": True}]
    g = daygraph.build(lines, views, moves, owners, catalogue.sic_label)
    ind = {n["id"]: n for n in g["nodes"] if n["type"] == "industry"}
    assert ind["i:283"]["n"] == 2 and ind["i:602"]["n"] == 1
    filed = {(e["a"], e["b"]): e["n"] for e in g["edges"] if e["kind"] == "filed"}
    assert filed == {("L1", "i:283"): 2, ("L1", "i:602"): 1, ("L3", "i:602"): 1}
    shared = [e for e in g["edges"] if e["kind"] == "shared"]
    assert [(e["a"], e["b"], e["companies"]) for e in shared] == [("L1", "L3", 1)]
    funds = {(e["a"], e["b"]) for e in g["edges"] if e["kind"] == "fund"}
    assert funds == {("i:283", "s:8"), ("i:602", "s:7")}
    loose = [n for n in g["nodes"] if n["type"] == "series" and not n["linked"]]
    assert [n["id"] for n in loose] == ["s:12"]


def test_codes_with_one_name_are_one_industry():
    assert daygraph._key("2300", catalogue.sic_label) == daygraph._key("2320", catalogue.sic_label) == "23"
    assert daygraph._key("2834", catalogue.sic_label) == "283"
    assert daygraph.fund("602") == "KRE" and daygraph.fund("677") is None


def test_chain_needs_two_shared_phrases():
    a = [("L1", ["d1"], ["c1"], ["silicon valley bank", "bank svb"])]
    b = [("L2", ["d9"], ["c9"], ["silicon valley bank"]), ("L3", ["d8"], ["c8"], ["silicon valley bank", "bank svb", "x"])]
    assert [(e["a"], e["b"]) for e in daygraph.chain(a, b)] == [("L1", "L3")]


def test_an_industry_fund_comes_first_and_the_sector_fund_stands_in_before_it_existed():
    from kaiju import daygraph as dg
    assert dg.funds("3674") == ["SMH", "XLK"] and dg.funds("7372") == ["IGV", "XLK"] and dg.funds("6022") == ["KRE"]
    assert dg.funds("1040") == ["GDX", "XLB"] and dg.funds("4610") == ["XLE"] and dg.funds("") == []
    lines = [{"line": "release", "doc_id": "d1"}]
    views = [{"key": "k1"}]
    owners = {"d1": [("1", "Chipco", "3674")]}
    mv = lambda t, sid: {"series_id": sid, "title": "%s, close (Yahoo, %s)" % (t, t), "z": 1.0, "significant": False}
    g = dg.build(lines, views, [mv("XLK", 1)], owners, lambda s: "Electronic components", [mv("SMH", 2)])
    ind = next(n for n in g["nodes"] if n["type"] == "industry")
    assert ind["fund"] == "SMH" and any(e["kind"] == "fund" and e["b"] == "s:2" for e in g["edges"])
    g = dg.build(lines, views, [mv("XLK", 1)], owners, lambda s: "Electronic components", [])
    ind = next(n for n in g["nodes"] if n["type"] == "industry")
    assert ind["fund"] == "XLK" and any(e["kind"] == "fund" and e["b"] == "s:1" for e in g["edges"])
