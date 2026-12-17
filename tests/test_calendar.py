"""Offline tests for release-calendar awareness. Synthetic dates, no store.

The distinction under test is the one that makes it useful: **late is not the
same claim as dead.** A monthly print three months overdue is worth chasing; a
series whose last annual print was in 1988 is discontinued, and mixing them
would bury the first under the second.

    python tests/test_calendar.py
"""

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import calendar  # noqa: E402


def _monthly(n, end):
    out, d = [], end
    for _ in range(n):
        out.append(d)
        y, m = (d.year, d.month - 1) if d.month > 1 else (d.year - 1, 12)
        d = dt.date(y, m, 1)
    return sorted(out)


def main():
    today = dt.date(2026, 8, 17)

    dates = _monthly(24, dt.date(2026, 7, 1))
    e = calendar.expectation(dates, as_of=today)
    assert e["known"] and not e["overdue"], e
    assert 28 <= e["typical_gap_days"] <= 31, e
    print("ok  a monthly series printing on time is not flagged")

    dates = _monthly(24, dt.date(2026, 1, 1))
    e = calendar.expectation(dates, as_of=today)
    assert e["overdue"] is True, e
    assert e["apparently_discontinued"] is False, e
    print("ok  a few months late is overdue, and still only overdue")

    dates = _monthly(24, dt.date(2019, 1, 1))
    e = calendar.expectation(dates, as_of=today)
    assert e["apparently_discontinued"] is True, e
    assert e["overdue"] is False, "a dead series was reported as merely late"
    print("ok  many cycles late is discontinued, not overdue")

    e = calendar.expectation(_monthly(3, dt.date(2026, 7, 1)), as_of=today)
    assert e["known"] is False and "observations" in e["why"], e
    print("ok  too little history says so rather than guessing a rhythm")

    e = calendar.expectation([dt.date(2026, 1, 1)] * 12, as_of=today)
    assert e["known"] is False, e
    print("ok  a series with no positive gaps cannot have a rhythm read")

    # A daily series the publisher posts once a week, a few days in arrears:
    # by reference spacing it is "a week late" every week. Its arrivals say
    # weekly, and on that basis it is on time.
    daily = [dt.date(2026, 6, 1) + dt.timedelta(days=i) for i in range(140)]
    daily = [d for d in daily if d <= dt.date(2026, 10, 23)]
    weekly = [dt.date(2026, 8, 21) + dt.timedelta(days=7 * i) for i in range(10)]
    weekly = [d for d in weekly if d <= dt.date(2026, 10, 30)]
    asof = dt.date(2026, 10, 31)
    e = calendar.expectation(daily, as_of=asof, arrivals=weekly)
    assert e["overdue"] is False and "arrived" in e["basis"], e
    print("ok  a daily series published weekly is judged by its arrivals")

    e = calendar.expectation(daily, as_of=asof)
    assert e["overdue"] is False and "spacing" in e["basis"], e
    print("ok  without arrivals, a week's publication lag is inside the floor")

    e = calendar.expectation(daily, as_of=asof + dt.timedelta(days=30),
                             arrivals=weekly)
    assert e["overdue"] is True, e
    print("ok  a weekly publisher silent for a month is overdue")

    e = calendar.expectation(daily, as_of=asof, arrivals=weekly[:2])
    assert "spacing" in e["basis"], e
    print("ok  too few arrivals fall back to reference spacing, and say so")

    print("\nall calendar tests passed")
    return 0


def test_calendar():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
