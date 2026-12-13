"""What is due, and who to tell. Delivery is a later step; this is the queue."""

from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import ComplianceDocument, Owner, Reminder, Vehicle

router = APIRouter(prefix="/api/reminders", tags=["reminders"])


@router.get("/due")
def due(within_days: int = 30, session: Session = Depends(get_session)) -> dict:
    today = date.today()
    horizon = today + timedelta(days=within_days)
    rows = session.execute(
        select(Reminder, ComplianceDocument, Vehicle, Owner)
        .join(ComplianceDocument, ComplianceDocument.id == Reminder.document_id)
        .join(Owner, Owner.id == ComplianceDocument.owner_id, isouter=True)
        .join(Vehicle, Vehicle.id == ComplianceDocument.vehicle_id, isouter=True)
        .where(Reminder.status == "pending", Reminder.due_on <= horizon)
        .order_by(Reminder.due_on)
    ).all()

    items = []
    for reminder, document, vehicle, owner in rows:
        if vehicle is None:
            continue
        owner = owner or vehicle.owner
        items.append(
            {
                "due_on": reminder.due_on.isoformat(),
                "overdue": reminder.due_on < today,
                "doc_type": document.doc_type,
                "reg_number": vehicle.reg_number,
                "valid_until": document.valid_until.isoformat(),
                "owner_name": owner.name,
                "phone": owner.phone,
                "channel": reminder.channel,
            }
        )
    return {"within_days": within_days, "count": len(items), "items": items}
