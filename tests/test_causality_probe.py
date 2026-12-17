"""The lead's randomized causality probe for the concept map's online builders (2026-11-06).

For concepts, events and themes alike: a build that saw only the mentions published by T
(with the days completed by then) must show, viewed at T, exactly what the full-timeline
build shows viewed at T. Cut points are random, mid-day and mid-month. The data is a
synthetic logic fixture (clusters of unit vectors across filers and months), never a result.
The first concept builder failed this. Its own test probed only a month boundary.
"""
import datetime as dt
import random

import numpy as np
import pandas as pd
import pytest

from kaiju import concepts, events2, textstore as ts

DIM = 16


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    yield


def _corpus(seed=7, n=400):
    rng = np.random.default_rng(seed)
    centers = rng.normal(size=(6, DIM))
    centers /= np.linalg.norm(centers, axis=1, keepdims=True)
    t0 = dt.datetime(2025, 1, 3, tzinfo=dt.timezone.utc)
    rows = []
    for i in range(n):
        c = int(rng.integers(0, 6))
        v = centers[c] + 0.08 * rng.normal(size=DIM)
        v /= np.linalg.norm(v)
        pub = t0 + dt.timedelta(minutes=int(rng.integers(0, 150 * 24 * 60)))
        ent = "F%d" % int(rng.integers(0, 8))
        rows.append({"mention_id": "m%04d" % i, "published_at": pub, "entity_id": ent,
                     "vec": v.astype(np.float32).tolist(), "what": "topic %d statement" % c,
                     "evidence": "topic %d" % c, "event_type": "type%d" % c, "item": "8.01",
                     "entities": [], "counterparty": None})
    return pd.DataFrame(rows).sort_values(["published_at", "mention_id"]).reset_index(drop=True)


def _cuts(df, k=4, seed=11):
    random.seed(seed)
    lo, hi = df.published_at.min(), df.published_at.max()
    return [lo + (hi - lo) * random.uniform(0.15, 0.85) for _ in range(k)]


def _rows(build_id, t, q):
    con = ts.view(as_of=t.isoformat(), build_id=build_id)
    return con.execute(q).fetchall()


QUERIES = {
    "concepts": ("SELECT concept_id, born_at FROM concepts ORDER BY 1",
                 "SELECT concept_id, mention_id, assigned_at FROM concept_members ORDER BY 2, 1"),
    "events2": ("SELECT event_id FROM events ORDER BY 1",
                "SELECT event_id, mention_id FROM members ORDER BY 2, 1"),
}
BUILDERS = {"concepts": concepts.build, "events2": events2.build}


@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_a_build_cut_at_t_equals_the_full_build_viewed_at_t(name):
    df = _corpus()
    full = BUILDERS[name](df, complete_through=df.published_at.max().date())
    for t in _cuts(df):
        # a build at T knows the clock: every UTC day that ended before T is complete, even with no later mention yet
        ended = (t - dt.timedelta(days=1)).date()
        cut = BUILDERS[name](df[df.published_at <= t].reset_index(drop=True), complete_through=ended)
        for q in QUERIES[name]:
            a, b = _rows(cut["build_id"], t, q), _rows(full["build_id"], t, q)
            assert a == b, "%s differs at %s: %s (cut %d rows, full %d rows)" % (name, t, q, len(a), len(b))


def test_the_probe_is_not_vacuous():
    """The cuts must see real concepts and events, or the equality above proves nothing."""
    df = _corpus()
    t = _cuts(df)[0]
    c = concepts.build(df, complete_through=df.published_at.max().date())
    e = events2.build(df, complete_through=df.published_at.max().date())
    assert len(_rows(c["build_id"], t, QUERIES["concepts"][0])) >= 3
    assert len(_rows(e["build_id"], t, QUERIES["events2"][1])) >= 50


def test_themes_cut_at_t_equal_the_full_build_viewed_at_t():
    from kaiju import themes
    df = _corpus(n=900)
    q = "SELECT theme_id, concept_id FROM theme_members ORDER BY 1, 2"
    full_c = concepts.build(df, complete_through=df.published_at.max().date())
    full_t = themes.build(df, concepts_build_id=full_c["build_id"], complete_through=df.published_at.max().date())
    seen = 0
    for t in _cuts(df):
        part = df[df.published_at <= t].reset_index(drop=True)
        cut_c = concepts.build(part)
        cut_t = themes.build(part, concepts_build_id=cut_c["build_id"])
        a, b = _rows(cut_t["build_id"], t, q), _rows(full_t["build_id"], t, q)
        assert a == b, "themes differ at %s (cut %d, full %d)" % (t, len(a), len(b))
        seen += len(b)
    assert seen > 0, "no theme was visible at any cut"
