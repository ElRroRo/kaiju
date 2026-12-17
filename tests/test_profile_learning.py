"""Offline tests for the design's learned reach.

The invariant is not "does it learn" but the constraint the decision puts on
learning: **reach may raise and may never suppress, and behaviour can never
close the door the serendipity reserve holds open.**

    python tests/test_profile_learning.py
"""

import datetime as dt
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CAT = [
    {"series_id": 1, "source": "x", "source_code": "A"},
    {"series_id": 2, "source": "x", "source_code": "B"},
    {"series_id": 3, "source": "x", "source_code": "C"},
]


def _fresh():
    import importlib
    root = tempfile.mkdtemp(prefix="kaiju-learn-")
    os.environ["KAIJU_DATA"] = root
    import kaiju.canvas as canvas
    import kaiju.ontology as ontology
    import kaiju.profile as profile
    importlib.reload(canvas)
    importlib.reload(ontology)
    importlib.reload(profile)
    return profile, root


def main():
    saved = os.environ.get("KAIJU_DATA")
    profile, root = _fresh()
    try:
        assert profile.reach_map(CAT, profile={}) == {}, \
            "an unconfigured, unused Kaiju must report uniform reach"
        print("ok  nothing declared and nothing opened means uniform reach")

        for _ in range(4):
            profile.record_open(2)
        reach = profile.reach_map(CAT, profile={})
        assert reach[2] > 0, reach
        assert reach[1] == 0.0 and reach[3] == 0.0, reach
        print("ok  opening a series raises only that series")

        assert reach[2] <= profile.LEARNED_CAP + 1e-9, reach[2]
        # The threshold `scan` uses to decide what counts as low reach.
        assert profile.LEARNED_CAP < 0.34, profile.LEARNED_CAP
        print("ok  learning is capped below the low-reach threshold, so it "
              "cannot empty the serendipity reserve")

        # Declared beats learned, and learning cannot pull a declaration down.
        prof = {"series": ["x/A"]}
        reach = profile.reach_map(CAT, profile=prof)
        assert reach[1] == 1.0, reach
        for _ in range(50):
            profile.record_open(2)
        reach = profile.reach_map(CAT, profile=prof)
        assert reach[1] == 1.0, "learning lowered a declared series"
        assert reach[2] <= profile.LEARNED_CAP + 1e-9
        print("ok  learning never lowers anything, including a declaration")

        # Decay: an old open must count for less than a fresh one.
        con = profile.opens_connect()
        con.execute("DELETE FROM series_open")
        old = dt.datetime.now() - dt.timedelta(days=10 * profile.HALF_LIFE_DAYS)
        con.execute("INSERT INTO series_open VALUES (?, ?, ?)", [7, old, "t"])
        con.execute("INSERT INTO series_open VALUES (?, now(), ?)", [8, "t"])
        con.close()
        scores = profile.learned_scores()
        assert scores[8] > scores[7], scores
        print("ok  an old open counts for less than a recent one")

        print("\nall reach-learning tests passed")
        return 0
    finally:
        if saved is None:
            os.environ.pop("KAIJU_DATA", None)
        else:
            os.environ["KAIJU_DATA"] = saved
        shutil.rmtree(root, ignore_errors=True)


def test_profile_learning():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
