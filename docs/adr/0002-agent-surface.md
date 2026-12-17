# ADR 0002 — The agent surface

**Status:** accepted, built and running, 2026-08-18
**Supersedes nothing.** Extends [ADR 0001](0001-bitemporal-store.md) with a
fourth ontology layer and a write discipline.

## Context

Kaiju is driven from a browser. The owner runs two agent CLIs — Claude Code and
the Antigravity CLI — and wanted both to drive Kaiju directly, doing *"whatever
a human would be able to do, and more"*.

That is not a wrapper problem. Kaiju's value is concentrated in things a wrapper
would quietly strip: the scan's FDR verdict, the basis year on a coefficient,
the refusal to publish a numeric propagation lag, the difference between what
the owner believes and what a model inferred. An interface that hands those to a
language model without structure produces confident, well-formatted,
unfalsifiable output — the exact thing the whole system exists to prevent.

Three properties of the existing system constrained every choice:

1. **The scan is a pure function of `(store, as_of)`**. Anything
   the agent surface adds must not introduce wall-clock state.
2. **`kaiju_meta.duckdb` is a single-writer file.** `canvas.connect()` runs
   `CREATE TABLE IF NOT EXISTS`, so it needs a write handle. The UI survives
   today only because it connects and closes per request — a race, not a design.
3. **`tools/check_ui.py` once retired 2,032 live series** by driving the upkeep
   screen and accepting a `confirm()`. Recovered only because retirement is
   reversible. The comment left in `server.py` says it exactly: *"A dialog is
   not a safeguard: anything that can click can accept one."*

## Decision

### Topology — mounted, with a dumb bridge in front

The MCP server runs **inside `kaiju.server` at `/mcp`**, so tools call
`read.py`, `ontology.py` and `anomaly.py` in-process and nothing but the server
ever holds `kaiju_meta.duckdb`. A separate process reading the store directly
would have re-opened ADR 0001's lock hole on the file that holds every asserted
edge.

`tools/kaiju_bridge.py` sits in front as a stdio relay: check the port, start
the server if it is down, forward JSON-RPC, write the reply. It knows no tool
name, no endpoint, no schema. Its spawn surface is exactly one hardcoded command
and no argument ever comes from an agent.

The app is mounted with `json_response=True`, so replies are plain JSON rather
than an event stream. That removes the SSE-framing risk in the bridge instead of
testing around it.

**Cost accepted:** the `mcp` SDK adds 17 packages to Kaiju's venv, the
venv the nightly snapshotter runs in. Resolution and behaviour verified on
Python 3.14.3 before the decision.

**Cold start is ~24s** — the server imports numpy, scipy, statsmodels,
scikit-learn and Perspective before it binds. Warm calls are instant, and the
server stays up once started, so this is a once-per-boot cost. A client with a
startup timeout below 30s needs it raised.

### The fourth layer

`LAYERS = ("derived", "fitted", "asserted", "suggested")`.

The `asserted` layer means one thing: a person who runs a book staked their name
on it, permanently. A design decision's disagreement finding reads *"the input-output
table says strong, but **you** said weak"*, and the same sentence with a language
model in it is not the same evidence. So agent claims get their own layer.

A `suggested` edge **is** walked by `propagate` — the Netherlands has no `P1`
row, so no `derived` edge will ever exist there, and a layer that could not be
traversed would have nothing to say about exactly the economies the I-O table
cannot reach. It is ranked last, and the safeguard is the *position* of the term
in the sort key rather than the size of the number:

```python
key = (0 if has_supply else 1,
       1 if p["has_suggested"] else 0,     # <- before -weakest
       -(p["weakest"] or 0), p["depth"])
```

Because `has_suggested` is consulted before `-weakest`, a coefficient an agent
invented can only reorder suggested routes among themselves.

**Verified, not assumed:** a suggested edge cannot move the home screen.
`profile.reach_map` reads `series_link`; `declared_nodes` mints node ids from the
owner's declared codes. Neither touches `edge_layer`.

### Writes are two-key

No tool on the agent surface can change the store. Mutating tools describe an
intended write into `kaiju/pending.py`; the cockpit's `agents` screen applies or
bins it. The screen shows the **sample** beside the count, because a count is
what makes a sweep look reasonable and the sample is what makes it look wrong.

The line is drawn by the cost of binning, not by size or kind:

| direct | queued |
|---|---|
| `suggested` edge — its own layer is already quarantine | retire / restore / category sweep |
| canvas create & edit — additive, and the agent's only scratchpad | assert / retract / promote |
| | vault publish |

Vault publish queues because `vault._safe_path` confines *where* Kaiju writes,
not *whether*. A markdown file in `<vault>/Kaiju/` is outside Kaiju's
rewind and outside its undo.

### SQL, in a sandbox DuckDB latches shut

The owner chose unrestricted read-only SQL over curated tools. Two mechanisms,
both tested against DuckDB 1.5.5:

```sql
SET allowed_directories=['<kaiju-data>'];
SET enable_external_access=false;    -- one way
```

Escapes are refused by DuckDB itself: *"Cannot enable external access while
database is running"*, *"Cannot change allowed_directories when
enable_external_access is disabled"*. This is needed because **a plain `SELECT`
can read any file on the machine** — `read_json` is a `SELECT`, and
`kaiju.local.json` holds four API keys in exactly that shape.

`con.extract_statements()` types the text; exactly one statement, and it must be
`SELECT`. **`ATTACH` is the load-bearing rejection** — it would let the process
take the ingest lock and stop the nightly run.

`obs` is a vintage-correct view bound to the session's `as_of`; `obs_flat` and
`obs_rev` remain reachable and return a `vintage_warning` derived from the
parsed statement, so a CTE or an alias cannot hide the bypass.

### Rewind is a session mode

A design decision made rewind an explicit whole-app state so a reader cannot
half-rewind without noticing. A per-call `as_of` argument is the per-chart
control that decision rejected. `kaiju_rewind` sets it for the connection, keyed
on the protocol's `mcp-session-id`, and every payload carries `REWOUND`.

### Identity

`clientInfo` from the handshake, plus a self-reported model, labelled as
self-reported: `"claude-code 2.1 (self-reported: claude-opus-5)"`. Same
discipline as `credibility.py` — record what you were told, never adjudicate.

### Response shape

Byte-for-byte passthrough of the cockpit's JSON. Zero drift between the two
surfaces, at a measured cost of ~3.9k tokens for a 20-tile scan. `limit` stays
at 60. Because the epistemic state rides inside the payload rather than in a
lede, the **tool descriptions carry the obligation** to state `fdr_significant`,
and `kaiju_guide` states it again.

## Consequences

- 39 tools. Everything the cockpit can read, plus `kaiju_query`,
  `kaiju_observations` (dated values — a genuine gap; `/api/spark` returns bare
  floats with no dates and `/api/slice.arrow` returns binary), and
  `kaiju_api(path)` as a **GET-only** escape hatch so a new endpoint is usable
  the same day without an MCP change and the queue cannot be routed around.
- `tools/check_mcp.py` holds an allowlist and **refuses itself** if it ever
  tries to call a write tool. Queue behaviour is proved in
  `tests/test_pending_queue.py` against a temporary store instead.
- Agent opens are logged to `agent_open` and kept out of `learned_scores()`, so
  one unattended sweep cannot reshape the home screen for a 45-day half-life.
  They surface as a promotion proposal — the nearest thing yet to the feedback
  signal a design decision says is missing.

## What testing found that reading did not

- **`clientInfo` is `client_info` in the SDK.** Reading the wire spelling
  returned `None`, so every write was about to be recorded as "an unidentified
  client" while the payload looked perfectly well-formed. A blank that reads as
  an answer.
- **The sandbox tests skipped themselves.** A module-level `skipif` on
  `read.CATALOG` is evaluated during collection, after another test module has
  redirected the data root — thirteen assertions silently not running while the
  suite reported green (the design's failure, by a new route). The first fix
  was also wrong: `from tests import conftest` loads a *second* copy whose
  snapshot is taken after the pollution. The pristine paths now live in
  `tests/_tmproot.py`, which nothing can redirect without importing first.
- **`last` is a reserved word in DuckDB**, which is why `agent_open` aggregates
  alias to `last_at`.

## Running it

```
python -m kaiju.server            # the cockpit AND /mcp
python tools/check_mcp.py         # 26 assertions over the agent surface
python tools/check_ui.py          # 3 more, on the agents screen
python -m pytest tests/ -q        # 70 tests
```

Registered in both clients as stdio against `tools/kaiju_bridge.py`:
`~/.claude.json` and `~/.gemini/antigravity-cli/mcp_config.json`.
