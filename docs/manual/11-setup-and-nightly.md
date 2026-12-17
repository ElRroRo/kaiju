# Setup and the nightly jobs

## Setup (`/setup`)

A new install opens here. Everything is saved in one settings file on this computer, readable by your user only.

The line at the top says which case you are in: **First run** (nothing held yet), **Settings saved**, or, for an install from before the source switches existed, that every source is being fetched until you save once.

1. **Where Kaiju keeps its store.** A folder; about 3 GB for the numbers on one full install, and far more (23 GB there) if company filing text is added. After changing it, restart Kaiju.
2. **Which sources to download.** One switch per source, with its size and home page. Sources whose terms restrict what a tool may do with their data start **switched off**, with their terms quoted and a link to read them in full. Switch them on only if your use fits those terms.
3. **Keys and contact.** Some sources need a free key (FRED, EIA, USDA QuickStats, the Turkish central bank's EVDS, Global Fishing Watch; NASA FIRMS works without one for the last seven days only). Each has a link to get one. Keys are never shown back, only "saved". SEC refuses automated requests that do not name a contact, so the three SEC sources wait until one is given. The **notes folder** is where published canvases go; it is optional.
4. **Kaiju's filing readers.** Where the two small models that read a day's 8-Ks run: **This computer (default)** or **Off**. Until you choose otherwise they run on this computer, and the first download installs them.
   - *This computer* (the default): the panel shows the graphics card it found (an NVIDIA card is used if there is one; without one they run on the processor, and a new day takes minutes to read, once). The first download installs them as its last row; **Install the readers on this computer** does the same on its own (to retry). It makes a separate Python environment for them, with PyTorch (gigabytes), and downloads both models (about 0.8 GB each); nothing goes into Kaiju's own environment. On a card under 8 GB they take turns, one model at a time.
   - *Off*: nothing runs; see **Read in part** on the date page.
5. **Connect an agent.** The line to paste for Claude Code, Claude Desktop or the Gemini CLI.
6. **First download.** Each switched-on source's full history, one source at a time, then the entity graph, then (when they run on this computer and are not here yet) Kaiju's filing readers, with each row showing *waiting*, *downloading*, the count when done, *skipped: needs a key* or *failed* (hover for why). Closing the page does not stop it. Revision history starts that day: from then on every restated number is kept beside the one it replaced.

## The nightly jobs

| Job | When | What it does |
|---|---|---|
| **snapshot** | 19:00 every day, and a few minutes after login | Fetches every switched-on source. |
| **remote** | 19:15 | Fetches the few sources that refuse requests from this machine through a short-lived cloud machine. |
| **capture** | 19:30 | Fetches the day's filings and releases and builds the day's lines. |
| **quarters** | 20:15 | Rebuilds the current quarter page. |
| **finviz** | 17:30 New York time, weekdays | Reads Finviz's industry table after the close, if Finviz is switched on, and refreshes the list of listed companies. |
| **refit** | Sundays 21:00 | Re-estimates the measured links and the spillover table. |
| **backup** | Mondays 12:00 | A verified copy elsewhere, if set up. |

The jobs that fetch or re-estimate make a verified copy of the store first, unless one was made in the last two hours.

## Clean and not clean

The date page's footer says whether the last night was **clean**.

- A failure on the source's side (its server returned an error, timed out or refused) is an **outage**. It is listed but does not spoil a night: Kaiju fetches what it missed when the source is back.
- Anything else (a failure that might be Kaiju's own, a job that did not run, a backup that is too old) makes the night **not clean**.
- A source that fails is retried once after a minute. If it fails again it is marked *retrying*, and counted as failed only after three nights in a row.
- A source that answered with nothing new is **unchanged**, not failed, as long as it says why (a prediction market whose questions have all resolved, say).
