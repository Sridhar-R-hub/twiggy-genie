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

Phase 6 verified Argon2id, JWT signature/expiry/issuer/audience checks, inactive-user rejection, profile and address ownership, isolated evaluation accounts, transactional profile updates and default-address uniqueness. Cross-user cart/order checks remain pending. Local environment files are Git-ignored; this is not a comprehensive repository secret audit. Public endpoint rate limiting, least-privilege deployment roles, request limits and HTTPS deployment remain pending. The evaluation token is an ordinary user access token, not an administrative token. No MCP authorization or food safety enforcement is claimed yet.

Controls must not be described as implemented or
verified until the corresponding code and tests exist.

The official competition brief remains the source
of truth for mandatory requirements.
