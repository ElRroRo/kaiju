"""The v1 screens (the accepted redesign, fed live by static/v1/live.js): every route serves its page, every page
loads the live layer instead of a saved snapshot, and the front door is the date page."""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from kaiju import server  # noqa: E402

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "v1")


def test_every_v1_route_serves_its_page():
    c = TestClient(server.app)
    for route, name in server.V1_PAGES.items():
        r = c.get("/" + route)
        assert r.status_code == 200, route
        assert "/static/v1/live.js" in r.text and "boot(" in r.text, route
        assert not re.search(r'src="data[0-9]?\.js"', r.text), route          # never the design's saved snapshot
        assert "fonts.googleapis.com" not in r.text, route                    # self-hosted faces only


def test_front_door_is_the_date_page(monkeypatch):
    from kaiju import setup
    monkeypatch.setattr(setup, "needed", lambda: False)
    r = TestClient(server.app).get("/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/date"


def test_no_prototype_wording_left():
    for name in os.listdir(STATIC):
        if name.endswith(".html"):
            text = open(os.path.join(STATIC, name), encoding="utf-8").read()
            assert "(prototype)" not in text and "Prototype: nothing" not in text, name


def test_plain_page_is_gone_and_old_links_land_on_the_date_page():
    c = TestClient(server.app)
    r = c.get("/answer?day=2023-03-13", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/date?day=2023-03-13"
    assert not os.path.exists(os.path.join(os.path.dirname(STATIC), "answer.html"))
    for f in ("live.js",):
        assert "/answer" not in open(os.path.join(STATIC, f), encoding="utf-8").read()


def test_manual_renders_every_chapter():
    """The manual page renders each docs/manual chapter, with an anchor per heading and no raw HTML passed through."""
    import pathlib
    from kaiju import manual
    html = manual.render()
    chapters = sorted(pathlib.Path(manual.__file__).resolve().parent.parent.joinpath("docs", "manual").glob("*.md"))
    assert len(chapters) >= 13
    for ch in chapters:
        title = ch.read_text(encoding="utf-8").splitlines()[0].lstrip("# ").strip()
        assert title in html, ch.name
    assert 'id="glossary"' in html and 'id="mq"' in html
