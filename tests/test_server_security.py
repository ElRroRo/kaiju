"""The local server refuses what a web page in the same browser could otherwise do to it."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from kaiju import server  # noqa: E402

WRITES = ["/api/pending/apply", "/api/retire", "/api/canvas", "/api/assert", "/api/opened", "/api/concept/override"]


def test_a_request_addressed_to_another_host_is_refused():
    c = TestClient(server.app)
    for path in ("/api/health", "/api/setup"):
        r = c.get(path, headers={"Host": "evil.example:8791"})
        assert r.status_code == 403 and "this machine" in r.text
    assert c.get("/api/health", headers={"Host": "localhost:8791"}).status_code != 403
    assert c.get("/api/health", headers={"Host": "127.0.0.1:8791"}).status_code != 403
    assert c.get("/api/health", headers={"Host": "[::1]:8791"}).status_code != 403


def test_a_write_without_the_kaiju_header_is_refused_before_it_reaches_the_route():
    c = TestClient(server.app)
    for path in WRITES:
        r = c.post(path, json={})
        assert r.status_code == 403 and "X-Kaiju" in r.text, path
    # with the header the request reaches the route, which then judges the body (422/400/404/409, never 403)
    c = TestClient(server.app, headers={"X-Kaiju": "ui"})
    for path in WRITES:
        assert c.post(path, json={}).status_code != 403, path


def test_the_extra_host_setting_is_read(monkeypatch):
    assert server._host_name("Kaiju.Local:8791") == "kaiju.local"
    assert server._host_name("[::1]:8791") == "[::1]"
    assert server._host_name("127.0.0.1") == "127.0.0.1"


def test_an_agent_cannot_read_the_setup_screen_through_the_generic_tool():
    from kaiju import mcp

    class Ctx:
        request_context = None
    with pytest.raises(ValueError, match="setup"):
        mcp.kaiju_api(Ctx(), "/api/setup")


def test_a_queued_bulk_retirement_needs_the_typed_word(monkeypatch):
    from kaiju import pending
    item = {"op": "retire", "payload": {"series_ids": list(range(server.BULK_RETIRE + 5))}}
    monkeypatch.setattr(pending, "get", lambda pid: item)
    applied = []
    monkeypatch.setattr(pending, "apply", lambda pid, decided_by: applied.append(pid) or {"ok": True})
    c = TestClient(server.app, headers={"X-Kaiju": "ui"})
    r = c.post("/api/pending/apply", json={"pending_id": "p1"})
    assert r.status_code == 409 and "acknowledge" in r.text and not applied
    r = c.post("/api/pending/apply", json={"pending_id": "p1", "acknowledge": "discontinued"})
    assert r.status_code == 200 and applied == ["p1"]


def test_dart_and_edinet_keys_are_redacted():
    from kaiju import net
    out = net.redact("https://x/api?crtfc_key=abc&Subscription-Key=xyz&q=1")
    assert "abc" not in out and "xyz" not in out and "q=1" in out
