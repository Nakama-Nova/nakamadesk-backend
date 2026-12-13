# Find anything: Vriksha Studios

One page for all five projects. **Press `Ctrl+F` and type what you are after**: a task ("bill"), a thing ("timber") or another name for it ("invoice").

Not on this page? Search all the code and docs on GitHub (sign in first): [search every Vriksha repository](https://github.com/search?q=org%3ANakama-Nova&type=code), then add your word to the search box.

Jump to: [Quick answers](#quick-answers) · [Projects](#projects) · [All documents](#all-documents) · [Keep this page useful](#keep-this-page-useful)

---

## Quick answers

| I want to… | Start here | Also called |
|---|---|---|
| Understand the whole system | [Onboarding](ONBOARDING.md) | architecture, new developer, getting started |
| Make a bill at the counter | [Desktop](https://github.com/Nakama-Nova/nakama-desktop#what-it-does), [Phone app](https://github.com/Nakama-Nova/vriksha-mobile#what-it-does) | new bill, sale, invoice, POS |
| Bill with no internet | [Desktop: offline](https://github.com/Nakama-Nova/nakama-desktop#what-it-does) | outbox, sync, server down |
| Open or close the till | [POS till](POS_TILL.md) | cashier shift, float, Z-report |
| Check stock or materials | [Backend: what it does](../README.md#what-it-does) | inventory, items, BOM, ledger |
| Sell or store timber | [Timber depot](TIMBER_DEPOT.md) | logs, lots, yard, forest register, teak |
| Quote a price to a walk-in | [Estimates](ESTIMATES.md) | quotation, enquiry |
| Scan a carving and get a 3D model | [Scan worker](https://github.com/Nakama-Nova/vriksha-scan#workshop-worker-photos-or-video---3d-model---g-code-automatically) | photogrammetry, COLMAP, 3D Lab |
| Cut a panel on the CNC | [Scan to CNC](https://github.com/Nakama-Nova/vriksha-scan#readme) | G-code, relief, router |
| Run a demolition contract | [Demolition](DEMOLITION.md) | salvage, old building |
| Pay staff | [Statutory pay](STATUTORY_PAY.md), [Casual labour](CASUAL_LABOUR.md) | wages, payroll, PF, ESI, coolies |
| Give someone a task | [Task board](TASKS.md) | kanban, team, jobs |
| Change who can see what | [Roles and permissions](IAM_DESIGN.md) | IAM, owner, manager, artisan, access |
| Change the public website | [Storefront](https://github.com/Nakama-Nova/vriksha-storefront#readme) | shop, catalogue, Next.js |
| Write a Journal post | [Writing a post](https://github.com/Nakama-Nova/vriksha-storefront#writing-a-journal-post) | blog, news |
| Take payment online | [Online payments](ONLINE_PAYMENTS.md) | Razorpay, UPI, refunds |
| Run it on my computer | [Local development](LOCAL_DEV.md), [Projects](#projects) | setup, install, Docker |
| Deploy a new version | [Deploy on AWS](DEPLOY_AWS.md), [Deploy on a VM](DEPLOY.md) | release, ship, go live |
| Recover after losing the server | [Restore](RESTORE.md) | backup, disaster, AWS blocked |

---

## Projects

### Backend: `nakamadesk-backend`
The one API and database that every other app talks to. FastAPI, PostgreSQL.
[README](../README.md) · [Repository](https://github.com/Nakama-Nova/nakamadesk-backend)

```bash
uvicorn app.main:app --reload      # setup first: see the README
pytest --ignore=tests/performance  # wipes the database it points at
```

### Desktop: `nakama-desktop`
The staff desk on the shop's Windows PC: billing, stock, orders, workshop, money. PyQt6.
[README](https://github.com/Nakama-Nova/nakama-desktop#readme) · [Repository](https://github.com/Nakama-Nova/nakama-desktop)

```bash
python main.py
pytest
```

### Phone app: `vriksha-mobile`
The same desk on Android, plus capturing pieces for 3D scans, and alerts. Flutter.
[README](https://github.com/Nakama-Nova/vriksha-mobile#readme) · [Repository](https://github.com/Nakama-Nova/vriksha-mobile)

```bash
flutter pub get && flutter run
flutter test
```

### Website: `vriksha-storefront`
The public shop for wood furniture and carvings. Next.js.
[README](https://github.com/Nakama-Nova/vriksha-storefront#readme) · [Repository](https://github.com/Nakama-Nova/vriksha-storefront)

```bash
npm install && npm run dev
npm test
```

### Scan to CNC: `vriksha-scan`
Turns photos or video of a carving into a 3D model and G-code on the workshop PC. Python.
[README](https://github.com/Nakama-Nova/vriksha-scan#readme) · [Repository](https://github.com/Nakama-Nova/vriksha-scan)

```bash
python workshop_worker.py --url https://your-server --user workshop-pc
python -m pytest
```

---

## All documents

"Plan" or "design" means the page records what was intended. Check the code before relying on it.

### Start here

| Document | What it answers | Search words |
|---|---|---|
| [Onboarding](ONBOARDING.md) | How the system fits together, roles, sync, known gaps | architecture, new developer |
| [System design](SYSTEM_DESIGN.md) | The unified design (draft) | overview, decisions, data model |
| [System design topics](SYSTEM_DESIGN_TOPICS.md) | Which system design ideas this backend uses, and where | caching, scaling, load balancing, interview |

### Selling and customers

| Document | What it answers | Search words |
|---|---|---|
| [POS till](POS_TILL.md) | Cashier shifts and the Z-report | till, counter, cash |
| [Estimates](ESTIMATES.md) | Pricing a walk-in enquiry | quotation, quote |
| [Online payments](ONLINE_PAYMENTS.md) | Razorpay set-up and refunds | UPI, card, keys |
| [SMS codes](SMS.md) | Shopper mobile verification through your SMS company | OTP, verification |
| [Split payments and returns](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/BILLING_B3_B4_CONTRACT.md) | API agreement for billing | credit note, part payment |
| [GST correctness](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/BILLING_B5_GST_BACKEND_ASKS.md) | What the desktop checks and what the server still needs | GSTIN, tax |
| [IGST design](superpowers/specs/2026-12-07-igst-design.md) | Tax on sales to another state | GST, interstate |
| [Journal design](superpowers/specs/2026-12-04-journal-design.md), [plan](superpowers/plans/2026-12-05-journal-backend.md) | Website posts by owner and managers | blog, approval |

### Timber, stock and demolition

| Document | What it answers | Search words |
|---|---|---|
| [Timber depot](TIMBER_DEPOT.md) | Lots, the yard, printing, forest register | wood, logs, sawn, species |
| [Timber prices and e-way](superpowers/specs/2026-12-07-timber-prices-eway-register-design.md) | Price list, e-way bill, forest register design | transport, permit |
| [Demolition](DEMOLITION.md) | Contracts, agreements, selling salvage | building, salvage |
| [Demolition partners](DEMOLITION_PARTNERS.md) | How partners share money | profit share, investor |
| [Demolition agreement letters](superpowers/specs/2026-12-05-demolition-agreements-design.md) | Agreement letter design | contract, print |
| [Demolition and salvage design](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/DEMOLITION_DESIGN.md) | The original proposal | plan, contract |
| [Estimates design](superpowers/specs/2026-12-08-estimates-design.md) | Rules and reasons behind estimates | timber, furniture, carving price |

### Workshop, 3D and CNC

| Document | What it answers | Search words |
|---|---|---|
| [Scan pipeline and 3D Lab](design/scan-and-lab.md) | Design of uploads, jobs and the Lab | presigned, S3, worker |
| [Temple restoration](design/restoration.md) | Restoring carvings from photos or video | artisan, temple, sculpture |

### People and pay

| Document | What it answers | Search words |
|---|---|---|
| [Statutory pay](STATUTORY_PAY.md) | PF, ESI, professional tax | salary, payroll, slab |
| [Casual labour](CASUAL_LABOUR.md) | Daily-wage workers who do not sign in | coolies, day rate |
| [HR backend notes](HR_BACKEND_NOTES.md) | How leave, shifts and pay work in the server | attendance, holidays |
| [HR contract](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/HR_CONTRACT.md) | API agreement for HR | pay type, leave, shifts, profile |
| [Task board](TASKS.md) | Columns, permissions, routes | kanban, team |
| [Official letters](design/letters.md) | Numbered A4 letters on the letterhead | offer letter, PDF |
| [Staff cards and readers](ACCESS_READERS.md) | QR and RFID on one staff card | badge, scan, chip |
| [Place boundaries](PLACE_BOUNDARY.md) | Drawing a place outline on the map | polygon, GPS, geofence, check-in |

### Money

| Document | What it answers | Search words |
|---|---|---|
| [Loans](LOANS.md) | Money borrowed and its interest | gold loan, bank, financier, debt |
| [Finance ledger plan](FINANCE_LEDGER_DESIGN.md) | Draft for review: accounts and posting rules | books, accounting, CA |

### Messages, alerts and help

| Document | What it answers | Search words |
|---|---|---|
| [AI assistant](ASSISTANT.md) | What the Ask button can answer and how to set it up | chat, chatbot, Anthropic |
| [Owner alerts](OWNER_ALERTS.md) | Mail to the owner and staff notices | email, warning |
| [Push notifications](PUSH_NOTIFICATIONS.md) | Waking the phone app | Firebase, alerts |
| [Live change signal](LIVE_EVENTS.md) | How apps reload at once | events, SSE, refresh |
| [Activity log](ACTIVITY_LOG.md) | Who changed what, and sign-in attempts | audit, history |
| [How-to-use tour design](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/superpowers/specs/2026-12-08-how-to-use-tour-design.md), [plan](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/superpowers/plans/2026-12-08-how-to-use-tour.md) | The in-app tour | help, tutorial |

### Running, deploying and recovery

| Document | What it answers | Search words |
|---|---|---|
| [Local development](LOCAL_DEV.md) | Run server and database with Docker | setup, first login, tests |
| [Deploy on AWS](DEPLOY_AWS.md) | The EC2 server, releases, SMS, email, files | production, CloudFormation |
| [Deploy on a VM](DEPLOY.md) | Docker Compose on your own machine, backups | server, HTTPS, Caddy |
| [Restore](RESTORE.md) | Bring the business back without AWS | Google Drive backup |
| [Backup and restore (desktop)](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/superpowers/specs/2026-12-08-backup-and-restore-design.md) | Design for backups from the desktop | backup, export |

### Plans, reviews and decisions

| Document | What it answers | Search words |
|---|---|---|
| [Microservices design](MICROSERVICES_DESIGN.md) | The platform at full scale (draft) | services, future |
| [ADR 1: several businesses](adr/0001-multi-tenancy-strategy.md) | Multi-tenancy (proposed) | tenant |
| [ADR 2: API versions](adr/0002-api-versioning-strategy.md) | API versioning (proposed) | v1, compatibility |
| [Roles and permissions](IAM_DESIGN.md) | How permissions work | IAM, require, place limits |
| [Desktop blueprint](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/DESKTOP_BLUEPRINT.md) | Layout, screen states, production checklist | UI, design tokens, offline |
| [Desktop edge cases](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/EDGE_CASES.md) | What to check before a release | checklist, testing |
| [Desktop vs backend review](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/BACKEND_REVIEW_2026-11-23.md) | Mismatches found on 23 Nov 2026 | audit |
| [Next features design](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/NEXT_FEATURES_DESIGN.md) | Early design: coolies, activity log, scanners, mail | barcode, QR |
| [QR, billing and HR plan](https://github.com/Nakama-Nova/nakama-desktop/blob/main/docs/PLAN_QR_BILLING_HR_2026-11-24.md) | Plan of 24 Nov 2026 | product QR code |

### Reporting a security problem

[Backend](../SECURITY.md) · [Desktop](https://github.com/Nakama-Nova/nakama-desktop/blob/main/SECURITY.md) · [Phone app](https://github.com/Nakama-Nova/vriksha-mobile/blob/main/SECURITY.md) · [Website](https://github.com/Nakama-Nova/vriksha-storefront/blob/main/SECURITY.md) · [Scan](https://github.com/Nakama-Nova/vriksha-scan/blob/main/SECURITY.md)

---

## Keep this page useful

When you add a document to any project, add one row here: its link, what it answers, and the words someone would type to look for it.
