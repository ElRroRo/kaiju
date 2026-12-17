"""The weekly refit: re-estimate everything that is fitted rather than ingested.

**Why this is separate from the nightly snapshot.** Ingest accumulates history
that cannot be bought later, so it must run every night and must finish; a
refit re-derives from history already held, so a missed one costs nothing but
freshness. Putting a forty-minute estimate inside a window that has to finish
would be trading the irreplaceable thing for the replaceable one.

**Why it exists at all.** Before it, `tools/build_profiles.py`,
`tools/promote_relationships.py`, `tools/build_macro.py` and
`tools/build_connectedness.py` were hand-run. The consequence was visible in
the store: every fitted edge carried `2026-08-17` or `2026-08-18` - one manual
run, never repeated - while observations accumulated nightly underneath them. A
transmission layer frozen at a single date is worse than none, because it looks
current. Nothing here should ever need a human to remember it again.

**It does not stop the server, and that is the whole design constraint.**
`kaiju_meta.duckdb` is single-writer and the UI connects per request, so a job
holding it for forty minutes would take the tool offline to update itself.
`macro.Writer` buffers every graph write and replays it in one pass at the end,
which holds the database for seconds. Measured while this ran: 47 health probes
against the live server, 0 failures.

**Each stage is independent and none can take the others down.** A dead author
page behind one shock publisher must not cost the pairwise layer its refit, for
the same reason `kaiju.snapshot` isolates sources from each other.

    python -m kaiju.refit              # everything
    python -m kaiju.refit --only macro,connectedness

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import sys
import time
import traceback

STAGES = ("graph", "sectors", "macro", "shocks", "connectedness")
LEGACY_IO_EDGES = 50000

ROOT = __import__("kaiju.paths", fromlist=["home"]).home()   # where tools/ is (checkout or share/kaiju-macro)


def _tool(name, timeout):
    import os
    import subprocess
    p = subprocess.run([sys.executable, "-u", os.path.join(ROOT, "tools", name)], cwd=ROOT, capture_output=True,
                       text=True, timeout=timeout)
    tail = [l for l in (p.stdout or "").splitlines() if l.strip()][-3:]
    if p.returncode:
        raise RuntimeError("%s exited %d: %s" % (name, p.returncode, ((p.stderr or "").strip().splitlines() or [""])[-1]))
    return tail


def _graph(verbose=False):
    """The graph's structure: series attached to their economies and sectors, and the input-output supply edges.

    Until 2026-12-10 both were hand-run tools, so a new install never had an Entities page, a map or a supply edge,
    and series added to the owner's store after August were never placed. Attaching is rerunnable and replaces
    rather than appends (`ontology.link_many`), so it runs every week. The FIGARO download is large and its table
    changes once a year, so it runs until it has finished once (`io_build.json` in the store).
    """
    import os
    from . import ontology, store
    out = {"linked": _tool("link_series_to_nodes.py", 1800)}
    # A completion marker, not "any supply edge exists": the build writes economy by economy, so an interrupted run
    # leaves a partial table that an edge count would take for a finished one.
    marker = os.path.join(store.ROOT, "io_build.json")
    if not os.path.exists(marker):
        con = ontology.connect()
        try:
            n = con.execute("SELECT count(*) FROM edge_layer WHERE layer = 'derived' AND edge_type = 'supplies_to' "
                            "AND superseded_at IS NULL").fetchone()[0]
        finally:
            con.close()
        if n >= LEGACY_IO_EDGES:
            # a store built by hand before the marker existed (the owner's: 55,217 edges in August 2026)
            out["io"] = "kept (%d supply edges, built before the marker)" % n
        else:
            out["io"] = _tool("build_io_edges.py", 3 * 3600)
        with open(marker, "w", encoding="utf-8") as f:
            json.dump({"finished": _dt.datetime.now().isoformat(timespec="seconds"), "note": out["io"]}, f)
    else:
        out["io"] = "kept (built; marker io_build.json)"
    if verbose:
        print(out, flush=True)
    return out


def _sectors(verbose=False):
    """A design decision's input-output response profiles."""
    from . import projections
    return projections.estimate(verbose=verbose)


def _macro(verbose=False):
    """Directed lagged profiles between macro indicator families."""
    from . import macro
    return macro.estimate(verbose=verbose)


def _shocks(verbose=False):
    """Responses to externally identified shocks."""
    from . import macro
    return macro.estimate_shocks(verbose=verbose)


def _connectedness(verbose=False):
    """Diebold-Yilmaz spillover, stored for the surfaces to serve cheaply."""
    from . import connectedness
    out = connectedness.estimate(verbose=verbose)
    if not out.get("error"):
        out["stored"] = connectedness.save(out)
        # The full node table and the rolling series are large and are already
        # on disk; the run report keeps the summary.
        out.pop("nodes", None)
        out.pop("pairs", None)
        out.pop("rolling_tci", None)
        out.pop("by_family", None)
        out.pop("by_place", None)
    return out


RUNNERS = {"graph": _graph, "sectors": _sectors, "macro": _macro, "shocks": _shocks,
           "connectedness": _connectedness}


def run(only=None, verbose=True):
    """Run every stage, reporting each. One failure never stops the rest."""
    stages = [s for s in STAGES if not only or s in only]
    started = _dt.datetime.now()
    results, failures = {}, []
    for name in stages:
        t0 = time.time()
        if verbose:
            print("\n=== %s ===" % name, flush=True)
        try:
            out = RUNNERS[name](verbose=verbose)
            out["seconds"] = round(time.time() - t0, 1)
            results[name] = out
            if out.get("error"):
                failures.append("%s: %s" % (name, out["error"]))
        except Exception as exc:
            results[name] = {"error": str(exc),
                             "seconds": round(time.time() - t0, 1)}
            failures.append("%s: %s" % (name, exc))
            if verbose:
                traceback.print_exc()
    return {"started": started.isoformat(timespec="seconds"),
            "finished": _dt.datetime.now().isoformat(timespec="seconds"),
            "stages": results,
            "failed": failures,
            "ok": not failures}


def _summary(report):
    lines = []
    for name, out in report["stages"].items():
        if out.get("error"):
            lines.append("  %-14s FAILED after %ss: %s"
                         % (name, out.get("seconds"), out["error"][:90]))
            continue
        if name == "connectedness":
            lines.append("  %-14s %ss, %s nodes, total connectedness %.1f%%"
                         % (name, out.get("seconds"), out.get("n_nodes"),
                            out.get("tci") or 0.0))
        else:
            lines.append("  %-14s %ss, %s tested, %s survived"
                         % (name, out.get("seconds"), out.get("tested"),
                            out.get("survived")))
    return "\n".join(lines)


def main():
    argv = sys.argv[1:]
    only = None
    if "--only" in argv:
        only = [s.strip() for s in argv[argv.index("--only") + 1].split(",")]
        unknown = [s for s in only if s not in STAGES]
        if unknown:
            print("unknown stage(s): %s; the stages are %s"
                  % (", ".join(unknown), ", ".join(STAGES)))
            return 2
    report = run(only=only, verbose="--quiet" not in argv)
    print("\n=== refit %s ==="
          % ("complete" if report["ok"] else "completed WITH FAILURES"))
    print(_summary(report))
    if report["failed"]:
        print("\nfailed stages:")
        for f in report["failed"]:
            print("  " + f)
    if "--json" in argv:
        print(json.dumps(report, indent=1, default=str))
    # The exit code is preserved so Task Scheduler's Last Run Result shows a
    # failure. A refit that stopped working three weeks ago and said nothing is
    # the same failure as a silently dead dataflow.
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
