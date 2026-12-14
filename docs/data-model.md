# Data model

Nine tables. Postgres 14+, all timestamps timezone-aware, all ids UUIDs.

## owners

| column | notes |
| --- | --- |
| phone | unique, E.164. This is the WhatsApp identity later |
| name, language | `language` picks the reminder language, default `hi` |

## vehicles

| column | notes |
| --- | --- |
| owner_id | foreign key, cascade delete |
| reg_number | unique, stored normalised (upper case, no spaces or hyphens) |
| vehicle_class | `two_wheeler`, `car`, `commercial` |
| make, model, fuel_type, registered_on | descriptive, optional |

The registration number is the natural key: the same plate cannot be on record
twice, whatever channel the second attempt comes through.

## compliance_documents

One row per document with an expiry.

| column | notes |
| --- | --- |
| vehicle_id | set for insurance, PUC, fitness, road tax |
| owner_id | set for a driving licence; exactly one of the two is set (check constraint) |
| doc_type | `insurance`, `puc`, `fitness`, `road_tax`, `licence` |
| identifier | policy or certificate number |
| valid_from, valid_until | `valid_until` is required and indexed |
| is_active | a partial unique index allows **one active document per subject and type** |
| source | `manual`, `rc_scan`, `whatsapp`, `kipps_cms` |
| confirmed_at | never null: nothing counts as on record until it was confirmed |

Renewals set the old row `is_active = false` and insert a new active row, so the
history of what was on file stays queryable. A partial unique index enforces at
most one active document per `(vehicle_id, doc_type)` at the database level, not
just in application code.

## intake_drafts

What was told, before anyone confirmed it.

| column | notes |
| --- | --- |
| channel | `manual`, `whatsapp`, `kipps_cms`, `api` |
| phone | the sender, so a conversation can be resumed by number |
| state | `open`, `confirmed`, `abandoned`, `expired` |
| payload | JSONB, the partial intake as it stands |
| expires_at | `open` drafts die after 24 hours (configurable) |
| result_vehicle_id | set on confirm, so a retried confirm returns the same vehicle |

Drafts are the reason a misheard registration number never reaches the record: it
is corrected in the draft, then confirmed once.

## reminders

| column | notes |
| --- | --- |
| document_id | one per document |
| due_on | the date this stage goes out: expiry minus 30, 7 or 1 days, or today when that date has already passed |
| stage | `30`, `7` or `1`: which nudge of the cadence this row is. One row per stage per document |
| channel, status | `whatsapp`; `pending`, `sent`, `failed` after the last attempt, `cancelled` on opt-out, or `superseded` once the document it belongs to is replaced |

The queue is what the worker reads. Each row carries its stage, so the whole
cadence is visible before any of it is sent, and each stage has its own status.

## consents

What the owner agreed to, and where that agreement came from.

| column | notes |
| --- | --- |
| owner_id | who agreed |
| purpose | `reminders` today; the column exists so a second purpose does not need a new table |
| status | `granted` or `revoked` |
| channel | `whatsapp`, `kipps_cms`, `manual`, `api` |
| evidence | what the owner actually said, so the record is not just a checkbox |
| source_event_id | the webhook event that carried it, or the draft id |

Append-only: the newest row for an owner and purpose wins, and an opt-out is a
new row rather than an edit. "They agreed on 14 Dec, in these words, through
this channel" is the thing that has to survive.

No consent means no reminder. `/api/reminders/due` lists only owners whose
latest consent is `granted`, and counts the rest as suppressed.

## webhook_events

One row per inbound webhook event, keyed by the sender's idempotency key.

| column | notes |
| --- | --- |
| event_id | unique: the sender's key, one per real event |
| event_type | `intake.confirmed`, `document.renewed`, `consent.recorded` |
| source | the channel the event came from |
| payload_hash | sha256 of the raw body, so a reused id with a different body is caught |
| status | `processed` or `failed` |
| attempts, duplicates | how often it was retried, how often it was redelivered after success |
| response_status, response_body | what we answered, so a duplicate returns the first answer |

## delivery_attempts

One row per try at sending one reminder, whatever the outcome.

| column | notes |
| --- | --- |
| reminder_id | which nudge this was |
| channel | `outbox`, `ntfy`, `kipps` |
| attempt_no | 1, 2, 3 for the same reminder |
| status | `sent` or `failed` |
| provider_message_id | what the channel said it created |
| provider_response | the channel's raw answer, kept as JSONB |
| error | why it failed, when it did |
| message_text, language | exactly what was sent, in which language |

Retry timing is derived from these rows (last attempt time plus a doubling
backoff), so a failure can never be remembered only in memory. The attempts also
answer "was this owner actually told", which the reminder row alone cannot.

## audit_events

Append-only: `entity_type`, `entity_id`, `action` (`draft.created`,
`draft.updated`, `draft.confirmed`, `intake.confirmed`, `document.added`,
`consent.granted`, `consent.revoked`), `channel`, `actor`,
JSONB payload. Enough to answer "who put this on record, and how".

## Status rules

For every active document, `days_remaining = valid_until - today`:

- `expired` when days_remaining < 0
- `due_soon` when 0 <= days_remaining <= DUE_SOON_DAYS (30)
- `ok` otherwise

A vehicle's overall status is the worst of its documents, and `missing` outranks
`ok`: a vehicle with no PUC on file is never reported as fine.
