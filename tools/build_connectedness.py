"""Estimate Diebold-Yilmaz connectedness and store it for the surfaces.

Separate from a request on purpose. The decomposition costs about half a minute
over a hundred and thirty nodes, and the rolling series that makes it decisive
costs a multiple of that - neither belongs inside an HTTP call. The
relationship library set this precedent: compute on a schedule, serve from a
file.

**Run it weekly, beside `tools/build_macro.py`.** The two answer different
questions and neither replaces the other: the macro layer says whether a
particular directed edge is real, and this says whether the system as a whole
is transmitting more freely than usual. A reader needs the second to know what
the first means this month.

Usage:  python tools/build_connectedness.py [--nodes 150] [--no-rolling]
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import connectedness  # noqa: E402


def main():
    argv = sys.argv[1:]
    nodes = (int(argv[argv.index("--nodes") + 1]) if "--nodes" in argv
             else connectedness.MAX_NODES)
    rolling = "--no-rolling" not in argv

    out = connectedness.estimate(max_nodes=nodes, with_rolling=rolling,
                                 verbose=True)
    if out.get("error"):
        print(json.dumps(out, indent=1))
        return 1
    path = connectedness.save(out)
    print("stored %s" % path)
    print("%d nodes over %s..%s, total connectedness %.1f%%"
          % (out["n_nodes"], out["window_from"], out["window_to"], out["tci"]))
    if out.get("rolling_note"):
        print(out["rolling_note"])
    top = out["nodes"][:3]
    bot = out["nodes"][-3:]
    print("net transmitters: %s"
          % ", ".join("%s %s (%+.0f)" % (n["place"], n["family"], n["net"])
                      for n in top))
    print("net receivers   : %s"
          % ", ".join("%s %s (%+.0f)" % (n["place"], n["family"], n["net"])
                      for n in bot))
    print(out["caveat"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
