"""Causal online concept clustering engine ("same meaning = same node").

Maintains concepts causally and online in strict publication order. A concept's
state and membership at time T depend exclusively on mentions published by T.
Rewinds to past dates show identical concepts whether the build saw the whole
timeline or stopped at T.

Pure ASCII by project convention.
"""

import calendar
import datetime as _dt
from collections import Counter
import json
import math
import re

import numpy as np

from . import textstore

BUILDER = "concept-engine"
VERSION = "1"

DEFAULT_PARAMS = {
    "tau_assign": 0.78,
    "tau_birth": 0.82,
    "min_members": 5,
    "min_filers": 2,
    "buffer_days": 90,
    "batch_size": 2000,
}

STOPWORDS = {
    "a", "about", "above", "after", "again", "against", "all", "also", "am", "an",
    "and", "any", "are", "aren't", "as", "at", "be", "because", "been", "before",
    "being", "below", "between", "both", "but", "by", "can", "can't", "cannot",
    "could", "couldn't", "did", "didn't", "do", "does", "doesn't", "doing", "don't",
    "down", "during", "each", "few", "for", "from", "further", "had", "hadn't",
    "has", "hasn't", "have", "haven't", "having", "he", "he'd", "he'll", "he's",
    "her", "here", "here's", "hers", "herself", "him", "himself", "his", "how",
    "how's", "i", "i'd", "i'll", "i'm", "i've", "if", "in", "into", "is", "isn't",
    "it", "it's", "its", "itself", "let's", "me", "more", "most", "mustn't", "my",
    "myself", "no", "nor", "not", "of", "off", "on", "once", "only", "or", "other",
    "ought", "our", "ours", "ourselves", "out", "over", "own", "same", "shan't",
    "she", "she'd", "she'll", "she's", "should", "shouldn't", "so", "some", "such",
    "than", "that", "that's", "the", "their", "theirs", "them", "themselves", "then",
    "there", "there's", "these", "they", "they'd", "they'll", "they're", "they've",
    "this", "those", "through", "to", "too", "under", "until", "up", "very", "was",
    "wasn't", "we", "we'd", "we'll", "we're", "we've", "were", "weren't", "what",
    "what's", "when", "when's", "where", "where's", "which", "while", "who", "who's",
    "whom", "why", "why's", "with", "won't", "would", "wouldn't", "you", "you'd",
    "you'll", "you're", "you've", "your", "yours", "yourself", "yourselves",
}


def tokenize(text):
    """Extract lower-case alphabetic tokens (length >= 3), removing stopwords."""
    if not text:
        return []
    return [w for w in re.findall(r"\b[a-zA-Z]{3,}\b", text.lower()) if w not in STOPWORDS]


def compute_c_tf_idf(concept_texts, top_k=5):
    """Calculate class-based TF-IDF (c-TF-IDF) over texts per concept.
    
    concept_texts: dict mapping concept_id -> list of mention text strings.
    Returns: dict mapping concept_id -> list of top_k terms (strings).
    """
    tf_per_concept = {}
    total_words_per_concept = {}
    total_tf = Counter()
    for cid, texts in concept_texts.items():
        words = []
        for t in texts:
            words.extend(tokenize(t))
        counts = Counter(words)
        tf_per_concept[cid] = counts
        total_words_per_concept[cid] = len(words)
        for w, c in counts.items():
            total_tf[w] += c
    n_concepts = len(concept_texts)
    if n_concepts == 0:
        return {}
    avg_words = sum(total_words_per_concept.values()) / max(1, n_concepts)
    out = {}
    for cid, counts in tf_per_concept.items():
        tot = total_words_per_concept[cid]
        if tot == 0:
            out[cid] = []
            continue
        scores = {}
        for w, count in counts.items():
            tf = count / tot
            idf = math.log(1.0 + (avg_words / max(1, total_tf[w])))
            scores[w] = tf * idf
        sorted_terms = sorted(scores.keys(), key=lambda w: (-scores[w], w))
        out[cid] = sorted_terms[:top_k]
    return out


def _month_end(dt_val):
    """Return the UTC month-end timestamp for a given datetime."""
    year, month = dt_val.year, dt_val.month
    last_day = calendar.monthrange(year, month)[1]
    return _dt.datetime(year, month, last_day, 23, 59, 59, tzinfo=_dt.timezone.utc)


def _day_end(d):
    """The last instant of UTC calendar day `d` (a date)."""
    return _dt.datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=_dt.timezone.utc)


def build(mentions_parquet, params=None, snapshot_every="M", complete_through=None):
    """Online causal concept build over mentions in publication order.

    Input:
      mentions_parquet: file path (str), pyarrow Table, or pandas DataFrame
        with columns: mention_id, published_at, entity_id, vec (list of float32),
        and optional what, evidence.
      params: dict overriding DEFAULT_PARAMS.
      snapshot_every: snapshot frequency ("M" for monthly).

    CAUSALITY (reviewed by the lead, 2026-11-06). Births, buffer expiries and label snapshots
    happen ONLY at the end of a completed UTC day, and are stamped with that day's end: a concept
    is knowable when it is formed, not when its latest member was published. A day is complete
    once a later mention arrives, or when `complete_through` (a date) covers it. Mentions still
    buffered at the end of the stream stay pending and are not written. So a build that stops
    at T, and the full build, show identical rows for every time <= T. The first version birthed
    on a count of mentions and at the end of the stream, stamped born_at with the latest
    member's time, and wrote the leftover buffer as "unassigned at publication". A build cut at
    T then showed concepts and verdicts the real timeline did not have yet.

    Writes to textstore:
      concepts, concept_members, concept_labels.
    Returns summary dict.
    """
    cfg = dict(DEFAULT_PARAMS, **(params or {}))
    tau_assign = float(cfg["tau_assign"])
    tau_birth = float(cfg["tau_birth"])
    min_members = int(cfg["min_members"])
    min_filers = int(cfg["min_filers"])
    buffer_days = float(cfg["buffer_days"]) if cfg.get("buffer_days") is not None else None
    batch_size = int(cfg.get("batch_size", 2000))

    bid = textstore.start_build(BUILDER, VERSION, causal=True,
                                note="online causal concepts tau_a=%.2f tau_b=%.2f" % (tau_assign, tau_birth))

    # Read and sort mentions strictly by (published_at, mention_id)
    con = textstore.connect()                   # reads the mentions parts
    if isinstance(mentions_parquet, str):
        con.execute("CREATE VIEW input_mentions AS SELECT * FROM read_parquet(?)", [mentions_parquet])
    else:
        con.register("input_mentions", mentions_parquet)

    cols = con.execute("SELECT * FROM input_mentions LIMIT 0").df().columns.tolist()
    has_what = "what" in cols
    has_ev = "evidence" in cols

    if (not has_what or not has_ev) and textstore._has("mentions"):
        query = """
            SELECT m.mention_id, m.published_at, m.entity_id, m.vec,
                   COALESCE(r.what, '') AS what, COALESCE(r.evidence, '') AS evidence
            FROM input_mentions m
            LEFT JOIN (SELECT mention_id, what, evidence FROM read_parquet('%s')) r USING (mention_id)
            ORDER BY m.published_at, m.mention_id
        """ % textstore._glob("mentions")
    else:
        what_col = "what" if has_what else "CAST(NULL AS VARCHAR) AS what"
        ev_col = "evidence" if has_ev else "CAST(NULL AS VARCHAR) AS evidence"
        query = """
            SELECT mention_id, published_at, entity_id, vec, %s, %s
            FROM input_mentions
            ORDER BY published_at, mention_id
        """ % (what_col, ev_col)

    rel = con.execute(query)
    reader = rel.to_arrow_reader(batch_size=batch_size)

    # State tracking
    concept_counter = 0
    live_concepts = {}         # cid -> dict
    centroid_matrix = np.empty((0, 0), dtype=np.float32)
    concept_id_list = []       # list of cid matching rows of centroid_matrix
    buffer = []                # outlier mentions list of dicts
    concept_member_rows = []   # rows for concept_members table
    concept_label_rows = []    # rows for concept_labels table
    seen_snapshots = set()
    total_processed = 0
    last_pub = None
    current_month = None

    def _cluster_buffer(current_time):
        nonlocal concept_counter, centroid_matrix, buffer
        if not buffer:
            return
        # Deterministic single-pass leader clustering on buffer
        groups = []
        for m in buffer:
            v = m["vec"]
            if not groups:
                groups.append({"leader_vec": v, "members": [m]})
            else:
                leader_mat = np.array([g["leader_vec"] for g in groups], dtype=np.float32)
                cosines = leader_mat @ v
                best_idx = int(np.argmax(cosines))
                best_cos = float(cosines[best_idx])
                if best_cos >= tau_birth:
                    groups[best_idx]["members"].append(m)
                else:
                    groups.append({"leader_vec": v, "members": [m]})

        assigned_mids = set()
        for g in groups:
            members = g["members"]
            filers = {m["entity_id"] for m in members if m.get("entity_id") is not None}
            if len(members) >= min_members and len(filers) >= min_filers:
                concept_counter += 1
                cid = "c:%06d" % concept_counter
                born_at = current_time          # the checkpoint: when it became knowable
                sum_vec = np.sum([m["vec"] for m in members], axis=0)
                norm = float(np.linalg.norm(sum_vec))
                centroid = sum_vec / (norm if norm > 0 else 1.0)
                for m in members:
                    assigned_at = born_at
                    cosine = float(np.dot(m["vec"], centroid))
                    m["assigned_at"] = assigned_at
                    m["cosine"] = cosine
                    m["concept_id"] = cid
                    assigned_mids.add(m["mention_id"])
                    concept_member_rows.append({
                        "concept_id": cid,
                        "mention_id": m["mention_id"],
                        "build_id": bid,
                        "assigned_at": assigned_at,
                        "cosine": cosine,
                    })

                sorted_m = sorted(members, key=lambda x: (x["cosine"], x["mention_id"]), reverse=True)
                nearest = sorted_m[0]
                init_phrase = (nearest.get("what") or nearest.get("evidence") or cid)[:100]
                live_concepts[cid] = {
                    "concept_id": cid,
                    "counter": concept_counter,
                    "born_at": born_at,
                    "running_sum": sum_vec,
                    "centroid": centroid,
                    "members": list(members),
                    "label": init_phrase,
                }
                concept_id_list.append(cid)
                if centroid_matrix.size == 0:
                    centroid_matrix = centroid.reshape(1, -1).astype(np.float32)
                else:
                    centroid_matrix = np.vstack([centroid_matrix, centroid.astype(np.float32)])

        buffer = [m for m in buffer if m["mention_id"] not in assigned_mids]

    def _expire_buffer(current_time):
        nonlocal buffer
        if buffer_days is None or current_time is None:
            return
        cutoff = current_time - _dt.timedelta(days=buffer_days)
        kept = []
        for m in buffer:
            if m["published_at"] < cutoff:
                concept_member_rows.append({
                    "concept_id": None,
                    "mention_id": m["mention_id"],
                    "build_id": bid,
                    "assigned_at": current_time,    # known unassigned only when it expired
                    "cosine": None,
                })
            else:
                kept.append(m)
        buffer = kept

    def _expire_all_buffer():
        nonlocal buffer
        for m in buffer:
            concept_member_rows.append({
                "concept_id": None,
                "mention_id": m["mention_id"],
                "build_id": bid,
                "assigned_at": m["published_at"],
                "cosine": None,
            })
        buffer = []

    def _take_snapshot(snapshot_time):
        if snapshot_time in seen_snapshots:
            return
        seen_snapshots.add(snapshot_time)
        active_for_snap = {}
        for cid, concept in live_concepts.items():
            if concept["born_at"] <= snapshot_time:
                valid_members = [m for m in concept["members"] if m["assigned_at"] <= snapshot_time]
                if valid_members:
                    active_for_snap[cid] = valid_members

        if not active_for_snap:
            return

        concept_texts = {}
        concept_phrases = {}
        for cid, members in active_for_snap.items():
            sorted_m = sorted(members, key=lambda x: (x["cosine"], x["mention_id"]), reverse=True)
            top3 = sorted_m[:3]
            concept_phrases[cid] = [(m.get("what") or m.get("evidence") or m["mention_id"]) for m in top3]
            texts = [f"{m.get('what', '')} {m.get('evidence', '')}".strip() for m in members]
            concept_texts[cid] = texts

        c_tf_idf_terms = compute_c_tf_idf(concept_texts, top_k=5)
        for cid, members in active_for_snap.items():
            terms = c_tf_idf_terms.get(cid, [])
            label = ", ".join(terms[:3]) if terms else live_concepts[cid]["label"]
            live_concepts[cid]["label"] = label
            concept_label_rows.append({
                "concept_id": cid,
                "snapshot_as_of": snapshot_time,
                "build_id": bid,
                "label": label,
                "top_terms": terms,
                "representative_phrases": concept_phrases[cid],
            })

    current_day = None

    def _checkpoint(d, next_day=None):
        """Decide completed day `d`. A label snapshot is taken at the end of d's month once the
        stream has moved into a later month (or the caller says that month is complete)."""
        t = _day_end(d)
        _cluster_buffer(t)
        _expire_buffer(t)
        if snapshot_every == "M":
            month_end = _month_end(t)
            later_month = next_day is not None and (next_day.year, next_day.month) != (d.year, d.month)
            closed = next_day is None and complete_through is not None and complete_through >= month_end.date()
            if later_month or closed:
                _take_snapshot(month_end)

    for batch in reader:
        m_ids = batch["mention_id"].to_pylist()
        pubs_raw = batch["published_at"].to_pylist()
        e_ids = batch["entity_id"].to_pylist()
        vecs_raw = batch["vec"].to_pylist()
        whats = batch["what"].to_pylist() if "what" in batch.schema.names else [None] * len(m_ids)
        evs = batch["evidence"].to_pylist() if "evidence" in batch.schema.names else [None] * len(m_ids)

        vecs = np.array(vecs_raw, dtype=np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        vecs = vecs / norms

        for i in range(len(m_ids)):
            mid = str(m_ids[i])
            pub = textstore._ts(pubs_raw[i]).astimezone(_dt.timezone.utc)    # UTC days on any computer
            ent = str(e_ids[i]) if e_ids[i] is not None else None
            v = vecs[i]
            w = str(whats[i]) if whats[i] is not None else ""
            ev = str(evs[i]) if evs[i] is not None else ""

            last_pub = pub
            day = pub.date()
            if current_day is None:
                current_day = day
            elif day > current_day:
                _checkpoint(current_day, day)       # current_day is now complete
                current_day = day

            # Try to assign to live concepts
            assigned = False
            if centroid_matrix.size > 0:
                cosines = centroid_matrix @ v
                best_idx = int(np.argmax(cosines))
                best_cos = float(cosines[best_idx])
                if best_cos >= tau_assign:
                    cid = concept_id_list[best_idx]
                    assigned_at = pub
                    cosine = best_cos
                    c_entry = live_concepts[cid]
                    c_entry["running_sum"] += v
                    norm = float(np.linalg.norm(c_entry["running_sum"]))
                    c_entry["centroid"] = c_entry["running_sum"] / (norm if norm > 0 else 1.0)
                    centroid_matrix[best_idx] = c_entry["centroid"]
                    m_dict = {
                        "mention_id": mid,
                        "published_at": pub,
                        "assigned_at": assigned_at,
                        "cosine": cosine,
                        "vec": v,
                        "what": w,
                        "evidence": ev,
                        "entity_id": ent,
                        "concept_id": cid,
                    }
                    c_entry["members"].append(m_dict)
                    concept_member_rows.append({
                        "concept_id": cid,
                        "mention_id": mid,
                        "build_id": bid,
                        "assigned_at": assigned_at,
                        "cosine": cosine,
                    })
                    assigned = True

            if not assigned:
                buffer.append({
                    "mention_id": mid,
                    "published_at": pub,
                    "entity_id": ent,
                    "vec": v,
                    "what": w,
                    "evidence": ev,
                })

            total_processed += 1

    # Stream finished. The last day is decided only if the caller says it is complete;
    # anything still buffered stays pending (not written), never "unassigned".
    if current_day is not None and complete_through is not None and complete_through >= current_day:
        _checkpoint(current_day)

    # Form concepts rows
    concept_rows = []
    for cid, c_entry in live_concepts.items():
        concept_rows.append({
            "concept_id": cid,
            "build_id": bid,
            "born_at": c_entry["born_at"],
            "label": c_entry["label"],
        })

    with textstore.batch():
        textstore.append("concepts", concept_rows)
        textstore.append("concept_members", concept_member_rows)
        textstore.append("concept_labels", concept_label_rows)

    n_assigned = sum(1 for r in concept_member_rows if r["concept_id"] is not None)
    n_unassigned = sum(1 for r in concept_member_rows if r["concept_id"] is None)
    textstore.done(con)                         # let go of the store's read lock now
    return {
        "build_id": bid,
        "concepts": len(concept_rows),
        "members": n_assigned,
        "unassigned": n_unassigned,
        "snapshots": len(seen_snapshots),
    }
