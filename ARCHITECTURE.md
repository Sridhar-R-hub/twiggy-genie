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
GET /api/restaurants/{restaurant_id}/menu

Cart:

GET /api/cart
POST /api/cart/items
PATCH /api/cart/items/{item_id}
DELETE /api/cart/items/{item_id}

Orders:

POST /api/orders/preview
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

Except for competition-defined endpoints, these API
paths are proposed internal contracts.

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

This document describes implemented foundations and proposed future architecture. The Phase 6 implementation status below takes precedence over preliminary entity sketches.

Validate assumptions before implementation.

Record significant architecture changes.

Prefer the simplest design that satisfies verified
functional and nonfunctional requirements.

## 17. Implemented foundation and authentication (Phase 6)

The main PostgreSQL schema is at revision `a6b0f3d9c2e1` (parent `0e6e4822aea2`). Catalog tables: ingestion_batches, restaurants, dishes, allergens, dish_allergens. Authentication tables: users, profiles, profile_allergens, addresses. Alembic maintains its own version table.

Users have UUID identities, normalized unique emails, Argon2id hashes, active/evaluation flags and timestamps. Profiles use user_id as primary key, display_name, diet, city and default_budget_paise. Profile allergens use a normalized association table referencing catalog allergens. Addresses have UUID IDs, owner foreign keys, optional paired coordinates, label and default flag; a partial unique index enforces at most one default per user.

FastAPI bearer authentication validates JWT claims and loads an active user. Profile and address routes scope access by authenticated identity. Profile updates lock the profile row; address mutations lock the user row. Evaluation account creation inserts the user, profile and allergen associations in one transaction with explicit flushes. Evaluation users currently have no automatically generated delivery address.

The application uses a pooled SQLAlchemy connection; migrations use a guarded direct connection. PostgreSQL integration tests use a separate isolated branch. The main migration and test downgrade/re-upgrade preserved the catalog fingerprint; Alembic detected no drift. Main smoke tests were non-mutating.

Commerce services, MCP, agent, simulator and frontend remain proposed. Rate limiting and migration utility compatibility with later revisions require further work.
