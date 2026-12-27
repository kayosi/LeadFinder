import sqlite3

from leadfinder import create_app
from leadfinder.config import Config
from leadfinder.migrate import upgrade


def legacy_db(path):
    c = sqlite3.connect(path)
    c.execute("""CREATE TABLE leads (place_id TEXT PRIMARY KEY, name TEXT, niche TEXT, area TEXT, address TEXT,
      phone TEXT, intl_phone TEXT, website TEXT, website_status TEXT, rating REAL, review_count INTEGER,
      maps_link TEXT, status TEXT DEFAULT 'new', notes TEXT DEFAULT '')""")
    c.execute("CREATE TABLE searched (query TEXT PRIMARY KEY)")
    c.execute("INSERT INTO leads VALUES ('p1','Joe Roofing','roofing contractor','Houston, TX','1 Main','(713) 555-0101','+1 713 555 0101','','no_website',4.5,30,'https://maps/1','interested','call back')")
    c.execute("INSERT INTO leads VALUES ('p2','Ace','plumber','Dallas, TX','2 Elm','','','https://facebook.com/ace','social_only',NULL,NULL,'','garbage-status',NULL)")
    c.execute("INSERT INTO searched VALUES ('plumber in Dallas, TX')")
    c.commit()
    c.close()


def test_legacy_data_is_migrated_and_backed_up(tmp_path):
    p = tmp_path / "leads.db"
    legacy_db(p)
    url = f"sqlite:///{p}"
    app = create_app(Config(database_url=url, secret_key="x", jobs_sync=True))
    c = app.test_client()
    items = {l["name"]: l for l in c.get("/api/leads?sort=name&dir=asc").json["items"]}
    j = items["Joe Roofing"]
    assert (j["status"], j["notes"], j["phone"], j["city"], j["country"]) == ("interested", "call back", "(713) 555-0101", "Houston", "US")
    assert j["score"] is not None
    a = items["Ace"]
    assert a["status"] == "new" and a["website_status"] == "social_only" and a["review_count"] == 0
    con = sqlite3.connect(p)
    names = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    assert {"legacy_leads", "legacy_searched"} <= names
    assert con.execute("select count(*) from legacy_leads").fetchone()[0] == 2
    assert con.execute("select signature from search_history").fetchone()[0] == "google_places|plumber in dallas, tx|r0|any"
    # re-running migrations is a no-op
    upgrade(url)
    assert con.execute("select count(*) from leads").fetchone()[0] == 2


def test_fresh_database_gets_schema_and_default_user(tmp_path):
    app = create_app(Config(database_url=f"sqlite:///{tmp_path/'n.db'}", secret_key="x", jobs_sync=True))
    con = sqlite3.connect(tmp_path / "n.db")
    assert con.execute("select count(*) from users").fetchone()[0] == 1
    assert app.test_client().get("/api/leads").json["total"] == 0


def test_schema_matches_models(tmp_path):
    """Fails if models changed without a migration."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine
    from leadfinder.models import Base
    url = f"sqlite:///{tmp_path/'m.db'}"
    upgrade(url)
    with create_engine(url).connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []
