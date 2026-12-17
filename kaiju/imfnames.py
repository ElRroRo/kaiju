"""Plain English for the IMF's dimension codes, read off the IMF's own DSDs.

`kaiju/adapters/imf.py` builds a title as `<dataflow label>, <country>,
<indicator code>` and pastes the indicator code in raw. That produced

    International trade in goods, DEU, MG
    International trade in goods, DEU, XG

for two series that are **imports** and **exports** - opposite signs, and
indistinguishable on screen. It is not a corner of the store: 3,863 of the
4,218 IMF series, about a quarter of everything Kaiju holds, end in a code
like this, and they are what a transmission row lands on.

**The adapter's docstring said this was impossible, and it was half right.**
`codelist/IMF.STA/CL_INDICATOR/latest` still answers 204 and every wrapper
written against it is still dead. But

    datastructure/IMF.STA/DSD_<FLOW>/latest?references=all

answers 200 with fifty codelists in it, names included, for six of the ten
dataflows Kaiju fetches. `?references=all` is the whole difference.

Three things that cost a wrong answer here:

  * **Never merge the codelists.** A DSD carries fifty of them and the same
    token means different things in different ones. Merged, `U` resolved to
    "Low reliability" - an observation-status code - when the LS dataflow
    means "Unemployment rate" by it. Only `CL_<FLOW>_INDICATOR` is read.
  * **Never trust a position.** The backfill matches every segment of a
    series code against that flow's indicator codelist and takes what
    matches, so a dimension order that shifts upstream cannot silently
    rename a series to its neighbour's meaning.
  * **Unknown stays unknown.** A code with no published name keeps the code.
    Guessing at a meaning is the one outcome worse than saying too little.

Four dataflows answer 204: `ER`, `PCPS`, `HPD`, `FM`. `ER` and `PCPS` need no
help - `ER`'s single code is restated by its own label, and PCPS is commodity
tickers `kaiju/commodities.py` already names. `HPD` and `FM` carry ten codes
between them and are listed by hand below, each the IMF's own published name.

Pure ASCII by project convention - names are transliterated on the way in,
because the store is ASCII and this machine's Python decodes a stray
non-ASCII source byte as U+FFFD.

    python -m kaiju.imfnames        # refresh the cache, print what resolved
"""

import io
import json
import os
import unicodedata
import xml.etree.ElementTree as ET

from . import commodities, net, store

NS = {"s": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/structure",
      "c": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common"}

DSD_URL = ("https://api.imf.org/external/sdmx/2.1/datastructure/"
           "IMF.STA/DSD_%s/latest?references=all")

# Every dataflow path `adapters/imf.py` fetches, mapped to its short name.
FLOWS = {
    "IMF.STA,CPI": "CPI",
    "IMF.STA,LS": "LS",
    "IMF.STA,PPI": "PPI",
    "IMF.STA,ER": "ER",
    "IMF.STA,EER": "EER",
    "IMF.STA,MFS_MA": "MFS_MA",
    "IMF.STA,ITG": "ITG",
    "PCPS": "PCPS",
    "HPD": "HPD",
    "FM": "FM",
}

# The six whose DSD actually answers. Fetching the other four costs a 204 a
# night and teaches nothing, so they are not asked.
LIVE = ("CPI", "LS", "PPI", "EER", "MFS_MA", "ITG")

CACHE = os.path.join(store.ROOT, "imf_names.json")

# Codes that ARE the dataflow's own label restated. Dropping one is not a
# guess: the CPI dataflow's label is already "Consumer price index", and CPI
# is the one flow with no `CL_CPI_INDICATOR` to read a longer name out of.
REDUNDANT = {
    # The CPI dataflow's own label is "Consumer price index".
    ("CPI", "CPI"),
    # And ER's is "Exchange rate, national currency per US dollar, end of
    # period", which is what XDC_USD says, at greater length.
    ("ER", "XDC_USD"),
}

# The two dataflows whose DSD answers 204 and whose codes are not commodities.
# Each name is the IMF's own, from the published Fiscal Monitor and Historical
# Public Debt definitions. Left short rather than paraphrased.
NAMED = {
    ("HPD", "G63G_S13_POFYGDP"): "General government gross debt, share of GDP",
    ("FM", "G1_S13_POGDP_PT"): "General government revenue, share of GDP",
    ("FM", "G2M_S13_POGDP_PT"): "General government expenditure, share of GDP",
    ("FM", "G63G_S13_POGDP_PT"): "General government gross debt, share of GDP",
    ("FM", "G63N_S13_POGDP_PT"): "General government net debt, share of GDP",
    ("FM", "GNLB_S13_POGDP_PT"): ("General government net lending or "
                                  "borrowing, share of GDP"),
    ("FM", "GPB_S13_POGDP_PT"): ("General government primary balance, "
                                 "share of GDP"),
    ("FM", "CAB_S13_POPGDP_PT"): ("General government cyclically adjusted "
                                  "balance, share of potential GDP"),
    ("FM", "CAPB_S13_POPGDP_PT"): ("General government cyclically adjusted "
                                   "primary balance, share of potential GDP"),
}


def _ascii(text):
    """Transliterate to ASCII, because the store is ASCII."""
    if not text:
        return ""
    return unicodedata.normalize("NFKD", text).encode(
        "ascii", "ignore").decode("ascii").strip()


def _parse(body, flow):
    """`{code: name}` from one DSD, reading ONLY that flow's indicator list."""
    want = "CL_%s_INDICATOR" % flow
    out = {}
    root = ET.fromstring(body)
    for cl in root.findall(".//s:Codelist", NS):
        if cl.get("id") != want:
            continue
        for code in cl.findall("s:Code", NS):
            label = code.find("c:Name", NS)
            if label is not None and label.text:
                out[code.get("id")] = _ascii(label.text)
    return out


def _load_cache():
    try:
        return json.load(io.open(CACHE, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def refresh(ctx=None, verbose=False):
    """Fetch every live DSD and rewrite the cache. Returns what it holds.

    Conditional through `ctx.cached_get` when an adapter runs it, so a nightly
    that changes nothing pays a 304 rather than 20 MB. **A 304 means the cache
    on disk is still the answer** - it is kept, never treated as empty, because
    an empty mapping would quietly retitle the whole store back to codes.
    """
    have = _load_cache()
    got = 0
    for flow in LIVE:
        url = DSD_URL % flow
        try:
            if ctx is not None:
                body, _meta = ctx.cached_get(url, timeout=600)
            else:
                body, _meta = net.get(url, timeout=600)
        except Exception as exc:
            if verbose:
                print("  %-8s fetch failed: %s" % (flow, exc))
            continue
        if body is None:                       # 304, the cache still stands
            if verbose:
                print("  %-8s unchanged" % flow)
            continue
        try:
            found = _parse(body, flow)
        except ET.ParseError as exc:
            if verbose:
                print("  %-8s unparseable: %s" % (flow, exc))
            continue
        if found:
            have[flow] = found
            got += len(found)
        if verbose:
            print("  %-8s %d codes" % (flow, len(found)))
    if got:
        tmp = CACHE + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as fh:
            json.dump(have, fh, indent=1, sort_keys=True)
        os.replace(tmp, CACHE)
    global _MEM
    _MEM = have
    return have


_MEM = None


def names(flow):
    """`{code: name}` for one dataflow, from the on-disk cache."""
    global _MEM
    if _MEM is None:
        _MEM = _load_cache()
    return _MEM.get(FLOWS.get(flow, flow)) or {}


def name(flow, code):
    """A published name for one dimension value, or None.

    None is a real answer and the caller keeps the raw code when it comes
    back. PCPS routes to the commodity table the store already carries rather
    than duplicating sixty tickers here.
    """
    if not code:
        return None
    short = FLOWS.get(flow, flow)
    if short == "PCPS":
        return commodities.PCPS_NAMES.get(code)
    hit = names(flow).get(code)
    if hit:
        return hit
    return NAMED.get((short, code))


def retitle(label, place, code, flow):
    """The title `adapters/imf.py` should have been writing all along.

    `<dataflow label>, <country>, <what it measures>` - and where the code is
    the label restated, `<dataflow label>, <country>`, because printing
    "Consumer price index, ABW, CPI" says it twice and helps nobody.
    """
    short = FLOWS.get(flow, flow)
    what = name(flow, code)
    if what is None and (short, code) in REDUNDANT:
        what = ""
    elif what is None:
        what = code or ""
    named = ", ".join(x for x in (place, what) if x)
    return "%s, %s" % (label, named or "-")


def indicator_in(flow, parts):
    """Which segment of a stored series code is the indicator.

    Position would be the obvious way and is the wrong one: which dimensions a
    dataflow populates is its own business, and an upstream reshuffle would
    rename every series to its neighbour's meaning without a word. Matching
    against the published codes cannot do that - an unrecognised segment is
    simply not the indicator, and the series keeps the title it had.
    """
    short = FLOWS.get(flow, flow)
    for part in parts:
        # Through `name()`, not the cache directly, so PCPS reaches the
        # commodity table the same way every other lookup does. Asking the
        # cache alone left 188 commodity series unnamed while their names sat
        # in `commodities.PCPS_NAMES` the whole time.
        if name(flow, part) is not None or (short, part) in REDUNDANT:
            return part
    return None


def main():
    have = refresh(verbose=True)
    print("cache: %s" % CACHE)
    for flow in sorted(have):
        print("  %-8s %d codes" % (flow, len(have[flow])))


if __name__ == "__main__":
    main()
