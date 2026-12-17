"""BIS effective exchange rates.

Two things the research wave established and one this adapter adds:

- **The v2 API answers; v1 returns 406.** The documented v1 path is still
  advertised, so a client written against it fails on content negotiation
  rather than on a missing endpoint, which reads like a client bug.
- **BIS terms require attribution** - recorded on the registry entry, and it is
  the licence axis, not the tier, that carries it.
- **The baskets are reweighted every three years.** That is a *structural
  break*, not a revision. Anything fitting a relationship across a reweight is
  fitting across two different measurements, and the relationship library must
  be told rather than left to discover it as a broken fit.
"""

import csv as _csv
import datetime as _dt
import io as _io

from . import Series, adapter
from .. import net

URL = ("https://stats.bis.org/api/v2/data/dataflow/BIS/WS_EER/1.0/"
       "M.%s.B.%s?format=csv%s")

# type -> (code, label). Nominal and real broad baskets.
TYPES = [("N", "nominal"), ("R", "real")]

ECONOMIES = ["US", "XM", "JP", "GB", "CH", "CN", "TR", "BR", "IN", "KR", "MX"]


def parse_bis_csv(text):
    """-> ({date: value}, title). Column *names* are checked, not positions."""
    lines = [ln for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    if not lines:
        return {}, None
    head = lines[0].split(",")
    try:
        i_t, i_v = head.index("TIME_PERIOD"), head.index("OBS_VALUE")
    except ValueError:
        raise net.NetError("BIS CSV header changed: %r" % (head[:12],))
    i_title = head.index("TITLE_TS") if "TITLE_TS" in head else None
    obs, title = {}, None
    for ln in lines[1:]:
        f = ln.split(",")
        if len(f) <= max(i_t, i_v) or not f[i_v]:
            continue
        per = f[i_t]
        if len(per) != 7 or per[4] != "-":
            continue
        try:
            obs[_dt.date(int(per[:4]), int(per[5:7]), 1)] = float(f[i_v])
        except ValueError:
            continue
        if title is None and i_title is not None and len(f) > i_title:
            title = f[i_title]
    return obs, title


@adapter("bis")
def fetch(ctx):
    window = "" if ctx.backfill else "&lastNObservations=36"
    for code, label in TYPES:
        for area in ECONOMIES:
            try:
                text, _ = net.get_text(URL % (code, area, window), timeout=120)
            except net.NetError as e:
                if e.status == 404:
                    # A missing economy is a coverage fact, not a failure.
                    continue
                raise
            obs, title = parse_bis_csv(text)
            if not obs:
                continue
            yield Series("EER_%s_%s" % (code, area), obs,
                         title=title or "%s effective exchange rate, %s broad"
                                        % (area, label),
                         unit="index", freq="M", revising=True,
                         revision_window_days=200)


# ---------------------------------------------------------------------------
# Central bank policy rates: dataflow WS_CBPOL (batch rates-gaps). Tier A.
#
# One dataflow, 49 economies (checked live 2026-11-05: the monthly listing has
# 49 REF_AREA values and every one of them also answers a DAILY key). Daily is
# the finest frequency offered, so daily is what is stored; the monthly key is
# only used to list the economies and to read each one's title.
#
# Traps found live and handled here:
#
# - **The whole-flow download is silently truncated.** `D.` for all economies
#   returned HTTP 200 with 203 MB and 373,963 rows, stopping alphabetically in
#   the middle of Japan (JP ends 1960-02-03). A client that trusts the 200 would
#   store half of Japan and no one after it. So this adapter asks per economy.
# - **Several economies end for a reason.** AT, BE, DE, ES, FR, IT, NL, PT end
#   on 1998-12-31 and GR on 2000-12-31 (they joined the euro; the euro area is
#   XM), HR ends 2022-12-31. Their history is stored; the last date is a fact
#   about the economy, not a stale feed.
# - **OBS_VALUE can be the string NaN** (BE, HR, PH carry them). Dropped.
# - **The metadata columns are large.** `detail=dataonly` returns four columns
#   (FREQ, REF_AREA, TIME_PERIOD, OBS_VALUE): US daily from 1954 is 548 KB
#   instead of tens of MB. Titles come from the one small monthly listing.
# - The BIS COMPILATION column carries a break note per economy (for example
#   the US rate is the Fed Funds effective rate before 1985-12-19 and the
#   target mid-point after). A level series across such a break is two
#   measurements; the note is not stored here, read it in the dataflow.
#
# Terms (tier A): the BIS Data Portal's "Terms of permitted use of BIS
# statistics": "The use of the statistics is unrestricted, provided that: if the
# statistics are reproduced, the BIS must be cited ...", read 2026-11-05.
# ---------------------------------------------------------------------------

CBPOL_BASE = "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/%s?format=csv%s"
CBPOL_LIST = CBPOL_BASE % ("M.", "&lastNObservations=1")
CBPOL_NIGHTLY_OBS = 90      # daily observations asked for per economy on a nightly run
CBPOL_MIN_AREAS = 40        # the dataflow lists 49; far fewer means the listing changed


def parse_cbpol_areas(text):
    """The monthly listing -> {area: title}. Raises when the header changed or too few economies came back."""
    rows = list(_csv.DictReader(_io.StringIO(text)))
    if not rows or "REF_AREA" not in rows[0] or "TITLE" not in rows[0]:
        raise net.NetError("BIS WS_CBPOL listing header changed: %r" % (list(rows[0])[:8] if rows else text[:80],))
    out = {}
    for r in rows:
        if r["REF_AREA"]:
            title = (r["TITLE"] or "").strip().replace("Monthly - End of period", "Daily - End of period")
            out[r["REF_AREA"]] = title
    if len(out) < CBPOL_MIN_AREAS:
        raise net.NetError("BIS WS_CBPOL lists %d economies, expected about 49" % len(out))
    return out


def parse_cbpol_daily(text, area, allow_empty=False):
    """`detail=dataonly` CSV -> {date: percent}. NaN and blanks are dropped; an answer with no
    usable observation raises rather than returning an empty series quietly. `allow_empty` is for the nightly
    window of an economy whose series has ended in NaN rows (found live: HR, last 90 rows all NaN): rows came
    back, none held a number, and that is a fact about the economy, not a broken feed."""
    rows = list(_csv.DictReader(_io.StringIO(text)))
    if not rows or not {"REF_AREA", "TIME_PERIOD", "OBS_VALUE"} <= set(rows[0]):
        raise net.NetError("BIS WS_CBPOL daily header changed for %s: %r" % (area, text[:100]))
    obs = {}
    for r in rows:
        if r["REF_AREA"] != area:
            raise net.NetError("BIS WS_CBPOL asked for %s, got %s" % (area, r["REF_AREA"]))
        v = r["OBS_VALUE"]
        if v in ("", "NaN"):
            continue
        try:
            obs[_dt.date.fromisoformat(r["TIME_PERIOD"])] = float(v)
        except ValueError:
            continue
    if not obs and not allow_empty:
        raise net.NetError("BIS WS_CBPOL gave no usable daily observation for %s" % area)
    return obs


@adapter("bis_cbpol")
def fetch_cbpol(ctx):
    text, _ = net.get_text(CBPOL_LIST, timeout=120)
    areas = parse_cbpol_areas(text)
    window = "&detail=dataonly" + ("" if ctx.backfill else "&lastNObservations=%d" % CBPOL_NIGHTLY_OBS)
    for area in sorted(areas):
        body, _ = net.get_text(CBPOL_BASE % ("D." + area, window), timeout=180)
        obs = parse_cbpol_daily(body, area, allow_empty=not ctx.backfill)
        if not obs:
            ctx.note("bis_cbpol", "%s: the last %d daily rows are all NaN (series has ended), nothing new"
                     % (area, CBPOL_NIGHTLY_OBS))
            continue
        yield Series("CBPOL_D_%s" % area, obs,
                     title=areas[area] or "Central bank policy rate - %s - Daily" % area,
                     unit="percent", freq="D")
