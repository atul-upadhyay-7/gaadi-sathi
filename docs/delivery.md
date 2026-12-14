# The send path

A reminder is a row in a queue. This is what turns a row into a message that
reaches an owner, and what the record keeps when it does not.

```
queue.py  ->  render.py  ->  delivery.py  ->  worker.py
who is due    what it says    how it leaves     when it is tried
```

## The queue

`app/queue.py` answers "what is due" once, for the dashboard and for the worker.
Each item carries the document, the expiry, the owner, the consent and the
subject:

- `subject = vehicle` for insurance, PUC, fitness and road tax: the document
  hangs off the vehicle, so the message names the plate.
- `subject = owner` for a driving licence: it hangs off the owner, so there is
  no plate to name.

That distinction is a fix, not a nicety. The queue used to be a query that
joined through the vehicle, which silently dropped every licence expiry, because
a licence has no vehicle to join to.

`sendable()` keeps only owners whose latest consent is `granted`. No consent,
no message.

## The cadence: 30, then 7, then 1

A document gets one reminder row per stage, created when it is confirmed, so the
whole cadence exists and is visible before any of it is sent. `REMINDER_STAGES`
defaults to `30,7,1`.

`compliance.reminder_plan()` decides the dates, and it does not replay the past:
a stage whose date has already gone by the time the document is confirmed is not
queued. The most urgent of those becomes one catch-up nudge today, and the older
ones are dropped. So:

- a document expiring in 40 days: nudges at 10 days out (the 30-day stage), at
  33 days (7-day), at 39 days (1-day);
- a document expiring in 10 days: one nudge today, then 7 days, then 1 day;
- a document that is already expired: one nudge today, saying how long ago.

Each stage moves on its own: `pending` until its day, `sent` once delivered,
`failed` after the last attempt, `cancelled` on an opt-out, `superseded` when
the document it belongs to is replaced by a renewal. The worker only ever sends
what is due today, so a 7-day nudge can never go out early.

## What a message says

`app/render.py` writes the nudge in the owner's language (`hi` or `en`, from
`owners.language`), and both versions carry the same facts: the document, the
plate when there is one, the expiry date, the days left, and how to stop.

Hindi, for a licence:

```
नमस्ते Meera Joshi,
आपका ड्राइविंग लाइसेंस 2027-01-03 को खत्म हो रहा है, 20 दिन बाकी हैं।
समय पर नवीनीकरण करवाएं, वरना चालान हो सकता है।
रिमाइंडर बंद करने के लिए STOP लिखकर भेजें।
```

Every document label in the table is masculine, so the sentence agrees with it.
An expired document says how many days ago; a document expiring today says so.

## How it leaves

`app/delivery.py` is the outbound seam. One adapter per way of reaching an owner:

| adapter | what it does |
| --- | --- |
| `outbox` | appends each message to `var/outbox.jsonl`. No network, deterministic, what the tests use |
| `ntfy` | posts to a free ntfy.sh topic, so a nudge genuinely lands somewhere a person can open |
| `kipps` | raises `DeliveryNotConfigured`. There is no API key and no documented send contract, so it refuses rather than pretending |

`DELIVERY_CHANNEL` picks one. Adding WhatsApp through Kipps is one adapter; the
worker, the queue and the record do not change.

The ntfy topic is the destination and the only secret: anyone who knows it can
read the messages. It is for synthetic demo records, never a real owner's data.

## What the record keeps

Every try writes a `delivery_attempts` row, whatever the outcome: channel,
attempt number, status, the provider's message id, the provider's raw response,
the error, the text that was sent, and the language. Retry timing is derived
from those rows rather than stored on the reminder, so an attempt can never be
forgotten.

- Success: the reminder becomes `sent` and leaves the queue.
- Failure: the attempt is recorded and the reminder stays `pending` until the
  retry window passes. The first retry waits `DELIVERY_RETRY_BASE_MINUTES`
  (5 by default), each further retry doubles it.
- After `DELIVERY_MAX_ATTEMPTS` (3 by default) the reminder becomes `failed` and
  leaves the queue. The attempts stay, so "we tried three times and it never
  went" is answerable.
- An adapter that raises is caught and recorded as a failed attempt. A bug in a
  channel cannot lose a nudge or take the worker down.

## Stop flags

An owner who opts out has every pending nudge cancelled (`status = cancelled`)
before anything is sent, and nothing is sent for them again. The opt-out arrives
as a `consent.recorded` webhook event, so it works without a redeploy.

## Running it on its own

`app/scheduler.py` runs the pass on a cadence, logs one JSON line per pass, and
stops cleanly on SIGTERM:

```bash
python3 -m app.scheduler                      # every 300 seconds
python3 -m app.scheduler --every 60 --log-file var/worker.log
./scripts/run_scheduler.sh start              # background, with a pid file
./scripts/run_scheduler.sh status | stop
```

For a real deployment there is a systemd unit (`deploy/gaadi-sathi-worker.service`)
and a cron line (`deploy/crontab.example`). Both are a few lines because the
scheduler is the only long-running part.

Two schedulers cannot double-send. Every pass takes a Postgres advisory lock on
a dedicated connection for its duration; a pass that cannot get it reports
`"locked": true` and does nothing. The lock has to live on its own connection:
a pass commits between messages, and a session-level advisory lock belongs to
the connection that took it, so unlocking through the session could land on a
different connection and leave the lock held for good.

## Running it by hand

```bash
python3 -m app.worker --once                      # one pass
python3 -m app.worker --once --dry-run            # render and report, write nothing
python3 -m app.worker --once --today 2026-12-20   # controlled clock
python3 -m app.worker --interval 300              # keep running
DELIVERY_CHANNEL=ntfy NTFY_TOPIC=... python3 -m app.worker --once
```

`--dry-run` prints exactly what would go out, in each owner's language, and
changes nothing. `--today` moves the clock for the due calculation, which is how
"what will be due on the 20th" can be checked without waiting.

## What is not here yet

- **No delivery receipts.** ntfy returns a message id and the attempt keeps it;
  nothing reads back whether the owner opened it.
- **No inbound reply handling.** "STOP" and "renewed" are recognized as events
  once a channel sends them to the webhook; the parsing lives in the channel.
- **No per-owner quiet hours or rate limits.** One pass can send every nudge
  that is due; with a real owner base that needs a cap per hour and a send
  window, not just a consent check.
- **No Redis.** The queue is a table and the attempts table is the durable
  state, so a broker would add a moving part and a paid tier for nothing at this
  scale.
