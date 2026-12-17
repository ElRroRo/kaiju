"""The date room's day: one route returns the ten lines as tested, the day's graph and the markets. Pure ASCII."""
from fastapi.testclient import TestClient

from kaiju import answer, daygraph, dayreader, moves, server, worker


def test_the_route_serves_the_tested_lines_with_their_graph(monkeypatch):
    seen = {}
    a = {"as_of": "2018-05-17T03:59:00+00:00", "stories": [{"members": [{"what": "rare", "doc_id": "sec:1", "company": "OWENS", "kind": "exit_costs", "about": {"url": "u1", "quotes": []}}]}]}
    r = {"stories": [], "releases": [{"doc_id": "treasury:9", "source": "treasury_press", "title": "Treasury sanctions", "url": "u2"}], "units": {"sec_8k": 3}}
    monkeypatch.setattr(answer, "cached", lambda d, as_of=None, top=5: seen.setdefault("top", top) and a)
    monkeypatch.setattr(worker, "reader", lambda d, x=None: seen.setdefault("as_of", x) or r)
    lines = [dict(r["releases"][0], line="release"), dict(a["stories"][0], line="rare")]
    monkeypatch.setattr(dayreader, "lines", lambda d, as_of=None, found=None, reader=None: {"day": "2018-05-16", "lines": lines, "answer": found, "reader": reader})
    monkeypatch.setattr(moves, "moves", lambda d, as_of=None, top=12: {"day": "2018-05-16", "moves": [
        {"series_id": 7, "title": "Materials Select Sector SPDR, close (Yahoo, XLB)", "z": -3.1, "significant": True}], "looked_at": 90, "significant": 1})
    monkeypatch.setattr(daygraph, "who", lambda ids: {"sec:1": [("812074", "OWENS", "3221")]})
    from kaiju import ff49
    monkeypatch.setattr(ff49, "day", lambda d: None)                     # no store on a fresh install
    from kaiju import wholemap
    monkeypatch.setattr(wholemap, "overlay", lambda *a, **k: {"industries": {}, "funds": {}, "countries": []})
    got = TestClient(server.app).get("/api/daygraph?day=2018-05-16").json()
    assert seen["top"] == 20 and seen["as_of"] is None
    ln = [n for n in got["graph"]["nodes"] if n["type"] == "line"]
    assert [n["line"] for n in ln] == ["release", "rare"] and ln[1]["keys"]["ciks"] == ["812074"]
    assert {(e["a"], e["b"], e["kind"]) for e in got["graph"]["edges"]} == {("L2", "i:32", "filed"), ("i:32", "s:7", "fund")}
    assert got["rare_total"] == 1 and got["releases"][0]["title"] == "Treasury sanctions" and got["moves_significant"] == 1
    assert set(got["industry"]) == {"moves", "looked_at", "significant", "note", "basis", "finviz"}


def test_a_date_with_no_text_is_a_404(monkeypatch):
    def nope(d, as_of=None, top=5):
        raise answer.NotCovered("no US text stored for that date")
    monkeypatch.setattr(answer, "cached", nope)
    monkeypatch.setattr(worker, "reader", lambda d, x=None: {})
    got = TestClient(server.app).get("/api/daygraph?day=1999-01-04")
    assert got.status_code == 404 and "no US text" in got.json()["detail"]
