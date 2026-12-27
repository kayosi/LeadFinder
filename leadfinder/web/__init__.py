from __future__ import annotations

import logging
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from ..errors import AppError

log = logging.getLogger(__name__)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


def register(app: Flask) -> None:
    from .api import bp as api_bp
    from .pages import bp as pages_bp
    app.register_blueprint(pages_bp)
    app.register_blueprint(api_bp, url_prefix="/api")
    from .. import auth
    auth.register(app)

    @app.before_request
    def guard():
        ctx = app.extensions["lf"]
        host = (request.host or "").rsplit(":", 1)[0].lower() if not request.host.startswith("[") else request.host.split("]")[0] + "]"
        if not app.testing and host not in LOCAL_HOSTS and host not in ctx.config.allowed_hosts:
            return jsonify(error={"code": "bad_host", "message": "Host not allowed. Add it to ALLOWED_HOSTS."}), 400
        # CSRF defence: browsers cannot add custom headers cross-site without a CORS preflight.
        if request.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
            if request.headers.get("X-Requested-With") != "LeadFinder":
                return jsonify(error={"code": "csrf", "message": "Missing X-Requested-With header."}), 403
            origin = request.headers.get("Origin")
            if origin and urlsplit(origin).netloc.lower() != request.host.lower():
                return jsonify(error={"code": "csrf", "message": "Cross-origin request blocked."}), 403

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        if app.extensions["lf"].config.cookies_secure:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.path.startswith("/api/") or request.path in ("/login",) or request.path.endswith((".csv", ".xlsx")):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/healthz")
    def healthz():
        """Liveness + database reachability. Public, returns no sensitive information."""
        from sqlalchemy import text
        from .. import __version__
        try:
            with app.extensions["lf"].db.engine.connect() as c:
                c.execute(text("SELECT 1"))
        except Exception:  # noqa: BLE001
            log.exception("health check: database unreachable")
            return jsonify(status="error", database="unreachable"), 503
        return jsonify(status="ok", version=__version__, database="ok")

    @app.errorhandler(AppError)
    def app_error(e: AppError):
        if request.path.startswith("/api/") or request.path.endswith(".csv"):
            return jsonify(e.to_dict()), e.status
        return render_template("error.html", code=e.status, message=e.message), e.status

    @app.errorhandler(HTTPException)
    def http_error(e: HTTPException):
        if request.path.startswith("/api/"):
            return jsonify(error={"code": e.name.lower().replace(" ", "_"), "message": e.description}), e.code
        return render_template("error.html", code=e.code, message=e.description), e.code

    @app.errorhandler(Exception)
    def unexpected(e: Exception):
        log.exception("Unhandled error on %s %s", request.method, request.path)
        if request.path.startswith("/api/"):
            return jsonify(error={"code": "internal_error", "message": "Something went wrong. Check the server log."}), 500
        return render_template("error.html", code=500, message="Something went wrong. Check the server log."), 500
