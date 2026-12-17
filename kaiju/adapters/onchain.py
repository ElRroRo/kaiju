"""Bitcoin on-chain series: Blockchain.com charts and mempool.space (batch world-rest).

Two keyless public APIs, both answering a plain HTTP client on 2026-11-05.

**blockchain_com (tier C, off by default).** `https://api.blockchain.info/charts/<name>?timespan=all&sampled=false&format=json`
returns `{"values": [{"x": unix seconds, "y": value}, ...]}`. Six daily charts:

    BC_HASH_RATE        hash-rate             TH/s       from 2009-01-03
    BC_DIFFICULTY       difficulty            (unitless)
    BC_N_TRANSACTIONS   n-transactions        count
    BC_FEES_USD         transaction-fees-usd  USD (fees paid to miners, not the block reward)
    BC_AVG_BLOCK_SIZE   avg-block-size        MB
    BC_MINERS_REVENUE   miners-revenue        USD

Terms (Blockchain.com Terms of Use, read 2026-11-05 at blockchain.com/legal/terms): users must not "use any
robot, spider, crawler, scraper or other automated means or interface not provided by us to access our
Services or to extract data". The charts API is an interface the company provides, but its own docs page
now advertises "View API key access" and "Pay per request (x402)". Both together make it a source whose
terms we cannot call open: tier C, the FRED route, off by default. Nothing here pays or sends a key. The
`mempool-size` chart is per-minute and is not taken. The newest point was 2026-10-28 on 2026-11-05 (a lag
of a week), so the series are stored as `revising`.

**mempool_space (tier B).** `https://mempool.space/api/v1/mining/hashrate/all` (6,516 daily points from
2009-01-03 and 469 difficulty adjustments, measured), `.../mining/blocks/fees/1y` (1,096 points, about
three a day) and two point-in-time snapshots (`/api/mempool`, `/api/v1/fees/recommended`) dated the UTC day
of the run. Series:

    MEMPOOL_HASHRATE_EHS      EH/s (avgHashrate / 1e18), daily
    MEMPOOL_DIFFICULTY        at each difficulty adjustment, dated by its UTC day
    MEMPOOL_DIFFICULTY_ADJ    the adjustment as a ratio (1.055 = +5.5%)
    MEMPOOL_BLOCK_FEES_SAT    mean fees per block (satoshi), day mean of the 1y endpoint
    MEMPOOL_TX_COUNT          transactions waiting at the run (snapshot)
    MEMPOOL_VSIZE_MB          virtual size waiting, MB (snapshot)
    MEMPOOL_FEE_FASTEST       recommended fastest fee, sat/vB (snapshot)

Terms: the mempool.space Terms of Service (raw file in the open-source repo, "Updated: July 10, 2024")
describe the site and its API as operated by a member of the Bitcoin community and contain no clause on
automated access (searched for "scrap", "automat", "rate limit": only the unrelated "automatically
displayed" profile photos). No licence for the data is stated, so the registry says `unstated` and the
tier is B. A snapshot is the value at the moment of the nightly run, not a daily statistic.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

BC_URL = "https://api.blockchain.info/charts/%s?timespan=%s&sampled=false&format=json"
BC_CHARTS = (
    ("hash-rate", "BC_HASH_RATE", "Bitcoin hash rate (Blockchain.com)", "TH/s"),
    ("difficulty", "BC_DIFFICULTY", "Bitcoin mining difficulty (Blockchain.com)", "difficulty"),
    ("n-transactions", "BC_N_TRANSACTIONS", "Bitcoin confirmed transactions per day (Blockchain.com)", "count"),
    ("transaction-fees-usd", "BC_FEES_USD", "Bitcoin transaction fees paid to miners (Blockchain.com)", "USD"),
    ("avg-block-size", "BC_AVG_BLOCK_SIZE", "Bitcoin average block size (Blockchain.com)", "MB"),
    ("miners-revenue", "BC_MINERS_REVENUE", "Bitcoin miners revenue (Blockchain.com)", "USD"),
)
MP = "https://mempool.space/api/"


def _utc_date(t):
    return _dt.datetime.fromtimestamp(int(t), _dt.timezone.utc).date()


def parse_chart(payload, name, today=None):
    """Blockchain.com chart JSON -> {date: value}, today (UTC) dropped as still forming. Raises on a bad shape."""
    if not isinstance(payload, dict) or payload.get("status") != "ok" or "values" not in payload:
        raise net.NetError("Blockchain.com chart %s: unexpected payload %r" % (name, str(payload)[:120]))
    if payload.get("period") != "day":
        raise net.NetError("Blockchain.com chart %s has period %r, not day" % (name, payload.get("period")))
    today = today or _dt.datetime.now(_dt.timezone.utc).date()
    obs = {}
    for v in payload["values"]:
        d = _utc_date(v["x"])
        if d < today and v.get("y") is not None:
            obs[d] = float(v["y"])
    if not obs:
        raise net.NetError("Blockchain.com chart %s gave no observations" % name)
    return obs


@adapter("blockchain_com")
def fetch_blockchain(ctx):
    span = "all" if ctx.backfill else "60days"
    for name, code, title, unit in BC_CHARTS:
        payload, _ = net.get_json(BC_URL % (name, span))
        yield Series(code, parse_chart(payload, name), title=title, unit=unit, freq="D", revising=True,
                     revision_window_days=14)


def parse_hashrate(payload, today=None):
    """mempool.space hashrate answer -> (hashrate EH/s by day, difficulty by adjustment day, adjustment ratios)."""
    if not isinstance(payload, dict) or not payload.get("hashrates") or "difficulty" not in payload:
        raise net.NetError("mempool.space hashrate answer lacks hashrates/difficulty: %r" % (str(payload)[:100],))
    today = today or _dt.datetime.now(_dt.timezone.utc).date()
    hr = {}
    for h in payload["hashrates"]:
        d = _utc_date(h["timestamp"])
        if d < today:
            hr[d] = float(h["avgHashrate"]) / 1e18
    diff, adj = {}, {}
    for a in payload["difficulty"]:
        d = _utc_date(a["time"])
        diff[d] = float(a["difficulty"])
        adj[d] = float(a["adjustment"])
    if not hr:
        raise net.NetError("mempool.space hashrate answer has no daily points")
    return hr, diff, adj


def parse_block_fees(rows, today=None):
    """mempool.space blocks/fees rows -> {date: mean avgFees (sat)} for completed UTC days."""
    if not isinstance(rows, list) or not rows or "avgFees" not in rows[0]:
        raise net.NetError("mempool.space block-fees answer has an unexpected shape: %r" % (str(rows)[:100],))
    today = today or _dt.datetime.now(_dt.timezone.utc).date()
    acc = {}
    for r in rows:
        d = _utc_date(r["timestamp"])
        if d < today:
            acc.setdefault(d, []).append(float(r["avgFees"]))
    return {d: sum(v) / len(v) for d, v in acc.items()}


def parse_snapshot(mempool, fees):
    if not isinstance(mempool, dict) or "count" not in mempool or "vsize" not in mempool:
        raise net.NetError("mempool.space /api/mempool lacks count/vsize: %r" % (str(mempool)[:100],))
    if not isinstance(fees, dict) or "fastestFee" not in fees:
        raise net.NetError("mempool.space fees/recommended lacks fastestFee: %r" % (str(fees)[:100],))
    return float(mempool["count"]), float(mempool["vsize"]) / 1e6, float(fees["fastestFee"])


@adapter("mempool_space")
def fetch_mempool(ctx):
    hash_payload, _ = net.get_json(MP + "v1/mining/hashrate/" + ("all" if ctx.backfill else "3m"))
    hr, diff, adj = parse_hashrate(hash_payload)
    yield Series("MEMPOOL_HASHRATE_EHS", hr, title="Bitcoin hash rate (mempool.space)", unit="EH/s", freq="D")
    yield Series("MEMPOOL_DIFFICULTY", diff, title="Bitcoin difficulty at each adjustment (mempool.space)",
                 unit="difficulty", freq="D")
    yield Series("MEMPOOL_DIFFICULTY_ADJ", adj, title="Bitcoin difficulty adjustment ratio (mempool.space)",
                 unit="ratio", freq="D")
    fees_payload, _ = net.get_json(MP + "v1/mining/blocks/fees/1y")
    yield Series("MEMPOOL_BLOCK_FEES_SAT", parse_block_fees(fees_payload),
                 title="Bitcoin mean fees per block (mempool.space)", unit="satoshi", freq="D")
    mem, _ = net.get_json(MP + "mempool")
    fee, _ = net.get_json(MP + "v1/fees/recommended")
    count, vsize_mb, fastest = parse_snapshot(mem, fee)
    today = _dt.datetime.now(_dt.timezone.utc).date()
    yield Series("MEMPOOL_TX_COUNT", {today: count}, title="Bitcoin mempool, transactions waiting (snapshot at the run)",
                 unit="count", freq="D")
    yield Series("MEMPOOL_VSIZE_MB", {today: vsize_mb}, title="Bitcoin mempool, virtual size waiting (snapshot at the run)",
                 unit="MB", freq="D")
    yield Series("MEMPOOL_FEE_FASTEST", {today: fastest}, title="Bitcoin recommended fastest fee (snapshot at the run)",
                 unit="sat/vB", freq="D")
