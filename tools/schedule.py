"""Install, remove or show Kaiju's scheduled jobs on this computer.

    python tools/schedule.py status
    python tools/schedule.py install [--dry-run]
    python tools/schedule.py remove  [--dry-run]

The jobs, the same everywhere (the work is in kaiju/jobs.py; `python -m kaiju.jobs list`):

    snapshot   daily 19:00 and soon after login   the ingest; a missed day is lost
    remote     daily 19:15                         sources fetched on Colab, only where `colab_route` is set
    capture    daily 19:30 and soon after login   text capture for the date page; catches up 14 days
    quarters   daily 20:15                         refreshes the quarter pages
    preload    daily 20:45                         precomputes the slow views so they open at once
    finviz     weekdays 17:30 New York time       market tables (when Finviz is switched on) and the
                                                   listed-company list
    refit      Sundays 21:00                      re-estimation; a missed week is stale
    backup     Mondays 12:00, only if rclone is   a verified copy to the rclone remote named in the
               installed                           `backup_remote` setting; does nothing without one

Linux uses systemd user timers (`Persistent=true` runs a missed job once at the
next boot). macOS uses launchd LaunchAgents (`StartCalendarInterval` runs a job
missed during sleep once on wake). Windows uses Task Scheduler with
StartWhenAvailable and, for the daily ingest and capture, a logon trigger.
Every scheduler runs this same Python: `python -m kaiju.jobs <name>`.

Every path points at THIS install (a checkout, or share/kaiju-macro after
`pip install kaiju-macro`, where `kaiju schedule install` runs this file), so a
copy installed anywhere schedules itself. `--dry-run` prints what would be written and changes nothing.
Pure ASCII by project convention.
"""

import os
import shutil
import subprocess
import sys

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# name -> when. The work itself is in kaiju/jobs.py; this file only says when it runs.
WHEN = {
    "snapshot": {"systemd": "OnCalendar=*-*-* 19:00:00\nOnStartupSec=3min", "at": (19, 0), "at_load": True},
    "remote":   {"systemd": "OnCalendar=*-*-* 19:15:00", "at": (19, 15), "at_load": False},
    "capture":  {"systemd": "OnCalendar=*-*-* 19:30:00\nOnStartupSec=6min", "at": (19, 30), "at_load": True},
    "quarters": {"systemd": "OnCalendar=*-*-* 20:15:00", "at": (20, 15), "at_load": False},
    "preload":  {"systemd": "OnCalendar=*-*-* 20:45:00", "at": (20, 45), "at_load": False},
    # after the US close: systemd keeps New York time; launchd and Task Scheduler get 17:30 New York converted to
    # local time at install, which drifts by an hour across a daylight-saving change and stays after the close
    "finviz":   {"systemd": "OnCalendar=Mon..Fri *-*-* 17:30:00 America/New_York", "ny": (17, 30), "weekdays": True,
                 "at_load": False},
    "refit":    {"systemd": "OnCalendar=Sun *-*-* 21:00:00", "at": (21, 0), "weekday": 0, "at_load": False},
    "backup":   {"systemd": "OnCalendar=Mon *-*-* 12:00:00", "at": (12, 0), "weekday": 1, "at_load": False,
                 "needs": "rclone"},
}

# Jobs that no longer exist. A machine that still has their units installed (the cloud-night `sync`, archived
# 2026-12-17) gets them taken off by `install` and `remove`.
RETIRED = ("sync",)

sys.path.insert(0, HOME)
from kaiju import jobs as _jobs  # noqa: E402


def wanted():
    """The jobs this machine should run: rclone for the backup, the Colab route for remote."""
    return {k: v for k, v in WHEN.items()
            if (not v.get("needs") or shutil.which(v["needs"])) and _jobs.wanted(k)}


def _local(ny):
    """A New York time as this machine's local hour, minute and day shift (17:30 New York is 01:30 the next
    day at UTC+3, so Monday to Friday there is Tuesday to Saturday here)."""
    from zoneinfo import ZoneInfo
    import datetime as dt
    t = dt.datetime.now(ZoneInfo("America/New_York")).replace(hour=ny[0], minute=ny[1], second=0, microsecond=0)
    loc = t.astimezone()
    return loc.hour, loc.minute, (loc.date() - t.date()).days


def _ny_weekdays(j):
    """Monday to Friday in New York, as local weekday numbers (0 = Sunday) and the local time."""
    h, m, shift = _local(j["ny"])
    return [(d + shift) % 7 for d in range(1, 6)], h, m


def _cmd(name):
    """What every scheduler runs: this Python, the job runner, the job's name."""
    return [sys.executable, "-m", "kaiju.jobs", name, "scheduled"]


def _quoted(argv):
    return " ".join('"%s"' % x if " " in x else x for x in argv)


def _write(path, text, dry):
    print(("would write " if dry else "writing ") + path)
    if dry:
        print("".join("    " + ln + "\n" for ln in text.splitlines()))
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _run(cmd, dry):
    print(("would run: " if dry else "running: ") + " ".join(cmd))
    if not dry:
        subprocess.run(cmd, check=False)


# ---- Linux: systemd user units ------------------------------------------------
UNIT_DIR = os.path.expanduser("~/.config/systemd/user")


def _desc(name):
    return "Kaiju %s: %s" % (name, _jobs.JOBS[name][0])


def linux(action, dry):
    jobs = wanted() if action == "install" else dict(WHEN, **{n: None for n in RETIRED})
    if action == "status":
        _run(["systemctl", "--user", "list-timers", "kaiju-*"], False)
        return
    for name, j in jobs.items():
        svc, tmr = "kaiju-%s.service" % name, "kaiju-%s.timer" % name
        if action == "install":
            _write(os.path.join(UNIT_DIR, svc),
                   "[Unit]\nDescription=%s\nAfter=network-online.target\n\n[Service]\nType=oneshot\n"
                   "Environment=PATH=%%h/.local/bin:/usr/local/bin:/usr/bin:/bin\n"
                   "WorkingDirectory=%s\nExecStart=%s\n" % (_desc(name), HOME, _quoted(_cmd(name))), dry)
            _write(os.path.join(UNIT_DIR, tmr),
                   "[Unit]\nDescription=%s\n\n[Timer]\n%s\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n"
                   % (_desc(name), j["systemd"]), dry)
        else:
            _run(["systemctl", "--user", "disable", "--now", tmr], dry)
            for f in (svc, tmr):
                p = os.path.join(UNIT_DIR, f)
                print(("would remove " if dry else "removing ") + p)
                if not dry and os.path.exists(p):
                    os.remove(p)
    _run(["systemctl", "--user", "daemon-reload"], dry)
    if action == "install":
        _run(["systemctl", "--user", "enable", "--now"] + ["kaiju-%s.timer" % n for n in jobs], dry)
        # a job this machine no longer wants (a retired one, or one switched off in the settings) is taken off
        for name in sorted((set(WHEN) | set(RETIRED)) - set(jobs)):
            tmr = os.path.join(UNIT_DIR, "kaiju-%s.timer" % name)
            if os.path.exists(tmr):
                _run(["systemctl", "--user", "disable", "--now", "kaiju-%s.timer" % name], dry)
                for f in ("kaiju-%s.service" % name, "kaiju-%s.timer" % name):
                    p = os.path.join(UNIT_DIR, f)
                    print(("would remove " if dry else "removing ") + p)
                    if not dry and os.path.exists(p):
                        os.remove(p)
        _run(["systemctl", "--user", "daemon-reload"], dry)


# ---- macOS: launchd LaunchAgents ------------------------------------------------
AGENT_DIR = os.path.expanduser("~/Library/LaunchAgents")


def _intervals(j):
    if "ny" in j:
        days, h, m = _ny_weekdays(j)
        return [{"Weekday": d, "Hour": h, "Minute": m} for d in days]
    iv = {"Hour": j["at"][0], "Minute": j["at"][1]}
    if "weekday" in j:
        iv["Weekday"] = j["weekday"]
    return [iv]


def _plist(label, argv, intervals, at_load, log):
    from xml.sax.saxutils import escape as _xml_escape
    cal = "".join("    <dict>%s</dict>\n" % "".join("<key>%s</key><integer>%d</integer>" % kv for kv in iv.items())
                  for iv in intervals)
    args = "".join("<string>%s</string>" % _xml_escape(a) for a in argv)
    env_path = ":".join([
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        os.path.expanduser("~/.local/bin"),
    ])
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n"
            "<plist version=\"1.0\"><dict>\n"
            "  <key>Label</key><string>%s</string>\n"
            "  <key>ProgramArguments</key><array>%s</array>\n"
            "  <key>WorkingDirectory</key><string>%s</string>\n"
            "  <key>EnvironmentVariables</key><dict><key>PATH</key><string>%s</string></dict>\n"
            "  <key>StartCalendarInterval</key><array>\n%s  </array>\n"
            "  <key>RunAtLoad</key><%s/>\n"
            "  <key>StandardErrorPath</key><string>%s</string>\n"
            "</dict></plist>\n") % (_xml_escape(label), args, _xml_escape(HOME), _xml_escape(env_path),
                                      cal, "true" if at_load else "false", _xml_escape(log))


def macos(action, dry):
    uid = str(os.getuid())
    rc = 0
    todo = wanted() if action == "install" else WHEN
    for name in RETIRED:                    # leftover agents of retired jobs are taken off by install and remove
        if action in ("install", "remove"):
            label = "org.kaiju.%s" % name
            path = os.path.join(AGENT_DIR, label + ".plist")
            if os.path.exists(path):
                _run(["launchctl", "bootout", "gui/%s/%s" % (uid, label)], dry)
                print(("would remove " if dry else "removing ") + path)
                if not dry:
                    os.remove(path)
    for name, j in todo.items():
        label = "org.kaiju.%s" % name
        path = os.path.join(AGENT_DIR, label + ".plist")
        if action == "status":
            _run(["launchctl", "print", "gui/%s/%s" % (uid, label)], False)
        elif action == "install":
            from kaiju import store
            log_dir = os.path.join(store.ROOT, "logs")
            if not dry:
                os.makedirs(log_dir, exist_ok=True)
            _write(path, _plist(label, _cmd(name), _intervals(j), j["at_load"],
                                os.path.join(log_dir, "%s.launchd.log" % name)), dry)
            bootout_cmd = ["launchctl", "bootout", "gui/%s/%s" % (uid, label)]
            bootstrap_cmd = ["launchctl", "bootstrap", "gui/" + uid, path]
            if dry:
                _run(bootout_cmd, True)
                _run(bootstrap_cmd, True)
            else:
                subprocess.run(bootout_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                print("running: " + " ".join(bootstrap_cmd))
                r = subprocess.run(bootstrap_cmd, check=False)
                if r.returncode != 0:
                    print("launchctl bootstrap failed (exit %d) for %s" % (r.returncode, path), file=sys.stderr)
                    rc = 1
        else:
            _run(["launchctl", "bootout", "gui/%s/%s" % (uid, label)], dry)
            print(("would remove " if dry else "removing ") + path)
            if not dry and os.path.exists(path):
                os.remove(path)
    return rc


# ---- Windows: Task Scheduler ---------------------------------------------------
DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


def _ps_task(name, j):
    """One Register-ScheduledTask call: StartWhenAvailable runs a job missed while the computer was off."""
    q = lambda x: x.replace("'", "''")      # a single quote inside a PowerShell '...' string
    exe, args = q(_cmd(name)[0]), q(_quoted(_cmd(name)[1:]))
    if "ny" in j:
        days, h, m = _ny_weekdays(j)
        trig = "New-ScheduledTaskTrigger -Weekly -DaysOfWeek %s -At %02d:%02d" % (",".join(DAYS[d] for d in days), h, m)
    elif "weekday" in j:
        trig = "New-ScheduledTaskTrigger -Weekly -DaysOfWeek %s -At %02d:%02d" % (DAYS[j["weekday"]], *j["at"])
    else:
        trig = "New-ScheduledTaskTrigger -Daily -At %02d:%02d" % j["at"]
    trig = "@((%s)%s)" % (trig, ", (New-ScheduledTaskTrigger -AtLogOn)" if j["at_load"] else "")
    return ("Register-ScheduledTask -TaskName 'Kaiju %s' -Force "
            "-Action (New-ScheduledTaskAction -Execute '%s' -Argument '%s' -WorkingDirectory '%s') "
            "-Trigger %s -Description '%s' "
            "-Settings (New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries "
            "-DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew) | Out-Null"
            % (name, exe, args, q(HOME), trig, q(_desc(name))))


def windows(action, dry):
    if action == "status":
        _run(["powershell", "-NoProfile", "-Command",
              "Get-ScheduledTask -TaskName 'Kaiju*' | Get-ScheduledTaskInfo | "
              "Select-Object TaskName, LastRunTime, LastTaskResult, NextRunTime"], False)
    elif action == "install":
        for name in RETIRED:
            _run(["powershell", "-NoProfile", "-Command",
                  "Unregister-ScheduledTask -TaskName 'Kaiju %s' -Confirm:$false -ErrorAction SilentlyContinue" % name], dry)
        for name, j in wanted().items():
            _run(["powershell", "-NoProfile", "-Command", _ps_task(name, j)], dry)
    else:
        _run(["powershell", "-NoProfile", "-Command",
              "Get-ScheduledTask -TaskName 'Kaiju*' | Unregister-ScheduledTask -Confirm:$false"], dry)


def main(argv):
    if not argv or argv[0] not in ("status", "install", "remove"):
        print(__doc__)
        return 2
    action, dry = argv[0], "--dry-run" in argv
    if sys.platform.startswith("linux"):
        return linux(action, dry) or 0
    elif sys.platform == "darwin":
        return macos(action, dry) or 0
    elif sys.platform.startswith("win"):
        return windows(action, dry) or 0
    else:
        print("no scheduler support for %s" % sys.platform)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
