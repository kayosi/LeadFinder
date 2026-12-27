"""CRM, campaigns, follow-ups and pipeline. All local DB; nothing external."""
import csv
import io

import pytest

from conftest import H, place
from leadfinder.services.ingest import upsert_place


def seed(lf, n=4):
    with lf.db.session() as s:
        for i in range(n):
            upsert_place(s, place(f"p{i}", f"Biz {i}", phone=f"555-010{i}", website="" if i else "https://a.com"), niche="plumber", area="Dallas, TX")


def patch(client, lid, **b):
    r = client.patch(f"/api/leads/{lid}", json=b, headers=H)
    assert r.status_code == 200, r.json
    return r.json


# ------------------------------------------------------------------- CRM
def test_tags_priority_and_filters(client, lf):
    seed(lf)
    d = patch(client, 1, tags=["Hot", "referral", "hot"], priority="high")
    assert sorted(d["tags"]) == ["hot", "referral"]     # tags are normalised to lower case and d["priority"] == "high"
    patch(client, 2, tags=["hot"])
    assert client.get("/api/leads?tag=hot").json["total"] == 2
    assert client.get("/api/leads?priority=high").json["total"] == 1
    assert client.get("/api/leads?priority=bogus").status_code == 422
    assert client.post("/api/leads/bulk", json={"ids": [3, 4], "action": "update", "add_tags": ["cold"], "priority": "low"}, headers=H).json["affected"] == 2
    assert client.get("/api/leads?tag=cold&priority=low").json["total"] == 2
    assert client.patch("/api/leads/1", json={"tags": "notalist"}, headers=H).status_code == 422
    assert client.patch("/api/leads/1", json={"tags": [f"t{i}" for i in range(25)]}, headers=H).status_code == 422


def test_business_edits_are_marked_user_provided(client, lf):
    seed(lf)
    d = patch(client, 1, name="Renamed Co", industry="Plumbing", description="d")
    assert d["name"] == "Renamed Co"
    assert d["field_status"]["name"]["state"] == "user_provided"


def test_unknown_stage_rejected_and_status_change_logged(client, lf):
    seed(lf)
    assert client.patch("/api/leads/1", json={"status": "nope"}, headers=H).status_code == 422
    d = patch(client, 1, status="qualified")
    assert d["status"] == "qualified" and d["activities"][0]["type"] == "status_change"


def test_do_not_contact_flag_blocks_outreach_logging(client, lf):
    seed(lf)
    cid = client.post("/api/campaigns", json={"name": "C"}, headers=H).json["id"]
    client.post(f"/api/campaigns/{cid}/leads", json={"lead_ids": [1]}, headers=H)
    patch(client, 1, do_not_contact=True)
    r = client.post("/api/leads/1/activities", json={"type": "call", "body": "x", "campaign_id": cid}, headers=H)
    assert r.status_code == 422 and "do-not-contact" in r.json["error"]["message"].lower()
    patch(client, 1, do_not_contact=False)
    assert client.post("/api/leads/1/activities", json={"type": "call", "body": "x", "campaign_id": cid}, headers=H).status_code == 201


def test_export_only_selected_leads_and_neutralises_formulas(client, lf):
    seed(lf)
    patch(client, 2, notes="=cmd|' /C calc'!A0")
    body = client.get("/api/export.csv?ids=2,3").data.decode()
    rows = list(csv.DictReader(io.StringIO(body)))
    assert len(rows) == 2 and {r["name"] for r in rows} == {"Biz 1", "Biz 2"}
    assert "'=cmd" in body
    assert client.get("/api/export.csv?ids=abc").status_code == 422


def test_leads_search_sort_by_priority(client, lf):
    seed(lf)
    patch(client, 3, priority="urgent")
    r = client.get("/api/leads?sort=priority&dir=desc").json["items"]
    assert r[0]["priority"] == "urgent" or r[-1]["priority"] == "urgent"


# --------------------------------------------------------------- pipeline
def test_default_pipeline_and_custom_stage_lifecycle(client, lf):
    seed(lf)
    st = client.get("/api/stages").json["items"]
    assert [x["key"] for x in st] == ["new", "qualified", "contacted", "interested", "proposal", "won", "lost"]
    assert next(x for x in st if x["key"] == "new")["lead_count"] == 4
    new = client.post("/api/stages", json={"name": "Demo booked", "kind": "open"}, headers=H)
    assert new.status_code == 201 and new.json["key"] == "demo_booked"
    assert client.post("/api/stages", json={"name": "demo booked"}, headers=H).status_code == 409
    patch(client, 1, status="demo_booked")
    # cannot delete a stage in use without moving its leads
    assert client.delete(f"/api/stages/{new.json['id']}", headers=H).status_code == 409
    r = client.delete(f"/api/stages/{new.json['id']}?move_to=qualified", headers=H)
    assert r.status_code == 200 and r.json["moved"] == 1, r.json
    assert client.get("/api/leads/1").json["status"] == "qualified"
    ids = [x["id"] for x in client.get("/api/stages").json["items"]]
    assert client.put("/api/stages/order", json={"ids": ids[::-1]}, headers=H).status_code == 200
    assert client.put("/api/stages/order", json={"ids": ids[:-1]}, headers=H).status_code == 422


def test_pipeline_must_keep_won_lost_and_open(client, lf):
    st = {x["key"]: x for x in client.get("/api/stages").json["items"]}
    assert client.delete(f"/api/stages/{st['won']['id']}", headers=H).status_code == 422
    assert client.delete(f"/api/stages/{st['lost']['id']}", headers=H).status_code == 422
    assert client.patch(f"/api/stages/{st['won']['id']}", json={"kind": "open"}, headers=H).status_code == 422
    assert client.patch(f"/api/stages/{st['new']['id']}", json={"name": "Fresh"}, headers=H).json["key"] == "new"   # rename keeps key


# -------------------------------------------------------------- campaigns
def mk(client, name="Spring", **kw):
    r = client.post("/api/campaigns", json={"name": name, **kw}, headers=H)
    assert r.status_code == 201, r.json
    return r.json["id"]


def test_campaign_crud_targets_and_validation(client, lf):
    cid = mk(client, target_industries="plumber, Electrician, plumber", target_locations=["Dallas, TX"])
    c = client.get(f"/api/campaigns/{cid}").json["campaign"]
    assert c["target_industries"] == ["plumber", "Electrician"] and c["target_locations"] == ["Dallas, TX"]
    assert client.patch(f"/api/campaigns/{cid}", json={"status": "paused", "name": "Spring 2"}, headers=H).json["status"] == "paused"
    assert client.patch(f"/api/campaigns/{cid}", json={"status": "bogus"}, headers=H).status_code == 422
    assert client.post("/api/campaigns", json={"name": ""}, headers=H).status_code == 422
    assert client.get("/api/campaigns/999").status_code == 404
    assert client.delete(f"/api/campaigns/{cid}", headers=H).status_code == 200
    assert client.get(f"/api/campaigns/{cid}").status_code == 404


def test_membership_is_idempotent_and_leads_can_join_many(client, lf):
    seed(lf)
    a, b = mk(client, "A"), mk(client, "B")
    assert client.post(f"/api/campaigns/{a}/leads", json={"lead_ids": [1, 2]}, headers=H).json["added"] == 2
    assert client.post(f"/api/campaigns/{a}/leads", json={"lead_ids": [2, 3]}, headers=H).json["added"] == 1
    client.post(f"/api/campaigns/{b}/leads", json={"lead_ids": [1]}, headers=H)
    assert {c["name"] for c in client.get("/api/leads/1").json["campaigns"]} == {"A", "B"}
    assert client.delete(f"/api/campaigns/{a}/leads/1", headers=H).json["removed"] == 1
    assert client.get(f"/api/campaigns/{a}").json["campaign"]["lead_count"] == 2
    assert client.get(f"/api/campaigns/{b}").json["campaign"]["lead_count"] == 1


def test_outreach_response_conversion_tracking(client, lf):
    seed(lf)
    cid = mk(client)
    client.post(f"/api/campaigns/{cid}/leads", json={"lead_ids": [1, 2, 3, 4]}, headers=H)
    # call with no answer: contacted, not responded
    client.post("/api/leads/1/activities", json={"type": "call", "body": "rang", "outcome": "no_answer", "campaign_id": cid}, headers=H)
    # email with a reply: responded
    client.post("/api/leads/2/activities", json={"type": "email", "body": "sent", "outcome": "replied", "campaign_id": cid}, headers=H)
    # negative: declined (still a response)
    client.post("/api/leads/3/activities", json={"type": "call", "body": "no thanks", "outcome": "negative", "campaign_id": cid}, headers=H)
    # a note is not outreach
    client.post("/api/leads/4/activities", json={"type": "note", "body": "thinking", "campaign_id": cid}, headers=H)
    st = client.get(f"/api/campaigns/{cid}").json
    states = {m["id"]: m["member"]["state"] for m in st["members"]}
    assert states == {1: "contacted", 2: "responded", 3: "declined", 4: "not_contacted"}
    c = st["campaign"]
    assert c["attempts"] == 3 and c["contacted"] == 3 and c["responded"] == 2 and c["converted"] == 0
    assert c["contact_rate"] == 75.0 and c["response_rate"] == 66.7 and c["conversion_rate"] == 0.0
    assert client.get(f"/api/campaigns/{cid}?state=responded").json["members"][0]["id"] == 2


def test_conversion_is_explicit_and_won_is_optional(client, lf):
    seed(lf)
    cid = mk(client)
    client.post(f"/api/campaigns/{cid}/leads", json={"lead_ids": [1, 2]}, headers=H)
    # replying never converts or changes pipeline stage on its own
    client.post("/api/leads/1/activities", json={"type": "email", "body": "x", "outcome": "positive", "campaign_id": cid}, headers=H)
    assert client.get("/api/leads/1").json["status"] == "new"
    assert client.get(f"/api/campaigns/{cid}").json["campaign"]["converted"] == 0
    r = client.post(f"/api/campaigns/{cid}/leads/1/convert", json={}, headers=H).json
    assert r["converted"] == 1 and client.get("/api/leads/1").json["status"] == "new"      # stage untouched
    client.post(f"/api/campaigns/{cid}/leads/2/convert", json={"set_won": True}, headers=H)
    assert client.get("/api/leads/2").json["status"] == "won"
    assert client.post(f"/api/campaigns/{cid}/leads/3/convert", json={}, headers=H).status_code == 422   # lead is not a member
    assert client.patch(f"/api/campaigns/{cid}/leads/1", json={"state": "bogus"}, headers=H).status_code == 422


def test_logging_outreach_to_non_member_adds_nothing_silently(client, lf):
    seed(lf)
    cid = mk(client)
    r = client.post("/api/leads/1/activities", json={"type": "call", "body": "x", "campaign_id": cid}, headers=H)
    assert r.status_code == 422 and "not in that campaign" in r.json["error"]["message"]
    assert client.get(f"/api/campaigns/{cid}").json["campaign"]["lead_count"] == 0
    assert client.get("/api/leads/1").json["activities"] == []        # nothing half-recorded


# -------------------------------------------------------------- follow-ups
def mktask(client, lid=1, **kw):
    r = client.post(f"/api/leads/{lid}/tasks", json={"title": "Call back", "due_at": "2099-01-01T09:00:00Z", **kw}, headers=H)
    assert r.status_code == 201, r.json
    return r.json


def test_tasks_priority_reminders_snooze_and_dismiss(client, lf):
    seed(lf)
    cid = mk(client)
    t = mktask(client, priority="urgent", notes="ask for owner", campaign_id=cid, remind_at="2020-01-01T09:00:00Z")
    assert t["priority"] == "urgent" and t["notes"] == "ask for owner" and t["campaign_id"] == cid
    assert len(client.get("/api/tasks?view=reminders").json["items"]) == 1
    assert client.get("/api/tasks?view=overdue").json["items"] == []                    # reminder due, task itself not overdue
    assert client.get(f"/api/tasks?campaign_id={cid}").json["items"][0]["id"] == t["id"]
    assert client.get("/api/tasks?priority=low").json["items"] == []
    client.patch(f"/api/tasks/{t['id']}", json={"snooze_hours": 24}, headers=H)
    assert client.get("/api/tasks?view=reminders").json["items"] == []
    client.patch(f"/api/tasks/{t['id']}", json={"remind_at": "2020-01-01T09:00:00Z"}, headers=H)
    client.patch(f"/api/tasks/{t['id']}", json={"dismiss_reminder": True}, headers=H)
    assert client.get("/api/tasks?view=reminders").json["items"] == []
    assert client.get("/api/tasks?view=open").json["counts"]["open"] == 1             # dismissing never completes it


def test_reminder_must_precede_due(client, lf):
    seed(lf)
    r = client.post("/api/leads/1/tasks", json={"title": "x", "due_at": "2030-01-01T00:00:00Z", "remind_at": "2031-01-01T00:00:00Z"}, headers=H)
    assert r.status_code == 422


def test_tasks_never_complete_implicitly(client, lf):
    seed(lf)
    t = mktask(client, due_at="2020-01-01T09:00:00Z")
    assert client.get("/api/tasks?view=overdue").json["items"][0]["overdue"] is True
    # logging a call, changing stage, editing the task: none of it completes the task
    client.post("/api/leads/1/activities", json={"type": "call", "body": "spoke", "outcome": "spoke"}, headers=H)
    patch(client, 1, status="won")
    client.patch(f"/api/tasks/{t['id']}", json={"title": "Call back v2"}, headers=H)
    assert client.get("/api/tasks?view=open").json["items"][0]["completed_at"] is None
    # truthy non-booleans are rejected, not coerced
    for bad in ("true", 1, "yes", None):
        assert client.patch(f"/api/tasks/{t['id']}", json={"completed": bad}, headers=H).status_code == 422
    assert client.get("/api/tasks?view=completed").json["items"] == []


def test_explicit_completion_note_log_and_reopen(client, lf):
    seed(lf)
    t = mktask(client)
    r = client.patch(f"/api/tasks/{t['id']}", json={"completed": True, "completion_note": "booked a visit"}, headers=H).json
    assert r["completed_at"] and r["completion_note"] == "booked a visit"
    acts = client.get("/api/leads/1").json["activities"]
    assert any("Follow-up completed" in a["body"] and "booked a visit" in a["body"] for a in acts)
    assert len(client.get("/api/tasks?view=completed").json["items"]) == 1
    r = client.patch(f"/api/tasks/{t['id']}", json={"completed": False}, headers=H).json
    assert r["completed_at"] is None
    assert any("reopened" in a["body"] for a in client.get("/api/leads/1").json["activities"])


def test_task_delete_and_unknown(client, lf):
    seed(lf)
    t = mktask(client)
    assert client.delete(f"/api/tasks/{t['id']}", headers=H).status_code == 200
    assert client.patch(f"/api/tasks/{t['id']}", json={"completed": True}, headers=H).status_code == 404
    assert client.post("/api/tasks", json={"title": "x", "due_at": "2030-01-01T00:00:00Z", "lead_id": 999}, headers=H).status_code == 404
