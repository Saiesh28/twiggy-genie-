# Twiggy Genie

Twiggy Genie is a restaurant discovery and food-ordering app with a React + TypeScript frontend and a FastAPI backend. Users can explore restaurants and menus, manage a cart, review and confirm an order, track its simulated status, and use Genie, an AI ordering assistant.

The backend is the source of truth for user identity, catalog data, prices, dietary/allergen checks, cart state, and checkout. It uses Supabase Auth and PostgreSQL, and exposes authenticated REST and MCP interfaces.

## Features

- Signup and login with a dietary, allergen, city, and budget profile.
- Restaurant discovery, profile-compatible menus, cart management, and order history.
- Server-generated order previews and explicit confirmation, including a second confirmation for totals above ₹2,000.
- Fail-closed dietary/Jain checks and allergen verification; missing allergen data requires explicit acknowledgement and remains visibly warned.
- Genie chat backed by the OpenAI Responses API and authenticated MCP commerce tools.
- Simulated order status progression and authenticated order tracking.

## Repository layout

| Path | Purpose |
| --- | --- |
| [frontend/](frontend/) | React, TypeScript, and Vite browser application |
| [backend/](backend/) | FastAPI API, agent, MCP server, services, migrations, data, and tests |
| [supabase/migrations/](supabase/migrations/) | Supabase CLI migration directory |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Component map, data flows, security boundaries, and design details |
| [backend/README.md](backend/README.md) | Backend setup, configuration, API contract, migration, test, and evaluation instructions |
| [frontend/README.md](frontend/README.md) | Frontend setup and connected-flow details |

## Quick start

### 1. Configure Supabase and the backend

Use Python 3.11 or newer and create a Supabase project. Configure the backend environment by copying [backend/.env.example](backend/.env.example) to `backend/.env` and supplying the required Supabase keys and `SECRET_KEY`. Add `OPENAI_API_KEY` to enable Genie. Keep these server-side secrets out of frontend configuration and version control.

Apply the SQL migrations in filename order to the Supabase project, then seed the sample restaurant and dish catalog. The detailed setup and environment variables are in [backend/README.md](backend/README.md).

From the `backend/` directory, install the dependencies and start the API:

```powershell
pip install -r requirements.txt
python scripts/seed_catalog.py
uvicorn app.main:app --reload
```

The API is available at `http://127.0.0.1:8000`; interactive API docs are at `http://127.0.0.1:8000/docs`.

### 2. Start the frontend

In another terminal, from `frontend/`:

```powershell
npm install
```

Optionally copy [frontend/.env.example](frontend/.env.example) to `frontend/.env.local` and set `VITE_API_BASE_URL` if the backend is not at the default `http://127.0.0.1:8000`. Then start Vite:

```powershell
npm run dev
```

The Vite server prints the local URL, typically `http://localhost:5173`. The backend must allow that origin through its CORS configuration.

## Validation

From `frontend/`, run `npm run build` and `npm run lint`. From `backend/`, run `pytest`. Some backend integration flows require the database migrations and a configured Supabase project. Live Genie evaluation may create persistent Supabase Auth users and incur OpenAI charges; follow the safety notes and explicit `--allow-live` requirement in [backend/README.md](backend/README.md).

## Security notes

- Never expose `SUPABASE_SECRET_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SECRET_KEY`, or `OPENAI_API_KEY` to the browser.
- `VITE_API_BASE_URL` is frontend build configuration, not a secret.
- The frontend keeps bearer tokens in memory; reloading signs the user out.
- Checkout must use the backend-generated preview and confirmation flow. A chat message alone does not authorize order placement.
