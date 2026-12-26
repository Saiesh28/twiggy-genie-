from functools import lru_cache

from supabase import Client, create_client

from backend.app.core.config import get_settings


def _make_client(key: str) -> Client:
    settings = get_settings()
    if not settings.supabase_url or not key:
        raise RuntimeError("SUPABASE_URL and a Supabase API key must be configured")
    return create_client(settings.supabase_url, key)


@lru_cache(maxsize=1)
def get_supabase() -> Client:
    """Return the server-side client; configure its key as the service-role key."""
    settings = get_settings()
    if not settings.service_key:
        raise RuntimeError("SUPABASE_SERVICE_ROLE_KEY (or SUPABASE_KEY) is required")
    return _make_client(settings.service_key)


def get_auth_client() -> Client:
    """Return a fresh auth client so concurrent sign-ins never share sessions."""
    settings = get_settings()
    return _make_client(settings.supabase_key or settings.service_key)
