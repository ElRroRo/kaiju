# Today: the anomaly scan

Today (`/today`) runs one question over every number Kaiju holds: **what moved more than its own record allows?** It is the numbers side's front page. The first visit after the server restarts takes about a minute while the scan runs; after that it is kept until the store next updates or your profile changes.

## How the scan works

The scan asks five questions. Each is its own family of tests with its own false-alarm control.

| Family (button) | The question | What a finding is measured against |
|---|---|---|
| **Series** | Did a series' latest change break its own record? | Three yardsticks: **its own history**, **its peers**, and **a relationship that stopped holding** (below). |
| **Revisions** | Was a number restated by an unusual amount this week? | The series' own past revisions. It needs at least 12; restatements in the last 7 days are tested. A restatement is *published* (the source dated it) or *observed* (Kaiju noticed a silent change between vintages). |
| **Forecast** | Did an outturn miss the forecast published before the year began by an unusual amount? | The country's own earlier misses (at least 3), or misses pooled across other countries when its record is short. That pooled case is marked **thin**. The forecasts are the OECD Economic Outlook's, free and published. They are forecasts, not market expectations, and they cover a minority of economies. |
| **Sources** | Do two sources measuring the same thing in the same country disagree by an unusual amount? | Their own past gaps. Index series are compared as year-on-year growth, which cancels different base years. Pairs that simply republish each other are excluded. The scan never says which source is right. |
| **Entities** | Is an unusual share of one country's or sector's series moving at once, across at least two kinds of indicator? | Comparable entities of the same type and similar size. |

### The three yardsticks of the Series family

- **Its own history.** The latest change (seasonal change for monthly, quarterly and weekly series; log change where that makes sense) is compared with up to 999 earlier changes, needing at least 24 changes in all. Its size is given in **robust σ**: the distance from the typical change, divided by the typical spread, measured in a way that one wild past value cannot distort (the median absolute deviation, scaled to σ). It is capped at ±50.
- **Its peers.** Series from the same source measuring the same thing in different places (for example, one indicator across 40 countries). Each is first judged against its own history, then against the other peers the same period. It needs at least 8 peers.
- **A relationship that stopped holding.** Two series that used to move together (correlation of at least 0.45) and have stopped over the recent window. The window is 60 days for daily series, 26 weeks, 24 months, 8 quarters or 5 years. It is judged against the pair's own past windows.

### p, and the false-alarm bar

Every finding has a **p**: the share of its own record (or of its peers) that was at least this extreme. A p of 0.001 means one past change in a thousand was this large or larger.

**p can never be smaller than its record allows.** With 999 past changes, the smallest possible p is 1 in 1,000 (0.001), even for a move never seen before. A series with a short history simply cannot produce a tiny p, which is deliberate: a short record proves less.

Because each family runs thousands of tests (the Series family ran 16,553 on 8 December 2026), some p-values will be tiny by luck alone. A finding **clears the bar** only if it survives the Benjamini–Hochberg false-discovery control at 10% across its whole family. Kaiju weights that control slightly by how reliable each source is judged: a strong source's p is scaled down a little and an unvalidated one's up, with the weights averaging to one, so the bar is moved between sources rather than lowered overall. The p shown on screen is the unweighted one.

**Most days nothing clears.** The screen then says so in the top bar ("Nothing cleared the false-discovery bar today: the largest moves of 16,553 series, none significant") and shows the largest moves anyway. **Those are worth a look, but they are not findings.**

## The top bar

- **The verdict:** either "N of 5 questions cleared the false-discovery bar today", or "Nothing cleared…" with the number of tests. That number counts tests, not series: one series can be tested by more than one yardstick.
- **As of** *date*, **live**, or **Rewound to** *date*. A rewound scan is recomputed exactly as it would have run on that date, with that day's vintages.

## What moved (left)

The findings table. The buttons **All, Series, Revisions, Forecast, Sources, Entities** filter it by family.

| Column | Meaning |
|---|---|
| (sparkline) | The series' recent path, its last 48 values. |
| **Finding** | Its title, with a dot in its family's colour. |
| **Size** | Depends on the family. Series: robust σ (+4.2σ). Revisions: the percent change from the old value to the new. Forecast: the miss, signed, in the series' unit (pp for percentages). Sources: the gap between the two. Entities: how many of its series moved. |
| **p** | As above. Very small values are written in full (0.0000060), never in scientific notation. |
| **Latest** | The latest value. Above a million it is written as 2.31M. |
| **Unit** | Shown on wide screens only. |
| **Source** | The source, or the country or sector for an Entities finding. |

Click a row to read it in **The finding**.

## The finding (top middle)

- **The family and yardstick**, for example "Series moves, against its own history".
- **The title.** Click it to open the series' case file, or the entity's page for an Entities finding.
- **A larger sparkline.**
- **The sentence the scan wrote**, for example "rose 12.5 robust sigma; 0.2% of its 1,220 peers moved this much or more the same period", or "a relationship that held at r = +0.86 is running at −0.66 over the last 26 periods; only 0.4% of its own 274 historical windows were this decoupled".
- **Latest**, **Size**, **p**, with the smallest p this test could give, for example "(the smallest this test can give is 0.0010, from 999 points of history)".
- **Source** and **Baseline**, which say in words what it was compared with.
- **Credibility**, in amber with ⚑, when the series' credibility is flagged (a disputed method, disputed integrity, structural doubt, or discontinued or classified), with the note.
- **Open the case file.**

## How close each question came (top right)

One track per family, on a scale from p = 1 (left, ordinary) to p = 0.0000001 (right, extraordinary). Each step to the right is ten times rarer.

- The **coloured dot** is the family's best p among the findings shown.
- The **green line and band** is the bar: roughly the p a single finding must beat to clear the false-alarm control in a family of that many tests (10% divided by the number of tests). A dot right of the green line has cleared.
- The **dotted grey line** is the floor: the smallest p the family's shown findings could give at all, given their records. If the floor sits left of the green line, nothing in that family could have cleared today, however large the move.
- The label says how many were tested and whether any cleared. Hover for the numbers. Click a track to filter the table to that family.

This panel shows at a glance whether "nothing cleared" means "a quiet day" (dots far left) or "close, but not quite" (dots near the line).

## Where it moved (bottom middle)

A world map, each country shaded by how many of the shown findings sit in it; darker is more. The subtitle says how many places, and how many findings have no place. Click a country to filter the table to it; **Show all places** clears the filter. A series is placed through the country it is attached to in Kaiju's entity graph. Placement uses today's graph, even on a rewound scan.

## What the scan could not see (bottom right)

A scan can only judge what has arrived. This panel names the sources that are behind:

- **The sentence**, for example "this scan saw 63 of 63 sources; french (median 67 days late), snb (median 494 days late) past due on more than half their series by their own rhythm, so whatever they would have said is not here".
- **The table**: per source, **Overdue** (how many of its series are past due), **Median late** (in days) and **State**: *past due* (at least half its series overdue), *some late*, or *on time*.

"Late" is judged against each series' own rhythm of releases, not against a published calendar (see *Upkeep*).
