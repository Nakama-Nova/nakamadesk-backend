# NakamaDesk Backend

> 🔎 **Find anything** across Vriksha Studios: [master search page](docs/SEARCH.md)  
> Search words for this project: backend, server, API, database, FastAPI, PostgreSQL, deploy, roles, sync

The FastAPI server behind **Vriksha Studios** (FurniBiz ERP): one API for the shop's desktop app, the phone app, the public website and the workshop PC. It owns the data (PostgreSQL) and is the only thing that talks to it.

| Client | Repo |
|---|---|
| Desktop POS and back office (PyQt6) | [nakama-desktop](https://github.com/Nakama-Nova/nakama-desktop) |
| Phone app (Flutter) | [vriksha-mobile](https://github.com/Nakama-Nova/vriksha-mobile) |
| Public website (Next.js) | [vriksha-storefront](https://github.com/Nakama-Nova/vriksha-storefront) |
| Workshop worker (photos or video to 3D model and G-code) | [vriksha-scan](https://github.com/Nakama-Nova/vriksha-scan) |
| Old native Android app (retired) | [furnibiz-android](https://github.com/Nakama-Nova/furnibiz-android) |

New here? Read [docs/ONBOARDING.md](docs/ONBOARDING.md) first.

---

## What it does

Routes live in `app/api/`, one file per area, all mounted in `app/main.py`. Open `/docs` (not served in production) for the full list.

- **Shop floor:** items and stock (with an inventory movement ledger and printable stock counting sheets per place), sales, bills (PDF) and delivery challans (with goods-came-back tracking), customers, raw materials, bills of materials, orders, production jobs, purchases, purchase orders, suppliers, categories and brands.
- **People, safety and money:** attendance (phone check-in with a GPS accuracy limit, printable staff muster roll), daily wages (casual-labour month muster roll and wage register), payroll, ESI/PF files, accident register, expenses, reports and dashboard. Roles: `owner`, `manager`, `sales`, `achari`, `worker`, enforced per route.
- **Business insights** (owner and manager): `/reports/compare` (a period against the one before), `/reports/product-earnings` (money, cost and margin per product), `/reports/customers` (best buyers and those gone quiet) and `/reports/stock-cover` (days until stock runs out).
- **Offline billing:** bills made on the desktop without internet are sent later with `POST /sync/push` (safe to repeat). `GET /sync/pull` returns what changed, with deletes as tombstones.
- **Public website API:** `/public/*` (catalogue, delivery check, checkout, order tracking, customer comments at `/public/comments`, double opt-in newsletter at `/public/newsletter/*`, and owner-editable website content and languages) with its own response schemas, so cost fields never leak, and a per-IP rate limit. Shoppers can also keep a customer account (`/account`), signing in with a code sent by email or SMS.
- **Scans, 3D Lab and restoration:** presigned uploads to a private S3-compatible bucket, scan jobs that the workshop worker claims (including `export`, `cad`, and template `suggest` jobs), and the 3D Lab links for furniture parts.
- **AI assistant:** `POST /assistant/chat` answers staff questions in plain words from live data, strictly within the asker's role (it reads through the same routes with their own login and cannot change anything). Off until `ANTHROPIC_API_KEY` is set. See [docs/ASSISTANT.md](docs/ASSISTANT.md).
- **Notifications and app updates:** a feed for the desktop and phone, and endpoints that serve the newest desktop installer and phone APK from private GitHub Releases.

Money is `Decimal` / `Numeric(10,2)`. Bills are numbered by the server. The shop is **not GST-registered yet**, so `gst_percent` stays 0 on items; do not show or charge GST until that changes.

## Stack

FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, PostgreSQL, JWT (PyJWT, HS256), ReportLab (bill PDFs), boto3 for object storage. Python 3.11 is what CI and the Docker image use; the code targets 3.10+.

Layering: `api -> services -> repositories (UnitOfWork) -> models`. Routers stay thin; rules live in `app/services/`. Design records are in [docs/adr](docs/adr).

---

## Run it

### With Docker (nothing to install but Docker)

Follow [docs/LOCAL_DEV.md](docs/LOCAL_DEV.md): one `docker compose` command starts the API and Postgres.

### Without Docker

You need Python 3.11 and a PostgreSQL database.

```bash
git clone https://github.com/Nakama-Nova/nakamadesk-backend.git
cd nakamadesk-backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
```

Create a `.env` (never commit it):

```env
ENV=dev
DATABASE_URL=postgresql://user:password@localhost:5432/furnibiz
SECRET_KEY=any-long-random-string
```

```bash
alembic upgrade head
python -m app.cli create-owner     # first login: /auth/register needs an owner token
uvicorn app.main:app --reload      # http://127.0.0.1:8000/docs
```

### Settings

All settings are environment variables, read in `app/core/config.py` and `app/core/security.py`. Only the first three are needed to start.

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Postgres address. Falls back to `DEV_DATABASE_URL` (or `TEST_DATABASE_URL` when `ENV=test`) |
| `REDIS_URL` | Optional. Caches what website visitors read, e.g. `redis://localhost:6379/0`. Empty: no cache |
| `SECRET_KEY` | JWT signing key. Outside `dev` and `test` the app **refuses to start** if it is missing, the dev default, or shorter than 32 characters |
| `ENV` | `dev` (default), `test`, or anything else for production. Production also hides `/docs` |
| `ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES` | JWT settings (HS256; 60 minutes unless set) |
| `EMAIL_LOGO_URL` | Where HTML emails load the logo from. Default: `https://api.vrikshastudios.com/public/logo.jpg` |
| `CORS_ORIGINS` | Website origins allowed to call the API from a browser, comma separated. Empty means none |
| `DELIVERY_PINCODES` | Pincodes the shop delivers to, comma separated. Empty means no restriction |
| `PUBLIC_RATE_LIMIT` | Public calls per IP per minute (default 20) |
| `MEDIA_DIR` | Where public product photos and 3D models are kept on disk (default `media`) |
| `S3_BUCKET`, `S3_ENDPOINT_URL`, `S3_REGION`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Private bucket for scans and 3D files (AWS S3, or Cloudflare R2 via the endpoint). With `S3_BUCKET` empty the upload endpoints answer 503 |
| `EMAIL_PROVIDER` (`ses`), `SES_REGION`, `SMTP_*`, `EMAIL_FROM`, `SMS_*`, `PAY_UPI_ID`, `PAY_UPI_NAME`, `PAY_PHONE` | Sign-in codes by email or SMS, and the UPI details shown after checkout |
| `BREVO_API_KEY`, `BREVO_LIST_ID`, `BREVO_SENDER_EMAIL`, `BREVO_SENDER_NAME`, `STOREFRONT_URL`, `NEWSLETTER_TOKEN_SECRET`, `BREVO_WEBHOOK_SECRET` | Newsletter sign-up (double opt-in through Brevo). `BREVO_API_KEY` empty, or no list id, sender or storefront address: sign-up answers 503 (in `ENV=dev` the confirm link is only logged). `STOREFRONT_URL` is the website's public address with no trailing slash. `NEWSLETTER_TOKEN_SECRET` signs the email links and falls back to `SECRET_KEY` when empty. `BREVO_WEBHOOK_SECRET` is the secret Brevo must present when it reports unsubscribes, hard bounces and spam reports to `POST /public/newsletter/brevo-webhook`; empty = that endpoint answers 503 to everyone (see `docs/ONBOARDING.md`) |
| `ORDER_EMAILS_ENABLED` | Order emails to shoppers who gave an email at website checkout (order received, order confirmed, payment received), sent through Brevo with the same `BREVO_API_KEY`, `BREVO_SENDER_EMAIL` and `STOREFRONT_URL` as the newsletter. Default `true`; `false` stops them all. Any of those three empty = nothing is sent (recorded as skipped in `order_email_log`). See `docs/ONBOARDING.md` |
| `GITHUB_RELEASES_TOKEN`, `GITHUB_RELEASES_REPO`, `GITHUB_MOBILE_RELEASES_REPO` | Optional read-only token for the releases the update endpoints serve. Empty works while the repos are public (anonymous, 60 questions an hour) |
| `ANTHROPIC_API_KEY`, `ASSISTANT_MODEL`, `ASSISTANT_MAX_TOKENS`, `ASSISTANT_RATE_LIMIT` | The AI assistant. `ANTHROPIC_API_KEY` empty = `/assistant/chat` answers 503. Questions and the data answering them go to Anthropic (see `docs/ASSISTANT.md`) |
| `GPS_MAX_ACCURACY_M` | Phones with a vaguer GPS fix cannot mark attendance (default 100) |

The comments in `app/core/config.py` are the reference for the full list and defaults.

---

## Test and check

```bash
black --check app tests
ruff check app tests
pytest --ignore=tests/performance
```

**`pytest` wipes the database it points at** (`DROP SCHEMA public`). Use a separate, empty database, and note that `DATABASE_URL` wins over `TEST_DATABASE_URL`:

```bash
ENV=test DATABASE_URL=postgresql://user:password@localhost:5432/furnibiz_test PGTZ=UTC SECRET_KEY=test_secret_key_ci pytest --ignore=tests/performance
```

`PGTZ=UTC` matches CI; without it a few time-based tests fail on a machine in another timezone.

CI (`.github/workflows/backend-ci.yml`) runs black, ruff, `alembic upgrade head`, the tests on Postgres 15, the load tests and a dependency and secret scan (these last two only warn), and builds the Docker stack. Keep Alembic to a single head and make migrations additive, so the running code survives them.

## Project layout

```text
app/
  api/            route handlers, one file per area
  services/       business rules
  repositories/   data access and the UnitOfWork
  models/         SQLAlchemy models
  schemas/        Pydantic request and response models
  core/           settings, security, rate limiting
  cli.py          admin commands (create-owner, finance-sync)
alembic/          database migrations
deploy/           Docker Compose, Caddy, backups, CloudFormation
docs/             onboarding, designs, deployment guides, ADRs, brand tokens
tests/            pytest suite
```

## Documentation

| Doc | What it covers |
|---|---|
| [ONBOARDING.md](docs/ONBOARDING.md) | Start here: architecture, roles, sync, known gaps |
| [ASSISTANT.md](docs/ASSISTANT.md) | The AI assistant: how it respects roles, what it can answer, setup, privacy |
| [LOCAL_DEV.md](docs/LOCAL_DEV.md) | Run the stack locally with Docker |
| [DEPLOY.md](docs/DEPLOY.md), [DEPLOY_AWS.md](docs/DEPLOY_AWS.md) | Deploy on one VM, or on AWS |
| [SYSTEM_DESIGN.md](docs/SYSTEM_DESIGN.md), [MICROSERVICES_DESIGN.md](docs/MICROSERVICES_DESIGN.md), [FINANCE_LEDGER_DESIGN.md](docs/FINANCE_LEDGER_DESIGN.md) | Design drafts and decisions. The finance ledger plan is **not built yet** |
| [docs/design](docs/design) | Scan and 3D Lab, restoration, letters, phone screens |
| [SECURITY.md](SECURITY.md) | How to report a vulnerability |

## Licence

Proprietary software. Copyright (c) 2026 Chaithanya, all rights reserved. It may not be copied, modified or shared; see `LICENSE`. Third-party packages keep their own licences.
