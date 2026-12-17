# The quarter page

The quarter page (`/quarter?quarter=2025Q4`) looks at three months of filings at once. It asks three questions:

- **Bursts:** where did many companies in one industry file the same kind of notice, far more often than that industry's own past?
- **Rare filings:** which single filings were of a kind that almost never appears?
- **Counts:** which kinds of notice ran far above or far below the same quarter in earlier years?

It sets those against the S&P 500 and the industry funds, day by day.

A quarter is **built** once and kept. Building one takes about four minutes the first time. Opening a built quarter takes a few seconds.

## The top bar

- **‹ and ›** step to the quarter before or after. They are greyed when that quarter is not in the list. The left and right arrow keys do the same.
- **The quarter picker** lists every quarter from 2001 Q1 on, newest first. A quarter marked **(not built)** has no kept snapshot yet, or its snapshot is out of date.
- **A year before** jumps to the same quarter one year earlier. Comparing a quarter with the same quarter a year before removes most seasonal patterns: many notices cluster around year-ends and earnings seasons.
- **The verdict line**, shown once a quarter is built:
  - How many bursts passed the false-alarm control (up to the 14 listed, office batches included), or "No burst passed the false-alarm control".
  - The S&P 500's change over the quarter ("so far" while the quarter is still open).
  - The **largest industry fund** move. "Largest" here means largest against what is usual for that fund (its *times usual*, below), not the largest percentage change. A quiet fund's 3% move can outrank a volatile fund's 6%.
- **As known at the end of** a date. For a finished quarter that is the quarter's last day; for the current quarter it is today, with "(quarter still open)". If the address carries `as_of`, the line reads **Rewound: as Kaiju knew it at the end of** that date. The quarter page has no button for this; you arrive rewound by following a link from a rewound date page, or by adding `&as_of=YYYY-MM-DD` to the address.

## The quarter (left panel)

Three tabs, each with its count.

### Bursts

Each numbered row is one burst:

1. The **industry** (SIC group) and the **kind of notice**, and how many companies filed it in the busiest window ("12 in the busiest window").
2. A **label**: up to three phrases the filings share, or the industry and notice when they share none.
3. A **quote** from one of the filings, in italics.

**What counts as a burst.** For every trading day, Kaiju counts, for each industry and each kind of notice, how many different companies filed it over windows of 1, 5 and 10 trading days. It compares that count with what is expected for that industry and notice, taking the highest of:

- the same season in the previous five years;
- the weeks around it;
- the last 60 days;
- a floor of 0.5.

It then asks how likely so many filings would be by chance. With thousands of such tests every day, some would look unusual by luck alone, so Kaiju applies a **false-alarm control** (Benjamini–Hochberg) across all of the day's tests and keeps only those that pass at a false-discovery rate of 10%. That means: of the bursts shown, about one in ten could still be chance, but no more. Alarm days for the same industry and notice within 10 calendar days are joined into one burst.

**Office batches.** Notices from one government office (the Federal Register, the Justice Department, the Federal Reserve, the FDIC, the Treasury) are one voice publishing on its own schedule. They are listed after the company bursts, marked "(one office's batch)" in the Selected panel. They are counted in the verdict but should be read as a schedule, not a surprise.

**Set aside as mechanical.** Some bursts have a known structural cause and are kept in a fold, not hidden, with the reason on hover:

- pooled investment vehicles, asset-backed trusts, government-sponsored credit agencies and commodity pools, whose filings come in batches by design;
- a notice code in its first year, before Kaiju has a past to compare it with;
- notices that follow a weekday or monthly rhythm.

**Also in the quarter before** lists companies that had a rare filing in the previous quarter too.

At most 14 bursts are listed. If more pass, the rest are not shown, and the page does not say so.

### Rare

The rarest single filings of the quarter, numbered. Each row shows the notice code and kind, the day, the company and a quote.

**How rarity is scored.** A notice's rarity is how small its share was among all of that source's notices over the past year (252 trading days). Only kinds under 2% of the year's notices qualify, except for codes Kaiju treats as shocks, such as a bankruptcy. The score is raised for larger companies, by their total assets as filed in their XBRL statements at the time. Routine 8-K items are scored down to a quarter of their weight:

- item 5.04, a temporary suspension of employee-plan trading;
- item 5.05, a change in the code of ethics;
- item 5.06, a change in shell-company status;
- item 5.08, a shareholder-nomination date.

At most two per company and five per notice code are shown, up to 14 in all.

The page says it outright: **ranked by rule, not tested for significance.** A rare filing is worth reading; it is not a statistical finding.

### Counts

Two tables: **Notices far above earlier years** and **Notices far below earlier years**. The columns are the notice, **This quarter** (how many) and **Usual count**. Hovering a row shows how many earlier years the usual count rests on.

**How "far" is decided.** The quarter is compared with the same quarter of up to three earlier years. An earlier year counts only if it is built and the source was fully present from its first week. A notice needs at least two such years and at least 20 notices in either the quarter or the usual. For an open quarter the usual count is scaled to the share of the quarter that has passed. A notice is listed when the gap is at least two "usual spreads", allowing for normal year-to-year swing. The page states this is the **size of the gap, not a significance test**. At most 10 "above" and 6 "below" rows are shown.

**Documents stored** shows, per source, how many documents Kaiju holds for the quarter (or "So far"), the full quarter **Before** it, and the **Usual** for the same quarter in up to three earlier years. For an open quarter, *Usual* is scaled to the time passed but *Before* is the whole previous quarter, so those two are not like for like.

**Not covered on some days** names sources the burst test skipped on some days because their recent history was too thin to compare with. Nothing is flagged for those days.

## Day by day (top middle)

The quarter as a chart, or as a table (**Chart** / **Table**).

- **Two lines**, both in percent since the last close before the quarter began: the **S&P 500** in grey, and one **industry fund** in full ink. Choose the fund in the **Fund** picker. When you select a burst, the fund switches to that burst's industry.
- **The end labels** give each line's change over the quarter.
- **Burst lanes**, numbered as in the list. Each bar runs from the burst's first to last day, with a dot on its busiest day.
- **Rare filing ticks.** Each short vertical mark is a rare filing, on its day. Several on one day sit side by side.
- Filings made on a weekend or holiday are drawn on the next trading day.
- **Hovering** shows a crosshair and the day: both lines' change, how many bursts were running, and the rare filings that day. Hovering a lane shows its burst or filing. Clicking a lane selects it.

**The table view** lists every trading day: the S&P 500 and fund change, the bursts running and the rare filings. Each day links to its date page.

## Selected (bottom middle)

Pick a burst or a rare filing, in the list or on the time line. Clicking it again clears it.

### A burst

- **"Burst of filings, 2 of 9, passes the false-alarm control"** and its label.
- **A table of its parts.** One row per industry and notice, with:
  - **Days:** first to last; the first day links to its date page.
  - **Filings:** the number of documents.
  - **Busiest window vs expected:** companies filing in the busiest 1, 5 or 10-day window, against the number expected.
  - **p:** how likely so many would be by chance in that window, before the false-alarm control. Smaller is more unusual; written out in full, like every p-value in Kaiju (see "How numbers are written").
- **Words these filings share:** up to five phrases, each with how many of these filings use it ("8 of 12") against how many ordinary filings of the same kind do. A phrase that is common here and rare in ordinary filings is what the burst is about.
- **Quotes:** up to two, each with its company and a link to the filing.
- **Its industry in the markets:** the industry's fund or funds over the quarter, their change and *times usual*. Click a fund to draw it. The link from an industry to a fund is Kaiju's own table built from SIC codes. It is an approximation, not the fund's holdings.
- **Known later:** the matching Fama-French industry return. It is published about two months after the quarter, so it was not known during it.
- **Connected to earlier snapshots**, when there are links:
  - **Still running:** the same burst was running at the end of the quarter before, within 14 days of this one's start.
  - **Same notice and industry:** it recurred in an earlier quarter.
  - **Same words (suggested):** another quarter's burst shares at least one phrase of two or more words. This rests on matching words and is not a fact.
  - **Same company:** for rare filings, the same company had a rare filing in the quarter before.
- **Trust:** official codes; counted by rule; quotes are the filings' own text.

### A rare filing

"Rare filing, 3 of 14, ranked by rule, not tested", then:
- the company, the notice, the day, the source and a link to the filing;
- **why** it ranks, for example "4 of the past year's 9,812 notices of this source are of this kind (0.046%); assets $2,310 million (filed 2025-08-07)";
- up to two quotes.

## What moved over the quarter (right panel)

### Markets

The market series that moved most over the quarter, as they stood at its end (or "so far").

- **Change:** percent for prices, and **pts** (points) for rates and spreads.
- **Times usual:** the size of the move in units of what is usual for that many days, judged from the year before. 1 is an ordinary quarter's move; 3 is three times that. It is always positive; the direction is in *Change*.
- The first seven are shown, and **All** shows the rest.
- Only daily series from Yahoo, the Treasury and Cboe with at least 120 earlier observations are included.

### Industry funds

Each industry fund's **Change**, **Times usual** and **Against S&P** (the fund's change minus the S&P 500's, in percentage points). Click a row to draw that fund on the chart.

*Times usual* is a measure of size, not a significance test. It is useful for comparing a calm fund with a volatile one.

### Known later: 49 industries

The Fama-French 49-industry returns for the quarter. They are value-weighted returns from CRSP, in Kenneth French's data library, published about two months after the quarter ends. Rows tied to the selected burst's industry are highlighted. On a rewound page they are hidden, because they were not yet published.

## The footer

- **"63 trading days, 41,580 tests, false alarms controlled each day."** The number of tests is three windows times every industry-and-notice pair with enough history, summed over the quarter's days. It is the size of the haystack the bursts were found in.
- **Linked to** the quarters this one was compared with, and which could not be linked because they are not built.
- **"Links say two things share something recorded, not that one caused the other."**

## Keys

| Key | Does |
|---|---|
| ← → | Quarter before / after |
| Esc | Clear the selection |
