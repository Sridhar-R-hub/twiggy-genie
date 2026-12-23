# Phase 10 — Order Engine and Genie Consent

**Status:** backend implementation verified locally and on isolated PostgreSQL; explicitly approved main migration committed and read-only verified. Main Uvicorn startup observed; HTTP smoke and Git checkpoint must be confirmed separately.

Baseline: Phase 9 commit `34a2dc2670263d350d09a45ebda9c3cef79e8d6c`,
with the main and isolated databases at cart revision `b7e4f2a19c60`.
The new revision is `c8f5a3d20b71` (direct child, one Alembic head).

## Schema and integrity

| Table | Responsibility |
| --- | --- |
| order_confirmations | Server-calculated quote, exact cart version, SHA-256 cart and quote fingerprints, total, expiry, approval and consumption timestamps |
| orders | One order per cart and consumed confirmation, owner-scoped idempotency, final totals, delivery destination snapshot and lifecycle status |
| order_items | Historical dish/restaurant identifiers and names, exact unit and line prices, quantity, dietary and allergen metadata |
| order_events | Ordered lifecycle events with allowed transition edges |

The migration adds these four tables and one unique constraint
`uq_carts_id_user_id` on the existing `carts(id,user_id)` pair. This is needed
for a composite foreign key that forbids a confirmation referencing another
user's cart; the cart schema's existing primary key remains unchanged.
No existing records are rewritten or deleted. Expect 16 public tables after a
successful isolated migration, including the existing Alembic version table.

Orders use a mandatory composite foreign key to the consumed confirmation.
The key binds confirmation ID, owner, cart ID, cart version, subtotal, delivery
fee, final total, binary quote fingerprint and consumption timestamp (the
order's creation timestamp). Because the order columns are non-null, an
unconsumed confirmation cannot satisfy this reference. The parent quote is
protected from changing these referenced values or being deleted while an
order refers to it. A confirmed cart can have only one order across all its
confirmations; an individual confirmation can be used only once. The placement
idempotency key has a unique constraint scoped by authenticated user. The
request SHA-256 digest supports same-request replay and conflicting-payload
detection in the placement service.

All amounts are integer paise; currency is INR only. Subtotal and total must
be positive, fee nonnegative and total equal to subtotal plus delivery fee.
A 1,000,000,000,000 paise storage limit bounds amounts and line arithmetic.
This is a storage guardrail, not a recommended budget or an actual delivery
fee. A line quantity is 1–99; one line per original dish ID per order.
Multiple restaurants from the same delivery city share an aggregate order
with per-line restaurant identities; preview includes the explicit simulated fee and ETA below. Taxes, discounts and payment processing are not implemented.

The order item snapshots retain original dish and restaurant IDs as text,
without catalog foreign keys, so a subsequent catalog edit or removal does not
silently change the historical order. Allergen metadata status distinguishes
known from unknown; the declared allergen list is stored separately. These
snapshots do not guarantee real-world allergen safety. Destination snapshots
are private server-generated data; a customer can later edit or remove an
address without altering the original order destination.

Ownership and referenced order-history deletion use restrictive foreign keys,
not cascading erasure. In this design accounts/carts with historical
confirmations are retained. A later approved retention/anonymization policy
must accommodate this; do not delete customer rows automatically.

## Approval and checkout boundary

- Preview creates a quote, not a pre-approved order.
- The quote fingerprint binds canonical line items including units,
  amounts, metadata; server-resolved delivery destination; price/ETA policy
  inputs; and the current safety context. SHA-256 values are stored as 32 bytes
  (convert existing cart hex fingerprint with `bytes.fromhex`).
- Expiry is explicit, with a default of 300 seconds. An approval and
  consumption must precede expiry.
- First approval is required; for total above 200,000 paise (INR 2,000),
  an additional, separate approval after the first is required. A lower
  operational threshold may require additional approval for lower totals.
  The schema never allows the threshold to be weakened above INR 2,000.
- Explicitly invalidated confirmations cannot be consumed.
- A clock timestamp must be chosen once for consumption and order creation
  and both order creation/update timestamps supplied explicitly in the service.
- The service locks the authenticated user/profile first (the existing cart
  lock order), then active cart, then relevant confirmation to avoid lock
  inversion. It re-reads authoritative catalog/availability/address and
  preferences; verify exact current cart revision, hashes, final amount and
  expiry; consume and flush confirmation; insert order and items, append the
  initial event and close cart in the same transaction. All writes roll back
  together on a failure. Return an already-created order only if the scoped
  idempotency key and request digest match.
- A bearer token, a model-generated tool call, a prompt, or this schema alone
  is not evidence of human consent. The direct password-confirmed approval
  route is separate from placement. The future MCP/agent client must not
  expose the approval endpoint or credentials as tools. See the explicit
  trust boundary below.

SQL constraints validate stored row values and references. They cannot alone
verify the current wall clock, proof of human interaction, the validity of
JSON contents or the correctness of a calculated digest. They also cannot
guarantee immutable snapshots, the sum of child rows, an actual cart closure,
event-chain consistency, or atomic consumption with placement in the absence
of a transaction service. The transaction service implements these application-path safeguards; arbitrary direct database writers are outside its guarantees.

## Persistent lifecycle

`placed → accepted → preparing → out_for_delivery → delivered`.

`cancelled` is a terminal state, permitted only from placed or
accepted. The event check allows only these edges, and requires the first
event to be sequence 1 with no previous status and new status placed.
Unique (order ID, sequence) prevents duplicate event positions. The simulator
service locks the order, ensure a contiguous sequence, validate the current
state and timestamps and persist order state and next event atomically.
It does not update historical events or order snapshots. The database schema
does not implement automatic status transitions or enforce append-only
behavior through triggers.

## Migration safeguards

The new revision is additive, with an ownership constraint on carts requiring
a DDL lock. Do not run a generic online `alembic upgrade head` from the developer
environment: it is configured for the main database. The dedicated migrate_orders wrapper checks the target, before/after row counts, fingerprints and schema; the transaction rolls back on a failed pre-commit check.

The downgrade requires an online transactional ACCESS EXCLUSIVE lock and
refuses to drop any of the four tables if any order or confirmation records
exist; it does not delete rows. It first drops dependent event/item/order
tables, then confirmations, then the new cart ownership constraint. This
does not authorize an operator to execute a downgrade.

The Phase 9 guarded migration retains its historical revision gate. The new
order-aware test fixture accepts the verified authentication/cart/order
revisions and adds empty order-table checks when the order revision is
present. The legacy catalog-only fixture remains separately guarded.

## Checkout API

All endpoints require the existing bearer authentication. Request bodies
forbid extra fields. Server-selected identity and default address are never
taken from arbitrary request values.

| Method and path | Operation |
| --- | --- |
| POST /api/orders/preview | Review current cart with optional hard final budget |
| POST /api/orders/approve | Direct explicit approval of exact quote ID, hash and amount |
| POST /api/orders | Place an approved order with a scoped idempotency key |
| GET /api/orders | Paginated owned history |
| GET /api/orders/{order_id} | Owned order and current simulated state |
| GET /api/orders/{order_id}/events | Persistent ordered lifecycle events |
| POST /api/orders/{order_id}/cancel | Cancel before preparation; repeat cancellation is safe |

Preview accepts e.g. {"expected":{"cart_id":"<owned active cart UUID>","version":1},"max_total_paise":50000}.
Its response returns confirmation_id, cart_version, quote_hash, exact total,
items, destination, expiry, ETA and whether additional approval is required.
A new preview invalidates preceding live unconsumed quotes for that cart.
Cart or profile/catalog/destination changes can cause an older quote to fail
at approval or placement, even where the quote row has not been overwritten.

Both approve and place accept confirmation_id, quote_hash and total_paise from
the exact preview. Approval additionally requires confirmed=true and
stage="first", with the regular account password supplied directly through the
trusted user-facing HTTP client. If requires_additional_approval is true,
a separate stage="additional" approval follows. Placement additionally
requires a new idempotency_key (1–128 safe ASCII characters). Retrying a
success with the same key and exact reference returns the stored order, not
another order; a changed payload conflicts. High-value means strictly above
the configured threshold (default INR 2,000; configurable downward only).

### Simulation policy

- Prices, quantities, dietary metadata, and availability are checked through
  the existing cart/Guardian services with fresh catalog locks.
- Delivery fee is INR 30 per distinct restaurant, an explicit simulated
  policy. Subtotal and fee add to final total in integer paise.
- A profile default budget is advisory; an explicit preview maximum final
  budget is a hard constraint including fees.
- An owned default delivery address is mandatory for regular accounts. A
  city-only synthetic destination is available only under the opt-in
  evaluation policy. Estimates may use a city center when coordinates are
  absent. Addresses and coordinates are never sourced from model guesses.
- ETA is 2 minutes plus the longest preparation time plus the longest travel
  time, modeling parallel restaurant preparation and delivery. This is an
  estimate, not a dispatch or real courier commitment.
- Simulated status changes occur at 1 minute (accepted), 2 minutes
  (preparing), 2 + longest preparation (out for delivery), and the estimated
  delivery time (delivered). Reads persist elapsed transitions under locks;
  no scheduler or background worker is needed. Cancellation is available
  only before preparation, and no replacement payment/refund is created.
- No charges, payment provider, real orders, live courier signals or real
  restaurant dispatch exist. Historical snapshots persist even after later
  catalog changes. API responses are owner-scoped and no-store.

### Consent trust boundary

A normal user must submit the exact reviewed quote plus password through the
direct application approval flow. A valid JWT or preview alone is insufficient.
An agent must never be given the password or approval endpoint as a generic
tool. Password reauthentication is an account-level control, not proof of
physical human presence. Production abuse/rate limits, TLS deployment,
retention and stronger user-gesture verification remain separate work.

Synthetic evaluation accounts have no known password; explicitly enable
EVALUATION_ORDER_CONSENT_ENABLED=true only in an isolated competition
simulation deployment where that contract is required, alongside the
existing evaluation and simulation flags. For such accounts approval takes
evaluation_acknowledged=true and confirmed=true, with no password. Regular
accounts cannot use this path. Its acknowledgement is simulated consent, not
human authentication or a real transaction authorization. The default is off.

## Verification evidence and final checklist

The developer's Phase 10.1 run reported 67 model/migration tests passed,
1,334 backend tests passed with 147 opt-in skips, Ruff clean and static
migration SQL generated. This package adds service/API, migration guard and
live PostgreSQL concurrency tests. Python 3.11 grammar and compilation
were checked for the complete supplied source snapshot; an independent
SQLite constraint exercise matched 4 model/migration table definitions and
rejected 34 invalid cases. These checks do not replace ORM, Alembic, pytest,
or live PostgreSQL execution. Subsequent developer results: 99 focused tests, 1,366 local regression passes with 149 opt-in skips, and 90 isolated PostgreSQL tests passed. Both migrations committed and verification confirmed 16 public tables, unchanged catalog fingerprint and no schema drift; both branches had empty auth/cart/order tables at verification. See [Phase 10 final check](PHASE10_FINAL_CHECK.md)
for the full Windows verification procedure.
