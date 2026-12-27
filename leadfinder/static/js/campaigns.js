"use strict";
(async function () {
  const STAT = { active: "green", paused: "amber", archived: "gray", completed: "blue" };
  const SCOL = { not_contacted: "slate", contacted: "blue", responded: "violet", converted: "green", declined: "gray" };
  let meta = await getMeta(true).catch(fail);
  const lines = a => (a || []).join(", ");
  const form = (c = {}) => `<div class="field"><label for="cf-name">Name</label><input id="cf-name" name="name" maxlength="120" required value="${esc(c.name || "")}"></div>
    <div class="field"><label for="cf-desc">Description / goal</label><textarea id="cf-desc" name="description" maxlength="2000">${esc(c.description || "")}</textarea></div>
    <div class="form-grid"><div class="field"><label for="cf-ind">Target industries</label><input id="cf-ind" name="target_industries" placeholder="plumber, electrician" value="${esc(lines(c.target_industries))}"></div>
    <div class="field"><label for="cf-loc">Target locations</label><input id="cf-loc" name="target_locations" placeholder="Nairobi, Mombasa" value="${esc(lines(c.target_locations))}"></div></div>
    <div class="field"><label for="cf-status">Status</label><select id="cf-status" name="status">${meta.campaign_statuses.map(s => `<option ${s === (c.status || "active") ? "selected" : ""}>${s}</option>`).join("")}</select></div>`;
  const stat = (l, v) => `<div><div class="muted small">${l}</div><strong style="font-size:20px">${v}</strong></div>`;

  async function load() {
    $("#campArea").innerHTML = `<div class="card">${loading(4)}</div>`;
    try {
      const { items } = await api("/campaigns");
      meta = await getMeta(true);
      if (!items.length) { $("#campArea").innerHTML = `<div class="card" style="grid-column:1/-1">${empty("No campaigns yet", "Create a campaign, then add leads from All Leads (bulk action) or when reviewing search results.")}</div>`; return; }
      $("#campArea").innerHTML = items.map(c => `<section class="card"><div class="drawer-head"><div><h2 style="margin:0">${esc(c.name)}</h2>${badge(c.status, STAT[c.status] || "slate")}</div>
        <div class="actions"><button class="btn sm primary" data-open="${c.id}">Open</button><button class="btn sm" data-edit="${c.id}">Edit</button><button class="btn sm danger" data-del="${c.id}">Delete</button></div></div>
        <p class="muted">${esc(c.description) || "No description."}</p>
        ${c.target_industries.length || c.target_locations.length ? `<p class="small">Targets: ${esc(lines(c.target_industries) || "any industry")} · ${esc(lines(c.target_locations) || "any location")}</p>` : ""}
        <div class="grid" style="grid-template-columns:repeat(4,1fr);margin:12px 0">${stat("Leads", c.lead_count)}${stat("Contacted", c.contacted)}${stat("Responded", c.responded)}${stat("Converted", c.converted)}</div>
        <div class="progress" role="progressbar" aria-label="Outreach progress" aria-valuenow="${c.progress_pct}" aria-valuemin="0" aria-valuemax="100"><div style="width:${c.progress_pct}%"></div></div>
        <p class="muted small">${c.progress_pct}% contacted · ${c.response_rate}% of contacted responded · ${c.conversion_rate}% converted · ${c.attempts} attempt${c.attempts === 1 ? "" : "s"} · ${c.open_followups} open follow-up${c.open_followups === 1 ? "" : "s"}</p></section>`).join("");
      const byId = Object.fromEntries(items.map(c => [c.id, c]));
      $$("[data-open]").forEach(b => b.onclick = () => openCampaign(Number(b.dataset.open)));
      $$("[data-edit]").forEach(b => b.onclick = () => { const c = byId[b.dataset.edit]; promptForm("Edit campaign", form(c), async (v, close) => { await api(`/campaigns/${c.id}`, { method: "PATCH", body: v }); close(); toast("Campaign updated."); load(); }); });
      $$("[data-del]").forEach(b => b.onclick = async () => { const c = byId[b.dataset.del];
        if (await confirmDialog("Delete campaign?", `"${c.name}" will be deleted along with its outreach tracking for ${c.lead_count} lead(s). The leads themselves are kept.`, "Delete campaign", true)) { try { await api(`/campaigns/${c.id}`, { method: "DELETE" }); toast("Campaign deleted."); load(); } catch (e) { fail(e); } } });
      const want = new URLSearchParams(location.search).get("open"); if (want && byId[want]) { history.replaceState(null, "", "/campaigns"); openCampaign(Number(want)); }
    } catch (e) { $("#campArea").innerHTML = `<div class="card">${errorBox(e.message)}</div>`; }
  }
  $("#newCampaign").onclick = () => promptForm("New campaign", form(), async (v, close) => { await api("/campaigns", { method: "POST", body: v }); close(); toast("Campaign created."); load(); }, "Create");

  /* ---- campaign detail ---- */
  async function openCampaign(id, filter = "") {
    let d;
    try { d = await api(`/campaigns/${id}`, { params: { state: filter } }); } catch (e) { return fail(e); }
    const c = d.campaign;
    const o = openOverlay('<div id="cBody"></div>', { drawer: true, label: "Campaign" });
    const body = $("#cBody", o.el);
    const reopen = (f = filter) => { o.close(); openCampaign(id, f); load(); };
    body.innerHTML = `<div class="drawer-head"><div><h2 style="margin:0">${esc(c.name)}</h2>${badge(c.status, STAT[c.status] || "slate")}</div><button class="btn sm" data-close aria-label="Close">✕</button></div>
      <div class="grid" style="grid-template-columns:repeat(3,1fr);margin:12px 0">${stat("Leads", c.lead_count)}${stat("Contact rate", c.contact_rate + "%")}${stat("Response rate", c.response_rate + "%")}${stat("Conversion rate", c.conversion_rate + "%")}${stat("Attempts", c.attempts)}${stat("Open follow-ups", c.open_followups)}</div>
      <div class="actions"><button class="btn sm primary" id="cAdd">Add leads…</button>
        <select id="cFilter" aria-label="Filter members by outreach state"><option value="">All states</option>${meta.member_states.map(s => `<option value="${s}" ${s === filter ? "selected" : ""}>${s.replace("_", " ")}</option>`).join("")}</select></div>
      ${d.members.length ? `<div class="table-wrap"><table><thead><tr><th>Lead</th><th>Outreach</th><th>Contact (verified)</th><th></th></tr></thead><tbody>${d.members.map(m => `<tr>
        <td><a href="/leads?open=${m.id}">${esc(m.name)}</a> ${m.do_not_contact ? badge("do not contact", "red") : ""}<div class="muted small">${esc(m.city || "")} · score ${m.score ?? "—"}</div></td>
        <td>${badge(m.member.state.replace("_", " "), SCOL[m.member.state])}<div class="muted small">${m.member.attempts} attempt${m.member.attempts === 1 ? "" : "s"}${m.member.last_attempt_at ? " · " + fmt.date(m.member.last_attempt_at) : ""}</div></td>
        <td class="small">${reach(m)}</td>
        <td class="actions"><button class="btn sm" data-log="${m.id}" ${m.do_not_contact ? "disabled" : ""}>Log outreach</button>
          <select data-state="${m.id}" aria-label="Set outreach state for ${esc(m.name)}">${meta.member_states.map(s => `<option value="${s}" ${s === m.member.state ? "selected" : ""}>${s.replace("_", " ")}</option>`).join("")}</select>
          ${m.member.state !== "converted" ? `<button class="btn sm" data-conv="${m.id}">Mark converted…</button>` : ""}
          <button class="btn sm ghost" data-rm="${m.id}">Remove</button></td></tr>`).join("")}</tbody></table></div>` : empty(filter ? "No leads in this state" : "No leads in this campaign", filter ? "Try another filter." : "Add leads to start tracking outreach.")}`;
    $("[data-close]", o.el).onclick = o.close;
    $("#cFilter", o.el).onchange = e => reopen(e.target.value);
    const by = Object.fromEntries(d.members.map(m => [m.id, m]));
    $("#cAdd", o.el).onclick = () => addLeads(c, () => reopen());
    $$("[data-log]", o.el).forEach(b => b.onclick = () => logForm(c, by[b.dataset.log], "call", reopen));
    $$("[data-reach]", o.el).forEach(a => a.addEventListener("click", () => setTimeout(() => logForm(c, by[a.dataset.lead], a.dataset.reach, reopen, true), 400)));
    $$("[data-state]", o.el).forEach(s => s.onchange = async () => { try { await api(`/campaigns/${id}/leads/${s.dataset.state}`, { method: "PATCH", body: { state: s.value } }); reopen(); } catch (e) { fail(e); } });
    $$("[data-conv]", o.el).forEach(b => b.onclick = () => promptForm("Record conversion", `<p>Mark <strong>${esc(by[b.dataset.conv].name)}</strong> as converted for this campaign.</p>
      <label class="check"><input type="checkbox" name="set_won" value="1"> Also move the lead to the “won” pipeline stage</label>`, async (v, close) => { await api(`/campaigns/${id}/leads/${b.dataset.conv}/convert`, { method: "POST", body: { set_won: v.set_won === "1" } }); close(); toast("Conversion recorded."); reopen(); }, "Record"));
    $$("[data-rm]", o.el).forEach(b => b.onclick = async () => { if (await confirmDialog("Remove from campaign?", `${by[b.dataset.rm].name} stays in your leads; only its outreach tracking for this campaign is removed.`, "Remove", true)) { try { await api(`/campaigns/${id}/leads/${b.dataset.rm}`, { method: "DELETE" }); reopen(); } catch (e) { fail(e); } } });
  }

  function reach(m) {
    if (m.do_not_contact) return '<span class="muted">blocked</span>';
    const out = [], num = (m.phone || "").replace(/[^\d+]/g, "");
    if (num) out.push(`<a class="btn sm" data-reach="call" data-lead="${m.id}" href="tel:${esc(num)}">Call</a>`);
    if (m.whatsapp_url) out.push(`<a class="btn sm" data-reach="whatsapp" data-lead="${m.id}" target="_blank" rel="noopener noreferrer" href="${esc(m.whatsapp_url)}">WhatsApp</a>`);
    if (m.email) out.push(`<a class="btn sm" data-reach="email" data-lead="${m.id}" href="mailto:${esc(m.email)}">Email</a>`);
    return out.join(" ") || '<span class="muted">none verified</span>';
  }

  function logForm(c, m, channel, done, fromReach) {
    promptForm(`Outreach to ${m.name}`, `${fromReach ? '<p class="muted small">Record what happened after contacting this lead (cancel if you did not).</p>' : ""}
      <div class="form-grid"><div class="field"><label for="lo-t">Type</label><select id="lo-t" name="type">${meta.channels.map(t => `<option ${t === channel ? "selected" : ""}>${t}</option>`).join("")}</select></div>
      <div class="field"><label for="lo-o">Outcome</label><select id="lo-o" name="outcome"><option value="">No response yet</option>${meta.outcomes.map(o => `<option value="${o}">${o.replace("_", " ")}</option>`).join("")}</select></div></div>
      <div class="field"><label for="lo-b">Notes</label><textarea id="lo-b" name="body" required></textarea></div>`,
      async (v, close) => { await api(`/leads/${m.id}/activities`, { method: "POST", body: { type: v.type, body: v.body, outcome: v.outcome || null, campaign_id: c.id } }); close(); toast("Outreach recorded."); done(); }, "Save");
  }

  async function addLeads(c, done) {
    let leads;
    try { leads = (await api("/leads", { params: { per_page: 200, sort: "score", dir: "desc", campaign_id: "" } })).items; } catch (e) { return fail(e); }
    const members = new Set((await api(`/campaigns/${c.id}`)).members.map(m => m.id));
    const pool = leads.filter(l => !members.has(l.id));
    const o = openOverlay(`<h2>Add leads to ${esc(c.name)}</h2><div class="field"><label for="al-q">Filter</label><input id="al-q" type="search" placeholder="Name or city"></div>
      <div class="picklist" id="alList" style="max-height:340px;overflow:auto"></div><p class="muted small">Showing the top 200 leads by score that are not in this campaign. Use bulk actions on All Leads for larger sets.</p>
      <div class="actions" style="justify-content:flex-end"><button class="btn" data-no>Cancel</button><button class="btn primary" id="alGo">Add selected</button></div>`, { label: "Add leads" });
    const paint = () => { const q = $("#al-q", o.el).value.toLowerCase(); $("#alList", o.el).innerHTML = pool.filter(l => !q || (l.name + " " + (l.city || "")).toLowerCase().includes(q)).map(l =>
      `<label class="check"><input type="checkbox" value="${l.id}"> ${esc(l.name)} <span class="muted small">${esc(l.city || "")} · score ${l.score ?? "—"}</span></label>`).join("") || '<p class="muted">No matching leads.</p>'; };
    paint(); $("#al-q", o.el).oninput = paint; $("[data-no]", o.el).onclick = o.close;
    const chosen = new Set(); o.el.addEventListener("change", e => { if (e.target.value && e.target.type === "checkbox") e.target.checked ? chosen.add(Number(e.target.value)) : chosen.delete(Number(e.target.value)); });
    $("#alGo", o.el).onclick = async () => { if (!chosen.size) return toast("Select at least one lead.", true); try { const r = await api(`/campaigns/${c.id}/leads`, { method: "POST", body: { lead_ids: [...chosen] } }); o.close(); toast(`Added ${r.added} lead(s).`); done(); } catch (e) { fail(e); } };
  }
  load();
})();
