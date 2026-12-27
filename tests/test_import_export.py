"""Import / export / duplicates / saved filters.  MOCKED: temp SQLite, no network."""
import csv
import io

from conftest import H, place
from leadfinder.services.ingest import upsert_place


def post_csv(client, text, **form):
    data = {"file": (io.BytesIO(text.encode() if isinstance(text, str) else text), "x.csv"), **form}
    return client.post("/api/leads/import", data=data, headers=H, content_type="multipart/form-data")


CSV = ("Business Name,Phone,Email,Website,City,Tags,Stage,Priority\n"
       "Acme Plumbing,+1 555 111 2222,hi@acme.com,acme.com,Dallas,vip;local,new,high\n"
       "Bad Email Co,555 222 3333,not-an-email,,Austin,,,\n"
       "No Phone Cafe,,,,Houston,,,\n"
       ",555 000 1111,,,,,,\n"
       "Odd Stage,555 333 4444,,,Waco,,flying,\n")


def test_import_preview_does_not_write_then_commit(client):
    r = post_csv(client, CSV, dry_run="true")
    assert r.status_code == 200 and r.json["preview"] is True
    assert r.json["counts"] == {"new": 2, "duplicate": 0, "invalid": 3}
    assert client.get("/api/leads").json["total"] == 0
    r = post_csv(client, CSV)
    assert r.json["result"]["created"] == 2 and r.json["result"]["failed"] == 3  # invalid rows are counted, never saved
    leads = client.get("/api/leads?per_page=50").json["items"]
    assert {l["name"] for l in leads} == {"Acme Plumbing", "No Phone Cafe"}
    assert "row,name,result,reason" in r.json["error_report"]
    assert "invalid email" in r.json["error_report"] and "name is required" in r.json["error_report"]


def test_imported_data_is_user_provided_and_not_invented(client):
    post_csv(client, CSV)
    lead = next(l for l in client.get("/api/leads?q=Acme").json["items"])
    d = client.get(f"/api/leads/{lead['id']}").json
    assert lead["priority"] == "high"
    assert "vip" in [t if isinstance(t, str) else t.get("name") for t in lead["tags"]]
    emails = [c for c in d["contacts"] if c["kind"] == "email"]
    assert [c["value"] for c in emails] == ["hi@acme.com"] and all(c["state"] == "user_provided" for c in emails)
    cafe = next(l for l in client.get("/api/leads?q=Cafe").json["items"])
    assert [c for c in client.get(f"/api/leads/{cafe['id']}").json["contacts"]] == []


def test_import_duplicates_skip_and_update(client, lf):
    with lf.db.session() as s:
        upsert_place(s, place("p1", "Acme Plumbing", phone="555-111-2222"), niche="x", area="Dallas")
    r = post_csv(client, "name,phone,email\nAcme Plumbing,(555) 111-2222,new@acme.com\nFresh Co,555 999 8888,\nFresh Co,555 999 8888,\n")
    assert r.json["counts"] == {"new": 1, "duplicate": 2, "invalid": 0}
    assert r.json["result"] == {"created": 1, "updated": 0, "skipped": 2, "failed": 0}
    r = post_csv(client, "name,phone,email\nAcme Plumbing,555 111 2222,new@acme.com\n", on_duplicate="update")
    assert r.json["result"]["updated"] == 1
    lead = client.get("/api/leads?q=Acme").json["items"][0]
    assert "new@acme.com" in [c["value"] for c in client.get(f"/api/leads/{lead['id']}").json["contacts"]]
    assert client.get("/api/leads").json["total"] == 2


def test_import_rejects_bad_files(client):
    assert post_csv(client, "").status_code == 422
    assert post_csv(client, b"PK\x03\x04binary").status_code == 422
    assert post_csv(client, b"name\x00x\n1").status_code == 422
    assert post_csv(client, "foo,bar\n1,2\n").status_code == 422          # no name column
    assert post_csv(client, "name\n").status_code == 422                  # no rows
    assert client.post("/api/leads/import", data={}, headers=H, content_type="multipart/form-data").status_code == 422
    assert post_csv(client, "name,on\nA,1\n", on_duplicate="zzz").status_code == 422


def test_import_limits_and_encoding(client, lf):
    lf.config.import_max_rows = 3
    assert post_csv(client, "name\n" + "\n".join(f"B{i}" for i in range(5))).status_code == 422
    lf.config.import_max_rows = 5000
    r = post_csv(client, "name;city\nCaf\xe9 Rio;S\xe3o Paulo\n".encode("cp1252"))   # semicolon + cp1252
    assert r.status_code == 200 and r.json["result"]["created"] == 1
    assert client.get("/api/leads").json["items"][0]["name"] == "Café Rio"


def test_import_formula_payload_is_exported_inert(client):
    post_csv(client, "name,city\n=HYPERLINK(\"http://evil\"),Dallas\n")
    rows = list(csv.DictReader(io.StringIO(client.get("/export.csv").data.decode())))
    assert rows[0]["name"].startswith("'")


def test_export_matches_database_and_xlsx(client, lf):
    from openpyxl import load_workbook
    with lf.db.session() as s:
        for i in range(4):
            upsert_place(s, place(f"p{i}", f"Biz {i}", phone=f"555-010{i}"), niche="plumber", area="Dallas")
    rows = list(csv.DictReader(io.StringIO(client.get("/export.csv").data.decode())))
    api = client.get("/api/leads?per_page=50").json["items"]
    assert sorted(r["name"] for r in rows) == sorted(l["name"] for l in api) and len(rows) == 4
    x = client.get("/export.xlsx")
    assert x.status_code == 200 and "spreadsheetml" in x.mimetype
    ws = load_workbook(io.BytesIO(x.data)).active
    assert ws.max_row == 5 and [c.value for c in ws[1]] == list(rows[0].keys())
    filtered = client.get("/export.csv?q=Biz 2").data.decode()
    assert "Biz 2" in filtered and "Biz 1" not in filtered


def test_duplicates_find_and_merge(client, lf):
    with lf.db.session() as s:
        upsert_place(s, place("a", "Joe's Pizza", phone="555-123-4567"), niche="pizza", area="Dallas")
        upsert_place(s, place("b", "Joes Pizza LLC", phone="(555) 123 4567"), niche="pizza", area="Dallas")
        upsert_place(s, place("c", "Other", phone="555-999-0000"), niche="x", area="Dallas")
    g = client.get("/api/leads/duplicates").json["groups"]
    assert len(g) == 1 and len(g[0]["leads"]) == 2 and "same phone number" in g[0]["reasons"]
    ids = [l["id"] for l in g[0]["leads"]]
    client.post(f"/api/leads/{ids[1]}/activities", json={"type": "call", "body": "spoke"}, headers=H)
    r = client.post("/api/leads/merge", json={"keep_id": ids[0], "merge_ids": [ids[1]]}, headers=H)
    assert r.status_code == 200, r.data
    assert client.get("/api/leads").json["total"] == 2
    assert client.get(f"/api/leads/{ids[1]}").status_code == 404
    acts = client.get(f"/api/leads/{ids[0]}").json["activities"]
    assert any(a["body"] == "spoke" for a in acts)
    assert client.get("/api/leads/duplicates").json["groups"] == []
    assert client.post("/api/leads/merge", json={"keep_id": 999, "merge_ids": [1]}, headers=H).status_code == 404
    assert client.post("/api/leads/merge", json={"keep_id": 1, "merge_ids": []}, headers=H).status_code == 422


def test_saved_filters(client):
    r = client.post("/api/saved-filters", json={"name": "Hot", "query": {"status": "new", "page": 3, "q": ""}}, headers=H)
    assert r.status_code == 201 and r.json["query"] == {"status": "new"}
    assert client.post("/api/saved-filters", json={"name": "hot", "query": {}}, headers=H).status_code == 409
    assert client.post("/api/saved-filters", json={"name": "x", "query": "no"}, headers=H).status_code == 422
    assert client.get("/api/saved-filters").json["items"][0]["name"] == "Hot"
    assert client.delete(f"/api/saved-filters/{r.json['id']}", headers=H).status_code == 200
    assert client.delete("/api/saved-filters/99", headers=H).status_code == 404


def test_large_dataset_query_counts_stay_flat(client, lf):
    """Regression guard against N+1 queries (MOCKED data, 300 rows)."""
    from sqlalchemy import event
    rows = "name,city,phone\n" + "".join(f"Co {i},C{i % 9},555{i:07d}\n" for i in range(300))
    assert post_csv(client, rows).json["result"]["created"] == 300
    n = [0]
    ev = lambda *a: n.__setitem__(0, n[0] + 1)  # noqa: E731
    event.listen(lf.db.engine, "before_cursor_execute", ev)
    try:
        for path in ("/api/leads?per_page=100", "/api/leads/duplicates", "/api/analytics", "/export.csv"):
            n[0] = 0
            assert client.get(path).status_code == 200
            assert n[0] < 80, (path, n[0])
    finally:
        event.remove(lf.db.engine, "before_cursor_execute", ev)
