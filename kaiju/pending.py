"""Agent writes wait here until a human clears them. A design decision.

The guard this replaces is already in the code, and its own comment names why
it is not enough: `/api/retire/category` demands `confirm=true` **and**
`acknowledge="overdue"` typed back, under the line *"A dialog is not a
safeguard: anything that can click can accept one."* That guard was built
against a browser checker which had just retired **2,032 live series** - every
GSW, OFR and PortWatch series among them. A language model satisfies a
two-field confirmation more reliably than the checker did, and the Antigravity
CLI runs headless with `--dangerously-skip-permissions`, so the client's own
permission prompt is not a backstop either.

So the agent surface cannot apply a write at all. It can only describe one.

**What queues and what does not is a design decision, and the rule is about the cost
of binning rather than the size or the kind:** a write lands directly if
binning it is a *delete*, and queues if binning it is an *archaeology problem*.
A `suggested` edge lands directly because its own layer already is quarantine;
a canvas lands directly because it is additive and is the agent's only place to
hold intermediate state across a multi-step session. Everything here changes
what an existing screen says, or leaves Kaiju entirely.

`vault publish` is in the queued set for the second reason. `vault._safe_path`
confines *where* Kaiju writes - the `Kaiju/` subtree of the vault - not
*whether*. A markdown file in the vault is outside Kaiju's rewind and outside
its undo, and a design decision makes it the permanent record that survives Kaiju.

Stored in the UI-owned `kaiju_meta.duckdb`; ingest never opens it.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import uuid

from .canvas import connect as _meta_connect, run_ddl_once as _run_ddl_once

# Every operation the agent surface may queue, with the module that actually
# performs it. Nothing outside this table can be applied, so a future tool that
# forgets to register lands as an explicit refusal rather than a silent write.
OPS = ("retire", "restore", "retire_category", "assert", "retract",
       "promote_suggested", "publish_canvas")

PENDING, APPLIED, BINNED = "pending", "applied", "binned"


class UnknownOp(Exception):
    """An operation the queue does not know how to apply."""


def connect():
    con = _meta_connect()
    try:
        _run_ddl_once(con, "pending_write", lambda c: c.execute("""
            CREATE TABLE IF NOT EXISTS pending_write (
                pending_id  VARCHAR PRIMARY KEY,
                created_at  TIMESTAMP,
                author      VARCHAR,
                op          VARCHAR NOT NULL,
                payload     VARCHAR NOT NULL,   -- JSON
                summary     VARCHAR,
                preview     VARCHAR,            -- JSON, computed when queued
                status      VARCHAR NOT NULL,
                decided_at  TIMESTAMP,
                decided_by  VARCHAR,
                result      VARCHAR             -- JSON, filled on apply
            )"""))
    except Exception:
        con.close()
        raise
    return con


# ------------------------------------------------------------------ queueing

def _preview(op, payload):
    """What this write would do, computed now, so the reader sees before.

    The browser dialog that lost 2,032 series showed a count and no sample.
    A count is what makes a sweep look reasonable; the sample is what makes it
    look wrong.
    """
    from . import read
    try:
        cat = {c["series_id"]: c for c in read.catalog(limit=200000,
                                                       include_retired=True)}
    except Exception:
        cat = {}

    def _named(ids):
        rows = []
        for sid in ids[:12]:
            m = cat.get(sid)
            rows.append({"series_id": sid,
                         "code": "%s/%s" % (m["source"], m["source_code"])
                                 if m else None,
                         "title": (m or {}).get("title")})
        return rows

    if op in ("retire", "restore"):
        ids = list(payload.get("series_ids") or [])
        return {"count": len(ids), "sample": _named(ids)}

    if op == "retire_category":
        from . import calendar as _calendar
        as_of = payload.get("as_of")
        d = _dt.date.fromisoformat(as_of) if as_of else None
        try:
            due = _calendar.overdue(as_of=d, catalogue=list(cat.values()),
                                    limit=200000)
        except Exception:
            return {"count": None,
                    "note": "the category could not be evaluated now; it is "
                            "recomputed when applied"}
        rows = (due["apparently_discontinued"]
                if payload.get("category") == "discontinued" else due["overdue"])
        ids = [r["series_id"] for r in rows]
        return {"count": len(ids), "sample": _named(ids),
                "note": "recomputed at apply time; the store moves under this"}

    if op in ("assert", "retract", "promote_suggested"):
        return {"edge": "%s -> %s (%s)" % (payload.get("source_id"),
                                           payload.get("target_id"),
                                           payload.get("edge_type"))}

    if op == "publish_canvas":
        from . import canvas as _canvas
        c = _canvas.get(payload.get("canvas_id"))
        if not c:
            return {"note": "no such canvas"}
        return {"title": c.get("title"), "as_of": str(c.get("as_of")),
                "series": len(c.get("series_ids") or []),
                "note": "writes a markdown file into the vault, which is "
                        "outside Kaiju's rewind and outside its undo"}
    return {}


def queue(op, payload, author, summary=None, con=None):
    """Record an intended write. Nothing changes in the store."""
    if op not in OPS:
        raise UnknownOp("%s is not a queueable operation; known: %s"
                        % (op, ", ".join(OPS)))
    own = con is None
    con = con or connect()
    try:
        pid = uuid.uuid4().hex[:12]
        con.execute(
            "INSERT INTO pending_write (pending_id, created_at, author, op, "
            "payload, summary, preview, status) VALUES (?,?,?,?,?,?,?,?)",
            [pid, _dt.datetime.now(), author, op, json.dumps(payload),
             summary or op, json.dumps(_preview(op, payload)), PENDING])
        return get(pid, con=con)
    finally:
        if own:
            con.close()


# ------------------------------------------------------------------- reading

def _row(r):
    (pid, made, author, op, payload, summary, preview, status,
     decided, decided_by, result) = r
    def _j(s):
        try:
            return json.loads(s) if s else None
        except ValueError:
            return None
    return {"pending_id": pid,
            "created_at": made.isoformat() if made else None,
            "author": author, "op": op, "payload": _j(payload),
            "summary": summary, "preview": _j(preview), "status": status,
            "decided_at": decided.isoformat() if decided else None,
            "decided_by": decided_by, "result": _j(result)}


_COLS = ("pending_id, created_at, author, op, payload, summary, preview, "
         "status, decided_at, decided_by, result")


def get(pending_id, con=None):
    own = con is None
    con = con or connect()
    try:
        r = con.execute("SELECT %s FROM pending_write WHERE pending_id = ?"
                        % _COLS, [pending_id]).fetchone()
        return _row(r) if r else None
    finally:
        if own:
            con.close()


def listing(status=PENDING, limit=200, con=None):
    own = con is None
    con = con or connect()
    try:
        sql = "SELECT %s FROM pending_write" % _COLS
        args = []
        if status:
            sql += " WHERE status = ?"
            args.append(status)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(int(limit))
        return [_row(r) for r in con.execute(sql, args).fetchall()]
    finally:
        if own:
            con.close()


# ------------------------------------------------------------------ deciding

def _apply(op, payload):
    """Perform the write. Only ever called from `apply`, only ever by a human.

    Imports are local so that queueing - which agents do - never drags in the
    modules that can change the store.
    """
    if op == "retire":
        from . import retire as _retire
        n = _retire.retire(payload["series_ids"],
                           reason=payload.get("reason")
                           or _retire.REASON_MANUAL,
                           note=payload.get("note"))
        return {"retired": n, "requested": len(payload["series_ids"])}

    if op == "restore":
        from . import retire as _retire
        return {"restored": _retire.restore(payload["series_ids"])}

    if op == "retire_category":
        from . import calendar as _calendar, read as _read, retire as _retire
        cat_name = payload["category"]
        as_of = payload.get("as_of")
        d = _dt.date.fromisoformat(as_of) if as_of else None
        due = _calendar.overdue(as_of=d, catalogue=_read.catalog(limit=200000),
                                limit=200000)
        rows = (due["apparently_discontinued"] if cat_name == "discontinued"
                else due["overdue"])
        ids = [r["series_id"] for r in rows]
        reason = (_retire.REASON_DISCONTINUED if cat_name == "discontinued"
                  else _retire.REASON_OVERDUE)
        n = _retire.retire(ids, reason=reason,
                           note="queued sweep of %s, applied %s"
                                % (cat_name, _dt.date.today().isoformat()))
        return {"retired": n, "matched": len(ids), "category": cat_name}

    if op in ("assert", "retract", "promote_suggested"):
        from . import ontology as _ont
        con = _ont.connect()
        try:
            if op == "assert":
                return _ont.assert_owner_edge(
                    con, payload["source_id"], payload["target_id"],
                    payload["edge_type"], note=payload.get("note"),
                    strength=payload.get("strength"))
            if op == "retract":
                return {"retracted": _ont.retract(
                    con, payload["source_id"], payload["target_id"],
                    payload["edge_type"])}
            return _ont.promote_suggested(
                con, payload["source_id"], payload["target_id"],
                payload["edge_type"])
        finally:
            con.close()

    if op == "publish_canvas":
        from . import canvas as _canvas, read as _read, registry, vault
        cid = payload["canvas_id"]
        c = _canvas.get(cid)
        if not c:
            raise ValueError("no canvas %s" % cid)
        cat = {x["series_id"]: x for x in _read.catalog(limit=100000)}
        meta = [cat[s] for s in c["series_ids"] if s in cat]
        flagged = []
        for m in meta:
            lic = registry.SOURCES.get(m["source"], {}).get("licence",
                                                            "unstated")
            if lic in ("tos_violation", "internal_only", "unstated"):
                flagged.append({"code": "%s/%s" % (m["source"],
                                                   m["source_code"]),
                                "licence": lic})
        path = vault.project(c, drift=_canvas.drift(cid), series_meta=meta)
        _canvas.mark_published(cid)
        return {"written": path, "licence_warnings": flagged}

    raise UnknownOp(op)


def apply(pending_id, decided_by="owner", con=None):
    """Perform a queued write. **The cockpit calls this; the MCP surface never does.**"""
    own = con is None
    con = con or connect()
    try:
        row = get(pending_id, con=con)
        if not row:
            raise ValueError("no pending write %s" % pending_id)
        if row["status"] != PENDING:
            raise ValueError("that write was already %s on %s"
                             % (row["status"], row["decided_at"]))
        result = _apply(row["op"], row["payload"])
        con.execute("UPDATE pending_write SET status=?, decided_at=?, "
                    "decided_by=?, result=? WHERE pending_id=?",
                    [APPLIED, _dt.datetime.now(), decided_by,
                     json.dumps(result, default=str), pending_id])
        return get(pending_id, con=con)
    finally:
        if own:
            con.close()


def bin(pending_id, decided_by="owner", con=None):
    """Discard a queued write without performing it."""
    own = con is None
    con = con or connect()
    try:
        row = get(pending_id, con=con)
        if not row:
            raise ValueError("no pending write %s" % pending_id)
        if row["status"] != PENDING:
            raise ValueError("that write was already %s" % row["status"])
        con.execute("UPDATE pending_write SET status=?, decided_at=?, "
                    "decided_by=? WHERE pending_id=?",
                    [BINNED, _dt.datetime.now(), decided_by, pending_id])
        return get(pending_id, con=con)
    finally:
        if own:
            con.close()
