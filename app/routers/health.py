from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import IntakeDraft, Vehicle

router = APIRouter(tags=["health"])


@router.get("/health")
def health(session: Session = Depends(get_session)) -> dict:
    vehicles = session.execute(select(func.count()).select_from(Vehicle)).scalar_one()
    open_drafts = session.execute(
        select(func.count()).select_from(IntakeDraft).where(IntakeDraft.state == "open")
    ).scalar_one()
    return {"status": "ok", "database": "ok", "vehicles": vehicles, "open_drafts": open_drafts}
