# Switchboard — Hotel Systems Integration Hub

**Live demo:** https://centerdata27.github.io/switchboard-hotel-integrations/

**How it works (code walkthrough):** https://centerdata27.github.io/switchboard-hotel-integrations/how-it-works.html

**Part of a set:** [Playbook](https://github.com/centerdata27/playbook-service-desk) (IT service desk) · [InTell](https://github.com/centerdata27/intell-guest-requests) (guest requests) · Switchboard (connects the hotel's existing systems to both)

Hotels already run a PMS, a work-order tool, an IT inbox and smart in-room devices. None of them talk to each other, so one broken TV can turn into three tickets in three places, and nobody sees that the leak sensor, the work order and the guest complaint are the same leak.

Switchboard connects to all four, read-only. It maps each system's messy format to one schema from a config file, blocks forged device alerts, removes guest personal data, merges reports of the same problem into one incident, and sends it to the team that owns it: IT incidents become **Playbook** tickets, everything else goes to that team's lane in **InTell**.

> All records are sample data I wrote for a made-up hotel (The Halcyon). No real property, guest or vendor data is used.

## One sample night

`python -m switchboard`

| | |
|---|---|
| Raw records from 4 systems | 17 |
| Exact duplicate rows dropped | 1 |
| Forged webhooks blocked | 1 |
| Sent to the dead-letter queue | 1 |
| Clean events | 14 |
| **Tickets sent** | **8** |
| Guest personal details removed | 4 |
| PMS rate-limit retries | 1 |

Three problems (the TV in 1412, the leak in 907, the heat in 1203) were each reported by **three different systems** and each became **one** ticket.

## How Playbook, InTell and Switchboard work together

The three apps share one message bus, so a request can travel through all of them. On the live demos the bus runs in your browser (all three sites are on `centerdata27.github.io`, so they share local storage), and you can try the whole loop yourself with sample data:

1. **Guest asks in InTell.** Send "The TV won't turn on" on the [InTell demo](https://centerdata27.github.io/intell-guest-requests/). [Playbook](https://centerdata27.github.io/playbook-service-desk/) opens a ticket marked **via InTell**, and InTell shows that Playbook ticket number.
2. **IT fixes it in Playbook.** Resolve the ticket with a note. InTell marks the request done, and the guest gets a message in their own language: "Good news: your request has been taken care of."
3. **Switchboard feeds both.** Open the [Switchboard demo](https://centerdata27.github.io/switchboard-hotel-integrations/). Its merged incidents arrive as Playbook tickets (IT) or on InTell's team lanes (everything else). Running it again creates no duplicates, and each incident card shows its live status from Playbook.
4. **Playbook hands off to other teams.** Forward a ticket to Engineering, Housekeeping or Front Office, and it appears on that team's lane in InTell. Marking it done there closes it in Playbook.

| Event | Sent by | Meaning |
|---|---|---|
| `request.created` | InTell, Switchboard, Playbook (forwards) | A new request for a team: ref, room, summary, team, priority, language, source systems |
| `request.accepted` | Playbook | Playbook opened ticket `T-xxxx` for that ref |
| `request.status` | Playbook, InTell | Open, in progress or resolved, with the fix note |

Every app ignores a `ref` it has already seen, so repeated deliveries are safe. In production the browser bus would be replaced by webhooks or a message queue. The Python backends already speak HTTP to each other: InTell posts IT requests to `PLAYBOOK_API_URL`, and Switchboard posts to Playbook and to InTell's `/api/requests`.

A browser test (`tests/e2e_linked_apps.py` in the Switchboard repo) runs this loop end to end across all three apps: 16 checks.

## Features

- **Connectors** for a PMS REST API (pagination, `429` with `Retry-After`, `5xx` retries, no retry on `401`), a work-order CSV export (duplicate rows dropped), an IT inbox (`.eml`; IMAP or Microsoft Graph in production) and device webhooks
- **Signed webhooks:** HMAC-SHA256 with a constant-time compare. A tampered "fake leak" alert is blocked before parsing
- **Config, not code:** field names, date formats, department codes and priority tables for each system live in `switchboard/mappings.json`
- **Normalization:** `0907`, `Rm 907` and `907` all become Room 907; three date formats become UTC; `urgent`, `2` and `Low` become P1 to P4; leaks are always P1; a structured VIP flag raises priority by one level
- **PII removal:** guest names, phone numbers, emails and card numbers (Luhn-checked) are stripped before anything leaves. A test fails if any get through
- **Correlation:** same location, same problem, within 45 minutes → one incident. Highest priority wins, the clearest wording wins, and every original signal stays attached
- **Dead-letter queue:** anything unclear (like priority `???`) is kept with its reason and can be fixed and replayed. Nothing is guessed, nothing is dropped
- **Resilience:** one system down doesn't stop the others; failed deliveries stay in an outbox for retry
- **Traceable:** every step for every record is logged. The live demo plays back that real trace

## How it works

```
 PMS API ─────┐
 Work orders ─┤   verify   →  normalize  →  redact PII  →  correlate  ─┬─► Playbook (IT)
 IT inbox ────┤   (HMAC)      (mappings.json)                (45 min)   └─► InTell (other teams)
 Devices ─────┘                     │
                                    └─► dead-letter queue (fix and replay)
```

Step-by-step walkthrough with the real code: [how-it-works.html](https://centerdata27.github.io/switchboard-hotel-integrations/how-it-works.html).

## Run it

```bash
pip install -r requirements.txt
python -m switchboard                 # sample night, printed summary
python -m switchboard --pms-down      # what happens when the PMS is down
pytest -q                             # 20 tests
uvicorn switchboard.app:app --reload  # API at http://localhost:8000/docs
```

### API

| Method | Path | What it does |
|---|---|---|
| POST | `/sync` | Pull from every connected system and rebuild the incident list |
| POST | `/webhooks/iot` | Receive one signed device event (`X-Signature: sha256=...`) |
| GET | `/incidents?department=` | Current incidents, highest priority first |
| GET | `/dead-letters` | Records waiting for a person |
| POST | `/dead-letters/{index}/replay` | Send a corrected record through again |
| GET | `/health` | Each connector's status and the run summary |

### Connect real systems

```bash
export PMS_BASE_URL=https://your-pms/api   PMS_TOKEN=...
export WEBHOOK_SECRET=...                  # shared with the device platform
export PLAYBOOK_API_URL=https://.../api/tickets
export INTELL_API_URL=https://.../api/requests
```

Without these, Switchboard uses the sample systems and a local outbox, so it runs offline.

## Project layout

```
switchboard/
  connectors/      pms.py · csv_export.py · email_inbox.py · iot_webhook.py
  mappings.json    per-system field names, formats, code tables, routes
  normalize.py     rooms, times, categories, priorities → one schema
  pii.py           removes names, phones, emails, cards
  correlate.py     merges the same problem across systems
  pipeline.py      collect → verify → normalize → correlate → deliver, with a trace
  sinks.py         Playbook and InTell delivery, with retry and outbox
  retry.py         exponential backoff that honours Retry-After
  app.py           FastAPI
data/              sample PMS pages, work-order CSV, emails, device events
tests/             20 pytest tests
index.html         live demo (built by tools/build_demo.py from real pipeline runs)
how-it-works.html  code walkthrough (built by tools/build_how_it_works.py)
```

## What I'd do at a real hotel

1. Spend a shift with IT, engineering and the front desk to see where requests really come from.
2. Get read-only access to one system and add its mapping.
3. Run Switchboard in shadow mode next to the current process for two weeks and count the duplicate tickets it would have merged.
4. Turn on delivery once the numbers hold up.

## About

Built by **Kevin Delacruz**, hotel IT and full-stack engineer. [LinkedIn](https://www.linkedin.com/in/kdela3) · [GitHub](https://github.com/centerdata27)

MIT License.
