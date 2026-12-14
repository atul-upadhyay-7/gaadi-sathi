"""Verified webhook intake: a channel posts confirmed data here."""

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_session
from ..schemas import WebhookEventIn
from ..webhooks import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    EventError,
    SignatureError,
    handle_event,
    verify_signature,
)

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


@router.post("/intake")
async def intake_webhook(request: Request, session: Session = Depends(get_session)):
    """Accept one signed event. Duplicate delivery is safe and returns the first result."""
    settings = get_settings()
    if not settings.webhook_secret:
        raise HTTPException(
            status_code=503,
            detail="webhook closed: WEBHOOK_SECRET is not set, so no event can be verified",
        )

    body = await request.body()
    try:
        verify_signature(
            secret=settings.webhook_secret,
            timestamp=request.headers.get(TIMESTAMP_HEADER),
            signature=request.headers.get(SIGNATURE_HEADER),
            body=body,
            tolerance_seconds=settings.webhook_tolerance_seconds,
        )
    except SignatureError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason) from None

    try:
        raw = json.loads(body or b"{}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="body is not valid JSON") from None
    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object")

    try:
        event = WebhookEventIn(**raw)
    except ValidationError as exc:
        errors = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
        raise HTTPException(status_code=422, detail={"errors": errors}) from None

    try:
        status_code, payload = handle_event(session, event=event, body=body)
    except EventError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.body)
    return JSONResponse(status_code=status_code, content=payload)
