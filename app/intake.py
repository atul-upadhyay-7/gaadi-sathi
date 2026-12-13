"""The intake flow: stage a draft, then confirm it into the record.

Nothing reaches the vehicle record until confirm_draft runs. That is the point
of the two steps: a WhatsApp conversation can accumulate details over several
messages, and a misheard registration number is corrected before it is stored.
"""

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import compliance
from .config import get_settings
from .models import (
    AuditEvent,
    Channel,
    ComplianceDocument,
    DraftState,
    IntakeDraft,
    Owner,
    Reminder,
    Source,
    Vehicle,
)
from .validation import FieldErrors, validate_payload

# Which intake channel a stored document came in through.
SOURCE_BY_CHANNEL = {
    Channel.manual.value: Source.manual.value,
    Channel.whatsapp.value: Source.whatsapp.value,
    Channel.kipps_cms.value: Source.kipps_cms.value,
    Channel.api.value: Source.manual.value,
}


class DraftNotFound(Exception):
    pass


class DraftNotOpen(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _merge(base: dict, patch: dict) -> dict:
    """Merge a partial payload into a draft payload, one level deep per section."""
    merged = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def audit(
    session: Session,
    *,
    entity_type: str,
    entity_id: str,
    action: str,
    channel: str,
    actor: str,
    payload: dict | None = None,
) -> None:
    session.add(
        AuditEvent(
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            channel=channel,
            actor=actor,
            payload=payload or {},
        )
    )


def create_draft(
    session: Session,
    *,
    channel: str,
    phone: str,
    payload: dict | None = None,
    actor: str | None = None,
) -> IntakeDraft:
    settings = get_settings()
    draft = IntakeDraft(
        channel=channel,
        phone=phone,
        payload=payload or {},
        state=DraftState.open.value,
        expires_at=_now() + timedelta(hours=settings.draft_ttl_hours),
    )
    session.add(draft)
    session.flush()
    audit(
        session,
        entity_type="intake_draft",
        entity_id=str(draft.id),
        action="draft.created",
        channel=channel,
        actor=actor or phone,
        payload={"fields": sorted((payload or {}).keys())},
    )
    session.commit()
    return draft


def get_draft(session: Session, draft_id: uuid.UUID) -> IntakeDraft:
    draft = session.get(IntakeDraft, draft_id)
    if draft is None:
        raise DraftNotFound(str(draft_id))
    return draft


def patch_draft(session: Session, draft_id: uuid.UUID, patch: dict, actor: str | None = None) -> IntakeDraft:
    draft = get_draft(session, draft_id)
    if draft.state != DraftState.open.value:
        raise DraftNotOpen(f"draft is {draft.state}, not open")
    if draft.expires_at <= _now():
        draft.state = DraftState.expired.value
        session.commit()
        raise DraftNotOpen("draft expired before it was confirmed")

    draft.payload = _merge(draft.payload or {}, patch)
    draft.updated_at = _now()
    audit(
        session,
        entity_type="intake_draft",
        entity_id=str(draft.id),
        action="draft.updated",
        channel=draft.channel,
        actor=actor or draft.phone,
        payload={"fields": sorted(patch.keys())},
    )
    session.commit()
    return draft


def confirm_draft(session: Session, draft_id: uuid.UUID, actor: str | None = None) -> dict:
    """Validate the draft and write it to the record. Safe to call twice."""
    settings = get_settings()
    draft = session.execute(
        select(IntakeDraft).where(IntakeDraft.id == draft_id).with_for_update()
    ).scalar_one_or_none()
    if draft is None:
        raise DraftNotFound(str(draft_id))

    if draft.state == DraftState.confirmed.value:
        # A retried confirmation (WhatsApp redelivery, double tap) is not an error.
        vehicle = session.get(Vehicle, draft.result_vehicle_id)
        return _report(session, vehicle)

    if draft.state != DraftState.open.value:
        raise DraftNotOpen(f"draft is {draft.state}, not open")

    if draft.expires_at <= _now():
        draft.state = DraftState.expired.value
        session.commit()
        raise DraftNotOpen("draft expired before it was confirmed")

    payload = validate_payload(draft.payload or {})
    today = date.today()

    owner = session.execute(select(Owner).where(Owner.phone == payload["owner"]["phone"])).scalar_one_or_none()
    if owner is None:
        owner = Owner(phone=payload["owner"]["phone"], name=payload["owner"]["name"], language=payload["owner"]["language"])
        session.add(owner)
        session.flush()
    else:
        owner.name = payload["owner"]["name"] or owner.name
        owner.language = payload["owner"]["language"] or owner.language

    vehicle_in = payload["vehicle"]
    vehicle = session.execute(
        select(Vehicle).where(Vehicle.reg_number == vehicle_in["reg_number"])
    ).scalar_one_or_none()
    if vehicle is None:
        vehicle = Vehicle(owner_id=owner.id, **vehicle_in)
        session.add(vehicle)
        session.flush()
    else:
        for field in ("vehicle_class", "make", "model", "fuel_type", "registered_on"):
            value = vehicle_in.get(field)
            if value is not None:
                setattr(vehicle, field, value)
        if vehicle.owner_id != owner.id:
            vehicle.owner_id = owner.id

    source = SOURCE_BY_CHANNEL.get(draft.channel, Source.manual.value)
    for doc_in in payload["documents"]:
        subject_owner_id = owner.id if doc_in["doc_type"] == "licence" else None
        subject_vehicle_id = None if doc_in["doc_type"] == "licence" else vehicle.id

        # A newer document of the same type replaces the old one rather than
        # deleting it, so the history of what was on file stays readable.
        previous = session.execute(
            select(ComplianceDocument).where(
                ComplianceDocument.doc_type == doc_in["doc_type"],
                ComplianceDocument.is_active.is_(True),
                ComplianceDocument.vehicle_id == subject_vehicle_id,
                ComplianceDocument.owner_id == subject_owner_id,
            )
        ).scalars().all()
        for old in previous:
            old.is_active = False

        document = ComplianceDocument(
            vehicle_id=subject_vehicle_id,
            owner_id=subject_owner_id,
            doc_type=doc_in["doc_type"],
            identifier=doc_in["identifier"],
            issuer=doc_in["issuer"],
            valid_from=doc_in["valid_from"],
            valid_until=doc_in["valid_until"],
            is_active=True,
            source=source,
            confirmed_at=_now(),
        )
        session.add(document)
        session.flush()

        session.add(
            Reminder(
                document_id=document.id,
                due_on=compliance.reminder_date(document.valid_until, today, settings.due_soon_days),
                channel=Channel.whatsapp.value,
                status="pending",
            )
        )

    draft.state = DraftState.confirmed.value
    draft.confirmed_at = _now()
    draft.result_vehicle_id = vehicle.id
    audit(
        session,
        entity_type="vehicle",
        entity_id=str(vehicle.id),
        action="intake.confirmed",
        channel=draft.channel,
        actor=actor or draft.phone,
        payload={
            "draft_id": str(draft.id),
            "reg_number": vehicle.reg_number,
            "documents": [d["doc_type"] for d in payload["documents"]],
        },
    )
    session.commit()
    return _report(session, vehicle)


def add_document(
    session: Session,
    *,
    vehicle: Vehicle,
    doc: dict,
    channel: str,
    actor: str,
) -> ComplianceDocument:
    """Add a renewal to a vehicle already on record."""
    subject_owner_id = vehicle.owner_id if doc["doc_type"] == "licence" else None
    subject_vehicle_id = None if doc["doc_type"] == "licence" else vehicle.id

    previous = session.execute(
        select(ComplianceDocument).where(
            ComplianceDocument.doc_type == doc["doc_type"],
            ComplianceDocument.is_active.is_(True),
            ComplianceDocument.vehicle_id == subject_vehicle_id,
            ComplianceDocument.owner_id == subject_owner_id,
        )
    ).scalars().all()
    for old in previous:
        old.is_active = False

    document = ComplianceDocument(
        vehicle_id=subject_vehicle_id,
        owner_id=subject_owner_id,
        doc_type=doc["doc_type"],
        identifier=doc["identifier"],
        issuer=doc["issuer"],
        valid_from=doc["valid_from"],
        valid_until=doc["valid_until"],
        is_active=True,
        source=SOURCE_BY_CHANNEL.get(channel, Source.manual.value),
        confirmed_at=_now(),
    )
    session.add(document)
    session.flush()
    session.add(
        Reminder(
            document_id=document.id,
            due_on=compliance.reminder_date(document.valid_until, date.today(), get_settings().due_soon_days),
            channel=Channel.whatsapp.value,
        )
    )
    audit(
        session,
        entity_type="vehicle",
        entity_id=str(vehicle.id),
        action="document.added",
        channel=channel,
        actor=actor,
        payload={"doc_type": doc["doc_type"], "valid_until": doc["valid_until"].isoformat()},
    )
    session.commit()
    return document


def active_documents(session: Session, vehicle: Vehicle) -> list[ComplianceDocument]:
    docs = session.execute(
        select(ComplianceDocument).where(
            ComplianceDocument.is_active.is_(True),
            ComplianceDocument.vehicle_id == vehicle.id,
        )
    ).scalars().all()
    licence = session.execute(
        select(ComplianceDocument).where(
            ComplianceDocument.is_active.is_(True),
            ComplianceDocument.owner_id == vehicle.owner_id,
            ComplianceDocument.doc_type == "licence",
        )
    ).scalars().all()
    return list(docs) + list(licence)


def _report(session: Session, vehicle: Vehicle) -> dict:
    settings = get_settings()
    return compliance.build_report(vehicle, active_documents(session, vehicle), date.today(), settings.due_soon_days)


def vehicle_report(session: Session, vehicle: Vehicle) -> dict:
    return _report(session, vehicle)
