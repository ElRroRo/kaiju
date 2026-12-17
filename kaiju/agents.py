"""Who is calling, and what the agents have been looking at. A design decision.

Two small things that both come down to the same discipline `kaiju/credibility.py`
already follows: **record what you were told, point at it, and never
adjudicate.**

**Identity.** MCP's `initialize` handshake carries
`clientInfo {name, version}` and **does not carry the model name**. So an
author string is protocol-derived where it can be and self-reported where it
must be, and it says which is which:

    suggested by claude-code (self-reported: claude-opus-5) on 2026-08-18

**Opens.** `profile.reach_map` folds in `learned_scores()`, the
45-day-decay signal fed by `POST /api/opened` and stored in `series_open`. An
agent's opens must not land there. One unattended sweep would raise five
hundred series to the 0.30 cap and leave the signal meaningless for a month and
a half, and afterwards nothing could say which opens were the owner's.

They land in `agent_open` instead, and are surfaced as a **proposal**: here is
what the agents kept returning to, promote any of it into the profile if you
agree. That is the same two-key shape as a design decision, and it is also the
nearest thing yet to the feedback signal a design decision says is missing - dated,
attributable, and kept apart from the thing it might one day calibrate.

Pure ASCII by project convention.
"""

import datetime as _dt

from .canvas import connect as _meta_connect, run_ddl_once as _run_ddl_once

UNKNOWN = "an unidentified client"


def connect():
    con = _meta_connect()
    try:
        _run_ddl_once(con, "agent_open", lambda c: c.execute("""
            CREATE TABLE IF NOT EXISTS agent_open (
                opened_at  TIMESTAMP NOT NULL,
                author     VARCHAR,
                client     VARCHAR,
                series_id  INTEGER,
                node_id    VARCHAR,
                tool       VARCHAR
            )"""))
    except Exception:
        con.close()
        raise
    return con


def author_string(client=None, client_version=None, model=None):
    """The `basis` string a write carries. Protocol first, self-report labelled.

    A lying client is indistinguishable from an honest one, which is stated
    rather than defended against: nothing here is adversarial, and pretending
    otherwise by demanding an `author` argument would make a purely
    self-reported field *look* more official than the protocol-derived one.
    """
    who = (client or UNKNOWN).strip()
    if client_version:
        who = "%s %s" % (who, client_version)
    if model:
        who = "%s (self-reported: %s)" % (who, str(model).strip())
    return who


def record_open(series_id=None, node_id=None, author=None, client=None,
                tool=None, con=None, when=None):
    """Log that an agent looked at something. Never touches `series_open`."""
    if series_id is None and not node_id:
        return None
    own = con is None
    con = con or connect()
    try:
        con.execute(
            "INSERT INTO agent_open (opened_at, author, client, series_id, "
            "node_id, tool) VALUES (?,?,?,?,?,?)",
            [when or _dt.datetime.now(), author, client,
             int(series_id) if series_id is not None else None,
             node_id, tool])
        return True
    finally:
        if own:
            con.close()


def interest(days=7, limit=25, con=None):
    """What the agents kept returning to, and an explicit note that it is inert.

    Returned with the promotion path spelled out, because a list of counts with
    no next step is a dashboard rather than a proposal.
    """
    own = con is None
    con = con or connect()
    try:
        since = _dt.datetime.now() - _dt.timedelta(days=int(days))
        series = con.execute(
            "SELECT series_id, count(*) n, max(opened_at) last_at "
            "FROM agent_open WHERE opened_at >= ? AND series_id IS NOT NULL "
            "GROUP BY 1 ORDER BY n DESC LIMIT ?", [since, int(limit)]
        ).fetchall()
        nodes = con.execute(
            "SELECT node_id, count(*) n, max(opened_at) last_at "
            "FROM agent_open WHERE opened_at >= ? AND node_id IS NOT NULL "
            "GROUP BY 1 ORDER BY n DESC LIMIT ?", [since, int(limit)]
        ).fetchall()
        by_author = con.execute(
            "SELECT coalesce(author, ?) a, count(*) n FROM agent_open "
            "WHERE opened_at >= ? GROUP BY 1 ORDER BY n DESC",
            [UNKNOWN, since]).fetchall()
    finally:
        if own:
            con.close()

    cat = {}
    try:
        from . import read
        cat = {c["series_id"]: c for c in read.catalog(limit=200000,
                                                       include_retired=True)}
    except Exception:
        pass

    out_series = []
    for sid, n, last in series:
        m = cat.get(sid, {})
        out_series.append({
            "series_id": sid, "opens": n,
            "last_opened": last.isoformat() if last else None,
            "code": ("%s/%s" % (m["source"], m["source_code"])
                     if m else None),
            "title": m.get("title")})

    return {
        "since": since.date().isoformat(),
        "days": int(days),
        "series": out_series,
        "entities": [{"node_id": nid, "opens": n,
                      "last_opened": last.isoformat() if last else None}
                     for nid, n, last in nodes],
        "by_author": [{"author": a, "opens": n} for a, n in by_author],
        "affects_ranking": False,
        "note": ("none of this has touched reach. Agent opens are kept out of "
                 "`series_open` on purpose so one "
                 "unattended sweep cannot flatten the owner's own signal for "
                 "a 45-day half-life. To act on it, declare the entities in "
                 "`kaiju.local.json` under `profile`; that is the only thing "
                 "that moves reach."),
    }
