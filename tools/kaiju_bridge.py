"""stdio <-> HTTP relay for Kaiju's MCP surface, and the thing that starts it.

A design decision. The owner asked for a server that is simply *there* when an
agent reaches for it, including at three in the morning with nothing else
running. A design decision had already put the MCP tools **inside** `kaiju.server`,
and a process cannot start itself, so something outside it has to.

This is that something, and it is deliberately the least it can be:

    1. is 127.0.0.1:8791 open?  no -> start `kaiju.server`, wait for
       /api/health to answer with a populated store
    2. read a JSON-RPC line from stdin
    3. POST it to http://127.0.0.1:8791/mcp/
    4. write the reply to stdout

That is the whole program. **It knows nothing about Kaiju** - not a tool name,
not an endpoint, not a schema. Every tool still runs in-process inside the
server, touching `read.py` and `ontology.py` directly, so a design decision survives
intact and nothing but the server ever holds `kaiju_meta.duckdb`.

**Its spawn surface is exactly one hardcoded command and no argument ever comes
from an agent.** That is the whole answer to "an agent that can spawn processes
is a larger surface than one that can read parquet".

A launcher that checks the port before starting anything returns "already running",
so this cannot collide with one - whoever gets there first wins and the other no-ops.

Stdlib only, on purpose: the bridge must run under whichever interpreter a
client happens to invoke it with.

    "kaiju": {
      "command": "<venv>/bin/python",          (Windows: <venv>\\Scripts\\python.exe)
      "args": ["<kaiju>/tools/kaiju_bridge.py"]
    }

Pure ASCII by project convention.
"""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

HOST = os.environ.get("KAIJU_HOST", "127.0.0.1")
PORT = int(os.environ.get("KAIJU_PORT", "8791"))
URL = "http://%s:%d/mcp/" % (HOST, PORT)
HEALTH = "http://%s:%d/api/health" % (HOST, PORT)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
START_TIMEOUT_S = 40
REQUEST_TIMEOUT_S = 300


def log(msg):
    """stderr only. A stray byte on stdout corrupts the JSON-RPC stream."""
    sys.stderr.write("[kaiju-bridge] %s\n" % msg)
    sys.stderr.flush()


def port_open(host=HOST, port=PORT, timeout=0.35):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex((host, port)) == 0


def interpreter():
    """The interpreter that has Kaiju's dependencies, preferring no console.

    `pythonw.exe` keeps a window from flashing up when a client spawns this in
    the background; `python.exe` is the fallback because a missing pythonw is
    an inconvenience and a missing interpreter is a failure.
    """
    env = os.environ.get("KAIJU_PY")
    if env and os.path.isfile(env):
        return env
    venv = os.path.join(os.path.dirname(REPO), "Kaiju's venv")
    for sub, name in (("Scripts", "pythonw.exe"), ("Scripts", "python.exe"),
                      ("bin", "python")):
        path = os.path.join(venv, sub, name)
        if os.path.isfile(path):
            return path
    return sys.executable


def health():
    """Structured health, never a status code - the map's standing principle.

    A server that answers 200 over an empty store is the same lie a dead-but-200
    dataflow tells, so the bridge waits for a populated store rather than for a
    socket.
    """
    try:
        with urllib.request.urlopen(HEALTH, timeout=4) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def ensure_server():
    """Start `kaiju.server` if it is not already answering. Idempotent."""
    h = health()
    if h and h.get("ok"):
        return True
    if port_open():
        # Something holds the port but is not healthy. Starting a second one
        # would only fail to bind, so say what is true and let the caller see
        # the real error rather than a timeout.
        log("port %d is occupied but /api/health is not ok" % PORT)
        return False

    cmd = [interpreter(), "-m", "kaiju.server"]
    log("starting %s" % " ".join(cmd))
    flags, detach = 0, {}
    if os.name == "nt":
        flags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                 | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        # Its own session, so the server outlives the client that started it:
        # a client closing its process group must not take Kaiju down with it.
        detach = {"start_new_session": True}
    try:
        subprocess.Popen(cmd, cwd=REPO, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=flags,
                         **detach)
    except Exception as e:
        log("could not start the server: %s" % e)
        return False

    deadline = time.time() + START_TIMEOUT_S
    while time.time() < deadline:
        h = health()
        if h and h.get("ok"):
            log("server up: %d series across %d sources"
                % (h["store"]["series"], len(h["store"]["sources"])))
            return True
        time.sleep(0.5)
    log("server did not become healthy within %ds" % START_TIMEOUT_S)
    return False


def error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id,
            "error": {"code": code, "message": message}}


def relay(raw, state):
    """POST one JSON-RPC message and return the reply, or None for a notification."""
    req = urllib.request.Request(URL, data=raw.encode("utf-8"), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/event-stream")
    if state.get("session"):
        req.add_header("Mcp-Session-Id", state["session"])
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as r:
        sid = r.headers.get("mcp-session-id")
        if sid:
            state["session"] = sid
        body = r.read().decode("utf-8", "replace")
    if not body.strip():
        return None                      # 202 for a notification
    # The server is mounted with json_response=True, so this is a plain JSON
    # body. An event stream is handled anyway rather than trusted not to
    # appear: a transport change should degrade, not corrupt the stream.
    stripped = body.lstrip()
    if stripped.startswith("event:") or stripped.startswith("data:"):
        for line in body.splitlines():
            if line.startswith("data:"):
                return line[5:].strip()
        return None
    return body


def main():
    state = {"session": None}
    started = ensure_server()
    if not started:
        log("continuing anyway; requests will report the failure per message")

    stdin = sys.stdin
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            sys.stdout.write(json.dumps(error(None, -32700,
                                              "bridge: invalid JSON")) + "\n")
            sys.stdout.flush()
            continue
        msg_id = msg.get("id")
        try:
            if not port_open():
                # It died mid-session, or never started. Try once more here so
                # a long-lived client recovers without being restarted.
                ensure_server()
            if msg.get("method") == "initialize":
                state["init"] = line         # kept to re-open a session after a restart
            try:
                out = relay(line, state)
            except urllib.error.HTTPError as e:
                if e.code != 404 or not state.get("session") or not state.get("init"):
                    raise
                # The server restarted and forgot our session ("Session not
                # found"). Open a new one with the client's own handshake and
                # send the message again, so the client never has to reconnect.
                log("session lost (server restarted?); re-initializing")
                state["session"] = None
                relay(state["init"], state)
                relay(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}), state)
                out = relay(line, state)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            out = json.dumps(error(msg_id, -32000,
                                   "bridge: Kaiju returned HTTP %s: %s"
                                   % (e.code, detail)))
        except Exception as e:
            out = json.dumps(error(
                msg_id, -32000,
                "bridge: could not reach Kaiju on %s (%s). The server may have "
                "failed to start; check kaiju-data/logs or start it with "
                "`python -m kaiju.server`." % (URL, e)))
        if out is None:
            continue                     # notification: nothing to write back
        sys.stdout.write(out.rstrip("\n") + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
