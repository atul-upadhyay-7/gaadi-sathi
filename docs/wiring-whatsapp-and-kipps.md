# Wiring in WhatsApp and Kipps

Nothing in the intake path knows what a WhatsApp message is. Two pieces of the
code are the whole seam.

## The channel seam

`app/channels/base.py` defines two things:

```python
@dataclass
class InboundMessage:
    channel: str          # "whatsapp", "kipps_cms", ...
    sender: str           # the phone number the message came from
    text: str | None = None
    payload: dict | None = None   # structured data, when the sender has it
    meta: dict = field(default_factory=dict)

class IntakeChannel(Protocol):
    name: str
    def handle(self, session: Session, message: InboundMessage) -> ChannelReply: ...
```

`app/channels/manual.py` is the only implementation today: it takes a structured
payload and stages it. A WhatsApp adapter is the same shape:

1. `handle()` looks up an open draft for `message.sender` (or creates one).
2. It turns the text into a partial payload: a registration number, a date, a
   document type. Anything it cannot parse stays missing.
3. It calls `patch_draft()` and replies with what it understood, asking for the
   next missing field.
4. When the user says yes, it calls `confirm_draft()`, which validates and
   writes. A repeated "yes" returns the same vehicle instead of a duplicate.

Register the adapter in `app/channels/__init__.py`; the routers, validation,
compliance rules and tables are untouched.

## What the Kipps workflow needs to provide

Kipps supplies the WhatsApp number, the conversation runtime and the LLM. Our
side supplies the record. So the Kipps workflow calls two HTTP endpoints:

```
POST /api/intake/drafts          { "channel": "kipps_cms", "payload": {...} }
POST /api/intake/drafts/{id}/confirm
```

Both already exist and are exercised by the tests. A Kipps workflow that collects
a registration number and two dates and then posts the payload is enough for the
first end-to-end demo.

## Open questions that need Kipps access

These are the reasons day 1 has no Kipps code in it:

- Whether the hackathon's 1,000 credits cover a WhatsApp number, and whether
  Kipps provides the number or we bring one.
- Whether Kipps can read an RC photo (registration number, expiry dates) or
  whether OCR is ours to do.
- Whether Hindi voice notes can be transcribed inside Kipps, which decides
  whether the "Hindi voice reminder" part of the pitch is a workflow step or an
  integration we build.
- How the Kipps CMS holds per-tenant configuration, since the insurance-agent
  resale model needs more than one agency on the same system.

Until those are answered, the intake path stays the part we control, and it runs
without them.
