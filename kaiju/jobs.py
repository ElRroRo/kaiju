"""Kaiju's scheduled jobs, one runner for every operating system.

    python -m kaiju.jobs snapshot [trigger]
    python -m kaiju.jobs list

Each job appends to <data>/logs/<job>.log, runs its steps with this same Python, and exits with the main
step's code, so a scheduler (systemd, launchd, Task Scheduler) shows a failure as a failure. The shell
launchers in tools/run_*.sh do the same on the owner's machine; `tools/schedule.py` installs this runner
everywhere else, so Windows needs no shell.

A step marked `soft` may fail without failing the job (a side table that is refreshed with it).
Pure ASCII by project convention.
"""

import datetime as _dt
import os
import subprocess
import sys

from . import paths as _paths  # noqa: E402
HOME = _paths.home()                    # where tools/ is: the checkout, or share/kaiju-macro in a wheel install

BACKUP = ("-m", "kaiju.autobackup", "run", "--max-age", "2")   # a verified copy before a job writes


def _finviz_on():
    from . import settings
    return settings.source_enabled("finviz")


def _screener_on():
    """Finviz switched on, and the screener installed: the public copy leaves it out (it reads screener pages
    Finviz's robots.txt disallows); the industry groups and futures pages it allows still come in."""
    import importlib.util
    return _finviz_on() and importlib.util.find_spec("kaiju.finviz_screener") is not None


def _colab_route():
    """Only where the setting asks for it, and not on Windows: the Colab route is tested on Linux and macOS only."""
    from . import settings
    return os.name != "nt" and settings.flag("colab_route")


# name -> (description, steps, wanted). A step: (args, kind, condition) with kind "main", "soft" or "prep".
JOBS = {
    "snapshot": ("the daily ingest; a missed day is lost",
                 [(BACKUP, "prep", None), (("-m", "kaiju.snapshot"), "main", None)], None),
    "remote": ("the sources this machine cannot reach, fetched on Colab",
               [(BACKUP, "prep", None), (("-m", "kaiju.remote", "run"), "main", None)], _colab_route),
    "capture": ("text capture for the date page; catches up 14 days",
                [(BACKUP, "prep", None), (("-m", "kaiju.capture"), "main", None)], None),
    "quarters": ("refreshes the quarter pages",
                 [(("-m", "kaiju.quarter", "refresh"), "main", None)], None),
    "preload": ("precomputes fast views for instant opening",
                [(("-m", "kaiju.preload"), "main", None)], None),
    "finviz": ("market tables after the US close, and the listed-company list",
               [(BACKUP, "prep", None),
                (("-m", "kaiju.snapshot", "--only", "finviz"), "main", _finviz_on),
                (("-m", "kaiju.companies"), "soft", None),
                (("-m", "kaiju.finviz_screener"), "soft", _screener_on)], None),
    "refit": ("the weekly re-estimation; a missed week is stale",
              [(BACKUP, "prep", None), (("-m", "kaiju.refit"), "main", None)], None),
    "backup": ("a verified copy to an rclone remote",
               [((os.path.join(HOME, "tools", "backup.py"), "--run", "--keep", "14"), "main", None)], None),
}


def wanted(name):
    cond = JOBS[name][2]
    return cond is None or bool(cond())


def run(name, trigger="manual"):
    from . import store
    logdir = os.path.join(store.ROOT, "logs")
    os.makedirs(logdir, exist_ok=True)
    rc = 0
    with open(os.path.join(logdir, name + ".log"), "a", encoding="utf-8") as log:
        log.write("\n===== run %s (trigger=%s) =====\n" % (_dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                                                        trigger))
        log.flush()
        for args, kind, cond in JOBS[name][1]:
            if cond is not None and not cond():
                log.write("skipped (switched off in the settings): %s\n" % " ".join(args))
                continue
            r = subprocess.run([sys.executable, "-u"] + list(args), cwd=HOME, stdout=log, stderr=subprocess.STDOUT,
                               env=dict(os.environ, KAIJU_DATA=store.ROOT)).returncode
            if r and kind in ("soft", "prep"):
                log.write("%s%s failed (%d); the job goes on\n"
                          % ("BACKUP: " if kind == "prep" else "", " ".join(args), r))
            elif kind == "main":
                rc = r
        log.write("----- exit %d -----\n" % rc)
    return rc


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    if argv[0] == "list":
        for n, (desc, _, _) in JOBS.items():
            print("%-9s %s%s" % (n, desc, "" if wanted(n) else "  (not wanted on this machine)"))
        return 0
    if argv[0] not in JOBS:
        print("no job %r; one of: %s" % (argv[0], ", ".join(JOBS)))
        return 2
    return run(argv[0], argv[1] if len(argv) > 1 else "manual")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
