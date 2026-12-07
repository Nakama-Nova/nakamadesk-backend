# Live change signal (`GET /events`)

Server-sent events that tell a signed-in app which lists changed, so it can reload them at
once instead of waiting for its next poll. No records travel on it.

```
GET /events
Authorization: Bearer <token>          (never in the URL)

event: ready
data: {"topics": ["attendance", "items", "orders"]}      what this login can hear

event: change
data: {"topics": ["orders"]}

: ping                                                   every 25 seconds
```

Topics: `orders`, `sales`, `items`, `raw_materials`, `purchases`, `attendance`, `scans`, `tasks`.
A topic is only sent to someone who holds its read permission somewhere
(`TOPICS` in `app/services/live_service.py`). Add a table there to cover more.

## What a client does

- On `ready` (first connect and every reconnect): reload what is on screen; changes made
  while disconnected are not replayed.
- On `change`: reload the affected lists (and `/notifications`) through the usual routes
  or `/sync/pull`.
- When the stream ends or nothing arrives for a minute: wait a few seconds, reconnect. On
  401, sign in again. On 429, this person has 5 streams open already.
- Keep polling, just less often. SQL written as `text()` sends no signal.

## Server

- Saves send a Postgres `NOTIFY` in their own transaction; each API worker has one
  `LISTEN` connection. It needs a direct connection: a transaction-mode pooler
  (Supabase port 6543) delivers nothing, and serverless hosts cut long requests.
- The login is checked again every 25 seconds, so a switched-off account or an expired
  token is dropped.
- Streams never finish by themselves, so uvicorn runs with
  `--timeout-graceful-shutdown 5` to keep restarts quick.
