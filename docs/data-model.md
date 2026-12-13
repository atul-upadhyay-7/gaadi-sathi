# Data model

Six tables. Postgres 14+, all timestamps timezone-aware, all ids UUIDs.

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
| due_on | 30 days before expiry, but never in the past |
| channel, status | `whatsapp`, `pending` |

The queue is what a delivery job will read. Nothing sends yet.

## audit_events

Append-only: `entity_type`, `entity_id`, `action` (`draft.created`,
`draft.updated`, `intake.confirmed`, `document.added`), `channel`, `actor`,
JSONB payload. Enough to answer "who put this on record, and how".

## Status rules

For every active document, `days_remaining = valid_until - today`:

- `expired` when days_remaining < 0
- `due_soon` when 0 <= days_remaining <= DUE_SOON_DAYS (30)
- `ok` otherwise

A vehicle's overall status is the worst of its documents, and `missing` outranks
`ok`: a vehicle with no PUC on file is never reported as fine.
