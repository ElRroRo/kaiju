# Glossary

**8-K.** The form a US-listed company files with the SEC within four business days of a material event: a deal, a departure, a default, results. Each event has an **item code** (1.01 a material agreement, 2.02 results, 5.02 a director or officer change, and so on).

**As of / rewind.** Every page shows the world as known at a moment. Rewinding to a date shows only what had been published by the end of that day (New York time), with numbers as they stood then, before later revisions.

**Benjamini–Hochberg (false-discovery control).** When thousands of things are tested at once, some look extreme by luck. This rule sets the bar so that, among everything flagged, on average no more than 10% are false alarms. Kaiju uses it at 10% everywhere it says "more than chance allows" or "cleared the bar".

**Benjamini–Yekutieli.** A stricter version of the same control that stays valid however the tests depend on each other. Used for the measured links.

**Burst of filings.** Many companies in one industry filing the same kind of notice within 1, 5 or 10 trading days, more than their usual rate allows.

**Canvas.** A thesis kept inside Kaiju with the date it was written and the series it rests on.

**Connectedness.** See *Spillover*: the share of forecast surprise that comes from other series.

**Discontinued (looks).** A series later than six of its own gaps and more than two years.

**Echoed.** The number of the day's 8-Ks that repeat two or more of a release's new phrases.

**Expected.** How many would happen on an ordinary day: users of a phrase, filings in an industry.

**Fama-French 49.** Kenneth French's 49 US industry portfolios. Their daily returns are published about two months late, so Kaiju shows them only as *known later*.

**False alarm / calm days.** Kaiju's alarms were tuned on 60 days with nothing in the news; about one in nine still raises one.

**FIGARO.** Eurostat's input-output tables: how much each economy and industry buys from each other one.

**Finviz industries.** Finviz's 144 US industry groups, read by Kaiju each weekday after the close. Finviz keeps no history.

**Floor (of p).** The smallest p a test can give with the record it has: 1 in (record + 1).

**Forecastability.** One series helping to predict another. Not the same as causing it.

**Honorable mention.** The five companies the reader ranks next after the ten lines; not tested as must-reads.

**Industry fund.** One of 19 US industry ETFs Kaiju tracks (SMH, SOXX, XSD, IGV, XBI, IBB, XOP, OIH, XHB, ITB, XRT, ITA, XAR, IYT, XTN, XME, KBE, KIE, GDX). An industry is tied to one by Kaiju's own table from SIC codes, an approximation, not the fund's holdings.

**Input-output share.** The share of a buyer's intermediate inputs (what it buys to make its output) that comes from a supplier. *Sourced*, from FIGARO.

**Laya.** A small model that answers questions about text with a probability for each answer; it writes no text. Kaiju runs two of them, on this computer: its own `kaiju-distill-1`, a Laya trained to rank the day's 8-Ks by how serious they sound, and Laya's published `typed-decisions`, which judges small groups. Only their ordering is trusted.

**Line.** One of the date page's ten numbered items.

**Local projection.** The method behind the measured links: at each horizon, how much a surprise in one series is followed by a change in another, after removing what moves everything together.

**Market day.** The latest US trading day on or before the page's day.

**Measured link.** A link estimated from the data (transmits to, responds to, moves with). The opposite of *sourced*.

**More than chance allows.** Passed the false-discovery control at 10% among everything tested that day.

**Outage.** A failure on a source's side. It does not spoil a nightly run.

**p.** The share of a series' own record (or its peers) at least as extreme as now. Small is rare.

**Past due.** Later than the larger of twice a series' typical gap, or its gap plus its usual spread.

**Peers.** Series from one source measuring the same thing in different places.

**Rare filing.** An 8-K whose kind made up under 2% of the past year's notices.

**Read in part.** Part of the day could not be read: the lines are from what was.

**Rebased to 100.** Each line divided by its value at a shared date, times 100.

**Retire.** Hide a series and stop fetching it, keeping its history. Reversible.

**Revision / vintage.** A source restating an earlier number. Kaiju keeps every version (vintage) beside the one it replaced.

**Robust σ.** A move's size measured against the series' typical move, computed so that one wild past value cannot distort it.

**σ (sigma) on the date page.** The day's change divided by the size of a typical day's change over the past year.

**Shared wording.** A phrase used that day by many more companies or offices than usual.

**SIC code.** The industry code a company files under with the SEC.

**Small group.** Four or more companies sharing a new phrase below the alarm bar, kept when Laya judges it real.

**Sourced.** Taken from a published table with its year (input-output shares), as opposed to measured or suggested.

**Suggested link.** A link an agent proposed. Never evidence; ranked below everything sourced.

**Usual range.** On Over months, a busy-but-normal week from the half-year ending about a month earlier. Descriptive, not a test.
