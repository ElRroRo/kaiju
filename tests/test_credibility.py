"""Offline tests for the per-series credibility mechanism.

The property under test is not "does it store a flag" but the thing the design
actually promises: **Kaiju records a dispute and never resolves it.** A merge,
a correction or a blended series would be editorialising, so there must be no
code path that produces one.

    python tests/test_credibility.py
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _fresh():
    import importlib
    root = tempfile.mkdtemp(prefix="kaiju-cred-")
    os.environ["KAIJU_DATA"] = root
    import kaiju.canvas as canvas
    import kaiju.credibility as credibility
    importlib.reload(canvas)
    importlib.reload(credibility)
    return credibility, root


def main():
    saved = os.environ.get("KAIJU_DATA")
    credibility, root = _fresh()
    try:
        con = credibility.connect()

        assert len(credibility.STATES) == 4, credibility.STATES
        assert "disputed_methodology" in credibility.STATES
        assert "disputed_integrity" in credibility.STATES
        print("ok  four states, not a boolean")

        try:
            credibility.annotate(con, "s", "c", "sketchy", "no")
            raise AssertionError("an invented state was accepted")
        except ValueError:
            pass
        print("ok  an unknown state is refused")

        credibility.annotate(
            con, "worldbank", "TUR.FP_CPI_TOTL_ZG", "disputed_methodology",
            "contested basket", alt_source="enag", alt_code="TUR_CPI_ENAG",
            alt_status=credibility.ALT_UNREACHABLE)
        a = credibility.for_series(con, "worldbank", "TUR.FP_CPI_TOTL_ZG")
        assert a["state"] == "disputed_methodology"
        assert a["alt_series"]["source_code"] == "TUR_CPI_ENAG"
        # The whole point: a pointer, never a merge.
        assert a["alt_series"]["merged"] is False
        assert "does not adjudicate" in a["kaiju_position"]
        print("ok  an alternative measure is a pointer, never a merge")

        # Per series, not per source: a sibling series of the same source must
        # be untouched by the annotation on its neighbour.
        assert credibility.for_series(
            con, "worldbank", "TUR.NY_GDP_MKTP_KD_ZG") is None
        print("ok  annotation is per series, so a sibling stays unflagged")

        assert a["alt_series"]["status"] == credibility.ALT_UNREACHABLE
        assert any(u["source_code"] == "TUR_CPI_ENAG"
                   for u in credibility.UNCOLLECTABLE)
        print("ok  an unreachable alternative is recorded, not fabricated")

        # There must be no adjustment surface at all. If one is ever added,
        # this test is where the design change has to be argued.
        forbidden = [n for n in dir(credibility)
                     if any(w in n.lower()
                            for w in ("adjust", "correct", "merge", "blend",
                                      "reconcile"))]
        assert not forbidden, forbidden
        print("ok  the module exposes no way to adjust or merge a series")

        # Only held series get annotated.
        n = credibility.apply_map(con, catalogue=[
            {"source": "worldbank", "source_code": "ARG.FP_CPI_TOTL_ZG"}])
        assert n == 1, n
        print("ok  only series the store actually holds are annotated")

        con.close()
        print("\nall credibility tests passed")
        return 0
    finally:
        import shutil
        if saved is None:
            os.environ.pop("KAIJU_DATA", None)
        else:
            os.environ["KAIJU_DATA"] = saved
        shutil.rmtree(root, ignore_errors=True)


def test_credibility():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
