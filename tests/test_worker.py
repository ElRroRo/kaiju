"""The day reader's own process: same answer, and an answer even when the worker is gone. Pure ASCII."""
import datetime as dt

import pytest

from kaiju import worker


@pytest.fixture
def off():
    yield
    worker._state.update(on=False, pool=None)


def test_it_reads_in_this_process_unless_a_server_turned_it_on(monkeypatch, off):
    monkeypatch.setattr(worker, "_read", lambda d, a: ("here", d, a))
    assert worker.reader(dt.date(2019, 6, 14)) == ("here", dt.date(2019, 6, 14), None)


class _Broken:
    def submit(self, *a):
        raise RuntimeError("the worker died")

    def shutdown(self, **k):
        pass


def test_a_dead_worker_costs_no_answer(monkeypatch, off):
    monkeypatch.setattr(worker, "_read", lambda d, a: ("here", d))
    worker._state.update(on=True, pool=_Broken())
    assert worker.reader(dt.date(2019, 6, 14)) == ("here", dt.date(2019, 6, 14))
    assert worker._state["pool"] is None                 # the next question starts a fresh one


def test_the_route_uses_it(monkeypatch, off):
    from fastapi.testclient import TestClient
    from kaiju import server
    monkeypatch.setattr(worker, "reader", lambda d, a: {"day": d.isoformat(), "as_of": None})
    assert TestClient(server.app).get("/api/reader?day=2019-06-14").json()["day"] == "2019-06-14"
