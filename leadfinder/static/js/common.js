"use strict";
/* Shared helpers. All user-supplied text must pass through esc() before going into innerHTML. */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeUrl = u => /^https?:\/\//i.test(u || "") ? u : "";

class ApiError extends Error {
  constructor(message, status, details) { super(message); this.status = status; this.details = details || {}; }
}

async function api(path, { method = "GET", body, params } = {}) {
  let url = "/api" + path;
  if (params) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== "" && v != null) q.set(k, v);
    if ([...q].length) url += "?" + q;
  }
  const opts = { method, headers: { "X-Requested-With": "LeadFinder" } };
  if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  let res;
  try { res = await fetch(url, opts); }
  catch { throw new ApiError("Cannot reach the LeadFinder server. Is it still running?", 0); }
  let data = null;
  try { data = await res.json(); } catch { /* non-JSON */ }
  if (res.status === 401) { location.href = "/login?next=" + encodeURIComponent(location.pathname); throw new ApiError("Your session has ended. Please sign in again.", 401); }
  if (!res.ok) {
    const e = (data && data.error) || {};
    throw new ApiError(e.message || `Request failed (${res.status})`, res.status, e.details);
  }
  return data;
}

function toast(msg, isErr = false) {
  const t = document.createElement("div");
  t.className = "toast" + (isErr ? " err" : "");
  t.textContent = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), isErr ? 7000 : 3500);
}
const fail = e => toast(e.message || String(e), true);

const fmt = {
  num: n => (n ?? 0).toLocaleString(),
  date: s => s ? new Date(s).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "—",
  dt: s => s ? new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "—",
  // value for <input type="datetime-local"> in local time
  local: d => { const p = n => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; },
};

const WEB_LABEL = { no_website: "No website", social_only: "Social only", has_website: "Has website", missing: "No site or social only", any: "Any", all: "All" };
const WEB_COLOR = { no_website: "red", social_only: "amber", has_website: "green" };
const PRESENCE_COLOR = { no_website: "red", inaccessible: "red", technical_issues: "amber", needs_improvement: "amber", strong: "green", not_audited: "slate" };
const PRIORITY_COLOR = { urgent: "red", high: "amber", normal: "slate", low: "gray" };
const STATE_COLOR = { verified: "green", user_provided: "blue", inferred: "amber", unavailable: "gray" };
const STATE_LABEL = { verified: "Verified", user_provided: "Entered by you", inferred: "Inferred (unconfirmed)", unavailable: "Not available" };
const OPP_COLOR = { high: "green", medium: "amber", low: "slate", needs_data: "gray" };
const badge = (text, color) => `<span class="badge b-${color}">${esc(text)}</span>`;
const statusBadge = l => badge(l.status_name || l.status, l.status_color || "slate");
const webBadge = s => badge(WEB_LABEL[s] || s, WEB_COLOR[s] || "slate");
const presenceBadge = l => badge(l.web_presence_label || l.web_presence, PRESENCE_COLOR[l.web_presence] || "slate");
const priorityBadge = p => p && p !== "normal" ? badge(p, PRIORITY_COLOR[p] || "slate") : "";
const stateBadge = s => badge(STATE_LABEL[s] || s, STATE_COLOR[s] || "slate");
function scoreBadge(n, cat) {
  if (n == null) return '<span class="muted" title="Not scored yet">—</span>';
  if (cat === "needs_data") return `<span class="score b-gray" title="Not enough data to rate confidently (score ${n}/100)">${n}?</span>`;
  const c = OPP_COLOR[cat] || (n >= 65 ? "green" : n >= 35 ? "amber" : "slate");
  return `<span class="score b-${c}" title="Opportunity score ${n}/100">${n}</span>`;
}
const empty = (title, text, action = "") => `<div class="empty"><h2>${esc(title)}</h2><p>${esc(text)}</p>${action}</div>`;
const loading = (rows = 4) => Array.from({ length: rows }, () => '<div class="skeleton"></div>').join("");
const errorBox = msg => `<div class="error-box" role="alert">${esc(msg)}</div>`;

function barList(items, { labelKey = "label", valueKey = "count" } = {}) {
  if (!items.length) return '<p class="muted">No data yet.</p>';
  const max = Math.max(...items.map(i => i[valueKey]), 1);
  return `<div class="bars">${items.map(i => `<div class="bar-row"><span class="lbl" title="${esc(i[labelKey])}">${esc(i[labelKey])}</span>
    <span class="track"><span class="fill" style="display:block;width:${(100 * i[valueKey] / max).toFixed(1)}%"></span></span><span class="n">${fmt.num(i[valueKey])}</span></div>`).join("")}</div>`;
}

/* Modal / drawer with focus trap, Esc to close, focus restore. */
function openOverlay(innerHtml, { drawer = false, label = "Dialog" } = {}) {
  const prev = document.activeElement;
  const ov = document.createElement("div");
  ov.className = "overlay" + (drawer ? "" : " center");
  ov.innerHTML = `<div class="${drawer ? "drawer" : "modal"}" role="dialog" aria-modal="true" aria-label="${esc(label)}" tabindex="-1">${innerHtml}</div>`;
  document.body.appendChild(ov);
  const box = ov.firstElementChild;
  const close = () => { ov.remove(); document.removeEventListener("keydown", onKey); prev && prev.focus && prev.focus(); };
  const onKey = e => {
    if (e.key === "Escape") { close(); return; }
    if (e.key !== "Tab") return;
    const f = $$('a[href],button:not([disabled]),input:not([disabled]),select,textarea,[tabindex]:not([tabindex="-1"])', box);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };
  document.addEventListener("keydown", onKey);
  ov.addEventListener("mousedown", e => { if (e.target === ov) close(); });
  box.focus();
  return { el: box, close };
}

function confirmDialog(title, text, okLabel = "Confirm", danger = false) {
  return new Promise(resolve => {
    const o = openOverlay(`<h2>${esc(title)}</h2><p>${esc(text)}</p><div class="actions" style="justify-content:flex-end">
      <button class="btn" data-no>Cancel</button><button class="btn ${danger ? "danger" : "primary"}" data-yes>${esc(okLabel)}</button></div>`, { label: title });
    $("[data-no]", o.el).onclick = () => { o.close(); resolve(false); };
    $("[data-yes]", o.el).onclick = () => { o.close(); resolve(true); };
  });
}

function promptForm(title, fieldsHtml, onSubmit, submitLabel = "Save") {
  const o = openOverlay(`<h2>${esc(title)}</h2><form novalidate>${fieldsHtml}<div class="error-box" hidden role="alert"></div>
    <div class="actions" style="justify-content:flex-end"><button type="button" class="btn" data-no>Cancel</button><button class="btn primary" type="submit">${esc(submitLabel)}</button></div></form>`, { label: title });
  const form = $("form", o.el);
  $("[data-no]", o.el).onclick = o.close;
  form.onsubmit = async e => {
    e.preventDefault();
    const err = $(".error-box", form); err.hidden = true;
    try { await onSubmit(Object.fromEntries(new FormData(form)), o.close); }
    catch (ex) { err.textContent = ex.message; err.hidden = false; }
  };
  const first = $("input,select,textarea", form); first && first.focus();
  return o;
}

/* Poll a job until it leaves queued/running. */
function pollJob(id, onUpdate, interval = 1200) {
  let stopped = false;
  const tick = async () => {
    if (stopped) return;
    try {
      const j = await api(`/jobs/${id}`);
      onUpdate(j);
      if (j.status === "queued" || j.status === "running") setTimeout(tick, interval);
    } catch (e) { onUpdate({ status: "failed", message: e.message, total: 0, done: 0, result: {} }); }
  };
  tick();
  return () => { stopped = true; };
}

function pager(root, { page, per_page, total }, go) {
  const pages = Math.max(1, Math.ceil(total / per_page));
  root.innerHTML = `<span class="muted">${fmt.num(total)} result${total === 1 ? "" : "s"} · page ${page} of ${pages}</span>
    <span class="actions"><button class="btn sm" data-p="-1" ${page <= 1 ? "disabled" : ""}>Previous</button>
    <button class="btn sm" data-p="1" ${page >= pages ? "disabled" : ""}>Next</button></span>`;
  $$("[data-p]", root).forEach(b => b.onclick = () => go(page + Number(b.dataset.p)));
}

function debounce(fn, ms = 300) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

/* In-app follow-up reminders (no push or email: shown while LeadFinder is open). */
async function reminderBanner() {
  if (document.body.dataset.page === "followups") return;
  try {
    const { items } = await api("/tasks", { params: { view: "reminders" } });
    let el = $("#reminderBanner");
    if (!items.length) { el && el.remove(); return; }
    if (!el) { el = document.createElement("div"); el.id = "reminderBanner"; el.className = "notice"; el.setAttribute("role", "status"); $("#main").prepend(el); }
    el.innerHTML = `<strong>${items.length} follow-up reminder${items.length === 1 ? "" : "s"}</strong> — ${esc(items.slice(0, 2).map(t => t.title + " (" + t.lead_name + ")").join("; "))}${items.length > 2 ? "…" : ""} <a href="/followups?view=reminders">Review</a>`;
  } catch { /* banner is best-effort */ }
}
document.addEventListener("DOMContentLoaded", () => {
  const pw = $("#pwBtn");
  if (pw) pw.onclick = () => promptForm("Change password", `<div class="field"><label for="pw0">Current password</label><input id="pw0" name="current_password" type="password" autocomplete="current-password" required></div>
    <div class="field"><label for="pw1">New password</label><input id="pw1" name="new_password" type="password" autocomplete="new-password" minlength="12" required><span class="hint">At least 12 characters.</span></div>`,
    async (v, close) => { await api("/auth/password", { method: "POST", body: v }); close(); toast("Password changed."); }, "Change password");
});
document.addEventListener("DOMContentLoaded", () => { reminderBanner(); setInterval(reminderBanner, 60000); });

/* Shared follow-up dialogs (used by the lead drawer and the Follow-ups page). */
const LF = {
  async taskForm(lead, task, done, { leads = null } = {}) {
    const meta = await getMeta();
    const def = new Date(Date.now() + 864e5); def.setHours(9, 0, 0, 0);
    const camps = lead ? lead.campaigns : meta.campaigns;
    const loc = s => s ? fmt.local(new Date(s)) : "";
    const t = task || {};
    promptForm(task ? "Edit follow-up" : "New follow-up", `
      ${leads ? `<div class="field"><label for="nt-lead">Lead</label><select id="nt-lead" name="lead_id">${leads.map(l => `<option value="${l.id}">${esc(l.name)}${l.city ? " — " + esc(l.city) : ""}</option>`).join("")}</select></div>` : ""}
      <div class="field"><label for="nt-title">What needs doing?</label><input id="nt-title" name="title" required value="${esc(t.title || "")}"></div>
      <div class="form-grid"><div class="field"><label for="nt-due">Due</label><input id="nt-due" name="due_at" type="datetime-local" required value="${t.due_at ? loc(t.due_at) : fmt.local(def)}"></div>
      <div class="field"><label for="nt-rem">Remind me <span class="muted">(optional)</span></label><input id="nt-rem" name="remind_at" type="datetime-local" value="${loc(t.remind_at)}"></div>
      <div class="field"><label for="nt-pri">Priority</label><select id="nt-pri" name="priority">${meta.priorities.map(p => `<option ${p === (t.priority || "normal") ? "selected" : ""}>${p}</option>`).join("")}</select></div>
      <div class="field"><label for="nt-camp">Campaign</label><select id="nt-camp" name="campaign_id"><option value="">None</option>${camps.map(c => `<option value="${c.id}" ${c.id === t.campaign_id ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></div></div>
      <div class="field"><label for="nt-notes">Notes</label><textarea id="nt-notes" name="notes">${esc(t.notes || "")}</textarea></div>
      <p class="muted small">Reminders appear inside LeadFinder while it is open. Nothing is sent by email or push.</p>`,
      async (v, close) => {
        const body = { title: v.title, due_at: new Date(v.due_at).toISOString(), remind_at: v.remind_at ? new Date(v.remind_at).toISOString() : null, priority: v.priority, notes: v.notes, campaign_id: v.campaign_id ? Number(v.campaign_id) : null };
        if (task) await api(`/tasks/${task.id}`, { method: "PATCH", body });
        else await api("/tasks", { method: "POST", body: { ...body, lead_id: lead ? lead.id : Number(v.lead_id) } });
        close(); toast(task ? "Follow-up updated." : "Follow-up added."); done && done();
      }, task ? "Save" : "Add");
  },
  completeForm(id, done) {
    promptForm("Mark follow-up done", '<div class="field"><label for="cn">Outcome note <span class="muted">(optional)</span></label><textarea id="cn" name="completion_note" placeholder="What happened?"></textarea></div><p class="muted small">This is recorded in the lead’s activity history. You can reopen it later.</p>',
      async (v, close) => { await api(`/tasks/${id}`, { method: "PATCH", body: { completed: true, completion_note: v.completion_note } }); close(); toast("Follow-up completed."); done && done(); }, "Mark done");
  },
};

let _meta;
async function getMeta(force = false) { if (!_meta || force) _meta = await api("/meta"); return _meta; }

/* Mobile nav */
(() => {
  const btn = $("#menuBtn"), sb = $("#sidebar");
  if (!btn) return;
  let scrim;
  const set = open => {
    sb.classList.toggle("open", open); btn.setAttribute("aria-expanded", open);
    if (open) { scrim = document.createElement("div"); scrim.className = "scrim"; scrim.onclick = () => set(false); document.body.appendChild(scrim); }
    else if (scrim) { scrim.remove(); scrim = null; }
  };
  btn.onclick = () => set(!sb.classList.contains("open"));
  document.addEventListener("keydown", e => { if (e.key === "Escape" && sb.classList.contains("open")) set(false); });
})();
