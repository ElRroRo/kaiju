# Upkeep: what is late, dead or retired

Upkeep (`/upkeep`) keeps the store honest. A number that stops arriving does not announce itself; this screen finds those series and lets you retire them.

The top bar counts them: "N past due, N look discontinued, N retired, of N checked".

## How Kaiju knows a series is late

Kaiju keeps no release calendar. It learns each series' own rhythm instead:

- When at least four new periods have arrived while Kaiju was watching, the rhythm is **when it arrives**: the typical gap between arrivals.
- Otherwise it is **its periods**: the typical gap between the periods themselves (a monthly series: about 30 days).

The next print is due one typical gap after the last one. A series is then:

| State | Rule |
|---|---|
| **Past due** | Later than the larger of: twice its typical gap, or its typical gap plus its usual spread. A daily series judged by its periods gets at least 14 days. |
| **Looks discontinued** | Later than six of its own gaps **and** more than two years. |

A late print is often just late: a statistics office on holiday, a source that publishes in batches. Discontinued is the stronger signal.

## The panels

- **By source:** one bar per source, split into past due, looks discontinued and retired. Click a source to filter every panel to it; **All** clears it.
- **Past due:** **Series** (links to its case file), **Last print** (the latest period), **Late by** (days past when it was due), **Judged by** (*when it arrives* or *its periods*), and **Retire**.
- **Looks discontinued:** the same, plus **Retire all that look discontinued**, which asks once and names examples.
- **Retired:** what you have retired, with the date, and **Restore**.

## Retiring

**Retire** hides a series from Today's scan, the relationships, the nowcast and this calendar, and stops fetching it. **Its history is kept in full**, and **Restore** brings it back, fetched again from the next night.

After any retire or restore, a message offers **Undo** for six seconds.

**Retire all** past due asks you to type `overdue` first. A plain "OK" once retired 2,032 live series at a click, including every daily series that was only a few days between prints. Nothing was lost, since retiring is reversible, but the typed word stays. Kaiju's server also refuses to retire more than 25 series at once unless the request says why (past due, discontinued, or an undo), so the guard holds even outside this page.
