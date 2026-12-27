"use strict";
(async function () {
  const FIELDS = ["q", "status", "priority", "web_presence", "website_status", "campaign_id", "tag", "country", "city", "niche", "min_score", "sort"];
  const CHECKS = ["with_phone", "with_email"];
  const st = { page: 1, per_page: 25, dir: "desc", selected: new Set(), rows: [] };
  let meta;
  try { meta = await getMeta(true); } catch (e) { $("#tableArea").innerHTML = errorBox(e.message); return; }
  st.per_page = Number(meta.settings.default_per_page) || 25;

  const opts = (sel, list, f = x => [x, x]) => $(sel).insertAdjacentHTML("beforeend", list.map(v => { const [val, label] = f(v); return `<option value="${esc(val)}">${esc(label)}</option>`; }).join(""));
  opts("#f-status", meta.stages, s => [s.key, s.name]); opts("#bulkStatus", meta.stages, s => [s.key, s.name]);
  opts("#f-priority", meta.priorities); opts("#bulkPriority", meta.priorities);
  opts("#f-web_presence", Object.entries(meta.web_presence), ([k, l]) => [k, l]);
  const campOpts = () => meta.campaigns.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
  $("#f-campaign_id").insertAdjacentHTML("beforeend", campOpts());
  $("#bulkCampaign").insertAdjacentHTML("beforeend", `<optgroup label="Add to campaign">${campOpts().replace(/value="/g, 'value="add:')}</optgroup><optgroup label="Remove from campaign">${campOpts().replace(/value="/g, 'value="rem:')}</optgroup>`);
  api("/leads/facets").then(f => { opts("#f-country", f.countries); opts("#f-city", f.cities); opts("#f-niche", f.niches); opts("#f-tag", f.tags || []); applyUrl(); load(); }).catch(() => { applyUrl(); load(); });

  function applyUrl() {
    const p = new URLSearchParams(location.search);
    FIELDS.forEach(f => { if (p.has(f) && $("#f-" + f)) $("#f-" + f).value = p.get(f); });
    CHECKS.forEach(f => { if (p.get(f) === "1") $("#f-" + f).checked = true; });
    if (p.get("dir")) st.dir = p.get("dir");
    if (p.get("open")) openLead(Number(p.get("open")));
  }
  function params() {
    const o = { page: st.page, per_page: st.per_page, dir: st.dir };
    FIELDS.forEach(f => { const v = $("#f-" + f).value; if (v !== "" && v !== "all" && !(f === "min_score" && v === "0")) o[f] = v; });
    CHECKS.forEach(f => { if ($("#f-" + f).checked) o[f] = 1; });
    return o;
  }
  function exportUrl(idList) {
    const p = params(); delete p.page; delete p.per_page;
    if (idList) p.ids = idList.join(",");
    return "/export.csv?" + new URLSearchParams(p).toString();
  }

  async function load() {
    $("#tableArea").innerHTML = `<div style="padding:16px">${loading(6)}</div>`;
    $("#exportBtn").href = exportUrl();
    try {
      const d = await api("/leads", { params: params() });
      st.rows = d.items;
      if (!d.items.length) {
        $("#tableArea").innerHTML = empty("No leads match", d.total === 0 && !location.search ? "Run a search to start building your list." : "Try clearing some filters.", '<a class="btn primary" href="/find">Find leads</a>');
        $("#pager").innerHTML = ""; renderBulk(); return;
      }
      $("#tableArea").innerHTML = `<div class="table-wrap"><table><thead><tr><th style="width:36px"><input type="checkbox" id="selAll" aria-label="Select all on this page"></th>
        <th>Business</th><th>Stage</th><th>Web presence</th><th class="num">Score</th><th>Contact</th><th>Campaigns</th></tr></thead><tbody>${d.items.map(row).join("")}</tbody></table></div>`;
      $$("[data-sel]").forEach(c => c.onchange = () => { c.checked ? st.selected.add(Number(c.dataset.sel)) : st.selected.delete(Number(c.dataset.sel)); renderBulk(); });
      $("#selAll").onchange = e => { d.items.forEach(l => e.target.checked ? st.selected.add(l.id) : st.selected.delete(l.id)); $$("[data-sel]").forEach(c => c.checked = e.target.checked); renderBulk(); };
      $$("[data-open]").forEach(a => a.onclick = e => { e.preventDefault(); openLead(Number(a.dataset.open)); });
      pager($("#pager"), d, p => { st.page = p; load(); });
      renderBulk();
    } catch (e) { $("#tableArea").innerHTML = `<div style="padding:16px">${errorBox(e.message)}</div>`; }
  }
  const row = l => `<tr><td><input type="checkbox" data-sel="${l.id}" ${st.selected.has(l.id) ? "checked" : ""} aria-label="Select ${esc(l.name)}"></td>
    <td><a href="#" data-open="${l.id}"><strong>${esc(l.name)}</strong></a> ${priorityBadge(l.priority)} ${l.do_not_contact ? badge("do not contact", "red") : ""}
      <div class="muted small">${esc([l.city, l.country].filter(Boolean).join(", ") || l.address || "")}${l.industry || l.niche ? " · " + esc(l.industry || l.niche) : ""}</div>
      ${l.tags.length ? `<div class="chips">${l.tags.map(t => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : ""}</td>
    <td>${statusBadge(l)}</td><td>${presenceBadge(l)}</td><td class="num">${scoreBadge(l.score, l.opportunity_category)}</td>
    <td class="small">${esc(l.phone || "")}${l.email ? "<br>" + esc(l.email) : ""}${!l.phone && !l.email ? '<span class="muted">none verified</span>' : ""}</td>
    <td class="small">${l.campaigns.map(c => esc(c.name)).join(", ") || '<span class="muted">—</span>'}</td></tr>`;

  function renderBulk() {
    const n = st.selected.size;
    $("#bulkBar").hidden = !n; $("#bulkCount").textContent = `${n} selected`;
  }
  const ids = () => [...st.selected];
  async function bulk(body, msg) {
    try { const r = await api("/leads/bulk", { method: "POST", body: { ids: ids(), ...body } }); if (r.job_id) trackJob(r.job_id); else { toast(`${msg || "Updated"}: ${r.affected} lead(s).`); getMeta(true).then(m => meta = m); load(); } }
    catch (e) { fail(e); }
  }
  $("#bulkStatus").onchange = e => { if (e.target.value) bulk({ action: "update", status: e.target.value }); e.target.value = ""; };
  $("#bulkPriority").onchange = e => { if (e.target.value) bulk({ action: "update", priority: e.target.value }); e.target.value = ""; };
  $("#bulkCampaign").onchange = e => { const [k, id] = e.target.value.split(":"); if (id) bulk({ action: k === "add" ? "add_to_campaign" : "remove_from_campaign", campaign_id: Number(id) }); e.target.value = ""; };
  $("#bulkTag").onclick = () => promptForm("Add a tag", '<div class="field"><label for="bt">Tag</label><input id="bt" name="tag" maxlength="40" required></div>', async (v, close) => { if (!v.tag.trim()) throw new Error("Enter a tag."); await bulk({ action: "update", add_tags: [v.tag] }, "Tagged"); close(); }, "Add");
  $("#bulkEnrich").onclick = () => bulk({ action: "enrich" });
  $("#bulkAudit").onclick = () => bulk({ action: "audit" });
  $("#bulkAnalyze").onclick = () => bulk({ action: "analyze" });
  $("#bulkExport").onclick = () => { location.href = exportUrl(ids()); };
  $("#bulkClear").onclick = () => { st.selected.clear(); $$("[data-sel],#selAll").forEach(c => c.checked = false); renderBulk(); };
  $("#bulkDelete").onclick = async () => { if (await confirmDialog("Delete leads?", `${st.selected.size} lead(s) and all their contacts, audits, interactions and follow-ups will be permanently deleted.`, "Delete", true)) { await bulk({ action: "delete" }, "Deleted"); st.selected.clear(); renderBulk(); } };

  function trackJob(id) {
    $("#jobBox").hidden = false;
    pollJob(id, j => {
      const pct = j.total ? Math.round(100 * j.done / j.total) : 0, active = ["queued", "running"].includes(j.status);
      $("#jobBox").innerHTML = `${badge(j.status, j.status === "completed" ? "green" : j.status === "failed" ? "red" : "blue")} ${esc(j.message || "")}
        <div class="progress" style="margin-top:6px" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><div style="width:${pct}%"></div></div>${active ? ' <button class="btn sm" id="jobCancel">Cancel</button>' : ""}`;
      const c = $("#jobCancel"); if (c) c.onclick = () => api(`/jobs/${j.id}/cancel`, { method: "POST", body: {} }).catch(fail);
      if (!active) { load(); setTimeout(() => { $("#jobBox").hidden = true; }, 8000); }
    });
  }
  api("/jobs", { params: { kind: "audit,enrich,analyze" } }).then(r => { if (r.items.length) trackJob(r.items[0].id); }).catch(() => {});

  const apply = debounce(() => { st.page = 1; load(); }, 250);
  $("#filters").addEventListener("input", apply); $("#filters").addEventListener("submit", e => e.preventDefault());
  $("#clearFilters").onclick = () => { $("#filters").reset(); $("#f-status").value = "all"; st.page = 1; load(); };

  /* ======================= Lead profile drawer ======================= */
  let drawer, current;
  async function openLead(id, tab) {
    try { current = await api(`/leads/${id}`); } catch (e) { return fail(e); }
    if (drawer) drawer.close();
    drawer = openOverlay('<div id="dBody"></div>', { drawer: true, label: "Lead profile" });
    render(tab);
  }
  async function refresh(lead) { current = lead || await api(`/leads/${current.id}`); render(); load(); }

  function provenance(l, field) { const f = (l.field_status || {})[field]; return f ? ` <span title="${esc(f.source || "")}">${stateBadge(f.state)}</span>` : ""; }
  const kv = (k, v) => v ? `<dt>${k}</dt><dd>${v}</dd>` : "";

  function render(openTab) {
    const l = current, ctab = openTab || (drawer.tab || "overview"); drawer.tab = ctab;
    const tabs = [["overview", "Overview"], ["score", "Score"], ["audit", "Website"], ["activity", `Activity (${l.activities.length})`], ["tasks", `Follow-ups (${l.tasks.filter(t => !t.completed_at).length})`]];
    $("#dBody", drawer.el).innerHTML = `<div class="drawer-head"><div><h2 style="margin:0">${esc(l.name)}</h2>
      <div class="muted small">${esc([l.industry || l.niche, l.city, l.country].filter(Boolean).join(" · "))}</div>
      <div style="margin-top:6px">${statusBadge(l)} ${presenceBadge(l)} ${scoreBadge(l.score, l.opportunity_category)} ${priorityBadge(l.priority)} ${l.do_not_contact ? badge("do not contact", "red") : ""}</div></div>
      <button class="btn sm" data-close aria-label="Close">✕</button></div>
      <div class="tabs" role="tablist">${tabs.map(([k, t]) => `<button role="tab" data-tab="${k}" aria-selected="${k === ctab}">${t}</button>`).join("")}</div>
      <div id="dTab">${({ overview, score, audit, activity, tasks })[ctab](l)}</div>`;
    $("[data-close]", drawer.el).onclick = drawer.close;
    $$("[data-tab]", drawer.el).forEach(b => b.onclick = () => render(b.dataset.tab));
    bind[ctab] && bind[ctab](l);
  }

  /* ---- overview ---- */
  function overview(l) {
    const dig = v => v.replace(/\D/g, "").slice(-9);
    const phones = new Set(l.contacts.filter(c => c.kind === "phone").map(c => dig(c.value)));
    const contactable = l.contacts.filter(c => c.contactable && !(c.kind === "intl_phone" && phones.has(dig(c.value)))), others = l.contacts.filter(c => !c.contactable);
    const wf = l.workflow || [];
    return `<section class="card" style="box-shadow:none;border:1px solid var(--border)"><h3 style="margin-top:0">Next steps</h3><ul class="checklist">${wf.map(s => `<li class="${s.done ? "done" : ""}">${s.done ? "✓" : "○"} ${esc(s.label)}</li>`).join("")}</ul>
      <div class="actions"><button class="btn sm" id="dEnrich">Enrich contacts</button><button class="btn sm" id="dAudit" ${l.website_status !== "has_website" ? "disabled title='No website of its own to audit'" : ""}>Audit website</button>
      ${meta.pagespeed_key_configured ? '<label class="check small"><input type="checkbox" id="dPsi"> include PageSpeed (Lighthouse)</label>' : ""}</div></section>
    <h3>Stage, priority &amp; tags</h3>
    <div class="form-grid"><div class="field"><label for="dStage">Pipeline stage</label><select id="dStage">${meta.stages.map(s => `<option value="${s.key}" ${s.key === l.status ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select></div>
      <div class="field"><label for="dPrio">Priority</label><select id="dPrio">${meta.priorities.map(p => `<option ${p === l.priority ? "selected" : ""}>${p}</option>`).join("")}</select></div></div>
    <div class="field"><label for="dTags">Tags <span class="muted">(comma separated)</span></label><input id="dTags" value="${esc(l.tags.join(", "))}"></div>
    <label class="check"><input type="checkbox" id="dDnc" ${l.do_not_contact ? "checked" : ""}> Do not contact (hides contact actions and blocks outreach logging)</label>
    <div class="field" style="margin-top:10px"><label for="dNotes">Notes</label><textarea id="dNotes" maxlength="10000">${esc(l.notes || "")}</textarea></div>
    <div class="actions"><button class="btn primary sm" id="dSave">Save changes</button> <button class="btn sm" id="dEditBiz">Edit business details…</button></div>
    <h3>Contact ${l.do_not_contact ? badge("do not contact", "red") : ""}</h3>
    <p class="muted small">Only verified details, or details you entered yourself, can be used for outreach. LeadFinder never sends messages; contact links open your own phone, mail or WhatsApp app and then ask you to record what happened.</p>
    ${contactable.length ? `<ul class="contact-list">${contactable.map(c => contactRow(l, c)).join("")}</ul>` : '<p class="muted">No verified contact details yet. Try “Enrich contacts”, or add one you have confirmed.</p>'}
    ${others.length ? `<details><summary>${others.length} unconfirmed / non-contact detail${others.length === 1 ? "" : "s"}</summary><ul class="contact-list">${others.map(c => `<li>${esc(c.kind)}: ${esc(c.value)} ${stateBadge(c.state)} <span class="muted small">${esc(c.source || "")}</span> <button class="btn sm ghost" data-delc="${c.id}">Remove</button></li>`).join("")}</ul></details>` : ""}
    <details><summary>Add a contact detail</summary><form id="addContact" class="form-grid" style="margin-top:8px"><div class="field"><label for="acK">Type</label><select id="acK">${meta.contact_kinds.map(k => `<option>${k}</option>`).join("")}</select></div>
      <div class="field"><label for="acV">Value</label><input id="acV" required></div><div class="field" style="justify-content:flex-end"><button class="btn sm">Add (marked “entered by you”)</button></div></form></details>
    <h3>Business details</h3><dl class="kv">${kv("Address", esc(l.address || "") + provenance(l, "address"))}${kv("Website", l.website ? `<a href="${esc(safeUrl(l.website))}" target="_blank" rel="noopener noreferrer">${esc(l.website)}</a>${provenance(l, "website")}` : "")}
      ${kv("Description", esc(l.description || ""))}${kv("Rating", l.rating ? `${l.rating} (${l.review_count} reviews)` : "")}${kv("Business status", esc(l.business_status || ""))}
      ${kv("Data source", esc(l.data_source || ""))}${kv("Last verified", l.last_verified_at ? fmt.dt(l.last_verified_at) : "")}${kv("Enriched", l.enriched_at ? fmt.dt(l.enriched_at) : "Not yet")}
      ${l.maps_url ? kv("Map", `<a href="${esc(safeUrl(l.maps_url))}" target="_blank" rel="noopener noreferrer">Open listing</a>`) : ""}</dl>
    ${l.campaigns.length ? `<h3>Campaigns</h3><ul>${l.campaigns.map(c => `<li><a href="/campaigns?open=${c.id}">${esc(c.name)}</a> — ${esc(c.state.replace("_", " "))}</li>`).join("")}</ul>` : ""}
    <div class="actions" style="margin-top:16px"><button class="btn sm danger" id="dDelete">Delete lead…</button></div>`;
  }
  function contactRow(l, c) {
    const v = esc(c.value), dnc = l.do_not_contact;
    let act = "";
    if (!dnc) {
      if (["phone", "intl_phone"].includes(c.kind)) act = `<a class="btn sm" data-reach="call" data-cid="${c.id}" href="tel:${esc(c.value.replace(/[^\d+]/g, ""))}">Call</a>` + (l.whatsapp_url ? ` <a class="btn sm" data-reach="whatsapp" data-cid="${c.id}" target="_blank" rel="noopener noreferrer" href="${esc(l.whatsapp_url)}">WhatsApp</a>` : "") + ` <a class="btn sm" data-reach="sms" data-cid="${c.id}" href="sms:${esc(c.value.replace(/[^\d+]/g, ""))}">SMS</a>`;
      else if (c.kind === "email") act = `<a class="btn sm" data-reach="email" data-cid="${c.id}" href="mailto:${v}">Email</a>`;
      else if (c.kind === "whatsapp") act = `<a class="btn sm" data-reach="whatsapp" data-cid="${c.id}" target="_blank" rel="noopener noreferrer" href="https://wa.me/${esc(c.value.replace(/\D/g, ""))}">WhatsApp</a>`;
      else if (/^https?:/.test(c.value)) act = `<a class="btn sm" data-reach="social" data-cid="${c.id}" target="_blank" rel="noopener noreferrer" href="${esc(safeUrl(c.value))}">Open</a>`;
    }
    return `<li><strong>${esc(c.kind.replace("_", " "))}</strong> ${v} ${stateBadge(c.state)} <span class="muted small" title="${esc(c.source_url || "")}">${esc(c.source || "")}${c.verified_at ? " · " + fmt.date(c.verified_at) : ""}</span>
      <span class="actions">${act}${c.state === "user_provided" ? ` <button class="btn sm ghost" data-delc="${c.id}">Remove</button>` : ""}</span></li>`;
  }

  const bind = {};
  bind.overview = l => {
    $("#dSave").onclick = async () => {
      try { refresh(await api(`/leads/${l.id}`, { method: "PATCH", body: { status: $("#dStage").value, priority: $("#dPrio").value, tags: $("#dTags").value.split(",").map(s => s.trim()).filter(Boolean), do_not_contact: $("#dDnc").checked, notes: $("#dNotes").value } })); toast("Saved."); }
      catch (e) { fail(e); }
    };
    $("#dEnrich").onclick = async e => { e.target.disabled = true; try { const r = await api(`/leads/${l.id}/enrich`, { method: "POST", body: {} }); toast(r.run.found ? `Found ${r.run.found} new detail(s).` : "Nothing new found. " + (r.run.notes || "")); refresh(r.lead); } catch (er) { fail(er); e.target.disabled = false; } };
    $("#dAudit").onclick = async e => { e.target.disabled = true; try { const r = await api(`/leads/${l.id}/audit`, { method: "POST", body: { psi: !!($("#dPsi") && $("#dPsi").checked) } }); toast(r.audit.classification_label); current = r.lead; render("audit"); load(); } catch (er) { fail(er); e.target.disabled = false; } };
    $("#dDelete").onclick = async () => { if (await confirmDialog("Delete this lead?", `"${l.name}" and its contacts, audits, interactions and follow-ups will be permanently deleted.`, "Delete", true)) { try { await api(`/leads/${l.id}`, { method: "DELETE" }); drawer.close(); toast("Lead deleted."); load(); } catch (e) { fail(e); } } };
    $("#dEditBiz").onclick = () => promptForm("Edit business details", ["name", "industry", "address", "city", "region", "country", "website", "description"].map(f =>
      `<div class="field"><label for="eb-${f}">${f[0].toUpperCase() + f.slice(1)}</label>${f === "description" ? `<textarea id="eb-${f}" name="${f}">${esc(l[f] || "")}</textarea>` : `<input id="eb-${f}" name="${f}" value="${esc(l[f] || "")}">`}</div>`).join("") + '<p class="muted small">Edited fields are labelled “entered by you”.</p>',
      async (v, close) => { const body = {}; for (const [k, val] of Object.entries(v)) if ((l[k] || "") !== val) body[k] = val; if (!Object.keys(body).length) return close(); const r = await api(`/leads/${l.id}`, { method: "PATCH", body }); close(); toast("Details updated."); refresh(r); });
    $("#addContact").onsubmit = async e => { e.preventDefault(); try { refresh(await api(`/leads/${l.id}/contacts`, { method: "POST", body: { kind: $("#acK").value, value: $("#acV").value } })); toast("Contact added."); } catch (er) { fail(er); } };
    $$("[data-delc]").forEach(b => b.onclick = async () => { if (await confirmDialog("Remove contact detail?", "This removes it from this lead.", "Remove", true)) try { refresh(await api(`/leads/${l.id}/contacts/${b.dataset.delc}`, { method: "DELETE" })); } catch (e) { fail(e); } });
    $$("[data-reach]").forEach(a => a.addEventListener("click", () => { setTimeout(() => logForm(l, a.dataset.reach, true), 400); }));
  };

  /* ---- score ---- */
  function score(l) {
    const d = l.score_detail;
    if (!d) return empty("Not scored yet", "Scores appear after a lead is saved or rescored.");
    return `<div class="notice" style="background:var(--surface-2);color:inherit">${esc(d.disclaimer)}</div>
      <p><strong style="font-size:28px">${d.score}</strong>/100 · ${badge(d.category_label, OPP_COLOR[d.category] || "slate")} · Data confidence: <strong>${esc(d.confidence.level)}</strong> (${Math.round(d.confidence.pct * 100)}%)</p>
      ${d.confidence.notes.map(n => `<p class="muted small">${esc(n)}</p>`).join("")}
      ${d.reasons.length ? `<h3>Why</h3><ul>${d.reasons.map(r => `<li>${esc(r)}</li>`).join("")}</ul>` : ""}
      ${d.services.length ? `<h3>Suggested services</h3><ul>${d.services.map(s => `<li><strong>${esc(typeof s === "string" ? s : s.service)}</strong>${s.because ? `<div class="muted small">${esc(s.because)}</div>` : ""}</li>`).join("")}</ul><p class="muted small">Suggestions are based on the evidence above, not on a prediction that the business will buy.</p>` : ""}
      <h3>Factors</h3><div class="table-wrap"><table><thead><tr><th>Factor</th><th>Evidence</th><th class="num">Points</th></tr></thead><tbody>${d.factors.map(f => `<tr><td>${esc(f.label)}<div class="muted small">${esc(f.state.replace("_", " "))}</div></td><td class="small">${esc(f.evidence)}</td>
      <td class="num">${f.state === "unknown" || f.state === "not_applicable" ? '<span class="muted">n/a</span>' : `${f.points.toFixed(1)} / ${f.weight}`}</td></tr>`).join("")}</tbody></table></div>
      <p class="muted small">Unknown factors never reduce quality and never raise the score; they only lower confidence. Weights can be changed in Settings.</p>
      <button class="btn sm" id="dRescore">Recalculate</button>`;
  }
  bind.score = l => { const b = $("#dRescore"); if (b) b.onclick = async () => { try { refresh(await api(`/leads/${l.id}/rescore`, { method: "POST", body: {} })); } catch (e) { fail(e); } }; };

  /* ---- audit ---- */
  const auditBlock = a => {
    if (a.error) return `<div class="error-box">${esc(a.error)}</div>`;
    const cats = Object.entries(a.category_scores || {});
    const checks = Object.values(a.checks || {});
    return `<p>${badge(a.classification_label, PRESENCE_COLOR[a.classification] || "slate")} ${a.quality_score != null ? `Quality <strong>${a.quality_score}</strong>/100` : ""}</p>
      <p class="muted small">${esc(a.final_url || a.url)} · HTTP ${a.status_code ?? "—"} · ${a.response_ms ?? "—"} ms · ${a.is_https ? "HTTPS" : "HTTP only"} · ${fmt.dt(a.created_at)} · engine ${esc(a.engine_version || "")}</p>
      ${cats.length ? barList(cats.map(([k, v]) => ({ label: `${k} (${v.source})`, count: v.score ?? 0 }))) : ""}
      ${a.ssl && a.ssl.checked ? `<p class="small">Certificate: ${a.ssl.valid ? "valid" : "<strong>invalid</strong>"}${a.ssl.days_remaining != null ? `, ${a.ssl.days_remaining} days left` : ""}${a.ssl.error ? " — " + esc(a.ssl.error) : ""}</p>` : ""}
      ${a.link_check ? `<p class="small">Links sampled: ${a.link_check.checked}, broken: ${a.link_check.broken.length}${a.link_check.unverified ? `, could not be verified: ${a.link_check.unverified}` : ""}</p>` : ""}
      ${a.psi ? `<p class="small">Lighthouse (${esc(a.psi.strategy)}): performance ${a.psi.performance}, accessibility ${a.psi.accessibility}, SEO ${a.psi.seo}, best practices ${a.psi.best_practices}</p>` : ""}
      ${a.issues.length ? `<h3>Issues found</h3><ul>${a.issues.map(i => `<li>${esc(i)}</li>`).join("")}</ul>` : "<p>No issues found.</p>"}
      <details><summary>All checks</summary><ul class="small">${checks.map(c => `<li>${c.pass === true ? "✓" : c.pass === false ? "✗" : "?"} ${esc(c.label)}${c.detail ? ` — <span class="muted">${esc(c.detail)}</span>` : ""}</li>`).join("")}</ul></details>`;
  };
  function audit(l) {
    if (l.website_status !== "has_website") return empty(l.website_status === "social_only" ? "Social profile only" : "No website", "There is no website of its own to audit.");
    if (!l.latest_audit) return empty("Not yet audited", "Run an audit to check accessibility, HTTPS, mobile readiness, SEO basics and broken links.", '<button class="btn primary" id="dAuditNow">Audit now</button>');
    return `<div id="auditView">${auditBlock(l.latest_audit)}</div>
      <h3>History</h3><ul>${l.audit_history.map(h => `<li><a href="#" data-aud="${h.id}">${fmt.dt(h.created_at)}</a> — ${esc(h.classification || "")}${h.quality_score != null ? ` (${h.quality_score})` : ""}</li>`).join("")}</ul>
      <button class="btn sm" id="dAuditNow">Audit again</button>`;
  }
  bind.audit = l => {
    const b = $("#dAuditNow"); if (b) b.onclick = async () => { b.disabled = true; try { const r = await api(`/leads/${l.id}/audit`, { method: "POST", body: {} }); current = r.lead; render("audit"); load(); } catch (e) { fail(e); b.disabled = false; } };
    $$("[data-aud]").forEach(a => a.onclick = async e => { e.preventDefault(); try { $("#auditView").innerHTML = auditBlock(await api(`/leads/${l.id}/audits/${a.dataset.aud}`)); } catch (er) { fail(er); } });
  };

  /* ---- activity ---- */
  function activity(l) {
    return `<div class="actions"><button class="btn primary sm" id="dLog">Log interaction</button></div>
    <div class="timeline">${l.activities.length ? l.activities.map(a => `<div class="tl"><strong>${esc(a.type.replace("_", " "))}</strong>${a.outcome ? " · " + esc(a.outcome.replace("_", " ")) : ""}${a.campaign_name ? " · " + esc(a.campaign_name) : ""}
      <div>${esc(a.body)}</div><div class="muted small">${fmt.dt(a.created_at)}</div></div>`).join("") : '<p class="muted">No activity yet.</p>'}</div>`;
  }
  bind.activity = l => { $("#dLog").onclick = () => logForm(l, "call", false); };

  function logForm(l, channel, fromReach) {
    if (l.do_not_contact && fromReach) return;
    const camps = l.campaigns;
    promptForm(fromReach ? "Record what happened" : "Log interaction", `${fromReach ? '<p class="muted small">You just opened your own app to contact this lead. Record the outcome (or cancel if you did not reach out).</p>' : ""}
      <div class="form-grid"><div class="field"><label for="lg-t">Type</label><select id="lg-t" name="type">${meta.activity_types.filter(t => !["status_change", "system"].includes(t)).map(t => `<option ${t === channel ? "selected" : ""}>${t}</option>`).join("")}</select></div>
      <div class="field"><label for="lg-o">Outcome</label><select id="lg-o" name="outcome"><option value="">—</option>${meta.outcomes.map(o => `<option value="${o}">${o.replace("_", " ")}</option>`).join("")}</select></div></div>
      <div class="field"><label for="lg-c">Campaign</label><select id="lg-c" name="campaign_id"><option value="">None</option>${camps.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select>${camps.length ? "" : '<span class="hint">Add this lead to a campaign to track outreach against it.</span>'}</div>
      <div class="field"><label for="lg-b">Notes</label><textarea id="lg-b" name="body" required placeholder="What was said or sent?"></textarea></div>`,
      async (v, close) => { const body = { type: v.type, body: v.body, outcome: v.outcome || null, campaign_id: v.campaign_id ? Number(v.campaign_id) : null }; await api(`/leads/${l.id}/activities`, { method: "POST", body }); close(); toast("Interaction recorded."); refresh(); }, "Save");
  }

  /* ---- follow-ups ---- */
  function tasks(l) {
    return `<div class="actions"><button class="btn primary sm" id="dTask">Add follow-up</button></div>
    ${l.tasks.length ? `<ul class="contact-list">${l.tasks.map(t => `<li><span ${t.completed_at ? 'style="text-decoration:line-through"' : ""}><strong>${esc(t.title)}</strong></span> ${priorityBadge(t.priority)} ${t.overdue ? badge("overdue", "red") : ""}
      <div class="muted small">Due ${fmt.dt(t.due_at)}${t.remind_at ? " · remind " + fmt.dt(t.remind_at) : ""}${t.campaign_name ? " · " + esc(t.campaign_name) : ""}</div>${t.notes ? `<div class="small">${esc(t.notes)}</div>` : ""}${t.completion_note ? `<div class="small muted">Done: ${esc(t.completion_note)}</div>` : ""}
      <span class="actions">${t.completed_at ? `<button class="btn sm" data-reopen="${t.id}">Reopen</button>` : `<button class="btn sm" data-done="${t.id}">Mark done…</button>`}</span></li>`).join("")}</ul>` : '<p class="muted">No follow-ups yet.</p>'}`;
  }
  bind.tasks = l => {
    $("#dTask").onclick = () => taskForm(l, null, () => refresh());
    $$("[data-done]").forEach(b => b.onclick = () => completeForm(Number(b.dataset.done), () => refresh()));
    $$("[data-reopen]").forEach(b => b.onclick = async () => { try { await api(`/tasks/${b.dataset.reopen}`, { method: "PATCH", body: { completed: false } }); refresh(); } catch (e) { fail(e); } });
  };
  const taskForm = (l, t, done) => LF.taskForm(l, t, done), completeForm = (id, done) => LF.completeForm(id, done);

  window.LF_openLead = openLead;
  load();
})();
