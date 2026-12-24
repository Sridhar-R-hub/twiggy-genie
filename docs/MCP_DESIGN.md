# Phase 11 — Authenticated MCP gateway

## Scope

The gateway exposes the existing commerce engine at `POST /mcp` using the
official MCP Python SDK, stateless Streamable HTTP with JSON responses.
The Phase 10 database revision `c8f5a3d20b71` is unchanged. No DDL or
catalog ingestion is required. Orders are simulated, not real purchases.

## Interface

| Tool | Inputs (see authoritative tools/list JSON Schema) | Effect |
|---|---|---|
| search_restaurants | Optional city, owned address_id, query, cuisine, food/rating/price/ETA filters, sort/ranking, pagination | Protected restaurant discovery |
| get_menu | restaurant_id and optional owned address_id, city, query, food/price/ETA filters, sort/ranking, pagination | Protected menu |
| add_to_cart | expected (cart_id, version), dish_id, quantity | Versioned cart mutation |
| view_cart | Empty object | Current cart and revision; no creation |
| preview_order | expected; optional max_total_paise | Create expiring unapproved quote |
| place_order | confirmation_id, quote_hash, total_paise, idempotency_key | Place already-approved simulated order |
| track_order | order_id | Read order/events; may advance simulation |
| cancel_order | order_id | Cancel if state permits |

Tool bodies use strict allowlists for fields. Prices and budgets are integer
INR paise (30000 paise = INR 300). IDs must come from actual tool output.
Guardian is mandatory during discovery, cart edits and order revalidation.
Allergen metadata is a catalog declaration, not a cross-contamination promise.

## Normal flow

1. Connect and initialize with a valid bearer access token, then list tools.
2. Search restaurants and menu using customer constraints.
3. Read the cart revision using view_cart. No cart is represented by
   `{"cart_id":null,"version":0}`. Use that exact revision for add_to_cart,
   not an invented cart ID or a guessed version. If a conflict occurs,
   reread and confirm intent before retrying.
4. Preview the current cart with the exact revision and optional hard total
   budget. Display all items, fees, total and quote expiry.
5. The customer reviews the quote on a trusted direct UI. The REST endpoint
   `POST /api/orders/approve` requires exact quote identity/hash/amount,
   explicit confirmation and direct password reauthentication for real accounts.
   High-value orders require a separate additional approval. No MCP tool
   accepts a password or approves an order. A model saying "confirmed" does
   not authorize checkout. Synthetic evaluation acknowledgement is separately
   gated and disabled by default.
6. Call place_order with the exact approved quote fields and a stable retry
   key. If retrying the same transaction, reuse the key and fields; a changed
   quote requires new review. Guardian, price, ownership, version and expiry
   are checked again.
7. Track or cancel the returned order only as requested by the customer.

Example tool arguments for a budget discovery:
```json
{"city":"Bengaluru","diet":"veg","exclude_allergens":["peanut"],"max_price_paise":30000,"max_eta_minutes":30,"limit":10}
```
Those are discovery constraints, not a guarantee of the final total;
use max_total_paise in the checkout preview for the whole order budget.

Successful structuredContent contains `{"ok":true,"data":...}`. Tool failures
use `isError:true` and e.g. `{"ok":false,"error":{"code":"validation_error",
"message":"Tool arguments are invalid. Check the advertised schema."}}`.
The JSON text content mirrors the structured result. Authentication,
host/origin or transport failures use HTTP errors before dispatch.
MCP success responses include an allowlisted, privacy-reduced destination
(city, location source, evaluation flag) rather than the exact street
address, address label or ID.

## Configuration

Defaults permit loopback MCP requests:

```dotenv
MCP_ENABLED=true
MCP_SERVER_URL=http://127.0.0.1:8000/mcp
MCP_ALLOWED_HOSTS=["127.0.0.1:8000","localhost:8000"]
MCP_ALLOWED_ORIGINS=["http://localhost:3000","http://127.0.0.1:3000"]
```

Set exact host/port and allowed browser origins for the actual deployment;
browser origins must also be permitted in CORS_ORIGINS. No wildcard host
trust. Forwarded host headers and URL credentials are not accepted as
authentication. Native clients without an Origin header can connect with
a valid token and approved Host. Send the token in Authorization on every
request. Transport allows POST and does not create a durable MCP session;
GET stream and DELETE session management are unsupported. The SDK handles
protocol initialization and tool calls; request JSON is capped at 64 KiB
with a 15-second body-read deadline. Sensitive responses are not cacheable.
MCP_ENABLED=false disables the endpoint.

This package is not a public OAuth authorization server. Deploy behind
HTTPS with explicit proxy configuration, restricted CORS, request/abuse
limits and sanitized ingress logs before external exposure. The existing
MCP_MAX_TOOL_CALLS is reserved for future orchestration, not a transport
rate limit. REST remains available and is not rewritten as an MCP route.

## Verification evidence

Seven tests passed using the official SDK in the authoring environment:
these cover transport, mock principal isolation and real loopback SDK
interoperability; they are not database integration evidence. The package
includes real local JWT/ORM and guarded PostgreSQL test files. Run
[the final checklist](PHASE11_FINAL_CHECK.md) on the existing project.
No new migration or database write was performed in the authoring environment.
