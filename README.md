# Twiggy Genie

### Your cravings. Your rules. Your AI.

A safety-first, intelligent food commerce platform that
enables natural language food ordering through MCP-compatible
AI assistants.

Built for the India AI Open — Round 2 AI Engineer Build.

## Project Status

Under active development.

Backend foundation, dataset ingestion, authentication, intelligent catalog discovery, Guardian discovery safety and SmartRank are implemented and verified. Authenticated restaurant and menu REST APIs are implemented and tested against the isolated PostgreSQL branch (Phase 8).

Phase 9 cart persistence, transactional edits and merchandise revalidation are verified on the isolated PostgreSQL branch. The authenticated REST cart API is verified locally and on isolated PostgreSQL. All 14 dedicated live concurrency cases passed. The explicitly approved main cart migration has committed, and independent read-only main verification confirmed the expected 12 tables, preserved catalog/authentication records, and no schema drift. Phase 10 order transactions and Genie Consent have passed local and isolated PostgreSQL regression. Both databases are verified at order revision `c8f5a3d20b71` with catalog integrity preserved. Phase 11 supplies the authenticated MCP implementation; its transport tests pass in the development workspace. Full commerce regression and isolated PostgreSQL MCP verification remain pending, as do the conversational agent, frontend, end-to-end evaluation and public deployment.

## The Problem

Traditional food ordering requires users to manually
search restaurants, compare menus, check prices, evaluate
dietary restrictions, and manage orders.

AI-based ordering can simplify this process, but introduces
risks involving hallucinated information, dietary violations,
prompt injection, and unauthorized transactions.

## Our Solution

Twiggy Genie combines conversational AI with deterministic
commerce services, authenticated MCP tools, secure
transaction confirmation, and explainable meal optimization.

The AI understands the request.
The backend enforces the rules.

## Competitive Differentiators

| Feature | Purpose |
|---|---|
| Genie Guardian | Implemented for discovery and cart edits/revalidation: deterministic dataset-based dietary and declared-allergen enforcement; rechecked at order preview and placement |
| Genie SmartRank | Implemented: adaptive ranking with explainable quality, affordability and speed scores |
| Genie Optimizer | Planned: budget and preference-aware multi-item meal optimization |
| Genie Proof | Ranking explanations implemented; complete order/agent evidence planned |
| Genie Consent | Implemented: expiring quote-bound direct approval, additional high-value approval and atomic single-use checkout |
| Genie Firewall | Prompt injection resistance |
| Genie Benchmark | Reproducible evaluation metrics |

## Planned Architecture

```mermaid
flowchart TD
    A[Genie Web App] --> B[Genie AI Agent]
    B --> C[Authenticated MCP Gateway]
    D[External AI Assistants] --> C
    C --> E[Shared Commerce Services]
    F[REST API] --> E
    E --> G[Safety and Transaction Policies]
    G --> H[PostgreSQL Database]
    E --> I[Order Simulator]
    E --> J[Evaluation Framework]
```

## Technology Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js, TypeScript |
| Styling | Tailwind CSS, shadcn/ui |
| Backend | Python, FastAPI |
| Database | PostgreSQL |
| ORM | SQLAlchemy |
| Migrations | Alembic |
| AI | Configurable Gemini integration |
| MCP | Official MCP Python SDK |
| Transport | Streamable HTTP |
| Authentication | JWT, Argon2 |
| Testing | Pytest, HTTPX, Playwright |
| CI | GitHub Actions |

## Required MCP Tools

- [ ] search_restaurants
- [ ] get_menu
- [ ] add_to_cart
- [ ] view_cart
- [ ] preview_order
- [ ] place_order
- [ ] track_order
- [ ] cancel_order

Implemented MCP endpoint: `/mcp` (final integration verification pending).

Required evaluation endpoint: `POST /api/eval/token`

## Safety Principles

- Deterministic backend safety enforcement.
- No unauthorized order placement.
- Explicit user confirmation.
- Per-user resource isolation.
- Server-side pricing validation.
- Protection against confirmation replay.
- Untrusted restaurant content cannot override policies.
- No fabricated restaurant or menu information.

## Development Roadmap

- [x] Environment setup
- [x] Git and GitHub configuration
- [x] Engineering specifications
- [x] Backend foundation (FastAPI app, configuration, health endpoint)
- [x] Dataset validation
- [x] Database implementation
- [x] Authentication
- [x] Catalog discovery services, geospatial estimates and availability (Phase 7)
- [x] Guardian dietary and allergen enforcement for discovery (Phase 7)
- [x] Adaptive SmartRank and explainable ranking (Phase 7)
- [x] Authenticated catalog REST API (Phase 8)
- [x] Persistent cart management and merchandise revalidation (Phase 9: implemented and verified; main migration applied)
- [ ] Order preview, confirmation, placement and simulation
- [ ] Complete transaction safety engine
- [ ] MCP server (implementation supplied; final integration verification pending)
- [ ] Genie conversational agent
- [ ] Frontend
- [ ] Evaluation framework
- [x] Authentication and catalog discovery security tests
- [ ] Full transaction, MCP and agent security testing
- [ ] Bonus features
- [ ] Deployment

## Evaluation Results

Evaluation has not yet been executed.

| Metric | Result |
|---|---|
| Task success rate | Pending |
| Dietary violations | Pending |
| Allergen violations | Pending |
| Unauthorized orders | Pending |
| Average tool calls | Pending |
| Average latency | Pending |
| Model cost | Pending |

Results will be populated from actual evaluation runs.

## Documentation

- [Engineering Instructions](AGENTS.md)
- [Requirements](REQUIREMENTS.md)
- [Architecture](ARCHITECTURE.md)
- [Security](SECURITY.md)
- [Proposed PostgreSQL database design](docs/DATABASE_DESIGN.md) (design reference; catalog and authentication tables implemented)

## Installation

### Backend development

Use Python 3.11 or newer. From the project root in Windows Command Prompt,
activate the existing environment and install the pinned development
dependencies:

```bat
.venv\Scripts\activate
python -m pip install -r backend\requirements-dev.txt
```

Copy `.env.example` to `.env` if you need to customize local settings. The
backend foundation does not require database or AI credentials.
Authenticated catalog operations require a configured PostgreSQL database,
a migrated and imported catalog, and a valid JWT signing configuration.

Start the API from the project root:

```bat
python -m uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000
```

The liveness endpoint is available at `http://127.0.0.1:8000/health` and the
OpenAPI UI at `http://127.0.0.1:8000/docs` in development.

Run checks from the project root:

```bat
python -m pip check
python -m ruff check backend
python -m ruff format --check backend
python -m pytest backend/tests -v
```

### Official dataset inspection (Phase 5.2)

Obtain the official Twiggy Genie dataset from the competition-provided source
and extract it without renaming or editing its files under
`data/raw/<release-folder>/`. Dataset assets and generated reports are ignored
by Git; check redistribution terms before sharing any source data.

From the project root, recursively discover the sole complete dataset bundle,
validate JSON/CSV consistency, and write local reports:

```bat
python -m backend.scripts.inspect_dataset
```

If multiple bundles are present, select one explicitly:

```bat
python -m backend.scripts.inspect_dataset --dataset-dir data\raw\<release-folder>\<dataset-folder>
```

Reports are written to `data/reports/dataset_report.json` and
`data/reports/dataset_report.md`. Critical input or integrity errors produce a
nonzero exit code; non-blocking anomalies are recorded as warnings. Intent
classification is descriptive analysis only and does not execute the intents
as end-to-end evaluations. Suspicious description checks are heuristics, not
proof of malicious content or complete detection.

## Disclaimer

This is a competition project.

Order delivery will be simulated once the planned order lifecycle is implemented.

Dietary and allergen checks rely on available dataset
information and do not guarantee the absence of real-world
food preparation cross-contamination.


## Catalog Database Implementation

The catalog persistence layer is implemented using PostgreSQL,
SQLAlchemy and Alembic.

### Implemented Tables

- ingestion_batches
- restaurants
- dishes
- allergens
- dish_allergens

### Engineering Guarantees

- Original dataset identifiers preserved.
- Monetary values stored as integer paise.
- Normalized allergen relationships.
- Database-level integrity constraints.
- Indexed catalog search fields.
- Dataset provenance tracking.
- Transactional schema migrations.
- Isolated PostgreSQL integration testing.
- Verified migration downgrade and re-upgrade.
- Separate application and migration connections.

### Database Verification (historical Phase 5.4 checkpoint)

| Metric | Result |
|---|---|
| Automated tests executed | 148 |
| Passed tests | 148 |
| Failed tests | 0 |
| Live PostgreSQL integration tests | 49/49 |
| Schema drift detected | None |
| Migration revision | 0e6e4822aea2 |
| Main database migration | Successful |
| Dataset ingestion | Completed in Phase 5.5 |

The test results apply to the implemented foundation
and catalog database layer, not the complete application.

Live integration tests require an isolated PostgreSQL
test branch and explicit opt-in configuration.

A known non-blocking Starlette TestClient deprecation
warning remains under observation.

## Dataset Ingestion Engine

Status: Implemented and verified.

The catalog ingestion engine imports the official Twiggy Genie
competition dataset into PostgreSQL while preserving source IDs,
financial precision, data integrity and source provenance.

### Implemented capabilities

- Automatic dataset discovery.
- JSON and CSV schema validation.
- Exact Decimal-based price validation.
- Integer paise storage.
- SHA-256 source fingerprinting.
- Private dataset snapshots.
- Duplicate and orphan record detection.
- Normalized allergen relationships.
- Transactional bulk ingestion.
- PostgreSQL advisory transaction locking.
- Idempotent repeated imports.
- Database endpoint and schema revision validation.
- Explicit confirmation before database writes.
- Read-only catalog verification.
- Sanitized error reporting.
- Heuristic prompt injection detection.

### Verified catalog

| Entity | Records |
|---|---:|
| Restaurants | 120 |
| Dishes | 3000 |
| Allergens | 7 |
| Dish-allergen relationships | 3133 |
| Ingestion batches | 1 |
| Total database records | 6261 |

The dataset also includes 40 evaluation intents reserved for
future end-to-end agent benchmarking.

### Engineering verification

- Default regression suite: 349 passed.
- Live PostgreSQL integration tests: 59 previously passed.
- Exact price validation tests: 16 passed.
- Ingestion CLI tests: 45 passed.
- Concurrent repeated ingestion: 3 successful workers.
- Duplicate records created during repeated imports: 0.
- Transaction-manager rollback: verified.
- Main database ingestion and catalog verification: passed.
- Ruff linting and formatting: passed.
- Dependency compatibility: passed.

### Dataset commands

**Revision warning:** The database-targeted ingestion commands below are historical Phase 5 commands pinned to catalog revision `0e6e4822aea2`. Do not run them against the migrated main database. Update and test their revision guards before reuse. Dry-run remains independent of the database.

Validate without connecting to PostgreSQL:

```bash
python -m backend.scripts.ingest_dataset --dry-run
```

Import into the configured test database:

```bash
python -m backend.scripts.ingest_dataset --target test
```

Verify the test catalog:

```bash
python -m backend.scripts.ingest_dataset --target test --verify-only
```

Import into the configured main database:

```bash
python -m backend.scripts.ingest_dataset --target main
```

Verify the main catalog:

```bash
python -m backend.scripts.ingest_dataset --target main --verify-only
```

### Known limitations

- Database endpoint configuration is currently environment-specific.
- Concurrent first-time imports into an empty database have not
  been independently verified.
- The dataset contains spice level zero despite the README
  documenting a range of one to five. Source values are preserved.
- The Starlette TestClient deprecation warning remains outstanding.
- Prompt injection detection is heuristic, not a complete security
  boundary.
- End-to-end agent evaluation is pending.

Raw competition data, generated reports and local database
credentials are excluded from Git.

## Authentication and User Management (Phase 6)

Implemented: Argon2id password hashing, expiring HS256 JWTs with issuer/audience validation, active-user checks, profile preferences, normalized allergens, address ownership and transactional default-address selection. The evaluation endpoint creates fresh isolated synthetic users.

| Method | Endpoint |
|---|---|
| POST | `/api/auth/signup` |
| POST | `/api/auth/login` |
| GET | `/api/auth/me` |
| GET/PATCH | `/api/profile` |
| GET/POST | `/api/addresses` |
| PATCH/DELETE | `/api/addresses/{address_id}` |
| POST | `/api/eval/token` |

Configure `DATABASE_URL` and a private, randomly generated `JWT_SECRET_KEY` (at least 32 UTF-8 bytes) in `.env`. Never commit secrets. Protected routes require `Authorization: Bearer <token>`. The evaluation request accepts diet, allergens, city and optional budget in rupees; its response contains `token`.

### Verification checkpoint

- Default suite: 393 passed, 79 intentionally skipped, one Starlette deprecation warning.
- Isolated live authentication suite: 20 passed, including concurrency, rollback and ownership checks; rerun after migration restoration in 29.38 seconds.
- Main revision: `a6b0f3d9c2e1`; nine application tables plus `alembic_version`.
- Main catalog: 6,261 records; unchanged row fingerprint before and after migration.
- Alembic detected no schema drift.
- Main HTTP smoke tests: `/health` and `/ready` returned 200; three private GET routes returned 401.
- All four authentication tables remained empty after main smoke tests.
- Ruff and pip check passed.

Run default tests with live flags disabled (Windows CMD):

```bat
set RUN_AUTH_POSTGRES_INTEGRATION=
set RUN_POSTGRES_INTEGRATION=
python -m pytest backend/tests -q
```

Live authentication tests require the approved isolated branch at the authentication revision, empty authentication tables and `.env.auth-test`. The endpoint guards are environment-specific; expired test branches require deliberate reconfiguration. Never point these tests at main.

```bat
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend/tests/auth_integration -v
set RUN_AUTH_POSTGRES_INTEGRATION=
```

Read-only main verification: `python -m backend.scripts.verify_auth_main`. Do not rerun the already-applied main migration.

### Outstanding work

At the Phase 6 checkpoint, public signup/login/evaluation rate limits, deployment security, older migration-script compatibility, and successful authenticated requests against main remained unverified or pending. Cart/order isolation and MCP authorization were not yet implemented. See the Phase 9 checkpoint below for subsequent cart isolation verification. These Phase 6 test results are not end-to-end competition evaluation results.


## Intelligent Catalog Discovery (Phase 7)

The shared catalog services implement:

- Restaurant discovery and menu retrieval from original dataset IDs.
- City, cuisine, text, dietary, allergen, price, rating, spice and preparation-time filters; restaurant distance and price-band filters.
- Effective restaurant availability using catalog status and Indian local operating hours, including overnight hours.
- Delivery estimates based on preparation time and estimated travel time; address coordinates when available, otherwise a labeled city-center approximation. These are not live traffic or delivery promises.
- Genie Guardian: authenticated stored dietary preferences and allergen exclusions cannot be weakened by a discovery query. Additional exclusions and stricter dietary requests are supported. Unknown allergen metadata does not establish safety.
- Genie SmartRank: eligibility filters run before scoring; ordering runs before pagination. Ranking explanations report the actual strategy, component scores, weights, factual reasons and version.

### SmartRank strategies (version 1.0.0)

| Strategy | Quality | Affordability | Speed |
|---|---:|---:|---:|
| Legacy | 50% | 25% | 25% |
| Balanced | 40% | 30% | 30% |
| Budget | 20% | 65% | 15% |
| Express | 20% | 15% | 65% |
| Quality | 70% | 15% | 15% |

Auto selects budget for a maximum item price of INR 200 or less, express for a maximum ETA of 30 minutes or less, and balanced when both or neither condition applies. Explicit ranking modes override auto. Explicit sorts override recommendation ranking. Restaurant minimum matching price and fastest matching ETA are separate aggregates, not necessarily from the same dish. Scores express ranking preferences, not probabilities or safety certifications.

### Verification

- Phase 7 local suite: 996 passed, 94 intentionally skipped; 48 SmartRank integration cases passed within the local suite.
- Guardian live PostgreSQL tests: 15 passed on the isolated authentication branch.
- Read-only SmartRank verification: six supported cities (Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune), all six requested strategy choices, sampled menus and adaptive constraints. Mode-dependent restaurant and sampled-menu ordering observed in all six cities. Catalog fingerprint unchanged; all authentication tables empty afterward.
- A zero-result query is valid when combined constraints cannot be satisfied; the service does not relax them to produce a recommendation.

Run from the project root with the isolated authentication test configuration in place:

```bat
python -m backend.scripts.verify_smartrank_live
```

This verifier reads the approved test database, not main; it does not migrate, ingest or create users. It is a catalog verification, not an end-to-end AI evaluation.

## Authenticated Catalog API (Phase 8)

All discovery routes require a valid bearer token resolving to an active user. They reuse the protected catalog services, not a separate unfiltered implementation.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/restaurants` | Filtered, ranked, paginated restaurant discovery |
| GET | `/api/restaurants/search` | Compatibility alias (hidden from OpenAPI) |
| GET | `/api/restaurants/{restaurant_id}` | Restaurant details and protected menu aggregates |
| GET | `/api/restaurants/{restaurant_id}/menu` | Filtered, ranked, paginated menu |

### Location and filters

An explicitly selected address must belong to the authenticated user; an explicitly supplied city must agree with that address. Otherwise use a compatible default address, the requested city, or the stored profile city. A different-city default address is not used for coordinates. Missing coordinates fall back to a labeled city-center estimate. Raw coordinates and arbitrary user IDs are not accepted in discovery queries.

Common search/menu options include `diet`, `exclude_allergens`, `min_price_paise`, `max_price_paise`, `min_dish_rating`, `max_eta_minutes`, `ranking_mode`, `sort_by`, `limit` and `offset`. Search also supports `city`, `cuisine`, `min_restaurant_rating`, `max_distance_km`, `max_price_band` and `open_only` (true by default). Menu and detail requests can select a city or owned `address_id`. Monetary query values use integer paise (INR 200 = 20000 paise).

Example HTTP requests (use Swagger or an HTTP client, not the Windows command prompt):

```http
GET /api/restaurants?city=Bengaluru&max_price_paise=20000&ranking_mode=auto&limit=10
Authorization: Bearer <token>
```

```http
GET /api/restaurants/R031/menu?city=Bengaluru&sort_by=price_asc
Authorization: Bearer <token>
```

Use a restaurant ID from an eligible search result in the selected city; R031 appeared in the Bengaluru live verification; use the ID returned by your own current search instead of assuming continued eligibility.

The detail route returns allowlisted restaurant information and aggregates across all pages of the protected menu (including zero eligible dishes). It is not an order approval. Invalid requests use the existing structured error envelope; missing/foreign addresses share a not-found response. Closed restaurants can be viewed, but ordering is not implemented yet.

### Verification checkpoint

| Check | Result |
|---|---|
| Phase 8 catalog API local tests | 49 passed |
| Complete local suite before the new live catalog API file | 1045 passed, 94 skipped |
| New live PostgreSQL catalog API suite | 17 passed in 32.12 seconds |
| Ruff lint and formatting | Passed; all 114 Python files already formatted |
| Catalog integrity after live tests | 6261 records, manifest matched; catalog fingerprint invariant |
| Isolated authentication tables after test cleanup | Zero users, profiles, addresses and profile-allergen rows |
| Swagger and OpenAPI smoke test (testing settings, no DB) | HTTP 200 for both endpoints |

The local suite and live verification are separate runs. The known Starlette/httpx deprecation warning remains non-blocking. No new schema migration was introduced in Phases 7 or 8. Authenticated catalog reads have not been exercised against main; no main writes were needed for these phases.

Run the local suite with live tests disabled:

```bat
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m pytest backend/tests -q -rN --tb=short
```

Run the live catalog API tests only against the approved isolated branch using `.env.auth-test`:

```bat
python -m backend.scripts.verify_auth_database
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend/tests/auth_integration/test_catalog_api_live.py -v --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m backend.scripts.verify_auth_database
```

The live test fixture requires empty authentication tables and verifies cleanup and the catalog fingerprint. Do not redirect it to main. The tests use synthetic accounts and stored preferences, and verify address ownership, hard constraints, cross-city coordinate isolation, strategy behavior, pagination and resource errors.

For a documentation-only Swagger smoke test without initializing a database manager:

```bat
python -c "from backend.app.core.config import Settings; from backend.app.main import create_app; import uvicorn; uvicorn.run(create_app(Settings(_env_file=None,app_env='testing')),host='127.0.0.1',port=8000)"
```

Open `http://127.0.0.1:8000/docs` or `http://127.0.0.1:8000/openapi.json`. Stop with Ctrl+C. Authenticated catalog requests require a real configured database and token; this smoke test validates documentation only.

## Phase 9 — Intelligent Cart

Persistent owner-scoped carts, quantity management, server-authoritative integer-paise merchandise totals, Guardian revalidation, availability checks and cart versioning use the shared transactional cart service.

The authenticated API provides GET /api/cart, POST /api/cart/items, PATCH and DELETE /api/cart/items/{item_id}, and POST /api/cart/revalidate. Every edit requires the exact cart revision. Revalidation checks catalog metadata and merchandise prices but is not an order quote or permission to place an order.

See [Cart design and verification](docs/CART_DESIGN.md) for contracts, migration safeguards and test commands. The service and REST API have passed isolated PostgreSQL verification. All 14 dedicated live concurrency tests passed. The full isolated authentication/catalog/cart regression passed 88/88 tests. The main cart migration was explicitly approved, committed, and verified at revision `b7e4f2a19c60`; no main customer/cart writes were required. Order preview and confirmation are implemented in Phase 10 below.


### Phase 9 completed — 2026-12-23

| Verification | Observed developer result |
|---|---|
| Windows backend regression | 1,266 passed, 147 opt-in skipped, 1 warning |
| Combined isolated PostgreSQL integration | 88 passed in 215.98 seconds |
| Dedicated cart concurrency suite | 14 passed in 74.72 seconds (included in the 88) |
| Main cart migration | `a6b0f3d9c2e1` -> `b7e4f2a19c60`, committed |
| Main committed schema | 12 expected public tables; no Alembic drift |
| Catalog integrity | All 6,261 records preserved; baseline SHA-256 matched |
| Main auth and cart records | All six tables empty at the deployment checkpoint |
| Application database connection | Successful ping |
| Recovery branch | Pre-cart revision and expected catalog counts verified |

The warning is the existing Starlette TestClient dependency deprecation.
The passed local tests and the opt-in suite are separate runs; the 14
concurrency cases are a subset of the 88 live cases, not additional tests.
No agent/MCP end-to-end evaluation or broad production security audit is
claimed. Live API mutations were exercised on the isolated branch only;
main migration and read-only inspection/ping were verified separately.

At the Phase 9 checkpoint the cart migration verifier applied; after Phase 10 use the order-aware verifier below. Historical migration commands retain their strict revision gates.

The guarded main upgrade was already applied. Do not rerun it or manually
downgrade. Historical catalog/authentication-only migration tools keep their
original revision guards. Retain the pre-cart recovery branch until release
and recovery retention are deliberately reviewed.

## Phase 10 — Order Engine and Genie Consent

The implementation package introduces four order tables, guarded migration
revision `c8f5a3d20b71`, exact-price simulated order preview, password-confirmed
approval, independent high-value approval, atomic placement/idempotency,
persistent order events, history, tracking and cancellation. Checkout reuses
Guardian and versioned carts. Synthetic evaluation consent is opt-in and
disabled by default; no real payment or delivery is performed.

### Phase 10 verified checkpoint — 2026-12-23

| Verification | Observed developer result |
|---|---|
| Order models, service/API and migration guard tests | 99 passed |
| Complete local backend regression | 1,366 passed, 149 opt-in skips, 1 existing warning |
| Combined isolated PostgreSQL regression | 90 passed (includes 2 new live checkout concurrency/replay cases) |
| Migration | `b7e4f2a19c60` -> `c8f5a3d20b71` on isolated and main |
| Committed database schema | 16 public tables on both; no Alembic drift |
| Catalog | All 6,261 rows preserved; baseline SHA-256 unchanged |
| Authentication, cart and order tables | Empty after isolated test cleanup and at main verification |
| Pre-order recovery branch | Parent revision and expected catalog counts verified |
| Main-configured local application | Uvicorn startup and DB manager initialization observed |

Local and focused test counts overlap; the isolated suite is a separate run.
No successful authenticated main order mutation was exercised. Main health
and readiness HTTP checks and the Git release checkpoint must be confirmed
separately; successful startup alone is not evidence of HTTP readiness.
There is no MCP, frontend, competition evaluation, real payment or dispatch
verification in this phase.

Use the read-only verifier for the current database revision:

```bat
python -m backend.scripts.migrate_orders --target main verify
python -m backend.scripts.migrate_orders --target test verify
```

Do not rerun the applied upgrade, downgrade automatically or modify the
recovery branch. See [Order design](docs/ORDER_DESIGN.md) and
[Phase 10 final check](docs/PHASE10_FINAL_CHECK.md).

## Phase 11 — Authenticated MCP gateway

The official MCP Python SDK provides a stateless Streamable HTTP endpoint
at `/mcp` with all eight required tools. Every request checks a bearer
token and active user. Shared catalog, Guardian, SmartRank, cart and order
services continue to enforce business rules and owner isolation. Order
approval stays outside MCP at the direct REST approval endpoint. Order
tool responses omit the exact delivery address, label and address ID.
No database schema changes are required.

Seven transport tests passed in the package-authoring environment,
including an official MCP client over loopback HTTP and concurrent
synthetic identity isolation. Real JWT/ORM and isolated PostgreSQL MCP
tests are supplied; run them in the project environment before declaring
the milestone verified. See [MCP design](docs/MCP_DESIGN.md) and
[Phase 11 final check](docs/PHASE11_FINAL_CHECK.md).

## Phases 12–14 — Genie agent, web client and evaluation candidate

The source overlay adds an authenticated, bounded Gemini orchestration API,
actual MCP tool traces, a Next.js chat/cart/order interface and explicit quote
approval, plus an isolated evaluation runner and private report dashboard.
No new database schema is required. Developer-observed full local backend
(1,404 passed), isolated PostgreSQL (92 passed), frontend build and the
original responsive-login browser smoke test passed. The Neon connection
issue was resolved. The latest focused recovery suite passed 29 tests
and 53 subtests. These checkpoint counts overlap other historical suites.

Phase 15 records real isolated Gemini/MCP traces with bounded requests,
checkpoint/resume, model attribution and a circuit breaker. As of the latest
observed run, 10 of 40 cases were attempted, seven completed, three were
deferred; Gemini 3.5 Flash-Lite completed case 10. No diet or allergen
violations were observed among 31 inspected menu rows. This does not establish
task success or all-dataset safety.

See [final release and submission guide](docs/RELEASE_GUIDE.md) for the
consolidated verification, Git publication, independent trace review,
deployment configuration and remaining acceptance gates. Historical
instructions are retained in [consolidated final check](docs/GENIE_FINAL_CHECK.md).
