"""Fetching for sources that refuse a plain HTTP client.

A design decision gives `access` its own axis precisely so that a firewall is
not confused with a quality judgement: **CBO stays Tier 1 with a
`browser_required` flag**. This module is what makes that flag actionable.

Four recorded gaps have this shape, and all four were dead ends until Kaiju
acquired a browser for its own UI testing:

  * CBO, OBR and NFIB return **403 to a plain client even with a browser
    user-agent** - an edge WAF, not a dead source.
  * ICE's CDS settlement pages return 200 with a ~72 KB hydration shell and
    fetch their data client-side, with no public JSON endpoint.
  * ENAG, whose methodology the Turkish credibility mechanism leans on, could
    not be reached at all from two independent HTTP clients.

**This is a last resort, not a default.** Driving a browser is slow, fragile
and heavier on the source than an API call, so an adapter should reach for it
only when the registry says `access = browser_required`. It uses the Chrome
already installed on this machine (`channel="chrome"`), so it downloads
nothing.

Pure ASCII by project convention.
"""

import json

from .net import NetError

DEFAULT_TIMEOUT = 45000


def _page(pw, block_assets=True):
    browser = pw.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    if block_assets:
        # Kaiju wants numbers, not pictures. Blocking media cuts the load on
        # the source as well as the time spent waiting for it.
        page.route("**/*.{png,jpg,jpeg,gif,svg,woff,woff2,ttf,mp4}",
                   lambda route: route.abort())
    return browser, page


def fetch_html(url, wait_for=None, timeout=DEFAULT_TIMEOUT, settle=1500):
    """Rendered HTML after the page's own scripts have run.

    `wait_for` is a CSS selector to wait for - pass one whenever the payload
    arrives client-side, because "the document loaded" says nothing about
    whether the data did. Same principle as asserting a body's shape rather
    than trusting its status code.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise NetError("playwright is not installed; browser_required sources "
                       "cannot be fetched", url=url, transport=True)
    with sync_playwright() as pw:
        browser, page = _page(pw)
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            status = resp.status if resp else None
            if wait_for:
                page.wait_for_selector(wait_for, timeout=timeout)
            page.wait_for_timeout(settle)
            html = page.content()
        except Exception as e:
            raise NetError("browser fetch failed for %s: %s" % (url, e),
                           url=url, transport=True)
        finally:
            browser.close()
    if status is not None and status >= 400:
        raise NetError("browser fetch got HTTP %d for %s" % (status, url),
                       status=status, url=url)
    return html, {"status": status, "url": url}


def fetch_json_via_page(url, api_pattern, timeout=DEFAULT_TIMEOUT):
    """Load `url` in a browser and capture JSON responses matching a pattern.

    For pages that hydrate from an endpoint no documentation names: rather than
    guessing the endpoint, watch what the page itself asks for. Returns a list
    of `(request_url, parsed_json)`.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise NetError("playwright is not installed", url=url, transport=True)
    captured = []

    with sync_playwright() as pw:
        browser, page = _page(pw)

        def on_response(resp):
            if api_pattern not in resp.url:
                return
            try:
                if "json" in (resp.headers.get("content-type") or ""):
                    captured.append((resp.url, resp.json()))
            except (ValueError, json.JSONDecodeError, Exception):
                pass

        page.on("response", on_response)
        try:
            page.goto(url, wait_until="networkidle", timeout=timeout)
            page.wait_for_timeout(2500)
        except Exception as e:
            raise NetError("browser fetch failed for %s: %s" % (url, e),
                           url=url, transport=True)
        finally:
            browser.close()
    return captured
