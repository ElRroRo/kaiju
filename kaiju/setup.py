"""The first-run setup screen's back end (release list E4; design accepted 2026-11-01, accepted-kaiju-v1/setup.html).

What it reads and writes:
  state()      the sources a user can switch, with their terms, which keys are saved (never the keys), the folders,
               the MCP config for the user's agent client, and the first download's progress.
  save(...)    merges choices into kaiju.local.json (settings.save: atomic, mode 600).
  start()      the first download: every switched-on source that is ready, one at a time, each as Kaiju's own
               `python -m kaiju.snapshot --backfill --only <source>`, so progress is per source and real.

Nothing here is a second download path: a source downloads exactly as it does every night. Pure ASCII.
"""

import json
import os
import re
import subprocess
import sys
import threading
import time

from . import settings, source_terms

ROOT = __import__("kaiju.paths", fromlist=["home"]).home()      # where tools/ is (checkout or share/kaiju-macro)

# The keys a source needs, and where a user gets one free. `optional`: the source still runs without it.
KEYS = {
    "fred": {"key": "fred", "label": "FRED", "url": "https://fredaccount.stlouisfed.org/apikeys"},
    "eia": {"key": "eia", "label": "EIA", "url": "https://www.eia.gov/opendata/register.php"},
    "usda": {"key": "quickstats", "label": "USDA QuickStats", "url": "https://quickstats.nass.usda.gov/api"},
    "tcmb": {"key": "tcmb", "label": "EVDS", "url": "https://evds3.tcmb.gov.tr"},
    "firms": {"key": "firms", "label": "NASA FIRMS map", "url": "https://firms.modaps.eosdis.nasa.gov/api/map_key/",
              "optional": "without it, the last seven days only"},
    "gfw": {"key": "gfw", "label": "Global Fishing Watch", "url": "https://globalfishingwatch.org/our-apis/tokens"},
}

# Series per source on one full install (the owner's, 8 December 2026), so a new user sees what each source brings
# before anything is downloaded. A count, not a promise: sources add and end series.
_COUNTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "setup_counts.json")


def _counts():
    try:
        with open(_COUNTS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"measured": None, "series": {}}


def _sources():
    from . import adapters, registry
    adapters.load_all()
    counts = _counts()["series"]
    out = []
    for sid in sorted(adapters.ADAPTERS):
        reg = registry.SOURCES.get(sid, {})
        terms = source_terms.entry(sid) or {}
        k = KEYS.get(sid)
        row = {"id": sid, "name": terms.get("name") or reg.get("name") or sid, "home": reg.get("home"),
               "series": counts.get(sid), "on": settings.source_enabled(sid) if os.path.exists(settings.PATH)
               else sid not in source_terms.DEFAULT_OFF, "default_on": sid not in source_terms.DEFAULT_OFF}
        if sid in source_terms.DEFAULT_OFF:
            row["terms_quote"] = terms.get("terms_quote")
            row["terms_url"] = terms.get("terms_url")
        elif terms.get("tier") == "B":
            # Personal, research or non-commercial terms: on by default, and named, because Kaiju's own licence
            # allows commercial use (selling analysis) that these terms may not (licence decision, 2026-12-10).
            row["licence"] = terms.get("licence")
            row["terms_url"] = terms.get("terms_url")
        if k:
            row["key"] = {"label": k["label"], "url": k["url"], "saved": bool(settings.keys().get(k["key"])),
                          "optional": k.get("optional")}
        out.append(row)
    for row in out:
        if row["id"] in SEC_SOURCES:
            row["needs_contact"] = True
    # the big sources first, so the list reads as what Kaiju will hold
    out = sorted(out, key=lambda r: (-(r["series"] or 0), r["name"].lower()))
    on = settings.source_enabled(STATEMENTS["id"]) if os.path.exists(settings.PATH) else True
    out.append(dict(STATEMENTS, on=on, default_on=True, needs_contact=True))
    return out


# SEC answers automated requests only when they name a contact (its fair-access
# policy): without one every request gets 403. Measured 2026-12-08.
SEC_SOURCES = {"sec_ftd", "sec_13f", "sec_fsds"}

# Not a series source: SEC's quarterly financial statement data sets, which the
# company cohorts read (kaiju/fsds.py). Sizes measured 2026-12-08: 60-125 MB per
# quarter, about 18 s each, about 1.2 MB kept.
STATEMENTS = {"id": "sec_fsds", "name": "SEC company statements, for the industry cohorts",
              "home": "sec.gov", "series": None, "kind": "statements",
              "size": "about 6 GB downloaded once, about 100 MB kept, 2009 onwards"}


def ready(row):
    """A switched-on source downloads unless it needs a key that is not saved."""
    k = row.get("key")
    if row.get("needs_contact") and not settings.contact():
        return False
    return row["on"] and (not k or k["saved"] or bool(k.get("optional")))


def mcp_config():
    py, bridge = sys.executable, os.path.join(ROOT, "tools", "kaiju_bridge.py")
    block = {"mcpServers": {"kaiju": {"command": py, "args": [bridge]}}}
    return {"code": "claude mcp add kaiju -- %s %s" % (py, bridge),
            "desktop": "// Claude Desktop: Settings > Developer > Edit config, then merge this block:\n" + json.dumps(block, indent=2),
            "gemini": "// Gemini CLI: merge into ~/.gemini/settings.json:\n" + json.dumps(block, indent=2)}


def chosen_dir():
    """The store folder the settings file names (the setup screen writes it); the running one when it names none."""
    from . import store
    v = settings.load().get("data_dir")
    return os.path.expanduser(v) if v else store.ROOT


def needed():
    """True when this machine has never been set up: no settings file and no store."""
    from . import store
    return not os.path.exists(settings.PATH) and not os.path.exists(store.SYNC_DB)


def state():
    from . import store
    s = settings.load()
    rows = _sources()
    return {"settings_file": settings.PATH, "data_dir": chosen_dir(), "data_dir_running": store.ROOT,
            "contact": s.get("contact") or "", "notes_dir": s.get("notes_dir") or "",
            "configured": settings.sources_block_present(), "sources": rows,
            # a store with data but no source switches is an install from before v0.8, not a first run
            "store_has_data": os.path.exists(store.SYNC_DB),
            "counts_measured": _counts()["measured"], "mcp": mcp_config(), "download": _RUN.view(),
            "readers": _readers_state()}


def _readers_state():
    from . import readers_setup
    try:
        return readers_setup.state()
    except Exception as e:          # the rest of the screen still works
        return {"error": "%s: %s" % (type(e).__name__, e)}


def save(body):
    """Accepts {data_dir, contact, notes_dir, keys: {source_id: value}, sources: {source_id: bool}, readers: {mode}}.
    Keys are named by source here and stored under the name the adapter asks for."""
    changes = {}
    if "readers" in body:
        r = body["readers"] or {}
        changes["readers"] = {k: r[k] for k in ("mode", "device") if k in r}
    for f in ("data_dir", "contact", "notes_dir"):
        if f in body:
            changes[f] = (body[f] or "").strip()
    if "keys" in body:
        changes["keys"] = {KEYS[sid]["key"]: v for sid, v in (body["keys"] or {}).items() if sid in KEYS}
    if "sources" in body:
        from . import adapters
        adapters.load_all()
        changes["sources"] = {sid: bool(v) for sid, v in (body["sources"] or {}).items() if sid in adapters.ADAPTERS}
    elif not settings.sources_block_present():
        # the first save writes the full set of switches, so this install is no longer read as pre-v0.8
        changes["sources"] = {r["id"]: r["on"] for r in _sources()}
    settings.save(changes)
    if "readers" in changes:            # after the write, so a page read meanwhile cannot cache the old mode
        try:
            from . import preload
            preload.clear_checkpoint_cache()
        except Exception:
            pass
    return state()


class _Run:
    """The first download: one source at a time, in a thread of the server, state mirrored to a file so a reload
    (or a restart) shows where it got to."""

    def __init__(self):
        self.lock = threading.Lock()
        self.thread = None
        self.data = None

    def _path(self):
        from . import store
        return os.path.join(store.ROOT, "logs", "first-download.json")

    def view(self):
        with self.lock:
            if self.data is None:
                try:
                    with open(self._path(), encoding="utf-8") as f:
                        self.data = json.load(f)
                    if self.data.get("state") == "running" and not (self.thread and self.thread.is_alive()):
                        self.data["state"] = "interrupted"
                except (OSError, ValueError):
                    return None
            return json.loads(json.dumps(self.data))

    def _write(self):
        os.makedirs(os.path.dirname(self._path()), exist_ok=True)
        with open(self._path(), "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1)

    def start(self, runner=None):
        from . import store
        if self.thread and self.thread.is_alive():
            return self.view()
        if os.path.normpath(chosen_dir()) != os.path.normpath(store.ROOT):
            raise RuntimeError("The store folder was changed to %s, but Kaiju is running on %s. Restart Kaiju "
                               "(stop it, then start it again) and press Start again." % (chosen_dir(), store.ROOT))
        todo = [r for r in _sources() if ready(r)]
        with self.lock:
            self.data = {"state": "running", "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                         "sources": [{"id": r["id"], "name": r["name"], "state": "waiting"} for r in todo]}
            if runner is None:
                # The graph is built from what was downloaded, so it comes last (see `_build_graph`).
                self.data["sources"].append({"id": GRAPH["id"], "name": GRAPH["name"], "state": "waiting"})
                # The readers run on this computer by default: a new install gets them here, not as a later chore.
                if _readers_wanted():
                    self.data["sources"].append({"id": READERS["id"], "name": READERS["name"], "state": "waiting"})
            self._write()
        self.thread = threading.Thread(target=self._go, args=(runner or _snapshot_one,), daemon=True)
        self.thread.start()
        return self.view()

    def _go(self, runner):
        for i in range(len(self.data["sources"])):
            with self.lock:
                row = self.data["sources"][i]
                row["state"] = "downloading"
                self._write()
            t0 = time.time()
            try:
                result = runner(row["id"])
            except Exception as e:            # a source that cannot even start is reported, the rest go on
                result = {"state": "failed", "why": "%s: %s" % (type(e).__name__, e)}
            with self.lock:
                row.update(result)
                row["seconds"] = round(time.time() - t0)
                self._write()
        with self.lock:
            self.data["state"] = "done"
            self.data["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            self._write()


_RUN = _Run()
_TOUCHED = re.compile(r"^series touched\s*:\s*(\d+)", re.M)


GRAPH = {"id": "graph", "name": "Entity graph and estimates"}
READERS = {"id": "readers", "name": "Kaiju's filing readers (PyTorch and two models)"}


def _readers_wanted():
    """True when the readers are to run on this computer and are not installed yet."""
    from . import readers, readers_setup
    if readers.mode() != "local":
        return False
    if readers_setup.hardware().get("supported") is False:
        return False
    return not (readers.local_python() and all(readers.models_present().values()))


def _install_readers():
    """Setup's own readers install (kaiju.readers_setup), run to its end inside the first download, so the readers
    step on the page shows the same progress."""
    from . import readers_setup
    readers_setup.prepare()
    t = readers_setup._RUN.thread
    if t is not None:
        t.join()
    v = readers_setup._RUN.view() or {}
    if v.get("state") == "done":
        return {"state": "done"}
    why = next((s.get("why") for s in v.get("steps", ()) if s.get("state") == "failed"), None)
    return {"state": "failed", "why": "the readers did not install (%s); try again from the readers step"
            % (why or "see logs/readers-setup.log")}


def _build_graph():
    """The weekly refit, run once now: Entities, the map, the supply edges and the spillover need it, and a new
    install would otherwise wait for its first Sunday."""
    from . import store
    env = dict(os.environ, KAIJU_DATA=store.ROOT)
    log = os.path.join(store.ROOT, "logs", "first-download.log")
    p = subprocess.run([sys.executable, "-u", "-m", "kaiju.refit"], cwd=ROOT, env=env, capture_output=True, text=True,
                       timeout=6 * 3600)
    with open(log, "a", encoding="utf-8") as f:
        f.write("\n===== graph %s (exit %d) =====\n%s%s" % (time.strftime("%Y-%m-%dT%H:%M:%S"), p.returncode,
                                                            p.stdout, p.stderr))
    return parse_refit(p.stdout, p.returncode)


def parse_refit(stdout, returncode):
    """The refit's own list of failed stages. The graph stage is what Entities and the map need; the estimates after
    it often cannot run on a store of a few sources (no shock series, no long shared window), which is not an error
    of the install, so they are named in a note on a finished row."""
    failed = []
    if "\nfailed stages:" in (stdout or ""):
        failed = [l.strip() for l in stdout.split("\nfailed stages:", 1)[1].splitlines() if l.startswith("  ")]
    if returncode and not failed:
        return {"state": "failed", "why": "the refit stopped (exit %d); see logs/first-download.log" % returncode}
    if any(f.startswith("graph:") for f in failed):
        return {"state": "failed", "why": failed[0][:300] + "; it is retried on Sunday"}
    out = {"state": "done"}
    if failed:
        out["why"] = ("Not enough data yet for: " + "; ".join(failed) + ". These run again every Sunday, as more "
                      "sources are downloaded.")[:600]
    return out


def _snapshot_one(source_id):
    from . import store
    if source_id == GRAPH["id"]:
        return _build_graph()
    if source_id == READERS["id"]:
        return _install_readers()
    env = dict(os.environ, KAIJU_DATA=store.ROOT)
    log = os.path.join(store.ROOT, "logs", "first-download.log")
    cmd = ([sys.executable, "-u", "-m", "kaiju.fsds"] if source_id == STATEMENTS["id"] else
           [sys.executable, "-u", "-m", "kaiju.snapshot", "--backfill", "--only", source_id])
    p = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=6 * 3600)
    with open(log, "a", encoding="utf-8") as f:
        f.write("\n===== %s %s (exit %d) =====\n%s%s" % (source_id, time.strftime("%Y-%m-%dT%H:%M:%S"), p.returncode,
                                                         p.stdout, p.stderr))
    if source_id == STATEMENTS["id"]:
        return parse_statements(p.stdout, p.stderr, p.returncode)
    return parse(p.stdout, p.returncode, source_id)


_FSDS_DONE = re.compile(r"^fetched (\d+), failed (\d+), held (\d+)", re.M)


def parse_statements(stdout, stderr, returncode):
    """The statement download's last line: `fetched N, failed M, held H` (quarters)."""
    m = _FSDS_DONE.search(stdout or "")
    if not m:
        why = (stderr or "").strip().splitlines()[-1:] or ["the download stopped (exit %d); see logs/first-download.log"
                                                           % returncode]
        return {"state": "failed", "quarters": 0, "why": why[0][:300]}
    fetched, failed, held = (int(x) for x in m.groups())
    if failed and not held:
        return {"state": "failed", "quarters": 0, "why": "%d quarters failed; see logs/first-download.log" % failed}
    out = {"state": "done", "quarters": held}
    if failed:
        out["why"] = "%d quarters failed and will be fetched next time; see logs/first-download.log" % failed
    return out


def parse(stdout, returncode, source_id):
    """One source's download, read from the snapshot report: done with a series count, skipped (a key), or failed."""
    m = _TOUCHED.search(stdout or "")
    n = int(m.group(1)) if m else 0
    sections = re.split(r"\n(?=[A-Z]+ \(\d+\) - )", stdout or "")
    def lines(head):
        for s in sections:
            if s.startswith(head):
                return [l.strip() for l in s.splitlines()[1:] if l.strip().startswith(source_id)]
        return []
    errs, skipped = lines("ERRORS"), lines("SKIPPED")
    if errs or (returncode and not n):
        why = (errs[0][len(source_id):].strip() if errs else "the download stopped (exit %d); see logs/first-download.log"
               % returncode)
        return {"state": "failed", "series": n, "why": why}
    if skipped and not n:
        return {"state": "skipped", "series": 0, "why": skipped[0][len(source_id):].strip()}
    return {"state": "done", "series": n}


def start():
    return _RUN.start()
