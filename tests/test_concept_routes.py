"""Concept-map test-page routes. Pure ASCII by project convention."""

import os

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from kaiju import eventbuild, server, spine, textstore  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    spine.save(spine.institution_rows())
    textstore.append("documents", [{"doc_id": "fed:monetary20251029a", "source": "fed_text", "kind": "fomc_statement",
                                    "published_at": "2025-10-29T18:00:00Z", "title": "FOMC statement",
                                    "meta": {"key_date": "2025-10-29"}}])
    eventbuild.build()
    return TestClient(server.app, headers={"X-Kaiju": "ui"})


def test_page_summary_search_detail_and_a_correction(client):
    # the page itself is development-only (left out of the public copy, then 404); its API is what this tests
    assert client.get("/concept").status_code == (200 if os.path.isfile(os.path.join(server.STATIC_DIR, "concept.html")) else 404)
    s = client.get("/api/concept/summary").json()
    assert s["docs"] == 1 and s["events"] >= 1
    ev = client.get("/api/concept/events", params={"q": "FOMC"}).json()["events"]
    eid = ev[0]["event_id"]
    assert client.get("/api/concept/event/" + eid).json()["mentions"]
    assert client.post("/api/concept/override", json={"kind": "rename", "payload": {"event": eid, "title": "Oct cut"},
                                                      "reason": ""}).status_code == 400
    r = client.post("/api/concept/override", json={"kind": "rename", "payload": {"event": eid, "title": "Oct cut"},
                                                   "reason": "clearer"})
    assert r.status_code == 200
    assert client.get("/api/concept/event/" + eid, params={"with_corrections": True}).json()["title"] == "Oct cut"
    assert client.post("/api/concept/override", json={"kind": "delete_all", "payload": {}, "reason": "x"}).status_code == 400
