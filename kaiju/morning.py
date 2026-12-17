"""The morning list: the answer for the last complete New York trading day, stored once a night (snapshot plan Phase 5).

Runs at the end of the nightly capture. What is stored is the answer as it was that night, with the run's own problems
beside it, so "ten nights without a manual fix" can be read off the files instead of remembered.
    python -m kaiju.morning [YYYY-MM-DD]
Pure ASCII by project convention.
"""
import datetime as _dt
import glob
import json
import os
import sys
import zoneinfo

from . import answer, bursts, textstore

NY = zoneinfo.ZoneInfo("America/New_York")
TOP = 5


def root():
    return os.path.join(os.path.dirname(textstore.root()), "mornings")


def last_complete_day(now=None):
    """The newest trading day that is over in New York (its evening filings are in from 22:00)."""
    ny = (now or _dt.datetime.now(_dt.timezone.utc)).astimezone(NY)
    d = ny.date() if ny.hour >= 22 else ny.date() - _dt.timedelta(days=1)
    while not bursts.is_trading_day(d):
        d -= _dt.timedelta(days=1)
    return d


def build(day=None, problems=(), night=None):
    """Compute and store one morning's list; returns (path, one line for the log). `night`: the night report (nightreport.collect)."""
    day = answer._date(day) if day else last_complete_day()
    a = answer.cached(day, top=TOP)
    try:
        from . import dayreader
        rd = dayreader.cached(day)
    except Exception as e:                  # the bursts stand without the reader
        rd, problems = None, list(problems) + ["day reader: %s" % str(e)[:120]]
    out = {"day": day.isoformat(), "reader": rd, "built_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
           "problems": list(problems), "night": night, "answer": a}
    os.makedirs(root(), exist_ok=True)
    path = os.path.join(root(), day.isoformat() + ".json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, default=str)
    os.replace(tmp, path)
    first = a["stories"][0] if a["stories"] else None
    what = "nothing unusual"
    if a["significant"] and first:
        m = first["members"][0]
        what = ", ".join(first["subject"][:2]) or "%s: %s" % (m.get("sic_label") or m.get("company") or "", (m.get("kind") or "").replace("_", " "))
    told = [s for s in (rd or {}).get("stories", ()) if s["significant"]]
    if told:
        what = ", ".join(told[0]["phrases"][:2])
    mv = a.get("moves") or {}
    checked = bool(mv.get("day")) and mv.get("looked_at", 1 if "significant" in mv else 0) > 0
    m_text = "%s market series moved more than chance" % mv.get("significant", 0) if checked else "no market series checked"
    return path, "morning %s: %s; %s%s%s" % (
        day, what, m_text,
        "; not covered: %s" % ", ".join(a["not_covered"]) if a.get("not_covered") else "", "; %d problems" % len(problems) if problems else "") + (
            "" if night is None else "; night %s (%d clean in a row)" % ("clean" if night["clean"] else "NOT clean", nights()[1] if night["clean"] else 0))


def nights():
    """([(day, night report)] newest first, how many clean nights in a row)."""
    from . import nightreport
    out = []
    for p in sorted(glob.glob(os.path.join(root(), "*.json")), reverse=True):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            out.append((d["day"], d.get("night")))
        except (OSError, ValueError, KeyError):
            out.append((os.path.basename(p)[:-5], None))
    return out, nightreport.streak(out)


def stored():
    """[(day, problems)] of the stored mornings, newest first."""
    out = []
    for p in sorted(glob.glob(os.path.join(root(), "*.json")), reverse=True):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            out.append((d["day"], d["problems"]))
        except (OSError, ValueError, KeyError):
            out.append((os.path.basename(p)[:-5], ["the file could not be read"]))
    return out


if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else None)[1])
