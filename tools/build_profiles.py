"""Estimate the design's response profiles and write them as `fitted` layers.

Separate from the nightly snapshotter on purpose: this is a *refit*, not an
ingest, and a refit creates a new fit rather than mutating an old one. Each
profile records the window it was estimated on, so a rewind can show the
profile as it stood then or show none.

Run it after new industrial-production history lands, or after
`tools/build_io_edges.py` changes the gate.

Usage:  python tools/build_profiles.py [--q 0.10] [--min-coefficient 0.01]
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import projections  # noqa: E402


def main():
    argv = sys.argv[1:]
    q = float(argv[argv.index("--q") + 1]) if "--q" in argv else projections.Q
    mc = (float(argv[argv.index("--min-coefficient") + 1])
          if "--min-coefficient" in argv else projections.MIN_COEFFICIENT)
    out = projections.estimate(q=q, min_coefficient=mc, verbose=True)
    print(json.dumps(out, indent=1))
    print("\n%d of %d gated edges were testable; %d survived at q=%.2f."
          % (out["tested"], out["gated"], out["survived"], out["family_q"]))
    print("Edges that were tested and did not survive keep a recorded "
          "verdict, so the panel can say so rather than going quiet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
