"use strict";
(async function () {
  const root = $("#ov");
  try {
    const d = await api("/overview");
    if (!d.total_leads) {
      root.innerHTML = `<div class="card">${empty("No leads yet", "Run your first search to start building a pipeline.", '<a class="btn primary" href="/find">Find leads</a>')}</div>`;
      return;
    }
    const kpi = (label, value, sub = "") => `<div class="card kpi"><div class="label">${label}</div><div class="value">${value}</div><div class="sub">${sub}</div></div>`;
    root.innerHTML = `
      <div class="grid kpis">
        ${kpi("Total leads", fmt.num(d.total_leads), `${fmt.num(d.new_this_week)} added in the last 7 days`)}
        ${kpi("High-opportunity leads", fmt.num(d.hot_leads), "Above your “high” threshold")}
        ${kpi("No website", fmt.num(d.by_website_status.no_website || 0), `${fmt.num(d.by_website_status.social_only || 0)} social-only · ${fmt.num(d.unaudited_sites)} sites not audited`)}
        ${kpi("Open follow-ups", fmt.num(d.open_tasks), d.overdue_tasks ? `<span style="color:var(--red)">${d.overdue_tasks} overdue</span>` : "Nothing overdue")}
        ${kpi("Won", fmt.num(d.won), `${d.conversion_rate}% of contacted leads`)}
      </div>
      <div class="grid cols-2" style="margin-top:16px">
        <section class="card"><h2>Pipeline</h2>${barList(d.stages.map(x => ({ label: x.name, count: x.lead_count })))}<p class="small"><a href="/leads">Open pipeline in All Leads →</a></p></section>
        <section class="card"><h2>Follow-ups due</h2>${d.due_tasks.length ? `<div class="timeline">${d.due_tasks.map(t =>
          `<div class="tl"><strong>${esc(t.title)}</strong><br><span class="muted small"><a href="/leads?open=${t.lead_id}">${esc(t.lead_name)}</a> · ${fmt.dt(t.due_at)}${t.overdue ? " · " + badge("overdue", "red") : ""}</span></div>`).join("")}</div>
          <p><a href="/followups">All follow-ups →</a></p>` : '<p class="muted">Nothing due today.</p>'}</section>
        <section class="card flush"><div style="padding:16px 16px 0"><h2>Best new opportunities</h2></div>${d.top_leads.length ? `<div class="table-wrap"><table>
          <thead><tr><th>Business</th><th>Website</th><th class="num">Score</th></tr></thead><tbody>${d.top_leads.map(l =>
          `<tr><td><a href="/leads?open=${l.id}">${esc(l.name)}</a><div class="muted small">${esc(l.city || l.area || "")}</div></td><td>${webBadge(l.website_status)}</td><td class="num">${scoreBadge(l.score, l.opportunity_category)}</td></tr>`).join("")}</tbody></table></div>`
          : '<p class="muted" style="padding:0 16px 16px">No new leads waiting.</p>'}</section>
        <section class="card flush"><div style="padding:16px 16px 0"><h2>Recent searches</h2></div>${d.recent_searches.length ? `<div class="table-wrap"><table>
          <thead><tr><th>Search</th><th>Status</th><th class="num">New</th></tr></thead><tbody>${d.recent_searches.map(s =>
          `<tr><td>${esc(s.query_text)}<div class="muted small">${fmt.dt(s.created_at)}</div></td><td>${badge(s.status.replace("_", " "), s.status === "completed" ? "green" : s.status === "failed" ? "red" : "amber")}</td><td class="num">${s.new_businesses}</td></tr>`).join("")}</tbody></table></div>`
          : '<p class="muted" style="padding:0 16px 16px">No searches yet.</p>'}</section>
      </div>`;
  } catch (e) { root.innerHTML = errorBox(e.message); }
})();
