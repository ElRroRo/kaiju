"""Transient upstream faults: visible, retried, and not yet a failure.

A design decision says a source that breaks is reported loudly. That stays.
What this adds is a third state between "ok" and "failed", so one bad night at
somebody else's server (the ECB answering HTTP 504, PortWatch answering "Token
Required" or 400 "Invalid URL" and then working again) does not turn the nightly
unit red and train the owner to ignore red.

The rule, one for the snapshot and one for the text capture:

1. A source (or capture job) that fails is retried ONCE later in the same run,
   after the others, so a server that hiccuped has had minutes to recover.
2. If it fails again it is recorded as **transient: retrying**. That is printed
   in its own section of the log and shown in /api/health. It is never hidden.
3. It is counted as **failed** only when it has failed on `TRANSIENT_NIGHTS`
   consecutive nights. Then it is reported under ERRORS and the unit exits
   non-zero.
4. One success resets the count to zero. Running twice on the same calendar day
   counts as one night.

Anything that is not a fetch of one named source (a crash, a store write that
fails, an unknown adapter name) is a real failure at once: there is nothing to
retry later.

State is a small JSON file in the data directory, written atomically.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import os

# Consecutive nights a source may fail before it counts as failed. Three nights
# is long enough to ride out a weekend maintenance window on a public API and
# short enough that a source that has really broken is red by the fourth morning.
TRANSIENT_NIGHTS = 3

# Pause before the same-night retry. Long enough for a gateway time-out to
# clear, short enough not to push the run past its slot.
RETRY_PAUSE_SECONDS = 60


def state_path(name):
    base = os.environ.get("KAIJU_DATA") or os.path.expanduser(os.path.join("~", "kaiju-data"))
    return os.path.join(base, name)


def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(path, state):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def record(state, key, error, day=None):
    """Update `state[key]` for tonight and return (status, consecutive_nights).

    status is "ok", "transient" or "failed". `error` is None on success.
    """
    day = (day or _dt.date.today()).isoformat()
    s = state.setdefault(key, {"consecutive_failures": 0})
    if error is None:
        s.update({"consecutive_failures": 0, "last_ok_day": day})
        return "ok", 0
    if s.get("last_failure_day") != day:        # a second run the same night is the same night
        s["consecutive_failures"] = int(s.get("consecutive_failures", 0)) + 1
    s["last_failure_day"] = day
    s["last_error"] = str(error)[:300]
    n = s["consecutive_failures"]
    return ("failed" if n >= TRANSIENT_NIGHTS else "transient"), n


def describe(n):
    return "transient: retrying (night %d of %d before it counts as failed)" % (n, TRANSIENT_NIGHTS)


def summary(state):
    """What /api/health shows: every key that is currently failing, and how."""
    out = []
    for key, s in sorted(state.items()):
        n = int(s.get("consecutive_failures", 0))
        if n:
            out.append({"name": key, "consecutive_nights": n,
                        "status": "failed" if n >= TRANSIENT_NIGHTS else "transient: retrying",
                        "last_error": s.get("last_error"), "last_failure_day": s.get("last_failure_day")})
    return out
