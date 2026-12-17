"""The adapter contract.

An adapter is a function `fn(ctx) -> iterable of Series`. It fetches, asserts
the shape of what came back, and yields series; it never touches the store,
never decides policy, and never swallows an error. The runner in
`kaiju.snapshot` owns storage, error accounting and reporting, so one dead
source cannot take the night's ingest down with it.

Three rules the research waves paid for:

- **Assert, do not assume.** Health is structured data of the expected shape,
  never a status code. Where a source publishes internal consistency rules,
  check those instead of its labels.
- **Fail loudly.** A silently dead series looks exactly like a flat one, and a
  flat series is what the anomaly scan ignores.
- **Ask for a key rather than guessing.** An adapter needing credentials that
  are absent must report `MissingKey`, which the runner renders as a skip with
  an instruction - never as a failure, and never as silence.

Pure ASCII by project convention.
"""

import os

from .. import net, store


class MissingKey(Exception):
    """Credentials are not configured. Not an error: a skip with instructions."""


class Series(object):
    """One series' worth of a fetch. `obs` maps datetime.date -> float."""

    __slots__ = ("code", "obs", "title", "unit", "freq", "revising",
                 "vintage_kind", "vintage_date", "revision_window_days",
                 "vintages")

    def __init__(self, code, obs, title=None, unit=None, freq=None,
                 revising=False, vintage_kind=store.OBSERVED, vintage_date=None,
                 revision_window_days=None, vintages=None):
        self.code = code
        self.obs = obs
        self.title = title
        self.unit = unit
        self.freq = freq
        self.revising = revising
        self.vintage_kind = vintage_kind
        self.vintage_date = vintage_date
        self.revision_window_days = revision_window_days
        # (ref_date, vintage_date, value) triples for sources that
        # date each observation's first publication - ALFRED does.
        self.vintages = vintages


class Context(object):
    """What an adapter is allowed to know about the run it is part of."""

    def __init__(self, con, backfill=False, keys=None):
        self.con = con
        self.backfill = backfill
        self._keys = keys or {}
        # Set by an adapter that legitimately has nothing to yield because the
        # source said 304 Not Modified. Without it the runner cannot tell
        # "nothing changed" from "this source has died", and a design decision turns
        # on exactly that distinction.
        self.unchanged_reason = None
        # Things an adapter learned that are neither a series nor a failure:
        # how much of a release it selected, what it capped, what it skipped.
        # Truncation is reported, never applied quietly - the same discipline
        # as the row cap riding back on `X-Kaiju-Meta`.
        self.notes = []

    def mark_unchanged(self, reason):
        self.unchanged_reason = reason

    def note(self, source_id, text):
        self.notes.append((source_id, text))

    def key(self, name):
        k = self._keys.get(name) or os.environ.get("KAIJU_%s" % name.upper())
        if not k:
            raise MissingKey(
                "no '%s' key. Add it to kaiju.local.json (gitignored) as "
                '{"keys": {"%s": "..."}} or set KAIJU_%s.'
                % (name, name, name.upper()))
        return k

    # Conditional-GET state, for whole-file sources with no incremental
    # endpoint. This is what makes an owner-approved bulk source cheap: DOL
    # honours If-Modified-Since with a 304 and zero bytes, so 13.3 MB moves
    # once a week rather than nightly.
    def cached_get(self, url, **kw):
        etag, lm = store.http_cache_get(self.con, url)
        body, meta = net.get(url, etag=etag, last_modified=lm, **kw)
        if body is not None:
            store.http_cache_put(self.con, url, meta.get("etag"),
                                 meta.get("last_modified"), len(body))
        return body, meta


ADAPTERS = {}


def adapter(source_id):
    """Register a function as the adapter for a registry source."""
    def wrap(fn):
        ADAPTERS[source_id] = fn
        fn.source_id = source_id
        return fn
    return wrap


def load_all():
    """Import every adapter module so the registry populates.

    **`gsw` was approved by the owner on 2026-08-18** and runs nightly like
    everything else. It is a 16.6 MB single file, which is why it needed asking
    about at all, and the condition the owner attached to the last bulk
    approval is met: the Fed serves both `ETag` and `Last-Modified`, so the
    file transfers only on the days it actually changes and answers 304 with an
    empty body otherwise. No manual step, ever.
    """
    from . import (academic, agrifood, bis, boe_rates, bundesbank, cboe, cftc, coinmetrics, crypto, cryptohist, drewry, ecb_rates, eex, eia, enso, fbx, gfw,  # noqa: F401
                   epu, ers_fpo, eurostat, fao, finra, finviz, firms, fred, gsw, ice, imf, jgb, legacy, manifold, nyfed,
                   oecd_eo, ofr, onchain, philfed, pinksheet, portwatch, predmkt, sec_13f, sec_ftd, shocks,
                   shfe, snb, tcmb, treasury_auctions, unctad, usda, usda_mpr, usdm, warn, worldbank, wui, yahoo)

    return ADAPTERS
