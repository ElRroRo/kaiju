"""Audit of the concept map's text store: time rules and integrity (, closeout C2 and C3).

Read-only. It opens the store through `textstore.view()` and `textstore.root()`
and never writes. Two reports:

1. `time_audit()`: every source documents WHEN a document counts as published
   (its module docstring in `kaiju/textsources/`). The common rule is "late,
   never early": a date-only page is published at the END of that day in the
   issuer's time zone; an instant is the instant. This checks, per source:

   - `before_source_start`: published before the source existed (`SOURCE_START`,
     the starts measured in docs/research/event-sources/ingestion-report.md);
   - `after_recorded`: published after Kaiju fetched it (impossible for a real
     document; a future `published_at` is counted apart);
   - `early_vs_<field>` (hard): published before the day, or the instant, the
     document's own metadata states;
   - `rule_<field>`: published before the END of that stated day, where the
     source's rule says end of day. Softer: the hour is wrong, the day is not;
   - `mention_time_differs`: a mention whose `published_at` is not its document's.

2. `integrity()`: ids stored more than once in the raw tables and whether the
   views' latest-row rule resolves them, documents with no mention, mentions
   with no document, events with no member, members pointing to no mention,
   cache files with no document and documents claiming `raw_kept` with no file.

Pure ASCII by project convention.
"""

import collections
import datetime as _dt
import json
import os
import re
from zoneinfo import ZoneInfo

from kaiju import textstore

UTC = _dt.timezone.utc
EXAMPLES = 5

# When each source's history starts, measured (ingestion-report.md "Source history
# starts" and the module docstrings). A document dated before this predates the
# thing it claims to come from. None: no documented start worth enforcing.
SOURCE_START = {
    "sec_8k": _dt.date(1993, 1, 1),            # EDGAR electronic filing
    "sec_periodic": _dt.date(1993, 1, 1),
    "fed_text": _dt.date(1996, 1, 1),
    "federal_register": _dt.date(1994, 1, 1),
    "gdelt": _dt.date(2015, 2, 18),
    "ecb_speeches": _dt.date(1997, 1, 1),
    "bis_speeches": _dt.date(1996, 1, 1),
    "boe_text": _dt.date(1997, 1, 1),
    "boc_text": _dt.date(1995, 1, 1),
    "doj_press": _dt.date(2009, 1, 5),
    "infofin": _dt.date(2008, 4, 7),
    "xbrl_org": _dt.date(2021, 5, 18),
    "openfda": _dt.date(2012, 6, 20),
    "usitc_hts": _dt.date(2015, 9, 10),
    "wikipedia_events": _dt.date(2002, 1, 1),
    "clinicaltrials": _dt.date(2000, 2, 29),   # the registry opened in February 2000
    "cbs_speeches": _dt.date(1986, 1, 1),
    "europarl": _dt.date(2009, 1, 1),
    "usgs_quakes": None, "statcan": None, "ted": None, "eurlex": None, "legislation_uk": None,
}

_TZ = {"ny": "America/New_York", "london": "Europe/London", "berlin": "Europe/Berlin",
       "basel": "Europe/Zurich", "brussels": "Europe/Brussels", "toronto": "America/Toronto",
       "utc": "UTC"}


# One rule = (field, how to read it, time zone, mode, shift in days).
#   how:  "iso" an ISO instant, "date" YYYY-MM-DD (or YYYYMMDD, or a date with an
#         offset), "epoch" seconds since 1970 (read as a UTC date).
#   mode: "instant"   published must be >= the instant (hard);
#         "day_end"   published must be >= the END of that day (+shift) in the zone;
#                     published before the START of that day is the hard failure;
#         "day_start" only the hard check (the source states a release time, so a
#                     time inside the stated day is correct).
def _r(field, how, tz, mode, shift=0, when=None):
    return {"field": field, "how": how, "tz": tz, "mode": mode, "shift": shift, "when": when}


RULES = {
    # accepted_local is the acceptance time only while time_basis is "acceptance". Under
    # "index_day" (tools/fix_index_day.py) it is the header's own, later date: kept in
    # meta as evidence, and published_at is deliberately the index day.
    "sec_8k": [_r("accepted_local", "iso", "ny", "instant", when=("time_basis", "acceptance"))],
    "sec_periodic": [_r("accepted_local", "iso", "ny", "instant", when=("time_basis", "acceptance"))],
    "fed_text": [_r("release_date", "date", "ny", "day_start")],
    "bis_speeches": [_r("speech_date", "date", "basel", "day_end", 1)],
    "boc_text": [_r("feed_stamp", "iso", "utc", "instant")],     # stamp is local; reading it as UTC is the lower bound
    "boe_text": [_r("date", "date", "london", "day_end")],
    "cbs_speeches": [_r("speech_date", "date", "utc", "day_end", 1)],
    "clinicaltrials": [_r("date", "date", "ny", "day_end")],
    "doj_press": [_r("date_epoch", "epoch", "ny", "day_end")],
    "ecb_speeches": [_r("date", "date", "berlin", "day_end")],
    "eurlex": [_r("oj_publication", "date", "brussels", "day_end")],
    "europarl": [_r("sitting_date", "date", "brussels", "day_start")],
    "infofin": [_r("issued", "iso", "utc", "instant"), _r("amf_received", "iso", "utc", "instant")],
    "legislation_uk": [_r("feed_published", "iso", "utc", "instant")],
    "openfda": [_r("report_date", "date", "ny", "day_end")],
    "statcan": [_r("day", "date", "toronto", "day_end")],
    "ted": [_r("publication_date", "date", "brussels", "day_end")],
    "usgs_quakes": [_r("origin_time", "iso", "utc", "instant")],
    "usitc_hts": [_r("release_start", "date", "ny", "day_end")],
    "wikipedia_events": [_r("revision_time", "iso", "utc", "instant"), _r("day", "date", "utc", "day_end")],
    "xbrl_org": [_r("filer_published", "iso", "utc", "instant")],
}


def _read(value, how, tzname):
    """Parse one stated time. Returns an aware UTC datetime for 'instant', or a date."""
    if value is None or value == "":
        return None
    s = str(value).strip()
    if how == "epoch":
        return _dt.datetime.fromtimestamp(int(float(s)), UTC).date()
    if how == "date":
        m = re.match(r"^(\d{4})-?(\d{2})-?(\d{2})", s)
        if not m:
            raise ValueError(s)
        return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    s = s.replace("Z", "+00:00")
    d = _dt.datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=ZoneInfo(_TZ[tzname]))
    return d.astimezone(UTC)


def _day_bounds(day, tzname, shift):
    z = ZoneInfo(_TZ[tzname])
    d = day + _dt.timedelta(days=shift)
    start = _dt.datetime(d.year, d.month, d.day, tzinfo=z)
    end = (_dt.datetime(d.year, d.month, d.day, tzinfo=z) + _dt.timedelta(days=1)).astimezone(UTC) - _dt.timedelta(seconds=1)
    return start.astimezone(UTC), end


def check_document(source, doc_id, published, recorded, meta, now=None):
    """The list of (class, detail) problems of one document row. Pure function."""
    out = []
    now = now or _dt.datetime.now(UTC)
    start = SOURCE_START.get(source)
    if start is not None and published.date() < start:
        out.append(("before_source_start", "published %s, source starts %s" % (published.isoformat(), start)))
    if recorded is not None and published > recorded:
        # A date-only page fetched on its own day is stamped with that day's END, which is
        # still ahead of the fetch: the rule working, not a defect. Anything else is one.
        end_of_day = published.second == 59 and published.microsecond == 0 and (published - recorded) <= _dt.timedelta(hours=26)
        out.append(("after_recorded_end_of_day_same_day" if end_of_day else "after_recorded",
                    "published %s, recorded %s" % (published.isoformat(), recorded.isoformat())))
    if published > now:
        out.append(("future_published", published.isoformat()))
    if not isinstance(meta, dict):
        meta = {}
    for rule in RULES.get(source, []):
        if rule.get("when") and meta.get(rule["when"][0]) != rule["when"][1]:
            continue
        raw = meta.get(rule["field"])
        try:
            v = _read(raw, rule["how"], rule["tz"])
        except (ValueError, TypeError, KeyError):
            out.append(("unparseable_" + rule["field"], str(raw)[:60]))
            continue
        if v is None:
            continue
        name = rule["field"]
        if rule["mode"] == "instant":
            if published < v:
                out.append(("early_vs_" + name, "published %s, stated %s" % (published.isoformat(), v.isoformat())))
        else:
            s, e = _day_bounds(v, rule["tz"], rule["shift"])
            if rule["mode"] == "day_end" and rule["shift"] == 0 and published < s:
                out.append(("early_vs_" + name, "published %s, stated day starts %s" % (published.isoformat(), s.isoformat())))
            elif rule["mode"] == "day_start" and published < s:
                out.append(("early_vs_" + name, "published %s, stated day starts %s" % (published.isoformat(), s.isoformat())))
            elif rule["mode"] == "day_end" and published < e:
                # With a shift the stated day is not the publication day, so the hard
                # failure is published before the stated (unshifted) day began.
                s0, _ = _day_bounds(v, rule["tz"], 0)
                if published < s0:
                    out.append(("early_vs_" + name, "published %s, stated day starts %s" % (published.isoformat(), s0.isoformat())))
                else:
                    out.append(("rule_" + name, "published %s, rule says %s" % (published.isoformat(), e.isoformat())))
    if source in ("sec_8k", "sec_periodic"):
        out += _sec_checks(doc_id, published, meta)
    if source == "gdelt":
        m = re.match(r"^gdelt:(\d{14})-", doc_id)
        if m:
            stamp = _dt.datetime.strptime(m.group(1), "%Y%m%d%H%M%S").replace(tzinfo=UTC)
            if published < stamp:
                out.append(("early_vs_file_stamp", "published %s, file %s" % (published.isoformat(), stamp.isoformat())))
    return out


def _sec_checks(doc_id, published, meta):
    out = []
    ny = ZoneInfo(_TZ["ny"])
    if meta.get("time_basis") == "acceptance" and meta.get("accepted_local"):
        try:
            acc = _dt.datetime.fromisoformat(meta["accepted_local"]).astimezone(UTC)
            if abs((published - acc).total_seconds()) > 1:
                out.append(("acceptance_not_equal", "published %s, accepted %s" % (published.isoformat(), acc.isoformat())))
        except ValueError:
            pass
    m = re.match(r"^sec:\d{10}-(\d{2})-\d+$", doc_id)
    if m:
        yy = int(m.group(1))
        year = 1900 + yy if yy >= 90 else 2000 + yy
        py = published.astimezone(ny).year
        # An accession number carries the year it was filed. Published earlier is
        # impossible; later is the known late-reprocessing defect (fix_index_day.py).
        if py < year:
            out.append(("early_vs_accession_year", "published %s, accession year %d" % (published.isoformat(), year)))
        elif py > year:
            out.append(("late_vs_accession_year", "published %s, accession year %d" % (published.isoformat(), year)))
    return out


def _parse_meta(s):
    if not s:
        return {}
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def time_audit(con=None, examples=EXAMPLES, now=None):
    """Run every time check over the latest row of every document. Returns
    {source: {"documents": n, "classes": {class: {"count", "examples"}}}}."""
    con = con or textstore.view()
    res = {}
    cur = con.execute("SELECT source, doc_id, published_at, recorded_at, meta FROM docs ORDER BY source")
    while True:
        rows = cur.fetchmany(50000)
        if not rows:
            break
        for source, doc_id, pub, rec, meta in rows:
            r = res.setdefault(source, {"documents": 0, "classes": {}})
            r["documents"] += 1
            for cls, detail in check_document(source, doc_id, pub, rec, _parse_meta(meta), now=now):
                c = r["classes"].setdefault(cls, {"count": 0, "examples": []})
                c["count"] += 1
                if len(c["examples"]) < examples:
                    c["examples"].append({"doc_id": doc_id, "detail": detail})
    # mentions whose time differs from their document's
    q = con.execute("""SELECT m.source, count(*), min(m.mention_id), min(d.doc_id)
                       FROM mentions m JOIN docs d USING (doc_id)
                       WHERE m.published_at <> d.published_at GROUP BY 1""").fetchall()
    for source, n, mid, did in q:
        r = res.setdefault(source, {"documents": 0, "classes": {}})
        r["classes"]["mention_time_differs"] = {"count": n, "examples": [{"doc_id": did, "detail": "e.g. mention %s" % mid}]}
    # Documents whose published time is in the future of the clock never show in
    # the views (they are cut at 'now'); count them from the raw table.
    fut = con.execute("""SELECT source, count(*) FROM raw_documents WHERE published_at > ?::TIMESTAMPTZ GROUP BY 1""",
                      [now or _dt.datetime.now(UTC)]).fetchall()
    for source, n in fut:
        r = res.setdefault(source, {"documents": 0, "classes": {}})
        r["classes"].setdefault("future_published_raw", {"count": n, "examples": []})
    return res


# ---------------------------------------------------------------- integrity

CACHE_SOURCE = {"sec": "sec_8k", "sec_periodic": "sec_periodic", "fed": "fed_text"}


def cache_slug(source, doc_id):
    """The cache file stem a document would have (see edgar._cache_path, fed.slug_for, cbcommon)."""
    tail = doc_id.split(":", 1)[1] if ":" in doc_id else doc_id
    if source in ("sec_8k", "sec_periodic"):
        return tail.replace("-", "")
    return tail


def _dup_report(con, table, key, order="recorded_at"):
    """Ids stored more than once in a raw table; how many the latest-row rule
    resolves (a unique newest row) and how many it cannot (a tie in recorded_at
    between rows that differ)."""
    cols = {"raw_documents": "source", "raw_mentions": "source", "raw_events": "event_type", "raw_members": "build_id"}[table]
    return con.execute("""
        WITH g AS (
          SELECT %(key)s AS k, any_value(%(cols)s) AS grp, count(*) AS n
          FROM %(table)s GROUP BY 1 HAVING count(*) > 1)
        SELECT grp, count(*) AS ids, sum(n) AS rows, sum(n - 1) AS extra FROM g GROUP BY 1 ORDER BY 1
        """ % {"key": key, "cols": cols, "order": order, "table": table}).fetchall()



def _classify(con, table, key, label, grp, examples):
    """Every id stored more than once, by what the extra rows are:
    - tie_unresolved: the newest rows share one recorded_at and differ, so the view's
      latest-row rule picks one at random (a real defect);
    - id_collision: rows carry different `label` (title/what), i.e. different things under
      one id, so the view shows only one of them (a real defect: lost documents);
    - time_revision: same thing, different published_at (a time fix; the view takes the newest);
    - same_thing: same title and time, only metadata or extraction differs (a re-run;
      resolved by the view, safe to compact away)."""
    rows = con.execute("""
        WITH r AS (SELECT %(key)s AS k, %(grp)s AS g, %(label)s AS lb, published_at AS pa, recorded_at AS ra,
                          coalesce(meta_or, '') AS mo
                   FROM (SELECT *, %(meta)s AS meta_or FROM %(table)s)),
        s AS (SELECT k, any_value(g) AS g, count(*) AS n, count(DISTINCT lb) AS nl, count(DISTINCT pa) AS np,
                     max(ra) AS mx FROM r GROUP BY k HAVING count(*) > 1),
        t AS (SELECT r.k, count(*) AS top, count(DISTINCT coalesce(lb, '') || cast(pa AS VARCHAR) || mo) AS topd
              FROM r JOIN s ON r.k = s.k AND r.ra IS NOT DISTINCT FROM s.mx GROUP BY r.k)
        SELECT s.g, s.k,
               CASE WHEN t.top > 1 AND t.topd > 1 THEN 'tie_unresolved'
                    WHEN s.nl > 1 THEN 'id_collision'
                    WHEN s.np > 1 THEN 'time_revision' ELSE 'same_thing' END AS cls, s.n
        FROM s JOIN t ON s.k = t.k""" % {"key": key, "grp": grp, "label": label, "table": table,
                                         "meta": "meta" if table == "raw_documents" else "''"}).fetchall()
    out = {}
    for g, k, cls, n in rows:
        d = out.setdefault(g, {}).setdefault(cls, {"ids": 0, "extra_rows": 0, "examples": []})
        d["ids"] += 1
        d["extra_rows"] += n - 1
        if len(d["examples"]) < examples:
            d["examples"].append(k)
    return out


def integrity(con=None, examples=EXAMPLES, cache_root=None):
    con = con or textstore.view()
    out = {"duplicates": {}, "orphans": {}, "cache": {}}
    # ---- duplicates in the raw tables
    out["duplicates"]["documents"] = [
        {"source": g, "ids": i, "rows": r, "extra_rows": e} for g, i, r, e in _dup_report(con, "raw_documents", "doc_id")]
    out["duplicates"]["mentions"] = [
        {"source": g, "ids": i, "rows": r, "extra_rows": e} for g, i, r, e in _dup_report(con, "raw_mentions", "mention_id")]
    out["duplicates"]["events_same_build"] = [
        {"event_type": g, "ids": i, "rows": r, "extra_rows": e}
        for g, i, r, e in _dup_report(con, "raw_events", "event_id || '|' || build_id")]
    out["duplicates"]["members_same_build"] = [
        {"build_id": g, "ids": i, "rows": r, "extra_rows": e}
        for g, i, r, e in _dup_report(con, "raw_members", "event_id || '|' || mention_id || '|' || build_id")]
    out["duplicates"]["document_classes"] = _classify(con, "raw_documents", "doc_id", "title", "source", examples)
    out["duplicates"]["mention_classes"] = _classify(con, "raw_mentions", "mention_id", "what", "source", examples)
    # ---- orphans
    out["orphans"]["documents_without_mention"] = con.execute("""
        SELECT d.source, count(*) FROM docs d WHERE NOT EXISTS (SELECT 1 FROM mentions m WHERE m.doc_id = d.doc_id)
        GROUP BY 1 ORDER BY 1""").fetchall()
    ex = con.execute("""SELECT d.source, d.doc_id FROM docs d WHERE NOT EXISTS (SELECT 1 FROM mentions m WHERE m.doc_id = d.doc_id)
                        QUALIFY row_number() OVER (PARTITION BY d.source ORDER BY d.doc_id) <= ?""", [examples]).fetchall()
    out["orphans"]["documents_without_mention_examples"] = [{"source": s, "doc_id": i} for s, i in ex]
    out["orphans"]["mentions_without_document"] = con.execute("""
        SELECT m.source, count(*) FROM mentions m WHERE NOT EXISTS (SELECT 1 FROM docs d WHERE d.doc_id = m.doc_id)
        GROUP BY 1 ORDER BY 1""").fetchall()
    bid = con.execute("SELECT build_id FROM chosen").fetchone()
    bid = bid[0] if bid else None
    out["build"] = bid
    if bid:
        out["orphans"]["parent_events_without_own_member_in_build"] = con.execute("""
            SELECT count(*) FROM raw_events e WHERE e.build_id = ? AND NOT EXISTS
              (SELECT 1 FROM raw_members mb WHERE mb.build_id = e.build_id AND mb.event_id = e.event_id)""", [bid]).fetchone()[0]
        out["orphans"]["events_without_member_nor_child_in_build"] = con.execute("""
            SELECT count(*) FROM raw_events e WHERE e.build_id = ?
              AND NOT EXISTS (SELECT 1 FROM raw_members mb WHERE mb.build_id = e.build_id AND mb.event_id = e.event_id)
              AND NOT EXISTS (SELECT 1 FROM raw_events c WHERE c.build_id = e.build_id AND c.parent_event_id = e.event_id
                              AND EXISTS (SELECT 1 FROM raw_members mb WHERE mb.build_id = c.build_id AND mb.event_id = c.event_id))""",
                                                                      [bid]).fetchone()[0]
        out["orphans"]["members_without_mention"] = con.execute("""
            SELECT count(*) FROM raw_members mb WHERE mb.build_id = ? AND NOT EXISTS
              (SELECT 1 FROM raw_mentions m WHERE m.mention_id = mb.mention_id)""", [bid]).fetchone()[0]
        out["orphans"]["members_without_event"] = con.execute("""
            SELECT count(*) FROM raw_members mb WHERE mb.build_id = ? AND NOT EXISTS
              (SELECT 1 FROM raw_events e WHERE e.build_id = mb.build_id AND e.event_id = mb.event_id)""", [bid]).fetchone()[0]
        out["orphans"]["mentions_in_no_member_of_build"] = con.execute("""
            SELECT m.source, count(*) FROM mentions m WHERE NOT EXISTS
              (SELECT 1 FROM raw_members mb WHERE mb.build_id = ? AND mb.mention_id = m.mention_id)
            GROUP BY 1 ORDER BY 1""", [bid]).fetchall()
    # ---- cache files
    croot = cache_root or os.path.join(textstore.root(), "cache")
    kept = collections.defaultdict(set)
    claimed = con.execute("SELECT source, doc_id, raw_kept FROM docs").fetchall()
    stems = collections.defaultdict(dict)
    for source, doc_id, raw_kept in claimed:
        stems[source][cache_slug(source, doc_id)] = (doc_id, bool(raw_kept))
    dirs = sorted(os.listdir(croot)) if os.path.isdir(croot) else []
    seen_sources = set()
    for dname in dirs:
        source = CACHE_SOURCE.get(dname, dname)
        seen_sources.add(source)
        files = [f[:-len(".txt.gz")] for f in os.listdir(os.path.join(croot, dname)) if f.endswith(".txt.gz")]
        known = stems.get(source, {})
        no_doc = [f for f in files if f not in known]
        out["cache"][dname] = {"source": source, "files": len(files), "files_without_document": len(no_doc),
                               "examples_without_document": no_doc[:examples]}
        kept[source] = set(files)
    dir_of = {CACHE_SOURCE.get(d, d): d for d in dirs}
    for source, m in stems.items():
        claims = [(slug, did) for slug, (did, rk) in m.items() if rk]
        files = kept.get(source, set())
        miss = [did for slug, did in claims if slug not in files]
        ent = out["cache"].get(dir_of.get(source, source))
        if ent is None and not miss:
            continue
        if ent is None:
            ent = out["cache"].setdefault(source, {"source": source, "files": 0, "files_without_document": 0,
                                                   "examples_without_document": []})
        ent["raw_kept_claimed"] = len(claims)
        ent["raw_kept_without_file"] = len(miss)
        ent["examples_raw_kept_without_file"] = miss[:examples]
    return out


def run(examples=EXAMPLES):
    con = textstore.view()
    return {"as_of": _dt.datetime.now(UTC).isoformat(), "store": textstore.root(),
            "time": time_audit(con, examples), "integrity": integrity(con, examples)}
