"""Point every module's data root at one temporary directory.

`KAIJU_DATA` is read at **import time** into module-level constants, so a test
file that only sets the environment variable is at the mercy of import order.
Two such files under pytest gave the second one the first one's store, and both
had passed perfectly well when run alone - a suite that lies only when it is
run properly, which is worse than one that never runs.

So this rebinds the constants directly, and every test module that wants its
own store calls it.

Pure ASCII by project convention.
"""

import os

from kaiju import canvas, read, retire, store

# The owner's actual paths, captured HERE rather than in `conftest`.
#
# Nothing can redirect a path without first importing this module, so this
# snapshot is taken before any redirection by construction. `conftest` looked
# like the natural home and was not: a test module doing `from tests import
# conftest` imports a SECOND copy under a different name, whose snapshot runs
# during collection - after an earlier module has already redirected
# everything. That copy then faithfully restored the pollution, and thirteen
# sandbox assertions skipped themselves while the suite reported green.
REAL = {
    "root": read.ROOT,
    "read_catalog": read.CATALOG,
    "store_root": store.ROOT,
    "store_sync": store.SYNC_DB,
    "store_catalog": store.CATALOG,
    "store_sources": store.SOURCES_PARQUET,
    "canvas_root": canvas.ROOT,
    "canvas_meta": canvas.META_DB,
    "retired": getattr(retire, "RETIRED_PARQUET", None),
    "env": os.environ.get("KAIJU_DATA"),
}


def restore_real():
    """Put every path back to the owner's real store. Read-only tests need it."""
    read.ROOT = REAL["root"]
    read.CATALOG = REAL["read_catalog"]
    store.ROOT = REAL["store_root"]
    store.SYNC_DB = REAL["store_sync"]
    store.CATALOG = REAL["store_catalog"]
    store.SOURCES_PARQUET = REAL["store_sources"]
    canvas.ROOT = REAL["canvas_root"]
    canvas.META_DB = REAL["canvas_meta"]
    if REAL["retired"] is not None:
        retire.RETIRED_PARQUET = REAL["retired"]
    if REAL["env"] is None:
        os.environ.pop("KAIJU_DATA", None)
    else:
        os.environ["KAIJU_DATA"] = REAL["env"]
    read._con = None
    read._retired_cache = (None, frozenset())
    read._catalog_cache = None
    store._primed.clear()
    store._horizon.clear()
    store._pending.clear()
    return read.ROOT


def use(root):
    """Rebind every data path to `root`, and clear the caches keyed to the old
    one. Returns `root` so callers can use it inline."""
    os.environ["KAIJU_DATA"] = root
    os.makedirs(root, exist_ok=True)

    from kaiju import canvas, read, store

    store.ROOT = root
    store.SYNC_DB = os.path.join(root, "kaiju_sync.duckdb")
    store.CATALOG = os.path.join(root, "catalog.parquet")
    store.SOURCES_PARQUET = os.path.join(root, "sources.parquet")
    store._primed.clear()
    store._horizon.clear()
    store._pending.clear()

    read.ROOT = root
    read.CATALOG = os.path.join(root, "catalog.parquet")
    read._con = None
    read._retired_cache = (None, frozenset())
    read._catalog_cache = None

    canvas.ROOT = root
    canvas.META_DB = os.path.join(root, "kaiju_meta.duckdb")

    try:
        from kaiju import retire
        retire.RETIRED_PARQUET = os.path.join(root, "retired.parquet")
    except ImportError:
        pass
    return root
