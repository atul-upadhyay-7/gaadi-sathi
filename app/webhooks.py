"""The verified webhook boundary.

Three checks happen before anything is written: the signature against a shared
secret, the timestamp for replay, and the sender's event id for a previous
delivery. Only then does the event reach the record.

Nothing here knows Kipps event names or signing rules. The Kipps API spec does
not document either, so this is our own contract (docs/webhook-contract.md) and
the Kipps side is a translation step in front of it.
"""

import hashlib
import hmac
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import intake
from .models import Owner, Vehicle, WebhookEvent, WebhookEventStatus
from .schemas import WebhookEventIn
from .validation import FieldErrors, is_valid_phone, normalize_phone, normalize_reg_number, validate_payload

SIGNATURE_HEADER = "X-Gaadi-Signature"
TIMESTAMP_HEADER = "X-Gaadi-Timestamp"

SUPPORTED_EVENTS = ("intake.confirmed", "document.renewed", "consent.recorded")


class SignatureError(Exception):
    """The call could not be proven to come from the holder of the secret."""

    def __init__(self, reason: str, status_code: int = 401):
        self.reason = reason
        self.status_code = status_code
        super().__init__(reason)


class EventError(Exception):
    """A well-signed event that cannot be processed as sent."""

    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self.body = body
        super().__init__(str(body))


def sign(secret: str, timestamp: int, body: bytes) -> str:
    """What the sender must produce: sha256=<hex> over b"<timestamp>.<body>"."""
    message = str(timestamp).encode() + b"." + body
    return "sha256=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify_signature(
    *,
    secret: str,
    timestamp: str | None,
    signature: str | None,
    body: bytes,
    tolerance_seconds: int,
    now: int | None = None,
) -> None:
    """Raise SignatureError unless this body was signed with the secret just now."""
    if not timestamp or not signature:
        raise SignatureError("missing signature headers")
    try:
        sent_at = int(timestamp)
    except ValueError:
        raise SignatureError("timestamp must be unix seconds") from None

    current = now if now is not None else int(datetime.now(timezone.utc).timestamp())
    if abs(current - sent_at) > tolerance_seconds:
        raise SignatureError("timestamp outside the accepted window", status_code=409)

    if not hmac.compare_digest(sign(secret, sent_at, body), signature):
        raise SignatureError("signature does not match the body")


def handle_event(session: Session, *, event: WebhookEventIn, body: bytes) -> tuple[int, dict]:
    """Process one event idempotently. Returns the HTTP status and response body."""
    if event.event not in SUPPORTED_EVENTS:
        raise EventError(
            422,
            {
                "error": "unknown_event",
                "event": event.event,
                "supported": list(SUPPORTED_EVENTS),
            },
        )

    digest = hashlib.sha256(body).hexdigest()
    row = session.execute(
        select(WebhookEvent).where(WebhookEvent.event_id == event.event_id).with_for_update()
    ).scalar_one_or_none()

    if row is None:
        row = WebhookEvent(
            event_id=event.event_id,
            event_type=event.event,
            source=event.source.value,
            payload_hash=digest,
            payload=event.data,
            status=WebhookEventStatus.failed.value,
            attempts=0,
        )
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
        except IntegrityError:
            # Another delivery of the same event won the race; take its row.
            row = session.execute(
                select(WebhookEvent).where(WebhookEvent.event_id == event.event_id).with_for_update()
            ).scalar_one()

    if row.payload_hash != digest:
        raise EventError(
            409,
            {
                "error": "event_id_reused_with_a_different_payload",
                "event_id": event.event_id,
                "detail": "one event id per real event; send a new id for a changed payload",
            },
        )

    if row.status == WebhookEventStatus.processed.value:
        row.duplicates += 1
        session.commit()
        return 200, {**row.response_body, "duplicate": True}

    row.attempts += 1
    try:
        result = _dispatch(session, event)
    except FieldErrors as exc:
        row.status = WebhookEventStatus.failed.value
        row.response_status = 422
        row.response_body = {"event_id": event.event_id, "status": "rejected", "errors": exc.errors}
        session.commit()
        return 422, row.response_body

    row.status = WebhookEventStatus.processed.value
    row.processed_at = datetime.now(timezone.utc)
    row.response_status = 200
    row.response_body = result
    session.commit()
    return 200, result


def _dispatch(session: Session, event: WebhookEventIn) -> dict:
    channel = event.source.value
    actor = f"webhook:{channel}"
    data = dict(event.data or {})

    if event.event == "intake.confirmed":
        vehicle = intake.apply_intake(
            session,
            payload=data,
            channel=channel,
            actor=actor,
            source_event_id=event.event_id,
        )
    elif event.event == "document.renewed":
        vehicle = _apply_document_renewed(
            session, data=data, channel=channel, actor=actor, event_id=event.event_id
        )
    else:
        return _apply_consent(session, event, data, channel)

    report = intake.vehicle_report(session, vehicle)
    return {
        "event_id": event.event_id,
        "status": "processed",
        "duplicate": False,
        "vehicle_id": report["vehicle_id"],
        "reg_number": report["reg_number"],
        "overall_status": report["overall_status"],
        "next_due": report["next_due"],
        "consent": intake.consent_status(session, vehicle.owner_id),
    }


def _apply_document_renewed(session: Session, *, data: dict, channel: str, actor: str, event_id: str) -> Vehicle:
    reg = normalize_reg_number(data.get("reg_number"))
    if not reg:
        raise FieldErrors(["vehicle.reg_number: required"])

    vehicle = session.execute(select(Vehicle).where(Vehicle.reg_number == reg)).scalar_one_or_none()
    if vehicle is None:
        raise FieldErrors(
            [f"vehicle.reg_number: no vehicle on record for {reg}; send intake.confirmed first"]
        )

    payload = validate_payload(
        {
            "owner": {"phone": vehicle.owner.phone, "name": vehicle.owner.name},
            "vehicle": {"reg_number": reg},
            "documents": [data.get("document") or {}],
            "consent": data.get("consent"),
        },
        require_documents=False,
    )
    intake.add_document(session, vehicle=vehicle, doc=payload["documents"][0], channel=channel, actor=actor, commit=False)
    if payload.get("consent"):
        intake.record_consent(
            session,
            owner=vehicle.owner,
            reminders=payload["consent"]["reminders"],
            channel=channel,
            evidence=payload["consent"].get("evidence"),
            source_event_id=event_id,
            language=payload["consent"].get("language"),
        )
    return vehicle


def _apply_consent(session: Session, event: WebhookEventIn, data: dict, channel: str) -> dict:
    """Record an opt-in or an opt-out without touching any document."""
    consent_in = data.get("consent")
    if not isinstance(consent_in, dict) or not isinstance(consent_in.get("reminders"), bool):
        raise FieldErrors(["consent.reminders: expected true or false"])

    phone = normalize_phone(data.get("phone"))
    if not phone or not is_valid_phone(phone):
        raise FieldErrors(["owner.phone: a usable phone number is required"])

    owner = session.execute(select(Owner).where(Owner.phone == phone)).scalar_one_or_none()
    if owner is None:
        raise FieldErrors([f"owner.phone: no owner on record for {phone}"])

    consent = intake.record_consent(
        session,
        owner=owner,
        reminders=consent_in["reminders"],
        channel=channel,
        evidence=consent_in.get("evidence"),
        source_event_id=event.event_id,
        language=consent_in.get("language"),
    )
    return {
        "event_id": event.event_id,
        "status": "processed",
        "duplicate": False,
        "phone": owner.phone,
        "consent": consent.status,
    }
