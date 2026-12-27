"use strict";
(function () {
  let page = 1, busy = false, filled = false;
  async function load() {
    $("#auditArea").innerHTML = `<div style="padding:16px">${loading(5)}</div>`;
    try {
      const cls = $("#a-cls").value;
      const d = await api("/audits", { params: { page, per_page: 25, classification: cls } });
      if (!filled) { $("#a-cls").insertAdjacentHTML("beforeend", Object.entries(d.labels).filter(([k]) => k !== "not_audited" && k !== "no_website").map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join("")); filled = true; }
      $("#presence").innerHTML = Object.entries(d.labels).map(([k, l]) => `<div class="card kpi"><div class="label">${esc(l)}</div><div class="value">${fmt.num(d.presence[k] || 0)}</div><div class="sub">leads (latest result)</div></div>`).join("");
      $("#runUnaudited").textContent = d.unaudited ? `Audit ${Math.min(d.unaudited, 50)} unaudited site${d.unaudited === 1 ? "" : "s"}` : "Audit unaudited sites";
      $("#runUnaudited").disabled = busy || !d.unaudited;
      if (!d.items.length) {
        $("#auditArea").innerHTML = empty("No audits here", d.unaudited ? "Audit the websites you've found to see which need work." : "Audits apply to leads that have a website of their own. Find leads first.", d.unaudited ? "" : '<a class="btn primary" href="/find">Find leads</a>');
        $("#pager").innerHTML = ""; return;
      }
      $("#auditArea").innerHTML = `<div class="table-wrap"><table><thead><tr><th>Business</th><th>Website</th><th>Result</th><th class="num">Quality</th><th>Details</th><th>Audited</th></tr></thead><tbody>${d.items.map(a => `<tr>
        <td>${a.lead_id ? `<a href="/leads?open=${a.lead_id}">${esc(a.business_name)}</a>` : esc(a.business_name)}</td>
        <td class="small"><a href="${esc(safeUrl(a.url))}" target="_blank" rel="noopener noreferrer">${esc(a.url.replace(/^https?:\/\//, "").slice(0, 40))}</a></td>
        <td>${badge(a.classification_label || "—", PRESENCE_COLOR[a.classification] || "slate")}</td>
        <td class="num">${a.quality_score == null ? '<span class="muted">—</span>' : `<span class="score b-${a.quality_score >= 80 ? "green" : a.quality_score >= 50 ? "amber" : "red"}">${a.quality_score}</span>`}</td>
        <td class="small">${a.error ? esc(a.error) : `HTTP ${a.status_code ?? "—"} · ${a.response_ms ?? "—"} ms${a.issues.length ? `<details><summary>${a.issues.length} issue${a.issues.length === 1 ? "" : "s"}</summary><ul>${a.issues.map(i => `<li>${esc(i)}</li>`).join("")}</ul></details>` : " · no issues"}`}</td>
        <td class="small muted">${fmt.dt(a.created_at)}</td></tr>`).join("")}</tbody></table></div>`;
      pager($("#pager"), d, p => { page = p; load(); });
    } catch (e) { $("#auditArea").innerHTML = `<div style="padding:16px">${errorBox(e.message)}</div>`; }
  }
  function track(id) {
    busy = true; $("#runUnaudited").disabled = true; $("#jobBox").hidden = false;
    pollJob(id, j => {
      const pct = j.total ? Math.round(100 * j.done / j.total) : 0, active = ["queued", "running"].includes(j.status);
      $("#jobBox").innerHTML = `${badge(j.status, j.status === "completed" ? "green" : j.status === "failed" ? "red" : "blue")} ${esc(j.message)}
        <div class="progress" style="margin-top:8px" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><div style="width:${pct}%"></div></div>${active ? '<p><button class="btn sm" id="cancelAudit">Cancel</button></p>' : ""}`;
      const c = $("#cancelAudit"); if (c) c.onclick = () => api(`/jobs/${j.id}/cancel`, { method: "POST", body: {} }).catch(fail);
      if (!active) { busy = false; page = 1; load(); }
    });
  }
  $("#runUnaudited").onclick = async () => { try { const r = await api("/audits/run", { method: "POST", body: { scope: "unaudited", limit: 50, psi: $("#a-psi").checked } }); track(r.job_id); } catch (e) { fail(e); } };
  $("#a-cls").onchange = () => { page = 1; load(); };
  getMeta().then(m => { if (!m.pagespeed_key_configured) { $("#a-psi").disabled = true; $("#a-psi").parentElement.title = "Set PAGESPEED_API_KEY to enable"; } });
  api("/jobs", { params: { kind: "audit" } }).then(r => { if (r.items.length) track(r.items[0].id); }).catch(() => {});
  load();
})();
