"""The daily text capture, beside the 19:00 snapshot.

`python -m kaiju.capture` runs every capture job for each day since its last
success (up to `CATCH_UP_DAYS` back), so a laptop that was off on Tuesday
catches Tuesday up on Wednesday. Next-morning freshness is the owner's
decision; nothing here runs all day.

**A day is never silently skipped.** Each job records, per day, `ok` with
counts, `skipped` with the reason (a switched-off source, a missing contact
setting), or `failed` with the error, in `text/capture_state.json`, and the run
prints a coverage line per job. A switched-off source is reported as skipped,
the same way the snapshot reports it.

Jobs today:

- `sec_8k`: every 8-K and 8-K/A EDGAR indexed that day, each fetched as its
  complete submission (exhibits included) and ingested (rule mentions by item).
  SEC requires a declared contact, so without `contact` in kaiju.local.json
  the job is skipped and says so.
- `fed_text`: new FOMC statements and minutes (calendar), Beige Book parts
  (index) and speeches (feed) not yet in the store.

Sources whose history is permanent at the publisher (GDELT's 15-minute files,
the EDGAR archive) are NOT mirrored here; they are read when needed, by the
owner's rule "if you can get the same result without downloading, just do
that".

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import re
import os
import subprocess
import sys
import time
import traceback

from . import scope, settings, textstore, transient

CATCH_UP_DAYS = 14

# Per-job time budget, in seconds. One slow job (10-K/10-Q on a deadline day is
# thousands of filings) must not push the run past the next day's. A job that
# reaches its budget stops cleanly, keeps what it stored, leaves the day queued
# and carries on next night (stored filings are skipped as already known).
DEFAULT_JOB_BUDGET_SECONDS = 20 * 60
JOB_BUDGET_SECONDS = {"sec_periodic": 30 * 60, "sec_8k": 30 * 60}
_deadline = None               # monotonic time the running job must stop at


def budget_exceeded():
    """True once the running job has used its time budget (jobs poll this)."""
    return _deadline is not None and time.monotonic() > _deadline
BEIGE_BOOK_DAYS = 120          # a daily run looks at editions this recent only
JOBS = ("sec_8k", "concept_queue", "fed_text", "federal_register")
SOURCE_OF = {"sec_8k": "sec_edgar", "concept_queue": "sec_edgar", "fed_text": "fed_text", "federal_register": "federal_register"}

RCLONE = "rclone"

# Hook for nightly extraction and embedding.
# Extraction and embedding are NOT run nightly yet, because the student does not exist.
# Format-v2 student distillation protocol ( decision 6, goal-concept-map-8k.md
# items 2 and 9): student will be trained on Haiku labels after the Opus gold gate passes.
# Once trained and deployed, EXTRACT will be a callable taking (queue_path, day) to extract
# mentions and run embedding.
EXTRACT = None


def queue_dir_8k():
    base = os.environ.get("KAIJU_DATA") or os.path.expanduser(os.path.join("~", "kaiju-data"))
    return os.path.join(base, "concept-map", "queue", "8k")


def _state_path():
    return os.path.join(textstore.root(), "capture_state.json")


def load_state():
    try:
        with open(_state_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(textstore.root(), exist_ok=True)
    tmp = _state_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, _state_path())


def today_new_york(now=None):
    """The date in New York: a US source's day is over only when New York's is.

    The local machine's own date ran ahead of it: at 01:43 at UTC+3 on 4 November
    the run treated 3 November as finished while it was 18:43 there, and SEC's
    daily index for that day did not exist yet (HTTP 403, 2026-11-04).
    """
    from zoneinfo import ZoneInfo
    now = now or _dt.datetime.now(_dt.timezone.utc)
    return now.astimezone(ZoneInfo("America/New_York")).date()


# SEC writes a day's filing index at about 22:00 New York time (form.YYYYMMDD.idx Last-Modified 22:01-22:05 on 1-4
# December 2026), and a filing sent after 17:30 already carries the next business day's date. So from 22:15 the
# day just ended is complete, and a run from 22:15 New York on takes that day the same night instead of a day later.
DAY_CLOSES_NY = (22, 15)


def capture_today(now=None):
    """The first New York day the capture may NOT take yet: today, or tomorrow once today's index is written."""
    from zoneinfo import ZoneInfo
    ny = (now or _dt.datetime.now(_dt.timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    return ny.date() + _dt.timedelta(days=1) if (ny.hour, ny.minute) >= DAY_CLOSES_NY else ny.date()


# SEC stopped publishing form.*.idx after 2026-12-04, and list_8k read the missing file as a holiday: every weekday
# from 7 December was recorded "ok, 0 listed" and never fetched. Those days are redone once (repair_empty_8k_days).
EMPTY_8K_REPAIR_FROM = _dt.date(2026, 12, 5)


def repair_empty_8k_days(state):
    """Move sec_8k's last_ok back before the first weekday recorded as an empty success since the index change, so
    the catch-up fetches it again (stored filings are skipped as known). Runs once; returns the day redone from."""
    st = state.get("sec_8k") or {}
    if st.get("repaired_empty_8k") or not st.get("last_ok"):
        return None
    bad = sorted(_dt.date.fromisoformat(h["day"]) for h in st.get("history") or []
                 if len(h.get("day", "")) == 10 and h.get("status") == "ok" and str(h.get("listed")) == "0"
                 and _dt.date.fromisoformat(h["day"]) >= EMPTY_8K_REPAIR_FROM
                 and _dt.date.fromisoformat(h["day"]).weekday() < 5)
    st["repaired_empty_8k"] = True
    if not bad or _dt.date.fromisoformat(st["last_ok"]) < bad[0]:
        return None
    st["last_ok"] = (bad[0] - _dt.timedelta(days=1)).isoformat()
    return bad[0]


def days_to_run(job, state, today):
    last_ok = state.get(job, {}).get("last_ok")
    start = today - _dt.timedelta(days=1)
    if last_ok:
        first = _dt.date.fromisoformat(last_ok) + _dt.timedelta(days=1)
        start = max(first, today - _dt.timedelta(days=CATCH_UP_DAYS))
    days = []
    d = start
    while d < today:
        days.append(d)
        d += _dt.timedelta(days=1)
    return days


def known_doc_ids():
    con = textstore.view(events=False)
    return {r[0] for r in con.execute("SELECT doc_id FROM raw_documents").fetchall()}


# ---- jobs ----------------------------------------------------------------------

def write_queue_8k(day, filings):
    """Write day's filings through edgar_segments.segments to ~/kaiju-data/concept-map/queue/8k/<date>.parquet.

    Uses the same columns as the Drive reader's output (read_8k.py).
    """
    import gzip
    import pandas as pd
    from .textsources import edgar, edgar_segments

    out_dir = queue_dir_8k()
    os.makedirs(out_dir, exist_ok=True)
    out_file = os.path.join(out_dir, "%s.parquet" % day.isoformat())

    rows = []
    con = textstore.view(events=False)
    for f in filings:
        path = f.get("path") or ""
        acc = path.rsplit("/", 1)[-1].replace(".txt", "")
        cik = int(f["cik"]) if f.get("cik") is not None else None
        form_index = f.get("form")
        company_index = f.get("company")
        base_row = {
            "path": path,
            "cik": cik,
            "form_index": form_index,
            "company_index": company_index,
            "date_filed": day.isoformat(),
        }

        cache_p = edgar._cache_path(acc)
        if not os.path.exists(cache_p):
            rows.append(dict(base_row, status="missing", error="not in text cache",
                             accession=acc, form=form_index, company=company_index, sic=None,
                             published_at=None, time_basis=None, items="[]", doc_types="[]",
                             text=None, text_chars=0, body_chars=0, segments="[]"))
            continue

        try:
            with gzip.open(cache_p, "rt", encoding="utf-8") as gz:
                text = gz.read()
        except Exception as exc:
            rows.append(dict(base_row, status="error", error=str(exc)[:300],
                             accession=acc, form=form_index, company=company_index, sic=None,
                             published_at=None, time_basis=None, items="[]", doc_types="[]",
                             text=None, text_chars=0, body_chars=0, segments="[]"))
            continue

        meta = {}
        pub_at = None
        doc_row = con.execute("SELECT published_at, meta FROM raw_documents WHERE doc_id = ?", ["sec:" + acc]).fetchone()
        if doc_row:
            pub_at = doc_row[0]
            if isinstance(doc_row[1], str):
                try:
                    meta = json.loads(doc_row[1])
                except Exception:
                    meta = {}
            elif isinstance(doc_row[1], dict):
                meta = doc_row[1]

        body_chars = sum(len(p) for p in text.split("\n\n=== ") if p.lstrip("=").lstrip().upper().startswith("8-K"))
        try:
            segs = edgar_segments.segments(text, day)
        except Exception:
            segs = []

        pub_str = pub_at.isoformat() if hasattr(pub_at, "isoformat") else (str(pub_at) if pub_at else None)
        items_list = meta.get("items") or []
        doc_types_list = [meta.get("form") or form_index or "8-K"] + (meta.get("exhibits") or [])

        rows.append(dict(base_row,
                         status="ok",
                         error=None,
                         accession=acc,
                         form=meta.get("form") or form_index,
                         company=meta.get("company") or company_index,
                         sic=meta.get("sic"),
                         published_at=pub_str,
                         time_basis=meta.get("time_basis"),
                         items=json.dumps(items_list),
                         doc_types=json.dumps(doc_types_list),
                         text=text,
                         text_chars=len(text),
                         body_chars=body_chars,
                         segments=json.dumps(segs)))

    cols = ["path", "cik", "form_index", "company_index", "date_filed", "status", "error",
            "accession", "form", "company", "sic", "published_at", "time_basis", "items",
            "doc_types", "text", "text_chars", "body_chars", "segments"]
    df = pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)
    df.to_parquet(out_file, index=False, compression="zstd")
    return out_file, len(rows)


def _run_rclone(*args):
    rconf = os.path.expanduser("~/.config/rclone/rclone.conf")
    conf_args = ["--config", rconf] if os.path.exists(rconf) else []
    if callable(RCLONE):
        return RCLONE(*args)
    cmd = [RCLONE] + conf_args + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, check=True)


def job_concept_queue(day, known=None):
    """Copy the nightly 8-K queue parquet for day to Google Drive.

    Records under transient rules (transient.py).
    Does NOT run extraction and embedding yet (EXTRACT = None hook).
    """
    queue_file = os.path.join(queue_dir_8k(), "%s.parquet" % day.isoformat())
    if not os.path.exists(queue_file):
        return "ok", {"day": day.isoformat(), "copied": 0, "reason": "no queue file"}

    # The setting `concept_remote` (or KAIJU_CONCEPT_REMOTE: a test night writes its queue under its own folder,
    # never the real one). An install without one keeps the queue on this computer and skips the copy.
    base = settings.path_setting("concept_remote", "KAIJU_CONCEPT_REMOTE")
    if not base:
        return "skipped", {"day": day.isoformat(), "reason": "no concept_remote set; the queue stays on this computer"}
    base = base.rstrip("/")
    remote_target = "%s/queue/8k/%s.parquet" % (base, day.isoformat())
    _run_rclone("copyto", queue_file, remote_target)

    if EXTRACT is not None:
        EXTRACT(queue_file, day)

    return "ok", {"day": day.isoformat(), "copied": 1, "target": remote_target}


def job_sec_8k(day, known, fetch_list=None, fetch_sub=None, index=None):
    from .textsources import edgar
    if not settings.contact():
        return "skipped", {"reason": "SEC requires a declared contact: set 'contact' in kaiju.local.json"}
    fetch_list = fetch_list or edgar.list_8k
    fetch_sub = fetch_sub or edgar.fetch_submission
    if index is None:
        from . import spine
        index = spine.load_index()
    filings = fetch_list(day)
    n_new = n_err = 0
    over = False
    errors = []
    with textstore.batch():
        for f in filings:
            acc = f["path"].rsplit("/", 1)[-1].replace(".txt", "")
            if "sec:" + acc in known:
                continue
            if budget_exceeded():
                over = True
                break
            try:
                edgar.ingest_submission(fetch_sub(f["path"]), index=index)
                n_new += 1
            except Exception as e:
                n_err += 1
                errors.append("%s: %s" % (acc, str(e)[:120]))
    try:
        write_queue_8k(day, filings)
    except Exception as e:
        n_err += 1
        errors.append("queue: %s" % str(e)[:120])
    status = "budget" if over else ("ok" if n_err == 0 else "partial")
    return status, {"listed": len(filings), "new": n_new, "errors": n_err, "first_errors": errors[:5]}


def job_sec_periodic(day, known, fetch_list=None, fetch_sub=None, index=None):
    """The day's 10-K / 10-Q sections (risk factors, MD&A). Not in JOBS until the
    lead registers it: one business day is 20-40 filings off-peak and thousands
    at the 10-Q deadlines (3,207 10-Qs were indexed on 2001-08-14)."""
    from .textsources import periodic
    if not settings.contact():
        return "skipped", {"reason": "SEC requires a declared contact: set 'contact' in kaiju.local.json"}
    fetch_list = fetch_list or periodic.list_periodic
    fetch_sub = fetch_sub or periodic.fetch_head
    if index is None:
        from . import spine
        index = spine.load_index()
    filings = fetch_list(day)
    n_new = n_err = 0
    over = False
    errors = []
    with textstore.batch():
        for f in filings:
            acc = f["path"].rsplit("/", 1)[-1].replace(".txt", "")
            if "sec:" + acc in known:
                continue
            if budget_exceeded():
                over = True
                break
            try:
                periodic.ingest_submission(fetch_sub(f["path"]), index=index,
                                           refetch=lambda p=f["path"]: periodic.fetch_submission(p))
                n_new += 1
            except Exception as e:
                n_err += 1
                errors.append("%s: %s" % (acc, str(e)[:120]))
    status = "budget" if over else ("ok" if n_err == 0 else "partial")
    return status, {"listed": len(filings), "new": n_new, "errors": n_err, "first_errors": errors[:5]}


def job_doj_press(day, known, fetch_day=None, index=None):
    """The day's DOJ press releases. Not in JOBS until the lead registers it."""
    from .textsources import doj
    fetch_day = fetch_day or doj.fetch_day
    if index is None:
        from . import spine
        index = spine.load_index()
    rows = [r for r in fetch_day(day) if "doj:" + r["uuid"] not in known]
    with textstore.batch():
        n = doj.ingest(rows, index=index) if rows else 0
    return "ok", {"new": n}


def _job_keyed(mod_name, service, day, known, fetch_day, index, id_of):
    import importlib
    from .textsources import apikeyed
    mod = importlib.import_module("kaiju.textsources." + mod_name)
    if fetch_day is None:
        try:
            apikeyed.key_for(service)
        except apikeyed.MissingKey as e:
            return "skipped", {"reason": str(e)}
    fetch_day = fetch_day or mod.fetch_day
    if index is None:
        from . import spine
        index = spine.load_index()
    rows = [r for r in fetch_day(day) if id_of(r) not in known]
    with textstore.batch():
        n = mod.ingest(rows, index=index) if rows else 0
    return "ok", {"new": n}


def job_govinfo(day, known, fetch_day=None, index=None):
    """The day's GovInfo packages. Key-gated; not in JOBS until the lead registers it."""
    return _job_keyed("govinfo", "govinfo", day, known, fetch_day, index, lambda p: "govinfo:" + p["packageId"])


def job_congress(day, known, fetch_day=None, index=None):
    """The day's Congress.gov bill updates. Key-gated; not in JOBS until the lead registers it."""
    from .textsources import congress
    return _job_keyed("congress", "congress", day, known, fetch_day, index,
                      lambda b: "congress:%s:%s" % (congress.bill_id(b), (b.get("latestAction") or {}).get("actionDate")))


def job_fed_text(day, known, fetch=None):
    from .textsources import fed
    fetch = fetch or fed.fetch
    entries = fed.fomc_calendar(fetch("/monetarypolicy/fomccalendars.htm"))
    # Only recent Beige Book editions: the index also lists the archive back to
    # 2017, whose district pages use another URL scheme (1,014 of 1,123 fetches
    # failed on the first live run). The archive is a backfill, not a daily job.
    recent = (day - _dt.timedelta(days=BEIGE_BOOK_DAYS)).strftime("%Y%m")
    entries += [e for e in fed.beige_book_index(fetch("/monetarypolicy/publications/beige-book-default.htm"))
                if e["edition"] >= recent]
    entries += fed.speeches_feed(fetch("/feeds/speeches.xml"))
    todo = []
    for e in entries:
        slug = e["url"].rsplit("/", 1)[-1].replace(".htm", "")
        if "fed:" + slug in known:
            continue
        rel = e.get("release_date") or (e.get("published_at").date() if e.get("published_at") else None)
        if rel and rel > day:            # not yet public on the day being captured
            continue
        todo.append(e)
    rows, errors = [], []
    for e in todo:
        try:
            rows.append(fed.doc_row(e, fetch(e["url"])))
        except Exception as exc:
            errors.append("%s: %s" % (e["url"], str(exc)[:120]))
    textstore.append("documents", rows)
    return ("ok" if not errors else "partial"), {"candidates": len(todo), "new": len(rows), "errors": len(errors),
                                                 "first_errors": errors[:5]}


def job_federal_register(day, known, fetch_day=None, index=None):
    from .textsources import fedreg
    fetch_day = fetch_day or fedreg.fetch_day
    if index is None:
        from . import spine
        index = spine.load_index()
    results = [r for r in fetch_day(day) if "fedreg:" + r["document_number"] not in known]
    n = fedreg.ingest(results, index=index) if results else 0
    return "ok", {"new": n}


RUNNERS = {"sec_8k": job_sec_8k, "concept_queue": job_concept_queue, "fed_text": job_fed_text, "federal_register": job_federal_register}

# Text sources that live in their own module with a `job_<name>(day, known)`:
# registered by name, so a new one is one line here. Key-gated sources skip
# with their reason when the key is absent.
# Text sources that live in their own module: job name -> (module, function,
# source id in source_terms). A new one is one line here. Key-gated sources
# skip with their reason when the key is absent.
MODULE_JOBS = {
    "xbrl_org": ("xbrl_org", "job_xbrl_org", "xbrl_org"),
    "infofin": ("infofin", "job_infofin", "infofin"),
    "edinet": ("edinet", "job_edinet", "edinet"),
    "dart": ("dart", "job_dart", "dart"),
    "companies_house": ("companies_house", "job_companies_house", "companies_house"),
    "ecb_speeches": ("ecb", "job_ecb_speeches", "ecb_speeches"),
    "bis_speeches": ("bis", "job_bis_speeches", "bis_speeches"),
    "boe_text": ("boe", "job_boe_text", "boe_text"),
    "boc_text": ("boc", "job_boc_text", "boc_text"),
    "fed_transcripts": ("fed", "job_fed_transcripts", "fed_text"),
    "openfda": ("openfda", "job_openfda", "openfda"),
    "clinicaltrials": ("clinicaltrials", "job_clinicaltrials", "clinicaltrials"),
    "usitc_hts": ("usitc_hts", "job_usitc_hts", "usitc_hts"),
    "usgs_quakes": ("usgs_quakes", "job_usgs_quakes", "usgs_quakes"),
    "wikipedia_events": ("wikipedia_events", "job_wikipedia_events", "wikipedia_events"),
    "regulations": ("regulations", "job_regulations", "regulations"),
    "courtlistener": ("courtlistener", "job_courtlistener", "courtlistener"),
    "europarl": ("europarl", "job_europarl", "europarl"),
    "eurlex": ("eurlex", "job_eurlex", "eurlex"),
    "ted": ("ted", "job_ted", "ted"),
    "legislation_uk": ("legislation_uk", "job_legislation_uk", "legislation_uk"),
    "statcan": ("statcan", "job_statcan", "statcan"),
    "dart_snapshot": ("dart_snapshot", "job_dart_snapshot", "dart_snapshot"),
    "yahoo_actions": ("yahoo_actions", "job_yahoo_actions", "yahoo"),   # follows the yahoo source switch
    "fdic_failures": ("fdic_failures", "job_fdic_failures", "fdic_failures"),
    "fdic_press": ("fdic_press", "job_fdic_press", "fdic_press"),
    "fed_press": ("fed_press", "job_fed_press", "fed_press"),
    "treasury_press": ("treasury_press", "job_treasury_press", "treasury_press"),
    "fda_press": ("fda_press", "job_fda_press", "fda_press"),
}
# Switched off (owner, 2026-11-05): uspto (an Open Data Portal account needs
# details the owner cannot provide). The module stays, so a line in MODULE_JOBS
# turns it on. CourtListener stays ON; its token allows 125 requests a day (5 a minute),
# so nothing else should share the token.
OFF_BY_OWNER = ("uspto",)


def _module_job(module, func):
    def job(day, known):
        import importlib
        return getattr(importlib.import_module("kaiju.textsources." + module), func)(day, known)
    job.__name__ = func
    return job


for _n, (_mod, _fn, _src) in MODULE_JOBS.items():
    RUNNERS[_n] = _module_job(_mod, _fn)
    SOURCE_OF[_n] = _src
# US jobs defined above in this file.
RUNNERS.update({"sec_periodic": job_sec_periodic, "doj_press": job_doj_press, "govinfo": job_govinfo,
                "congress": job_congress})
SOURCE_OF.update({"sec_periodic": "sec_periodic", "doj_press": "doj_press", "govinfo": "govinfo",
                  "congress": "congress"})
JOBS = JOBS + tuple(MODULE_JOBS) + ("sec_periodic", "doj_press", "govinfo", "congress")


_TRANSPORT = re.compile(r"URLError|timed? ?out|Timeout|HTTP 5\d\d|HTTP 429|HTTP Error 5\d\d|Connection|reset|"
                        r"upstream|Temporary failure|Name or service not known|Network is unreachable", re.I)


def _transport_errors(info):
    """True when a partial day's errors look like the network, not the data. A
    job that counts errors without listing them is treated as network: unknown
    is not permanent."""
    errs = info.get("first_errors") or []
    if not errs:
        return bool(info.get("errors"))
    return any(_TRANSPORT.search(str(e)) for e in errs)


def run(today=None, jobs=JOBS, runners=None):
    today = today or capture_today()
    runners = runners or RUNNERS
    state = load_state()
    run_started = time.monotonic()
    report = {}
    retry = []
    for job in jobs:
        _run_job(job, today, runners, state, report, retry, first=True)
    # A job that raised is tried once more now that everything else has run, so
    # a server that hiccuped has had the rest of the run to recover in.
    if retry:
        if transient.RETRY_PAUSE_SECONDS:
            time.sleep(transient.RETRY_PAUSE_SECONDS)
        for job in retry:
            _run_job(job, today, runners, state, report, None, first=False)
    # Nights-in-a-row accounting (transient.py): a job whose retry also failed
    # is "transient" until it has failed TRANSIENT_NIGHTS nights running.
    night = today_new_york()                # the same day the run's own jobs count by
    for job, r in report.items():
        if r["status"] == "failed":
            status, n = transient.record(state, job, r["days"][-1].get("error", "failed"), night)
            if status == "transient":
                r["status"] = "transient"
                r["reason"] = transient.describe(n)
                state[job]["last_status"] = "transient"
            else:
                r["reason"] = "failed on %d consecutive nights" % n
        elif r["status"] in ("ok", "partial", "nothing_due", "budget"):
            transient.record(state, job, None, night)
    state["_run"] = {"total_seconds": round(time.monotonic() - run_started, 1),
                     "finished": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                     "jobs": {j: state.get(j, {}).get("last_duration_seconds") for j in jobs}}
    report["_run"] = state["_run"]
    save_state(state)
    return report


def _run_job(job, today, runners, state, report, retry, first):
    """Run one job's due days. A day that raises is retried later (`retry`)."""
    src = SOURCE_OF[job]
    st = state.setdefault(job, {})
    if job == "sec_8k":
        redo = repair_empty_8k_days(state)
        if redo:
            st.setdefault("history", []).append({"day": redo.isoformat(), "status": "redo",
                                                 "reason": "recorded empty while SEC's form index was missing"})
    days = days_to_run(job, state, today)
    if not settings.source_enabled(src):
        st["last_status"] = "skipped"
        st["last_reason"] = "source %s switched off" % src
        report[job] = {"status": "skipped", "reason": st["last_reason"], "days": [d.isoformat() for d in days]}
        return
    if scope.job_paused(src):
        st["last_status"] = "skipped"
        st["last_reason"] = "paused: outside the US text scope"
        st["consecutive_failures"] = 0          # a paused job has nothing to be blamed for
        report[job] = {"status": "skipped", "reason": st["last_reason"], "days": []}
        return
    global _deadline
    results = []
    last_ok = st.get("last_ok")
    if first and last_ok:
        gap_start = _dt.date.fromisoformat(last_ok) + _dt.timedelta(days=1)
        if days and gap_start < days[0]:
            # Older than the catch-up window: recorded as missed, never silent.
            results.append({"day": "%s..%s" % (gap_start, days[0] - _dt.timedelta(days=1)),
                            "status": "missed", "reason": "beyond the %d-day catch-up window" % CATCH_UP_DAYS})
    started = time.monotonic()
    budget = JOB_BUDGET_SECONDS.get(job, DEFAULT_JOB_BUDGET_SECONDS)
    _deadline = started + budget if budget else None
    try:
        for d in days:
            if _deadline and time.monotonic() > _deadline:
                results.append({"day": d.isoformat(), "status": "budget", "new": 0,
                                "reason": "time budget of %d s used up before this day; resumes next run" % budget})
                break
            known = known_doc_ids()
            try:
                status, info = runners[job](d, known)
            except Exception as e:
                status, info = "failed", {"error": "%s: %s" % (type(e).__name__, e),
                                          "trace": traceback.format_exc()[-800:]}
            if status == "partial" and _transport_errors(info):
                # Some items failed on the network (a time-out, a 5xx, a 429):
                # the day is NOT done. Keep it queued, so tomorrow fetches what
                # is missing (stored items are skipped as known), and let the
                # retry and nights-in-a-row rules treat it like a failure.
                # Permanent per-item errors (gone from EDGAR, the wrong form)
                # stay "partial" and the day moves on. Found 2026-11-05: one
                # URLError in 411 10-Qs would otherwise never be fetched again.
                status = "failed"
                info = dict(info, error="network errors on %s item(s): %s" % (
                    info.get("errors"), "; ".join((info.get("first_errors") or ["(no detail given)"])[:2])[:300]))
            results.append({"day": d.isoformat(), "status": status, **info})
            if status in ("ok", "partial"):
                st["last_ok"] = d.isoformat()
            else:
                break                       # keep this day for the next run (failed, or out of budget)
    finally:
        _deadline = None
    duration = round(time.monotonic() - started, 1)
    st["last_run"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
    st["last_duration_seconds"] = duration if first else round(st.get("last_duration_seconds", 0) + duration, 1)
    st["budget_seconds"] = budget
    last = results[-1]["status"] if results else "nothing_due"
    st["last_status"] = last
    st["history"] = (st.get("history", []) + results)[-60:]
    if not first:
        # Keep the first attempt's error visible next to the retry's.
        results = (report.get(job, {}).get("days") or [])[:-1] + [dict(results[-1], retried=True)] if results else results
    report[job] = {"status": last, "days": results}
    if first and last == "failed" and retry is not None:
        retry.append(job)


def rebuild_events(report):
    """Re-run the causal rule build when this run stored anything new (or no
    build exists yet), then keep only the newest builds. Without it, captured
    documents never became events and the map stayed empty (2026-11-04).
    Returns a one-line summary, or None when nothing was due."""
    from . import eventbuild
    new = sum((d.get("new") or 0) for r in report.values() for d in (r.get("days") or [])
              if isinstance(d, dict) and isinstance(d.get("new"), int))
    if not new and eventbuild.has_lasting_build():
        return None
    out = eventbuild.update()
    # the lasting build replaces the nightly copies: older rule builds are dropped (the first run drops the three
    # full copies the old nightly build kept); other builders keep their newest three, as before
    textstore.prune_builds(keep=3, keep_for={eventbuild.BUILDER: 1})
    return "events: build %s, %d events from %d mentions; %d quarter file(s) rewritten%s" % (
        out["build_id"], out["events"], out["members"], out["parts_written"] + out["parts_removed"],
        "" if out["swapped"] else " (NOT swapped: readers held the store; next run retries)")


def _skeleton_mark_path():
    from . import skeleton
    return os.path.join(skeleton.root(), "last_ok.txt")


def _load_skeleton_mark():
    try:
        with open(_skeleton_mark_path(), encoding="utf-8") as f:
            s = f.read().strip()
        return _dt.datetime.fromisoformat(s) if s else None
    except (OSError, ValueError):
        return None


def _save_skeleton_mark(ts):
    p = _skeleton_mark_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = "%s.%d.tmp" % (p, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(ts.isoformat())
    os.replace(tmp, p)


def rebuild_skeleton(since=None):
    """Bring the code skeleton (snapshot plan 4.1) up to date: rebuild every quarter touched since the
    earlier of `since` and the last successful skeleton rebuild, so a missed night is picked up on the
    next run. Returns a one-line summary, or None when there is no skeleton yet or nothing changed."""
    from . import skeleton
    if not skeleton.available_quarters():
        return None
    prev = _load_skeleton_mark()
    if since is None:
        if prev is None:
            paths = [skeleton.quarter_path(q) for q in skeleton.available_quarters()]
            prev = _dt.datetime.fromtimestamp(max(os.path.getmtime(p) for p in paths), tz=_dt.timezone.utc)
        cut = prev
    else:
        ts = since if isinstance(since, _dt.datetime) else _dt.datetime.fromisoformat(str(since))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=_dt.timezone.utc)
        cut = min(prev, ts) if prev is not None else ts
    mark = textstore._now()
    qs = skeleton.touched(cut)
    if not qs:
        _save_skeleton_mark(mark)
        return None
    res = skeleton.build(quarters=qs)
    _save_skeleton_mark(mark)
    return "skeleton: %d quarters rebuilt (%s), %d rows" % (len(qs), ", ".join(qs[-4:]), res["rows"])


def main(argv=None):
    return _main()


def _capture_locked():
    from . import nightreport, skeleton
    started = textstore._now()
    if skeleton.available_quarters() and _load_skeleton_mark() is None:
        _save_skeleton_mark(started)
    rep = run()
    bad = False
    meta = rep.pop("_run", None)
    for job, r in rep.items():
        days = r.get("days") or []
        line = "%s: %s" % (job, r["status"])
        if r.get("reason"):
            line += " (%s)" % r["reason"]
        if days and isinstance(days[0], dict):
            line += "; " + ", ".join("%s %s new=%s" % (d["day"], d["status"], d.get("new", "-")) for d in days)
        if r["status"] == "transient":
            line += "  [TRANSIENT: not counted as failed; see /api/health]"
        secs = (load_state().get(job) or {}).get("last_duration_seconds")
        if secs is not None:
            line += "  (%.1f s)" % secs
        print(line)
        st = load_state().get(job) or {}
        if r["status"] == "failed" and nightreport.known_outage(st.get("last_error"), st.get("consecutive_failures")):
            print("    (a known outage at the source, not counted as a failure of this run)")
        else:
            bad |= r["status"] == "failed"
    if meta:
        print("capture run: %.1f s in total; per-job budget %d s (sec_periodic and sec_8k %d s)"
              % (meta["total_seconds"], DEFAULT_JOB_BUDGET_SECONDS, JOB_BUDGET_SECONDS["sec_periodic"]))
    try:
        line = rebuild_events(rep)
        if line:
            print(line)
    except Exception as e:
        print("events: FAILED %s: %s" % (type(e).__name__, e))
        bad = True
    return started, rep, bad


def _main():
    with textstore.writer_lock():
        started, rep, bad = _capture_locked()
    problems = ["%s: %s" % (j, r.get("reason") or r["status"]) for j, r in rep.items()
                if r["status"] in ("failed", "transient")]
    try:
        line = rebuild_skeleton(started)
        if line:
            print(line)
    except Exception as e:
        print("skeleton: FAILED %s: %s" % (type(e).__name__, e))
        problems.append("skeleton: %s" % str(e)[:120])
    try:
        from . import nightreport
        night = nightreport.collect(problems)
        for line in nightreport.lines(night):
            print("night: " + line)
    except Exception as e:
        night = None
        print("night report: FAILED %s: %s" % (type(e).__name__, e))
    try:
        from . import morning, skeleton
        if skeleton.available_quarters():
            print(morning.build(problems=problems, night=night)[1])
    except Exception as e:
        print("morning: FAILED %s: %s" % (type(e).__name__, e))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
