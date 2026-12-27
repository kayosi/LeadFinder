"""Security tests. MOCKED: no external services; everything runs against a temporary SQLite database."""
import re

# Assembled at runtime so secret scanners do not flag this obviously fake test value.
FAKE_GKEY = "AI" + "za" + "Sy" + "FAKE" * 7 + "12345"

import pytest

from conftest import H, FakeProvider, add_business, place
from leadfinder import create_app
from leadfinder.auth import create_or_update_user, validate_password
from leadfinder.config import Config
from leadfinder.errors import ValidationError
from leadfinder.providers import ProviderRegistry

PW = "correct-horse-battery"


def make_app(tmp_path, **kw):
    cfg = Config(database_url=f"sqlite:///{tmp_path/'s.db'}", secret_key="k" * 40, jobs_sync=True, testing=True,
                 google_min_interval=0, google_page_delay=0, auth_required=True, **kw)
    reg = ProviderRegistry(cfg)
    reg.register("google_places", lambda: FakeProvider())
    app = create_app(cfg, providers=reg)
    with app.extensions["lf"].db.session() as s:
        create_or_update_user(s, "owner@example.com", PW, "owner")
        create_or_update_user(s, "member@example.com", PW, "member")
        create_or_update_user(s, "viewer@example.com", PW, "viewer")
    return app


@pytest.fixture()
def sapp(tmp_path):
    return make_app(tmp_path)


def login(app, email="owner@example.com", pw=PW):
    c = app.test_client()
    page = c.get("/login")
    tok = re.search(r'name="csrf" value="([^"]+)"', page.get_data(as_text=True)).group(1)
    r = c.post("/login", data={"email": email, "password": pw, "csrf": tok})
    return c, r


def as_role(app, role):
    c, r = login(app, f"{role}@example.com")
    assert r.status_code == 302
    return c


# ------------------------------------------------------------- authentication
def test_everything_requires_login(sapp):
    c = sapp.test_client()
    r = c.get("/leads")
    assert r.status_code == 302 and r.headers["Location"].startswith("/login")
    for path in ("/api/leads", "/api/meta", "/api/settings", "/export.csv", "/api/users", "/api/analytics"):
        r = c.get(path)
        assert r.status_code in (401, 302), path
    r = c.post("/api/leads/bulk", json={}, headers=H)
    assert r.status_code == 401 and r.json["error"]["code"] == "unauthenticated"


def test_public_endpoints_are_open_and_minimal(sapp):
    c = sapp.test_client()
    h = c.get("/healthz")
    assert h.status_code == 200 and h.json["status"] == "ok" and set(h.json) == {"status", "version", "database"}
    assert c.get("/login").status_code == 200
    assert c.get("/static/css/app.css").status_code == 200


def test_login_logout_flow(sapp):
    c, r = login(sapp)
    assert r.status_code == 302 and r.headers["Location"] == "/"
    assert c.get("/api/leads").status_code == 200
    me = c.get("/api/auth/me").json
    assert me["user"]["role"] == "owner" and me["auth_required"] and "password" not in str(me)
    tok = me["csrf"]
    assert c.post("/logout", data={"csrf": tok}).status_code == 302
    assert c.get("/api/leads").status_code == 401


def test_wrong_password_and_unknown_user_are_indistinguishable(sapp):
    _, a = login(sapp, pw="wrong-password-123")
    _, b = login(sapp, email="nobody@example.com", pw="wrong-password-123")
    assert a.status_code == b.status_code == 401
    ta, tb = a.get_data(as_text=True), b.get_data(as_text=True)
    assert "Incorrect email or password." in ta and "Incorrect email or password." in tb


def test_inactive_user_cannot_sign_in_or_keep_session(sapp):
    c = as_role(sapp, "member")
    uid = next(u["id"] for u in as_role(sapp, "owner").get("/api/users").json["items"] if u["email"] == "member@example.com")
    assert as_role(sapp, "owner").patch(f"/api/users/{uid}", json={"is_active": False}, headers=H).status_code == 200
    assert c.get("/api/leads").status_code == 401           # existing session is dead
    assert login(sapp, "member@example.com")[1].status_code == 401


def test_login_throttling_survives_correct_password(tmp_path):
    app = make_app(tmp_path, login_max_attempts=3)
    for _ in range(3):
        assert login(app, pw="bad-password-xyz")[1].status_code == 401
    c, r = login(app)                                         # correct password, but locked out
    assert r.status_code == 401 and "Too many failed attempts" in r.get_data(as_text=True)
    assert c.get("/api/leads").status_code == 401


def test_successful_login_clears_failures(tmp_path):
    app = make_app(tmp_path, login_max_attempts=3)
    for _ in range(2):
        login(app, pw="bad-password-xyz")
    assert login(app)[1].status_code == 302
    for _ in range(2):
        login(app, pw="bad-password-xyz")
    assert login(app)[1].status_code == 302


def test_login_form_requires_csrf_token(sapp):
    c = sapp.test_client()
    c.get("/login")
    r = c.post("/login", data={"email": "owner@example.com", "password": PW, "csrf": "forged"})
    assert r.status_code == 401 and c.get("/api/leads").status_code == 401


def test_open_redirect_is_blocked(sapp):
    for target in ("//evil.com", "https://evil.com", "/\\evil.com", "/leads?x=1"):
        c = sapp.test_client()
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").get_data(as_text=True)).group(1)
        r = c.post("/login", data={"email": "owner@example.com", "password": PW, "csrf": tok, "next": target})
        assert r.status_code == 302 and r.headers["Location"] == "/", target


# ------------------------------------------------------------------ passwords
def test_password_policy():
    for bad in ("short", "a" * 11, "aaaaaaaaaaaaaaaa", "password1234", "x" * 300):
        with pytest.raises(ValidationError):
            validate_password(bad)
    with pytest.raises(ValidationError):
        validate_password("johnsmith-2024!", "johnsmith@example.com")
    validate_password("correct-horse-battery")


def test_passwords_are_hashed_with_salt(sapp):
    from sqlalchemy import select
    from leadfinder.models import User
    with sapp.extensions["lf"].db.session() as s:
        hashes = [u.password_hash for u in s.scalars(select(User)) if u.password_hash]
    assert len(set(hashes)) == len(hashes) == 3 and all(h.startswith(("scrypt:", "pbkdf2:")) and PW not in h for h in hashes)


def test_change_password_invalidates_other_sessions(sapp):
    a, b = as_role(sapp, "member"), as_role(sapp, "member")
    r = a.post("/api/auth/password", json={"current_password": PW, "new_password": "another-long-passphrase"}, headers=H)
    assert r.status_code == 200
    assert a.get("/api/leads").status_code == 200           # the session that changed it stays signed in
    assert b.get("/api/leads").status_code == 401           # every other session is revoked
    assert login(sapp, "member@example.com", PW)[1].status_code == 401
    assert login(sapp, "member@example.com", "another-long-passphrase")[1].status_code == 302


def test_change_password_needs_current_and_strength(sapp):
    c = as_role(sapp, "member")
    assert c.post("/api/auth/password", json={"current_password": "nope", "new_password": "another-long-passphrase"}, headers=H).status_code == 422
    assert c.post("/api/auth/password", json={"current_password": PW, "new_password": "short"}, headers=H).status_code == 422


# -------------------------------------------------------------- authorisation
def test_viewer_is_read_only(sapp):
    c = as_role(sapp, "viewer")
    assert c.get("/api/leads").status_code == 200 and c.get("/api/analytics").status_code == 200
    for method, path, body in (("post", "/api/campaigns", {"name": "x"}), ("post", "/api/leads/bulk", {"ids": [1], "action": "delete"}),
                               ("put", "/api/settings", {}), ("post", "/api/search", {})):
        r = getattr(c, method)(path, json=body, headers=H)
        assert r.status_code == 403, path


def test_member_can_work_but_not_administer(sapp):
    c = as_role(sapp, "member")
    assert c.post("/api/campaigns", json={"name": "ok"}, headers=H).status_code == 201
    for method, path, body in (("put", "/api/settings", {"default_per_page": 20}), ("put", "/api/scoring", {"reset": True}),
                               ("put", "/api/quotas", {}), ("post", "/api/stages", {"name": "x"}),
                               ("post", "/api/maintenance/rescore", {}),
                               ("post", "/api/users", {"email": "z@example.com", "password": PW})):
        assert getattr(c, method)(path, json=body, headers=H).status_code == 403, path
    assert c.get("/api/users").status_code == 403
    assert c.get("/api/settings").status_code == 200          # reading settings is fine


def test_owner_manages_users_and_last_owner_is_protected(sapp):
    c = as_role(sapp, "owner")
    r = c.post("/api/users", json={"email": "new@example.com", "password": "brand-new-passphrase", "role": "member"}, headers=H)
    assert r.status_code == 201 and "password_hash" not in r.get_data(as_text=True) and PW not in r.get_data(as_text=True)
    assert c.post("/api/users", json={"email": "new@example.com", "password": "brand-new-passphrase"}, headers=H).status_code == 409
    assert c.post("/api/users", json={"email": "bad", "password": "brand-new-passphrase"}, headers=H).status_code == 422
    assert c.post("/api/users", json={"email": "q@example.com", "password": "brand-new-passphrase", "role": "god"}, headers=H).status_code == 422
    users = c.get("/api/users").json["items"]
    oid = next(u["id"] for u in users if u["email"] == "owner@example.com")
    assert c.patch(f"/api/users/{oid}", json={"role": "member"}, headers=H).status_code == 409
    assert c.patch(f"/api/users/{oid}", json={"is_active": False}, headers=H).status_code == 409
    assert all("password_hash" not in u for u in users)


# --------------------------------------------------------------------- CSRF
def test_csrf_header_and_origin_checks(sapp):
    c = as_role(sapp, "owner")
    assert c.post("/api/campaigns", json={"name": "a"}).status_code == 403                                   # header missing
    assert c.post("/api/campaigns", json={"name": "a"}, headers={**H, "Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/campaigns", json={"name": "a"}, headers={**H, "Origin": "http://localhost"}).status_code == 201


def test_no_cors_headers_and_preflight_not_granted(sapp):
    c = as_role(sapp, "owner")
    r = c.get("/api/meta", headers={"Origin": "https://evil.example"})
    assert not any(k.lower().startswith("access-control-") for k in r.headers.keys())
    r = c.open("/api/campaigns", method="OPTIONS", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST",
                                                            "Access-Control-Request-Headers": "x-requested-with"})
    assert "Access-Control-Allow-Origin" not in r.headers


# ------------------------------------------------------ cookies, headers, config
def test_session_cookie_flags(tmp_path):
    app = make_app(tmp_path, secure_cookies=True)
    c, r = login(app)
    cookie = next(h for h in r.headers.getlist("Set-Cookie") if h.startswith("__Host-lf="))
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Lax" in cookie and "Path=/" in cookie
    assert "max-age" in cookie.lower() or "expires" in cookie.lower()


def test_security_headers(tmp_path):
    app = make_app(tmp_path, secure_cookies=True)
    c = as_role(app, "owner")
    r = c.get("/leads")
    h = r.headers
    assert h["X-Content-Type-Options"] == "nosniff" and h["X-Frame-Options"] == "DENY" and h["Referrer-Policy"] == "no-referrer"
    csp = h["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-inline" not in csp.split("style-src")[0]
    assert "script-src" not in csp or "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert "max-age" in h["Strict-Transport-Security"] and h["Permissions-Policy"]
    assert c.get("/api/meta").headers["Cache-Control"] == "no-store"


def test_pages_contain_no_inline_scripts_or_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", FAKE_GKEY)
    app = make_app(tmp_path)
    app.extensions["lf"].config.google_api_key = FAKE_GKEY
    app.extensions["lf"].config.pagespeed_api_key = "psi-secret-value-123"
    c = as_role(app, "owner")
    blob = ""
    for p in ("/", "/find", "/leads", "/audits", "/campaigns", "/followups", "/analytics", "/settings"):
        html = c.get(p).get_data(as_text=True)
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), p          # no inline <script>
        assert not re.search(r"\son[a-z]+=", html), p                            # no inline handlers
        blob += html
    for api in ("/api/meta", "/api/settings", "/api/users", "/api/overview", "/api/auth/me"):
        blob += c.get(api).get_data(as_text=True)
    for js in ("common", "leads", "settings", "find"):
        blob += c.get(f"/static/js/{js}.js").get_data(as_text=True)
    assert "AIzaSy" not in blob and "psi-secret-value" not in blob and "k" * 40 not in blob


def test_production_config_guard(tmp_path):
    good = dict(app_env="production", secret_key="s" * 48, database_url="postgresql+psycopg://u:p@h/db", allowed_hosts=("app.example.com",))
    assert Config(**good).production_problems() == []
    assert Config(**good).requires_auth and Config(**good).cookies_secure
    for field, value in (("secret_key", "short"), ("auth_required", False), ("secure_cookies", False), ("allowed_hosts", ()),
                         ("database_url", "sqlite:///x.db")):
        assert Config(**{**good, field: value}).production_problems(), field
    with pytest.raises(RuntimeError, match="Refusing to start"):
        create_app(Config(database_url=f"sqlite:///{tmp_path/'p.db'}", secret_key="x", app_env="production"))


def test_auth_is_automatic_for_non_loopback_hosts():
    assert Config(host="127.0.0.1").requires_auth is False
    assert Config(host="0.0.0.0").requires_auth is True
    assert Config(host="0.0.0.0", auth_required=False).requires_auth is False


def test_admin_bootstrap_from_environment(tmp_path):
    cfg = Config(database_url=f"sqlite:///{tmp_path/'b.db'}", secret_key="k" * 40, jobs_sync=True, testing=True, auth_required=True,
                 admin_email="boss@example.com", admin_password="bootstrap-passphrase-1")
    app = create_app(cfg)
    assert login(app, "boss@example.com", "bootstrap-passphrase-1")[1].status_code == 302


# ------------------------------------------------- error leakage, injection, abuse
def test_unexpected_errors_do_not_leak_details(sapp, monkeypatch):
    from leadfinder.services import analytics
    def boom(*a, **k):
        raise RuntimeError("secret detail key=" + FAKE_GKEY + " /srv/app/file.py")
    monkeypatch.setattr(analytics, "overview", boom)
    sapp.config["PROPAGATE_EXCEPTIONS"] = False
    c = as_role(sapp, "owner")
    r = c.get("/api/overview")
    body = r.get_data(as_text=True)
    assert r.status_code == 500 and "AIza" not in body and "secret detail" not in body and "Traceback" not in body and "/srv/app" not in body


def test_job_failure_messages_are_redacted(tmp_path):
    from leadfinder.logging_config import redact_text
    msg = "HTTPSConnectionPool: url: /pagespeedonline/v5/runPagespeed?url=https%3A%2F%2Fx.test&key=" + FAKE_GKEY + " failed"
    out = redact_text(msg)
    assert "AIza" not in out and "key=[REDACTED]" in out


def test_sql_injection_attempts_are_inert(sapp):
    c = as_role(sapp, "owner")
    with sapp.extensions["lf"].db.session() as s:
        from leadfinder.services.ingest import upsert_place
        upsert_place(s, place("a", "Acme"), niche="plumber", area="Dallas")
    for q in ("' OR '1'='1", "'; DROP TABLE leads; --", "%' UNION SELECT password_hash FROM users --", "\\"):
        r = c.get("/api/leads", query_string={"q": q, "city": q, "niche": q, "tag": q})
        assert r.status_code in (200, 422), q                 # rejected or treated as plain text; never a 500
        if r.status_code == 200:
            assert r.json["total"] == 0, q
    assert c.get("/api/leads", query_string={"sort": "id; DROP TABLE leads"}).status_code in (200, 422)
    assert c.get("/api/leads", query_string={"ids": "1) OR (1=1"}).status_code in (200, 422)
    assert c.get("/api/leads").json["total"] == 1                      # table intact
    assert c.get("/api/leads/1 OR 1=1").status_code == 404


def test_api_rate_limit(tmp_path):
    app = make_app(tmp_path, rate_limit_per_minute=5)
    c = as_role(app, "owner")
    codes = [c.get("/api/meta").status_code for _ in range(8)]
    assert codes.count(200) <= 5 and 429 in codes
    r = c.get("/api/meta")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1 and r.json["error"]["code"] == "rate_limited"


def test_heavy_endpoint_rate_limit(tmp_path):
    app = make_app(tmp_path, heavy_rate_limit_per_minute=2)
    c = as_role(app, "owner")
    codes = [c.post("/api/leads/bulk", json={"ids": [1], "action": "update", "priority": "low"}, headers=H).status_code for _ in range(4)]
    assert 429 in codes


def test_local_mode_unchanged_and_unauthenticated(tmp_path):
    cfg = Config(database_url=f"sqlite:///{tmp_path/'l.db'}", secret_key="k" * 40, jobs_sync=True, testing=True)
    c = create_app(cfg).test_client()
    assert c.get("/api/leads").status_code == 200 and c.get("/login").status_code == 302
    assert c.get("/api/auth/me").json["auth_required"] is False


def test_job_time_limit_marks_failed_and_keeps_saved_work(tmp_path):
    """MOCKED job: a job exceeding the limit is stopped cooperatively and reported as failed."""
    import time
    from leadfinder import create_app
    from leadfinder.config import Config
    from leadfinder.models import Job
    cfg = Config(database_url=f"sqlite:///{tmp_path/'j.db'}", secret_key="x", jobs_sync=True, testing=True)
    app = create_app(cfg)
    lf = app.extensions["lf"]
    lf.jobs.timeout_seconds = 0.05
    done = []

    def fn(ctx, payload):
        for i in range(100):
            ctx.check_cancel()
            done.append(i)
            time.sleep(0.02)
    jid = lf.jobs.submit("test", {}, fn)
    with lf.db.session() as s:
        j = s.get(Job, jid)
        assert j.status == "failed" and "time limit" in j.message
    assert 0 < len(done) < 100
    lf.db.dispose()
