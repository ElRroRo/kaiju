"""Causal expanding-window theme engine ("recurring idea across concepts over time").

At each completed month end, builds a snapshot over concepts born by then,
clustering concept centroids causally and maintaining stable theme IDs across
snapshots.

Pure ASCII by project convention.
"""

from collections import Counter
import datetime as _dt
import json

import numpy as np
import scipy.cluster.hierarchy
import scipy.spatial.distance

from . import concepts as _concepts
from . import textstore

BUILDER = "theme-engine"
VERSION = "1"

# Defaults with empirical and domain rationale:
# - tau_theme = 0.60: Concept assignment requires strict semantic equivalence (tau_assign = 0.78),
#   whereas a theme connects broader recurring ideas across distinct concepts (e.g., steel tariffs
#   and customs quotas clustering into trade protectionism). A threshold of 0.60 allows moderate
#   semantic linkage while cleanly separating distinct topics (e.g., CFO turnover vs trade policy).
# - min_concepts = 2: A theme represents a recurring idea across distinct concepts.
# - min_months = 3: A single isolated concept qualifies as a theme only if its activity persists
#   across at least 3 distinct calendar months (demonstrating durable cross-quarter recurrence).
DEFAULT_PARAMS = {
    "tau_theme": 0.60,
    "min_concepts": 2,
    "min_months": 3,
}


def build(mentions_parquet, concepts_build_id=None, params=None, complete_through=None):
    """Causal expanding-window theme build over concepts.

    Input:
      mentions_parquet: file path (str), pyarrow Table, or pandas DataFrame
        with columns: mention_id, published_at, entity_id, vec, and optional what, evidence.
      concepts_build_id: build_id of the concepts build in textstore (optional; defaults
        to latest eligible concept build).
      params: dict overriding DEFAULT_PARAMS.
      complete_through: date, datetime, or ISO string. A month is completed if a later
        mention has arrived in a subsequent month, or if complete_through covers that month end.

    Writes to textstore:
      themes, theme_members.
    Returns summary dict.
    """
    cfg = dict(DEFAULT_PARAMS, **(params or {}))
    tau_theme = float(cfg["tau_theme"])
    min_concepts = int(cfg["min_concepts"])
    min_months = int(cfg["min_months"])

    if complete_through is not None:
        if isinstance(complete_through, str):
            complete_through = textstore._ts(complete_through).date()
        elif isinstance(complete_through, _dt.datetime):
            complete_through = complete_through.date()

    if not textstore._has("concept_members") or not textstore._has("concepts"):
        return {"build_id": None, "themes": 0, "snapshots": 0, "theme_members": 0}     # nothing to build from

    bid = textstore.start_build(
        BUILDER,
        VERSION,
        causal=True,
        note="causal themes tau_theme=%.2f min_concepts=%d min_months=%d" % (tau_theme, min_concepts, min_months),
    )

    con = textstore.connect()                   # reads the concept parts
    con.execute("SET TimeZone='UTC'")
    if isinstance(mentions_parquet, str):
        con.execute("CREATE VIEW input_mentions AS SELECT * FROM read_parquet(?)", [mentions_parquet])
    else:
        con.register("input_mentions", mentions_parquet)

    # Read concept store data
    con.execute("CREATE VIEW raw_cm AS SELECT * FROM read_parquet('%s', union_by_name=true)" % textstore._glob("concept_members"))
    con.execute("CREATE VIEW raw_c AS SELECT * FROM read_parquet('%s', union_by_name=true)" % textstore._glob("concepts"))

    if textstore._has("concept_labels"):
        con.execute("CREATE VIEW raw_cl AS SELECT * FROM read_parquet('%s', union_by_name=true)" % textstore._glob("concept_labels"))
    else:
        con.execute("CREATE VIEW raw_cl AS SELECT CAST(NULL AS VARCHAR) AS concept_id, "
                    "CAST(NULL AS TIMESTAMPTZ) AS snapshot_as_of, CAST(NULL AS VARCHAR) AS label, "
                    "CAST(NULL AS VARCHAR[]) AS top_terms, CAST(NULL AS VARCHAR) AS build_id WHERE FALSE")

    if concepts_build_id is None:
        row = con.execute("SELECT build_id FROM raw_cm WHERE concept_id IS NOT NULL AND build_id IS NOT NULL "
                          "ORDER BY assigned_at DESC LIMIT 1").fetchone()
        if not row:
            textstore.done(con)
            return {"build_id": bid, "themes": 0, "snapshots": 0, "theme_members": 0}
        concepts_build_id = row[0]

    # Query concepts metadata
    concept_rows = con.execute("SELECT concept_id, born_at, label FROM raw_c WHERE build_id = ?",
                               [concepts_build_id]).fetchall()
    if not concept_rows:
        textstore.done(con)
        return {"build_id": bid, "themes": 0, "snapshots": 0, "theme_members": 0}

    concepts_meta = {}
    for cid, born_at, label in concept_rows:
        concepts_meta[cid] = {
            "born_at": textstore._ts(born_at),
            "label": label or "",
        }

    # Query concept labels snapshots
    cl_rows = con.execute("SELECT concept_id, snapshot_as_of, label, top_terms FROM raw_cl "
                          "WHERE build_id = ? ORDER BY snapshot_as_of", [concepts_build_id]).fetchall()
    concept_snapshots = {}
    for cid, s_time, label, top_terms in cl_rows:
        concept_snapshots.setdefault(cid, []).append({
            "snapshot_as_of": textstore._ts(s_time),
            "label": label or "",
            "top_terms": top_terms or [],
        })

    # Join input_mentions with raw_cm to get vectors and assigned_at
    mention_query = """
        SELECT cm.concept_id, cm.mention_id, cm.assigned_at, m.published_at, m.vec,
               COALESCE(m.what, '') AS what, COALESCE(m.evidence, '') AS evidence
        FROM raw_cm cm
        JOIN input_mentions m ON cm.mention_id = m.mention_id
        WHERE cm.concept_id IS NOT NULL
          AND cm.build_id = ?
        ORDER BY cm.assigned_at, cm.concept_id, cm.mention_id
    """
    m_rows = con.execute(mention_query, [concepts_build_id]).fetchall()
    if not m_rows:
        textstore.done(con)
        return {"build_id": bid, "themes": 0, "snapshots": 0, "theme_members": 0}

    concept_members = {}
    for cid, mid, assigned_at, pub_at, v_raw, what, ev in m_rows:
        v = np.array(v_raw, dtype=np.float32)
        norm = float(np.linalg.norm(v))
        if norm > 0:
            v = v / norm
        concept_members.setdefault(cid, []).append({
            "mention_id": mid,
            "assigned_at": textstore._ts(assigned_at),
            "published_at": textstore._ts(pub_at),
            "vec": v,
            "what": what,
            "evidence": ev,
        })

    # Find earliest concept time and latest publication time
    max_pub = textstore._ts(con.execute("SELECT max(published_at) FROM input_mentions").fetchone()[0])
    textstore.done(con)                         # its last query: let go of the store's read lock
    min_dt = min(c["born_at"] for c in concepts_meta.values())

    # Generate sequence of completed month ends
    completed_months = []
    y, m = min_dt.year, min_dt.month
    while True:
        m_end = _concepts._month_end(_dt.datetime(y, m, 1, tzinfo=_dt.timezone.utc))
        is_complete = (max_pub > m_end) or (complete_through is not None and complete_through >= m_end.date())
        if is_complete:
            completed_months.append(m_end)
        else:
            break
        # Advance to next month
        if m == 12:
            y += 1
            m = 1
        else:
            m += 1

    theme_counter = 0
    prev_snapshot_themes = {}   # theme_id -> set of concept_ids
    seen_snapshots = set()
    theme_rows = []
    theme_member_rows = []

    for m_end in completed_months:
        seen_snapshots.add(m_end)

        # 1. Identify concepts born by m_end with members assigned by m_end
        active_cids = sorted(cid for cid, c in concepts_meta.items() if c["born_at"] <= m_end)
        concept_centroids = {}
        valid_concept_members = {}

        for cid in active_cids:
            members = [m for m in concept_members.get(cid, []) if m["assigned_at"] <= m_end]
            if not members:
                continue
            # Sort members for strict determinism in summation
            members.sort(key=lambda x: x["mention_id"])
            sum_vec = np.sum([m["vec"] for m in members], axis=0)
            norm = float(np.linalg.norm(sum_vec))
            centroid = sum_vec / (norm if norm > 0 else 1.0)
            concept_centroids[cid] = centroid
            valid_concept_members[cid] = members

        eligible_cids = sorted(concept_centroids.keys())
        if not eligible_cids:
            prev_snapshot_themes = {}
            continue

        # 2. Cluster concept centroids by agglomerative average linkage at tau_theme
        if len(eligible_cids) == 1:
            clusters = [[eligible_cids[0]]]
        else:
            mat = np.array([concept_centroids[cid] for cid in eligible_cids], dtype=np.float32)
            sim = np.clip(mat @ mat.T, -1.0, 1.0)
            dist = np.clip(1.0 - sim, 0.0, 2.0)
            y_dist = scipy.spatial.distance.squareform(dist, checks=False)
            Z = scipy.cluster.hierarchy.linkage(y_dist, method="average")
            cluster_labels = scipy.cluster.hierarchy.fcluster(Z, t=1.0 - tau_theme, criterion="distance")
            groups = {}
            for cid, cl_id in zip(eligible_cids, cluster_labels):
                groups.setdefault(cl_id, []).append(cid)
            clusters = list(groups.values())

        # 3. Qualification: >= min_concepts OR at least one concept persisting >= min_months
        qualified_clusters = []
        for cl in clusters:
            has_min_concepts = len(cl) >= min_concepts
            has_persisting_concept = False
            for cid in cl:
                d_months = set(m["assigned_at"].strftime("%Y-%m") for m in valid_concept_members[cid])
                if len(d_months) >= min_months:
                    has_persisting_concept = True
                    break
            if has_min_concepts or has_persisting_concept:
                qualified_clusters.append(sorted(cl))

        if not qualified_clusters:
            prev_snapshot_themes = {}
            continue

        qualified_clusters.sort(key=lambda cl: (cl[0], len(cl)))

        # 4. Match new clusters to previous snapshot themes by member-concept overlap (Jaccard >= 0.5)
        matched_ids = {}
        if prev_snapshot_themes:
            pairs = []
            for idx, cl in enumerate(qualified_clusters):
                set_cl = set(cl)
                for prev_tid, prev_set in prev_snapshot_themes.items():
                    jaccard = len(set_cl & prev_set) / len(set_cl | prev_set)
                    if jaccard >= 0.5:
                        pairs.append((jaccard, idx, prev_tid))
            # Sort by descending Jaccard, then deterministic tie-breaker
            pairs.sort(key=lambda x: (-x[0], x[2], x[1]))
            used_clusters = set()
            used_prev_tids = set()
            for jaccard, idx, prev_tid in pairs:
                if idx not in used_clusters and prev_tid not in used_prev_tids:
                    matched_ids[idx] = prev_tid
                    used_clusters.add(idx)
                    used_prev_tids.add(prev_tid)

        current_snapshot_themes = {}
        for idx, cl in enumerate(qualified_clusters):
            if idx in matched_ids:
                tid = matched_ids[idx]
            else:
                theme_counter += 1
                tid = "t:%06d" % theme_counter
            matched_ids[idx] = tid
            current_snapshot_themes[tid] = set(cl)

        # 5. Compute theme texts for c-TF-IDF labels and activity counts
        theme_texts = {}
        for idx, cl in enumerate(qualified_clusters):
            tid = matched_ids[idx]
            texts = []
            for cid in cl:
                lbl = None
                if cid in concept_snapshots:
                    for snap in reversed(concept_snapshots[cid]):
                        if snap["snapshot_as_of"] <= m_end:
                            lbl = snap["label"]
                            if snap.get("top_terms"):
                                texts.extend(snap["top_terms"])
                            break
                if not lbl:
                    lbl = concepts_meta[cid].get("label", "")
                if lbl:
                    texts.append(lbl)
            theme_texts[tid] = texts

        c_tf_idf_terms = _concepts.compute_c_tf_idf(theme_texts, top_k=5)

        for idx, cl in enumerate(qualified_clusters):
            tid = matched_ids[idx]
            terms = c_tf_idf_terms.get(tid, [])
            if not terms:
                # Fallback to direct tokenization if c-TF-IDF is empty
                all_tokens = []
                for t in theme_texts.get(tid, []):
                    all_tokens.extend(_concepts.tokenize(t))
                cnt = Counter(all_tokens)
                terms = [w for w, _ in cnt.most_common(5)]

            name = ", ".join(terms[:3]) if terms else ("Theme %s" % tid)

            # Activity per month: count of member mentions assigned in each month up to m_end
            month_counts = Counter()
            for cid in cl:
                for m in valid_concept_members[cid]:
                    month_counts[m["assigned_at"].strftime("%Y-%m")] += 1
            activity = dict(sorted(month_counts.items()))

            theme_rows.append({
                "theme_id": tid,
                "snapshot_as_of": m_end,
                "name": name,
                "description": "",
                "seeded": False,
                "build_id": bid,
                "labels": terms,
                "activity": json.dumps(activity, sort_keys=True),
            })

            for cid in cl:
                theme_member_rows.append({
                    "theme_id": tid,
                    "snapshot_as_of": m_end,
                    "concept_id": cid,
                    "event_id": None,
                    "build_id": bid,
                })

        prev_snapshot_themes = current_snapshot_themes

    with textstore.batch():
        textstore.append("themes", theme_rows)
        textstore.append("theme_members", theme_member_rows)

    return {
        "build_id": bid,
        "themes": len(set(r["theme_id"] for r in theme_rows)),
        "snapshots": len(seen_snapshots),
        "theme_members": len(theme_member_rows),
    }
