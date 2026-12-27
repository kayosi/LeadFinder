"""Customisable pipeline stages. Lead.status stores PipelineStage.key."""
from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy import update as sa_update
from sqlalchemy.orm import Session

from ..errors import Conflict, NotFound, ValidationError
from ..models import Activity, Lead, PipelineStage, STAGE_KINDS
from ..validation import get_choice, get_str

COLORS = ["slate", "amber", "blue", "violet", "green", "red", "gray"]


def serialize(st: PipelineStage, count: int | None = None) -> dict:
    d = {"id": st.id, "key": st.key, "name": st.name, "color": st.color, "kind": st.kind, "position": st.position}
    if count is not None:
        d["lead_count"] = count
    return d


def list_stages(session: Session, with_counts: bool = False) -> list:
    stages = session.scalars(select(PipelineStage).order_by(PipelineStage.position, PipelineStage.id)).all()
    counts = dict(session.execute(select(Lead.status, func.count()).group_by(Lead.status)).all()) if with_counts else {}
    return [serialize(s, counts.get(s.key, 0) if with_counts else None) for s in stages]


def keys(session: Session) -> list:
    return [k for (k,) in session.execute(select(PipelineStage.key).order_by(PipelineStage.position))]


def default_key(session: Session) -> str:
    k = session.scalar(select(PipelineStage.key).where(PipelineStage.kind == "open")
                       .order_by(PipelineStage.position).limit(1))
    return k or "new"


def kind_of(session: Session, key: str) -> str | None:
    return session.scalar(select(PipelineStage.kind).where(PipelineStage.key == key))


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "stage"


def _require_valid_set(session: Session) -> None:
    kinds = [k for (k,) in session.execute(select(PipelineStage.kind))]
    for needed in STAGE_KINDS:
        if needed not in kinds:
            raise ValidationError(f"The pipeline must keep at least one '{needed}' stage.")


def create(session: Session, data: dict) -> PipelineStage:
    name = get_str(data, "name", required=True, max_len=60)
    key = _slug(name)
    if session.scalar(select(PipelineStage.id).where(PipelineStage.key == key)):
        raise Conflict("A stage with this name already exists.")
    pos = (session.scalar(select(func.max(PipelineStage.position))) or 0) + 1
    st = PipelineStage(key=key, name=name, color=get_choice(data, "color", COLORS, default="slate"),
                       kind=get_choice(data, "kind", STAGE_KINDS, default="open"), position=pos)
    session.add(st)
    session.flush()
    return st


def update(session: Session, stage_id: int, data: dict) -> PipelineStage:
    st = session.get(PipelineStage, stage_id)
    if not st:
        raise NotFound("Stage not found.")
    if "name" in data:
        st.name = get_str(data, "name", required=True, max_len=60)   # key never changes (leads reference it)
    if "color" in data:
        st.color = get_choice(data, "color", COLORS, required=True)
    if "kind" in data:
        st.kind = get_choice(data, "kind", STAGE_KINDS, required=True)
        session.flush()
        _require_valid_set(session)
    return st


def reorder(session: Session, ids: list) -> list:
    stages = {s.id: s for s in session.scalars(select(PipelineStage))}
    if set(ids) != set(stages):
        raise ValidationError("Provide every stage id exactly once.")
    for pos, sid in enumerate(ids):
        stages[sid].position = pos
    session.flush()
    return list_stages(session)


def delete(session: Session, stage_id: int, move_to: str | None) -> int:
    st = session.get(PipelineStage, stage_id)
    if not st:
        raise NotFound("Stage not found.")
    n = session.scalar(select(func.count(Lead.id)).where(Lead.status == st.key)) or 0
    if n:
        if not move_to or move_to == st.key:
            raise Conflict(f"{n} lead(s) are in this stage. Choose another stage to move them to.", details={"lead_count": n})
        if not session.scalar(select(PipelineStage.id).where(PipelineStage.key == move_to)):
            raise ValidationError("Target stage does not exist.")
        ids = [i for (i,) in session.execute(select(Lead.id).where(Lead.status == st.key))]
        session.execute(sa_update(Lead).where(Lead.status == st.key).values(status=move_to))
        for i in ids:
            session.add(Activity(lead_id=i, type="status_change", body=f"Status: {st.name} → {move_to} (stage deleted)"))
    session.delete(st)
    session.flush()
    _require_valid_set(session)
    return n
