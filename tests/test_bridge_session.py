"""The MCP bridge re-opens its session when the server restarts (2026-11-04).

Found live: after Kaiju restarted, every tool call through an already-open
bridge failed with HTTP 404 "Session not found", because the bridge kept the
dead server's session id. A stub HTTP server stands in for Kaiju: it issues
session ids, can "restart" (forget them), and answers 404 for an unknown one,
which is what the real streamable-HTTP transport does.
"""

import http.server
import json
import os
import subprocess
import sys
import threading

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Stub(http.server.BaseHTTPRequestHandler):
    sessions, counter, log = set(), [0], []

    def log_message(self, *a):
        pass

    def do_GET(self):                      # /api/health
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        sid = self.headers.get("Mcp-Session-Id")
        Stub.log.append((msg.get("method"), sid))
        if msg.get("method") == "initialize":
            Stub.counter[0] += 1
            sid = "s%d" % Stub.counter[0]
            Stub.sessions.add(sid)
        elif sid not in Stub.sessions:
            body = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Session not found"}}'
            self.send_response(404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if "id" not in msg:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"sid": sid}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("mcp-session-id", sid)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_bridge_reinitializes_after_server_restart():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = dict(os.environ, KAIJU_PORT=str(srv.server_address[1]))
    p = subprocess.Popen([sys.executable, os.path.join(REPO, "tools", "kaiju_bridge.py")], env=env,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

    def send(obj):
        p.stdin.write(json.dumps(obj) + "\n")
        p.stdin.flush()
        return json.loads(p.stdout.readline()) if "id" in obj else None

    try:
        assert send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["result"]["sid"] == "s1"
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["sid"] == "s1"

        Stub.sessions.clear()               # the server restarts and forgets s1

        out = send({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        assert "error" not in out, out
        assert out["id"] == 3 and out["result"]["sid"] == "s2"
        # The handshake was replayed in order before the retry.
        assert Stub.log[-4:] == [("tools/list", "s1"), ("initialize", None),
                                 ("notifications/initialized", "s2"), ("tools/list", "s2")]
    finally:
        p.stdin.close()
        p.wait(timeout=10)
        srv.shutdown()
