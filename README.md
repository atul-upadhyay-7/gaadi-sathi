# Gaadi Sathi

Vehicle compliance intake for two-wheeler owners. An owner tells us the vehicle
and when its papers run out; we keep that on record and know what is due before
it lapses.

This is the day-1 build for the Kipps.AI Developer Hackathon (Season 2). It is a
working intake path with no Kipps dependency in the loop yet, so the WhatsApp
agent and the Kipps workflow can be wired in on top of a system that already
stores and checks real data.

## What runs today

- Two-step intake: a **draft** holds what was told, and nothing reaches the
  vehicle record until it is **confirmed**. Confirming twice is safe.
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
  WhatsApp nudge to read.
- An audit trail of every draft and confirmation, with the channel it came from.
- A dashboard that shows all of the above, and OpenAPI docs at `/docs`.

## Quick start

Needs Python 3.10+ and nothing else: no Docker, no hosted database.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
./scripts/run_local.sh
```

`run_local.sh` starts a local Postgres (through `pgserver`, data in `.pgdata`),
creates the tables, seeds three sample vehicles and serves the app on
http://127.0.0.1:8000.

To point at a hosted Postgres instead, set `DATABASE_URL` and run
`python3 scripts/init_db.py` once. Nothing else changes: the app only reads the
URL.

## Layout

```
app/
  main.py            FastAPI app, routers, dashboard mount
  models.py          owners, vehicles, compliance_documents, intake_drafts,
                     reminders, audit_events
  schemas.py         request/response shapes
  validation.py      normalisation and the rules that reject bad input
  compliance.py      expiry maths and the vehicle status report
  intake.py          stage a draft, confirm it, add a renewal
  channels/          the seam a WhatsApp or Kipps adapter plugs into
  routers/           health, intake, vehicles, reminders
  static/index.html  the dashboard
scripts/             dev database, table creation, seed, run script
tests/               pytest, run against a real Postgres
docs/                data model, and how the WhatsApp agent plugs in
```

## API

| Method | Path | What it does |
| --- | --- | --- |
| POST | `/api/intake/drafts` | Stage an intake; nothing saved yet |
| PATCH | `/api/intake/drafts/{id}` | Add or correct fields on a staged draft |
| POST | `/api/intake/drafts/{id}/confirm` | Validate and write it to the record |
| GET | `/api/vehicles` | Every vehicle with its documents and status |
| GET | `/api/vehicles/{reg}` | One vehicle, full report |
| GET | `/api/vehicles/{reg}/status` | Just the status line |
| POST | `/api/vehicles/{reg}/documents` | Add a renewal |
| GET | `/api/reminders/due?within_days=30` | The nudge queue |
| GET | `/health` | Liveness plus row counts |

## Tests

```bash
python3 -m pytest tests -q
```

13 tests, run against a real Postgres (`gaadi_sathi_test`, created by
`scripts/dev_db.py`), so the partial unique index and the JSONB column are
exercised rather than assumed.

## Not built yet, on purpose

- **No Kipps calls.** The hackathon access mail has not arrived, so nothing here
  depends on their API. The adapter seam is described in
  `docs/wiring-whatsapp-and-kipps.md`.
- **No WhatsApp transport.** The intake flow is channel-agnostic; a WhatsApp
  webhook needs one adapter, not a rewrite.
- **Reminders are queued, not sent.** The queue is the contract; delivery is a
  later step.
- **No OCR.** Reading an RC photo needs either Kipps or a separate OCR service.
- **No auth.** Single-user local build; a real deployment needs it before the
  dashboard is exposed.
- **No migrations tool yet.** Tables are created with SQLAlchemy `create_all`.
  Alembic belongs here before the first schema change after launch.
