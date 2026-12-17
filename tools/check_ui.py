"""Headless check of Kaiju's screens: do they render, do they drive, do they phone home?

Rewritten 8 December 2026 for the v1 screens (the accepted redesign at /today, /explore, /entities, /spillover,
/canvases, /upkeep, /agents and the case file /series), which replaced the old cockpit. It asserts what a passing
HTTP request cannot:

  1. every screen loads its live data and draws, with no console or page error;
  2. Today: picking a finding fills the case, and the case links to the series case file;
  3. Explore: dragging a catalogue row onto the chart adds a line and selects no text;
  4. Entities: another economy opens from the list;
  5. Spillover: a strongest-link row changes the link detail;
  6. the case file draws the series' history on a date axis;
  7. **nothing requested a host other than this machine**, and
  8. **nothing was changed**: the check runs against the owner's real store, so any POST to a route that writes
     fails it. Upkeep's retire-all is opened and cancelled, never sent.

**A failing check is a claim about the checker first** (the old version once reported a working grid as dead
because it looked in the wrong DOM). Every probe says what it looked at.

Usage:  python tools/check_ui.py [--url http://127.0.0.1:8791] [--shot-dir DIR]
"""

import os
import sys

URL = "http://127.0.0.1:8791"
MUTATING = ("/api/retire", "/api/restore", "/api/assert", "/api/canvas", "/api/pending/apply", "/api/pending/bin",
            "/api/setup", "/api/verdict", "/api/concept/override", "/api/judge")


def _launch(p):
    """A headless Chromium: KAIJU_CHROME, else installed Chrome, else
    whatever Playwright has cached (`playwright install chromium`).

    v0.5.0 hard-wired `channel="chrome"`, which exists on the Windows machine
    the check was written on and not on Linux, so the check could not run.
    """
    exe = os.environ.get("KAIJU_CHROME")
    if exe:
        return p.chromium.launch(executable_path=exe, headless=True)
    try:
        return p.chromium.launch(channel="chrome", headless=True)
    except Exception:
        pass
    try:
        return p.chromium.launch(headless=True)
    except Exception:
        # Playwright's own build number moves with the package; a cached shell
        # from another Playwright version still drives a page fine.
        import glob
        shells = sorted(glob.glob(os.path.expanduser(
            "~/.cache/ms-playwright/chromium_headless_shell-*/"
            "chrome-headless-shell-*/chrome-headless-shell")))
        if not shells:
            raise
        return p.chromium.launch(executable_path=shells[-1], headless=True)


def main(url=URL, shot_dir=None):
    from playwright.sync_api import sync_playwright
    url = url.rstrip("/")
    host = url.split("/")[2]
    results, offsite, mutations, errors = [], [], [], []

    def check(name, cond, said=""):
        results.append((bool(cond), name, said))
        print(("ok    " if cond else "FAIL  ") + name + (" - " + said if said and not cond else ""))

    def ready(page):
        page.wait_for_function("() => document.querySelector('header.top') && !(document.getElementById('holdbox') && "
                               "!document.getElementById('holdbox').hidden)", timeout=240000)
        page.wait_for_timeout(1200)

    with sync_playwright() as p:
        browser = _launch(p)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append("page error: %s" % e))

        def on_request(r):
            if r.url.split("/")[2] != host and not r.url.startswith("data:"):
                offsite.append(r.url)
            if r.method == "POST" and any(m in r.url for m in MUTATING):
                mutations.append(r.url)
        page.on("request", on_request)

        for route in ("today", "explore", "entities", "spillover", "canvases", "upkeep", "agents"):
            page.goto(url + "/" + route)
            ready(page)
            check("%s draws" % route, page.query_selector("main .panel") is not None, "no panel under main")
            if shot_dir:
                page.screenshot(path=os.path.join(shot_dir, "ui-%s.png" % route))

        page.goto(url + "/today"); ready(page)
        rows = page.query_selector_all("#find tr.pick")
        check("today lists findings", len(rows) > 2, "%d rows in #find" % len(rows))
        if len(rows) > 2:
            rows[2].click(); page.wait_for_timeout(300)
            check("today: a finding fills the case", "Pick a finding" not in page.inner_text("#case"))
            link = page.query_selector('#case a[href^="/series?id="]')
            check("today: the case links to the case file", link is not None)
            if link:
                link.click(); ready(page); page.wait_for_timeout(1500)
                check("case file draws a dated history", page.query_selector("#hist svg polyline") is not None)

        page.goto(url + "/explore"); ready(page)
        n0 = len(page.query_selector_all("#chart .legend .chip"))
        r = page.query_selector("#cat tr.pick"); bb = r.bounding_box(); cb = page.query_selector("#chart").bounding_box()
        page.mouse.move(bb["x"] + 200, bb["y"] + 8); page.mouse.down(); page.mouse.move(bb["x"] + 260, bb["y"] + 40, steps=5)
        page.mouse.move(cb["x"] + cb["width"] / 2, cb["y"] + cb["height"] / 2, steps=10); page.mouse.up(); page.wait_for_timeout(2000)
        n1 = len(page.query_selector_all("#chart .legend .chip"))
        check("explore: a dragged row becomes a line", n1 == n0 + 1, "%d -> %d chips" % (n0, n1))
        check("explore: dragging selects no text", page.evaluate("() => String(getSelection())") == "")

        page.goto(url + "/entities"); ready(page)
        page.click('#list [data-ent="ESP"]')
        page.wait_for_function("() => location.search.includes('e=ESP')", timeout=60000); page.wait_for_timeout(500)
        check("entities: Spain opens", "Spain" in page.inner_text("header.top"))

        page.goto(url + "/spillover"); ready(page)
        before = page.inner_text("#link")[:80]
        links = page.query_selector_all("tr[data-link]") or page.query_selector_all("[data-link]")
        if len(links) > 2:
            links[2].click(); page.wait_for_timeout(300)
        check("spillover: a link row changes the detail", page.inner_text("#link")[:80] != before)

        page.goto(url + "/upkeep"); ready(page)
        page.click('[data-all="due"]'); page.wait_for_timeout(200)
        check("upkeep: retiring every overdue series asks for the word", page.query_selector("#ack") is not None)
        page.click("[data-allno]")
        browser.close()

    check("no request left this machine", not offsite, "; ".join(offsite[:3]))
    check("nothing was changed", not mutations, "; ".join(mutations[:3]))
    check("no console or page error", not errors, "; ".join(errors[:3]))
    failed = [r for r in results if not r[0]]
    print("%d checks, %d failed" % (len(results), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=URL)
    ap.add_argument("--shot-dir", default=None)
    a = ap.parse_args()
    sys.exit(main(a.url, a.shot_dir))
