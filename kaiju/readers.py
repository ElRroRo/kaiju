"""Kaiju's two filing readers, owned and run by Kaiju (owner, 11 December 2026; plan by a reviewer,
`~/kaiju-research-data/readers-plan/plan.md`).

- `8k`: Kaiju's own 8-K reader, `kaiju-distill-1`, which orders a day's 8-Ks (kaiju.laya8k).
- `smallgroup`: the published Laya checkpoint `typed-decisions`, which decides whether a small group of companies
  saying the same new thing deserves a line (kaiju.smallgroup).

The user picks how they run (`kaiju.local.json`, `readers.mode`, set in Setup):
- `local`: a process Kaiju starts on this computer (kaiju/reader_worker.py), on its graphics card when it has one;
- `off`: nothing runs; days already read are still read from their files.

Kaiju never asks a shared Laya service (port 11436) or the old laya-serve instance (11437). `KAIJU_READER_8K_URL` and
`KAIJU_READER_SG_URL` point a reader at a laya-serve explicitly (tests, or an install that wants it); nothing else does.

When it stops (owner, 11 December: "it's not like someone is going to actively use that every minute"): whatever runs
starts on the first day that needs reading and stops once nothing is reading, after DRAIN_S seconds so the next day of
an "Across days" pass, a second tab, or the small-group question after the 8-Ks finds it warm. There is no idle timer
measured in minutes. A process that exits stops it (atexit and the server's shutdown); a process that was killed
is simply gone with it.

Archived 2026-12-17: the Google Colab T4 mode (a Colab session Kaiju started, used and stopped) is gone from here; the
last version with it is the tag `cloud-archive-2026-12-17`. A stored `readers.mode` of "colab" reads as `local`.

Every answer is the same as laya-serve's: the same checkpoints, the same truncation and the same model call
(reader_worker.py), so the scores each day keeps stay valid whichever way they were made. Pure ASCII.
"""
import atexit
import contextlib
import importlib.util
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.request

from . import settings

READER_8K, READER_SG = "8k", "smallgroup"
CHECKPOINTS = {READER_8K: "kaiju-distill-1", READER_SG: "typed-decisions"}
MODES = settings.READER_MODES
DEFAULT_MODE = "local"
DEVICES = settings.READER_DEVICES
DRAIN_S = 15.0              # a running reader waits this long for more work after the last caller is done
CHUNK = 300                 # items per request: a busy day's 1,000 8-Ks go in four, each with its own progress
LAYA_PIN = "laya==0.3.4"
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reader_worker.py")
IDLE_TIMEOUT_S = 900        # a local worker silent this long in the middle of a request is taken as hung
EXPECTED_S = {"local_cold": 35, "local_warm": 15, "local_cpu": 150}


class ReaderUnavailable(RuntimeError):
    """The reader could not answer; the message is written for the person reading the page."""


# ---- settings -------------------------------------------------------------------------------------------------------

def config():
    c = settings.load().get("readers")
    return dict(c) if isinstance(c, dict) else {}


def _http_urls():
    return {READER_8K: os.environ.get("KAIJU_READER_8K_URL") or None,
            READER_SG: os.environ.get("KAIJU_READER_SG_URL") or None}


def mode():
    """`local` or `off` as the user chose (environment first, then the settings file); `http` only when a reader URL
    is set in the environment. An install that never chose is `local`. A stored `colab` (the archived Colab mode) is
    not in MODES, so it falls through to the default and reads as `local`."""
    m = (os.environ.get("KAIJU_READERS_MODE") or "").strip().lower()
    if m in MODES:
        return m
    if any(_http_urls().values()):
        return "http"
    m = str(config().get("mode") or "").strip().lower()
    return m if m in MODES else DEFAULT_MODE


def device():
    d = str(os.environ.get("KAIJU_READERS_DEVICE") or config().get("device") or "auto").lower()
    return d if d in DEVICES else "auto"


def cache_dir():
    """Where the readers' files live, outside the store so backups and cloud copies never carry 1.6 GB of models."""
    d = os.environ.get("KAIJU_READERS_HOME")
    if d:
        return os.path.expanduser(d)
    if os.name == "nt":
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "kaiju")
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "kaiju")


def models_dir():
    return os.path.expanduser(os.environ.get("KAIJU_MODELS_DIR") or config().get("model_dir") or os.path.join(cache_dir(), "models"))


def venv_dir():
    return os.path.join(cache_dir(), "readers-venv")


def _venv_python():
    v = venv_dir()
    return os.path.join(v, "Scripts", "python.exe") if os.name == "nt" else os.path.join(v, "bin", "python")


def venv_ready_file():
    """Written by Setup only after the readers' environment is installed and checked: a half-built one never counts."""
    return os.path.join(venv_dir(), "kaiju-ready.json")


def local_python():
    """The Python that runs the local readers: one named in settings or the environment, then the readers' own
    environment Setup makes, then Kaiju's own Python when it already has laya and torch. None when there is none."""
    p = os.environ.get("KAIJU_READERS_PYTHON") or config().get("local_python")
    if p:
        p = os.path.expanduser(p)
        return p if os.path.isfile(p) else None
    if os.path.isfile(_venv_python()) and os.path.isfile(venv_ready_file()):
        return _venv_python()
    if importlib.util.find_spec("laya") and importlib.util.find_spec("torch"):
        return sys.executable
    return None


def models_present():
    """{reader: True/False} for the checkpoints on disk."""
    base = models_dir()
    out = {}
    for r, cp in CHECKPOINTS.items():
        sub = "typed-decisions" if r == READER_SG else ""
        out[r] = os.path.isfile(os.path.join(base, cp, sub, "model.safetensors"))
    return out


def why_unavailable():
    """Why expected_checkpoint is None now, for the page; None when the readers can run."""
    m = mode()
    if m == "off":
        return "Kaiju's filing readers are off (Setup, Filing readers)."
    if m == "local" and not local_python():
        return "Kaiju's readers are not installed on this computer (Setup, Filing readers)."
    if m == "http":
        return "The reader set in KAIJU_READER_8K_URL or KAIJU_READER_SG_URL could not be reached."
    return None


def expected_checkpoint(reader):
    """The checkpoint a reading made now would carry, without starting anything: None when the readers are off or
    cannot run here. Callers compare it with a day's kept file to decide whether the day needs reading."""
    m = mode()
    if m == "local":
        if not local_python():
            return None
        return CHECKPOINTS[reader]
    if m == "http":
        url = _http_urls()[reader]
        return _http_health(url) if url else None
    return None


# ---- status (for the page's waiting box and /api/health) ------------------------------------------------------------

_STATUS_LOCK = threading.Lock()
_STATUS = {"state": "idle", "detail": None, "done": 0, "total": 0, "device": None, "warm": False,
           "last_error": None, "since": None, "backend": None}


def _say(**kw):
    with _STATUS_LOCK:
        if "state" in kw and kw["state"] != _STATUS.get("state"):
            _STATUS["since"] = time.time()
        _STATUS.update(kw)


def status():
    """A snapshot that never blocks: mode, state (idle, starting, downloading, loading, reading, stopping), what it is
    doing, progress, and how long a day usually takes in this state."""
    with _STATUS_LOCK:
        s = dict(_STATUS)
    m = mode()
    s["mode"] = m
    if s["since"]:
        s["for_s"] = round(time.time() - s["since"], 1)
    if m == "local":
        cpu = device() == "cpu" or (s.get("device") or "").lower() == "cpu"
        s["expected_s"] = EXPECTED_S["local_cpu"] if cpu else EXPECTED_S["local_warm"] if s.get("warm") else EXPECTED_S["local_cold"]
    return s


# ---- leases: one reader for as long as anything is reading ----------------------------------------------------------

_LEASE_LOCK = threading.Lock()
_LEASES = [0]
_TIMER = [None]
_GEN = [0]              # counts leases taken: a stop decided before a later lease is stale and skipped
_CLOSING = [False]      # set by shutdown(): nothing starts after it (reset by reopen() when a server starts)
_SCOPE_FAIL = {}        # backend name -> why it could not start; not tried again until the last lease ends


def _acquire():
    with _LEASE_LOCK:
        _LEASES[0] += 1
        _GEN[0] += 1
        if _TIMER[0] is not None:
            _TIMER[0].cancel()
            _TIMER[0] = None


def _release(drain_s):
    with _LEASE_LOCK:
        _LEASES[0] -= 1
        if _LEASES[0] > 0:
            return
        _SCOPE_FAIL.clear()
        gen = _GEN[0]
        if drain_s > 0:
            t = threading.Timer(drain_s, _drained, args=(gen,))
            t.daemon = True
            _TIMER[0] = t
            t.start()
            return
    _stop_all(gen=gen)


def _drained(gen=None):
    with _LEASE_LOCK:
        # a timer that was cancelled after it had already woken is no longer the current one (review, 11 December)
        if _LEASES[0] > 0 or _TIMER[0] is not threading.current_thread():
            return
        _TIMER[0] = None
    _stop_all(gen=gen)


def _stale(gen):
    """A stop decided at lease generation `gen` no longer applies: a lease is out, or one was taken since."""
    return _LEASES[0] > 0 or (gen is not None and _GEN[0] != gen)


def _stop_all(force=False, gen=None):
    """Stop every running reader. Outside the lease lock, because stopping a reader can take seconds and
    a day that needs no reader must not wait for it; a backend skips the stop when a lease was taken meanwhile."""
    for b in (_LOCAL,):
        try:
            b.halt() if force else b.stop(gen)
        except Exception as e:      # a failed stop is logged; the ledger sweep tries again next start
            _say(last_error="stopping %s: %s" % (b.name, e))
    with _LEASE_LOCK:
        if force or not _stale(gen):
            _say(state="idle", detail=None, done=0, total=0, warm=False)


@contextlib.contextmanager
def session_scope(drain_s=None):
    """Hold the reader for a block: whatever starts inside it stays up until the block ends (and DRAIN_S after).
    Starts nothing by itself."""
    _acquire()
    try:
        yield
    finally:
        _release(DRAIN_S if drain_s is None else drain_s)


def shutdown():
    """Stop everything now (server exit, atexit). Nothing starts after this, and a reader that is mid-request is
    killed instead of being waited for."""
    with _LEASE_LOCK:
        _CLOSING[0] = True
        if _TIMER[0] is not None:
            _TIMER[0].cancel()
            _TIMER[0] = None
    _stop_all(force=True)


def reopen():
    """A server starting in this process may use the readers again (tests start and stop several)."""
    with _LEASE_LOCK:
        _CLOSING[0] = False
        _SCOPE_FAIL.clear()


def _closing():
    if _CLOSING[0]:
        raise ReaderUnavailable("Kaiju is stopping.")


atexit.register(shutdown)


def decide_noul(reader, items, question, qname):
    """{ref: p}, p the yes-probability of the `noul` question `question` for each (ref, state) in `items`, and the
    checkpoint that answered. Raises ReaderUnavailable with a message for the page when it cannot."""
    if reader not in CHECKPOINTS:
        raise ValueError("unknown reader %r" % reader)
    items = [(str(r), s) for r, s in items]
    m = mode()
    if not items:
        return {}, CHECKPOINTS[reader]
    if m == "off":
        raise ReaderUnavailable("Kaiju's filing readers are off (Setup, Filing readers).")
    if m == "http":
        url = _http_urls()[reader]
        if not url:
            raise ReaderUnavailable("No reader is set for %s (KAIJU_READER_%s_URL)." % (reader, "8K" if reader == READER_8K else "SG"))
        return _http_decide(url, items, question, qname)
    backend = _LOCAL
    _closing()
    with session_scope():
        with _LEASE_LOCK:
            why = _SCOPE_FAIL.get(backend.name)
        if why:                     # it could not start a moment ago in this same read: do not start it twice
            raise ReaderUnavailable(why)
        try:
            got = backend.score(reader, items, question, qname)
        except ReaderUnavailable as e:
            if getattr(e, "start_failed", False):
                with _LEASE_LOCK:
                    _SCOPE_FAIL[backend.name] = str(e)
            raise
    missing = [r for r, _ in items if r not in got]
    if missing:
        raise ReaderUnavailable("The reader answered %d of %d items." % (len(items) - len(missing), len(items)))
    return {r: float(got[r]) for r, _ in items}, CHECKPOINTS[reader]


# ---- an explicit laya-serve (tests, or an install that runs one) ----------------------------------------------------

def _http_health(url):
    try:
        with urllib.request.urlopen(url + "/health", timeout=5) as r:
            h = json.loads(r.read().decode())
        return h["checkpoint"] if h.get("ready") and h.get("checkpoint") else None
    except Exception:
        return None


def _http_decide(url, items, question, qname, batch=32, timeout=120):
    cp = _http_health(url)
    if not cp:
        raise ReaderUnavailable("The reader at %s could not be reached." % url)
    out = {}
    try:
        for i in range(0, len(items), batch):
            part = items[i:i + batch]
            body = {"items": [{"state": s, "questions": {qname: {"type": "noul", "instructions": question}}, "ref": r} for r, s in part]}
            req = urllib.request.Request(url + "/decide_batch", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res = json.loads(resp.read().decode())["results"]
            if len(res) != len(part) or any(x.get("ref") not in (None, r) for (r, _), x in zip(part, res)):
                raise ValueError("answered %d of %d items, or out of order" % (len(res), len(part)))
            for (r, _), x in zip(part, res):
                out[r] = float(x["answers"][qname]["noul"])
    except ReaderUnavailable:
        raise
    except Exception as e:
        raise ReaderUnavailable("The reader at %s failed: %s" % (url, str(e)[:200]))
    return out, cp


# ---- on this computer -----------------------------------------------------------------------------------------------

def _log_path():
    d = os.path.join(settings.data_dir(), "logs")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "readers.log")


def _start_failed(msg):
    """A ReaderUnavailable that means the reader never started: the same read does not try to start it twice."""
    e = ReaderUnavailable(msg)
    e.start_failed = True
    return e


class LocalBackend:
    """reader_worker.py in its own process, one JSON line each way. Its own process so the graphics card's memory
    is all given back when it exits, and so a crash in PyTorch never takes Kaiju down."""

    name = "local"

    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._lines = None
        self._lockfh = None
        self._log = None
        self._id = 0

    def running(self):
        return self._proc is not None and self._proc.poll() is None

    def _start(self):
        _closing()
        py = local_python()
        if not py:
            raise _start_failed("Kaiju's readers are not installed on this computer: open Setup, Filing readers, "
                                "and install them, or choose Off.")
        from . import filelock
        os.makedirs(cache_dir(), exist_ok=True)
        fh = open(os.path.join(cache_dir(), "local_reader.lock"), "a+")
        try:
            try:
                filelock.lock(fh, blocking=False)
            except filelock.Busy:
                _say(state="waiting", detail="Waiting for another Kaiju process to finish reading on this computer")
                filelock.lock(fh)      # two models on a 6 GB card do not fit; the other one stops when it is done
        except BaseException:
            fh.close()
            raise
        self._lockfh = fh
        try:
            _closing()
            env = dict(os.environ, KAIJU_MODELS_DIR=models_dir(), KAIJU_READERS_DEVICE=device(), PYTHONUNBUFFERED="1",
                       HF_HUB_DISABLE_IMPLICIT_TOKEN="1", TOKENIZERS_PARALLELISM="false", PYTHONIOENCODING="utf-8")
            if all(models_present().values()):
                env["HF_HUB_OFFLINE"] = "1"
            self._log = open(_log_path(), "a", encoding="utf-8")
            self._log.write("\n%s starting the local reader with %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), py))
            self._log.flush()
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            self._proc = subprocess.Popen([py, "-u", WORKER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=self._log, text=True, encoding="utf-8", env=env, creationflags=flags)
        except BaseException as e:
            self._stop_locked()
            if isinstance(e, OSError):
                raise _start_failed("Kaiju's reader could not start (%s)." % e)
            raise
        q = queue.Queue()

        def pump(out=self._proc.stdout):
            # this thread alone reads and closes the answers pipe; the stopping thread never touches it
            try:
                for line in out:
                    q.put(line)
            except (OSError, ValueError):
                pass
            finally:
                try:
                    out.close()
                except Exception:
                    pass
                q.put(None)

        threading.Thread(target=pump, daemon=True, name="kaiju-reader-out").start()
        self._lines = q
        _say(state="starting", detail="Starting Kaiju's reader on this computer", backend="local", warm=False)

    def _release_lock(self):
        if self._lockfh is not None:
            try:
                self._lockfh.close()        # closing the handle releases the lock on every system
            except OSError:
                pass
            self._lockfh = None

    def _request(self, req, offset, total):
        self._id += 1
        req = dict(req, id=self._id)
        try:
            self._proc.stdin.write(json.dumps(req) + "\n")
            self._proc.stdin.flush()
        except (OSError, ValueError):
            return None
        while True:
            try:
                line = self._lines.get(timeout=IDLE_TIMEOUT_S)
            except queue.Empty:
                return None
            if line is None:
                return None
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict) or msg.get("id") != self._id:
                continue
            if "progress" in msg:
                _say(state="reading", done=offset + int(msg["progress"]), total=total)
            elif "state" in msg:
                _say(state=msg["state"], detail=msg.get("detail"))
            elif "ok" in msg:
                return msg

    def score(self, reader, items, question, qname):
        with self._lock:
            out = {}
            total = len(items)
            for i in range(0, total, CHUNK):
                part = items[i:i + CHUNK]
                req = {"cmd": "score", "reader": reader, "question": question, "qname": qname, "items": part}
                res = None
                for attempt in (0, 1):                 # a worker that died is restarted once
                    if not self.running():
                        self._stop_locked()
                        self._start()
                    res = self._request(req, i, total)
                    if res is not None:
                        break
                    self._stop_locked()
                if res is None:
                    raise ReaderUnavailable("Kaiju's reader on this computer stopped while reading (see logs/readers.log).")
                if not res.get("ok"):
                    raise ReaderUnavailable("Kaiju's reader on this computer failed: %s" % str(res.get("error"))[:200])
                out.update(res.get("scores") or {})
                _say(state="reading", done=i + len(part), total=total, device=res.get("device"), warm=True,
                     detail="Read %d of %d" % (i + len(part), total))
            return out

    def _stop_locked(self):
        p = self._proc
        self._proc = None
        try:
            if p is not None and p.poll() is None:
                try:
                    p.stdin.write(json.dumps({"cmd": "quit", "id": 0}) + "\n")
                    p.stdin.flush()
                except (OSError, ValueError):
                    pass
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    try:
                        p.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        pass
        finally:
            if p is not None:
                try:
                    p.stdin.close()
                except Exception:
                    pass
            if self._log is not None:
                try:
                    self._log.close()
                except OSError:
                    pass
                self._log = None
            self._release_lock()

    def stop(self, gen=None):
        """The drain's stop: skipped when a lease was taken while it waited for the lock."""
        with self._lock:
            if _stale(gen):
                return
            if self._proc is not None or self._lockfh is not None:
                _say(state="stopping", detail="Stopping Kaiju's reader on this computer")
            self._stop_locked()

    def halt(self):
        """Shutdown's stop: a request in flight is not waited for; killing the worker ends it, and the request's own
        clean-up releases the lock file (it cannot start a new worker once Kaiju is closing)."""
        if self._lock.acquire(timeout=5):
            try:
                self._stop_locked()
            finally:
                self._lock.release()
            return
        p = self._proc
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass


_LOCAL = LocalBackend()
