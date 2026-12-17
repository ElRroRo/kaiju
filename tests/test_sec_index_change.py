"""SEC stopped publishing form.*.idx after 2026-12-04; the daily JSON index replaced it.

list_8k read the missing file as a holiday, so every weekday from 7 December was recorded "ok, 0 listed" and the
capture stored no 8-K for a week. These tests keep that from coming back."""
import datetime as dt
import json

import pytest

from kaiju import capture
from kaiju.textsources import edgar

# three rows as SEC wrote them in index.20261208.json (fetched 2026-12-11)
JSON_ROWS = [
    {"cik": "1800", "companyName": "ABBOTT LABORATORIES", "formType": "144", "dateFiled": "20261208",
     "fileName": "edgar/data/1800/0001620564-26-000010.txt"},
    {"cik": "2488", "companyName": "ADVANCED MICRO DEVICES INC", "formType": "8-K", "dateFiled": "20261208",
     "fileName": "edgar/data/2488/0000002488-26-000223.txt"},
    {"cik": "320193", "companyName": "APPLE INC", "formType": "8-K/A", "dateFiled": "20261208",
     "fileName": "edgar/data/320193/0000320193-26-000101.txt"},
]
MON = dt.date(2026, 12, 8)


def _sec(monkeypatch, names, files):
    monkeypatch.setattr(edgar, "quarter_files", lambda day: names)
    calls = []

    def get(url, *a, **k):
        calls.append(url)
        for name, body in files.items():
            if url.endswith("/" + name):
                return body, {}
        raise AssertionError("unexpected request %s" % url)
    from kaiju import net
    monkeypatch.setattr(net, "get", get)
    return calls


def test_the_json_index_lists_the_days_8ks():
    rows = edgar.parse_json_index(json.dumps(JSON_ROWS).encode())
    assert [(r["form"], r["cik"], r["company"]) for r in rows] == [
        ("8-K", "2488", "ADVANCED MICRO DEVICES INC"), ("8-K/A", "320193", "APPLE INC")]
    assert rows[0]["path"] == "edgar/data/2488/0000002488-26-000223.txt"


def test_a_json_index_without_forms_is_a_layout_change():
    with pytest.raises(ValueError):
        edgar.parse_json_index(json.dumps([{"cik": "1", "fileName": "x.txt"}]).encode())


def test_a_day_with_only_the_json_index_is_read_from_it(monkeypatch):
    calls = _sec(monkeypatch, {"company.20261208.idx", "index.20261208.json"},
                 {"index.20261208.json": json.dumps(JSON_ROWS).encode()})
    assert len(edgar.list_8k(MON)) == 2
    assert calls == [edgar.json_index_url(MON)]


def test_the_form_index_still_comes_first_where_it_exists(monkeypatch):
    form = ("Form Type   Company Name   CIK   Date Filed   File Name\n" + "-" * 40 + "\n"
            "8-K         ACME CORP      123   20261204     edgar/data/123/0000000123-26-000001.txt   \n")
    calls = _sec(monkeypatch, {"form.20261204.idx", "index.20261204.json"}, {"form.20261204.idx": form.encode()})
    assert [r["cik"] for r in edgar.list_8k(dt.date(2026, 12, 4))] == ["123"]
    assert calls == [edgar.daily_index_url(dt.date(2026, 12, 4))]


def test_a_day_indexed_in_a_form_kaiju_cannot_read_is_an_error_not_a_holiday(monkeypatch):
    _sec(monkeypatch, {"company.20261208.idx", "form.20261204.idx"}, {})
    with pytest.raises(ValueError, match="no form Kaiju reads"):
        edgar.list_8k(MON)


def test_a_day_with_no_index_at_all_is_a_holiday(monkeypatch):
    _sec(monkeypatch, {"form.20261204.idx", "index.20261204.json"}, {})
    assert edgar.list_8k(dt.date(2026, 12, 25)) == []


def _state(entries, last_ok):
    return {"sec_8k": {"last_ok": last_ok, "history": [
        {"day": d, "status": "ok", "listed": n, "new": n, "errors": 0} for d, n in entries]}}


def test_weekdays_recorded_empty_since_the_change_are_redone_once():
    st = _state([("2026-12-04", 205), ("2026-12-05", 0), ("2026-12-06", 0), ("2026-12-07", 0),
                 ("2026-12-08", 0), ("2026-12-09", 0), ("2026-12-10", 0)], "2026-12-10")
    assert capture.repair_empty_8k_days(st) == dt.date(2026, 12, 7)
    assert st["sec_8k"]["last_ok"] == "2026-12-06"
    days = capture.days_to_run("sec_8k", st, dt.date(2026, 12, 11))
    assert days[0] == dt.date(2026, 12, 7) and days[-1] == dt.date(2026, 12, 10)
    st["sec_8k"]["last_ok"] = "2026-12-11"
    assert capture.repair_empty_8k_days(st) is None and st["sec_8k"]["last_ok"] == "2026-12-11"


def test_an_empty_weekday_before_the_change_and_weekends_are_left_alone():
    st = _state([("2026-11-26", 0), ("2026-12-05", 0), ("2026-12-06", 0)], "2026-12-06")
    assert capture.repair_empty_8k_days(st) is None
    assert st["sec_8k"]["last_ok"] == "2026-12-06"
