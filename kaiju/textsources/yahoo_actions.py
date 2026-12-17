"""Dividends and stock splits for the Yahoo price universe ( leftover).

**Events, not series (decided 2026-11-05).** A dividend or split is a dated
fact about one ticker, irregular and sparse: a quarterly dividend is 4 points a
year, a split a few in a lifetime. As a numeric series it would be mostly
holes, would enter the anomaly scan as a "series" (a one-point jump is a
meaningless anomaly), and a split ratio is not a level that can be differenced.
As dated documents they sit where "explain" already looks: a price move on an
ex-dividend day is answered by the event, and the move's own size is compared
in the caller. So each action is one document and one rule mention in the text
store, and `explain.explain` lists the actions of a Yahoo series' ticker next
to the ranked events (`corporate_actions`).

**What is stored.** One document per (ticker, ex-date, kind), id
`yahoo_actions:<ticker>:<ex-date>:<dividend|split>`: the amount per share (a
dividend) or the ratio `new:old` (a split), the ticker's Kaiju series code, and
the link to the Yahoo quote page. Event types: `ex_dividend`, `stock_split`.

**Time.** yfinance gives the EX-date only (a dividend is stamped midnight New
York, a split 09:30). The declaration came earlier but is not in the data, so a
rewind must not see the action before the ex-date: `published_at` is the END of
the ex-date, New York time. Late, never early. `happened_on` is the ex-date.

**Basis.** Yahoo restates dividend amounts after a later split (AAPL's 1987
dividend is 0.000536 per share today), so an amount is "as Yahoo showed it when
Kaiju first recorded the id"; Kaiju skips ids it already holds and does not
chase restatements. The price series (`YF_*`, unadjusted `Close`) is where a
split is visible as a level change; this source is what says why.

**Terms.** Same as the `yahoo` source (tier C, off by default, on in the
owner's build): the job runs only when `yahoo` is enabled. Indices, futures and
FX carry no actions in Yahoo (S&P 500: none); ETFs and stocks do.

Pure ASCII by project convention.
"""

import datetime as _dt

from .. import textstore
from . import eventdocs
from .fed import end_of_day

SOURCE = "yahoo_actions"
EXTRACTOR = "rule:yahoo-actions"
QUOTE_URL = "https://finance.yahoo.com/quote/%s/history/"


def _ratio(x):
    """A split ratio 4.0 -> '4:1'; 0.5 (a reverse split) -> '1:2'; 1.5 -> '3:2'."""
    from fractions import Fraction
    f = Fraction(x).limit_denominator(100)
    return "%d:%d" % (f.numerator, f.denominator)


def check_records(records, ticker):
    if not isinstance(records, (list, tuple)):
        raise ValueError("Yahoo actions for %s are not a list: %r" % (ticker, type(records).__name__))
    for r in records:
        if "date" not in r or ("dividend" not in r and "split" not in r):
            raise ValueError("Yahoo actions for %s: a record has no date or amount: %r" % (ticker, list(r)))
    return records


def rows_for(ticker, records, title=None, recorded_at=None):
    """Records of `{date, dividend, split}` (the shape of yfinance's `Ticker.actions`) -> (documents, mentions).

    A record with a dividend and a split on one day gives two documents. Zero means none."""
    from ..adapters.yahoo import code_for, UNIVERSE
    now = recorded_at or textstore._now()
    name = title or UNIVERSE.get(ticker, ticker)
    docs, mentions = [], []
    for r in check_records(records, ticker):
        ex = _dt.date.fromisoformat(str(r["date"])[:10])
        when = end_of_day(ex)
        div, spl = float(r.get("dividend") or 0.0), float(r.get("split") or 0.0)
        for kind, etype, amount, text in (
                ("dividend", "ex_dividend", div, "%s goes ex-dividend: %g per share" % (name, div)),
                ("split", "stock_split", spl, "%s stock split %s" % (name, _ratio(spl) if spl else ""))):
            if not amount or amount < 0:
                continue
            did = "yahoo_actions:%s:%s:%s" % (ticker, ex.isoformat(), kind)
            title_ = "%s (%s) %s on %s" % (name, ticker, "ex-dividend" if kind == "dividend" else "split", ex)
            docs.append(eventdocs.doc_row(
                did, SOURCE, kind, QUOTE_URL % ticker, title_, when, now, summary=text,
                meta={"ticker": ticker, "series_code": code_for(ticker), "ex_date": ex.isoformat(),
                      "action": kind, "amount": amount, "ratio": _ratio(amount) if kind == "split" else None,
                      "basis": "Yahoo, as first recorded"}))
            mentions.append(eventdocs.mention_row(
                did, SOURCE, when, now, None, ticker, "security", text, etype, EXTRACTOR,
                happened_on=ex.isoformat(), evidence=text, confidence="high"))
    return docs, mentions


def ingest(ticker, records, title=None):
    docs, mentions = rows_for(ticker, records, title=title)
    return eventdocs.ingest_rows(docs, mentions) if docs else 0


# ---- network (isolated) ---------------------------------------------------------

def _records(frame):
    """A yfinance actions DataFrame -> the plain records the parser takes."""
    out = []
    for ts, r in frame.iterrows():
        out.append({"date": ts.isoformat(), "dividend": float(r.get("Dividends", 0.0) or 0.0),
                    "split": float(r.get("Stock Splits", 0.0) or 0.0)})
    return out


def fetch_actions(ticker):
    """All actions Yahoo holds for one ticker (the full history in one call)."""
    try:
        import yfinance as yf
    except ImportError:
        from ..adapters import MissingKey
        raise MissingKey("yfinance is not installed: pip install yfinance (and switch the 'yahoo' source on)")
    return _records(yf.Ticker(ticker).actions)


def history(start, end, known=(), fetch=None, tickers=None, visible_by=None):
    """Every action with an ex-date in [start, end] for the Yahoo universe. Returns counts and errors.

    One yfinance call per ticker (about 100); a ticker that errors is reported, never skipped silently. If
    no ticker at all returns an action (the universe has dozens of dividend-paying ETFs) the response has
    changed shape, so it is an error, not a quiet zero. With `visible_by`, an action whose end of ex-date is
    later than that instant is left for a later run, so no document is recorded before it counts as public."""
    from ..adapters.yahoo import UNIVERSE
    fetch = fetch or fetch_actions
    known, new, seen, errors, fetched = set(known), 0, 0, [], 0
    ts = list(tickers or sorted(UNIVERSE))
    for t in ts:
        try:
            allrecs = fetch(t)
        except Exception as e:
            errors.append("%s: %s" % (t, str(e)[:120]))
            continue
        fetched += len(allrecs)
        recs = [r for r in allrecs if start <= _dt.date.fromisoformat(str(r["date"])[:10]) <= end]
        seen += len(recs)
        docs, mentions = rows_for(t, recs)
        keep = [i for i, d in enumerate(docs) if d["doc_id"] not in known
                and (visible_by is None or d["published_at"] <= visible_by)]
        if keep:
            new += eventdocs.ingest_rows([docs[i] for i in keep], [mentions[i] for i in keep])
    if len(ts) >= 5 and not errors and fetched == 0:
        errors.append("no ticker of %d returned any dividend or split: the response has changed" % len(ts))
    return {"new": new, "seen": seen, "errors": errors}


def job_yahoo_actions(day, known, fetch=None, tickers=None):
    """The last ten days' actions (an ex-date can reach Yahoo a day or two late); stored ids are skipped.
    Runs only when the `yahoo` source is on (capture checks that through MODULE_JOBS)."""
    res = history(day - _dt.timedelta(days=10), day, known=known, fetch=fetch, tickers=tickers,
                  visible_by=_dt.datetime.now(_dt.timezone.utc))
    return ("ok" if not res["errors"] else "partial"), {"new": res["new"], "seen": res["seen"],
                                                        "errors": len(res["errors"])}
