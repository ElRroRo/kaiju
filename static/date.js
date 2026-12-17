// Kaiju date room (redesign round 1, take A "columns", picked by the owner on 4 December 2026).
// Every value comes from /api/daygraph: the ten lines, the day's graph (kaiju/daygraph.py), the markets and the rest.
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeHref = (u) => esc(/^https?:\/\//i.test(String(u ?? "").trim()) ? String(u).trim() : "#");  // ingested links: http(s) only
const MINUS = "−";
const sgn = (s) => String(s).replace(/^-/, MINUS);
const fmtInt = (n) => (n == null ? "–" : sgn(Math.round(n).toLocaleString("en-US")));
const fmtZ = (z) => (z == null ? "–" : sgn((z > 0 ? "+" : "") + z.toFixed(1)) + "σ");
const arrow = (z) => (Math.abs(z) < 0.05 ? "" : z > 0 ? "▲" : "▼");
const KIND = { phrase: "Shared wording", burst: "Burst of filings", release: "Official release", rare: "Rare filing", read: "Filing read as serious", group: "A few companies, same new wording", mention: "Also read as serious" };
const KCOL = { phrase: "var(--k-phrase)", burst: "var(--k-burst)", release: "var(--k-release)", rare: "var(--k-rare)", read: "var(--k-rare)", group: "var(--k-phrase)", mention: "var(--k-rare)" };   // both are one company's filing; the label tells them apart
const SRC = { sec_8k: "8-K", fdic_press: "FDIC", fed_press: "Federal Reserve", treasury_press: "Treasury", doj_press: "Justice Department",
  federal_register: "Federal Register", fda_press: "FDA", fed_text: "Federal Reserve", govinfo: "Congress (signed law)", fdic_failures: "FDIC (bank failure)" };
const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const wd = (d) => WD[new Date(d + "T12:00:00Z").getUTCDay()];
const short = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");
const seriesName = (t) => (t || "").replace(/,? close \(Yahoo, [^)]+\)/, "").replace(/, daily.*$/, "");
const Q = new URLSearchParams(location.search);
const S = { day: Q.get("day") || "", asof: Q.get("as_of") || "", sel: null, view: "day", tab: "ten", max: false };
const CACHE = {}, FAIL = {}, PENDING = {};
const D = () => CACHE[key(S.day)];
const key = (d) => d + "|" + S.asof;
const shift = (d, n) => { const t = new Date(d + "T12:00:00Z"); let k = 0; while (k < Math.abs(n)) { t.setUTCDate(t.getUTCDate() + Math.sign(n)); if (![0, 6].includes(t.getUTCDay())) k++; } return t.toISOString().slice(0, 10); };
function fetchDay(d) {
  const k = key(d);
  if (CACHE[k] || FAIL[k]) return Promise.resolve(CACHE[k]);
  if (!PENDING[k]) PENDING[k] = fetch("/api/daygraph?day=" + d + (S.asof ? "&as_of=" + S.asof : "")).then(async (r) => {
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || r.statusText);
    CACHE[k] = j; return j;
  }).catch((e) => { FAIL[k] = e.message; }).finally(() => delete PENDING[k]);
  return PENDING[k];
}
// ---------- loading states: waitBox()/ticking() live in /static/wait.js, shared by every screen ----------
function gwait(html) {   // the graph panel's centred loading box; html null hides it
  let g = $("#gwait"); if (!g) { g = document.createElement("div"); g.id = "gwait"; $("#p-graph .pb").appendChild(g); }
  g.hidden = !html; g.innerHTML = html || ""; if (html) ticking();
}
const DAY_EXPECT = 30;   // measured 8 December 2026: 15 to 30 s for a day not read before
const READS = "its filings, the official releases, the ten lines and the market moves";

const nodeById = (id) => D().graph.nodes.find((n) => n.id === id);
const lineNodes = () => D().graph.nodes.filter((n) => n.type === "line");

const tipEl = () => $("#tip") || document.body.appendChild(Object.assign(document.createElement("div"), { id: "tip", className: "tip" }));
function tip(html, e) {
  const t = tipEl(); if (!html) { t.style.display = "none"; return; }
  t.innerHTML = html; t.style.display = "block";
  t.style.left = Math.min(e.clientX + 14, innerWidth - 360) + "px"; t.style.top = Math.min(e.clientY + 14, innerHeight - 120) + "px";
}

// ---------- top bar ----------
function verdict() {
  const ls = lineNodes(), c = {};
  ls.forEach((n) => (c[n.line] = (c[n.line] || 0) + 1));
  const parts = ["phrase", "group", "burst", "release", "rare", "read"].filter((k) => c[k]).map((k) => `${KIND[k].toLowerCase()} ${c[k]}`);
  const d = D(), mv = d.moves_significant ? `${fmtInt(d.moves_significant)} of ${fmtInt(d.looked_at)} market series moved more than chance allows`
    : `no market series moved more than chance allows (${fmtInt(d.looked_at)} looked at)`;
  const ind = d.industry || {}, im = ind.looked_at ? (ind.significant ? `; ${fmtInt(ind.significant)} of ${fmtInt(ind.looked_at)} industries did` : `; no industry did (${fmtInt(ind.looked_at)} looked at)`) : "";
  const early = S.asof && S.asof < S.day ? `<b>Rewound to before this day</b>: what was public by the end of ${esc(S.asof)}. ` : "";
  const more = (d.mentions || []).length ? `, then ${fmtInt(d.mentions.length)} honorable ${d.mentions.length === 1 ? "mention" : "mentions"}` : "";
  return `${early}<b>${ls.length} lines</b>: ${parts.join(", ")}${more}. Markets: ${mv}${im}.`;
}
function renderTop() {
  $("#top").innerHTML = `<h1>Kaiju</h1>
    <nav class="nav"><a aria-current="page" href="/date">Date</a><a href="/quarter${S.day ? `?quarter=${S.day.slice(0, 4)}Q${Math.floor((+S.day.slice(5, 7) - 1) / 3) + 1}` : ""}">Quarter</a><a href="/today">Today</a><a href="/explore">Explore</a><a href="/entities">Entities</a><a href="/spillover">Spillover</a><a href="/canvases">Canvases</a><a href="/upkeep">Upkeep</a><a href="/agents">Agents</a><a href="/manual">Manual</a></nav>
    <div class="day"><button id="prev" aria-label="Previous weekday">‹</button><input id="pick" type="date" aria-label="Date" value="${esc(S.day)}" max="${new Date().toISOString().slice(0, 10)}"><button id="next" aria-label="Next weekday">›</button></div>
    <div class="verdict">${D() ? verdict() : FAIL[key(S.day)] ? "" : "Reading the day: 15 to 30 s the first time, at once after that."}</div><div class="sp"></div>
    <div class="asof">${S.asof ? `As Kaiju knew it at the end of <b>${esc(S.asof)}</b> <button id="rew">Back to the day</button>` : `As known at the end of <b>${esc(S.day)}</b>, New York <button id="rew">Rewind</button>`}<input id="asof" type="date" hidden value="${esc(S.asof)}" aria-label="Known by the end of"></div>`;
  $("#prev").onclick = () => go(shift(S.day, -1));
  $("#next").onclick = () => go(shift(S.day, 1));
  $("#pick").onchange = (e) => e.target.value && go(e.target.value);
  $("#asof").onchange = (e) => { if (e.target.value) { S.asof = e.target.value; go(S.day); } };
  $("#rew").onclick = () => { if (S.asof) { S.asof = ""; go(S.day); } else { const i = $("#asof"); i.hidden = false; $("#rew").hidden = true; i.focus(); try { i.showPicker(); } catch (e) { /* typing works too */ } } };
}
async function go(day, sel = null) {
  S.day = day; S.sel = sel; tip(null);
  const q = new URLSearchParams({ day }); if (S.asof) q.set("as_of", S.asof);
  history.replaceState(null, "", "/date?" + q);
  if (!D()) { renderTop(); waiting(); readerPoll(key(day)); await fetchDay(day); if (S.day !== day) return; }
  render();
}
// While a day is read, say what Kaiju's filing readers are doing (kaiju/readers.py): the box's "usual" time follows what the readers report instead of turning amber at 45 s.
let RPOLL = null;
function readerPoll(k) {
  clearTimeout(RPOLL);
  if (CACHE[k] || FAIL[k] || key(S.day) !== k) return;
  fetch("/api/readers/status").then((r) => r.json()).then((s) => {
    const box = document.querySelector("#p-lines .pb .wait[data-t0]");
    if (!box || !s || !s.state || s.state === "idle") return;
    if (s.expected_s) box.dataset.exp = Math.max(DAY_EXPECT, s.expected_s);
    let p = box.querySelector(".rstat");
    if (!p) { p = document.createElement("p"); p.className = "rstat"; box.querySelector("h3").after(p); }
    p.textContent = `Kaiju's readers, on this computer: ${s.detail || s.state}${s.total && !/ of /.test(s.detail || "") ? ` (${s.done} of ${s.total})` : ""}.`;
  }).catch(() => {}).finally(() => { if (!CACHE[k] && !FAIL[k] && key(S.day) === k) RPOLL = setTimeout(() => readerPoll(k), 2000); });
}
const DAYT0 = {};
function waiting() {
  const f = FAIL[key(S.day)], t0 = DAYT0[key(S.day)] || (DAYT0[key(S.day)] = Date.now());
  const box = f ? waitBox({ bad: true, title: `${esc(S.day)} could not be read`, body: `${esc(f)}. Pick the date again to retry.` })
    : waitBox({ t0, expected: DAY_EXPECT, title: `Reading ${wd(S.day)} ${esc(S.day)}`, body: `Kaiju is reading ${READS}. A day not read before takes 15 to 30 s; after that it is kept and opens at once.` });
  $("#p-lines .pb").innerHTML = box; $("#p-detail .pb").innerHTML = ""; $("#p-moves .pb").innerHTML = "";
  $("#p-lines .ph").innerHTML = "<h2>The day</h2>"; $("#graph").innerHTML = ""; $("#p-graph .legend").innerHTML = "";
  $("#p-graph .ph").innerHTML = "<h2>The day's graph</h2>"; $("#p-detail .ph") && ($("#p-detail .ph").innerHTML = "<h2>Selected</h2>");
  gwait(f ? null : waitBox({ t0, expected: DAY_EXPECT, title: "The graph draws when the day is read", body: "Its lines, who filed them and the markets, linked." }));
  ticking();
  if (f) delete FAIL[key(S.day)];
}

// ---------- the ten lines, and the rest ----------
function lineLI(n, i) {
  const who = n.line === "release" ? SRC[n.source] || n.source : (n.line === "rare" || n.line === "read") ? n.company || "" : "";
  return `<li data-id="${n.id}" class="${S.sel === n.id ? "on" : ""}"><span class="no">${i + 1}</span><div>
    <div class="kind"><span class="dot" style="background:${KCOL[n.line]}"></span>${KIND[n.line]}${who ? `, ${esc(who)}` : ""}${n.n_companies > 1 ? `, ${fmtInt(n.n_companies)} companies` : ""}</div>
    <div class="lab">${esc(n.label)}</div>
    ${n.quote && n.quote !== n.label ? `<div class="said">${esc(n.quote)}</div>` : ""}</div></li>`;
}
// The honorable mentions (owner, 6 December 2026): the next five companies in the read order, apart from the ten and
// lighter, numbered on from them. Not graph nodes: a click opens the filing.
function mentionLI(n, i) {
  return `<li title="${esc(n.why || "")}"><span class="no">${i + 11}</span><div>
    <div class="kind"><span class="dot ring"></span>${KIND.mention}${n.company ? `, ${esc(n.company)}` : ""}</div>
    <div class="lab">${n.url ? `<a href="${safeHref(n.url)}" target="_blank" rel="noopener">${esc(n.label)}</a>` : esc(n.label)}</div>
    ${n.quote && n.quote !== n.label ? `<div class="said">${esc(n.quote)}</div>` : ""}</div></li>`;
}
// A day read only in part says so above its lines, in amber, not in a sentence on the far side of the page: the reader
// that finds small groups of companies (Laya) down, or documents that could not be read.
function partial(d) {
  const bits = [];
  if (d.read_note) bits.push(esc(d.read_note));
  if (d.not_read) bits.push(`${fmtInt(d.not_read)} of the day's documents could not be read.`);
  return bits.length ? `<div class="band"><b>Read in part.</b> ${bits.join(" ")} The lines below are from what was read.</div>` : "";
}
function renderLines() {
  const d = D(), tabs = [["ten", "Ten lines", 10], ["rel", "Releases", d.releases.length], ["words", "Wording", d.wording.length], ["rare", "Filings", d.rare_total]];
  $("#p-lines .ph").innerHTML = `<h2>The day</h2><div class="sp"></div><div class="seg">${tabs.map(([k, l, n]) => `<button data-tab="${k}" aria-pressed="${S.tab === k}">${l}${k === "ten" ? "" : `<span class="n">${fmtInt(n)}</span>`}</button>`).join("")}</div>`;
  $$("#p-lines .seg button").forEach((b) => (b.onclick = () => { S.tab = b.dataset.tab; renderLines(); }));
  const pb = $("#p-lines .pb");
  if (S.tab === "ten") {
    const more = d.mentions || [];
    pb.innerHTML = `${partial(d)}<ol class="lines">${lineNodes().map(lineLI).join("")}</ol>${more.length ? `<div class="more-h">Honorable mentions<span class="note">the next ${more.length === 1 ? "company" : fmtInt(more.length) + " companies"} the reader ranks as serious; not tested as must-reads</span></div>
      <ol class="lines more">${more.map(mentionLI).join("")}</ol>` : ""}`;
    $$("#p-lines ol.lines:not(.more) li").forEach((li) => (li.onclick = () => select(li.dataset.id)));
  } else if (S.tab === "rel") {
    pb.innerHTML = d.releases.length ? `<table><thead><tr><th>Release</th><th>From</th><th class="num">Echoed</th></tr></thead><tbody>${d.releases.map((r) =>
      `<tr><td class="t" title="${esc(r.title)}"><a href="${safeHref(r.url)}" target="_blank" rel="noopener">${esc(r.title)}</a></td><td>${esc(SRC[r.source] || r.source)}</td><td class="num">${r.echoed_by ? fmtInt(r.echoed_by) : '<span class="muted">0</span>'}</td></tr>`).join("")}</tbody></table>
      <div class="note" style="padding:8px 12px">Echoed: 8-Ks of the day that repeat two or more of the release's new phrases.</div>` : `<div class="empty">No official release that day.</div>`;
  } else if (S.tab === "words") {
    pb.innerHTML = d.wording.length ? `<table><thead><tr><th>Wording</th><th class="num">Filings</th><th class="num">Expected</th></tr></thead><tbody>${d.wording.map((w) =>
      `<tr><td class="t" title="${esc((w.phrases || []).join(", "))}"><span class="dot${w.significant ? "" : " ring"}" style="background:var(--k-phrase)"></span>${esc((w.phrases || []).slice(0, 4).join(", "))}</td><td class="num">${fmtInt(w.count)} of ${fmtInt(w.of)}</td><td class="num">${w.expected != null ? w.expected.toFixed(1) : "–"}</td></tr>`).join("")}</tbody></table>
      <div class="note" style="padding:8px 12px">Filled dot: passes the false-alarm control and can be one of the ten lines; hollow: does not.</div>` : `<div class="empty">No new wording shared that day.</div>`;
  } else {
    pb.innerHTML = d.rare.length ? `<table><thead><tr><th>Company</th><th>What</th><th class="num">Item</th></tr></thead><tbody>${d.rare.map((r) =>
      `<tr title="${esc(r.why)}"><td class="t"><a href="${safeHref(r.url)}" target="_blank" rel="noopener">${esc(r.company)}</a></td><td>${esc(r.kind)}</td><td class="num"><code>${esc(r.code)}</code></td></tr>`).join("")}</tbody></table>
      ${d.rare_total > d.rare.length ? `<div class="note" style="padding:8px 12px">${fmtInt(d.rare.length)} of ${fmtInt(d.rare_total)} shown, rarest first.</div>` : ""}` : `<div class="empty">No rare filing that day.</div>`;
  }
}

// ---------- the selected thing ----------
function quotes(qs) {
  return (qs || []).filter((q) => q.quote).map((q) => `<blockquote>${esc(q.quote)}<span class="who">${q.url ? `<a href="${safeHref(q.url)}" target="_blank" rel="noopener">${esc(short(q.company || "source", 60))}</a>` : esc(short(q.company || "", 60))}${q.at ? ", " + esc(q.at.slice(0, 16).replace("T", " ")) + " UTC" : ""}</span></blockquote>`).join("");
}
function reached(id) {
  const es = D().graph.edges.filter((e) => e.kind === "filed" && e.a === id).sort((a, b) => b.n - a.n);
  if (!es.length) return "";
  return `<div><div class="note" style="margin-bottom:4px">Who filed it, by industry</div><div class="chips">${es.map((e) => { const n = nodeById(e.b); return `<button data-go="${e.b}">${esc(n.label)} ${fmtInt(e.n)}</button>`; }).join("")}</div></div>`;
}
function detailHTML() {
  const d = D();
  if (!S.sel) {
    const u = d.units || {};
    return `<div class="case"><h3>${wd(S.day)} ${esc(S.day)}</h3>
      <div class="why">Pick a line, an industry or a market series to read it here. Kaiju read ${Object.entries(u).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${fmtInt(v)} ${esc(SRC[k] || k)}`).join(", ")} documents for this day${d.not_read ? `, and could not read ${fmtInt(d.not_read)}` : ", and none were left unread"}.${d.read_note ? ` ${esc(d.read_note)}` : ""}</div></div>`;
  }
  if (/^[mc]:/.test(S.sel)) return mapDetail(S.sel);
  const n = nodeById(S.sel);
  if (!n) return `<div class="empty">Not on this day.</div>`;
  if (n.type === "line") {
    const x = n.detail || {};
    let body = "";
    if (n.line === "phrase") body = `<div class="why">${fmtInt(x.count)} of the day's ${fmtInt(x.of)} documents carry this wording, where about ${x.expected != null ? x.expected.toFixed(1) : "–"} would by chance. By source: ${Object.entries(x.by_source || {}).map(([k, v]) => `${esc(SRC[k] || k)} ${fmtInt(v)}`).join(", ")}.</div>${quotes(x.quotes)}`;
    else if (n.line === "release") body = `<dl><dt>From</dt><dd>${esc(SRC[n.source] || n.source)}</dd><dt>Published</dt><dd>${esc((n.published_at || "").slice(0, 16).replace("T", " "))} UTC</dd><dt>Echoed by</dt><dd>${fmtInt(x.echoed_by || 0)} filings that day</dd></dl><div class="why">${esc(x.text)}${(x.text || "").length >= 600 ? "…" : ""}</div>`;
    else if (n.line === "burst") body = `<div class="why">${fmtInt(x.companies)} ${esc(x.sic_label)} companies filed item ${esc(x.code)} (${esc((x.kind || "").replace(/_/g, " "))}) in ${esc((x.window || []).join(" to "))}, where about ${x.expected != null ? x.expected.toFixed(1) : "–"} would.</div>${quotes(x.quotes)}`;
    else body = `<div class="why">${esc(x.why)}</div>${quotes(x.quotes)}`;
    const shared = D().graph.edges.filter((e) => e.kind === "shared" && (e.a === n.id || e.b === n.id));
    return `<div class="case"><div class="note"><span class="dot" style="background:${KCOL[n.line]}"></span>${KIND[n.line]}, line ${n.id.slice(1)}${n.significant ? ", passes the false-alarm control" : ""}</div>
      <h3>${esc(n.label)}</h3>${body}${reached(n.id)}
      ${shared.length ? `<div class="chips"><span class="muted">Same filings or companies as</span>${shared.map((e) => { const o = e.a === n.id ? e.b : e.a; return `<button data-go="${o}">line ${o.slice(1)}</button>`; }).join("")}</div>` : ""}
      ${n.url ? `<div><a href="${safeHref(n.url)}" target="_blank" rel="noopener">Open the ${n.line === "release" ? "release" : "filing"}</a></div>` : ""}</div>`;
  }
  if (n.type === "industry") {
    const es = D().graph.edges.filter((e) => e.kind === "filed" && e.b === n.id);
    const f = D().graph.edges.find((e) => e.kind === "fund" && e.a === n.id), s = f && nodeById(f.b);
    return `<div class="case"><div class="note">Industry${n.sic3 ? `, SIC <code>${esc(n.sic3)}</code>` : ""}</div><h3>${esc(n.label)}</h3>
      <div class="chips"><span class="muted">Companies in</span>${es.map((e) => `<button data-go="${e.a}">line ${e.a.slice(1)}: ${fmtInt(e.n)}</button>`).join("")}</div>
      ${s ? `<div class="why">Its fund, ${esc(s.ticker)}, moved ${fmtZ(s.z)} ${arrow(s.z)}, ${s.significant ? "more than chance allows" : "within what chance allows"}. <button class="act" data-go="${s.id}" style="font:inherit;background:none;border:0;padding:0;color:var(--ink);text-decoration:underline;cursor:pointer">Open ${esc(s.ticker)}</button></div><div class="note">The industry-to-fund link is Kaiju's own table from SIC codes, an approximation: it is not the fund's holding list. An industry fund is used where Kaiju prices one for the day, the sector fund otherwise.</div>` : `<div class="note">${n.fund ? `Its fund in Kaiju's table, ${esc(n.fund)}, has no price for this market day.` : "No fund in Kaiju's table for this industry."}</div>`}
      ${fvLine(n.finviz)}
      ${laterLine(n.later)}
      ${n.largest && n.largest.length ? `<div class="note">Largest of them by market cap today (Nasdaq's stock list of ${esc(D().caps_on)}, not as on this day): ${n.largest.map((r) => `${esc(r.name)} <code>${esc(r.ticker)}</code> ${fmtCap(r.market_cap)}`).join("; ")}.</div>` : ""}
      <div class="why">${n.companies.map(esc).join(", ")}${n.n > n.companies.length ? `, and ${fmtInt(n.n - n.companies.length)} more` : ""}.</div>
      ${n.figaro ? `<div><button class="act" data-map="${esc(n.figaro)}">On the whole map</button></div>` : ""}</div>`;
  }
  const ind = D().graph.edges.filter((e) => e.kind === "fund" && e.b === n.id).map((e) => nodeById(e.a));
  const m = D().moves.find((m) => "s:" + m.series_id === n.id) || {};
  return `<div class="case"><div class="note"><span class="dot${n.significant ? "" : " ring"}" style="background:${n.z > 0 ? "var(--up)" : "var(--down)"}"></span>Market series${n.ticker ? `, <code>${esc(n.ticker)}</code>` : ""}</div>
    <h3>${esc(seriesName(n.label))}</h3>
    <dl><dt>Move</dt><dd>${arrow(n.z)} ${fmtZ(n.z)} against its usual day, ${n.significant ? "more than chance allows" : "within what chance allows"}</dd>
    ${n.value != null ? `<dt>Close</dt><dd>${esc(sgn(Number(n.value).toFixed(2)))} ${esc(n.unit || "")}${n.change != null ? `, change ${esc(sgn((n.change > 0 ? "+" : "") + Number(n.change).toFixed(2)))}` : ""}</dd>` : ""}
    ${m.largest_in ? `<dt>Rank</dt><dd>largest move in ${fmtInt(m.largest_in)} market days</dd>` : ""}
    <dt>Market day</dt><dd>${esc(D().market_day)}</dd></dl>
    <div><button class="act" id="largest" data-sid="${esc(n.id.slice(2))}">Its largest days</button><div id="largestl"></div></div>
    ${ind.length ? `<div class="chips"><span class="muted">Industries tied to it</span>${ind.map((i) => `<button data-go="${i.id}">${esc(i.label)}</button>`).join("")}</div>` : `<div class="note">No industry of the day's lines is tied to this series.</div>`}</div>`;
}
function renderDetail() {
  $("#p-detail .pb").innerHTML = detailHTML();
  $$("#p-detail [data-go]").forEach((b) => (b.onclick = () => select(b.dataset.go)));
  $$("#p-detail [data-sid]:not(#largest)").forEach((b) => (b.onclick = () => { const sid = +b.dataset.sid, m = allMoves().find((m) => m.series_id === sid) || Object.values(OV().funds).concat(...Object.values(OV().countries).map((c) => c.moves)).find((m) => m.series_id === sid); if (m) pickSeries(m); }));
  $$("#p-detail [data-map]").forEach((b) => (b.onclick = () => { S.view = "map"; S.sel = null; select("m:" + b.dataset.map); }));
  const lg = $("#largest");
  if (lg) lg.onclick = async () => {
    lg.disabled = true; $("#largestl").innerHTML = '<div class="note">Reading its history…</div>';
    try {
      const r = await fetch("/api/series-moves?top=10&series_id=" + lg.dataset.sid + (S.asof ? "&as_of=" + S.asof : "")), j = await r.json();
      if (!r.ok) throw new Error(j.detail || r.statusText);
      $("#largestl").innerHTML = `<table><tbody>${(j.moves || []).map((m) => `<tr class="pick" data-day="${esc(m.date)}"><td><a href="/date?day=${esc(m.date)}">${wd(m.date)} ${esc(m.date)}</a>${m.date === D().market_day ? ' <span class="muted">(this day)</span>' : ""}</td><td class="num" style="color:${m.z > 0 ? "var(--up)" : "var(--down)"}">${arrow(m.z)} ${fmtZ(m.z)}</td></tr>`).join("")}</tbody></table>`;
      $$("#largestl tr").forEach((tr) => (tr.onclick = (e) => { e.preventDefault(); go(tr.dataset.day); }));
    } catch (e) { $("#largestl").innerHTML = `<div class="note">Could not read its history: ${esc(e.message)}.</div>`; }
  };
}

// ---------- market moves ----------
// Finviz's industry for most of a node's companies (screener table, by ticker) and its move as Kaiju read it that night.
function fvLine(x) {
  if (!x) return "";
  const who = `${fmtInt(x.companies)} of its ${fmtInt(x.of)} ${x.of === 1 ? "company is" : "companies are"} in Finviz's ${esc(x.industry)} industry`;
  if (x.change == null) return `<div class="note">${who}; Kaiju has no Finviz read of it for this day.</div>`;
  return `<div class="why">${who}. It closed ${x.change > 0 ? "▲" : "▼"} ${sgn(Number(x.change).toFixed(2))}% that day${x.tested ? `, ${fmtZ(x.z)}, ${x.significant ? "more than chance allows among Finviz's industries" : "within what chance allows"}` : " (a snapshot, not yet tested)"}.</div>`;
}
// Fama-French industries: published two months later, so shown as known later and never mixed into the tests above.
function laterLine(x) {
  if (!x || !D().later) return "";
  const who = `${fmtInt(x.companies)} of its ${fmtInt(x.of)} ${x.of === 1 ? "company files" : "companies file"} under Fama-French's ${esc(x.name)} industry`;
  if (x.return == null) return `<div class="note">Known later: ${who}; ${esc(D().later.note || "no return for this day")}.</div>`;
  return `<div class="why">Known later: ${who}. It returned ${sgn(Number(x.return).toFixed(2))}% that day, ${fmtZ(x.z)} ${arrow(x.z)}, ${x.significant ? "more than chance allows among the 49" : "within what chance allows among the 49"}.</div><div class="note">Published about two months after the day; not part of what was known on it.</div>`;
}
const fmtCap = (v) => v >= 1e12 ? `$${(v / 1e12).toFixed(2)}T` : v >= 1e9 ? `$${(v / 1e9).toFixed(1)}B` : `$${Math.round(v / 1e6)}M`;
const allMoves = () => D().moves.concat((D().industry || {}).moves || []);
function moveRows(list, head) {
  return `<table><thead><tr><th>${head}</th><th class="num">Move</th><th class="num">Close</th></tr></thead><tbody>${list.map((m) => {
    const id = "s:" + m.series_id, tk = (m.title.match(/\(Yahoo, ([^)]+)\)/) || [])[1];
    return `<tr class="pick${S.sel === id ? " on" : ""}" data-id="${id}"><td class="t" title="${esc(m.title)}"><span class="dot${m.significant ? "" : " ring"}" style="background:${m.z > 0 ? "var(--up)" : "var(--down)"}"></span>${esc(seriesName(m.title))}${tk ? ` <code>${esc(tk)}</code>` : ""}</td>
      <td class="num" style="color:${m.z > 0 ? "var(--up)" : "var(--down)"}">${arrow(m.z)} ${fmtZ(m.z)}</td><td class="num">${m.value != null ? sgn(Number(m.value).toFixed(2)) : "–"}</td></tr>`;
  }).join("")}</tbody></table>`;
}
// Finviz's industries, as Kaiju read them after the close: a plain snapshot until 120 trading days have built up.
function finvizTable(f) {
  if (!f || !f.moves || !f.moves.length) return "";
  const rows = f.moves.slice(0, 8).map((m) => { const up = m.change > 0;
    return `<tr><td class="t">${f.tested ? `<span class="dot${m.significant ? "" : " ring"}" style="background:${m.z > 0 ? "var(--up)" : "var(--down)"}"></span>` : ""}${esc(m.title)}</td>${f.tested ? `<td class="num" style="color:${m.z > 0 ? "var(--up)" : "var(--down)"}">${arrow(m.z)} ${fmtZ(m.z)}</td>` : ""}<td class="num" style="color:${up ? "var(--up)" : "var(--down)"}">${up ? "▲" : "▼"} ${sgn(Number(m.change).toFixed(2))}%</td></tr>`; }).join("");
  return `<h3 class="sub-h">Finviz industries</h3><table><thead><tr><th>Finviz industry</th>${f.tested ? `<th class="num">Move</th>` : ""}<th class="num">Change</th></tr></thead><tbody>${rows}</tbody></table><div class="note" style="padding:8px 12px">${esc(f.note)}. ${esc(f.basis)}.</div>`;
}
function laterTable(l) {
  if (!l) return "";
  if (!l.industries.length) return `<h3 class="sub-h">Known later: the 49 industries</h3><div class="note" style="padding:0 12px 10px">${esc(l.note)}.</div>`;
  return `<h3 class="sub-h">Known later: the 49 industries</h3><table><thead><tr><th>Fama-French industry</th><th class="num">Move</th><th class="num">Return</th></tr></thead><tbody>${l.industries.slice(0, 6).map((x) =>
    `<tr><td class="t"><span class="dot${x.significant ? "" : " ring"}" style="background:${x.z > 0 ? "var(--up)" : "var(--down)"}"></span>${esc(x.name)}</td><td class="num" style="color:${x.z > 0 ? "var(--up)" : "var(--down)"}">${arrow(x.z)} ${fmtZ(x.z)}</td><td class="num">${sgn(Number(x.return).toFixed(2))}%</td></tr>`).join("")}</tbody></table><div class="note" style="padding:8px 12px">${esc(l.note)}. ${esc(l.basis)}; Kaiju holds them through ${esc(l.through)}.</div>`;
}
function renderMoves() {
  const d = D(), ind = d.industry || { moves: [] };
  $("#p-moves .ph .sub").textContent = `market day ${d.market_day}, ${fmtInt(d.looked_at)} daily series${ind.looked_at ? `, ${fmtInt(ind.looked_at)} industries` : ""}`;
  $("#p-moves .pb").innerHTML = (d.moves.length ? `${moveRows(d.moves, "Series")}<div class="note" style="padding:8px 12px">${esc(d.moves_note)}. Filled dot: more than chance allows; hollow: not.</div>` : `<div class="empty">${esc(d.moves_note || "No market data for this day.")}</div>`)
    + (ind.moves.length ? `<h3 class="sub-h">Industry moves</h3>${moveRows(ind.moves, "Industry fund")}<div class="note" style="padding:8px 12px">${esc(ind.note)}. ${esc(ind.basis)}.</div>` : "")
    + finvizTable(ind.finviz)
    + laterTable(d.later);
  $$("#p-moves tr.pick").forEach((tr) => (tr.onclick = () => {
    pickSeries(allMoves().find((m) => "s:" + m.series_id === tr.dataset.id));
  }));
}

// ---------- the graph ----------
const NS = "http://www.w3.org/2000/svg";
function svgSize() { const r = $("#graph").getBoundingClientRect(); return [Math.max(320, r.width), Math.max(300, r.height)]; }
function neighbours(id) {
  const out = new Set([id]);
  for (const e of D().graph.edges) { if (e.a === id) out.add(e.b); if (e.b === id) out.add(e.a); }
  const n = nodeById(id);
  if (n && n.type === "line") for (const e of D().graph.edges) if (e.kind === "fund" && out.has(e.a)) out.add(e.b);
  if (n && n.type === "series") for (const e of D().graph.edges) if (e.kind === "filed" && out.has(e.b)) out.add(e.a);
  return out;
}
function edgeTip(e) {
  const a = nodeById(e.a), b = nodeById(e.b);
  if (e.kind === "filed") return `<b>Line ${a.id.slice(1)}</b>, ${esc(KIND[a.line].toLowerCase())}: ${fmtInt(e.n)} ${e.n === 1 ? "company" : "companies"} in <b>${esc(b.label)}</b>${e.names && e.names.length ? `<br>${e.names.slice(0, 6).map(esc).join(", ")}${e.n > 6 ? ", …" : ""}` : ""}`;
  if (e.kind === "shared") return `<b>Lines ${a.id.slice(1)} and ${b.id.slice(1)}</b> hold ${e.docs ? fmtInt(e.docs) + " of the same documents" : fmtInt(e.companies) + " of the same companies"}`;
  return `<b>${esc(a.label)}</b> to its fund <b>${esc(b.ticker)}</b>: Kaiju's SIC table, an approximation`;
}
function nodeTip(n) {
  if (n.type === "line") return `<b>Line ${n.id.slice(1)}</b>, ${esc(KIND[n.line].toLowerCase())}<br>${esc(short(n.label, 120))}`;
  if (n.type === "industry") { const e = D().graph.edges.find((e) => e.kind === "fund" && e.a === n.id), f = e && nodeById(e.b);
    return `<b>${esc(n.label)}</b><br>${fmtInt(n.n)} ${n.n === 1 ? "company" : "companies"} in the day's lines${f ? `<br>Fund ${esc(f.ticker)} ${arrow(f.z)} ${fmtZ(f.z)}, ${f.significant ? "beyond chance" : "within chance"}` : ""}`; }
  return `<b>${esc(seriesName(n.label))}</b><br>${arrow(n.z)} ${fmtZ(n.z)}, ${n.significant ? "more than chance allows" : "within chance"}`;
}
function seriesMark(n, x, y, r = 6) {
  const c = n.z > 0 ? "var(--up)" : "var(--down)";
  return n.significant ? `<circle cx="${x}" cy="${y}" r="${r}" fill="${c}"/>` : `<circle cx="${x}" cy="${y}" r="${r - 0.6}" fill="var(--panel)" stroke="${c}" stroke-width="1.4"/>`;
}
const halo = `paint-order="stroke" stroke="var(--panel)" stroke-width="3.5" stroke-linejoin="round"`;
const wEdge = (n) => Math.min(16, 1.2 + 2.1 * Math.sqrt(n || 1));
function drawGraph(pos, extras = "") {
  const g = D().graph, [W, H] = svgSize();
  const lk = g.edges.filter((e) => pos[e.a] && pos[e.b]).map((e, i) => {
    const a = pos[e.a], b = pos[e.b];
    let d, st;
    if (e.kind === "filed") { d = a.path ? a.path(b) : `M${a.x},${a.y} C${(a.x + b.x) / 2},${a.y} ${(a.x + b.x) / 2},${b.y} ${b.x},${b.y}`; st = `stroke="color-mix(in oklab, ${KCOL[nodeById(e.a).line]} 55%, transparent)" stroke-width="${wEdge(e.n).toFixed(1)}"`; }
    else if (e.kind === "shared") { d = pos.shared ? pos.shared(a, b) : `M${a.x},${a.y} Q${Math.max(a.x, b.x) + 40},${(a.y + b.y) / 2} ${b.x},${b.y}`; st = `stroke="var(--ink-2)" stroke-width="1.4" stroke-dasharray="1 3" stroke-linecap="round"`; }
    else { d = `M${a.x},${a.y} L${b.x},${b.y}`; st = `stroke="var(--frame-2)" stroke-width="1.2" stroke-dasharray="4 3"`; }
    return `<path class="lk" data-e="${g.edges.indexOf(e)}" data-a="${e.a}" data-b="${e.b}" d="${d}" ${st}/>`;
  }).join("");
  const nd = g.nodes.filter((n) => pos[n.id]).map((n) => {
    const p = pos[n.id], sel = S.sel === n.id ? " sel" : "";
    let m = "";
    if (n.type === "line") m = `<circle cx="${p.x}" cy="${p.y}" r="10" fill="${KCOL[n.line]}" ${sel ? 'stroke="var(--att)" stroke-width="2.5"' : ""}/><text x="${p.x}" y="${p.y + 4}" text-anchor="middle" style="fill:var(--bg);font-weight:700;font-size:11px">${n.id.slice(1)}</text>`;
    else if (n.type === "industry") { const h = Math.min(30, 5 + 2.2 * Math.sqrt(n.n)); m = `<rect x="${p.x - 3.5}" y="${p.y - h / 2}" width="7" height="${h}" rx="1.5" fill="var(--ink-2)" ${sel ? 'stroke="var(--att)" stroke-width="2"' : ""}/>`; }
    else m = seriesMark(n, p.x, p.y) + (sel ? `<circle cx="${p.x}" cy="${p.y}" r="9.5" fill="none" stroke="var(--att)" stroke-width="2"/>` : "");
    return `<g class="nd${sel}" data-id="${n.id}">${m}${p.label ? `<text x="${p.lx ?? p.x + 12}" y="${p.ly ?? p.y + 4}" text-anchor="${p.anchor || "start"}" ${p.rot ? `transform="${p.rot}"` : ""} ${halo}>${p.label}</text>` : ""}</g>`;
  }).join("");
  $("#graph").setAttribute("viewBox", `0 0 ${W} ${H}`);
  $("#graph").innerHTML = extras + lk + nd;
  wireGraph();
}
function wireGraph() {
  const svg = $("#graph");
  const hot = (ids) => { svg.classList.toggle("focus", !!ids); $$(".nd", svg).forEach((g) => g.classList.toggle("hot", !!ids && ids.has(g.dataset.id)));
    $$(".lk", svg).forEach((p) => p.classList.toggle("hot", !!ids && ids.has(p.dataset.a) && ids.has(p.dataset.b))); };
  $$(".nd", svg).forEach((g) => {
    g.onmouseenter = (e) => { hot(neighbours(g.dataset.id)); tip(nodeTip(nodeById(g.dataset.id)), e); };
    g.onmousemove = (e) => tip(nodeTip(nodeById(g.dataset.id)), e);
    g.onmouseleave = () => { tip(null); hot(S.sel ? neighbours(S.sel) : null); };
    g.onclick = () => select(g.dataset.id);
  });
  $$(".lk", svg).forEach((p) => {
    p.style.pointerEvents = "stroke";
    p.onmouseenter = (e) => { hot(new Set([p.dataset.a, p.dataset.b])); tip(edgeTip(D().graph.edges[+p.dataset.e]), e); };
    p.onmousemove = (e) => tip(edgeTip(D().graph.edges[+p.dataset.e]), e);
    p.onmouseleave = () => { tip(null); hot(S.sel ? neighbours(S.sel) : null); };
    p.onclick = () => { const e = D().graph.edges[+p.dataset.e]; select(e.kind === "fund" ? e.b : e.kind === "filed" ? e.b : e.a); };
  });
  hot(S.sel && nodeById(S.sel) && !nodeById(S.sel).offgraph ? neighbours(S.sel) : null);
}
const bary = (id, ys) => { const es = D().graph.edges.filter((e) => e.b === id && ys[e.a] != null); const w = es.reduce((s, e) => s + (e.n || 1), 0); return w ? es.reduce((s, e) => s + ys[e.a] * (e.n || 1), 0) / w : 1e9; };
function spreadY(items, top, bottom, gap) {
  // keep the wanted order and spacing, pushed apart to at least `gap` and fitted inside [top, bottom]
  const n = items.length; if (!n) return;
  const step = Math.min(gap * 1.6, (bottom - top) / Math.max(1, n));
  items.forEach((it, i) => (it.y = top + step * (i + 0.5)));
}

// take A: three columns, lines | industries | market
function layoutColumns() {
  const g = D().graph, [W, H] = svgSize(), pos = {};
  const wide = W > 900, xL = wide ? Math.max(220, W * 0.2) : 24, xI = wide ? W * 0.44 : Math.max(150, W * 0.27), xS = W - (wide ? 230 : 160);
  const lines = g.nodes.filter((n) => n.type === "line"), top = 30, bottom = H - 14;
  lines.forEach((n, i) => (pos[n.id] = { x: xL, y: top + ((bottom - top) / lines.length) * (i + 0.5), label: wide ? esc(short(n.line === "rare" || n.line === "read" ? n.company || n.label : n.label, Math.floor(xL / 7.2))) : "", anchor: "end", lx: xL - 16 }));
  const ys = Object.fromEntries(lines.map((n) => [n.id, pos[n.id].y]));
  const ind = g.nodes.filter((n) => n.type === "industry").map((n) => ({ n, b: n.id === "i:other" ? 1e10 : bary(n.id, ys) })).sort((a, b) => a.b - b.b || b.n.n - a.n.n);
  spreadY(ind, top, bottom, 22);
  ind.forEach(({ n, y }) => (pos[n.id] = { x: xI, y, label: `${esc(short(n.label, Math.floor((xS - xI) / 7.4) - 4))} <tspan style="fill:var(--mute)">${fmtInt(n.n)}</tspan>`, lx: xI + 10 }));
  const iy = Object.fromEntries(ind.map(({ n, y }) => [n.id, y]));
  const ser = g.nodes.filter((n) => n.type === "series" && !n.offgraph);
  const linked = ser.filter((n) => n.linked).map((n) => ({ n, b: bary(n.id, iy) })).sort((a, b) => a.b - b.b);
  const loose = ser.filter((n) => !n.linked).map((n) => ({ n }));
  const split = loose.length ? bottom - (loose.length + 1) * 24 - 10 : bottom;
  spreadY(linked, top, split, 26);
  loose.forEach((it, i) => (it.y = split + 30 + i * 24));
  const sl = (n) => `${esc(n.ticker || short(seriesName(n.label), 22))} <tspan style="fill:${n.z > 0 ? "var(--up)" : "var(--down)"}">${arrow(n.z)} ${fmtZ(n.z)}</tspan>`;
  [...linked, ...loose].forEach(({ n, y }) => (pos[n.id] = { x: xS, y, label: n.linked ? sl(n) : `${esc(short(seriesName(n.label).replace("US Treasury par yield", "Treasury"), wide ? 30 : 17))} <tspan style="fill:${n.z > 0 ? "var(--up)" : "var(--down)"}">${arrow(n.z)} ${fmtZ(n.z)}</tspan>`, lx: xS + 12 }));
  pos.shared = (a, b) => `M${a.x},${a.y} C${a.x + 70},${a.y} ${b.x + 70},${b.y} ${b.x},${b.y}`;
  const hdr = (x, t, anchor = "start") => `<text x="${x}" y="14" text-anchor="${anchor}" style="fill:var(--mute);font-size:11.5px">${t}</text>`;
  const extras = (wide ? hdr(xL, "The ten lines", "end") : hdr(xL - 14, "Lines")) + hdr(xI - 4, "Who filed them, by industry") + hdr(xS - 6, "Funds") +
    (loose.length ? `<text x="${xS - 6}" y="${split + 12}" style="fill:var(--mute);font-size:11.5px">Moved, no industry tie</text>` : "");
  drawGraph(pos, extras);
}

// across days: each day's ten lines in a column, linked where the same companies, documents or wording carry on
const SPAN = 4;
function cluster() { const out = []; for (let k = -SPAN; k <= SPAN; k++) out.push(k ? shift(S.day, k) : S.day); return out.filter((d) => d <= new Date().toISOString().slice(0, 10)); }
function chain(da, db) {
  // the same rule as kaiju/daygraph.chain: a shared document or company, or two shared wording phrases
  const out = [], lines = (v) => v.graph.nodes.filter((n) => n.type === "line");
  for (const a of lines(da)) for (const b of lines(db)) {
    const sd = a.keys.docs.filter((x) => b.keys.docs.includes(x)).length, sc = a.keys.ciks.filter((x) => b.keys.ciks.includes(x)).length;
    const sp = a.keys.phrases.filter((x) => b.keys.phrases.includes(x));
    if (sd || sc || sp.length >= 2) out.push({ a: a.id, b: b.id, docs: sd, companies: sc, phrases: sp.slice(0, 4) });
  }
  return out;
}
const CHAINS = {};
function linksBetween(a, b) { const va = CACHE[key(a)], vb = CACHE[key(b)]; if (!va || !vb) return []; const k = key(a) + ">" + b; return CHAINS[k] || (CHAINS[k] = chain(va, vb)); }
function chainOf(day, id) {
  const days = cluster(), seen = new Set([day + "|" + id]), q = [[day, id]];
  while (q.length) { const [d, l] = q.pop(), k = days.indexOf(d);
    if (days[k + 1]) for (const e of linksBetween(d, days[k + 1])) if (e.a === l && !seen.has(days[k + 1] + "|" + e.b)) { seen.add(days[k + 1] + "|" + e.b); q.push([days[k + 1], e.b]); }
    if (days[k - 1]) for (const e of linksBetween(days[k - 1], d)) if (e.b === l && !seen.has(days[k - 1] + "|" + e.a)) { seen.add(days[k - 1] + "|" + e.a); q.push([days[k - 1], e.a]); } }
  return seen;
}
let acrossRun = 0, ACUR = null, AT0 = 0;
async function readAcross() {
  // one day at a time, nearest first, so the reader sees the thread grow and the machine is not swamped
  const run = ++acrossRun, days = cluster().sort((a, b) => Math.abs(new Date(a) - new Date(S.day)) - Math.abs(new Date(b) - new Date(S.day)));
  for (const d of days) { if (run !== acrossRun || S.view !== "across") return;
    if (!CACHE[key(d)] && !FAIL[key(d)]) { ACUR = d; AT0 = Date.now(); acrossStrip(); layoutAcross(); await fetchDay(d); ACUR = null; if (run === acrossRun && S.view === "across") { layoutAcross(); acrossStrip(); } } }
  if (run === acrossRun) acrossStrip();
}
function acrossStrip() {   // the across-days progress: days read of days shown, which one is being read now
  let g = $("#gstrip"); if (!g) { g = document.createElement("div"); g.id = "gstrip"; $("#p-graph .pb").appendChild(g); }
  const days = cluster(), done = days.filter((d) => CACHE[key(d)]).length, bad = days.filter((d) => FAIL[key(d)]).length;
  if (S.view !== "across" || done + bad >= days.length) { g.hidden = true; return; }
  g.hidden = false; g.dataset.t0 = AT0 || Date.now(); g.dataset.exp = DAY_EXPECT; g.dataset.total = days.length; g.dataset.done = done;
  g.innerHTML = `<span>Read <b>${done} of ${days.length}</b> days${ACUR ? `; reading ${wd(ACUR)} ${ACUR.slice(5)}` : ""}. Each day not read before takes 15 to 30 s, nearest first; its column fills when it arrives.${bad ? ` ${bad} could not be read.` : ""}</span><span class="wt"></span><div class="bar"><i style="width:${(100 * done / days.length).toFixed(1)}%"></i></div>`;
  g.dataset.fixed = ""; ticking();
}
function layoutAcross() {
  const days = cluster(), [W, H] = svgSize(), top = 50, bottom = H - 16, left = 28;
  const colW = (W - left - 20) / days.length, x = (k) => left + colW * (k + 0.5), y = (i) => top + ((bottom - top) / 10) * (i + 0.5);
  const on = S.sel && S.sel.startsWith("L") ? chainOf(S.day, S.sel) : null;
  let s = days.map((d, k) => { const v = CACHE[key(d)];
    return `${d === S.day ? `<rect x="${x(k) - colW / 2 + 3}" y="2" width="${colW - 6}" height="${H - 4}" rx="3" fill="var(--panel-2)"/>` : ""}
    <text x="${x(k)}" y="17" text-anchor="middle" style="fill:${d === S.day ? "var(--ink)" : "var(--ink-2)"};font-size:12px;font-weight:${d === S.day ? 600 : 400}">${wd(d)} ${d.slice(5)}</text>
    <text x="${x(k)}" y="33" text-anchor="middle" style="fill:var(--mute);font-size:11px">${v ? fmtInt(v.moves_significant || 0) + " beyond chance" : FAIL[key(d)] ? "could not be read" : d === ACUR ? "reading now" : "waiting its turn"}</text>
    ${v ? "" : `<rect x="${x(k) - colW / 2 + 8}" y="46" width="${colW - 16}" height="${Math.max(40, H - 120)}" rx="4" fill="none" stroke="${FAIL[key(d)] ? "var(--down)" : d === ACUR ? "var(--att)" : "var(--frame-2)"}" stroke-dasharray="${d === ACUR ? "none" : "4 4"}" stroke-opacity="${d === ACUR ? 0.7 : 1}"/>
      <text x="${x(k)}" y="${46 + Math.max(40, H - 120) / 2}" text-anchor="middle" style="fill:${d === ACUR ? "var(--ink-2)" : "var(--mute)"};font-size:12px">${FAIL[key(d)] ? "not read" : d === ACUR ? "reading…" : "queued"}</text>`}`; }).join("");
  for (let k = 0; k < days.length - 1; k++) for (const e of linksBetween(days[k], days[k + 1])) {
    const ya = y(+e.a.slice(1) - 1), yb = y(+e.b.slice(1) - 1), xa = x(k) + 9, xb = x(k + 1) - 9, hotE = on && on.has(days[k] + "|" + e.a) && on.has(days[k + 1] + "|" + e.b);
    const w = Math.min(7, 1 + Math.log2(1 + e.companies + e.docs + e.phrases.length));
    s += `<path class="lk${hotE ? " hot" : ""}" d="M${xa},${ya} C${(xa + xb) / 2},${ya} ${(xa + xb) / 2},${yb} ${xb},${yb}" stroke="${e.phrases.length >= 2 ? "color-mix(in oklab, var(--k-phrase) 60%, transparent)" : "color-mix(in oklab, var(--ink-2) 45%, transparent)"}" stroke-width="${w.toFixed(1)}" data-tipx="${esc(`${e.companies ? fmtInt(e.companies) + " same companies" : ""}${e.docs ? (e.companies ? ", " : "") + fmtInt(e.docs) + " same documents" : ""}${e.phrases.length ? (e.companies || e.docs ? ", " : "") + "wording: " + e.phrases.join(", ") : ""}`)}"/>`;
  }
  days.forEach((d, k) => { const v = CACHE[key(d)]; if (!v) return; v.graph.nodes.filter((n) => n.type === "line").forEach((n, i) => {
    const hotN = on && on.has(d + "|" + n.id), sel = d === S.day && S.sel === n.id;
    s += `<g class="nd${hotN ? " hot" : ""}${sel ? " sel" : ""}" data-day="${d}" data-id="${n.id}"><circle cx="${x(k)}" cy="${y(i)}" r="${sel ? 9 : 7}" fill="${KCOL[n.line]}" ${sel ? 'stroke="var(--att)" stroke-width="2.5"' : ""}/>
      ${d === S.day && colW > 150 ? `<text x="${x(k) + 13}" y="${y(i) + 4}" ${halo}>${esc(short(n.line === "rare" || n.line === "read" ? n.company || n.label : n.label, Math.floor(colW / 8.5)))}</text>` : ""}</g>`;
  }); });
  const svg = $("#graph");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.innerHTML = s; svg.classList.toggle("focus", !!on);
  $$(".nd", svg).forEach((g) => {
    const n = CACHE[key(g.dataset.day)].graph.nodes.find((m) => m.id === g.dataset.id), t = `<b>${wd(g.dataset.day)} ${g.dataset.day}, line ${n.id.slice(1)}</b>, ${esc(KIND[n.line].toLowerCase())}<br>${esc(short(n.label, 120))}`;
    g.onmouseenter = (e) => tip(t, e); g.onmousemove = (e) => tip(t, e); g.onmouseleave = () => tip(null);
    g.onclick = () => { tip(null); go(g.dataset.day, g.dataset.id); };
  });
  $$(".lk", svg).forEach((p) => { p.style.pointerEvents = "stroke"; p.onmouseenter = (e) => tip(esc(p.dataset.tipx), e); p.onmousemove = (e) => tip(esc(p.dataset.tipx), e); p.onmouseleave = () => tip(null); });
}

// ---------- the whole map (kaiju/wholemap.py): the US supply table, where the day's filers sit on it, the countries ----------
let MAP = null, MAPP = null;
const US = "country:USA";
function loadMap() {
  return MAPP || (MAPP = fetch("/api/map").then(async (r) => { const j = await r.json(); if (!r.ok) throw new Error(j.detail || r.statusText); return j; })
    .then((j) => { MAP = j; MAP.by = Object.fromEntries(j.industries.map((i) => [i.code, i])); return j; })
    .catch((e) => { MAPP = null; throw e; }));
}
const OV = () => (D() && D().map) || { industries: {}, funds: {}, countries: {} };
const mInd = (c) => MAP && MAP.by[c];
const pct = (v) => (v == null ? "–" : (100 * v).toFixed(1) + "%");
function supplies(c) {
  const up = MAP.edges.filter((e) => e.b === c && e.a !== c).sort((x, y) => y.v - x.v);
  const down = MAP.edges.filter((e) => e.a === c && e.b !== c).sort((x, y) => y.v - x.v);
  const self = MAP.edges.find((e) => e.a === c && e.b === c);
  return { up, down, self: self ? self.v : null };
}
function pickSeries(m) {
  const id = "s:" + m.series_id;
  if (!nodeById(id)) D().graph.nodes.push({ id, type: "series", ticker: ((m.title || "").match(/\(Yahoo, ([^)]+)\)/) || [])[1], label: m.title, z: m.z, significant: m.significant, change: m.change, unit: m.unit, value: m.value, linked: false, offgraph: true });
  select(id);
}
const domLine = (o) => Object.entries(o.lines).sort((a, b) => b[1] - a[1])[0][0];
function mapLit() {
  const ov = OV().industries, sel = S.sel || "", lit = {};
  if (/^L\d+$/.test(sel)) { for (const [c, x] of Object.entries(ov)) if (x.lines[sel]) lit[c] = { n: x.lines[sel], line: sel }; }
  else if (sel.startsWith("s:")) { const n = nodeById(sel); for (const i of MAP.industries) if (n && n.ticker && (i.fund === n.ticker || i.fund_broad === n.ticker)) lit[i.code] = { n: (ov[i.code] || {}).n || 0, fund: true }; }
  else for (const [c, x] of Object.entries(ov)) lit[c] = { n: x.n, line: domLine(x) };
  return lit;
}
function mapEdges(lit) {
  const sel = S.sel || "";
  if (sel.startsWith("m:")) { const s = supplies(sel.slice(2)); return [...s.up.slice(0, 8), ...s.down.slice(0, 8)].map((e) => ({ ...e, strong: true })); }
  const out = new Map();
  for (const [c] of Object.entries(lit).sort((a, b) => b[1].n - a[1].n).slice(0, 6)) {
    const s = supplies(c);
    for (const e of [...s.up.slice(0, 2), ...s.down.slice(0, 2)]) if (e.v >= 0.02) out.set(e.a + ">" + e.b, e);
  }
  return [...out.values()];
}
function mapCountries() {
  const ov = OV().countries, part = Object.fromEntries(MAP.partners.map((p) => [p.id, p])), out = [];
  if (ov[US]) out.push({ id: US, label: "United States", c: ov[US] });
  for (const p of MAP.partners) if (ov[p.id]) out.push({ id: p.id, label: p.label, c: ov[p.id], p });
  for (const [id, c] of Object.entries(ov).sort((a, b) => Math.abs(b[1].moves[0].z || 0) - Math.abs(a[1].moves[0].z || 0))) if (id !== US && !part[id]) out.push({ id, label: c.label, c });
  return out;
}
function countryOf(sid) { for (const [id, c] of Object.entries(OV().countries)) if (c.moves.some((m) => "s:" + m.series_id === sid)) return id; return null; }
// An industry's fund on the map: its industry fund when priced that day, else the sector fund.
function mFund(x) {
  for (const t of [x.fund, x.fund_broad]) if (t && OV().funds[t]) return [t, OV().funds[t]];
  return [x.fund, null];
}
function mapTip(id) {
  if (id.startsWith("m:")) {
    const c = id.slice(2), x = mInd(c), o = OV().industries[c], s = supplies(c), [ft, f] = mFund(x);
    return `<b>${esc(x.label)}</b><br>${o ? `${fmtInt(o.n)} ${o.n === 1 ? "company" : "companies"} in the day's lines` : "no company in the day's lines"}
      ${s.up[0] ? `<br>Buys most from ${esc(mInd(s.up[0].a).short)}, ${pct(s.up[0].v)} of its inputs` : ""}${s.down[0] ? `<br>Sells most to ${esc(mInd(s.down[0].b).short)}, ${pct(s.down[0].v)} of their inputs` : ""}
      ${f ? `<br>Fund ${esc(ft)} ${arrow(f.z)} ${fmtZ(f.z)}, ${f.significant ? "beyond chance" : "within chance"}` : ""}`;
  }
  const cid = id.slice(2), c = OV().countries[cid], p = MAP.partners.find((p) => p.id === cid), m = c && c.moves[0];
  return `<b>${esc(c ? c.label : cid)}</b>${m ? `<br>${esc(short(seriesName(m.title), 48))} ${arrow(m.z)} ${fmtZ(m.z)}` : ""}${c ? `<br>${fmtInt(c.significant)} of ${fmtInt(c.n)} of its series moved beyond chance` : ""}
    ${p && p.from_us != null ? `<br>The US supplies ${pct(p.from_us)} of its inputs` : ""}${p && p.to_us != null ? `<br>It supplies ${pct(p.to_us)} of the US inputs` : ""}`;
}
function layoutMap() {
  const svg = $("#graph");
  if (!MAP) {
    svg.innerHTML = ""; gwait(waitBox({ expected: 10, title: "Reading the whole map", body: "The US supply table (which industry buys from which), where this day's filers sit on it, and the countries. Read once per session." }));
    loadMap().then(() => { gwait(null); S.view === "map" && renderGraph(); }).catch((e) => { gwait(null); svg.innerHTML = `<text x="16" y="28" style="fill:var(--mute);font-size:12px">Could not read the map: ${esc(e.message)}. Pick the toggle again to retry.</text>`; });
    return;
  }
  const [W, H] = svgSize(), ov = OV(), lit = mapLit(), edges = mapEdges(lit), cs = mapCountries();
  const itemW = 168, perRow = Math.max(2, Math.floor((W - 16) / itemW)), cRows = Math.ceil(cs.length / perRow) || 1;
  const bottom = 30 + cRows * 22, top = 30, cols = MAP.columns.length, colW = (W - 16) / cols;
  const byCol = MAP.columns.map((_, i) => MAP.industries.filter((x) => x.col === i));
  const rowH = Math.max(15, Math.min(28, (H - top - bottom - 10) / Math.max(...byCol.map((c) => c.length))));
  const pos = {};
  byCol.forEach((list, i) => list.forEach((x, j) => (pos[x.code] = { x: 8 + i * colW + 12, y: top + j * rowH + rowH / 2, r: 8 + (i + 1) * colW - 6 })));
  const sel = S.sel || "", focus = sel.startsWith("m:") ? sel.slice(2) : null, cSel = sel.startsWith("c:") ? sel.slice(2) : sel.startsWith("s:") ? countryOf(sel) : null;
  const head = MAP.columns.map((t, i) => `<text x="${8 + i * colW + 4}" y="16" style="fill:var(--mute);font-size:11px">${esc(t)}</text>`).join("");
  const curve = (a, b) => {
    if (Math.abs(a.x - b.x) < 2) { const bx = a.x - Math.min(64, 12 + Math.abs(a.y - b.y) * 0.22); return `M${a.x - 6},${a.y} C${bx},${a.y} ${bx},${b.y} ${b.x - 7},${b.y}`; }
    const ex = b.x > a.x ? b.x - 7 : b.x + 6, mx = (a.x + ex) / 2;
    return `M${a.x},${a.y} C${mx},${a.y} ${mx},${b.y} ${ex},${b.y}`;
  };
  const lk = edges.map((e) => `<path class="lk" data-a="m:${e.a}" data-b="m:${e.b}" d="${curve(pos[e.a], pos[e.b])}" stroke="${e.strong ? "var(--ink-2)" : "var(--mute)"}" stroke-opacity="${e.strong ? 0.8 : 0.4}" stroke-width="${Math.min(5, (e.strong ? 0.8 : 0.6) + (e.strong ? 12 : 8) * e.v).toFixed(1)}" marker-end="url(#ah)"><title>${esc(mInd(e.a).short)} supplies ${pct(e.v)} of the inputs of ${esc(mInd(e.b).short)}</title></path>`).join("");
  const nd = MAP.industries.map((x) => {
    const p = pos[x.code], l = lit[x.code], o = ov.industries[x.code], on = focus === x.code;
    const sz = l ? 6 + Math.min(8, 2 * Math.sqrt(l.n || 1)) : 7, col = l ? (l.line ? KCOL[nodeById(l.line).line] : "var(--ink-2)") : null;
    const m = l ? `<rect x="${p.x - sz / 2}" y="${p.y - sz / 2}" width="${sz}" height="${sz}" rx="1.5" fill="${col}"${on ? ' stroke="var(--att)" stroke-width="2"' : ""}/>`
                : `<rect x="${p.x - 3.5}" y="${p.y - 3.5}" width="7" height="7" rx="1.5" fill="var(--panel)" stroke="${on ? "var(--att)" : "var(--frame-2)"}" stroke-width="${on ? 2 : 1.2}"/>`;
    const room = Math.max(6, Math.floor((p.r - p.x - 17) / 5.5) - (o ? String(o.n).length + 1 : 0));
    return `<g class="nd${on ? " sel" : ""}" data-id="m:${x.code}"><rect x="${p.x - 8}" y="${p.y - rowH / 2}" width="${p.r - p.x + 8}" height="${rowH}" fill="transparent"/>${m}<text x="${p.x + 14}" y="${p.y + 4}" ${halo} style="font-size:11px;${l || on ? "" : "fill:var(--mute)"}">${esc(short(x.short, room))}${o ? `<tspan style="fill:var(--mute)"> ${fmtInt(o.n)}</tspan>` : ""}</text></g>`;
  }).join("");
  const y0 = H - bottom + 14;
  const cn = cs.map((c, k) => {
    const x = 8 + (k % perRow) * itemW + 10, y = y0 + 18 + Math.floor(k / perRow) * 22, m = c.c.moves[0], on = cSel === c.id;
    return `<g class="nd${on ? " sel" : ""}" data-id="c:${c.id}"><rect x="${x - 8}" y="${y - 10}" width="${itemW - 6}" height="20" fill="transparent"/>${m ? seriesMark(m, x, y, 5) : ""}${on ? `<circle cx="${x}" cy="${y}" r="8.5" fill="none" stroke="var(--att)" stroke-width="2"/>` : ""}
      <text x="${x + 10}" y="${y + 4}" ${halo}>${esc(short(c.label, 16))}</text><text x="${x + itemW - 16}" y="${y + 4}" text-anchor="end" style="fill:${m && m.z > 0 ? "var(--up)" : "var(--down)"};font-size:11px">${m ? arrow(m.z) + " " + fmtZ(m.z) : ""}</text></g>`;
  }).join("");
  const sep = `<line x1="8" x2="${W - 8}" y1="${y0 - 2}" y2="${y0 - 2}" stroke="var(--frame)"/><text x="12" y="${y0 + 2}" style="fill:var(--mute);font-size:11px">Countries: each one's largest market move on the day${cs.length ? "" : " (none moved)"}</text>`;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = `<defs><marker id="ah" viewBox="0 0 8 8" refX="7" refY="4" markerUnits="userSpaceOnUse" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="var(--ink-2)"/></marker></defs>${head}${lk}${nd}${sep}${cn}`;
  const hot = (ids) => { svg.classList.toggle("focus", !!ids); $$(".nd", svg).forEach((g) => g.classList.toggle("hot", !!ids && ids.has(g.dataset.id)));
    $$(".lk", svg).forEach((p) => p.classList.toggle("hot", !!ids && ids.has(p.dataset.a) && ids.has(p.dataset.b))); };
  const near = (id) => { const s = new Set([id]); for (const e of edges) if ("m:" + e.a === id || "m:" + e.b === id) { s.add("m:" + e.a); s.add("m:" + e.b); } return s; };
  const rest = () => hot(focus ? near(sel) : null);
  $$(".nd", svg).forEach((g) => {
    g.onmouseenter = (e) => { hot(near(g.dataset.id)); tip(mapTip(g.dataset.id), e); };
    g.onmousemove = (e) => tip(mapTip(g.dataset.id), e);
    g.onmouseleave = () => { tip(null); rest(); };
    g.onclick = () => select(g.dataset.id);
  });
  rest();
}
function mapDetail(id) {
  if (!MAP) { loadMap().then(() => renderDetail()).catch(() => {}); return `<div class="empty">Reading the map…</div>`; }
  const asNow = `the table as Kaiju holds it now${S.asof || S.day < new Date().toISOString().slice(0, 10) ? ", not as it was known on this day" : ""}`;
  const mv = (ms) => `<table><tbody>${ms.map((m) => `<tr class="pick" data-sid="${m.series_id}"><td class="t" title="${esc(m.title)}"><span class="dot${m.significant ? "" : " ring"}" style="background:${m.z > 0 ? "var(--up)" : "var(--down)"}"></span>${esc(seriesName(m.title))}</td><td class="num" style="color:${m.z > 0 ? "var(--up)" : "var(--down)"}">${arrow(m.z)} ${fmtZ(m.z)}</td></tr>`).join("")}</tbody></table>`;
  if (id.startsWith("m:")) {
    const c = id.slice(2), x = mInd(c);
    if (!x) return `<div class="empty">Not on the map.</div>`;
    const o = OV().industries[c], s = supplies(c), [ft, f] = mFund(x);
    const tbl = (list, up) => list.length ? `<table><thead><tr><th>${up ? "Buys from" : "Sells to"}</th><th class="num">${up ? "of its inputs" : "of their inputs"}</th></tr></thead><tbody>${list.slice(0, 6).map((e) => { const k = up ? e.a : e.b; return `<tr class="pick" data-go="m:${k}"><td class="t">${esc(mInd(k).short)}</td><td class="num">${pct(e.v)}</td></tr>`; }).join("")}</tbody></table>` : "";
    return `<div class="case"><div class="note">Industry on the supply table, FIGARO <code>${esc(c)}</code></div><h3>${esc(x.label)}</h3>
      ${o ? `<div class="chips"><span class="muted">${fmtInt(o.n)} ${o.n === 1 ? "company" : "companies"} in the day's lines, from</span>${Object.entries(o.lines).sort((a, b) => b[1] - a[1]).map(([l, n]) => `<button data-go="${l}">line ${l.slice(1)}: ${fmtInt(n)}</button>`).join("")}</div>` : `<div class="why">No company in the day's lines is drawn here.</div>`}
      ${tbl(s.up, true)}${tbl(s.down, false)}
      ${o ? `<div class="why">${o.names.slice(0, 12).map(esc).join(", ")}${o.n > 12 ? `, and ${fmtInt(o.n - 12)} more` : ""}.</div>` : ""}
      ${s.self != null ? `<div class="note">It buys ${pct(s.self)} of its inputs from its own industry.</div>` : ""}
      ${f ? `<div class="why">Its fund, ${esc(ft)}, moved ${fmtZ(f.z)} ${arrow(f.z)}, ${f.significant ? "more than chance allows" : "within what chance allows"}. <button class="act" data-sid="${f.series_id}" style="font:inherit;background:none;border:0;padding:0;color:var(--ink);text-decoration:underline;cursor:pointer">Open ${esc(ft)}</button></div>${ft !== x.fund ? `<div class="note">${esc(x.fund)}, its industry fund, has no price for this day; the sector fund stands in.</div>` : ""}` : x.fund ? `<div class="note">Its fund, ${esc(x.fund)}, has no market value for this day.</div>` : `<div class="note">No fund covers most of this industry in Kaiju's SIC table.</div>`}
      ${x.series.length ? `<div class="note">Kaiju series that measure it (${fmtInt(x.series.length)}): ${x.series.slice(0, 4).map((s) => esc(s.title)).join("; ")}${x.series.length > 4 ? "; …" : ""}</div>` : ""}
      <div class="note">Shares: ${esc(MAP.basis)}, ${asNow}; Kaiju keeps links of 0.5% and more. Companies are drawn on the industry their SIC code reaches through the Census 1987 SIC to 2002 NAICS concordance, and funds come from Kaiju's SIC table: both approximations.</div></div>`;
  }
  const cid = id.slice(2), c = OV().countries[cid], p = MAP.partners.find((p) => p.id === cid);
  const trade = cid === US ? "The series Kaiju places in the United States as a whole: rates, volatility, the broad market. The industry and sector funds sit on the industries instead."
    : p ? [p.from_us != null ? `The US supplies ${pct(p.from_us)} of its inputs` : "", p.to_us != null ? `it supplies ${pct(p.to_us)} of the US inputs` : ""].filter(Boolean).join("; ") + ` (${esc(MAP.basis)}, ${asNow}).`
    : "Not among the US's larger partners on the supply table.";
  return `<div class="case"><div class="note">Country</div><h3>${esc(c ? c.label : cid)}</h3><div class="why">${trade}</div>
    ${c ? `<div class="why">${fmtInt(c.significant)} of its ${fmtInt(c.n)} market series moved more than chance allows on ${esc(D().market_day)}.</div>${mv(c.moves)}` : `<div class="note">No market series of its moved on this day.</div>`}
    <div class="note">Stock indices sit where they trade and a currency pair with its non-dollar side, by Kaiju's own table where the graph has no link.</div></div>`;
}

function renderGraph() {
  const SUB = { day: "lines, who filed them, and the markets", across: "the same companies, filings or wording from day to day", map: "where the day's filers sit on the US supply chain", months: "the day's wordings, a year either side, week by week" };
  $("#p-graph .ph").innerHTML = `<h2>The day's graph</h2><span class="sub">${SUB[S.view]}</span><div class="sp"></div>
    <div class="seg"><button data-v="day" aria-pressed="${S.view === "day"}">The day</button><button data-v="across" aria-pressed="${S.view === "across"}">Across days</button><button data-v="map" aria-pressed="${S.view === "map"}">Whole map</button><button data-v="months" aria-pressed="${S.view === "months"}">Over months</button></div>
    ${S.view === "months" ? "" : `<button class="act" id="expand">${S.max ? "Back" : "Expand"}</button>`}`;
  $$("#p-graph .seg button").forEach((b) => (b.onclick = () => { S.view = b.dataset.v; renderGraph(); }));
  gwait(null); if ($("#gstrip")) $("#gstrip").hidden = true;
  const months = S.view === "months";
  $(".wall").classList.toggle("max", S.max || months);
  let mb = $("#mbox");
  if (!mb) { mb = document.createElement("div"); mb.id = "mbox"; $("#p-graph .pb").appendChild(mb); }
  $("#graph").style.display = months ? "none" : ""; mb.hidden = !months;
  if (months) { $("#p-graph .legend").innerHTML = ""; Months.show(mb, S.day, S.asof, (D() || {}).wording); return; }
  Months.stop();
  $("#expand").onclick = () => { S.max = !S.max; $(".wall").classList.toggle("max", S.max); renderGraph(); };
  const k = (c, t) => `<span><svg width="14" height="10"><circle cx="5" cy="5" r="4.5" fill="${c}"/></svg>${t}</span>`;
  const sq = (c) => `<svg width="12" height="10"><rect x="1" y="1" width="8" height="8" rx="1.5" fill="${c}"/></svg>`;
  $("#p-graph .legend").innerHTML = S.view === "map"
    ? `<span>${sq(KCOL.phrase)}${sq(KCOL.rare)}${sq(KCOL.release)}industry with filers today, in the colour of the line with most; the number is companies</span>
       <span><svg width="12" height="10"><rect x="1.5" y="1.5" width="7" height="7" rx="1.5" fill="none" stroke="var(--frame-2)" stroke-width="1.2"/></svg>none today</span>
       <span><svg width="26" height="10"><path d="M1,5 L19,5" stroke="var(--ink-2)" stroke-width="1.6" marker-end="url(#ahl)"/><defs><marker id="ahl" viewBox="0 0 8 8" refX="6" refY="4" markerWidth="5" markerHeight="5" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="var(--ink-2)"/></marker></defs></svg>supplies, wider for a larger share of the buyer's inputs</span>
       <span>Shares: Eurostat FIGARO. Companies placed by SIC code through the Census concordance, an approximation.</span>`
    : S.view === "day"
    ? `${k(KCOL.phrase, KIND.phrase)}${k(KCOL.burst, KIND.burst)}${k(KCOL.release, KIND.release)}${k(KCOL.rare, KIND.rare + " or " + KIND.read.toLowerCase())}
       <span><svg width="22" height="10"><path d="M1,5 L21,5" stroke="var(--ink-2)" stroke-width="1.4" stroke-dasharray="1 3" stroke-linecap="round"/></svg>same filings</span>
       <span><svg width="22" height="10"><path d="M1,5 L21,5" stroke="var(--frame-2)" stroke-width="1.2" stroke-dasharray="4 3"/></svg>fund (Kaiju's SIC table)</span>
       <span><svg width="40" height="10"><circle cx="5" cy="5" r="4" fill="var(--up)"/><circle cx="16" cy="5" r="4" fill="var(--down)"/><circle cx="31" cy="5" r="3.4" fill="none" stroke="var(--ink-2)" stroke-width="1.3"/></svg>up ▲ / down ▼, filled beyond chance, ring not</span>`
    : `${k(KCOL.phrase, KIND.phrase)}${k(KCOL.burst, KIND.burst)}${k(KCOL.release, KIND.release)}${k(KCOL.rare, KIND.rare + " or " + KIND.read.toLowerCase())}
       <span><svg width="22" height="10"><path d="M1,5 L21,5" stroke="var(--k-phrase)" stroke-width="2"/></svg>same wording</span>
       <span><svg width="22" height="10"><path d="M1,5 L21,5" stroke="var(--ink-2)" stroke-width="2"/></svg>same companies or filings</span>
       <span>Click a line on another day to open that day.</span>`;
  $$("#p-graph .legend [data-go]").forEach((b) => (b.onclick = () => select(b.dataset.go)));
  requestAnimationFrame(() => (S.view === "across" ? (layoutAcross(), readAcross()) : S.view === "map" ? layoutMap() : layoutColumns()));
}

function select(id) {
  S.sel = S.sel === id ? null : id;
  renderLines(); renderDetail(); renderMoves(); renderGraph();
  const li = $(`#p-lines li[data-id="${S.sel}"]`); if (li) li.scrollIntoView({ block: "nearest" });
}
function render() { tip(null); renderTop(); if (!D()) return waiting(); delete DAYT0[key(S.day)]; renderLines(); renderDetail(); renderMoves(); renderGraph(); }

async function renderFoot() {
  $("#foot").innerHTML = `<span id="night"></span><span class="sp" style="flex:1"></span><button id="good">How good this is</button>`;
  $("#good").onclick = (e) => { e.stopPropagation(); $("#pop").classList.toggle("open"); };
  document.addEventListener("click", (e) => { if (!$("#pop").contains(e.target)) $("#pop").classList.remove("open"); });
  try { const r = await (await fetch("/api/mornings")).json(), m = r.mornings[0];
    if (m) $("#night").textContent = `Last nightly run: ${m.day}. ${m.night ? (m.night.clean ? `Clean, ${r.clean_nights} night${r.clean_nights === 1 ? "" : "s"} in a row.` : "Not clean.") : "No report."}`;
    return m && m.day; } catch (e) { return null; /* the page works without the report */ }
}
addEventListener("resize", () => renderGraph());
addEventListener("keydown", (e) => {
  if (["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;
  if (S.view === "months" && e.key === "Escape") { S.view = "day"; renderGraph(); return; }
  if (S.view === "months" && Months.key(e)) { e.preventDefault(); return; }
  if (e.key === "ArrowLeft") go(shift(S.day, -1));
  if (e.key === "ArrowRight") go(shift(S.day, 1));
  if (e.key === "Escape") { if (S.max) { S.max = false; $(".wall").classList.remove("max"); renderGraph(); } else if (S.sel) select(S.sel); }
});
(async () => { const last = await renderFoot(); go(S.day || last || shift(new Date().toISOString().slice(0, 10), -1)); })();
