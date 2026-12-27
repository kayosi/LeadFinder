"use strict";
(async function () {
  const state = { categories: [], cities: [], customs: [] };
  let meta, jobId = null, stopPoll = null;
  try { meta = await getMeta(); } catch (e) { $("#findGrid").innerHTML = errorBox(e.message); return; }

  // ---- populate
  const fill = (sel, opts, selected) => { $(sel).innerHTML = opts.map(([v, l]) => `<option value="${esc(v)}" ${v === selected ? "selected" : ""}>${esc(l)}</option>`).join(""); };
  fill("#provider", meta.providers.map(p => [p.name, p.label + (p.configured ? "" : " (not configured)")]));
  $("#industry").innerHTML += Object.keys(meta.industries).map(i => `<option>${esc(i)}</option>`).join("");
  $("#country").innerHTML += Object.keys(meta.countries).map(c => `<option>${esc(c)}</option>`).join("");
  fill("#websiteFilter", meta.website_filters.map(f => [f, WEB_LABEL[f] || f]), meta.settings.default_website_filter);
  fill("#bizStatus", meta.business_status_filters.map(f => [f, f === "any" ? "Any" : f.replace("_", " ").toLowerCase()]));
  $("#campaign").innerHTML += meta.campaigns.filter(c => c.status === "active").map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
  $("#maxReq").value = meta.settings.default_max_requests || 100;
  if (meta.settings.default_radius_m) $("#radius").value = meta.settings.default_radius_m;
  if (meta.settings.default_country && meta.countries[meta.settings.default_country]) { $("#country").value = meta.settings.default_country; $("#countryCode").value = meta.countries[meta.settings.default_country]; }
  const prov = () => meta.providers.find(p => p.name === $("#provider").value);
  let blocked = false;
  function keyWarn() {
    const p = prov(), env = p && p.name === "osm" ? "OSM_CONTACT_EMAIL" : "GOOGLE_PLACES_API_KEY";
    $("#keyWarn").innerHTML = p && !p.configured
      ? `<div class="notice" role="alert">${esc(p.label)} is not configured, so searching with it is disabled. Set <code>${env}</code> in your environment or <code>.env</code> file and restart. You can still browse saved leads.</div>` : "";
    $("#provNote").textContent = p ? p.terms_note || "" : "";
    const r = $("#radius"); r.disabled = $("#lat").disabled = $("#lng").disabled = !(p && p.supports_radius);
    $("#goBtn").disabled = !!(p && !p.configured) || !!jobId || blocked;
  }

  // ---- chip lists
  function chips(key, root) {
    $(root).innerHTML = state[key].map((v, i) => `<span class="chip">${esc(v)}<button type="button" data-i="${i}" aria-label="Remove ${esc(v)}">×</button></span>`).join("");
    $$("button", $(root)).forEach(b => b.onclick = () => { state[key].splice(Number(b.dataset.i), 1); chips(key, root); refreshEstimate(); });
  }
  function bindAdder(input, btn, key, root) {
    const add = () => {
      const parts = $(input).value.split(",").map(s => s.trim()).filter(Boolean);
      for (const p of parts) if (!state[key].some(x => x.toLowerCase() === p.toLowerCase())) state[key].push(p);
      $(input).value = ""; chips(key, root); refreshEstimate();
    };
    $(btn).onclick = add;
    $(input).addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); add(); } });
  }
  bindAdder("#catInput", "#catAdd", "categories", "#catChips");
  bindAdder("#cityInput", "#cityAdd", "cities", "#cityChips");
  bindAdder("#customInput", "#customAdd", "customs", "#customChips");

  $("#industry").onchange = () => {
    const list = meta.industries[$("#industry").value] || Object.values(meta.industries).flat();
    $("#catList").innerHTML = list.map(c => `<option value="${esc(c)}">`).join("");
  };
  $("#industry").onchange();
  $("#country").onchange = () => { $("#countryCode").value = meta.countries[$("#country").value] || ""; refreshEstimate(); };
  $("#provider").onchange = () => { keyWarn(); refreshEstimate(); };

  // ---- payload + estimate
  function payload() {
    const pendingCat = $("#catInput").value.trim(), pendingCity = $("#cityInput").value.trim(), pendingCustom = $("#customInput").value.trim();
    const num = id => $(id).value === "" ? null : Number($(id).value);
    return {
      provider: $("#provider").value, industry: $("#industry").value,
      categories: [...state.categories, ...(pendingCat ? [pendingCat] : [])],
      country: $("#country").value, country_code: $("#countryCode").value.trim(), region: $("#region").value.trim(),
      cities: [...state.cities, ...(pendingCity ? [pendingCity] : [])],
      custom_locations: [...state.customs, ...(pendingCustom ? [pendingCustom] : [])],
      latitude: num("#lat"), longitude: num("#lng"), radius_m: num("#radius"),
      keywords: $("#keywords").value.trim(), website_filter: $("#websiteFilter").value, business_status: $("#bizStatus").value,
      max_requests: num("#maxReq") || 100, force: $("#force").checked, campaign_id: $("#campaign").value ? Number($("#campaign").value) : null,
    };
  }
  const clearErrors = () => { $$(".err").forEach(e => e.textContent = ""); $("#formError").hidden = true; };
  function showErr(e) {
    const d = e.details || {}; let shown = false;
    for (const k of Object.keys(d)) { const el = $("#err-" + k); if (el) { el.textContent = Object.keys(d).length === 1 ? e.message : d[k]; shown = true; } }
    if (d.location) { $("#err-location").textContent = e.message; shown = true; }
    if (!shown || !Object.keys(d).length) { $("#formError").textContent = e.message; $("#formError").hidden = false; }
  }
  const refreshEstimate = debounce(async () => {
    const p = payload(), box = $("#estimate");
    if (!p.categories.length || !(p.cities.length || p.custom_locations.length || p.region || p.country || p.latitude != null)) {
      box.textContent = "Add a category and a location to see an estimate."; return;
    }
    try {
      const e = await api("/search/estimate", { method: "POST", body: p });
      box.innerHTML = `<strong>${e.searches}</strong> search${e.searches === 1 ? "" : "es"}` +
        (e.already_searched ? `, <strong>${e.already_searched}</strong> already done (skipped)` : "") +
        ` → up to <strong>${e.max_requests}</strong> API request${e.max_requests === 1 ? "" : "s"}.` +
        `<div class="muted small">${fmt.num(e.used_this_month)} request${e.used_this_month === 1 ? "" : "s"} used this month${e.monthly_limit ? ` of ${fmt.num(e.monthly_limit)} (${e.enforced ? "limit enforced" : "advisory limit"})` : ""}.${e.supports_pagination ? "" : " This provider returns a single page."}</div>` +
        (e.blocked ? '<div class="small" style="color:var(--red)">The monthly request limit you set for this provider is used up. Raise it in Settings to search.</div>'
          : e.over_budget ? `<div class="small" style="color:var(--amber)">${e.enforced ? "The run will stop when the limit is reached." : "This could exceed your monthly request limit (see Settings)."}</div>` : "");
      blocked = !!e.blocked; keyWarn();
    } catch (er) { box.innerHTML = `<span style="color:var(--red)">${esc(er.message)}</span>`; }
  }, 350);
  ["#provider", "#region", "#lat", "#lng", "#radius", "#keywords", "#websiteFilter", "#bizStatus", "#maxReq", "#force", "#catInput", "#cityInput", "#customInput"].forEach(s => $(s).addEventListener("input", refreshEstimate));

  // ---- job progress
  function renderJob(j) {
    $("#jobCard").hidden = false;
    const active = j.status === "queued" || j.status === "running";
    const pct = j.total ? Math.round(100 * j.done / j.total) : 0, r = j.result || {};
    const color = j.status === "completed" ? "green" : j.status === "failed" ? "red" : active ? "blue" : "amber";
    $("#jobBody").innerHTML = `<div style="margin-bottom:8px">${badge(j.status, color)} <span class="muted small">${j.done}/${j.total} searches</span></div>
      <div class="progress" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><div style="width:${pct}%"></div></div>
      <p>${esc(j.message || "")}</p>
      <p class="muted small">${r.requests || 0} requests · ${r.new || 0} new · ${r.updated || 0} refreshed · ${r.skipped || 0} skipped${r.failed ? ` · ${r.failed} failed` : ""}</p>
      <div class="actions">${active ? '<button class="btn sm" id="cancelBtn">Cancel</button>' : '<a class="btn sm" href="/leads?sort=created&dir=desc">All leads</a>'}</div>`;
    const cb = $("#cancelBtn"); if (cb) cb.onclick = async () => { cb.disabled = true; try { await api(`/jobs/${j.id}/cancel`, { method: "POST", body: {} }); } catch (e) { fail(e); } };
    if (!active) { jobId = null; keyWarn(); loadHistory(); if (j.status !== "failed") showResults(j.id, "Results of this search"); }
  }
  function track(id) { jobId = id; keyWarn(); stopPoll && stopPoll(); stopPoll = pollJob(id, renderJob, 1000); }

  $("#searchForm").onsubmit = async e => {
    e.preventDefault(); clearErrors();
    $("#goBtn").disabled = true;
    try {
      const r = await api("/search", { method: "POST", body: payload() });
      state.categories.length = 0; /* keep chips so the user can rerun */
      track(r.job_id);
    } catch (er) { showErr(er); keyWarn(); }
  };
  $("#resetBtn").onclick = () => { $("#searchForm").reset(); Object.keys(state).forEach(k => state[k].length = 0); ["#catChips", "#cityChips", "#customChips"].forEach(s => $(s).innerHTML = ""); clearErrors(); refreshEstimate(); };

  // ---- history
  async function loadHistory() {
    try {
      const { items } = await api("/searches", { params: { limit: 15 } });
      $("#history").innerHTML = items.length ? `<div class="table-wrap"><table><thead><tr><th>Search</th><th>Result</th><th></th></tr></thead><tbody>${items.map((s, i) =>
        `<tr><td>${esc(s.query_text)}<div class="muted small">${fmt.dt(s.created_at)}${s.radius_m ? " · r=" + s.radius_m + "m" : ""}</div>${s.error ? `<div class="small" style="color:var(--red)">${esc(s.error)}</div>` : ""}</td>
        <td>${badge(s.status.replace("_", " "), s.status === "completed" ? "green" : s.status === "failed" ? "red" : "amber")}<div class="muted small">${s.new_businesses} new · ${s.requests_used} req</div></td>
        <td class="nowrap"><button class="btn sm" data-res="${s.id}">Results</button> <button class="btn sm" data-reuse="${i}">Reuse</button></td></tr>`).join("")}</tbody></table></div>`
        : empty("No searches yet", "Your search history will appear here.");
      $$("[data-reuse]").forEach(b => b.onclick = () => reuse(items[Number(b.dataset.reuse)]));
      $$("[data-res]").forEach(b => b.onclick = () => showResults(null, "Saved results", [Number(b.dataset.res)]));
    } catch (e) { $("#history").innerHTML = errorBox(e.message); }
  }
  function reuse(s) {
    if (s.category) { state.categories = [s.category]; chips("categories", "#catChips"); }
    state.cities = s.city ? [s.city] : []; chips("cities", "#cityChips");
    state.customs = s.custom_location ? [s.custom_location] : []; chips("customs", "#customChips");
    $("#country").value = s.country || ""; $("#country").onchange(); $("#region").value = s.region || "";
    $("#keywords").value = s.keywords || ""; $("#websiteFilter").value = s.website_filter; $("#bizStatus").value = s.business_status_filter;
    $("#radius").value = s.radius_m || ""; refreshEstimate(); $("#searchForm").scrollIntoView({ behavior: "smooth" }); toast("Search loaded into the form.");
  }

  /* ---- review results: select, enrich, audit, qualify, add to campaign ---- */
  const rv = { items: [], sel: new Set() };
  async function showResults(jobIdForSearches, title, searchIds) {
    const card = $("#reviewCard"); card.hidden = false; card.innerHTML = `<h2>${esc(title)}</h2>${loading(3)}`;
    try {
      if (!searchIds) searchIds = (await api("/searches", { params: { limit: 100 } })).items.filter(h => h.job_id === jobIdForSearches).map(h => h.id);
      const seen = new Map();
      for (const id of searchIds) { const d = await api(`/searches/${id}/results`, { params: { per_page: 200 } }); d.items.forEach(l => seen.set(l.id, l)); }
      rv.items = [...seen.values()].sort((a, b) => (b.score ?? -1) - (a.score ?? -1)); rv.sel = new Set(rv.items.filter(l => l.is_new).map(l => l.id));
      paintReview(title);
    } catch (e) { card.innerHTML = `<h2>${esc(title)}</h2>${errorBox(e.message)}`; }
  }
  function paintReview(title) {
    const card = $("#reviewCard");
    if (!rv.items.length) { card.innerHTML = `<h2>${esc(title)}</h2><p class="muted">No businesses matched this search (they may all have been filtered out, or already exist).</p>`; return; }
    const camps = meta.campaigns.filter(c => c.status === "active");
    card.innerHTML = `<div class="drawer-head"><h2 style="margin:0">${esc(title)} <span class="muted small">(${rv.items.length})</span></h2><button class="btn sm ghost" id="rvHide">Hide</button></div>
      <p class="muted small">Review what was found, then enrich, audit and score the ones worth keeping. New leads are pre-selected. Nothing is contacted automatically.</p>
      <div class="bulk" style="position:static"><strong id="rvCount"></strong><button class="btn sm primary" id="rvAnalyze" title="Look for public contact details, audit the website, then score">Analyze selected</button>
        <button class="btn sm" id="rvEnrich">Enrich</button><button class="btn sm" id="rvAudit">Audit sites</button><button class="btn sm" id="rvQualify">Mark qualified</button>
        <select id="rvCamp" aria-label="Add selected to campaign"><option value="">Add to campaign…</option>${camps.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></div>
      <div class="table-wrap"><table><thead><tr><th style="width:36px"><input type="checkbox" id="rvAll" aria-label="Select all"></th><th>Business</th><th>Web presence</th><th class="num">Score</th><th>Stage</th></tr></thead><tbody>${rv.items.map(l => `<tr>
        <td><input type="checkbox" data-rv="${l.id}" ${rv.sel.has(l.id) ? "checked" : ""} aria-label="Select ${esc(l.name)}"></td>
        <td><a href="/leads?open=${l.id}">${esc(l.name)}</a> ${l.is_new ? badge("new", "blue") : ""}<div class="muted small">${esc(l.city || "")}${l.phone ? " · " + esc(l.phone) : ""}</div></td>
        <td>${presenceBadge(l)}</td><td class="num">${scoreBadge(l.score, l.opportunity_category)}</td><td>${statusBadge(l)}</td></tr>`).join("")}</tbody></table></div><div id="rvJob" class="notice" hidden></div>`;
    const cnt = () => { $("#rvCount").textContent = `${rv.sel.size} selected`; }; cnt();
    $$("[data-rv]").forEach(c => c.onchange = () => { c.checked ? rv.sel.add(Number(c.dataset.rv)) : rv.sel.delete(Number(c.dataset.rv)); cnt(); });
    $("#rvAll").onchange = e => { rv.items.forEach(l => e.target.checked ? rv.sel.add(l.id) : rv.sel.delete(l.id)); $$("[data-rv]").forEach(c => c.checked = e.target.checked); cnt(); };
    $("#rvHide").onclick = () => { card.hidden = true; };
    const run = async body => {
      if (!rv.sel.size) return toast("Select at least one lead.", true);
      try {
        const r = await api("/leads/bulk", { method: "POST", body: { ids: [...rv.sel], ...body } });
        if (r.job_id) { const box = $("#rvJob"); box.hidden = false; pollJob(r.job_id, j => { box.innerHTML = `${badge(j.status, j.status === "completed" ? "green" : j.status === "failed" ? "red" : "blue")} ${esc(j.message || "")}`; if (!["queued", "running"].includes(j.status)) refreshReview(title); }); }
        else { toast(`Updated ${r.affected} lead(s).`); refreshReview(title); }
      } catch (e) { fail(e); }
    };
    $("#rvAnalyze").onclick = () => run({ action: "analyze" }); $("#rvEnrich").onclick = () => run({ action: "enrich" }); $("#rvAudit").onclick = () => run({ action: "audit" });
    $("#rvQualify").onclick = () => run({ action: "update", status: "qualified" });
    $("#rvCamp").onchange = e => { if (e.target.value) run({ action: "add_to_campaign", campaign_id: Number(e.target.value) }); e.target.value = ""; };
  }
  async function refreshReview(title) {
    const ids = rv.items.map(l => l.id), keep = new Set(rv.sel);
    const d = await api("/leads", { params: { ids: ids.join(","), per_page: 200, sort: "score", dir: "desc" } }).catch(() => null);
    if (!d) return; const isNew = Object.fromEntries(rv.items.map(l => [l.id, l.is_new]));
    rv.items = d.items.map(l => ({ ...l, is_new: isNew[l.id] })); rv.sel = keep; paintReview(title);
  }

  keyWarn(); loadHistory();
  const active = await api("/jobs", { params: { kind: "search" } }).catch(() => ({ items: [] }));
  if (active.items.length) track(active.items[0].id);
})();
