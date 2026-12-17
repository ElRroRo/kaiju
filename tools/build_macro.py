"""Estimate the macro transmission layer and write it as `fitted` layers.

Separate from the nightly snapshotter for the same reason `build_profiles.py`
is: this is a *refit*, not an ingest, and a refit creates a new fit rather than
mutating an old one. Each profile records the window it was estimated on and
the date it was estimated, so a rewind shows the layer as it stood or shows
none.

**Run it weekly, and know why that number.** Every fitted edge in the store
before this work was dated 2026-08-17 or 2026-08-18 - one hand-run, never
repeated, while the observation store accumulated nightly. A transmission layer
frozen at a single date is worse than none, because it looks current. Weekly is
chosen because the estimate takes roughly twenty minutes over twenty-one
thousand directed pairs, which is too long to put in a nightly window that has
to finish, and because no macro relationship this layer can see moves
meaningfully inside a week.

**It needs the meta database to itself.** `kaiju_meta.duckdb` is single-writer
and the server holds it per request. Stop the server, or accept that this will
wait on the lock.

**It also estimates the shock layer**, unless `--no-shocks` is given. The two
belong in one run because they answer the same question from opposite ends: the
pair layer says what leads a series, and the shock layer says what moved it.
Running one without the other leaves a panel that is half-answered.

Usage:  python tools/build_macro.py [--q 0.10] [--freq M] [--per-family 6]
                                    [--limit-pairs N] [--no-shocks]
                                    [--only-shocks]
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import macro  # noqa: E402


def _arg(argv, flag, cast, default):
    return cast(argv[argv.index(flag) + 1]) if flag in argv else default


def main():
    argv = sys.argv[1:]
    q = _arg(argv, "--q", float, macro.Q)
    freq = _arg(argv, "--freq", str, "M")
    per_family = _arg(argv, "--per-family", int, macro.PER_FAMILY)
    limit_pairs = _arg(argv, "--limit-pairs", int, None)

    if "--only-shocks" not in argv:
        out = macro.estimate(q=q, freq=freq, per_family=per_family,
                             limit_pairs=limit_pairs, verbose=True)
        print(json.dumps(out, indent=1))
        if out.get("error"):
            return 1
    else:
        out = {}

    if "--no-shocks" not in argv:
        print("\nidentified-shock layer:")
        shock = macro.estimate_shocks(q=q, freq=freq, verbose=True)
        print(json.dumps(shock, indent=1))
        if shock.get("error"):
            print("the shock layer needs the `shocks` adapter to have run - "
                  "python -m kaiju.snapshot --only shocks")
        elif shock.get("written"):
            print("%d responses written across %d shocks; %d survived, each "
                  "in its own family." % (shock["written"], shock["shocks"],
                                          shock["survived"]))
    if not out:
        return 0
    tested, survived = out.get("tested", 0), out.get("survived", 0)
    print("\n%d of %d proposed pairs were testable; %d survived at q=%.2f "
          "under %s." % (tested, out.get("pairs", 0), survived,
                         out.get("family_q", q),
                         out.get("family_correction", "BY")))
    print("A pair that was tested and did not survive keeps a recorded "
          "verdict, so the panel says so rather than going quiet.")
    print("The shock was identified against %d common factors; a profile is "
          "in standard deviations, and the peak horizon is a sort key rather "
          "than the claim." % out.get("factor_k", 0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
