"""Two-step intake over HTTP: stage a draft, then confirm it."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..channels import InboundMessage, get_channel
from ..db import get_session
from ..intake import (
    DraftNotFound,
    DraftNotOpen,
    confirm_draft,
    get_draft,
    patch_draft,
)
from ..schemas import ConfirmRequest, DraftCreate, DraftPatch
from ..validation import FieldErrors

router = APIRouter(prefix="/api/intake", tags=["intake"])


def _draft_out(draft) -> dict:
    return {
        "id": str(draft.id),
        "channel": draft.channel,
        "phone": draft.phone,
        "state": draft.state,
        "payload": draft.payload,
        "expires_at": draft.expires_at.isoformat(),
        "confirmed_at": draft.confirmed_at.isoformat() if draft.confirmed_at else None,
        "result_vehicle_id": str(draft.result_vehicle_id) if draft.result_vehicle_id else None,
    }


@router.post("/drafts", status_code=201)
def stage_draft(body: DraftCreate, session: Session = Depends(get_session)) -> dict:
    """Stage an intake. Nothing is written to the vehicle record yet."""
    channel = get_channel(body.channel.value)
    message = InboundMessage(
        channel=body.channel.value,
        sender=body.payload.owner.phone,
        payload=body.payload.model_dump(mode="json"),
    )
    reply = channel.handle(session, message)
    draft = get_draft(session, reply.draft_id)
    return {**_draft_out(draft), "message": reply.text, "needs_confirmation": reply.needs_confirmation}


@router.get("/drafts/{draft_id}")
def read_draft(draft_id: uuid.UUID, session: Session = Depends(get_session)) -> dict:
    try:
        draft = get_draft(session, draft_id)
    except DraftNotFound:
        raise HTTPException(status_code=404, detail="draft not found") from None
    return _draft_out(draft)


@router.patch("/drafts/{draft_id}")
def update_draft(draft_id: uuid.UUID, body: DraftPatch, session: Session = Depends(get_session)) -> dict:
    try:
        draft = patch_draft(session, draft_id, body.payload)
    except DraftNotFound:
        raise HTTPException(status_code=404, detail="draft not found") from None
    except DraftNotOpen as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return _draft_out(draft)


@router.post("/drafts/{draft_id}/confirm")
def confirm(draft_id: uuid.UUID, body: ConfirmRequest | None = None, session: Session = Depends(get_session)) -> dict:
    """Write the staged data to the record. Repeat calls return the same result."""
    try:
        report = confirm_draft(session, draft_id, actor=(body.actor if body else None))
    except DraftNotFound:
        raise HTTPException(status_code=404, detail="draft not found") from None
    except DraftNotOpen as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except FieldErrors as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from None
    return {"confirmed": True, "vehicle": report}
