# Bounded public competition demo

## Purpose and limits

This patch is intended for the existing free, single-worker demo service. It
adds admission control before body parsing and before outbound Gemini requests.
It does not change the database schema, authentication rules, safety policies,
order consent, MCP tool contracts, or local evaluation workflow. It is not a
claim of unrestricted production security or an SLA.

With `APP_ENV=production`, all clients share the following rolling limits in
one process:

| Request group | Accepted requests | Concurrent requests |
| --- | --- | --- |
| All non-liveness HTTP | 180/min | 16 |
| Password auth, signup, eval issuance, order approval (combined) | 20/min | 2 |
| Signup (additional) | 5/min, 40/day | Shared auth cap |
| Eval issuance (additional, when enabled) | 5/min, 50/day | Shared auth cap |
| Genie chat | 4/min, 24/hour, 48/day | 2 |
| Genie action | 30/min | Shared global cap |
| MCP (including in-app Genie MCP calls) | 120/min | 6 |
| Outbound Gemini attempts | 10/min, 60/day (configurable) | Shared chat cap |

All applicable limits must pass; a denied request does not reach the business
handler. 429 responses include Retry-After. Failed provider attempts consume
model budget, no automatic retry is added. Gemini budget exhaustion is a safe
terminal NDJSON error, never a fake successful recommendation. Request bodies
are limited to 256 KiB generally, 16 KiB for password/issuance/approval routes,
and 64 KiB for MCP, with a 10 second body-read deadline. Chunked bodies are
checked independently of declared Content-Length. A streaming response holds
its slot until it finishes or disconnects, without buffering the output.
CORS wraps the guard, so allowed browsers can read rate and body errors.
Cheap GET /health stays available even when the app is busy; /ready checks
PostgreSQL and participates in the global API limit.

No client-supplied X-Forwarded-For or token string is trusted for quota
identity. Limits are process-local, shared, not per-user; one client can consume
shared capacity. They reset when a worker restarts, and do not protect the cloud
proxy from network-layer flooding or cap spend across other services using the
same key. Keep a single worker. Check the Gemini project's actual request quota
and billing settings before enabling its key. Use a dedicated demo key if
possible and keep provider-side quota/usage controls and monitoring; do not
assume billing alerts are hard caps. For a larger launch, use persistent shared
per-account rate limits and absolute provider-side spend controls, signup abuse
prevention, network ingress limits, monitoring, dependency/security review,
and operational support. Competition dataset redistribution must be permitted.

## Activate the existing demo

1. Apply this patch at repository root, run Ruff and tests, inspect the changes,
   commit only the listed files and push. Wait for GitHub CI and the Render
   deployment of the new commit to succeed. Keep JWT and Gemini key unset
   until the new code is live. /ready should still report database connected.
2. Render service environment: keep the existing DATABASE_URL for the restricted
   twiggy_app login on deployment-demo, exact frontend CORS/MCP origin and
   exact backend MCP host. Do not connect the main or automated-test branch.
   Set APP_ENV=production, APP_DEBUG=false, WEB_CONCURRENCY=1 and
   MCP_ENABLED=true. Add JWT_SECRET_KEY as a fresh random value (at least 32
   bytes; use `python -c "import secrets; print(secrets.token_urlsafe(48))"`
   locally), and GEMINI_API_KEY privately through Render, only if the provider
   quota and billing configuration are acceptable. GEMINI_MODEL is
   gemini-3.5-flash-lite (previously observed working),
   GENIE_TURN_TIMEOUT_SECONDS=180. Set PUBLIC_MODEL_CALLS_PER_MINUTE=10 and
   PUBLIC_MODEL_CALLS_PER_DAY=60, or lower if needed to fit provider quota.
   Ensure EVALUATION_ENDPOINT_ENABLED=false, EVALUATION_ORDER_CONSENT_ENABLED=false,
   ORDER_SIMULATION_ENABLED=true. Save and deploy once. Never put these secrets
   in the frontend or repository. This deployment uses simulated orders only.
3. Verify /health, /ready, exact frontend origin, then create a throwaway demo
   account and test signup/login/profile, fictional delivery address, chat,
   real tool trace, cart, approval, simulated order, and tracking. Do not enter
   real addresses or other confidential material in the demo. Treat provider
   quota failures or order/database permission errors as failures to investigate.
   Test rejected unsafe allergy/diet items, invalid tokens, foreign-resource
   denial and approval/replay protection separately. Existing automated tests
   cover core business rules; deployed end-to-end verification remains necessary.
4. If the official competition requires remote evaluation tokens, enable
   EVALUATION_ENDPOINT_ENABLED only in an explicitly controlled evaluation
   window or separate isolated deployment; the rate limit does not itself
   authorize evaluation checkout. Do not change evaluation order consent until
   the exact judging protocol and simulation-only consent policy are confirmed.
   Disable evaluation issuance when the window ends. Continue the 40-intent
   local evaluation on the dedicated automated test branch with the resume
   workflow; the public demo must not be used for empty-branch tests.

If a public deployment encounters budget exhaustion, abusive traffic or a
security issue, remove/disable the Gemini key and if needed JWT credentials
and MCP in Render, then redeploy. Do not delete customer/test data or rotate
unrelated credentials. No automatic production migrations are required.
