"""The seam where a conversation channel plugs into intake.

A channel adapter does two things: turn whatever arrived into a staged draft,
and say what to send back. The intake service underneath does not know or care
whether the message came from the dashboard, WhatsApp or a Kipps workflow.
"""

import uuid
from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy.orm import Session


@dataclass
class InboundMessage:
    channel: str
    sender: str
    text: str | None = None
    payload: dict | None = None
    meta: dict = field(default_factory=dict)


@dataclass
class ChannelReply:
    draft_id: uuid.UUID | None
    state: str
    text: str
    needs_confirmation: bool


class IntakeChannel(Protocol):
    name: str

    def handle(self, session: Session, message: InboundMessage) -> ChannelReply:
        """Stage what arrived and return what should be sent back."""
        ...
