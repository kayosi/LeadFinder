from __future__ import annotations

from flask import Blueprint, redirect, render_template, url_for

bp = Blueprint("pages", __name__)

NAV = [
    ("overview", "Overview", "/", "M3 12l9-9 9 9M5 10v10h5v-6h4v6h5V10"),
    ("find", "Find Leads", "/find", "M21 21l-4.3-4.3M11 18a7 7 0 1 1 0-14 7 7 0 0 1 0 14z"),
    ("leads", "All Leads", "/leads", "M17 20v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2M10 10a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM21 20v-2a4 4 0 0 0-3-3.9M16 2.1a4 4 0 0 1 0 7.8"),
    ("audits", "Website Audits", "/audits", "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM2 12h20M12 2a15 15 0 0 1 0 20M12 2a15 15 0 0 0 0 20"),
    ("campaigns", "Campaigns", "/campaigns", "M3 11l18-8v18L3 13zM11 15v5a2 2 0 0 1-2 2H7"),
    ("followups", "Follow-ups", "/followups", "M9 11l3 3L22 4M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"),
    ("analytics", "Analytics", "/analytics", "M18 20V10M12 20V4M6 20v-6"),
    ("settings", "Settings", "/settings", "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3h0a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5h0a1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8v0a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"),
]


def _page(key: str, title: str):
    return render_template(f"{key}.html", nav=NAV, active=key, title=title)


@bp.get("/")
def overview():
    return _page("overview", "Overview")


@bp.get("/find")
def find():
    return _page("find", "Find Leads")


@bp.get("/leads")
def leads():
    return _page("leads", "All Leads")


@bp.get("/audits")
def audits():
    return _page("audits", "Website Audits")


@bp.get("/campaigns")
def campaigns():
    return _page("campaigns", "Campaigns")


@bp.get("/followups")
def followups():
    return _page("followups", "Follow-ups")


@bp.get("/analytics")
def analytics():
    return _page("analytics", "Analytics")


@bp.get("/settings")
def settings():
    return _page("settings", "Settings")


@bp.get("/export.xlsx")
def export_xlsx_page():
    from .api import export_xlsx_api
    return export_xlsx_api()


@bp.get("/export.csv")
def export_csv_page():
    from .api import export_csv
    return export_csv()
