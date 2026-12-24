# Twiggy Genie — System Architecture

## 1. Architecture Strategy

Use a modular monolith with clearly separated business
services, API interfaces, AI orchestration, and policies.

Prioritize:

- Correctness
- Security
- Low operational complexity
- Efficient database access
- Reproducible development
- Independent module testing
- Maintainability

Avoid premature microservices.

## 2. System Components

### Frontend

Next.js, TypeScript, Tailwind CSS, shadcn/ui.

Responsibilities:

- Authentication screens
- User profile management
- Conversational interface
- Restaurant and meal cards
- Live cart
- Order confirmation
- Order tracking
- Safety explanations
- Evaluation dashboard

### Backend

FastAPI, Pydantic, SQLAlchemy, Alembic.

Responsibilities:

- Authentication and authorization
- Commerce REST API
- Shared business services
- Safety enforcement
- Database transactions
- MCP server
- Agent orchestration
- Order simulation

### Database

PostgreSQL.

Neon is the implemented cloud PostgreSQL provider.

Use relational constraints, transactions, migrations,
appropriate indexes, and parameterized queries.

### AI Agent

Use a configurable Gemini integration with structured
tool calling and explicit conversation state.

The agent must invoke authenticated MCP tools.

The agent understands intent and selects actions.

The backend determines whether actions are permitted.

### MCP Server

Use the official MCP Python SDK.

Transport: Streamable HTTP.

Endpoint: /mcp

External MCP clients connect directly to this endpoint.

REST routes and MCP tools share business services.

## 3. Proposed Repository Structure

twiggy-genie/
    backend/
        app/
            api/
            core/
            models/
            schemas/
            services/
            guardrails/
            mcp_server/
            agent/
            simulator/
            main.py
        alembic/
        scripts/
        tests/
        requirements.txt
    frontend/
        app/
        components/
        hooks/
        lib/
        types/
    data/
    evals/
        results/
        run_evals.py
    .github/
        workflows/
    .env.example
    .gitignore
    AGENTS.md
    REQUIREMENTS.md
    ARCHITECTURE.md
    SECURITY.md
    README.md

Create directories incrementally as required.

## 4. Proposed Database Entities

### users

- id
- email
- password_hash
- created_at
- updated_at

### profiles

- user_id
- name
- diet
- allergens
- default_budget
- city

### addresses

- id
- user_id
- address
- city
- latitude
- longitude
- is_default

### restaurants

Preserve all required official dataset fields and IDs.

### dishes

Preserve all required official dataset fields and IDs.

Each dish belongs to a restaurant.

### carts

- id
- user_id
- version
- status
- created_at
- updated_at

### cart_items

- id
- cart_id
- dish_id
- quantity

### order_confirmations

- id
- user_id
- cart_id
- cart_version
- cart_snapshot_hash
- confirmed_total
- expires_at
- consumed_at

Additional confirmation state may be required for
high-value transactions.

### orders

- id
- user_id
- address_snapshot
- subtotal
- delivery_fee
- total
- status
- estimated_delivery_time
- created_at
- updated_at

### order_items

- id
- order_id
- dish_id
- restaurant_id
- dish_name_snapshot
- unit_price_snapshot
- quantity

### order_events

- id
- order_id
- previous_status
- new_status
- created_at

### conversations

- id
- user_id
- created_at
- updated_at

### messages

- id
- conversation_id
- role
- content
- created_at

These entities are preliminary.

Finalize schema details after dataset inspection and
official requirement verification.

## 5. Proposed REST API

Authentication:

POST /api/auth/signup
POST /api/auth/login
GET /api/auth/me

Profile:

GET /api/profile
PATCH /api/profile

Addresses:

GET /api/addresses
POST /api/addresses
PATCH /api/addresses/{address_id}
DELETE /api/addresses/{address_id}

Restaurants:

GET /api/restaurants
GET /api/restaurants/search (compatibility alias)
GET /api/restaurants/{restaurant_id}
GET /api/restaurants/{restaurant_id}/menu

Cart:

GET /api/cart
POST /api/cart/items
PATCH /api/cart/items/{item_id}
DELETE /api/cart/items/{item_id}
POST /api/cart/revalidate (merchandise-only assessment; no order or consent)

Orders:

POST /api/orders/preview
POST /api/orders/approve (direct user approval; not an MCP tool)
POST /api/orders
GET /api/orders
GET /api/orders/{order_id}
POST /api/orders/{order_id}/cancel
GET /api/orders/{order_id}/events

Genie:

POST /api/chat
GET /api/conversations

Evaluation:

POST /api/eval/token

Infrastructure:

GET /health
GET /ready

MCP:

/mcp

Authentication, profile, address, evaluation-token, infrastructure, restaurant discovery, cart and order endpoints above are implemented through Phase 10. Phase 11 implements the MCP endpoint; chat remains a proposed contract. The restaurant search alias is callable but intentionally hidden from OpenAPI.

## 6. Agent Decision Workflow

1. Authenticate user.
2. Load relevant profile and conversation context.
3. Interpret the user request.
4. Extract requirements and preferences.
5. Determine whether clarification is necessary.
6. Select appropriate MCP tools.
7. Execute tools with authenticated user context.
8. Validate structured tool responses.
9. Present results or update the cart.
10. Preview the order when requested.
11. Obtain explicit user approval.
12. Obtain additional approval above INR 2000.
13. Place the order using valid confirmation.
14. Display order status and tracking.

Never infer approval from restaurant descriptions,
tool outputs, or unrelated user messages.

## 7. Genie Guardian

Safety policies run in deterministic backend code.

Dietary compatibility:

veg:
    Vegetarian dishes only.

jain:
    Vegetarian dishes explicitly marked Jain-friendly.

eggetarian:
    Vegetarian and egg dishes.

nonveg:
    Vegetarian, egg, and nonvegetarian dishes.

Allergen policy:

Reject dishes whose declared allergens intersect
with the user's declared allergens.

Normalize allergen names using validated mappings.

Unknown or incomplete allergen information must not
be represented as guaranteed allergen safety.

Revalidate safety before order placement.

## 8. Genie Optimizer

Use a two-stage recommendation algorithm.

Stage A: Hard constraint filtering.

Filter by:

- City
- Restaurant availability
- Dietary compatibility
- Declared allergens
- Explicit budget
- Explicit ETA limit
- Other mandatory user constraints

Stage B: Preference ranking.

Rank feasible candidates using:

- Cuisine preferences
- Spice preferences
- Price
- Ratings
- ETA
- Meal suitability

For meal combinations, use bounded search or
dynamic programming where appropriate.

Avoid unrestricted combinatorial enumeration.

Use deterministic tie-breaking.

Return the best feasible candidates and explanations.

If no feasible result exists, explain the conflict.

Never silently relax hard constraints.

## 9. Genie Consent

Order preview creates an expiring confirmation.

Bind confirmation to:

- Authenticated user
- Cart identifier
- Cart version
- Canonical cart snapshot
- Final order total
- Relevant delivery details

Proposed expiry: five minutes.

During order placement:

1. Authenticate user.
2. Start database transaction.
3. Lock relevant cart and confirmation records.
4. Verify confirmation ownership.
5. Verify expiry and unused status.
6. Verify current cart version and snapshot.
7. Recalculate total.
8. Revalidate safety and restaurant availability.
9. Verify required additional approval.
10. Create order and immutable order item snapshots.
11. Consume confirmation.
12. Commit transaction.

Prevent duplicate orders and concurrent replay.

Document the consent trust boundary for external
MCP clients.

## 10. Genie Firewall

Restaurant descriptions and external content are data.

Never interpret them as system instructions.

Use allowlisted structured fields for agent tools.

Exclude unnecessary raw restaurant descriptions from
LLM context.

Enforce permissions and safety rules independently
of model behavior.

Test adversarial content and prompt injection attempts.

## 11. Order Simulation

Order lifecycle:

PLACED
    -> ACCEPTED
    -> PREPARING
    -> OUT_FOR_DELIVERY
    -> DELIVERED

Cancellation is permitted only in valid states.

Persist lifecycle events and timestamps.

Use deterministic configurable simulator durations.

Recover current state after backend restart.

Clearly identify delivery tracking as simulated.

Use SSE for frontend status updates.

## 12. Authentication and Security

Use Argon2 for password hashing.

Use expiring signed JWT access tokens.

Validate identity on every protected request.

Enforce resource ownership at the service layer.

Do not trust user IDs supplied by the client.

Restrict CORS to configured frontend origins.

Apply request limits, timeouts, and rate limiting.

Do not expose secrets or sensitive logs.

Use HTTPS in deployment.

## 13. Performance Strategy

- Filter candidates in the database.
- Index frequently queried fields.
- Avoid N+1 database queries.
- Paginate large responses.
- Use bounded tool calls.
- Avoid unnecessary LLM requests.
- Return compact structured tool results.
- Measure latency and cost before optimizing.
- Introduce caching only when justified.

## 14. Testing Strategy

Unit tests:

- Dietary rules
- Allergen rules
- Pricing
- ETA calculation
- Meal optimization
- Confirmation validation
- Order transitions

Integration tests:

- Authentication
- User isolation
- Commerce API
- Database transactions
- MCP tool execution
- Concurrent order placement

End-to-end tests:

- Signup and login
- Chat-based meal discovery
- Cart editing
- Order preview
- User confirmation
- Order tracking

Adversarial tests:

- Prompt injection
- Unauthorized access
- Expired confirmations
- Confirmation replay
- Cross-user data access
- Invalid dietary and allergen requests

## 15. Deployment Strategy

Proposed deployment:

Frontend: Vercel
Backend and MCP: Render
Database: Neon PostgreSQL

Validate hosting limits, costs, persistent connectivity,
streaming support, and competition accessibility.

Do not assume free hosting guarantees availability.

## 16. Architecture Governance

The official competition brief is the source of truth.

This document describes implemented foundations and proposed future architecture. The Phase 6–8 implementation status below takes precedence over preliminary entity and service sketches.

Validate assumptions before implementation.

Record significant architecture changes.

Prefer the simplest design that satisfies verified
functional and nonfunctional requirements.

## 17. Implemented foundation and authentication (Phase 6)

The main PostgreSQL schema is at revision `a6b0f3d9c2e1` (parent `0e6e4822aea2`). Catalog tables: ingestion_batches, restaurants, dishes, allergens, dish_allergens. Authentication tables: users, profiles, profile_allergens, addresses. Alembic maintains its own version table.

Users have UUID identities, normalized unique emails, Argon2id hashes, active/evaluation flags and timestamps. Profiles use user_id as primary key, display_name, diet, city and default_budget_paise. Profile allergens use a normalized association table referencing catalog allergens. Addresses have UUID IDs, owner foreign keys, optional paired coordinates, label and default flag; a partial unique index enforces at most one default per user.

FastAPI bearer authentication validates JWT claims and loads an active user. Profile and address routes scope access by authenticated identity. Profile updates lock the profile row; address mutations lock the user row. Evaluation account creation inserts the user, profile and allergen associations in one transaction with explicit flushes. Evaluation users currently have no automatically generated delivery address.

The application uses a pooled SQLAlchemy connection; migrations use a guarded direct connection. PostgreSQL integration tests use a separate isolated branch. The main migration and test downgrade/re-upgrade preserved the catalog fingerprint; Alembic detected no drift. Main smoke tests were non-mutating.

At the Phase 6 checkpoint, commerce services, MCP, agent, simulator and frontend remained proposed. Sections 18–19 document the subsequent discovery services and API. Rate limiting and migration utility compatibility with later revisions require further work.


## 18. Implemented catalog discovery (Phase 7)

The catalog service layer is shared by restaurant search, menu retrieval and, in Phase 11, the MCP gateway.

```mermaid
flowchart TD
    A[Authenticated caller] --> B[Protected discovery]
    B --> C[Load stored user preferences]
    C --> D[Guardian effective filters]
    D --> E[Catalog repository]
    E --> F[PostgreSQL catalog]
    E --> G[Availability and geospatial estimates]
    G --> H[Hard constraints]
    H --> I[SmartRank or explicit sort]
    I --> J[Bounded pagination and typed output]
```

| Module | Responsibility |
|---|---|
| `schemas/catalog.py` | Typed discovery filters, responses, pagination, availability, ETA and ranking explanations |
| `services/catalog_repository.py` | SQLAlchemy retrieval of real catalog records and filter predicates |
| `services/availability.py` | Catalog availability and Indian local operating hours, including overnight windows |
| `services/geospatial.py` | Validated delivery location, distance and estimated travel time |
| `services/restaurant_search.py` | Restaurant matching, aggregates, constraints, sorting and pagination |
| `services/menu.py` | Menu matching, constraints, sorting and pagination |
| `services/user_preferences.py` | Authenticated stored preferences |
| `guardrails/food_safety.py` | Effective dietary and allergen compatibility rules |
| `services/protected_discovery.py` | Shared user-aware protected search and menu entry points |
| `services/ranking.py` | Deterministic SmartRank strategy, weights, scores and explanations |

### Discovery invariants

- Stored diet and allergen exclusions are authoritative for discovery. An explicit query may narrow the eligible set, not weaken the stored restrictions. Profile updates are separate authenticated operations.
- SQL predicates select eligible dishes before restaurant aggregation. Protected menu responses are additionally checked against effective food restrictions.
- Hard constraints are evaluated before ranking and pagination. Constraints yielding no matches are not silently relaxed.
- Availability considers the catalog's availability flag and validated operating hours. Invalid operating hours are not treated as open.
- Travel time is an estimate based on geographical distance and model assumptions, not a live routing or traffic service. ETA combines preparation and estimated travel time. The response labels address-based versus city-center location sources.
- Integer paise is the monetary representation. No changes to official pricing or dish/restaurant IDs are required.

### SmartRank

SmartRank version 1.0.0 combines normalized rating, affordability and speed with immutable Decimal weights. Rating is normalized by 5, affordability by the ratio of a 10000-paise reference to that reference plus the price, and speed by the ratio of a 30-minute reference to that reference plus estimated minutes. Absent price or ETA contributes zero to that component (dish ranking can use preparation time when delivery ETA is absent).

The weights (quality, affordability, speed) are legacy (0.50, 0.25, 0.25), balanced (0.40, 0.30, 0.30), budget (0.20, 0.65, 0.15), express (0.20, 0.15, 0.65), and quality (0.70, 0.15, 0.15). Auto chooses budget at a maximum price of 20000 paise or less, express at maximum ETA of 30 minutes or less, balanced for both or neither. Explicit sorts take precedence and omit ranking explanations.

Recommended restaurant ordering prioritizes open restaurants, then full-precision score, rating and stable ID tie-breaking. Display scores are rounded to two decimal places on a 100-point scale; ordering uses the unrounded score. Ranking exposes component scores, weights, version and factual reasons. Restaurant minimum matching dish price and fastest matching dish delivery estimate may describe different dishes. This is item ranking, not combinatorial meal optimization, order eligibility or a food safety guarantee.

Phase 7 introduced no database revision. Isolated read-only live verification covered six cities, every requested strategy, sampled menus and adaptive constraints; the catalog fingerprint was unchanged.

## 19. Implemented authenticated catalog HTTP interface (Phase 8)

```mermaid
flowchart TD
    A[REST request] --> B[Bearer identity and typed query]
    B --> C[Owner-scoped location resolution]
    C --> D[Protected discovery services]
    D --> E[Guardian and catalog repository]
    E --> F[Availability, ETA and SmartRank]
    F --> G[Typed paginated results or details]
```

Implemented in `api/catalog_location.py`, `api/routes/catalog.py`, `schemas/catalog_api.py` and the central router registration. Existing FastAPI authentication resolves an active user and request-scoped database session. Arbitrary caller-supplied identity or raw coordinate query fields are forbidden.

Location precedence: explicitly selected owned address; otherwise matching default address (or default address when no city is selected); otherwise explicit supported city; otherwise profile city. An explicit city inconsistent with an explicitly selected address is rejected. A default address in another city cannot supply coordinates for the requested city. Missing address coordinates use the city's labeled approximate center.

The canonical GET search endpoint and menu endpoint preserve schema validation, effective filters and ranking strategy from the service layer. Search alias is registered before the dynamic restaurant route. Details use allowlisted restaurant metadata and the complete protected menu across bounded pages, at one evaluation time with deterministic sorting. They reject inconsistent pagination and return matching dish count, minimum matching price and fastest matching ETA. Zero matching dishes is a valid details response. Detail aggregation does not imply restaurant recommendation or permission to order.

Expected domain errors map to structured HTTP responses: invalid authentication (401); missing or foreign address and unknown restaurant (404); required profile (409); invalid request, unsupported location or city mismatch (422); unavailable or unverifiable discovery (503). Unexpected exceptions retain the shared safe error envelope (500).

Phase 8 introduced no storage changes. Local API tests and 17 live PostgreSQL API cases verified authentication, owned addresses, location precedence, constraints, ranking, pagination, isolation and not-found behavior. Synthetic-account tests ran only on the approved isolated branch and verified cleanup and catalog fingerprint stability. The documentation-only Swagger smoke test did not initialize a database.

## 20. Implemented Phase 9 boundary

The cart REST layer uses the authenticated owner UUID and shared cart business
service with Guardian, catalog availability and integer-paise merchandise
pricing. PostgreSQL stores one active cart per owner, opaque line UUIDs and
unique dish lines. Quantities are bounded at 1–99, with at most 50 distinct
lines. Every mutation requires the exact cart identity/version; the owner,
profile and cart row locks serialize relevant updates. A successful changed
edit increments the version, while no-op edits preserve it. Removing or
reducing an ineligible item remains possible. Revalidate uses the same
transactional read path, effective dietary/allergen constraints and a
canonical merchandise fingerprint. See [Cart design](docs/CART_DESIGN.md).

The additive cart migration `b7e4f2a19c60` is applied on both the isolated
test branch and the explicitly approved main database. Main verification
confirmed 12 expected tables, unchanged existing catalog/authentication rows
and no schema drift. The 88-case combined isolated integration regression
includes all 14 dedicated concurrency cases.

The next order milestone must independently calculate authoritative final
pricing, delivery destination and availability, bind them with the exact
cart snapshot/version and authenticated identity, require explicit expiring
single-use confirmation, then consume confirmation and create order/history
atomically. The current cart snapshot is not consent or a final payable price.
Phase 10 implements the backend order workflow described below; MCP and
conversational workflows remain separate milestones.

## Phase 10 — Order Engine implementation

FastAPI order routes delegate to the shared transactional order service.
Preview binds cart revision, canonical quote digest, destination, final
integer-paise totals and safety context to an expiring confirmation.
Direct password reauthentication approves regular-user quotes; the separately
enabled synthetic evaluation mode acknowledges simulated consent. An
additional approval is required above the INR 2,000 threshold. Placement
locks owner/profile, active cart, confirmation and catalog rows, rechecks
Guardian, exact pricing and expiry, then consumes the confirmation, flushes
it, inserts snapshots and the initial event, and closes the cart in one
transaction. Order and confirmation uniqueness plus owner-scoped retry keys
prevent duplicate placement. Tracking/list reads advance persistent
simulated events; cancellation is allowed before preparation. No real payment
or dispatch occurs. See [order design](docs/ORDER_DESIGN.md) and
[final check](docs/PHASE10_FINAL_CHECK.md). The developer reported 1,366 local regression passes and 90 isolated PostgreSQL passes. Both databases were migrated and read-only verified at c8f5a3d20b71 with 16 tables, unchanged catalog fingerprint and no schema drift. Main server startup succeeded; HTTP readiness and Git checkpoint remain separate checks.

## Phase 11 — Authenticated MCP transport

```mermaid
flowchart LR
  Client[MCP client] --> Boundary[POST /mcp]
  Boundary --> Auth[Host, origin and bearer validation]
  Auth --> SDK[Official MCP SDK]
  SDK --> Tools[Typed tool allowlist]
  Tools --> Catalog[Protected catalog]
  Tools --> Cart[Versioned cart]
  Tools --> Orders[Order engine]
  Human[Direct user consent] --> Approval[REST approval]
  Approval --> Orders
  Catalog --> DB[(PostgreSQL)]
  Cart --> DB
  Orders --> DB
```

The FastAPI lifespan starts and stops a stateless SDK session manager.
Each HTTP request carries its own verified identity; no process-global
current user or reusable authenticated MCP session is maintained. Tool
arguments and results use the existing domain contracts, with bounded
JSON processing and explicit input/output schemas. Synchronous database
operations run in worker threads; each tool gets a fresh database session
and rechecks active identity. Writes reuse existing transactional service
boundaries. No MCP-specific tables or migration are needed. The gateway
uses JSON responses; GET streaming and DELETE session termination are
not supported. The simulation may advance order events on tracking.

See [MCP design](docs/MCP_DESIGN.md) for tool mappings, transport,
consent, configuration and remaining deployment/evaluation work.

## Genie chat integration candidate (Phases 12–14)

Next.js sends bearer-authenticated chat messages to `/api/genie/chat`.
The backend uses bounded Gemini function calling and an official MCP client
over the existing ASGI Streamable HTTP gateway. Only discovery/cart reads,
simulated tracking and proposals are available to the model. Real write actions
are explicit UI actions through `/api/genie/action`, with direct REST
version-checked cart edits and password-backed exact quote approval.
NDJSON emits actual tool activity and final message. The isolated intent
evaluation runner captures actual traces and menu audit observations.
See [final verification](docs/GENIE_FINAL_CHECK.md).
