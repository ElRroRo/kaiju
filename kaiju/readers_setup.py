"""The setup screen's "Filing readers" step (kaiju.readers; owner, 11 December 2026).

  state()       the chosen mode, what this computer has (graphics card, the readers' Python, both models), the
                local install's progress.
  prepare()     installs the readers on this computer in the background: their own Python environment (laya and
                PyTorch, apart from Kaiju's), then both models from Hugging Face.

Pure ASCII.
"""
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time

from . import readers, settings

TORCH_CUDA_INDEX = "https://download.pytorch.org/whl/cu128"     # Windows: PyPI's torch has no CUDA there
TORCH_CPU_INDEX = "https://download.pytorch.org/whl/cpu"        # Linux without NVIDIA: skips gigabytes of CUDA
_HW = {}


def hardware():
    """What the local readers would run on: an NVIDIA card (name, memory), Apple silicon, or the processor."""
    if "v" in _HW:
        return _HW["v"]
    v = {"kind": "cpu", "name": platform.processor() or platform.machine(), "memory_mib": None, "supported": True}
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            r = subprocess.run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
            line = (r.stdout or "").strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else ""
            if line:
                name, mem = [x.strip() for x in line.split(",")[:2]]
                v = {"kind": "cuda", "name": name, "memory_mib": int(float(mem)), "supported": True}
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            pass
    elif sys.platform == "darwin" and platform.machine() == "arm64":
        v = {"kind": "mps", "name": "Apple silicon", "memory_mib": None, "supported": True}
    elif sys.platform == "darwin" and platform.machine() == "x86_64":
        v = {"kind": "cpu", "name": platform.processor() or platform.machine(), "memory_mib": None,
             "supported": False,
             "unsupported_reason": "PyTorch does not publish wheels for Intel Macs (macOS x86_64) on Python 3.13. "
                                   "Choose Off: a day's 8-Ks are then ordered by their item codes alone."}
    _HW["v"] = v
    return v


def _uv():
    """uv where start.sh / start.bat put it. On Windows start.bat installs uv.exe without adding it to the server's
    PATH, so the file name matters."""
    names = ("uv.exe", "uv") if os.name == "nt" else ("uv", "uv.exe")
    found = [shutil.which("uv")]
    if sys.platform == "darwin":
        found += ["/opt/homebrew/bin/uv", "/usr/local/bin/uv"]
    elif os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA") or ""
        if local_app:
            import glob
            found.append(os.path.join(local_app, "Microsoft", "WinGet", "Links", "uv.exe"))
            found += sorted(glob.glob(os.path.join(local_app, "Microsoft", "WinGet", "Packages", "astral-sh.uv*", "uv.exe")))
    found += [os.path.expanduser("~/%s/%s" % (d, n)) for d in (".local/bin", ".cargo/bin") for n in names]
    for p in found:
        if p and os.path.isfile(p):
            return p
    return None


def state():
    c = readers.config()
    py = readers.local_python()
    return {"mode": readers.mode(), "chosen": c.get("mode") in readers.MODES, "device": readers.device(),
            "hardware": hardware(),
            "local": {"python": py, "own_env": bool(py) and os.path.normpath(py) == os.path.normpath(readers._venv_python()),
                      "models": readers.models_present(), "models_dir": readers.models_dir(), "uv": bool(_uv())},
            "prepare": _RUN.view(), "status": readers.status()}


class _Run:
    """The local install, in a thread of the server, mirrored to logs/readers-setup.json so a reload shows it."""

    def __init__(self):
        self.lock = threading.Lock()
        self.thread = None
        self.data = None

    def _path(self):
        return os.path.join(settings.data_dir(), "logs", "readers-setup.json")

    def view(self):
        with self.lock:
            if self.data is None:
                try:
                    with open(self._path(), encoding="utf-8") as f:
                        self.data = json.load(f)
                    if self.data.get("state") == "running" and not (self.thread and self.thread.is_alive()):
                        self.data["state"] = "interrupted"
                except (OSError, ValueError):
                    return None
            return json.loads(json.dumps(self.data))

    def _write(self):
        p = self._path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1)
        os.replace(tmp, p)

    def start(self, steps=None):
        steps = steps or STEPS
        with self.lock:                 # two clicks at once start one install
            if not (self.thread and self.thread.is_alive()):
                self.data = {"state": "running", "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                             "steps": [{"id": sid, "name": name, "state": "waiting"} for sid, name, _ in steps]}
                self._write()
                self.thread = threading.Thread(target=self._go, args=(steps,), daemon=True)
                self.thread.start()
        return self.view()

    def _go(self, steps):
        failed = False
        for i, (_, _, fn) in enumerate(steps):
            with self.lock:
                row = self.data["steps"][i]
                row["state"] = "skipped" if failed else "running"
                self._write()
            if failed:
                continue
            t0 = time.time()
            try:
                res, why = fn() or {}, None
            except Exception as e:
                res, why = None, str(e)[-400:]
                failed = True
            with self.lock:             # the page reads this while it is written
                if why is None:
                    row.update(res)
                    row["state"] = "done"
                else:
                    row.update(state="failed", why=why)
                row["seconds"] = round(time.time() - t0)
                self._write()
        with self.lock:
            self.data["state"] = "failed" if failed else "done"
            self.data["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            self._write()


def _run(cmd, timeout=3600):
    log = os.path.join(settings.data_dir(), "logs", "readers-setup.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "a", encoding="utf-8") as f:
        f.write("\n$ %s\n" % " ".join(cmd))
        f.flush()
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=f, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        f.write(r.stdout or "")
    if r.returncode:
        raise RuntimeError("%s failed (exit %d); the log is logs/readers-setup.log in the store folder"
                           % (os.path.basename(cmd[0]), r.returncode))
    return r.stdout or ""


def _make_env():
    """The readers' own Python 3.13 environment, with laya and PyTorch for this computer's hardware."""
    if sys.platform == "darwin" and platform.machine() == "x86_64":
        raise RuntimeError(
            "PyTorch does not publish wheels for Intel Macs (macOS x86_64) on Python 3.13. "
            "Choose Off in Setup -> Filing readers: a day's 8-Ks are then ordered by their item codes alone."
        )
    venv, py = readers.venv_dir(), readers._venv_python()
    uv = _uv()
    if not os.path.isfile(py):
        if uv:
            _run([uv, "venv", "-q", "-p", "3.13", venv], timeout=1800)
        else:
            _run([sys.executable, "-m", "venv", venv], timeout=600)
    hw = hardware()
    index = None
    if hw["kind"] == "cuda" and os.name == "nt":
        index = TORCH_CUDA_INDEX
    elif hw["kind"] == "cpu" and sys.platform.startswith("linux"):
        index = TORCH_CPU_INDEX
    pip = [uv, "pip", "install", "-q", "--python", py] if uv else [py, "-m", "pip", "install", "-q"]
    ready = readers.venv_ready_file()
    if os.path.exists(ready):
        os.remove(ready)
    _run(pip + ["torch"] + (["--index-url", index] if index else []), timeout=3600)
    # laya must not swap the PyTorch build just installed (CUDA on Windows, CPU-only on Linux) for PyPI's own: the
    # installed version, local tag and all, is held as a constraint
    ver = torch_pin(py)
    cons = os.path.join(venv, "kaiju-torch-constraint.txt")
    with open(cons, "w", encoding="utf-8") as f:
        f.write("torch==%s\n" % ver)
    extra = (["--extra-index-url", index] + (["--index-strategy", "unsafe-best-match"] if uv else [])) if index else []
    _run(pip + [readers.LAYA_PIN, "huggingface_hub", "-c", cons] + extra, timeout=1800)
    got = json.loads(_run([py, readers.WORKER, "check"], timeout=600).strip().splitlines()[-1])
    with open(ready, "w", encoding="utf-8") as f:       # only a finished, checked environment counts as installed
        json.dump({"torch": ver, "device": got.get("device"), "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, f)
    return {"python": py, "device": got.get("device"), "torch": got.get("torch")}


def torch_pin(py):
    """The installed PyTorch as its package index lists it, for the constraint. Not `torch.__version__`: PyPI's Linux
    wheel is listed as 2.15.0 but reports 2.15.0+cu132, and a pin on that matches nothing (live, 11 December 2026)."""
    out = _run([py, "-c", "import importlib.metadata as m; print(m.version('torch'))"], timeout=300)
    return out.strip().splitlines()[-1]


def _download():
    py = readers.local_python() or readers._venv_python()
    env = dict(os.environ, KAIJU_MODELS_DIR=readers.models_dir(), HF_HUB_DISABLE_IMPLICIT_TOKEN="1")
    log = os.path.join(settings.data_dir(), "logs", "readers-setup.log")
    with open(log, "a", encoding="utf-8") as f:
        r = subprocess.run([py, readers.WORKER, "download"], stdout=subprocess.PIPE, stderr=f, text=True,
                           timeout=7200, env=env, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise RuntimeError("the models did not download (exit %d); the log is logs/readers-setup.log" % r.returncode)
    return {"models": readers.models_present()}


STEPS = [("env", "Python environment with laya and PyTorch", _make_env),
         ("models", "kaiju-distill-1 and typed-decisions, about 0.8 GB each", _download)]
_RUN = _Run()


def prepare():
    return _RUN.start()
