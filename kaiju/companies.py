"""Listed US companies: SEC's ticker file (CIK, name, ticker, exchange) joined to Nasdaq's stock list (sector,
industry, market cap, country), kept as dated snapshots (2026-12-04, Finviz plan step 5).

Two free requests: www.sec.gov/files/company_tickers_exchange.json (through net, with Kaiju's SEC User-Agent) and
api.nasdaq.com's screener download (one JSON for every NASDAQ, NYSE and AMEX listing), asked for under Kaiju's own name.
The join is by ticker, and a row says whether the two names agree too (`match`: "ticker and name" or "ticker only"),
so a reused ticker is visible rather than silently trusted.

Each refresh writes <KAIJU_DATA>/companies/<date>.parquet only when the table changed. A market cap is the day the
list was read, never the date a page is about: whoever shows one says "today" and the snapshot date. Pure ASCII.
"""
import datetime as _dt
import functools
import glob
import os
import re

NASDAQ_URL = "https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=25&offset=0&download=true"
NASDAQ_HEADERS = {"Accept": "application/json"}   # with Kaiju's own User-Agent, added per request (answered 200)
COLUMNS = ("cik", "ticker", "name", "exchange", "nasdaq_name", "sector", "industry", "market_cap", "country", "match")
STOP = {"inc", "corp", "corporation", "co", "company", "ltd", "plc", "holdings", "holding", "group", "the", "common",
        "stock", "class", "a", "b", "c", "shares", "ordinary", "sa", "nv", "ag", "lp", "llc", "trust", "de", "new"}


def root():
    from . import store
    return os.path.join(store.ROOT, "companies")


def _tick(t):
    return re.sub(r"[./]", "-", str(t or "").strip().upper())


def _words(name):
    return {w for w in re.findall(r"[a-z0-9]+", str(name or "").lower()) if w not in STOP}


def _cap(x):
    try:
        v = float(str(x).replace(",", "").replace("$", ""))
    except ValueError:
        return None
    return v if v > 0 else None


def join(sec, nasdaq):
    """SEC rows ({cik, name, ticker, exchange}) + Nasdaq rows ({symbol, name, sector, ...}) -> sorted table rows."""
    nas = {_tick(r.get("symbol")): r for r in nasdaq if r.get("symbol")}
    out = {}
    for r in sec:
        t = _tick(r.get("ticker"))
        if not t or r.get("cik") is None:
            continue
        n = nas.get(t)
        row = {"cik": str(int(r["cik"])), "ticker": t, "name": r.get("name"), "exchange": r.get("exchange"),
               "nasdaq_name": None, "sector": None, "industry": None, "market_cap": None, "country": None, "match": None}
        if n:
            row.update(nasdaq_name=n.get("name"), sector=n.get("sector") or None, industry=n.get("industry") or None,
                       market_cap=_cap(n.get("marketCap")), country=n.get("country") or None,
                       match="ticker and name" if _words(r.get("name")) & _words(n.get("name")) else "ticker only")
        out[t] = row
    return sorted(out.values(), key=lambda r: (r["ticker"], r["cik"]))


def fetch_nasdaq():
    from . import net
    data, _ = net.get_json(NASDAQ_URL, headers=NASDAQ_HEADERS, timeout=90, retries=2)
    rows = ((data or {}).get("data") or {}).get("rows") or []
    if len(rows) < 3000:
        raise RuntimeError("Nasdaq's stock list came back with %d rows" % len(rows))
    return rows


def refresh(today=None):
    """Read both lists and write today's snapshot if the table changed. Returns a summary."""
    import pandas as pd
    from . import spine
    from . import settings
    today = today or _dt.date.today()
    if not settings.contact():
        raise RuntimeError("SEC asks every client to name a contact: add one in Setup (or set KAIJU_CONTACT), "
                           "then run this again")
    rows = join(spine.fetch_company_tickers(), fetch_nasdaq())
    df = pd.DataFrame(rows, columns=list(COLUMNS))
    os.makedirs(root(), exist_ok=True)
    last = latest()
    if last and pd.read_parquet(last).reset_index(drop=True).equals(df.reset_index(drop=True)):
        return {"written": None, "rows": len(df), "same_as": os.path.basename(last)}
    path = os.path.join(root(), "%s.parquet" % today.isoformat())
    df.to_parquet(path, index=False)
    table.cache_clear()
    return {"written": path, "rows": len(df), "with_nasdaq": int(df["sector"].notna().sum()),
            "name_agrees": int((df["match"] == "ticker and name").sum())}


def latest(on=None):
    """The newest snapshot file (on or before `on`), or None."""
    files = sorted(glob.glob(os.path.join(root(), "????-??-??.parquet")))
    if on is not None:
        files = [f for f in files if os.path.basename(f)[:10] <= str(on)[:10]]
    return files[-1] if files else None


@functools.lru_cache(maxsize=4)
def table(path):
    """{cik: row} of one snapshot; a CIK with several tickers keeps the largest listing."""
    import pandas as pd
    out = {}
    for r in pd.read_parquet(path).to_dict("records"):
        cap = r.get("market_cap")
        r["market_cap"] = None if cap is None or cap != cap else float(cap)
        old = out.get(r["cik"])
        if old is None or (r["market_cap"] or 0) > (old["market_cap"] or 0):
            out[r["cik"]] = r
    return out


def _screener():
    """The Finviz screener module, or None where it is not installed (the public copy leaves it out: it reads
    screener pages Finviz's robots.txt disallows)."""
    try:
        from . import finviz_screener
    except ImportError:
        return None
    return finviz_screener


@functools.lru_cache(maxsize=2)
def _finviz(stamp):
    return _screener().table()


def finviz_table():
    """{ticker: Finviz screener row}, re-read when a sector file changes; {} without the screener."""
    if _screener() is None:
        return {}
    files = sorted(glob.glob(os.path.join(_screener().root(), "*.parquet")))
    return _finviz(tuple((f, os.path.getmtime(f)) for f in files)) if files else {}


def of_ciks(ciks):
    """({cik: row}, snapshot date) from the newest snapshot, for the CIKs Kaiju knows. A row whose SEC and Nasdaq
    names agree also carries its Finviz sector and industry (finviz_screener) where Finviz lists the ticker."""
    path = latest()
    if not path:
        return {}, None
    t, fv = table(path), finviz_table()
    out = {}
    for c in ciks:
        if not (str(c).isdigit() and str(int(c)) in t):
            continue
        r = dict(t[str(int(c))])
        f = fv.get(r["ticker"]) if r.get("match") == "ticker and name" else None
        r["finviz_sector"], r["finviz_industry"] = (f["sector"], f["industry"]) if f else (None, None)
        out[c] = r
    return out, os.path.basename(path)[:10]


def main():
    import json
    print(json.dumps(refresh(), indent=2, default=str))


if __name__ == "__main__":
    main()
