# SMS and E-mail — Citizen Notifications and Committee Reminders

This document describes **what the code does** to keep citizens informed about their complaint and to remind the committees, and the configuration / administrative steps needed before messages are actually sent in Benin.

> **Status:** the code is functional and tested, but sending costs money and is **not activated**: by default the platform runs in **simulation mode** — nothing is sent, every message is recorded in the message log (see [§4](#4-simulation-mode-and-message-log)). Activation comes once the application has proven itself in the field.

---

## 1. When is a citizen notified?

At registration the citizen chooses how to follow their complaint (`Issue.contact_medium`):

| Choice | Value | Notified by the system? |
|---|---|---|
| Does not want to be contacted | `anonymous` | No |
| Updates through the facilitator / committee who registered the complaint | `facilitator` | No — the facilitator follows the complaint in the mobile app and informs the citizen |
| Direct alerts (email, SMS, WhatsApp) | `channel-alert` | **Yes**, on the contact given (`contact_method` + encrypted contact) |

For citizens who asked for direct alerts, a message is sent **immediately by the action itself** (no queue, no background task):

| Event | Triggered by | Type |
|---|---|---|
| Complaint registered | mobile API, dashboard intake | `created` |
| Status changed (accepted, rejected, resolved) | mobile API, dashboard actions | `status_changed` (includes the resolution or the reject reason) |
| Complaint assigned by hand | dashboard | `assigned` |
| Appeal raised | mobile API | `appealed` (includes the appeal reason) |
| Complaint escalated to the next committee | automatic escalation, mobile app, dashboard | `escalated` |

A failed send is logged and **never blocks the action** (the complaint is still saved).

Code: [`grm/notifications.py`](../src/grm/notifications.py) — `send_issue_notification(issue, notification_type)`.

> The former `send_sms_message` / `send_mail_message` Celery tasks were removed: they crashed on every run and duplicated the messages above. Migration `issues/0035` deletes their schedules.

---

## 2. Message content

- **SMS**: short text, tracking code first so it is never lost, followed by the resolution / reason when relevant. Long texts are sent as a multi-part SMS (capped at 1600 characters, the Twilio limit) instead of being cut at 160 characters.
- **Email**: the full message ("Cher citoyen, …").
- **Language**: Django translations (`locale/fr`). French SMS texts deliberately **avoid accents**: an SMS containing accents is encoded in UCS-2, i.e. 70 characters per part instead of 160, which doubles the cost. Keep this rule when editing the translations.
- **Phone numbers** are normalised to the international format with `COUNTRY_CALLING_CODE` (`229`, `+229` and `00229` are all accepted): `01 97 00 00 00` → `+2290197000000`. The former 8-digit numbers get the `01` prefix of the 2024 numbering (`PHONE_LEGACY_PREFIX`), and when a field holds several numbers the first one is used. The accounts store their number in the national format (`01 97 00 00 00`); `fix_phone_numbers` corrects the accounts saved before (see `DEPLOY.md`).
- **WhatsApp**: contacts who chose WhatsApp currently receive an **SMS** (see [§7](#7-whatsapp)).

---

## 3. Committee reminders

From **Committee follow-up › Inactive committees / facilitators**, an administrator, a GRM manager or a supervisor selects accounts and sends them a reminder. Reminders go **by SMS only** (one SMS, 160 characters) to the phone number of the account: the committees have no real mailbox. The window says in advance when the platform is in simulation mode, and the result tells how many reminders were sent, simulated or skipped (account without a phone number).

Code: [`dashboard/services.py`](../src/dashboard/services.py) — `NotificationService.send_bulk_notifications`.

---

## 4. Simulation mode and message log

All the messages go through [`grm/messaging.py`](../src/grm/messaging.py):

| `MESSAGING_MODE` | Behaviour |
|---|---|
| `simulation` (default, variable unset) | **Nothing is sent** (SMS nor e-mail). Each message is recorded as *simulated*. |
| `live` | SMS go to the provider, e-mails to the SMTP server. Each message is recorded as *sent* or *failed* (with the provider's error). |

Every message — simulated or not — is recorded in the **message log** (Django admin › *Outgoing messages*, readable by administrators only): channel, type (citizen notification, committee reminder, configuration test), event, status, recipient, message, author of a reminder, date. A citizen's phone number or e-mail is only stored **masked** (`+22901••••••56`): in clear it stays encrypted with the complaint. A reminder to an account without a phone number is recorded as *skipped*.

---

## 5. Configuration

| Variable | Used for | Notes |
|---|---|---|
| `MESSAGING_MODE` | Simulation / live | Leave unset (simulation) until sending is budgeted; `live` to send |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` | SMS ([`sms_client.py`](../src/sms_client.py)) | `TWILIO_FROM_NUMBER` must be a Twilio number or an approved alphanumeric sender ID |
| `COUNTRY_CALLING_CODE` | Phone numbers | `229` for Benin |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | E-mail ([`mail_client.py`](../src/mail_client.py)) | Standard SMTP; the sender is `EMAIL_HOST_USER` |

The variables go in the `.env` of the deployment (see `docker/app/.env.example`), never in the repository.

### Activating the SMS

1. Choose a provider and open an account (see [§6](#6-choosing-an-sms-provider--recommendations)); register the sender name if required.
2. Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_FROM_NUMBER` in the `.env`.
3. Check the configuration while still in simulation, then for real on your own phone:
   ```bash
   sudo docker compose exec django-app ./run.sh django send_test_message 0197000000   # simulation: logged only
   # set MESSAGING_MODE=live in the .env, then restart the containers
   sudo docker compose up -d
   sudo docker compose exec django-app ./run.sh django send_test_message 0197000000   # a real SMS
   ```
4. Watch the message log (status *failed* and its error) during the first days.

To go back to simulation, remove `MESSAGING_MODE` (or set it to `simulation`) and restart.

---

## 6. Choosing an SMS provider — recommendations

Nothing is contracted yet. Points to settle with the administration before budgeting:

1. **Volume and cost.** A complaint followed by direct alerts generates roughly 3 to 5 SMS (registration, acceptance, resolution or rejection, possibly appeal and escalation); a long resolution text can take 2 or 3 SMS parts. Multiply by the expected share of citizens choosing direct SMS alerts (most complaints are followed through the facilitator, which costs nothing). Ask each provider for the price per SMS part to Benin operators.
2. **Sender identity.** Citizens trust a recognisable sender ("MGP-COSO") more than an unknown number. Check with the provider and the national telecom regulator whether an alphanumeric sender ID must be registered for Benin and how long it takes.
3. **Provider options.**
   - **Twilio** — already wired (`sms_client.py`); simplest path, only configuration is needed. International pricing.
   - **Africa's Talking** — an adapter already exists (`integrations/providers/africas_talking.py`) but is **not connected** to the notification flow. Check its coverage and pricing for Benin before choosing it.
   - **A local aggregator / operator** (often cheaper for national traffic) — would need a small adapter (an HTTP call), same pattern as below.
4. **Start with facilitator follow-up** if the SMS budget is not available at launch: in simulation mode nothing is sent and nothing is billed.

### Wiring another SMS provider

`sms_client.send_sms(to, body)` is the single low-level sender, called by `grm/messaging.py` in live mode only. To switch provider without touching the callers:

1. Add a setting, e.g. `SMS_PROVIDER = env("SMS_PROVIDER", default="twilio")`.
2. In `sms_client.py`, dispatch on it: keep the current Twilio code for `twilio`; for `africastalking`, call `africastalking.initialize(username, api_key)` then `africastalking.SMS.send(message=body, recipients=[to], sender_id=...)` (the existing adapter shows the call and the status codes to check: 100/101/102 = accepted).
3. Read the credentials from environment variables (never commit them) and add them to `docker/app/docker-compose.yaml`.
4. Nothing else changes: the simulation mode and the message log are handled by `grm/messaging.py`.

---

## 7. WhatsApp

Sending WhatsApp messages (through Twilio or Meta directly) requires a **WhatsApp Business sender approved by Meta** and, for messages sent outside a conversation opened by the citizen, **pre-approved message templates**. Until this is done, WhatsApp contacts get an SMS. Once approved, the change is limited to `_send_sms_notification` in `grm/notifications.py` (send to `whatsapp:+229…` with Twilio) — backlog item 14.

---

## 8. Testing

- Unit tests: [`grm/tests/unit_tests/test_notifications.py`](../src/grm/tests/unit_tests/test_notifications.py) (who is notified, number format, SMS content, appeal, French text without accents, simulation and log) and the reminder tests of the committee follow-up page.
- Locally, leave `MESSAGING_MODE` unset and read the simulated messages in the admin (*Outgoing messages*).
