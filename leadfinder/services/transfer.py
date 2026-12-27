"""CSV import (validated, with a downloadable error report) and XLSX/CSV export.

Safety rules
------------
* Files are parsed in memory, never written to disk, and the original filename is never used for anything.
* Size, row-count and encoding are checked; binary files (NUL bytes) and spreadsheets are rejected with a clear message.
* Every row is validated; invalid rows are reported with their row number and the reason, valid rows can still be imported.
* Imported contact details are stored as ``user_provided`` (never ``verified``), so they can be used for manual outreach
  only because the user vouches for them.
* Exported cells that start with =, +, - or @ are neutralised against spreadsheet formula injection.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Config
from ..errors import ValidationError
from ..models import PRIORITIES, Business, Lead
from ..util import utcnow
from . import duplicates, pipeline
from .audits import set_web_presence
from .enrichment import add_contact, mark
from .leads import EXPORT_COLUMNS, _set_tags, csv_safe, export_row
from .normalize import classify_website, dedupe_key, digits, normalize_text, safe_http_url
from .scoring import rescore_lead

IMPORT_FIELDS = ["name", "industry", "phone", "email", "website", "address", "city", "region", "country", "notes", "tags", "status", "priority"]
ALIASES = {
    "name": ["name", "business", "business name", "company", "company name", "organization", "organisation", "title"],
    "industry": ["industry", "category", "niche", "type", "sector"],
    "phone": ["phone", "telephone", "tel", "mobile", "phone number", "contact number", "cell"],
    "email": ["email", "e-mail", "email address", "mail"],
    "website": ["website", "web", "url", "site", "web site", "homepage", "domain"],
    "address": ["address", "street address", "street", "location"],
    "city": ["city", "town"],
    "region": ["region", "state", "province", "county"],
    "country": ["country", "nation"],
    "notes": ["notes", "note", "comments", "comment", "description"],
    "tags": ["tags", "tag", "labels"],
    "status": ["status", "stage", "pipeline stage"],
    "priority": ["priority"],
}
_ALIAS_LOOKUP = {a: f for f, names in ALIASES.items() for a in names}
EMAIL_RE = re.compile(r"^[^@\s,;]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,}$")
MAX_FIELD = {"name": 300, "industry": 120, "address": 500, "city": 120, "region": 120, "country": 120, "notes": 10000, "website": 1000}


# --------------------------------------------------------------------- parsing
def decode(raw: bytes) -> str:
    if not raw or not raw.strip():
        raise ValidationError("The file is empty.")
    if b"\x00" in raw[:4096] or raw[:2] == b"PK" or raw[:4] == b"%PDF":
        raise ValidationError("This does not look like a CSV text file. Export your spreadsheet as “CSV (comma delimited)” and try again.")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValidationError("The file encoding is not supported. Save it as UTF-8 CSV.")


def parse_csv(raw: bytes, config: Config) -> tuple:
    """Return (headers_mapped, rows, unmapped_headers). Each row is a dict of canonical field -> str with ``_row`` number."""
    if len(raw) > config.import_max_bytes:
        raise ValidationError(f"The file is larger than the {config.import_max_bytes // 1_000_000} MB limit.")
    text = decode(raw)
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text, newline=""), dialect)
    try:
        header = next(reader)
    except StopIteration:
        raise ValidationError("The file has no header row.") from None
    mapped, unmapped = {}, []
    for i, h in enumerate(header):
        key = _ALIAS_LOOKUP.get(re.sub(r"\s+", " ", h.strip().lower().lstrip("\ufeff")))
        if key and key not in mapped.values():
            mapped[i] = key
        elif h.strip():
            unmapped.append(h.strip())
    if "name" not in mapped.values():
        raise ValidationError("A column with the business name is required (header such as “name”, “business” or “company”).",
                              details={"columns_found": [h.strip() for h in header if h.strip()][:30]})
    rows = []
    for n, rec in enumerate(reader, start=2):
        if not any(c.strip() for c in rec):
            continue
        if len(rows) >= config.import_max_rows:
            raise ValidationError(f"The file has more than {config.import_max_rows} rows. Split it into smaller files.")
        rows.append({"_row": n, **{field: (rec[i].strip() if i < len(rec) else "") for i, field in mapped.items()}})
    if not rows:
        raise ValidationError("The file has a header but no data rows.")
    return sorted(set(mapped.values())), rows, unmapped


# ------------------------------------------------------------------ validation
def _norm_website(v: str) -> str:
    v = v.strip()
    if v and "://" not in v:
        v = "https://" + v
    return v


def validate_row(row: dict, stages: dict, stage_by_name: dict) -> tuple:
    """Return (clean, errors, warnings)."""
    errs, warns = [], []
    clean = {k: row.get(k, "") for k in IMPORT_FIELDS}
    if not clean["name"]:
        errs.append("name is required")
    for f, mx in MAX_FIELD.items():
        if len(clean[f]) > mx:
            errs.append(f"{f} is longer than {mx} characters")
    for f in ("name", "industry", "address", "city", "region", "country"):
        clean[f] = re.sub(r"[\x00-\x08\x0b-\x1f]", "", clean[f])
    emails = [e.strip() for e in re.split(r"[;,\s]+", clean["email"]) if e.strip()]
    bad = [e for e in emails if not EMAIL_RE.match(e)]
    if bad:
        errs.append(f"invalid email: {bad[0][:60]}")
    clean["emails"] = [e.lower() for e in emails if EMAIL_RE.match(e)]
    phones = [p.strip() for p in re.split(r"[;/|]+", clean["phone"]) if p.strip()]
    badp = [p for p in phones if not (7 <= len(digits(p)) <= 15) or not re.fullmatch(r"[\d\s()+.\-xext#]+", p)]
    if badp:
        errs.append(f"invalid phone number: {badp[0][:40]}")
    clean["phones"] = [p for p in phones if p not in badp]
    if clean["website"]:
        w = _norm_website(clean["website"])
        if not safe_http_url(w) or " " in w:
            errs.append(f"invalid website: {clean['website'][:60]}")
        else:
            clean["website"] = w
    st = clean["status"].strip()
    if st:
        key = st.lower().replace(" ", "_") if st.lower().replace(" ", "_") in stages else stage_by_name.get(st.lower())
        if key is None:
            errs.append(f"unknown pipeline stage “{st[:40]}” (valid: {', '.join(stage_by_name.values())})" if False else f"unknown pipeline stage “{st[:40]}”")
        clean["status"] = key or ""
    pr = clean["priority"].strip().lower()
    if pr and pr not in PRIORITIES:
        errs.append(f"invalid priority “{pr[:20]}” (use {', '.join(PRIORITIES)})")
    clean["priority"] = pr if pr in PRIORITIES else ""
    tags = [t.strip() for t in re.split(r"[;,|]+", clean["tags"]) if t.strip()]
    if len(tags) > 20 or any(len(t) > 40 for t in tags):
        errs.append("at most 20 tags of up to 40 characters")
    clean["tag_list"] = tags[:20]
    if not clean["emails"] and not clean["phones"] and not clean["website"]:
        warns.append("no phone, email or website")
    return clean, errs, warns


# ------------------------------------------------------------------- planning
def plan(session: Session, rows: list, on_duplicate: str = "skip") -> dict:
    """Validate and classify every row without changing the database."""
    if on_duplicate not in ("skip", "update"):
        raise ValidationError("on_duplicate must be 'skip' or 'update'.")
    stages = {s["key"]: s for s in pipeline.list_stages(session)}
    by_name = {s["name"].lower(): s["key"] for s in stages.values()}
    index = duplicates.index_existing(session)
    seen_in_file: dict = {}
    items, counts = [], {"new": 0, "duplicate": 0, "invalid": 0}
    for row in rows:
        clean, errs, warns = validate_row(row, stages, by_name)
        item = {"row": row["_row"], "name": clean["name"], "errors": errs, "warnings": warns, "clean": clean}
        if errs:
            item["action"] = "invalid"
        else:
            sigs = duplicates.signals(clean["name"], clean["city"], clean["website"], clean["phones"], clean["emails"])
            existing = sorted({i for s in sigs for i in index.get(s, [])})
            dup_row = next((seen_in_file[s] for s in sigs if s in seen_in_file), None)
            if dup_row is not None:
                item["action"], item["reason"] = "duplicate", f"duplicate of row {dup_row} in this file"
            elif existing:
                item["action"], item["lead_id"] = "duplicate", existing[0]
                item["reason"] = "matches an existing lead (" + ", ".join(sorted({duplicates.REASONS[s[0]] for s in sigs if index.get(s)})) + ")"
            else:
                item["action"] = "new"
            for s in sigs:
                seen_in_file.setdefault(s, row["_row"])
        counts[item["action"]] += 1
        items.append(item)
    return {"items": items, "counts": counts, "total": len(items), "on_duplicate": on_duplicate}


def _external_id(clean: dict) -> str:
    base = "|".join([normalize_text(clean["name"]), digits(clean["phones"][0]) if clean["phones"] else "",
                     clean["emails"][0] if clean["emails"] else "", clean["city"].lower(), clean["website"].lower()])
    return "import:" + hashlib.sha1(base.encode()).hexdigest()[:24]


def _fill(business: Business, clean: dict, src: str) -> None:
    for f in ("address", "city", "region", "country", "industry"):
        if clean[f] and not getattr(business, f):
            setattr(business, f, clean[f][:MAX_FIELD.get(f, 255)])
            mark(business, f, "user_provided", src)
    if clean["website"] and not business.website:
        business.website = clean["website"]
        business.website_status = classify_website(clean["website"])
        mark(business, "website", "user_provided", src)


def commit(session: Session, planned: dict, source_name: str = "CSV import") -> dict:
    """Apply a plan: create new leads, optionally update duplicates (only filling gaps, never overwriting)."""
    from .leads import add_activity  # local import avoids a cycle
    created = updated = skipped = failed = 0
    src = "CSV import"
    default_stage = pipeline.default_key(session)
    on_dup = planned["on_duplicate"]
    now = utcnow()
    for it in planned["items"]:
        c = it["clean"]
        try:
            with session.begin_nested():
                if it["action"] == "invalid":
                    failed += 1
                    continue
                if it["action"] == "duplicate":
                    if on_dup == "update" and it.get("lead_id"):
                        lead = session.get(Lead, it["lead_id"])
                        b = lead.business
                        _fill(b, c, src)
                        for p in c["phones"]:
                            add_contact(b, "phone", p, state="user_provided", source=src)
                        for e in c["emails"]:
                            add_contact(b, "email", e, state="user_provided", source=src)
                        if c["tag_list"]:
                            _set_tags(session, lead, sorted({t.name for t in lead.tags} | {t.lower() for t in c["tag_list"]}))
                        if c["notes"] and c["notes"] not in (lead.notes or ""):
                            lead.notes = ((lead.notes or "") + ("\n\n" if lead.notes else "") + c["notes"])[:20000]
                        add_activity(session, lead, "system", "Updated from CSV import (empty fields filled; existing data kept).")
                        session.flush()
                        session.refresh(b)
                        set_web_presence(b)
                        rescore_lead(session, lead)
                        updated += 1
                    else:
                        skipped += 1
                    continue
                key = dedupe_key(c["name"], c["phones"][0] if c["phones"] else "", c["address"])
                b = Business(provider="import", provider_place_id=_external_id(c), name=c["name"][:300], dedupe_key=key,
                             address=c["address"] or None, city=c["city"] or None, region=c["region"] or None,
                             country=c["country"] or None, industry=c["industry"] or None, category=c["industry"] or None,
                             website=c["website"] or None, website_status=classify_website(c["website"]),
                             data_source=src, first_seen_at=now, last_seen_at=now, last_verified_at=None,
                             description=None)
                session.add(b)
                session.flush()
                for f in ("name", "address", "city", "region", "country", "industry", "website"):
                    if getattr(b, f):
                        mark(b, f, "user_provided", src)
                for p in c["phones"]:
                    add_contact(b, "phone", p, state="user_provided", source=src)
                for e in c["emails"]:
                    add_contact(b, "email", e, state="user_provided", source=src)
                lead = Lead(business=b, niche=c["industry"] or None, status=c["status"] or default_stage,
                            priority=c["priority"] or "normal", notes=c["notes"])
                session.add(lead)
                session.flush()
                if c["tag_list"]:
                    _set_tags(session, lead, [t.lower() for t in c["tag_list"]])
                session.refresh(b)
                set_web_presence(b)
                rescore_lead(session, lead)
                add_activity(session, lead, "system", f"Imported from {source_name}.")
                created += 1
        except Exception as e:  # noqa: BLE001 - one bad row must not abort the whole import
            failed += 1
            it["errors"] = it["errors"] + [f"could not be saved: {type(e).__name__}"]
            it["action"] = "invalid"
    return {"created": created, "updated": updated, "skipped": skipped, "failed": failed}


def error_report_csv(planned: dict) -> str:
    """CSV of rows that could not be imported (invalid or, optionally, duplicates) with the reason."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["row", "name", "result", "reason"])
    for it in planned["items"]:
        if it["action"] == "invalid":
            w.writerow([it["row"], csv_safe(it["name"]), "error", "; ".join(it["errors"])])
        elif it["action"] == "duplicate":
            w.writerow([it["row"], csv_safe(it["name"]), "duplicate", it.get("reason", "")])
    return out.getvalue()


def public_plan(planned: dict, limit: int = 200) -> dict:
    """The part of a plan that is safe/small enough to send to the browser."""
    shown = [{k: it[k] for k in ("row", "name", "action", "errors", "warnings", "reason", "lead_id") if k in it}
             for it in planned["items"] if it["action"] != "new" or it["warnings"]][:limit]
    return {"counts": planned["counts"], "total": planned["total"], "problems": shown, "truncated": sum(1 for it in planned["items"] if it["action"] != "new" or it["warnings"]) > limit,
            "on_duplicate": planned["on_duplicate"]}


# ----------------------------------------------------------------------- export
def xlsx_bytes(rows: list, sheet: str = "Leads") -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(EXPORT_COLUMNS)
    for c in ws[1]:
        c.font = Font(bold=True)
    ws.freeze_panes = "A2"
    for r in rows:
        er = export_row(r)
        ws.append([_cell(er.get(k)) for k in EXPORT_COLUMNS])
    for i, col in enumerate(EXPORT_COLUMNS, start=1):
        width = min(60, max(len(col), *(len(str(ws.cell(row=r, column=i).value or "")) for r in range(2, min(ws.max_row, 200) + 1))) + 2) if ws.max_row > 1 else len(col) + 2
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.auto_filter.ref = ws.dimensions
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _cell(v):
    if isinstance(v, str):
        v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v)       # illegal in XLSX
        return csv_safe(v)
    return v
