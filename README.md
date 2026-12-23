# Gaadi Sathi

Vehicle compliance intake for two-wheeler owners. An owner tells us the vehicle
and when its papers run out; we keep that on record, know what is due before it
lapses, and nudge the owner in their own language before it does.

Built for the Kipps.AI Developer Hackathon (Season 2). Day 1 was the intake
path, day 2 the verified webhook and consent, day 3 the send path, and this
finishes it: a 30/7/1-day cadence with a stage per reminder, a scheduler that
runs the worker on its own, and a dashboard that shows where every nudge sits.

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
  through which channel, and when. No granted consent means no message.
- **A worker sends the nudges** (`python3 -m app.worker`): it takes what is due
  today, writes the message in the owner's language (Hindi or English), sends it
  through the configured channel, and records every attempt with its outcome.
  Failures are retried with a doubling backoff and given up on after a set number
  of tries. An opt-out cancels the pending nudges before anything is sent. See
  [the send path](docs/delivery.md).
- **A 30/7/1-day cadence**, one reminder row per stage, created when the document
  is confirmed, so the whole schedule is visible before any of it goes out. A
  stage that is already in the past when the document arrives becomes one
  catch-up nudge today instead of three at once.
- **A scheduler** (`python3 -m app.scheduler`, or `scripts/run_scheduler.sh`)
  that runs the worker on its own, logs a JSON line per pass, stops cleanly on
  SIGTERM, and takes a Postgres advisory lock so two runs can never double-send.
  A systemd unit and a cron line are in `deploy/`.
- **One channel is wired for real:** a free ntfy.sh topic, so a nudge actually
  lands somewhere a person can open and read. The Kipps WhatsApp leg is an
  adapter that refuses to pretend until there is a key and a documented send
  contract.
- **Every licence expiry reaches the queue.** A licence hangs off the owner, not
  the vehicle, and the old queue joined through the vehicle, so licence nudges
  never fired. The queue now resolves both subjects.
- Validation that refuses bad data before it is stored: Indian registration
  formats (including the BH series), phone normalisation to E.164, expiry dates
  that are in the past by a typo, a document given twice in one intake.
- Insurance and PUC are required to put a vehicle on record; a driving licence
  can be attached to the owner.
- Expiry status per document: `expired`, `due_soon` (inside 30 days, configurable)
  or `ok`, plus a list of documents a vehicle is missing.
- An audit trail of every draft, confirmation, document and consent change, with
  the channel it came from, plus a delivery log of every send attempt.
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

### Watch the whole path work

With the server running in one terminal:

```bash
# synthetic owners in, queue, dry run, real send, and the delivery log
WEBHOOK_SECRET=dev-secret DELIVERY_CHANNEL=ntfy NTFY_TOPIC=my-topic \
    python3 scripts/demo_send.py

# just the worker, on the data already there
python3 -m app.worker --once --dry-run
DELIVERY_CHANNEL=ntfy NTFY_TOPIC=my-topic python3 -m app.worker --once
```

`--dry-run` prints exactly what would go out, in each owner's language, and
changes nothing. `--today 2026-12-20` moves the clock for the due calculation.

Every record in the demos is invented. Nothing is sent to a real number: the
demo channel is an ntfy topic, and anyone who knows the topic can read it, so it
is for synthetic data only.

## Layout

```
app/
  main.py            FastAPI app, routers, dashboard mount
  models.py          owners, vehicles, compliance_documents, intake_drafts,
                     reminders, consents, webhook_events, delivery_attempts,
                     audit_events
  schemas.py         request/response shapes
  validation.py      normalisation and the rules that reject bad input
  compliance.py      expiry maths and the vehicle status report
  intake.py          stage a draft, confirm it, apply a confirmed intake
  webhooks.py        signature check, replay window, idempotency, dispatch
  queue.py           what is due, for the dashboard and the worker
  render.py          the nudge, in the owner's language
  delivery.py        the outbound seam: outbox, ntfy, kipps
  worker.py          one pass over the queue: send, record, retry
  scheduler.py       run the worker on a cadence, one JSON log line per pass
  channels/          the seam a WhatsApp or Kipps adapter plugs into
  routers/           health, intake, vehicles, reminders, webhooks
  static/index.html  the dashboard
deploy/              systemd unit and a cron line for the scheduler
scripts/             dev database, migrations, seed, run, scheduler, demos,
                     kipps_sync.py (the Kipps contact and stage bridge)
tests/               pytest, run against a real Postgres
docs/                data model, webhook contract, send path, WhatsApp wiring,
                     Kipps integration and the video script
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
| GET | `/api/reminders/due?within_days=30` | The queue, consented owners only |
| GET | `/api/reminders/attempts` | Every send attempt and what the channel said |
| GET | `/api/reminders/stages` | Every stage of every reminder, with its status |
| GET | `/health` | Liveness plus row counts |

## Tests

```bash
python3 -m pytest tests -q
```

47 tests, run against a real Postgres (`gaadi_sathi_test`, created by
`scripts/dev_db.py`), so the partial unique index and the JSONB columns are
exercised rather than assumed. The webhook tests sign real bodies, and the worker
tests run the real loop against a recording channel, so the signature path and
the retry path are tested rather than bypassed.

## How Gaadi Sathi uses Kipps.AI

Gaadi Sathi keeps the record and decides what is due. Kipps.AI is where the owner
lives: the contact, the tags a campaign filters on, the stage a human reads, and
the agent that holds the conversation.

- **The agent.** A Kipps chat agent called **Gaadi Sathi** carries the intake
  conversation: registration number, insurance expiry, PUC expiry and consent,
  one question at a time, in the owner's language, and no reminder without
  consent.
- **The contact.** Custom fields on a Kipps contact hold the record (Registration
  Number, Insurance Expiry, PUC Expiry, Consent On File) plus a **Reminder Stage**
  a human can read: `scheduled`, `reminder_30d_sent`, `reminder_7d_sent`,
  `reminder_1d_sent`, `renewed`, `opted_out`.
- **The tags.** `gaadi-sathi`, `insurance-due`, `puc-due`, `consent-granted`,
  `renewal-handover`. A campaign audience is a tag filter, so the tag decides who
  a follow-up reaches.
- **The bridge.** `scripts/kipps_sync.py` reads this app's own queue
  (`/api/reminders/stages`), works out the stage from how many days are left, and
  upserts the Kipps contact with its fields, tags and stage. It sends nothing.
- **The campaigns and their workflows.** Two campaigns over the `gaadi-sathi` tag,
  each with a built-in follow-up (7 days and 24 hours) and a workflow: Contact
  trigger, Lead Qualification, a Router on consent, and a Write Back to CRM step
  that posts to our signed webhook. Kipps' own workflow check accepts both. They
  are not started, and they show Setup Status "Incomplete" for one reason: there is
  no WhatsApp agent to attach.

What is wired, what is not, the endpoint behind each step, and the one check that
proves the WhatsApp leg is missing: `docs/kipps-integration.md`.

```bash
export KIPPS_API_KEY=...        # Developers > Generate API Key in the Kipps dashboard
export GAADI_API=http://127.0.0.1:8000
python3 scripts/kipps_sync.py --dry-run
```

## Not built yet, on purpose

- **No WhatsApp send.** Kipps will not create a WhatsApp agent without a connected
  WhatsApp Business number, and that connection is not made: it is a paid plan
  (999 credits a month after a free 30 days) and Meta takes 24 to 72 hours to
  approve the display name. So nothing leaves Kipps as a WhatsApp message. The
  Kipps side stops at the contact, the tags and the stage. Details and the exact
  check are in `docs/kipps-integration.md`.
- **No inbound webhook from Kipps.** Kipps' own signing rules and event names are
  not in their spec, so the translation function described in
  `docs/wiring-whatsapp-and-kipps.md` is still unwritten. Our own signed webhook
  (`POST /api/webhooks/intake`) is live and tested.
- **No delivery receipts.** The attempt keeps the provider's message id; nothing
  reads back whether it was opened.
- **No per-owner quiet hours or rate limits.** One pass sends every nudge that is
  due; a real owner base needs a cap per hour and a send window.
- **No OCR.** Reading an RC photo needs either Kipps (no vision endpoint in the
  spec) or a separate OCR service.
- **No auth.** Single-user local build; a real deployment needs it before the
  dashboard is exposed.
- **No Alembic yet.** `scripts/migrate.py` creates missing tables and applies
  the column additions an existing database needs (`reminders.stage`), and is
  idempotent. Alembic is still the right answer before this ships to real data.
