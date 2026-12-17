"""Declare what you are working on, without hand-editing a file of API keys.

A design decision makes the interest profile **the owner's to declare** -
Kaiju never infers it - and decision 6 gives it a hard serendipity budget so
declaring an interest can raise what is already significant and can never
suppress anything. Changing it is therefore a cheap, reversible, everyday act:
you work on Australia for a month, then you do not.

The profile lives in `kaiju.local.json` beside the API keys, which is why this
exists rather than an instruction to edit JSON by hand. It reads the file,
replaces only the `profile` key, and writes it back - so a fat-fingered edit
cannot cost you the FRED key.

**It takes effect on the next scan.** The scan memo is keyed on what you
declared as well as on the store, so there is no restart and no waiting for the
nightly ingest - and a profile you have used before comes back out of the memo
instantly, because switching focus and switching back is the actual pattern.

    python tools/set_profile.py --show
    python tools/set_profile.py --countries AUS
    python tools/set_profile.py --countries AUS NZL --sectors AU.B
    python tools/set_profile.py --clear

Codes are whatever the graph uses: ISO3 for countries (`AUS`), the entity code
for anything else. `--show` prints what the store would actually match, so a
typo is visible immediately rather than as a screen that quietly never changes.

Pure ASCII by project convention.
"""

import argparse
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import ontology, profile, read  # noqa: E402

KINDS = ("countries", "regions", "sectors", "currencies", "themes", "series")


def _load(path):
    if not os.path.exists(path):
        return {}
    try:
        with io.open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError) as e:
        cfg = e
    if not isinstance(cfg, dict):
        # Rewriting an unreadable file would keep only the profile and lose every key in it.
        raise SystemExit("%s is not readable as settings (%s). Fix or move it first; nothing was changed."
                         % (path, cfg if isinstance(cfg, Exception) else "not a JSON object"))
    return cfg


def _write(path, cfg):
    # Read-modify-write over the whole file, never a rewrite of just the
    # profile: everything else in here - the keys above all - has to survive.
    # Written beside it and moved into place, readable by this user only, as kaiju.settings.save does.
    tmp = "%s.%d.tmp" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
    os.replace(tmp, path)


def describe(prof):
    """What this profile actually matches in the store, so a typo is visible."""
    cat = read.catalog(limit=100000)
    reach = profile.reach_map(cat, profile=prof)
    high = sum(1 for v in reach.values() if v >= 0.34)
    out = {"in_reach": high, "total": len(reach),
           "low_reach": len(reach) - high, "unmatched": []}
    con = ontology.connect()
    try:
        for kind, node_type in profile.KINDS.items():
            for code in prof.get(kind) or []:
                nid = ontology.node_id(node_type, code)
                row = con.execute(
                    "SELECT count(*) FROM series_link WHERE node_id = ?",
                    [nid]).fetchone()
                if not row or not row[0]:
                    out["unmatched"].append("%s (%s)" % (code, node_type))
    finally:
        con.close()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for k in KINDS:
        ap.add_argument("--" + k, nargs="*", default=None)
    ap.add_argument("--show", action="store_true",
                    help="print the current profile and what it matches")
    ap.add_argument("--clear", action="store_true",
                    help="declare nothing; reach goes uniform and the ranking "
                         "becomes purely evidential, which is a valid state")
    ap.add_argument("--config", default=profile.LOCAL_CONFIG)
    a = ap.parse_args()

    cfg = _load(a.config)
    current = cfg.get("profile") or {}

    if a.show or not (a.clear or any(getattr(a, k) is not None for k in KINDS)):
        print("profile: %s" % (json.dumps(current) if current
                               else "(none declared - reach is uniform)"))
        d = describe(current)
        print("matches: %d series in reach, %d low reach, of %d"
              % (d["in_reach"], d["low_reach"], d["total"]))
        if d["unmatched"]:
            print("NOT FOUND in the graph: %s" % ", ".join(d["unmatched"]))
            print("  a code that matches nothing raises nothing - check the "
                  "spelling against `kaiju_entities` or the entities screen")
        return 0

    if a.clear:
        cfg.pop("profile", None)
        _write(a.config, cfg)
        print("profile cleared. Reach is uniform and the ranking is purely "
              "evidential - correct on day one rather than degraded.")
        return 0

    new = dict(current)
    for k in KINDS:
        v = getattr(a, k)
        if v is not None:
            if v:
                new[k] = v
            else:
                new.pop(k, None)      # an empty flag clears that kind
    cfg["profile"] = new
    _write(a.config, cfg)

    print("profile: %s" % json.dumps(new))
    d = describe(new)
    print("matches: %d series in reach, %d low reach, of %d"
          % (d["in_reach"], d["low_reach"], d["total"]))
    if d["unmatched"]:
        print("NOT FOUND in the graph: %s" % ", ".join(d["unmatched"]))
    print("in force on the next scan - the memo is keyed on what you declared, so")
    print("a profile you have used before comes back instantly.")
    print("A fixed %d%% of the home screen stays reserved for LOW-reach "
          "findings whatever you declare." % int(100 * 0.30))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
