"""Build the entity spine from stored filings and relink documents and mentions (#47, plan 4.7).

    python tools/link_entities.py headers [--dry-run]       header-only entity rows for missing SEC CIKs (no network)
    python tools/link_entities.py fetch                     SEC submissions for CIKs lacking full sec_edgar rows (resumable)
    python tools/link_entities.py lei                       companies from the LEIs infofin / xbrl_org carry
    python tools/link_entities.py subsidiaries [--from-duckdb PATH]  export ring-1 subsidiaries from the subsidiaries_db setting (read-only)
    python tools/link_entities.py link [--dry-run] [--sources s1,s2] [--chunk 25000] [--samples-dir DIR] [--no-compact]

Linking streams one source at a time in chunks (memory well under 3 GB) and
writes a NEWER row per changed document and mention (the views take the newest
row per id); nothing is ever deleted. Back up ~/kaiju-data/text first.

Pure ASCII by project convention.
"""

import collections
import concurrent.futures as cf
import contextlib
import csv
import gc
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kaiju import namelink, spine, textstore  # noqa: E402

SEC_SOURCES = ("sec_8k", "sec_periodic")
LEI_SOURCES = {"infofin": ("issuer", None), "xbrl_org": ("entity_name", "country")}
ALL_SOURCES = (
    "sec_8k", "sec_periodic", "infofin", "xbrl_org",
    "openfda", "clinicaltrials", "doj_press", "federal_register",
    "govinfo", "congress", "courtlistener", "usitc_hts",
)


def store_ciks(con):
    return sorted({r[0] for r in con.execute(
        "SELECT DISTINCT json_extract_string(meta, '$.cik') FROM docs WHERE source IN ('sec_8k', 'sec_periodic')"
    ).fetchall() if r[0]})


def known_entities(con):
    try:
        return {r[0] for r in con.execute("SELECT DISTINCT entity_id FROM raw_entities").fetchall()}
    except Exception:
        return set()


def known_full_sec_entities(con):
    """CIKs that already have a full data.sec.gov submissions row (not header-only)."""
    try:
        return {r[0] for r in con.execute(
            "SELECT DISTINCT entity_id FROM raw_entities WHERE source = 'sec_edgar'"
        ).fetchall()}
    except Exception:
        return set()


def build_header_entities(dry_run=False):
    """Create entity rows (`source='sec_header'`) from stored SEC 8-K and
    periodic headers for CIKs with no entity row yet. Zero network."""
    con = textstore.view(events=False)
    have = known_entities(con)
    rows = spine.sec_header_entity_rows(con, known_ids=have)
    print("missing SEC CIKs built from stored headers:", len(rows), flush=True)
    if not dry_run and rows:
        for i in range(0, len(rows), 5000):
            spine.save(rows[i:i + 5000])
    return {"created": len(rows), "dry_run": dry_run}


def fetch(workers=8, batch=500):
    from kaiju import net
    net.HOST_SPACING.setdefault("data.sec.gov", 0.125)     # 8/s, under SEC's 10/s
    con = textstore.view(events=False)
    have = known_full_sec_entities(con)
    todo = [c for c in store_ciks(con) if "cik:%s" % int(c) not in have]
    print("CIKs to fetch:", len(todo), flush=True)
    rows, failed, done = [], [], 0
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(spine.fetch_submissions, int(c)): c for c in todo}
        for fut in cf.as_completed(futs):
            # pop, so a finished submissions record (MBs for a large filer) is not
            # kept to the end: 24,007 of them held 5.9 GB on 2026-11-05.
            c = futs.pop(fut)
            try:
                rows.append(spine.company_from_submissions(fut.result()))
            except Exception as e:
                failed.append((c, str(e)[:100]))
            done += 1
            if len(rows) >= batch:
                spine.save(rows)
                rows = []
            if done % 2000 == 0:
                print("fetched", done, "of", len(todo), "failed", len(failed), flush=True)
    if rows:
        spine.save(rows)
    print("done", done, "failed", len(failed), failed[:5], flush=True)
    return {"fetched": done - len(failed), "failed": len(failed)}


def lei_rows():
    """One entity per LEI seen on infofin / xbrl_org rows: the latest name, the stated country."""
    con = textstore.view(events=False)
    have = known_entities(con)
    out = {}
    for src, (name_key, country_key) in LEI_SOURCES.items():
        q = ("SELECT json_extract_string(meta, '$.lei'), json_extract_string(meta, '$.%s'), %s, published_at "
             "FROM docs WHERE source = ? AND json_extract_string(meta, '$.lei') IS NOT NULL ORDER BY published_at"
             % (name_key, ("json_extract_string(meta, '$.%s')" % country_key) if country_key else "'FR'"))
        for lei, name, country, _ in con.execute(q, [src]).fetchall():
            lei = (lei or "").strip().upper()
            if len(lei) != 20 or ("lei:" + lei) in have:
                continue
            out[lei] = {"entity_id": "lei:" + lei, "kind": "company", "name": name, "aliases": [name] if name else [],
                        "cik": None, "lei": lei, "tickers": [], "exchanges": [], "sic": None, "sector": None,
                        "state_of_incorporation": None, "country": (country or None), "addresses": "[]",
                        "source": src}
    return list(out.values())


def export_subsidiaries(duckdb_path=None):
    """Export declared ring-1 subsidiaries from an unlocked local DuckDB (the `subsidiaries_db` setting,
    read-only) into `<KAIJU_DATA>/text/subsidiaries.json`."""
    from kaiju import settings as _settings
    src = duckdb_path or _settings.subsidiaries_db()
    if not src:
        print("subsidiaries: no subsidiaries_db set, nothing written", flush=True)
        return {"count": 0, "path": None}
    rows = spine.load_subsidiaries(src)
    dst = os.path.join(textstore.root(), "subsidiaries.json")
    if not rows:                        # the database is locked or empty: an earlier export must survive
        print("subsidiaries: none read from %s, nothing written" % src, flush=True)
        return {"count": 0, "path": None}
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as f:
        json.dump({"source": src, "rows": rows}, f, indent=2)
    print("subsidiaries exported:", len(rows), "->", dst, flush=True)
    return {"count": len(rows), "path": dst}


def _clean_cell(val, limit=300):
    s = " ".join(str(val or "").split())
    return s[:limit]


def _context_for(source, meta):
    if source == "openfda":
        return "firm=%s | state=%s | country=%s | %s" % (
            meta.get("firm") or "", meta.get("state") or "", meta.get("country") or "",
            (meta.get("summary") or "")[:180],
        )
    if source == "clinicaltrials":
        return "sponsor=%s | class=%s | %s" % (
            meta.get("sponsor") or "", meta.get("sponsor_class") or "",
            ", ".join(meta.get("conditions") or [])[:160],
        )
    if source == "doj_press":
        return "components=%s | %s" % (", ".join(meta.get("components") or [])[:80], (meta.get("teaser") or "")[:200])
    if source == "federal_register":
        return "agencies=%s | %s" % (", ".join(meta.get("agencies") or [])[:80], (meta.get("abstract") or "")[:200])
    if source == "courtlistener":
        return "court=%s" % (meta.get("court") or "")
    return ""


def _reservoir_add(buf, seen_n, item, k, rng):
    """Uniformly sample `k` items from a stream in O(k) memory (Algorithm R)."""
    if len(buf) < k:
        buf.append(item)
    else:
        j = rng.randrange(seen_n)
        if j < k:
            buf[j] = item


def _write_samples(samples_dir, source, rows):
    os.makedirs(samples_dir, exist_ok=True)
    path = os.path.join(samples_dir, "%s.tsv" % source)
    cols = ["source", "doc_id", "published_at", "rule", "entity_id", "entity_name",
            "entity_sic", "matched_span", "title", "context", "label"]
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(cols)
        for r in rows:
            w.writerow([_clean_cell(r.get(c, "")) for c in cols])
    return path


def _has_company(eids):
    return any(e and not e.startswith("inst:") for e in (eids or ()))


def _has_inst(eids):
    return any(e and e.startswith("inst:") for e in (eids or ()))


def relink(dry_run=False, sources=None, chunk=25000, samples_dir=None, sample_n=100,
           seed=42, compact=True, index=None):
    """Stream through the text store one source at a time, relink documents
    and mentions using `namelink.link_document`, and append newer rows in
    chunks. Nothing is ever deleted; peak memory stays well under 3 GB."""
    t0 = time.time()
    con = textstore.view(events=False)
    try:
        con.execute("SET memory_limit='1200MB'")
        con.execute("SET preserve_insertion_order=false")
        con.execute("SET threads=4")
    except Exception:
        pass
    idx = index if index is not None else spine.load_index()
    cols_d = [c[0] for c in con.execute("DESCRIBE raw_documents").fetchall()]
    cols_m = [c[0] for c in con.execute("DESCRIBE raw_mentions").fetchall()]
    raw_d = set(cols_d)
    raw_m = set(cols_m)

    present = {r[0] for r in con.execute("SELECT DISTINCT source FROM raw_documents").fetchall()}
    target_sources = [s for s in (sources or ALL_SOURCES) if s in present]
    report = {}
    total_docs_written = 0
    total_mentions_written = 0

    # Push `WHERE source = ?` BEFORE QUALIFY so DuckDB prunes row groups and
    # only hashes one source at a time instead of all 3.5M docs per source.
    src_docs_sql = "SELECT * FROM raw_documents WHERE source = ? QUALIFY %s" % textstore.DOC_LATEST
    src_mentions_sql = "SELECT * FROM raw_mentions WHERE source = ? QUALIFY %s" % textstore.MENTION_LATEST

    for src in target_sources:
        ts = time.time()
        rng = random.Random("%s:%s" % (seed, src))
        sample_buf = []
        sample_seen = 0
        by_rule = collections.Counter()
        reasons = collections.Counter()
        before_any = before_co = before_inst = 0
        after_any = after_co = after_inst = 0
        total = 0
        docs_changed = 0
        mentions_changed = 0
        doc_updates = {}

        # Fast path for SEC filings (1.9M rows): already-linked CIK docs stay
        # unchanged; stream only unlinked docs and count the linked baseline.
        if src in SEC_SOURCES:
            linked_n = con.execute(
                "SELECT count(*) FROM (%s) WHERE entity_ids IS NOT NULL AND len(entity_ids) > 0" % src_docs_sql,
                [src],
            ).fetchone()[0]
            total += linked_n
            before_any += linked_n
            before_co += linked_n
            after_any += linked_n
            after_co += linked_n
            by_rule["cik_existing"] += linked_n
            q_docs = "SELECT * FROM (%s) WHERE entity_ids IS NULL OR len(entity_ids) = 0" % src_docs_sql
        else:
            q_docs = src_docs_sql

        cur = con.execute(q_docs, [src])
        fixed_buf = []
        while True:
            batch = cur.fetchmany(chunk)
            if not batch:
                break
            for t in batch:
                total += 1
                d = dict(zip(cols_d, t))
                old_eids = list(d.get("entity_ids") or [])
                if old_eids:
                    before_any += 1
                if _has_company(old_eids):
                    before_co += 1
                if _has_inst(old_eids):
                    before_inst += 1

                meta = json.loads(d.get("meta") or "{}")
                res = namelink.link_document(src, d.get("title"), meta, idx, kind=d.get("kind"), when=d.get("published_at"))
                new_eids = res["entity_ids"]
                reasons.update(res["reasons"])
                for eid, rule, span in res["links"]:
                    by_rule[rule] += 1
                    if samples_dir and not eid.startswith("inst:"):
                        sample_seen += 1
                        ent_row = idx.rows.get(eid) or {}
                        _reservoir_add(sample_buf, sample_seen, {
                            "source": src,
                            "doc_id": d["doc_id"],
                            "published_at": str(d.get("published_at") or ""),
                            "rule": rule,
                            "entity_id": eid,
                            "entity_name": ent_row.get("name") or "",
                            "entity_sic": ent_row.get("sic") or "",
                            "matched_span": span,
                            "title": d.get("title") or "",
                            "context": _context_for(src, meta),
                            "label": "",
                        }, sample_n, rng)

                if new_eids:
                    after_any += 1
                if _has_company(new_eids):
                    after_co += 1
                if _has_inst(new_eids):
                    after_inst += 1

                meta_changed = bool(res["meta_updates"])
                if new_eids != old_eids or meta_changed:
                    docs_changed += 1
                    doc_updates[d["doc_id"]] = (res["primary_entity_id"], new_eids)
                    if not dry_run:
                        new_meta = dict(meta, **res["meta_updates"]) if meta_changed else meta
                        row = dict(d, entity_ids=new_eids, meta=json.dumps(new_meta, sort_keys=True), recorded_at=None)
                        fixed_buf.append({k: v for k, v in row.items() if k in raw_d})
                        if len(fixed_buf) >= chunk:
                            textstore.append("documents", fixed_buf)
                            total_docs_written += len(fixed_buf)
                            fixed_buf = []
        if fixed_buf:
            textstore.append("documents", fixed_buf)
            total_docs_written += len(fixed_buf)
            fixed_buf = []

        # Stream mentions for this source in one pass to update changed docs.
        if doc_updates:
            mcur = con.execute(src_mentions_sql, [src])
            m_buf = []
            while True:
                mbatch = mcur.fetchmany(chunk)
                if not mbatch:
                    break
                for t in mbatch:
                    m = dict(zip(cols_m, t))
                    upd = doc_updates.get(m["doc_id"])
                    if upd is None:
                        continue
                    prim, new_eids = upd
                    old_eid = m.get("entity_id")
                    old_ents = list(m.get("entities") or [])
                    # the first entity of a mention follows its document; a refused link must not survive here
                    new_eid = prim if prim is not None else (old_eid if old_eid in new_eids else None)
                    if new_eid == old_eid and new_eids == old_ents:
                        continue
                    mentions_changed += 1
                    if not dry_run:
                        mrow = dict(m, entity_id=new_eid, entities=new_eids or None, recorded_at=None)
                        m_buf.append({k: v for k, v in mrow.items() if k in raw_m})
                        if len(m_buf) >= chunk:
                            textstore.append("mentions", m_buf)
                            total_mentions_written += len(m_buf)
                            m_buf = []
            if m_buf:
                textstore.append("mentions", m_buf)
                total_mentions_written += len(m_buf)
                m_buf = []

        # Also sample newly linked SEC docs if samples_dir requested and sample_buf empty
        sample_path = None
        if samples_dir and sample_buf:
            sample_path = _write_samples(samples_dir, src, sample_buf)

        doc_updates.clear()
        gc.collect()
        elapsed_s = round(time.time() - ts, 2)
        report[src] = {
            "total": total,
            "before_any": before_any, "before_company": before_co, "before_inst": before_inst,
            "after_any": after_any, "after_company": after_co, "after_inst": after_inst,
            "docs_changed": docs_changed, "mentions_changed": mentions_changed,
            "by_rule": dict(by_rule.most_common()),
            "reasons": dict(reasons.most_common()),
            "sample_n": len(sample_buf),
            "sample_path": sample_path,
            "seconds": elapsed_s,
        }
        pct_b = (100.0 * before_co / total) if total else 0.0
        pct_a = (100.0 * after_co / total) if total else 0.0
        pct_any = (100.0 * after_any / total) if total else 0.0
        print(
            "[%s] n=%d | company: %.2f%% -> %.2f%% | any: %.2f%% | changed docs=%d mentions=%d | %.1fs"
            % (src, total, pct_b, pct_a, pct_any, docs_changed, mentions_changed, elapsed_s),
            flush=True,
        )

    # Release DuckDB buffer pool and the in-memory index before PyArrow compaction
    # so peak RSS stays well under 3 GB even on a 3.5M-document store.
    textstore.done(con)       # and its read lock
    del idx
    gc.collect()

    if not dry_run and compact and (total_docs_written or total_mentions_written):
        with textstore.writer_lock():
            if total_docs_written:
                textstore.compact("documents")
                gc.collect()
            if total_mentions_written:
                textstore.compact("mentions")
                gc.collect()

    try:
        import resource                         # not on Windows
        peak_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)
    except ImportError:
        peak_mb = None
    total_s = round(time.time() - t0, 2)
    print("relink done: %.1fs, peak_rss=%s MB, dry_run=%s" % (total_s, peak_mb, dry_run), flush=True)
    return {
        "dry_run": dry_run,
        "seconds": total_s,
        "peak_rss_mb": peak_mb,
        "docs_written": total_docs_written,
        "mentions_written": total_mentions_written,
        "sources": report,
    }


# Keep legacy `link()` entrypoint alias.
link = relink


def _arg_val(argv, flag, default=None):
    for i, a in enumerate(argv):
        if a == flag and i + 1 < len(argv):
            return argv[i + 1]
    return default


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    dry = "--dry-run" in argv
    if cmd == "headers":
        print(json.dumps(build_header_entities(dry_run=dry), indent=2))
    elif cmd == "fetch":
        print(fetch())
    elif cmd == "lei":
        rows = lei_rows()
        if rows and not dry:
            spine.save(rows)
        print("LEI companies saved:", len(rows))
    elif cmd == "subsidiaries":
        print(json.dumps(export_subsidiaries(_arg_val(argv, "--from-duckdb")), indent=2))
    elif cmd in ("link", "relink"):
        src_arg = _arg_val(argv, "--sources")
        sources = [s.strip() for s in src_arg.split(",") if s.strip()] if src_arg else None
        chunk = int(_arg_val(argv, "--chunk", "25000"))
        samples_dir = _arg_val(argv, "--samples-dir")
        sample_n = int(_arg_val(argv, "--sample-n", "100"))
        seed = int(_arg_val(argv, "--seed", "42"))
        # the nightly capture waits for this: it must not read a half-relinked store, nor write between our read and write
        with (contextlib.nullcontext() if dry else textstore.writer_lock()):
            res = relink(
                dry_run=dry, sources=sources, chunk=chunk,
                samples_dir=samples_dir, sample_n=sample_n, seed=seed,
                compact="--no-compact" not in argv,
            )
        print(json.dumps(res, indent=2))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
