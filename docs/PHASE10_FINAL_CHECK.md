# Phase 10 consolidated verification (Windows CMD)

Baseline: main 34a2dc2670263d350d09a45ebda9c3cef79e8d6c, cart database
revision b7e4f2a19c60 on the main and isolated databases.
The bundle is complete replacement/addition files, relative to the repo root.
Do not extract outside D:\Projects\twiggy-genie. Do not overwrite .env or
database credentials. No dependency changes are required.

## 1. Local quality and regression, no live database writes

From your activated .venv at the project root:

```cmd
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m pip check
python -m ruff check --select I --fix backend
python -m ruff format backend
python -m ruff check backend
python -m ruff format --check backend
python -m pytest backend/tests/test_order_models.py backend/tests/test_orders.py backend/tests/test_order_migration_guard.py -q --tb=short
python -m pytest backend/tests -q -rN --tb=short
python -m alembic heads
python -m alembic upgrade b7e4f2a19c60:c8f5a3d20b71 --sql > order_migration_review.sql
python -m backend.scripts.migrate_orders --target test preflight
```

Expected: no failed tests or lint errors; PostgreSQL tests skipped because
flags are disabled; one Alembic head c8f5a3d20b71; preflight reports the
approved isolated database, 12 tables, preserved catalog and parent revision.
Review offline SQL: four new tables and one cart uniqueness key, no existing
table drops or row deletions. If any check fails, stop. The existing
Starlette warning is known.

## 2. Isolated database migration and complete live check

Only after section 1 passes. Verify target is the isolated auth test endpoint;
do not switch credentials or change endpoint guards.

```cmd
python -m backend.scripts.migrate_orders --target test upgrade
```

When the plan is correct, type MIGRATE-ORDERS-TEST. The migration is
transactional and the script verifies committed state separately.

```cmd
python -m backend.scripts.migrate_orders --target test verify
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend/tests/auth_integration -v --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m backend.scripts.migrate_orders --target test verify
```

Expected: order revision c8f5a3d20b71, 16 public tables, 6,261 preserved
catalog records, catalog digest
30aa4a334537c2260775c41add876c594a52deb8a2bca415b6acda1bc9edf925,
zero auth/cart/order test rows after cleanup, no drift, all order tests
including concurrent same and different retry keys pass. The previous
88 isolated auth/catalog/cart cases should still pass (new order tests add
coverage). If the migration claims it has already been applied, run verify
rather than rerunning upgrade. If any test fails, stop and inspect; do not
drop tables, downgrade, or target main.

## 3. Main database: separate release gate

Only after the preceding checks pass, review results and obtain explicit
release approval. Stop API writers and verify a fresh Neon recovery branch
from the main database at the cart revision (check catalog and existing user/
cart state). Preserve it; never migrate the recovery branch. Read-only
production preflight:

```cmd
python -m backend.scripts.migrate_orders --target main preflight
```

The approved isolated database must already have the verified order schema.
Only after approval and backup verification execute the main upgrade:

```cmd
python -m backend.scripts.migrate_orders --target main upgrade
```

Review plan, endpoint, parent revision and backup again before entering
MIGRATE-ORDERS-MAIN. Verify:

```cmd
python -m backend.scripts.migrate_orders --target main verify
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

Check /health and /ready, then the seven order operations in /docs. With no
auth token, protected order routes must respond 401. Do not create test orders
on production. Stop server with Ctrl+C. Expect main revision c8f5a3d20b71,
16 tables, unchanged catalog and preexisting auth/cart data, zero newly
created order records and no drift. If an error occurs, first run read-only
verify and stop; never automatically downgrade or restore.

## 4. Release checkpoint

Review git status, staged diff and ignored secrets before committing. Stage
only the supplied source/docs and any intentional reviewed formatting
changes. Exclude .env, local data/reports, migration-review SQL and the old
SmartRank scratch text file. Do not push until all required checks pass.
Only then commit and push the Phase 10 order implementation.

No real commerce, MCP, AI agent, SSE frontend or competition evaluation is
validated by this phase. The package does not perform live migration or
Git writes by itself.


## Recorded verification results — 2026-12-23 (IST)

Developer terminal evidence: pip check passed; Ruff lint/format passed;
99 order-focused tests passed; 1,366 local tests passed, 149 opt-in skipped,
one existing Starlette deprecation warning. All 90 isolated PostgreSQL tests
passed in 246.39 seconds. Both migrations committed and independent read-only
verification returned revision c8f5a3d20b71, 16 public tables, the original
6,261 catalog rows, the baseline SHA-256 and no schema drift. Auth/cart/order
tables were empty at both final verifications. The pre-order recovery
branch showed the parent revision and catalog row counts. Uvicorn startup
completed with database manager initialized; no /health, /ready or /docs
HTTP response was included in the final terminal output.

The earlier upgrade commands are historical reproduction instructions:
do not rerun them against the current branches. Finish the HTTP smoke
(read-only, unauthenticated), stage reviewed files, and commit/push as the
remaining release checkpoint. Do not create synthetic main orders.
