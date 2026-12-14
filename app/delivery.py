"""The outbound seam: one adapter per way of actually reaching an owner.

Adding WhatsApp through Kipps means writing one adapter. Nothing in the worker,
the queue or the record changes.

Two adapters are real today:

- ``outbox`` writes each message to a file. Deterministic, no network, and what
  the tests use.
- ``ntfy`` posts to a free ntfy.sh topic, so a nudge genuinely lands somewhere a
  person can open and read. It needs no account and no card. The topic is the
  destination and the only secret: anyone who knows it can read the messages, so
  it is for synthetic demo records only, never a real owner's data.

``kipps`` is deliberately not implemented. There is no API key yet and no
documented send contract, so it raises rather than pretending to send.
"""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .config import get_settings


class DeliveryNotConfigured(Exception):
    """The chosen channel cannot send yet, and says so instead of faking it."""


@dataclass
class OutboundMessage:
    recipient: str
    text: str
    title: str | None = None
    meta: dict = field(default_factory=dict)


@dataclass
class SendResult:
    ok: bool
    provider_message_id: str | None = None
    response: dict = field(default_factory=dict)
    error: str | None = None


class OutboxChannel:
    """Append the message to a JSON-lines file. Nothing leaves the machine."""

    name = "outbox"

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def send(self, message: OutboundMessage) -> SendResult:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(
            {"to": message.recipient, "title": message.title, "text": message.text, "meta": message.meta},
            ensure_ascii=False,
        )
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        count = sum(1 for _ in self.path.open(encoding="utf-8"))
        return SendResult(ok=True, provider_message_id=f"outbox-{count}", response={"path": str(self.path)})


class NtfyChannel:
    """Post to an ntfy.sh topic: a real push a person can see on a phone or a page."""

    name = "ntfy"

    def __init__(self, topic: str, base_url: str = "https://ntfy.sh", timeout: int = 10):
        if not topic:
            raise DeliveryNotConfigured(
                "ntfy needs a topic: set NTFY_TOPIC, and treat it as the destination for demo records only"
            )
        self.topic = topic
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def send(self, message: OutboundMessage) -> SendResult:
        # The JSON publish form, not headers: an HTTP header cannot carry a
        # Devanagari title, and the nudge is written in the owner's language.
        body = json.dumps(
            {
                "topic": self.topic,
                "message": message.text,
                "title": message.title or "",
                "tags": ["warning"],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/",
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "gaadi-sathi-worker/1.0"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read() or b"{}")
        except Exception as exc:  # noqa: BLE001 - a channel must never take the worker down
            return SendResult(ok=False, error=f"{type(exc).__name__}: {exc}")
        if not payload.get("id"):
            return SendResult(ok=False, response=payload, error="ntfy accepted the call but returned no message id")
        return SendResult(ok=True, provider_message_id=payload["id"], response=payload)


class KippsChannel:
    """The WhatsApp leg. Blocked on the API key and a documented send contract."""

    name = "kipps"

    def send(self, message: OutboundMessage) -> SendResult:
        raise DeliveryNotConfigured(
            "Kipps sending is not wired: no API key yet, and the spec documents no send endpoint "
            "or signing rule. The translation function goes here once both exist."
        )


def get_channel(name: str | None = None):
    settings = get_settings()
    chosen = (name or settings.delivery_channel or "outbox").lower()
    if chosen == "outbox":
        return OutboxChannel(settings.delivery_outbox_path)
    if chosen == "ntfy":
        return NtfyChannel(settings.ntfy_topic, settings.ntfy_base_url)
    if chosen == "kipps":
        return KippsChannel()
    raise DeliveryNotConfigured(f"unknown delivery channel {chosen!r}: use outbox, ntfy or kipps")
