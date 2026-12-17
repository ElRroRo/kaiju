"""Tests for the nightly 8-K text queue and concept_queue job in kaiju/capture.py.

Rules tested:
- after sec_8k stores the day's 8-Ks, writes that day's filings through edgar_segments.segments
  to a local parquet queue at ~/kaiju-data/concept-map/queue/8k/<date>.parquet with the same
  columns as the Drive reader's output;
- concept_queue copies the queue to Drive via RCLONE and records under transient rules;
- extraction hook EXTRACT defaults to None.

Pure ASCII by project convention.
"""

import datetime as dt
import json
import os
from unittest import mock

import pandas as pd
import pytest

from kaiju import capture, settings, textstore


import pathlib

FIX = pathlib.Path(__file__).parent / "fixtures"


@pytest.fixture
def temp_kaiju(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    f = tmp_path / "kaiju.local.json"
    f.write_text(json.dumps({"contact": "test@example.org", "sources": {}}))
    monkeypatch.setattr(settings, "PATH", str(f))
    settings._cache["mtime"] = None
    return str(tmp_path)


def test_sec_8k_writes_queue_parquet(temp_kaiju):
    day = dt.date(2025, 9, 16)
    raw = (FIX / "edgar" / "0001104659-25-090368-trim.txt").read_text()
    f_item = {
        "cik": 1750,
        "company": "AAR CORP",
        "form": "8-K",
        "path": "edgar/data/1750/0001104659-25-090368.txt",
    }

    status, info = capture.job_sec_8k(
        day,
        set(),
        fetch_list=lambda d: [f_item],
        fetch_sub=lambda p: raw,
    )
    assert status == "ok"
    assert info["new"] == 1

    queue_path = os.path.join(temp_kaiju, "concept-map", "queue", "8k", "2025-09-16.parquet")
    assert os.path.exists(queue_path), "Queue parquet was not written"

    df = pd.read_parquet(queue_path)
    assert len(df) == 1
    row = df.iloc[0]

    # Verify columns from Drive reader's output
    expected_cols = [
        "path", "cik", "form_index", "company_index", "date_filed", "status", "error",
        "accession", "form", "company", "sic", "published_at", "time_basis", "items",
        "doc_types", "text", "text_chars", "body_chars", "segments",
    ]
    for col in expected_cols:
        assert col in df.columns, f"Missing column: {col}"

    assert row["accession"] == "0001104659-25-090368"
    assert row["status"] == "ok"
    assert row["cik"] == 1750
    assert row["company"] == "AAR CORP"
    assert row["text"] is not None

    # Verify segments were produced by edgar_segments.segments
    segs = json.loads(row["segments"])
    assert isinstance(segs, list)
    assert len(segs) > 0
    kinds = [s["kind"] for s in segs]
    assert "item" in kinds or "exhibit" in kinds


def test_concept_queue_copies_to_drive(temp_kaiju, monkeypatch):
    monkeypatch.setenv("KAIJU_CONCEPT_REMOTE", "remote:kaiju/concept-map")
    day = dt.date(2022, 4, 15)
    queue_dir = os.path.join(temp_kaiju, "concept-map", "queue", "8k")
    os.makedirs(queue_dir, exist_ok=True)
    queue_file = os.path.join(queue_dir, "2022-04-15.parquet")
    pd.DataFrame([{"accession": "test-acc", "text": "test"}]).to_parquet(queue_file)

    recorded_cmds = []

    def fake_rclone(*args):
        recorded_cmds.append(list(args))
        return mock.MagicMock(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(capture, "RCLONE", fake_rclone)

    status, info = capture.job_concept_queue(day, set())
    assert status == "ok"
    assert info["copied"] == 1
    assert len(recorded_cmds) == 1
    cmd = recorded_cmds[0]
    assert cmd[0] == "copyto"
    assert cmd[1] == queue_file
    assert cmd[2] == "remote:kaiju/concept-map/queue/8k/2022-04-15.parquet"


def test_concept_queue_extract_hook(temp_kaiju, monkeypatch):
    monkeypatch.setenv("KAIJU_CONCEPT_REMOTE", "remote:kaiju/concept-map")
    day = dt.date(2022, 4, 15)
    queue_dir = os.path.join(temp_kaiju, "concept-map", "queue", "8k")
    os.makedirs(queue_dir, exist_ok=True)
    queue_file = os.path.join(queue_dir, "2022-04-15.parquet")
    pd.DataFrame([{"accession": "test-acc"}]).to_parquet(queue_file)

    monkeypatch.setattr(capture, "RCLONE", lambda *args: mock.MagicMock(returncode=0))

    # Verify default is None
    assert capture.EXTRACT is None

    # Verify hook is invoked when set
    hook_mock = mock.MagicMock()
    monkeypatch.setattr(capture, "EXTRACT", hook_mock)

    status, info = capture.job_concept_queue(day, set())
    assert status == "ok"
    hook_mock.assert_called_once_with(queue_file, day)


def test_concept_queue_transient_on_failure(temp_kaiju, monkeypatch):
    monkeypatch.setenv("KAIJU_CONCEPT_REMOTE", "remote:kaiju/concept-map")
    day = dt.date(2022, 4, 15)
    queue_dir = os.path.join(temp_kaiju, "concept-map", "queue", "8k")
    os.makedirs(queue_dir, exist_ok=True)
    queue_file = os.path.join(queue_dir, "2022-04-15.parquet")
    pd.DataFrame([{"accession": "test-acc"}]).to_parquet(queue_file)

    def failing_rclone(*args):
        raise RuntimeError("network failure: connection reset by peer")

    monkeypatch.setattr(capture, "RCLONE", failing_rclone)
    monkeypatch.setattr(capture.transient, "RETRY_PAUSE_SECONDS", 0)

    # Run capture only for concept_queue
    rep = capture.run(today=day + dt.timedelta(days=1), jobs=["concept_queue"])
    assert rep["concept_queue"]["status"] == "transient"
    assert "retrying" in rep["concept_queue"]["reason"]

    # State file should show transient status
    state = capture.load_state()
    assert state["concept_queue"]["consecutive_failures"] == 1


def test_without_a_remote_the_queue_stays_here(temp_kaiju, monkeypatch):
    from kaiju import settings
    day = dt.date(2022, 4, 15)
    queue_dir = os.path.join(temp_kaiju, "concept-map", "queue", "8k")
    os.makedirs(queue_dir, exist_ok=True)
    open(os.path.join(queue_dir, "2022-04-15.parquet"), "wb").close()
    monkeypatch.delenv("KAIJU_CONCEPT_REMOTE", raising=False)
    monkeypatch.setattr(settings, "path_setting", lambda name, env=None: None)
    monkeypatch.setattr(capture, "RCLONE", lambda *a: (_ for _ in ()).throw(AssertionError("rclone was called")))
    status, info = capture.job_concept_queue(day, set())
    assert status == "skipped" and "no concept_remote" in info["reason"]
