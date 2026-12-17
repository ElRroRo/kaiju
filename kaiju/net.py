"""Kaiju's HTTP layer. Polite by default, loud on failure.

Every rule here was bought with a finding from the research waves:

- **Backoff from request one.** GDELT returned 429 on the very first call, so
  its limiter is stateful over a wider window than its documented rate. A
  client that only backs off after it has been told to is already too late.
- **Negotiate by header, never by query parameter.** OECD silently ignores
  `?format=sdmx-json` and answers 200 with XML, so `json.load` fails at byte 1
  and looks like a parser bug rather than a content-type problem.
- **A 200 is not health.** TCMB's dead tutorial path returns 200 byte-identical
  to the site root while its live path returns 403. Callers get the body and
  the status and are expected to assert the *shape* of what came back.
- **Transport failure is not source death.** `si3.bcentral.cl` fails DNS under
  Python while resolving for curl. Errors carry the distinction so a retry
  policy never retires a live source.

Pure ASCII by project convention.
"""

import email.utils
import gzip
import io
import random
import re
import socket
import threading
import time
import urllib.error
import urllib.request

def _user_agent():
    """Who Kaiju says it is. The contact is the person running this copy,
    from settings (`contact`) or KAIJU_CONTACT; with neither, no person is named."""
    from . import settings
    c = settings.contact()
    return "kaiju (macro research; %s)" % c if c else "kaiju (macro research)"


def __getattr__(name):
    # `net.UA` is read at the moment of each request, so a contact saved in Setup applies without a restart.
    if name == "UA":
        return _user_agent()
    raise AttributeError(name)

# Per-host minimum spacing in seconds. A host absent from this table gets
# DEFAULT_SPACING. These are deliberately conservative: Kaiju runs once a day
# and has no reason to be the reason an endpoint gets rate limited.
HOST_SPACING = {
    "clinicaltrials.gov": 1.3,           # Kaiju cap (about 46 a minute); the stated limit of ~50 a minute is from memory, not re-read
    "api.regulations.gov": 3.7,          # Kaiju cap (under 1,000 an hour, the api.data.gov default as recalled; not re-read)
    "www.fda.gov": 30.0,                 # robots.txt: Crawl-Delay 30 for every crawler (read 2026-11-24)
    "web.archive.org": 5.0,              # Kaiju cap; no robots.txt (404, 2026-11-24)
    "www.courtlistener.com": 12.5,       # documented default: 5 requests a minute, 50 an hour, 125 a day
    "api.worldbank.org": 0.5,
    "ec.europa.eu": 1.0,
    "api.imf.org": 1.5,
    "sdmx.oecd.org": 3.0,
    "stats.bis.org": 1.0,
    "api.stlouisfed.org": 0.6,
    "publicreporting.cftc.gov": 0.5,
    "api.gdeltproject.org": 6.0,   # 429 on the first call; documented 1/5s
    "data.snb.ch": 1.0,
    "evds3.tcmb.gov.tr": 1.5,
    "api.eia.gov": 0.6,
    "quickstats.nass.usda.gov": 1.0,
    "services9.arcgis.com": 0.75,
    "api.statistiken.bundesbank.de": 1.0,
    "cdn.finra.org": 0.5,
    "api.elections.kalshi.com": 0.3,
    "gamma-api.polymarket.com": 0.3,
    "clob.polymarket.com": 0.3,
    "api.exchange.coinbase.com": 0.3,
    "api.kraken.com": 1.0,
    "data.binance.vision": 0.25,
    "api.company-information.service.gov.uk": 0.55,   # documented 600 requests / 5 min
    "api.govinfo.gov": 0.15,       # documented 36,000/h and 40/s; this is ~6.7/s
    "api.congress.gov": 0.8,       # documented 5,000/h; this is 4,500/h at most
    "data.europarl.europa.eu": 0.7,    # documented 500 requests / 5 min
    "publications.europa.eu": 1.0,     # SPARQL endpoint, no stated limit
    "api.ted.europa.eu": 2.0,          # 429 after a burst of ~15 searches (2026-11-05)
    "www.legislation.gov.uk": 1.0,
    "www150.statcan.gc.ca": 1.0,
    "www.bankofengland.co.uk": 1.0,
    "api.blockchain.info": 10.0,       # the charts API asks for one request per 10 s
    "mempool.space": 1.5,
    "www.justice.gov": 0.5,        # documented: more than 4/s degrades; this is 2/s
    "community-api.coinmetrics.io": 0.7,   # documented 10 requests / 6 s
    "api.manifold.markets": 0.15,          # documented 500 requests / minute / IP
    "www.freightos.com": 3.0,              # no stated limit; one page per 3 s is polite for 13 pages a night
    "fbx.freightos.com": 3.0,
    "www.shfe.cn": 0.5,
    "www.drewry.co.uk": 10.0,              # robots.txt Crawl-delay: 10
    "www.sec.gov": 0.125,          # 8/s, under SEC's documented 10/s with a declared User-Agent
    "query1.finance.yahoo.com": 1.5,       # polite single-request-per-ticker history backfill
    "query2.finance.yahoo.com": 1.5,
    "www.fdic.gov": 1.05,          # robots.txt Crawl-delay: 1 (verified 2026-11-24)
    "api.fdic.gov": 0.5,           # BankFind Suite API; no robots.txt, polite 2/s
    "www.federalreserve.gov": 0.5, # no robots.txt; polite 2/s (same as www.justice.gov)
    "home.treasury.gov": 0.75,     # robots.txt Allow: /; polite default spacing
}
DEFAULT_SPACING = 0.75

_last_hit = {}
_lock = threading.Lock()


class NetError(Exception):
    """A request failed. `transport` distinguishes a local/plumbing fault from
    the source actually answering badly - a design decision forbids retiring a
    source over the former."""

    def __init__(self, msg, status=None, transport=False, url=None):
        # The message ends up in snapshot_state.json, the logs and (on cloud nights) Drive: never with a key in it.
        Exception.__init__(self, redact(msg))
        self.status = status
        self.transport = transport
        self.url = redact(url) if url else url


_SECRET_PARAM = re.compile(r"(?i)([?&](?:api[_-]?key|apikey|key|token|access[_-]?token|registrationkey|"
                           r"client[_-]?secret|password|crtfc[_-]?key|subscription[_-]?key)=)[^&#\s'\"]+")


def redact(text):
    """`text` with every query-string secret and every configured key replaced by ***."""
    if not text:
        return text
    out = _SECRET_PARAM.sub(r"\1***", str(text))
    try:
        from . import settings
        vals = [v for v in (settings.load().get("keys") or {}).values() if isinstance(v, str) and len(v) >= 8]
    except Exception:
        vals = []
    for v in vals:
        out = out.replace(v, "***")
    return out


def _throttle(host):
    spacing = HOST_SPACING.get(host, DEFAULT_SPACING)
    # The slot is booked under the lock and slept outside it, so a slow host never holds up the others.
    with _lock:
        now = time.time()
        slot = max(now, _last_hit.get(host, 0.0) + spacing)
        _last_hit[host] = slot
    if slot > now:
        time.sleep(slot - now)


def _decode(resp, raw):
    if resp.headers.get("Content-Encoding") == "gzip":
        return gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
    return raw


def get(url, accept=None, headers=None, timeout=120, retries=3,
        etag=None, last_modified=None, data=None):
    """Fetch `url`. Returns `(body, meta)`; `body` is None on a 304.

    `meta` carries `status`, `etag`, `last_modified` and `content_type`, so a
    caller can persist conditional-GET state and assert the content type it
    expected rather than trusting the status line. `data` (str or bytes) makes it a POST with that body.
    """
    host = url.split("/")[2]
    if isinstance(data, str):
        data = data.encode("utf-8")
    hdrs = {"User-Agent": _user_agent(), "Accept-Encoding": "gzip"}
    if accept:
        hdrs["Accept"] = accept
    if etag:
        hdrs["If-None-Match"] = etag
    if last_modified:
        hdrs["If-Modified-Since"] = last_modified
    if headers:
        hdrs.update(headers)

    delay = 1.5
    last = None
    attempt = 0
    dns_misses = 0
    while True:
        _throttle(host)
        req = urllib.request.Request(url, headers=hdrs, data=data)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return _decode(r, raw), {
                    "status": r.status,
                    "etag": r.headers.get("ETag"),
                    "last_modified": r.headers.get("Last-Modified"),
                    "content_type": (r.headers.get("Content-Type") or "").lower(),
                    "url": r.url,
                }
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return None, {"status": 304, "etag": etag,
                              "last_modified": last_modified,
                              "content_type": "", "url": url}
            last = NetError("HTTP %d for %s" % (e.code, url), status=e.code,
                            url=url)
            # 4xx other than 429 will not improve by asking again.
            if e.code < 500 and e.code != 429:
                raise last
            wait = delay
            ra = e.headers.get("Retry-After") if e.headers else None
            if ra:
                try:
                    wait = max(wait, float(ra))
                except ValueError:
                    try:
                        dt = email.utils.parsedate_to_datetime(ra)
                        wait = max(wait, (dt.timestamp() - time.time()))
                    except (TypeError, ValueError):
                        pass
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            # DNS and TLS failures are local until proven otherwise.
            last = NetError("%s for %s" % (e, url), transport=True, url=url)
            wait = delay
            # The home router's resolver drops lookups for minutes at a time under
            # load: USDA "failed" this way on every Windows run and on Fedora day
            # one while the service itself was fine. A name that will not resolve
            # gets its own, longer patience (~4 min) on top of the normal retries,
            # so a resolver hiccup is never recorded as a dead source.
            if _is_dns_failure(e) and dns_misses < DNS_EXTRA_RETRIES:
                dns_misses += 1
                time.sleep(min(60.0, 15.0 * dns_misses) * (0.5 + random.random() * 0.5))
                continue
        if attempt == retries:
            break
        attempt += 1
        # Full jitter, so a retry storm across adapters cannot synchronise.
        time.sleep(min(30.0, wait) * (0.5 + random.random() * 0.5))
        delay *= 2
    raise last


DNS_EXTRA_RETRIES = 6


def _is_dns_failure(e):
    """True when the host name did not resolve (as opposed to refused, reset, TLS)."""
    reason = getattr(e, "reason", e)
    return isinstance(reason, socket.gaierror)


def get_json(url, accept="application/json", **kw):
    import json
    body, meta = get(url, accept=accept, **kw)
    if body is None:
        return None, meta
    ct = meta["content_type"]
    # Assert the shape. OECD answers 200 with XML when asked for JSON by query
    # parameter, and an ArcGIS or CDN error page is HTML with a 200 on it.
    if "json" not in ct and body.lstrip()[:1] in (b"<",):
        raise NetError("expected JSON from %s, got %s starting %r"
                       % (url, ct or "no content-type", body[:60]), url=url)
    try:
        return json.loads(body.decode("utf-8-sig")), meta
    except ValueError as e:
        raise NetError("undecodable JSON from %s (%s): %r"
                       % (url, e, body[:120]), url=url)


def get_text(url, **kw):
    body, meta = get(url, **kw)
    if body is None:
        return None, meta
    return body.decode("utf-8-sig", "replace"), meta
