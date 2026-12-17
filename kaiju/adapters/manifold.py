"""Manifold Markets: implied probabilities for a pinned set of macro and finance markets (batch tier-b). Tier B.

**Terms (tier B).** The API docs (https://docs.manifold.markets/api, read 2026-11-05), section Licensing:
"Use of the Manifold API is subject to our Terms of Service. Key points: Permitted uses: Building bots,
automated trading systems, algorithmic tools, and integrations that interact with Manifold. Prohibited
uses: Scraping the site through means other than the API; circumventing rate limits or security
measures. AI training data: You may not use API data to train AI/ML models for commercial purposes
without obtaining a data license from us. Academic research, personal projects, and non-commercial use
are permitted." Rate limit: "500 requests per minute per IP". Kaiju sells no data and uses the
documented API only; a user's own use is theirs to judge (Setup names the terms).

**History starts in 2022.** Manifold launched in 2021-12 and the oldest market here was created
2022-04 (measured on the bet files). It therefore fills only the 2022-06 acceptance episode and later.
That is a property of the source, not a gap in the adapter.

**What is taken.** `MARKETS`, a pinned list of 19 binary markets chosen on 2026-11-05 from a
`search-markets` sweep of 21 macro and finance terms (recession, Fed rate, CPI, debt ceiling, tariffs,
bank failures, GDP...), ranked by unique bettors: US and world recession, Fed moves, the 2023 debt
ceiling, inflation, GDP, bank failures and the 2025 tariffs. The list is pinned, not searched each
night, so a series keeps one meaning; extend it by adding an id. A market never changes its meaning
once created, so history is stored as observed.

`MANIFOLD_<ID>`: the market's probability (0..1) as the LAST trade of each UTC day left it, from the
bet file (`/v0/bets?contractId=..`, `probAfter`). Only days with at least one trade are stored (no
carry-forward; a quiet day has no observation). Redemption and cancelled bets are skipped. Today (UTC)
is never stored, and the market's resolution (an administrative jump to 0 or 1) is not a trade and is
not stored. Backfill reads each market's whole bet file (newest first, 1,000 per page, by
`before=<bet id>`); nightly reads the last 4 days (`afterTime`).

These are play-money traders' probabilities, not forecasts with a track record: epistemic
"unvalidated" in the registry.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

BASE = "https://api.manifold.markets/v0"
MARKETS = (
    "QcDI0yu0TeWZxJlIVuSs",   # recession in the US within the next 12 months (2022-04)
    "uimvtjsqMytnreyHaP9M",   # US recession before the end of 2022
    "U0qrVKDIF2z75CXb1j8N",   # did the US officially enter a recession in 2022 (NBER)
    "7bGmK0Gd5R7vhDCsE2KD",   # technical recession in the US in 2023
    "AUIbz5jMurr1bPi24Ulf",   # the US will slip into recession during 2023
    "IMLre6PYIQgsesV6Wa6O",   # US recession before the end of 2024
    "ElSLRhzqyR",             # US recession in 2026
    "Qgg9Rc8PIy",             # US recession in Trump's second term
    "1DbAAzHmr7H4jvXslOgs",   # worldwide recession before 2029
    "jU8NEFvgsdtQuutnZXPS",   # Fed raises in the March 2023 meeting
    "bEcjrSrSQwkLdZfQ1Ab6",   # fed funds rate peak above 5.5% in 2023
    "2z2Q9zdN60",             # Fed cuts in September 2025
    "sOL0ALQACq",             # Fed rate hike in 2026
    "3szs86zpyB4QQY4zzP2S",   # US debt ceiling raised by end of June 2023
    "h9GkCELGXq0fwPyGyD82",   # US government default
    "mAQgw4OFEIJ6xJ4RxZ8A",   # US CPI inflation 2023 above 4%
    "xIuh3J8RxFrb6zole9PC",   # US real GDP growth above 3% in 2023
    "LrqehdLE2wPCprvJ2CJO",   # 20 bank failures
    "9t61v9e7x4",             # Trump imposes large tariffs in the first year
)
PAGE = 1000
MAX_PAGES = 60


def parse_bets(payload):
    """A /v0/bets reply -> list of (created_ms, bet id, prob_after) for real trades, in the order given.

    Raises on anything but a list. A trade is any bet with a `probAfter` that is not a redemption or cancelled.
    """
    if not isinstance(payload, list):
        raise net.NetError("Manifold bets gave %r, expected a list" % (str(payload)[:80],))
    out = []
    for b in payload:
        if b.get("isRedemption") or b.get("isCancelled"):
            continue
        p = b.get("probAfter")
        if p is None:
            continue
        out.append((int(b["createdTime"]), b["id"], float(p)))
    return out


def daily_close(trades, today):
    """[(created_ms, id, prob)] (any order) -> {date: probability after the day's last trade}; today dropped."""
    last = {}
    for ms, _id, p in trades:
        d = _dt.datetime.fromtimestamp(ms / 1000.0, _dt.timezone.utc).date()
        if d >= today:
            continue
        if d not in last or ms >= last[d][0]:
            last[d] = (ms, p)
    return {d: v[1] for d, v in last.items()}


def parse_market(payload):
    """A /v0/market reply -> (question, created date). Raises on an error object or a non-binary market."""
    if not isinstance(payload, dict) or "question" not in payload:
        raise net.NetError("Manifold market gave %r" % (str(payload)[:80],))
    if payload.get("outcomeType") != "BINARY":
        raise net.NetError("Manifold market %s is %r, expected BINARY" % (payload.get("id"), payload.get("outcomeType")))
    return payload["question"], _dt.datetime.fromtimestamp(payload["createdTime"] / 1000.0, _dt.timezone.utc).date()


def _bets(market_id, after_ms=None):
    trades, before, pages = [], None, 0
    while True:
        url = "%s/bets?contractId=%s&limit=%d&order=desc" % (BASE, market_id, PAGE)
        if after_ms:
            url += "&afterTime=%d" % after_ms
        if before:
            url += "&before=%s" % before
        payload, _ = net.get_json(url)
        raw_n = len(payload) if isinstance(payload, list) else 0
        trades += parse_bets(payload)
        pages += 1
        if raw_n < PAGE:
            return trades
        before = payload[-1]["id"]
        if pages > MAX_PAGES:
            raise net.NetError("Manifold %s: more than %d pages of bets" % (market_id, MAX_PAGES))


@adapter("manifold")
def fetch(ctx):
    now = _dt.datetime.now(_dt.timezone.utc)
    today = now.date()
    after = None if ctx.backfill else int((now - _dt.timedelta(days=4)).timestamp() * 1000)
    yielded, resolved = 0, 0
    for mid in MARKETS:
        payload, _ = net.get_json("%s/market/%s" % (BASE, mid))
        question, created = parse_market(payload)
        resolved += bool(payload.get("isResolved"))
        obs = daily_close(_bets(mid, after), today)
        if not obs:
            if ctx.backfill:
                raise net.NetError("Manifold %s (%s): no trades at all" % (mid, question[:50]))
            continue          # a resolved market has no new trades: nothing to add tonight
        yielded += 1
        yield Series("MANIFOLD_%s" % mid.upper(), obs,
                     title="Manifold market, probability YES: %s (created %s)" % (question[:150], created),
                     unit="probability", freq="D")
    if not yielded and not ctx.backfill:
        # Every market answered, none traded in the window. That is a quiet
        # night, not a dead source: without this the runner counted it as
        # "returned no series" and turned the nightly red (6-8 December 2026,
        # when 17 of the 19 markets had resolved and the 2 open ones were idle).
        ctx.mark_unchanged("all %d markets answered; none traded in the last 4 days (%d resolved)"
                           % (len(MARKETS), resolved))
