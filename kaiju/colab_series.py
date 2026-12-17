"""Run an adapter somewhere else, store its series here ().

Some sources cannot be reached from the local machine (Polymarket and Kalshi
reset from Turkey; Global Fishing Watch does not connect at all) but answer from
a Colab VM. The adapter runs there unchanged (`tools/colab_jobs/run_adapter.py`),
its Series are written to a JSON-lines file with `dump`, and `replay` feeds them
through this machine's own snapshot runner, so the store, the vintages and the
health checks see an ordinary run of that source.

Pure ASCII by project convention.
"""

import datetime as _dt
import json

from . import adapters
from .adapters import Series

FIELDS = ("code", "title", "unit", "freq", "revising", "vintage_kind", "vintage_date",
          "revision_window_days", "obs", "vintages")


def _enc(v):
    if isinstance(v, _dt.datetime):
        return {"__dt": v.isoformat()}
    if isinstance(v, _dt.date):
        return {"__d": v.isoformat()}
    if isinstance(v, dict):
        return {"__map": [[_enc(k), _enc(x)] for k, x in v.items()]}
    if isinstance(v, (list, tuple)):
        return [_enc(x) for x in v]
    return v


def _dec(v):
    if isinstance(v, dict):
        if "__dt" in v:
            return _dt.datetime.fromisoformat(v["__dt"])
        if "__d" in v:
            return _dt.date.fromisoformat(v["__d"])
        if "__map" in v:
            return {_dec(k): _dec(x) for k, x in v["__map"]}
        return {k: _dec(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_dec(x) for x in v]
    return v


def dump(series_iter, path):
    """Write Series to JSON lines. Returns (series, observations)."""
    n = obs = 0
    with open(path, "w") as f:
        for s in series_iter:
            f.write(json.dumps({k: _enc(getattr(s, k)) for k in FIELDS}) + "\n")
            n += 1
            obs += len(s.obs or {})
    return n, obs


def load(path):
    with open(path) as f:
        for line in f:
            d = _dec(json.loads(line))
            yield Series(d.pop("code"), d.pop("obs"), **d)


def replay(source_id, path, backfill=True):
    """Store a dumped run of `source_id` through the normal snapshot runner."""
    from . import snapshot
    adapters.load_all()
    original = adapters.ADAPTERS.get(source_id)

    def from_file(ctx):
        yield from load(path)

    from_file.source_id = source_id
    adapters.ADAPTERS[source_id] = from_file
    try:
        return snapshot.run(backfill=backfill, only=[source_id], include_colab=True)
    finally:
        if original is not None:
            adapters.ADAPTERS[source_id] = original
        else:
            adapters.ADAPTERS.pop(source_id, None)      # the stand-in never outlives the replay
