# Explore: the catalogue

Explore (`/explore`) is where you find a series and compare it with others. It has three panels: **Narrow it** (filters), **Catalogue** (the list) and **Side by side** (the chart).

## Narrow it (left)

Four groups of filters: **Source**, **How often**, **Last print** and **Revisions**. Each row shows a value, a bar and a count; click a row to switch it on, click again to switch it off. **Reset** clears every filter and the search box.

- Within a group, choices add up: *imf* and *oecd* shows both.
- Across groups, choices narrow: *imf* and *monthly* shows IMF's monthly series only.
- Each count already takes the other groups and the search into account, so it says how many you would get by clicking.

| Group | Values |
|---|---|
| **Source** | The source's short code, such as `imf`, `bundesbank`, `epu`. |
| **How often** | Daily, weekly, monthly, quarterly, annual. |
| **Last print** | How old the latest period is: *this month* (31 days), *this quarter* (92), *this year* (366) or *older*. This is the period the latest number describes, not the day it was published. |
| **Revisions** | *revises*: Kaiju has seen the source restate an earlier number. *single print*: it has not yet, which does not prove it never will. |

## The search box

Matches any part of a series' title or its source code, ignoring case: `unemployment`, `DEU`, `CPIAUCSL`. It does not search source names; use the Source filter for that.

## Catalogue (middle)

The heading says how many series match. Only the first 250 are listed; narrow further to see the rest. Retired series are not listed (see *Upkeep*).

| Column | Meaning |
|---|---|
| ∷ | The handle for dragging a row onto the chart. |
| (sparkline) | The last 48 values. Each row has its own scale, so two sparklines cannot be compared by height. |
| **Series** | The title. Hover for source, code, unit, frequency and the date Kaiju first saw it. |
| **How often** | As above. |
| **Last print** | The latest period held. |
| **Points** | How many periods Kaiju holds. |
| **Source** | The source code. |

Rows already on the chart are shown in full ink.

## Side by side (right)

**Drag a row onto the chart, or double-click it.** Up to six series fit; a seventh is not added. The same series is never added twice.

- Every line is **rebased to 100** at the first date all of them share, so the chart compares paths, not levels. A line at 130 has risen 30% since that date.
- Each line uses its last 400 observations: about a year and a half for a daily series, over thirty years for a monthly one. The shared start is the latest first date among them, so adding a short series shortens the whole chart.
- Rebasing only makes sense for series that stay positive. Rates, balances and anything that crosses zero give meaningless rebased values; read those on their case file instead.
- The legend under the chart names each line; click a name to open its case file, × to remove it. Colours follow the order lines were added, so removing one shifts the colours after it. The colours carry no other meaning here.
- **Clear** empties the chart. **Expand** gives it the whole screen.

A link of the form `/explore?add=844,1200` opens the chart with those series on it. The case file's **Open in Explore** uses this.

## On a rewound Explore

The catalogue lists only the series Kaiju had fetched by the end of the rewind date, and the chart's values are as known then. Kaiju's store begins in August 2026, so rewinding earlier shows an empty catalogue, and the page says so.
