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
- [ ] Per-user data isolation
- [x] Evaluation token endpoint

Acceptance criteria:

- Valid credentials authenticate successfully.
- Invalid credentials are rejected.
- Unauthorized requests cannot access protected data.
- User A cannot access User B's cart or orders.
- Evaluation users are isolated from one another.

Phase 6 evidence: profile/address/evaluation-user isolation verified; cart/order isolation remains pending. Evaluation token issuance works locally and on the isolated PostgreSQL branch; MCP use and public accessibility remain pending.

### M2 — Commerce API (15 points)

- [x] Import official restaurant dataset
- [x] Import official dish dataset
- [x] Preserve original dataset identifiers
- [ ] Restaurant search by city
- [ ] Cuisine filtering
- [ ] Dietary filtering
- [ ] Price filtering
- [ ] Rating filtering
- [ ] Delivery ETA calculation
- [ ] Menu retrieval
- [ ] Cart creation and management
- [ ] Quantity updates
- [ ] Item removal
- [ ] Order preview
- [ ] Order placement
- [ ] Order cancellation
- [ ] Order tracking
- [ ] Closed restaurant validation
- [ ] Order lifecycle simulation

Acceptance criteria:

- Search results use actual database records.
- Invalid restaurant and dish IDs are rejected.
- Closed restaurants cannot receive new orders.
- Cart totals are calculated on the server.
- Delivery ETA includes preparation and travel time.
- Orders follow valid lifecycle transitions.
- Invalid transitions are rejected.

### M3 — Authenticated MCP Server (20 points)

Endpoint:

/mcp

Transport:

Streamable HTTP

Required tools:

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

Deterministic dietary and allergen enforcement.

### Genie Optimizer

Constrained meal selection using actual menu data,
budget, delivery ETA, and user preferences.

### Genie Proof

Explainable recommendation decisions and safety checks.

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
