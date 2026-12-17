# The date page

The date page (`/date?day=2023-03-13`) answers one question: **what happened on this day, and was any of it unusual?** It reads that day's company filings (8-Ks) and official releases, picks the ten things most worth reading, draws how they connect, and sets them beside what moved in the markets.

A day not read before takes 15 to 30 seconds. After that it opens at once until Kaiju is restarted.

The page has four panels: **The day** (left), **The day's graph** (middle), **Selected** (top right) and **What moved in the markets** (bottom right).

## The top bar

- **‹ and ›** move to the previous and next weekday. Weekends are skipped; holidays are not, so a holiday opens as a quiet day. The left and right arrow keys do the same.
- **The date box** picks any day up to today.
- **The verdict sentence** sums the day up. For example: *"10 lines: shared wording 1, official release 3, rare filing 5, filing read as serious 1, then 5 honorable mentions. Markets: 6 of 123 market series moved more than chance allows; 1 of 19 industries did."* It counts each kind of line, then the market series and the industry funds that moved "more than chance allows" (see the markets panel below).
- **As known at the end of** *day*, **New York.** Everything on the page is what was public by the end of that day, New York time.
- **Rewind** lets you choose an earlier "known by" date. The page then shows only what had been published by the end of that day: later filings, later releases and later revisions to numbers disappear. The line reads **As Kaiju knew it at the end of** that date, with **Back to the day** to undo it. Rewinding to the evening before shows what you could have known going into the day.

## The day (left panel)

### Ten lines

The day told in ten numbered lines. The coloured dot and the small grey label above each line give its **kind**. Under the title, a quote in grey is the item's own words.

The ten are filled in a fixed order of kinds, not ranked by importance:

1. up to 2 **shared wording** lines;
2. up to 2 **bursts of filings**;
3. up to 3 **official releases**;
4. up to 3 **rare filings**, one per company;
5. 1 **filing read as serious**;
6. 1 **small group** (a few companies, same new wording), if there is room;
7. more rare filings until there are ten.

So line 1 is not "the most important"; it is the first slot. Read all ten.

| Kind (colour) | What it is | How it qualifies |
|---|---|---|
| **Shared wording** (purple) | A phrase that several companies, or companies and a government office, used that day, far more often than usual. | Kaiju counts how many companies (and offices) used the phrase, against how many would on an ordinary day. It needs at least ten times the expected number, at least three users, and a large enough gap: a score of 25 on a Poisson deviance. That bar was set on 60 calm days so that alarms are rare. Everyday phrases are never candidates: anything in more than 2% of ordinary filings, or more than 5% of past press releases, is dropped. Near-identical 8-Ks from one company count once. |
| **Burst of filings** (orange) | Many companies in one industry filing the same kind of notice. | The same test as the quarter page: companies per industry and notice over 1, 5 and 10 trading days, against the expected count, with a false-alarm control (Benjamini–Hochberg at 10%) across all of the day's tests. Government offices' own batches do not count as bursts. |
| **Official release** (cyan) | A top-level act by the Federal Reserve, the Treasury, the FDIC, the FDA, the Justice Department, a Presidential document or significant rule in the Federal Register, a signed law, or a bank failure. | Admitted by kind; routine items are pushed down. They are ordered by weight: monetary policy and banking regulation first; then enforcement, Treasury and Presidential acts; FDA roundups last. Bank failures are weighted by size. Of the less weighty kinds (signed laws, rules, bank failures, Justice Department divisions) two of one kind are tried first. |
| **Rare filing** (amber) | A filing of a kind that almost never appears. | Its notice kind was under 2% of the past year's notices, or it is a shock code such as bankruptcy. It is scored up for larger companies and down for routine 8-K items (5.04, 5.05, 5.06, 5.08). It is ranked, not tested. |
| **Filing read as serious** (amber) | The company filing that Kaiju's reader judged most likely to report a serious negative surprise. | Kaiju's own reader (`kaiju-distill-1`, a small model trained for this question) reads the opening of every operating company's 8-K of the day (funds, trusts and similar vehicles are skipped) and answers one question: does this report fraud, theft, a cyber attack, bankruptcy, a default, a restatement, an investigation, a terminated deal, a large write-down or a recall? Only its ordering is used; its percentages are not calibrated. Larger companies are scored up. |
| **A few companies, same new wording** (purple) | Four or more companies sharing a new phrase that did not reach the shared-wording bar. | Laya (its published `typed-decisions` checkpoint) is asked whether the group is saying something real; the group is shown when the answer is at least 50%. That level sits near the calm days' 90th percentile, so expect about one false positive in ten quiet days. |

**Honorable mentions** (lines 11 to 15, ringed dots, labelled "Also read as serious") are the next five companies in the reader's order, after the ten. They are not tested as must-reads. Clicking one opens the filing.

**Read in part** (an amber box above the lines) appears when part of the day could not be read, and says which part and why. The usual reasons: Kaiju's filing readers are switched off in Setup, or not installed yet; then filings are ordered by their item codes alone and small groups are not judged. It also appears when some documents had no text. The lines are from what was read. The box goes away by itself the next time the day is opened with the readers working.

**Where the readers run.** On **this computer**, and they can be **off**. A day that was read before opens at once whatever the choice, because each day's reading is kept. A day not read before starts the readers: they start in a few seconds. While it waits, the box above the lines says what the readers are doing. They stop about 15 seconds after the last day is read, so nothing holds the graphics card between days.

### Releases

The day's official releases: **Release** (linked), **From** (the office) and **Echoed**. *Echoed* counts the day's 8-Ks that repeat two or more of the release's new phrases: a rough sign that companies were responding to it.

### Wording

The day's five leading shared wordings, whether or not they made the ten: **Wording** (up to four phrases; hover for all), **Filings** and **Expected**.

- *Filings* is the number of **users**: companies, with one company's near-identical filings counted once, plus government offices. It is not the raw number of documents.
- *Expected* is how many would use the phrase on an ordinary day.
- A **filled dot** means the phrase passed the alarm bar and can be one of the ten lines. A **hollow dot** means it did not.

### Filings

The day's rarest filings, rarest first: **Company** (linked to the filing), **What** (the kind of notice) and **Item** (its code). Hover a row for why it is rare, for example "4 of the past year's 9,812 notices of this source are of this kind (0.046%)".

## The day's graph (middle panel)

Four views, chosen at the top right of the panel. **Expand** gives the graph the whole screen; **Back** or Esc returns.

### The day

Three columns, read left to right:

1. **The ten lines** as numbered circles in their kind's colour.
2. **Who filed them, by industry.** Each grey bar is an industry, by the SIC code companies file under with the SEC; its height grows with the number of companies. A line is joined to every industry its companies are in, by a band whose width grows with the number of companies and whose colour is the line's kind. When there are more than 16 industries, the rest are folded into "N more industries".
3. **Funds.** Each industry is joined by a **dashed line** to its fund: one of 19 US industry ETFs where one fits (for example SMH for semiconductors, KRE for banks, XBI for biotech), otherwise the broad sector fund. The link from an industry to a fund is Kaiju's own table, built from SIC codes. It is an approximation, not the fund's holdings. Below, under **Moved, no industry tie**, are up to six other market series that moved more than chance allows.

Market markers are **green for up, red for down**, with the move in σ beside the ticker (▲ +2.3σ). A **filled** marker moved more than chance allows; a **hollow ring** did not.

A **dotted line** between two lines means they hold the same documents or companies. Hovering any element dims everything not connected to it. Clicking selects it.

### Across days

The same lines across nine weekdays: four before the day, the day, and four after. Each column is a day, headed with its date and how many market series moved beyond chance. The day you are on is shaded.

- **Purple links** join lines on neighbouring days that share at least two phrases of wording.
- **Grey links** join lines that share companies or documents. Thicker means more in common.
- Selecting a line lights up its whole chain across days. **Clicking a line on another day** opens that day.
- Days not read before are read one at a time, nearest first. Each column says **reading now**, **waiting its turn** or **could not be read**, and the strip at the bottom counts days read.

### Whole map

Where the day's filers sit in the US economy. Each square is one of 62 US industries of the Eurostat FIGARO input-output table, in four columns: *raw materials, energy and building*; *manufacturing*; *trade, transport and media*; *finance, business and public*.

- A **filled square** has companies in the day's lines, in the colour of the kind with most of them; the number is the companies. A **hollow square** has none today.
- **Arrows** run from supplier to buyer, wider for a larger share of the buyer's input bill. By default the busiest industries show their two largest suppliers and customers above 2%. Kaiju keeps links of 0.5% and more.
- Below, **Countries** shows each country's largest market move on the day.
- Companies are placed on the map by their SIC code, through the Census concordance to NAICS and then to FIGARO. That is a display approximation.
- The map's structure is the table as Kaiju holds it now, even on a rewound page.

Selecting an industry lists who it buys from and sells to (shares in %), its companies, how much it buys from itself, its fund's move, and the Kaiju series that measure it.

### Over months

The day's shared phrases followed through every 8-K from a year before the day to a year after it, week by week. Up to ten phrases are followed: the day's alarming wordings first. A day is read once, usually in under a minute and at most about two, and kept.

**Take A, who joins** follows one phrase:

- Each bar is a week: how many filings used the phrase. The **solid foot** is companies using it for the first time in the window; the rest have said it before.
- The **grey band** is the usual range: a busy-but-normal week, taken from the 26 weeks ending about a month earlier. Bars above it are brighter, and the four highest peaks carry their counts. This is description, not a significance test.
- The **dashed line** is the day itself.
- Below, **who is saying it**: one strip per industry, in the order each industry first said it three times in a week. Click a strip to list only that industry's filings.

**Take B, the hand-off** puts all the phrases on one time line, each on its own scale, in the order they peaked. The solid part of a bar is filings by companies that also used the phrase you picked. It shows a story moving from one wording to the next.

**The week panel** (right): the week's count, how many were first-time users, whether that is within or above the usual range, and the filings (company, industry, day, and whether it was the company's first use), with links to SEC. **Copy** copies the table for Excel.

The weeks after the day are **what came later**, not what was known on the day. On a rewound page the window stops at the rewind date.

Keys: ← → move a week; A and B switch takes; Esc returns to the day's graph.

## Selected (top right)

With nothing selected, the panel says how many documents Kaiju read for the day, by source, and how many could not be read.

- **A line:** its kind and number, and "passes the false-alarm control" when it was tested and passed. Then what it rests on, by kind:
  - shared wording: "8 of the day's 422 documents carry this wording, where about 0.4 would by chance", by source;
  - a release: its office, its time, how many 8-Ks echoed it, and its first paragraph;
  - a burst: how many companies in the industry filed the notice over which days, against how many would.
  Then up to four quotes with their companies and filing times (UTC), the industries who filed it, other lines with the same filings, and a link to the release or filing.
- **An industry:** its SIC code and companies, and its fund's move. It also shows:
  - the Finviz industry most of its companies sit in, and that industry's move as Kaiju read it that night;
  - the matching Fama-French industry's return, which is **known later**, published about two months after the day;
  - its largest companies by today's market value;
  - where it sits on the whole map.
- **A market series:** its move in σ and whether that is beyond chance; its close and change; whether it is its largest move in a long time; and the market day. **Its largest days** lists its ten biggest moves; clicking one opens that day.

## What moved in the markets (bottom right)

Daily market series (prices, rates, spreads, volatility indices, futures, currencies) on the **market day**: the latest US trading day on or before the page's day. A Saturday shows Friday.

| Column | Meaning |
|---|---|
| **Series** | The name and ticker. A **filled dot** moved more than chance allows; a **hollow dot** did not. |
| **Move** | The day's change in **σ**: today's change divided by the size of a typical day's change over the previous 252 trading days (about a year). +3.0σ is a rise three times the size of a typical day's move. ▲ is up, ▼ is down. |
| **Close** | The day's closing value. |

**More than chance allows.** For each series Kaiju asks how often, in its own last 252 days, a move at least this large happened. That share is its p-value. With 120-odd series tested each day, a few would look extreme by luck, so Kaiju applies the Benjamini–Hochberg false-discovery control at 10% across all of them. A filled dot passed it. On most days none do, and the note says "no series moved more than chance allows; these are the largest moves".

Below the series:

- **Industry moves:** the 19 US industry funds, all listed, largest move first, tested among themselves against up to five years of each fund's own moves.
- **Finviz industries:** Finviz's 144 industries, as Kaiju read them after that day's close. Finviz keeps no history, so this exists only for nights Kaiju has read it (from December 2026). It shows the plain change until about 120 trading days of reads have built up; after that it is tested like the rest.
- **Known later: the 49 industries:** the Fama-French 49-industry returns. These are published about two months after the day, so they were not known on it, and they are never mixed into the tests above. They are hidden on a rewound page.

## The footer

- **Last nightly run:** the date of the last nightly update, and **Clean, N nights in a row** or **Not clean**. See *Nightly jobs* for what makes a night clean.
- **How good this is** opens Kaiju's own measured record for this page:
  - On three lists of 18 real events written by others, the ten lines named the event in 21 of 54. A plain list of that day's official releases named 14; rare filings alone named 10.
  - About one calm day in nine raises an alarm.
  - Every quote checked stood word for word in its source.
  - The record calls the page *a reading aid that puts the day's official acts and rare filings in order. It does not reliably name what happened.*

## Keys

| Key | Does |
|---|---|
| ← → | Previous / next weekday (in Over months: previous / next week) |
| Esc | Clear the selection; leave Expand; leave Over months |
| A / B | Over months: switch takes |
