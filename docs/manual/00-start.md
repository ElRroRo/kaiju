# Start here

Kaiju is a research system that runs on your own computer. It keeps two things side by side:

- **Numbers.** About 22,800 economic and market series from 65 public sources: central banks, statistics offices, exchanges, futures and currency prices, shipping, energy, prediction markets and more. Every number is kept with the date it was published, and every later revision is kept beside it rather than written over it.
- **Text.** Company filings to the SEC (the 8-K, which a US-listed company must file within four business days of a material event) and official releases: the Federal Reserve, the Treasury, the FDIC, the Justice Department, the FDA, the Federal Register, signed laws and others.

The screens answer two questions. The **text side** asks *what happened on a day, and was any of it unusual?* The **numbers side** asks *what moved that should not have, and where does it travel?*

This manual explains every screen, panel, number, colour and button: what it shows, where it comes from, and how to read it. Each chapter follows one screen from top left to bottom right. The **glossary** at the end defines every term used.

## Moving around

The bar at the top of every screen has the same links.

| Link | What it is for |
|---|---|
| **Date** | One day: the ten things worth reading, the graph that links them, and what moved in the markets. This is the front door. |
| **Quarter** | Three months at once: the bursts of filings, the rare filings and the notices that ran far above or below earlier years. |
| **Today** | The anomaly scan over every number Kaiju holds: what moved more than its own history allows. |
| **Explore** | The catalogue of every series, and a chart you build by dragging series onto it. |
| **Entities** | One economy or sector at a time: who it buys from and sells to, the channels in and out of it, and every series about it. |
| **Spillover** | Which economies' surprises help predict the others', across about 140 monthly series. |
| **Canvases** | Your written theses, each tied to the series it rests on, re-checked against today's data. |
| **Upkeep** | Releases that are late, series that look discontinued, and what you have retired. |
| **Agents** | What AI agents connected to Kaiju have asked to change, suggested or been reading. Nothing they ask for happens until you apply it here. |
| **Manual** | This page. Press `/` to search it. |

Clicking a series title almost anywhere opens its **case file** (`/series?id=…`): its whole history, the past periods that looked like now, where a move in it travels, and your notes about it.

## Two dates: when something happened and when it was known

Kaiju keeps every number with the date it was published, so it can show you the world as it looked on any past day, with only what was public by then. This is called **rewinding**.

- On the date and quarter pages, the top bar says **As known at the end of** a date. Normally that is the day you are looking at, read with everything published by the end of that day (New York time). **Rewind** lets you pick an earlier "known by" date: the page then shows only what had been published by then.
- On the numbers screens, the top bar says **As of** *date*, **live**, or **Rewound to** *date* with a **Live** link back. A rewound screen carries `as_of` in its address, and every link you follow keeps it, so you stay in the same past world as you move between screens.

When a number is later revised, a live screen shows the revised value, and a rewound screen shows the value as first published. This is why a figure on a rewound screen can differ from the same figure today. Neither is wrong; they answer different questions.

## Waiting

Some answers take time the first time they are asked: reading a day's filings, building a quarter, the morning scan after a restart. Wherever that happens, Kaiju shows the same box:

- **What it is reading**, in one sentence.
- **A bar.** It fills toward the usual time for that job, or by steps done when there is a count (days read of days shown; parts of a screen loaded).
- **The seconds so far**, and the usual time. Past one and a half times the usual time, the line turns amber and says so. The server is still working; you can look at other screens meanwhile.
- **A red box** if something failed, saying what happened and what to do.

Almost everything is kept after the first time, so the second visit to the same day, quarter or screen opens at once.

## Colour and signs

- **Up and down** are shown twice: by colour (green up, red down) and by a glyph or sign (▲ ▼, + and −). You never need the colour to read a direction.
- **Grey (muted) text** is secondary: counts, sources, dates, notes.
- **The pink accent** marks what is selected, what is current, or what you should look at first.
- **Amber** is a warning: something was read only in part, or is taking longer than usual.

## How numbers are written

- **A minus is a true minus** (−3.2), and every column of numbers lines its digits up.
- **Values on the numbers screens:** above a million, 2.31M; from ten thousand, with thousands separators (26,184); from a hundred, one decimal; below that, two decimals.
- **p-values** are written out in full, never in scientific notation: 0.025, 0.0016, 0.0000060. Below 0.01 the number of decimals grows so that two significant figures show, up to nine decimals; anything smaller reads < 0.000000001.
- **σ** (the size of a move against the series' typical move) has one decimal and a sign: +2.3σ, −8.7σ.
- **Dates** are year-month-day (2023-03-13). Times on filings and releases are in UTC; "the end of the day" for rewinding is New York time.
- **Percent and percentage points:** a share is in percent (11.5%); a difference between two percentages is in percentage points (pp).

## What Kaiju will not do

- It does not forecast. Where it shows what followed a similar past period, that is what happened then, not a prediction.
- It does not tell you why something moved. Links between series are either **sourced** (a published table, such as an input-output table, with its year) or **measured** (estimated from the data, which shows that one helps predict another, not that it causes it). An agent's **suggested** link is a guess and is never evidence.
- It does not change itself on an agent's say-so. Agents connected to Kaiju can read everything; anything they want to change goes into a queue that only you can apply.
