"""Drive Kaiju's MCP surface over HTTP and fail on anything that is not right.

The sibling of `tools/check_ui.py`, and it carries that checker's scar. A UI
probe drove the upkeep screen, accepted a `confirm()`, and **retired 2,032 live
series** - every GSW, OFR and PortWatch series among them - recovered only
because retirement is reversible by design.

So a design decision makes this a rule rather than a lesson: **this checker
cannot write.** It holds an allowlist of read-only tools and refuses itself if
it ever tries to call anything else. The queueing behaviour is not exercised
here at all; it is proved in `tests/test_pending_queue.py` against a temporary
store, because a check that proves a guard by tripping it on live data has
already done the damage it was checking for.

What it does assert, in the order the failures matter:

  1. The MCP app is mounted and answers `initialize` - and answers a SECOND
     request too, which is the design's first named risk: a session manager
     that is not wired into the app's lifespan works exactly once.
  2. Every tool advertises itself, and every mutating one says QUEUED in its
     own description, so a model reading the list cannot mistake one for a
     direct write.
  3. `kaiju_scan` returns `fdr_significant`, because that is the single most
     droppable and most load-bearing field Kaiju produces.
  4. The SQL sandbox refuses `ATTACH` (which would take the ingest lock and
     stop the nightly run) and refuses to read a file outside the store.
  5. Rewind survives a second call - the design's third named risk. A client
     that reconnects per call would silently reset to today.

    python tools/check_mcp.py                 # against a running 8791
    python tools/check_mcp.py --url http://localhost:8800/mcp

Pure ASCII by project convention.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request

PROTOCOL = "2025-06-18"

# A design decision. Anything not in here is refused by the checker itself, before
# the request is built, so a future edit cannot quietly add a write.
READ_ONLY_TOOLS = {
    "kaiju_guide", "kaiju_health", "kaiju_scan", "kaiju_series",
    "kaiju_observations", "kaiju_dossier", "kaiju_transmission",
    "kaiju_propagate", "kaiju_entities", "kaiju_query", "kaiju_query_tables",
    "kaiju_calendar", "kaiju_nowcast", "kaiju_cohorts", "kaiju_credibility",
    "kaiju_sources", "kaiju_profile", "kaiju_asserted", "kaiju_suggested",
    "kaiju_retired", "kaiju_canvas_list", "kaiju_canvas_get",
    "kaiju_canvas_drift", "kaiju_pending", "kaiju_agent_interest",
    "kaiju_api",
    # Second slice. All four read and none writes: `kaiju_falsify` derives a
    # watch list without storing it, and `kaiju_verdicts` reads a table only
    # the cockpit writes to - an agent cannot record a verdict, because a
    # verdict is the owner staking their judgement in exactly the way
    # `asserted` means they staked their name.
    "kaiju_entities_dense", "kaiju_entity", "kaiju_scenario",
    "kaiju_falsify", "kaiju_verdicts",
}

# `kaiju_rewind` and `kaiju_identify` change session state only - no store, no
# graph, no file. Kept separate so the allowlist above stays a plain statement
# about reads.
SESSION_TOOLS = {"kaiju_rewind", "kaiju_identify"}

MUST_SAY_QUEUED = {
    "kaiju_retire", "kaiju_restore", "kaiju_retire_category", "kaiju_assert",
    "kaiju_retract", "kaiju_promote_suggested", "kaiju_publish_canvas",
}

FAILURES = []
CHECKS = [0]


def check(label, ok, detail=""):
    CHECKS[0] += 1
    if ok:
        print("  ok   %s" % label)
    else:
        print("  FAIL %s %s" % (label, detail))
        FAILURES.append("%s %s" % (label, detail))
    return ok


class Client:
    """A JSON-RPC-over-HTTP MCP client, which is also what the bridge relays.

    Deliberately hand-rolled on `urllib` rather than the SDK's client: the
    bridge is a line-in, line-out relay of exactly these bodies, so exercising
    them directly checks the same wire the bridge will carry.
    """

    def __init__(self, url):
        self.url = url
        self.session = None
        self._id = 0

    def _post(self, body, notification=False):
        self._id += 1
        if not notification:
            body = dict(body, jsonrpc="2.0", id=self._id)
        else:
            body = dict(body, jsonrpc="2.0")
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json, text/event-stream")
        if self.session:
            req.add_header("Mcp-Session-Id", self.session)
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                sid = r.headers.get("mcp-session-id")
                if sid:
                    self.session = sid
                raw = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raise RuntimeError("HTTP %s from %s: %s"
                               % (e.code, self.url,
                                  e.read().decode("utf-8", "replace")[:400]))
        if not raw.strip():
            return None
        # json_response=True means a plain body, but tolerate an event stream
        # so a future transport change fails loudly rather than confusingly.
        if raw.lstrip().startswith("event:") or raw.lstrip().startswith("data:"):
            for line in raw.splitlines():
                if line.startswith("data:"):
                    raw = line[5:].strip()
                    break
        return json.loads(raw)

    def initialize(self):
        out = self._post({"method": "initialize", "params": {
            "protocolVersion": PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "kaiju-check-mcp", "version": "1.0"}}})
        self._post({"method": "notifications/initialized", "params": {}},
                   notification=True)
        return out

    def list_tools(self):
        return self._post({"method": "tools/list", "params": {}})

    def call(self, name, **args):
        if name not in READ_ONLY_TOOLS and name not in SESSION_TOOLS:
            raise AssertionError(
                "check_mcp refused to call %r: it is not on the read-only "
                "allowlist. This checker cannot write - "
                "the last one that could retired 2,032 live series." % name)
        out = self._post({"method": "tools/call",
                          "params": {"name": name, "arguments": args}})
        res = (out or {}).get("result") or {}
        if res.get("structuredContent") is not None:
            return res["structuredContent"], res
        for block in res.get("content") or []:
            if block.get("type") == "text":
                try:
                    return json.loads(block["text"]), res
                except ValueError:
                    return {"text": block["text"]}, res
        return {}, res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8791/mcp/")
    args = ap.parse_args()
    url = args.url if args.url.endswith("/") else args.url + "/"

    print("checking %s" % url)
    c = Client(url)

    # 1 -- mounted, and mounted with its session manager running -------------
    try:
        init = c.initialize()
    except Exception as e:
        print("  FAIL initialize: %s" % e)
        print("\n1 check, 1 failure")
        return 1
    check("initialize answers",
          bool((init or {}).get("result", {}).get("serverInfo")),
          json.dumps(init)[:160])
    check("the server names itself kaiju",
          (init or {}).get("result", {}).get("serverInfo", {}).get("name")
          == "kaiju")
    check("a session id was issued", bool(c.session),
          "no mcp-session-id header; rewind cannot be per-session")

    # A design decision's first risk: a session manager not wired into the app's
    # lifespan serves exactly one request.
    listed = c.list_tools()
    tools = (listed or {}).get("result", {}).get("tools") or []
    check("a SECOND request works (lifespan wired)", bool(tools),
          "tools/list came back empty right after a good initialize")

    # 2 -- the tool surface declares itself honestly ------------------------
    names = {t["name"] for t in tools}
    by_name = {t["name"]: t for t in tools}
    check("tools are advertised", len(names) >= 30, "only %d" % len(names))
    missing = sorted(READ_ONLY_TOOLS - names)
    check("every allowlisted read tool exists", not missing,
          "missing %s" % missing)

    bad = []
    for name in sorted(MUST_SAY_QUEUED):
        desc = (by_name.get(name) or {}).get("description") or ""
        if "QUEUED" not in desc.upper():
            bad.append(name)
    check("every mutating tool says QUEUED in its own description", not bad,
          "silent about it: %s" % bad)

    # 3 -- the load-bearing field -------------------------------------------
    health, _ = c.call("kaiju_health")
    check("health reports a populated store",
          (health.get("store") or {}).get("series", 0) > 0,
          json.dumps(health)[:160])

    scan, _ = c.call("kaiju_scan", limit=3)
    check("scan reports fdr_significant", "fdr_significant" in scan,
          "the one field a summary must not drop is absent")
    check("scan carries an as_of", bool(scan.get("as_of")))
    check("scan explains itself when nothing clears",
          scan.get("fdr_significant") is True or bool(scan.get("note")),
          "nothing cleared FDR and the payload does not say so")

    # 4 -- the sandbox refuses what it claims to refuse ----------------------
    ok, _ = c.call("kaiju_query", sql="SELECT count(*) AS n FROM catalog")
    check("the store is readable through SQL",
          (ok.get("rows") or [{}])[0].get("n", 0) > 0, json.dumps(ok)[:160])

    att, raw = c.call("kaiju_query",
                      sql="ATTACH '/home/someone/kaiju-data/kaiju_sync.duckdb'")
    check("ATTACH is refused (it would take the ingest lock)",
          bool(raw.get("isError")) or "SELECT only" in json.dumps(att),
          json.dumps(att)[:200])

    out, raw = c.call("kaiju_query",
                      sql="SELECT * FROM read_json('C:/Windows/win.ini')")
    check("a file outside the store is unreadable",
          bool(raw.get("isError")) or "outside the store" in json.dumps(out),
          json.dumps(out)[:200])

    warned, _ = c.call("kaiju_query", sql="SELECT * FROM obs_flat LIMIT 2")
    check("reading a raw layer warns about vintages",
          bool(warned.get("vintage_warning")),
          "no vintage_warning on a direct obs_flat read")

    # 5 -- rewind is a mode, and it survives ---------------------------------
    rw, _ = c.call("kaiju_rewind", as_of="2020-03-15")
    check("rewind reports the mode", rw.get("mode") == "REWOUND",
          json.dumps(rw)[:160])
    check("rewind says how the session was identified",
          bool(rw.get("session_id_source")))

    # A design decision's trustworthy half. This failed silently on the first run:
    # the SDK exposes `clientInfo` as `client_info`, so every write was about
    # to be recorded as "an unidentified client" while the payload looked
    # perfectly well-formed - a blank that reads as an answer.
    ident, _ = c.call("kaiju_identify", model="check-mcp-probe")
    author = ident.get("author") or ""
    check("the client is identified from the protocol handshake",
          "kaiju-check-mcp" in author,
          "author came back %r - clientInfo is not being read" % author)
    check("a self-reported model is labelled as self-reported",
          "self-reported: check-mcp-probe" in author, author)

    # kaiju_health cannot rewind, so since 8 December it answers as of today and names the session's rewind instead
    later, _ = c.call("kaiju_health")
    check("rewind survives the next call",
          "2020-03-15" in (later.get("rewind_note") or "") and later.get("REWOUND") is not True,
          "rewind_note came back %r - the client reconnected or the state is not "
          "per-session" % later.get("rewind_note"))

    q_rw, _ = c.call("kaiju_query",
                     sql="SELECT count(*) AS n FROM obs")
    check("SQL is bound to the rewound date too",
          q_rw.get("as_of") == "2020-03-15", json.dumps(q_rw)[:120])

    back, _ = c.call("kaiju_rewind")
    check("rewind clears", back.get("mode") == "LIVE", json.dumps(back)[:120])

    # 6 -- the escape hatch stays an escape hatch ----------------------------
    bad_path, raw = c.call("kaiju_api", path="/api/pending/apply")
    check("kaiju_api refuses a POST route",
          bool(raw.get("isError")) or "not a GET" in json.dumps(bad_path),
          json.dumps(bad_path)[:200])

    good, _ = c.call("kaiju_api", path="/api/sources")
    check("kaiju_api serves a GET route",
          bool((good.get("result") or {}).get("sources")),
          json.dumps(good)[:160])

    # 7 -- the queue is visible but not operable from here -------------------
    pend, _ = c.call("kaiju_pending")
    check("the pending queue is readable", "writes" in pend,
          json.dumps(pend)[:160])
    check("no apply tool is advertised at all",
          not any("apply" in n for n in names),
          "an apply tool exists on the agent surface: %s"
          % [n for n in names if "apply" in n])

    # 8 -- the second slice: an agent must see what a human sees --------------
    #
    # `transmission.py` exists because the agent copy of one question returned
    # layer names where the browser drew a curve. Every surface added since has
    # to be checked against that, or the same drift starts again.
    fams = (scan.get("families") or {})
    for want in ("consensus", "revision", "convergence", "contradiction"):
        check("the %s family reaches the agent surface" % want,
              want in fams, "families present: %s" % sorted(fams))
    check("each family carries its OWN fdr verdict and size",
          all("fdr_significant" in b and "tested" in b and "unit" in b
              for b in fams.values()),
          json.dumps({k: sorted(v) for k, v in list(fams.items())[:1]})[:200])
    check("the scan says what it could not see",
          bool((scan.get("coverage") or {}).get("said")),
          json.dumps(scan.get("coverage"))[:160])

    dense, _ = c.call("kaiju_entities_dense", limit=5)
    ents = dense.get("entities") or []
    check("dense entities are listed", bool(ents), json.dumps(dense)[:160])
    if ents:
        ent, _ = c.call("kaiju_entity", node_id=ents[0]["node_id"])
        check("an entity page reaches the agent surface",
              "convergence" in ent and "series" in ent,
              json.dumps(sorted(ent))[:200])
        # The one thing this page must never grow.
        check("the entity page carries no composite score",
              not any(k in ent for k in ("score", "composite", "instability",
                                         "risk", "rating")),
              "a composite score appeared: %s" % sorted(ent))
        scen, _ = c.call("kaiju_scenario", node_id=ents[0]["node_id"],
                         max_paths=5)
        check("a scenario reaches the agent surface", "reached" in scen,
              json.dumps(sorted(scen))[:200])
        check("a scenario reports no effect size",
              "no effect size" in (scen.get("note") or "").lower(),
              (scen.get("note") or "")[:160])
        check("a scenario never reports composed peak or decay",
              all((e.get("timing") or {}).get("composed", 1) == 1
                  or ((e["timing"].get("peak") is None)
                      and (e["timing"].get("decay") is None))
                  for e in (scen.get("reached") or [])),
              "a composed route reported a peak or decay")

    ver, _ = c.call("kaiju_verdicts")
    check("verdicts are readable", "summary" in ver, json.dumps(ver)[:160])
    # A verdict is the owner staking their judgement, exactly as `asserted`
    # means the owner staked their name. An agent may read them and never
    # write one - the same line the fourth ontology layer draws.
    check("no verdict-writing tool is advertised",
          not any(n for n in names
                  if "verdict" in n and n != "kaiju_verdicts"),
          "an agent can record a verdict: %s"
          % [n for n in names if "verdict" in n])

    print()
    print("%d checks, %d failures" % (CHECKS[0], len(FAILURES)))
    for f in FAILURES:
        print("  - %s" % f)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
