"""The `kaiju` command a pip install gets (`pip install kaiju-macro`). Pure ASCII.

    kaiju                          start the server (http://localhost:8791)
    kaiju schedule install         install the nightly jobs (systemd, launchd or Task Scheduler)
    kaiju schedule status|remove   show them, or take them out
    kaiju jobs list                what each job does; `kaiju jobs <name>` runs one now

A git checkout does the same with `python -m kaiju.server`, `python tools/schedule.py ...` and
`python -m kaiju.jobs ...`; this command only finds `tools/` wherever the install put it.
"""
import importlib.util
import sys


def _schedule(argv):
    from . import paths
    spec = importlib.util.spec_from_file_location("kaiju_schedule", paths.tool("schedule.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.main(argv)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0] in ("serve", "server"):
        from . import server
        server.main()
        return 0
    if argv[0] == "schedule":
        return _schedule(argv[1:])
    if argv[0] == "jobs":
        from . import jobs
        return jobs.main(argv[1:])
    print(__doc__)
    return 0 if argv[0] in ("-h", "--help", "help") else 2


if __name__ == "__main__":
    raise SystemExit(main())
