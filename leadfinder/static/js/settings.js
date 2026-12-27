"use strict";
(async function () {
  const root = $("#setArea");
  try {
    const [s, meta, sc, stg] = await Promise.all([api("/settings"), getMeta(true), api("/scoring"), api("/stages")]);
    const v = s.settings, q = s.quotas, cfg = sc.config;
    const QLAB = { google_places: "Google Places", osm: "OpenStreetMap", pagespeed: "PageSpeed Insights" };
    root.innerHTML = `
      <form class="card" id="defaultsForm" novalidate><h2>Search defaults</h2>
        <div class="field"><label for="s-country">Default country</label><select id="s-country"><option value="">None</option>${Object.keys(meta.countries).map(c => `<option ${c === v.default_country ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></div>
        <div class="field"><label for="s-wf">Default website filter</label><select id="s-wf">${meta.website_filters.map(f => `<option value="${f}" ${f === v.default_website_filter ? "selected" : ""}>${esc(WEB_LABEL[f] || f)}</option>`).join("")}</select></div>
        <div class="field"><label for="s-max">Default max API requests per search run</label><input id="s-max" type="number" min="1" max="5000" value="${esc(v.default_max_requests)}"></div>
        <div class="field"><label for="s-rad">Default radius (metres, optional)</label><input id="s-rad" type="number" min="100" max="50000" value="${esc(v.default_radius_m)}"></div>
        <div class="field"><label for="s-pp">Leads per page</label><input id="s-pp" type="number" min="10" max="100" value="${esc(v.default_per_page)}"></div>
        <div class="error-box" id="s-err" hidden role="alert"></div><button class="btn primary">Save settings</button></form>

      <div class="grid" style="align-content:start">
        <section class="card"><h2>Discovery &amp; audit providers</h2>
          ${s.providers.map(p => `<div style="margin-bottom:10px"><div class="row" style="justify-content:space-between"><strong>${esc(p.label)}</strong>${p.configured ? badge("configured", "green") : badge("not configured", "amber")}</div><div class="muted small">${esc(p.terms_note || "")}</div></div>`).join("")}
          <div class="row" style="justify-content:space-between"><strong>PageSpeed Insights (Lighthouse)</strong>${s.pagespeed_key_configured ? badge("key set", "green") : badge("no key (optional)", "gray")}</div>
          <p class="muted small">Keys and contact emails come from environment variables (see <code>.env.example</code>) and are never stored in the database or shown here.</p></section>
        <form class="card" id="quotaForm"><h2>API quotas</h2><p class="muted small">Monthly request limits per provider (0 = unlimited). When “enforce” is on, searches stop at the limit and new ones are refused. Otherwise the limit is advisory.</p>
          ${Object.keys(q).map(k => `<div class="form-grid" style="align-items:end"><div class="field"><label for="q-${k}">${QLAB[k] || k} <span class="muted small">(${fmt.num(q[k].used)} used this month)</span></label><input id="q-${k}" data-q="${k}" type="number" min="0" value="${q[k].monthly_limit}"></div>
            <label class="check"><input type="checkbox" data-qe="${k}" ${q[k].enforce ? "checked" : ""}> enforce</label></div>`).join("")}
          <div class="error-box" id="q-err" hidden role="alert"></div><button class="btn primary">Save quotas</button></form>
      </div>

      <form class="card" id="scoreForm"><h2>Opportunity score</h2><p class="muted small">${esc(sc.disclaimer)}</p>
        <div class="table-wrap"><table><thead><tr><th>Factor</th><th>On</th><th class="num">Weight (0–100)</th></tr></thead><tbody>${Object.entries(sc.factors).map(([k, f]) => `<tr><td>${esc(f.label)}<div class="muted small">${esc(f.help)}</div></td>
          <td><input type="checkbox" data-we="${k}" ${cfg.enabled[k] ? "checked" : ""} aria-label="Enable ${esc(f.label)}"></td><td class="num"><input type="number" data-w="${k}" min="0" max="100" value="${cfg.weights[k]}" style="width:80px" aria-label="Weight for ${esc(f.label)}"></td></tr>`).join("")}</tbody></table></div>
        <div class="form-grid" style="margin-top:10px"><div class="field"><label for="sc-hi">“High” threshold</label><input id="sc-hi" type="number" min="1" max="100" value="${cfg.thresholds.high}"></div>
          <div class="field"><label for="sc-me">“Medium” threshold</label><input id="sc-me" type="number" min="0" max="99" value="${cfg.thresholds.medium}"></div>
          <div class="field"><label for="sc-mc">Minimum data confidence (0–1)</label><input id="sc-mc" type="number" min="0" max="1" step="0.05" value="${cfg.min_confidence}"><span class="hint">Below this, a lead is labelled “needs more data” instead of being rated.</span></div></div>
        <div class="error-box" id="sc-err" hidden role="alert"></div><div class="actions"><button class="btn primary">Save &amp; recalculate all</button><button type="button" class="btn" id="scReset">Restore defaults</button></div></form>

      <section class="card"><h2>Pipeline stages</h2><p class="muted small">Rename, recolour, reorder or add stages. A pipeline needs at least one open, one “won” and one “lost” stage.</p>
        <div id="stageList"></div>
        <form id="stageAdd" class="row" style="margin-top:10px"><input id="st-name" placeholder="New stage name" aria-label="New stage name" maxlength="60" required>
          <select id="st-kind" aria-label="Stage type">${meta.stage_kinds.map(k => `<option>${k}</option>`).join("")}</select><button class="btn">Add</button></form></section>

      <section class="card"><h2>System &amp; maintenance</h2><dl class="kv"><dt>Version</dt><dd>${esc(s.version)}</dd><dt>Database</dt><dd>${esc(s.dialect)}<br><span class="mono small">${esc(s.database)}</span></dd></dl>
        <button class="btn" id="rescore">Recalculate all scores</button> <a class="btn" href="/export.csv">Export all leads</a></section>`;

    const err = (id, e) => { const el = $(id); el.textContent = e.message; el.hidden = false; };
    $("#defaultsForm").onsubmit = async e => {
      e.preventDefault(); $("#s-err").hidden = true;
      try { await api("/settings", { method: "PUT", body: { default_country: $("#s-country").value, default_website_filter: $("#s-wf").value, default_max_requests: Number($("#s-max").value), default_radius_m: $("#s-rad").value === "" ? null : Number($("#s-rad").value), default_per_page: Number($("#s-pp").value) } }); await getMeta(true); toast("Settings saved."); }
      catch (ex) { err("#s-err", ex); }
    };
    $("#quotaForm").onsubmit = async e => {
      e.preventDefault(); $("#q-err").hidden = true; const body = {};
      $$("[data-q]").forEach(i => body[i.dataset.q] = { monthly_limit: Number(i.value), enforce: $(`[data-qe="${i.dataset.q}"]`).checked });
      try { await api("/quotas", { method: "PUT", body }); await getMeta(true); toast("Quotas saved."); } catch (ex) { err("#q-err", ex); }
    };
    $("#scoreForm").onsubmit = async e => {
      e.preventDefault(); $("#sc-err").hidden = true; const weights = {}, enabled = {};
      $$("[data-w]").forEach(i => weights[i.dataset.w] = Number(i.value)); $$("[data-we]").forEach(i => enabled[i.dataset.we] = i.checked);
      try { const r = await api("/scoring", { method: "PUT", body: { weights, enabled, thresholds: { high: Number($("#sc-hi").value), medium: Number($("#sc-me").value) }, min_confidence: Number($("#sc-mc").value) } }); await getMeta(true); toast(`Saved. Recalculated ${r.rescored} lead(s).`); } catch (ex) { err("#sc-err", ex); }
    };
    $("#scReset").onclick = async () => { if (await confirmDialog("Restore default scoring?", "All weights and thresholds return to their defaults and every lead is rescored.", "Restore")) { try { await api("/scoring", { method: "PUT", body: { reset: true } }); toast("Defaults restored."); location.reload(); } catch (ex) { fail(ex); } } };
    $("#rescore").onclick = async () => { try { const r = await api("/maintenance/rescore", { method: "POST", body: {} }); toast(`Recalculated ${r.rescored} score(s).`); } catch (e) { fail(e); } };

    /* ---- stages ---- */
    let stages = stg.items;
    function paintStages() {
      $("#stageList").innerHTML = stages.map((x, i) => `<div class="row stage-row" style="margin-bottom:6px" data-sid="${x.id}">
        <button class="btn sm ghost" data-up="${x.id}" ${i === 0 ? "disabled" : ""} aria-label="Move ${esc(x.name)} up">↑</button><button class="btn sm ghost" data-down="${x.id}" ${i === stages.length - 1 ? "disabled" : ""} aria-label="Move ${esc(x.name)} down">↓</button>
        <input data-sname="${x.id}" value="${esc(x.name)}" aria-label="Stage name" style="flex:1" maxlength="60">
        <select data-scolor="${x.id}" aria-label="Colour for ${esc(x.name)}">${meta.stage_colors.map(c => `<option ${c === x.color ? "selected" : ""}>${c}</option>`).join("")}</select>
        <select data-skind="${x.id}" aria-label="Type for ${esc(x.name)}">${meta.stage_kinds.map(k => `<option ${k === x.kind ? "selected" : ""}>${k}</option>`).join("")}</select>
        <span class="muted small nowrap">${x.lead_count} lead${x.lead_count === 1 ? "" : "s"}</span><button class="btn sm danger" data-sdel="${x.id}">Delete</button></div>`).join("");
      const by = Object.fromEntries(stages.map(x => [x.id, x]));
      const save = async (id, body) => { try { await api(`/stages/${id}`, { method: "PATCH", body }); await refreshStages(); await getMeta(true); } catch (e) { fail(e); await refreshStages(); } };
      $$("[data-sname]").forEach(i => i.onchange = () => save(i.dataset.sname, { name: i.value }));
      $$("[data-scolor]").forEach(i => i.onchange = () => save(i.dataset.scolor, { color: i.value }));
      $$("[data-skind]").forEach(i => i.onchange = () => save(i.dataset.skind, { kind: i.value }));
      const move = async (id, d) => { const ids = stages.map(x => x.id), i = ids.indexOf(id); [ids[i], ids[i + d]] = [ids[i + d], ids[i]]; try { await api("/stages/order", { method: "PUT", body: { ids } }); await refreshStages(); await getMeta(true); } catch (e) { fail(e); } };
      $$("[data-up]").forEach(b => b.onclick = () => move(Number(b.dataset.up), -1)); $$("[data-down]").forEach(b => b.onclick = () => move(Number(b.dataset.down), 1));
      $$("[data-sdel]").forEach(b => b.onclick = async () => {
        const x = by[b.dataset.sdel]; let move_to = "";
        if (x.lead_count) {
          const others = stages.filter(o => o.id !== x.id);
          const choice = await new Promise(res => { promptForm("Delete stage", `<p>${x.lead_count} lead(s) are in “${esc(x.name)}”. Choose where to move them.</p><div class="field"><label for="mv">Move leads to</label><select id="mv" name="to">${others.map(o => `<option value="${o.key}">${esc(o.name)}</option>`).join("")}</select></div>`, async (f, close) => { close(); res(f.to); }, "Move and delete"); });
          if (!choice) return; move_to = choice;
        } else if (!await confirmDialog("Delete stage?", `“${x.name}” will be removed.`, "Delete", true)) return;
        try { await api(`/stages/${x.id}${move_to ? "?move_to=" + encodeURIComponent(move_to) : ""}`, { method: "DELETE" }); toast("Stage deleted."); await refreshStages(); await getMeta(true); } catch (e) { fail(e); }
      });
    }
    async function refreshStages() { stages = (await api("/stages")).items; paintStages(); }
    $("#stageAdd").onsubmit = async e => { e.preventDefault(); try { await api("/stages", { method: "POST", body: { name: $("#st-name").value, kind: $("#st-kind").value } }); $("#st-name").value = ""; await refreshStages(); await getMeta(true); } catch (er) { fail(er); } };
    paintStages();
    usersPanel();
  } catch (e) { root.innerHTML = `<div class="card">${errorBox(e.message)}</div>`; }

  /* Users & roles: only when sign-in is enabled and the viewer is an owner. */
  async function usersPanel() {
    let me;
    try { me = await api("/auth/me"); } catch (e) { return; }
    if (!me.auth_required || !me.user || me.user.role !== "owner") return;
    const sec = document.createElement("section"); sec.className = "card"; sec.innerHTML = '<h2>Users &amp; roles</h2><div id="usersBody">' + loading(2) + "</div>";
    root.appendChild(sec);
    const body = $("#usersBody", sec);
    const ROLE_HELP = "Owner: everything incl. settings and users. Member: work with leads, campaigns and searches. Viewer: read-only.";
    async function paint() {
      try {
        const { items } = await api("/users");
        body.innerHTML = `<p class="muted small">${esc(ROLE_HELP)}</p><div class="table-wrap"><table><thead><tr><th>User</th><th>Role</th><th>Status</th><th></th></tr></thead><tbody>${items.map(u => `<tr><td>${esc(u.name)}<div class="muted small">${esc(u.email)}</div></td>
          <td><select data-role="${u.id}" aria-label="Role for ${esc(u.email)}">${["owner", "member", "viewer"].map(r => `<option ${r === u.role ? "selected" : ""}>${r}</option>`).join("")}</select></td>
          <td>${u.is_active ? badge("active", "green") : badge("disabled", "slate")}</td>
          <td><button class="btn sm" data-toggle="${u.id}" data-active="${u.is_active ? 1 : 0}">${u.is_active ? "Disable" : "Enable"}</button></td></tr>`).join("")}</tbody></table></div>
          <button class="btn" id="addUser" style="margin-top:10px">Add user…</button>`;
        $$("[data-role]", body).forEach(el => el.onchange = async () => { try { await api("/users/" + el.dataset.role, { method: "PATCH", body: { role: el.value } }); toast("Role updated."); } catch (e) { fail(e); paint(); } });
        $$("[data-toggle]", body).forEach(b => b.onclick = async () => {
          const on = b.dataset.active === "1";
          if (on && !await confirmDialog("Disable this user?", "They will be signed out and unable to sign in until re-enabled.", "Disable", true)) return;
          try { await api("/users/" + b.dataset.toggle, { method: "PATCH", body: { is_active: !on } }); paint(); } catch (e) { fail(e); }
        });
        $("#addUser", body).onclick = () => promptForm("Add user",
          `<div class="field"><label for="nu-email">Email</label><input id="nu-email" name="email" type="email" required autocomplete="off"></div>
           <div class="field"><label for="nu-name">Name</label><input id="nu-name" name="name" maxlength="120"></div>
           <div class="field"><label for="nu-role">Role</label><select id="nu-role" name="role"><option>member</option><option>viewer</option><option>owner</option></select></div>
           <div class="field"><label for="nu-pw">Initial password</label><input id="nu-pw" name="password" type="password" minlength="12" required autocomplete="new-password"><span class="hint">At least 12 characters. Ask them to change it after first sign-in.</span></div>`,
          async (d, close) => { await api("/users", { method: "POST", body: d }); close(); toast("User added."); paint(); }, "Add user");
      } catch (e) { body.innerHTML = errorBox(e.message); }
    }
    paint();
  }
})();
