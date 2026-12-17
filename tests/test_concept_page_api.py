"""FastAPI TestClient tests for concept map test-page APIs.

Tests:
- GET /concept page serving
- GET /api/concept/concepts (listing, search, limits, as_of filtering)
- GET /api/concept/concept/{id} (labels, phrases, paged members, as_of, 404s)
- GET /api/concept/themes (empty [], populated with monthly activity series, as_of)
- POST /api/concept/override round-trip for concept_rename, concept_merge,
  concept_split, and concept_reject.

Pure ASCII by project convention.
"""

import datetime as dt
import os
import numpy as np
import pyarrow as pa
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from kaiju import concepts, server, spine, textstore  # noqa: E402


def _unit_vec(dim, base_idx, noise=0.0):
    v = np.zeros(dim, dtype=np.float32)
    v[base_idx] = 1.0
    if noise != 0.0:
        v += np.float32(noise)
    norm = float(np.linalg.norm(v))
    return (v / norm).tolist()


def _make_table(rows):
    schema = pa.schema([
        ("mention_id", pa.string()),
        ("published_at", pa.timestamp("us", tz="UTC")),
        ("entity_id", pa.string()),
        ("vec", pa.list_(pa.float32())),
        ("what", pa.string()),
        ("evidence", pa.string()),
    ])
    cols = {n: [] for n in schema.names}
    for r in rows:
        for f in schema:
            val = r.get(f.name)
            if pa.types.is_timestamp(f.type) and val is not None:
                val = textstore._ts(val)
            cols[f.name].append(val)
    return pa.Table.from_pydict(cols, schema=schema)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    spine.save(spine.institution_rows())

    # Build documents and mentions in textstore
    docs = [
        {"doc_id": "doc1", "source": "sec_8k", "kind": "8-K", "url": "https://sec.gov/doc1",
         "title": "Steel Tariff Filing", "published_at": "2025-01-10T12:00:00Z"},
        {"doc_id": "doc2", "source": "sec_8k", "kind": "8-K", "url": "https://sec.gov/doc2",
         "title": "Steel Duties Filing", "published_at": "2025-01-15T12:00:00Z"},
        {"doc_id": "doc3", "source": "sec_8k", "kind": "8-K", "url": "https://sec.gov/doc3",
         "title": "CFO Resignation 8-K", "published_at": "2025-02-10T12:00:00Z"},
        {"doc_id": "doc4", "source": "sec_8k", "kind": "8-K", "url": "https://sec.gov/doc4",
         "title": "CFO Departure 8-K", "published_at": "2025-02-15T12:00:00Z"},
    ]
    textstore.append("documents", docs)

    mentions_data = [
        {"mention_id": "m1", "doc_id": "doc1", "source": "sec_8k", "published_at": "2025-01-10T12:00:00Z",
         "entity_id": "E1", "what": "Tariff announced on imported steel", "evidence": "Item 8.01 steel tariff",
         "modality": "announced", "extractor": "test_ext"},
        {"mention_id": "m2", "doc_id": "doc2", "source": "sec_8k", "published_at": "2025-01-15T12:00:00Z",
         "entity_id": "E2", "what": "Import duty imposed on steel shipments", "evidence": "Item 7.01 custom duties",
         "modality": "announced", "extractor": "test_ext"},
        {"mention_id": "m3", "doc_id": "doc3", "source": "sec_8k", "published_at": "2025-02-10T12:00:00Z",
         "entity_id": "E3", "what": "Chief financial officer resigned", "evidence": "Item 5.02 CFO resignation",
         "modality": "happened", "extractor": "test_ext"},
        {"mention_id": "m4", "doc_id": "doc4", "source": "sec_8k", "published_at": "2025-02-15T12:00:00Z",
         "entity_id": "E4", "what": "CFO departure and interim appointment", "evidence": "Item 5.02 officer change",
         "modality": "happened", "extractor": "test_ext"},
    ]
    textstore.append("mentions", mentions_data)

    # Online concept build
    dim = 4
    input_rows = [
        {"mention_id": "m1", "published_at": "2025-01-10T12:00:00Z", "entity_id": "E1",
         "vec": _unit_vec(dim, 0), "what": "Tariff announced on imported steel", "evidence": "Item 8.01 steel tariff"},
        {"mention_id": "m2", "published_at": "2025-01-15T12:00:00Z", "entity_id": "E2",
         "vec": _unit_vec(dim, 0), "what": "Import duty imposed on steel shipments", "evidence": "Item 7.01 custom duties"},
        {"mention_id": "m3", "published_at": "2025-02-10T12:00:00Z", "entity_id": "E3",
         "vec": _unit_vec(dim, 1), "what": "Chief financial officer resigned", "evidence": "Item 5.02 CFO resignation"},
        {"mention_id": "m4", "published_at": "2025-02-15T12:00:00Z", "entity_id": "E4",
         "vec": _unit_vec(dim, 1), "what": "CFO departure and interim appointment", "evidence": "Item 5.02 officer change"},
    ]
    table = _make_table(input_rows)
    params = {"tau_assign": 0.8, "tau_birth": 0.8, "min_members": 2, "min_filers": 2}
    concepts.build(table, params=params, complete_through=dt.date(2025, 2, 28))

    return TestClient(server.app, headers={"X-Kaiju": "ui"})


def test_concept_html_page_served(client):
    if not os.path.isfile(os.path.join(server.STATIC_DIR, "concept.html")):
        assert client.get("/concept").status_code == 404      # the public copy leaves the page out
        return
    res = client.get("/concept")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    text = res.text
    assert "tab-concepts" in text
    assert "tab-themes" in text
    assert "IBM Plex Sans" in text
    assert "tabular-nums" in text


def test_concept_summary(client):
    s = client.get("/api/concept/summary").json()
    assert s["docs"] == 4
    assert s["mentions"] == 4
    assert s["concepts"] == 2
    assert s["concept_members"] == 4


def test_concepts_endpoint_and_as_of_filtering(client):
    # 1. Basic listing: 2 concepts
    res = client.get("/api/concept/concepts")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 2
    concepts_list = data["concepts"]
    assert len(concepts_list) == 2
    c1, c2 = concepts_list[0], concepts_list[1]
    assert "concept_id" in c1
    assert "label" in c1
    assert "born_at" in c1
    assert "member_count" in c1
    assert "top_terms" in c1
    assert c1["member_count"] == 2

    # 2. Search query filter
    res_q = client.get("/api/concept/concepts", params={"q": "steel"}).json()
    assert res_q["total"] == 1
    assert "steel" in res_q["concepts"][0]["label"].lower() or "tariff" in res_q["concepts"][0]["label"].lower()

    # 3. Limit filter
    res_lim = client.get("/api/concept/concepts", params={"limit": 1}).json()
    assert len(res_lim["concepts"]) == 1
    assert res_lim["total"] == 2

    # 4. as_of filtering: on 2025-01-31, only the steel concept (born in Jan) exists
    res_asof = client.get("/api/concept/concepts", params={"as_of": "2025-01-31"}).json()
    assert res_asof["total"] == 1
    assert res_asof["concepts"][0]["concept_id"] == "c:000001"


def test_concept_detail_endpoint_and_paging(client):
    # 1. Detail for c:000001
    res = client.get("/api/concept/concept/c:000001")
    assert res.status_code == 200
    detail = res.json()
    assert detail["concept_id"] == "c:000001"
    assert detail["label"]
    assert isinstance(detail["labels"], list)
    assert isinstance(detail["representative_phrases"], list)
    assert detail["total_members"] == 2
    assert len(detail["members"]) == 2

    # Check member structure
    m = detail["members"][0]
    assert m["mention_id"] in ("m1", "m2")
    assert m["what"]
    assert m["evidence"]
    assert m["url"]
    assert m["published_at"]

    # Verify members are sorted newest first
    pubs = [m["published_at"] for m in detail["members"]]
    assert pubs == sorted(pubs, reverse=True)

    # 2. Paging
    res_p1 = client.get("/api/concept/concept/c:000001", params={"page": 1, "page_size": 1}).json()
    assert res_p1["page"] == 1
    assert res_p1["page_size"] == 1
    assert res_p1["total_members"] == 2
    assert len(res_p1["members"]) == 1
    assert res_p1["members"][0]["mention_id"] == "m2"  # newer Jan 15

    res_p2 = client.get("/api/concept/concept/c:000001", params={"page": 2, "page_size": 1}).json()
    assert len(res_p2["members"]) == 1
    assert res_p2["members"][0]["mention_id"] == "m1"  # older Jan 10

    # 3. 404 for unknown concept
    assert client.get("/api/concept/concept/c:999999").status_code == 404

    # 4. 404 for concept not yet born at as_of
    assert client.get("/api/concept/concept/c:000002", params={"as_of": "2025-01-31"}).status_code == 404


def test_themes_endpoint(client):
    # 1. No themes built yet -> returns empty list []
    res_empty = client.get("/api/concept/themes")
    assert res_empty.status_code == 200
    assert res_empty.json() == []

    # 2. Populate themes and theme_members
    # First create an event in events and members
    textstore.append("builds", [{"build_id": "b-test", "builder": "test", "version": "1",
                                 "causal": True, "started_at": "2025-01-01T00:00:00Z", "note": "test"}])
    textstore.append("events", [
        {"event_id": "E1", "parent_event_id": None, "build_id": "b-test",
         "title": "US Steel Tariffs Announcement", "date_start": "2025-01-10", "date_end": "2025-01-15",
         "event_type": "trade_policy", "caused_by": None, "recorded_at": "2025-01-10T12:00:00Z"}
    ])
    textstore.append("members", [
        {"event_id": "E1", "mention_id": "m1", "build_id": "b-test", "valid_from": "2025-01-10T12:00:00Z"},
        {"event_id": "E1", "mention_id": "m2", "build_id": "b-test", "valid_from": "2025-01-15T12:00:00Z"}
    ])
    textstore.append("themes", [
        {"theme_id": "theme:tariffs", "snapshot_as_of": "2025-01-31T23:59:59Z",
         "name": "Trade Tariffs & Duties", "description": "Tariffs on international trade",
         "seeded": True, "build_id": "b-test"}
    ])
    textstore.append("theme_members", [
        {"theme_id": "theme:tariffs", "snapshot_as_of": "2025-01-31T23:59:59Z",
         "event_id": "E1", "build_id": "b-test"}
    ])

    res = client.get("/api/concept/themes")
    assert res.status_code == 200
    themes_list = res.json()
    assert len(themes_list) == 1
    t = themes_list[0]
    assert t["theme_id"] == "theme:tariffs"
    assert t["name"] == "Trade Tariffs & Duties"
    assert t["seeded"] is True
    assert t["n_events"] == 1
    assert "activity" in t
    assert len(t["activity"]) == 1
    assert t["activity"][0]["month"] == "2025-01"
    assert t["activity"][0]["count"] == 2

    # as_of before theme snapshot -> returns []
    res_past = client.get("/api/concept/themes", params={"as_of": "2024-12-31"}).json()
    assert res_past == []


def test_concept_overrides_roundtrip(client):
    # 1. Validation failures
    # Missing reason
    res_noreason = client.post("/api/concept/override", json={
        "kind": "concept_rename",
        "payload": {"concept": "c:000001", "label": "New Name"},
        "reason": "",
    })
    assert res_noreason.status_code == 400

    # Malformed payload (missing label)
    res_badpayload = client.post("/api/concept/override", json={
        "kind": "concept_rename",
        "payload": {"concept": "c:000001"},
        "reason": "missing label",
    })
    assert res_badpayload.status_code == 400

    # 2. Rename round-trip
    res_rename = client.post("/api/concept/override", json={
        "kind": "concept_rename",
        "payload": {"concept": "c:000001", "label": "Steel Tariffs & Trade"},
        "reason": "clearer description",
    })
    assert res_rename.status_code == 200
    assert "override_id" in res_rename.json()

    # Verify rename reflected when with_corrections=True
    c1 = client.get("/api/concept/concept/c:000001", params={"with_corrections": True}).json()
    assert c1["label"] == "Steel Tariffs & Trade"

    # 3. Split round-trip: split m2 into c:split-1
    res_split = client.post("/api/concept/override", json={
        "kind": "concept_split",
        "payload": {"from": "c:000001", "mentions": ["m2"], "new_concept": "c:split-1", "label": "Customs Duties Focus"},
        "reason": "separate sub-concept",
    })
    assert res_split.status_code == 200

    # Check that c:split-1 exists and has member m2
    split_c = client.get("/api/concept/concept/c:split-1", params={"with_corrections": True}).json()
    assert split_c["concept_id"] == "c:split-1"
    assert split_c["label"] == "Customs Duties Focus"
    assert split_c["total_members"] == 1
    assert split_c["members"][0]["mention_id"] == "m2"

    # Check c:000001 now has 1 member (m1)
    c1_after_split = client.get("/api/concept/concept/c:000001", params={"with_corrections": True}).json()
    assert c1_after_split["total_members"] == 1
    assert c1_after_split["members"][0]["mention_id"] == "m1"

    # 4. Reject round-trip: reject c:split-1
    res_rej = client.post("/api/concept/override", json={
        "kind": "concept_reject",
        "payload": {"concept": "c:split-1"},
        "reason": "rejecting test split",
    })
    assert res_rej.status_code == 200

    # Concept c:split-1 is now gone
    assert client.get("/api/concept/concept/c:split-1", params={"with_corrections": True}).status_code == 404

    # 5. Merge round-trip: merge c:000002 into c:000001
    res_merge = client.post("/api/concept/override", json={
        "kind": "concept_merge",
        "payload": {"into": "c:000001", "concepts": ["c:000002"]},
        "reason": "merging concepts",
    })
    assert res_merge.status_code == 200

    # c:000002 is gone
    assert client.get("/api/concept/concept/c:000002", params={"with_corrections": True}).status_code == 404

    # c:000001 now has m1, m3, m4
    c1_merged = client.get("/api/concept/concept/c:000001", params={"with_corrections": True}).json()
    m_ids = sorted(m["mention_id"] for m in c1_merged["members"])
    assert m_ids == ["m1", "m3", "m4"]
