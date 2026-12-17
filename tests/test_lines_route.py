"""The answer page's ten lines: the route serves dayreader.lines as tested, and each line shows a real sentence. Pure ASCII."""
from fastapi.testclient import TestClient

from kaiju import answer, dayreader, server, worker


def test_the_route_serves_the_tested_lines_in_their_order(monkeypatch):
    seen = {}
    monkeypatch.setattr(answer, "cached", lambda d, as_of=None, top=5: seen.setdefault("top", top) and {"as_of": "2018-05-17T03:59:00+00:00", "stories": []})
    monkeypatch.setattr(worker, "reader", lambda d, a=None: {"stories": [], "releases": []})
    rare = {"line": "rare", "members": [{"what": "rare", "doc_id": "sec:1", "company": "OWENS ILLINOIS INC /DE/", "kind": "exit_costs", "source": "sec_8k",
                                         "about": {"url": "u1", "quotes": [{"quote": "The press release is attached as Exhibit 99.1 hereto."},
                                                                           {"quote": "The Company approved the closure of its Atlanta plant.", "company": "OWENS"}]}}]}
    release = {"line": "release", "doc_id": "treasury:9", "source": "treasury_press", "title": "Treasury sanctions", "url": "u2"}
    monkeypatch.setattr(dayreader, "lines", lambda d, as_of=None, found=None, reader=None: {"day": "2018-05-16", "lines": [release, rare]})
    got = TestClient(server.app).get("/api/lines?day=2018-05-16").json()
    assert seen["top"] == 20                                   # the same remembered answer the page asks for
    assert [x["line"] for x in got["lines"]] == ["release", "rare"]
    assert got["lines"][0]["key"] == "treasury:9" and got["lines"][1]["key"] == "sec:1"
    assert got["lines"][1]["label"] == "OWENS ILLINOIS INC /DE/: exit costs"
    assert got["lines"][1]["quote"].startswith("The Company approved")    # not the exhibit sentence


def test_a_line_keeps_its_only_sentence_even_when_it_is_form_language():
    x = {"line": "rare", "members": [{"doc_id": "sec:2", "company": "X", "kind": "k", "about": {"quotes": [{"quote": "Creation of a Direct Financial Obligation."}]}}]}
    assert server._line_view(x)["quote"] == "Creation of a Direct Financial Obligation."
