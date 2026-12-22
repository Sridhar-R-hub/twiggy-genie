# Twiggy Genie

### Your cravings. Your rules. Your AI.

A safety-first, intelligent food commerce platform that
enables natural language food ordering through MCP-compatible
AI assistants.

Built for the India AI Open — Round 2 AI Engineer Build.

## Project Status

Under active development.

Architecture and engineering specifications are being
established. Application functionality and evaluation
results will be updated as implementation progresses.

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
- [ ] Dataset validation
- [ ] Database implementation
- [ ] Authentication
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
- [Proposed PostgreSQL database design](docs/DATABASE_DESIGN.md) (design only; no database tables or dependencies installed)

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

### Database Verification

| Metric | Result |
|---|---|
| Automated tests executed | 148 |
| Passed tests | 148 |
| Failed tests | 0 |
| Live PostgreSQL integration tests | 49/49 |
| Schema drift detected | None |
| Migration revision | 0e6e4822aea2 |
| Main database migration | Successful |
| Dataset ingestion | Pending |

The test results apply to the implemented foundation
and catalog database layer, not the complete application.

Live integration tests require an isolated PostgreSQL
test branch and explicit opt-in configuration.

A known non-blocking Starlette TestClient deprecation
warning remains under observation.
