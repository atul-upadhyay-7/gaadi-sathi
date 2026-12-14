# Gaadi Sathi

Vehicle compliance intake for two-wheeler owners. An owner tells us the vehicle
and when its papers run out; we keep that on record and know what is due before
it lapses.

This is the day-2 build for the Kipps.AI Developer Hackathon (Season 2): the
intake path now takes confirmed data from a verified webhook as well as the
dashboard, keeps the owner's consent on record, and is safe to deliver the same
event twice.

## What runs today

- Two-step intake: a **draft** holds what was told, and nothing reaches the
  vehicle record until it is **confirmed**. Confirming twice is safe.
- **A verified webhook** (`POST /api/webhooks/intake`) for confirmed data from a
  WhatsApp bridge or a Kipps workflow: HMAC-SHA256 signature over
  `<timestamp>.<body>`, a replay window, and the sender's `event_id` as the
  idempotency key. See [the contract](docs/webhook-contract.md).
- **Create, update and duplicate are all handled:** a first event creates the
  vehicle, a later event replaces the active expiry and retires the old reminder,
  and a redelivered event returns the first answer and writes nothing.
- **Consent is stored, not assumed:** who agreed to reminders, in what words,
  through which channel, and when. No granted consent means the owner is never
  listed as due. An opt-out is its own event and its own row.
- Validation that refuses bad data before it is stored: Indian registration
  formats (including the BH series), phone normalisation to E.164, expiry dates
  that are in the past by a typo, a document given twice in one intake.
- Insurance and PUC are required to put a vehicle on record; a driving licence
  can be attached to the owner.
- Expiry status per document: `expired`, `due_soon` (inside 30 days, configurable)
  or `ok`, plus a list of documents a vehicle is missing.
- Renewals replace the active document instead of overwriting it, so the old
  record stays readable.
- A reminder queue: one row per document, due 30 days before expiry, ready for a
  WhatsApp nudge to read. Only owners who agreed are listed.
- An audit trail of every draft, confirmation, document and consent change, with
  the channel it came from.
- A dashboard that shows all of the above, and OpenAPI docs at `/docs`.

## Quick start

Needs Python 3.10+ and nothing else: no Docker, no hosted database.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export WEBHOOK_SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
./scripts/run_local.sh
```

`run_local.sh` starts a local Postgres (through `pgserver`, data in `.pgdata`),
creates the tables, seeds three sample vehicles and serves the app on
http://127.0.0.1:8000. Without `WEBHOOK_SECRET` the app still runs; the webhook
answers `503` and accepts nothing.

To point at a hosted Postgres instead, set `DATABASE_URL` and run
`python3 scripts/init_db.py` once. Nothing else changes: the app only reads the
URL.

### Watch the webhook work

With the server running in one terminal:

```bash
WEBHOOK_SECRET=dev-secret python3 scripts/demo_webhook.py
```

It posts synthetic, signed events: a create, the same event twice, an update
that renews the insurance, a reused event id with a different body, a renewal
for a vehicle that is not on record, an opt-out, a wrong secret and a stale
timestamp. Every record in it is invented.

## Layout

```
app/
  main.py            FastAPI app, routers, dashboard mount
  models.py          owners, vehicles, compliance_documents, intake_drafts,
                     reminders, consents, webhook_events, audit_events
  schemas.py         request/response shapes
  validation.py      normalisation and the rules that reject bad input
  compliance.py      expiry maths and the vehicle status report
  intake.py          stage a draft, confirm it, apply a confirmed intake
  webhooks.py        signature check, replay window, idempotency, dispatch
  channels/          the seam a WhatsApp or Kipps adapter plugs into
  routers/           health, intake, vehicles, reminders, webhooks
  static/index.html  the dashboard
scripts/             dev database, table creation, seed, run script, webhook demo
tests/               pytest, run against a real Postgres
docs/                data model, webhook contract, how the WhatsApp agent plugs in
```

## API

| Method | Path | What it does |
| --- | --- | --- |
| POST | `/api/intake/drafts` | Stage an intake; nothing saved yet |
| PATCH | `/api/intake/drafts/{id}` | Add or correct fields on a staged draft |
| POST | `/api/intake/drafts/{id}/confirm` | Validate and write it to the record |
| POST | `/api/webhooks/intake` | One signed event: create, update, renewal or consent |
| GET | `/api/vehicles` | Every vehicle with its documents and status |
| GET | `/api/vehicles/{reg}` | One vehicle, full report |
| GET | `/api/vehicles/{reg}/status` | Just the status line |
| POST | `/api/vehicles/{reg}/documents` | Add a renewal |
| GET | `/api/reminders/due?within_days=30` | The nudge queue, consented owners only |
| GET | `/health` | Liveness plus row counts |

## Tests

```bash
python3 -m pytest tests -q
```

26 tests, run against a real Postgres (`gaadi_sathi_test`, created by
`scripts/dev_db.py`), so the partial unique index and the JSONB columns are
exercised rather than assumed. The webhook tests sign real bodies with the test
secret, so the signature path is tested rather than bypassed.

## Not built yet, on purpose

- **No Kipps calls.** The 13 December access mail contains the API documentation
  link and no API key, so nothing here depends on their API. The adapter seam is
  described in `docs/wiring-whatsapp-and-kipps.md`.
- **No WhatsApp transport.** The webhook is the door; a WhatsApp bridge that
  signs and posts to it is the next piece.
- **Reminders are queued, not sent.** The queue and the consent rule are in
  place; delivery is a later step.
- **No OCR.** Reading an RC photo needs either Kipps (no vision endpoint in the
  spec) or a separate OCR service.
- **No auth.** Single-user local build; a real deployment needs it before the
  dashboard is exposed.
- **No migrations tool yet.** Tables are created with SQLAlchemy `create_all`.
  Alembic belongs here before the first schema change after launch.
