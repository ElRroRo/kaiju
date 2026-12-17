"""A firm's serious 8-K, read by what it says (December 2026, event finding slice 3).

The rare-filing reader ranks a filing by how rare its item code is, so it cannot see what an 8.01 ("other events")
says: Koss's embezzlement, loanDepot's cyber attack and SolarWinds were all filed under 8.01 and all missed. Laya, a
local decision model (ModernBERT, http://127.0.0.1:11436, no text generated), answers one fixed yes/no about the
opening of each of the day's 8-Ks. Its probabilities are not calibrated, so only its ORDER is used: a company's place
among the day's companies, weighted by the same size multiplier the rare ranking uses. Development evidence (14 days,
question written before any result): `docs/research/event-finding-2026-12/plan.md`, section 4.

Scores are kept per day under `<KAIJU_DATA>/laya/8k/<year>/<day>.json` with the question, the length read and the
checkpoint that answered; a change to any of them scores the day again. One day is scored by one thread at a time (the
date page asks for its lines and its graph together). When Laya cannot be reached the day gets no such lines and says
so; nothing else changes.

Since trial 1 passed (plan.md section 11, 5 December 2026) the read order comes from Kaiju's own checkpoint, Laya
distilled from Mammoth (`kaiju-distill-1`). Since 11 December Kaiju runs it itself (kaiju.readers: on this computer or
off, as Setup says); it never asks a shared Laya service. The day's file records which checkpoint
answered, so a day read by another (the shared service stood in until December) is read again by Kaiju's own. A whole
day is always read by one checkpoint. A retrained checkpoint must get a new name, or days read by the old one are
never read again.
Pure ASCII.
"""
import datetime as _dt
import hashlib
import json
import math
import os
import threading

from . import bursts, filing_text, readers, skeleton

READER, QNAME = readers.READER_8K, "serious"
QUESTION = ("Does `text` disclose a serious negative surprise for the company, such as fraud, theft, a cyber attack, "
            "bankruptcy, a default, a restatement, a government investigation, a terminated deal, a large write-down "
            "or a recall?")
CHARS = 2500                 # Laya reads 512-1024 tokens; the item text comes first once the cover is gone
TEXT = "uncover-1"            # how the stored text is cleaned (filing_text.uncover); change it when that changes
KEY = hashlib.sha256(("%s|%d|%s" % (QUESTION, CHARS, TEXT)).encode()).hexdigest()[:16]


_GUARD = threading.Lock()
_LOCKS = {}


def _lock(day):
    with _GUARD:
        return _LOCKS.setdefault(day, threading.Lock())


def checkpoint():
    """The checkpoint a reading made now would carry, or None when the readers are off or cannot run here. Starts
    nothing."""
    return readers.expected_checkpoint(READER)


def _path(day):
    return os.path.join(os.environ.get("KAIJU_DATA") or os.path.expanduser("~/kaiju-data"), "laya", "8k", str(day.year), "%s.json" % day.isoformat())


def _load(day, cp):
    """The day's kept scores if they were made by this question, length and checkpoint (any checkpoint when the
    service is down: what was read before is still the best reading there is)."""
    try:
        with open(_path(day)) as f:
            d = json.load(f)
        return d["scores"] if d.get("key") == KEY and (cp is None or d.get("checkpoint") == cp) else {}
    except (OSError, ValueError, KeyError):
        return {}


def _save(day, scores, checkpoint):
    p = _path(day)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())     # two processes may score one day
    with open(tmp, "w") as f:
        json.dump({"key": KEY, "question": QUESTION, "chars": CHARS, "checkpoint": checkpoint, "scores": scores}, f)
    os.replace(tmp, p)


def _ask(texts):
    """({doc_id: p}, checkpoint) from Kaiju's reader; raises readers.ReaderUnavailable when it cannot answer."""
    return readers.decide_noul(READER, [(d, {"text": texts[d][:CHARS]}) for d in sorted(texts)], QUESTION, QNAME)


def eligible(rows):
    """The day's 8-K rows a reader would care about: no asset-backed pools, GSE or fund offices (as in the rare ranking)."""
    return [r for r in rows if r["source"] == "sec_8k" and r.get("family") != "structured_pool"
            and not (r.get("sic") and r["sic"][:3] in bursts.MECHANICAL_SICS)]


def _read(day, rows, cp, fetch, save):
    """The day read by one checkpoint: its kept scores, the rest asked of Kaiju's reader. None when some are unscored
    and `cp` is None (nothing to ask); raises readers.ReaderUnavailable when the reader fails."""
    have = _load(day, cp)
    want = sorted({r["doc_id"] for r in rows} - set(have))
    if not want:
        return have
    texts, _ = filing_text.texts([r for r in rows if r["doc_id"] in set(want)], edgar_limit=0, fetch=fetch)
    if not texts:
        if not have:
            raise NoText()                          # nothing read and nothing to read: say so, never "read, empty"
        return have                                 # no stored text for the rest: nothing more to read
    if cp is None:
        return None
    got, used = _ask(texts)
    if used != cp and have:
        # another checkpoint answered than the one the kept scores are from: read the whole day with it, so one day
        # file never holds two checkpoints' scores (review, 11 December)
        texts, _ = filing_text.texts(rows, edgar_limit=0, fetch=fetch)
        got, used2 = _ask(texts)
        if used2 != used:
            raise readers.ReaderUnavailable("The reader changed checkpoint while reading this day.")
        have = {}
    have.update(got)
    if save:
        _save(day, have, used)
    return have


class NoText(Exception):
    """None of the day's 8-Ks has its text on this computer."""


NO_TEXT = ("this computer holds none of the day's filing text (the nightly capture stores new filings; older quarters "
           "come from the filing_text_remote setting).")


def read_day(day, rows, fetch=True):
    """({doc_id: p} or None, why): the day's scores from its file or Kaiju's reader, and why they are missing when
    they are. When the reader cannot read (off, not set up, or failing), a whole reading kept from any checkpoint is
    used as it is: what was read before is still the best reading there is."""
    with _lock(day):
        cp = checkpoint()
        why = readers.why_unavailable()
        try:
            if cp is not None:
                try:
                    return _read(day, rows, cp, fetch, save=True), None
                except readers.ReaderUnavailable as e:
                    why = str(e)
            kept = _read(day, rows, None, fetch, save=False)
        except NoText:
            return None, NO_TEXT
        return kept, (None if kept is not None else why)


def scores(day, rows, fetch=True):
    """{doc_id: p} for the 8-Ks in `rows`, or None when some are unscored and the reader cannot read them."""
    return read_day(day, rows, fetch=fetch)[0]


def rank(day, as_of, rows=None, fetch=True):
    """The day's companies best first: Laya's order among them, weighted by size. Returns (list, note)."""
    day = day if isinstance(day, _dt.date) and not isinstance(day, _dt.datetime) else _dt.date.fromisoformat(str(day)[:10])
    from . import dayreader
    prev = dayreader.before(day, 1)
    rows = eligible((rows or skeleton.rows)(prev + _dt.timedelta(days=1), day, as_of))
    if not rows:
        return [], None
    sc, why = read_day(day, rows, fetch=fetch)
    if sc is None:
        why = (why or "no reader could read it.").rstrip()
        return [], "The filings' text was not read: %s These lines come from item codes alone." % (why if why.endswith(".") else why + ".")
    best = {}
    for r in rows:
        p = sc.get(r["doc_id"])
        if p is None:
            continue
        who = str(r.get("cik") or r.get("company") or r["doc_id"])
        if who not in best or p > best[who][0]:
            best[who] = (p, r)
    order = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[1][1]["doc_id"]))
    n = len(order)
    ciks = {str(r.get("cik")) for _, (_, r) in order if r.get("cik")}
    known = min(day, skeleton.ny_date(as_of) if isinstance(as_of, _dt.datetime) else as_of) if as_of else day   # sizes by as_of
    assets = bursts._xbrl_assets_for_ciks(ciks, known)
    assets.update(bursts._partner_assets(ciks - set(assets), known))
    out = []
    for i, (who, (p, r)) in enumerate(order, 1):
        c = str(r.get("cik") or "")
        a = (assets.get(str(int(c))) if c.isdigit() else None) or assets.get(c)       # the lookups key a CIK without its zeros
        size = 1.0 + 0.25 * max(0.0, math.log10(max(a[0], 1.0) / 1e6)) if a else 1.0
        out.append({"doc_id": r["doc_id"], "company": r.get("company"), "cik": r.get("cik"), "code": r.get("code"), "kind": r.get("kind"),
                    "ny_day": r["ny_day"].isoformat() if hasattr(r["ny_day"], "isoformat") else str(r["ny_day"]),
                    "source": "sec_8k", "code_system": r.get("code_system"), "read_rank": i, "of": n, "size_mult": round(size, 3),
                    "score": round(-math.log(i / (n + 1.0)) * size, 4)})
    out.sort(key=lambda x: (-x["score"], x["doc_id"]))
    return out, None
