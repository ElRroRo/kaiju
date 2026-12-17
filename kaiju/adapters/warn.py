"""WARN Act layoff notices, summed into monthly series by state.

The WARN Act makes an employer of 100 or more give 60 days' notice of a plant
closing or mass layoff to the STATE. Big Local News (Stanford) scrapes every
state portal and publishes one integrated CSV (about 20 MB, refreshed every few
hours, with an ETag). Kaiju sums it by state, because a
notice filed today is a layoff about two months ahead: a leading labour signal
by state.

Kept from the reader this adapter was written from: the file,
the required columns, and the rule that SUPERSEDED versions are dropped (a
notice amended twice must count once).

Series (monthly, by the month of `notice_date`):
  WARN_JOBS_US, WARN_NOTICES_US, WARN_CLOSURES_US, and WARN_JOBS_<state>.

**Revising.** States post late and amend, so a month's count grows for months.
Stored as revising, so each nightly pull is a vintage. History before Kaiju
began pulling is pseudo-real-time (today's knowledge of the past): the paper's
tier-2 caveat applies.

Conditional GET (`ctx.cached_get`): the 20 MB moves only when the file changed.

Pure ASCII by project convention.
"""

import collections
import csv
import datetime as _dt
import io

from . import Series, adapter
from .. import net

URL = ("https://raw.githubusercontent.com/biglocalnews/warn-github-flow/transformer/"
       "data/warn-transformer/processed/integrated.csv")
REQUIRED = ("hash_id", "notice_date", "postal_code", "company", "jobs", "is_closure", "is_superseded")
FIRST = _dt.date(2005, 1, 1)


def aggregate(text, today=None):
    """CSV text -> {code: (title, {month: value})}; superseded versions dropped."""
    today = today or _dt.date.today()
    rd = csv.DictReader(io.StringIO(text))
    missing = [c for c in REQUIRED if c not in (rd.fieldnames or ())]
    if missing:
        raise net.NetError("WARN integrated file lost columns %s: the layout changed" % ", ".join(missing))
    jobs = collections.defaultdict(lambda: collections.defaultdict(float))
    notices = collections.defaultdict(lambda: collections.defaultdict(float))
    closures = collections.defaultdict(lambda: collections.defaultdict(float))
    for r in rd:
        if (r.get("is_superseded") or "").strip().upper() == "TRUE":
            continue
        try:
            d = _dt.date.fromisoformat((r.get("notice_date") or "")[:10])
        except ValueError:
            continue
        if d < FIRST or d > today:
            continue
        m = d.replace(day=1)
        st = (r.get("postal_code") or "").strip().upper()
        try:
            j = float(r.get("jobs") or 0)
        except ValueError:
            j = 0.0
        for key in ("US", st):
            if not key:
                continue
            jobs[key][m] += j
            notices[key][m] += 1
            if (r.get("is_closure") or "").strip().upper() == "TRUE":
                closures[key][m] += 1
    out = {"WARN_JOBS_US": ("WARN notices: jobs affected, United States, by notice month", dict(jobs["US"])),
           "WARN_NOTICES_US": ("WARN notices filed, United States, by notice month", dict(notices["US"])),
           "WARN_CLOSURES_US": ("WARN notices that are plant closures, United States", dict(closures["US"]))}
    for st, obs in jobs.items():
        if st != "US" and len(obs) >= 12:
            out["WARN_JOBS_" + st] = ("WARN notices: jobs affected, %s, by notice month" % st, dict(obs))
    return out


@adapter("warn")
def fetch(ctx):
    body, meta = ctx.cached_get(URL, timeout=300)
    if body is None:                    # 304: unchanged since the last pull
        ctx.mark_unchanged("WARN integrated file unchanged since the last pull (HTTP 304)")
        return
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    for code, (title, obs) in sorted(aggregate(text).items()):
        unit = "notices" if "NOTICES" in code or "CLOSURES" in code else "jobs"
        yield Series(code, obs, title=title + " (Big Local News integrated WARN file)", unit=unit, freq="M",
                     revising=True, revision_window_days=365)
