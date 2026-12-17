"""Run a heavy job on Google Colab and bring the results home (;
upgraded to an earlier tool's `mso/colab.py` standard in Slice 4).

The owner's rules for Colab (colab-compute, 2026-10):
- Stop everything that is started (`colab run` tears down the VM even on
  failure; `finally` sweeps the session if it still lingers).
- Check the compute-unit balance before and after (`usage()` / `balance()`);
  refuse below `BALANCE_FLOOR`; never buy units (`colab pay` never).
- Verify hardware in the job's first step (`[job] started`, CPU/RAM,
  `nvidia-smi` + `torch.cuda.get_device_name(0)` on GPU runtimes).
- Close stdin (`subprocess.DEVNULL`) on every CLI call so a sign-in prompt
  never hangs; catch 401/sign-in prompts immediately (`SignInNeeded`, never
  retried), retry 503/Service Unavailable with backoff (`NoCapacity`), and
  check session liveness during silence (`VMLost`).
- Scope every session listing/sweep strictly by prefix (`kaiju-nightly-*`,
  `kaiju-remote-*`) so concurrent jobs (`kaiju-terms-*`, `mso-*`) are never
  touched.
- Scrub secrets before printing, returning, or writing telemetry.

Two execution modes share this module:
- `run_script(...)` + `pack_script(...)`: preferred single-command `colab run`
  path for nightly cloud jobs (auto-teardown on failure, streaming output,
  silence watchdog, 503 backoff, secret scrubbing).
- `Job(...)`: legacy `new -> upload -> install -> exec -> download -> stop`
  wrapper kept for existing tools (`kaiju/remote.py`, `tools/run_*.py`).

Pure ASCII by project convention.
"""

import base64
import datetime as _dt
import io
import json
import os
import queue
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))

BALANCE_FLOOR = 20.0
BACKOFF = (30, 60, 120)
RETRY_FOR_S = 30 * 60
SILENCE_CHECK_S = 120
NEW_RETRIES, NEW_RETRY_WAIT = 12, 300   # legacy Job.run 503 retries

AUTH_RE = re.compile(
    r"\b401\s+unauthori[sz]ed|\b(?:http|status|code)\b[\s:=]*401\b|authori[sz]ation code|enter the code|unauthori[sz]ed|"
    r"unauthenticated|invalid_grant|re-?authenticate|not logged in|sign in",
    re.I,
)
# A rich-formatted traceback numbers its source lines in a box-drawing gutter ("|   401 |   |   # ..."): the 401 there
# is a line number, not an HTTP status (2026-12-16: it was read as a sign-in failure while every request returned 200).
GUTTER_RE = re.compile(r"^.*\u2502\s*\d+\s*\u2502.*$", re.M)
DNS_RE = re.compile(
    r"name resolution|name or service not known|nameresolutionerror|getaddrinfo|"
    r"failed to resolve|network is unreachable|no address associated",
    re.I,
)
UNITS_RE = re.compile(
    r"(insufficient|exhausted|depleted|not enough|no remaining).{0,40}(compute|units?)|"
    r"(compute|units?).{0,40}(insufficient|exhausted|depleted|ran out|run out)",
    re.I,
)
CAPACITY_503_RE = re.compile(r"\b503\b|Service Unavailable", re.I)
CAPACITY_400_RE = re.compile(r"\b400\b")


class ColabError(RuntimeError):
    pass


class SignInNeeded(ColabError):
    """The Colab OAuth token expired; the owner must run `colab sessions`."""


class BalanceTooLow(ColabError):
    """Compute-unit balance is below the configured safety floor."""


class NoCapacity(ColabError):
    """Colab could not assign the requested runtime (503 exhausted or 400)."""


class VMLost(ColabError):
    """The Colab session vanished while the script was silent."""


class NoHeartbeat(ColabError):
    """The script never wrote its heartbeat file: exec was accepted but nothing ran."""


def cli_path():
    """Locate the `colab` binary dynamically (respects PATH for tests)."""
    found = shutil.which("colab")
    if found:
        return found
    fallback = os.path.expanduser("~/.local/bin/colab")
    return fallback if os.path.exists(fallback) else None


def installed():
    return cli_path() is not None


def _need_cli():
    path = cli_path()
    if not path:
        raise ColabError(
            "the colab CLI is not installed: `uv tool install google-colab-cli`, "
            "then sign in once with `colab sessions` in a terminal"
        )
    return path


def _strip_cli_banner(text):
    return "\n".join(
        l for l in (text or "").splitlines()
        if "new version of Colab CLI" not in l
        and "colab update" not in l
        and "enable_update_check" not in l
    )


def scrub(text, secrets=()):
    """Mask every non-empty secret value in `text` with `***`."""
    if not text or not secrets:
        return text
    out = str(text)
    for s in secrets:
        if s:
            out = out.replace(str(s), "***")
    return out


def is_auth_error(text):
    if not text:
        return False
    text = GUTTER_RE.sub("", text)
    return bool(not DNS_RE.search(text) and AUTH_RE.search(text))


def _quiet(cmd, timeout=90):
    exe = _need_cli()
    try:
        r = subprocess.run(
            [exe] + list(cmd),
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise ColabError("colab %s timed out after %ds" % (" ".join(cmd[:2]), timeout))
    out = _strip_cli_banner(r.stdout + r.stderr)
    if is_auth_error(out):
        raise SignInNeeded(
            "Colab needs you to sign in again: run `colab sessions` in a terminal"
        )
    return r.returncode, out


def _colab(*args, timeout=3600, check=True):
    # stdin is closed so a sign-in prompt fails at once instead of waiting on a terminal forever
    exe = cli_path() or "colab"
    try:
        p = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        msg = "colab %s timed out after %ds" % (" ".join(args[:2]), timeout)
        if check:
            raise ColabError(msg)
        return msg
    out = _strip_cli_banner(p.stdout + p.stderr)
    if check and p.returncode != 0:
        if is_auth_error(out):
            raise SignInNeeded(
                "colab %s failed (401/sign-in): %s" % (" ".join(args[:2]), out[-1000:])
            )
        raise ColabError(
            "colab %s failed (%d): %s" % (" ".join(args[:2]), p.returncode, out[-2000:])
        )
    return out


def usage(timeout=120):
    """`{"balance": float, "rate": float or None}` from `colab usage`."""
    code, out = _quiet(["usage"], timeout=timeout)
    m = re.search(r"Current balance:\s*([\d.]+)", out)
    rate = re.search(r"Usage rate:\s*([\d.]+)", out)
    if code or not m:
        raise ColabError("`colab usage` failed: %s" % out.strip()[-300:])
    return {"balance": float(m.group(1)), "rate": float(rate.group(1)) if rate else None}


def balance():
    """Current compute-unit balance as float, or None when unparseable."""
    out = _colab("usage", timeout=120)
    m = re.search(r"Current balance:\s*([\d.]+)", out)
    return float(m.group(1)) if m else None


def check_balance(floor=BALANCE_FLOOR):
    """Verify current compute-unit balance is at or above `floor`; returns balance."""
    bal = balance()
    if bal is not None and floor is not None and bal < float(floor):
        raise BalanceTooLow(
            "Colab balance is %.2f compute units, below the floor of %.1f; refusing to start"
            % (bal, float(floor))
        )
    return bal


def active_sessions():
    return _colab("sessions", timeout=120, check=False)


def _parse_session_names(out):
    if not out or "No active sessions" in out:
        return []
    bracketed = re.findall(r"^\s*\[([^\]\s]+)\]", out, re.M)
    if bracketed:
        return sorted(set(bracketed))
    # Fallback for CLI versions that print session names without brackets
    found = re.findall(r"\b((?:kaiju|mso)-[A-Za-z0-9_.-]+)", out)
    return sorted(set(found))


def sessions(prefix=None, timeout=90):
    """Active session names, strictly filtered to `prefix` when provided."""
    code, out = _quiet(["sessions"], timeout=timeout)
    if code and "No active sessions" not in out:
        raise ColabError("`colab sessions` failed: %s" % out.strip()[-300:])
    names = _parse_session_names(out)
    if prefix:
        names = [n for n in names if n.startswith(prefix)]
    return names


def stop(session, timeout=120):
    """Stop one named session."""
    return _quiet(["stop", "-s", session], timeout=timeout)


def sweep(prefix, names=None, timeout=120):
    """Stop active sessions matching `prefix` (and in `names` when provided).

    Never touches sessions outside `prefix`. When `names` is given, only
    attributed sessions in `names` are stopped, leaving concurrent runs under
    the same prefix intact. Returns `(stopped, remaining_same_prefix)`.
    """
    if not prefix:
        raise ValueError("sweep requires an explicit session prefix")
    active = sessions(prefix=prefix, timeout=timeout)
    want = set(names) if names is not None else set(active)
    stopped = []
    for s in active:
        if s in want:
            code, _ = stop(s, timeout=timeout)
            if not code:            # a stop that failed stays in `remaining`: never reported as stopped
                stopped.append(s)
    remaining = [s for s in active if s not in set(stopped)]
    return stopped, remaining


def run_script(
    script,
    session,
    gpu=None,
    high_mem=False,
    timeout_s=3600,
    env=None,
    on_line=print,
    on_wait=None,
    silence_check_s=SILENCE_CHECK_S,
    backoff=BACKOFF,
    retry_for_s=RETRY_FOR_S,
    floor=BALANCE_FLOOR,
    secrets=(),
    telemetry_path=None,
    sleep=time.sleep,
    proc_holder=None,
):
    """Run `script` on a fresh Colab VM via `colab run` (auto-teardown even on failure).

    Streams scrubbed output line-by-line, fails fast on `SignInNeeded`, retries
    pre-start 503 capacity errors with backoff, detects vanished VMs via
    `VMLost`, checks balance before/after, and sweeps `session` in `finally`.
    """
    exe = _need_cli()
    bal_before = check_balance(floor=floor) if floor is not None else balance()
    t0 = time.time()
    tel = {
        "session": session,
        "script": os.path.basename(script),
        "gpu_requested": gpu or "CPU",
        "high_mem": bool(high_mem),
        "started": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "balance_before": bal_before,
        "retries_503": 0,
    }
    cmd = [exe, "run", "-s", session, "--timeout", str(int(timeout_s))]
    if gpu:
        cmd += ["--gpu", str(gpu)]
    if high_mem:
        cmd.append("--high-mem")
    for k, v in sorted((env or {}).items()):
        cmd += ["--env", "%s=%s" % (k, v)]
    cmd.append(script)

    # Prefix for liveness/sweep lookups: strip trailing random token when present,
    # keeping exact session name as safe fallback.
    prefix = session.rsplit("-", 1)[0] + "-" if "-" in session else session

    attempt = 0
    rc, out = 1, ""
    try:
        while True:
            attempt += 1
            p = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            if proc_holder is not None:
                proc_holder["proc"] = p
            lines, q = [], queue.Queue()

            def _pump(pipe=p.stdout, dq=q):
                try:
                    for raw in pipe:
                        dq.put(raw)
                finally:
                    dq.put(None)

            threading.Thread(target=_pump, daemon=True).start()
            last = time.time()
            poll_step = min(15.0, max(0.05, float(silence_check_s) / 4.0))
            while True:
                try:
                    raw = q.get(timeout=poll_step)
                except queue.Empty:
                    if (
                        silence_check_s is not None
                        and time.time() - last >= silence_check_s
                        and any("[job] started" in l for l in lines)
                    ):
                        try:
                            alive = session in sessions(prefix=prefix)
                        except SignInNeeded:
                            p.kill()
                            p.wait()
                            raise
                        except ColabError:
                            alive = True
                        if not alive:
                            p.kill()
                            p.wait()
                            raise VMLost(
                                "Colab VM was lost: session %s no longer exists (%.1f min silent)"
                                % (session, (time.time() - last) / 60.0)
                            )
                        last = time.time()
                    continue
                if raw is None:
                    break
                last = time.time()
                clean = scrub(raw.rstrip("\n"), secrets)
                if (
                    "new version of Colab CLI" in clean
                    or "colab update" in clean
                    or "enable_update_check" in clean
                ):
                    continue
                job_line = any("[job] started" in l for l in lines) and not clean.startswith("[colab]")
                lines.append(clean)
                # Only the CLI's own lines can mean a sign-in. Once the job runs, its output is the job's:
                # a data source answering 401 is the job's business, and treating it as ours killed a night.
                if not job_line and is_auth_error(clean):
                    p.kill()
                    p.wait()
                    raise SignInNeeded(
                        "Colab needs you to sign in again: run `colab sessions` in a terminal (line: %s)"
                        % clean[:200]
                    )
                if on_line:
                    on_line(clean)
            p.wait()
            rc = p.returncode
            out = "\n".join(lines)
            started_on_vm = "[job] started" in out
            if rc != 0 and not started_on_vm and CAPACITY_503_RE.search(out):
                waited = time.time() - t0
                if waited >= retry_for_s:
                    raise NoCapacity(
                        "no %s runtime after %.0f min of 503 retries"
                        % (gpu or "CPU", waited / 60.0)
                    )
                delay = backoff[min(attempt - 1, len(backoff) - 1)] if backoff else 30
                tel["retries_503"] = attempt
                if on_wait:
                    on_wait(attempt, delay)
                sleep(delay)
                continue
            if rc != 0 and not started_on_vm and CAPACITY_400_RE.search(out):
                raise NoCapacity(
                    "Colab refused %s assignment (400): %s"
                    % (gpu or "CPU", out.strip()[-300:])
                )
            break
        tel["returncode"] = rc
        tel["stdout"] = out[-20000:]
        return {
            "returncode": rc,
            "stdout": out,
            "session": session,
            "telemetry": tel,
        }
    finally:
        # Belt-and-suspenders: `colab run` stops the VM itself, but if killed mid-run
        # or on network drop, sweep our exact session name without touching others.
        try:
            stopped, left = sweep(prefix=prefix, names=[session])
            if stopped:
                tel["swept"] = stopped
            if session in left:
                tel["still_running"] = session      # the stop failed: say so rather than report it stopped
        except ColabError as e:
            tel["sweep_error"] = str(e)[-300:]
        tel["wall_seconds"] = round(time.time() - t0, 1)
        try:
            bal_after = balance()
        except ColabError:
            bal_after = None
        tel["balance_after"] = bal_after
        if bal_before is not None and bal_after is not None:
            tel["units_used"] = round(bal_before - bal_after, 4)
        try:
            tel["sessions_after"] = sessions(prefix=prefix)
        except ColabError:
            tel["sessions_after"] = []
        if telemetry_path:
            os.makedirs(os.path.dirname(os.path.abspath(telemetry_path)), exist_ok=True)
            tmp = "%s.%d.tmp" % (telemetry_path, os.getpid())
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(scrub(json.dumps(tel, indent=1), secrets))
            os.replace(tmp, telemetry_path)


_PACK_TEMPLATE = r'''# Generated by kaiju.colab.pack_script - do not edit.
import base64, io, os, platform, subprocess, sys, tarfile, tempfile, time

T0 = time.time()
print("[job] started at %s" % time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), flush=True)
print("[job] host=%s cpus=%s python=%s" % (platform.node(), os.cpu_count(), platform.python_version()), flush=True)
try:
    with open("/proc/meminfo") as _f:
        for _ln in _f:
            if _ln.startswith("MemTotal:"):
                print("[job] ram=%s" % _ln.split(":", 1)[1].strip(), flush=True)
                break
except OSError:
    pass
try:
    _smi = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
        capture_output=True, text=True, timeout=20,
    )
    if _smi.returncode == 0 and _smi.stdout.strip():
        print("[job] gpu=%s" % _smi.stdout.strip(), flush=True)
except Exception:
    pass

for _k, _v in EXTRA_ENV.items():
    os.environ[_k] = _v

if PACKAGES and os.environ.get("KAIJU_SKIP_INSTALL") != "1":
    _t = time.time()
    _r = subprocess.run([sys.executable, "-m", "pip", "install", "-q"] + list(PACKAGES),
                        capture_output=True, text=True)
    print("[job] pip install (%d pkgs): %.1fs exit=%d" % (len(PACKAGES), time.time() - _t, _r.returncode), flush=True)
    if _r.returncode:
        print(_r.stdout[-2000:], _r.stderr[-2000:], flush=True)
        sys.exit(2)

WORK = "/content/kaiju-job" if os.path.isdir("/content") else tempfile.mkdtemp(prefix="kaiju-job-")
os.makedirs(WORK, exist_ok=True)
if PAYLOAD:
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(PAYLOAD)), mode="r:gz") as _tar:
        _tar.extractall(WORK, filter="data")
os.chdir(WORK)
if WORK not in sys.path:
    sys.path.insert(0, WORK)
'''


def pack_script(
    out_script,
    body_code,
    files=None,
    packages=(),
    include_kaiju=True,
    extra_env=None,
):
    """Pack a self-contained Python script for `colab run`.

    Embeds `kaiju/` (when `include_kaiju=True`) and any `files` `{arcname: local_path}`
    as a gzipped base64 tarball, prints `[job] started` + hardware telemetry,
    installs `packages`, extracts to `/content/kaiju-job`, and runs `body_code`.
    Returns the base64 payload size in bytes.
    """
    payload = ""
    if include_kaiju or files:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            if include_kaiju:
                def _keep(ti):
                    if "__pycache__" in ti.name or ti.name.endswith(".pyc"):
                        return None
                    return ti
                tar.add(PACKAGE_DIR, arcname="kaiju", filter=_keep)
            for arc, local in (files or {}).items():
                tar.add(local, arcname=arc)
        payload = base64.b64encode(buf.getvalue()).decode("ascii")
    os.makedirs(os.path.dirname(os.path.abspath(out_script)), exist_ok=True)
    with open(out_script, "w", encoding="utf-8") as f:
        f.write("PAYLOAD = %r\n" % payload)
        f.write("PACKAGES = %r\n" % list(packages))
        f.write("EXTRA_ENV = %r\n" % dict(extra_env or {}))
        f.write(_PACK_TEMPLATE)
        f.write("\n# ---- job body ----\n")
        f.write(body_code.rstrip() + "\n")
    return len(payload)


# ---- Legacy Job API (kept intact for kaiju/remote.py and existing tools) ----

def _exec_watched(name, script, timeout, heartbeat, wait, poll=60):
    """`colab exec` that gives up early when the script never starts."""
    exe = cli_path() or "colab"
    args = [exe, "exec", "-s", name, "-f", script, "--timeout", str(timeout)]
    p = subprocess.Popen(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    t0, seen = time.time(), False
    probe = os.path.join(tempfile.mkdtemp(prefix="kaiju-hb-"), "hb")
    try:
        while True:
            try:
                out, _ = p.communicate(timeout=poll)
                break
            except subprocess.TimeoutExpired:
                pass
            el = time.time() - t0
            if el > timeout + 60:
                p.kill()
                raise ColabError("colab exec -s timed out after %ds" % (timeout + 60))
            if not seen and el >= wait:
                try:
                    _colab("download", "-s", name, heartbeat, probe, timeout=120)
                    seen = True
                except ColabError:
                    p.kill()
                    p.communicate()
                    raise NoHeartbeat(
                        "no %s on the VM %ds after the exec began" % (heartbeat, int(el))
                    )
    finally:
        if p.poll() is None:
            p.kill()
        shutil.rmtree(os.path.dirname(probe), ignore_errors=True)
    out = _strip_cli_banner(out)
    if p.returncode != 0:
        if is_auth_error(out):
            raise SignInNeeded("colab exec -s failed (401/sign-in): %s" % out[-1000:])
        raise ColabError("colab exec -s failed (%d): %s" % (p.returncode, out[-2000:]))
    return out


class Job:
    """One Colab job. `inputs` maps local paths to remote paths; `outputs`
    maps remote paths to local paths; `script` is a local .py file."""

    def __init__(
        self,
        name,
        script,
        gpu="T4",
        inputs=None,
        outputs=None,
        packages=(),
        workdir=None,
        high_mem=False,
        heartbeat=None,
        heartbeat_wait=600,
        secrets=(),
    ):
        self.name = "%s-%s" % (name, uuid.uuid4().hex[:6])
        self.script, self.gpu, self.high_mem = script, gpu, high_mem
        self.inputs, self.outputs = dict(inputs or {}), dict(outputs or {})
        self.packages = list(packages)
        self.workdir = workdir or os.path.dirname(os.path.abspath(script))
        self.heartbeat, self.heartbeat_wait = heartbeat, heartbeat_wait
        self.secrets = list(secrets)
        self.telemetry = {"job": self.name, "gpu_requested": gpu, "high_mem": high_mem}

    CHUNK = 1 << 20     # 1 MiB: an 8 MB upload timed out (HTTP 408) on 2026-11-03

    def _upload(self, local, remote):
        """Upload in 1 MiB parts and join them on the VM (big single uploads time out)."""
        size = os.path.getsize(local)
        if size <= self.CHUNK:
            _colab("upload", "-s", self.name, local, remote, timeout=600)
            return
        parts = []
        with open(local, "rb") as f, tempfile.TemporaryDirectory() as tmp:
            i = 0
            while True:
                block = f.read(self.CHUNK)
                if not block:
                    break
                p = os.path.join(tmp, "part%05d" % i)
                with open(p, "wb") as out:
                    out.write(block)
                rp = "%s.part%05d" % (remote, i)
                _colab("upload", "-s", self.name, p, rp, timeout=600)
                parts.append(rp)
                i += 1
            joiner = os.path.join(tmp, "join.py")
            with open(joiner, "w") as j:
                j.write(
                    "import os\nparts=%r\nif all(os.path.exists(p) for p in parts):\n"
                    "    with open(%r,'wb') as o:\n        for p in parts:\n"
                    "            o.write(open(p,'rb').read())\n    for p in parts:\n        os.remove(p)\n"
                    "print('joined', os.path.getsize(%r))\n" % (parts, remote, remote)
                )
            try:
                out = _colab("exec", "-s", self.name, "-f", joiner, "--timeout", "300", timeout=600)
            except ColabError:
                self.telemetry["join_retries"] = self.telemetry.get("join_retries", 0) + 1
                out = _colab("exec", "-s", self.name, "-f", joiner, "--timeout", "300", timeout=600)
        if str(size) not in out:
            raise ColabError("join of %s gave %r, expected %d bytes" % (remote, out[-200:], size))

    def _salvage(self):
        got = []
        for remote, local in self.outputs.items():
            os.makedirs(os.path.dirname(os.path.abspath(local)), exist_ok=True)
            try:
                _colab("download", "-s", self.name, remote, local, timeout=600)
                got.append(remote)
            except ColabError:
                pass
        return got

    def run(self, timeout=3 * 3600):
        t0 = time.time()
        self.telemetry["started"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
        self.telemetry["balance_before"] = balance()
        created = False
        try:
            args = ["new", "-s", self.name]
            if self.gpu:
                args += ["--gpu", self.gpu]
            if self.high_mem:
                args += ["--high-mem"]
            # Set before `new`: a `new` that times out may already have started the machine, so the stop
            # below must run whatever happens next. Stopping a session that never started fails harmlessly.
            created = True
            for attempt in range(NEW_RETRIES + 1):
                try:
                    self.telemetry["new"] = _colab(*args, timeout=900)[-500:]
                    break
                except SignInNeeded:
                    raise
                except ColabError as e:
                    if "Unavailable" not in str(e) or attempt == NEW_RETRIES:
                        raise
                    self.telemetry["new_retries"] = attempt + 1
                    time.sleep(NEW_RETRY_WAIT)
            for local, remote in self.inputs.items():
                self._upload(local, remote)
            if self.packages:
                self.telemetry["install"] = _colab(
                    "install", "-s", self.name, *self.packages, timeout=1800
                )[-1000:]
            t1 = time.time()
            try:
                if self.heartbeat:
                    out = _exec_watched(self.name, self.script, timeout, self.heartbeat, self.heartbeat_wait)
                else:
                    out = _colab(
                        "exec", "-s", self.name, "-f", self.script,
                        "--timeout", str(timeout), timeout=timeout + 60,
                    )
            except ColabError as e:
                self.telemetry["exec_error"] = scrub(str(e), self.secrets)[-500:]
                self.telemetry["salvaged"] = self._salvage()
                raise
            out = scrub(out, self.secrets)
            self.telemetry["exec_seconds"] = round(time.time() - t1, 1)
            self.telemetry["stdout"] = out
            for remote, local in self.outputs.items():
                os.makedirs(os.path.dirname(os.path.abspath(local)), exist_ok=True)
                _colab("download", "-s", self.name, remote, local, timeout=3600)
            return out
        finally:
            if created:
                try:
                    self.telemetry["stop"] = _colab("stop", "-s", self.name, timeout=300)[-300:]
                except ColabError as e:
                    # A stop that failed is not reported as stopped: look whether the machine is still there.
                    self.telemetry["stop"] = str(e)[-300:]
                    try:
                        if self.name in _parse_session_names(_colab("sessions", timeout=90, check=False)):
                            self.telemetry["still_running"] = self.name
                    except Exception as e2:
                        self.telemetry["stop_unverified"] = str(e2)[-300:]
            self.telemetry["wall_seconds"] = round(time.time() - t0, 1)
            try:
                self.telemetry["balance_after"] = balance()
            except ColabError:
                self.telemetry["balance_after"] = None
            if (
                self.telemetry["balance_before"] is not None
                and self.telemetry["balance_after"] is not None
            ):
                self.telemetry["units_used"] = round(
                    self.telemetry["balance_before"] - self.telemetry["balance_after"], 3
                )
            self.telemetry["sessions_after"] = active_sessions()[-300:]
            path = os.path.join(self.workdir, "%s.telemetry.json" % self.name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(scrub(json.dumps(self.telemetry, indent=1), self.secrets))
            self.telemetry_path = path
