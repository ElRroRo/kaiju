"""Tests for the firm-cohort layer. Offline; skips cleanly without SEC statement data.

The audit's central warning is the thing under test: **a cohort metric must
never be pooled, and low coverage is usually correct data rather than a gap.**
So coverage is always reported, and a cohort is never silently dropped for
being sparse.

    python tests/test_cohorts.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import cohorts  # noqa: E402


def test_metric_families_cover_the_tag_evolution():
    tags = cohorts.METRICS["revenue"]["tags"]
    assert "Revenues" in tags
    # ASC 606 renamed the dominant revenue tag; asking for one alone reported
    # 25% coverage where the audit found 92-99%.
    assert any("RevenueFromContractWithCustomer" in t for t in tags), tags
    assert "SalesRevenueNet" in tags, tags
    print("ok  revenue is a family of tags spanning the ASC 606 change")


def test_unknown_metric_is_refused():
    out = cohorts.cohort_metric("36", metric="vibes")
    assert out["available"] is False
    assert "unsupported metric" in out["why"], out["why"]
    print("ok  an unknown metric is refused with the known ones named")


def test_absent_warehouse_is_reported_not_faked():
    saved = cohorts._warehouse
    try:
        cohorts._warehouse = lambda: os.path.join(saved(), "does-not-exist")
        out = cohorts.cohort_metric("36")
        assert out["available"] is False
        assert "python -m kaiju.fsds" in out["why"], out["why"]
        assert cohorts.cohort_firms("36") == []
    finally:
        cohorts._warehouse = saved
    print("ok  a missing warehouse is reported, never invented")


def test_live_cohort_shape():
    if not cohorts.available():
        print("skip  no SEC statement data on this machine")
        return
    m = cohorts.cohort_metric("36", "revenue", start_year=2022)
    assert m["available"], m.get("why")
    assert m["years"], "no years returned for a populated cohort"
    for y in m["years"]:
        # Coverage is always present, so a thin cohort is visible rather than
        # quietly dropped.
        assert 0.0 <= y["coverage"] <= 1.0, y
        assert y["reporting"] <= y["filers"], y
    assert "never pooled" in m["note"]
    print("ok  a live cohort reports coverage on every year")

    # Banks correctly do not report Revenues; that must show as low coverage
    # rather than as an error or an empty result.
    banks = cohorts.cohort_metric("60", "revenue", start_year=2022)
    assert banks["available"], banks.get("why")
    if banks["years"]:
        assert banks["years"][0]["coverage"] < 0.5, banks["years"][0]
        print("ok  banks show low revenue coverage, which is correct data")


def main():
    for fn in (test_metric_families_cover_the_tag_evolution,
               test_unknown_metric_is_refused,
               test_absent_warehouse_is_reported_not_faked,
               test_live_cohort_shape):
        fn()
    print("\nall cohort tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
