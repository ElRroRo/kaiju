"""Market prices through yfinance: indices, futures, ETFs, FX, crypto.

**Tier C, the FRED route** (owner, 2026-11-03). Yahoo's terms s.2(d) bar
collecting data "using any automated means ... without our express, prior
permission", and yfinance's README says the API "is intended for personal use
only". So a new install has this OFF, with the terms quoted and the
"Recommended for full use" mark; the owner's build has it on. It works from the
laptop and from Colab (tested 2026-11-03).

**The bitemporal trap.** Yahoo's `Adj Close` rewrites all history after every
dividend, and its `Close` is still split-adjusted, so a split rewrites the
past too (verified 2026-11-24 on NVDA 10:1 2024-06-10, XLE 2:1 2025-12-05,
XLF 1231:1000 2016-09-19). Kaiju stores `Close` with `auto_adjust=False` as a
REVISING series: when Yahoo rewrites history after a split, the store keeps the
old values as an earlier vintage and logs the restatement (ADR 0001, decision
2), so a rewind sees the price as it was quoted then. Dividend adjustment is
never stored; it is applied at question time if wanted. Historical backfill
lives in `kaiju/yahoo_history.py`, which uses Yahoo's split events to store
both the pre-split as-quoted close (`vintage_date=ref_date`) and the
split-adjusted restatement (`vintage_date=split_date`), marked `observed`.

The universe is deliberately wide (owner: "go wide"): world equity indices,
US sector ETFs, volatility, commodity futures across energy, metals, grains,
softs and livestock, freight-futures funds, FX majors and EM crosses, crypto.
A ticker Yahoo no longer serves is reported and skipped, never invented.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import MissingKey, Series, adapter

UNIVERSE = {
    # world equity indices
    "^GSPC": "S&P 500", "^NDX": "Nasdaq 100", "^DJI": "Dow Jones Industrial Average", "^RUT": "Russell 2000",
    "^STOXX50E": "Euro Stoxx 50", "^GDAXI": "DAX", "^FCHI": "CAC 40", "^FTSE": "FTSE 100", "FTSEMIB.MI": "FTSE MIB",
    "^IBEX": "IBEX 35", "^N225": "Nikkei 225", "^HSI": "Hang Seng", "000001.SS": "Shanghai Composite",
    "^KS11": "KOSPI", "^TWII": "Taiwan Weighted", "^BSESN": "BSE Sensex", "^BVSP": "Bovespa", "^MXX": "IPC Mexico",
    "XU100.IS": "BIST 100", "^AXJO": "S&P/ASX 200", "^GSPTSE": "S&P/TSX Composite", "^J203.JO": "JSE All Share",
    # US sectors (SPDR)
    "XLE": "Energy Select Sector SPDR", "XLF": "Financial Select Sector SPDR", "XLK": "Technology Select Sector SPDR",
    "XLI": "Industrial Select Sector SPDR", "XLV": "Health Care Select Sector SPDR", "XLP": "Consumer Staples Select Sector SPDR",
    "XLY": "Consumer Discretionary Select Sector SPDR", "XLU": "Utilities Select Sector SPDR", "XLB": "Materials Select Sector SPDR",
    "XLRE": "Real Estate Select Sector SPDR", "XLC": "Communication Services Select Sector SPDR", "KRE": "SPDR S&P Regional Banking",
    # rates and credit ETFs (market-priced)
    "TLT": "iShares 20+ Year Treasury Bond ETF", "HYG": "iShares iBoxx High Yield Corporate Bond ETF",
    "LQD": "iShares iBoxx Investment Grade Corporate Bond ETF", "EMB": "iShares J.P. Morgan USD EM Bond ETF",
    # volatility
    "^VIX": "Cboe Volatility Index (VIX)", "^VVIX": "Cboe VVIX", "^MOVE": "ICE BofA MOVE Index",
    # energy futures
    "CL=F": "WTI crude oil futures", "BZ=F": "Brent crude oil futures", "NG=F": "Henry Hub natural gas futures",
    "RB=F": "RBOB gasoline futures", "HO=F": "NY Harbor ULSD (heating oil) futures",
    # metals futures
    "GC=F": "Gold futures", "SI=F": "Silver futures", "HG=F": "Copper futures", "PL=F": "Platinum futures",
    "PA=F": "Palladium futures", "ALI=F": "Aluminium futures",
    # grains, oilseeds, softs, livestock
    "ZC=F": "Corn futures", "ZW=F": "Chicago wheat futures", "KE=F": "KC HRW wheat futures", "ZS=F": "Soybean futures",
    "ZM=F": "Soybean meal futures", "ZL=F": "Soybean oil futures", "ZO=F": "Oat futures", "ZR=F": "Rough rice futures",
    "KC=F": "Coffee futures", "CC=F": "Cocoa futures", "SB=F": "Sugar No. 11 futures", "CT=F": "Cotton futures",
    "OJ=F": "Orange juice futures", "LBR=F": "Lumber futures (physically delivered)", "LE=F": "Live cattle futures", "GF=F": "Feeder cattle futures",
    "HE=F": "Lean hog futures",
    # freight-futures funds (the free proxy for Baltic indices)
    "BDRY": "Breakwave Dry Bulk Shipping ETF", "BWET": "Breakwave Tanker Shipping ETF",
    # FX
    "EURUSD=X": "EUR/USD", "GBPUSD=X": "GBP/USD", "USDJPY=X": "USD/JPY", "USDCNY=X": "USD/CNY", "USDCHF=X": "USD/CHF",
    "AUDUSD=X": "AUD/USD", "USDCAD=X": "USD/CAD", "USDTRY=X": "USD/TRY", "USDBRL=X": "USD/BRL", "USDMXN=X": "USD/MXN",
    "USDINR=X": "USD/INR", "USDKRW=X": "USD/KRW", "USDZAR=X": "USD/ZAR", "DX-Y.NYB": "US Dollar Index",
    # crypto
    "BTC-USD": "Bitcoin (USD)", "ETH-USD": "Ether (USD)", "SOL-USD": "Solana (USD)",
    "USDT-USD": "Tether (USD)", "USDC-USD": "USD Coin (USD)",
}

# US industry funds (2026-12-04, owner: "we have a lack of sectors"). Finer than the eleven sector funds above, with
# daily history from 2000-2006 on (SMH 2000-06-05, XBI 2006-02-06, ITB 2006-05-05, checked through this adapter's own
# yfinance path). They are their own test family in moves.py: tested among themselves, never mixed into the market
# moves, so nothing the market list already shows changes.
INDUSTRY = {
    "SMH": "VanEck Semiconductor ETF", "SOXX": "iShares Semiconductor ETF", "XSD": "SPDR S&P Semiconductor ETF",
    "IGV": "iShares Expanded Tech-Software Sector ETF", "XBI": "SPDR S&P Biotech ETF", "IBB": "iShares Biotechnology ETF",
    "XOP": "SPDR S&P Oil & Gas Exploration & Production ETF", "OIH": "VanEck Oil Services ETF",
    "XHB": "SPDR S&P Homebuilders ETF", "ITB": "iShares U.S. Home Construction ETF", "XRT": "SPDR S&P Retail ETF",
    "ITA": "iShares U.S. Aerospace & Defense ETF", "XAR": "SPDR S&P Aerospace & Defense ETF",
    "IYT": "iShares U.S. Transportation ETF", "XTN": "SPDR S&P Transportation ETF", "XME": "SPDR S&P Metals & Mining ETF",
    "KBE": "SPDR S&P Bank ETF", "KIE": "SPDR S&P Insurance ETF", "GDX": "VanEck Gold Miners ETF",
}
UNIVERSE.update(INDUSTRY)


def code_for(ticker):
    """A store-safe series code for a Yahoo ticker."""
    return "YF_" + ticker.replace("^", "IDX_").replace("=F", "_FUT").replace("=X", "_FX").replace(".", "_").replace("-", "_")


def frames_to_series(frame, tickers, today=None):
    """A yfinance multi-ticker download (auto_adjust=False) -> Series per ticker.

    Today's bar is dropped: during trading it is the live price, not a close. It arrives as a close the next day."""
    import datetime as _d
    today = today or _d.date.today()
    out, missing = [], []
    for t in tickers:
        try:
            col = frame["Close"][t] if len(tickers) > 1 else frame["Close"]
        except KeyError:
            missing.append(t)
            continue
        obs = {}
        for ts, v in col.dropna().items():
            d = ts.date() if hasattr(ts, "date") else ts
            if d < today:
                obs[d] = float(v)
        if not obs:
            missing.append(t)
            continue
        out.append(Series(code_for(t), obs, title="%s, close (Yahoo, %s)" % (UNIVERSE.get(t, t), t),
                          unit="price", freq="D", revising=True, revision_window_days=None))
    return out, missing


@adapter("yahoo")
def fetch(ctx):
    try:
        import yfinance as yf
    except ImportError:
        raise MissingKey("yfinance is not installed: pip install yfinance (and switch the 'yahoo' source on)")
    tickers = sorted(UNIVERSE)
    period = "max" if ctx.backfill else "1mo"
    frame = yf.download(tickers, period=period, interval="1d", auto_adjust=False, actions=False,
                        progress=False, group_by="column", threads=True)
    series, missing = frames_to_series(frame, tickers)
    if not series:
        raise RuntimeError("Yahoo returned no prices for any of %d tickers" % len(tickers))
    if missing:
        print("yahoo: no data for %d tickers: %s" % (len(missing), ", ".join(missing[:20])))
    for s in series:
        yield s
