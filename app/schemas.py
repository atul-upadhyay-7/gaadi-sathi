"""Request/response shapes for the HTTP API."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from .models import Channel, DocType, VehicleClass


class OwnerIn(BaseModel):
    phone: str = Field(description="Owner's mobile number; 10 digits or E.164")
    name: str | None = None
    language: str | None = Field(default="hi", description="Reminder language, e.g. hi or en")


class VehicleIn(BaseModel):
    reg_number: str = Field(description="Registration number, spaces and hyphens are fine")
    vehicle_class: VehicleClass | None = VehicleClass.two_wheeler
    make: str | None = None
    model: str | None = None
    fuel_type: str | None = None
    registered_on: date | None = None


class DocumentIn(BaseModel):
    doc_type: DocType
    identifier: str | None = Field(default=None, description="Policy / certificate number")
    issuer: str | None = None
    valid_from: date | None = None
    valid_until: date


class IntakePayload(BaseModel):
    owner: OwnerIn
    vehicle: VehicleIn
    documents: list[DocumentIn] = []
    consent: "ConsentIn | None" = None


class DraftCreate(BaseModel):
    channel: Channel = Channel.manual
    payload: IntakePayload


class DraftPatch(BaseModel):
    payload: dict[str, Any] = Field(
        description="Any subset of the intake payload; sections are merged into the draft"
    )


class ConfirmRequest(BaseModel):
    actor: str | None = Field(default=None, description="Who confirmed it, for the audit trail")


class DraftOut(BaseModel):
    id: UUID
    channel: str
    phone: str
    state: str
    payload: dict[str, Any]
    expires_at: Any
    confirmed_at: Any | None
    result_vehicle_id: UUID | None


class ConsentIn(BaseModel):
    reminders: bool = Field(description="Did the owner agree to reminder messages?")
    evidence: str | None = Field(default=None, description="What they said, in their words")
    language: str | None = Field(default=None, description="Reminder language, e.g. hi or en")


class WebhookEventIn(BaseModel):
    event_id: str = Field(
        min_length=1,
        max_length=120,
        description="The sender's idempotency key: one value per real event, reused on redelivery",
    )
    event: str = Field(description="intake.confirmed or document.renewed")
    source: Channel = Field(default=Channel.kipps_cms, description="Which channel this event came from")
    occurred_at: datetime | None = Field(default=None, description="When the event happened upstream")
    data: dict[str, Any] = Field(default_factory=dict, description="The event body, shaped by the event type")
