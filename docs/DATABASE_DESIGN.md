# Proposed PostgreSQL Database Design

**Status:** historical Phase 5.2 design proposal. It does not create database objects or represent the exact current schema. Catalog, authentication, cart and order persistence are implemented through Phase 10. Main and isolated PostgreSQL are verified at revision `c8f5a3d20b71` with 16 tables. See [Cart design](CART_DESIGN.md) and [Order design](ORDER_DESIGN.md) for the actual contracts. Earlier proposed column names and later conversation/evaluation tables are not exact current schema.

## Evidence versus proposal

### Verified dataset facts

- The official bundle has 120 restaurants (`R001`–`R120`), 3,000 dishes (`D0001`–`D3000`) and 40 intents.
- JSON and CSV restaurant and dish records match by source ID after normalizing documented booleans, numeric strings, and semicolon-delimited allergen lists.
- There are no duplicate restaurant/dish IDs or orphan dishes; each of 120 restaurants has 25 dishes.
- Dish `allergens` metadata is present as a list for all 3,000 records: 875 explicit empty lists and 2,125 non-empty lists; no missing or null values were observed.
- The observed spice range is 0–5, while the dataset README documents 1–5. The compatibility decision is to preserve values in 0–5 and not infer what zero means. Retain the README discrepancy as a warning until the dataset owner clarifies it.
- Nine restaurants have `is_open: false`; restaurant opening-hour strings include overnight intervals.

### Proposed application design

The recommendations below are retained as the original SQLAlchemy 2 / Alembic design proposal. Use the implemented models, migration revisions and Phase 9 evidence for current behavior; the future order design is not yet implemented or verified.

## Design principles

1. Preserve official restaurant and dish IDs exactly as text primary keys. Do not generate replacement IDs for these source entities.
2. Load canonical JSON records and derive relational allergen rows in the same ingestion transaction. CSV is a parity/checking format, not a second authority.
3. Keep source data immutable. Corrections require a new versioned ingestion batch and provenance, not in-place source edits.
4. Store money as integer paise (`BIGINT`), not binary floating point. Convert source rupees to paise using exact decimal parsing and an explicit conversion rule.
5. Store instants as `TIMESTAMPTZ` in UTC. Interpret restaurant wall-clock opening hours in `Asia/Kolkata`; they are not UTC instants.
6. Scope user-owned rows by authenticated `user_id` at service level and, if operationally suitable, enforce database row-level security as defense in depth.

## Proposed entities and keys

| Table | Primary key | Principal foreign keys | Cardinality / delete policy |
|---|---|---|---|
| `ingestion_batches` | `id UUID` | none | One batch has many ingested source rows; retain audit rows, do not cascade-delete completed batches. |
| `restaurants` | `id TEXT` (official ID) | `source_batch_id -> ingestion_batches.id` | One restaurant has many dishes; restrict deletion while referenced. |
| `dishes` | `id TEXT` (official ID) | `restaurant_id -> restaurants.id`; `source_batch_id -> ingestion_batches.id` | Many dishes belong to one restaurant; restrict deletion while referenced. |
| `allergens` | `id TEXT` (canonical key) | none | Shared controlled vocabulary. Retire rather than cascade-delete referenced values. |
| `dish_allergens` | `(dish_id, allergen_id)` | dish and allergen FKs | Many-to-many; cascade when a dataset dish snapshot is replaced/deleted, while allergen deletion is restricted. |
| `users` | `id UUID` | none | User owns profile, addresses, carts, confirmations, orders and conversations. Prefer soft deletion/anonymization; use restrictive FKs for financial/order history. |
| `profiles` | `user_id UUID` | `user_id -> users.id` | One-to-one user profile; cascade only for account erasure under a documented retention policy. |
| `addresses` | `id UUID` | `user_id -> users.id` | One user has many addresses; restrict deletion when referenced by an active transaction, otherwise soft-delete. |
| `carts` | `id UUID` | `user_id -> users.id` | User has carts; cart has items. Preserve ordered cart snapshot/history as required by policy. |
| `cart_items` | `id UUID` | `cart_id -> carts.id`; `dish_id -> dishes.id` | Cart has many items; cascade on cart deletion, restrict dish deletion while referenced. Unique `(cart_id, dish_id)` is recommended. |
| `order_confirmations` | `id UUID` | `user_id -> users.id`; `cart_id -> carts.id`; optional `address_id -> addresses.id` | A cart may have many historical confirmations; expire/consume records rather than deleting them. |
| `orders` | `id UUID` | `user_id -> users.id`; optional `confirmation_id -> order_confirmations.id` unique; address reference may be nullable | User has many orders; keep order records and snapshots immutable, no cascading user deletion. |
| `order_items` | `id UUID` | `order_id -> orders.id`; source `dish_id TEXT` may be nullable FK with `ON DELETE SET NULL`; `restaurant_id TEXT` nullable FK likewise | One order has many immutable priced/name/category snapshots. Order deletion is restricted by retention policy. |
| `order_events` | `id UUID` | `order_id -> orders.id` | One order has many lifecycle events; append-only and cascade only as part of explicit order erasure. |
| `conversations` | `id UUID` | `user_id -> users.id` | User has many conversations; cascade/erase according to privacy policy. |
| `messages` | `id UUID` | `conversation_id -> conversations.id` | Conversation has many ordered messages; cascade with conversation erasure. |

### `ingestion_batches`

Recommended columns: `id UUID`, `source_name`, `source_version`, `started_at`, `completed_at`, `status`, `restaurant_count`, `dish_count`, `intent_count`, `manifest JSONB`, and `error_summary` (redacted). The manifest records relative source filenames, byte counts and SHA-256 values as calculated by the inspector. Never put secrets in provenance.

Use a uniqueness key such as `(source_name, source_version, manifest_hash)` to make an identical source load idempotent. Insert a batch in `loading` state, stage/validate records, upsert or replace the dataset snapshot transactionally, and mark `complete` in the same transaction. On failure, roll back source rows and mark failure in a separate short transaction if preserving failed-batch audit is required. Do not run external prompts or call AI during ingestion.

### `restaurants`

Recommended columns: exact `id TEXT PRIMARY KEY`; `source_batch_id UUID NOT NULL`; `name`, `city`, `cuisine`, `description` as text; `latitude DOUBLE PRECISION`, `longitude DOUBLE PRECISION`; `rating NUMERIC`; `open_hours TEXT` as preserved source representation; `is_open BOOLEAN NOT NULL`; `price_band SMALLINT`; and `source_payload JSONB` optionally for traceability. Enforce latitude `BETWEEN -90 AND 90`, longitude `BETWEEN -180 AND 180`, and documented price band 1–4. Ratings should be constrained only after the actual source contract is approved; observed values alone do not prove a guaranteed domain.

Do not infer current real-time availability from `is_open`. Treat this original boolean as an ingestion-time source availability flag. A deterministic orderability rule should require both `is_open = true` and a separately computed current opening-hours decision in `Asia/Kolkata`; an AI or restaurant description cannot override either. This proposal does not assert that live operating hours have been validated against schedules.

Opening hours should eventually be represented by a normalized schedule (weekday, local start, local end, and an explicit overnight flag) or parsed into validated structured values while retaining the original string. For intervals where local end time is less than or equal to start time, the proposed interpretation is an overnight interval ending on the following local calendar day. This is a proposed rule, not inferred meaning for malformed schedules. Store a timezone name (`Asia/Kolkata`) at the schedule/restaurant policy level; never convert a wall-clock interval to UTC without a date and timezone-aware rule.

### `dishes`, `allergens`, and `dish_allergens`

`dishes.id TEXT PRIMARY KEY` preserves values such as `D0001`. Include `restaurant_id TEXT NOT NULL`, `name TEXT NOT NULL`, `veg_type TEXT NOT NULL`, `jain_friendly BOOLEAN NOT NULL`, `spice_level SMALLINT NOT NULL`, `price_paise BIGINT NOT NULL`, `prep_minutes INTEGER NOT NULL`, `rating NUMERIC`, `source_batch_id UUID NOT NULL`, and optional `source_payload JSONB`. Foreign key `restaurant_id` references `restaurants.id` with `ON DELETE RESTRICT`. Require positive price and preparation time; constrain `veg_type` to the official set (`veg`, `egg`, `nonveg`). Preserve spice values 0–5; do not encode a meaning for zero.

Use a normalized allergen dictionary with canonical keys (e.g. the source tokens) and `dish_allergens(dish_id, allergen_id)` as a composite primary key. This avoids duplicate spellings and supports indexed lookups. Do not silently normalize unknown source tokens; record/reject them for review.

Allergen completeness must not be encoded by row absence alone. Add `allergen_metadata_status` on `dishes` with a constrained value such as `known` or `unknown`. A `known` dish with no `dish_allergens` rows means a source-provided, explicitly empty list; `unknown` means missing/null/untrusted metadata and must not be presented as safe. For current verified data, all rows can be `known`, but keep the distinction for future imports. Ingestion should fail or mark unknown if the JSON field is absent/null, not convert that case to an empty list.

### Users, profiles and addresses

`users`: UUID primary key, unique normalized email, password hash (Argon2 implementation belongs to auth phase), `created_at`, `updated_at`, optional `disabled_at`. Never store plaintext credentials.

`profiles`: `user_id UUID PRIMARY KEY REFERENCES users`, optional display name, diet enum/check (`veg`, `jain`, `eggetarian`, `nonveg`), city, default budget in paise, and timestamps. Normalize profile allergens using `profile_allergens(user_id, allergen_id)` with composite primary key and FKs; this gives the same controlled vocabulary as dish allergens.

`addresses`: UUID primary key, owner `user_id`, address lines, city, postal code if required, `latitude`, `longitude`, `is_default`, `created_at`, `updated_at`, `deleted_at`. Enforce coordinates as a pair and geographic ranges. Enforce one active default address per user with a partial unique index on `user_id WHERE is_default AND deleted_at IS NULL`. Orders copy the delivery destination into an immutable address snapshot so later address edits do not change historical orders.

### Carts and cart items

`carts`: UUID primary key, `user_id`, status, integer `version NOT NULL DEFAULT 1`, timestamps, optional closed time. A partial unique index may allow only one active cart per user if that is the selected product rule.

`cart_items`: UUID primary key, `cart_id`, `dish_id`, positive integer `quantity`, timestamps; unique `(cart_id, dish_id)`. Prices are never accepted as authoritative from the client; preview and order services resolve current server-side dish prices and calculate paise totals.

Every cart mutation increments `version` in the same transaction and invalidates outstanding confirmations bound to the previous version. Use optimistic concurrency with `WHERE version = expected_version` or a row lock; report a conflict on concurrent stale writes.

### Versioned, expiring confirmations

`order_confirmations`: UUID primary key, `user_id`, `cart_id`, `cart_version`, `cart_snapshot_hash BYTEA` or fixed-length hex, `total_paise BIGINT`, `currency CHAR(3) DEFAULT 'INR'`, `expires_at TIMESTAMPTZ`, `consumed_at TIMESTAMPTZ NULL`, `created_at TIMESTAMPTZ`, `requires_additional_approval BOOLEAN`, and optional `additional_approved_at TIMESTAMPTZ`. Bind the exact destination snapshot/identity and price calculation inputs too, either in the canonical snapshot hash or explicit columns.

Use a check that `total_paise >= 0` and `expires_at > created_at`. Confirmation lifetime is configured (architecture proposes five minutes), not an implicit database default. Keep confirmations single-use. A bearer token by itself does not prove a human approved; MCP clients must document and establish their own consent boundary. Orders above ₹2,000 require an additional explicit approval state.

### Orders, snapshots and lifecycle events

`orders`: UUID primary key; `user_id`; unique optional `confirmation_id`; immutable destination snapshot JSONB (or normalized snapshot columns); `subtotal_paise`, `delivery_fee_paise`, `total_paise` as `BIGINT`; `currency`; `status`; `estimated_delivery_at TIMESTAMPTZ`; `created_at`, `updated_at`; and optional idempotency key. Check non-negative amounts and arithmetic equality `subtotal + fee = total` where fees are modeled that way.

`order_items`: UUID primary key; order FK; nullable source `dish_id`/`restaurant_id` FKs for traceability; immutable `dish_id_snapshot`, `restaurant_id_snapshot`, `name_snapshot`, `veg_type_snapshot`, unit price paise and positive quantity. Preserve historical snapshots even if source catalog records change. Never recalculate existing order lines from current menu values.

`order_events`: UUID primary key; order FK; `previous_status`, `new_status`, `occurred_at TIMESTAMPTZ`, and safe metadata JSONB. Append-only. Enforce transitions in the service within a transaction; proposed sequence is `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, with cancellation permitted only in specifically approved earlier states. Retain a unique/order-time index for deterministic event retrieval.

### Conversations and messages

`conversations`: UUID primary key, owner `user_id`, timestamps, optional title/status. `messages`: UUID primary key, conversation FK, role enum, content, created timestamp, sequence number unique per conversation. Minimize retention and sensitive data; treat all imported/tool-derived content as untrusted. Do not place raw restaurant descriptions in agent context by default. Apply owner checks to every access.

## Indexes and constraints

Initial candidates (validate with real query plans after implementation):

- `restaurants(city, cuisine)`, `restaurants(is_open, city)`, and `restaurants(rating)` where search actually filters/sorts these fields.
- `dishes(restaurant_id, price_paise)` and `dishes(veg_type, spice_level)` for menu/filter paths.
- `dish_allergens(allergen_id, dish_id)` plus PK `(dish_id, allergen_id)`.
- `carts(user_id, status)`, `cart_items(cart_id)`, `orders(user_id, created_at DESC)`, `order_events(order_id, occurred_at)`.
- `order_confirmations(user_id, expires_at)` and unique `orders(confirmation_id)` to enforce replay protection.
- `messages(conversation_id, sequence_number)` unique.

Use database CHECKs for quantity, positive price/preparation, supported enum values, coordinate bounds, valid status values and confirmation amount/time invariants. Use FKs for ownership and catalog relationships. Avoid speculative GIN indexes unless JSONB fields are actually queried. Application authorization remains mandatory even if PostgreSQL row-level security is adopted.

## Atomic order placement and idempotency

Proposed transaction flow, using one SQLAlchemy `Session.begin()` transaction:

1. Derive owner only from authenticated server identity; lock the user's cart and confirmation rows (or use an equivalent serializable optimistic-version check).
2. Verify confirmation ownership, unused/unexpired status, exact cart version/snapshot hash and current server-calculated total.
3. Revalidate restaurant source `is_open`, local-hours availability, dietary rules, allergen metadata and address binding.
4. Verify additional approval if threshold is exceeded.
5. Insert order and immutable order-item snapshots, append initial lifecycle event, consume confirmation, and close/advance cart atomically.
6. Commit once. Any failure rolls all steps back.

Require a client idempotency key for retriable placement requests, unique per user or account scope. Store its request hash and resulting order ID under a unique constraint. A repeated key with the same request returns the prior order; same key with a different payload returns conflict. The confirmation unique constraint and row lock/version check prevent parallel replay even if clients use different retry keys.

## Transactional, idempotent dataset ingestion

Use JSON as canonical input. Before writes: fingerprint files, validate required fields/types, IDs, ranges, foreign keys, allergen completeness and CSV parity. Stage records under a batch ID, preserve original textual IDs, and perform catalog upsert/snapshot replacement plus allergen mapping in a single transaction. Record batch status and counts. A unique source version + manifest fingerprint makes repeated loads idempotent. Do not partially publish a catalog or silently overwrite source data. Keep CSV/JSON mismatch and README spice discrepancy visible to operators; preserve 0 spice values rather than coercing them.

## UTC, local schedules, and availability

Persist event timestamps and expirations as timezone-aware UTC instants (`TIMESTAMPTZ`). Store source schedule values as local wall-clock times in `Asia/Kolkata` and compute availability using timezone-aware local current time. For overnight schedules (`18:00-02:00`), treat end as next local date when end is earlier than start, after validating the interval and local date. Keep the original `is_open` flag unchanged as upstream state; orderability is `source is_open AND schedule currently open AND no independent operational block`. Never let natural-language descriptions change the availability bit or computed decision.

## User isolation and sensitive data

All user-owned child rows carry or are joined through a user-owned parent; service queries must scope by authenticated `user_id`, never a user ID supplied as authority by the client. Where RLS is adopted, set transaction-local identity and test connection-pool reset behavior. Do not log passwords, tokens, full addresses or secrets. Restrict database credentials to least privilege and use TLS in deployment.

## Proposed implementation sequence (future phase)

1. Add pinned SQLAlchemy 2, Alembic, Psycopg 3 and migration tooling only after version compatibility is reviewed and approved.
2. Implement SQLAlchemy declarative base, naming conventions, enums/checks and PostgreSQL integration test configuration.
3. Create first Alembic migration for ingestion batches, restaurants, dishes, allergens and dish-allergens; test upgrade/downgrade against disposable PostgreSQL.
4. Add deterministic dataset import service, transactional/idempotent batch ingest and re-import/parity tests.
5. Add users, profiles, profile allergens and addresses with ownership constraints.
6. Add carts/cart-items/version concurrency, then confirmation rows/expiry and uniqueness invariants.
7. Add orders, snapshots and events with atomic placement/idempotency and state-transition tests.
8. Add conversations/messages with isolation and retention controls.
9. Add measured indexes, migration review, backup/restore and deployment TLS/least-privilege checks.

No step above has been executed in this Phase 5.2 work.


## Phase 10 actual schema

The additive revision c8f5a3d20b71 introduces order_confirmations, orders,
order_items and order_events, plus uq_carts_id_user_id for composite cart
ownership. Confirmations store server-generated JSONB quote snapshots and
32-byte SHA-256 hashes. Orders bind owner/cart/version/amount/hash and
consumption timestamp to the confirmation via a composite FK, with unique
cart, confirmation and (user, idempotency_key) constraints. Order items
retain textual catalog IDs and snapshot names/prices/dietary metadata;
events have a unique order/sequence pair and allowed transition checks.
The schema uses restrictive history FKs. See [actual order design](ORDER_DESIGN.md)
for details replacing the earlier proposed column names and order lifecycle.
The developer verified both live upgrades and committed state at this revision, including unchanged catalog fingerprint and counts, empty order tables, and no schema drift.
