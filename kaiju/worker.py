"""The day reader in a process of its own.

The answer and the day reader are asked together and both spend most of their time in Python, so in one process they
take turns: the two together were as slow as one after the other. Only the server turns this on; everything else (tests,
tools, the nightly run) reads in its own process, and if the worker dies the answer is computed in the server instead.
The worker runs the same code on the same store, so it gives the same answer. Pure ASCII.
"""
import threading

_lock = threading.Lock()
_state = {"on": False, "pool": None}


def enable():
    """Use a worker process from now on."""
    _state["on"] = True


def _pool():
    with _lock:
        if _state["pool"] is None:
            import concurrent.futures
            import multiprocessing
            # spawn: the server has threads, and a fork of a threaded process can hang on a lock it copied
            _state["pool"] = concurrent.futures.ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"))
        return _state["pool"]


def _read(day, as_of):
    from . import dayreader
    return dayreader.cached(day, as_of=as_of)


def reader(day, as_of=None):
    """`dayreader.cached`, in the worker when one is on."""
    if not _state["on"]:
        return _read(day, as_of)
    try:
        return _pool().submit(_read, day, as_of).result(timeout=240)
    except Exception:
        # a worker that died or stalled must not cost the reader its answer; the next question gets a new one
        with _lock:
            old, _state["pool"] = _state["pool"], None
        if old is not None:
            old.shutdown(wait=False, cancel_futures=True)
        return _read(day, as_of)


_orig_reader = reader
