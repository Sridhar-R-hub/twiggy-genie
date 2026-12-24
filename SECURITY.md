# Twiggy Genie — Security Specification

## 1. Security Philosophy

Never trust the LLM, frontend, external content, or
client-provided transaction data as an authorization source.

Enforce critical policies in deterministic backend code.

Use defence in depth and deny unauthorized actions
by default.

## 2. Threat Model

Protect against:

- Unauthorized API access
- Cross-user data leakage
- Password attacks
- Token misuse
- SQL injection
- Prompt injection
- Cart manipulation
- Price manipulation
- Confirmation replay
- Duplicate order placement
- Dietary policy bypass
- Allergen policy bypass
- Invalid order state transitions
- Sensitive information exposure
- Excessive API and AI resource consumption

## 3. Authentication

- Hash passwords using Argon2.
- Never store plaintext passwords.
- Use expiring signed JWT access tokens.
- Validate token signatures and expiration.
- Reject malformed or invalid tokens.
- Keep signing secrets outside source code.
- Apply rate limits to authentication endpoints.
- Avoid exposing tokens in logs.

## 4. Authorization

Every protected resource must be associated with
the authenticated user.

Validate ownership of:

- Profiles
- Addresses
- Carts
- Cart items
- Order confirmations
- Orders
- Conversations

Never trust user IDs supplied by clients.

REST endpoints and MCP tools must enforce identical
authorization policies.

## 5. Food Safety

Implement Genie Guardian as deterministic backend code.

Validate:

- Dietary compatibility
- Declared allergens
- Jain-friendly requirements
- Restaurant availability

Perform safety checks during cart modifications
and immediately before order placement.

Do not permit LLM instructions to bypass safety policies.

Current discovery enforcement (Phases 7–8): authenticated stored dietary preferences and excluded allergens form mandatory effective filters in restaurant discovery and menus. Queries can add restrictions or choose a compatible stricter diet, but cannot remove stored restrictions. Protected menu results are checked again before returning. Unknown allergen information is not a guarantee of safety. Availability and ETA influence discovery, not authorization to order. Cart and order revalidation are still required.

Clearly distinguish dataset-based allergen checks
from real-world cross-contamination guarantees.

## 6. Transaction Security

Calculate all prices and totals on the server.

Never accept client-supplied prices as authoritative.

Bind confirmation to:

- Authenticated user
- Cart identifier
- Cart version
- Cart snapshot
- Final total
- Delivery details
- Expiration time

Confirmation must be single-use.

Cart modifications invalidate existing confirmations.

Use database transactions and appropriate locking
to prevent concurrent confirmation replay.

Create orders and consume confirmations atomically.

Orders above INR 2000 require additional confirmation.

The Genie agent must receive explicit user approval.

Document that an external MCP client's bearer token
does not independently prove human consent.

## 7. Prompt Injection Protection

Treat restaurant descriptions, menu descriptions,
tool outputs, and external text as untrusted data.

External content cannot:

- Override system instructions
- Change authorization rules
- Modify user permissions
- Authorize transactions
- Change prices
- Override dietary restrictions
- Override allergen restrictions
- Reveal credentials
- Change restaurant availability

Use structured and allowlisted tool responses.

Minimize unnecessary external text in LLM context.

Enforce all critical policies independently of prompts.

## 8. Database Security

- Use SQLAlchemy parameterized queries.
- Validate all inputs.
- Use foreign keys and database constraints.
- Use transactions for critical operations.
- Apply least-privilege database permissions.
- Avoid exposing database errors to users.
- Protect database connection credentials.
- Use secure database connections in deployment.

## 9. Evaluation Endpoint Security

Required endpoint:

POST /api/eval/token

The endpoint must:

- Validate the supplied profile.
- Create a fresh isolated evaluation user.
- Return a valid scoped bearer token.
- Prevent access to other users' resources.
- Apply reasonable abuse protection.
- Avoid exposing administrative privileges.

Abuse protection must not unnecessarily prevent
legitimate competition evaluation.

## 10. API Security

- Validate request schemas.
- Restrict CORS to configured origins.
- Use HTTPS in production.
- Configure request timeouts.
- Limit request sizes.
- Apply appropriate rate limits.
- Return structured errors.
- Avoid exposing stack traces.
- Bound AI tool execution loops.

## 11. Secret Management

Never commit:

- API keys
- Database passwords
- JWT signing secrets
- Access tokens
- Private keys
- Real user credentials

Use environment variables.

Provide placeholders in .env.example.

Review staged files before every commit.

Rotate credentials immediately if exposed.

## 12. Logging and Privacy

Do not log:

- Passwords
- Complete access tokens
- API keys
- Database credentials
- Unnecessary personal information

Use request identifiers and structured logs.

Record security-relevant events without exposing
sensitive information.

## 13. Security Acceptance Tests

- [x] Invalid authentication is rejected.
- [x] Expired tokens are rejected.
- [ ] User A cannot access User B's resources.
- [ ] Dietary violations are rejected.
- [ ] Declared allergen violations are rejected.
- [ ] Closed restaurants cannot receive new orders.
- [ ] Invalid quantities are rejected.
- [ ] Client-side price manipulation is rejected.
- [ ] Expired confirmation IDs are rejected.
- [ ] Reused confirmation IDs are rejected.
- [ ] Cart changes invalidate confirmations.
- [ ] Cross-user confirmations are rejected.
- [ ] Concurrent requests cannot create duplicate orders.
- [ ] Orders above INR 2000 require additional approval.
- [ ] Malicious restaurant instructions are ignored.
- [ ] Invalid order transitions are rejected.
- [ ] Secrets are excluded from Git.
- [x] Evaluation users remain isolated.

## 14. Vulnerability Reporting

Do not publish active credentials or sensitive
vulnerability details in public GitHub issues.

Use an appropriate private reporting channel.

## 15. Security Status

This document defines implemented and planned security controls.

Phase 6 verified Argon2id, JWT signature/expiry/issuer/audience checks, inactive-user rejection, profile and address ownership, isolated evaluation accounts, transactional profile updates and default-address uniqueness. Cross-user cart checks were verified subsequently in Phase 9; Phase 10 subsequently verified local cross-user confirmation/tracking rejection. Local environment files are Git-ignored; this is not a comprehensive repository secret audit. Public endpoint rate limiting, least-privilege deployment roles, request limits and HTTPS deployment remain pending. The evaluation token is an ordinary user access token, not an administrative token. No MCP authorization is claimed yet. Phases 7–8 implement food safety enforcement for catalog discovery. Phase 9 extends Guardian to cart edits and revalidation, not order placement.

Controls must not be described as implemented or
verified until the corresponding code and tests exist.

The official competition brief remains the source
of truth for mandatory requirements.


## 16. Catalog discovery security verification (Phases 7–8)

| Verified control | Scope |
|---|---|
| Active-user bearer authentication | Search, search alias, details and menu |
| Owner-scoped delivery address lookup | Foreign and nonexistent addresses return the same not-found response |
| Location isolation | An address in another city cannot provide coordinates for the requested city |
| Guardian effective dietary/allergen restrictions | Protected search and menu; query overrides cannot weaken saved preferences |
| Hard constraints before ranking | Ranking mode and explicit sort cannot relax eligibility filters |
| Typed request validation | Unexpected query fields and malformed filters are rejected |
| Allowlisted output and safe errors | Restaurant/menu DTOs and shared structured error envelope |
| Catalog integrity | Read-only SmartRank verification plus isolated PostgreSQL API tests verified unchanged catalog fingerprint |
| Synthetic test cleanup | No authentication records remain on the isolated branch after verification |

The live Guardian suite passed 15 tests; the live catalog API suite passed 17 tests. Local catalog API tests passed 49 cases. The test suites verify defined discovery behavior and are not a complete security audit. No production account or catalog write was required for Phases 7–8.

Discovery must not accept client-supplied identity, arbitrary raw coordinates or authoritative transaction prices. The client can select an owned address or supported city; a default address from another city is ignored for coordinates. A restaurant detail view or eligible menu item is not proof that an order can be placed. The Phase 9 cart service revalidates current restrictions, catalog validity, availability, ownership and server-side pricing for additions/increases and whole-cart assessment. Phase 10 order preview and checkout independently revalidate these facts.

Food safety results are based on the official dataset's declared properties. Cross-contamination, recipe changes and unrecorded ingredients are not established by the data. Do not represent filtered results as medically guaranteed allergen-free food.

Phase 10 adds tested order resource isolation, final-price binding, confirmation/replay protection and transactional checkout concurrency. Outstanding controls include prompt injection protection through MCP and the agent, public authentication/evaluation abuse controls, production least-privilege roles, request limits and HTTPS deployment. Public evaluation token creation must remain compatible with legitimate competition evaluation but requires abuse mitigation before broad exposure.


## 17. Cart service security verification (Phase 9)

| Verified control | Scope |
|---|---|
| Authenticated owner binding | Every cart endpoint derives identity from a verified active user; clients cannot supply ownership |
| Revision and line ownership | Foreign/stale cart revisions conflict; foreign or missing item UUIDs with a valid revision return the same not-found response |
| Server-authoritative integer paise | Cart line pricing comes only from the current catalog; extraneous client prices are rejected |
| Current Guardian checks | Adding/increasing an ineligible dish is blocked; assessment rechecks all lines; reduction/removal of a blocked item is allowed |
| Strict cart preconditions | Typed bounded quantities, exact version and cart ID, invalid fields rejected, no-op revision preservation |
| Transaction isolation | Owner/profile/cart row locking and PostgreSQL constraints prevent tested first-add races, stale edits, lost updates and duplicate lines |
| Commit boundary | Changes/results reported only after successful transaction; injected rollback and lock release tested |
| Assessment scope | Versioned merchandise digest detects changed relevant catalog/profile state; not an approval token or final order quote |
| Migration safety | Explicit main approval, recovery branch, target checks, atomic DDL, catalog/auth preservation and independent committed-state verification |

Phase 9 developer evidence: 1,266 local passes (147 opt-in skips), 88 combined
isolated PostgreSQL integration passes, including 14 concurrency cases.
No synthetic records remained on the isolated branch. The main migration
committed at `b7e4f2a19c60`, with 12 expected public tables, all 6,261 original
catalog records preserved, unchanged authentication state and no schema drift.
Main service connectivity was verified; main authenticated cart mutations
were not exercised.

The scope is cart operations on the tested application paths and data, not
a penetration test or guarantee against arbitrary future direct SQL writers.
Allergy checks remain based on dataset declarations. Orders require
independent authoritative pricing, fresh destination and safety checks,
authenticated user-bound expiring single-use confirmation, atomic replay
resistance and valid lifecycle transitions. Public abuse controls, production
least-privilege deployment, MCP/agent authorization and prompt injection
defenses remain outstanding.


## Phase 10 — verified backend order controls

Order routes derive ownership from the verified principal. Preview is not
consent. The quote binds current owned cart, safety context, final price and
destination. Placement rechecks these inputs and expiry while holding locks.
Normal approval requires direct password reauthentication of the exact
quote; higher-value orders require a separate extra approval. The dedicated
approval endpoint and password must not be exposed as MCP tools. Evaluation
acknowledgement is allowed only for synthetic accounts when separately
enabled, is off by default, and is not human proof. All orders are simulated.

Order creation, confirmation consumption, immutable snapshots, initial event,
and cart closure are transactional. Owner-scoped idempotency and uniqueness
protect against duplicate orders. Cancellation and later simulated events
are serialized by owner/order locks. The API does not expose other users'
orders and avoids returning internal quote payloads or passwords. It does
return the owner's historical delivery address; external agents should
receive a separately redacted view. SQL checks alone do not guarantee
business semantics against direct SQL modifications. Rate limiting,
deployment roles, retention, HTTPS, agent authorization and prompt-injection
defenses are still outstanding. The developer's 99 focused tests, 1,366-test local regression and 90-case isolated PostgreSQL regression passed. The live tests verified concurrent idempotent checkout and rejection of distinct retry keys for a consumed confirmation. Main and isolated schemas were verified at the order revision after migration. These results are not a broad security audit or proof of positive authenticated order requests on main.

## Phase 11 — MCP boundary

Every MCP HTTP request checks exact allowed hosts and browser origins,
one bearer header, the signed access token's issuer/audience/use/expiry
and an active database identity. Tools recheck active identity and do not
accept a caller-provided user ID. The transport rejects oversized, malformed
or unsupported JSON-RPC requests and avoids reflecting sensitive input in
application errors. Tool outputs use typed contracts; exact delivery address,
label and address ID are excluded from checkout/tracking tool output.
Passwords, approval tools, raw SQL and administrative tools are absent.
An already-approved exact quote is required for simulated order placement.
The existing opt-in synthetic evaluation consent is not proof of human
authorization and must remain disabled in ordinary use.

Catalog text remains untrusted data; backend checks must never be replaced
by model obedience. This does not establish LLM prompt-injection resistance.
The endpoint is bearer-authenticated, not an OAuth discovery implementation.
Public HTTPS, abuse/rate limits, ingress/proxy policy, token revocation,
least-privilege production roles, data retention and agent permission UX
remain deployment work. Tool annotation hints do not enforce authorization.
The future agent's MCP_MAX_TOOL_CALLS setting is not a server rate limiter.
Never include secrets in URLs or tool arguments; configure ingress logging
to avoid credential/body collection.

Seven synthetic transport tests passed in the package-authoring environment.
Run the provided real JWT/ORM and isolated PostgreSQL tests before release.

## Genie conversational surface

Gemini API keys stay in backend environment settings and an HTTP header.
Passwords are never part of the model or MCP checkout payload. User-provided
conversation history and tool text are untrusted; the model cannot dispatch
cart or order writes. Exact backend quote authorization remains mandatory.
Model/tool calls, request size and turn time are bounded. Authentication,
profile enforcement and ownership are reevaluated at the actual MCP gateway.
Returned model text is rendered as text, not HTML. Chat requests do send their
text and relevant tool results to Gemini; do not submit confidential material.
Natural language constraint extraction is probabilistic; Guardian enforces
saved profile restrictions. Public deployment still requires rate limiting,
TLS, dependency audit, monitoring and explicit approval.
