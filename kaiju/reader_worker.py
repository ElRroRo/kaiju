"""Kaiju's two filing readers, run apart from Kaiju (owner, 11 December 2026; plan:
`~/kaiju-research-data/readers-plan/plan.md`, a reviewer).

- `8k`: Kaiju's own 8-K reader, `kaiju-distill-1` (Hugging Face `RoRoJon/kaiju-distill-1`, MIT), half precision on a
  graphics card, as the old laya-serve instance on port 11437 ran it.
- `smallgroup`: the published Laya checkpoint `typed-decisions` (`convaiinnovations/laya`, Apache-2.0), as a shared
  laya-serve on port 11436 ran it.

Both answer exactly as laya-serve did: the same checkpoints, the same `truncate_state` (copied from laya-serve's
serve.py), the same `Agent.system_one` call, so the scores Kaiju keeps per day stay valid whichever way they were made.

This file imports nothing from Kaiju. It runs as a process Kaiju starts on this computer (`python reader_worker.py`),
one JSON request per line on stdin and one JSON answer per line on stdout. (Running inside a Colab kernel was archived
on 2026-12-17 with the rest of the cloud work; tag `cloud-archive-2026-12-17`.)
Pure ASCII.
"""
import os
import sys

if globals().get("__file__"):
    # run as a script from kaiju/, whose calendar.py and profile.py would shadow the standard library's
    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _here]

import json  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

MAX_STATE_CHARS = 2600          # laya-serve's LAYA_MAX_STATE_CHARS default
READERS = {
    "8k": {"checkpoint": "kaiju-distill-1", "repo": "RoRoJon/kaiju-distill-1", "subfolder": None, "half": True},
    "smallgroup": {"checkpoint": "typed-decisions", "repo": "convaiinnovations/laya", "subfolder": "typed-decisions",
                   "half": False},
}
WARMUP = ({"text": "warmup"}, {"ok": {"type": "noul", "instructions": "Is `text` a warmup string?"}})
SMALL_GPU_BYTES = 8 * 1024 ** 3   # under this, one model is kept loaded at a time

_AGENTS = {}
_LOCK = threading.RLock()


def truncate_state(state):
    """laya-serve's serve.py truncate_state, unchanged: short scalar fields first, the long one cut to the budget."""
    out = {}
    budget = MAX_STATE_CHARS
    truncated = False
    items = sorted(state.items(), key=lambda kv: len(str(kv[1])))
    for key, value in items:
        text = value if isinstance(value, str) else str(value)
        if len(text) <= budget:
            out[key] = text
            budget -= len(text)
        else:
            out[key] = text[:budget] + " [...truncated]" if budget > 40 else ""
            truncated = True
            budget = 0
    return out, truncated


def models_dir():
    """Where the checkpoints are kept: KAIJU_MODELS_DIR, else the user's cache folder (never the store)."""
    d = os.environ.get("KAIJU_MODELS_DIR")
    if d:
        return os.path.expanduser(d)
    if os.name == "nt":
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "kaiju", "models")
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "kaiju", "models")


def checkpoint_dir(reader, say=None):
    """The checkpoint's folder on disk, downloaded from Hugging Face the first time (anonymously: both models
    are public)."""
    spec = READERS[reader]
    base = os.path.join(models_dir(), spec["checkpoint"])
    path = os.path.join(base, spec["subfolder"]) if spec["subfolder"] else base
    if os.path.isfile(os.path.join(path, "model.safetensors")):
        return path
    os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
    if say:
        say("downloading", "Downloading %s from Hugging Face" % spec["checkpoint"])
    from huggingface_hub import snapshot_download
    kw = {"local_dir": base, "token": False}
    if spec["subfolder"]:
        kw["allow_patterns"] = ["%s/*" % spec["subfolder"]]
    snapshot_download(spec["repo"], **kw)
    if not os.path.isfile(os.path.join(path, "model.safetensors")):
        raise RuntimeError("%s downloaded but has no model.safetensors in %s" % (spec["repo"], path))
    return path


def _device():
    want = (os.environ.get("KAIJU_READERS_DEVICE") or "auto").lower()
    import torch
    if want in ("cuda", "mps", "cpu"):
        return want
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _small_gpu(device):
    if device != "cuda":
        return device == "cpu"
    import torch
    return torch.cuda.get_device_properties(0).total_memory < SMALL_GPU_BYTES


def agent(reader, say=None):
    """The loaded model for `reader`; on a small graphics card the other one is unloaded first."""
    with _LOCK:
        if reader in _AGENTS:
            return _AGENTS[reader]
        path = checkpoint_dir(reader, say)
        device = _device()
        if _small_gpu(device):
            for other in list(_AGENTS):
                del _AGENTS[other]
            if device == "cuda":
                import gc
                import torch
                gc.collect()
                torch.cuda.empty_cache()
        if say:
            say("loading", "Loading %s on %s" % (READERS[reader]["checkpoint"], device))
        from laya.agent import Agent
        a = Agent(path, device=device)
        if READERS[reader]["half"] and device == "cuda":
            a.model.half()
        a.system_one(*WARMUP)
        _AGENTS[reader] = a
        return a


def device_name():
    try:
        import torch
        if torch.cuda.is_available():
            return torch.cuda.get_device_name(0)
    except Exception:
        pass
    return _device() if "torch" in sys.modules else "cpu"


def score(reader, question, qname, items, say=None, progress=None):
    """{ref: p} for [(ref, state), ...]: the yes-probability of one `noul` question, item by item as laya-serve did."""
    a = agent(reader, say)
    if say:
        say("reading", "Reading %d items on %s" % (len(items), device_name()))
    q = {qname: {"type": "noul", "instructions": question}}
    out = {}
    for i, (ref, st) in enumerate(items, 1):
        s, _ = truncate_state(st)
        raw = a.system_one(s, q)
        out[ref] = float(raw.get("answers", raw)[qname]["noul"])
        if progress and (i % 32 == 0 or i == len(items)):
            progress(i, len(items))
    return out


# ---- as a process on this computer ----------------------------------------------------------------------------------

def _send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            _send({"id": None, "ok": False, "error": "not JSON"})
            continue
        rid = req.get("id")
        if req.get("cmd") == "quit":
            _send({"id": rid, "ok": True})
            return
        if req.get("cmd") == "ping":
            _send({"id": rid, "ok": True, "pid": os.getpid()})
            continue
        try:
            def say(state, detail, rid=rid):
                _send({"id": rid, "state": state, "detail": detail})

            def progress(done, total, rid=rid):
                _send({"id": rid, "progress": done, "total": total})

            scores = score(req["reader"], req["question"], req["qname"], [tuple(x) for x in req["items"]],
                           say=say, progress=progress)
            _send({"id": rid, "ok": True, "checkpoint": READERS[req["reader"]]["checkpoint"],
                   "device": device_name(), "scores": scores})
        except Exception as e:
            _send({"id": rid, "ok": False, "error": "%s: %s" % (type(e).__name__, e)})


def cli(argv):
    """`download`: both checkpoints into the models folder, one JSON line per step. `check`: what this Python has."""
    if argv[:1] == ["download"]:
        for r in READERS:
            t0 = time.time()
            p = checkpoint_dir(r)
            print(json.dumps({"reader": r, "path": p, "seconds": round(time.time() - t0, 1)}), flush=True)
        return 0
    if argv[:1] == ["check"]:
        import torch
        import laya  # noqa: F401
        d = _device()
        print(json.dumps({"torch": torch.__version__, "device": d, "name": device_name(),
                          "memory_mib": (torch.cuda.get_device_properties(0).total_memory // 2 ** 20) if d == "cuda" else None}),
              flush=True)
        return 0
    return None


if __name__ == "__main__" and sys.argv[1:2] in (["download"], ["check"]):
    sys.exit(cli(sys.argv[1:]))

if __name__ == "__main__":
    # The answers get their own copy of the pipe; file descriptor 1 itself is pointed at stderr, so whatever a library
    # prints, from Python or from C, goes to the log and never into the answers (review, 11 December).
    sys.stdout.flush()
    _ANSWERS = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def _send(obj):                   # noqa: F811 - the answers go to the real stdout only
        _ANSWERS.write(json.dumps(obj) + "\n")
        _ANSWERS.flush()

    main()
