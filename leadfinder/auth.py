"""Authentication, authorisation, session handling and throttling.

Modes
-----
* ``requires_auth`` False (default for local use on 127.0.0.1): every request is the local owner. Nothing changes
  for single-user local development.
* ``requires_auth`` True (default in production or when bound to a non-loopback host): every page and API route
  except ``/login``, ``/logout`` and ``/healthz`` needs a signed-in, active user.

Roles: ``owner`` (everything incl. users, settings, scoring, pipeline, quotas), ``member`` (all CRM work, no
administration), ``viewer`` (read-only).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from typing import Optional

from flask import Flask, g, jsonify, redirect, render_template, request, session
from sqlalchemy import delete, func, select
from werkzeug.security import check_password_hash, generate_password_hash

from .errors import ValidationError
from .models import LoginAttempt, User
from .util import utcnow

log = logging.getLogger("leadfinder.security")

ROLES = ("owner", "member", "viewer")
PUBLIC_PATHS = ("/login", "/logout", "/healthz", "/static/")
# API routes that only an owner may call (writes only; reads of these are allowed for any signed-in user).
ADMIN_WRITE_PREFIXES = ("/api/settings", "/api/scoring", "/api/quotas", "/api/stages", "/api/maintenance", "/api/users")
ADMIN_READ_PREFIXES = ("/api/users",)
MIN_PASSWORD = 12
_COMMON = {"password1234", "passwordpassword", "123456789012", "qwertyuiop12", "letmein12345", "administrator", "changeme1234"}
_DUMMY_HASH = generate_password_hash("not-a-real-password")


# ------------------------------------------------------------------ passwords
def validate_password(pw: str, email: str = "") -> None:
    if not isinstance(pw, str) or len(pw) < MIN_PASSWORD:
        raise ValidationError(f"Password must be at least {MIN_PASSWORD} characters.", details={"password": "too short"})
    if len(pw) > 256:
        raise ValidationError("Password is too long (max 256).", details={"password": "too long"})
    low = pw.lower()
    if low in _COMMON or len(set(pw)) < 5 or (email and email.split("@")[0].lower() in low and len(email.split("@")[0]) >= 4):
        raise ValidationError("Choose a less guessable password (avoid repeats, common words and your email name).", details={"password": "too weak"})


def hash_password(pw: str) -> str:
    return generate_password_hash(pw)  # scrypt with a per-password salt (werkzeug default)


def session_token(user: User) -> str:
    """Changes when the password changes, which invalidates existing sessions."""
    return hashlib.sha256((user.password_hash or "").encode()).hexdigest()[:16]


EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")


def normalise_email(email: str) -> str:
    e = (email or "").strip().lower()
    if not EMAIL_RE.match(e):
        raise ValidationError("Enter a valid email address.", details={"email": "invalid"})
    return e


# ------------------------------------------------------------------ throttling
class SlidingLimiter:
    """In-process sliding window limiter. Per worker process; see docs/SECURITY.md for the multi-worker note."""

    def __init__(self):
        self.hits: dict = defaultdict(deque)

    def allow(self, key: str, limit: int, window: float = 60.0) -> tuple[bool, int]:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False, max(1, int(window - (now - q[0])))
        q.append(now)
        if len(self.hits) > 20000:  # bound memory
            for k in [k for k, v in self.hits.items() if not v][:5000]:
                self.hits.pop(k, None)
        return True, 0


def client_ip() -> str:
    return request.remote_addr or "unknown"


def login_throttled(db_session, email: str, ip: str, cfg) -> int:
    """Seconds to wait, or 0. Failed attempts are stored in the database so the limit holds across workers."""
    since = utcnow() - timedelta(minutes=cfg.login_window_minutes)
    db_session.execute(delete(LoginAttempt).where(LoginAttempt.at < since))
    for key in (f"ip:{ip}", f"em:{email}"):
        limit = cfg.login_max_attempts * (4 if key.startswith("ip:") else 1)
        n = db_session.scalar(select(func.count(LoginAttempt.id)).where(LoginAttempt.key == key, LoginAttempt.at >= since)) or 0
        if n >= limit:
            return cfg.login_window_minutes * 60
    return 0


def record_failure(db_session, email: str, ip: str) -> None:
    now = utcnow()
    db_session.add(LoginAttempt(key=f"ip:{ip}", at=now))
    if email:
        db_session.add(LoginAttempt(key=f"em:{email[:190]}", at=now))


def clear_failures(db_session, email: str) -> None:
    db_session.execute(delete(LoginAttempt).where(LoginAttempt.key == f"em:{email[:190]}"))


# ------------------------------------------------------------------ CSRF for HTML forms
def form_csrf_token() -> str:
    tok = session.get("csrf")
    if not tok:
        tok = session["csrf"] = secrets.token_urlsafe(32)
    return tok


def _same_origin() -> bool:
    origin = request.headers.get("Origin")
    if not origin:
        return True  # non-browser clients and same-origin GET-like fetches; header check still applies
    from urllib.parse import urlsplit
    return urlsplit(origin).netloc.lower() == request.host.lower()


def current_user_dict(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "is_active": u.is_active,
            "has_password": bool(u.password_hash), "created_at": u.created_at.isoformat() + "Z" if u.created_at else None}


def _wants_json() -> bool:
    return request.path.startswith("/api/")


def _deny(status: int, code: str, message: str):
    if _wants_json():
        return jsonify(error={"code": code, "message": message}), status
    if status == 401:
        return redirect("/login?next=" + request.path)
    return render_template("error.html", code=status, message=message), status


def register(app: Flask) -> None:
    ctx = lambda: app.extensions["lf"]  # noqa: E731
    cfg = ctx().config
    limiter = SlidingLimiter()
    app.extensions["lf"].limiter = limiter
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=cfg.cookies_secure,
        SESSION_COOKIE_NAME="__Host-lf" if cfg.cookies_secure else "lf_session",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=cfg.session_hours),
    )
    app.jinja_env.globals["csrf_token"] = form_csrf_token

    @app.context_processor
    def inject_user():
        return {"auth_enabled": ctx().config.requires_auth, "current_user": getattr(g, "user", None)}

    @app.before_request
    def authenticate():
        g.user = None
        if request.path.startswith(PUBLIC_PATHS):
            return None
        c = ctx().config
        # --- rate limiting (per client) ---
        if request.path.startswith("/api/"):
            who = f"u:{session.get('uid')}" if session.get("uid") else f"ip:{client_ip()}"
            ok, wait = limiter.allow("api:" + who, c.rate_limit_per_minute)
            if not ok:
                r = jsonify(error={"code": "rate_limited", "message": "Too many requests. Slow down and retry shortly."})
                r.status_code, r.headers["Retry-After"] = 429, str(wait)
                return r
        # --- identify ---
        if not c.requires_auth:
            with ctx().db.session() as s:
                u = s.scalar(select(User).where(User.is_active.is_(True)).order_by(User.id))
                g.user = {"id": u.id, "email": u.email, "name": u.name, "role": "owner"} if u else {"id": 0, "email": "", "name": "Local user", "role": "owner"}
            return None
        uid = session.get("uid")
        if uid:
            with ctx().db.session() as s:
                u = s.get(User, uid)
                if u and u.is_active and hmac.compare_digest(session.get("sv", ""), session_token(u)):
                    g.user = {"id": u.id, "email": u.email, "name": u.name, "role": u.role}
        if g.user is None:
            session.clear()
            return _deny(401, "unauthenticated", "Sign in to continue.")
        # --- authorisation ---
        role, method, path = g.user["role"], request.method, request.path
        if method not in ("GET", "HEAD", "OPTIONS"):
            if not _same_origin():
                return _deny(403, "csrf", "Cross-origin request blocked.")
            if role == "viewer" and path != "/api/auth/password":
                return _deny(403, "forbidden", "Your account is read-only.")
            if role != "owner" and path.startswith(ADMIN_WRITE_PREFIXES) and path != "/api/auth/password":
                return _deny(403, "forbidden", "Only an owner can change this.")
        elif role != "owner" and path.startswith(ADMIN_READ_PREFIXES):
            return _deny(403, "forbidden", "Only an owner can view this.")
        return None

    @app.before_request
    def heavy_limit():
        if request.method == "POST" and request.path.startswith("/api/") and request.path in HEAVY:
            who = f"u:{session.get('uid')}" if session.get("uid") else f"ip:{client_ip()}"
            ok, wait = limiter.allow("heavy:" + who, ctx().config.heavy_rate_limit_per_minute)
            if not ok:
                r = jsonify(error={"code": "rate_limited", "message": "Too many heavy operations. Wait a minute and retry."})
                r.status_code, r.headers["Retry-After"] = 429, str(wait)
                return r
        return None

    # ------------------------------------------------------------- login / logout pages
    @app.route("/login", methods=["GET", "POST"])
    def login():
        c = ctx().config
        if not c.requires_auth:
            return redirect("/")
        with ctx().db.session() as s:
            any_pw = s.scalar(select(User.id).where(User.password_hash.is_not(None)).limit(1)) is not None
        nxt = request.values.get("next", "/")
        nxt = nxt if re.fullmatch(r"/[A-Za-z0-9_\-/]*", nxt or "") else "/"
        err = None
        if request.method == "POST":
            if not hmac.compare_digest(request.form.get("csrf", ""), session.get("csrf", "x")):
                err = "Your session expired. Please try again."
            else:
                email = (request.form.get("email") or "").strip().lower()[:190]
                pw = (request.form.get("password") or "")[:300]
                ip = client_ip()
                with ctx().db.session() as s:
                    wait = login_throttled(s, email, ip, c)
                    if wait:
                        err = f"Too many failed attempts. Try again in {max(1, wait // 60)} minutes."
                        log.warning("login throttled ip=%s", ip)
                    else:
                        u = s.scalar(select(User).where(User.email == email))
                        ok = check_password_hash(u.password_hash if u and u.password_hash else _DUMMY_HASH, pw) and bool(u and u.password_hash and u.is_active)
                        if ok:
                            clear_failures(s, email)
                            session.clear()
                            session.permanent = True
                            session["uid"], session["sv"] = u.id, session_token(u)
                            form_csrf_token()
                            log.info("login ok user_id=%s", u.id)
                            return redirect(nxt)
                        record_failure(s, email, ip)
                        s.commit()
                        log.warning("login failed ip=%s", ip)
                        err = "Incorrect email or password."
        return render_template("login.html", error=err, any_account=any_pw, next=nxt), (401 if err and request.method == "POST" else 200)

    @app.post("/logout")
    def logout():
        if not hmac.compare_digest(request.form.get("csrf", ""), session.get("csrf", "x")) and ctx().config.requires_auth:
            return _deny(403, "csrf", "Invalid form token.")
        session.clear()
        return redirect("/login")

    # ------------------------------------------------------------- JSON auth API
    from flask import Blueprint
    bp = Blueprint("auth_api", __name__, url_prefix="/api")

    @bp.get("/auth/me")
    def me():
        c = ctx().config
        return jsonify(user=g.user, auth_required=c.requires_auth, csrf=form_csrf_token())

    @bp.post("/auth/password")
    def change_password():
        data = request.get_json(silent=True) or {}
        if not ctx().config.requires_auth:
            raise ValidationError("Sign-in is disabled in this configuration, so there is no password to change.")
        with ctx().db.session() as s:
            u = s.get(User, g.user["id"])
            if not u or not check_password_hash(u.password_hash or _DUMMY_HASH, str(data.get("current_password", ""))):
                raise ValidationError("Current password is incorrect.", details={"current_password": "incorrect"})
            new = str(data.get("new_password", ""))
            validate_password(new, u.email)
            u.password_hash = hash_password(new)
            session["sv"] = session_token(u)
            log.info("password changed user_id=%s", u.id)
        return jsonify(ok=True)

    @bp.get("/users")
    def users_list():
        with ctx().db.session() as s:
            return jsonify(items=[current_user_dict(u) for u in s.scalars(select(User).order_by(User.id))])

    @bp.post("/users")
    def users_create():
        data = request.get_json(silent=True) or {}
        email = normalise_email(data.get("email", ""))
        name = str(data.get("name") or email.split("@")[0])[:120]
        role = data.get("role", "member")
        if role not in ROLES:
            raise ValidationError("Role must be owner, member or viewer.")
        pw = str(data.get("password", ""))
        validate_password(pw, email)
        with ctx().db.session() as s:
            if s.scalar(select(User.id).where(User.email == email)):
                from .errors import Conflict
                raise Conflict("A user with that email already exists.")
            u = User(email=email, name=name, role=role, password_hash=hash_password(pw))
            s.add(u)
            s.flush()
            log.info("user created id=%s role=%s by=%s", u.id, role, g.user["id"])
            return jsonify(current_user_dict(u)), 201

    @bp.patch("/users/<int:uid>")
    def users_update(uid):
        data = request.get_json(silent=True) or {}
        from .errors import Conflict, NotFound
        with ctx().db.session() as s:
            u = s.get(User, uid)
            if not u:
                raise NotFound("User not found.")
            owners = s.scalar(select(func.count(User.id)).where(User.role == "owner", User.is_active.is_(True), User.password_hash.is_not(None))) or 0
            demoting = (("role" in data and data["role"] != "owner") or data.get("is_active") is False) and u.role == "owner" and u.is_active
            if demoting and owners <= 1:
                raise Conflict("You cannot remove the last active owner.")
            if "role" in data:
                if data["role"] not in ROLES:
                    raise ValidationError("Role must be owner, member or viewer.")
                u.role = data["role"]
            if "is_active" in data:
                if not isinstance(data["is_active"], bool):
                    raise ValidationError("'is_active' must be true or false.")
                u.is_active = data["is_active"]
            if data.get("password"):
                validate_password(str(data["password"]), u.email)
                u.password_hash = hash_password(str(data["password"]))
            if "name" in data:
                u.name = str(data["name"])[:120] or u.name
            log.info("user updated id=%s by=%s", uid, g.user["id"])
            return jsonify(current_user_dict(u))

    app.register_blueprint(bp)


HEAVY = {"/api/search", "/api/audits/run", "/api/enrich/run", "/api/leads/bulk", "/api/leads/import", "/api/leads/merge"}


def create_or_update_user(session_, email: str, password: str, role: str = "owner", name: str = "") -> User:
    email = normalise_email(email)
    validate_password(password, email)
    if role not in ROLES:
        raise ValidationError("Role must be owner, member or viewer.")
    u = session_.scalar(select(User).where(User.email == email))
    if u is None:
        u = User(email=email, name=name or email.split("@")[0], role=role)
        session_.add(u)
    u.role, u.is_active, u.password_hash = role, True, hash_password(password)
    session_.flush()
    return u
