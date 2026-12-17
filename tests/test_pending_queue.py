"""Queued writes must not happen, and agent opens must not become the owner's.

Two containment claims, both of the kind that hold until one edit stops them
holding and nothing notices.

**A design decision:** an agent surface that queues a retire must leave the store
exactly as it found it. The guard this replaces was a two-field confirmation,
under a comment saying *"A dialog is not a safeguard: anything that can click
can accept one"* - written after a browser checker retired **2,032 live
series**. A model satisfies a confirmation more reliably than that checker did,
so the only guard that survives contact is one where the agent's call has no
apply path at all.

**A design decision:** an agent open must not reach `learned_scores()`. It feeds
`profile.reach_map` with a 45-day half-life, so one unattended sweep would
raise hundreds of series toward the cap and leave the owner's own signal
meaningless for a month and a half.

Everything here runs against a temporary store. Nothing touches the real
`kaiju_meta.duckdb`, and nothing retires a real series - the lesson from the
`check_ui.py` incident is that a test which proves a guard by tripping it on
live data has already done the damage it was checking for.

    python -m pytest tests/test_pending_queue.py -q
"""

import os
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests import _tmproot                                       # noqa: E402

ROOT = os.path.join(tempfile.gettempdir(), "kaiju-test-pending")      # used by the fixture, not at import

from kaiju import agents, ontology, pending, profile, retire     # noqa: E402


@pytest.fixture(autouse=True)
def _fresh():
    shutil.rmtree(ROOT, ignore_errors=True)
    os.makedirs(ROOT, exist_ok=True)
    _tmproot.use(ROOT)
    yield
    shutil.rmtree(ROOT, ignore_errors=True)


# ------------------------------------------------------------ a design decision

def test_queueing_a_retire_changes_nothing():
    before = set(retire.retired_ids())
    row = pending.queue("retire", {"series_ids": [1, 2, 3],
                                   "reason": "looks dead"},
                        author="claude-code")
    assert row["status"] == pending.PENDING
    assert set(retire.retired_ids()) == before, (
        "queueing a retire actually retired something")
    assert row["preview"]["count"] == 3, (
        "the queue must show what it would do; a count with no sample is what "
        "made the 2,032 sweep look reasonable")


def test_binning_a_queued_write_never_performs_it():
    before = set(retire.retired_ids())
    row = pending.queue("retire", {"series_ids": [7]}, author="agent-b")
    pending.bin(row["pending_id"])
    assert set(retire.retired_ids()) == before
    assert pending.get(row["pending_id"])["status"] == pending.BINNED
    assert pending.listing() == [], "a binned write is still listed as pending"


def test_a_decided_write_cannot_be_decided_twice():
    row = pending.queue("retire", {"series_ids": [7]}, author="agent-b")
    pending.bin(row["pending_id"])
    with pytest.raises(ValueError):
        pending.apply(row["pending_id"])
    with pytest.raises(ValueError):
        pending.bin(row["pending_id"])


def test_only_registered_operations_can_be_queued():
    """An unregistered op must refuse loudly rather than queue unapplyable work.

    A tool added later that forgets to register would otherwise fill the queue
    with rows that fail only when a human clicks apply, which is the worst
    possible moment to discover it.
    """
    with pytest.raises(pending.UnknownOp):
        pending.queue("delete_everything", {}, author="agent-b")


def test_apply_performs_the_write_when_a_human_asks():
    """The other half: the queue must not be a way of losing work.

    Applied against the entity graph rather than the series store, because an
    assert is reversible in place and needs no fixture data.
    """
    con = ontology.connect()
    try:
        for code in ("AAA", "BBB"):
            ontology.upsert_node(con, "sector", code, label=code)
    finally:
        con.close()
    src = ontology.node_id("sector", "AAA")
    tgt = ontology.node_id("sector", "BBB")

    row = pending.queue("assert", {"source_id": src, "target_id": tgt,
                                   "edge_type": "supplies_to",
                                   "note": "queued by a test"},
                        author="claude-code")
    con = ontology.connect()
    try:
        assert ontology.asserted_edges(con) == [], "queueing already asserted"
    finally:
        con.close()

    done = pending.apply(row["pending_id"], decided_by="owner")
    assert done["status"] == pending.APPLIED
    assert done["decided_by"] == "owner"

    con = ontology.connect()
    try:
        claims = ontology.asserted_edges(con)
        assert len(claims) == 1
        assert claims[0]["basis"].startswith("asserted by the owner")
    finally:
        con.close()


# ------------------------------------------------------------ a design decision

def test_agent_opens_never_reach_learned_scores():
    for _ in range(50):
        agents.record_open(series_id=42, author="claude-code",
                           client="claude-code", tool="kaiju_dossier")
    assert profile.learned_scores() == {}, (
        "agent opens leaked into the owner's learned reach; one unattended "
        "sweep would now be shaping the home screen for 45 days")

    seen = agents.interest(days=7)
    assert seen["series"][0]["series_id"] == 42
    assert seen["series"][0]["opens"] == 50
    assert seen["affects_ranking"] is False


def test_the_owners_own_opens_still_learn():
    """The containment must be one-directional, or it has broken the feature."""
    con = profile.opens_connect()
    try:
        profile.record_open(1234, con=con)
    finally:
        con.close()
    assert profile.learned_scores(), (
        "recording an owner open no longer learns anything - the agent "
        "containment has broken the mechanism it was meant to protect")


# ------------------------------------------------------------ a design decision

def test_author_string_labels_what_is_self_reported():
    assert agents.author_string("claude-code", "2.1", "claude-opus-5") == (
        "claude-code 2.1 (self-reported: claude-opus-5)")
    assert agents.author_string("agent-b") == "agent-b"
    assert "self-reported" not in agents.author_string("agent-b")
    assert agents.author_string(None) == agents.UNKNOWN
