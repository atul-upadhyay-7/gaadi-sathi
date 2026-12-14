# Wiring in WhatsApp and Kipps

Nothing in the intake path knows what a WhatsApp message is. Two pieces of the
code are the whole seam, and a third is the door the data comes through.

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

## The webhook door

When the conversation has already happened somewhere else (a Kipps workflow, or
a WhatsApp bridge we run), the confirmed result arrives as a signed event:

```
POST /api/webhooks/intake
```

Three event types: `intake.confirmed`, `document.renewed`, `consent.recorded`.
Signature, replay window, idempotency and response codes are in
[the webhook contract](webhook-contract.md).

The event and a confirmed draft go through the same writer, `apply_intake()`, so
the two paths cannot drift: same validation, same document replacement rule,
same reminder queue, same audit trail.

## What the Kipps workflow has to provide

Kipps supplies the WhatsApp number, the conversation runtime and the LLM. Our
side supplies the record. So a Kipps workflow needs to do two things:

1. Collect the registration number, the insurance and PUC dates, and the owner's
   answer to "can we message you before these expire?".
2. Post that to `/api/webhooks/intake` as an `intake.confirmed` event, signed
   with the shared secret.

Kipps's own signing rules and event names are not documented, so the translation
step is not written yet. It is one function: take whatever Kipps sends, map it
to the body in the contract, sign it, post it. Nothing downstream changes.

## What the Kipps API documentation settles

From the OpenAPI spec at `https://backend.kipps.ai/api/schema/` (58 paths, 90
schemas), read on 13 December:

- **The number is the org's.** `/integrations/whatsapp-user/` stores the org's
  own Meta Cloud API credentials (`whatsapp_number`, `whatsapp_phone_no_id`,
  `whatsapp_account_id`, `whatsapp_access_token`, webhook token), with Freshchat
  as an alternative. No endpoint provisions a number.
- **Credits sit on the organization** (`available_credits`, `plan_name`,
  `whatsapp_integration_allowed`, `whatsapp_addon`), and a campaign auto-pauses
  with `paused_reason="credits"` when they run out.
- **There is no vision or OCR endpoint.** The only uploads are contact CSV and
  bulk text. Reading an RC photo is ours to build.
- **Hindi voice is documented for phone calls, not for WhatsApp.** The voicebot
  side carries `language_code`, `user_language`, `language_switch_mode` and
  Sarvam TTS; nothing documents transcribing a WhatsApp voice note.
- **Per-tenant config is real, in two layers:** the organization, and the chatbot
  (prompt, knowledge base, RAG pipeline, LLM key, lead webhook). Per-record
  extension is contacts custom fields, which filters can query as `custom_<id>`.
- **A workflow engine on Temporal** with an inbound webhook trigger
  (`POST /campaign/webhook/{campaign_uuid}/{node_id}/inbound/`), a graph
  validator, built-in follow-up, leads with `workflow_status`, and manual reply
  for human handoff.

## Still open

- **No API key.** The 13 December mail from `tech@kipps.ai` contains the docs
  link and nothing else: no key, no org id. Auth in the spec is an `apiKey` in
  an `Authorization` header, and the spec does not say whether the value is
  `Api-Key xxx` or `Bearer xxx`. Nothing can be called until that arrives.
- Whether the hackathon's 1,000 credits cover the WhatsApp add-on, and whether
  a test number is provided.
- Whether a Kipps WhatsApp agent forwards an inbound image or voice note to its
  model. The chatbot session endpoint has no schema in the spec, so this is
  unproven either way.
- Kipps's event names and signing rules for outbound webhooks. Until then the
  webhook here stays our own contract with our own signature.
