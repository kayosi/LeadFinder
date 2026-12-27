"use strict";
(async function () {
  const VIEWS = [["open", "Open"], ["reminders", "Reminders"], ["overdue", "Overdue"], ["today", "Due today"], ["upcoming", "Upcoming"], ["completed", "Completed"]];
  const meta = await getMeta(true).catch(fail);
  let view = new URLSearchParams(location.search).get("view");
  if (!VIEWS.some(v => v[0] === view)) view = "open";
  $("#tf-pri").insertAdjacentHTML("beforeend", meta.priorities.map(p => `<option>${p}</option>`).join(""));
  $("#tf-camp").insertAdjacentHTML("beforeend", meta.campaigns.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join(""));
  const EMPTY = { open: "You're all caught up. Add a follow-up from a lead or here.", reminders: "No reminders are due right now.", overdue: "Nothing is overdue.", today: "Nothing due today.", upcoming: "Nothing scheduled.", completed: "Nothing completed yet." };

  function tabs(counts) {
    $("#viewTabs").innerHTML = VIEWS.map(([k, l]) => `<button role="tab" data-view="${k}" aria-selected="${k === view}">${l}${counts && counts[k] ? ` <span class="badge b-${k === "overdue" ? "red" : "slate"}">${counts[k]}</span>` : ""}</button>`).join("");
    $$("#viewTabs [data-view]").forEach(b => b.onclick = () => { view = b.dataset.view; history.replaceState(null, "", "?view=" + view); load(); });
  }
  async function load() {
    $("#taskArea").innerHTML = `<div style="padding:16px">${loading(4)}</div>`;
    try {
      const d = await api("/tasks", { params: { view, priority: $("#tf-pri").value, campaign_id: $("#tf-camp").value } });
      tabs(d.counts);
      if (!d.items.length) { $("#taskArea").innerHTML = empty("Nothing here", EMPTY[view]); return; }
      $("#taskArea").innerHTML = `<div class="table-wrap"><table><thead><tr><th>Follow-up</th><th>Lead</th><th>Due</th><th></th></tr></thead><tbody>${d.items.map(t => `<tr>
        <td ${t.completed_at ? 'style="text-decoration:line-through"' : ""}><strong>${esc(t.title)}</strong> ${priorityBadge(t.priority)}${t.notes ? `<div class="small muted">${esc(t.notes)}</div>` : ""}${t.completion_note ? `<div class="small muted">Done: ${esc(t.completion_note)}</div>` : ""}${t.campaign_name ? `<div class="small"><a href="/campaigns?open=${t.campaign_id}">${esc(t.campaign_name)}</a></div>` : ""}</td>
        <td><a href="/leads?open=${t.lead_id}">${esc(t.lead_name)}</a></td>
        <td class="nowrap">${t.completed_at ? "Completed " + fmt.dt(t.completed_at) : fmt.dt(t.due_at)} ${t.overdue && !t.completed_at ? badge("overdue", "red") : ""}${t.remind_at && !t.completed_at ? `<div class="small muted">Remind ${fmt.dt(t.remind_at)}</div>` : ""}</td>
        <td class="actions">${t.completed_at ? `<button class="btn sm" data-reopen="${t.id}">Reopen</button>` : `<button class="btn sm primary" data-done="${t.id}">Mark done…</button>
          ${t.reminder_due ? `<button class="btn sm" data-snooze="${t.id}">Snooze 1 day</button><button class="btn sm" data-dismiss="${t.id}">Dismiss reminder</button>` : ""}<button class="btn sm" data-edit="${t.id}">Edit</button>`}
          <button class="btn sm danger" data-del="${t.id}">Delete</button></td></tr>`).join("")}</tbody></table></div>`;
      const by = Object.fromEntries(d.items.map(t => [t.id, t]));
      const patch = (id, body) => api(`/tasks/${id}`, { method: "PATCH", body }).then(load).catch(fail);
      $$("[data-done]").forEach(b => b.onclick = () => LF.completeForm(Number(b.dataset.done), load));
      $$("[data-reopen]").forEach(b => b.onclick = () => patch(b.dataset.reopen, { completed: false }));
      $$("[data-snooze]").forEach(b => b.onclick = () => patch(b.dataset.snooze, { snooze_hours: 24 }));
      $$("[data-dismiss]").forEach(b => b.onclick = () => patch(b.dataset.dismiss, { dismiss_reminder: true }));
      $$("[data-edit]").forEach(b => b.onclick = () => { const t = by[b.dataset.edit]; api(`/leads/${t.lead_id}`).then(l => LF.taskForm(l, t, load)).catch(fail); });
      $$("[data-del]").forEach(b => b.onclick = async () => { if (await confirmDialog("Delete follow-up?", "This cannot be undone.", "Delete", true)) api(`/tasks/${b.dataset.del}`, { method: "DELETE" }).then(load).catch(fail); });
    } catch (e) { $("#taskArea").innerHTML = `<div style="padding:16px">${errorBox(e.message)}</div>`; }
  }
  $("#tf-pri").onchange = $("#tf-camp").onchange = load;
  $("#newTask").onclick = async () => {
    try {
      const leads = (await api("/leads", { params: { per_page: 200, sort: "name", dir: "asc" } })).items;
      if (!leads.length) return toast("Add some leads first.", true);
      LF.taskForm(null, null, load, { leads });
    } catch (e) { fail(e); }
  };
  tabs(); load();
})();
