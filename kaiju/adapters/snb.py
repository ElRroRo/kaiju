"""Swiss National Bank data cubes.

The reason this source is worth a direct adapter is not its coverage but its
**PublishingDate header**: the SNB dates its own release, so Swiss data lands
as `vintage_kind = published` rather than `observed`. Almost nothing else free
does. A design decision cares about the difference, because `observed` only
records when Kaiju happened to look.

Two cubes:
  devkum     - FX rates against CHF, monthly, back to 1914-01
  rendoblim  - Swiss Confederation bond yields by maturity, back to 1988-01,
               a third long-history term structure beside the Fed's GSW and
               the Bundesbank's Svensson, dependent on no shared platform.
"""

import datetime as _dt

from . import Series, adapter
from .. import net, store

BASE = "https://data.snb.ch/api/cube/%s/data/csv/en"

# Held deliberately short. The cube carries ~30 currencies; these are the ones
# a global macro book actually trades against CHF, and every extra series is a
# row in the anomaly scan's multiple-testing family.
FX_KEEP = {"EUR1": ("EUR", 1.0), "USD1": ("USD", 1.0), "GBP1": ("GBP", 1.0),
           "JPY100": ("JPY", 100.0), "CNY100": ("CNY", 100.0),
           "TRY100": ("TRY", 100.0)}

MATURITIES = ("1J", "2J", "5J", "10J", "20J", "30J")


def _month(s):
    y, m = s.split("-")
    return _dt.date(int(y), int(m), 1)


def parse_cube(text):
    """-> (publishing_date, header, [row fields...]).

    The publishing date is parsed rather than skipped: it is the entire reason
    this source is here, and a cube that stopped emitting it would silently
    demote Swiss data to `observed` without anyone noticing.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    pub = None
    start = None
    for i, ln in enumerate(lines):
        f = [c.strip('"') for c in ln.split(";")]
        if f and f[0] == "PublishingDate":
            pub = _dt.datetime.strptime(f[1][:10], "%Y-%m-%d").date()
        if f and f[0] == "Date":
            start = i
            header = f
            break
    if start is None:
        raise net.NetError("SNB cube has no Date header row")
    if pub is None:
        raise net.NetError(
            "SNB cube carried no PublishingDate - the one property this "
            "source is used for. Refusing to store it as a fake vintage.")
    rows = []
    for ln in lines[start + 1:]:
        if not ln.strip():
            continue
        rows.append([c.strip('"') for c in ln.split(";")])
    return pub, header, rows


@adapter("snb")
def fetch(ctx):
    # --- FX -----------------------------------------------------------------
    text, _ = net.get_text(BASE % "devkum", timeout=180)
    pub, _hdr, rows = parse_cube(text)
    fx = {}
    for r in rows:
        if len(r) < 4 or not r[3]:
            continue
        keep = FX_KEEP.get(r[2])
        if not keep:
            continue
        code, scale = keep
        fx.setdefault(code, {})[_month(r[0])] = float(r[3]) / scale
    for code, obs in sorted(fx.items()):
        yield Series("FX_CHF_" + code, obs,
                     title="%s per CHF unit, SNB monthly average" % code,
                     unit="chf", freq="M", revising=True,
                     vintage_kind=store.PUBLISHED, vintage_date=pub,
                     revision_window_days=120)

    # --- Confederation bond yields -----------------------------------------
    text, _ = net.get_text(BASE % "rendoblim", timeout=180)
    pub2, _hdr2, rows2 = parse_cube(text)
    curve = {}
    for r in rows2:
        if len(r) < 3 or not r[2] or r[1] not in MATURITIES:
            continue
        curve.setdefault(r[1], {})[_month(r[0])] = float(r[2])
    for mat, obs in sorted(curve.items()):
        yield Series("CH_GOVT_" + mat.replace("J", "Y"), obs,
                     title="Swiss Confederation bond yield, %s year"
                           % mat.rstrip("J"),
                     unit="pct", freq="M", revising=True,
                     vintage_kind=store.PUBLISHED, vintage_date=pub2,
                     revision_window_days=120)
