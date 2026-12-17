// Kaiju quarter room: the date room's columns (take A, owner's pick on 4 December 2026) applied to one quarter.
// Every value comes from /api/quarter: the stored snapshot (bursts, rare filings, notice counts, market moves) and the
// industries read when shown (funds, their paths, the Fama-French 49 known later).
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeHref = (u) => esc(/^https?:\/\//i.test(String(u ?? "").trim()) ? String(u).trim() : "#");  // ingested links: http(s) only
const MINUS = "−";
const sgn = (s) => String(s).replace(/^-/, MINUS);
const fmtInt = (n) => (n == null ? "–" : sgn(Math.round(n).toLocaleString("en-US")));
const fmt1 = (x) => (x == null ? "–" : Math.abs(x) >= 100 ? fmtInt(x) : sgn(x.toFixed(1)));
// Written out in full, as everywhere in Kaiju (manual, "How numbers are written"): two significant figures, up to nine decimals.
const pval = (x) => { if (x == null) return "–"; if (x >= 0.01) return x.toFixed(3); if (x < 1e-9) return "< 0.000000001";
  return x.toFixed(Math.min(9, 1 - Math.floor(Math.log10(x)))); };
const words = (s) => (s || "").replace(/_/g, " ");
const short = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");
const seriesName = (t) => (t || "").replace(/,? close \(Yahoo, [^)]+\)/, "").replace(/, daily.*$/, "");
const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const wd = (d) => WD[new Date(d + "T12:00:00Z").getUTCDay()];
const dayLink = (d) => (d ? `<a href="/date?day=${esc(d)}">${esc(d)}</a>` : "–");
// a signed change with its direction in a glyph too, never colour alone
function chg(x, unit = "%", dp = 1) {
  if (x == null) return '<span class="muted">–</span>';
  const up = x > 0, flat = Math.abs(x) < 0.5 * Math.pow(10, -dp);
  return `<span class="${flat ? "" : up ? "up" : "down"}">${flat ? "" : up ? "▲ " : "▼ "}${sgn((up ? "+" : "") + x.toFixed(dp))}${unit}</span>`;
}
const times = (z) => (z == null ? "–" : Math.abs(z).toFixed(1));
const SRC = { sec_8k: "SEC 8-K", federal_register: "Federal Register", govinfo: "GovInfo", openfda: "FDA recalls", clinicaltrials: "Clinical trials",
  doj_press: "Department of Justice", treasury_press: "Treasury releases", fed_press: "Federal Reserve releases", fdic_press: "FDIC releases",
  fda_press: "FDA releases", fdic_failures: "FDIC bank failures", congress: "Congress bills", sec_periodic: "SEC 10-K and 10-Q", courtlistener: "Courts",
  usitc_hts: "Tariff schedule", fed_text: "FOMC texts" };
const src = (s) => SRC[s] || words(s);
const SUGGEST = new Set(["same words"]);

const Q = new URLSearchParams(location.search);
const S = { q: Q.get("quarter") || "", asof: Q.get("as_of") || "", sel: null, tab: "bursts", fund: null, view: "chart", more: {} };
const CACHE = {}, FAIL = {};
let LIST = [], STORED = [];
const D = () => CACHE[S.q];
const IND = () => (D() && D().industry) || {};
const qshift = (q, n) => { const i = +q.slice(0, 4) * 4 + (+q[5] - 1) + n; return `${Math.floor(i / 4)}Q${(i % 4) + 1}`; };

const tipEl = () => $("#tip") || document.body.appendChild(Object.assign(document.createElement("div"), { id: "tip", className: "tip" }));
function tip(html, e) {
  const t = tipEl(); if (!html) { t.style.display = "none"; return; }
  t.innerHTML = html; t.style.display = "block";
  t.style.left = Math.min(e.clientX + 14, innerWidth - 360) + "px"; t.style.top = Math.min(e.clientY + 14, innerHeight - 140) + "px";
}

// ---------- top bar ----------
function verdict() {
  const d = D(), ns = d.stories.length, ind = IND(), f = (ind.funds || [])[0];
  const b = ns ? `<b>${ns} burst${ns === 1 ? "" : "s"}</b> passed the false-alarm control.` : "<b>No burst</b> passed the false-alarm control.";
  const m = ind.market != null ? ` S&amp;P 500 ${chg(ind.market)}${d.closed ? "" : " so far"}` : "";
  const big = f ? `${m ? "," : ""} largest industry fund ${esc(f.ticker)} ${chg(f.change)}` : "";
  return `${b}${m}${big}${m || big ? "." : ""}`;
}
function renderTop() {
  const d = D();
  $("#top").innerHTML = `<h1>Kaiju</h1>
    <nav class="nav"><a href="/date">Date</a><a aria-current="page" href="/quarter">Quarter</a><a href="/today">Today</a><a href="/explore">Explore</a><a href="/entities">Entities</a><a href="/spillover">Spillover</a><a href="/canvases">Canvases</a><a href="/upkeep">Upkeep</a><a href="/agents">Agents</a><a href="/manual">Manual</a></nav>
    <div class="day"><button id="prev" aria-label="Quarter before">‹</button><select id="qsel" aria-label="Quarter">${LIST.slice().reverse().map((q) => `<option value="${q}"${q === S.q ? " selected" : ""}>${q}${STORED.includes(q) ? "" : " (not built)"}</option>`).join("")}</select><button id="next" aria-label="Quarter after">›</button><button id="yr" class="yr">A year before</button></div>
    <div class="verdict" title="${d && d.stored ? esc(verdict().replace(/<[^>]+>/g, "").replace(/&amp;/g, "&")) : ""}">${d && d.stored ? verdict() : ""}</div><div class="sp"></div>
    <div class="asof">${d && d.stored ? (S.asof ? `Rewound: as Kaiju knew it at the end of <b>${esc(S.asof)}</b>` : (!d.closed || d.stale ? `Built through <b>${esc(d.built_through || d.to)}</b>, New York${d.closed ? "" : " (quarter still open)"}` : `As known at the end of <b>${esc(d.to)}</b>, New York`)) : ""}</div>`;
  const step = (n) => { const t = qshift(S.q, n); if (LIST.includes(t)) go(t); };
  $("#prev").onclick = () => step(-1); $("#next").onclick = () => step(1); $("#yr").onclick = () => step(-4);
  $("#prev").disabled = !LIST.includes(qshift(S.q, -1)); $("#next").disabled = !LIST.includes(qshift(S.q, 1)); $("#yr").disabled = !LIST.includes(qshift(S.q, -4));
  $("#qsel").onchange = (e) => go(e.target.value);
}

async function load(q, build = false) {
  try {
    const r = await fetch(`/api/quarter?quarter=${q}&build=${build}${S.asof ? "&as_of=" + S.asof : ""}`), j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || r.statusText);
    CACHE[q] = j;
    if (j.stored && !STORED.includes(q)) STORED.push(q);
  } catch (e) { FAIL[q] = e.message; }
}
async function go(q, build = false) {
  S.q = q; S.sel = null; S.fund = null; tip(null);
  history.replaceState(null, "", "/quarter?quarter=" + q + (S.asof ? "&as_of=" + S.asof : ""));
  if (!D() || build) { delete CACHE[q]; renderTop(); waiting(build); await load(q, build); if (S.q !== q) return; }
  render();
}
function waiting(build) {
  const box = build ? waitBox({ expected: 240, title: `Building ${esc(S.q)}`, body: "Kaiju is finding the quarter's bursts, rare filings and notice counts in the stored text, and keeping them. The first time takes about four minutes, because every filing of the quarter is read and counted. You can leave this page; the build carries on." })
    : waitBox({ expected: 5, title: `Reading ${esc(S.q)}`, body: "Its bursts, rare filings, notice counts and market moves, from the kept snapshot." });
  $("#q-list .ph").innerHTML = "<h2>The quarter</h2>"; $("#q-list .pb").innerHTML = box;
  ["#q-detail .pb", "#q-moves .pb"].forEach((s) => ($(s).innerHTML = "")); $("#tl").innerHTML = ""; $("#tlt").hidden = true;
  $("#q-time .ph").innerHTML = "<h2>Day by day</h2>"; $("#q-time .legend").innerHTML = "";
  ticking();
}
function notStored() {
  const f = FAIL[S.q];
  $("#q-list .ph").innerHTML = "<h2>The quarter</h2>";
  $("#q-list .pb").innerHTML = f ? `<div class="empty">${esc(S.q)} could not be shown: ${esc(f)}. Choose another quarter, or check that the Kaiju server is running.</div>`
    : `<div class="empty">${esc(S.q)} has not been built yet. Building reads its bursts, rare filings and notice counts from the stored text and keeps them.</div><button class="build" id="build">Build this snapshot</button>`;
  if (f) delete FAIL[S.q];
  const b = $("#build"); if (b) b.onclick = () => go(S.q, true);
}

// ---------- the list: bursts, rare filings, notice counts, documents ----------
const storyLabel = (s) => (s.subject || []).slice(0, 3).join(", ") || `${s.members[0].sic_label || s.members[0].sic3}: ${words(s.members[0].kind)}`;
const notice = (m) => (words(m.kind) === m.code || !m.kind ? esc(words(m.code)) : `<code>${esc(m.code)}</code> ${esc(words(m.kind))}`);
const firstQuote = (a) => ((a && a.quotes) || []).find((q) => q.quote);
function renderList() {
  const d = D(), nk = ((d.kinds || {}).more || []).length + ((d.kinds || {}).fewer || []).length;
  const tabs = [["bursts", "Bursts", d.stories.length], ["rare", "Rare", d.rare.length], ["kinds", "Counts", nk]];
  $("#q-list .ph").innerHTML = `<h2>The quarter</h2><div class="sp"></div><div class="seg">${tabs.map(([k, l, n]) => `<button data-tab="${k}" aria-pressed="${S.tab === k}">${l}${n == null ? "" : `<span class="n">${fmtInt(n)}</span>`}</button>`).join("")}</div>`;
  $$("#q-list .seg button").forEach((b) => (b.onclick = () => { S.tab = b.dataset.tab; renderList(); }));
  const pb = $("#q-list .pb");
  if (S.tab === "bursts") {
    const co = (d.links || []).filter((l) => l.story == null);
    pb.innerHTML = (d.stories.length ? `<ol class="lines">${d.stories.map((s, i) => {
      const m = s.members[0], q = firstQuote(m.about), co_n = Math.max(...s.members.map((x) => x.companies || 0));
      return `<li data-id="s:${i}" class="${S.sel === "s:" + i ? "on" : ""}"><span class="no">${i + 1}</span><div>
        <div class="kind"><span class="dot" style="background:var(--k-burst)"></span>${esc(m.sic_label || m.sic3)}, ${esc(words(m.kind))}${co_n > 1 ? `, ${fmtInt(co_n)} in the busiest window` : ""}</div>
        <div class="lab">${esc(storyLabel(s))}</div>${q ? `<div class="said">${esc(q.quote)}</div>` : ""}</div></li>`; }).join("")}</ol>`
      : `<div class="empty">No burst passed the false-alarm control this quarter.</div>`)
      + `<div class="note" style="padding:8px 12px">Many companies of one industry with the same notice, far more than its own past. One office's batch of notices comes after them, marked, and raises no alarm by itself.</div>`
      + (co.length ? `<details class="fold"><summary>${co.length} compan${co.length === 1 ? "y" : "ies"} also in the quarter before</summary><ul class="links" style="font-size:12px;padding-left:16px">${co.map(linkLI).join("")}</ul></details>` : "")
      + ((d.mechanical || []).length ? `<details class="fold"><summary>${d.mechanical.length} burst${d.mechanical.length === 1 ? "" : "s"} set aside as mechanical</summary><table><thead><tr><th>Industry</th><th>Notice</th><th>Day</th></tr></thead><tbody>${d.mechanical.map((m) =>
        `<tr title="${esc(m.mechanical)}"><td class="t">${esc(m.sic_label || m.sic3)}</td><td>${notice(m)}</td><td>${dayLink(m.peak_day || m.first_day)}</td></tr>`).join("")}</tbody></table></details>` : "");
  } else if (S.tab === "rare") {
    pb.innerHTML = (d.rare.length ? `<ol class="lines">${d.rare.map((r, i) => { const q = firstQuote(r.about);
      return `<li data-id="r:${i}" class="${S.sel === "r:" + i ? "on" : ""}"><span class="no">${i + 1}</span><div>
        <div class="kind"><span class="dot" style="background:var(--k-rare)"></span>${notice(r)}, ${esc(r.day)}</div>
        <div class="lab">${esc(r.company || "")}</div>${q ? `<div class="said">${esc(q.quote)}</div>` : ""}</div></li>`; }).join("")}</ol>`
      : `<div class="empty">No rare filing this quarter.</div>`)
      + `<div class="note" style="padding:8px 12px">The ${fmtInt(d.rare.length)} rarest of the quarter, ranked by how rare the notice is and by the company's size. Not tested for significance.</div>`;
  } else {
    const block = (k, t) => { const r = (d.kinds || {})[k] || []; if (!r.length) return "";
      return `<div class="mv-h"><h3>${t}</h3></div><table><thead><tr><th>Notice</th><th class="num">This quarter</th><th class="num">Usual count</th></tr></thead><tbody>${r.map((x) =>
        `<tr title="Usual over ${esc(x.years)} earlier year${x.years === 1 ? "" : "s"}"><td class="wrap">${/^[0-9.]+$/.test(x.code) ? notice(x) : esc(words(x.code))}<span class="src">${esc(src(x.source))}${!/^[0-9.]+$/.test(x.code) && x.kind && words(x.kind) !== words(x.code) ? `, ${esc(words(x.kind))}` : ""}</span></td><td class="num">${fmtInt(x.documents)}</td><td class="num">${fmtInt(x.usual)}</td></tr>`).join("")}</tbody></table>`; };
    const nc = Object.entries(d.not_covered || {});
    pb.innerHTML = (block("more", "Notices far above earlier years") + block("fewer", "Notices far below earlier years") || `<div class="mv-h"><h3>Notices</h3></div><div class="empty">No notice was far above or below its earlier years.</div>`)
      + `<div class="note" style="padding:6px 12px 4px">Against the same quarter of up to three earlier years. Size of the gap, not a significance test.</div>`
      + `<div class="mv-h"><h3>Documents stored</h3></div><table><thead><tr><th>Source</th><th class="num">${d.closed ? "Quarter" : "So far"}</th><th class="num" title="The quarter before, in full">Before</th><th class="num" title="The same quarter in up to three earlier years">Usual</th></tr></thead><tbody>${d.sources.filter((x) => !x.error).map((x) =>
      `<tr><td class="wrap">${esc(src(x.source))}</td><td class="num">${fmtInt(x.documents)}</td><td class="num">${x.quarter_before == null ? "–" : fmtInt(x.quarter_before)}</td><td class="num">${x.usual == null ? "–" : fmtInt(x.usual)}</td></tr>`).join("")}</tbody></table>
      ${nc.length ? `<div class="note" style="padding:8px 12px">Not covered on some days: ${nc.map(([k, n]) => `${esc(src(k))} (${fmtInt(n)} days)`).join(", ")}.</div>` : ""}
      ${d.sources.filter((x) => x.error).map((x) => `<div class="note" style="padding:8px 12px">${esc(x.source)}: ${esc(x.error)}</div>`).join("")}`;
  }
  $$("#q-list li[data-id]").forEach((li) => (li.onclick = () => select(li.dataset.id)));
}
function linkLI(l) {
  return `<li>${esc(l.why[0].toUpperCase() + l.why.slice(1))}${SUGGEST.has(l.why) ? " (suggested)" : ""}, <a href="/quarter?quarter=${esc(l.to)}">${esc(l.to)}</a>: ${esc(l.detail)}.${l.day ? ` ${dayLink(l.day)}` : ""}</li>`;
}

// ---------- the selected burst or filing ----------
function quotes(qs) {
  return (qs || []).filter((q) => q.quote).slice(0, 2).map((q) => `<blockquote>${esc(q.quote)}<span class="who">${q.url ? `<a href="${safeHref(q.url)}" target="_blank" rel="noopener">${esc(short((q.company || "Filing").replace(/\.$/, ""), 60))}</a>` : esc(short(q.company || "", 60))}</span></blockquote>`).join("");
}
function tiesHTML(s) {
  const ind = IND(), out = [], seen = new Set();
  for (const m of s.members) {
    const t = (ind.ties || {})[m.sic3]; if (!t || seen.has(m.sic3)) continue; seen.add(m.sic3);
    const fs = t.funds.map((f) => { const r = (ind.drawn || {})[f] || {};
      return `<button data-fund="${esc(f)}">${esc(f)}</button> ${chg(r.change)}${r.z != null ? `, ${times(r.z)} times usual` : ""}`; });
    const ff = t.ff49;
    out.push(`<div><b style="font-weight:600;color:var(--ink)">${esc(m.sic_label || m.sic3)}</b>: ${fs.length ? `its fund${fs.length > 1 ? "s" : ""} over the quarter ${fs.join("; ")}.` : "no fund in Kaiju's table priced for this quarter."}</div>`);
    if (ff && ff.return != null) out.push(`<div>Known later: Fama-French ${esc(ff.name)}${ff.every_code ? "" : " (most of its codes)"} ${chg(ff.return)} over the quarter, ${times(ff.z)} times usual. Published about two months after the quarter, so not known during it.</div>`);
  }
  return out.length ? `<div><div class="note" style="margin-bottom:4px">Its industry in the markets</div><div class="ties">${out.join("")}</div><div class="note" style="margin-top:4px">The industry-to-fund link is Kaiju's own table from SIC codes, an approximation, not the fund's holdings.</div></div>` : "";
}
function storyCase(i) {
  const d = D(), s = d.stories[i], a = s.members[0].about || {};
  const rows = s.members.map((m) => `<tr class="grp"><td colspan="4">${esc(m.sic_label || m.sic3)}${m.office ? " (one office's batch)" : ""}, ${notice(m)}</td></tr><tr><td>${m.first_day === m.last_day ? dayLink(m.first_day) : `${dayLink(m.first_day)} to ${esc(m.last_day.slice(5))}`}</td><td class="num">${fmtInt(m.filings)}</td><td class="num">${fmtInt(m.companies)} <span class="muted">vs ${fmt1(m.expected)}</span></td><td class="num">${pval(m.p)}</td></tr>`).join("");
  const ph = (a.phrases || []).slice(0, 5);
  const ls = (d.links || []).filter((l) => l.story === i);
  return `<div class="case"><div class="note"><span class="dot" style="background:var(--k-burst)"></span>Burst of filings, ${i + 1} of ${d.stories.length}, passes the false-alarm control</div>
    <h3>${esc(storyLabel(s))}</h3>
    <div class="tw"><table><thead><tr><th>Days</th><th class="num">Filings</th><th class="num" title="Companies in the busiest window, against the number expected from the industry's own past">Busiest window vs expected</th><th class="num" title="The test's p-value before the false-alarm control; the burst passed that control">p</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${ph.length ? `<div class="tw"><table><thead><tr><th>Words these filings share</th><th class="num">In these</th><th class="num">In ordinary ones</th></tr></thead><tbody>${ph.map((x) => `<tr><td class="t">${esc(x.phrase)}</td><td class="num">${fmtInt(x.in_group)} of ${fmtInt(x.of_group)}</td><td class="num">${fmtInt(x.in_ordinary)} of ${fmtInt(x.of_ordinary)}</td></tr>`).join("")}</tbody></table></div>` : ""}
    ${quotes(a.quotes)}
    ${a.not_read ? `<div class="note">${fmtInt(a.not_read)} filing${a.not_read === 1 ? "" : "s"} could not be read${(a.not_read_reasons || []).length ? ` (${esc(a.not_read_reasons.join("; "))})` : ""}.</div>` : ""}
    ${tiesHTML(s)}
    ${ls.length ? `<div><div class="note" style="margin-bottom:4px">Connected to earlier snapshots</div><ul class="links">${ls.map(linkLI).join("")}</ul><div class="note" style="margin-top:4px">By rule; a connection marked suggested rests on matching words and is not a fact.</div></div>` : ""}
    <div class="note">Trust: official codes; counted by rule; quotes are the filings' own text.</div></div>`;
}
function rareCase(i) {
  const r = D().rare[i], a = r.about || {};
  return `<div class="case"><div class="note"><span class="dot" style="background:var(--k-rare)"></span>Rare filing, ${i + 1} of ${D().rare.length}, ranked by rule, not tested</div>
    <h3>${esc(r.company || "")}</h3>
    <dl><dt>Notice</dt><dd>${notice(r)}</dd><dt>Day</dt><dd>${dayLink(r.day)}, ${wd(r.day)}</dd><dt>Source</dt><dd>${esc(src(r.source))}</dd>
    ${a.url ? `<dt>Filing</dt><dd><a href="${safeHref(a.url)}" target="_blank" rel="noopener">${esc(a.title || "Filing")}</a></dd>` : ""}</dl>
    <div class="why">${esc(r.why)}.</div>
    ${quotes(a.quotes)}
    ${a.not_read ? `<div class="note">The filing's text could not be read${(a.not_read_reasons || []).length ? ` (${esc(a.not_read_reasons.join("; "))})` : ""}.</div>` : ""}
    <div class="note">Trust: official codes; ranked by rule; quotes are the filing's own text.</div></div>`;
}
function renderDetail() {
  const pb = $("#q-detail .pb");
  if (!S.sel) { pb.innerHTML = `<div class="empty">Pick a burst or a rare filing, in the list or on the time line.</div>`; return; }
  const [k, n] = S.sel.split(":");
  pb.innerHTML = k === "s" ? storyCase(+n) : rareCase(+n);
  pb.scrollTop = 0;
  $$("#q-detail [data-fund]").forEach((b) => (b.onclick = () => { S.fund = b.dataset.fund; renderTime(); renderMoves(); }));
}
function keepInView(el, box) {
  if (!el || !box) return;
  const a = el.offsetTop, b = a + el.offsetHeight;   // .pb is positioned, so offsets are within it
  if (a < box.scrollTop) box.scrollTop = a; else if (b > box.scrollTop + box.clientHeight) box.scrollTop = b - box.clientHeight;
}
function storyFund(i) {
  const ind = IND(), s = D().stories[i];
  for (const m of s.members) { const t = (ind.ties || {})[m.sic3]; if (t && t.funds.length) return t.funds[0]; }
  return null;
}
function select(id) {
  S.sel = S.sel === id ? null : id;
  if (S.sel && S.sel[0] === "s") { const f = storyFund(+S.sel.slice(2)); if (f) S.fund = f; }
  if (S.sel) { const t = S.sel[0] === "s" ? "bursts" : "rare"; if (S.tab !== t) S.tab = t; }
  renderList(); renderDetail(); renderTime(); renderMoves();
  keepInView($(`#q-list li[data-id="${S.sel}"]`), $("#q-list .pb"));
}

// ---------- day by day: the S&P 500 and one fund since the quarter began, bursts and rare filings under them ----------
function fundNow() {
  const p = IND().paths || {};
  if (S.fund && p[S.fund]) return S.fund;
  const f = (IND().funds || [])[0]; return f ? f.ticker : null;
}
function days() {
  const d = D(), p = IND().paths || {}, sp = p["^GSPC"];
  if (sp && sp.length) return sp.map((x) => x[0]);
  const out = [], t = new Date(d.from + "T12:00:00Z"), end = new Date(d.to + "T12:00:00Z");
  while (t <= end) { if (![0, 6].includes(t.getUTCDay())) out.push(t.toISOString().slice(0, 10)); t.setUTCDate(t.getUTCDate() + 1); }
  return out;
}
function renderTime() {
  const d = D(), ind = IND(), p = ind.paths || {}, f = fundNow(), ds = days(), dr = (ind.drawn || {})[f];
  const opts = Object.keys(p).filter((t) => t !== "^GSPC").sort();
  $("#q-time .ph").innerHTML = `<h2>Day by day</h2><span class="sub">percent since the last close before the quarter, ${d.closed ? "as known at its end" : "so far"}</span><div class="sp"></div><div class="seg"><button data-v="chart" aria-pressed="${S.view === "chart"}">Chart</button><button data-v="table" aria-pressed="${S.view === "table"}">Table</button></div>`;
  $$("#q-time .seg button").forEach((b) => (b.onclick = () => { S.view = b.dataset.v; renderTime(); }));
  $("#q-time .legend").innerHTML = `<span><span class="sw" style="background:var(--mute)"></span>S&amp;P 500</span>
    ${opts.length ? `<span><span class="sw" style="background:var(--ink)"></span><label class="muted" for="fund">Fund</label><select id="fund">${opts.map((t) => `<option value="${esc(t)}"${t === f ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>${dr && dr.title ? `<span>${esc(short(dr.title, 40))}</span>` : ""}</span>` : ""}
    <span><svg width="22" height="8" aria-hidden="true"><rect x="0" y="2" width="22" height="4" rx="2" fill="var(--k-burst)"/><circle cx="15" cy="4" r="3.5" fill="var(--k-burst)" stroke="var(--panel)" stroke-width="2"/></svg>Burst, first to last day, dot on the busiest; numbered as in the list</span>
    <span><svg width="6" height="10" aria-hidden="true"><rect x="2" y="0" width="2" height="10" fill="var(--k-rare)"/></svg>Rare filing</span>`;
  const fs = $("#fund"); if (fs) fs.onchange = (e) => { S.fund = e.target.value; renderTime(); renderMoves(); };
  const svg = $("#tl"), tbl = $("#tlt"), box = svg.parentElement;
  if (S.view === "table") { svg.style.display = "none"; tbl.hidden = false; tbl.innerHTML = timeTable(ds, p, f); return; }
  svg.style.display = ""; tbl.hidden = true;
  const W = box.clientWidth, n = ds.length; if (!W || !box.clientHeight) return;
  const idx = new Map(ds.map((x, i) => [x, i]));
  // a filing on a weekend or holiday is drawn on the next trading day: the first close that could answer it
  const at = (day) => { if (idx.has(day)) return idx.get(day); for (let i = 0; i < n; i++) if (ds[i] >= day) return i; return n - 1; };
  const nl = d.stories.length, laneH = 20, mL = 52, mR = 108, mT = 12, axisH = 20;
  const lanesH = laneH * (nl + 1) + 8, minChart = 110;
  const H = Math.max(box.clientHeight, mT + minChart + 14 + lanesH + axisH);
  box.style.overflowY = H > box.clientHeight ? "auto" : "hidden"; svg.style.height = H + "px";
  const top = mT, chartH = H - mT - axisH - lanesH - 14;
  const x = (i) => mL + (n <= 1 ? 0 : (i / (n - 1)) * (W - mL - mR));
  const series = [["^GSPC", "var(--mute)", "S&P 500"], [f, "var(--ink)", f]].filter(([t]) => t && p[t]);
  const vals = series.flatMap(([t]) => p[t].map((v) => v[1])).concat([0]);
  let lo = Math.min(...vals), hi = Math.max(...vals); const pad = (hi - lo) * 0.08 || 1; lo -= pad; hi += pad;
  const y = (v) => top + chartH - ((v - lo) / (hi - lo)) * chartH;
  const step = niceStep((hi - lo) / 5), ticks = []; for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) ticks.push(+v.toFixed(6));
  let h = `<g class="grid">${ticks.map((v) => `<line x1="${mL}" x2="${W - mR}" y1="${y(v)}" y2="${y(v)}"/>`).join("")}</g>`;
  h += ticks.map((v) => `<text class="ax" x="${mL - 6}" y="${y(v) + 4}" text-anchor="end">${sgn((v > 0 ? "+" : "") + (step < 1 ? v.toFixed(1) : v.toFixed(0)))}%</text>`).join("");
  if (lo < 0 && hi > 0) h += `<line class="zero" x1="${mL}" x2="${W - mR}" y1="${y(0)}" y2="${y(0)}"/>`;
  const laneTop = top + chartH + 14, bottom = H - axisH;
  const months = ds.map((dd, i) => [dd, i]).filter(([dd], i) => i > 0 && dd.slice(5, 7) !== ds[i - 1].slice(5, 7));
  h += `<g class="grid">${months.map(([, i]) => `<line x1="${x(i)}" x2="${x(i)}" y1="${top}" y2="${bottom}"/>`).join("")}</g>`;
  h += months.map(([dd, i]) => `<text class="ax" x="${x(i) + 3}" y="${H - 6}">${MON[+dd.slice(5, 7) - 1]} ${+dd.slice(8, 10)}</text>`).join("");
  h += `<line class="sep" x1="0" x2="${W}" y1="${laneTop - 7}" y2="${laneTop - 7}"/>`;
  const ends = [];
  for (const [t, col, name] of series) {
    const pts = p[t].filter((v) => idx.has(v[0])).map((v) => `${x(idx.get(v[0])).toFixed(1)},${y(v[1]).toFixed(1)}`).join(" ");
    h += `<polyline class="ln" points="${pts}" stroke="${col}"/>`;
    const last = p[t][p[t].length - 1]; ends.push({ y: y(last[1]), t: `${name} ${sgn((last[1] > 0 ? "+" : "") + last[1].toFixed(1))}%`, x: x(at(last[0])) });
  }
  ends.sort((a, b) => a.y - b.y); for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 13) ends[i].y = ends[i - 1].y + 13;
  h += ends.map((e) => `<text class="lab" x="${e.x + 6}" y="${e.y + 4}">${esc(e.t)}</text>`).join("");
  d.stories.forEach((st, k) => {
    const id = "s:" + k, y0 = laneTop + k * laneH, cy = y0 + laneH / 2, on = S.sel === id;
    const bars = st.members.map((m) => { const a = x(at(m.first_day)), b = x(at(m.last_day)), pk = x(at(m.peak_day || m.first_day));
      return `<rect x="${a - 2}" y="${cy - 2}" width="${Math.max(4, b - a + 4)}" height="4" rx="2" fill="var(--k-burst)"/><circle cx="${pk}" cy="${cy}" r="4" fill="var(--k-burst)" stroke="var(--panel)" stroke-width="2"/>`; }).join("");
    h += `<g class="lane${on ? " on" : ""}" data-id="${id}" tabindex="0" role="button" aria-label="Burst ${k + 1}: ${esc(storyLabel(st))}"><rect class="hit" x="0" y="${y0}" width="${W}" height="${laneH}"/><text class="lab" x="${mL - 6}" y="${cy + 4}" text-anchor="end">${k + 1}</text>${bars}</g>`;
  });
  const ry = laneTop + nl * laneH, rcy = ry + laneH / 2, seen = {};
  h += `<text class="lab" x="${mL - 6}" y="${rcy + 4}" text-anchor="end">Rare</text>`;
  h += d.rare.map((r, i) => { const xi = x(at(r.day)), k = (seen[xi] = (seen[xi] || 0) + 1) - 1, xx = xi + k * 4;   // same day: side by side
    return `<g class="lane${S.sel === "r:" + i ? " on" : ""}" data-id="r:${i}" tabindex="0" role="button" aria-label="Rare filing ${i + 1}: ${esc(r.company || "")}, ${esc(r.day)}"><rect class="hit" x="${xx - 2}" y="${ry}" width="4" height="${laneH}"/><rect x="${xx - 1}" y="${rcy - 6}" width="2" height="12" fill="var(--k-rare)"/></g>`; }).join("");
  h += `<line class="cross" id="cross" x1="0" x2="0" y1="${top}" y2="${bottom}" visibility="hidden"/><rect id="hov" x="${mL}" y="${top}" width="${W - mL - mR}" height="${chartH}" fill="transparent"/>`;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.innerHTML = h;
  const cross = $("#cross"), dayAt = (e) => { const r = svg.getBoundingClientRect(); return Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - mL) / (W - mL - mR)) * (n - 1)))); };
  const guide = (i) => { cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible"); };
  $$("#tl .lane").forEach((g) => {
    g.onclick = () => select(g.dataset.id);
    g.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(g.dataset.id); } };
    g.onmousemove = (e) => { guide(dayAt(e)); tip(laneTip(g.dataset.id), e); }; g.onmouseleave = () => { cross.setAttribute("visibility", "hidden"); tip(null); };
  });
  const hov = $("#hov");
  hov.onmousemove = (e) => { const i = dayAt(e); guide(i); tip(dayTip(ds[i], p, f), e); };
  hov.onmouseleave = () => { cross.setAttribute("visibility", "hidden"); tip(null); };
}
function niceStep(raw) { const m = Math.pow(10, Math.floor(Math.log10(raw || 1))), r = raw / m; return (r <= 1 ? 1 : r <= 2 ? 2 : r <= 2.5 ? 2.5 : r <= 5 ? 5 : 10) * m; }
const valOn = (p, t, day) => { const v = (p[t] || []).find((x) => x[0] === day); return v ? v[1] : null; };
function running(day) { return D().stories.map((s, i) => [s, i]).filter(([s]) => s.members.some((m) => m.first_day <= day && day <= m.last_day)); }
function dayTip(day, p, f) {
  const rn = running(day), rr = D().rare.filter((r) => r.day === day);
  return `<b>${wd(day)} ${esc(day)}</b><br>S&amp;P 500 ${chg(valOn(p, "^GSPC", day))}${f ? `<br>${esc(f)} ${chg(valOn(p, f, day))}` : ""}
    ${rn.length ? `<br>Bursts running: ${rn.map(([s, i]) => `${i + 1}`).join(", ")}` : ""}${rr.length ? `<br>Rare filings: ${rr.map((r) => esc(short(r.company || "", 28))).join(", ")}` : ""}`;
}
function laneTip(id) {
  const [k, n] = id.split(":");
  if (k === "r") { const r = D().rare[+n]; return `<b>${esc(r.company || "")}</b><br>${esc(r.code)} ${esc(words(r.kind))}, ${esc(r.day)}`; }
  const s = D().stories[+n];
  return `<b>${esc(storyLabel(s))}</b>${s.members.map((m) => `<br>${esc(m.sic_label || m.sic3)}, ${esc(words(m.kind))}: ${esc(m.first_day)} to ${esc(m.last_day)}, ${fmtInt(m.filings)} filings`).join("")}`;
}
function timeTable(ds, p, f) {
  return `<table><thead><tr><th>Day</th><th class="num">S&amp;P 500, %</th>${f ? `<th class="num">${esc(f)}, %</th>` : ""}<th>Bursts running</th><th>Rare filings</th></tr></thead><tbody>${ds.map((day) => {
    const rn = running(day), rr = D().rare.filter((r) => r.day === day);
    return `<tr><td>${wd(day)} ${dayLink(day)}</td><td class="num">${chg(valOn(p, "^GSPC", day))}</td>${f ? `<td class="num">${chg(valOn(p, f, day))}</td>` : ""}<td>${rn.map(([, i]) => i + 1).join(", ") || '<span class="muted">–</span>'}</td><td class="t">${rr.map((r) => esc(r.company || "")).join(", ") || '<span class="muted">–</span>'}</td></tr>`; }).join("")}</tbody></table>`;
}

// ---------- what moved over the quarter ----------
const TOP = 7;
function cut(key, rows, keep = () => false) { return S.more[key] ? rows : rows.filter((r, i) => i < TOP || keep(r)); }
const moreBtn = (key, n) => (n > TOP ? `<button class="more" data-more="${key}">${S.more[key] ? `Largest ${TOP} only` : `All ${n}`}</button>` : "");
function renderMoves() {
  const d = D(), ind = IND(), f = fundNow();
  $("#q-moves .sub").textContent = "";
  const tied = new Set(); if (S.sel && S.sel[0] === "s") d.stories[+S.sel.slice(2)].members.forEach((m) => { const t = (ind.ties || {})[m.sic3]; if (t && t.ff49) tied.add(t.ff49.short); });
  let h = `<div class="mv-h"><h3>Markets</h3><span class="note">${d.closed ? "as they stood at the quarter's end" : "so far"}</span></div>`;
  h += d.moves.length ? `<table><thead><tr><th>Series</th><th class="num">Change</th><th class="num">Times usual</th></tr></thead><tbody>${cut("markets", d.moves).map((m) =>
    `<tr title="${esc(m.title)}: ${fmt1(m.from)} to ${fmt1(m.to)}"><td class="t">${esc(seriesName(m.title))}</td><td class="num">${m.change_unit === "percent" ? chg(m.change) : chg(m.change, " pts", 2)}</td><td class="num">${times(m.z)}</td></tr>`).join("")}</tbody></table>${moreBtn("markets", d.moves.length)}`
    : `<div class="empty">No market series had enough history over this quarter.</div>`;
  if (ind.error) h += `<div class="note mv-n">${esc(ind.error)}.</div>`;
  if ((ind.funds || []).length) {
    h += `<div class="mv-h"><h3>Industry funds</h3><span class="note">pick one to draw it</span></div><table><thead><tr><th>Fund</th><th class="num">Change</th><th class="num">Times usual</th><th class="num">Against S&amp;P</th></tr></thead><tbody>${cut("funds", ind.funds, (r) => r.ticker === f).map((r) =>
      `<tr class="pick${r.ticker === f ? " on" : ""}" data-fund="${esc(r.ticker)}" title="${esc(r.title)}"><td class="t"><code>${esc(r.ticker)}</code> ${esc(r.title.replace(/ ETF$/, ""))}</td><td class="num">${chg(r.change)}</td><td class="num">${times(r.z)}</td><td class="num">${r.vs_market == null ? "–" : sgn((r.vs_market > 0 ? "+" : "") + r.vs_market.toFixed(1)) + " pp"}</td></tr>`).join("")}</tbody></table>${moreBtn("funds", ind.funds.length)}`;
  }
  h += `<div class="note mv-n">Times usual: the change in units of what is usual for that many days in the year before; the direction is in Change. Size, not a significance test. Against S&amp;P: the fund's change less the S&amp;P 500's, in percentage points.</div>`;
  const L = ind.later;
  if (L) {
    const all = Object.values(L.industries || {}).sort((a, b) => Math.abs(b.z) - Math.abs(a.z) || a.short.localeCompare(b.short));
    h += `<div class="mv-h later"><h3>Known later: 49 industries</h3><span class="note">not known during the quarter</span></div>`;
    h += all.length ? `<table><thead><tr><th>Fama-French industry</th><th class="num">Return</th><th class="num">Times usual</th></tr></thead><tbody>${cut("later", all, (r) => tied.has(r.short)).map((r) =>
      `<tr class="${tied.has(r.short) ? "on" : ""}"><td class="t">${esc(r.name)}</td><td class="num">${chg(r.return)}</td><td class="num">${times(r.z)}</td></tr>`).join("")}</tbody></table>${moreBtn("later", all.length)}` : "";
    h += `<div class="note mv-n">${L.note ? esc(L.note) + ". " : ""}Value-weighted returns from CRSP in Kenneth French's library, published about two months after the quarter.${L.through ? ` Kaiju holds them through ${esc(L.through)}.` : ""}</div>`;
  } else if (S.asof) h += `<div class="mv-h later"><h3>Known later</h3></div><div class="note mv-n">Hidden: rewound to ${esc(S.asof)}, when the Fama-French industries for this quarter were not yet published.</div>`;
  $("#q-moves .pb").innerHTML = h;
  $$("#q-moves tr[data-fund]").forEach((tr) => (tr.onclick = () => { S.fund = tr.dataset.fund; renderTime(); renderMoves(); }));
  $$("#q-moves [data-more]").forEach((b) => (b.onclick = () => { S.more[b.dataset.more] = !S.more[b.dataset.more]; renderMoves(); }));
}

function renderFoot() {
  const d = D(); if (!d || !d.stored) { $("#foot").innerHTML = ""; return; }
  const nl = (d.not_linked || []).length ? ` Not linked yet to ${d.not_linked.join(" and ")}: not built.` : "";
  $("#foot").innerHTML = `<span>${fmtInt(d.trading_days)} trading days, ${fmtInt(d.tested)} tests, false alarms controlled each day.${(d.linked_to || []).length ? ` Linked to ${d.linked_to.join(" and ")}.` : ""}${nl}</span><span class="sp" style="flex:1"></span><span>Links say two things share something recorded, not that one caused the other.</span>`;
}
function render() {
  tip(null); renderTop(); renderFoot();
  const d = D();
  if (!d || !d.stored) { notStored(); $("#q-detail .pb").innerHTML = ""; $("#q-moves .pb").innerHTML = ""; $("#tl").innerHTML = ""; $("#q-time .legend").innerHTML = ""; return; }
  if (!S.sel) S.sel = d.stories.length ? "s:0" : d.rare.length ? "r:0" : null;
  if (S.sel && S.sel[0] === "s") { const f = storyFund(+S.sel.slice(2)); if (f && !S.fund) S.fund = f; }
  renderList(); renderDetail(); renderTime(); renderMoves();
}
addEventListener("resize", () => D() && D().stored && renderTime());
addEventListener("keydown", (e) => {
  if (["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;
  if (e.key === "ArrowLeft" && LIST.includes(qshift(S.q, -1))) go(qshift(S.q, -1));
  if (e.key === "ArrowRight" && LIST.includes(qshift(S.q, 1))) go(qshift(S.q, 1));
  if (e.key === "Escape" && S.sel) select(S.sel);
});
(async () => {
  try { const qs = await (await fetch("/api/quarters")).json(); LIST = qs.quarters.filter((q) => q >= "2001Q1"); STORED = qs.stored.slice(); }
  catch (e) { $("#q-list .pb").innerHTML = `<div class="empty">The list of quarters could not be read. Check that the Kaiju server is running.</div>`; return; }
  LIST.sort();
  if (!LIST.length) { $("#q-list .pb").innerHTML = `<div class="empty">This store holds no filings yet, so there is no quarter to show. Quarters appear after the documents are captured (the nightly capture job).</div>`; return; }
  go(LIST.includes(S.q) ? S.q : STORED[STORED.length - 1] || LIST[LIST.length - 1]);
})();
