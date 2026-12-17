# The series case file

Every series has a case file (`/series?id=844`). Open it by clicking a series title on Today, in Explore's chart legend, on Entities, on Upkeep or in a canvas. It has four panels.

## The top bar

The series' title, how often it is published (daily, weekly, monthly, quarterly, annual), its unit, and the date of its latest observation ("last print").

## The series (top left)

- **The chart:** every observation Kaiju holds, on a real date axis. Hover for the date and value. The last point is marked in pink.
- **Shaded bands** mark the past periods that looked like now (from the next panel). The closest match is shaded darker.
- **The facts**:

| Fact | Meaning |
|---|---|
| **Source** and **Code** | Where it comes from and the source's own code for it. |
| **Unit**, **How often** | As published. |
| **Revises** | "yes: every vintage is kept" if the source has ever restated it (each restatement is kept beside the original), or "single print". |
| **First seen** | When Kaiju first fetched it. |
| **Last print** | The period of the latest observation (the period it describes, not the day it was published). |
| **Last checked** | When Kaiju last asked the source for it. |

- **Open in Explore** puts it on Explore's chart. **About:** links to the countries or regions it describes.

## When it last looked like this (top right)

Kaiju takes the shape of the last 26 periods (26 months for a monthly series) and searches the series' whole history for windows with the same shape. Shape means the pattern of changes, scaled, so a level of 100 and a level of 50 can match.

| Column | Meaning |
|---|---|
| **Window** | The past period that matched. |
| **Distance** | How different the shapes are. Smaller is closer. A match must be under 3.97, about three quarters of a standard deviation per period on average. A window starting within 13 periods of a closer match is the same episode found twice, and is dropped. |
| **How rare** | The share of all past windows at least this close. A small number means this resemblance is unusual, not something every window achieves. |
| **What followed** | The change in the series' level from the end of that window to 26 periods later. |

**What followed is what happened then. It is not a forecast.** The panel says so, and so does this manual.

If nothing qualifies, the panel says "nothing in 417 periods of history resembles the last 26": no match, rather than the closest of a bad set. If the best match is barely closer than a typical window, it warns that the resemblance is weak evidence.

**What is different this time** (when there is a match): up to six related series (same source, same measure, other places) that behave most differently now from how they behaved in the closest window. These are where this episode departs from the last one. They are compared on levels, while the match itself uses changes.

## Where a move here travels (bottom left)

Four tabs. A tab is greyed when it has nothing.

| Tab | What a row is | Where the number comes from | Size |
|---|---|---|---|
| **Input-output** | A country or industry that buys from or supplies the one this series measures. | **Sourced:** the Eurostat FIGARO input-output table, with its year. | The share of the buyer's intermediate input bill, in percent. 10% and over is a *dominant input*; 3% *material*; 1% *minor*; below that *negligible*. |
| **Transmits to** | Another series that, historically, follows a move in this one. | **Measured:** local projections. At each horizon up to 12 months, Kaiju asks how much a one-standard-deviation surprise in this series is followed by a change in the other, after removing what moves all series together. | The peak response, in standard deviations, signed. The sentence gives timing: "shows up within the month, bites hardest at 6 months, gone by 12 months". |
| **Responds to** | An identified shock (oil supply, monetary policy, uncertainty and the like) that this series follows. | **Measured**, the same way. | Peak response, signed. |
| **Moves with** | A series that moves together with this one. | **Measured:** correlation, with no direction. | The strength of the correlation (0 to 1), unsigned. |

The **direction** column reads **from here** (this series leads) or **into here** (this series follows). Hover a row for its full basis: the table and year, or the estimate's window and sample size.

Marks in grey after the sentence:

- an input-output row's **reach**: *dominant input* (10% or more of the bill), *material* (3%), *minor* (1%), *negligible*;
- **tested, did not pass the false-alarm control**: the pair was estimated but the link is not significant;
- **moves with it within the month: likely the same thing measured twice**: the two series correlate at 0.8 or more in the same month, so the link may be one object seen through two series.

**How to read the measured rows.** They show forecastability: knowing one helped predict the other in the past. They do not show that one causes the other; both may follow a third thing. Measured links are tested across the whole family of pairs, with the Benjamini–Yekutieli control at 10%, which is valid however the pairs depend on each other. A row that did not survive has no size ("–") and carries the mark above; it is listed because the pair was tested.

Countries in the table link to their Entities page.

## Provenance and your notes (bottom right)

- **Series id**, **Source** (source and code), **Observations held**, and **As of** (marked "rewound" on a rewound page).
- **In your vault:** notes in your notes folder that name a country, sector or region this series is about. A note named only "report" shows its research folder's name instead. "matched germany" says which word matched. Kaiju only reads your notes; the one place it writes is its own Kaiju folder inside, when you publish a canvas.

## On a rewound case file

The chart, the matches and "what is different" are recomputed for the rewind date. The series' title and unit, the links in *Where a move here travels* and the vault notes are as they are today.
