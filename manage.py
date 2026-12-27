"""Command line entry point.

    python manage.py run            start the web app (runs pending migrations first)
    python manage.py migrate        apply database migrations
    python manage.py revision -m "message"   autogenerate a new migration (developers)
    python manage.py rescore        recalculate all lead scores
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import webbrowser


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="manage.py")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("run")
    sub.add_parser("migrate")
    sub.add_parser("rescore")
    sub.add_parser("check", help="validate production configuration")
    cu = sub.add_parser("create-user", help="create a user or reset their password")
    cu.add_argument("--email"); cu.add_argument("--name", default=""); cu.add_argument("--role", default="owner", choices=["owner", "member", "viewer"])
    rev = sub.add_parser("revision")
    rev.add_argument("-m", "--message", required=True)
    args = ap.parse_args(argv)

    from leadfinder.config import Config
    cfg = Config.from_env()

    if args.cmd == "migrate":
        from leadfinder.migrate import upgrade
        upgrade(cfg.database_url)
        print("Database is up to date.")
        return 0
    if args.cmd == "revision":
        from alembic import command
        from leadfinder.migrate import alembic_config
        command.revision(alembic_config(cfg.database_url), message=args.message, autogenerate=True)
        return 0
    if args.cmd == "check":
        problems = cfg.production_problems()
        print(f"APP_ENV={cfg.app_env}  auth_required={cfg.requires_auth}  secure_cookies={cfg.cookies_secure}  database={'sqlite' if cfg.is_sqlite else 'external'}")
        for p in problems:
            print("  ✗", p)
        print("Configuration OK for production." if not problems else f"{len(problems)} problem(s) to fix before production.")
        return 1 if problems and cfg.is_production else 0
    if args.cmd == "create-user":
        import getpass
        from leadfinder import create_app
        from leadfinder.auth import create_or_update_user
        from leadfinder.errors import ValidationError
        email = args.email or input("Email: ").strip()
        pw = os.environ.get("NEW_USER_PASSWORD") or getpass.getpass("Password (min 12 chars): ")
        if not os.environ.get("NEW_USER_PASSWORD") and getpass.getpass("Repeat password: ") != pw:
            print("Passwords do not match.", file=sys.stderr); return 1
        app = create_app(cfg)
        try:
            with app.extensions["lf"].db.session() as s:
                u = create_or_update_user(s, email, pw, args.role, args.name)
                print(f"User {u.email} ({u.role}) saved.")
        except ValidationError as e:
            print(e.message, file=sys.stderr); return 1
        return 0
    if args.cmd == "rescore":
        from leadfinder import create_app
        from leadfinder.services.scoring import rescore_all
        app = create_app(cfg)
        with app.extensions["lf"].db.session() as s:
            print(f"Rescored {rescore_all(s)} lead(s).")
        return 0
    if args.cmd in ("run", None):
        from leadfinder import create_app
        app = create_app(cfg)
        url = f"http://{'127.0.0.1' if cfg.host in ('0.0.0.0', '::') else cfg.host}:{cfg.port}"
        if cfg.is_production:
            print("APP_ENV=production: use a production server instead (see docs/DEPLOYMENT.md), e.g. gunicorn 'wsgi:app'.", file=sys.stderr)
        elif not cfg.requires_auth and not cfg.is_loopback:
            print("WARNING: sign-in is disabled while bound to a non-local host.", file=sys.stderr)
        if cfg.open_browser:
            threading.Timer(1.2, lambda: webbrowser.open(url)).start()
        print(f"LeadFinder running at {url}  (Ctrl+C to stop)")
        app.run(host=cfg.host, port=cfg.port, debug=False, threaded=True)
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
