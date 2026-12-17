// Shared core for Kaiju Scan round 1: one real scan (data.js), three layouts.
const $ = (s, r = document) => r.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const MINUS = "−";
const sgn = (s) => s.replace(/^-/, MINUS);
const fmtInt = (n) => (n == null ? "–" : sgn(Math.round(n).toLocaleString("en-US")));
const fmtZ = (z) => (z == null ? "–" : sgn((z > 0 ? "+" : "") + z.toFixed(1)));
// Decimals, two significant figures: 0.00082 reads faster than 8.2e-4 for this owner.
const fmtP = (p) => { if (p == null) return "\u2013"; if (p >= 0.01) return p.toFixed(3); if (p < 1e-9) return "< 0.000000001";
  const d = Math.min(9, 1 - Math.floor(Math.log10(p))); return p.toFixed(d); };
function fmtVal(v, unit) {
  if (v == null) return "–";
  const a = Math.abs(v), s = a >= 1e6 ? (v / 1e6).toFixed(2) + "M" : a >= 1e4 ? fmtInt(v) : a >= 100 ? v.toFixed(1) : v.toFixed(2);
  return sgn(s);
}

// The scan's families, in the order a reader asks about them. Fixed colour slots.
const FAMILIES = [
  { key: "series", label: "Series moves", col: "var(--f-series)", unit: "series" },
  { key: "revision", label: "Revisions", col: "var(--f-revision)", unit: "revised series" },
  { key: "consensus", label: "Forecast misses", col: "var(--f-consensus)", unit: "outturns" },
  { key: "contradiction", label: "Sources disagreeing", col: "var(--f-contradiction)", unit: "source pairs" },
  { key: "convergence", label: "Entities moving together", col: "var(--f-convergence)", unit: "entities" },
];
const famOf = (k) => FAMILIES.find((f) => f.key === k);
const YARD = { own_history: "against its own history", peers: "against its peers", relationship: "a relationship that stopped holding" };

function famStats(key) {
  if (key === "series") return { tested: SCAN.tested, surviving: SCAN.surviving, sig: SCAN.fdr_significant, q: SCAN.q };
  const f = SCAN.families[key] || {};
  return { tested: f.tested, surviving: f.surviving, sig: f.fdr_significant, q: f.q ?? SCAN.q };
}
// Benjamini-Hochberg: the p a rank-k finding must reach, in a family of m tests.
const bh = (k, m, q) => (q * k) / m;
// The smallest p an empirical test can return: 1/(n+1) over n baseline points.
const floorOf = (n) => (n ? 1 / (n + 1) : null);

function allFindings() {
  const out = SCAN.tiles.map((t, i) => ({ ...t, fam: "series", idx: "s" + i }));
  for (const f of FAMILIES.slice(1)) (SCAN.families[f.key]?.tiles || []).forEach((t, i) => out.push({ ...t, fam: f.key, idx: f.key[0] + i, title: t.title || t.label || t.node_id }));
  return out;
}

// Each question measures size in its own unit. The scan stores z = 0.0 on the
// four other families, so printing z said "0.0 robust sigma" for all of them.
function sizeOf(t) {
  const u = t.unit === "pct" ? " pp" : "";
  if (t.fam === "series") return t.z == null ? null : { s: fmtZ(t.z) + "\u03c3", l: fmtZ(t.z) + " robust sigma" };
  if (t.fam === "revision" && t.was) { const c = (t.value / t.was - 1) * 100; return { s: sgn((c > 0 ? "+" : "") + c.toFixed(1)) + "%", l: "restated from " + fmtVal(t.was) + " to " + fmtVal(t.value) + " (" + sgn((c > 0 ? "+" : "") + c.toFixed(1)) + "%)" }; }
  if (t.fam === "consensus" && t.error != null) return { s: sgn((t.error > 0 ? "+" : "") + t.error.toFixed(2)) + u, l: "came in at " + fmtVal(t.value) + " against a forecast of " + fmtVal(t.forecast) + " (" + sgn((t.error > 0 ? "+" : "") + t.error.toFixed(2)) + u + ")" };
  if (t.fam === "contradiction" && t.gap != null) return { s: "gap " + t.gap.toFixed(2) + u, l: "the two sources differ by " + t.gap.toFixed(2) + u + ", against a typical " + (t.typical_gap ?? 0).toFixed(2) };
  if (t.fam === "convergence" && t.n_members) return { s: t.n_members + " series", l: t.n_members + " series about this entity moved together" };
  return null;
}

function spark(vals, w, h, col = "var(--ink-2)") {
  const v = (vals || []).map((x) => (Array.isArray(x) ? x[1] : x)).filter((x) => x != null);
  if (v.length < 2) return "";
  const lo = Math.min(...v), hi = Math.max(...v), sx = w / (v.length - 1), sy = hi === lo ? 0 : (h - 4) / (hi - lo);
  const pts = v.map((y, i) => (i * sx).toFixed(1) + "," + (h - 2 - (y - lo) * sy).toFixed(1));
  const last = pts[pts.length - 1].split(",");
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${pts.join(" ")}" fill="none" stroke="${col}" stroke-width="1.2"/><circle cx="${last[0]}" cy="${last[1]}" r="2" fill="var(--att)"/></svg>`;
}

function verdictLine() {
  const famsCleared = FAMILIES.filter((f) => famStats(f.key).sig).length;
  return famsCleared
    ? `<b>${famsCleared} of 5 questions cleared</b> the false-discovery bar today`
    : `<b>Nothing cleared</b> the false-discovery bar today: the largest moves of ${fmtInt(SCAN.tested)} series, none significant.`;
}

function caseHTML(t) {
  if (!t) return `<div class="empty">Pick a finding to read it here.</div>`;
  const f = famOf(t.fam), sp = SCAN.spark[String(t.series_id)];
  const floor = floorOf(t.n_baseline);
  return `<div class="case">
    <div class="note"><span class="dot" style="background:${f.col}"></span>${f.label}${t.yardstick && YARD[t.yardstick] ? ", " + YARD[t.yardstick] : ""}</div>
    <h3>${t.series_id != null ? `<a href="/series?id=${t.series_id}" style="color:inherit;text-decoration:none" title="Open the case file">${esc(t.title)}</a>` : t.node_id ? `<a href="/entities?e=${encodeURIComponent(String(t.node_id).split(":").pop())}" style="color:inherit;text-decoration:none">${esc(t.title)}</a>` : esc(t.title)}</h3>
    ${sp ? `<div>${spark(sp, 420, 90, f.col).replace('width="420"', 'width="100%" preserveAspectRatio="none"')}</div>` : ""}
    <div class="why">${esc(t.why || t.note || "")}</div>
    <dl>
      ${t.value != null ? `<dt>Latest</dt><dd>${fmtVal(t.value, t.unit)} ${esc(t.unit || "")}${t.ref_date || t.vintage_date ? ", " + esc(t.ref_date || t.vintage_date) : ""}</dd>` : ""}
      ${sizeOf(t) ? `<dt>Size</dt><dd>${esc(sizeOf(t).l)}</dd>` : ""}
      <dt>p</dt><dd>${fmtP(t.p)}${floor ? ` <span class="muted">(the smallest this test can give is ${fmtP(floor)}, from ${fmtInt(t.n_baseline)} points of history)</span>` : ""}</dd>
      ${t.source || t.node_id ? `<dt>${t.source ? "Source" : "Entity"}</dt><dd><code>${esc(t.source ? t.source + (t.code ? "/" + t.code : "") + (t.other_source ? " vs " + t.other_source : "") : t.node_id)}</code></dd>` : ""}
      ${t.baseline ? `<dt>Baseline</dt><dd>${esc(t.baseline)}</dd>` : ""}
      ${t.credibility && t.credibility.state ? `<dt>Credibility</dt><dd style="color:var(--warn)">⚑ ${esc(String(t.credibility.state).replace(/_/g, " "))}${t.credibility.note ? ": " + esc(t.credibility.note) : ""}</dd>` : ""}
    </dl>${t.series_id != null ? `<div class="note"><a href="/series?id=${t.series_id}" style="color:var(--ink-2)">Open the case file</a>: its whole history, when it last looked like this, where a move travels</div>` : ""}</div>`;
}

function coverageHTML() {
  const c = SCAN.coverage;
  const rows = (c.sources || []).map((s) => `<tr><td><code>${esc(s.source)}</code></td><td class="num">${fmtInt(s.overdue)} of ${fmtInt(s.series)}</td><td class="num">${s.median_days_late != null ? fmtInt(s.median_days_late) + " d" : "–"}</td><td class="num ${s.lagging ? "" : "muted"}">${s.lagging ? "past due" : s.overdue ? "some late" : "on time"}</td></tr>`).join("");
  return `<div style="padding:10px 12px 4px" class="why">${esc(c.said || "")}</div>
    <table><thead><tr><th>Source</th><th class="num">Overdue</th><th class="num">Median late</th><th class="num">State</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function findingsTable(list, onPick, sel) {
  return `<table><thead><tr><th></th><th>Finding</th><th class="num">Size</th><th class="num">p</th><th class="num">Latest</th><th>Unit</th><th>Source</th></tr></thead><tbody>${list.map((t) => {
    const f = famOf(t.fam);
    return `<tr class="pick${sel === t.idx ? " on" : ""}" data-idx="${t.idx}"><td style="width:70px">${spark(SCAN.spark[String(t.series_id)], 64, 18, f.col)}</td><td class="t" title="${esc(t.title)}"><span class="dot" style="background:${f.col}"></span>${esc(t.title)}</td><td class="num">${esc(sizeOf(t)?.s ?? "\u2013")}</td><td class="num">${fmtP(t.p)}</td><td class="num">${fmtVal(t.value, t.unit)}</td><td class="muted">${esc((t.unit || "").slice(0, 16))}</td><td><code>${esc(t.source || (t.node_id || "").replace(/^country:/, ""))}</code></td></tr>`;
  }).join("")}</tbody></table>`;
}

// Equirectangular world, shaded by how many findings sit in each country.
function worldSVG(geo, counts, w, h, pickCountry) {
  // Equirectangular, cropped to 84N..58S: Antarctica carries no finding and cost a fifth of the panel.
  const px = ([lon, lat]) => [((lon + 180) / 360) * w, ((84 - lat) / 142) * h];
  const max = Math.max(1, ...Object.values(counts));
  const ring = (r) => "M" + r.map((c) => px(c).map((n) => n.toFixed(1)).join(",")).join("L") + "Z";
  const paths = geo.features.map((f) => {
    const id = f.properties.code; const nm = f.properties.name;
    const g = f.geometry; if (!g) return "";
    const d = g.type === "Polygon" ? g.coordinates.map(ring).join("") : g.coordinates.map((p) => p.map(ring).join("")).join("");
    const n = counts[id] || 0, a = n ? 18 + 62 * (n / max) : 0;
    const fill = n ? `color-mix(in oklab, var(--f-series) ${(a * 0.6).toFixed(0)}%, var(--panel-2))` : "var(--panel-2)";
    return `<path d="${d}" fill="${fill}" stroke="var(--frame)" stroke-width=".4" data-iso="${esc(id)}" data-name="${esc(nm)}" data-n="${n}"/>`;
  }).join("");
  return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="100%" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Where today's findings sit">${paths}</svg>`;
}

const tipEl = () => $("#tip") || document.body.appendChild(Object.assign(document.createElement("div"), { id: "tip", className: "tip" }));
function tip(html, e) { const t = tipEl(); if (!html) { t.style.display = "none"; return; } t.innerHTML = html; t.style.display = "block"; t.style.left = Math.min(e.clientX + 14, innerWidth - 360) + "px"; t.style.top = e.clientY + 14 + "px"; }

function topbar(take, sel = "Today", line) {
  const tabs = ["Today", "Explore", "Entities", "Spillover", "Canvases", "Upkeep", "Agents"];
  return `<header class="top"><h1>Kaiju</h1>
    <div class="nav" role="tablist">${tabs.map((t) => `<button aria-selected="${t === sel}">${t}</button>`).join("")}</div>
    <div class="verdict">${line ?? verdictLine()}</div><div class="sp"></div>
    <div class="asof">As of <b>${esc(SCAN.as_of)}</b>, live</div></header>`;
}
function footbar(take) {
  return `<footer class="foot"><span>Kaiju v1.0 accepted design, ${take}</span><span>Real scan of the live store, ${esc(SCAN.as_of)}; ${fmtInt((SCAN.health.store || {}).series_visible || (SCAN.health.store || {}).series || 0)} series. Layout is the prototype; every number is real.</span></footer>`;
}
