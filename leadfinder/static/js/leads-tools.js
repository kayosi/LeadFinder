"use strict";
/* Leads page extras: saved filters, CSV import, duplicate finder, Excel export link. */
(function () {
  const FIELDS = ["q", "status", "priority", "web_presence", "website_status", "campaign_id", "tag", "country", "city", "niche", "min_score", "sort"];
  const CHECKS = ["with_phone", "with_email"];
  const current = () => {
    const o = {};
    FIELDS.forEach(f => { const el = $("#f-" + f); if (el && el.value !== "" && el.value !== "all" && !(f === "min_score" && el.value === "0")) o[f] = el.value; });
    CHECKS.forEach(f => { const el = $("#f-" + f); if (el && el.checked) o[f] = "1"; });
    return o;
  };
  const sync = () => { const p = current(); const u = new URLSearchParams(p).toString(); $("#exportXlsxBtn").href = "/export.xlsx" + (u ? "?" + u : ""); };
  $("#filters").addEventListener("change", sync); $("#filters").addEventListener("input", sync); setTimeout(sync, 600);

  /* ---- saved filters ---- */
  let saved = [];
  async function loadSaved() {
    try { saved = (await api("/saved-filters")).items; } catch (e) { return; }
    $("#savedSel").innerHTML = '<option value="">Choose…</option>' + saved.map(f => `<option value="${f.id}">${esc(f.name)}</option>`).join("");
    $("#delFilter").hidden = true;
  }
  loadSaved();
  $("#savedSel").onchange = e => {
    const f = saved.find(x => String(x.id) === e.target.value);
    $("#delFilter").hidden = !f;
    if (f) location.href = "/leads?" + new URLSearchParams(f.query).toString();
  };
  $("#saveFilter").onclick = () => promptForm("Save current filters",
    `<div class="field"><label for="sf-name">Name</label><input id="sf-name" name="name" maxlength="80" required></div>
     <p class="muted small">Saves the filters and sort order currently selected (not the page or selection).</p>`,
    async (d, close) => { await api("/saved-filters", { method: "POST", body: { name: d.name, query: current() } }); close(); toast("Filter saved."); loadSaved(); }, "Save");
  $("#delFilter").onclick = async () => {
    const f = saved.find(x => String(x.id) === $("#savedSel").value); if (!f) return;
    if (!await confirmDialog("Delete saved filter?", `“${f.name}” will be removed. Your leads are not affected.`, "Delete", true)) return;
    try { await api("/saved-filters/" + f.id, { method: "DELETE" }); toast("Saved filter deleted."); loadSaved(); } catch (e) { fail(e); }
  };

  /* ---- import ---- */
  $("#importBtn").onclick = () => {
    const o = openOverlay(`<h2>Import leads from CSV</h2>
      <p class="muted small">Required column: <strong>name</strong>. Optional: industry, phone, email, website, address, city, region, country, notes, tags (separated by ; or ,), stage, priority.
      Contact details you import are stored as <em>user provided</em>. Nothing is saved until you confirm the preview.</p>
      <form novalidate>
        <div class="field"><label for="imp-file">CSV file</label><input id="imp-file" type="file" accept=".csv,text/csv,.txt" required></div>
        <div class="field"><label for="imp-dup">If a lead already exists</label><select id="imp-dup"><option value="skip">Skip it</option><option value="update">Fill its empty fields only</option></select></div>
        <div id="imp-out" aria-live="polite"></div>
        <div class="actions" style="justify-content:flex-end"><button type="button" class="btn" data-no>Close</button>
        <button class="btn" type="submit" id="imp-prev">Preview</button><button class="btn primary" type="button" id="imp-go" disabled>Import</button></div>
      </form>`, { label: "Import leads" });
    const out = $("#imp-out", o.el);
    $("[data-no]", o.el).onclick = o.close;
    const send = async dry => {
      const f = $("#imp-file", o.el).files[0];
      if (!f) throw new Error("Choose a CSV file first.");
      const fd = new FormData(); fd.append("file", f); fd.append("on_duplicate", $("#imp-dup", o.el).value); fd.append("dry_run", dry ? "true" : "false");
      const res = await fetch("/api/leads/import", { method: "POST", headers: { "X-Requested-With": "LeadFinder" }, body: fd });
      if (res.status === 401) { location.href = "/login?next=/leads"; return null; }
      let d = null; try { d = await res.json(); } catch { /* ignore */ }
      if (!res.ok) throw new Error((d && d.error && d.error.message) || `Import failed (${res.status})`);
      return d;
    };
    const show = d => {
      const c = d.counts;
      const probs = d.problems.map(p => `<tr><td>${p.row}</td><td>${esc(p.name || "—")}</td><td>${badge(p.action === "invalid" ? "error" : p.action, p.action === "invalid" ? "red" : "amber")}</td><td>${esc((p.errors && p.errors.length ? p.errors.join("; ") : p.reason) || (p.warnings || []).join("; "))}</td></tr>`).join("");
      out.innerHTML = `<p><strong>${c.new}</strong> new · <strong>${c.duplicate}</strong> duplicates · <strong>${c.invalid}</strong> with errors (of ${d.total} rows)</p>
        ${d.unmapped_columns && d.unmapped_columns.length ? `<p class="muted small">Ignored columns: ${esc(d.unmapped_columns.join(", "))}</p>` : ""}
        ${probs ? `<div class="table-wrap" style="max-height:220px;overflow:auto"><table><thead><tr><th>Row</th><th>Name</th><th>Result</th><th>Reason</th></tr></thead><tbody>${probs}</tbody></table></div>${d.truncated ? '<p class="muted small">Only the first 200 problems are shown; download the report for all.</p>' : ""}` : ""}
        ${d.error_report ? '<p><a href="#" id="imp-dl">Download error report (CSV)</a></p>' : ""}`;
      const dl = $("#imp-dl", o.el);
      if (dl) dl.onclick = e => { e.preventDefault(); const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([d.error_report], { type: "text/csv" })); a.download = "import-report.csv"; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000); };
    };
    $("form", o.el).onsubmit = async e => {
      e.preventDefault(); out.innerHTML = loading(2); $("#imp-go", o.el).disabled = true;
      try { const d = await send(true); if (!d) return; show(d); $("#imp-go", o.el).disabled = !(d.counts.new || (d.counts.duplicate && $("#imp-dup", o.el).value === "update")); }
      catch (ex) { out.innerHTML = errorBox(ex.message); }
    };
    $("#imp-go", o.el).onclick = async () => {
      out.innerHTML = loading(2); $("#imp-go", o.el).disabled = true;
      try { const d = await send(false); if (!d) return; show(d); const r = d.result;
        out.insertAdjacentHTML("afterbegin", `<div class="notice">Imported: ${r.created} created, ${r.updated} updated, ${r.skipped} skipped, ${r.failed} not imported.</div>`);
        toast(`Import finished: ${r.created} created.`); setTimeout(() => location.reload(), 2500); }
      catch (ex) { out.innerHTML = errorBox(ex.message); }
    };
  };

  /* ---- duplicates ---- */
  $("#dupBtn").onclick = async () => {
    const o = openOverlay(`<h2>Possible duplicates</h2><div id="dup-out">${loading(3)}</div><div class="actions" style="justify-content:flex-end"><button class="btn" data-no>Close</button></div>`, { label: "Possible duplicates" });
    $("[data-no]", o.el).onclick = o.close;
    const render = async () => {
      const out = $("#dup-out", o.el);
      try {
        const { groups } = await api("/leads/duplicates");
        if (!groups.length) { out.innerHTML = empty("No duplicates found", "Leads sharing a phone, email, website or the same name in the same city appear here."); return; }
        out.innerHTML = `<p class="muted small">Matches are suggestions only. Merging moves contacts, interactions, follow-ups, audits, campaigns and tags onto the lead you keep, and cannot be undone.</p>` +
          groups.map((g, gi) => `<fieldset class="card" style="margin:8px 0"><legend class="small muted">${esc(g.reasons.join(", "))}</legend>
            ${g.leads.map((l, i) => `<label class="check" style="display:block"><input type="radio" name="keep${gi}" value="${l.id}" ${i === 0 ? "checked" : ""}> Keep <strong>${esc(l.name)}</strong> <span class="muted small">${esc([l.city, l.status_name || l.status].filter(Boolean).join(" · "))}</span></label>`).join("")}
            <button class="btn sm" data-merge="${gi}">Merge group into the selected lead</button></fieldset>`).join("");
        $$("[data-merge]", out).forEach(b => b.onclick = async () => {
          const g = groups[Number(b.dataset.merge)];
          const keep = Number($(`input[name=keep${b.dataset.merge}]:checked`, out).value);
          if (!await confirmDialog("Merge these leads?", `${g.leads.length - 1} lead(s) will be merged into the one you selected. This cannot be undone.`, "Merge", true)) return;
          try { await api("/leads/merge", { method: "POST", body: { keep_id: keep, merge_ids: g.leads.map(l => l.id).filter(i => i !== keep) } }); toast("Leads merged."); render(); } catch (e) { fail(e); }
        });
      } catch (e) { out.innerHTML = errorBox(e.message); }
    };
    render();
  };
})();
