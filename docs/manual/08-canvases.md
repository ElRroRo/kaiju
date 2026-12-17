# Canvases: theses kept against later data

A canvas is a thesis written down inside Kaiju: a title, a paragraph, **the date it was written**, and the series it rests on. Kaiju keeps every past version of every number, so a canvas can always be read two ways: as the world looked when it was written, and as it looks now. The Canvases screen (`/canvases`) puts those side by side.

Canvases are written by an agent (Claude or Gemini through Kaiju's tools) when research reaches a claim worth keeping; the screen has no "new canvas" button. Agents can write and edit canvases directly, since they are a scratchpad. Only you can publish one to your notes.

## Canvases (left list)

Each canvas with its date, how many series it rests on, and how many of their numbers have been revised since. Click one to open it.

## The thesis, then and now

The title and paragraph, then one small chart per series. The **grey** part of each line is up to the day the canvas was written; the **coloured** part is what came after; a dotted line marks the day. The chart shows the numbers as Kaiju holds them now; whether earlier numbers were restated is in the next panel.

## What changed since

One row per series:

| Column | Meaning |
|---|---|
| **Series** | Links to its case file. |
| **Revised** | How many of the periods the thesis saw have since been restated. |
| **New periods** | How many periods have been published since. |
| **Then** | The latest value as known on the day of writing, with its period. |
| **Now** | The latest value today, with its period. |

The heading sums it up: "nothing this thesis rested on has been revised", or "N observations this thesis rested on have since been revised". A thesis resting on numbers that were later revised away deserves a second look.

Below the table, **What was restated** lists the restatements themselves: the series, the period, the value **was** and **now**, and the change in percent, latest periods first (the last ten per series, thirty rows in all).

On a rewound page, **Now** is as of the rewind date.

## What would falsify it

A watch list: series that Kaiju's measured links lead to from the canvas's own series, with **when** each should react if the thesis is right. Each row is a bar from the month the effect usually **shows up** to the month it is **gone**, with a tick when it **bites hardest**, on a 0-to-12-month scale. Hover for the timing in words and how many steps away it is.

The panel opens with its own summary and caveat: a watch list, not a forecast, with no sizes. If those series do nothing when they should, the thesis loses support.

A route through several links is drawn as a **dotted line from a ring**: the ring is the earliest month it could show up (the links' onsets added together); when it peaks and fades cannot be said.

## Publish to vault

Writes the canvas into your notes folder as a dated Markdown note (`Kaiju/2026-08-17 - Germany Reindustrialization.md`): its date, paragraph, series, and what has changed since. Kaiju asks before writing.

- Once published, the panel says **In the vault as a dated note, published** *date*, and the list marks the canvas *in the vault*. Kaiju remembers this.
- If any of its series come from a source whose terms limit reuse, the panel names them in amber; check those terms before sharing the note.
- **Publish again** rewrites the same note with what has changed since.
- The note is outside Kaiju's undo; delete it in the notes folder if needed.
