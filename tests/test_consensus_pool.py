"""Consensus pooled across countries while each country's own record is short.

OECD serves archived Economic Outlook editions only from EO 114 (2023), so no
country has three ex-ante misses of its own before ~2028. Until then a miss is
scored against the OTHER countries' misses, each scaled by its own country's
typical annual move. Synthetic panel, no store.

    python tests/test_consensus_pool.py
"""

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import consensus, read  # noqa: E402


def _catalogue(countries):
    cat, sid = [], 0
    for iso in countries:
        for ed in ("eo114", "eo116"):
            sid += 1
            cat.append({"series_id": sid, "source": "oecd_eo",
                        "source_code": "%s.UNR.%s" % (iso, ed)})
        sid += 1
        cat.append({"series_id": sid, "source": "worldbank",
                    "source_code": "%s.SL_UEM_TOTL_ZS" % iso})
    return cat


def main():
    countries = ["C%02d" % i for i in range(10)]
    cat = _catalogue(countries)
    panel = {}
    y = lambda n: dt.date(n, 12, 31)  # noqa: E731
    for i, iso in enumerate(countries):
        base = 3 * (i + 1)          # countries 3x apart in level and in move
        e114, e116, act = 3 * i + 1, 3 * i + 2, 3 * i + 3
        # EO 114: published 2023 (ends 2025) -> ex-ante 2024, 2025.
        panel[e114] = {y(2023): base, y(2024): base, y(2025): base}
        # EO 116: published 2024 (ends 2026) -> ex-ante 2025, 2026.
        panel[e116] = {y(2024): base, y(2025): base, y(2026): base}
        # Outturns move by `scale` a year; each misses by a tenth of its move...
        scale = 0.2 * (i + 1)
        acts = {y(2000 + k): base + (scale if k % 2 else 0) for k in range(24)}
        acts[y(2024)] = base + 0.1 * scale
        acts[y(2025)] = base + 0.1 * scale
        panel[act] = acts
    # ...except the last country, which misses 2025 by five of its moves.
    last = 3 * len(countries)
    panel[last][y(2025)] = 3 * len(countries) + 5 * 0.2 * len(countries)

    orig = read.panel_as_of
    read.panel_as_of = lambda ids, as_of, **kw: {i: panel[i] for i in ids
                                                 if i in panel}
    try:
        rows = consensus.surprises(dt.date(2026, 10, 31), catalogue=cat)
    finally:
        read.panel_as_of = orig
    assert len(rows) == len(countries), rows
    assert all(r["pooled"] and r["thin_history"] for r in rows), rows
    top = rows[0]
    assert top["country"] == countries[-1], top
    assert top["p"] == 1.0 / (1 + 18), top            # beats all 18 others
    assert "other countries" in top["basis"] and "scaled" in top["basis"]
    print("ok  a large miss for its own scale ranks first, against the others")

    # Scale-free: every other country missed by the same tenth of its move,
    # so none of them stands out however different their levels are.
    assert len({round(r["p"], 6) for r in rows[1:]}) == 1, rows
    print("ok  equal misses on each country's own ruler score equally")

    # Too few other countries -> no pooled verdict at all.
    small = _catalogue(countries[:3])
    read.panel_as_of = lambda ids, as_of, **kw: {i: panel[i] for i in ids
                                                 if i in panel}
    try:
        assert consensus.surprises(dt.date(2026, 10, 31),
                                   catalogue=small) == []
    finally:
        read.panel_as_of = orig
    print("ok  a pool smaller than MIN_POOL says nothing")
    print("\nall consensus pool tests passed")
    return 0


def test_consensus_pool():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
