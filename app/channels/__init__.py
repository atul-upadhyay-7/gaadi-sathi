"""Channel registry.

Adding WhatsApp or a Kipps workflow means writing one adapter and registering
it here. Nothing in intake, validation, compliance or the data model changes.
"""

from .base import ChannelReply, InboundMessage, IntakeChannel
from .manual import ManualChannel

_CHANNELS: dict[str, IntakeChannel] = {}


def register(channel: IntakeChannel) -> None:
    _CHANNELS[channel.name] = channel


def get_channel(name: str) -> IntakeChannel:
    try:
        return _CHANNELS[name]
    except KeyError:
        raise LookupError(f"no channel adapter registered for {name!r}") from None


register(ManualChannel())

__all__ = ["ChannelReply", "InboundMessage", "IntakeChannel", "get_channel", "register"]
