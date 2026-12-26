# Twiggy Genie frontend

Responsive React + TypeScript + Vite application for Twiggy's authenticated FastAPI backend.

## Setup

1. From this directory, run `npm install` to install the declared frontend dependencies, including Axios.
2. Copy `.env.example` to `.env.local` and set `VITE_API_BASE_URL` to the FastAPI origin (default `http://127.0.0.1:8000`).
3. Set the backend `FRONTEND_URL` to the Vite origin if required; the backend allows localhost and 127.0.0.1 origins by default.
4. Start the app with `npm run dev`; use `npm run build` and `npm run lint` for validation.

The backend must have its OpenAI key and Twiggy MCP endpoint configured. The browser receives only user access tokens from signup/login; it never receives Supabase service-role credentials. Tokens stay in JavaScript memory and are cleared on sign-out or page reload.

## Connected flows

- Signup/login use `/api/auth/signup` and `/api/auth/login`; signup collects the profile constraints used by backend safety checks.
- Restaurant discovery, menus, cart, preview, order placement, order history, and cancellation use the existing FastAPI routes through Axios.
- Genie chat and its visible MCP trace use authenticated SSE at `/api/agent/chat/stream`. The browser sends a Bearer token with `fetch` because native `EventSource` cannot set Authorization headers.
- Order tracking uses the owned order SSE endpoint and reconnects after the server's bounded stream closes.
- Cart and preview prices, menu items, ETAs, tool results, and lifecycle status are rendered from backend responses; the client does not seed catalogue/order data.
- Order confirmation requires a distinct Confirm button. Over-₹2,000 orders display the renewed backend confirmation challenge and require a second press.

The conversation and authentication token are kept in memory; reloading the page signs the user out and a new conversation can be started after signing in.
