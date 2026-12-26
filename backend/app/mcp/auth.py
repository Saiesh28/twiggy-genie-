import asyncio
import logging
from uuid import UUID

from fastapi import HTTPException, status
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier

from backend.app.services.auth_service import AuthContext, authenticate_bearer

logger = logging.getLogger(__name__)


class TwiggyTokenVerifier(TokenVerifier):
    """Adapt the API's existing Supabase/app-token authentication to the MCP SDK."""

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            verified: AuthContext = await asyncio.to_thread(authenticate_bearer, token)
        except HTTPException:
            return None
        except Exception:
            # Fail closed when Supabase or the revocation lookup is unavailable.
            logger.exception("MCP bearer-token verification failed")
            return None
        return AccessToken(
            token=token,
            client_id="twiggy-commerce-client",
            scopes=["commerce"],
            subject=str(verified.user_id),
            claims={"profile": verified.profile, "token_kind": verified.token_kind},
        )


def authenticated_context() -> AuthContext:
    """Get the identity populated by the MCP SDK's verified BearerAuth middleware."""
    access = get_access_token()
    if access is None or not access.subject:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer authentication is required")
    try:
        user_id = UUID(access.subject)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer identity is invalid") from exc
    claims = access.claims or {}
    return AuthContext(
        user_id=user_id,
        access_token=access.token,
        token_kind=str(claims.get("token_kind") or "mcp"),
        profile=claims.get("profile") if isinstance(claims.get("profile"), dict) else {},
    )
