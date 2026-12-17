# Entities: countries, sectors, families

Entities (`/entities?e=USA`; it opens on the United States) looks at one thing the numbers are about: an economy, a sector, a region, a commodity, or an indicator family (all of Kaiju's inflation series, say). It shows what Kaiju holds about it, who it trades with, and what is late.

## Entities (left list)

Every entity with at least 8 series attached, grouped as *Economies*, *Indicator families*, *Regions*, *Sectors* and commodities. The number is how many series are attached; the bar grows with it on a square-root scale, so the USA's 5,000-odd does not flatten everything else. Click one to open it.

Companies are not listed here: they have filings, not series (see the date and quarter pages).

## What Kaiju holds (top)

One paragraph:

1. **How many series are attached.**
2. **Whether its series moved together.** This is the *Entities* question from Today's scan: is an unusual share of this entity's series moving at once, across at least two kinds of indicator, compared with entities of the same type and similar size? Usually the sentence reads "nothing converged here this period". That is the normal answer: with about 59 comparable entities, the test can only ever reach a p of about 1 in 59, so it rarely clears the false-alarm bar. When a convergence sentence does appear ("only 3% of 58 comparable country entities had that high a share this period"), read it as unusual among its peers, not as proof.
3. **How many of its series are past due** (see *Upkeep* for the rule).
4. **In your vault:** notes in your notes folder that mention it by name. This is a word match: a note that says "Germany" once will be listed.

**Measured channels** follow, both ways: *transmits to* (others follow this entity's series), *follows* (this entity's series follows another), *responds to* (a shock it responds to), and *moves with* (no direction; the grey word after the name says what kind of series it is, such as fx). The tag gives the month of the peak, and *not significant* marks a pair that was tested but did not pass the false-alarm control. They are estimated, and show forecastability, not cause (see *The series case file*).

## Who it buys from and sells to (radial)

From the Eurostat FIGARO input-output table (the year is in the subtitle).

- The entity sits in the centre.
- **Left**, economies that supply it: "supplies 1.5% of Germany's intermediate input bill".
- **Right**, economies that buy from it: "takes 10.1% of its intermediate input bill from here". Here the share is of the **buyer's** bill: Austria takes 10.1% of its inputs from Germany.
- A thicker spoke, a larger dot and a spoke reaching **further out** all mean a larger share. Distance is size, not closeness.
- Up to 12 economies a side; links under 1% of the buyer's bill are not held.
- Hover a spoke for the sentence and the table's year. Click it to open that economy.

If Kaiju holds no input-output links for the entity, the panel says so.

## Series about it

Every series attached, with a filter by source at the top. Columns: sparkline, **Series**, **Role** (how it is attached: *located in*, *measures*), **Unit** and **Source**. The sparkline colour only separates sources. An amber ⚑ before a title means its credibility is flagged (a disputed method, disputed integrity, structural doubt, or discontinued or classified); hover for the note. Click a row to read it in the panel on the right.

## The series / Past due here (right)

- With no series picked, **Past due here** lists the attached series that are late, by **Last print** and **Days late**.
- With a series picked, **The series** shows its unit, frequency, how it is attached and its source, with links to its case file, to Explore, and back to the past-due list.

## On a rewound entity

The list of entities and the input-output links are today's.
