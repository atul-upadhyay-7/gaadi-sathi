"""What is due, in one shape, for the dashboard and for the worker.

The queue used to be a query inside the reminders router that joined through the
vehicle, which quietly dropped every licence expiry: a licence hangs off the
owner, not the vehicle. This module resolves the subject properly, so a licence
nudge is a first-class item and there is one definition of "due" in the codebase.
"""

import uuid
from dataclasses import asdict, dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .intake import latest_consents
from .models import ComplianceDocument, ConsentStatus, Owner, Reminder, Vehicle

SUBJECT_VEHICLE = "vehicle"
SUBJECT_OWNER = "owner"


@dataclass
class DueItem:
    reminder_id: uuid.UUID
    document_id: uuid.UUID
    doc_type: str
    valid_until: date
    days_remaining: int
    due_on: date
    stage: int
    overdue: bool
    subject: str
    reg_number: str | None
    owner_id: uuid.UUID
    owner_name: str | None
    phone: str
    language: str
    consent: str | None
    status: str
    channel: str

    def as_dict(self) -> dict:
        data = asdict(self)
        for key in ("reminder_id", "document_id", "owner_id"):
            data[key] = str(data[key])
        data["valid_until"] = self.valid_until.isoformat()
        data["due_on"] = self.due_on.isoformat()
        return data


def due_items(
    session: Session,
    *,
    today: date | None = None,
    within_days: int | None = 30,
) -> list[DueItem]:
    """Queued reminders, with their owner and consent. ``within_days=None`` is all."""
    today = today or date.today()

    statement = (
        select(Reminder, ComplianceDocument)
        .join(ComplianceDocument, ComplianceDocument.id == Reminder.document_id)
        .where(Reminder.status == "pending")
        .order_by(Reminder.due_on, ComplianceDocument.valid_until)
    )
    if within_days is not None:
        statement = statement.where(Reminder.due_on <= today + timedelta(days=within_days))
    rows = session.execute(statement).all()
    if not rows:
        return []

    vehicle_ids = {doc.vehicle_id for _, doc in rows if doc.vehicle_id}
    vehicles: dict[uuid.UUID, Vehicle] = {}
    if vehicle_ids:
        vehicles = {
            vehicle.id: vehicle
            for vehicle in session.execute(select(Vehicle).where(Vehicle.id.in_(vehicle_ids))).scalars()
        }

    owner_ids: set[uuid.UUID] = set()
    for _, doc in rows:
        if doc.owner_id:
            owner_ids.add(doc.owner_id)
        elif doc.vehicle_id and doc.vehicle_id in vehicles:
            owner_ids.add(vehicles[doc.vehicle_id].owner_id)
    owners = {
        owner.id: owner
        for owner in session.execute(select(Owner).where(Owner.id.in_(owner_ids))).scalars()
    } if owner_ids else {}
    consents = latest_consents(session, owner_ids)

    items: list[DueItem] = []
    for reminder, doc in rows:
        vehicle = vehicles.get(doc.vehicle_id) if doc.vehicle_id else None
        owner_id = doc.owner_id or (vehicle.owner_id if vehicle else None)
        owner = owners.get(owner_id) if owner_id else None
        if owner is None:
            continue
        consent = consents.get(owner.id)
        items.append(
            DueItem(
                reminder_id=reminder.id,
                document_id=doc.id,
                doc_type=doc.doc_type,
                valid_until=doc.valid_until,
                days_remaining=(doc.valid_until - today).days,
                due_on=reminder.due_on,
                stage=reminder.stage,
                overdue=reminder.due_on < today,
                subject=SUBJECT_VEHICLE if doc.vehicle_id else SUBJECT_OWNER,
                reg_number=vehicle.reg_number if vehicle else None,
                owner_id=owner.id,
                owner_name=owner.name,
                phone=owner.phone,
                language=owner.language,
                consent=consent.status if consent else None,
                status=reminder.status,
                channel=reminder.channel,
            )
        )
    return items


def sendable(items: list[DueItem]) -> list[DueItem]:
    """Only an owner who agreed to reminders may be messaged."""
    return [item for item in items if item.consent == ConsentStatus.granted.value]
