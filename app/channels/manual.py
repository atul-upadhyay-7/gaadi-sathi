"""Manual entry: the dashboard or an operator API call posts structured fields."""

from sqlalchemy.orm import Session

from ..intake import create_draft
from .base import ChannelReply, InboundMessage


def _describe(payload: dict) -> str:
    owner = payload.get("owner") or {}
    vehicle = payload.get("vehicle") or {}
    docs = payload.get("documents") or []
    lines = [
        f"Owner: {owner.get('name') or 'unnamed'} ({owner.get('phone')})",
        f"Vehicle: {vehicle.get('reg_number')} {vehicle.get('make') or ''} {vehicle.get('model') or ''}".strip(),
    ]
    for doc in docs:
        lines.append(f"{doc.get('doc_type')}: valid until {doc.get('valid_until')}")
    return "\n".join(lines)


class ManualChannel:
    name = "manual"

    def handle(self, session: Session, message: InboundMessage) -> ChannelReply:
        draft = create_draft(
            session,
            channel=self.name,
            phone=message.sender,
            payload=message.payload or {},
            actor=message.sender,
        )
        text = "Staged, not yet on record:\n" + _describe(draft.payload)
        return ChannelReply(
            draft_id=draft.id,
            state=draft.state,
            text=text,
            needs_confirmation=True,
        )
