"""What each source's terms allow, and what setup shows for it. The verified inventory (docs/research/event-sources/) sorts
sources into four tiers; this registry is the machine-readable copy that the
snapshot, the daily capture and (later) the setup screen read.

- **Tier A**: open, free, storable. On by default.
- **Tier B**: personal, research or non-commercial licences. On by default,
  and setup names each licence and says it may not allow commercial use.
  (Until 2026-12-10 Kaiju itself was non-commercial; its licence now allows
  selling analysis made with it, which some of these terms do not.)
- **Tier C**: the terms ban automated access or keeping a copy. The owner's
  decision is "the FRED route": OFF by default for a new install, the terms
  quoted, ON in the owner's build, and marked **Recommended for full use**
  with one line on what Kaiju loses without it. The mark says the source is
  useful; it never says the terms allow automation, and `recommended_note`
  is worded so it cannot be read that way.
- **Tier D**: paid or blocked. Not in this registry; listed in the inventory
  so nobody re-researches them.

`terms_quote` is copied from the publisher's page as verified on the stated
date. Where verification found no licence text, the entry says so instead of
guessing one.

Pure ASCII by project convention.
"""

RECOMMENDED_LABEL = "Recommended for full use"

REGISTRY = {
    # ---- tier C: off by default (the FRED route) ------------------------------
    "fred": {
        "tier": "C", "kind": "series", "name": "FRED (St. Louis Fed)",
        "terms_url": "https://fred.stlouisfed.org/legal/",
        "terms_quote": "nor may the FRED(R) Content be incorporated in any other database or compilation "
                       "... without the Bank's prior written permission",
        "verified": "2026-11-03", "recommended": True,
        "recommended_note": "Without it Kaiju loses about 6,000 US series (6,056 on 2026-11-03), among them many US rates, "
                            "freight indices and the ALFRED vintages the paper's real-time tier uses.",
    },
    "wui": {
        "tier": "C", "kind": "series", "name": "World Uncertainty Index",
        "terms_url": "https://worlduncertaintyindex.com/",
        "terms_quote": "All rights reserved.",
        "verified": "2026-10-31", "recommended": True,
        "recommended_note": "Without it Kaiju loses 795 uncertainty series (the World Uncertainty Index by country).",
    },
    "yahoo": {
        "tier": "C", "kind": "prices", "name": "Yahoo Finance (through yfinance / v8 chart)",
        "terms_url": "https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html",
        "terms_quote": "access or collect data ... from our Services using any automated means ... including "
                       "but not limited to robots, spiders, scrapers ... for any purpose without our express, "
                       "prior permission (s.2(d), re-verified 2026-11-24). query1.finance.yahoo.com/robots.txt "
                       "and query2.finance.yahoo.com/robots.txt (read 2026-11-24): 'User-agent: * / Disallow: /'. "
                       "yfinance's README: the Yahoo! finance API is intended for personal use only.",
        "verified": "2026-11-24", "recommended": True,
        "recommended_note": "Without it Kaiju has no equity, ETF, futures or freight-fund prices.",
    },
    "finviz": {
        "tier": "C", "kind": "prices", "name": "Finviz (through finvizfinance): industries, sectors, futures",
        "terms_url": "https://finviz.com/api-documentation",
        "terms_quote": "Finviz's API FAQ (read 2026-12-04): the data is 'licensed for personal use' and historical "
                       "data 'cannot be exported as raw datasets'; the API itself is sold only with Finviz Elite. "
                       "finviz.com/robots.txt (read 2026-12-04) disallows /export and /screener with parameters and "
                       "leaves /groups and /futures open; this source reads only those. finvizfinance is MIT.",
        "verified": "2026-12-04", "recommended": True,
        "recommended_note": "Without it Kaiju has no daily snapshot of the 144 Finviz industries (valuation, short "
                            "interest, analyst view) or of uranium, coal, iron ore, steel, SOFR and Fed Funds futures.",
    },
    "cboe": {
        "tier": "C", "kind": "prices", "name": "Cboe volatility indices (VIX and others)",
        "terms_url": "https://www.cboe.com/terms/",
        "terms_quote": "You may not otherwise copy, reproduce, alter, store either in hard copy or in an "
                       "electronic retrieval system ... without Cboe's prior written consent",
        "verified": "2026-11-03", "recommended": True,
        "recommended_note": "Without it Kaiju has no VIX history.",
    },
    "finra": {
        "tier": "C", "kind": "prices", "name": "FINRA daily short-sale volume",
        "terms_url": "https://www.finra.org/terms-of-use",
        "terms_quote": "the content and material provided through the FINRA Website shall be used ONLY for your own "
                       "non-commercial personal or professional use ... [you may not] use any process to monitor or "
                       "copy the FINRA Website in bulk, or use any data mining, scraping or harvesting tools "
                       "(including robots), or any similar data-gathering or extraction tools",
        "verified": "2026-11-04", "recommended": True,
        "recommended_note": "Without it Kaiju has no market-wide short-selling series (daily, from August 2018).",
    },
    "imf_reports": {
        "tier": "C", "kind": "text", "name": "IMF reports (Article IV, WEO, GFSR text)",
        "terms_url": "https://www.imf.org/en/about/copyright-and-terms",
        "terms_quote": "written permission must be obtained for other uses, including: ... Copying or "
                       "downloading IMF Content in any systematic way",
        "verified": "2026-11-03", "recommended": True,
        "recommended_note": "Without it Kaiju reads no IMF country assessments (IMF statistics are unaffected).",
    },
    "iea_omr": {
        "tier": "C", "kind": "text", "name": "IEA Oil Market Report",
        "terms_url": "https://www.iea.org/terms/terms-of-use-for-non-cc-material",
        "terms_quote": "produce and make available ... databases that are substantially derived from the "
                       "Non-CC Material",
        "verified": "2026-11-03", "recommended": False, "recommended_note": None,
    },
    "polymarket": {
        "tier": "C", "kind": "events", "name": "Polymarket",
        "terms_url": "https://polymarket.com/tos",
        "terms_quote": "the Company hereby grants you a personal, limited, revocable, non-exclusive, "
                       "non-sublicensable, non-transferable license to use, copy, and distribute in connection with such "
                       "use the Site, any other Interface, and Features (Terms of Use, read through a Colab job on "
                       "2026-11-04; use of the API counts as use of the Site). Documented limits: Gamma /markets 300 "
                       "requests per 10 s, CLOB /prices-history 1,000 per 10 s",
        "verified": "2026-11-04", "recommended": True,
        "recommended_note": "Without it Kaiju has fewer market-implied event probabilities. "
                            "The site is unreachable from the local machine in Turkey; the data is fetched "
                            "through Colab.",
    },
    "kalshi": {
        "tier": "C", "kind": "events", "name": "Kalshi",
        "terms_url": "https://docs.kalshi.com/welcome",
        "terms_quote": "By continuing to use or access Kalshi's API, you are agreeing to be bound to our Developer "
                       "Agreement (Kalshi API documentation, read through a Colab job on 2026-11-04 and again 2026-11-05). "
                       "The Developer Agreement itself (kalshi.com/developer-agreement) is behind a \"Vercel Security "
                       "Checkpoint - We're verifying your browser\" and answers HTTP 429 from Colab on two runs 2026-11-05 "
                       "and a reset connection from the local machine, so it was NOT read; Kaiju does not defeat bot checks",
        "verified": "2026-11-05", "recommended": True,
        "recommended_note": "Without it Kaiju has fewer market-implied event probabilities. "
                            "The API is unreachable from the local machine in Turkey; the data is fetched "
                            "through Colab.",
    },
    # ---- tier B: non-commercial or personal licences (on) ------------------------
    "bis_speeches": {"tier": "B", "kind": "text", "name": "BIS central bankers' speeches",
                     "licence": "non-commercial use", "terms_url": "https://www.bis.org/terms_conditions.htm",
                     "terms_quote": "Users may download, display, print out, photocopy or redistribute any BIS Material "
                                    "for non-commercial purposes. (bis.org/terms_conditions.htm) And on "
                                    "bis.org/speeches/central-bank/download: Use of the content is allowed for "
                                    "noncommercial purposes, and in line with the BIS terms and conditions.",
                     "verified": "2026-11-04"},
    # ---- tier A: rates (batch rates-gaps) -----------------------------------------
    "bis_cbpol": {"tier": "A", "kind": "series", "name": "BIS central bank policy rates (WS_CBPOL)",
                  "licence": "BIS statistics: unrestricted use provided the BIS is cited as the source",
                  "terms_url": "https://data.bis.org/help/legal",
                  "terms_quote": "The use of the statistics is unrestricted, provided that: if the statistics are "
                                 "reproduced, the BIS must be cited in your publication or product as the source of "
                                 "the statistics",
                  "verified": "2026-11-05"},
    "ecb_rates": {"tier": "A", "kind": "series", "name": "ECB euro short-term rate and euro area yield curve",
                  "licence": "free use with the ECB cited as source",
                  "terms_url": "https://www.ecb.europa.eu/services/disclaimer/html/index.en.html",
                  "terms_quote": "users of this website may make free use of the information obtained directly "
                                 "from it subject to the following conditions: When such information is "
                                 "distributed or reproduced, it must appear accurately and the ECB must be "
                                 "cited as the source.",
                  "verified": "2026-11-05"},
    "boe_text": {"tier": "B", "kind": "text", "name": "Bank of England speeches and MPC releases",
                 "licence": "personal or internal non-commercial use; the Bank typically grants non-commercial re-use",
                 "terms_url": "https://www.bankofengland.co.uk/legal",
                 "terms_quote": "You may ... download, display or print the Resources for personal use or internal use "
                                "within an individual organisation for non-commercial purposes. ... The Bank typically "
                                "grants permission for non-commercial re-use of the Resources, particularly in an "
                                "academic or education context.",
                 "verified": "2026-11-04"},
    "coinmetrics": {"tier": "B", "kind": "prices", "name": "Coin Metrics community data",
                    "licence": "CC BY-NC 4.0. The open-data README (read 2026-11-05): 'Data is made available under the "
                               "CC BY-NC 4.0 license.' and 'This data is published in the hope it will be useful, but "
                               "without any warranty.' The community API is keyless; 10 requests per 6 seconds",
                    "terms_url": "https://github.com/coinmetrics/data", "verified": "2026-11-05"},
    "gfw": {"tier": "B", "kind": "series", "name": "Global Fishing Watch API (monthly worldwide event counts)",
            "licence": "CC BY-NC 4.0, non-commercial. The licence page (read 2026-11-05): 'Terms of use, the CC BY-NC 4.0 "
                       "noncommercial license, attribution requirements, and daily and monthly API request limits' and "
                       "'Our APIs are intended for non-commercial use.' A free personal token is required (keys.gfw); "
                       "50,000 requests a day, 1,500,000 a month. Built key-gated, without a live response",
            "terms_url": "https://globalfishingwatch.org/our-apis/documentation/docs/license-rate-limits",
            "verified": "2026-11-05"},
    "global_trade_alert": {
        "tier": "C", "kind": "events", "name": "Global Trade Alert",
        "terms_url": "https://globaltradealert.org/terms",
        "terms_quote": "GTA Licensed Data - General Terms (PDF, version 28 July 2026), s.4.6 prohibited uses: 'scrape, "
                       "harvest, or extract the Licensed Data by automated means outside the authorised access method, or "
                       "circumvent any access control, usage limit, or security measure'. The API answers HTTP 403 "
                       "'Authentication credentials were not provided' without a key, and the API terms 'apply only where an "
                       "Order grants direct API access'. The site says 'All content is available under the Creative Commons "
                       "Attribution-NonCommercial 4.0 International licence, except where otherwise stated' but sells the "
                       "database as licensed data by subscription",
        "verified": "2026-11-05", "recommended": False,
        "recommended_note": "NOT BUILT: no key and no response shape to build against. The free route is the website's "
                            "manual export from the Data Center."},
    "drewry_wci": {"tier": "B", "kind": "prices", "name": "Drewry World Container Index (weekly commentary page)",
                   "licence": "personal, internal use. drewry.co.uk/terms (read 2026-11-05): 'User may use downloaded "
                              "material only for User's personal, internal use.' and 'User must not use any part of the "
                              "Content for commercial purposes without obtaining a licence'. No ban on automated access; "
                              "robots.txt asks for Crawl-delay: 10 and does not disallow the page",
                   "terms_url": "https://www.drewry.co.uk/terms", "verified": "2026-11-05"},
    "fbx": {"tier": "B", "kind": "prices", "name": "Freightos Baltic Index (free weekly metrics on Freightos pages)",
            "licence": "no data licence stated: the terms-and-conditions page (read 2026-11-05) is an index of product terms "
                       "with no clause on reading the public FBX pages; robots.txt does not disallow them; the "
                       "historical-chart page says 'results here may vary slightly from the actual data points' and offers "
                       "a CSV only by request (stated, not assumed)",
            "terms_url": "https://www.freightos.com/terms-and-conditions/", "verified": "2026-11-05"},
    "manifold": {"tier": "B", "kind": "events", "name": "Manifold Markets (implied probabilities)",
                 "licence": "docs.manifold.markets/api (read 2026-11-05), Licensing: 'Permitted uses: Building bots, "
                            "automated trading systems, algorithmic tools, and integrations that interact with Manifold. "
                            "Prohibited uses: Scraping the site through means other than the API; circumventing rate "
                            "limits or security measures. ... Academic research, personal projects, and non-commercial "
                            "use are permitted.' Rate limit: 500 requests per minute per IP",
                 "terms_url": "https://docs.manifold.markets/api", "verified": "2026-11-05"},
    "eex": {"tier": "B", "kind": "prices", "name": "EEX EU emission allowance primary auctions",
            "licence": "eex.com/en/disclaimer (read 2026-11-05): 'the preparation of a single copy for exclusive personal, "
                       "non-commercial use by downloading onto an individual personal computer (including permanent or "
                       "temporary saving ...) are expressly permitted ... Any commercial use shall only be permitted with "
                       "the express written approval of EEX AG.'",
            "terms_url": "https://www.eex.com/en/disclaimer", "verified": "2026-11-05"},
    "shfe": {"tier": "B", "kind": "prices", "name": "Shanghai Futures Exchange daily data",
             "licence": "www.shfe.com.cn/disclaimer/ (copyright statement of 2013-12-10, read 2026-11-05, clause 3, "
                        "translated from the Chinese): any organisation or person may 'browse and download the content of "
                        "this website for non-commercial purposes'; without written permission nobody may 'for the purpose "
                        "of selling to others for profit' use any content, 'including copying, downloading, storing, ... "
                        "by hard copy or electronic scraping systems'. The ban is on use for resale",
             "terms_url": "https://www.shfe.com.cn/disclaimer/", "verified": "2026-11-05"},
    "cbs_speeches": {"tier": "B", "kind": "text", "name": "CBS Dataset of central bankers' speeches (Campiglio, Deyris, Romelli, Scalisi)",
                     "licence": "cbspeeches.com (read 2026-11-05): 'The dataset is available free of charge for academic "
                                "research and personal non-commercial use.' The repository README: 'freely available for "
                                "academic research and personal non-commercial use ... For other uses, please contact the "
                                "authors.' No licence file. Cite Campiglio et al. (2025), European Economic Review 178, 105101",
                     "terms_url": "https://cbspeeches.com", "verified": "2026-11-05"},
    "coingecko": {
        "tier": "C", "kind": "prices", "name": "CoinGecko API (public tier)",
        "terms_url": "https://www.coingecko.com/en/api_terms",
        "terms_quote": "Data Caching and Storage: 'We do not encourage caching or storage of Data. However, if you must cache or "
                       "store Data:- You should refresh the cache at least every 24 hours; Strong encryption and other "
                       "security measures should be applied to stored Data; ...' and 'Except as expressly permitted hereunder "
                       "this API Terms, you are not allowed to duplicate, reproduce, copy, store, derive from or translate any "
                       "Data'. The public API also answers 'Public API users are limited to querying historical data within "
                       "the past 365 days' (HTTP 401, error 10012) and the global market-cap chart is 'limited to PRO API "
                       "subscribers' (error 10005), both measured 2026-11-05",
        "verified": "2026-11-05", "recommended": False,
        "recommended_note": "NOT BUILT: duplicates Coin Metrics, Binance, Coinbase and Kraken for prices and market caps, "
                            "its free history is 365 days, and Kaiju's store cannot meet the encryption and refresh conditions."},
    "defillama": {"tier": "B", "kind": "prices", "name": "DefiLlama",
                  "licence": "personal, non-commercial use", "terms_url": "https://defillama.com/terms"},
    "opensky": {"tier": "B", "kind": "events", "name": "OpenSky Network",
                "licence": "non-profit research and education; the inventory records that a live API in an automated system "
                           "needs a written licence. NOT BUILT. The terms page answered HTTP 403 to Kaiju's declared "
                           "User-Agent on 2026-11-05, so that sentence could not be re-quoted. The REST API (docs read the "
                           "same day) gives anonymous users only the most recent state vectors, authenticated users up to 1 "
                           "hour back, flights in windows of at most 2 hours and tracks up to 30 days; real history needs "
                           "the Trino interface",
                "terms_url": "https://opensky-network.org/about/terms-of-use"},
    # ---- tier A: open (on) --------------------------------------------------------
    "sec_edgar": {"tier": "A", "kind": "text", "name": "SEC EDGAR",
                  "licence": "public information; may be copied without permission",
                  "terms_url": "https://www.sec.gov/privacy.htm#dissemination"},
    "sec_periodic": {"tier": "A", "kind": "text", "name": "SEC EDGAR 10-K and 10-Q sections (risk factors, MD&A)",
                     "licence": "public information; may be copied without permission. Verified 2026-11-04 at "
                                "sec.gov/about/privacy-information: \"Information presented on sec.gov is considered "
                                "public information and may be copied or further distributed by users of the web "
                                "site without the SEC's permission.\" Fair access: max 10 requests/second "
                                "(sec.gov/os/accessing-edgar-data); Kaiju stays at 8.",
                     "terms_url": "https://www.sec.gov/about/privacy-information"},
    "doj_press": {"tier": "A", "kind": "text", "name": "US Department of Justice press releases",
                  "licence": "public domain. Verified 2026-11-04 at justice.gov/legalpolicies: \"Unless otherwise "
                             "indicated, information on Department of Justice websites is in the public domain and "
                             "may be copied and distributed without permission.\" API limit "
                             "(justice.gov/developer/api-documentation/api_v1): \"Individual users issuing more than "
                             "4 requests per second will experience degraded performance and may be blocked "
                             "entirely.\" Kaiju stays under 1.4 per second.",
                  "terms_url": "https://www.justice.gov/legalpolicies"},
    "govinfo": {"tier": "A", "kind": "text", "name": "GovInfo (GPO) packages: bills, laws, hearings, reports, Congressional Record",
                "licence": "US government work, public domain. Verified 2026-11-04 at govinfo.gov/about/policies: "
                           "\"The intent of the section is to place in the public domain all work of the United "
                           "States Government\"; the same page notes some images are not. Needs an api.data.gov key "
                           "(free); rate limit 36,000 requests an hour (github.com/usgpo/api README).",
                "terms_url": "https://www.govinfo.gov/about/policies"},
    "congress": {"tier": "A", "kind": "text", "name": "Congress.gov API: bills and latest actions",
                 "licence": "Library of Congress legislative data. The Terms of Service page (congress.gov/help/terms-of-service) "
                            "still answers HTTP 403 to Kaiju from the local machine AND from a Colab CPU session (2026-11-05), so it "
                            "was NOT read. What was read 2026-11-05: the API's own README (api.congress.gov repo): \"provides a "
                            "method for Congress and the public to view, retrieve, and re-use machine-readable data from "
                            "collections available on Congress.gov\" and \"The rate limit is set to 5,000 requests per hour\"; "
                            "and loc.gov/legal: \"We reserve the right to block IP addresses that fail to honor our websites' "
                            "robot.txt files, or submit requests at a rate that negatively impacts service delivery to "
                            "patrons. Current guidelines recommend that software programs submit a total of no more than 10 "
                            "requests per minute to our applications\". Needs an api.data.gov key (free).",
                 "terms_url": "https://github.com/LibraryOfCongress/api.congress.gov"},
    "fed_text": {"tier": "A", "kind": "text", "name": "Federal Reserve statements, minutes, Beige Book, speeches",
                 "licence": "US public domain", "terms_url": "https://www.federalreserve.gov/disclaimer.htm",
                 "terms_quote": "Unless otherwise indicated, information on Board's website is in the public domain "
                                "and may be copied and distributed without permission. Please cite to the Board as "
                                "the source of the information.",
                 "verified": "2026-11-04"},
    "boc_text": {"tier": "A", "kind": "text", "name": "Bank of Canada speeches, rate announcements, reports",
                 "licence": "free use with attribution to the Bank of Canada",
                 "terms_url": "https://www.bankofcanada.ca/terms/",
                 "terms_quote": "the Bank permits you to freely use, copy, distribute and transmit its website content "
                                "under the following terms: 1.1. Attribution You must attribute the Bank of Canada as "
                                "the source of the content, and indicate if changes were made.",
                 "verified": "2026-11-04"},
    "federal_register": {"tier": "A", "kind": "text", "name": "Federal Register", "licence": "US public domain",
                         "terms_url": "https://www.federalregister.gov/reader-aids/developer-resources"},
    "gdelt": {"tier": "A", "kind": "events", "name": "GDELT",
              "licence": "unlimited and unrestricted use, with citation",
              "terms_url": "https://www.gdeltproject.org/about.html"},
    "ecb_speeches": {"tier": "A", "kind": "text", "name": "ECB speeches dataset",
                     "licence": "free use with the ECB cited as source",
                     "terms_url": "https://www.ecb.europa.eu/services/disclaimer/html/index.en.html",
                     "terms_quote": "users of this website may make free use of the information obtained directly "
                                    "from it subject to the following conditions: When such information is "
                                    "distributed or reproduced, it must appear accurately and the ECB must be "
                                    "cited as the source.",
                     "verified": "2026-11-04"},
    "warn": {"tier": "A", "kind": "series", "name": "WARN Act layoff notices (Big Local News)",
             "licence": "state public records, aggregated openly by Big Local News",
             "terms_url": "https://github.com/biglocalnews/warn-github-flow"},
    "agrifood": {"tier": "A", "kind": "prices", "name": "EU Agri-food Data Portal prices",
                 "licence": "reuse under the Commission decision of 12 December 2011 (CC BY 4.0)",
                 "terms_url": "https://commission.europa.eu/legal-notice_en"},
    "xbrl_org": {"tier": "A", "kind": "text", "name": "EU annual reports (ESEF), filings.xbrl.org",
                 "licence": "\"At present, there are no restrictions on the ways that the data can be used.\" (read 2026-11-04)",
                 "terms_url": "https://filings.xbrl.org/docs/about"},
    "infofin": {"tier": "A", "kind": "text", "name": "France regulated information (AMF / DILA info-financiere)",
                "licence": "Licence Ouverte 2.0: \"Sauf mention contraire, tous les contenus de ce site sont sous licence etalab-2.0\" (home page, read 2026-11-04)",
                "terms_url": "https://www.info-financiere.gouv.fr/pages/home/"},
    "edinet": {"tier": "B", "kind": "text", "name": "Japan EDINET (needs a free key)",
               "licence": "free key. EDINET's own pages carry no terms text (the API-documents page, read 2026-11-05, lists "
                          "documents only). Its operator, the Financial Services Agency, publishes Terms of Use for the FSA "
                          "website (fsa.go.jp/en/rules/, updated October 9, 2025): \"the copyright for information posted or "
                          "published on this website ... belongs to the Financial Services Agency unless otherwise provided, "
                          "and Public Data License (Version 1.0; PDL 1.0) ... applies unless any rights are indicated\"; PDL 1.0 "
                          "allows commercial use with a source citation and is compatible with CC BY 4.0 (digital.go.jp). "
                          "Whether that page governs the EDINET API is not stated.",
               "terms_url": "https://www.fsa.go.jp/en/rules/index.html"},
    "dart": {"tier": "B", "kind": "text", "name": "Korea Open DART (needs a free key)",
             "licence": "free key. Terms of Use read 2026-11-05 at opendart.fss.or.kr/intro/terms.do (Korean; English is my "
                        "translation, the Korean text is in docs/research/event-sources/terms-evidence-2026-11-05.md): Art. 11 "
                        "\"the service is free in principle\"; Art. 10(4) the API has an access quota posted on the site; Art. 10(6) "
                        "service may be restricted for \"excessive network access\"; Art. 16 the API and its programs are FSS "
                        "copyright and unspecified copyright matters follow the Copyright Act and the Public Data Act. No clause "
                        "bars automated access or storage. A keyless list of the same filings exists (source dart_snapshot).",
             "terms_url": "https://opendart.fss.or.kr/intro/terms.do"},
    "companies_house": {"tier": "A", "kind": "text", "name": "UK Companies House filing events (needs a free key)",
                        "licence": "free key. Read 2026-11-05: gov.uk page of Companies House, footer: \"All content is available under "
                                   "the Open Government Licence v3.0, except where otherwise stated\"; the API docs (rateLimiting): "
                                   "\"You can make up to 600 requests within a five-minute period ... We reserve the right to ban "
                                   "without notice applications that regularly exceed or attempt to bypass the rate limits.\"; the free "
                                   "bulk products: \"This snapshot is provided free of charge and will not be supported.\" The "
                                   "developer site has no separate terms page that could be found (guessed URLs were 404).",
                        "terms_url": "https://developer-specs.company-information.service.gov.uk/guides/rateLimiting"},
    "bitstamp": {"tier": "B", "kind": "prices", "name": "Bitstamp public market data",
                 "licence": "Read 2026-11-05 on bitstamp.net/api/ (\"Commercial Use of Bitstamp's Exchange Data\"): \"Bitstamp "
                            "allows the incorporation and redistribution of our exchange data for commercial purposes. This "
                            "includes the right to create ratios, calculations, new original works, statistics, and similar, "
                            "based on the exchange data.\" Companies using it commercially are \"directed to contact "
                            "partners@bitstamp.net to receive and sign a commercial use Data License Agreement\". Limit: "
                            "\"400 requests per second ... 10,000 requests per 10 minutes\". The standalone terms-of-use "
                            "page is a JavaScript app (HTTP 200, no text).",
                 "terms_url": "https://www.bitstamp.net/api/"},
    "deribit": {"tier": "B", "kind": "prices", "name": "Deribit DVOL",
                "licence": "no data licence found. The terms-of-service page is a JavaScript app (HTTP 200, 193 characters of "
                           "text, 2026-11-05). The API usage policy (docs.deribit.com/articles/api-usage-policy, read 2026-11-05) "
                           "is a fair-use policy: unauthenticated requests \"are more likely to result in an IP ban\"; nothing on "
                           "storage or reuse.",
                "terms_url": "https://docs.deribit.com/articles/api-usage-policy"},
    "treasury_auctions": {"tier": "A", "kind": "series", "name": "US Treasury auction results (FiscalData)",
                          "licence": "'The data is offered free, without restriction, and available to copy, adapt, "
                                     "redistribute, or otherwise use for non-commercial or commercial purposes.' "
                                     "(verified 2026-11-04)",
                          "terms_url": "https://fiscaldata.treasury.gov/api-documentation/"},
    # ---- batch us-events (2026-11-05) ---------------------------------------------
    "openfda": {"tier": "A", "kind": "text", "name": "openFDA enforcement reports (drug, device, food recalls)",
                "licence": "CC0. Verified 2026-11-05 at open.fda.gov/terms: \"Unless otherwise noted, the content, "
                           "data, documentation, code, and related materials on openFDA is public domain and made "
                           "available with a Creative Commons CC0 1.0 Universal dedication.\" The same page notes some "
                           "data may not be public domain (copyrightable works supplied by private entities). Limits "
                           "(open.fda.gov/apis/authentication): \"With no API key: 240 requests per minute, per IP "
                           "address. 1,000 requests per day, per IP address.\"",
                "terms_url": "https://open.fda.gov/terms/"},
    "clinicaltrials": {"tier": "A", "kind": "text", "name": "ClinicalTrials.gov API v2: industry phase 2/3 registrations and results",
                       "licence": "US government work. Verified 2026-11-05 at nlm.nih.gov/web_policies.html: \"Works "
                                  "produced by the U.S. government are not subject to copyright protection in the "
                                  "United States. Any such works found on National Library of Medicine (NLM) Web sites "
                                  "may be freely used or reproduced without permission in the U.S.\" The page adds that "
                                  "non-government works carry their own copyright; ClinicalTrials.gov's own terms page "
                                  "is a JavaScript app that returned no text to a plain fetch, so it was NOT read. Kaiju "
                                  "keeps the title, sponsor, phase, conditions, a 700-character summary opening and the link.",
                       "terms_url": "https://www.nlm.nih.gov/web_policies.html"},
    "usitc_hts": {"tier": "A", "kind": "text", "name": "USITC Harmonized Tariff Schedule revisions (hts.usitc.gov)",
                  "licence": "US government publication; terms NOT READ: every usitc.gov page (privacy, terms_of_use, policies, home) "
                             "answers HTTP 403 \"Access Denied\" (Akamai) from the local machine AND from a Colab CPU session, 2026-11-05, "
                             "and hts.usitc.gov is a JavaScript app (26 characters). The release list and Change Record PDF load "
                             "from the site's own keyless service. Kaiju keeps the release name, date and a digest of the "
                             "Change Record, with the link.",
                  "terms_url": "https://hts.usitc.gov/"},
    "usgs_quakes": {"tier": "A", "kind": "text", "name": "USGS earthquakes (FDSN event API): M6+ or PAGER alert",
                    "licence": "US public domain. Verified 2026-11-05 at usgs.gov/information-policies-and-instructions/"
                               "copyrights-and-credits: \"USGS-authored or produced data and information are considered "
                               "to be in the U.S. Public Domain.\" The page asks for credit to the USGS.",
                    "terms_url": "https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits"},
    "wikipedia_events": {"tier": "A", "kind": "text", "name": "Wikipedia Portal:Current events (daily pages)",
                         "licence": "CC BY-SA 4.0 (with the GFDL). Verified 2026-11-05 at en.wikipedia.org/wiki/"
                                    "Wikipedia:Copyrights: \"Then review the licenses: the Creative Commons "
                                    "Attribution-ShareAlike 4.0 International License and the GNU Free Documentation "
                                    "License.\" Attribution is carried as a permalink to the exact revision read; "
                                    "ShareAlike would bind anything Kaiju REDISTRIBUTES built from the item text, "
                                    "which is why items are kept to one sentence and linked, not republished.",
                         "terms_url": "https://en.wikipedia.org/wiki/Wikipedia:Copyrights"},
    "regulations": {"tier": "A", "kind": "text", "name": "Regulations.gov documents (needs a free api.data.gov key)",
                    "licence": "US government records; terms NOT READ: regulations.gov/faq, /about and /terms-of-use answer HTTP "
                               "403 from the local machine and, as a CloudFront \"Request blocked\" page, from a Colab CPU session "
                               "(2026-11-05). API retry 2026-11-05 with the owner's keys.api_data_gov (40 characters, never "
                               "printed): documents?filter[postedDate]=2026-11-04, three attempts 20 s apart, all HTTP 503 "
                               "\"upstream connect error or disconnect/reset before headers\" "
                               "Without a key it answered HTTP 403 "
                               "API_KEY_MISSING on the earlier probe. Public comments are NOT taken.",
                    "terms_url": "https://open.gsa.gov/api/regulationsgov/"},
    "uspto": {"tier": "A", "kind": "text", "name": "USPTO granted patents via the Open Data Portal (needs a free key)",
              "licence": "US government records. USPTO site terms read 2026-11-05 through a Colab CPU session "
                         "(uspto.gov/terms-use-uspto-websites): \"most government-produced materials appearing on this website are "
                         "not subject to copyright restrictions within the United States and are therefore in the public domain. "
                         "Public domain information may be freely distributed and copied\" (the USPTO asks for acknowledgement; "
                         "third-party material may be copyrighted). The Open Data Portal's own terms were NOT read: data.uspto.gov "
                         "is a JavaScript app with no text. PatentsView's API host no longer resolves; the ODP API answers HTTP 401 "
                         "without a key. Key-gated, skips cleanly.",
              "terms_url": "https://www.uspto.gov/terms-use-uspto-websites"},
    "courtlistener": {"tier": "A", "kind": "text", "name": "CourtListener published opinions (needs a free token)",
                      "licence": "Free Law Project service; its terms page (courtlistener.com/terms/) answers HTTP 403 from the "
                                 "laptop and from Colab (2026-11-05), so the terms were NOT read. The API page (read 2026-11-05 "
                                 "through Colab): \"By default, authenticated users may make up to 5 requests per minute, 50 "
                                 "requests per hour, and 125 requests per day.\" The API refuses calls without a token (HTTP 401). "
                                 "Key-gated, skips cleanly.",
                      "terms_url": "https://www.courtlistener.com/help/api/rest/"},
    "sec_13f": {"tier": "A", "kind": "series", "name": "SEC Form 13F data sets (market-level filing flow)",
                "licence": "public information. Verified 2026-11-04 at sec.gov/about/privacy-information: \"Information "
                           "presented on sec.gov is considered public information and may be copied or further "
                           "distributed by users of the web site without the SEC's permission.\" Fair access: max 10 "
                           "requests/second (sec.gov/os/accessing-edgar-data); Kaiju stays at 8.",
                "terms_url": "https://www.sec.gov/about/privacy-information"},
    "sec_ftd": {"tier": "A", "kind": "series", "name": "SEC fails-to-deliver data (market-level)",
                "licence": "public information (same SEC statement as sec_13f). The data page adds: \"We cannot guarantee "
                           "the accuracy of the data\" and \"We cannot guarantee that the data will be posted by a "
                           "particular date.\"",
                "terms_url": "https://www.sec.gov/data/foiadocsfailsdatahtm"},
    "firms": {"tier": "A", "kind": "series", "name": "NASA FIRMS active fires (needs a free MAP_KEY)",
              "licence": "NASA open data. Verified 2026-11-05 at earthdata.nasa.gov/data/tools/firms: \"NASA supports "
                         "full and open sharing of data.\" The same page asks that data passed to a third party carry "
                         "the FIRMS acknowledgement. The area API answers HTTP 400 'Invalid MAP_KEY.' without a key. "
                         "Key-gated, skips cleanly.",
              "terms_url": "https://www.earthdata.nasa.gov/data/tools/firms"},
    "pinksheet": {"tier": "A", "kind": "prices", "name": "World Bank commodity prices (Pink Sheet)",
                  "licence": "CC BY 4.0", "terms_url": "https://data.worldbank.org/summary-terms-of-use"},
    "usda_mpr": {"tier": "A", "kind": "prices", "name": "USDA livestock mandatory price reporting (LMR DataMart)",
                 "licence": "US government data. Read 2026-11-05 on mpr.datamart.ams.usda.gov: \"There are no restrictions on "
                            "who may obtain this data or how it may be used. However, if the data is published and "
                            "identified as USDA data, it cannot be altered in any way.\"",
                 "terms_url": "https://mpr.datamart.ams.usda.gov/"},
    "dart_snapshot": {"tier": "A", "kind": "text", "name": "Korea DART filing list, dartlab public snapshot (no key)",
                      "licence": "CC BY 4.0. Read 2026-11-05 on the dataset card (huggingface.co/datasets/eddmpython/dartlab-data): "
                                 "\"CC BY 4.0. Use it freely and redistribute it, only keep the source (dartlab)\" (Korean "
                                 "text, my translation); the card names DART (dart.fss.or.kr) as the origin and says "
                                 "GitHub Actions refreshes it daily. The filing list is public disclosure data. Each "
                                 "document carries the attribution in meta.via.",
                      "terms_url": "https://huggingface.co/datasets/eddmpython/dartlab-data"},
    "unctad": {"tier": "A", "kind": "series", "name": "UNCTADstat maritime data",
               "licence": "CC BY 3.0 IGO: 'All materials provided on this website are copyrighted under the "
                          "Creative Commons Attribution 3.0 IGO license' (UNCTADstat About page, verified 2026-11-04)",
               "terms_url": "https://unctadstat.unctad.org/EN/About.html"},
    # ---- batch world-rest (2026-11-05) ------------------------------------------
    "europarl": {"tier": "A", "kind": "text", "name": "European Parliament adopted texts (Open Data API)",
                 "licence": "CC BY 4.0: the API's OpenAPI description names its licence 'CC BY 4.0 - Attribution 4.0 "
                            "International' and its limit 'Maximum number of requests 500 in 5min' (read 2026-11-05)",
                 "terms_url": "https://data.europarl.europa.eu/api/v2/"},
    "eurlex": {"tier": "A", "kind": "text", "name": "EU Official Journal L-series acts (Publications Office SPARQL)",
               "licence": "EU reuse policy, from the Commission legal notice (read 2026-11-05): 'Unless otherwise indicated "
                          "(e.g. in individual copyright notices), content owned by the EU on this website is licensed under the "
                          "Creative Commons Attribution 4.0 International (CC BY 4.0) licence. This means that reuse is allowed, "
                          "provided appropriate credit is given and changes are indicated.' EUR-Lex's own legal-notice page "
                          "answered HTTP 202 with an empty body, so it was not read",
               "terms_url": "https://commission.europa.eu/legal-notice_en"},
    "ted": {"tier": "A", "kind": "text", "name": "EU public procurement notices (TED, large contracts)",
            "licence": "TED legal notice (read 2026-11-05): 'Unless otherwise noted, the procurement notices published in the "
                       "Supplement to the Official Journal of the European Union can be freely reused, for commercial or "
                       "non-commercial purposes.'",
            "terms_url": "https://ted.europa.eu/en/legal-notice"},
    "legislation_uk": {"tier": "A", "kind": "text", "name": "UK legislation (legislation.gov.uk)",
                       "licence": "Open Government Licence v3.0: 'All content is available under the Open Government Licence "
                                  "v3.0 except where otherwise stated' (site footer) and 'You are free to: copy, publish, "
                                  "distribute and transmit the Information; adapt the Information; exploit the Information "
                                  "commercially and non-commercially' (the licence), both read 2026-11-05",
                       "terms_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"},
    "statcan": {"tier": "A", "kind": "text", "name": "Statistics Canada, The Daily",
                "licence": "Statistics Canada Open Licence (read 2026-11-05): 'Statistics Canada grants you a worldwide, "
                           "royalty-free, non-exclusive licence to: use, reproduce, publish, freely distribute, or sell the "
                           "Information'; the user must reproduce it accurately and not suggest endorsement",
                "terms_url": "https://www.statcan.gc.ca/en/terms-conditions/open-licence"},
    "boe_rates": {"tier": "B", "kind": "series", "name": "Bank of England rates and gilt curve (IADB)",
                  "licence": "Bank of England legal page (read 2026-11-05): 'download, display or print the Resources for "
                             "personal use or internal use within an individual organisation for non-commercial purposes'; the "
                             "yield-curve page: storing the data is fine 'providing that the data were used according to the "
                             "conditions listed on that page'",
                  "terms_url": "https://www.bankofengland.co.uk/legal"},
    "jgb": {"tier": "A", "kind": "series", "name": "Japan Ministry of Finance JGB yields",
            "licence": "Public Data License 1.0 (PDL 1.0). Read 2026-11-05 at mof.go.jp/english/about_mof/notice/: \"the copyright "
                       "for information posted or published on this website ... belongs to the Ministry of Finance unless "
                       "otherwise provided, and Public Data License (Version 1.0; PDL 1.0) [Digital Agency website] applies "
                       "unless any rights are indicated.\" PDL 1.0 (digital.go.jp) permits use incl. commercial with a source "
                       "citation and is compatible with CC BY 4.0.",
            "terms_url": "https://www.mof.go.jp/english/about_mof/notice/index.html"},
    "ers_fpo": {"tier": "B", "kind": "series", "name": "USDA ERS Food Price Outlook forecasts",
                "licence": "no terms text found 2026-11-05. ERS 'Website' policy page: \"ERS follows the website policies of USDA\"; "
                           "the USDA policies page (usda.gov/policies-and-links) answers HTTP 403 from the local machine and from Colab. "
                           "The product page asks for a citation (\"Recommended Citation\") and states no restriction; a US "
                           "government statistical product offered for download.",
                "terms_url": "https://www.ers.usda.gov/about-ers/policies-and-standards/website"},
    "mempool_space": {"tier": "B", "kind": "series", "name": "mempool.space bitcoin network series",
                      "licence": "Terms of Service (raw file in the open-source repo, 'Updated: July 10, 2024', read "
                                 "2026-11-05) contain no clause on automated access or storage; no data licence is stated",
                      "terms_url": "https://mempool.space/terms-of-service"},
    "blockchain_com": {"tier": "C", "kind": "series", "name": "Blockchain.com bitcoin charts",
                       "terms_url": "https://www.blockchain.com/legal/terms",
                       "terms_quote": "you shall not ... use any robot, spider, crawler, scraper or other automated means or "
                                      "interface not provided by us to access our Services or to extract data (Terms of Use; the "
                                      "charts API docs page now advertises 'View API key access' and 'Pay per request (x402)')",
                       "verified": "2026-11-05", "recommended": False},
    "binance": {"tier": "B", "kind": "prices", "name": "Binance Vision public data archive",
                "licence": "CC BY-NC-SA 4.0; permitted uses include academic research and personal historical "
                           "backtesting, and 'commercial licensing is strictly excluded' (Binance Vision Dataset "
                           "Terms, verified 2026-11-04). The live API hosts used for the last two months are public "
                           "market-data endpoints whose terms were not read",
                "terms_url": "https://www.binance.com/en/about-legal/terms"},
    "coinbase": {"tier": "C", "kind": "prices", "name": "Coinbase Exchange public candles",
                 "terms_url": "https://www.coinbase.com/legal/market_data",
                 "terms_quote": "Market Data Terms of Use (last updated August 7, 2026; the Exchange API docs say \"By accessing "
                                "the Exchange Market Data API, you agree to be bound by the Market Data Terms of Use\"): \"Your use "
                                "of Market Data is exclusively for you or your entity's personal or research purposes\"; you may "
                                "not \"Redistribute, display, or disseminate the Market Data ... to any third party outside of "
                                "your organization\" nor \"Use any Market Data to ... develop, train, fine-tune, teach, validate, "
                                "benchmark, or otherwise improve any artificial intelligence or machine learning model\". No "
                                "clause bars automated access or storage, but the bans on redistribution and on model training "
                                "bind Kaiju's learning step and any public release, so tier C.",
                 "verified": "2026-11-05", "recommended": False},
    "kraken": {"tier": "B", "kind": "prices", "name": "Kraken public OHLC",
               "licence": "no data licence found. The Terms of Service (kraken.com/legal/global-terms, last updated October 30, "
                          "2026, read 2026-11-05) is a customer-account contract with no clause on public market data, automated "
                          "access, scraping or storage (searched); the exchange trading rules say only \"API access is subject to "
                          "rate limits\". Public OHLC needs no key per the API guide.",
               "terms_url": "https://www.kraken.com/legal/global-terms"},
    "shiller": {"tier": "B", "kind": "prices", "name": "Shiller U.S. stock market data 1871-",
                "licence": "no licence stated on the page; posted by the author for download (Irrational Exuberance "
                           "data); the data stops at 2023-09 (checked 2026-11-04)",
                "terms_url": "http://www.econ.yale.edu/~shiller/data.htm"},
    "french": {"tier": "B", "kind": "prices", "name": "Fama-French data library",
               "licence": "no licence stated; the files carry 'Copyright 2026 Eugene F. Fama and Kenneth R. French'; "
                          "posted for download by the authors (checked 2026-11-04)",
               "terms_url": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html"},
    "fao": {"tier": "A", "kind": "prices", "name": "FAO Food Price Index",
            "licence": "CC BY 4.0: all datasets disseminated through FAO corporate statistical databases are "
                       "licensed under the Creative Commons Attribution 4.0 International licence "
                       "(FAO database terms of use, verified 2026-11-04)",
            "terms_url": "https://www.fao.org/contact-us/terms/db-terms-of-use/en/"},
    "spf": {"tier": "B", "kind": "forecasts", "name": "Philadelphia Fed Survey of Professional Forecasters",
            "licence": "no licence on the data pages; the site notice says some content may be copyrighted and "
                       "permission is needed for such material; no ban on automated access found (checked 2026-11-04)",
            "terms_url": "https://www.philadelphiafed.org/about-us/privacy-notice"},
    "livingston": {"tier": "B", "kind": "forecasts", "name": "Philadelphia Fed Livingston Survey",
                   "licence": "no licence on the data pages; the site notice says some content may be copyrighted "
                              "and permission is needed for such material; no ban on automated access found "
                              "(checked 2026-11-04)",
                   "terms_url": "https://www.philadelphiafed.org/about-us/privacy-notice"},
    "nyfed": {"tier": "A", "kind": "prices", "name": "New York Fed reference rates",
              "licence": "automated access, download and storage allowed",
              "terms_url": "https://www.newyorkfed.org/privacy/termsofuse"},
    "ny_fed": {"tier": "A", "kind": "prices", "name": "New York Fed reference rates",
               "licence": "automated access, download and storage allowed",
               "terms_url": "https://www.newyorkfed.org/privacy/termsofuse"},
    # ---- batch us-bank-press (2026-11-24, snapshot plan W1) ----------------------
    "fdic_failures": {
        "tier": "A", "kind": "text", "name": "FDIC failed bank list (BankFind Suite API)",
        "licence": "US government agency public data (17 U.S.C. 105). Keyless BankFind Suite API; "
                   "no restriction on FDIC's own data in website-policies (external linked sites only "
                   "may carry third-party copyright). Verified 2026-11-24.",
        "terms_url": "https://api.fdic.gov/banks/docs",
        "terms_quote": "FDIC's application programming interface (API) lets developers access FDIC's "
                       "publicly available bank data. ... Users are currently not required to register "
                       "and obtain a unique 'key' to use with every query submitted to our API. "
                       "(api.fdic.gov/banks/docs, verified 2026-11-24; see also fdic.gov/about/website-policies)",
        "verified": "2026-11-24",
    },
    "fdic_press": {
        "tier": "A", "kind": "text", "name": "FDIC press releases",
        "licence": "US government agency public information (17 U.S.C. 105). Website Policies place no "
                   "copyright or reuse restriction on FDIC's own content (noting only external linked sites "
                   "may be copyrighted). robots.txt allows /news/press-releases/ with Crawl-delay: 1 "
                   "(honoured by net.HOST_SPACING at 1.05 s). Verified 2026-11-24.",
        "terms_url": "https://www.fdic.gov/about/website-policies",
        "terms_quote": "The FDIC strives to make its key information distributions available through its "
                       "website in order to enhance the material's availability to the public. ... "
                       "External sites may contain information that is copyrighted with restrictions on "
                       "reuse. (fdic.gov/about/website-policies; robots.txt: Crawl-delay: 1; verified 2026-11-24)",
        "verified": "2026-11-24",
    },
    "fda_press": {
        "tier": "A", "kind": "text", "name": "FDA press announcements",
        "licence": "US public domain (FDA website policies). robots.txt allows /news-events/ with Crawl-Delay: 30, honoured by "
                   "net.HOST_SPACING. Releases the live site no longer lists come from the Internet Archive's copies; "
                   "wayback.archive-it.org disallows crawlers and is not used. Verified 2026-11-24.",
        "terms_url": "https://www.fda.gov/about-fda/about-website/website-policies",
        "terms_quote": "Unless otherwise noted, the contents of the FDA website (www.fda.gov) - both text and graphics - are not "
                       "copyrighted. They are in the public domain and may be republished, reprinted and otherwise used freely "
                       "by anyone without the need to obtain permission from FDA.",
        "verified": "2026-11-24",
    },
    "fed_press": {
        "tier": "A", "kind": "text", "name": "Federal Reserve Board press releases",
        "licence": "US public domain, with citation to the Board as source (verified 2026-11-24).",
        "terms_url": "https://www.federalreserve.gov/disclaimer.htm",
        "terms_quote": "Unless otherwise indicated, information on Board's website is in the public domain "
                       "and may be copied and distributed without permission. Please cite to the Board as "
                       "the source of the information.",
        "verified": "2026-11-24",
    },
    "treasury_press": {
        "tier": "A", "kind": "text", "name": "US Department of the Treasury press releases",
        "licence": "US government works (17 U.S.C. 105). No copyright or reuse restriction on Treasury's "
                   "own press releases in privacy-policy / Legal Disclaimers; robots.txt is 'User-agent: * "
                   "Allow: /'. Verified 2026-11-24.",
        "terms_url": "https://home.treasury.gov/subfooter/privacy-policy",
        "terms_quote": "The United States Government (including the Department of the Treasury) makes no "
                       "warranty, express or implied ... and does not represent that its use would not "
                       "infringe privately owned rights. (home.treasury.gov/subfooter/privacy-policy; "
                       "robots.txt: Allow: /; verified 2026-11-24)",
        "verified": "2026-11-24",
    },
}

DEFAULT_OFF = frozenset(k for k, v in REGISTRY.items() if v["tier"] == "C")


def entry(source_id):
    return REGISTRY.get(source_id)


def setup_card(source_id):
    """What the setup screen shows for one source (a plain dict)."""
    e = REGISTRY.get(source_id)
    if not e:
        return None
    card = {"id": source_id, "name": e["name"], "tier": e["tier"],
            "default_on": source_id not in DEFAULT_OFF}
    if e["tier"] == "C":
        card["terms_quote"] = e.get("terms_quote")
        card["terms_url"] = e.get("terms_url")
        if e.get("recommended"):
            card["flair"] = RECOMMENDED_LABEL
            card["flair_note"] = e.get("recommended_note")
    else:
        card["licence"] = e.get("licence")
        card["terms_url"] = e.get("terms_url")
    return card
