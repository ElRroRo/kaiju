// Live data for the v1 screens. The accepted designs (rounds 1-4, 2026-10-31 to 11-01) were drawn on saved copies
// of Kaiju's own routes, held in the globals SCAN, KJ, CONN and K4. This file fills the same globals from the live
// routes, so each screen keeps the code the owner rated and reads today's store. Loaded after core.js.
const LQ = new URLSearchParams(location.search);
const ASOF = LQ.get("as_of") || "";
const withAsof = (u) => (ASOF ? u + (u.includes("?") ? "&" : "?") + "as_of=" + encodeURIComponent(ASOF) : u);

async function J(url, opt) {
  const r = await fetch(url, opt);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail ? (typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail)) : `${url} answered ${r.status}`);
  return j;
}
const POST = (url, body) => J(url, { method: "POST", headers: { "Content-Type": "application/json", "X-Kaiju": "ui" }, body: JSON.stringify(body || {}) });

let SCAN = { as_of: ASOF || "", tiles: [], families: {}, spark: {}, geo: {}, health: {}, coverage: {} };
let KJ = { as_of: "", catalog: [], dense: [], entities: {}, spark: {} };
let CONN = null;
let K4 = { dated: {}, links: {}, canvases: [], upkeep: null };
let HEALTH = null;

// Sparklines and dated observations, fetched for the ids a screen is about to draw and kept.
// In-flight deduplication prevents screens (such as /explore) that re-render while a batch is
// pending from firing identical /api/spark requests back to back.
const _SPARK_INFLIGHT = new WeakMap();
async function sparks(ids, into) {
  let inflight = _SPARK_INFLIGHT.get(into);
  if (!inflight) { inflight = new Map(); _SPARK_INFLIGHT.set(into, inflight); }
  const unique = [...new Set(ids.map(String))].filter((i) => i && i !== "undefined" && !(i in into));
  const wait = [], need = [];
  for (const i of unique) {
    if (inflight.has(i)) wait.push(inflight.get(i));
    else need.push(i);
  }
  for (let k = 0; k < need.length; k += 300) {
    const part = need.slice(k, k + 300);
    const p = J(withAsof("/api/spark?ids=" + part.join(",")))
      .catch(() => ({ series: {} }))
      .then((r) => { part.forEach((i) => { into[i] = (r.series || {})[i] || null; inflight.delete(i); }); });
    part.forEach((i) => inflight.set(i, p));
    wait.push(p);
  }
  if (wait.length) await Promise.all(wait);
  return into;
}
async function loadDated(ids, points = 400) {
  const want = [...new Set(ids.map(String))].filter((i) => !(i in K4.dated));
  for (let k = 0; k < want.length; k += 150) {
    const part = want.slice(k, k + 150);
    const r = await J(withAsof(`/api/spark?dated=1&points=${points}&ids=` + part.join(","))).catch(() => ({ series: {} }));
    part.forEach((i) => (K4.dated[i] = (r.series || {})[i] || []));
  }
  return K4.dated;
}

const LOAD = {
  async health() { HEALTH = await J("/api/health").catch(() => ({})); },
  async scan() {
    const s = await J(withAsof("/api/scan?limit=60"));
    SCAN = { ...s, spark: {}, geo: {}, health: { store: {} } };
    const tiles = [...(s.tiles || []), ...Object.values(s.families || {}).flatMap((f) => f.tiles || [])];
    const ids = tiles.map((t) => t.series_id).filter((x) => x != null);
    const nodes = tiles.map((t) => t.node_id).filter(Boolean);
    const [geo] = await Promise.all([
      J(`/api/geo?ids=${[...new Set(ids)].join(",")}&nodes=${encodeURIComponent([...new Set(nodes)].join(","))}`).catch(() => ({})),
      sparks(ids, SCAN.spark),
    ]);
    SCAN.geo = geo || {};
  },
  async catalog() {
    const r = await J(withAsof("/api/series?limit=100000"));
    KJ.catalog = r.series || [];
    KJ.as_of = ASOF || new Date().toISOString().slice(0, 10);
  },
  async dense() { KJ.dense = (await J("/api/entities/dense?limit=300")).entities || []; },
  async conn() { CONN = await J("/api/connectedness"); },
  async upkeep() {
    const [c, r] = await Promise.all([J(withAsof("/api/calendar?limit=100000")), J("/api/retired")]);
    const retired = r.retired || r.series || [];
    const by = {}; retired.forEach((x) => (by[x.source] = (by[x.source] || 0) + 1));
    K4.upkeep = { as_of: c.as_of, total_overdue: c.total_overdue, total_discontinued: c.total_discontinued, checked: c.checked,
      overdue: c.overdue || [], discontinued: c.apparently_discontinued || [], retired_count: retired.length, retired, retired_by_source: by, note: c.note };
  },
};

// A visible wait and a visible failure: a screen that silently shows nothing reads as broken.
// A visible wait and a visible failure: a screen that silently shows nothing reads as broken. Both use the shared
// loading box (/static/wait.js): a checklist of what the screen reads, ticked off as each arrives.
const STEP = {
  health: ["Kaiju's status", 2], scan: ["Today's scan: every series checked for unusual moves", 60],
  catalog: ["The catalogue of every series", 5], dense: ["The economies and sectors", 5],
  conn: ["Who moves whom: the spillover table", 15], upkeep: ["Upkeep: which series are late or look discontinued", 45],
};
function holdScreen(text) {   // kept for the screens' own one-line waits and failures
  if (!text) return Hold.hide();
  if (/could not/i.test(text)) return Hold.fail("This screen could not load", esc(text));
  Hold.show({ title: esc(text), expected: 10 });
}
async function boot(needs, start, extra) {
  const all = ["health", ...needs];
  Hold.show({ title: "Reading the store for this screen", body: "Most of this is kept after the first time, so the next visit is quick.",
    steps: all.map((n) => ({ id: n, label: STEP[n][0], expected: STEP[n][1] })) });
  try {
    await Promise.all(all.map((n) => LOAD[n]().then(() => Hold.done(n))));
  } catch (e) {
    Hold.fail("Kaiju could not load this screen", `${esc(e.message)}. Reload to try again; the server log has the detail.`);
    return;
  }
  Hold.hide();
  if (!SCAN.as_of) SCAN.as_of = ASOF || (HEALTH && HEALTH.as_of_default) || "";
  start();
}
// emptyScreen(): a screen whose data a new store does not have yet says so, instead of failing on the missing parts.
function emptyScreen(take, line, html) {
  $("#top").outerHTML = topbar(take, take, line);
  const f = $("#foot"); if (f) f.outerHTML = footbar(take);
  const w = $("#wall") || $("main"); if (w) w.outerHTML = `<main class="wall" style="display:block"><div class="empty" style="max-width:720px">${html}</div></main>`;
}
// waitWhile(): the same box while a screen reads one more thing after boot (a dossier, a canvas, an economy).
async function waitWhile(title, body, expected, promise) {
  Hold.show({ title, body, expected });
  try { return await promise; } finally { Hold.hide(); }
}

// The bar and the footer every v1 screen shares: real links between all of Kaiju's screens.
const NAV = [["Date", "/date"], ["Quarter", "/quarter"], ["Today", "/today"], ["Explore", "/explore"], ["Entities", "/entities"],
  ["Spillover", "/spillover"], ["Canvases", "/canvases"], ["Upkeep", "/upkeep"], ["Agents", "/agents"], ["Manual", "/manual"]];
topbar = function (take, sel = "Today", line) {
  const q = ASOF ? "?as_of=" + encodeURIComponent(ASOF) : "";
  return `<header class="top"><h1><a href="/date" style="color:inherit;text-decoration:none">Kaiju</a></h1>
    <nav class="nav">${NAV.map(([t, h]) => `<a href="${h}${["Date", "Quarter", "Manual"].includes(t) ? "" : q}"${t === sel ? ' aria-current="page"' : ""}>${t}</a>`).join("")}</nav>
    <div class="verdict">${line ?? verdictLine()}</div><div class="sp"></div>
    <div class="asof">${ASOF ? `Rewound to <b>${esc(ASOF)}</b> <a href="${location.pathname}">Live</a>` : `As of <b>${esc(SCAN.as_of || (HEALTH && HEALTH.as_of_default) || "")}</b>, live`}</div></header>`;
};
footbar = function () {
  const st = (HEALTH && HEALTH.store) || {};
  return `<footer class="foot"><span>Kaiju ${esc((HEALTH && HEALTH.version) || "")}</span><span>${fmtInt(st.series || 0)} series from ${fmtInt((st.sources || []).length)} sources in the store${HEALTH && HEALTH.as_of_default ? ", as of " + esc(HEALTH.as_of_default) : ""}.</span></footer>`;
};
