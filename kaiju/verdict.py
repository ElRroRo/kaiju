"""Whether a finding was worth surfacing, which nothing has ever recorded.

A design decision leaves the epistemic weights uncalibrated and says the
missing piece is **a feedback signal, not arithmetic**. That is exactly right
and it has stayed missing: nothing in Kaiju marks a tile a false positive. The
scan judges fifteen thousand series against their own history every night and
is itself judged by nothing, which makes it the one component in the system not
held to the system's own evidentiary standard.

This is the record. It is deliberately small.

**A verdict never feeds back into a scan.** A design decision makes a scan a
pure function of `(store, as_of)`, and a ranker that consulted its own past
verdicts would break that purity in the one place where it costs the most - the
backtest would then be scoring a ranker that had already seen the answers.
So this table is written by the cockpit, read by `tools/backtest_scan.py`, and
never imported by `anomaly`.

**Calibrating `EPISTEMIC_WEIGHT` from what accumulates here is a separate
decision** and is not taken by this module. A design decision says the missing piece
is the signal; this supplies the signal rather than spending it.

The key is `(family, subject, ref_date)` rather than a tile id, because a tile
has no identity across scans: the same finding re-derived tomorrow is the same
finding, and a verdict given once should still apply to it.

Pure ASCII by project convention.
"""

from .canvas import connect as _meta_connect, run_ddl_once as _run_ddl_once

# What a reader can say about a finding. Deliberately two, plus an explicit
# "cannot tell", because a scale invites a precision nobody has.
VERDICTS = ("mattered", "noise", "unclear")


def connect():
    con = _meta_connect()
    try:
        _run_ddl_once(con, "finding_verdict", lambda c: c.execute("""
            CREATE TABLE IF NOT EXISTS finding_verdict (
                family      VARCHAR NOT NULL,
                subject     VARCHAR NOT NULL,
                ref_date    DATE,
                verdict     VARCHAR NOT NULL,
                scan_as_of  DATE,
                note        VARCHAR,
                recorded_at TIMESTAMP NOT NULL
            )"""))
    except Exception:
        con.close()
        raise
    return con


def record(family, subject, verdict, ref_date=None, scan_as_of=None,
           note=None, con=None):
    """Log one verdict. The newest for a key wins; earlier ones are kept.

    History is kept rather than overwritten because changing your mind about a
    finding is itself information - a tile called noise in August and right in
    November is the most instructive row this table can hold.
    """
    if verdict not in VERDICTS:
        raise ValueError("verdict must be one of %s, got %r"
                         % (", ".join(VERDICTS), verdict))
    own = con is None
    con = con or connect()
    try:
        con.execute(
            "INSERT INTO finding_verdict VALUES (?, ?, ?, ?, ?, ?, now())",
            [str(family), str(subject), ref_date, verdict, scan_as_of, note])
        return {"ok": True, "family": family, "subject": str(subject),
                "verdict": verdict}
    finally:
        if own:
            con.close()


def latest(con=None):
    """`{(family, subject, ref_date): row}` - the newest verdict per finding."""
    own = con is None
    con = con or connect()
    try:
        rows = con.execute("""
            SELECT family, subject, ref_date, verdict, scan_as_of, note,
                   recorded_at
            FROM finding_verdict ORDER BY recorded_at""").fetchall()
    finally:
        if own:
            con.close()
    out = {}
    for fam, subj, ref, v, as_of, note, at in rows:
        out[(fam, subj, ref)] = {
            "family": fam, "subject": subj,
            "ref_date": ref.isoformat() if ref else None,
            "verdict": v,
            "scan_as_of": as_of.isoformat() if as_of else None,
            "note": note, "recorded_at": at.isoformat() if at else None}
    return out


def summary(con=None):
    """What has been judged so far, and how far that is from being enough.

    The count matters more than the ratio here. A design decision's weights are five
    numbers; calibrating them against a dozen verdicts would be a worse kind of
    false precision than leaving them alone, and this says so rather than
    presenting a ratio that looks like evidence.
    """
    rows = latest(con=con)
    counts = {}
    per_family = {}
    for r in rows.values():
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
        f = per_family.setdefault(r["family"], {})
        f[r["verdict"]] = f.get(r["verdict"], 0) + 1
    total = len(rows)
    return {
        "judged": total,
        "by_verdict": counts,
        "by_family": per_family,
        "verdicts": list(VERDICTS),
        "note": ("a verdict is a record, never an input - a design decision "
                 "keeps the scan a pure function of (store, as_of), and a "
                 "ranker that read these would make its own backtest "
                 "meaningless"),
        "enough_to_calibrate": total >= 200,
        "calibration_note": (
            "the design's epistemic weights stay uncalibrated until there is "
            "a real record to calibrate against; %d judged so far"
            % total),
    }
