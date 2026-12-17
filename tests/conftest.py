"""Keep one test module's temporary store out of every other module's way.

`KAIJU_DATA` is read at **import time** into module-level constants in `store`,
`read` and `canvas`. pytest imports every test module during collection, before
a single test runs, so a module that points those constants at its own
temporary directory has already redirected the whole suite by the time anything
executes - including modules that legitimately read the real store.

That produced a suite which passed file-by-file and failed when run properly,
which is the worst of both: it is the same failure as a source answering 200
with an empty body, turned inward on Kaiju's own instruments.

This snapshots the paths before each test and puts them back afterwards, so
where a module points them is that module's business and nobody else's.

Pure ASCII by project convention.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import canvas, read, retire, store  # noqa: E402

_PATHS = (
    (store, ("ROOT", "SYNC_DB", "CATALOG", "SOURCES_PARQUET")),
    (read, ("ROOT", "CATALOG")),
    (canvas, ("ROOT", "META_DB")),
    (retire, ("RETIRED_PARQUET",)),
)

# Captured HERE, at conftest import, which pytest does before it imports a
# single test module. Snapshotting inside the fixture was too late: collection
# had already redirected the paths, so the fixture faithfully restored the
# pollution.
_PRISTINE = [(mod, {name: getattr(mod, name, None) for name in names})
             for mod, names in _PATHS]
_PRISTINE_ENV = os.environ.get("KAIJU_DATA")


@pytest.fixture(autouse=True)
def _no_retry_pause(monkeypatch):
    """The same-night retry waits a minute in production; never in a test."""
    from kaiju import transient
    monkeypatch.setattr(transient, "RETRY_PAUSE_SECONDS", 0)


@pytest.fixture(autouse=True)
def _readers_off_unless_a_test_says(monkeypatch):
    """A test never inherits this machine's reader mode: the owner's `readers.mode` may be anything, and a test
    reading an uncached day would otherwise start a real reader process. Tests that want a reader set KAIJU_READERS_MODE or a reader
    URL themselves."""
    monkeypatch.setenv("KAIJU_READERS_MODE", "off")
    for v in ("KAIJU_READER_8K_URL", "KAIJU_READER_SG_URL", "KAIJU_READERS_PYTHON"):
        monkeypatch.delenv(v, raising=False)
    from kaiju import readers
    readers.reopen()            # a test that shut the readers down does not close them for the next one


@pytest.fixture(autouse=True)
def _isolate_data_root():
    saved, env = _PRISTINE, _PRISTINE_ENV
    yield
    for mod, values in saved:
        for name, value in values.items():
            if value is not None:
                setattr(mod, name, value)
    if env is None:
        os.environ.pop("KAIJU_DATA", None)
    else:
        os.environ["KAIJU_DATA"] = env
    # These caches are keyed to whichever root was in force. Leaving them
    # populated would hand the next module another module's data while every
    # path looked correct.
    read._con = None
    read._retired_cache = (None, frozenset())
    store._primed.clear()
    store._horizon.clear()
    store._pending.clear()
