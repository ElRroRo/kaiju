"""The owner's judgements: votes are kept, the page never learns which side is the model's, gates need every vote. Pure ASCII."""
import json

import pytest

from kaiju import judge


def _put(tmp_path, monkeypatch, kind, rows):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    (tmp_path / "judge").mkdir(exist_ok=True)
    (tmp_path / "judge" / (kind + ".json")).write_text(json.dumps(rows))


def test_pairs_hide_the_side_and_count_only_when_complete(tmp_path, monkeypatch):
    _put(tmp_path, monkeypatch, "pairs", [{"id": "p%d" % i, "with_model": "left" if i % 2 else "right", "left": {}, "right": {}} for i in range(20)])
    assert "with_model" not in json.dumps(judge.page("pairs"))
    for i in range(19):
        judge.vote("pairs", "p%d" % i, "left" if i % 2 else "right")
    assert judge.result("pairs")["gate"] is None and judge.result("pairs")["left"] == 1
    judge.vote("pairs", "p19", "same")
    r = judge.result("pairs")
    assert r["with_model_preferred"] == 19 and r["same"] == 1 and r["gate"] is True
    for i in range(6):
        judge.vote("pairs", "p%d" % i, "same")                    # a changed mind replaces the vote, and is kept
    assert judge.result("pairs")["with_model_preferred"] == 13 and judge.result("pairs")["gate"] is False
    assert len((tmp_path / "judge" / "votes.jsonl").read_text().splitlines()) == 26


def test_lines_need_forty_and_thirty_eight(tmp_path, monkeypatch):
    _put(tmp_path, monkeypatch, "lines", [{"id": "l%d" % i} for i in range(40)])
    for i in range(40):
        judge.vote("lines", "l%d" % i, "acceptable" if i < 38 else "not_acceptable")
    assert judge.result("lines")["gate"] is True
    judge.vote("lines", "l0", "cannot_tell")
    assert judge.result("lines")["gate"] is False
    for bad in (("lines", "nope", "acceptable"), ("lines", "l1", "left"), ("other", "l1", "left")):
        with pytest.raises(ValueError):
            judge.vote(*bad)


def test_no_items_is_not_a_pass(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    assert judge.result("pairs")["gate"] is None and judge.page("lines")["items"] == []


def test_a_pair_the_reading_does_not_change_counts_as_no_difference_and_is_not_shown(tmp_path, monkeypatch):
    _put(tmp_path, monkeypatch, "pairs", [{"id": "p%d" % i, "with_model": "left", "left": {}, "right": {}, "identical": i < 8} for i in range(20)])
    assert len(judge.page("pairs")["items"]) == 12 and "identical" not in json.dumps(judge.page("pairs"))
    for i in range(8, 20):
        judge.vote("pairs", "p%d" % i, "left")
    r = judge.result("pairs")
    assert r["with_model_preferred"] == 12 and r["same"] == 8 and r["gate"] is False


def test_the_lines_gate_also_says_how_each_part_did(tmp_path, monkeypatch):
    _put(tmp_path, monkeypatch, "lines", [{"id": "l%d" % i, "part": "a" if i < 20 else "b"} for i in range(40)])
    for i in range(40):
        judge.vote("lines", "l%d" % i, "acceptable" if i else "not_acceptable")
    assert judge.result("lines")["parts"] == {"a": [19, 20], "b": [20, 20]}
    assert "part" not in judge.page("lines")["items"][0]
