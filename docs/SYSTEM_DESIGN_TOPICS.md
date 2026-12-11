# Where NakamaDesk fits in system design

Each topic of the [AlgoMaster system design course](https://algomaster.io/learn/system-design/course-introduction), checked against this backend.

- **Yes**: the system does this, and the file shows where.
- **Partly**: a simple or limited form.
- **No**: not built, with the reason or what would make it worth building.

The system in one line: a modular monolith (FastAPI + Postgres + Redis) on one server, serving a desktop app, a phone app and a website for one business.

## Core concepts

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Scalability | Partly | Scales up (bigger server, `API_WORKERS`), not out |
| Availability | Partly | Containers restart by themselves; AWS recovers failed hardware. One server, stopped at night on purpose |
| Reliability | Yes | Transactions, retries, restore test (`deploy/aws/db-restore-test.sh`) |
| Single point of failure | Yes, known | The one EC2 server. Accepted for cost; backups are the cover |
| Latency vs throughput vs bandwidth | Partly | Slow requests (over 300 ms) are logged; responses are gzipped |
| Consistent hashing | No | Needs several cache or database nodes |
| CAP theorem | Partly | One database, so consistent; the offline desktop till chooses availability and syncs later |

## Networking

| Topic | Fit | In NakamaDesk |
|---|---|---|
| OSI model, IP, TCP vs UDP | Yes | Only TCP ports 80 and 443 are open (`deploy/aws/nakama.yaml`) |
| HTTP/HTTPS | Yes | Caddy gets and renews certificates (`deploy/caddy/Caddyfile`) |
| DNS | Yes | `api.vrikshastudios.com` points at a fixed IP |
| Proxy vs reverse proxy | Yes | Caddy is the reverse proxy in front of the API |
| Checksums | Partly | App update downloads ship with a SHA-256 file |

## Load balancing

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Load balancers, algorithms, DNS balancing, anycast | No | One API server. Worth it when there is a second one |

## APIs and security

| Topic | Fit | In NakamaDesk |
|---|---|---|
| What is an API, API styles, REST | Yes | REST routes in `app/api/` |
| Idempotency | Yes | `client_id` on sales, operation log on sync (`app/services/sync_service.py`); the same website order sent twice within a minute is saved once |
| GraphQL, gRPC | No | Our own apps are the only clients; REST is enough |
| Rate limiting | Yes | Sliding window per address (`app/core/ratelimit.py`), sign-in lockout (`app/services/login_guard.py`) |
| Authentication vs authorization | Yes | Sign-in (`app/core/security.py`), permissions (`app/iam/`) |
| Session vs token, JWT | Yes | JWT, with a version number so old tokens can be cut off (`app/db/deps.py`) |
| OAuth 2 | Partly | Only outbound, to Google for phone push (`app/core/push_loop.py`) |

## Communication

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Server-sent events | Yes | `GET /events` tells apps what changed (`app/services/live_service.py`) |
| Webhooks | Yes | Razorpay (signature checked) and Brevo (shared secret) |
| Long polling, WebSockets, WebRTC | No | SSE covers one-way updates |
| Pub/Sub | Yes | Postgres `LISTEN` / `NOTIFY` carries changes to every worker |
| Message queues | Partly | Owner mail waits in a database table and is sent by a background loop |
| Delivery semantics | Yes | Mail is at-least-once; a unique key stops the same news being queued twice |
| Dead letter queues | Partly | After 8 failed tries a mail is left in the table with its last error |
| Message brokers | No | Postgres is enough at this volume |

## Caching

| Topic | Fit | In NakamaDesk |
|---|---|---|
| What is caching | Yes | Redis, for what website visitors read (`app/core/cache.py`) |
| Strategies | Yes | Cache-aside: check Redis, else read Postgres and keep the answer |
| Eviction policies | Yes | `volatile-lru` with a 48 MB limit |
| Invalidation | Yes | A version number in every key, raised when website data is saved; 60 s expiry as backstop |
| CDN | Partly | The website itself is on Vercel; product photos are served by the API |
| Cache warming | No | A cold miss is one cheap query |
| Cache stampede | No | Too little traffic for many misses at once; add a per-key lock if that changes |

## Databases

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Database types, SQL vs NoSQL, relational | Yes | Postgres: money and stock need relations and transactions |
| ACID transactions | Yes | Row locks (`FOR UPDATE`), version checks on items, 10 s lock timeout, 409 on a write conflict (`app/core/db_errors.py`) |
| B-trees | Yes | Postgres indexes |
| Key-value store | Yes | Redis, as the cache |
| Document database | Partly | `JSONB` columns for loose data such as dimensions |
| Full-text search | Partly | Catalogue search uses `ILIKE`; use Postgres full-text if the catalogue grows large |
| LSM trees, wide-column, time series, graph, vector | No | No data of that shape |

## Database scaling

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Indexing | Yes | Declared on the models, created by migrations |
| Query optimization | Yes | Eager loading to avoid N+1 queries; Postgres logs queries over 500 ms |
| Connection pooling | Yes | SQLAlchemy pool (`app/db/session.py`) |
| Denormalization | Yes | `items.current_stock` is kept beside the movement history |
| Materialized views | No | Reports are fast enough computed live |
| Partitioning, replication, sharding | No | One small database |

## Storage

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Block storage | Yes | The server's EBS disk holds the database |
| Object storage | Yes | S3 for photos, 3D models and backups; large uploads go straight to S3 with signed links |
| Distributed file systems, erasure coding | No | S3 does this internally |

## Architecture

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Client-server | Yes | Four clients, one API |
| Monolith | Yes | Deliberate: two people run it |
| Hexagonal | Partly | `api -> services -> repositories -> models`; not strict |
| Event-driven | Partly | Change notices over `NOTIFY` |
| Event sourcing | Partly | The accounts ledger and stock movements are append-style histories; they are not the only source of truth |
| CQRS | No | Reads and writes share one model |
| Microservices, serverless, peer-to-peer | No | See `docs/MICROSERVICES_DESIGN.md`; not worth the cost now |

## Microservices patterns

| Topic | Fit | In NakamaDesk |
|---|---|---|
| API gateway | Partly | Caddy is the single way in, but only forwards |
| Backend for frontend | Partly | `/public/*` is a separate surface for the website that never returns costs |
| Circuit breaker | No | Outside calls have timeouts; the cache is skipped when Redis fails |
| Service discovery, sidecar, bulkhead, strangler fig, service mesh | No | There is only one service |

## Distributed systems

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Challenges of distribution, handling failures | Partly | The offline till: retries and idempotency |
| Consistency models | Partly | Strong on the server, eventual for offline devices (last write wins; stock as differences) |
| Clock synchronization | No | Offline bills are only ever added, so no device clock has to win a conflict |
| Heartbeats | Partly | Health checks, and a ping on live connections every 25 s |
| Leader election | Partly | A Postgres advisory lock lets only one run post to the ledger |
| Split brain, logical, Lamport and vector clocks, consensus, Paxos, Raft, gossip, CRDTs, operational transformation | No | One database decides everything |

## Distributed transactions

| Topic | Fit | In NakamaDesk |
|---|---|---|
| The problem | Yes | Money moves at Razorpay and the record is in Postgres: the server checks with Razorpay, and the webhook catches what the browser missed |
| Outbox pattern | Yes | The desktop queues offline sales; the server writes alert mail in the same transaction as the change |
| Saga | No | No flow spans several services |
| Two-phase and three-phase commit | No | One database |

## Data structures for scale

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Geospatial | Partly | Point-in-boundary check for attendance (`app/services/geo_polygon.py`); a handful of places needs no spatial index |
| Geohash, quad trees, R-trees, S2/H3 | No | Same reason |
| Bloom, cuckoo, skip list, count-min, HyperLogLog, Merkle, MinHash | No | Exact answers are cheap at this size |

## Big data

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Batch vs stream | Partly | The ledger is posted in batches every 5 minutes |
| ETL | Partly | That same job turns business records into ledger entries |
| CDC, MapReduce, lakes, warehouses, lakehouse, Lambda and Kappa, streaming engines | No | The data fits in one small database |

## Deployment

| Topic | Fit | In NakamaDesk |
|---|---|---|
| CI/CD | Yes | `.github/workflows/backend-ci.yml`; the server deploys only a commit that passed |
| Rollbacks, immutable releases | Yes | `deploy/aws/release.sh` goes back if the new version is unhealthy (code only, not the database) |
| Schema migrations | Yes | Alembic, additive only |
| Feature flags | Partly | Features switch on by environment setting (e.g. `REDIS_URL`) |
| Rolling, blue-green, canary, A/B testing | No | Need a second server or far more users |

## Observability

| Topic | Fit | In NakamaDesk |
|---|---|---|
| Logging | Yes | Container logs with rotation, activity log of every change |
| Alerts and monitoring | Partly | Owner mail for business events; `/health` checks the database and backups can check in with a monitor (set up in `docs/DEPLOY_AWS.md`, "Alerts") |
| Dashboards and runbooks | Partly | `docs/DEPLOY_AWS.md`, `docs/RESTORE.md`; no server dashboard |
| Three pillars, log aggregation, metrics, tracing | No | Only logs so far |

## Security

| Topic | Fit | In NakamaDesk |
|---|---|---|
| SSL/TLS | Yes | Caddy, with HSTS |
| Encryption at rest | Yes | EBS and S3 are encrypted |
| Secrets management | Yes | AWS Secrets Manager |
| Password management | Yes | bcrypt hashes |
| RBAC | Yes | Roles stored as data (`app/iam/`) |
| SAML | No | No company sign-in to connect to |

## Known gaps

1. The uptime monitor and backup check-in still have to be switched on (`docs/DEPLOY_AWS.md`, "Alerts").
