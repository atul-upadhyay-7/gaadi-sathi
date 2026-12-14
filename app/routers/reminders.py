"""What is due, who may be told, and what happened when we tried."""

from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import ComplianceDocument, DeliveryAttempt, Owner, Reminder, Vehicle
from ..queue import due_items, sendable

router = APIRouter(prefix="/api/reminders", tags=["reminders"])


@router.get("/due")
def due(within_days: int = 30, consented_only: bool = True, session: Session = Depends(get_session)) -> dict:
    """Documents coming due. Only owners who agreed to reminders are listed."""
    items = due_items(session, today=date.today(), within_days=within_days)
    allowed = sendable(items)
    shown = allowed if consented_only else items
    return {
        "within_days": within_days,
        "consented_only": consented_only,
        "count": len(shown),
        "suppressed_without_consent": len(items) - len(allowed),
        "items": [item.as_dict() for item in shown],
    }


@router.get("/attempts")
def attempts(limit: int = 20, session: Session = Depends(get_session)) -> dict:
    """Every try at sending a nudge, newest first, with what the channel said."""
    rows = session.execute(
        select(DeliveryAttempt, Reminder, ComplianceDocument, Vehicle)
        .join(Reminder, Reminder.id == DeliveryAttempt.reminder_id)
        .join(ComplianceDocument, ComplianceDocument.id == Reminder.document_id)
        .join(Vehicle, Vehicle.id == ComplianceDocument.vehicle_id, isouter=True)
        .order_by(DeliveryAttempt.created_at.desc())
        .limit(limit)
    ).all()
    items = [
        {
            "attempt_id": str(attempt.id),
            "reminder_id": str(reminder.id),
            "doc_type": document.doc_type,
            "reg_number": vehicle.reg_number if vehicle else None,
            "channel": attempt.channel,
            "attempt_no": attempt.attempt_no,
            "status": attempt.status,
            "provider_message_id": attempt.provider_message_id,
            "error": attempt.error,
            "language": attempt.language,
            "created_at": attempt.created_at.isoformat() if attempt.created_at else None,
        }
        for attempt, reminder, document, vehicle in rows
    ]
    return {"count": len(items), "attempts": items}


@router.get("/stages")
def stages(within_days: int = 120, limit: int = 60, session: Session = Depends(get_session)) -> dict:
    """Every stage of every reminder: where each one sits, and how it went."""
    horizon = date.today() + timedelta(days=within_days)
    rows = session.execute(
        select(Reminder, ComplianceDocument, Vehicle)
        .join(ComplianceDocument, ComplianceDocument.id == Reminder.document_id)
        .join(Vehicle, Vehicle.id == ComplianceDocument.vehicle_id, isouter=True)
        .where(Reminder.due_on <= horizon)
        .order_by(Reminder.due_on, Reminder.stage.desc())
        .limit(limit)
    ).all()

    owner_ids = {
        document.owner_id or (vehicle.owner_id if vehicle else None)
        for _, document, vehicle in rows
    } - {None}
    owners = {
        owner.id: owner
        for owner in session.execute(select(Owner).where(Owner.id.in_(owner_ids))).scalars()
    } if owner_ids else {}

    attempt_counts = dict(
        session.execute(
            select(DeliveryAttempt.reminder_id, func.count()).group_by(DeliveryAttempt.reminder_id)
        ).all()
    )

    items = []
    for reminder, document, vehicle in rows:
        owner_id = document.owner_id or (vehicle.owner_id if vehicle else None)
        owner = owners.get(owner_id)
        items.append(
            {
                "reminder_id": str(reminder.id),
                "stage": reminder.stage,
                "status": reminder.status,
                "due_on": reminder.due_on.isoformat(),
                "overdue": reminder.due_on < date.today(),
                "doc_type": document.doc_type,
                "valid_until": document.valid_until.isoformat(),
                "reg_number": vehicle.reg_number if vehicle else None,
                "owner_name": owner.name if owner else None,
                "phone": owner.phone if owner else None,
                "attempts": attempt_counts.get(reminder.id, 0),
            }
        )
    return {"within_days": within_days, "count": len(items), "items": items}
