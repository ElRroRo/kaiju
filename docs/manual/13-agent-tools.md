# Kaiju's tools for agents

An AI assistant connected to Kaiju (see *Setup*, step 5) reaches it through about fifty tools. This chapter says what they can and cannot do, so you know what an agent's answer rests on.

## Three rules every agent is told

1. **State the significance.** A scan says whether anything cleared the false-alarm bar. When nothing did, the findings are only the largest moves, and the agent must say so.
2. **State the date.** Every answer carries the session's date. If the session was rewound, the agent must say which day it is reading.
3. **Never mix provenance.** Input-output shares are *sourced*, with their year. Response profiles are *measured*. A *suggested* link is an agent's guess and is not evidence.

An agent should also call `kaiju_identify` once, so anything it writes says which model wrote it.

## What agents can read

Everything. The main tools, by the screen they mirror:

| Screen | Tools |
|---|---|
| Date, quarter | `kaiju_answer` (a day's lines, in the filings' own words), `kaiju_quarter`, `kaiju_events` and `kaiju_event` (the events found in filings), `kaiju_explain` (dated events around a move in one series, ranked, with evidence) |
| Today | `kaiju_scan`, which returns the false-alarm verdict with the findings |
| Case file | `kaiju_dossier`, `kaiju_observations` (dated values, as of the session's date), `kaiju_transmission`, `kaiju_credibility` |
| Explore | `kaiju_series` (search the catalogue) |
| Entities | `kaiju_entities`, `kaiju_entities_dense`, `kaiju_entity`, `kaiju_propagate` (paths through the map, not single steps) |
| Spillover | `kaiju_connectedness` |
| Canvases | `kaiju_canvas_list`, `kaiju_canvas_get`, `kaiju_canvas_drift`, `kaiju_falsify`, `kaiju_scenario` (what follows a shock at a point in the map, soonest first, with timing but no sizes) |
| Upkeep | `kaiju_calendar`, `kaiju_retired` |
| Agents | `kaiju_pending`, `kaiju_suggested`, `kaiju_asserted`, `kaiju_agent_interest` |
| Other | `kaiju_health` (what the store holds), `kaiju_sources` (each source and its terms), `kaiju_nowcast`, `kaiju_cohorts` (company groups from SEC statements), `kaiju_vault_notes`, `kaiju_profile`, `kaiju_verdicts` (which past findings you judged to have mattered) |

Two wider tools exist: `kaiju_query` runs one read-only SQL query over the store, and `kaiju_api` reads any of the screens' own data. Both read only.

**Rewinding.** `kaiju_rewind` sets a past date for the session. The tools that read numbers and filings then answer as Kaiju knew the world at the end of that day: the scan, observations, the case file's matches, the date and quarter answers, the events, the nowcast, the calendar, the catalogue search, a canvas's drift, and the routes `kaiju_propagate` walks, which follow the links as they stood that day. Calling it with no date returns to today.

The tools that read structure or Kaiju's own records answer as of today even in a rewound session: the list of entities and an entity's page, scenarios, canvases themselves, the queues and suggestions, sources, credibility, cohorts and your notes. Their answers carry today's date and a note saying that the rewind does not reach them (see *What does not rewind, and why*).

## What agents can write directly

Only into their own space:

- **Canvases:** create and edit (`kaiju_canvas_create`, `kaiju_canvas_update`). A canvas keeps the date it was written; editing it never moves that date.
- **Suggested links** (`kaiju_suggest_edge`): kept in their own layer, labelled with who suggested them, and never counted as evidence.

## What agents can only ask for

Everything else waits on the Agents screen until you apply it:

| Tool | Asks to |
|---|---|
| `kaiju_retire`, `kaiju_restore` | Retire or restore series. |
| `kaiju_retire_category` | Retire everything past due or discontinued, recomputed when you apply. |
| `kaiju_assert`, `kaiju_retract` | Add a link to your own layer, or withdraw one. |
| `kaiju_promote_suggested` | Make an agent's suggestion one of yours. |
| `kaiju_publish_canvas` | Write a canvas into your notes folder. |

The tool tells the agent plainly that nothing changed. An agent that says it "retired" or "published" something has only asked.
