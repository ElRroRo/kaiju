"""The agents' raw API tool: templated routes, typed parameters, binary answers; the session table; empty days."""
import pytest
from fastapi import Response
from fastapi.testclient import TestClient

from kaiju import mcp, server


class Ctx:
    request_context = None


def test_a_templated_route_is_found_and_its_number_typed(monkeypatch):
    seen = {}
    route = next(r for r in server.app.routes if getattr(r, "path", "") == "/api/entity/{node_id:path}")
    monkeypatch.setattr(route, "endpoint", lambda node_id, as_of=None: seen.update(node_id=node_id) or {"ok": 1})
    out = mcp.kaiju_api(Ctx(), "/api/entity/country:USA")
    assert seen["node_id"] == "country:USA" and out["result"] == {"ok": 1}


def test_a_binary_answer_is_described_not_decoded(monkeypatch):
    route = next(r for r in server.app.routes if getattr(r, "path", "") == "/api/slice.arrow")
    monkeypatch.setattr(route, "endpoint", lambda **k: Response(b"\x00\x01ARROW", media_type="application/vnd.apache.arrow.stream"))
    out = mcp.kaiju_api(Ctx(), "/api/slice.arrow", {"ids": "1"})
    assert out["bytes"] == 7 and "arrow" in out["content_type"] and "result" not in out


def test_a_full_session_table_drops_only_the_oldest(monkeypatch):
    monkeypatch.setattr(mcp, "_SESSIONS", {"k%d" % i: {"as_of": "2020-01-01"} for i in range(mcp._SESSIONS_MAX)})
    monkeypatch.setattr(mcp, "_session_key", lambda ctx: ("new", "test"))
    mcp._state(Ctx())
    assert "k0" not in mcp._SESSIONS and "k1" in mcp._SESSIONS and "new" in mcp._SESSIONS


@pytest.mark.parametrize("route", ["/api/daygraph?day=", "/api/answer?day=", "/api/lines?day="])
def test_an_empty_day_is_a_400(route):
    c = TestClient(server.app, raise_server_exceptions=False)
    assert c.get(route).status_code in (400, 422)
