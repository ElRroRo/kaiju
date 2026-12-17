// Over months: the date page's fourth view (design approved 2026-12-08, the design notes The day's
// wording phrases, followed week by week through 8-K text a year either side of the day (kaiju/stories.py).
// Take A: one wording, who joins it. Take B: all the wordings on one time line, the hand-off between them.
window.Months = (() => {
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const fmt = (iso) => { const [y, m, d] = iso.split("-").map(Number); return `${d} ${MON[m - 1]} ${y}`; };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const safeHref = (u) => esc(/^https?:\/\//i.test(String(u ?? "").trim()) ? String(u).trim() : "#");  // ingested links: http(s) only
  const int = (n) => Number(n).toLocaleString("en-US");
  const M = { box: null, key: null, data: null, k: 0, w: 0, take: "A", group: null, timer: null, err: null, U: null, FIRST: null, CIKS: null };

  // the same rule as kaiju/stories.py pick_phrases: every phrase of a significant group, then each other group's lead
  function pick(wording) {
    const out = [];
    for (const w of wording || []) if (w.significant) for (const p of w.phrases || []) if (!out.includes(p)) out.push(p);
    for (const w of wording || []) if (!w.significant && (w.phrases || [])[0] && !out.includes(w.phrases[0])) out.push(w.phrases[0]);
    return out.filter((p) => /^[a-z][a-z' &-]*$/.test(p) && p.split(" ").length <= 6).slice(0, 10);
  }
  function derive() {
    const D = M.data, NW = D.weeks.length;
    // usual range: what 22 of the 26 weeks ending four weeks before stayed at or under
    M.U = D.wordings.map((r) => r.counts.map((_, i) => { if (i < 30) return null; const s = r.counts.slice(i - 30, i - 4).sort((a, b) => a - b); return { med: (s[12] + s[13]) / 2, max: s[21] }; }));
    M.FIRST = D.wordings.map((_, k) => { const m = new Map(); for (const f of D.filings) if (f.ph.includes(k) && !m.has(f.cik)) m.set(f.cik, f.day); return m; });
    M.CIKS = D.wordings.map((_, k) => new Set(D.filings.filter((f) => f.ph.includes(k)).map((f) => f.cik)));
    const d0 = D.weeks.findIndex((w) => w > D.day);
    M.w = Math.max(0, (d0 < 0 ? NW : d0) - 1);
    M.k = 0; M.group = null;
  }
  const nice = (m) => { for (const s of [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500]) if (m / s <= 5) return s; return 1000; };

  async function show(box, day, asof, wording) {
    M.box = box;
    const phrases = pick(wording);
    if (!phrases.length) { box.innerHTML = `<p class="mnote">This day has no wording line, so there is nothing to follow over months. Pick a day with a wording line (its kind is shown in the list).</p>`; return; }
    const key = [day, asof, phrases.join("|")].join("#");
    if (M.key !== key) { M.key = key; M.data = null; M.err = null; }
    if (M.data) return draw();
    clearTimeout(M.timer);
    if (!M.t0 || M.t0key !== key) { M.t0 = Date.now(); M.t0key = key; }
    if (!box.querySelector(".wait")) box.innerHTML = waitBox({ t0: M.t0, expected: 40, title: `Following ${phrases.length} of this day's wordings over months`,
      body: `Kaiju is counting, week by week, which companies used ${phrases.slice(0, 3).map((p) => "“" + esc(p) + "”").join(", ")}${phrases.length > 3 ? " and the rest" : ""} in their 8-Ks, from a year before this day to a year after it. A day is read once (usually under a minute, at most about two) and kept.` });
    ticking();
    const q = new URLSearchParams({ day, phrases: phrases.join("|") }); if (asof) q.set("as_of", asof);
    try {
      const r = await fetch("/api/stories?" + q), j = await r.json();
      if (M.key !== key) return;
      if (!r.ok) throw new Error(j.detail || "the server answered " + r.status);
      if (j.state === "running") { M.timer = setTimeout(() => show(box, day, asof, wording), 3000); return; }
      if (j.state === "failed") throw new Error(j.why);
      M.data = j; derive(); draw();
    } catch (e) { box.innerHTML = waitBox({ bad: true, title: "Could not follow the wordings", body: `${esc(e.message)}. Pick Over months again to retry.` }); }
  }

  function spark(r, NW) {
    const w = 72, h = 18, mx = Math.max(...r.counts, 1), bw = w / NW;
    return `<svg width="${w}" height="${h}" aria-hidden="true">${r.counts.map((c, i) => c ? `<rect x="${(i * bw).toFixed(1)}" y="${(h - Math.max(1, c / mx * h)).toFixed(1)}" width="${Math.max(.8, bw - .2).toFixed(1)}" height="${Math.max(1, c / mx * h).toFixed(1)}" fill="var(--k-phrase)" opacity=".8"/>` : "").join("")}</svg>`;
  }
  function axis(W, x0, x1, y) {
    let out = "", last = -1e9;
    W.forEach((iso, i) => { const [yy, m] = iso.split("-").map(Number), prev = i ? Number(W[i - 1].split("-")[1]) : null;
      const x = x0 + i * (x1 - x0) / W.length;
      if ((i === 0 || m !== prev) && (m % 3 === 1 || i === 0) && x - last > 48) { last = x;
        out += `<line x1="${x}" x2="${x}" y1="${y}" y2="${y + 4}" stroke="var(--frame-2)"/><text x="${x + 2}" y="${y + 15}" font-size="11" fill="var(--mute)">${m === 1 || i === 0 ? MON[m - 1] + " " + yy : MON[m - 1]}</text>`; } });
    return out;
  }
  function dayMark(x, y0, y1) { return `<line x1="${x}" x2="${x}" y1="${y0}" y2="${y1}" stroke="var(--mute)" stroke-dasharray="2 3"/>`; }
  function bars(k, x0, x1, y0, y1, share) {
    const D = M.data, r = D.wordings[k], u = M.U[k], NW = D.weeks.length, bw = (x1 - x0) / NW, mx = Math.max(...r.counts, 1), sc = (y1 - y0) / mx;
    let out = "";
    u.forEach((v, i) => { if (v && v.max > 0) out += `<rect x="${(x0 + i * bw).toFixed(1)}" y="${(y1 - v.max * sc).toFixed(1)}" width="${bw.toFixed(2)}" height="${(v.max * sc).toFixed(1)}" fill="color-mix(in oklab, var(--frame) 75%, transparent)"/>`; });
    r.counts.forEach((c, i) => { if (!c) return;
      const x = x0 + i * bw + .5, w = Math.max(1, bw - 1), above = u[i] && c > u[i].max;
      if (share) { const s = share[i]; out += `<rect x="${x.toFixed(1)}" y="${(y1 - c * sc).toFixed(1)}" width="${w.toFixed(1)}" height="${(c * sc).toFixed(1)}" fill="var(--frame-2)"/>`;
        if (s) out += `<rect x="${x.toFixed(1)}" y="${(y1 - s * sc).toFixed(1)}" width="${w.toFixed(1)}" height="${(s * sc).toFixed(1)}" fill="var(--k-phrase)"/>`; return; }
      const j = r.joins[i]; // the bar's solid foot: firms writing it for the first time in the window
      out += `<rect x="${x.toFixed(1)}" y="${(y1 - c * sc).toFixed(1)}" width="${w.toFixed(1)}" height="${(c * sc).toFixed(1)}" fill="var(--k-phrase)" opacity="${above ? .42 : .22}"/>`;
      if (j) out += `<rect x="${x.toFixed(1)}" y="${(y1 - j * sc).toFixed(1)}" width="${w.toFixed(1)}" height="${(j * sc).toFixed(1)}" fill="var(--k-phrase)" opacity="${above ? 1 : .55}"/>`; });
    return { svg: out, sc, mx, bw };
  }
  function chartA(width) {
    const D = M.data, k = M.k, r = D.wordings[k], NW = D.weeks.length, L = 44, R = width - 14, T = 40, B = 260;
    const b = bars(k, L, R, T, B), step = nice(b.mx), dx = L + (D.weeks.findIndex((w) => w > D.day) - .5) * b.bw;
    let out = `<text x="${L}" y="18" font-size="12" fill="var(--ink-2)">Filings a week saying <tspan fill="var(--ink)" font-weight="600">“${esc(r.phrase)}”</tspan>; the solid foot is firms saying it for the first time; the grey band is the usual range</text>`;
    for (let v = 0; v <= b.mx; v += step) { const y = B - v * b.sc; out += `<line x1="${L}" x2="${R}" y1="${y}" y2="${y}" stroke="var(--frame)" stroke-dasharray="${v ? "2 3" : ""}"/><text x="${L - 6}" y="${y + 4}" font-size="11" fill="var(--mute)" text-anchor="end">${v}</text>`; }
    out += b.svg + axis(D.weeks, L, R, B);
    if (dx > L) out += dayMark(dx, T - 8, B) + `<text x="${dx - 5}" y="${T + 26}" font-size="11" fill="var(--mute)" text-anchor="end">this day</text>`;
    const done = []; r.counts.map((c, i) => ({ c, i })).filter(({ c, i }) => M.U[k][i] && c > M.U[k][i].max).sort((a, b2) => b2.c - a.c).slice(0, 4)
      .forEach(({ c, i }) => { if (done.some((j) => Math.abs(j - i) < 3)) return; done.push(i); out += `<text x="${L + (i + .5) * b.bw}" y="${B - c * b.sc - 4}" font-size="11" fill="var(--ink)" text-anchor="middle">${c}</text>`; });
    const groups = new Map();
    D.filings.forEach((f) => { if (!f.ph.includes(k)) return; if (!groups.has(f.g)) groups.set(f.g, new Array(NW).fill(0)); groups.get(f.g)[f.w]++; });
    const first3 = (a) => { const i = a.findIndex((c) => c >= 3); return i < 0 ? NW - a.reduce((s, c) => s + c, 0) * 1e-3 : i; };
    const rows = [...groups.entries()].sort((a, b2) => first3(a[1]) - first3(b2[1])).slice(0, 10);
    let y = B + 54; const gmax = Math.max(...rows.flatMap(([, a]) => a), 1), RH = 17;
    out += `<text x="${L}" y="${y - 22}" font-size="12" fill="var(--ink-2)">Who is saying it: filings a week by industry, in the order each industry first said it three times in a week</text>`;
    rows.forEach(([g, a]) => { const tot = a.reduce((s, c) => s + c, 0), on = M.group === g;
      out += `<text class="rowlab" data-g="${esc(g)}" x="${L}" y="${y - 3}" font-size="11" fill="${on ? "var(--ink)" : "var(--ink-2)"}"${on ? ' font-weight="600"' : ""}>${esc(g)}<tspan fill="var(--mute)" font-weight="400">: ${tot} filing${tot === 1 ? "" : "s"}${on ? ", picked; click again to show all" : ""}</tspan></text>`;
      a.forEach((c, i) => { if (c) out += `<rect x="${(L + i * b.bw).toFixed(1)}" y="${y}" width="${Math.max(1, b.bw - .6).toFixed(1)}" height="${RH - 3}" fill="var(--k-phrase)" opacity="${(.15 + .85 * Math.sqrt(c / gmax)).toFixed(2)}"/>`; });
      out += `<rect class="hit" data-g="${esc(g)}" x="${L}" y="${y}" width="${R - L}" height="${RH - 3}"/>`; y += RH + 16; });
    out += `<line x1="${L + (M.w + .5) * b.bw}" x2="${L + (M.w + .5) * b.bw}" y1="${T - 4}" y2="${y - 10}" stroke="var(--att)"/>`;
    for (let i = 0; i < NW; i++) out += `<rect class="hit" data-w="${i}" x="${(L + i * b.bw).toFixed(1)}" y="${T}" width="${b.bw.toFixed(2)}" height="${B - T}"/>`;
    return { svg: out, h: y + 8 };
  }
  function chartB(width) {
    const D = M.data, L = 44, R = width - 14, RH = 54, GAP = 26, sel = M.CIKS[M.k];
    const order = D.wordings.map((r, k) => ({ k, p: r.counts.indexOf(Math.max(...r.counts)) })).sort((a, b) => a.p - b.p);
    let out = `<text x="${L}" y="18" font-size="12" fill="var(--ink-2)">Every wording on one time line, each on its own scale, in the order they peaked. Solid: filings by firms that also wrote <tspan fill="var(--ink)" font-weight="600">“${esc(D.wordings[M.k].phrase)}”</tspan></text>`;
    let y = 44, bw = 0;
    order.forEach(({ k, p }) => { const r = D.wordings[k], share = r.counts.map(() => 0);
      D.filings.forEach((f) => { if (f.ph.includes(k) && sel.has(f.cik)) share[f.w]++; });
      const b = bars(k, L, R, y + 16, y + 16 + RH, k === M.k ? r.counts : share); bw = b.bw;
      const ov = k === M.k ? "" : `, ${[...M.CIKS[k]].filter((c) => sel.has(c)).length} of its ${r.companies} firms also wrote the picked one`;
      out += `<text class="rowlab" data-k="${k}" x="${L}" y="${y + 10}" font-size="12" fill="${k === M.k ? "var(--ink)" : "var(--ink-2)"}"${k === M.k ? ' font-weight="600"' : ""}>“${esc(r.phrase)}”<tspan fill="var(--mute)" font-weight="400">: ${r.filings ? `peak ${Math.max(...r.counts)} in the week of ${fmt(D.weeks[p])}${ov}` : "no filing in the window"}</tspan></text>`;
      out += `<line x1="${L}" x2="${R}" y1="${y + 16 + RH}" y2="${y + 16 + RH}" stroke="var(--frame)"/>` + b.svg + `<text x="${L - 6}" y="${y + 26}" font-size="11" fill="var(--mute)" text-anchor="end">${b.mx}</text>`;
      out += `<rect class="hit" data-k="${k}" x="${L}" y="${y + 16}" width="${R - L}" height="${RH}"/>`; y += 16 + RH + GAP; });
    out += axis(D.weeks, L, R, y - GAP);
    const dx = L + (D.weeks.findIndex((w) => w > D.day) - .5) * bw; if (dx > L) out += dayMark(dx, 40, y - GAP);
    out += `<line x1="${L + (M.w + .5) * bw}" x2="${L + (M.w + .5) * bw}" y1="40" y2="${y - GAP}" stroke="var(--att)"/>`;
    return { svg: out, h: y + 20 };
  }
  function draw() {
    const D = M.data, box = M.box; if (!D || !box) return;
    if (!box.querySelector(".months")) box.innerHTML = `<div class="months"><div class="mcol"><table class="mwords"><colgroup><col><col style="width:54px"><col style="width:48px"><col style="width:82px"></colgroup><thead><tr><th>Wording</th><th class="num">Filings</th><th class="num">Firms</th><th>Shape</th></tr></thead><tbody></tbody></table><p class="mnote" id="m-src"></p></div>
      <div class="mcol mchart"><div class="seg" id="m-takes"><button data-t="A">A: who joins</button><button data-t="B">B: the hand-off</button></div><svg id="m-svg"></svg></div>
      <div class="mcol"><div class="mweek"><b id="m-wt"></b><button class="act" id="m-copy">Copy</button></div><p class="mnote" id="m-wn"></p><table class="mfil"><colgroup><col><col style="width:108px"><col style="width:56px"><col style="width:42px"></colgroup><thead><tr><th>Company</th><th>Industry</th><th class="num">Day</th><th></th></tr></thead><tbody></tbody></table></div></div>`;
    const NW = D.weeks.length;
    box.querySelector(".mwords tbody").innerHTML = D.wordings.map((r, k) => `<tr class="pick${k === M.k ? " on" : ""}" data-k="${k}"><td>${esc(r.phrase)}</td><td class="num">${int(r.filings)}</td><td class="num">${int(r.companies)}</td><td>${spark(r, NW)}</td></tr>`).join("");
    box.querySelectorAll("#m-takes button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.t === M.take));
    const svg = box.querySelector("#m-svg"), width = box.querySelector(".mchart").clientWidth - 2, c = M.take === "A" ? chartA(width) : chartB(width);
    svg.setAttribute("width", width); svg.setAttribute("height", c.h); svg.innerHTML = c.svg;
    const k = M.k, r = D.wordings[k], u = M.U[k][M.w], n = r.counts[M.w];
    const fs = D.filings.filter((f) => f.w === M.w && f.ph.includes(k) && (!M.group || f.g === M.group));
    box.querySelector("#m-wt").textContent = `Week of ${fmt(D.weeks[M.w])}`;
    const usual = u ? (n > u.max ? `above the usual range (up to ${u.max} a week, typically ${u.med})` : `within the usual range (up to ${u.max} a week)`) : "too early in the window for a usual range";
    box.querySelector("#m-wn").innerHTML = `<b>${n}</b> filing${n === 1 ? "" : "s"} said “${esc(r.phrase)}”, <b>${r.joins[M.w]}</b> from firms saying it for the first time in the window; ${usual}.${M.group ? ` Showing <b>${esc(M.group)}</b> only.` : ""} First: the firm’s first filing with this wording in the window. Arrow keys move a week.`;
    box.querySelector(".mfil tbody").innerHTML = fs.length ? fs.map((f) => { const first = M.FIRST[k].get(f.cik) === f.day;
      return `<tr><td title="${esc(f.co)}"><a href="${safeHref(f.url)}" target="_blank" rel="noopener">${esc(f.co)}</a></td><td class="mu">${esc(f.g)}</td><td class="num">${fmt(f.day).replace(/ \d{4}$/, "")}</td><td class="${first ? "first" : "mu"}">${first ? "first" : ""}</td></tr>`; }).join("")
      : `<tr><td colspan="4" class="mu">No filing said it this week${M.group ? " in this industry" : ""}.</td></tr>`;
    const later = D.weeks.findIndex((w) => w > D.day) >= 0;
    box.querySelector("#m-src").textContent = `Source: ${D.source}, ${fmt(D.weeks[0])} to ${fmt(D.weeks[NW - 1])}, filings public by ${D.as_of.slice(0, 10)}.${later ? " The weeks after this day are what came later, not what was known on it." : ""}${D.missing_quarters.length ? ` Not held here: ${D.missing_quarters.join(", ")}.` : ""} Usual range: the level 22 of the 26 weeks ending four weeks earlier stayed at or under; descriptive, no significance test.`;
  }
  function click(e) {
    if (!M.data) return;
    const t = e.target.closest("[data-w],[data-g],[data-k],[data-t],#m-copy"); if (!t || !M.box.contains(t)) return;
    if (t.id === "m-copy") { const D = M.data, rows = [["Company", "Industry", "Day", "First time", "Filing"], ...D.filings.filter((f) => f.w === M.w && f.ph.includes(M.k) && (!M.group || f.g === M.group)).map((f) => [f.co, f.g, f.day, M.FIRST[M.k].get(f.cik) === f.day ? "yes" : "", f.url])];
      navigator.clipboard?.writeText(rows.map((r) => r.join("\t")).join("\n")).then(() => { t.textContent = "Copied"; setTimeout(() => (t.textContent = "Copy"), 1200); }, () => {}); return; }
    if (t.dataset.t) { M.take = t.dataset.t; M.group = null; }
    else if (t.dataset.w) M.w = +t.dataset.w;
    else if (t.dataset.g) M.group = M.group === t.dataset.g ? null : t.dataset.g;
    else if (t.dataset.k) { M.k = +t.dataset.k; M.group = null; }
    draw();
  }
  function key(e) {
    if (!M.data) return false;
    if (e.key === "ArrowLeft" && M.w > 0) { M.w--; draw(); return true; }
    if (e.key === "ArrowRight" && M.w < M.data.weeks.length - 1) { M.w++; draw(); return true; }
    if ((e.key === "a" || e.key === "A" || e.key === "b" || e.key === "B") && !e.ctrlKey && !e.metaKey && !e.altKey) { M.take = e.key.toUpperCase(); M.group = null; draw(); return true; }
    return e.key === "ArrowLeft" || e.key === "ArrowRight";
  }
  document.addEventListener("click", click);
  return { show, draw, key, stop: () => clearTimeout(M.timer) };
})();
