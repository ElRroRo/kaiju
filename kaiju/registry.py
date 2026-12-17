"""The source registry, carrying the design's four axes.

The rubric is four independent axes, not one tier, because ~100 real entries
failed on axes that a single grade cannot express: CBO is pristine government
data behind a WAF, TUIK is a Tier 1 statistical office that is contractually
closed, OFR FSI is a US Treasury body publishing numbers it cannot recompute.

    provenance  official | reputable_nonofficial | vendor | independent
    access      api_clean | api_keyed | browser_required | bot_blocked
                | contract_required | bulk_only | blocked
    licence     open | attribution | internal_only | tos_violation | unstated
    epistemic   strong | adequate | consume_only | contested | unvalidated

**Tier is derived, display-only, and computed from provenance + epistemic
only.** Access and licence never move it: a firewall is not an argument about
data quality. Tier answers exactly one question - should you believe this
number? Each axis drives its own behaviour instead: epistemic sets scan weight,
licence fires the export warning, access decides adapter technique.

**`bot_blocked` is new, added 2026-08-17, and it splits what `browser_required`
used to conflate.** Kaiju acquired a headless browser for its own UI testing,
which should have unlocked every source in that class. It unlocked exactly one
kind: pages that merely *render* their data client-side. ICE was in that class,
and watching the page's own requests exposed an undocumented JSON endpoint that
answers a plain HTTP client - a real gap closed.

The other kind did not budge. CBO and NFIB return 403 to headless Chrome just
as they do to urllib, and ENAG answers 525 because its own origin TLS is
broken. Those sources are not asking for a renderer; they are refusing
automation, and **Kaiju does not defeat bot detection to take data somebody has
decided not to serve it**. They stay recorded as gaps, which is the honest
outcome and cheaper than a fragile arms race a scheduled job would lose
quietly at 19:00 some night.

This file holds the sources Kaiju actually ingests. The full ~100-entry survey
lives in the research documents on the `research/*` branches; entries graduate
to here when an adapter is built, which is the same grown-by-use discipline the
entity graph follows.

Pure ASCII by project convention.
"""

TIER_1 = 1
TIER_2 = 2
TIER_3 = 3

# Sources whose every observation is a FORECAST stored as a vintage
# (ref_date = the period forecast, vintage_date = the survey's release), with no
# flat observations at all. Read as a time series ("latest vintage per ref_date")
# the curve is a mix of horizons, not a history of anything; the anomaly scan
# found Livingston T-bond and prime-rate "moves" with z up to 9.7 that way
# (closeout audit C4, 2026-11-05). The scan leaves them out of every yardstick;
# they stay readable, and the consensus family reads forecast archives by its own
# rules (kaiju/consensus.py).
FORECAST_ARCHIVES = frozenset({"spf", "livingston"})


def is_forecast_archive(source):
    return source in FORECAST_ARCHIVES


def tier(provenance, epistemic):
    """Derive the display tier. Access and licence deliberately play no part."""
    if epistemic in ("contested", "unvalidated"):
        return TIER_3
    if provenance == "official":
        return TIER_1 if epistemic in ("strong", "adequate") else TIER_2
    if provenance == "reputable_nonofficial":
        return TIER_1 if epistemic == "strong" else TIER_2
    if provenance == "vendor":
        return TIER_2 if epistemic == "strong" else TIER_3
    return TIER_2 if epistemic == "strong" else TIER_3


def _s(name, provenance, access, licence, epistemic, cadence, home, note=""):
    return {"name": name, "provenance": provenance, "access": access,
            "licence": licence, "epistemic": epistemic, "cadence": cadence,
            "home": home, "note": note,
            "tier": tier(provenance, epistemic)}


SOURCES = {
    "shocks": _s(
        "Identified macro shocks (academic)", "reputable_nonofficial",
        "bulk_file", "cc_by_or_public_domain", "adequate", "irregular",
        "federalreserve.gov, frbsf.org, github.com",
        "Five publishers, not one: the Gilchrist-Zakrajsek excess bond "
        "premium (Fed Board, monthly), Jarocinski-Karadi policy and "
        "information shocks, Bauer-Swanson policy surprises (SF Fed), and "
        "Kanzig OPEC oil supply news, and the NY Fed GSCPI. Bulk-file "
        "exception approved by the "
        "owner 2026-08-26 with size and cadence stated; ~565 KB total, "
        "monthly to irregular. `epistemic` is ADEQUATE rather than strong on "
        "purpose - each is one identification scheme from one paper, an "
        "author can stop updating without announcing it, and a new vintage "
        "RE-ESTIMATES history rather than revising it. Never treat one as "
        "overdue the way a statistical release is overdue."),
    "ecb": _s(
        "European Central Bank", "official", "api_clean", "unstated", "strong",
        "daily", "data-api.ecb.europa.eu",
        "FX reference rates and the AAA spot curve. Licence is 'public "
        "information purposes only' rather than an open badge - unstated, not "
        "open, and a design decision says label it and warn at export."),
    "treasury": _s(
        "US Treasury", "official", "api_clean", "open", "strong",
        "daily", "home.treasury.gov",
        "Daily par yield curve, still on a legacy paginated XML feed whose URL "
        "scheme already changed once in 2022."),
    "dol_eta539": _s(
        "US DOL ETA-539", "official", "bulk_only", "open", "strong",
        "weekly", "oui.doleta.gov",
        "State-level weekly UI claims, the rarest thing in the store: weekly "
        "meso labour data. Whole-file re-pull, made cheap by conditional GET. "
        "Adapter asserts DOL's own identity c19 = c17*100/c18."),
    "epu": _s(
        "Economic Policy Uncertainty", "reputable_nonofficial", "bulk_only",
        "attribution", "strong", "monthly", "policyuncertainty.com",
        "Baker-Bloom-Davis, CC BY 4.0, with real validation literature. US "
        "news-based index reaches back to 1900. Bulk-file exception approved "
        "2026-08-16 for the two headline workbooks and EXTENDED 2026-09-06 to "
        "three more, with size and cadence stated: Categorical_EPU_Data.xlsx "
        "(106 KB, 11 US policy categories incl. trade and monetary), "
        "EMV_Data.xlsx (283 KB, 45 equity-volatility trackers), and "
        "All_Daily_TPU_Data.csv (250 KB) - the only DAILY series this "
        "publisher has, and the reason to take it: everything else here is "
        "monthly, so a trade-policy shock is otherwise visible three weeks "
        "late. All five serve ETag/Last-Modified and move monthly."),
    "wui": _s(
        "World Uncertainty Index", "reputable_nonofficial", "bulk_only",
        "unstated", "adequate", "quarterly", "worlduncertaintyindex.com",
        "Ahir-Bloom-Furceri, counting 'uncertainty' in the EIU's country "
        "reports. The method is why it is here: Baker-Bloom-Davis needs a "
        "national newspaper archive with a stable digital index, which about "
        "twenty countries have, while one publisher writing to one template "
        "about everybody reaches 143 economies from the 1950s - most of "
        "which have no uncertainty measure of any other kind. Quarterly WUI "
        "and WTUI, quarterly pandemic and fiscal, plus a 71-country MONTHLY "
        "panel since 2008. Three workbooks, 1.5 MB / 640 KB / 258 KB, "
        "released quarterly. LICENCE IS UNSTATED - checked 2026-09-06, the "
        "site carries no terms page, no Creative Commons mark and no "
        "citation block - so a design decision labels and warns at export rather "
        "than blocking. TRAP: every URL embeds its release month "
        "(/wp-content/uploads/2026/07/) and the monthly file carries the "
        "release in its filename, so a hardcoded link WILL rot; the adapter "
        "reads the data page for the current one. NOT MODELLED: "
        "WUSI_Data.xlsx is 8 tabs x 142 countries of BILATERAL spillover, "
        "which is 1,136 edges between two economies rather than series "
        "about one."),
    "snb": _s(
        "Swiss National Bank", "official", "api_clean", "attribution", "strong",
        "daily", "data.snb.ch",
        "Keyless JSON/CSV cubes. Its CSV carries a PublishingDate header, so "
        "Swiss data lands as vintage_kind=published rather than observed - one "
        "of very few free sources that dates its own vintages."),
    "bundesbank": _s(
        "Deutsche Bundesbank", "official", "api_clean", "attribution", "strong",
        "daily", "api.statistiken.bundesbank.de",
        "Svensson-derived zero-coupon curve under BBSIS. Survived the 30 June "
        "2026 retirement of the legacy time-series database, which is now 404."),
    "bis": _s(
        "Bank for International Settlements", "official", "api_clean",
        "attribution", "strong", "monthly", "stats.bis.org",
        "Effective exchange rates. The v2 API answers CSV; v1 406s. Baskets "
        "are reweighted every three years - a structural break, not a "
        "revision, and relationships must know the difference."),
    "worldbank": _s(
        "World Bank", "official", "api_clean", "attribution", "adequate",
        "annual", "api.worldbank.org",
        "Not SDMX. Broad country coverage, annual, heavily revised - which is "
        "why it is stored as a revising series."),
    "eurostat": _s(
        "Eurostat", "official", "api_clean", "attribution", "strong",
        "monthly", "ec.europa.eu",
        "SDMX 2.1. The richest meso source found in either research wave: "
        "NUTS2/NUTS3 regions crossed with NACE industry, reaching genuine "
        "4-digit NACE."),
    "gsw": _s(
        "Fed GSW zero-coupon yield curve", "official", "bulk_only", "open",
        "strong", "daily", "www.federalreserve.gov",
        "Nelson-Siegel-Svensson fitted curve, public domain, daily back to "
        "1961-06-14 - the deepest series on the free list. One 16.6 MB file "
        "with ETag and Last-Modified, so it moves only on the days it changes - "
        "which is the condition the owner attached when approving it on "
        "2026-08-18. Its adapter recomputes the published curve from the "
        "published Svensson parameters before storing anything."),
    "eia": _s(
        "US Energy Information Administration", "official", "api_keyed",
        "open", "strong", "weekly", "api.eia.gov",
        "The physical energy layer: Weekly Petroleum Status Report stocks, "
        "weekly natural gas storage, and spot prices. Kaiju held prices of "
        "everything and inventories of nothing before this. Caps at 5,000 rows "
        "per response and states `total`, so the pager asserts it holds every "
        "row the service said matched."),
    "usda": _s(
        "USDA NASS QuickStats", "official", "api_keyed", "open", "strong",
        "annual", "quickstats.nass.usda.gov",
        "The other end of every weather channel the research cited - ENSO to "
        "yields, drought to county output. `get_counts` reports a query's size "
        "before it runs, and the service refuses anything over 50,000 records. "
        "Traps: `Value` is a comma-formatted STRING, and there is no date "
        "column at all - the period is built from year + reference_period."),
    "tcmb": _s(
        "Central Bank of the Republic of Turkiye (EVDS)", "official",
        "api_keyed", "attribution", "adequate", "daily", "evds3.tcmb.gov.tr",
        "The only real Turkish API - TUIK's SDMX service is alive but "
        "contractually closed to private users. THE DEAD PATH SUCCEEDS AND THE "
        "LIVE PATH FAILS: the documented /service/evds/ returns 200 with an "
        "HTML shell, while the working base carries no such segment and "
        "answers 403 with a typed body when the key header is withheld. Key is "
        "an HTTP HEADER named `key`, never a query parameter."),
    "portwatch": _s(
        "IMF PortWatch chokepoints", "official", "api_clean", "unstated",
        "adequate", "daily", "services9.arcgis.com",
        "AIS-derived DAILY transits and capacity through 28 maritime "
        "chokepoints - Suez, Panama, Hormuz, Bab el-Mandeb, Malacca - back to "
        "2019. Free and keyless, which broke the assumption that AIS data is "
        "paid-vendor-only. The only near-real-time physical-flow signal Kaiju "
        "holds; everything else is a compiled statistic. Licence is UNSTATED: "
        "the ArcGIS item resolves to IMF general terms, so a design decision labels "
        "and warns at export rather than blocking. Trap: the DCAT feed at "
        "portwatch.imf.org lists 2,192 ArcGIS Hub PAGES, not data."),
    "imf": _s(
        "International Monetary Fund", "official", "api_clean", "attribution",
        "adequate", "monthly", "api.imf.org",
        "SDMX 2.1 on api.imf.org - `dataservices.imf.org` no longer resolves "
        "at all, so every wrapper library written against it is dead rather "
        "than degraded. How Kaiju reaches China and the ~150 economies with no "
        "usable direct source. A wrong key answers 200 with a complete, "
        "freshly stamped, EMPTY dataset, so the adapter treats no series as a "
        "failure."),
    "cftc": _s(
        "CFTC Commitments of Traders", "official", "api_clean", "open",
        "strong", "weekly", "publicreporting.cftc.gov",
        "Socrata, live and unauthenticated. Its open_interest_all field closed "
        "the exchange-open-interest scope item outright."),
    "warn": _s(
        "WARN Act layoff notices, monthly by state (Big Local News integrated file)", "reputable_nonofficial",
        "bulk_file", "open", "adequate", "daily", "github.com/biglocalnews/warn-github-flow",
        "State public records aggregated by Stanford's Big Local News; superseded versions dropped; revising "
        "because states post late."),
    "agrifood": _s(
        "EU Agri-food Data Portal prices (dairy, cereals, meat, rice, oilseeds, sugar, fertilisers)", "official",
        "api_clean", "attribution", "strong", "weekly", "api.tech.ec.europa.eu/agrifood",
        "Keyless; Commission reuse decision of 12 Dec 2011. Prices are strings with comma decimals for some "
        "products, and some units are national currency."),
    "bitstamp": _s(
        "Bitstamp daily prices (BTC from 2011)", "vendor", "api_clean", "unstated", "adequate", "daily",
        "bitstamp.net", "Keyless public market-data API; terms not yet read."),
    "deribit": _s(
        "Deribit DVOL implied volatility (BTC, ETH)", "vendor", "api_clean", "unstated", "adequate", "daily",
        "deribit.com", "Public JSON-RPC, no key. Terms not yet read."),
    "defillama": _s(
        "DefiLlama stablecoin supply and DeFi TVL", "independent", "api_clean", "internal_only", "adequate",
        "daily", "defillama.com", "Site terms: personal, non-commercial use (tier B)."),
    "pinksheet": _s(
        "World Bank commodity prices (Pink Sheet), monthly from 1960", "official", "bulk_file", "open", "strong",
        "monthly", "worldbank.org/en/research/commodity-markets",
        "CC BY 4.0. The xlsx link changes monthly, so it is read from the page each run."),
    "polymarket": _s(
        "Polymarket implied probabilities (largest open binary markets, daily)", "vendor", "api_clean",
        "tos_violation", "unvalidated", "daily", "gamma-api.polymarket.com",
        "TIER C, the FRED route: off by default. NOT reachable from the local machine (Turkey resets the "
        "connection); built from responses captured through a Colab CPU job and run live there. Prices are "
        "traders' probabilities, not forecasts with a track record."),
    "kalshi": _s(
        "Kalshi implied probabilities (named economic series: Fed, CPI, GDP, unemployment, daily)", "vendor",
        "api_clean", "tos_violation", "unvalidated", "daily", "api.elections.kalshi.com",
        "TIER C, the FRED route: off by default. NOT reachable from the local machine (Turkey resets the "
        "connection); built from responses captured through a Colab CPU job and run live there. The default "
        "market list is sports parlays, so the adapter asks for named economic series."),
    "usda_mpr": _s(
        "USDA livestock mandatory price reporting: boxed beef and pork cutouts, negotiated slaughter cattle (daily)",
        "official", "api_clean", "open", "strong", "daily", "mpr.datamart.ams.usda.gov",
        "Keyless JSON from USDA AMS Market News; no restriction on use if USDA data is not altered. ROUTE COLAB: from "
        "the local machine the host resolved once and then failed to resolve in 17 of 17 later attempts (2026-11-05), "
        "from Colab 23 of 23 requests of the first run answered 200 and so did every later one; the lead wires the remote route (`route` below). 13 series from "
        "three reports (LM_XB403 from 2004, LM_PK602 from 2013, LM_CT100 from 2019). Lead (a), 2026-11-05."),
    "unctad": _s(
        "UNCTADstat maritime: liner and port connectivity, seaborne trade, container port throughput", "official",
        "bulk_file", "attribution", "strong", "quarterly", "unctadstat.unctad.org",
        "CC BY 3.0 IGO. Four 7z bulk files from the Data Centre API (needs a 7z command or py7zr to read). "
        "Cut to ~1,500 series: 191 economies (LSCI), 255 large ports (PLSCI), groups plus country totals "
        "(seaborne), groups plus countries (container)."),
    "cboe": _s(
        "Cboe volatility and strategy indices (VIX family, SKEW, BXM, PUT, implied correlation), daily history",
        "vendor", "api_clean", "tos_violation", "strong", "daily", "cdn.cboe.com",
        "TIER C, the FRED route: off for a new install, terms quoted, on in the owner's build. Cboe's terms bar "
        "storing the data without consent. Thirty index CSVs, the full history re-read each run."),
    "binance": _s(
        "Binance spot closes and volume, and USD-M funding rates, for 20 USDT pairs (archive from 2017)",
        "vendor", "bulk_file", "unstated", "adequate", "daily", "data.binance.vision",
        "Public data archive plus the market-data API hosts; terms not yet read. The spot archive switched to "
        "microsecond timestamps in 2025-01."),
    "coinbase": _s(
        "Coinbase Exchange daily candles, 12 USD pairs (from 2015)", "vendor", "api_clean", "unstated", "adequate",
        "daily", "api.exchange.coinbase.com", "Keyless public candles, 300 per request; terms not yet read. "
        ""),
    "kraken": _s(
        "Kraken daily OHLC, 10 USD pairs (latest 720 days only)", "vendor", "api_clean", "unstated", "adequate",
        "daily", "api.kraken.com", "Keyless public OHLC; the API returns only the latest 720 candles, so history "
        "is what accumulates from here. Terms not yet read."),
    "shiller": _s(
        "Shiller U.S. stock market data 1871-: S&P composite, dividends, earnings, CPI, CAPE", "reputable_nonofficial",
        "bulk_file", "unstated", "adequate", "as_needed", "econ.yale.edu/~shiller",
        "FROZEN: the file on Yale's server ends at 2023-09 (verified 2026-11-04), so the nightly check will find it "
        "quiet. The 150 years of history is the value. Legacy .xls, needs xlrd."),
    "french": _s(
        "Fama-French factors (3, 5, momentum; monthly and daily) and 12 and 49 industry portfolios, from 1926",
        "reputable_nonofficial", "bulk_file", "unstated", "strong", "monthly",
        "mba.tuck.dartmouth.edu/pages/faculty/ken.french",
        "CRSP-based, re-estimated with CRSP, so revising. Only monthly or daily return tables are taken; the "
        "annual, firm-count and size tables are skipped."),
    "finra": _s(
        "FINRA daily short-sale volume, market totals (consolidated NMS, from 2018-08-01)", "official",
        "bulk_file", "tos_violation", "adequate", "daily", "cdn.finra.org/equity/regsho/daily",
        "TIER C, the FRED route: off for a new install, terms quoted, on in the owner's build. FINRA's terms bar "
        "bulk copying and scraping tools. Per-symbol files are NOT stored: only four market-level daily series "
        "(short, exempt, total volume, short share); the symbol files stay at a stable URL. Volumes can be "
        "fractional shares."),
    "fao": _s(
        "FAO Food Price Index and sub-indices (meat, dairy, cereals, oils, sugar), nominal and real", "official",
        "bulk_file", "attribution", "strong", "monthly", "fao.org/worldfoodsituation",
        "CC BY 4.0 under the FAO database terms of use. Monthly from 1990, annual from 1961. The dated xlsx link "
        "changes monthly so it is read from the page each run. Revised for recent months."),
    "spf": _s(
        "Philadelphia Fed Survey of Professional Forecasters (mean and median, 1968-)", "official",
        "bulk_file", "unstated", "adequate", "quarterly", "philadelphiafed.org",
        "Every survey's forecast of every target period, stored as (target, release date, value) vintages, so a "
        "rewind sees only the surveys already released. Release dates exact from 1990 Q2; before that the end of "
        "the survey quarter (the true dates are not known)."),
    "livingston": _s(
        "Philadelphia Fed Livingston Survey (mean and median, 1946-)", "official",
        "bulk_file", "unstated", "adequate", "semiannual", "philadelphiafed.org",
        "Semiannual forecasts (June, December) from 1946, stored as (target, release date, value) vintages. Release "
        "dates are exact or an upper bound; December 1951 has none and is dated survey month + 45 days."),
    "nyfed": _s(
        "New York Fed reference rates (SOFR, EFFR, OBFR, TGCR, BGCR)", "official", "api_clean", "open",
        "strong", "daily", "markets.newyorkfed.org",
        "Terms allow automated access, download and storage (verified 2026-11-03)."),
    "treasury_auctions": _s(
        "US Treasury auction results (high yield, bid-to-cover, offering size per security and term)", "official",
        "api_clean", "open", "strong", "irregular", "fiscaldata.treasury.gov",
        "Keyless. 'The data is offered free, without restriction' (verified 2026-11-04). Reopenings are filed "
        "under the original term; announced auctions with no result yet are skipped. Batch us-text.")
    ,
    "sec_13f": _s(
        "SEC Form 13F data sets, market-level filing flow (filings, positions, reported value per filing day; from 2013 Q2)",
        "official", "bulk_file", "open", "strong", "irregular", "sec.gov/data-research/sec-markets-data",
        "Public information, may be copied without permission (sec.gov/about/privacy-information). Only original "
        "13F-HR filings, aggregated by FILING date from SUBMISSION.tsv + SUMMARYPAGE.tsv; the 50-100 MB holdings "
        "table and every per-filer row are not stored. Values before 2023-01-03 are filed in thousands and are "
        "multiplied by 1,000. 54 files, ~3 GB for a full backfill; nightly runs use a conditional GET on the two "
        "newest. The data sets are posted a few weeks after each period, so a nightly check will be quiet for months. "
        "Batch us-events."),
    "sec_ftd": _s(
        "SEC fails-to-deliver, market-level (shares, USD value, securities, unpriced rows per settlement day; from 2004-03)",
        "official", "bulk_file", "open", "adequate", "irregular", "sec.gov/data/foiadocsfailsdatahtm",
        "Public information (sec.gov/about/privacy-information); the page adds 'We cannot guarantee the accuracy of "
        "the data'. 435 zip files: 22 quarterly (2004q1-2009q2) then two a month. A level (cumulative net fails as of "
        "each settlement date), never a flow. Each day is a VINTAGE dated by file availability: end of month for the "
        "first half, the 15th of the next month for the second half (the SEC's stated schedule); quarterly files are "
        "assumed public 60 days after quarter end, from ONE observed member timestamp, so the 2004-2009 history is "
        "only as good as that assumption. Trailer counts are checked. Batch us-events."),
    "firms": _s(
        "NASA FIRMS MODIS active-fire detections, world totals per day (needs a free MAP_KEY; from 2000-11-01)",
        "official", "api_keyed", "open", "adequate", "daily", "firms.modaps.eosdis.nasa.gov",
        "KEY-GATED and built without a live response: skips with MissingKey until keys.firms is set. NASA open data. "
        "NRT days are replaced by the standard product months later, so revising. Backfill is bounded to the five "
        "episode windows because a world day is megabytes. Batch us-events."),
    "boe_rates": _s(
        "Bank of England: SONIA, Bank Rate and the gilt nominal spot curve (5, 10 and 20 years)", "official",
        "api_clean", "internal_only", "strong", "daily", "bankofengland.co.uk",
        "Tier B: non-commercial use per the Bank's legal page. IADB CSV by series code, keyless. SONIA from 1997, "
        "Bank Rate from 1975, spot curve from 1982 (20y from 1992). The three curve series are stored as revising "
        "(the Bank updates archive curves monthly). Batch world-rest."),
    "jgb": _s(
        "Japan Ministry of Finance JGB benchmark yields, 15 tenors, daily from 1974", "official", "bulk_file",
        "unstated", "strong", "daily", "mof.go.jp",
        "Two small CSVs: the 1.2 MB history (with ETag), read on backfill and in the first week of a month, and the "
        "447-byte current-month file nightly. No terms text found, stated not assumed. Batch world-rest."),
    "ers_fpo": _s(
        "USDA ERS Food Price Outlook: forecasts of food CPI inflation by item, every month since 2002", "official",
        "bulk_file", "unstated", "strong", "monthly", "ers.usda.gov",
        "132 series: 22 CPI food items x lower/mid/upper x current/next year. The outcome (BLS CPI) is already in "
        "Kaiju; the forecast path is what is new. File link read from the product page each run. Batch world-rest."),
    "mempool_space": _s(
        "mempool.space bitcoin network: hash rate, difficulty, fees, mempool snapshot", "independent", "api_clean",
        "unstated", "adequate", "daily", "mempool.space",
        "Keyless public API. Hash rate daily from 2009-01-03; block fees 1 year; mempool figures are snapshots at the "
        "nightly run. Terms: no clause on automation, no data licence stated. Batch world-rest."),
    "blockchain_com": _s(
        "Blockchain.com bitcoin charts: hash rate, difficulty, transactions, fees, block size, miner revenue",
        "independent", "api_clean", "tos_violation", "adequate", "daily", "api.blockchain.info",
        "TIER C, the FRED route: off by default. Keyless today; the Terms of Use bar automated means 'not provided by us' "
        "and the docs now advertise API keys and pay-per-request. Nothing here pays. The newest point lagged a week on "
        "2026-11-05. Batch world-rest."),
    "yahoo": _s(
        "Yahoo Finance via yfinance (indices, futures, ETFs, FX, crypto)", "vendor", "api_clean", "tos_violation",
        "adequate", "daily", "finance.yahoo.com",
        "TIER C, the FRED route: off for a new install, terms quoted, on in the owner's build. Close stored "
        "with auto_adjust=False as revising, so split rewrites become vintages."),
    "finviz": _s(
        "Finviz via finvizfinance (144 industries, 11 sectors, 60 futures)", "vendor", "api_clean", "tos_violation",
        "adequate", "daily", "finviz.com",
        "TIER C: off for a new install, terms quoted, on in the owner's build (2026-12-04). Seven requests a night after "
        "the US close, robots-allowed paths only (/groups, /futures), HTML pages read by finvizfinance with plain requests. Groups keep no history: Kaiju's snapshots are it."),
    "ofr": _s(
        "OFR Financial Stress Index", "official", "api_clean", "open",
        "consume_only", "daily", "financialresearch.gov",
        "CONSUME ONLY. OFR's own page states all series are pulled from "
        "Datastream by Refinitiv, so Kaiju must never plan to recompute, "
        "decompose or rebase it. The most official-looking of the four stress "
        "indices is the least reproducible."),
    "noaa_enso": _s(
        "NOAA CPC ENSO (ONI)", "official", "api_clean", "open", "strong",
        "monthly", "cpc.ncep.noaa.gov",
        "One plain-text file back to 1950. Channel to global yields is cited, "
        "not asserted: Iizumi et al. 2014, Nat. Commun. 5:3712."),
    "usdm": _s(
        "US Drought Monitor", "official", "api_clean", "open", "strong",
        "weekly", "usdmdataservices.unl.edu",
        "Weekly state and county drought panel, which joins straight into the "
        "meso layer. Europe has no equivalent - EDO is raster-only. Query "
        "parameters are case-sensitive: StartDate, not startdate, and the "
        "lowercase form is silently ignored with a 200 and an empty array."),
    "ice_cds": _s(
        "ICE Clear Credit CDS settlement", "reputable_nonofficial", "api_clean",
        "internal_only", "strong", "daily", "www.ice.com",
        "Daily end-of-day settlement prices, 189 index and ~1,128 single-name "
        "instruments. Closes the 'no free single-name credit spreads' gap the "
        "market-data research recorded as absent. The endpoint is real but "
        "undocumented - it was found by watching what ICE's own page requests, "
        "not by guessing. Only the latest clearing date is served, so history "
        "accumulates forward only. Free to view; the redistributable feed is "
        "the paid Markit product, hence internal_only."),
    "oecd_eo": _s(
        "OECD Economic Outlook", "official", "api_clean", "attribution",
        "strong", "semiannual", "sdmx.oecd.org",
        "The only free forecast VINTAGES that exist: each past edition is its "
        "own live dataflow, which is what makes surprise measurable against "
        "what was expected at the time rather than against a forecast revised "
        "in afterwards. Semi-annual, so a monthly scan has no free consensus "
        "between releases - the tile must say whose expectation it is."),
    "fred": _s(
        "FRED / ALFRED", "official", "api_keyed", "open", "strong",
        "daily", "api.stlouisfed.org",
        "ALFRED's vintage mechanism is universal across all ~845k series, but "
        "vintage depth runs out exactly at the meso layer. Rule: FRED for "
        "headline vintages, direct-to-source for sub-national detail. Needs a "
        "free key in kaiju.local.json. Spine includes the freight set (Cass shipments and "
        "expenditures, BTS freight TSI, ATA truck tonnage, rail carloads and intermodal), "
        "8 series, ids checked live 2026-11-05. Batch rates-gaps."),
    "bis_cbpol": _s(
        "BIS central bank policy rates (WS_CBPOL), 49 economies, daily", "official", "api_clean",
        "attribution", "strong", "daily", "stats.bis.org",
        "One request per economy: the whole-flow download is silently cut off mid-Japan at 203 MB with "
        "HTTP 200. Daily history back to 1945 for some, euro-area members end 1998-12-31 (euro area is XM). "
        "OBS_VALUE can be NaN. Break notes (e.g. US: Fed Funds effective before 1985-12-19, target "
        "mid-point after) are in the BIS COMPILATION column. Batch rates-gaps."),
    "ecb_rates": _s(
        "ECB euro short-term rate and euro area government spot yield curve (AAA and all issuers)",
        "official", "api_clean", "attribution", "strong", "daily", "data-api.ecb.europa.eu",
        "14 series that the `ecb` source does not hold: EUR STR from 2019-10-01, AAA spot 1Y 5Y 7Y 20Y 30Y, "
        "all-issuers spot 3M to 30Y. AAA minus all-issuers at one maturity is the sovereign-risk premium. "
        "The portal returns HTTP 504 HTML pages intermittently. Batch rates-gaps."),
    "coinmetrics": _s(
        "Coin Metrics community network data: 20 assets x 14 metrics, daily (from 2009)", "independent",
        "api_clean", "internal_only", "adequate", "daily", "community-api.coinmetrics.io",
        "Tier B, CC BY-NC 4.0 (the open-data README). Keyless community API; BTC from 2009-01, addresses, "
        "transactions, fees, issuance, exchange flows, MVRV. Stored as revising (14 days): Coin Metrics restates "
        "recent days. Batch tier-b."),
    "manifold": _s(
        "Manifold Markets: implied probabilities of 19 pinned macro and finance markets (play money, from 2022)",
        "independent", "api_clean", "internal_only", "unvalidated", "daily", "api.manifold.markets",
        "Tier B: the API docs permit academic research, personal projects and non-commercial use. Last trade of "
        "each UTC day, only days with a trade. The oldest market is 2022-04, so only the 2022-06 episode is "
        "covered. Traders' probabilities with play money, not forecasts with a track record. Batch tier-b."),
    "drewry_wci": _s(
        "Drewry World Container Index: headline and the lanes named in the weekly commentary (US$ per 40ft)",
        "vendor", "bulk_file", "internal_only", "adequate", "weekly", "www.drewry.co.uk",
        "Tier B: 'personal, internal use' per the site terms. Read from the free article's commentary; the full "
        "table is behind a login. NO HISTORY: the page shows the current Thursday only, so the series accumulates "
        "from the first run. Batch tier-b."),
    "fbx": _s(
        "Freightos Baltic Index: global composite and 12 lane indices (US$ per 40ft, weekly)", "vendor",
        "bulk_file", "unstated", "adequate", "weekly", "fbx.freightos.com",
        "The free metrics on Freightos' own pages: 13 weeks of chart data embedded in each page. No data licence "
        "stated; the longer history is by request or paid. Forward accumulator; nothing for the acceptance "
        "episodes. Batch tier-b."),
    "eex": _s(
        "EEX primary auctions of EU emission allowances: price, volume, cover ratio, bidders (EU, DE, PL zones, from 2017)",
        "vendor", "bulk_file", "internal_only", "strong", "daily", "public.eex-group.com",
        "Tier B: the disclaimer permits a single copy for exclusive personal, non-commercial use. Yearly xls/xlsx "
        "workbooks from 2017; the auctions began earlier but the folder does not. Batch tier-b."),
    "shfe": _s(
        "Shanghai Futures Exchange: settlement of the dominant contract, volume and open interest per product (from 2002)",
        "vendor", "api_clean", "internal_only", "strong", "daily", "www.shfe.cn",
        "Tier B: the copyright statement allows non-commercial download and bars use for resale. One JSON file per "
        "trading day (404 on a holiday); the dominant-contract settlement ROLLS, it is not a continuous price. "
        "Backfill is about 6,900 requests. Batch tier-b."),
    "gfw": _s(
        "Global Fishing Watch: worldwide monthly counts of fishing, encounter, loitering, AIS-gap and port-visit events",
        "reputable_nonofficial", "api_keyed", "internal_only", "adequate", "monthly",
        "gateway.api.globalfishingwatch.org",
        "Tier B, CC BY-NC 4.0, free token (keys.gfw). KEY-GATED and BUILT WITHOUT A LIVE RESPONSE: skips with the "
        "instruction until the key is set; the fixture is the documentation's own example. Datasets are ':latest' "
        "so history is restated (revising). Batch tier-b."),
}


# Sources the local machine cannot reach, fetched on a Colab VM by `python -m kaiju.remote run`
# (docs/agents/colab-remote.md). Adding a source to the route is one line here: its id, whether
# the run asks for deep history, and the settings key (keys.<name>) the VM needs, if any.
# The local machine's snapshot never calls these adapters itself; it reports the last remote success.
# The route is a property of one machine's network, not of the source: it is on only where the settings say so
# (`colab_route: true`, which the owner's house defaults set). Everywhere else every source is fetched directly.
COLAB_ROUTABLE = {
    "gfw": {"backfill": True, "key": "gfw"},
    "polymarket": {"backfill": True},
    "kalshi": {"backfill": True},
    "usda_mpr": {"backfill": True},     # mpr.datamart.ams.usda.gov does not resolve from the local machine
}


def set_colab_route(on):
    """Route the routable sources through Colab (on) or fetch them directly (off). Settled once at import from the
    settings; tests of the remote machinery turn it on for themselves."""
    global COLAB_ROUTE
    COLAB_ROUTE = dict(COLAB_ROUTABLE) if on else {}
    for sid in COLAB_ROUTABLE:
        if on:
            SOURCES[sid]["route"] = "colab"
        else:
            SOURCES[sid].pop("route", None)


from . import settings as _settings  # noqa: E402
set_colab_route(_settings.flag("colab_route"))


# Sources whose data must never enter anything Kaiju trains or fine-tunes
# (labelling sets, gold sets, student models;/#58). Owner, 2026-11-06:
# "No coinbase": Coinbase's Market Data Terms bar using the data to train or
# improve any AI/ML model. The source stays ingested for research and explain.
TRAINING_EXCLUDED = {
    "coinbase": "owner 2026-11-06; Coinbase Market Data Terms bar AI/ML training",
}


def training_allowed(source_id):
    """False for a source whose data must not be used to train a model."""
    return source_id not in TRAINING_EXCLUDED


def colab_routed():
    """Source ids fetched on Colab, in a stable order."""
    return sorted(COLAB_ROUTE)


def summary_rows():
    rows = []
    for sid, s in sorted(SOURCES.items()):
        rows.append({"source": sid, "name": s["name"], "tier": s["tier"],
                     "provenance": s["provenance"], "access": s["access"],
                     "licence": s["licence"], "epistemic": s["epistemic"],
                     "cadence": s["cadence"], "home": s["home"],
                     "note": s["note"]})
    return rows
