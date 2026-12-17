"""Prediction markets: Polymarket and Kalshi implied probabilities.

**Tier C, the FRED route** (`source_terms.py` "polymarket" and "kalshi"): off by
default, recommended for full use. **Not reachable from the local machine**:
both hosts reset connections from Turkey (verified 2026-11-04), so the adapters
are built from real responses captured by a Colab CPU job
(`tools/colab_predmkt_capture*.py`, run through `kaiju.colab.Job`, session always
stopped, 0.0 compute units used) and were run live on Colab, not on the local machine.
Where the nightly runs from the local machine they fail with the connection error,
which the runner reports as a failed source; on a machine that can reach the
hosts they work unchanged.

**Polymarket** (`polymarket`), keyless:

- Gamma `https://gamma-api.polymarket.com/markets?closed=false&order=volumeNum&
  ascending=false&limit=N`: the N biggest open markets by volume. Binary markets
  (outcomes Yes/No) only; `outcomes` and `clobTokenIds` arrive as JSON *strings*
  inside the JSON, and the first token is the Yes outcome.
- CLOB `https://clob.polymarket.com/prices-history?market=<Yes token>&interval=max&
  fidelity=1440`: `{"history": [{"t": unix, "p": probability}]}`, one point a
  day at an arbitrary time of day (the server snaps them). The last point of each
  UTC day is the day's value; today is dropped as unfinished.
- Series `PM_<market id>`, a probability in 0-1. The title carries the question.
  A market is identified by Gamma's numeric `id`, which is stable.

**Kalshi** (`kalshi`), keyless, `https://api.elections.kalshi.com/trade-api/v2`:

- The default market list is dominated by multivariate sports parlays
  (`KXMVECROSSCATEGORY...`, verified), so the adapter asks for **named economic
  series** (`SERIES` below): `events?series_ticker=S&status=open&
  with_nested_markets=true`. A market is kept when its `volume_fp` is at least
  `MIN_VOLUME` contracts. Series with no open event (KXUSNFP, KXFRM, KXUSTYLD on
  the day measured) simply yield nothing and are noted.
- Daily candles `series/S/markets/T/candlesticks?period_interval=1440`: the
  value is `price.close_dollars`, the last traded price of the day, in 0-1 (= the
  Yes probability). A day with no trade has `price: {}` and is SKIPPED, never
  filled from the bid/ask. Candles end at midnight New York, so the day a candle
  describes is the New York date of `end_period_ts - 1`.
- On a backfill the adapter also reads settled events (each series' `MAX_SETTLED`
  highest-volume settled markets) so past meetings and releases have history.
- Series `KALSHI_<market ticker>`.

Pure ASCII by project convention.
"""

import datetime as _dt
import json

from . import Series, adapter
from .. import net

# ------------------------------------------------------------------ Polymarket
GAMMA = "https://gamma-api.polymarket.com/markets?closed=%s&order=volumeNum&ascending=false&limit=%d"
CLOB = "https://clob.polymarket.com/prices-history?market=%s&interval=max&fidelity=1440"
PM_OPEN = 60
PM_CLOSED_BACKFILL = 25


def _jstr(v):
    """A field Polymarket sends as a JSON string (or, sometimes, already a list)."""
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def pm_markets(payload):
    """Gamma /markets reply -> [(id, question, yes_token)] for binary Yes/No markets."""
    if not isinstance(payload, list):
        raise net.NetError("Polymarket markets gave %r, expected a list" % (str(payload)[:80],))
    out = []
    for m in payload:
        outcomes, toks = _jstr(m.get("outcomes")), _jstr(m.get("clobTokenIds"))
        if outcomes and toks and len(outcomes) == 2 and str(outcomes[0]).lower() == "yes" and len(toks) == 2 and m.get("id"):
            out.append((str(m["id"]), m.get("question") or m.get("slug") or str(m["id"]), str(toks[0])))
    return out


def pm_daily(payload, today):
    """CLOB prices-history reply -> {UTC date: last probability of that day}, dropping today."""
    if not isinstance(payload, dict) or "history" not in payload:
        raise net.NetError("Polymarket prices-history gave %r, expected {'history': [...]}" % (str(payload)[:80],))
    out = {}
    for pt in sorted(payload["history"], key=lambda x: x["t"]):
        d = _dt.datetime.fromtimestamp(int(pt["t"]), _dt.timezone.utc).date()
        if d < today:
            out[d] = float(pt["p"])
    return out


@adapter("polymarket")
def fetch_polymarket(ctx):
    today = _dt.datetime.now(_dt.timezone.utc).date()
    todo = [(m, "false") for m in pm_markets(net.get_json(GAMMA % ("false", PM_OPEN))[0])]
    if ctx.backfill:
        todo += [(m, "true") for m in pm_markets(net.get_json(GAMMA % ("true", PM_CLOSED_BACKFILL))[0])]
    got = 0
    for (mid, question, token), state in todo:
        obs = pm_daily(net.get_json(CLOB % token)[0], today)
        if not obs:
            continue
        got += 1
        yield Series("PM_" + mid, obs, title="Polymarket Yes probability: %s" % question[:200], unit="prob", freq="D")
    if todo and not got:
        raise net.NetError("Polymarket: %d markets listed but none had any price history" % len(todo))


# ---------------------------------------------------------------------- Kalshi
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
# macro series chosen from Kalshi's 'Economics' category (866 series on 2026-11-04); an unknown or empty
# series is skipped with a note, so the list can grow without breaking the run
SERIES = ("KXFED", "KXFEDDECISION", "KXCPI", "KXCPICORE", "KXGDP", "KXUSNFP", "KXRATECUT", "KXUE", "KXFRM",
          "KXUSTYLD", "KXUSLEI", "KXHOUSESTART")
MIN_VOLUME = 5000.0          # contracts
MAX_SETTLED = 40
MAX_PER_SERIES_OPEN = 25


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def kalshi_markets(payload, min_volume=MIN_VOLUME):
    """events reply (with nested markets) -> [(ticker, title, open_time, volume)] above the volume floor."""
    if not isinstance(payload, dict) or "events" not in payload:
        raise net.NetError("Kalshi events gave %r, expected {'events': [...]}" % (str(payload)[:80],))
    out = []
    for e in payload["events"]:
        for m in e.get("markets") or []:
            v = _f(m.get("volume_fp"))
            if m.get("ticker") and v >= min_volume:
                out.append((m["ticker"], m.get("title") or m["ticker"], m.get("open_time"), v))
    return out


def _ny_date(ts):
    from zoneinfo import ZoneInfo
    return _dt.datetime.fromtimestamp(int(ts) - 1, ZoneInfo("America/New_York")).date()


def kalshi_daily(payload, today_ny):
    """candlesticks reply -> {New York date: last traded Yes price in 0-1}, skipping days with no trade."""
    if not isinstance(payload, dict) or "candlesticks" not in payload:
        raise net.NetError("Kalshi candlesticks gave %r, expected {'candlesticks': [...]}" % (str(payload)[:80],))
    out = {}
    for c in payload["candlesticks"]:
        close = (c.get("price") or {}).get("close_dollars")
        if close is None:
            continue
        d = _ny_date(c["end_period_ts"])
        if d < today_ny:
            out[d] = float(close)
    return out


def _events(series, status, limit):
    url = "%s/events?series_ticker=%s&status=%s&with_nested_markets=true&limit=%d" % (KALSHI, series, status, limit)
    return net.get_json(url)[0]


@adapter("kalshi")
def fetch_kalshi(ctx):
    import time
    from zoneinfo import ZoneInfo
    now = int(time.time())
    today_ny = _dt.datetime.now(ZoneInfo("America/New_York")).date()
    seen, empty, got = set(), [], 0
    for series in SERIES:
        picks = sorted(kalshi_markets(_events(series, "open", 50)), key=lambda x: -x[3])[:MAX_PER_SERIES_OPEN]
        if ctx.backfill:
            picks += sorted(kalshi_markets(_events(series, "settled", 100)), key=lambda x: -x[3])[:MAX_SETTLED]
        if not picks:
            empty.append(series)
            continue
        for tk, title, open_time, vol in picks:
            if tk in seen:
                continue
            seen.add(tk)
            start = now - 10 * 86400
            if ctx.backfill:
                start = int(_dt.datetime.fromisoformat(open_time.replace("Z", "+00:00")).timestamp()) if open_time else now - 400 * 86400
            obs = {}
            lo = start
            while lo < now:       # candlestick windows are kept under a year
                hi = min(lo + 300 * 86400, now)
                obs.update(kalshi_daily(net.get_json("%s/series/%s/markets/%s/candlesticks?start_ts=%d&end_ts=%d&period_interval=1440"
                                                     % (KALSHI, series, tk, lo, hi))[0], today_ny))
                lo = hi
            if obs:
                got += 1
                yield Series("KALSHI_" + tk, obs, title="Kalshi Yes probability: %s" % title[:200], unit="prob", freq="D")
    if empty:
        ctx.note("kalshi", "no market above %d contracts for: %s" % (MIN_VOLUME, ", ".join(empty)))
    if not got:
        raise net.NetError("Kalshi: no priced market for any of %d series" % len(SERIES))
