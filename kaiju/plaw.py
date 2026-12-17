"""Signed laws' page counts (GovInfo package summaries), kept beside the store.

The text store keeps a law's title only, so it cannot tell an omnibus from a 2-page act. `tools/plaw_pages.py` fills
KAIJU_DATA/govinfo/plaw_pages.json from GovInfo; `pages(package_id)` reads it, and with `fetch=True` asks GovInfo
for a law not yet in it (a law signed since the last fill). A law's length is fixed when it is published, so it may
be used on any day the law itself is visible. Unknown is None, never 0. Pure ASCII.
"""
import json
import os
import threading

_LOCK = threading.RLock()        # pages() holds it across load() and save() (a reviewer, review turn 5: a Lock deadlocked)
_MEM = {"path": None, "mtime": None, "data": {}}


def path():
    return os.path.join(os.environ.get("KAIJU_DATA") or os.path.expanduser("~/kaiju-data"), "govinfo", "plaw_pages.json")


def load():
    p = path()
    try:
        st = os.stat(p)
        m = (st.st_mtime_ns, st.st_size)       # Windows' clock ticks every ~15 ms: the time alone can miss a rewrite
    except OSError:
        return {}
    with _LOCK:
        if _MEM["path"] != p or _MEM["mtime"] != m:
            with open(p) as f:
                _MEM.update(path=p, mtime=m, data=json.load(f))
        return dict(_MEM["data"])


def save(d):
    p = path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())
    with open(tmp, "w") as f:
        json.dump(d, f, sort_keys=True)
    with _LOCK:
        os.replace(tmp, p)
        st = os.stat(p)
        _MEM.update(path=p, mtime=(st.st_mtime_ns, st.st_size), data=dict(d))   # what was just written is current


_MISSED = set()


def pages(package_id, fetch=False):
    """Pages of a PLAW package ("PLAW-114publ113" or "govinfo:PLAW-114publ113"), or None when unknown."""
    pid = package_id.split(":", 1)[-1]
    got = load().get(pid)
    if got is None and fetch and pid not in _MISSED:
        try:
            from .textsources import apikeyed
            apikeyed.key_for("govinfo")             # no key: say so once, never try again in this process
            d = apikeyed.get_json("govinfo", "https://api.govinfo.gov/packages/%s/summary" % pid)
            got = int(d.get("pages") or 0)
        except Exception:
            _MISSED.add(pid)                        # one failed lookup per law per process, not one per page view
            return None
        with _LOCK:
            d = load()
            d[pid] = got
            save(d)
    return got or None
