"""Tests for Kaiju explain v2 ranking by meaning (, goal-concept-map-8k.md).

Pure ASCII by project convention.
"""

import datetime as dt
import numpy as np
import pytest

from kaiju import explain, spine, textstore


DIM = 8


def make_fake_embedder():
    """Deterministic fake embedder mapping semantic topics to distinct orthogonal dimensions.

    - Dim 0: rates and monetary policy
    - Dim 1: energy and petroleum
    - Dim 2: corporate administration and real estate leases
    - Dim 3: equity markets
    """
    kw_map = {
        "sofr": 0, "rate": 0, "rates": 0, "yield": 0, "yields": 0, "fomc": 0,
        "monetary": 0, "interest": 0, "cut": 0, "target": 0,
        "oil": 1, "crude": 1, "brent": 1, "wti": 1, "gas": 1, "energy": 1, "petroleum": 1,
        "lease": 2, "warehouse": 2, "office": 2, "rent": 2, "tenant": 2, "headquarters": 2,
        "equity": 3, "stock": 3, "s&p": 3, "index": 3,
    }

    def _embed(texts):
        out = []
        for text in texts:
            t = (text or "").lower()
            v = np.zeros(DIM, dtype=np.float32)
            matched = False
            for word, dim in kw_map.items():
                if word in t:
                    v[dim] += 1.0
                    matched = True
            if not matched:
                v[7] = 1.0  # background / other dimension
            norm = float(np.linalg.norm(v))
            if norm > 0:
                v = v / norm
            out.append(v)
        return np.array(out, dtype=np.float32)

    return _embed


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    # Seed institutions and sample companies in the entity spine
    spine.save(spine.institution_rows())
    spine.save([
        {
            "entity_id": "cik:0001", "kind": "company", "name": "First Bank Corp",
            "aliases": ["First Bank"], "cik": "0001", "lei": None,
            "tickers": ["FBANK"], "exchanges": ["NYSE"],
            "sic": "6021", "sector": "Depository institutions",
            "state_of_incorporation": "DE", "country": "US",
            "addresses": None, "source": "sec_edgar",
        },
        {
            "entity_id": "cik:0002", "kind": "company", "name": "Wildcat Drilling Inc",
            "aliases": ["Wildcat Oil"], "cik": "0002", "lei": None,
            "tickers": ["WDC"], "exchanges": ["NYSE"],
            "sic": "1311", "sector": "Oil and gas extraction",
            "state_of_incorporation": "TX", "country": "US",
            "addresses": None, "source": "sec_edgar",
        },
        {
            "entity_id": "cik:0003", "kind": "company", "name": "Corner Grocery Stores",
            "aliases": ["Corner Grocery"], "cik": "0003", "lei": None,
            "tickers": ["CGR"], "exchanges": ["NASDAQ"],
            "sic": "5411", "sector": "Food stores",
            "state_of_incorporation": "OH", "country": "US",
            "addresses": None, "source": "sec_edgar",
        },
    ])
    yield tmp_path


def _setup_v2_store(event_specs, mention_specs, concept_specs):
    """Helper to register documents, mentions, events, and concepts in textstore."""
    bid_events = textstore.start_build("test-events", "1", causal=True, note="v2 test events")
    bid_concepts = textstore.start_build("test-concepts", "1", causal=True, note="v2 test concepts")

    doc_rows = []
    mention_rows = []
    event_rows = []
    member_rows = []
    concept_rows = []
    cm_rows = []

    for d in mention_specs:
        mid = d["mention_id"]
        doc_id = "doc:" + mid
        pub = d["published_at"]
        doc_rows.append({
            "doc_id": doc_id, "source": d.get("source", "sec_8k"), "kind": d.get("kind", "8-K"),
            "url": "https://sec.gov/" + doc_id, "title": d.get("what", ""),
            "published_at": pub, "recorded_at": pub,
            "entity_ids": [d["entity_id"]] if d.get("entity_id") else [],
            "language": "en", "chars": 100, "content_hash": "h" + mid, "raw_kept": False,
            "meta": None,
        })
        mention_rows.append({
            "mention_id": mid, "doc_id": doc_id, "source": d.get("source", "sec_8k"),
            "published_at": pub, "recorded_at": pub,
            "entity_id": d.get("entity_id"), "entity_text": d.get("entity_text"),
            "entity_type": d.get("entity_type", "company"),
            "entity_role": "subject", "counterparty": None, "entities": None,
            "what": d.get("what", ""), "event_type": d.get("event_type", "other"),
            "modality": "announced", "happened_on": None, "effective_on": None,
            "refers_to": None, "condition": None, "basis": None, "note": None,
            "places": None, "amounts": None, "macro_link": None,
            "evidence": d.get("what", ""), "confidence": "high",
            "extractor": "test", "extractor_version": "1",
        })

    for ev in event_specs:
        eid = ev["event_id"]
        event_rows.append({
            "event_id": eid, "parent_event_id": ev.get("parent_event_id"),
            "build_id": bid_events, "title": ev["title"],
            "date_start": ev["date"], "date_end": ev["date"],
            "event_type": ev.get("event_type", "other"), "caused_by": None,
            "recorded_at": ev["published_at"],
        })
        for mid in ev["mentions"]:
            member_rows.append({
                "event_id": eid, "mention_id": mid,
                "build_id": bid_events, "valid_from": ev["published_at"],
            })

    for c in concept_specs:
        cid = c["concept_id"]
        concept_rows.append({
            "concept_id": cid, "build_id": bid_concepts,
            "born_at": c["born_at"], "label": c.get("label", cid),
            "recorded_at": c["born_at"],
        })
        for mid, assigned_at in c["members"]:
            cm_rows.append({
                "concept_id": cid, "mention_id": mid,
                "build_id": bid_concepts, "assigned_at": assigned_at,
                "cosine": 0.95, "recorded_at": assigned_at,
            })

    textstore.append("documents", doc_rows)
    textstore.append("mentions", mention_rows)
    textstore.append("events", event_rows)
    textstore.append("members", member_rows)
    textstore.append("concepts", concept_rows)
    textstore.append("concept_members", cm_rows)


def test_concept_relevant_event_outranks_word_overlap_only():
    """Done-when 7: explain ranks by concept relevance instead of word overlap.

    Event A is concept-relevant to a rates move (Fed cut decision), but shares few
    surface words with 'Secured Overnight Financing Rate (SOFR)'.
    Event B has heavy verbatim word overlap with the title ('Secured Overnight Rate Financing'),
    but its concept is a warehouse lease.

    Under v1 (baseline), Event B outranks Event A because of literal word overlap.
    Under v2 (meaning), Event A outranks Event B because concept relevance dominates.
    """
    embedder = make_fake_embedder()
    vstore = {
        "m_a": np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),  # rate cut
        "m_b": np.array([0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),  # lease
    }

    mentions = [
        {"mention_id": "m_a", "entity_id": "cik:0001", "published_at": "2025-10-29T18:00:00Z",
         "what": "Commercial bank lowers borrowing benchmark interest charges by 25 basis points",
         "event_type": "corporate_announcement"},
        {"mention_id": "m_b", "entity_id": "cik:0001", "published_at": "2025-10-29T18:00:00Z",
         "what": "Secured Overnight Rate Financing statement regarding warehouse lease",
         "event_type": "corporate_announcement"},
    ]
    events = [
        {"event_id": "E:rate_meaning", "title": "First Bank commercial lending benchmark reduction",
         "date": "2025-10-29", "published_at": "2025-10-29T18:00:00Z",
         "event_type": "corporate_announcement", "mentions": ["m_a"]},
        {"event_id": "E:lease_words", "title": "Secured Overnight Rate Financing Statement on Lease",
         "date": "2025-10-29", "published_at": "2025-10-29T18:00:00Z",
         "event_type": "corporate_announcement", "mentions": ["m_b"]},
    ]
    concepts = [
        {"concept_id": "c:rate_cut", "born_at": "2025-10-29T23:59:59Z",
         "members": [("m_a", "2025-10-29T18:00:00Z")]},
        {"concept_id": "c:lease", "born_at": "2025-10-29T23:59:59Z",
         "members": [("m_b", "2025-10-29T18:00:00Z")]},
    ]

    _setup_v2_store(events, mentions, concepts)

    # 1. Under v1 baseline: word overlap favors Event B
    r_v1 = explain.explain(
        "Secured Overnight Financing Rate (SOFR)", dt.date(2025, 10, 30),
        countries=["US"], ranking="v1",
    )
    assert r_v1["ranking_used"] == "v1"
    assert r_v1["events"][0]["event_id"] == "E:lease_words"
    assert r_v1["events"][0]["why"]["topic"] > 0

    # 2. Under v2 meaning: concept relevance correctly elevates Event A
    r_v2 = explain.explain(
        "Secured Overnight Financing Rate (SOFR)", dt.date(2025, 10, 30),
        countries=["US"], ranking="v2", embed_fn=embedder, vector_store=vstore,
    )
    assert r_v2["ranking_used"] == "v2"
    assert len(r_v2["events"]) >= 1
    top = r_v2["events"][0]
    assert top["event_id"] == "E:rate_meaning"
    assert top["why"]["concept"] > 0


def test_finance_filer_outranks_unrelated_for_rates_series():
    """Done-when 7: filer relevance replaces flat place boost.

    For a rates series, a financial filer (bank / SIC 6021) outranks an unrelated
    filer (oil driller / SIC 1311) when concept relevance is equal.
    """
    embedder = make_fake_embedder()
    vstore = {
        "m_bank": np.array([0.7, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),
        "m_oil": np.array([0.7, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),
    }

    mentions = [
        {"mention_id": "m_bank", "entity_id": "cik:0001", "published_at": "2025-10-29T12:00:00Z",
         "what": "Quarterly borrowing facility rate benchmark update",
         "event_type": "credit_facility"},
        {"mention_id": "m_oil", "entity_id": "cik:0002", "published_at": "2025-10-29T12:00:00Z",
         "what": "Quarterly borrowing facility rate benchmark update",
         "event_type": "credit_facility"},
    ]
    events = [
        {"event_id": "E:bank_credit", "title": "First Bank borrowing facility rate benchmark",
         "date": "2025-10-29", "published_at": "2025-10-29T12:00:00Z",
         "event_type": "credit_facility", "mentions": ["m_bank"]},
        {"event_id": "E:oil_credit", "title": "Wildcat Drilling borrowing facility rate benchmark",
         "date": "2025-10-29", "published_at": "2025-10-29T12:00:00Z",
         "event_type": "credit_facility", "mentions": ["m_oil"]},
    ]
    concepts = [
        {"concept_id": "c:credit_fac", "born_at": "2025-10-29T23:59:59Z",
         "members": [("m_bank", "2025-10-29T12:00:00Z"), ("m_oil", "2025-10-29T12:00:00Z")]},
    ]

    _setup_v2_store(events, mentions, concepts)

    r = explain.explain(
        "SOFR", dt.date(2025, 10, 30),
        countries=["US"], ranking="v2", embed_fn=embedder, vector_store=vstore,
    )
    assert r["ranking_used"] == "v2"
    assert len(r["events"]) == 2

    top = r["events"][0]
    second = r["events"][1]

    # The bank outranks the oil company for a rates series
    assert top["event_id"] == "E:bank_credit"
    assert second["event_id"] == "E:oil_credit"
    assert top["why"]["filer"] == 1.0
    assert second["why"]["filer"] == 0.0
    assert top["score"] > second["score"]


def test_no_lookahead():
    """Rewinds stay causal: concept centroids at as_of use ONLY member vectors
    visible by as_of. Mentions and events published after as_of do not leak."""
    embedder = make_fake_embedder()

    # m_past is on rates (dim 0). m_future points strictly in dim 1.
    vstore = {
        "m_past": np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),
        "m_future": np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),
    }

    mentions = [
        {"mention_id": "m_past", "entity_id": "inst:us-fed", "published_at": "2025-01-10T14:00:00Z",
         "what": "Fed cuts rate by 25 bps", "event_type": "policy_rate_decision"},
        {"mention_id": "m_future", "entity_id": "inst:us-fed", "published_at": "2025-01-28T14:00:00Z",
         "what": "Fed strategic review announcement", "event_type": "policy_rate_decision"},
    ]
    events = [
        {"event_id": "E:past", "title": "Fed rate cut event",
         "date": "2025-01-10", "published_at": "2025-01-10T14:00:00Z",
         "event_type": "policy_rate_decision", "mentions": ["m_past"]},
        {"event_id": "E:future", "title": "Fed future event",
         "date": "2025-01-28", "published_at": "2025-01-28T14:00:00Z",
         "event_type": "policy_rate_decision", "mentions": ["m_future"]},
    ]
    concepts = [
        {"concept_id": "c:fed_action", "born_at": "2025-01-10T23:59:59Z",
         "members": [("m_past", "2025-01-10T14:00:00Z"), ("m_future", "2025-01-28T14:00:00Z")]},
    ]

    _setup_v2_store(events, mentions, concepts)

    # Move date is 2025-01-10 with lag_days=3 -> as_of is 2025-01-13
    r = explain.explain(
        "SOFR", dt.date(2025, 1, 10), lag_days=3,
        countries=["US"], ranking="v2", embed_fn=embedder, vector_store=vstore,
    )
    assert r["ranking_used"] == "v2"
    assert r["causal_only"] is True

    # 1. Future event must not be visible
    event_ids = [e["event_id"] for e in r["events"]]
    assert "E:past" in event_ids
    assert "E:future" not in event_ids

    # 2. Concept centroid must only use m_past (pointing in dim 0), giving exact cosine 1.0.
    # If m_future had leaked into the centroid, the centroid would be [0.707, 0.707]
    # giving cosine 0.707 to the query [1.0, 0.0].
    top = r["events"][0]
    assert np.isclose(top["why"]["concept"], 1.0, atol=1e-3)


def test_fallback_without_vector_store():
    """Without a vector store or embedder, ranking='v2' falls back to v1
    and says so in ranking_used."""
    mentions = [
        {"mention_id": "m1", "entity_id": "inst:us-fed", "published_at": "2025-10-29T18:00:00Z",
         "what": "FOMC rate decision statement", "event_type": "policy_rate_decision"},
    ]
    events = [
        {"event_id": "E:fomc", "title": "Federal Reserve FOMC rate decision",
         "date": "2025-10-29", "published_at": "2025-10-29T18:00:00Z",
         "event_type": "policy_rate_decision", "mentions": ["m1"]},
    ]
    _setup_v2_store(events, mentions, [])

    # No vector_store passed, no embed_fn passed
    r = explain.explain(
        "SOFR", dt.date(2025, 10, 30),
        countries=["US"], ranking="v2", vector_store=None, embed_fn=None,
    )
    assert r["ranking_used"] == "v1 (no vector store)"
    assert len(r["events"]) == 1
    assert r["events"][0]["event_id"] == "E:fomc"
    # Carries v1 why parts
    assert "place" in r["events"][0]["why"]
    assert "topic" in r["events"][0]["why"]


def test_default_ranking_remains_v1():
    """explain(...) defaults to ranking='v1' until acceptance."""
    mentions = [
        {"mention_id": "m1", "entity_id": "inst:us-fed", "published_at": "2025-10-29T18:00:00Z",
         "what": "FOMC rate decision statement", "event_type": "policy_rate_decision"},
    ]
    events = [
        {"event_id": "E:fomc", "title": "Federal Reserve FOMC rate decision",
         "date": "2025-10-29", "published_at": "2025-10-29T18:00:00Z",
         "event_type": "policy_rate_decision", "mentions": ["m1"]},
    ]
    _setup_v2_store(events, mentions, [])

    r = explain.explain("SOFR", dt.date(2025, 10, 30), countries=["US"])
    assert r["ranking_used"] == "v1"


def test_score_parts_and_weights_breakdown():
    """Every response carries as_of, ranking_used and per-item score parts."""
    embedder = make_fake_embedder()
    vstore = {
        "m1": np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),
    }
    mentions = [
        {"mention_id": "m1", "entity_id": "cik:0001", "published_at": "2025-10-30T10:00:00Z",
         "what": "Bank rate benchmark update", "event_type": "credit_facility"},
    ]
    events = [
        {"event_id": "E:1", "title": "Bank rate benchmark update",
         "date": "2025-10-30", "published_at": "2025-10-30T10:00:00Z",
         "event_type": "credit_facility", "mentions": ["m1"]},
    ]
    concepts = [
        {"concept_id": "c:rates", "born_at": "2025-10-30T23:59:59Z",
         "members": [("m1", "2025-10-30T10:00:00Z")]},
    ]
    _setup_v2_store(events, mentions, concepts)

    custom_weights = {"w_c": 0.60, "w_f": 0.25, "w_t": 0.15}
    r = explain.explain(
        "SOFR", dt.date(2025, 10, 30),
        ranking="v2", embed_fn=embedder, vector_store=vstore, weights=custom_weights,
    )
    assert r["as_of"] is not None
    assert r["ranking_used"] == "v2"

    ev = r["events"][0]
    parts = ev["score_parts"]
    assert parts["w_c"] == 0.60
    assert parts["w_f"] == 0.25
    assert parts["w_t"] == 0.15
    assert parts["concept_relevance"] > 0
    assert parts["filer_relevance"] == 1.0  # Bank for rates
    assert parts["time_proximity"] == 1.0   # Same day

    expected_score = 0.60 * parts["concept_relevance"] + 0.25 * parts["filer_relevance"] + 0.15 * parts["time_proximity"]
    assert np.isclose(ev["score"], expected_score, atol=1e-3)


def test_energy_series_maps_to_mining_oil_filers():
    """Filer relevance table maps energy prices to mining & oil filers (SIC 1311)."""
    embedder = make_fake_embedder()
    vstore = {
        "m_oil": np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),
        "m_store": np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),
    }
    mentions = [
        {"mention_id": "m_oil", "entity_id": "cik:0002", "published_at": "2025-10-30T10:00:00Z",
         "what": "Crude oil production cut announced", "event_type": "energy_supply_shock"},
        {"mention_id": "m_store", "entity_id": "cik:0003", "published_at": "2025-10-30T10:00:00Z",
         "what": "Crude oil production cut announced", "event_type": "energy_supply_shock"},
    ]
    events = [
        {"event_id": "E:oil_driller", "title": "Wildcat Drilling announces crude cut",
         "date": "2025-10-30", "published_at": "2025-10-30T10:00:00Z",
         "event_type": "energy_supply_shock", "mentions": ["m_oil"]},
        {"event_id": "E:grocery_store", "title": "Corner Grocery announces crude cut",
         "date": "2025-10-30", "published_at": "2025-10-30T10:00:00Z",
         "event_type": "energy_supply_shock", "mentions": ["m_store"]},
    ]
    concepts = [
        {"concept_id": "c:oil_cut", "born_at": "2025-10-30T23:59:59Z",
         "members": [("m_oil", "2025-10-30T10:00:00Z"), ("m_store", "2025-10-30T10:00:00Z")]},
    ]
    _setup_v2_store(events, mentions, concepts)

    r = explain.explain(
        "Crude Oil (Brent)", dt.date(2025, 10, 30),
        ranking="v2", embed_fn=embedder, vector_store=vstore,
    )
    assert r["events"][0]["event_id"] == "E:oil_driller"
    assert r["events"][0]["why"]["filer"] == 1.0
    assert r["events"][1]["event_id"] == "E:grocery_store"
    assert r["events"][1]["why"]["filer"] == 0.0


def test_corporate_actions_remain_separated_and_never_causes():
    """Corporate actions (dividends, splits) keep showing in corporate_actions and are never causes."""
    embedder = make_fake_embedder()
    vstore = {
        "m_act": np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),
        "m_norm": np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),
    }
    # Add a yahoo_actions doc for dividend
    textstore.append("documents", [
        {"doc_id": "act:div1", "source": "yahoo_actions", "kind": "dividend",
         "url": "https://finance.yahoo.com/x", "title": "Dividend",
         "published_at": "2025-10-28T00:00:00Z", "recorded_at": "2025-10-28T00:00:00Z",
         "entity_ids": [], "language": "en", "chars": 50, "content_hash": "hdiv",
         "raw_kept": False, "meta": {"ticker": "AAPL", "ex_date": "2025-10-28", "amount": 0.25}},
    ])
    mentions = [
        {"mention_id": "m_act", "entity_id": "cik:0001", "published_at": "2025-10-28T10:00:00Z",
         "what": "Ex-dividend Apple dividend payout", "event_type": "ex_dividend"},
        {"mention_id": "m_norm", "entity_id": "cik:0001", "published_at": "2025-10-28T10:00:00Z",
         "what": "Quarterly earnings results", "event_type": "corporate_announcement"},
    ]
    events = [
        {"event_id": "E:div_event", "title": "Apple ex-dividend",
         "date": "2025-10-28", "published_at": "2025-10-28T10:00:00Z",
         "event_type": "ex_dividend", "mentions": ["m_act"]},
        {"event_id": "E:norm_event", "title": "Quarterly earnings report",
         "date": "2025-10-28", "published_at": "2025-10-28T10:00:00Z",
         "event_type": "corporate_announcement", "mentions": ["m_norm"]},
    ]
    concepts = [
        {"concept_id": "c:div", "born_at": "2025-10-28T23:59:59Z", "members": [("m_act", "2025-10-28T10:00:00Z")]},
        {"concept_id": "c:earn", "born_at": "2025-10-28T23:59:59Z", "members": [("m_norm", "2025-10-28T10:00:00Z")]},
    ]
    _setup_v2_store(events, mentions, concepts)

    r = explain.explain(
        "Apple, close (Yahoo, AAPL)", dt.date(2025, 10, 30), window_days=5,
        ranking="v2", embed_fn=embedder, vector_store=vstore,
    )
    # Dividend appears in corporate_actions
    assert len(r["corporate_actions"]) == 1
    assert r["corporate_actions"][0]["action"] == "dividend"
    assert r["corporate_actions"][0]["amount_per_share"] == 0.25

    # Dividend event is NOT listed in ranked events
    event_ids = [e["event_id"] for e in r["events"]]
    assert "E:div_event" not in event_ids
    assert "E:norm_event" in event_ids


def test_module_level_embedder_and_vector_store():
    """Pluggable module-level explain.embed_text and explain.vector_store work seamlessly."""
    embedder = make_fake_embedder()
    vstore = {
        "m1": np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32),
    }
    mentions = [
        {"mention_id": "m1", "entity_id": "cik:0001", "published_at": "2025-10-30T10:00:00Z",
         "what": "Bank rate benchmark update", "event_type": "credit_facility"},
    ]
    events = [
        {"event_id": "E:1", "title": "Bank rate benchmark update",
         "date": "2025-10-30", "published_at": "2025-10-30T10:00:00Z",
         "event_type": "credit_facility", "mentions": ["m1"]},
    ]
    concepts = [
        {"concept_id": "c:rates", "born_at": "2025-10-30T23:59:59Z",
         "members": [("m1", "2025-10-30T10:00:00Z")]},
    ]
    _setup_v2_store(events, mentions, concepts)

    # Plug into module level
    explain.embed_text = embedder
    explain.vector_store = vstore
    try:
        r = explain.explain("SOFR", dt.date(2025, 10, 30), ranking="v2")
        assert r["ranking_used"] == "v2"
        assert len(r["events"]) == 1
    finally:
        explain.embed_text = None
        explain.vector_store = None


def test_invalid_ranking_raises_value_error():
    """Passing an unknown ranking raises ValueError."""
    with pytest.raises(ValueError, match="unknown ranking 'v3'"):
        explain.explain("SOFR", dt.date(2025, 10, 30), ranking="v3")

