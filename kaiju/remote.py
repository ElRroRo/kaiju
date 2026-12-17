"""Fetch the Colab-routed sources on a Colab VM and store them here.

Some sources cannot be reached from the local machine (Polymarket and Kalshi reset the
connection from Turkey, Global Fishing Watch does not connect at all). They are declared in
`registry.COLAB_ROUTE`. This module is the server the local machine calls:

    python -m kaiju.remote run [--only gfw,kalshi]     fetch every routed source, store it
    python -m kaiju.remote status                      what the last runs left behind

One CPU session (never a GPU) runs every routed adapter, each on its own so one failing does not
lose the others (`tools/colab_jobs/run_route.py`). The dumped series come home and go through
`colab_series.replay`, the normal snapshot runner, so the store sees an ordinary run.

It heals what can be healed: a session that will not allocate, an upload or download that times
out, a VM that dies mid-run are retried (default: 3 attempts, 10 and 90 minutes apart). It does not
retry, and says plainly what the owner must do, when the fault is one only the owner can fix: an
expired Colab sign-in, compute units run out or under the floor, a source whose API changed. Every
outcome is written to `<KAIJU_DATA>/remote_state.json`, which the local machine's snapshot reads to say
"fetched on Colab, last success <t>" instead of calling these sources failed.

Rules it keeps (docs/agents/goal-colab-server.md): CPU only, never buys units, stops only
sessions it created itself, named `kaiju-remote-<id>` (other Kaiju drivers and the owner's `mso-*` are never touched), never
prints or stores a key, and the bundle sent to the VM is rebuilt from this checkout every run.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import os
import re
import socket
import sys
import tarfile
import tempfile
import time

from . import colab, colab_series, registry

# Only sessions this job creates (Job("kaiju-remote", ...) names them kaiju-remote-<id>) are ever
# stopped. Other Kaiju drivers (kaiju-terms-*, kaiju-10k-*, kaiju-gdelt-hist-*) and the owner's own
# (mso-*) run beside it and must never be touched: on 2026-11-05 a broader "kaiju-" prefix stopped
# a concurrent kaiju-terms job mid-run.
SESSION_PREFIX = "kaiju-remote-"
BALANCE_FLOOR = colab.BALANCE_FLOOR     # compute units; a run below this is refused
ATTEMPT_DELAYS = (600, 5400)            # seconds before attempts 2 and 3 (about 1.7 hours in all)
JOB_SECONDS = 3600
from . import paths as _paths  # noqa: E402
SCRIPT = _paths.tool("colab_jobs", "run_route.py")
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))

# How old the last success may be before the local machine calls a source overdue (not failed).
ALLOWED_DAYS = {"daily": 3, "weekly": 10, "monthly": 45, "quarterly": 100, "annual": 380}

AUTH_RE = colab.AUTH_RE
# A name that will not resolve is the network, whatever else the message says.
DNS_RE = colab.DNS_RE
NETWORK_HOSTS = ("oauth2.googleapis.com", "colab.research.google.com")
NETWORK_TRIES, NETWORK_PAUSE = 20, 30   # up to 10 minutes: the timer fires at boot, before Wi-Fi is up

UNITS_RE = colab.UNITS_RE

ACTIONS = {
    "auth": "The Colab sign-in has expired. Run `colab sessions` in your own terminal and sign in "
            "again; Kaiju cannot do this itself. It made no retries.",
    "units": "Colab has no compute units to spare. Nothing is retried and nothing is bought; the "
             "sources stay at their last stored values until units are available again.",
    "key": "The API key this source needs is missing. Add it to kaiju.local.json under keys.%s "
           "(it is passed to the VM as a file and deleted there).",
    "source": "The source answered with an error of its own: its API may have changed. The adapter "
              "needs a look (open an issue on the Kaiju repository).",
    "store": "The data came home but could not be stored here. Check the snapshot log.",
    "transient": "Colab or the network failed on every attempt tonight. The next night's run tries "
                 "again; if it keeps failing, check `colab sessions` and the Colab status page.",
}


def root():
    return os.environ.get("KAIJU_DATA") or os.path.expanduser(os.path.join("~", "kaiju-data"))


def state_path():
    return os.path.join(root(), "remote_state.json")


def _now():
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def load_state():
    try:
        with open(state_path()) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {"sources": {}}
    except (OSError, ValueError):
        return {"sources": {}}


def save_state(state):
    os.makedirs(root(), exist_ok=True)
    tmp = state_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, state_path())


def classify(text):
    """What kind of failure this text describes: auth, units, or transient."""
    if DNS_RE.search(text or ""):
        return "transient"
    if AUTH_RE.search(text or ""):
        return "auth"
    if UNITS_RE.search(text or ""):
        return "units"
    return "transient"


def network_up():
    """True when the sign-in and Colab hosts resolve. Without them the colab CLI cannot refresh its
    token and asks for a new sign-in, which reads exactly like an expired one (2026-11-22)."""
    try:
        for h in NETWORK_HOSTS:
            socket.getaddrinfo(h, 443)
        return True
    except OSError:
        return False


def wait_for_network(sleep):
    for i in range(NETWORK_TRIES):
        if network_up():
            return True
        if i < NETWORK_TRIES - 1:
            sleep(NETWORK_PAUSE)
    return False


def describe(source_id, state=None):
    """For the local machine's snapshot: (line, overdue text or None, outstanding problem or None)."""
    rec = ((state if state is not None else load_state()).get("sources") or {}).get(source_id) or {}
    ok = rec.get("last_success")
    if not ok:
        line = "fetched on Colab; no successful remote run recorded yet (python -m kaiju.remote run)"
    else:
        line = "fetched on Colab, last success %s (%s series, %s observations)" % (
            ok, rec.get("series", "?"), rec.get("observations", "?"))
    overdue = None
    if ok:
        cadence = registry.SOURCES.get(source_id, {}).get("cadence", "daily")
        allowed = ALLOWED_DAYS.get(cadence, 3)
        try:
            age = (_dt.datetime.now(_dt.timezone.utc) - _dt.datetime.fromisoformat(ok)).total_seconds() / 86400
            if age > allowed:
                overdue = "last Colab success %.1f days ago, past the %s cadence's allowance of %d days" % (
                    age, cadence, allowed)
        except ValueError:
            pass
    problem = None
    if rec.get("error"):
        problem = "Colab fetch problem (%s, since %s): %s -- %s" % (
            rec.get("kind") or "error", rec.get("last_attempt"), rec["error"], rec.get("owner_action") or "")
    return line, overdue, problem


def health():
    """For /api/health: per routed source, when it last arrived and what is outstanding."""
    state = load_state()
    out = {}
    for sid in registry.colab_routed():
        line, overdue, problem = describe(sid, state)
        rec = (state.get("sources") or {}).get(sid) or {}
        out[sid] = {"last_success": rec.get("last_success"), "last_attempt": rec.get("last_attempt"),
                    "overdue": overdue, "problem": problem}
    return out


# ---- sessions -------------------------------------------------------------------------------
def kaiju_sessions():
    """Names of live sessions this job made (`kaiju-remote-<id>`). Anything else is not ours."""
    return colab.sessions(prefix=SESSION_PREFIX)


def stop_kaiju_sessions():
    """Stop every Kaiju-remote session; returns (stopped, still_running)."""
    stopped, _ = colab.sweep(prefix=SESSION_PREFIX)
    return stopped, kaiju_sessions()


# ---- the bundle and the job ---------------------------------------------------------------------
def build_bundle(path):
    """Tar the kaiju package from THIS checkout, so the VM never runs stale code."""
    def keep(ti):
        return None if ("__pycache__" in ti.name or ti.name.endswith(".pyc")) else ti
    with tarfile.open(path, "w:gz") as t:
        t.add(PACKAGE_DIR, arcname="kaiju", filter=keep)


def _mask(text, secrets):
    return colab.scrub(text, secrets)


def _parse(stdout):
    ok, failed = {}, {}
    for line in stdout.splitlines():
        for tag, dest in (("RESULT ", ok), ("FAILED ", failed)):
            if line.startswith(tag):
                try:
                    d = json.loads(line[len(tag):])
                    dest[d["source"]] = d
                except (ValueError, KeyError):
                    pass
    return ok, failed


def _scrub_telemetry(job, secrets):
    """The job's telemetry file holds the VM's stdout; no key may be left in it."""
    path = getattr(job, "telemetry_path", None)
    if not path or not os.path.exists(path):
        return
    with open(path) as f:
        text = f.read()
    masked = _mask(text, secrets)
    if masked != text:
        with open(path, "w") as f:
            f.write(masked)


def _attempt(sources, keys, workdir, tmp):
    """One VM run of `sources`. Returns (vm_ok, vm_failed, outdir, telemetry); raises ColabError."""
    bundle = os.path.join(tmp, "kaiju.tgz")
    build_bundle(bundle)
    jobfile = os.path.join(tmp, "job.json")
    with open(jobfile, "w") as f:
        json.dump({"sources": [{"source": s, "backfill": registry.COLAB_ROUTE[s].get("backfill", False),
                                "key_env": ("KAIJU_" + registry.COLAB_ROUTE[s]["key"].upper())
                                if registry.COLAB_ROUTE[s].get("key") else None} for s in sources]}, f)
    inputs = {bundle: "/content/kaiju.tgz", jobfile: "/content/job.json"}
    if keys:
        keyfile = os.path.join(tmp, "keys.json")
        fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(keys, f)
        inputs[keyfile] = "/content/keys.json"       # deleted on the VM as soon as it is read
    local_out = os.path.join(tmp, "out.tgz")
    secrets = list(keys.values())
    job = colab.Job("kaiju-remote", SCRIPT, gpu=None, packages=["duckdb"], workdir=workdir,
                    inputs=inputs, outputs={"/content/out.tgz": local_out}, secrets=secrets)
    try:
        stdout = _mask(job.run(timeout=JOB_SECONDS), secrets)
    except colab.ColabError as e:
        e.telemetry = job.telemetry
        raise
    finally:
        _scrub_telemetry(job, secrets)
    vm_ok, vm_failed = _parse(stdout)
    outdir = os.path.join(tmp, "out")
    os.makedirs(outdir, exist_ok=True)
    if os.path.exists(local_out):
        with tarfile.open(local_out) as t:
            t.extractall(outdir, filter="data")
    return vm_ok, vm_failed, outdir, job.telemetry


def _replay(source_id, path):
    return colab_series.replay(source_id, path)


def _units(tel):
    return tel.get("units_used") or 0.0


def run(only=None, delays=None, sleep=time.sleep, floor=BALANCE_FLOOR):
    """Fetch the routed sources on Colab and store them. Returns the process exit code:
    0 every source stored, 1 some source failed, 2 the owner must act (sign-in, units, key)."""
    routed = registry.colab_routed()
    from . import settings
    # The sources switch applies here as everywhere: a source the settings turn
    # off (tier C defaults for a new install) is not fetched on Colab either.
    off = [s for s in routed if not settings.source_enabled(s)]
    if off:
        print("switched off in settings, not fetched: %s" % ", ".join(off))
    sources = [s for s in routed if (not only or s in only) and s not in off]
    unknown = [s for s in (only or []) if s not in routed]
    if unknown:
        print("not on the Colab route: %s" % ", ".join(unknown))
        return 2
    delays = ATTEMPT_DELAYS if delays is None else delays
    os.makedirs(os.path.join(root(), "logs"), exist_ok=True)
    from . import filelock
    lock = open(os.path.join(root(), "remote.lock"), "w")
    try:
        filelock.lock(lock, blocking=False)
    except filelock.Busy:
        print("another kaiju.remote run holds the lock; not starting a second one")
        return 0
    try:
        return _run_locked(sources, delays, sleep, floor)
    finally:
        lock.close()


def _run_locked(sources, delays, sleep, floor):
    from . import settings
    state = load_state()
    state.setdefault("sources", {})
    t_start = _now()
    run_rec = {"started": t_start, "sources": sources, "attempts": 0, "units_used": None,
               "balance_before": None, "balance_after": None, "status": "running", "message": None}
    state["run"] = run_rec
    prev_fail = {s: int((state["sources"].get(s) or {}).get("consecutive_failures") or 0) for s in sources}
    results = {}            # source -> dict(ok bool, kind, error, series, observations, ...)
    secrets = []
    code = 0
    workdir = os.path.join(root(), "logs")
    jobs_units = 0.0

    def finish(source, ok, kind=None, error=None, detail=None):
        rec = state["sources"].setdefault(source, {})
        rec["last_attempt"] = _now()
        rec.setdefault("last_success", None)
        if ok:
            rec.update(detail or {})
            rec.update({"last_success": rec["last_attempt"], "error": None, "kind": None,
                        "owner_action": None, "consecutive_failures": 0})
        else:
            err = _mask(error or "", secrets)[:600]
            action = ACTIONS.get(kind, "")
            if kind == "key":
                action = action % registry.COLAB_ROUTE[source].get("key", source)
            rec.update({"error": err, "kind": kind, "owner_action": action})
        results[source] = {"ok": ok, "kind": kind}

    def fail_all(pending, kind, error):
        for s in pending:
            finish(s, False, kind, error)

    try:
        if not wait_for_network(sleep):
            msg = "no network: %s did not resolve after %d tries" % (", ".join(NETWORK_HOSTS), NETWORK_TRIES)
            fail_all(sources, "transient", msg)
            run_rec.update(status="failed", message=msg)
            print(msg)
            return 1
        # leftovers from a run that died before it could stop its session
        try:
            stopped, _ = stop_kaiju_sessions()
            if stopped:
                print("stopped leftover Kaiju sessions: %s" % ", ".join(stopped))
                run_rec["leftover_sessions_stopped"] = stopped
        except colab.ColabError as e:
            kind = classify(str(e))
            if kind == "auth":
                fail_all(sources, "auth", str(e))
                run_rec.update(status="owner_action", message=ACTIONS["auth"])
                return 2

        try:
            bal = colab.balance()
        except colab.ColabError as e:
            bal = None
            if classify(str(e)) == "auth":
                fail_all(sources, "auth", str(e))
                run_rec.update(status="owner_action", message=ACTIONS["auth"])
                return 2
        run_rec["balance_before"] = bal
        if bal is not None and bal < floor:
            msg = ("Colab balance is %.2f compute units, below the floor of %.0f: run refused. %s"
                   % (bal, floor, ACTIONS["units"]))
            fail_all(sources, "units", msg)
            run_rec.update(status="refused", message=msg)
            print(msg)
            return 2

        keys = {}               # source -> (env name, value)
        pending = []
        for s in sources:
            need = registry.COLAB_ROUTE[s].get("key")
            if need:
                v = settings.keys().get(need) or os.environ.get("KAIJU_%s" % need.upper())
                if not v:
                    finish(s, False, "key", "no '%s' key configured" % need)
                    continue
                keys[s] = ("KAIJU_%s" % need.upper(), v)
                secrets.append(v)
            pending.append(s)

        for attempt in range(1, len(delays) + 2):
            if not pending:
                break
            if attempt > 1:
                print("attempt %d in %ds, still to fetch: %s" % (attempt, delays[attempt - 2], ", ".join(pending)))
                sleep(delays[attempt - 2])
            run_rec["attempts"] = attempt
            last_err, last_kind = None, None
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    vm_ok, vm_failed, outdir, tel = _attempt(
                        pending, dict(keys[s] for s in pending if s in keys), workdir, tmp)
                    jobs_units += _units(tel)
                except colab.ColabError as e:
                    tel = getattr(e, "telemetry", {}) or {}
                    jobs_units += _units(tel)
                    last_err = _mask(str(e), secrets)
                    last_kind = classify(last_err)
                    print("attempt %d failed (%s): %s" % (attempt, last_kind, last_err[:300]))
                    if last_kind in ("auth", "units"):
                        fail_all(pending, last_kind, last_err)
                        run_rec.update(status="owner_action", message=ACTIONS[last_kind])
                        pending = []
                        code = 2
                        break
                    continue
                still = []
                for s in pending:
                    if s in vm_ok:
                        path = os.path.join(outdir, "%s.jsonl" % s)
                        try:
                            rr = _replay(s, path)
                            errs = rr[2]
                            if errs:
                                raise RuntimeError("; ".join("%s: %s" % e for e in errs)[:400])
                            touched = rr[1]
                            finish(s, True, detail={
                                "series": vm_ok[s]["series"], "observations": vm_ok[s]["observations"],
                                "stored_series_touched": len(touched),
                                "points_appended": sum(r["appended"] for r in touched),
                                "notes": vm_ok[s].get("notes", [])[:5], "vm_seconds": vm_ok[s].get("seconds")})
                        except Exception as e:      # noqa: BLE001 - one source's store failing keeps the rest
                            finish(s, False, "store", "%s: %s" % (type(e).__name__, e))
                    else:
                        why = (vm_failed.get(s) or {}).get("error") or "the VM run reported no result for it"
                        last_err = why
                        finish(s, False, "source", why)
                        still.append(s)
                pending = still
        for s in pending:           # failed every attempt
            if s not in results:        # never got a result of its own: Colab or the network failed
                finish(s, False, "transient", last_err or "no attempt completed")
            # a source that did answer keeps its own error message
    except Exception as e:      # noqa: BLE001 - the nightly never crashes on this
        run_rec["message"] = "unexpected: %s: %s" % (type(e).__name__, _mask(str(e), secrets)[:300])
        for s in sources:
            if s not in results:
                finish(s, False, "store", run_rec["message"])
        code = max(code, 1)
    finally:
        try:
            _, left = stop_kaiju_sessions()
            run_rec["kaiju_sessions_left"] = left
            if left:
                run_rec["message"] = ("could not stop Kaiju session(s) %s; stop them with `colab stop -s <name>`"
                                      % ", ".join(left))
                code = max(code, 1)
        except colab.ColabError as e:
            run_rec["message"] = "could not list sessions after the run: %s" % _mask(str(e), secrets)[:200]
        try:
            run_rec["balance_after"] = colab.balance()
        except colab.ColabError:
            pass
        if run_rec["balance_before"] is not None and run_rec["balance_after"] is not None:
            run_rec["units_used"] = round(run_rec["balance_before"] - run_rec["balance_after"], 3)
        run_rec["job_units_reported"] = round(jobs_units, 3)
        run_rec["finished"] = _now()
        bad = [s for s in sources if not (results.get(s) or {}).get("ok")]
        if run_rec["status"] == "running":
            run_rec["status"] = "ok" if not bad else "failed"
        for s in bad:
            state["sources"].setdefault(s, {})["consecutive_failures"] = prev_fail.get(s, 0) + 1
        if bad:
            code = max(code, 2 if any((results.get(s) or {}).get("kind") in ("auth", "units", "key")
                                      for s in bad) else 1)
        save_state(state)
        for s in sources:
            rec = state["sources"].get(s, {})
            print("%-11s %s" % (s, ("ok: %s series, %s observations" % (rec.get("series"), rec.get("observations")))
                                if (results.get(s) or {}).get("ok") else
                                "FAILED (%s): %s | %s" % (rec.get("kind"), (rec.get("error") or "")[:200],
                                                          rec.get("owner_action") or "")))
        print("balance %s -> %s, units used %s, status %s" % (
            run_rec["balance_before"], run_rec["balance_after"], run_rec["units_used"], run_rec["status"]))
    return code


def main(argv):
    if not argv or argv[0] not in ("run", "status"):
        print(__doc__)
        return 2
    if argv[0] == "status":
        print(json.dumps(load_state(), indent=1, sort_keys=True))
        return 0
    only = argv[argv.index("--only") + 1].split(",") if "--only" in argv else None
    return run(only=only)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
