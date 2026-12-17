// The setup screen (release list E4). Reads /api/setup, saves through it, and polls the first download.
{
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const int = (n) => (n == null ? "" : Number(n).toLocaleString("en-US"));
const S = { d: null, on: {}, keys: {}, cli: "code", all: false, timer: null, rmode: null, rtimer: null };
const SHORT = 12; // sources shown before "Show all"

async function call(method, url, body) {
  const r = await fetch(url, { method, headers: body || method === "POST" ? { "Content-Type": "application/json", "X-Kaiju": "setup" } : {}, body: body ? JSON.stringify(body) : undefined });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || `${url} answered ${r.status}`);
  return j;
}
function fail(e) { $("#err").hidden = false; $("#err").textContent = `${e.message} Nothing else was changed.`; }
function ok() { $("#err").hidden = true; }

const needsKey = (s) => s.key && !s.key.saved && !s.key.optional && !(S.keys[s.id] || "").trim();
const isOn = (s) => S.on[s.id];
const contactSet = () => !!(S.d.contact || "").trim();   // the saved one: the download reads the settings file
const needsContact = (s) => s.needs_contact && !contactSet();
const blocked = (s) => needsKey(s) || needsContact(s);

function renderSrc() {
  const rows = S.all ? S.d.sources : S.d.sources.filter((s, i) => i < SHORT || s.key || s.terms_quote || isOn(s) !== s.default_on);
  $("#src").innerHTML = rows.map((s) => `<tr>
    <td style="width:34px"><input type="checkbox" data-sw="${esc(s.id)}" ${isOn(s) ? "checked" : ""} aria-label="Download ${esc(s.name)}"></td>
    <td><div class="nm">${esc(s.name)}<small>${s.size ? esc(s.size) : s.series != null ? `${int(s.series)} series on one full install` : "series count not measured yet"}${s.home ? `, from ${esc(s.home)}` : ""}</small></div>
      ${s.terms_quote ? `<div class="terms">Its terms: “${esc(s.terms_quote)}” ${s.terms_url ? `<a href="${esc(s.terms_url)}" target="_blank" rel="noopener">Read them</a>` : ""}</div>` : ""}
      ${s.licence ? `<div class="terms">Its licence: ${esc(s.licence)}. It may not allow commercial use; check it before selling work built on this source. ${s.terms_url ? `<a href="${esc(s.terms_url)}" target="_blank" rel="noopener">Read it</a>` : ""}</div>` : ""}</td>
    <td style="width:230px">${s.key ? `<input type="password" data-key="${esc(s.id)}" placeholder="${s.key.saved ? "saved; type to replace" : esc(s.key.label) + " key"}" aria-label="${esc(s.key.label)} key" value="${esc(S.keys[s.id] || "")}">
      <div style="margin-top:3px"><a href="${esc(s.key.url)}" target="_blank" rel="noopener">Get a ${esc(s.key.label)} key</a> <span class="muted" data-need="${esc(s.id)}">${hint(s)}</span></div>` : s.needs_contact ? `<span class="muted" data-need="${esc(s.id)}">${needsContact(s) && isOn(s) ? "needs a contact (step 3): SEC refuses requests without one" : "no key needed; uses your contact"}</span>` : `<span class="muted">no key needed</span>`}</td></tr>`).join("");
  const hidden = S.d.sources.length - rows.length;
  $("#more").textContent = S.all ? "Show fewer" : `Show all ${S.d.sources.length} sources (${hidden} more)`;
}
function hint(s) {
  if (!isOn(s) || !s.key) return "";
  if (s.key.saved && !(S.keys[s.id] || "")) return "saved";
  if (needsKey(s)) return "needed to download";
  return s.key.optional && !(S.keys[s.id] || "") && !s.key.saved ? esc(s.key.optional) : "";
}
function renderTally() {
  const on = S.d.sources.filter(isOn), ready = on.filter((s) => !blocked(s)), mx = Math.max(...S.d.sources.map((s) => s.series || 0), 1);
  $("#total").innerHTML = `${int(ready.reduce((a, s) => a + (s.series || 0), 0))}<small>series ready to download, counted on one full install on ${esc(S.d.counts_measured || "an earlier date")}</small>`;
  const waiting = on.filter(needsKey).map((s) => s.key.label);
  $("#sumtext").textContent = `${on.length} of ${S.d.sources.length} sources switched on` + (waiting.length ? `; ${waiting.join(", ")} ${waiting.length > 1 ? "need keys" : "needs a key"} before ${waiting.length > 1 ? "they download" : "it downloads"}` : "")
    + (on.some(needsContact) ? `; the SEC sources wait for a contact (step 3)` : "") + ".";
  $("#bars").innerHTML = S.d.sources.filter((s) => s.series).map((s) => `<div class="bar${isOn(s) && !blocked(s) ? "" : " off"}" title="${esc(s.name)}"><span>${esc(s.id)}</span><span class="t"><i style="width:${(100 * Math.sqrt(s.series / mx)).toFixed(1)}%"></i></span><span class="n">${int(s.series)}</span></div>`).join("");
}
function renderCfg() {
  $("#cfg").textContent = S.d.mcp[S.cli];
  document.querySelectorAll("[data-cli]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.cli === S.cli));
}
function renderProg() {
  const r = S.d.download;
  if (!r) { $("#prog").innerHTML = ""; $("#start").disabled = false; return; }
  const rows = r.sources, done = rows.filter((x) => x.state !== "waiting" && x.state !== "downloading").length;
  $("#prog").innerHTML = rows.map((x) => {
    const w = x.state === "waiting" ? 0 : 100, cls = x.state === "downloading" ? "run" : "";
    const graph = x.id === "graph", rd = x.id === "readers";
    const txt = x.state === "done" ? (rd ? "installed" : graph ? (x.why ? "built, see note" : "built") : x.quarters != null ? `${int(x.quarters)} quarters` : x.series ? `${int(x.series)} series` : "nothing new") : x.state === "downloading" ? (graph ? "building" : rd ? "installing" : "downloading") : x.state === "waiting" ? "waiting" : x.state === "skipped" ? "skipped: needs a key" : "failed";
    // a finished row can still carry a note (quarters that failed and wait for next time)
    return `<span title="${esc(x.name)}">${esc(x.name.length > 30 ? x.id : x.name)}</span><span class="tr"><i class="${cls}" style="width:${w}%"></i></span><span class="s${x.state === "failed" ? " bad" : ""}" title="${esc(x.why || "")}">${esc(txt)}</span>`; }).join("");
  const running = r.state === "running";
  $("#start").disabled = running;
  $("#start").textContent = running ? "Downloading" : r.state === "done" ? "Download again" : "Start the first download";
  const failed = rows.filter((x) => x.state === "failed").length;
  $("#start-note").textContent = running ? `${done} of ${rows.length} sources finished` :
    r.state === "done" ? `Finished: ${done - failed} of ${rows.length} sources downloaded${failed ? `, ${failed} failed (hover for why; the full log is logs/first-download.log in the store folder)` : ""}.` :
    r.state === "interrupted" ? "Kaiju was stopped during the download. Start it again to fetch what is missing." : "";
  $("#s5").classList.toggle("ok", r.state === "done" && !failed);
  clearTimeout(S.timer);
  if (running) S.timer = setTimeout(poll, 3000);
}
// Kaiju's filing readers (kaiju/readers.py): where they run, and what each way still needs here
const chk = (ok, text, tail) => `<div class="chk ${ok === true ? "y" : ok === false ? "n" : ""}"><i>${ok === true ? "\u2713" : ok === false ? "\u2715" : "\u2013"}</i><span>${text}</span>${tail ? `<em>${tail}</em>` : ""}</div>`;
function localReady(r) { return !!(r.local.python && r.local.models["8k"] && r.local.models.smallgroup); }
function renderReaders() {
  const r = S.d.readers;
  if (!r || r.error) { $("#rd").innerHTML = `<p class="err">${esc(r ? r.error : "The readers' state could not be read.")}</p>`; return; }
  const m = S.rmode || r.mode;          // never chosen: the default, this computer
  document.querySelectorAll("[data-rmode]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.rmode === m));
  $("#rmode-ok").disabled = !m || (r.chosen && m === r.mode);
  let h = "";
  if (m === "local") {
    if (!r.chosen) h += `<p>The default: nothing to choose. The first download installs the readers if they are not here yet.</p>`;
    const hw = r.hardware, pr = r.prepare;
    const hwOk = hw.supported !== false;
    h += `<p>${!hwOk ? esc(hw.unsupported_reason || "Local readers are not supported on this computer.")
      : hw.kind === "cuda" ? `This computer has an NVIDIA ${esc(hw.name)} (${int(hw.memory_mib)} MB): the readers run on it, one model at a time on a card under 8 GB.`
      : hw.kind === "mps" ? "This computer is Apple silicon: the readers run on its graphics." : "No NVIDIA graphics card was found: the readers run on the processor, so a new day takes minutes to read (once; its reading is kept)."}</p>`;
    h += chk(!!r.local.python, "Python environment with laya and PyTorch", r.local.python ? (r.local.own_env ? "installed" : "found") : "not installed");
    h += chk(r.local.models["8k"], "kaiju-distill-1, Kaiju's 8-K reader (MIT)", r.local.models["8k"] ? "downloaded" : "not downloaded");
    h += chk(r.local.models.smallgroup, "typed-decisions, Laya's published checkpoint (Apache-2.0)", r.local.models.smallgroup ? "downloaded" : "not downloaded");
    if (pr && pr.steps) h += pr.steps.map((x) => chk(x.state === "done" ? true : x.state === "failed" ? false : null, esc(x.name), x.state === "running" ? "working" : x.state === "failed" ? esc(x.why || "failed") : esc(x.state))).join("");
    const running = pr && pr.state === "running";
    if (hwOk && (!localReady(r) || running)) h += `<div class="field"><button class="sec" id="rprep" ${running ? "disabled" : ""}>${running ? "Installing" : "Install the readers on this computer"}</button><span class="muted">${running ? "Gigabytes to download; this page can be closed meanwhile." : "PyTorch is gigabytes; the two models are about 0.8 GB each. Nothing goes into Kaiju's own environment."}</span></div>`;
    h += `<p>They start when a day needs reading and stop about 15 seconds after the last one is read, so nothing holds the graphics card between days.</p>`;
  } else h += `<p>Nothing runs. Days already read keep their reading; other days get their lines from item codes alone, and the page says so.</p>`;
  if (r.status && r.status.last_error) h += `<p class="warn">Last problem: ${esc(r.status.last_error)}</p>`;
  $("#rd").innerHTML = h;
  const done = (r.mode === "off" && r.chosen) || (r.mode === "local" && localReady(r));
  $("#sr").classList.toggle("ok", !!done);
  clearTimeout(S.rtimer);
  if (r.prepare && r.prepare.state === "running") S.rtimer = setTimeout(async () => { try { S.d = await call("GET", "/api/setup"); renderReaders(); } catch (_) { renderReaders(); } }, 3000);
}
async function poll() { try { S.d = await call("GET", "/api/setup"); renderProg(); } catch (e) { S.timer = setTimeout(poll, 6000); } }
function renderAll() {
  $("#file").innerHTML = `Settings file: <code>${esc(S.d.settings_file)}</code>`;
  $("#verdict").textContent = S.d.configured ? "Settings saved: change anything below"
    : S.d.store_has_data ? "This install predates the source switches, so every source is fetched; save once to keep the switches below"
    : "First run: Kaiju holds nothing yet";
  $("#path").value = S.d.data_dir;
  $("#path-note").textContent = S.d.data_dir !== S.d.data_dir_running ? `Kaiju is running on ${S.d.data_dir_running}: restart it to use the new folder.` : "";
  $("#contact").value = S.d.contact; $("#notes").value = S.d.notes_dir;
  $("#s1").classList.toggle("ok", S.d.configured);
  $("#s2").classList.toggle("ok", S.d.configured && !S.d.sources.some((s) => isOn(s) && blocked(s)));
  $("#foot").textContent = "Series counts are one full install's, measured on " + (S.d.counts_measured || "an earlier date") + "; a source adds and ends series over time. Keys are stored in the settings file named above, readable by your user only (on Linux and macOS; on Windows, by the folder's own permissions).";
  renderSrc(); renderTally(); renderCfg(); renderProg(); renderReaders();
}
async function load() {
  S.d = await call("GET", "/api/setup");
  S.on = Object.fromEntries(S.d.sources.map((s) => [s.id, s.on]));
  renderAll();
}
async function save(body, note, step) {
  try { S.d = await call("POST", "/api/setup", body); ok(); S.keys = {}; renderAll(); $(note).textContent = "Saved"; if (step) $(step).classList.add("ok"); setTimeout(() => ($(note).textContent = ""), 2500); }
  catch (e) { fail(e); }
}
document.addEventListener("change", (e) => { const sw = e.target.closest("[data-sw]"); if (!sw) return; S.on[sw.dataset.sw] = sw.checked; renderSrc(); renderTally(); });
// typing a key updates its own hint in place: re-rendering the table here would replace the row under the pointer
document.addEventListener("input", (e) => { const k = e.target.closest("[data-key]"); if (!k) return; S.keys[k.dataset.key] = k.value;
  const s = S.d.sources.find((x) => x.id === k.dataset.key), h = document.querySelector(`[data-need="${CSS.escape(k.dataset.key)}"]`); if (h) h.textContent = hint(s); renderTally(); });
document.addEventListener("click", async (e) => {
  const id = e.target.id;
  if (id === "path-ok") return save({ data_dir: $("#path").value }, "#path-note", "#s1");
  if (id === "src-ok") { const keys = Object.fromEntries(Object.entries(S.keys).filter(([, v]) => v.trim())); return save({ sources: S.on, keys }, "#src-note", null); }
  if (id === "opt-ok") return save({ contact: $("#contact").value, notes_dir: $("#notes").value }, "#opt-note", "#s3");
  if (id === "more") { S.all = !S.all; renderSrc(); return; }
  const rm = e.target.closest("[data-rmode]"); if (rm) { S.rmode = rm.dataset.rmode; renderReaders(); return; }
  if (id === "rmode-ok") { const m = S.rmode || S.d.readers.mode; return save({ readers: { mode: m } }, "#rmode-note", null).then(() => { S.rmode = null; renderReaders(); }); }
  if (id === "rprep") { try { S.d.readers = await call("POST", "/api/setup/readers/prepare"); ok(); renderReaders(); } catch (err) { fail(err); } return; }
  const c = e.target.closest("[data-cli]"); if (c) { S.cli = c.dataset.cli; renderCfg(); $("#copied").textContent = ""; return; }
  if (id === "copy") { try { await navigator.clipboard.writeText(S.d.mcp[S.cli]); $("#copied").textContent = "Copied"; $("#s4").classList.add("ok"); }
    catch (_) { const r = document.createRange(); r.selectNodeContents($("#cfg")); getSelection().removeAllRanges(); getSelection().addRange(r); $("#copied").textContent = "Selected: press Ctrl+C to copy"; } return; }
  if (id === "start") {
    try { if (!S.d.configured || Object.values(S.keys).some((v) => v.trim())) S.d = await call("POST", "/api/setup", { sources: S.on, keys: Object.fromEntries(Object.entries(S.keys).filter(([, v]) => v.trim())) });
      S.d.download = await call("POST", "/api/setup/download"); ok(); S.keys = {}; renderAll(); } catch (err) { fail(err); }
  }
});
load().catch(fail);
}
