"""Small groups of companies saying the same new thing (event finding, round 2).

The phrase alarm (dayreader.THRESHOLD) needs about ten companies: with MU_FLOOR 0.25 a story told by four scores
7.34 against 25, so the CDK attack on four car dealers (24 June 2024) could never reach the page. The owner asked to
be told about small groups too, accepting some false ones (4 December 2026).

Candidates (dayreader.read, `small`): stories under the alarm, told by companies only (no press release or rule in
them: a DOJ release sharing one word with a few 8-Ks was the commonest false pair), by at least four, with a shared
phrase of two words or more. Laya reads each one's companies, phrases and quotes and answers QUESTION; the best of
the day is shown when its answer is at least BAR.

BAR is set from the owner's noise budget, not from the events. At 0.446 (the calm days' 80th percentile, about one a
week) the line showed on 13 of the 60 calm development days (2013 Q2, 2017 Q2, 2019 Q3) and on 41 of the 100 event
days of lists b-e, 39 of them not the event, and cost a firm event its line (a reviewer, review turn 5); 0.50 is near the
calm days' 90th percentile (0.512). The two real small-group events on development: CDK 0.583 (still shown), the 2010
health-law tax charges 0.454 (no longer). Laya's answers are a ranking, not a probability; the bar is a measured
rate on calm days, nothing more. The line comes after the read line and never over filings the list already tells
(dayreader.lines).

Laya here is the published `typed-decisions` checkpoint, run by Kaiju itself since 11 December 2026 (kaiju.readers:
on this computer or off, as Setup says). Kaiju never asks a shared Laya service on port 11436: that service
was not running after the local machine restarted on 8 December, and every day read live after that lost its small groups.
Pure ASCII.
"""
import datetime as _dt
import hashlib
import json
import os
import threading

from . import readers

READER, QNAME = readers.READER_SG, "news"
QUESTION = ("Do `quotes` show several companies disclosing the same unusual outside development on the same day, such "
            "as an attack on a shared supplier, a market breakdown, a new law or a disaster?")
BAR = 0.50
MIN_COMPANIES = 4
KEY = hashlib.sha256(QUESTION.encode()).hexdigest()[:16]

_GUARD = threading.Lock()
_LOCKS = {}


def _lock(day):
    with _GUARD:
        return _LOCKS.setdefault(day, threading.Lock())


def checkpoint():
    """The checkpoint a reading made now would carry, or None when the readers are off or cannot run here. Starts
    nothing."""
    return readers.expected_checkpoint(READER)


def _day_date(day):
    return day if isinstance(day, _dt.date) and not isinstance(day, _dt.datetime) else _dt.date.fromisoformat(str(day)[:10])


def _path(day):
    d = _day_date(day)
    return os.path.join(os.environ.get("KAIJU_DATA") or os.path.expanduser("~/kaiju-data"),
                        "laya", "smallgroup", str(d.year), "%s.json" % d.isoformat())


def item_key(s):
    """Stable hash of the exact state sent to Laya for one small-group candidate."""
    return hashlib.sha256(json.dumps(state(s), sort_keys=True).encode()).hexdigest()[:16]


def _load(day, cp):
    """Kept scores for `day` if built with this QUESTION and checkpoint (any checkpoint when Laya is down)."""
    try:
        with open(_path(day), encoding="utf-8") as f:
            d = json.load(f)
        return dict(d["scores"]) if d.get("key") == KEY and (cp is None or d.get("checkpoint") == cp) else {}
    except (OSError, ValueError, KeyError):
        return {}


def _save(day, scores, cp):
    p = _path(day)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"key": KEY, "question": QUESTION, "checkpoint": cp, "scores": scores}, f)
    os.replace(tmp, p)


def eligible(s):
    """A story under the alarm told by companies only, at least MIN_COMPANIES of them, over a phrase of 2+ words."""
    by = s.get("by_source") or {}
    return (not s.get("significant") and set(by) == {"sec_8k"} and by["sec_8k"] >= MIN_COMPANIES
            and max((len(p.split()) for p in s.get("phrases") or []), default=0) >= 2)


def state(s):
    return {"companies": "; ".join(s["labels"][:8]), "shared_words": "; ".join(s["phrases"][:6]),
            "quotes": "\n".join("%s: %s" % (q["company"], q["quote"][:300]) for q in s["quotes"])}


def _ask_cp(stories):
    """([p] for the stories in order, checkpoint); raises readers.ReaderUnavailable when the reader cannot answer."""
    got, cp = readers.decide_noul(READER, [(str(i), state(s)) for i, s in enumerate(stories)], QUESTION, QNAME)
    return [got[str(i)] for i in range(len(stories))], cp


def ask(stories):
    """[p] for the stories, in order; raises readers.ReaderUnavailable when the reader cannot answer."""
    return _ask_cp(stories)[0]


_orig_ask = ask


def _score_cached(cand, day):
    """[p] for `cand` using `<data>/laya/smallgroup/<year>/<day>.json` when `day` is given."""
    d = _day_date(day)
    keys = [item_key(s) for s in cand]
    with _lock(d):
        cp = checkpoint()
        have = _load(d, cp)
        missing_idx = [i for i, k in enumerate(keys) if k not in have]
        if not missing_idx:
            return [float(have[k]) for k in keys]
        try:
            if cp is None:
                raise readers.ReaderUnavailable(readers.why_unavailable() or "No reader could read them.")
            got, used = _ask_cp([cand[i] for i in missing_idx])
            if used != cp and have:         # never one day file with two checkpoints' answers
                missing_idx = list(range(len(keys)))
                got, used2 = _ask_cp(cand)
                if used2 != used:
                    raise readers.ReaderUnavailable("The reader changed checkpoint while reading this day.")
                have = {}
        except readers.ReaderUnavailable:
            # as with the 8-Ks: a whole reading kept from any checkpoint is still the best there is (review, 11 December)
            kept = _load(d, None)
            if keys and all(k in kept for k in keys):
                return [float(kept[k]) for k in keys]
            raise
        for i, p in zip(missing_idx, got):
            have[keys[i]] = float(p)
        try:
            _save(d, have, used)
        except OSError:
            pass
        return [float(have[k]) for k in keys]


def pick(stories, day=None):
    """(story or None, note): the day's best eligible small group at or above BAR."""
    cand = [s for s in stories if eligible(s)]
    if not cand:
        return None, None
    try:
        if day is not None and ask is _orig_ask:
            ps = _score_cached(cand, day)
        else:
            ps = ask(cand)
    except readers.ReaderUnavailable as e:
        return None, "Small groups of companies were not read: %s" % str(e)
    except Exception as e:
        return None, "Small groups of companies were not read (%s)." % str(e)[:160]
    p, s = max(zip(ps, cand), key=lambda x: (x[0], -len(x[1]["labels"])))
    if p < BAR:
        return None, None
    return dict(s, group_p=round(p, 3), group_of=len(cand)), None
