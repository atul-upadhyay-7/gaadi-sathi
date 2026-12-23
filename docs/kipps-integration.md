# How Gaadi Sathi uses Kipps.AI

Gaadi Sathi is the record and the decision. Kipps.AI is where the owner lives: the contact, the tags a campaign filters on, the stage a human reads, and the agent that talks to the owner. This page says exactly what is wired to Kipps today, what is not, and how to check each claim.

Organisation: `Personal-1395` (atulupadhyay192@gmail.com), 1,000 credits.

## What is wired

**1. The agent.** A Kipps chat agent named **Gaadi Sathi** exists in the organisation.

- id `4d556236-2efc-4902-9787-92c2415f491c`
- model `gemini-3.1-flash-lite`, temperature 0.7
- initial message and instructions are the intake conversation: ask for the registration number, then insurance expiry, then PUC expiry, then consent, one question at a time, in the owner's own language, and never promise a reminder without consent.
- created through the API: `POST /kipps/chatbot/`, then verified with `GET /kipps/chatbot/{id}/`.

**2. The contact record.** Custom fields on the contact carry the record the app keeps, so Kipps can filter and a human can read it:

| field | type | example |
| --- | --- | --- |
| Registration Number | text | MH12AB1234 |
| Insurance Expiry | date | 2027-01-20 |
| PUC Expiry | date | 2027-02-10 |
| Reminder Stage | single select | scheduled, reminder_30d_sent, reminder_7d_sent, reminder_1d_sent, renewed, opted_out |
| Consent On File | boolean | true |

Created with `POST /api/v1/contacts/custom-fields/`; values arrive on a contact as `custom_<field-id>`.

**3. The tags.** `gaadi-sathi`, `insurance-due`, `puc-due`, `consent-granted`, `renewal-handover`, created with `POST /api/v1/contacts/tags/`. A campaign's audience is a tag filter, so the tag is how the app decides who a follow-up goes to.

**4. The contact and the stage change.** Contacts are created and updated by `scripts/kipps_sync.py` (`POST /api/v1/contacts/contacts/`, then `PATCH /api/v1/contacts/contacts/{id}/`), keyed on phone number, with source `WHATSAPP`. Three demo owners are on record now (all synthetic numbers), and the script has both created and updated them, moving a stage as it goes: that is the stage change the judges ask for.

**5. The campaigns and their workflows.** Two campaigns carry the reminder schedule,
both with audience source `CONTACT` and the tag `gaadi-sathi`:

- **gaadi_sathi_followups2** (uuid `efac8b30-b2ac-46e9-b0bc-57d8e26e99da`), a 7-day
  built-in follow-up, and a workflow: Contact trigger (tag `gaadi-sathi`) → Lead
  Qualification (the intake prompt) → Router on `Consent On File` → Write Back to
  CRM (POST to our signed webhook) on the true branch, and the same write-back on
  the false branch.
- **gaadi_sathi_1day_nudge** (uuid `0ab91898-2e7f-4606-9894-0fda178ef970`), a
  24-hour built-in follow-up, and a workflow: Contact trigger → Lead Qualification
  (the one-day-before prompt) → Write Back to CRM.

Kipps' own workflow check accepts both (`can_save` and `can_start` true), and the
canvas renders each step. Both campaigns are Not Started, and both show Setup
Status "Incomplete" for one reason: no agent is attached, because there is no
WhatsApp agent to attach.

## What is not wired, and why

**No WhatsApp send.** A Kipps WhatsApp agent cannot exist without connecting the WhatsApp Business integration: in the dashboard, *Create WhatsApp Agent* leads straight to that connection screen, and `GET /integrations/whatsapp-user/` returns an empty list, so the organisation has no WhatsApp integration. The connection screen offers 999 credits/month (or 11,000 credits/year) with the first number free for 30 days and then auto-deducted from credits. Kipps' own 20 December mail to participants adds that Meta has to approve the number's display name, which takes 24 to 72 hours, and that a number already on the WhatsApp app has to be removed from WhatsApp first.

So Gaadi Sathi's own delivery path stays on the ntfy demo channel, and the Kipps side stops at the contact and the stage. Nothing here claims a WhatsApp message was sent.

**No message steps.** The WhatsApp Template step, which is what actually sends the
nudge, needs a connected number and an approved template, so the workflows stop at
the qualification and the write-back. The follow-ups are configured, not sending.

**No inbound WhatsApp webhook from Kipps.** Kipps' signing rules and event names for outbound webhooks are not documented in their spec, so the translation function described in `docs/wiring-whatsapp-and-kipps.md` is still not written. Our own signed webhook (`POST /api/webhooks/intake`) is live and tested.

## The one command

```bash
export KIPPS_API_KEY=...            # Developers > Generate API Key in the Kipps dashboard
export GAADI_API=http://127.0.0.1:8000
python3 scripts/kipps_sync.py --dry-run   # prints what would change
python3 scripts/kipps_sync.py             # creates the fields and tags if missing, then upserts contacts
```

The script reads `/api/reminders/stages` and `/api/reminders/due` from the local app, works out which stage each reminder belongs in from how many days are left, and writes the contact. It sends nothing.

## Checking it

```bash
curl -s -H "Authorization: Api-Key $KIPPS_API_KEY" https://backend.kipps.ai/kipps/chatbot/ | jq
curl -s -H "Authorization: Api-Key $KIPPS_API_KEY" https://backend.kipps.ai/api/v1/contacts/contacts/ | jq
curl -s -H "Authorization: Api-Key $KIPPS_API_KEY" https://backend.kipps.ai/integrations/whatsapp-user/ | jq
```

The last one returns `[]`, which is the honest state of the WhatsApp leg.
