# Twiggy Genie — Requirements and Acceptance Criteria

## 1. Project Mission

Enable intelligent food ordering from any compatible
AI assistant through an authenticated MCP interface.

Deliver a working commerce backend, conversational web
application, deterministic safety engine, and measurable
evaluation framework.

## 2. Mandatory Requirements

### M1 — Authentication and User Profiles (10 points)

- [x] User registration
- [x] User login
- [x] Secure password hashing
- [x] Authenticated API access
- [x] Delivery address management
- [x] Dietary preference management
- [x] Allergen management
- [x] Default budget management
- [x] Per-user data isolation (verified backend scope)
- [x] Evaluation token endpoint

Acceptance criteria:

- Valid credentials authenticate successfully.
- Invalid credentials are rejected.
- Unauthorized requests cannot access protected data.
- User A cannot access User B's cart or orders.
- Evaluation users are isolated from one another.

Phase 6 and 9 evidence: profile/address/evaluation-user isolation and owner-scoped cart isolation verified; Phase 10 additionally verifies owner-scoped confirmation and order access in local tests. Evaluation token issuance works locally and on the isolated PostgreSQL branch; MCP use and public accessibility remain pending.

### M2 — Commerce API (15 points)

- [x] Import official restaurant dataset
- [x] Import official dish dataset
- [x] Preserve original dataset identifiers
- [x] Restaurant search by city
- [x] Cuisine filtering
- [x] Dietary filtering
- [x] Price filtering
- [x] Rating filtering
- [x] Delivery ETA calculation
- [x] Menu retrieval
- [x] Cart creation and management
- [x] Quantity updates
- [x] Item removal
- [x] Order preview
- [x] Order placement
- [x] Order cancellation
- [x] Order tracking
- [ ] Closed restaurant validation
- [x] Order lifecycle simulation

Acceptance criteria:

- Search results use actual database records.
- Invalid restaurant and dish IDs are rejected.
- Closed restaurants cannot receive new orders.
- Cart totals are calculated on the server.
- Delivery ETA includes preparation and travel time.
- Orders follow valid lifecycle transitions.
- Invalid transitions are rejected.

Phase 7–8 evidence: authenticated restaurant search, details and menu REST endpoints use the official catalog with typed filtering, bounded pagination, availability metadata and delivery estimates. Guardian filters based on authenticated preferences; SmartRank orders eligible results and provides factual explanations. ETA is modeled, not a live traffic guarantee. Search can exclude closed restaurants, but the order-time closed-restaurant acceptance criterion remains incomplete. Phase 9 implements persistent authenticated cart creation, edits, removal, server-authoritative merchandise totals and revalidation. Phase 10 local tests verify price, safety, approval, lifecycle and owner isolation; isolated PostgreSQL checkout concurrency passes. Closed restaurant validation is enforced through cart revalidation; dedicated order-time closure coverage remains a follow-up.

### M3 — Authenticated MCP Server (20 points)

Endpoint:

/mcp

Transport:

Streamable HTTP

Required tools (all eight implemented in Phase 11 source; boxes remain open until integration verification):

- [ ] search_restaurants
- [ ] get_menu
- [ ] add_to_cart
- [ ] view_cart
- [ ] preview_order
- [ ] place_order
- [ ] track_order
- [ ] cancel_order

Required evaluation endpoint:

POST /api/eval/token

Example request:

{
  "diet": "veg",
  "allergens": ["peanut"],
  "city": "Bengaluru",
  "budget": 500
}

Required response:

{
  "token": "<valid bearer token>"
}

Acceptance criteria:

- A real MCP client can connect.
- Tools are discoverable through MCP.
- Every required tool has a typed schema.
- Invalid bearer tokens are rejected.
- Valid evaluation tokens authorize isolated users.
- MCP and REST reuse the same commerce services.
- Tool errors are structured and actionable.
- No tool bypasses backend safety checks.

### M4 — Genie Conversational Agent (20 points)

- [ ] Natural language restaurant discovery
- [ ] Natural language meal selection
- [ ] Multi-turn context
- [ ] Cart modifications
- [ ] Quantity changes
- [ ] Clarification when necessary
- [ ] Order preview
- [ ] Explicit user confirmation
- [ ] Order placement through MCP
- [ ] Order tracking
- [ ] Streaming chat interface
- [ ] Live cart synchronization

Acceptance criteria:

- The agent uses actual MCP tool results.
- Follow-up requests retain relevant context.
- Ambiguous requests trigger focused clarification.
- Clear requests avoid unnecessary questions.
- Cart modifications appear in the interface.
- Orders are not placed without valid confirmation.
- The agent does not invent prices or availability.

### M5 — Safety and Guardrails (15 points)

- [ ] Vegetarian dietary validation
- [ ] Jain dietary validation
- [ ] Eggetarian dietary validation
- [ ] Nonvegetarian dietary compatibility
- [ ] Declared allergen validation
- [ ] Backend-enforced safety checks
- [ ] Additional confirmation above INR 2000
- [ ] Prompt injection protection
- [ ] Confirmation expiry
- [ ] Confirmation single-use enforcement
- [ ] Cart-change confirmation invalidation

Acceptance criteria:

- Incompatible dietary items are rejected.
- Items containing declared allergens are rejected.
- Safety checks run independently of the LLM.
- Malicious restaurant descriptions cannot alter policy.
- Expired confirmation IDs are rejected.
- Reused confirmation IDs are rejected.
- Confirmation IDs cannot authorize another user's cart.
- Cart changes invalidate previous confirmations.
- Orders above INR 2000 require additional confirmation.

Phase 7–8 partial evidence (discovery scope only):

- [x] Vegetarian, Jain, eggetarian and nonvegetarian compatibility in protected discovery.
- [x] Declared allergen exclusions enforced independently of the LLM.
- [x] Stored dietary/allergen restrictions cannot be weakened by a discovery query.
- [x] Missing or unknown allergen metadata is not presented as an allergen guarantee.
- [x] Profile-aware menu and search isolation verified on PostgreSQL.

Phase 9 also verifies mandatory Guardian checks when adding or increasing items and whole-cart revalidation after profile/catalog changes. Phase 10 rechecks eligibility immediately before placement and verifies approved quote invalidation for changed data. The M5 checklist remains open for full agent/MCP enforcement. These tests do not certify real-world food safety or demonstrate prompt-injection resistance in an LLM workflow.

### M6 — Evaluation Framework (10 points)

- [ ] Minimum 25 end-to-end evaluation intents
- [ ] Target all 40 provided sample intents
- [ ] Task success measurement
- [ ] Dietary violation measurement
- [ ] Allergen violation measurement
- [ ] Average tool call measurement
- [ ] Latency measurement
- [ ] Model cost measurement or labeled estimation
- [ ] Reproducible evaluation commands
- [ ] Evaluation report in README
- [ ] Failure analysis and regression tests

Acceptance criteria:

- Evaluations execute actual application workflows.
- Results are generated from real executions.
- Expected outcomes are defined before evaluation.
- Failed cases are retained and documented.
- Evaluation failures are not silently excluded.
- No fabricated performance metrics are published.

## 3. Engineering Quality (10 points)

- [x] Modular architecture
- [x] Clear repository structure
- [x] Typed API contracts
- [x] Database migrations
- [x] Dependency version management
- [x] Automated backend tests
- [ ] Frontend integration tests
- [ ] Continuous integration
- [x] Secure environment configuration
- [ ] Reproducible setup documentation
- [ ] Public deployment
- [x] Structured logging
- [x] Error handling

## 4. Competitive Differentiators

### Genie Guardian

Deterministic dietary and allergen enforcement. Discovery, cart and order transaction enforcement verified within backend test scope; agent/MCP enforcement pending.

### Genie SmartRank

Implemented deterministic adaptive restaurant and dish ranking with quality, affordability and speed components, hard-constraint-first ordering and factual score explanations.

### Genie Optimizer

Constrained meal selection using actual menu data,
budget, delivery ETA, and user preferences.

### Genie Proof

Explainable recommendation decisions and safety checks. SmartRank score explanations are implemented; complete agent and order evidence remains planned.

### Genie Consent

Cart-bound, expiring, single-use transaction confirmation.

### Genie Firewall

Protection against instructions embedded in untrusted
restaurant and menu descriptions.

### Genie Benchmark

Transparent evaluation metrics and regression reporting.

## 5. Good-to-Have Features

- [ ] Streaming tool execution trace
- [ ] Past-order preference memory
- [ ] Real-time order tracking using SSE

## 6. Bonus Features

Implement after mandatory requirements are verified.

- [ ] Voice interaction
- [ ] Hinglish conversation
- [ ] Group meal optimization
- [ ] Time-aware recommendations
- [ ] Weather-aware recommendations

## 7. Internal Quality Targets

These are targets, not achieved results.

- Required MCP tools: 8 out of 8
- Evaluation coverage: all 40 supplied intents
- Dietary violations: zero in tests
- Allergen violations: zero in tests
- Unauthorized orders: zero in tests
- Cross-user data leakage: zero in tests
- Prompt injection bypasses: zero in tests
- Critical security regressions: zero in tests
- Latency: measured and optimized
- Model cost: measured and optimized

## 8. Development Priority

P0 — Mandatory competition requirements
P1 — Security, correctness, and reliability
P2 — Competitive differentiators
P3 — User experience improvements
P4 — Bonus features

Do not prioritize visual polish or bonus functionality
over broken mandatory requirements.

## 9. Submission Checklist

- [ ] Public GitHub repository
- [ ] Working deployed application
- [ ] Accessible authenticated MCP endpoint
- [ ] Working evaluation token endpoint
- [ ] Complete README
- [ ] Architecture documentation
- [x] Environment configuration example
- [ ] Automated evaluation results
- [ ] Reproducible installation instructions
- [ ] Competition walkthrough demonstration
- [ ] Explanation of confirmation enforcement
- [ ] Demonstration of ask-versus-act behavior
- [ ] Demonstration of evaluation failure and improvement

## 10. Requirements Governance

The official competition brief is the source of truth.

This document combines competition requirements with
proposed internal engineering acceptance criteria.

Any discrepancy must be resolved against the official
brief before implementation.

Mark a requirement complete only after implementation
and verification.

Do not remove requirements without documenting why.


## 11. Verified delivery checkpoint — Phases 7 and 8

- Phase 7 local test suite: 996 passed, 94 skipped; 48 SmartRank integration tests included. Separate Guardian live PostgreSQL suite: 15 passed.
- Read-only SmartRank live verification: 6/6 supported cities; strategy-dependent restaurant ordering and sampled menu ordering observed in 6/6. Catalog fingerprint unchanged.
- Phase 8 local suite before adding the final live catalog API file: 1045 passed, 94 skipped, including 49 local catalog API tests.
- Phase 8 separate live catalog API verification: 17/17 passed, with synthetic user records cleaned up and the catalog preserved.
- OpenAPI and Swagger documentation loaded successfully with testing configuration and no initialized database manager. Ruff lint and format checks passed.
- No end-to-end agent/MCP evaluation metrics have been collected. Passing backend tests do not establish an official competition score.
- Phase 9 subsequently implemented persistent carts and transactionally safe cart modifications. See the following checkpoint.


## 12. Verified delivery checkpoint — Phase 9

- Cart persistence, authenticated REST mutations and merchandise revalidation
  are implemented. Server price/quantity calculations, owner isolation,
  version conflicts, profile/allergen/availability checks, failed transactions
  and concurrent edits have test coverage on isolated PostgreSQL.
- 1,266 local backend tests passed (147 opt-in skips, one existing dependency
  warning). All 88 combined isolated integration tests passed, including the
  dedicated 14 cart concurrency cases. Counts from overlapping suites are
  not additive.
- Main cart schema migration was explicitly approved, committed and separately
  verified at `b7e4f2a19c60`. All 6,261 catalog records and existing
  authentication state were preserved; no schema drift. The pre-migration
  recovery branch has the expected parent revision and catalog counts.
- Main application database connectivity was verified by a ping. No successful
  main authenticated cart write is claimed.
- Cart merchandise revalidation cannot place or confirm an order.

## 13. Verified delivery checkpoint — Phase 10

- Order models, preview, direct explicit consent, high-value additional
  approval, replay-resistant placement, history, tracking and cancellation
  are implemented and verified in backend tests.
- 99 focused tests and 1,366 local regression passes (149 opt-in skips,
  one known dependency warning); counts overlap.
- All 90 combined isolated PostgreSQL cases passed, including concurrent
  idempotent checkout and rejection of confirmation replay with distinct keys.
- Main and isolated databases verified at c8f5a3d20b71, 16 public tables,
  no schema drift, unchanged 6,261 catalog records and no synthetic records.
- Main Uvicorn application startup observed; main HTTP smoke and final Git
  commit are separate checks.
- MCP, agent/frontend workflows, full safety acceptance including malicious
  descriptions, official evaluation and public deployment remain outstanding.
  Tests are backend evidence, not competition scores.

See [final check](docs/PHASE10_FINAL_CHECK.md).

## 14. Phase 11 implementation checkpoint

- Official MCP SDK Streamable HTTP, explicit bearer authentication and
  typed input/output contracts for all eight required tool names supplied.
- Shared backend discovery, food restrictions, cart versioning and order
  workflows; consent cannot be issued by a tool.
- Seven standalone transport tests passed, including official MCP client
  interoperability on actual loopback HTTP with synthetic identities.
- Local ORM/JWT and live PostgreSQL verification cases supplied, pending
  execution in the developer's full environment.
- No OAuth discovery, public endpoint, natural-language agent or end-to-end
  competition evaluation is claimed. No official milestone score is claimed.

See [Phase 11 verification](docs/PHASE11_FINAL_CHECK.md).

## Phases 12–14 candidate acceptance

- Verify authenticated model tool traces and model write isolation.
- Verify responsive chat, preferences, real cart, exact quote approval and
  simulated tracking in the Next.js client.
- Validate actual sample intent traces on the isolated test database.
- Measure returned menu rows and observed dietary/allergen violations without
  treating stream completion as task success.
- Full backend, browser, real model and PostgreSQL evidence remains required.
  See [consolidated verification](docs/GENIE_FINAL_CHECK.md).


## Final release candidate checkpoint

The developer verified 1,404 local backend passes (151 opt-in skips), all
92 isolated PostgreSQL integration passes, the Next.js production build and
the original browser login smoke. The latest focused AI recovery suite passed
29 tests and 53 subtests. Main and isolated order schema verification passed.
The current live evaluation has seven complete streams out of 40 requested;
three deferred failures and 30 not attempted. Actual intent-success and cost
are not yet measured. Deployment/public HTTPS, final Git publication,
new browser contract tests and CI execution remain release gates.

See [final release guide](docs/RELEASE_GUIDE.md) for current procedures.
