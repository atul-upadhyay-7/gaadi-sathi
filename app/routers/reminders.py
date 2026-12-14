"""What is due, and who may be told. Delivery is a later step; this is the queue."""

from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..intake import latest_consents
from ..models import ComplianceDocument, ConsentStatus, Owner, Reminder, Vehicle

router = APIRouter(prefix="/api/reminders", tags=["reminders"])


@router.get("/due")
def due(within_days: int = 30, consented_only: bool = True, session: Session = Depends(get_session)) -> dict:
    """Documents coming due. Only owners who agreed to reminders are listed."""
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

    prepared = []
    for reminder, document, vehicle, owner in rows:
        if vehicle is None:
            continue
        prepared.append((reminder, document, vehicle, owner or vehicle.owner))

    consents = latest_consents(session, {owner.id for _, _, _, owner in prepared})

    items = []
    suppressed = 0
    for reminder, document, vehicle, owner in prepared:
        consent = consents.get(owner.id)
        status = consent.status if consent else None
        if consented_only and status != ConsentStatus.granted.value:
            suppressed += 1
            continue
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
                "consent": status,
            }
        )
    return {
        "within_days": within_days,
        "consented_only": consented_only,
        "count": len(items),
        "suppressed_without_consent": suppressed,
        "items": items,
    }
