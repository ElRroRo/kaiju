"""The SQL surface must refuse what it claims to refuse, and agree with itself.

A design decision gave agents unrestricted read-only SQL over the store. The
safety is not a policy written in a docstring; it is two mechanisms, and both
are one line of configuration that a later edit could silently drop. So each
refusal is exercised here rather than trusted:

  - `ATTACH` is the one that matters most. It would let this process open
    `kaiju_sync.duckdb`, take the ingest lock, and stop the nightly run, which
    a design decision calls unrecoverable at any price.
  - reading a file outside the store is the one with a secret behind it.
    `kaiju.local.json` holds four API keys and `read_json` is a `SELECT`.
  - multi-statement text is how a write hides behind a read.

And one correctness test that is not about safety at all: **the `obs` view must
return exactly what `read.panel_as_of` returns.** If the two ever disagree, the
warning on the raw layers is worse than useless - it would be pointing agents
at a "safe" path that is quietly wrong, which is the failure mode a design decision
exists to prevent, inverted.

This test reads the REAL store, read-only, because a synthetic two-row store
would not exercise the promoted-series union that the whole view turns on. It
writes nothing and cannot: every statement it runs goes through `query.run`.

    python -m pytest tests/test_query_sandbox.py -q
"""

import datetime as _dt
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import query, read                                    # noqa: E402
from tests import _tmproot                                       # noqa: E402


# The refusals need a store to exist, not the owner's: they run on a one-series store, so they also run on a machine
# with no store at all (a clean install, GitHub's runners). Everything after them reads the real store.
SYNTHETIC = ("test_refuses_everything_that_is_not_one_select", "test_cannot_read_a_file_outside_the_store")


def _tiny_store(root):
    import pyarrow as pa
    import pyarrow.parquet as pq
    _tmproot.use(root)
    pq.write_table(pa.table({"series_id": pa.array([1], pa.int32()), "source": ["x"], "source_code": ["X1"],
                             "title": ["one series"], "unit": ["index"], "freq": ["M"], "revising": [False],
                             "first_seen": ["2026-01-01"], "last_ref_date": ["2026-01-01"],
                             "last_sync_at": ["2026-01-01"], "n_obs": pa.array([1], pa.int32())}), read.CATALOG)


@pytest.fixture(autouse=True)
def _real_store(request, tmp_path):
    """Read the owner's actual store, whatever another module did to the paths.

    Deciding this at import time with a module-level `skipif` looked right and
    silently skipped all thirteen assertions: pytest imports every test module
    during collection, so a module that redirects `KAIJU_DATA` has already
    redirected this one's view of `read.CATALOG` before anything runs. The
    suite then reported green while proving nothing about the sandbox, which
    is the failure map a design decision names.

    The first fix was wrong in an instructive way: it asked `conftest` for the
    pristine paths, and `from tests import conftest` loads a SECOND copy whose
    own snapshot is taken during collection - by then already polluted. The
    snapshot has to live in `_tmproot`, which nothing can redirect without
    importing first.
    """
    if request.node.originalname in SYNTHETIC:
        _tiny_store(str(tmp_path / "data"))
        yield
        _tmproot.restore_real()
        return
    root = _tmproot.restore_real()
    if not os.path.isfile(read.CATALOG):
        pytest.skip("no exported catalogue at %s; run `python -m kaiju.snapshot`"
                    % root)
    yield


# --------------------------------------------------------------- it refuses

@pytest.mark.parametrize("sql,because", [
    ("ATTACH '/home/someone/kaiju-data/kaiju_meta.duckdb'",
     "ATTACH would let a reader take the ingest lock"),
    ("COPY (SELECT 1) TO '/home/someone/kaiju-data/leak.csv'",
     "COPY writes a file"),
    ("CREATE TABLE t (a INT)", "CREATE is not a read"),
    ("INSTALL httpfs", "LOAD/INSTALL reaches the network"),
    ("SELECT 1; DROP TABLE catalog", "two statements, one of them a write"),
    ("SET enable_external_access=true", "un-latching the sandbox"),
])
def test_refuses_everything_that_is_not_one_select(sql, because):
    with pytest.raises(query.QueryRefused):
        query.run(sql)


def test_cannot_read_a_file_outside_the_store(tmp_path):
    """A plain SELECT can read any file on the machine. It must not read this.

    Deliberately a decoy rather than the real `kaiju.local.json` - a test that
    proves a secret is reachable by printing it has leaked the secret.
    """
    decoy = tmp_path / "decoy.json"
    decoy.write_text('{"keys": {"fred": "DECOY-NOT-A-REAL-KEY"}}',
                     encoding="utf-8")
    sql = "SELECT * FROM read_json('%s')" % str(decoy).replace("\\", "/")
    with pytest.raises(query.QueryRefused) as e:
        query.run(sql)
    assert "outside the store" in str(e.value)
    assert "DECOY" not in str(e.value)


def test_the_store_itself_is_still_readable():
    """The latch must close the world without closing the store."""
    out = query.run("SELECT count(*) AS n FROM catalog")
    assert out["rows"][0]["n"] > 0


# ------------------------------------------------------- it warns, and why

def test_reading_a_raw_layer_warns_and_names_the_number():
    out = query.run("SELECT * FROM obs_flat LIMIT 5")
    warn = out.get("vintage_warning")
    assert warn, "reading obs_flat produced no vintage warning"
    assert "obs_flat" in warn and "SUPERSEDED" in warn
    # A count, not a hand-wave. "Some rows may be superseded" is the kind of
    # warning a reader learns to ignore.
    assert any(ch.isdigit() for ch in warn)


def test_read_parquet_is_caught_as_well_as_the_view_name():
    """Going round the views by path must warn exactly as the view name does.

    The detection walks the parsed statement, so an alias or a CTE cannot hide
    it - which a regex over the query text could not promise.
    """
    out = query.run(
        "WITH raw AS (SELECT * FROM read_parquet('%s')) "
        "SELECT count(*) AS n FROM raw" % read.CATALOG.replace("\\", "/"))
    assert "read_parquet" in (out.get("vintage_warning") or "")


def test_the_obs_view_does_not_warn():
    out = query.run("SELECT count(*) AS n FROM obs WHERE ref_date > '2026-01-01'")
    assert "vintage_warning" not in out


# ------------------------------------------------------ it agrees with itself

def test_obs_view_matches_panel_as_of():
    """The recommended path and the tested path must return the same numbers.

    `panel_as_of` is what the anomaly scan runs on, so it is the definition of
    correct here. A disagreement would mean agents are being steered to a view
    that is confidently wrong, which is worse than no view at all.
    """
    as_of = _dt.date.today()
    cat = read.catalog(limit=400)
    assert cat, "empty catalogue"
    # A revising series if the store has one, because the promoted-series union
    # is the part of the view most likely to drift from panel_as_of.
    revising = [c["series_id"] for c in cat if c.get("revising")]
    plain = [c["series_id"] for c in cat if not c.get("revising")]
    ids = (revising[:2] + plain[:2]) or [c["series_id"] for c in cat[:2]]

    expected = read.panel_as_of(ids, as_of)
    idlist = ",".join(str(i) for i in ids)
    got = query.run(
        "SELECT series_id, ref_date, value FROM obs "
        "WHERE series_id IN (%s)" % idlist, as_of=as_of, limit=200000)

    seen = {}
    for r in got["rows"]:
        seen.setdefault(r["series_id"], {})[r["ref_date"]] = r["value"]
    assert not got["truncated"], "raise the limit; this comparison needs it all"

    for sid in ids:
        want = expected.get(sid, {})
        have = seen.get(sid, {})
        # panel_as_of keeps only the newest max_points; the view keeps all, so
        # compare on the window they share.
        for ref, val in want.items():
            assert ref in have, (
                "series %s reference date %s is in panel_as_of and missing "
                "from the obs view" % (sid, ref))
            assert have[ref] == val, (
                "series %s at %s: panel_as_of says %r, obs view says %r"
                % (sid, ref, val, have[ref]))


def test_truncation_is_reported_not_silent():
    out = query.run("SELECT series_id FROM catalog", limit=5)
    assert out["row_count"] == 5
    assert out["truncated"] is True
    assert "truncated_note" in out


def test_a_closing_line_comment_does_not_swallow_the_row_limit():
    out = query.run("SELECT 42 AS x -- a note at the end")
    assert out["rows"] == [{"x": 42}]
