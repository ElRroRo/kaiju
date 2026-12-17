"""Identified macro shocks, so a transmission can have an origin.

**Why this source exists at all.** Every other channel in Kaiju needs the thing
that moved to already be in the graph. An input-output edge needs two
industries; a `transmits_to` edge needs two indicator families that some
economy measures. A CPI print has neither, so the honest answer to "what moved
US inflation" was a list of things that lead it - never a thing that *caused*
it.

An identified shock is different in kind. It is constructed, in a published
paper, to be exogenous to the variable it is being regressed on: a monetary
surprise measured in a thirty-minute window around an FOMC statement cannot be
caused by next quarter's inflation. So the shock supplies the origin the graph
could not, and the response estimated against it carries a causal reading the
correlational layers deliberately do not claim.

**This is the bulk-file exception, taken deliberately and recorded here.** The
data policy says an archive download needs the owner's approval with size and
cadence stated. Approved 2026-08-26 for these, and they are small and
periodic rather than archives:

    Gilchrist-Zakrajsek excess bond premium  federalreserve.gov  ~40 KB
    Jarocinski-Karadi MP and CBI shocks      github.com          ~21 KB
    Bauer-Swanson monetary policy surprises  frbsf.org          ~295 KB
    Kanzig OPEC oil supply news              github.com         ~108 KB
    NY Fed GSCPI                             newyorkfed.org     ~104 KB

Monthly to irregular, ~565 KB in total, six requests a month.

**GSCPI cost a dependency, and the cost is recorded rather than buried.** The
NY Fed serves a legacy OLE2 workbook under an `.xlsx` name, which pandas can
only open through `xlrd`. That package was added to Kaiju's venv - the
venv the nightly snapshotter runs in - on 2026-08-26. It is 96 KB, pure Python
and read-only; the alternative was to keep a supply-chain pressure index out of
a system whose whole premise is that the disruption you were not watching is
the thing that moves your book.

One publisher was approved and is **not** adopted, recorded so that nobody
re-derives the reason:

    Baumeister-Hamilton   the datasets page is a Google Site that renders its
                          links in JavaScript, so there is no stable URL to
                          fetch. Scraping a rendered page is exactly the
                          fragile coupling the API-first policy exists to
                          avoid.

**These are Tier 2, not Tier 1, and the registry says so.** They are
academic-maintained rather than official statistics: an author can stop
updating one without announcing it, and the series is re-estimated on each
vintage rather than revised in the ordinary way. That is what `revising` is
set for, and why the calendar should never treat one as overdue the way it
treats a statistical release.

Pure ASCII by project convention.
"""

import datetime as _dt
import io
import json
import re

from . import Series, adapter
from .. import net

EBP_URL = ("https://www.federalreserve.gov/econres/notes/feds-notes/"
           "ebp_csv.csv")
JK_URL = ("https://raw.githubusercontent.com/marekjarocinski/"
          "jkshocks_update_fed_202401/main/shocks_fed_jk_m.csv")
BS_URL = ("https://www.frbsf.org/wp-content/uploads/"
          "monetary-policy-surprises-data.xlsx")
KANZIG_REPO = "dkaenzig/oilsupplynews"
KANZIG_TREE = ("https://api.github.com/repos/%s/git/trees/master?recursive=1"
               % KANZIG_REPO)
KANZIG_RAW = ("https://raw.githubusercontent.com/%s/master/%%s" % KANZIG_REPO)
GSCPI_URL = ("https://www.newyorkfed.org/medialibrary/research/interactives/"
             "gscpi/downloads/gscpi_data.xlsx")
GSCPI_SHEET = "GSCPI Monthly Data"

# A vintaged filename like `oilSupplyNewsShocks_2025M12.xlsx`.
_VINTAGE = re.compile(r"oilSupplyNewsShocks_(\d{4})M(\d{2})\.xlsx$")


def _month(year, month):
    return _dt.date(int(year), int(month), 1)


def _sheet(body, name, skiprows=0, header=0):
    import pandas as pd
    return pd.ExcelFile(io.BytesIO(body)).parse(name, skiprows=skiprows,
                                                header=header)


def _finite(pairs):
    """Drop NaN and infinities rather than storing them as observations."""
    out = {}
    for d, v in pairs:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f != f or f in (float("inf"), float("-inf")):
            continue
        out[d] = f
    return out


def fetch_ebp():
    """Gilchrist-Zakrajsek credit spread and excess bond premium, monthly.

    Simon Gilchrist and Egon Zakrajsek, "Credit Spreads and Business Cycle
    Fluctuations", *American Economic Review* 102(4): 1692-1720 (2012), kept
    current by Federal Reserve Board staff since the 2016 FEDS Note.

    The excess bond premium is the part of the corporate spread that is NOT
    explained by expected default - the risk-appetite component - which is why
    it belongs here and the raw spread does not stand in for it.
    """
    body, _meta = net.get(EBP_URL, timeout=90)
    text = body.decode("utf-8", "replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    head = [h.strip().lower() for h in lines[0].split(",")]
    if head[:3] != ["date", "gz_spread", "ebp"]:
        raise net.NetError("EBP header changed: %r" % (head[:4],))
    spread, ebp = [], []
    for ln in lines[1:]:
        f = ln.split(",")
        if len(f) < 3:
            continue
        # The Board published m/d/yyyy until 2026, then switched to ISO yyyy-mm-dd;
        # read both, so a format change can't silently empty the series again.
        try:
            if "-" in f[0]:
                yyyy, mm, dd = f[0].split("-")
            else:
                mm, dd, yyyy = f[0].split("/")
        except ValueError:
            continue
        d = _month(yyyy, mm)
        spread.append((d, f[1]))
        ebp.append((d, f[2]))
    ebp_obs = _finite(ebp)
    if len(ebp_obs) < 400:
        raise net.NetError("EBP returned %d months; expected 400+"
                           % len(ebp_obs))
    return [
        Series("GZ_EBP", ebp_obs,
               title="Excess bond premium (Gilchrist-Zakrajsek)",
               unit="pct", freq="M", revising=True,
               revision_window_days=400),
        Series("GZ_SPREAD", _finite(spread),
               title="GZ corporate credit spread",
               unit="pct", freq="M", revising=True,
               revision_window_days=400),
    ]


def fetch_jarocinski_karadi():
    """Monetary policy and central-bank-information shocks, monthly.

    Marek Jarocinski and Peter Karadi, "Deconstructing Monetary Policy
    Surprises - The Role of Information Shocks", *AEJ: Macroeconomics* 12(2):
    1-43 (2020).

    **Two series, and conflating them is the mistake the paper exists to
    prevent.** A tightening surprise that moves rates up and equities down is
    policy; one that moves both up is the central bank revealing it knows
    something good about the economy. Regressing output on the sum of the two
    is how the literature spent years finding that tightening raises output.
    """
    body, _meta = net.get(JK_URL, timeout=90)
    text = body.decode("utf-8", "replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    head = [h.strip() for h in lines[0].split(",")]
    for need in ("year", "month", "MP_median", "CBI_median"):
        if need not in head:
            raise net.NetError("JK header lacks %r: %r" % (need, head))
    idx = {h: i for i, h in enumerate(head)}
    mp, cbi = [], []
    for ln in lines[1:]:
        f = ln.split(",")
        if len(f) < len(head):
            continue
        d = _month(f[idx["year"]], f[idx["month"]])
        mp.append((d, f[idx["MP_median"]]))
        cbi.append((d, f[idx["CBI_median"]]))
    obs = _finite(mp)
    if len(obs) < 200:
        raise net.NetError("JK returned %d months; expected 200+" % len(obs))
    return [
        Series("JK_MP", obs,
               title="Monetary policy shock, sign-restricted "
                     "(Jarocinski-Karadi)",
               unit="pct", freq="M", revising=True,
               revision_window_days=800),
        Series("JK_CBI", _finite(cbi),
               title="Central bank information shock (Jarocinski-Karadi)",
               unit="pct", freq="M", revising=True,
               revision_window_days=800),
    ]


def fetch_bauer_swanson():
    """Monetary policy surprises, raw and news-orthogonalised, monthly.

    Michael Bauer and Eric Swanson, "A Reassessment of Monetary Policy
    Surprises and High-Frequency Identification", *NBER Macroeconomics Annual*
    37 (2023), maintained by the San Francisco Fed.

    `MPS_ORTH` is the surprise with the predictable-from-public-news component
    removed, which is the paper's central point: a raw surprise is partly the
    Fed responding to data the market could already see.
    """
    body, _meta = net.get(BS_URL, timeout=120)
    df = _sheet(body, "Monthly (update 2023)")
    cols = [str(c) for c in df.columns]
    for need in ("Year", "Month", "MPS", "MPS_ORTH"):
        if need not in cols:
            raise net.NetError("Bauer-Swanson columns changed: %r" % cols[:8])
    raw, orth = [], []
    for _i, row in df.iterrows():
        try:
            d = _month(row["Year"], row["Month"])
        except (TypeError, ValueError):
            continue
        raw.append((d, row["MPS"]))
        orth.append((d, row["MPS_ORTH"]))
    obs = _finite(orth)
    if len(obs) < 200:
        raise net.NetError("Bauer-Swanson returned %d months; expected 200+"
                           % len(obs))
    return [
        Series("BS_MPS_ORTH", obs,
               title="Monetary policy surprise, orthogonalised "
                     "(Bauer-Swanson)",
               unit="pct", freq="M", revising=True,
               revision_window_days=800),
        Series("BS_MPS", _finite(raw),
               title="Monetary policy surprise, raw (Bauer-Swanson)",
               unit="pct", freq="M", revising=True,
               revision_window_days=800),
    ]


def latest_kanzig_vintage(tree_json):
    """The newest `oilSupplyNewsShocks_YYYYMmm.xlsx` in the repo listing.

    The author publishes each extension as a NEW file rather than overwriting
    one, so a hardcoded filename silently freezes at whatever vintage was
    current the day it was written - which is the failure this whole piece of
    work exists to stop repeating.
    """
    best, best_key = None, None
    for entry in (tree_json.get("tree") or []):
        if entry.get("type") != "blob":
            continue
        m = _VINTAGE.search(entry.get("path") or "")
        if not m:
            continue
        key = (int(m.group(1)), int(m.group(2)))
        if best_key is None or key > best_key:
            best, best_key = entry["path"], key
    return best


def fetch_kanzig():
    """OPEC oil supply news shocks, monthly.

    Diego Kanzig, "The Macroeconomic Effects of Oil Supply News: Evidence from
    OPEC Announcements", *American Economic Review* 111(4): 1092-1125 (2021).
    Licensed CC BY 4.0.

    This is the shock that separates "oil rose because supply was cut" from
    "oil rose because the world is growing", and the two have opposite
    implications for everything downstream - which is why an oil PRICE series
    is not a substitute for it.
    """
    body, _meta = net.get(KANZIG_TREE, timeout=90)
    path = latest_kanzig_vintage(json.loads(body))
    if not path:
        raise net.NetError("no oilSupplyNewsShocks vintage found in %s"
                           % KANZIG_REPO)
    body, _meta = net.get(KANZIG_RAW % path, timeout=120)
    df = _sheet(body, "Monthly")
    cols = [str(c) for c in df.columns]
    if "Oil supply news shock" not in cols:
        raise net.NetError("Kanzig columns changed: %r" % cols[:6])
    rows = []
    for _i, row in df.iterrows():
        m = re.match(r"^\s*(\d{4})M(\d{1,2})\s*$", str(row["Date"]))
        if not m:
            continue
        rows.append((_month(m.group(1), m.group(2)),
                     row["Oil supply news shock"]))
    obs = _finite(rows)
    if len(obs) < 300:
        raise net.NetError("Kanzig returned %d months; expected 300+"
                           % len(obs))
    return [Series("KANZIG_OIL_NEWS", obs,
                   title="Oil supply news shock, OPEC announcements (Kanzig)",
                   unit="pct", freq="M", revising=True,
                   revision_window_days=800)]


def fetch_gscpi():
    """NY Fed Global Supply Chain Pressure Index, monthly.

    The NY Fed serves a legacy OLE2 workbook under an `.xlsx` name, so pandas
    can only open it through `xlrd`, which was added to the venv on 2026-08-26
    for exactly this.

    **The sheet is a page layout, not a table.** Row 0 carries `Date` and
    `GSCPI` in the first two columns, rows 1-4 carry the newsroom's letterhead
    in the FOURTH column while the first two are blank, and the data starts at
    row 5. Reading it with a header row gives four columns named `Unnamed`, so
    it is read headerless and the date column is parsed by trying, which also
    means a row of letterhead is skipped by failing to be a date rather than by
    a hardcoded offset that the next redesign would silently shift.
    """
    body, _meta = net.get(GSCPI_URL, timeout=120)
    try:
        import xlrd  # noqa: F401
    except ImportError:
        raise net.NetError(
            "GSCPI is a legacy OLE2 .xls served under an .xlsx name and needs "
            "`xlrd` in the venv; see this module's docstring")
    import pandas as pd

    df = _sheet(body, GSCPI_SHEET, header=None)
    if df.shape[1] < 2:
        raise net.NetError("GSCPI sheet has %d columns, expected at least 2"
                           % df.shape[1])
    rows = []
    for _i, row in df.iterrows():
        raw = row[0]
        try:
            d = pd.to_datetime(raw, dayfirst=True)
        except Exception:
            continue
        if d is None or pd.isna(d):
            continue
        # The file dates each month by its LAST day; every other monthly series
        # in the store is keyed to the first, and mixing the two would put the
        # index a month away from everything it is compared against.
        rows.append((_dt.date(d.year, d.month, 1), row[1]))
    obs = _finite(rows)
    if len(obs) < 240:
        raise net.NetError("GSCPI returned %d months; expected 240+ back to "
                           "1997" % len(obs))
    return [Series("GSCPI", obs,
                   title="Global Supply Chain Pressure Index (NY Fed)",
                   unit="index", freq="M", revising=True,
                   revision_window_days=400)]


# Each is fetched independently so one dead author page cannot take the other
# three down - the same argument `kaiju.snapshot` makes for whole sources,
# applied inside a source that is really four unrelated publishers.
PARTS = (
    ("Gilchrist-Zakrajsek excess bond premium", fetch_ebp),
    ("Jarocinski-Karadi monetary shocks", fetch_jarocinski_karadi),
    ("Bauer-Swanson monetary surprises", fetch_bauer_swanson),
    ("Kanzig oil supply news", fetch_kanzig),
    ("NY Fed GSCPI", fetch_gscpi),
)


@adapter("shocks")
def fetch(ctx):
    failures = []
    got = 0
    for name, fn in PARTS:
        try:
            for series in fn():
                got += 1
                yield series
        except Exception as exc:
            failures.append("%s: %s" % (name, exc))
    for text in failures:
        ctx.note("shocks", text)
    # Fail loudly only when the WHOLE source is dead. One author who stopped
    # publishing is a note; four is a source that has died, and a silently
    # dead source looks exactly like a quiet one.
    if not got:
        raise net.NetError("every shock publisher failed: %s"
                           % "; ".join(failures))
