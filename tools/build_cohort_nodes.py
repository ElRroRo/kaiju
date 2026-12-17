"""Create the firm and firm_cohort nodes, filling the graph's last two types.

The entity graph declared eight node types and used six. This adds the other
two from SEC's financial statement data sets - **read-only**, raw `sub`/`num`
tables only.

Cohorts are SIC-2, because that is the level the audit showed to be meaningful:
pooled across industries the numbers are artifacts, and within a cohort they
are informative. Firms are the largest filers in each cohort, which is a
practical cut rather than a claim - the graph is grown by use.

Usage:  python tools/build_cohort_nodes.py [--year 2023] [--firms-per-cohort 15]
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import cohorts, ontology  # noqa: E402


def main():
    argv = sys.argv[1:]
    year = int(argv[argv.index("--year") + 1]) if "--year" in argv else 2023
    per = (int(argv[argv.index("--firms-per-cohort") + 1])
           if "--firms-per-cohort" in argv else 15)

    if not cohorts.available():
        print("No SEC statement data on this machine - nothing built. "
              "Run `python -m kaiju.fsds` first.")
        return 1

    listing = cohorts.cohorts(year=year)
    if not listing.get("available"):
        print("could not read cohorts: %s" % listing.get("why"))
        return 1

    con = ontology.connect()
    n_cohorts = n_firms = 0
    try:
        for c in listing["cohorts"]:
            cohort_id = ontology.upsert_node(
                con, "firm_cohort", "US.SIC%s" % c["sic2"], c["label"])
            n_cohorts += 1
            for f in cohorts.cohort_firms(c["sic2"], year=year, limit=per):
                firm_id = ontology.upsert_node(
                    con, "firm", "CIK%010d" % f["cik"], f["name"])
                # Membership is asserted, permanent and directional.
                ontology.assert_edge(con, firm_id, cohort_id, "member_of",
                                     "asserted", None,
                                     basis="SEC SIC %s as filed, FY%d"
                                           % (f["sic"], year))
                n_firms += 1
    finally:
        con.close()
    print("built %d firm_cohort nodes and %d firm nodes (year %d)"
          % (n_cohorts, n_firms, year))
    print("The statement data was read, never written.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
