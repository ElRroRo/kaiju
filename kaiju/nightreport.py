"""One night's problems, from all three runs, and whether the night was clean.

A night is clean when every job finished and each thing that failed is a named outage at somebody else's server. Nothing
here hides a failure: every problem stays in the list, with its nights in a row, and the pages show it. What it adds is a
word for the two kinds: an `outage` is a network error, a time-out or an HTTP 4xx/5xx from the other side; everything
else is a `look`, something that may be ours. A night with a `look`, a missing run, or no fresh verified backup is not
clean. The report goes into the morning list, so ten nights in a row can be counted from the stored files.
Pure ASCII.
"""
import datetime as _dt
import os
import re

from . import autobackup, remote, textstore, transient

OUTAGE = re.compile(r"HTTP (?:Error )?(?:4\d\d|5\d\d)|\b(?:408|429|500|502|503|504)\b|time[d -]*out|timed out|connection (?:reset|refused|aborted|error)|"
                    r"network is unreachable|name resolution|not known|getaddrinfo|remote end closed|ssl|eof occurred|connection broken", re.I)
KNOWN_NIGHTS = 7            # an outage older than this stays listed but no longer turns the unit red
RUN_FRESH_HOURS = 20


def is_outage(error):
    return bool(OUTAGE.search(str(error or "")))


def known_outage(error, nights):
    """A long-known outage elsewhere: still listed and shown, not news."""
    return is_outage(error) and int(nights or 0) > KNOWN_NIGHTS


def _age_hours(path, now):
    try:
        return (now - _dt.datetime.fromtimestamp(os.path.getmtime(path), _dt.timezone.utc)).total_seconds() / 3600
    except OSError:
        return None


def _entry(run, name, error, nights=0):
    return {"run": run, "name": name, "nights": int(nights or 0), "error": str(error or "")[:200],
            "kind": "outage" if is_outage(error) else "look"}


class _NoRoute(Exception):
    pass


def collect(capture_problems=(), now=None):
    """{"clean", "outages", "look", "backup"}. `capture_problems`: the finished capture run's failing jobs."""
    now = now or _dt.datetime.now(_dt.timezone.utc)
    outages, look = [], []

    def add(e):
        (outages if e["kind"] == "outage" else look).append(e)

    for e in transient.summary(transient.load(transient.state_path("snapshot_state.json"))):
        add(_entry("snapshot", e["name"], e["last_error"], e["consecutive_nights"]))
    age = _age_hours(transient.state_path("snapshot_state.json"), now)
    if age is None or age > RUN_FRESH_HOURS:
        look.append(_entry("snapshot", "run", "the snapshot run did not finish in the last %d hours" % RUN_FRESH_HOURS))
    capture_state = transient.load(os.path.join(textstore.root(), "capture_state.json"))
    named = set()
    for e in transient.summary({k: v for k, v in capture_state.items() if not str(k).startswith("_")}):
        named.add(e["name"])
        add(_entry("capture", e["name"], e["last_error"], e["consecutive_nights"]))
    for p in capture_problems:                      # what this run saw that its state does not name
        name = str(p).split(":")[0]
        if name not in named:
            add(_entry("capture", name, p))
    try:
        from . import jobs
        if not jobs.wanted("remote"):
            raise _NoRoute
        st = transient.load(remote.state_path())
        run = st.get("run") or {}
        fin = run.get("finished")
        if not fin or (now - _dt.datetime.fromisoformat(fin)).total_seconds() / 3600 > RUN_FRESH_HOURS:
            look.append(_entry("remote", "run", "the Colab-routed run did not finish in the last %d hours" % RUN_FRESH_HOURS))
        elif run.get("status") != "ok":
            add(_entry("remote", "run", run.get("message") or run.get("status")))
        for name, s in sorted((st.get("sources") or {}).items()):
            if s.get("owner_action"):
                look.append(_entry("remote", name, "needs a hand: %s" % s["owner_action"], s.get("consecutive_failures")))
            elif int(s.get("consecutive_failures") or 0):
                add(_entry("remote", name, s.get("error"), s.get("consecutive_failures")))
    except _NoRoute:
        pass                                        # no Colab route here: nothing to report about it
    except Exception as e:
        look.append(_entry("remote", "run", "%s: %s" % (type(e).__name__, e)))
    b = autobackup.problem(now=now)
    if b:
        look.append(_entry("backup", "copy", b))
    return {"clean": not look, "outages": outages, "look": look}


def lines(report):
    """Plain lines for a page or a log, outages first in their own words."""
    out = []
    for e in report.get("look", ()):
        out.append("%s, %s: %s%s" % (e["run"], e["name"], e["error"] or "failed", " (%d nights)" % e["nights"] if e["nights"] > 1 else ""))
    for e in report.get("outages", ()):
        out.append("%s, %s: outage at the source%s" % (e["run"], e["name"], " for %d nights" % e["nights"] if e["nights"] > 1 else ""))
    return out


def streak(mornings):
    """Consecutive clean nights, newest first, counting back from the newest stored morning. `mornings`: [(day, night or None)]."""
    n = 0
    for _day, night in mornings:
        if night and night.get("clean"):
            n += 1
        else:
            break
    return n
