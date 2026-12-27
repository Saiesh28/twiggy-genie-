# Twiggy Genie Architecture

Twiggy Genie is a restaurant discovery and food-ordering application. The React browser client talks to a FastAPI application; the backend owns authentication checks, profile-aware safety rules, commerce operations, database access, Genie orchestration, and MCP tools. The browser does not connect directly to Supabase.

## System overview

```mermaid
flowchart LR
    Browser["React + TypeScript + Vite"]
    API["FastAPI application"]
    Auth["Supabase Auth"]
    DB["Supabase PostgreSQL"]
    Genie["Genie agent"]
    OpenAI["OpenAI Responses API"]
    MCP["Authenticated MCP tools"]

    Browser -->|"REST + Bearer token"| API
    Browser -->|"Genie and order SSE"| API
    API -->|"Sign-in and token validation"| Auth
    API -->|"Profile, catalog, cart, orders"| DB
    API --> Genie
    Genie -->|"Model requests and tool definitions"| OpenAI
    Genie -->|"Streamable HTTP + user's Bearer token"| MCP
    MCP -->|"Verified identity, existing services"| API
```

The MCP server is mounted in the same FastAPI process. Genie calls the MCP endpoint over HTTP and passes through the current user's bearer token, so tool actions run with the same authenticated identity as ordinary API operations.

## Main components

### Frontend

- [frontend/src/main.tsx](frontend/src/main.tsx) mounts the React application.
- [frontend/src/App.tsx](frontend/src/App.tsx) coordinates authentication state, restaurant discovery, Genie chat, cart and checkout preview, orders, and order tracking. The current views are managed with React state rather than a URL router.
- [frontend/src/AuthScreen.tsx](frontend/src/AuthScreen.tsx) handles signup and login.
- [frontend/src/api.ts](frontend/src/api.ts) centralizes API calls. Axios is used for ordinary HTTP requests; `fetch` is used for Server-Sent Events (SSE) so requests can include the bearer token.
- [frontend/src/types.ts](frontend/src/types.ts) defines client-side request and response types.

The API origin comes from the Vite build variable `VITE_API_BASE_URL`, defaulting to `http://127.0.0.1:8000`. The user's access token is held in JavaScript memory and is lost on reload. The browser must never receive backend secrets such as Supabase service-role or OpenAI keys.

### Backend

- [backend/app/main.py](backend/app/main.py) creates the FastAPI application, configures CORS, includes API routers, starts the MCP session manager, exposes `/health`, and mounts the MCP application.
- [backend/app/api/](backend/app/api/) defines the HTTP endpoints for authentication/profile, evaluation tokens, restaurants, cart, orders, and Genie.
- [backend/app/schemas/](backend/app/schemas/) contains validated request and response contracts.
- [backend/app/services/](backend/app/services/) contains commerce, authentication, safety, ETA, and order-simulation logic.
- [backend/app/core/](backend/app/core/) provides settings and Supabase clients.
- [backend/app/agent/](backend/app/agent/) orchestrates model requests, MCP calls, and in-memory conversation state.
- [backend/app/mcp/](backend/app/mcp/) authenticates MCP requests and adapts typed MCP tools to the existing commerce services.

Typical request flow: browser sends a request with a bearer token → authentication dependency validates the token and resolves the user/profile → route validates input → service applies business rules and reads/writes Supabase → response schema shapes the result.

## Authentication and data ownership

The backend accepts validated Supabase access tokens and app-issued bearer tokens. App-issued tokens are signed using `SECRET_KEY`; their hashes are stored to support expiry and revocation checks. Protected endpoints derive the user identity from the validated token, not from a client-supplied user ID.

Supabase PostgreSQL stores profiles, restaurants, dishes, carts, cart items, orders, order items, order status history, order confirmations, and app-issued API token records. The frontend accesses this data only through the backend. Restaurant and dish IDs and prices are resolved server-side; client-provided prices are not authoritative.

Schema changes are versioned SQL migrations in [backend/migrations/](backend/migrations/) and [supabase/migrations/](supabase/migrations/). Apply the migrations in filename order to the intended Supabase project before running the application. The initial migration establishes core tables and row-level security; later migrations add API support, catalog verification fields, service-role grants, and audited consent for unverified allergen data.

## Genie and MCP request flow

1. The authenticated browser sends a message to `POST /api/agent/chat` or `POST /api/agent/chat/stream`.
2. [backend/app/agent/service.py](backend/app/agent/service.py) sends the user's authoritative profile context and conversation history to the OpenAI Responses API.
3. The model may request available commerce tools. [backend/app/agent/mcp_client.py](backend/app/agent/mcp_client.py) calls the configured MCP URL with the same user bearer token.
4. [backend/app/mcp/server.py](backend/app/mcp/server.py) and [backend/app/mcp/tools.py](backend/app/mcp/tools.py) validate the request, derive the authenticated user, and call the same restaurant/cart/order service layer used by REST routes.
5. Tool results and traces are returned to the agent, which produces the response sent to the browser.

The MCP server exposes tools for restaurant search, menus, cart changes/viewing, order preview/placement, tracking, and cancellation. The model is not given the `place_order` tool; order placement through Genie requires a separate structured approval submitted by the application. Conversation state is held in memory per backend process and is not shared across multiple workers or persisted between restarts.

## Safety and checkout

[backend/app/services/safety_service.py](backend/app/services/safety_service.py) applies structured dietary, Jain-suitability, and allergen checks. Unknown or unverified dietary/Jain information fails closed. Known allergen conflicts and dietary violations cannot be overridden. Catalogue descriptions and other free-form text are untrusted and are not used as safety evidence.

The checkout flow is:

1. The user reviews the cart and requests an order preview. The backend validates current items, restaurant availability, profile constraints, current prices, and the delivery address.
2. The backend creates a five-minute confirmation bound to a snapshot of the cart, prices, total, and address. Cart/profile changes or a newer preview invalidate outstanding approvals.
3. If allergen information is unverified, the user must explicitly acknowledge the warning for that item; the preview and final placement surface the warning. This does not permit known allergen conflicts or unverified dietary/Jain data.
4. Placement requires the preview confirmation. Totals over ₹2,000 require a second explicit confirmation.
5. The database checkout RPC performs transactional ownership, confirmation, snapshot, availability, and order-creation checks. The service layer also enforces application policy, including profile budget and safety validation.

Orders begin in `PLACED` and are advanced by the background simulator through `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, and `DELIVERED`. Cancellation is allowed only while `PLACED` or `ACCEPTED`. Database triggers record status changes in order history.

## Streaming behavior

- Genie chat uses authenticated SSE with `start`, `delta`, `tool_trace`, and `done` events. The current backend first completes the full agent turn, then emits the response text in chunks; this is chunked delivery, not token-by-token model streaming.
- Order tracking uses an authenticated SSE endpoint that polls the database for status history, sends keep-alives, and closes after a bounded interval. The browser reconnects and deduplicates events until the order reaches a terminal status.

## Configuration boundaries

Frontend configuration is exposed to the browser at build time. Currently, `VITE_API_BASE_URL` selects the API origin and is not a secret.

Backend configuration is read from the backend environment (including `backend/.env`, which must not be committed). Important settings include:

| Variable | Purpose |
| --- | --- |
| `SUPABASE_URL` | Supabase project URL |
| `SUPABASE_PUBLISHABLE_KEY` | Server-side Supabase Auth client key (legacy `SUPABASE_KEY` is accepted) |
| `SUPABASE_SECRET_KEY` | Server-side privileged database key (legacy `SUPABASE_SERVICE_ROLE_KEY` is accepted) |
| `SECRET_KEY` | Signing and validating app-issued bearer tokens |
| `OPENAI_API_KEY` | Server-side Genie model access |
| `OPENAI_MODEL` | Genie model selection (legacy `GENIE_OPENAI_MODEL` is accepted) |
| `GENIE_MCP_URL` | MCP endpoint used by the agent; defaults to `http://127.0.0.1:8000/mcp` |
| `FRONTEND_URL` | Additional allowed frontend origin(s) for CORS |
| `AVERAGE_TRAVEL_SPEED_KMH` | ETA calculation speed; defaults to 25 km/h |
| `SIMULATOR_INTERVAL_SECONDS` | Delay between simulated order status transitions; defaults to 15 seconds |
| `SIMULATOR_ENABLED` | Enables/disables background order progression |

See [backend/.env.example](backend/.env.example), [frontend/.env.example](frontend/.env.example), and [backend/app/core/config.py](backend/app/core/config.py) for the complete configuration sources and defaults. Never put backend secrets in Vite variables or commit populated environment files.

## Development and validation

- Backend setup, migrations, API behavior, and evaluation instructions are in [backend/README.md](backend/README.md). Start the API from `backend/` with `uvicorn app.main:app --reload`; run tests there with `pytest`.
- Frontend setup and connected-flow details are in [frontend/README.md](frontend/README.md). From `frontend/`, use `npm install`, `npm run dev`, `npm run build`, or `npm run lint`.
- The catalog seed and live Genie evaluation scripts are under [backend/scripts/](backend/scripts/). Live evaluation requires a disposable Supabase project and explicit acknowledgement because it creates persistent Auth users and can incur model charges.
