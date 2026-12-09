# CedMeet × n8n

Two workflows connect n8n to CedMeet. No host password or JWT is stored in
n8n — authentication uses a shared service token and HMAC-signed webhooks.

| Workflow | File | Trigger | Purpose |
| :--- | :--- | :--- | :--- |
| Booking Reminder | `cedmeet-booking-reminder.workflow.json` | Schedule, every 15 min | Claims due reminders for **all hosts** and emails invitees |
| Booking Events | `cedmeet-booking-events.workflow.json` | Webhook `POST /webhook/cedmeet-booking-events` | Receives `booking.created` / `booking.cancelled` from CedMeet, verifies HMAC, forwards to your notification endpoint |

## Quick start (Docker)

```bash
cd n8n
cp .env.example .env   # set the two secrets — must match backend/.env
docker compose up -d
# UI: http://localhost:5678
```

`docker-compose.yml` sets `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` (required for
`$env.*` in nodes) and `CEDMEET_API_BASE_URL=http://host.docker.internal:8000`
so the container can reach Django on your machine.

## Quick start (existing n8n instance)

1. Set these environment variables on the n8n process (and restart):

   | Variable | Value |
   | :--- | :--- |
   | `N8N_BLOCK_ENV_ACCESS_IN_NODE` | `false` |
   | `CEDMEET_API_BASE_URL` | `http://localhost:8000` (or your deployed backend URL) |
   | `CEDMEET_N8N_SERVICE_TOKEN` | same as Django `N8N_SERVICE_TOKEN` |
   | `CEDMEET_N8N_WEBHOOK_SECRET` | same as Django `N8N_WEBHOOK_SECRET` |
   | `CEDMEET_FROM_EMAIL` | sender address for reminder emails |
   | `CEDMEET_NOTIFICATION_WEBHOOK_URL` | optional Slack/Discord/CRM webhook |

2. Import both workflow JSON files (Workflows → ⋯ → Import from file).
3. On **Send reminder email**, select/create an SMTP credential.
4. Activate both workflows.

## How the reminder workflow works

1. **Every 15 minutes** → `POST /api/v1/integrations/n8n/reminders-due/`
   with header `X-CedMeet-Service-Token: <CEDMEET_N8N_SERVICE_TOKEN>`.
2. CedMeet atomically claims confirmed bookings starting within
   `BOOKING_REMINDER_WINDOW_HOURS` (default 24 h) that were not reminded yet
   (`SELECT … FOR UPDATE`, marks `reminder_sent=True`) — for **all hosts**.
   Re-runs can never double-send.
3. **Normalize bookings** emits one item per booking (empty list = clean exit).
4. **Loop bookings** sends one reminder email per booking with event title,
   host, time, and Meet link, then loops.

The service-token path never sends email from Django — n8n owns reminders.
The older host-JWT path (`POST /api/v1/bookings/reminders-due/` with a Bearer
token) still works and sends Django emails unless `?send_emails=false`.

## How the events webhook works

Set Django `N8N_WEBHOOK_URL=http://localhost:5678/webhook/cedmeet-booking-events`
(and `N8N_WEBHOOK_SECRET`). On booking creation/cancellation CedMeet POSTs
`{event, source: "cedmeet", booking}` signed with HMAC-SHA256
(`X-CedMeet-Signature` header, compact JSON). The workflow verifies the
signature, then forwards a summary to `CEDMEET_NOTIFICATION_WEBHOOK_URL` if
set — replace that HTTP node with Slack/Email/CRM nodes as you like.
Dispatch is best-effort: if n8n is down, bookings are unaffected.

## Failure behaviour

- Bad/missing service token → CedMeet returns 401, nothing is claimed.
- CedMeet down → the HTTP node retries 3×, then the run fails visibly;
  nothing was marked reminded, so the next run retries.
- One email fails → that execution errors; the booking stays marked
  reminded (at-most-once, no spam).
- Bad webhook signature → the events workflow throws before forwarding.
