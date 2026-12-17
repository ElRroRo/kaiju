// Kaiju's one loading box (owner, 8 December 2026: "add this loading screen everywhere a wait occurs").
// waitBox() draws it: what is being read, a bar, the seconds so far, what is normal. A single 1 s ticker keeps every box
// on the page current and stops when none is left, so nothing moves unless something is being read.
// Hold is the same box as a whole-screen overlay with a checklist of steps, for screens that read several things first.
// Loaded by the date page, the quarter page and every v1 screen; it needs no other file.
(function () {
  const q = (s, r = document) => r.querySelector(s), qa = (s, r = document) => [...r.querySelectorAll(s)];
// waitBox(): the one loading box. `expected` is the usual time in seconds; with `done`/`total` the bar counts those
// instead. A single 1 s ticker updates every box on the page (elapsed seconds, bar, "taking longer") and stops when
// none is left, so nothing moves unless something is being read.
window.waitBox = function waitBox(o) {
  const t0 = o.t0 || Date.now();
  return `<div class="wait${o.bad ? " bad" : ""}" data-t0="${o.bad ? "" : t0}" data-exp="${o.expected || 30}"${o.total ? ` data-done="${o.done || 0}" data-total="${o.total}"` : ""}>
    <h3>${o.title}</h3>${o.body ? `<p>${o.body}</p>` : ""}${o.bad ? "" : `<div class="bar"><i></i></div><div class="wt"></div>`}</div>`;
};
let TICK = null;
function tick() {
  const boxes = qa(".wait[data-t0]:not([data-t0='']), #gstrip:not([hidden])");
  if (!boxes.length) { clearInterval(TICK); TICK = null; return; }
  for (const b of boxes) {
    const t0 = +b.dataset.t0; if (!t0) continue;
    const sec = Math.round((Date.now() - t0) / 1000), exp = +b.dataset.exp || 30, slow = !b.dataset.total && sec > exp * 1.5;
    const frac = b.dataset.total ? (+b.dataset.done) / (+b.dataset.total) : Math.min(0.95, sec / exp);
    const bar = q(".bar i", b); if (bar) bar.style.width = (100 * Math.max(0.03, frac)).toFixed(1) + "%";
    b.classList.toggle("slow", slow);
    const t = q(".wt", b);
    if (t && !b.dataset.fixed) t.textContent = slow ? `${sec} s so far, longer than the usual ${exp} s. The server is still working; you can look at other views or days meanwhile.`
      : `${sec} s so far${b.dataset.total ? "" : `, usually about ${exp} s the first time`}.`;
  }
}
window.ticking = function ticking() { tick(); if (!TICK) TICK = setInterval(tick, 1000); };

  // Hold: steps = [{id, label, expected}]; done(id) ticks one off; fail(title, body) turns it red; hide() removes it.
  window.Hold = {
    show(o) {
      let h = q("#holdbox"); if (!h) { h = document.createElement("div"); h.id = "holdbox"; document.body.appendChild(h); }
      this.steps = (o.steps || []).map((s) => ({ ...s, state: "wait" }));
      this.o = o; this.t0 = Date.now(); h.hidden = false; this.draw(); window.ticking();
    },
    done(id, note) { const s = (this.steps || []).find((x) => x.id === id); if (s) { s.state = "done"; s.note = note; this.draw(); } },
    draw() {
      const h = q("#holdbox"); if (!h || h.hidden) return;
      const st = this.steps || [], n = st.filter((s) => s.state === "done").length;
      const exp = st.length ? Math.max(...st.map((s) => s.expected || 3)) : (this.o.expected || 10);
      h.innerHTML = window.waitBox({ t0: this.t0, expected: exp, title: this.o.title, body: this.o.body || "" })
        .replace('<div class="bar">', (st.length ? `<ul class="wsteps">${st.map((s) => `<li class="w-${s.state}"><span class="mk">${s.state === "done" ? "\u2713" : "\u2022"}</span>${s.label}${s.state === "done" ? "" : s.expected >= 10 ? `<span class="ex">usually up to ${s.expected} s the first time after a restart</span>` : ""}</li>`).join("")}</ul>` : "") + '<div class="bar">');
      const w = q(".wait", h); if (st.length) { w.dataset.total = st.length; w.dataset.done = n; }
      window.ticking();
    },
    fail(title, body) { const h = q("#holdbox"); if (!h) return; h.hidden = false; h.innerHTML = window.waitBox({ bad: true, title, body }); },
    hide() { const h = q("#holdbox"); if (h) { h.hidden = true; h.innerHTML = ""; } },
  };
})();
