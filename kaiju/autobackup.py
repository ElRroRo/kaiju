"""A verified copy of the whole store before the nightly runs write to it.

    python -m kaiju.autobackup run [--max-age HOURS]     copy, verify, keep; skips when a verified copy is younger
    python -m kaiju.autobackup verify [NAME]             open a kept copy again and compare with its manifest
    python -m kaiju.autobackup list

The copy is `cp --reflink` (copy-on-write): on btrfs it takes no space until the live file changes, so a copy of a
15 GB store costs seconds. It goes to `<backups>/auto/<date-time>`, next to the owner's own backups, on the same disk: it
guards against a bad write, not against a dead disk. What is refetchable (`filing_text`) is not copied. Every copy is
opened and counted before it counts as one: a torn DuckDB file looks exactly like a good one. The text writer lock is
held while copying, so no merge or capture can write in between.

Only this module's own folders (`auto/YYYY-MM-DD-HHMM`) are ever thinned: the newest 30 stay, and the first of each
month. The state of the last run is in `<data>/backup_state.json`, read by the nightly report. Pure ASCII.
"""
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys

from . import textstore

NAME = re.compile(r"\d{4}-\d{2}-\d{2}-\d{4}")
SKIP = {"filing_text", ".backup-staging"}
DATABASES = {"kaiju_meta.duckdb": "SELECT count(*) FROM edge_layer", "kaiju_sync.duckdb": "SELECT count(*) FROM series"}
COUNTS = {"documents": "text/documents", "mentions": "text/mentions", "obs_rev": "obs_rev", "skeleton": "skeleton/codes"}
KEEP = 30
# Room left free after a plain copy (no copy-on-write on this disk): enough that the store can still grow tonight.
MIN_FREE = int(float(os.environ.get("KAIJU_BACKUP_MIN_FREE_GB", "2")) * 2**30)
ATTEMPTS = 3


def data():
    return os.path.dirname(textstore.root())


def home():
    return os.environ.get("KAIJU_BACKUPS") or os.path.join(os.path.expanduser("~"), "kaiju-backups", "auto")


def state_path():
    return os.path.join(data(), "backup_state.json")


def _state(**kw):
    old = {}
    try:
        with open(state_path(), encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        pass
    old.update(kw)
    os.makedirs(data(), exist_ok=True)              # a first run can fail before the store folder exists
    tmp = state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(old, f)
    os.replace(tmp, state_path())


def problem(now=None, max_age_hours=30):
    """One line when the last verified copy is missing or old, else None. For the nightly report."""
    try:
        with open(state_path(), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        return "backup: none made yet"
    now = now or _dt.datetime.now(_dt.timezone.utc)
    ok = s.get("last_ok")
    if not ok:
        return "backup: none made yet (%s)" % s.get("last_error", "")
    age = (now - _dt.datetime.fromisoformat(ok)).total_seconds() / 3600
    if age > max_age_hours:
        return "backup: the last good one is %.0f hours old (%s)" % (age, s.get("last_error") or "no error recorded")
    return None


def copies():
    """Names of kept copies, oldest first."""
    try:
        return sorted(n for n in os.listdir(home()) if NAME.fullmatch(n) and os.path.isdir(os.path.join(home(), n)))
    except OSError:
        return []


def _count(base):
    """Row counts of a store laid out like the live one: {name: rows}. A table that is not there counts None."""
    import duckdb
    out = {}
    for name, rel in COUNTS.items():
        pat = os.path.join(base, rel, "**", "*.parquet")
        con = duckdb.connect()
        try:
            con.execute("SET memory_limit='1GB'")
            out[name] = con.execute("SELECT count(*) FROM read_parquet(?, union_by_name=true)", [pat]).fetchone()[0]
        except Exception:
            out[name] = None
        finally:
            con.close()
    for name, sql in DATABASES.items():
        p = os.path.join(base, name)
        if not os.path.exists(p):
            out[name] = None
            continue
        con = None
        try:
            con = duckdb.connect(p, read_only=True)
            out[name] = con.execute(sql).fetchone()[0]
        except Exception:
            out[name] = None
        finally:
            if con is not None:
                con.close()
    return out


def _size(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    return sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(path) for f in fs)


def _copy(src, dst):
    """Copy-on-write when the disk can (GNU cp on btrfs or XFS, cp -c on APFS); a plain copy only when there is room."""
    clone = (["cp", "-a", "--reflink=always", src, dst] if sys.platform.startswith("linux")
             else ["cp", "-c", "-R", "-p", src, dst] if sys.platform == "darwin" else None)
    if clone:
        r = subprocess.run(clone, capture_output=True, text=True)
        if r.returncode == 0:
            return
    if os.path.exists(dst):
        shutil.rmtree(dst) if os.path.isdir(dst) else os.remove(dst)
    if shutil.disk_usage(os.path.dirname(dst)).free < _size(src) + MIN_FREE:
        raise OSError("no copy-on-write here and not enough free space for a plain copy of %s" % os.path.basename(src))
    if os.path.isdir(src):
        shutil.copytree(src, dst, copy_function=shutil.copy2)
    else:
        shutil.copy2(src, dst)


def make(now=None):
    """Copy and verify once. Returns the new copy's name; raises when it cannot be made or verified."""
    now = now or _dt.datetime.now()
    name = now.strftime("%Y-%m-%d-%H%M")
    inside = os.path.realpath(data()) + os.sep
    if (os.path.realpath(home()) + os.sep).startswith(inside):
        raise OSError("the backup folder %s is inside the store it copies; set KAIJU_BACKUPS elsewhere" % home())
    os.makedirs(home(), exist_ok=True)
    if os.path.exists(os.path.join(home(), name)):
        raise OSError("%s exists already" % name)
    tmp = os.path.join(home(), ".new-" + name)
    last = None
    for attempt in range(1, ATTEMPTS + 1):
        if os.path.isdir(tmp):
            shutil.rmtree(tmp)
        os.makedirs(tmp)
        try:
            with textstore.writer_lock():
                live = _count(data())
                for entry in sorted(os.listdir(data())):
                    if entry not in SKIP and not entry.endswith((".tmp", ".part")):
                        _copy(os.path.join(data(), entry), os.path.join(tmp, entry))
            got = _count(tmp)
            bad = {k: (live[k], got[k]) for k in live if k in COUNTS and live[k] != got[k]}
            for db in DATABASES:
                if os.path.exists(os.path.join(data(), db)) and got[db] is None:
                    bad[db] = ("readable", None)
            if not bad:
                with open(os.path.join(tmp, "manifest.json"), "w", encoding="utf-8") as f:
                    json.dump({"made_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"), "counts": got}, f)
                os.replace(tmp, os.path.join(home(), name))
                return name
            last = "the copy does not match the live store: %s" % bad
        except OSError as e:
            last = str(e)[:200]
    shutil.rmtree(tmp, ignore_errors=True)
    raise OSError(last or "backup failed")


def thin():
    """Drop this module's own oldest copies beyond KEEP, except the first of each month. Returns the names dropped."""
    names = copies()
    first, keep = set(), set(names[-KEEP:])
    for n in names:
        if n[:7] not in {x[:7] for x in first}:
            first.add(n)
    drop = [n for n in names if n not in keep and n not in first]
    for n in drop:
        shutil.rmtree(os.path.join(home(), n))
    return drop


def verify(name=None):
    """Open a kept copy and compare it with its manifest; {"name", "ok", "counts"}."""
    names = copies()
    name = name or (names[-1] if names else None)
    if not name:
        return {"name": None, "ok": False, "counts": {}}
    base = os.path.join(home(), name)
    with open(os.path.join(base, "manifest.json"), encoding="utf-8") as f:
        want = json.load(f)["counts"]
    got = _count(base)
    return {"name": name, "ok": got == want and all(v is not None for v in got.values()), "counts": got}


class _one_at_a_time:
    """Three nightly jobs can start in the same minute after a boot: the second waits and then finds a fresh copy."""

    def __enter__(self):
        from . import filelock
        os.makedirs(home(), exist_ok=True)
        self.fh = open(os.path.join(home(), ".lock"), "w")
        filelock.lock(self.fh)

    def __exit__(self, *exc):
        self.fh.close()
        return False


def run(max_age_hours=0, now=None):
    """Make a copy unless a verified one is younger than `max_age_hours`. Returns (exit code, one line)."""
    with _one_at_a_time():
        return _run(max_age_hours, now)


def _run(max_age_hours, now):
    if max_age_hours:
        names = copies()
        if names:
            t = _dt.datetime.strptime(names[-1], "%Y-%m-%d-%H%M")
            age = ((now or _dt.datetime.now()) - t).total_seconds() / 3600
            if 0 <= age < max_age_hours:
                return 0, "backup: %s is %.1f hours old, kept" % (names[-1], age)
    try:
        name = make(now)
    except Exception as e:
        _state(last_error="%s: %s" % (type(e).__name__, str(e)[:200]), failed_at=_dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"))
        return 1, "backup: FAILED %s" % str(e)[:200]
    _state(last_ok=_dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"), last_name=name, last_error="")
    gone = thin()
    return 0, "backup: %s made and verified%s" % (name, "; thinned %d" % len(gone) if gone else "")


def main(argv):
    cmd = argv[0] if argv else "run"
    if cmd == "list":
        print("\n".join(copies()))
        return 0
    if cmd == "verify":
        v = verify(argv[1] if len(argv) > 1 else None)
        print(json.dumps(v))
        return 0 if v["ok"] else 1
    age = float(argv[argv.index("--max-age") + 1]) if "--max-age" in argv else 0
    code, line = run(age)
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
