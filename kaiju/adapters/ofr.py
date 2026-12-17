"""OFR Financial Stress Index, and its five components plus three regions.

**Consume only. Never recompute.** OFR's own indicator-sources page states,
verbatim, that all series are pulled from Datastream by Refinitiv - so the most
official-looking of the four stress indices is the least reproducible. The
registry marks it `epistemic = consume_only`, which under a design decision
weights it down in the anomaly scan without excluding it. CISS and NFCI remain
genuinely recomputable; this one does not.

Payload shape: `{series_name: {"name": ..., "data": [[epoch_ms, value], ...]}}`.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

URL = "https://www.financialresearch.gov/financial-stress-index/data/fsi.json"

TITLES = {
    "OFRFSI": "OFR Financial Stress Index",
    "Credit": "OFR FSI, credit component",
    "Equity_Valuation": "OFR FSI, equity valuation component",
    "Flight_to_Safety": "OFR FSI, flight to safety component",
    "Funding": "OFR FSI, funding component",
    "Volatility": "OFR FSI, volatility component",
    "US": "OFR FSI, United States contribution",
    "AE": "OFR FSI, other advanced economies contribution",
    "EM": "OFR FSI, emerging markets contribution",
}


@adapter("ofr")
def fetch(ctx):
    payload, _ = net.get_json(URL, timeout=180)
    if not isinstance(payload, dict) or "OFRFSI" not in payload:
        raise net.NetError("OFR FSI payload lost its OFRFSI key: %r"
                           % (list(payload)[:8] if payload else payload,))
    for key, block in sorted(payload.items()):
        rows = (block or {}).get("data") or []
        obs = {}
        for pair in rows:
            if not pair or len(pair) < 2 or pair[1] is None:
                continue
            # Epoch milliseconds, UTC. Converting through local time would
            # shift a day for anyone east of Greenwich.
            d = _dt.datetime.fromtimestamp(pair[0] / 1000.0,
                                           _dt.timezone.utc).date()
            obs[d] = float(pair[1])
        if not obs:
            continue
        yield Series("FSI_" + key, obs,
                     title=TITLES.get(key, "OFR FSI, " + key),
                     unit="index", freq="D", revising=True,
                     revision_window_days=45)
