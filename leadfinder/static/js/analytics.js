"use strict";
(async function () {
  const root = $("#anArea");
  const iso = d => d.toISOString().slice(0, 10), today = new Date();
  const ago = n => { const d = new Date(); d.setDate(d.getDate() - n); return d; };
  const q = new URLSearchParams(location.search);
  $("#from").value = q.get("from") || ""; $("#to").value = q.get("to") || "";
  $("#preset").value = q.get("preset") || ($("#from").value || $("#to").value ? "custom" : "all");
  $("#preset").onchange = e => {
    const v = e.target.value; if (v === "custom") return;
    $("#from").value = v === "all" ? "" : v === "ytd" ? `${today.getFullYear()}-01-01` : iso(ago(Number(v)));
    $("#to").value = v === "all" ? "" : iso(today);
  };
  $("#from").oninput = $("#to").oninput = () => { $("#preset").value = "custom"; };
  $("#rangeForm").onsubmit = e => { e.preventDefault(); load(); };
  $("#printBtn").onclick = () => window.print();

  const pct = v => v == null ? "—" : v + "%";
  const kpi = (label, value, sub) => `<div class="card kpi"><div class="label">${esc(label)}</div><div class="value">${value}</div>${sub ? `<div class="sub">${esc(sub)}</div>` : ""}</div>`;
  const card = (title, inner, note, wide) => `<section class="card" ${wide ? 'style="grid-column:1/-1"' : ""}><h2>${esc(title)}</h2>${inner}${note ? `<p class="muted small">${esc(note)}</p>` : ""}</section>`;
  const none = msg => `<p class="muted">${esc(msg || "No data in this period.")}</p>`;
  const bars = items => items.length && items.some(i => i.count) ? barList(items) : none();
  const cols = (items, v = "count", l = "label") => {
    if (!items.length || !items.some(i => i[v])) return none();
    const max = Math.max(...items.map(i => i[v]), 1);
    return `<div class="cols" role="img" aria-label="Column chart">${items.map(i => `<div class="col" title="${esc(i[l])}: ${i[v]}"><div class="b" style="height:${(100 * i[v] / max).toFixed(1)}%"></div><span>${esc(String(i[l]).slice(-5))}</span></div>`).join("")}</div>`;
  };

  async function load() {
    root.innerHTML = `<div class="card">${loading(6)}</div>`;
    const from = $("#from").value, to = $("#to").value;
    try {
      const d = await api("/analytics", { params: { from, to } });
      history.replaceState(null, "", "?" + new URLSearchParams({ ...(from && { from }), ...(to && { to }), preset: $("#preset").value }));
      $("#rangeNote").textContent = from || to ? `Showing ${from || "the beginning"} to ${to || "today"}` : "Showing all time";
      const t = d.totals, f = d.followups;
      if (!t.saved_leads && !t.businesses_discovered && !f.due && !d.recent_activity.length) {
        root.innerHTML = `<div class="card">${empty("No data for this period", from || to ? "Try a wider date range." : "Analytics appear once you have discovered leads.", from || to ? "" : '<a class="btn primary" href="/find">Find leads</a>')}</div>`; return;
      }
      root.innerHTML = `<div class="grid kpis">
        ${kpi("Businesses discovered", fmt.num(t.businesses_discovered), "first seen in period")}${kpi("Saved leads", fmt.num(t.saved_leads), "created in period")}
        ${kpi("Qualified", fmt.num(t.qualified), "currently in stage")}${kpi("Contacted", fmt.num(t.contacted), "currently in stage")}${kpi("Interested", fmt.num(t.interested), "currently in stage")}
        ${kpi("Won", fmt.num(t.won))}${kpi("Lost", fmt.num(t.lost))}
        ${kpi("Conversion rate", pct(t.conversion_rate), "won ÷ saved leads")}${kpi("Win rate", pct(t.win_rate), "won ÷ (won + lost)")}${kpi("Average score", d.average_score ?? "—", `${fmt.num(d.unscored)} unscored`)}</div>
      <div class="grid cols-2" style="margin-top:16px">
        ${card("Pipeline", d.stages.some(s => s.count) ? barList(d.stages.map(s => ({ label: s.label, count: s.count }))) : none(), "Leads currently in each stage (leads saved in this period).")}
        ${card("Progress through the pipeline", d.stages.some(s => s.reached) ? barList(d.stages.filter(s => s.reached != null).map(s => ({ label: `${s.label} or later`, count: s.reached }))) : none(), "Cumulative: leads that reached each stage or went further. Lost leads are excluded.")}
        ${card("Leads by industry", bars(d.by_industry))}${card("Leads by location", bars(d.by_location))}
        ${card("Website opportunity", bars(d.by_web_presence), "From real website audits and listing data. “Not yet audited” means unknown, not poor.")}
        ${card("Opportunity rating", bars(d.by_opportunity), "Estimates fit for web-presence services; it does not predict purchases.")}
        ${card("Lead score distribution", cols(d.score_distribution))}
        ${card("Data confidence", bars(d.by_confidence))}
        ${card("Leads saved over time", cols(d.leads_per_day))}
        ${card("Follow-up completion", f.due ? `<div class="progress" role="progressbar" aria-label="Follow-up completion" aria-valuenow="${f.completion_rate}" aria-valuemin="0" aria-valuemax="100"><div style="width:${f.completion_rate}%"></div></div>
          <p><strong>${f.completed}</strong> of <strong>${f.due}</strong> follow-ups due in this period are done (${pct(f.completion_rate)}).</p>
          <p class="muted small">${f.completed_on_time} completed on time (${pct(f.on_time_rate)}) · ${f.open} still open · ${f.overdue_open} overdue</p>` : none("No follow-ups were due in this period."))}
        ${card("Recent activity", d.recent_activity.length ? `<ul class="contact-list">${d.recent_activity.map(a => `<li><strong>${esc(a.type.replace("_", " "))}</strong>${a.outcome ? " · " + esc(a.outcome.replace("_", " ")) : ""} — <a href="/leads?open=${a.lead_id}">${esc(a.lead_name)}</a>
          <div class="small">${esc(a.body)}</div><div class="muted small">${fmt.dt(a.created_at)}</div></li>`).join("")}</ul>` : none("No interactions were recorded in this period."))}
        ${card("Campaign performance", d.campaigns.length ? `<div class="table-wrap"><table><thead><tr><th>Campaign</th><th class="num">Leads</th><th class="num">Contacted</th><th class="num">Responded</th><th class="num">Converted</th><th class="num">Conv.</th></tr></thead><tbody>${d.campaigns.map(c => `<tr><td><a href="/campaigns?open=${c.id}">${esc(c.name)}</a></td><td class="num">${c.leads}</td><td class="num">${c.contacted}</td><td class="num">${c.responded}</td><td class="num">${c.converted}</td><td class="num">${pct(c.conversion_rate)}</td></tr>`).join("")}</tbody></table></div>` : none("No campaigns yet."), "Campaign totals are all-time; they are not limited by the date range.", true)}
        ${card("API usage this month", Object.entries(d.quotas).map(([k, qv]) => `<p>${esc(k.replace("_", " "))}: <strong>${fmt.num(qv.used)}</strong>${qv.monthly_limit ? ` of ${fmt.num(qv.monthly_limit)}${qv.enforce ? " (enforced)" : ""}` : " (no limit)"}</p>`).join(""))}
      </div>`;
    } catch (e) { root.innerHTML = errorBox(e.message); }
  }
  load();
})();
