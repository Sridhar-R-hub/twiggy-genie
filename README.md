# Twiggy Genie

### Your cravings. Your rules. Your AI.

A safety-first, intelligent food commerce platform that
enables natural language food ordering through MCP-compatible
AI assistants.

Built for the India AI Open — Round 2 AI Engineer Build.

## Project Status

Under active development.

Backend foundation, catalog ingestion, and authentication are implemented and verified. Commerce, MCP, agent, frontend and end-to-end evaluation remain pending.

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

## Planned Competitive Differentiators

| Feature | Purpose |
|---|---|
| Genie Guardian | Deterministic dietary and allergen enforcement |
| Genie Optimizer | Budget and preference-aware meal optimization |
| Genie Proof | Explainable recommendations |
| Genie Consent | Secure transaction confirmation |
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

Planned MCP endpoint: `/mcp`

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
- [ ] Commerce services
- [ ] Safety engine
- [ ] MCP server
- [ ] Genie conversational agent
- [ ] Frontend
- [ ] Evaluation framework
- [ ] Security testing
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

Order delivery is simulated.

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

Public signup/login/evaluation rate limits, deployment security, older migration-script compatibility, and successful authenticated requests against main remain unverified or pending. Cart/order isolation and MCP authorization are not implemented. These test results are not end-to-end competition evaluation results.
