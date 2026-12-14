"""Data model: owners, vehicles, compliance documents, intake drafts, audit trail."""

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class DocType(str, enum.Enum):
    insurance = "insurance"
    puc = "puc"
    fitness = "fitness"
    road_tax = "road_tax"
    licence = "licence"


class VehicleClass(str, enum.Enum):
    two_wheeler = "two_wheeler"
    car = "car"
    commercial = "commercial"


class Source(str, enum.Enum):
    manual = "manual"
    rc_scan = "rc_scan"
    whatsapp = "whatsapp"
    kipps_cms = "kipps_cms"


class Channel(str, enum.Enum):
    manual = "manual"
    whatsapp = "whatsapp"
    kipps_cms = "kipps_cms"
    api = "api"


class DraftState(str, enum.Enum):
    open = "open"
    confirmed = "confirmed"
    abandoned = "abandoned"
    expired = "expired"


class Owner(Base):
    __tablename__ = "owners"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    phone: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str | None] = mapped_column(String(120))
    language: Mapped[str] = mapped_column(String(8), nullable=False, default="hi")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    vehicles: Mapped[list["Vehicle"]] = relationship(back_populates="owner")


class Vehicle(Base):
    __tablename__ = "vehicles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("owners.id", ondelete="CASCADE"), nullable=False)
    # Stored normalised (upper case, no spaces or hyphens); this is the natural key.
    reg_number: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    vehicle_class: Mapped[str] = mapped_column(String(16), nullable=False, default=VehicleClass.two_wheeler.value)
    make: Mapped[str | None] = mapped_column(String(80))
    model: Mapped[str | None] = mapped_column(String(80))
    fuel_type: Mapped[str | None] = mapped_column(String(20))
    registered_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    owner: Mapped[Owner] = relationship(back_populates="vehicles")
    documents: Mapped[list["ComplianceDocument"]] = relationship(back_populates="vehicle")


class ComplianceDocument(Base):
    """One document with an expiry. A licence belongs to the owner, the rest to a vehicle."""

    __tablename__ = "compliance_documents"
    __table_args__ = (
        CheckConstraint(
            "(vehicle_id IS NOT NULL) OR (owner_id IS NOT NULL)",
            name="ck_document_has_subject",
        ),
        Index(
            "uq_active_document_per_subject_type",
            "vehicle_id",
            "doc_type",
            unique=True,
            postgresql_where=text("is_active AND vehicle_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=True, index=True
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("owners.id", ondelete="CASCADE"), nullable=True, index=True
    )
    doc_type: Mapped[str] = mapped_column(String(16), nullable=False)
    identifier: Mapped[str | None] = mapped_column(String(80))
    issuer: Mapped[str | None] = mapped_column(String(120))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default=Source.manual.value)
    # Nothing counts as on record until this is set. Drafts never set it.
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    vehicle: Mapped[Vehicle | None] = relationship(back_populates="documents")
    owner: Mapped[Owner | None] = relationship()


class IntakeDraft(Base):
    """A staged intake. Partial data is collected here until someone confirms it."""

    __tablename__ = "intake_drafts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default=Channel.manual.value)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default=DraftState.open.value, index=True)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    result_vehicle_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditEvent(Base):
    """Append-only trail of what changed and through which channel."""

    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class Reminder(Base):
    """One nudge for one document at one stage of the cadence.

    A document gets a row per stage (30, 7 and 1 days before expiry), created
    when it is confirmed, so the whole cadence is visible and answerable before
    any of it is sent.
    """

    __tablename__ = "reminders"
    __table_args__ = (Index("ix_reminders_document_stage", "document_id", "stage"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compliance_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    due_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # Days before expiry this nudge belongs to: 30, 7 or 1.
    stage: Mapped[int] = mapped_column(Integer, nullable=False, default=30, server_default=text("30"))
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default=Channel.whatsapp.value)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ConsentPurpose(str, enum.Enum):
    reminders = "reminders"


class ConsentStatus(str, enum.Enum):
    granted = "granted"
    revoked = "revoked"


class Consent(Base):
    """One row per consent decision. The newest row for an owner and purpose wins.

    Append-only on purpose: "they agreed on 14 Dec, in these words" is the thing
    that has to survive, and a revoked consent is a new row, not an edit.
    """

    __tablename__ = "consents"
    __table_args__ = (Index("ix_consents_owner_purpose_created", "owner_id", "purpose", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("owners.id", ondelete="CASCADE"), nullable=False)
    purpose: Mapped[str] = mapped_column(String(24), nullable=False, default=ConsentPurpose.reminders.value)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    # What the owner actually said, so the record is not just a checkbox.
    evidence: Mapped[str | None] = mapped_column(Text)
    source_event_id: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    owner: Mapped[Owner] = relationship()


class WebhookEventStatus(str, enum.Enum):
    processed = "processed"
    failed = "failed"


class WebhookEvent(Base):
    """An inbound webhook event, keyed by the sender's idempotency key.

    A redelivered event that was already processed returns the stored response
    and writes nothing. A redelivered event that failed is retried.
    """

    __tablename__ = "webhook_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeliveryAttempt(Base):
    """One row per try at sending one reminder, whatever the outcome.

    The reminder keeps its own status; this table is the evidence: what was
    sent, in which language, through which channel, what the provider said, and
    why it failed. Retry timing is derived from these rows rather than stored on
    the reminder, so an attempt can never be forgotten.
    """

    __tablename__ = "delivery_attempts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reminder_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reminders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    provider_message_id: Mapped[str | None] = mapped_column(String(120))
    provider_response: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String(8), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
