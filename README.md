# Kaiju

Kaiju is a research system that runs on your own computer. It keeps two things side by side:

- **Numbers.** About 22,800 economic and market series from 65 public sources: central banks, statistics
  offices, exchanges, futures and currency prices, shipping, energy, prediction markets and more. Every number is
  kept with the date it was published, and every later revision is kept beside it instead of written over it, so
  Kaiju can show the world as it looked on any past day.
- **Text.** Company filings to the SEC (above all the 8-K, filed within four business days of a material event) and
  official releases: the Federal Reserve, the Treasury, the FDIC, the Justice Department, the FDA, the Federal
  Register, signed laws and others.

The screens answer two questions. The text side asks *what happened on a day, and was any of it unusual?* The
numbers side asks *what moved that should not have, and where does it travel?*

[![The date page on 13 March 2023, the Monday after Silicon Valley Bank failed](https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/date-day.jpg)](https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/date-day.jpg)

*The date page on 13 March 2023, the Monday after Silicon Valley Bank failed: the ten things worth reading on the
left, a graph linking each to the industries that filed it and their funds, and the markets that moved on the right.*

| Screen | What it is for |
|---|---|
| **Date** | One day: the ten things worth reading, a graph that links them, what moved in the markets, and the same day across neighbouring days and over months. The front door. |
| **Quarter** | Three months at once: bursts of filings, rare filings, notices far above or below earlier years. |
| **Today** | An anomaly scan over every number Kaiju holds, with a false-discovery-rate control. |
| **Explore** | The catalogue, and a chart you build by dragging series onto it. |
| **Entities** | One economy or sector: who it buys from and sells to, the measured channels in and out, every series about it. |
| **Spillover** | Which economies' surprises help predict the others'. |
| **Canvases** | Your written theses, each tied to the series it rests on and re-checked against new data. |
| **Upkeep** | Late releases, series that look discontinued, and what you have retired. |
| **Agents** | What connected AI agents asked to change, suggested or read. Nothing they ask for happens until you apply it. |
| **Manual** | Every screen, panel, number and button explained, with a glossary. Press `/` to search it. |

## A look around

<table>
<tr>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/date-across.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/date-across.jpg" alt="Across days"></a><br><b>Across days:</b> the same day among its neighbours: nine weekdays, joined where the same companies, filings or wording carry on.</td>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/date-months.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/date-months.jpg" alt="Over months"></a><br><b>Over months:</b> how one wording (“silicon valley bank”) built up week by week, with the firms saying it for the first time.</td>
</tr>
<tr>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/date-map.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/date-map.jpg" alt="Whole map"></a><br><b>Whole map:</b> where the day’s filers sit on the US supply chain, with each country’s largest market move below.</td>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/quarter.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/quarter.jpg" alt="Quarter"></a><br><b>Quarter:</b> 2025 Q2: bursts of filings that passed the false-alarm control, drawn against the S&amp;P 500 and an industry fund.</td>
</tr>
<tr>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/today.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/today.jpg" alt="Today"></a><br><b>Today:</b> the anomaly scan. Here nothing cleared the false-discovery bar, and the screen says so before listing the largest moves.</td>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/series.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/series.jpg" alt="A series’ case file"></a><br><b>A series’ case file:</b> the whole history, how often the source revises, an earlier period with the same shape, and where a move would travel.</td>
</tr>
<tr>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/explore.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/explore.jpg" alt="Explore"></a><br><b>Explore:</b> the whole catalogue, narrowed by source; drag series onto the chart to compare them side by side.</td>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/entities.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/entities.jpg" alt="Entities"></a><br><b>Entities:</b> the United States: whom it buys from and sells to, the measured channels in and out, and every series about it.</td>
</tr>
<tr>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/spillover.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/spillover.jpg" alt="Spillover"></a><br><b>Spillover:</b> which economies’ surprises help forecast the others’ (Diebold–Yilmaz connectedness). Forecastability, not proof of cause.</td>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/upkeep.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/upkeep.jpg" alt="Upkeep"></a><br><b>Upkeep:</b> late releases, series that look discontinued, and what you retired. Nothing is ever deleted.</td>
</tr>
<tr>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/agents.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/agents.jpg" alt="Agents"></a><br><b>Agents:</b> what connected AI agents asked to change, shown with an illustrative queue. Nothing happens until you apply it.</td>
<td width="50%" valign="top"><a href="https://github.com/ElRroRo/kaiju/blob/main/docs/paper/figures/screens/setup.jpg"><img src="https://github.com/ElRroRo/kaiju/raw/main/docs/paper/figures/screens/setup.jpg" alt="Setup"></a><br><b>Setup:</b> the first run: pick your sources. Each says where it comes from and whether it needs a free key.</td>
</tr>
</table>

Every screen is explained, panel by panel, in the built-in manual.

## What it is, and what it is not

Kaiju is a reading aid. On test days it had not seen, the date page's ten lines named the day's main event on 21 of
54 days, and about one quiet day in nine raised an alarm. It puts a day's official acts and rare filings in order;
it does not reliably say what happened. The methodology paper in `docs/paper` reports every test, including the
ones that failed.

## Install

You need about 3 GB of disk for the store and an internet connection for the nightly downloads. Kaiju listens only
on your own computer (`127.0.0.1`).

| System | Start Kaiju |
|---|---|
| Linux | `./start.sh` in a terminal |
| macOS | double-click `start.command`, or `./start.sh` in a terminal |
| Windows | double-click `start.bat` |

The first start installs [uv](https://docs.astral.sh/uv/), Python 3.13 and the packages into `.venv` in this folder
(a few minutes), then opens <http://localhost:8791> in your browser. Later starts take seconds. `KAIJU_PORT` changes
the port; `KAIJU_NO_BROWSER=1` starts without opening a browser.

From PyPI instead, with Python 3.12 or later: `pip install "kaiju-macro[markets]"`, then `kaiju` starts it. A PyPI
install keeps its settings in your user config folder (`~/.config/kaiju/` on Linux, `~/Library/Application
Support/kaiju/` on macOS, `%APPDATA%\kaiju\` on Windows). By hand from this folder: `pip install -e ".[markets]"`, then
`python -m kaiju.server`.

## First run

A new install opens the **Setup** screen. Everything you set there is saved in one file on this computer:
`kaiju.local.json` in this folder (in your user config folder for a PyPI install), or the path in `KAIJU_SETTINGS`. On
Linux and macOS only your user can read it; on Windows it takes the folder's own permissions.

- **Where the store lives.** By default `~/kaiju-data`.
- **A contact for the SEC.** The SEC refuses automated requests that do not name a contact, so the SEC sources
  wait until one is saved.
- **Free keys.** FRED, the EIA, USDA QuickStats, the Turkish central bank (EVDS), Global Fishing Watch and NASA
  FIRMS each need a free key; each field links to the page where you get it. A source without its key is skipped,
  not failed (FIRMS still fetches the last seven days without one).
- **Sources.** Ten sources start switched off, because their terms limit what a tool may do with their data:
  FRED, Yahoo Finance, Finviz, Cboe, FINRA's short-sale volume, Coinbase, Blockchain.com, Kalshi, Polymarket and
  the World Uncertainty Index. Setup quotes each one's terms; read them before switching it on.
- **The first download**, one source at a time, with progress per source. Closing the page does not stop it.

## Nightly jobs

Kaiju keeps history by fetching it every day; a day that is not fetched is lost for the sources that do not keep
their own history.

Install them with the Python in `.venv`, which the scheduler writes into every job:

```
.venv/bin/python tools/schedule.py install          # Linux (systemd) and macOS (launchd)
.venv\Scripts\python.exe tools\schedule.py install  # Windows (Task Scheduler)
```

`status` and `remove` in place of `install` show the jobs or take them out; `-m kaiju.jobs list`, with the same Python, says what each
does. After a PyPI install the same commands are `kaiju schedule install|status|remove` and `kaiju jobs list`.

| Job | When (local time) | What it does |
|---|---|---|
| snapshot | daily 19:00, and soon after login | the daily download |
| capture | daily 19:30, and soon after login | filings and releases for the date page; catches up 14 days |
| quarters | daily 20:15 | refreshes the quarter pages |
| preload | daily 20:45 | precomputes the slower views, so the last ten days and the first entities open at once |
| finviz | weekdays 17:30 New York time | the listed-company list, and Finviz's tables when Finviz is switched on |
| refit | Sundays 21:00 | re-estimates the measured channels and spillover |
| backup | Mondays 12:00 | a verified copy to the [rclone](https://rclone.org) remote named in `backup_remote` in the settings file; nothing without one |

One more job is installed only where a setting asks for it: `remote` fetches the sources this computer cannot
reach on Google Colab (`colab_route`, Linux and macOS). A job missed while the computer was off runs once when it
is next on. Logs are in `<store>/logs`.

## Agents

Kaiju is also an MCP server, at `http://127.0.0.1:8791/mcp`. The Setup screen gives the line to paste for Claude
Code, Claude Desktop and the Gemini CLI. An agent can read everything and rewind to a past date. It can write only
its own canvases and suggested links, both labelled as its own; every other change (retiring a series, asserting a
link, publishing a note) is queued for you on the Agents screen. The manual's chapter *Kaiju's tools for agents*
lists every tool.

## The filing readers

Two small models read a day's 8-Ks on the date page: Kaiju's own
[kaiju-distill-1](https://huggingface.co/RoRoJon/kaiju-distill-1) puts the filings in order of how serious they read,
and Laya's published `typed-decisions` checkpoint decides whether a few companies saying the same new thing deserve a
line. They run on your computer unless you switch them off in Setup's **Kaiju's filing readers** step:

- **This computer (the default).** The first download installs them in their own Python environment (PyTorch is a
  few GB; the two models about 0.8 GB each). An NVIDIA card is used if there is one; on a card under 8 GB the models
  take turns. Without one they run on the processor, and a new day takes minutes to read.
- **Off.** Kaiju works without them; days are ordered by item codes alone, and the date page says so.

Each day's reading is kept, so a day is read once.

## Your data

Kaiju stores what it downloads on your computer and sends nothing anywhere except the requests to the sources you
switched on and, if you set `backup_remote`, the weekly backup to your own rclone remote. The sources' own terms govern what you may do with their data; Kaiju does not relicense it.

## Development

```
pip install -e ".[markets,dev]"      # the test tools (pytest, Playwright)
python -m playwright install chromium # once, for the screen check
python -m pytest -q                  # the test suite; no network, no store needed
python tools/check_ui.py             # every screen renders and loads nothing from another server
python tools/check_mcp.py            # the agent surface
```

The design records are in `docs/adr`. Every screen's behaviour is described in `docs/manual`, which is also what the
Manual screen shows.

## Licence

Kaiju is free, and it stays free. The licence is Apache-2.0 with one condition, "Kaiju stays free" (see `LICENSE`).
In plain terms, not as a substitute for the text:

- **You may** use Kaiju for anything, change it and keep your changes to yourself, sell the analysis, research or
  advice you make with it, offer it free inside a product of yours (a bank's client terminal, say, even a paid one),
  and run it free of charge for anyone, as a public service included.
- **You may not** charge anyone for Kaiju itself or for access to it, changed or not: no paid copies, hosted
  service, subscription, tier or add-on.
- **Whoever gets Kaiju through you** must be told that it is free, who made it, and where to get it:
  <https://github.com/ElRroRo/kaiju>.

Because of the condition, Kaiju is source-available rather than open source in the Open Source Initiative's sense.
The data Kaiju fetches belongs to its publishers and comes under their terms; check them before you sell analysis
built on a given source.

Kaiju's reader model ([kaiju-distill-1](https://huggingface.co/RoRoJon/kaiju-distill-1)) is a separate work under
MIT, with Laya's Apache-2.0 notice; Laya's `typed-decisions` checkpoint is its makers' work under Apache-2.0.
