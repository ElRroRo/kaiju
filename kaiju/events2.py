"""Causal online event builder v2, nested and conservative. (goal-concept-map-8k.md, Done-when 5).

Maintains events causally and online in strict publication order:
1. Candidates (blocking): Mention pairs within window_days (default 5) of
   each other's publication that match:
   - the same filer entity; OR
   - an entity named in the other mention's entities / counterparty; OR
   - cosine at least tau_candidate (default 0.80) between their vectors.
   Capped per mention at k (default 15) by cosine.
2. Decision: A pluggable decide(a, b) -> (same_event, same_part, score).
   Default rule_decide:
   - same filer, same day and same item code: same event (one filing's parts).
   - cross-filer pair: same event only if an entity link exists AND cosine is
     at least tau_merge (default 0.90) AND event_type matches.
3. Grouping, conservative: Union-find over same_event edges, refusing any merge
   that would join two mentions of different filers with no entity link between
   them. Within an event, same_part edges give nested parts, as child events with
   parent_event_id.
4. Causality: An event appears at the end of the day its last member was
   decided, stamped with that day's end. A mention published later that joins an
   existing event is a new member row at its own time. A build cut at T equals
   the full build viewed at T.

Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import json
import re

import numpy as np

from . import textstore

BUILDER = "events-v2"
VERSION = "1"

DEFAULT_PARAMS = {
    "window_days": 5,
    "tau_candidate": 0.80,
    "k": 15,
    "tau_merge": 0.90,
    "batch_size": 2000,
}


def _day_end(d):
    """The last instant of UTC calendar day `d` (a date)."""
    return _dt.datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=_dt.timezone.utc)


def _calc_cosine(v_a, v_b):
    """Cosine similarity between two vector lists or arrays."""
    if v_a is None or v_b is None:
        return 0.0
    va = np.asarray(v_a, dtype=np.float32)
    vb = np.asarray(v_b, dtype=np.float32)
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(np.dot(va, vb) / (na * nb))


def _referenced_entities(m):
    """Extract set of entity identifiers or names referenced in a mention."""
    refs = set()
    cp = m.get("counterparty")
    if cp:
        refs.add(str(cp).strip())
    ents = m.get("entities")
    if ents is not None:
        if isinstance(ents, str):
            try:
                ents = json.loads(ents)
            except Exception:
                ents = [ents]
        if isinstance(ents, (list, tuple)):
            for e in ents:
                if isinstance(e, dict):
                    if e.get("name"):
                        refs.add(str(e["name"]).strip())
                    if e.get("entity_id"):
                        refs.add(str(e["entity_id"]).strip())
                elif e:
                    refs.add(str(e).strip())
    return refs


def _has_entity_link(a, b):
    """Check if an entity link exists between mention a and mention b."""
    ent_a = str(a.get("entity_id")).strip() if a.get("entity_id") else None
    ent_b = str(b.get("entity_id")).strip() if b.get("entity_id") else None
    text_a = str(a.get("entity_text")).strip() if a.get("entity_text") else None
    text_b = str(b.get("entity_text")).strip() if b.get("entity_text") else None

    refs_a = _referenced_entities(a)
    refs_b = _referenced_entities(b)

    # a references b's filer
    if ent_b and (ent_b in refs_a or (text_b and text_b in refs_a)):
        return True
    # b references a's filer
    if ent_a and (ent_a in refs_b or (text_a and text_a in refs_b)):
        return True
    # both reference the same counterparty / entity
    if refs_a and refs_b and bool(refs_a & refs_b):
        return True
    return False


def _get_item(m):
    """Extract item code or item identifier for a mention."""
    item = m.get("item") or m.get("item_code")
    if item:
        return str(item).strip()
    mid = m.get("mention_id") or ""
    if "#item" in mid:
        part = mid.split("#item")[-1].split("#")[0]
        if part:
            return part.strip()
    etype = m.get("event_type")
    if etype:
        return str(etype).strip()
    return None


def rule_decide(a, b, tau_merge=0.90):
    """Default rule decider for mention coreference.

    Returns (same_event: bool, same_part: bool, score: float).
    """
    ent_a = str(a.get("entity_id")).strip() if a.get("entity_id") else None
    ent_b = str(b.get("entity_id")).strip() if b.get("entity_id") else None

    vec_a = a.get("vec")
    vec_b = b.get("vec")
    has_vecs = (vec_a is not None and vec_b is not None and len(vec_a) > 0 and len(vec_b) > 0)
    cos = _calc_cosine(vec_a, vec_b) if has_vecs else None

    # Check same filing document
    doc_a = a.get("doc_id")
    doc_b = b.get("doc_id")
    if doc_a and doc_b and doc_a == doc_b:
        pub_a = textstore._ts(a.get("published_at"))
        pub_b = textstore._ts(b.get("published_at"))
        if pub_a is not None and pub_b is not None and pub_a.date() == pub_b.date():
            item_a = _get_item(a)
            item_b = _get_item(b)
            score = cos if (cos is not None and cos > 0) else 1.0
            if item_a is not None and item_b is not None and item_a == item_b:
                return True, True, score
            return True, False, score

    # Check same filer on same day
    if ent_a is not None and ent_b is not None and ent_a == ent_b:
        pub_a = textstore._ts(a.get("published_at"))
        pub_b = textstore._ts(b.get("published_at"))
        if pub_a is not None and pub_b is not None and pub_a.date() == pub_b.date():
            item_a = _get_item(a)
            item_b = _get_item(b)
            score = cos if (cos is not None and cos > 0) else 1.0
            if item_a is not None and item_b is not None and item_a == item_b:
                return True, True, score
        return False, False, cos or 0.0

    # Cross-filer pair
    if ent_a != ent_b:
        has_link = _has_entity_link(a, b)
        etype_a = a.get("event_type")
        etype_b = b.get("event_type")
        same_etype = (etype_a is not None and etype_b is not None and etype_a == etype_b)
        c_val = cos if cos is not None else 0.0
        if has_link and (c_val >= tau_merge) and same_etype:
            return True, False, c_val
        return False, False, c_val

    return False, False, cos or 0.0


def _format_event_title(members):
    """Format human-readable title for an event from member mentions."""
    first = members[0]
    what = first.get("what")
    if what and what.strip():
        t = what.strip()
        return t[:180] + ("..." if len(t) > 180 else "")
    ev = first.get("evidence")
    if ev and ev.strip():
        t = ev.strip()
        return t[:180] + ("..." if len(t) > 180 else "")
    ent_text = first.get("entity_text") or first.get("entity_id") or "Entity"
    etype = first.get("event_type") or "event"
    return ("%s: %s" % (ent_text, etype.replace("_", " ")))[:180]


def _format_event_type(members):
    """Derive representative event_type from member mentions."""
    types = [m.get("event_type") for m in members if m.get("event_type")]
    if not types:
        return "other"
    first = types[0]
    if all(t == first for t in types):
        return first
    return "corporate_announcement"


def _make_event_id(members):
    """Generate deterministic event_id from member mentions."""
    docs = {m.get("doc_id") for m in members if m.get("doc_id")}
    if len(docs) == 1:
        doc = next(iter(docs))
        return "E:" + doc
    min_mid = sorted(m["mention_id"] for m in members)[0]
    slug = re.sub(r"[^a-zA-Z0-9_\-]", "_", min_mid).strip("_")
    h = hashlib.sha1(min_mid.encode("utf-8")).hexdigest()[:8]
    return "E:ev2:%s:%s" % (slug[:24], h)


def build(mentions_parquet, decide=rule_decide, params=None, complete_through=None):
    """Online causal event build v2 over mentions in publication order.

    Input:
      mentions_parquet: file path (str), pyarrow Table, or pandas DataFrame
        with columns: mention_id, published_at, entity_id, vec, etc.
      decide: callable (a, b) -> (same_event: bool, same_part: bool, score: float).
      params: dict overriding DEFAULT_PARAMS.
      complete_through: optional date or ISO string marking completed timeline cutoff.

    CAUSALITY:
    An event appears at the end of the day its last member was decided, stamped
    with that day's end. A mention published later that joins an existing event
    is a new member row at its own time. A day is complete once a later mention
    arrives, or when complete_through covers it.

    Writes to textstore: events, members.
    Returns summary dict.
    """
    cfg = dict(DEFAULT_PARAMS, **(params or {}))
    window_days = int(cfg["window_days"])
    tau_candidate = float(cfg["tau_candidate"])
    k_cap = int(cfg["k"])
    tau_merge = float(cfg["tau_merge"])
    batch_size = int(cfg.get("batch_size", 2000))

    if decide is None:
        actual_decide = lambda a, b: rule_decide(a, b, tau_merge=tau_merge)
    elif decide is rule_decide or getattr(decide, "__name__", "") == "rule_decide":
        actual_decide = lambda a, b: rule_decide(a, b, tau_merge=tau_merge)
    else:
        actual_decide = decide

    if complete_through is not None:
        if isinstance(complete_through, str):
            complete_through = textstore._ts(complete_through).date()
        elif isinstance(complete_through, _dt.datetime):
            complete_through = complete_through.date()

    bid = textstore.start_build(BUILDER, VERSION, causal=True,
                                note="events v2 nested conservative window=%d tau_c=%.2f tau_m=%.2f"
                                % (window_days, tau_candidate, tau_merge))

    con = textstore.connect()                   # reads the mentions parts
    if isinstance(mentions_parquet, str):
        con.execute("CREATE VIEW input_mentions AS SELECT * FROM read_parquet(?)", [mentions_parquet])
    else:
        con.register("input_mentions", mentions_parquet)

    cols = con.execute("SELECT * FROM input_mentions LIMIT 0").df().columns.tolist()

    # Determine query fields
    fields = [
        "m.mention_id",
        "m.published_at",
        "m.entity_id",
        "m.entity_text" if "entity_text" in cols else "CAST(NULL AS VARCHAR) AS entity_text",
        "m.doc_id" if "doc_id" in cols else "CAST(NULL AS VARCHAR) AS doc_id",
        "m.counterparty" if "counterparty" in cols else "CAST(NULL AS VARCHAR) AS counterparty",
        "m.entities" if "entities" in cols else "CAST(NULL AS VARCHAR[]) AS entities",
        "m.event_type" if "event_type" in cols else "CAST(NULL AS VARCHAR) AS event_type",
        ("m.item" if "item" in cols else ("m.item_code" if "item_code" in cols else "CAST(NULL AS VARCHAR) AS item")),
        "m.vec" if "vec" in cols else "CAST(NULL AS FLOAT[]) AS vec",
        "m.what" if "what" in cols else "CAST(NULL AS VARCHAR) AS what",
        "m.evidence" if "evidence" in cols else "CAST(NULL AS VARCHAR) AS evidence",
    ]

    has_aux = any(c in cols for c in ("counterparty", "entities", "event_type", "doc_id", "what", "evidence"))
    if not has_aux and textstore._has("mentions"):
        query = """
            SELECT m.mention_id, m.published_at, m.entity_id,
                   COALESCE(r.entity_text, '') AS entity_text,
                   COALESCE(r.doc_id, '') AS doc_id,
                   COALESCE(r.counterparty, '') AS counterparty,
                   r.entities AS entities,
                   COALESCE(r.event_type, '') AS event_type,
                   CAST(NULL AS VARCHAR) AS item,
                   %s,
                   COALESCE(r.what, '') AS what,
                   COALESCE(r.evidence, '') AS evidence
            FROM input_mentions m
            LEFT JOIN (SELECT mention_id, entity_text, doc_id, counterparty, entities, event_type, what, evidence
                       FROM read_parquet('%s')) r USING (mention_id)
            ORDER BY m.published_at, m.mention_id
        """ % ("m.vec" if "vec" in cols else "CAST(NULL AS FLOAT[]) AS vec", textstore._glob("mentions"))
    else:
        query = """
            SELECT %s
            FROM input_mentions m
            ORDER BY m.published_at, m.mention_id
        """ % (", ".join(fields))

    # Ensure input mentions exist in textstore.mentions table so that textstore.view()
    # (which joins raw_members with mentions) can resolve them.
    existing_mids = set()
    if textstore._has("mentions"):
        existing_mids = set(r[0] for r in con.execute("SELECT mention_id FROM read_parquet('%s')" % textstore._glob("mentions")).fetchall())

    all_input_rows = con.execute("SELECT * FROM input_mentions").df().to_dict(orient="records")
    to_persist = []
    now_stamp = textstore._now()
    for r in all_input_rows:
        mid = str(r["mention_id"])
        if mid not in existing_mids:
            ents = r.get("entities")
            if ents is not None and not isinstance(ents, list):
                if isinstance(ents, (np.ndarray, tuple)):
                    ents = list(ents)
                elif isinstance(ents, str):
                    try:
                        ents = json.loads(ents)
                    except Exception:
                        ents = [ents]
                else:
                    ents = None
            to_persist.append({
                "mention_id": mid,
                "doc_id": str(r.get("doc_id")) if r.get("doc_id") else ("doc:" + mid),
                "source": str(r.get("source")) if r.get("source") else "synthetic",
                "published_at": r["published_at"],
                "recorded_at": now_stamp,
                "entity_id": str(r.get("entity_id")) if r.get("entity_id") else None,
                "entity_text": str(r.get("entity_text")) if r.get("entity_text") else None,
                "entity_type": str(r.get("entity_type")) if r.get("entity_type") else "company",
                "entity_role": str(r.get("entity_role")) if r.get("entity_role") else "subject",
                "counterparty": str(r.get("counterparty")) if r.get("counterparty") else None,
                "entities": ents,
                "what": str(r.get("what")) if r.get("what") else None,
                "event_type": str(r.get("event_type")) if r.get("event_type") else "other",
                "modality": str(r.get("modality")) if r.get("modality") else "announced",
                "happened_on": str(r.get("happened_on")) if r.get("happened_on") else None,
                "effective_on": str(r.get("effective_on")) if r.get("effective_on") else None,
                "refers_to": str(r.get("refers_to")) if r.get("refers_to") else None,
                "condition": str(r.get("condition")) if r.get("condition") else None,
                "basis": str(r.get("basis")) if r.get("basis") else None,
                "note": str(r.get("note")) if r.get("note") else None,
                "places": None,
                "amounts": None,
                "macro_link": None,
                "evidence": str(r.get("evidence")) if r.get("evidence") else None,
                "confidence": str(r.get("confidence")) if r.get("confidence") else "high",
                "extractor": "events2",
                "extractor_version": "1",
            })
            existing_mids.add(mid)
    if to_persist:
        textstore.append("mentions", to_persist)

    # State tracking across days
    current_day = None
    day_mentions = []
    active_mentions = []   # mentions from previous completed days within window_days
    live_events = {}       # event_id -> dict
    event_rows = []        # rows for textstore events table
    member_rows = []       # rows for textstore members table
    seen_event_ids = set() # event IDs already emitted in event_rows

    def _checkpoint(d):
        nonlocal day_mentions, active_mentions, live_events, event_rows, member_rows
        if not day_mentions:
            return

        d_end = _day_end(d)
        pool = active_mentions + day_mentions
        pool_map = {m["mention_id"]: m for m in pool}

        # Vector normalization for candidate pool
        vecs_pool = []
        vec_idx_map = {}
        for idx, m in enumerate(pool):
            v = m.get("vec")
            if v is not None and len(v) > 0:
                va = np.asarray(v, dtype=np.float32)
                norm = float(np.linalg.norm(va))
                if norm > 0:
                    vec_idx_map[idx] = len(vecs_pool)
                    vecs_pool.append(va / norm)

        mat_pool = np.array(vecs_pool, dtype=np.float32) if vecs_pool else None

        # 1. Candidate blocking for day_mentions
        candidate_pairs = set()

        for m_idx_in_day, m in enumerate(day_mentions):
            m_pool_idx = len(active_mentions) + m_idx_in_day
            mid = m["mention_id"]
            pub_m = m["_ts"]
            ent_m = m.get("entity_id")
            m_candidates = []

            # Cosine candidates if vectors present
            v_pool_idx = vec_idx_map.get(m_pool_idx)
            cos_row = None
            if mat_pool is not None and v_pool_idx is not None:
                cos_row = mat_pool @ mat_pool[v_pool_idx]

            for other_pool_idx, other in enumerate(pool):
                if other_pool_idx == m_pool_idx:
                    continue
                other_mid = other["mention_id"]
                pub_other = other["_ts"]
                diff_days = abs((pub_m.date() - pub_other.date()).days)
                if diff_days > window_days:
                    continue

                # Cosine check
                other_v_idx = vec_idx_map.get(other_pool_idx)
                c_val = float(cos_row[other_v_idx]) if (cos_row is not None and other_v_idx is not None) else 0.0

                is_cand = False
                ent_other = other.get("entity_id")

                # (a) same filer entity
                if ent_m is not None and ent_other is not None and ent_m == ent_other:
                    is_cand = True
                # (b) entity link (counterparty / entities)
                elif _has_entity_link(m, other):
                    is_cand = True
                # (c) cosine >= tau_candidate
                elif c_val >= tau_candidate:
                    is_cand = True

                if is_cand:
                    score = c_val if c_val > 0 else 0.5
                    m_candidates.append((score, other_mid, other))

            # Cap candidates per mention at k by cosine
            m_candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
            for score, other_mid, other in m_candidates[:k_cap]:
                pair_key = (min(mid, other_mid), max(mid, other_mid))
                candidate_pairs.add(pair_key)

        # 2. Decision on candidate pairs
        same_event_edges = []
        same_part_edges = set()

        for mid_a, mid_b in candidate_pairs:
            ma = pool_map[mid_a]
            mb = pool_map[mid_b]
            same_ev, same_pt, sc = actual_decide(ma, mb)
            if same_ev:
                same_event_edges.append((sc, mid_a, mid_b))
                if same_pt:
                    same_part_edges.add((min(mid_a, mid_b), max(mid_a, mid_b)))

        # 3. Conservative Union-Find over same_event edges
        parent = {}
        comp_members = {}

        def find(x):
            path = []
            while parent.get(x, x) != x:
                path.append(x)
                x = parent[x]
            for p in path:
                parent[p] = x
            return x

        # Initialize union-find for pool
        for m in pool:
            mid = m["mention_id"]
            parent[mid] = mid
            comp_members[mid] = [m]

        # Pre-union mentions that already belong to the same live event
        event_to_mids = {}
        for m in active_mentions:
            ev_id = m.get("_event_id")
            if ev_id:
                event_to_mids.setdefault(ev_id, []).append(m["mention_id"])

        for ev_id, mids in event_to_mids.items():
            r0 = find(mids[0])
            for mid in mids[1:]:
                r_other = find(mid)
                if r0 != r_other:
                    parent[r_other] = r0
                    comp_members[r0].extend(comp_members[r_other])
                    del comp_members[r_other]

        def can_merge(r_a, r_b):
            mems_a = comp_members[r_a]
            mems_b = comp_members[r_b]
            for ma in mems_a:
                fa = ma.get("entity_id")
                if fa is None:
                    continue
                for mb in mems_b:
                    fb = mb.get("entity_id")
                    if fb is None:
                        continue
                    if fa != fb:
                        if not _has_entity_link(ma, mb):
                            return False
            return True

        # Process edges sorted by score descending
        same_event_edges.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        for sc, mid_a, mid_b in same_event_edges:
            ra = find(mid_a)
            rb = find(mid_b)
            if ra != rb:
                if can_merge(ra, rb):
                    parent[rb] = ra
                    comp_members[ra].extend(comp_members[rb])
                    del comp_members[rb]

        # 4. Form events and nested parts
        day_mids = {m["mention_id"] for m in day_mentions}

        for root, mems in comp_members.items():
            # Check if this component has any new day_mentions
            day_mems_in_comp = [m for m in mems if m["mention_id"] in day_mids]
            if not day_mems_in_comp:
                continue

            # Check if any member already belongs to an existing live event
            existing_event_id = None
            for m in mems:
                if m.get("_event_id") and m["_event_id"] in live_events:
                    existing_event_id = m["_event_id"]
                    break

            if existing_event_id is not None:
                # Joining an existing live event
                lev = live_events[existing_event_id]
                lev["date_end"] = d.isoformat()
                for m in day_mems_in_comp:
                    mid = m["mention_id"]
                    m["_event_id"] = existing_event_id

                    # Check if this new mention is same_part with any existing member
                    is_same_part_with_any = False
                    matched_part_id = None
                    if lev["has_nested_parts"]:
                        for p_idx, (pid, p_mems) in lev["parts"].items():
                            for p_m in p_mems:
                                p_key = (min(mid, p_m["mention_id"]), max(mid, p_m["mention_id"]))
                                if p_key in same_part_edges:
                                    is_same_part_with_any = True
                                    matched_part_id = pid
                                    p_mems.append(m)
                                    break
                            if is_same_part_with_any:
                                break
                    else:
                        for p_m in lev["mentions"]:
                            p_key = (min(mid, p_m["mention_id"]), max(mid, p_m["mention_id"]))
                            if p_key in same_part_edges:
                                is_same_part_with_any = True
                                break

                    if lev["has_nested_parts"]:
                        if is_same_part_with_any:
                            target_eid = matched_part_id
                        else:
                            next_idx = len(lev["parts"])
                            new_part_id = "%s:p%d" % (existing_event_id, next_idx)
                            lev["parts"][next_idx] = (new_part_id, [m])
                            event_rows.append({
                                "event_id": new_part_id,
                                "parent_event_id": existing_event_id,
                                "build_id": bid,
                                "title": _format_event_title([m]),
                                "date_start": m["_ts"].date().isoformat(),
                                "date_end": d.isoformat(),
                                "event_type": m.get("event_type") or lev["event_type"],
                                "caused_by": None,
                                "recorded_at": d_end,
                            })
                            target_eid = new_part_id
                    else:
                        if is_same_part_with_any:
                            lev["mentions"].append(m)
                            target_eid = existing_event_id
                        else:
                            # Transition from flat to nested parts
                            lev["has_nested_parts"] = True
                            p0_id = "%s:p0" % existing_event_id
                            p1_id = "%s:p1" % existing_event_id
                            for mr in member_rows:
                                if mr["event_id"] == existing_event_id:
                                    mr["event_id"] = p0_id
                            prev_mems = list(lev["mentions"])
                            event_rows.append({
                                "event_id": p0_id,
                                "parent_event_id": existing_event_id,
                                "build_id": bid,
                                "title": _format_event_title(prev_mems),
                                "date_start": min(pm["_ts"].date() for pm in prev_mems).isoformat(),
                                "date_end": max(pm["_ts"].date() for pm in prev_mems).isoformat(),
                                "event_type": _format_event_type(prev_mems),
                                "caused_by": None,
                                "recorded_at": d_end,
                            })
                            event_rows.append({
                                "event_id": p1_id,
                                "parent_event_id": existing_event_id,
                                "build_id": bid,
                                "title": _format_event_title([m]),
                                "date_start": m["_ts"].date().isoformat(),
                                "date_end": d.isoformat(),
                                "event_type": m.get("event_type") or lev["event_type"],
                                "caused_by": None,
                                "recorded_at": d_end,
                            })
                            lev["parts"] = {
                                0: (p0_id, prev_mems),
                                1: (p1_id, [m]),
                            }
                            target_eid = p1_id

                    member_rows.append({
                        "event_id": target_eid,
                        "mention_id": mid,
                        "build_id": bid,
                        "valid_from": m["_ts"],
                    })

            else:
                # Brand new event
                parent_eid = _make_event_id(day_mems_in_comp)
                parent_title = _format_event_title(day_mems_in_comp)
                parent_etype = _format_event_type(day_mems_in_comp)
                d_start = min(m["_ts"].date() for m in day_mems_in_comp).isoformat()
                d_finish = d.isoformat()

                # Partition into parts using same_part edges
                part_parent = {}
                part_members = {}

                def find_pt(x):
                    path = []
                    while part_parent.get(x, x) != x:
                        path.append(x)
                        x = part_parent[x]
                    for p in path:
                        part_parent[p] = x
                    return x

                for m in day_mems_in_comp:
                    mid = m["mention_id"]
                    part_parent[mid] = mid
                    part_members[mid] = [m]

                for mid_a in day_mems_in_comp:
                    ma_id = mid_a["mention_id"]
                    for mid_b in day_mems_in_comp:
                        mb_id = mid_b["mention_id"]
                        if ma_id < mb_id:
                            pair_key = (ma_id, mb_id)
                            if pair_key in same_part_edges:
                                rpa = find_pt(ma_id)
                                rpb = find_pt(mb_id)
                                if rpa != rpb:
                                    part_parent[rpb] = rpa
                                    part_members[rpa].extend(part_members[rpb])
                                    del part_members[rpb]

                parts_list = list(part_members.values())
                # Sort parts deterministically
                parts_list.sort(key=lambda pm: sorted(m["mention_id"] for m in pm)[0])

                if len(parts_list) > 1:
                    # Multiple nested parts
                    if parent_eid not in seen_event_ids:
                        event_rows.append({
                            "event_id": parent_eid,
                            "parent_event_id": None,
                            "build_id": bid,
                            "title": parent_title,
                            "date_start": d_start,
                            "date_end": d_finish,
                            "event_type": parent_etype,
                            "caused_by": None,
                            "recorded_at": d_end,
                        })
                        seen_event_ids.add(parent_eid)

                    live_parts = {}
                    for p_idx, p_mems in enumerate(parts_list):
                        part_eid = "%s:p%d" % (parent_eid, p_idx)
                        p_title = _format_event_title(p_mems)
                        p_etype = _format_event_type(p_mems)
                        p_start = min(m["_ts"].date() for m in p_mems).isoformat()
                        p_end = max(m["_ts"].date() for m in p_mems).isoformat()

                        if part_eid not in seen_event_ids:
                            event_rows.append({
                                "event_id": part_eid,
                                "parent_event_id": parent_eid,
                                "build_id": bid,
                                "title": p_title,
                                "date_start": p_start,
                                "date_end": p_end,
                                "event_type": p_etype,
                                "caused_by": None,
                                "recorded_at": d_end,
                            })
                            seen_event_ids.add(part_eid)

                        live_parts[p_idx] = (part_eid, list(p_mems))
                        for m in p_mems:
                            m["_event_id"] = parent_eid
                            m["_part_id"] = part_eid
                            member_rows.append({
                                "event_id": part_eid,
                                "mention_id": m["mention_id"],
                                "build_id": bid,
                                "valid_from": d_end,
                            })

                    live_events[parent_eid] = {
                        "event_id": parent_eid,
                        "title": parent_title,
                        "date_start": d_start,
                        "date_end": d_finish,
                        "event_type": parent_etype,
                        "mentions": list(day_mems_in_comp),
                        "parts": live_parts,
                        "has_nested_parts": True,
                    }

                else:
                    # Single flat event
                    if parent_eid not in seen_event_ids:
                        event_rows.append({
                            "event_id": parent_eid,
                            "parent_event_id": None,
                            "build_id": bid,
                            "title": parent_title,
                            "date_start": d_start,
                            "date_end": d_finish,
                            "event_type": parent_etype,
                            "caused_by": None,
                            "recorded_at": d_end,
                        })
                        seen_event_ids.add(parent_eid)

                    for m in day_mems_in_comp:
                        m["_event_id"] = parent_eid
                        m["_part_id"] = parent_eid
                        member_rows.append({
                            "event_id": parent_eid,
                            "mention_id": m["mention_id"],
                            "build_id": bid,
                            "valid_from": d_end,
                        })

                    live_events[parent_eid] = {
                        "event_id": parent_eid,
                        "title": parent_title,
                        "date_start": d_start,
                        "date_end": d_finish,
                        "event_type": parent_etype,
                        "mentions": list(day_mems_in_comp),
                        "parts": {0: (parent_eid, list(day_mems_in_comp))},
                        "has_nested_parts": False,
                    }

        # Slide active window
        cutoff = d - _dt.timedelta(days=window_days)
        active_mentions = [m for m in active_mentions if m["_ts"].date() >= cutoff]
        active_mentions.extend(day_mentions)
        day_mentions = []

    # Stream mentions
    rel = con.execute(query)
    reader = rel.to_arrow_reader(batch_size=batch_size)
    for batch in reader:
        dict_rows = batch.to_pylist()
        for r in dict_rows:
            r["_ts"] = textstore._ts(r["published_at"]).astimezone(_dt.timezone.utc)    # UTC days on any computer
            day = r["_ts"].date()

            if current_day is None:
                current_day = day
            elif day > current_day:
                _checkpoint(current_day)
                current_day = day

            day_mentions.append(r)

    # Stream finished: decide last day only if complete_through covers it
    if current_day is not None and complete_through is not None and complete_through >= current_day:
        _checkpoint(current_day)

    # Persist to textstore
    with textstore.batch():
        textstore.append("events", event_rows)
        textstore.append("members", member_rows)

    n_parent = sum(1 for e in event_rows if e["parent_event_id"] is None)
    n_child = sum(1 for e in event_rows if e["parent_event_id"] is not None)

    return {
        "build_id": bid,
        "events": len(event_rows),
        "members": len(member_rows),
        "parent_events": n_parent,
        "child_events": n_child,
    }
