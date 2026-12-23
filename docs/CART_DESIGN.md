# Genie Intelligent Cart — Phase 9 persistence design

Status: Phase 9 complete. The additive cart migration is applied and verified
on both isolated PostgreSQL and explicitly approved main. Transactional cart
service, Guardian merchandise revalidation, all five authenticated REST
operations and 14 dedicated live concurrency cases verified on the isolated
branch. The combined isolated 88-case integration suite passed. Main
committed-state verification and application connectivity succeeded. No
main authenticated cart mutation was required. Order preview, confirmation,
placement, MCP and agent workflows remain pending. Earlier subsections
describe historical phase checkpoints.

## Database contract

Revision `b7e4f2a19c60` follows `a6b0f3d9c2e1` directly.

| Table | Purpose |
|---|---|
| carts | Owner, UUID, lifecycle state, version, UTC timestamps |
| cart_items | UUID, cart reference, original dish ID, quantity, UTC timestamps |

A partial unique index allows at most one active cart per user. The initial
persisted version is 1. Future mutations increment the version transactionally.
The states `active`, `checked_out` and `abandoned` are reserved; closed
states require a closing timestamp and active carts cannot have one.
Future order creation must close the cart only after valid confirmation.

Items are unique by (cart_id, dish_id). The original Text dish identifier is
retained. Quantities are limited to 1–99 per line as a bounded product rule.
Removing a line is a separate operation; zero quantity is not a valid row.
The user, cart and dish foreign keys prevent orphaned rows.
Deleting a user cascades to their carts and lines; deleting a referenced dish
is restricted. Future order history must have its own retention guarantees;
the cart version is not a substitute for immutable priced order snapshots.

Prices, fee totals and client-supplied safety decisions are deliberately absent
from the cart tables. Current prices will come from the authoritative dish
catalog, using integer paise. Final order lines must snapshot the exact values
accepted at order placement. The default profile budget is a preference;
explicit order budgets and fee calculations must be enforced at the appropriate
service/preview boundary, not silently inferred from cart rows.

The schema does not impose a single-restaurant limitation. Delivery-city
compatibility, any multi-restaurant delivery assumptions, Guardian evaluation,
bounded cart size and blocking invalid items belong to the service stage;
order-time assumptions must be validated before the order workflow.

## Planned transactional service

- Derive owner identity from the authenticated user, never from request body.
- Serialize active-cart creation/mutation by locking the owner row; lock the
  profile and cart as appropriate, using a consistent lock order.
- Enforce an expected cart identity/version for stale-write detection; never
  allow a stale cart version to authorize future order placement.
- Re-read stored diet, allergens and current restaurant availability before
  adding or increasing items; revalidate before checkout. Deleting disallowed
  items must remain possible.
- Preserve explicit item quantities and never silently remove or replace food.
- Expose current price and safety/availability flags without treating the
  entire cart as approval to place an order.
- Reuse the common service from both REST and future MCP tools.

No cart mutation can place an order. A separate future confirmation transaction
must bind user, cart ID/version, exact snapshot, server-computed total,
destination, expiry and any required additional approval.

## Safe migration workflow

Offline review, using the existing PostgreSQL Alembic environment:

```bat
python -m alembic heads
python -m alembic upgrade a6b0f3d9c2e1:b7e4f2a19c60 --sql > cart_migration_review.sql
```

The review SQL creates two tables and their indexes and updates Alembic's
revision. It includes no DROP or ALTER of the existing tables and no catalog,
authentication or order data writes. Do **not** execute the SQL manually.
Perform live migrations later through a guarded isolated-test migration command,
with schema and catalog verification before and after. Existing authentication
verification scripts are pinned to the earlier revision and need deliberate
compatibility updates before upgrading an authentication test branch.

The online downgrade locks both cart tables and refuses if any carts or items
remain; it is not a data deletion tool. Offline downgrade is deliberately refused
because the empty-table guard cannot be checked without a connection.
No main database migration is authorized by this package.

## Verification evidence

In a separate local Python 3.12 environment using the repository's pinned backend
dependencies, all 17 new persistence tests passed. They exercise real SQLite
foreign-key and uniqueness constraints, quantity and status checks,
owner isolation at the schema level, and PostgreSQL DDL generation.
The additive Alembic revision SQL was generated offline and checked.
Both Ruff checks passed; 117 Python files were formatted.

The complete local suite returned 1061 passes, 111 intentionally skipped live
tests, and one failure due solely to missing untracked official data
(the pre-existing official-intents test). Rerun on the developer machine with
the existing official dataset to verify all 1062 local cases. The SQLite tests
do not prove PostgreSQL locking or concurrency; live database tests remain
required. The known Starlette HTTPX deprecation warning is unchanged.

## Phase 9.2 — Guarded isolated migration

The developer's Windows/Python 3.11 run confirmed all 17 persistence tests and
the full 1062-passing local suite after a test-only portability correction:
SQLite may report the exact foreign-key failure as either IntegrityError or
OperationalError. The generated migration SQL was identical to the reviewed
additive SQL.

The new `backend.scripts.migrate_cart_test` command validates the existing
approved `.env.auth-test` endpoint and checks that main's configured endpoint
differs. It never connects to main. Preflight runs in a read-only transaction,
requiring the expected database, revision, exact table inventory, catalog
counts, official manifest, verified catalog fingerprint and empty synthetic
authentication/cart tables. The upgrade requires the literal approval
`MIGRATE-CART-TEST`. It rechecks the target and locks the revision plus existing
catalog and authentication tables, runs the exact new revision on the same
PostgreSQL transaction, verifies the resulting schema and record invariants,
and runs Alembic's metadata drift check before committing. It verifies committed
state again in a separate read-only transaction.

```bat
python -m backend.scripts.migrate_cart_test verify
python -m backend.scripts.migrate_cart_test upgrade
python -m backend.scripts.migrate_cart_test verify
```

Use only the existing isolated authentication test branch. A failed check
requires inspection; no automatic downgrade or retry is performed. The
main database remains on the authentication revision in this phase. Existing
historical authentication upgrade/downgrade scripts retain their original
revision-specific restrictions. For schema drift at the new head use the new
cart verifier, rather than the historical authentication-schema command.

The shared isolated authentication test fixture and read-only SmartRank
verification now recognize either the authentication or cart revision. The
fixture also requires empty cart tables when present. PostgreSQL cart tests
require the new revision, assert exact PostgreSQL constraint violations,
and roll synthetic data back rather than committing test rows. Enable only
on the approved isolated branch:

```bat
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend/tests/auth_integration/test_cart_persistence_live.py -v --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m backend.scripts.migrate_cart_test verify
```

The new guard tests exercise target restrictions, cancellation, migration
ordering and failure propagation with mocks. These cannot establish real
PostgreSQL transactional DDL or locking; the live upgrade and persistence
tests still require execution by the developer on the approved test branch.

### Phase 9.2 completed — observed developer PostgreSQL evidence

The approved isolated authentication branch upgraded to `b7e4f2a19c60`.
All ten live cart persistence tests passed after correcting the test-only
SQLSTATE assertion for an explicit `ON DELETE RESTRICT` violation (`23001`
or `23503`, with the exact constraint name still required). The developer
confirmed an unchanged catalog fingerprint, all 6,261 catalog records intact,
zero authentication/cart records and no schema drift. Main was not targeted.

## Phase 9.3 — Transactional cart service

`backend/app/services/cart.py` provides `view_cart`, `add_to_cart`,
`set_cart_quantity` and `remove_from_cart`. Each function takes an authenticated
owner UUID and a clean SQLAlchemy session and owns its transaction; no API or
MCP tool is yet registered. Mutations require a `CartRevision` from the last
view: `(None, 0)` represents absence of an active cart, otherwise supply the
exact active UUID and positive version. A stale, foreign or closed-cart
revision is a generic 409 conflict; refresh instead of automatically retrying
an additive edit. A successful initial add creates the cart at version 1.
Every subsequent real mutation increments once. No-op absolute updates and
views do not advance the version. Removing the final line retains the active
cart identity and incremented version, with a zero subtotal. Removing a missing
line returns 404. There is no order or cart closure operation in this service.

The lock order is active owner row, profile row, active cart row, then bounded
line queries. Current address writers lock the owner and profile writers lock
the profile. A view takes the same short-lived locks to prevent interleaved
cart/profile/address changes; it does not insert or update records. PostgreSQL
locks provide coordination for conforming writers, not arbitrary direct SQL.
Client-provided time, price, owner or authorization decisions must never be
passed through from HTTP or MCP payloads. `now` is an internal deterministic
clock seam, omitted by production callers. Results are returned only after
transaction commit; exceptions roll back the entire edit. No implicit retry
or idempotency-key semantics are claimed. The empty revision asserts only
that no active cart exists at execution time; it is not an order consent token.

The distinct-item cap is 50, with a strict 1–99 quantity per line. An add merges
with an existing line; a set requires the line to exist; removal is explicit.
Multiple restaurants are allowed only within the current delivery city (owned
default address takes precedence over profile city). No address override, fee,
delivery radius, ETA promise or order-level total is introduced here. Cart
amounts are **current catalog merchandise subtotals**, all integer paise;
profile budget is advisory. An unavailable price results in an unavailable
subtotal rather than inventing an amount. Prices are not stored on cart lines.

Before increasing quantity, the service reloads current stored Guardian
preferences, queries actual dish/allergen and restaurant metadata, and checks
delivery city, operating hours and catalog closure. A missing profile or
invalid location fails closed for new/increased items. Existing blocked lines
are visible with machine-readable issues and remain removable or reducible;
the service never silently replaces food. Eligibility of one line is not
consent or approval of the whole cart. The original catalog is treated as
immutable by current application writers. Future catalog mutation mechanisms
must coordinate with checkout and revalidate current prices and safety at
preview and placement. Guardian checks are limited to dataset declarations,
not a real-world cross-contamination guarantee.

### Tests and next verification

50 new local SQLite-backed service cases cover initial reads, exact paise,
per-owner isolation, identity/version conflicts, quantity/size boundaries,
missing accounts or lines, current Guardian/availability/city flags, stale
preference and price changes, no-op/version behavior and rollback on simulated
commit failure. Five new opt-in PostgreSQL service smoke cases use the guarded
isolated branch, real catalog metadata, synthetic test users with exact-owner
cleanup, and independent committed sessions. They must be run by the developer;
SQLite cannot verify PostgreSQL locks or real live concurrency. The shared
fixture checks database revision, table emptiness and catalog fingerprint.

```bat
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m pytest backend/tests/test_cart_service.py -v --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend/tests/auth_integration/test_cart_service_live.py -v --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m backend.scripts.migrate_cart_test verify
```

Before completing the cart feature, add explicit REST/MCP contracts, broader
safety/price and edit regression coverage, PostgreSQL concurrent-write tests,
and end-to-end verification. A separate approved main migration is required
before exposing cart functionality to the main database. This package makes
no additional schema changes and does not run any live migration.

### Phase 9.3 completed — observed developer PostgreSQL evidence

The developer reported 50/50 local service tests, 1,127 passes in the full
local regression (126 opt-in tests skipped), and all five real PostgreSQL
service smoke tests passing. The post-test isolated database verifier confirmed
revision `b7e4f2a19c60`, unchanged catalog fingerprint, all 6,261 catalog rows,
zero synthetic authentication/cart rows, and no Alembic schema drift. Main
was not targeted.

## Phase 9.4 — Whole-cart revalidation and merchandise snapshot

The existing `backend/app/services/cart.py` service now exposes the internal
`revalidate_cart(session, user_id=..., expected=..., max_subtotal_paise=None,
expected_snapshot_hash=None)` function. `user_id` comes exclusively from the
authenticated caller. The service owns its transaction and uses the same
owner/profile/cart locks; it performs no cart writes, creates no confirmation
or order, and requires the exact current revision. The optional internal test
clock is never an HTTP/MCP input. A stale or foreign revision raises the
same generic conflict as an edit.

The assessment returns the current cart, checked time, canonical merchandise
snapshot digest, optional enforced subtotal limit, whether the supplied
snapshot has changed (null when none was supplied), and deterministic issues.
All lines are rechecked for current profile/diet/allergens, city compatibility,
restaurant catalog status and opening hours, quantity validity, and current
server prices. A line includes its declared allergen metadata, diet fields
and eligibility issues. Dataset declarations are not a guarantee of actual
food preparation or absence of cross-contamination. The assessment fails for
empty carts, blocked items, missing/invalid prices or quantities, an excessive
number of distinct items, an explicitly exceeded merchandise subtotal limit,
or a mismatch with a supplied snapshot. Invalid or missing prices are not
coerced to zero. No item is automatically deleted or substituted.

The versioned SHA-256 digest covers authenticated owner, cart UUID/version,
ordered dish identifiers, quantities and current individual price values,
allowlisted catalog names and eligibility metadata, normalized stored food
restrictions, current city, default address ID, default profile budget,
optional explicit subtotal limit, and current eligibility issue codes. The
canonical serialization uses stable ordering and integer paise. A price change
can be detected even when another price changes in the opposite direction and
the aggregate subtotal is identical. A stored preference or default address
identity change can invalidate the digest without a cart edit. Wall-clock
seconds themselves are deliberately excluded; crossing an operating-hours
boundary changes the effective issues and the digest. Raw address text and
coordinates are excluded. The digest is a comparison fingerprint, **not** a
signature, authorization credential, order quote, expiry token or permission
for a charge. It intentionally does not bind the final delivery destination,
fees or ETA. Future order preview and placement must bind those fields and
recompute the authoritative state within the same transaction as their own
confirmation/order writes, including concurrency controls for any future
catalog writers. A previous passing assessment alone cannot authorize a new
order.

An explicit limit is a nonnegative integer-paise **merchandise subtotal** cap
(inclusive). It is not the final payable budget, and does not apply taxes,
delivery charges or discounts. The profile budget remains advisory. Passing
this assessment means these merchandise checks passed at the check time; it
does not certify checkout eligibility or real-world food safety.

### Verification

29 additional local cases (79 total cart service tests) exercise empty carts,
canonical/stable digests, actual and offsetting price changes, preference and
metadata changes, time-bound availability, strict budget/hash inputs, missing
catalog metadata, same-city default-address identity and owner/version checks.
Three additional live service smoke cases (eight total) verify exact live
catalog subtotals, digest comparisons, profile/allergen change detection and
owner/version binding. Live tests alter only synthetic owner rows, never
catalog prices or restaurant data; mutable catalog scenarios are tested on
local SQLite fixtures. The new live cases still require developer execution.

```bat
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m pytest backend/tests/test_cart_service.py -v --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend/tests/auth_integration/test_cart_service_live.py -v --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m backend.scripts.migrate_cart_test verify
```

No migration or external dependency is introduced. The next step is the
explicit authenticated cart API contract, followed by PostgreSQL concurrency
and end-to-end verification before any approved main-database migration.


### Phase 9.4 completed — observed developer PostgreSQL evidence

The developer reported 79/79 local service tests passed; the full local
regression passed 1,156 tests (129 opt-in tests skipped). All eight live
PostgreSQL service tests passed. Read-only post-test verification confirmed
revision `b7e4f2a19c60`, unchanged catalog fingerprint and all 6,261 catalog
records, no schema drift, and zero rows in all six authentication/cart tables.
No main migration was performed.

## Phase 9.5 — Authenticated REST cart contract

All cart routes require the existing BearerAuth access token and use the
authenticated user UUID. They call the shared transactional service;
they do not implement parallel price or eligibility logic.

| Method and path | Input | Result |
|---|---|---|
| GET /api/cart | No body | Current cart (does not create one) |
| POST /api/cart/items | expected, dish_id, quantity | Current cart after adding units |
| PATCH /api/cart/items/{item_id} | expected, quantity | Current cart after setting absolute quantity |
| DELETE /api/cart/items/{item_id} | cart_id and version query parameters | Current cart after removal |
| POST /api/cart/revalidate | expected, optional max_subtotal_paise, optional expected_snapshot_hash | Current merchandise assessment |

All successful responses return HTTP 200 with Cache-Control: no-store. The
revision in each cart response is an object with cart_id and version. Reuse
this object verbatim as the expected field in POST and PATCH bodies.
The initial absent-cart revision is `{"cart_id": null, "version": 0}`;
persisted revisions require a UUID and positive integer. DELETE requires
exactly one cart_id and one positive version query parameter. Quantity is a
JSON integer from 1 through 99 (not a float, string or Boolean). Extra body
fields, including owner identity, arbitrary prices and safety overrides, are
rejected. The server clock is not a request field.

Each persisted line includes its stable opaque item_id (CartItem UUID).
Adding the same dish merges quantity with the corresponding existing line;
setting an identical quantity is a no-op. Removing and re-adding a dish
creates a new line UUID. PATCH and DELETE resolve line UUIDs within the
locked owned active cart. A stale or foreign cart revision returns the
generic cart_version_conflict (409); when the revision is valid, an unknown
or foreign item UUID returns the same cart_item_not_found (404). A malformed
UUID, invalid quantity, forbidden field or a blocked increasing edit receives
422. Missing or invalid credentials receive 401. Decreasing or removing
a blocked line is permitted.

The additional non-ordering revalidation endpoint is the HTTP adapter for
Phase 9.4 so that a cart UI can explicitly assess its current merchandise
snapshot. A completed assessment returns 200 even when passed is false;
clients must inspect passed, issues and snapshot_changed. The digest format
is bumped to twiggy-cart-merchandise-v2 to include persisted line UUIDs.
Previously calculated v1 fingerprints will compare as changed. No snapshot
is stored in the database. A passing assessment is neither consent nor a
checkout quote. It cannot place an order. Dataset-declared allergen status is
not a guarantee of food preparation or cross-contamination safety.

Successful response bodies expose only cart revision, line IDs, allowlisted
catalog facts, integer-paise merchandise pricing, eligibility issues, city
and advisory budget metadata. No raw addresses, passwords, tokens, owner
IDs or ORM internals are serialized. No new database migration is required
for these routes beyond the existing Phase 9 cart persistence migration.

### Verification

66 local HTTP tests passed using real SQLite persistence, authenticated
requests and the actual service. The full available independent regression
passed 1,221 tests, with 133 opt-in cases skipped and one official-dataset
test deselected because the raw dataset was not in the development snapshot.
Ruff checks and format checks passed. Four new guarded live API cases cover
committed lifecycle, foreign lines and stale revisions, profile/allergen
revalidation, and authentication/strict input handling. Their execution on
the isolated PostgreSQL branch is pending developer verification.

```bat
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m pytest backend/tests/test_cart_api.py -v --tb=short
python -m pytest backend/tests -q -rN --tb=short
python -m backend.scripts.migrate_cart_test verify
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend/tests/auth_integration/test_cart_api_live.py -v --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m backend.scripts.migrate_cart_test verify
```

The main database remains at the authentication revision and must not be
used to exercise the new cart endpoints before the guarded cart migration
is explicitly approved and completed. The next milestone is live concurrent
cart edits and lock ordering verification; order preview/consent, placement,
and MCP are subsequent work.


### Phase 9.5 completed — observed developer PostgreSQL evidence

The developer reported 66 local API cases passing, a full Windows regression
of 1,222 passes and 133 opt-in skips, and all four live cart API cases passing.
An initial read-only preflight reported an OperationalError; the subsequent
live suite and final read-only verification succeeded. The cause of that
earlier connection error was not established. The final verifier reported
revision `b7e4f2a19c60`, all 6,261 catalog rows, unchanged catalog SHA-256
fingerprint, six empty authentication/cart tables, and no schema drift.
The main database was not connected to or modified by the test verifier.

## Phase 9.6 — PostgreSQL cart concurrency verification

The existing cart service already acquires the active owner row, profile row
and active cart row in that order, with locks held through commit or rollback.
The default-address write path locks the same owner row; the profile write
path locks the profile row before replacing allergen associations. All
cart operations require the exact expected version and identity where
applicable. A stale request returns a generic conflict and must refresh its
cart before intentionally retrying. It must not transparently retry a stale
command. No-op edits do not consume a revision.

The new guarded suite uses actual production service functions and
profile/address route functions on isolated PostgreSQL and also executes
concurrent authenticated HTTP requests. In controlled races the first
transaction pauses in a session-scoped pre-commit listener, after its writes
have been flushed. A distinct PostgreSQL backend executes the second
operation. An independent observer requires PostgreSQL's
`pg_blocking_pids` function to report the first backend blocking the second
before releasing the commit or injecting a rollback. The suite checks
READ COMMITTED isolation; transaction-local lock and statement timeouts
and bounded synchronization waits prevent intentionally held test locks
from waiting indefinitely. Production settings and service code are
unchanged. No synthetic catalog entries or changes to official catalog
data are made. Existing guarded fixtures create and clean only their test
owners and verify catalog fingerprint and table counts before and after.

| Race | Required result |
|---|---|
| Two first adds | One active cart and one successful revision-1 mutation; other request gets 409 |
| Concurrent additions | One revision increment; stale edit rejected; explicit refreshed retry works |
| Set versus remove, in both commit orders | One committed mutation, stale request rejected before item lookup |
| No-op and add | No-op preserves revision; subsequent edit succeeds |
| Near maximum quantity | Stale add rejected and refreshed overflow rejected without mutation |
| Profile update before increase | Latest committed allergen restrictions enforced |
| Default address before first add | Latest committed delivery city enforced |
| Cart add before profile update | Subsequent view and assessment flag newly incompatible item |
| Revalidation behind cart mutation | Stale assessment cannot pass |
| Injected failed creation or failed edit | Rollback releases lock and does not consume a version |
| Separate owners | Another user's cart can commit while the first remains uncommitted |
| Concurrent authenticated HTTP first adds | One 200 and two 409 responses, exactly one cart and one dish line |

The suite verifies final committed version, quantities, opaque item identities
and cart rows using independent sessions. The HTTP race additionally checks
the public conflict envelope. Profile or delivery-location changes after a
successful edit may make existing items ineligible without incrementing the
cart revision; revalidation detects those changes and cannot authorize an
order. Future order placement must recheck all relevant facts and consume
valid confirmation within the same transaction. These tests do not prove
safety against an arbitrary future direct SQL writer or other isolation
levels.

### Verification

14 opt-in PostgreSQL concurrency test cases are implemented and collect
successfully. All are intentionally skipped without explicit live approval.
Ruff and format checks pass. The available local regression passes 1,221
tests, with 147 opt-in skips and one official-dataset test deselected because
the raw dataset is absent from the development snapshot. Live concurrency
outcomes remain unverified until executed by the developer on the isolated
branch.

```bat
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m pytest backend/tests/auth_integration/test_cart_concurrency.py -q
python -m backend.scripts.migrate_cart_test verify
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend/tests/auth_integration/test_cart_concurrency.py -v --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m backend.scripts.migrate_cart_test verify
python -m pytest backend/tests -q -rN --tb=short
```

If any live case fails, stop after the isolated read-only post-verification
and investigate before retrying or migrating. Do not run this suite against
main. Once all cases pass and cleanup is verified, review the cart migration
and production safety gates before requesting explicit main migration approval.


### Phase 9.6 completed — observed developer PostgreSQL evidence

All 14 guarded concurrency tests passed on Windows against the isolated
PostgreSQL branch in 74.72 seconds. The full local regression passed 1,222
tests with 147 opt-in tests skipped. The final read-only database verification
confirmed cart revision `b7e4f2a19c60`, unchanged official catalog fingerprint,
all 6,261 catalog records, no schema drift and zero records in all six
authentication/cart tables. Main was not targeted.

## Phase 9.7 — Guarded main migration and release verification

The dedicated `backend/scripts/migrate_cart_main.py` script exposes:

- `verify` (default): read-only main verification at the authentication or
  cart revision. It validates configured endpoints before connecting and
  does not connect to the isolated branch.
- `preflight`: read-only verification of both branches, and a main migration
  plan. Requires the isolated cart revision, exact catalog fingerprint,
  zero synthetic identities/cart rows and matching schema. Requires main to
  still be at the authentication revision. It does not prompt or run DDL.
- `upgrade`: repeats preflight, requires the exact typed approval
  `MIGRATE-CART-MAIN`, revalidates both targets and the isolated checkpoint,
  and applies only the existing additive cart migration.

The main migration URL is read directly from the existing validated
`.env.migration`, checked against `.env` for the approved application host;
the isolated URL is read from `.env.auth-test`. The script accepts no arbitrary
URL, environment target override, revision selector, downgrade or deletion
command. Connections use the explicit validated URL and direct host.
Review the main branch's recovery point and stop application writers before
approving upgrade.

The preflight checks the revision graph, expected table sets, catalog count,
dataset manifest, and catalog fingerprint. At the parent revision it compares
the existing database against a copy of the authentication-era model metadata
that excludes only the cart tables. At cart revision it runs the normal
Alembic schema check. Authentication rows may exist on main; unlike the
isolated test branch, their count is not required to be zero. Each
authentication table's rows are hashed inside PostgreSQL and only digests
are fetched for an in-memory aggregate fingerprint; neither raw private rows
nor authentication digests are printed. Counts and hashes are compared before
and after migration to verify preservation. These checks do not constitute a
backup or prove that an arbitrary future write path is safe.

After separate approval, one PostgreSQL transaction locks the Alembic
revision table and existing catalog/authentication tables, rechecks the
preflight snapshot and parent schema, applies the exact cart DDL, and checks
catalog/authentication preservation, empty new cart tables, and schema drift
before committing. A failed in-transaction check causes rollback. A new
read-only transaction verifies committed state; if that verification fails,
the script does not retry or downgrade. Inspect the actual committed
revision before any decision. The script checks isolated database state
but cannot substitute for running the required live test suite.

### Local guard verification

44 new unit tests passed. They use mock database connections and explicitly
forbid real database access. Cases include wrong targets, missing/insecure
configuration, help/default verify, read-only preflight, missing or incorrect
approval, already-applied revisions, altered configuration/state, nonempty
auth preservation, rollback on drift/data changes, and failed post-commit
verification. The available independent full regression passed 1,265 tests
with 147 opt-in skips and one official-dataset test deselected (raw dataset
unavailable). Ruff checks and formatting passed.

At that development checkpoint, the new wrapper had not yet been executed against either live database.
All isolated concurrency cases passed previously, but a combined final
auth/catalog/cart integration run is recommended before promotion:

```bat
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m pytest backend/tests/test_cart_main_migration_guard.py -v --tb=short
python -m pytest backend/tests -q -rN --tb=short
python -m backend.scripts.migrate_cart_test verify
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend/tests/auth_integration -q --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m backend.scripts.migrate_cart_test verify
python -m backend.scripts.migrate_cart_main preflight
```

**Stop after preflight.** Main remains unchanged until the developer confirms
the results, a recovery point, stopped application writers and explicit
upgrade approval. Later, once the approved upgrade has completed, use
`python -m backend.scripts.migrate_cart_main verify` for read-only main
verification. Historical authentication/catalog migration scripts retain their
original revision guards and are not the validators for the new main cart
revision. No order or MCP changes are part of this migration.


### Phase 9.7 completed — main migration observed developer evidence

On 2026-12-23 the developer reported 1,266 local backend passes, 147 opt-in
skips and one Starlette dependency deprecation warning. All 88 combined
isolated PostgreSQL integration cases passed in 215.98 seconds. The isolated
verifier confirmed cart head, exact baseline fingerprint, no schema drift
and zero synthetic auth/cart records.

Main read-only preflight succeeded on the authentication parent revision.
The developer created a pre-cart recovery branch from production and
verified its revision `a6b0f3d9c2e1` and all five official catalog counts.
This was a recovery checkpoint, not a tested full restore exercise. After
the local port-8000 check and exact typed main migration approval, the
guarded upgrade rechecked both endpoints, applied revision `b7e4f2a19c60`
in one transaction, verified schema and preservation before commit, then
verified committed state in a fresh read-only transaction.

The separate `migrate_cart_main verify` invocation confirmed:

- 12 expected public tables, including `carts` and `cart_items`.
- All 6,261 catalog records; original SHA-256 fingerprint
  `30aa4a334537c2260775c41add876c594a52deb8a2bca415b6acda1bc9edf925`.
- All existing authentication data preserved (four empty auth tables at
  this checkpoint); new cart tables empty.
- No new SQLAlchemy/Alembic upgrade operations.
- Application database manager ping returned True.

The upgrade is complete. Do not run it again. Use `python -m
backend.scripts.migrate_cart_main verify` for later read-only checks while
the cart revision remains the expected schema. Do not run opt-in integration
tests against main. Retain the pre-cart recovery branch; no automatic
downgrade or restore was executed. The new guard does not replace an
independent restore exercise or least-privilege deployment review.

## Phase 9.8 — documentation and Git checkpoint

The code, migration, tests and updated documentation represent the completed
cart milestone. Generated offline SQL reviews, pasted source scratch files,
raw datasets, local environment files and credentials are not project
commits. The developer should inspect the staged paths and diff before
committing and pushing the milestone. The next phase is immutable order
preview, Genie Consent, atomic order placement and simulated lifecycle.
