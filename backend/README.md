# Twiggy Commerce API

FastAPI backend backed by Supabase PostgreSQL. The API uses the existing schema plus the API-support migration. All money values are INR. Restaurant descriptions are intentionally omitted from API responses; catalogue text is untrusted data.

## Setup

1. Use Python 3.11 or newer and create/select a Supabase project. Set `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`, and a strong `SECRET_KEY` in `backend/.env` (copy `.env.example`; do not commit `.env`). The publishable key is used for server-side Auth calls; the secret key is used for privileged database operations and must remain server-only. Legacy `SUPABASE_KEY` and `SUPABASE_SERVICE_ROLE_KEY` names are also accepted. Enable anonymous sign-ins in Supabase Auth if the guest endpoint is needed.
2. Apply the versioned SQL files in `backend/migrations` in filename order using Supabase CLI or the Supabase SQL editor. The first migration creates the core schema and owner RLS policies; the second adds profile fields, app-token storage, status-history automation, and the service-role checkout RPC; the third adds catalogue verification flags; the fourth grants the server-only `service_role` the table privileges used by the backend; the fifth adds per-cart allergen acknowledgement and audited checkout consent for blank allergen data. The role must be selected with `SUPABASE_SERVICE_ROLE_KEY` or supplied as `SUPABASE_KEY`.
3. Run `python scripts/seed_catalog.py` to idempotently upsert the supplied catalogue. It keeps source IDs in `external_id`; internal primary keys remain UUIDs. Source `veg_type: "egg"` maps to `diet_type: "eggetarian"`; Jain/allergen values and explicit `*_verified` columns are read from `data/dishes.csv`. A blank allergen cell stays unverified. This is the requested source-presence policy, not an independent restaurant audit. Blank-allergen dishes require a clear user opt-in, a warning on the order preview, and final confirmation; known allergen conflicts and dietary/Jain violations still block checkout. The API uses current dish prices from PostgreSQL, not client-submitted values.
4. From the repository root, install `backend/requirements.txt` and run `python -m uvicorn backend.app.main:app --reload`. Run the test suite from the `backend` directory with `pytest`. Interactive OpenAPI docs are at `http://127.0.0.1:8000/docs`.

`AVERAGE_TRAVEL_SPEED_KMH` controls travel ETA (default 25 km/h); the calculation applies a 1.25 road-distance factor over Haversine distance. Without a saved delivery coordinate pair, ETA uses the city-center anchor. `SIMULATOR_INTERVAL_SECONDS` controls each status transition delay (default 15 seconds); set `SIMULATOR_ENABLED=false` to disable background progression.

Genie uses the OpenAI Responses API. Set `OPENAI_API_KEY`; configure `OPENAI_MODEL` (or the legacy `GENIE_OPENAI_MODEL`), `GENIE_MCP_URL` (default `http://127.0.0.1:8000/mcp`), and `GENIE_MAX_TOOL_CALLS` as needed. The MCP URL must point to this authenticated Twiggy server.

## REST contract

All commerce, profile, and account-specific endpoints require `Authorization: Bearer <token>`, except signup, login, guest start, evaluator-token issuance, and `/health`.

| Method and path | Purpose |
| --- | --- |
| `POST /api/auth/signup` | `{email,password,profile}` account creation |
| `POST /api/auth/login` | Email/password login |
| `POST /api/auth/guest` | Create an isolated Supabase anonymous session |
| `POST /api/auth/logout` | Revoke an app-issued token or sign out a Supabase token |
| `POST /api/auth/token` / `DELETE /api/auth/token` | Issue a one-hour personal bearer token / revoke personal tokens |
| `GET /api/profile` / `PUT /api/profile` | Read or replace diet, allergens, city, budget, delivery address and coordinates |
| `POST /api/eval/token` | Create a fresh evaluator profile and return a 24-hour bearer token |
| `GET /api/restaurants` | Filter open restaurants by city, cuisine, diet, dish price, rating, query and ETA |
| `GET /api/restaurants/{restaurant_id}/menu` | Read the profile-compatible available menu, with per-dish ETA |
| `GET /api/cart` / `POST /api/cart` / `DELETE /api/cart` | View, mutate or clear the user's single-kitchen active cart |
| `POST /api/orders/preview` | Create a five-minute, single-use confirmation and show exact current prices/address |
| `POST /api/orders` | Place from a valid preview; over ₹2,000 requires a second explicit confirmation |
| `POST /api/agent/chat` | Chat with Genie using the same authenticated MCP commerce tools |
| `POST /api/agent/chat/stream` | Stream a Genie response and tool traces over authenticated SSE |
| `GET /api/orders` / `GET /api/orders/{order_id}` | List or read only the caller's orders |
| `POST /api/orders/{order_id}/cancel` | Cancel only while status is `PLACED` or `ACCEPTED` |
| `GET /api/orders/{order_id}/events` | Stream owned order status history as server-sent events |

### Evaluator token JSON

`POST /api/eval/token` accepts the direct profile object (no wrapper):

```json
{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}
```

`diet`, `allergens`, and `city` are required; `budget` is optional and positive. The response contains `token`, `token_type: "bearer"`, and `expires_in: 86400`. Supported diet values are `veg`, `nonveg`, `jain`, and `eggetarian`; supported cities are the six supplied dataset cities plus the documented aliases.

### Cart mutation JSON

A standard add is `{"dish_id":"D0001","quantity":1}`. Use `mode: "set"` to set an exact quantity (or zero to remove); `mode: "swap"` also needs `replace_dish_id`. The API resolves dish IDs and prices from Supabase and rejects unavailable, closed-kitchen, cross-kitchen, diet-incompatible and allergen-conflicting additions.

### Checkout and order lifecycle

Preview the cart first, show the returned itemized total and address, and only then submit `{"confirmation_id":"..."}` to `POST /api/orders`. If the total exceeds ₹2,000, the first placement attempt returns `placed: false`, `code: "SECOND_CONFIRMATION_REQUIRED"`, and `second_confirmation_id`; send both IDs after a second user approval. Cart edits, profile updates and a newer preview invalidate outstanding approvals. The database RPC locks the cart and confirmation rows, rechecks ownership, expiry, one-time use, current prices, item availability and restaurant open state, and creates the order and initial history atomically.

Genie's `POST /api/agent/chat` response includes `conversation_id`, `message`, `tool_traces`, and—after `preview_order`—the complete `cart_preview` plus `pending_approval`. Keep sending the conversation ID for follow-up turns. Order placement is not a model-callable action: the UI must send a separate `confirmation` object with `approved: true` and the matching `preview_confirmation_id` only after the user presses Confirm. For totals over ₹2,000, Genie returns a new `second_confirmation_id`; show the same preview and require another Confirm action that submits both IDs. A chat message such as “yes” by itself never authorizes placement. Agent conversation state is in-memory per application process and expires after the configured TTL.

The browser chat uses `POST /api/agent/chat/stream` with the same request body and bearer token. It emits SSE `start`, `delta`, `tool_trace`, and `done` events; the final event contains the same structured response as the non-streaming endpoint. Authenticated order tracking continues to use `GET /api/orders/{order_id}/events`.

Orders progress from `PLACED` to `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, and `DELIVERED`. The background simulator advances one step each configured interval. The database trigger records each transition in `order_status_history`; cancellation is only permitted before preparation begins.

## Tests

The pytest suite covers the strict evaluator profile contract, schema validation, diet/allergen rules, Haversine distance and ETA behavior, and evaluator token response shape. Supabase-backed flows require migrations applied to a test project; never point tests or development traffic at production data.

## Live Genie evaluation

Run the reproducible evaluator from `backend` after starting FastAPI, applying migrations, seeding a disposable Supabase project, and configuring the OpenAI/MCP settings. It provisions a fresh evaluator account through `POST /api/eval/token` for every selected intent, invokes the authenticated Genie endpoint (which uses the real MCP server), captures tool traces, and revokes each token afterward. Supabase Auth test users themselves persist, so use a disposable project. Evaluation requests can incur OpenAI charges; the runner requires an explicit `--allow-live` acknowledgement.

```powershell
python scripts/evaluate_genie.py --allow-live --count 25 --base-url http://127.0.0.1:8000
```

Run the full 40-intent dataset with:

```powershell
python scripts/evaluate_genie.py --allow-live --count 40 --base-url http://127.0.0.1:8000
```

The evaluator selects the first N intents sorted by numeric ID, records the dataset SHA-256 and selected IDs, and saves detailed JSON plus a Markdown summary under `backend/evaluations`. Reports include per-intent expected-outcome failures and constraint violation reasons, constraint-check coverage, measured task/constraint rates, tool calls, chat and end-to-end latency, and estimated USD LLM cost from actual Responses usage. Rates are loaded from `data/model_pricing.json`; update that file from the official pricing source when model or pricing changes. Missing usage or an unknown model rate is reported as unavailable, never fabricated. The runner does not submit user approvals or place orders.

## MCP server

The official MCP Python SDK 2.x server is mounted at `POST/GET/DELETE /mcp` using Streamable HTTP. It exposes exactly eight tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`. Every MCP HTTP request passes the same verified Supabase/app bearer-token authentication as the REST API. The server derives the owner UUID from the verified token subject; tool schemas do not accept a user ID. Tools call the REST commerce service layer, return typed `structuredContent` with `ok`, `data`, and `error`, and apply the database-backed confirmation checks on checkout.

Start the normal FastAPI process; `/mcp` is mounted on that same listener. In MCP Inspector, select Streamable HTTP, use `http://127.0.0.1:8000/mcp`, and set `Authorization: Bearer <token>` using the token returned by `POST /api/eval/token` (or a personal API token). For a remote deployment, bind Uvicorn to `0.0.0.0`, set `MCP_HTTP_HOST=0.0.0.0` to disable the local-only Host allowlist, require HTTPS at the trusted proxy, and restrict allowed hosts/origins there.

MCP tests check all eight generated input/output schemas, each tool-to-service call, token verification, missing bearer rejection, owner derivation, confirmation expiry/reuse/other-user/cart-change rejection, and immutable preview snapshots.
