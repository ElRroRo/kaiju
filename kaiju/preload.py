"""Nightly precomputation of slow UI views into `<KAIJU_DATA>/preload/`.

Every precomputed file is a JSON envelope holding the exact response shape of
its route plus the store/profile/checkpoint stamp it was built from:

    {"version": 1, "kind": "...", "key": "...", "built_at": "...",
     "stamp": {...}, "payload": ...}

Rules:
- Rewound requests (`as_of` given) NEVER read from `preload/`; they compute
  live from the bitemporal store.
- Every live load validates the envelope's stamp against the current store
  files, declared profile, and (for day views) live Laya reader checkpoints.
  Any mismatch returns None so the server falls back seamlessly to live
  computation.
- Works 100% locally for every Kaiju user (zero cloud dependency) and also runs
  as the final CPU step of the off-laptop nightly pipeline.

    python -m kaiju.preload
    python -m kaiju.preload --only scan,calendar,entities,map,days,quarters --days 10

Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import json
import os
import re
import sys
import threading
import time

VERSION = 1
DEFAULT_DAYS = 10
DEFAULT_TOP_ENTITIES = 5
STAGES = ("scan", "calendar", "entities", "map", "days", "quarters")

_CP_CACHE_LOCK = threading.Lock()
_CP_CACHE = {}          # name -> (monotonic_ts, checkpoint_or_None)
_CP_TTL_S = 15.0

_SPARK_MEM_LOCK = threading.Lock()
_SPARK_MEM = {}         # path -> (mtime_ns, size, envelope_dict)


# ---- paths and stamps -------------------------------------------------------

def data_root():
    from . import read
    return os.environ.get("KAIJU_DATA") or read.ROOT


def root():
    return os.path.join(data_root(), "preload")


def _file_sig(path):
    try:
        st = os.stat(path)
        return [int(st.st_size), int(st.st_mtime_ns)]
    except OSError:
        return None


def _dir_sig(path, suffix=".parquet"):
    if not os.path.isdir(path):
        return [0, 0]
    n = newest = 0
    try:
        with os.scandir(path) as it:
            for e in it:
                if e.name.endswith(suffix):
                    n += 1
                    mt = e.stat().st_mtime_ns
                    if mt > newest:
                        newest = mt
    except OSError:
        return [0, 0]
    return [n, int(newest)]


def _tree_sig(path, suffix=".parquet"):
    if not os.path.isdir(path):
        return [0, 0]
    n = newest = 0
    for d, _dirs, files in os.walk(path):
        for f in files:
            if f.endswith(suffix):
                n += 1
                try:
                    mt = os.stat(os.path.join(d, f)).st_mtime_ns
                    if mt > newest:
                        newest = mt
                except OSError:
                    pass
    return [n, int(newest)]


def _safe_name(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(s).replace(":", "__"))


def _json_safe(obj):
    if isinstance(obj, tuple):
        return [_json_safe(x) for x in obj]
    if isinstance(obj, list):
        return [_json_safe(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    return obj


def _write_envelope(path, kind, stamp, payload, key=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    env = {
        "version": VERSION,
        "kind": kind,
        "key": key if key is not None else os.path.basename(path),
        "built_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "stamp": _json_safe(stamp),
        "payload": payload,
    }
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(env, f, separators=(",", ":"), default=str)
    os.replace(tmp, path)
    return path


def _read_envelope(path, kind, expected_stamp):
    try:
        with open(path, encoding="utf-8") as f:
            env = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(env, dict):
        return None
    if env.get("version") != VERSION or env.get("kind") != kind:
        return None
    if env.get("stamp") != _json_safe(expected_stamp):
        return None
    return env.get("payload")


def macro_stamp(day=None):
    base = data_root()
    return {
        "today": (day or _dt.date.today()).isoformat(),
        "catalog": _file_sig(os.path.join(base, "catalog.parquet")),
        "retired": _file_sig(os.path.join(base, "retired.parquet")),
    }


def profile_hash(prof=None):
    if prof is None:
        from . import profile
        try:
            prof = profile.load()
        except Exception:
            prof = {}
    raw = json.dumps(prof or {}, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def meta_sig():
    from . import canvas
    p = canvas.META_DB
    if not os.path.isabs(p):
        p = os.path.join(data_root(), p)
    return _file_sig(p)


def ff49_sig():
    base = data_root()
    return [
        _dir_sig(os.path.join(base, "obs_flat", "source=french")),
        _dir_sig(os.path.join(base, "obs_rev", "source=french")),
    ]


def _laya_file_meta(path):
    sig = _file_sig(path)
    if sig is None:
        return None, None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return sig, d.get("checkpoint")
    except (OSError, ValueError):
        return sig, None


def _live_checkpoint(name, fn):
    now = time.monotonic()
    with _CP_CACHE_LOCK:
        hit = _CP_CACHE.get(name)
        if hit is not None and now - hit[0] < _CP_TTL_S:
            return hit[1]
    try:
        cp = fn()
    except Exception:
        cp = None
    with _CP_CACHE_LOCK:
        _CP_CACHE[name] = (now, cp)
    return cp


def clear_checkpoint_cache():
    with _CP_CACHE_LOCK:
        _CP_CACHE.clear()


# ---- per-view stamps & paths ------------------------------------------------

def scan_stamp(q=0.10, limit=60, day=None, prof=None):
    return {
        "macro": macro_stamp(day),
        "q": round(float(q), 6),
        "limit": int(limit),
        "profile": profile_hash(prof),
    }


def _scan_path(q=0.10, limit=60, prof=None):
    ph = profile_hash(prof)
    qtag = ("%.4f" % float(q)).rstrip("0").rstrip(".")
    return os.path.join(root(), "scan_%s_q%s_l%d.json" % (ph, qtag, int(limit)))


def calendar_stamp(day=None):
    return macro_stamp(day)


def _calendar_path():
    return os.path.join(root(), "calendar.json")


def entity_stamp(node_id, day=None, prof=None):
    return {
        "macro": macro_stamp(day),
        "profile": profile_hash(prof),
        "meta": meta_sig(),
        "node_id": str(node_id),
    }


def _entity_path(node_id):
    return os.path.join(root(), "entity", _safe_name(node_id) + ".json")


def sparks_stamp(day=None):
    base = data_root()
    return {
        "macro": macro_stamp(day),
        "obs_flat": _tree_sig(os.path.join(base, "obs_flat")),
        "obs_rev": _tree_sig(os.path.join(base, "obs_rev")),
    }


def _sparks_path():
    return os.path.join(root(), "sparks.json")


def map_stamp():
    base = data_root()
    return {
        "meta": meta_sig(),
        "catalog": _file_sig(os.path.join(base, "catalog.parquet")),
        "retired": _file_sig(os.path.join(base, "retired.parquet")),
        "entities": _dir_sig(os.path.join(base, "text", "entities")),
    }


def _map_path():
    return os.path.join(root(), "map.json")


def daygraph_stamp(day):
    from . import answer, companies, laya8k, smallgroup, store
    d = answer._date(day)
    l8_sig, l8_cp = _laya_file_meta(laya8k._path(d))
    sg_sig, sg_cp = _laya_file_meta(smallgroup._path(d))
    return {
        "day": d.isoformat(),
        "answer": _json_safe(answer._stamp()),
        "laya8k_key": laya8k.KEY,
        "laya8k_file": l8_sig,
        "laya8k_cp": l8_cp,
        "smallgroup_key": smallgroup.KEY,
        "smallgroup_file": sg_sig,
        "smallgroup_cp": sg_cp,
        "meta": meta_sig(),
        "companies": _dir_sig(companies.root()),
        "finviz_screener": _dir_sig(os.path.join(store.ROOT, "companies", "finviz")),   # the screener's folder
        "ff49": ff49_sig(),
    }


def _daygraph_path(day):
    from . import answer
    d = answer._date(day)
    return os.path.join(root(), "daygraph", "%s.json" % d.isoformat())


def quarter_industry_stamp(q, lo, end, as_of_iso, sics):
    from . import moves
    sics_hash = hashlib.sha1(",".join(sorted(set(map(str, sics)))).encode("utf-8")).hexdigest()[:12]
    return {
        "q": str(q),
        "lo": lo.isoformat() if hasattr(lo, "isoformat") else str(lo),
        "end": end.isoformat() if hasattr(end, "isoformat") else str(end),
        "as_of": str(as_of_iso),
        "sics": sics_hash,
        "market": _json_safe(moves.market_stamp(data_root())),
        "ff49": ff49_sig(),
    }


def _quarter_industry_path(q):
    return os.path.join(root(), "quarter_industry", "%s.json" % _safe_name(q))


# ---- fast server loaders ----------------------------------------------------

def load_scan(q=0.10, limit=60):
    return _read_envelope(_scan_path(q=q, limit=limit), "scan", scan_stamp(q=q, limit=limit))


def load_calendar():
    return _read_envelope(_calendar_path(), "calendar", calendar_stamp())


def load_entity(node_id):
    return _read_envelope(_entity_path(node_id), "entity", entity_stamp(node_id))


def load_map():
    return _read_envelope(_map_path(), "map", map_stamp())


def load_sparks_checked(ids):
    """Return `(found_dict, missing_ids)` from `sparks.json` when its stamp matches.

    Series that were checked at preload time and had no observations are NOT
    reported as missing, avoiding a pointless DuckDB scan for empty series.
    """
    p = _sparks_path()
    try:
        st = os.stat(p)
        f_key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}, list(ids)
    with _SPARK_MEM_LOCK:
        hit = _SPARK_MEM.get(p)
    if hit is not None and hit[0] == f_key:
        env = hit[1]
    else:
        try:
            with open(p, encoding="utf-8") as f:
                env = json.load(f)
        except (OSError, ValueError):
            return {}, list(ids)
        with _SPARK_MEM_LOCK:
            if len(_SPARK_MEM) >= 8:
                _SPARK_MEM.clear()
            _SPARK_MEM[p] = (f_key, env)
    if not isinstance(env, dict) or env.get("version") != VERSION or env.get("kind") != "sparks":
        return {}, list(ids)
    if env.get("stamp") != _json_safe(sparks_stamp()):
        return {}, list(ids)
    payload = env.get("payload") or {}
    if isinstance(payload, dict) and "series" in payload and "checked" in payload:
        series = payload["series"] or {}
        checked = set(payload["checked"] or ())
    else:
        series = payload
        checked = {int(k) for k in series}
    found = {int(i): series[str(i)] for i in ids if str(i) in series}
    missing = [i for i in ids if int(i) not in checked]
    return found, missing


def load_sparks(ids):
    """Return `{int(id): vals}` for all preloaded IDs found in `sparks.json` when its stamp matches."""
    return load_sparks_checked(ids)[0]


def load_daygraph(day, check_live_checkpoint=True):
    stamp = daygraph_stamp(day)
    payload = _read_envelope(_daygraph_path(day), "daygraph", stamp)
    if payload is None:
        return None
    if check_live_checkpoint:
        from . import laya8k, smallgroup
        live_l8 = _live_checkpoint("laya8k", laya8k.checkpoint)
        if live_l8 is not None and stamp.get("laya8k_cp") != live_l8:
            return None
        live_sg = _live_checkpoint("smallgroup", smallgroup.checkpoint)
        if live_sg is not None and stamp.get("smallgroup_cp") is not None and stamp.get("smallgroup_cp") != live_sg:
            return None
        unread = payload.get("unread")
        if unread is None:          # built before the day said which reader left it unread
            unread = ["8k", "smallgroup"] if payload.get("read_note") else []
        if ("8k" in unread and live_l8 is not None) or ("smallgroup" in unread and live_sg is not None):
            return None         # read in part while that reader could not run; it can now (the reviewer's plan, section 4)
    return payload


def load_quarter_industry(q, lo, end, as_of_iso, sics):
    return _read_envelope(
        _quarter_industry_path(q),
        "quarter_industry",
        quarter_industry_stamp(q, lo, end, as_of_iso, sics),
    )


# ---- target selection -------------------------------------------------------

def default_entity():
    """Default entity code opened by `static/v1/entity.html` (e.g. `'country:USA'`)."""
    from . import paths
    html = os.path.join(paths.static(), "v1", "entity.html")
    code = "USA"
    try:
        m = re.search(r'LQ\.get\("e"\)\s*\|\|\s*"([^"]+)"', open(html, encoding="utf-8").read())
        if m:
            code = m.group(1)
    except OSError:
        pass
    return code if ":" in code else "country:%s" % code


def entity_targets(top_n=DEFAULT_TOP_ENTITIES):
    """First `top_n` entities in the exact order shown by `static/v1/entity.html`
    (`entity.listing(limit=300)` grouped by `node_type`), plus the page's default
    entity (e.g. `country:USA`) and any countries declared in the owner's `profile`."""
    from . import entity, profile
    by_type = {}
    for row in entity.listing(limit=300):
        by_type.setdefault(row["node_type"], []).append(row)
    ordered = [r["node_id"] for rows in by_type.values() for r in rows]
    all_present = set(ordered)
    targets = list(ordered[:top_n])
    default_nid = default_entity()
    if default_nid not in targets and default_nid in all_present:
        targets.append(default_nid)
    try:
        prof = profile.load() or {}
    except Exception:
        prof = {}
    for code in prof.get("countries") or []:
        nid = code if ":" in str(code) else "country:%s" % str(code).upper()
        if nid not in targets:
            targets.append(nid)
    return targets


def recent_trading_days(n_days=DEFAULT_DAYS, end_day=None):
    """Last `n_days` US trading days with covered US text, newest first."""
    from . import bursts, capture, coverage, dayreader
    d = end_day or capture.today_new_york()
    while not bursts.is_trading_day(d):
        d -= _dt.timedelta(days=1)
    out = []
    # Walk back up to 3*n_days + 20 trading days to skip any uncovered day cleanly.
    cur = d
    for _ in range(max(n_days * 3 + 20, 40)):
        if len(out) >= n_days:
            break
        if coverage.refuse(cur) is None:
            out.append(cur)
        cur = dayreader.before(cur, 1)
    return out


# ---- builders ---------------------------------------------------------------

def build_scan(q=0.10, limit=60, include_default=True):
    from . import anomaly, profile
    day = _dt.date.today()
    cur_prof = profile.load() or {}
    out = anomaly.scan(as_of=None, q=q, limit=limit)
    _write_envelope(_scan_path(q=q, limit=limit, prof=cur_prof), "scan",
                    scan_stamp(q=q, limit=limit, day=day, prof=cur_prof), out)
    built = [profile_hash(cur_prof)]
    if include_default and cur_prof:
        # Also keep a scan for an empty profile so switching focus off is instant too.
        orig = profile.load
        profile.load = lambda: {}
        try:
            out0 = anomaly.scan(as_of=None, q=q, limit=limit)
        finally:
            profile.load = orig
        _write_envelope(_scan_path(q=q, limit=limit, prof={}), "scan",
                        scan_stamp(q=q, limit=limit, day=day, prof={}), out0)
        built.append(profile_hash({}))
    return out, {"profiles": built, "tiles": len(out.get("tiles") or [])}


def build_calendar():
    from . import calendar, read
    day = _dt.date.today()
    cat = read.catalog(limit=100000)
    out = calendar.overdue(as_of=day, catalogue=cat, limit=100000)
    _write_envelope(_calendar_path(), "calendar", calendar_stamp(day), out)
    return out, {"overdue": out.get("total_overdue", 0), "checked": out.get("checked", 0)}


def build_entities(scan=None, targets=None, top_n=DEFAULT_TOP_ENTITIES):
    from . import entity, profile, viz
    day = _dt.date.today()
    cur_prof = profile.load() or {}
    if scan is None:
        scan = load_scan()
    if scan is None:
        scan, _ = build_scan(include_default=False)
    node_ids = list(targets) if targets is not None else entity_targets(top_n=top_n)
    spark_ids = set()
    for t in (scan.get("tiles") or []):
        if t.get("series_id") is not None:
            spark_ids.add(int(t["series_id"]))
    built = []
    for nid in node_ids:
        d = entity.dossier(nid, as_of=None, scan=scan)
        if not d:
            continue
        _write_envelope(_entity_path(nid), "entity", entity_stamp(nid, day=day, prof=cur_prof), d)
        built.append(nid)
        for s in d.get("series") or []:
            if s.get("series_id") is not None:
                spark_ids.add(int(s["series_id"]))
    sparks = {}
    if spark_ids:
        checked = sorted(spark_ids)
        sparks = viz.spark(checked, as_of=None)
        _write_envelope(_sparks_path(), "sparks", sparks_stamp(day), {"series": sparks, "checked": checked})
    return {"entities": built, "sparks": len(sparks)}


def build_map():
    from . import wholemap
    out = wholemap.public()
    _write_envelope(_map_path(), "map", map_stamp(), out)
    return {"industries": len(out.get("industries") or []), "edges": len(out.get("edges") or [])}


def build_daygraph(day, with_stories=True, fetch=False):
    from . import answer, daygraph, dayreader, ff49, moves, stories
    d = answer._date(day)
    found = answer.cached(d, as_of=None, top=20, include_moves=False)
    reader = dayreader.cached(d, as_of=None, fetch=fetch)
    got = dayreader.lines(d, as_of=None, fetch=fetch, found=found, reader=reader)
    mv = moves.moves(d, as_of=None, top=5000)
    later = ff49.day(d)
    view = daygraph.day_view(d, got, [daygraph.line_view(x) for x in got["lines"]], mv, later=later)
    view["mentions"] = [dict(daygraph.line_view(x), why=((x.get("members") or [{}])[0]).get("why"))
                        for x in got.get("mentions") or []]
    _write_envelope(_daygraph_path(d), "daygraph", daygraph_stamp(d), view)
    stories_built = False
    if with_stories:
        phrases = stories.pick_phrases(view.get("wording") or [])
        if phrases:
            as_of_utc = _dt.datetime.now(_dt.timezone.utc)
            spath = stories._key(d, phrases, as_of_utc)
            if not os.path.exists(spath):
                out = stories.build(d, phrases, as_of_utc)
                os.makedirs(stories.root(), exist_ok=True)
                tmp = "%s.%d.%d.tmp" % (spath, os.getpid(), threading.get_ident())
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(out, f, separators=(",", ":"))
                os.replace(tmp, spath)
                stories_built = True
    return {"day": d.isoformat(), "lines": len(got.get("lines") or []), "stories_built": stories_built}


def build_days(n_days=DEFAULT_DAYS, with_stories=True, fetch=False, log=print):
    from . import readers
    with readers.session_scope(drain_s=0):         # one reader for all the days, stopped when the last is built
        return _build_days(n_days, with_stories, fetch, log)


def _build_days(n_days, with_stories, fetch, log):
    days = recent_trading_days(n_days=n_days)
    done, failed = [], []
    for d in days:
        t0 = time.perf_counter()
        try:
            info = build_daygraph(d, with_stories=with_stories, fetch=fetch)
            done.append(info)
            if log:
                log("  day %s: %d lines, stories=%s (%.1fs)"
                    % (d.isoformat(), info["lines"], info["stories_built"], time.perf_counter() - t0))
        except Exception as e:
            failed.append("%s: %s" % (d.isoformat(), str(e)[:120]))
            if log:
                log("  day %s: FAILED %s" % (d.isoformat(), str(e)[:120]))
    return {"days": len(done), "failed": failed}


def build_quarters():
    from . import capture, quarter
    today = capture.today_new_york()
    cur_q = "%dQ%d" % (today.year, (today.month - 1) // 3 + 1)
    prev_q = quarter.shift(cur_q, -1)
    built = []
    for q in (cur_q, prev_q):
        snap = quarter.load(q, allow_open_stale=True)
        if snap is None:
            continue
        lo = _dt.date.fromisoformat(snap["from"])
        end = _dt.date.fromisoformat(snap["to"])
        sics = tuple(sorted(set(str(m.get("sic3")) for st in snap.get("stories") or [] for m in st.get("members") or [])))
        ind = quarter.period_industry(lo, end, _dt.datetime.fromisoformat(snap["as_of"]), sics, later=True)
        _write_envelope(
            _quarter_industry_path(q),
            "quarter_industry",
            quarter_industry_stamp(q, lo, end, snap["as_of"], sics),
            ind,
        )
        built.append(q)
    return {"quarters": built}


def run(only=None, n_days=DEFAULT_DAYS, with_stories=True, fetch=False, verbose=True):
    """Run all (or selected) preload stages. One stage failing never stops the rest."""
    want = [s for s in STAGES if not only or s in only]
    log = (lambda m: print(m, flush=True)) if verbose else None
    started = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    report = {"started": started, "stages": {}, "failed": []}
    scan_obj = None

    def step(name, fn):
        t0 = time.perf_counter()
        if log:
            log("preload %s..." % name)
        try:
            res = fn()
            report["stages"][name] = dict(res, seconds=round(time.perf_counter() - t0, 2))
            if log:
                log("preload %s done (%.2fs): %s" % (name, time.perf_counter() - t0, res))
        except Exception as e:
            report["stages"][name] = {"error": str(e)[:200], "seconds": round(time.perf_counter() - t0, 2)}
            report["failed"].append("%s: %s" % (name, str(e)[:200]))
            if log:
                log("preload %s FAILED: %s" % (name, str(e)[:200]))

    if "scan" in want:
        def _do_scan():
            nonlocal scan_obj
            scan_obj, info = build_scan()
            return info
        step("scan", _do_scan)
    if "calendar" in want:
        step("calendar", lambda: build_calendar()[1])
    if "entities" in want:
        step("entities", lambda: build_entities(scan=scan_obj))
    if "map" in want:
        step("map", build_map)
    if "days" in want:
        step("days", lambda: build_days(n_days=n_days, with_stories=with_stories, fetch=fetch, log=log))
    if "quarters" in want:
        step("quarters", build_quarters)

    report["finished"] = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    report["ok"] = not report["failed"]
    try:
        os.makedirs(root(), exist_ok=True)
        mp = os.path.join(root(), "manifest.json")
        tmp = "%s.%d.tmp" % (mp, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, default=str)
        os.replace(tmp, mp)
    except OSError:
        pass
    return report


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        return 0
    only = None
    if "--only" in argv:
        only = [s.strip() for s in argv[argv.index("--only") + 1].split(",") if s.strip()]
        bad = [s for s in only if s not in STAGES]
        if bad:
            print("unknown preload stage(s): %s (valid: %s)" % (", ".join(bad), ", ".join(STAGES)))
            return 2
    n_days = DEFAULT_DAYS
    if "--days" in argv:
        n_days = max(0, int(argv[argv.index("--days") + 1]))
    with_stories = "--no-stories" not in argv
    fetch = "--fetch" in argv
    verbose = "--quiet" not in argv
    rep = run(only=only, n_days=n_days, with_stories=with_stories, fetch=fetch, verbose=verbose)
    if "--json" in argv:
        print(json.dumps(rep, indent=1, default=str))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
