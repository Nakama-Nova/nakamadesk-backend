# AI assistant

A chat box for staff in the desktop and phone apps. A person asks in plain words ("how are sales today?", "which orders are ready?", "how many leave days do I have left?") and gets an answer built from live data. **It answers only what that person's role could already open in the app, and it cannot change anything.**

## How it stays inside the role

1. The app sends the question to `POST /assistant/chat` with the person's normal login.
2. The server works out which lookups that role may use, from the same IAM statements every route uses (`app/iam`), and offers only those to the model. A worker is never offered payroll for everyone; a sales person never sees profit.
3. When the model asks for a lookup, the server calls **the same GET route the app uses, in-process, with the asker's own token**. The route then does its normal checks: role rights, place limits, hidden cost prices, "only your own records". If a role is changed, a lookup that used to work is refused at once, with no assistant code to update.
4. A lookup the role lacks is refused twice (not offered, and the route's own 403). The model is told to say "your role does not allow that" and to suggest no workaround.

Because lookups are GET routes only, the model can read but never create, edit, delete, pay or approve. If asked, it says so and points to the screen.

Text that comes back from lookups (customer names, comments, notes) is written by other people. The prompt tells the model to treat it as data. Even if it were fooled, it still holds only the asker's own rights and no write tool.

## What can be asked

`app/assistant/tools.py` is the whole list: 80 lookups, each pointing at one existing GET route, covering what the desktop screens show: dashboard, reports, bills, orders, customers, till, items and stock, raw materials, purchases, timber, production, BOM, machines and tools, attendance, payroll, leave, team, the finance ledger, letters, restorations, website stats and notifications.

`GET /assistant/capabilities` returns the list cut to the caller's role, each with a sample question. The app can show it as "What can I ask?", and it is also how you check a role: log in as it and read the list.

| Role (default) | Can ask about |
|---|---|
| owner | everything (all 80 lookups) |
| manager | 73: everything except the balance sheet and restorations |
| sales | 41: bills, orders, customers, invoices, till, purchases, stock (no cost), everyone's attendance, the staff list, plus the personal ones below |
| achari | 29: production jobs, BOM, items (no cost), timber, tools, plus the personal ones |
| artisan | 24: the personal ones, items (no cost) and restoration projects |
| worker | 23: the personal ones and items (no cost) |
| accountant | 24: trial balance, ledger profit and loss, journal entries, balance sheet, plus the personal ones |

"The personal ones" are the questions about yourself: your attendance, pay, advances, leave, tools, team, shifts, holidays and notifications. Other people's pay and leave need the matching right, and the route answers 403 otherwise.

This table is only a summary: the real answer is always the person's IAM policies, including any roles you have edited or given them in the app.

## Adding a question

Add one `_t(...)` line to `TOOLS` pointing at a GET route (name, what it answers, path, the IAM action the route needs, an example question, and its query parameters). `tests/test_assistant.py` fails if the path is not a real GET route, a parameter name is wrong, the action does not exist, or the example is missing.

## Setting it up

Set `ANTHROPIC_API_KEY` in the server's environment (on AWS: `/opt/nakama/app.env`, then redeploy). Without it `/assistant/chat` answers 503 and `/assistant/capabilities` says `enabled: false`, so the apps can hide the chat box.

| Variable | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | The model key. Empty = off |
| `ASSISTANT_MODEL` | `claude-haiku-5-5` | A small, fast, cheap model is enough for lookups |
| `ASSISTANT_MAX_TOKENS` | 1024 | Longest reply |
| `ASSISTANT_RATE_LIMIT` | 10 | Questions per person per minute |

**Privacy:** each question, the lookups made for it and their results go to Anthropic's API to produce the answer. That can include customer names and phone numbers, sales and wages, for the roles allowed to see them. Decide whether that is acceptable for the business before switching it on.

**Cost:** one question is up to six model calls (each lookup is a round trip). Results are cut at 8,000 characters and lists default to 10 rows (25 at most). The rate limit is in memory per process, so with several workers each has its own count.

## API

`POST /assistant/chat`

```json
{ "message": "which orders are ready?",
  "history": [ {"role": "user", "content": "..."}, {"role": "assistant", "content": "..."} ] }
```

Returns `{"reply": "...", "tools_used": [{"name": "orders", "ok": true}]}`. The server keeps no conversation: the app sends the earlier turns back in `history` (the last 12 are used). Errors: 401 not signed in, 429 too many questions, 502 the model could not be reached, 503 not set up.

## Not built (on purpose, for now)

- **Doing things** (record a sale, mark attendance, approve leave). Each would need its own confirmation step in the app. The lookup-only design is what makes it safe to give every role.
- **Streaming replies** and saved conversations.
- **The chat box itself** in `nakama-desktop` / `vriksha-mobile`: this is the server side. The apps call the two endpoints above.

## Staying on topic

The assistant is told to talk only about the business's own data and how to use the app, and to refuse everything else (general knowledge, coding, chit-chat, writing, opinions, questions about itself) with one fixed sentence, whatever the person says. Every fact must come from a lookup made in that chat. This is an instruction to the model, not a hard filter: a test checks the instruction is sent, but only trying real questions with a real key shows how well the model obeys. Because it holds no write tools and only the asker's own rights, the worst a slip can do is chat off-topic and spend a few tokens. If that is not enough, add a cheap classifier call in front or refuse replies that used no lookup.
