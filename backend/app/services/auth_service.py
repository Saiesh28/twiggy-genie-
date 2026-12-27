import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import jwt
from fastapi import HTTPException, status

from backend.app.core.config import get_settings
from backend.app.core.supabase import get_auth_client, get_supabase

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AuthContext:
    user_id: UUID
    access_token: str
    token_kind: str
    profile: dict[str, Any]


def _default_profile() -> dict[str, Any]:
    return {
        "diet": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": None,
        "delivery_address": {},
        "latitude": None,
        "longitude": None,
    }


def _read_profile_row(user_id: str) -> dict[str, Any] | None:
    try:
        response = (
            get_supabase()
            .table("profiles")
            .select("diet_preference,allergens,city,budget,delivery_address,latitude,longitude")
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
        return response.data if response is not None else None
    except Exception as exc:
        logger.exception("Profile lookup failed after bearer authentication")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Bearer authentication succeeded, but the account profile could not be loaded. "
                "Check the service_role profile-table grants and apply pending migrations."
            ),
        ) from exc


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_app_token(
    user_id: str,
    profile: dict[str, Any],
    expires_seconds: int,
    token_kind: str = "eval",
) -> str:
    settings = get_settings()
    if len(settings.secret_key) < 32:
        raise RuntimeError("SECRET_KEY must contain at least 32 characters")
    now = datetime.now(UTC)
    token_id = secrets.token_urlsafe(24)
    token = jwt.encode(
        {
            "sub": user_id,
            "iat": now,
            "exp": now + timedelta(seconds=expires_seconds),
            "jti": token_id,
            "token_kind": "twiggy",
            "kind": token_kind,
            "profile": profile,
        },
        settings.secret_key,
        algorithm="HS256",
    )
    get_supabase().table("api_tokens").insert(
        {
            "user_id": user_id,
            "token_hash": _token_hash(token),
            "token_kind": token_kind,
            "expires_at": (now + timedelta(seconds=expires_seconds)).isoformat(),
        }
    ).execute()
    return token


def _decode_app_token(token: str) -> dict[str, Any] | None:
    settings = get_settings()
    if len(settings.secret_key) < 32:
        return None
    try:
        claims = jwt.decode(
            token,
            settings.secret_key,
            algorithms=["HS256"],
            options={"require": ["sub", "iat", "exp", "jti", "token_kind"]},
        )
    except jwt.PyJWTError:
        return None
    if claims.get("token_kind") != "twiggy":
        return None
    return claims


def authenticate_bearer(token: str) -> AuthContext:
    claims = _decode_app_token(token)
    if claims is not None:
        now = datetime.now(UTC).isoformat()
        active = (
            get_supabase()
            .table("api_tokens")
            .select("id")
            .eq("token_hash", _token_hash(token))
            .is_("revoked_at", "null")
            .gt("expires_at", now)
            .limit(1)
            .execute()
        ).data
        if not active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer token expired or revoked")
        try:
            user_id = UUID(claims["sub"])
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=401, detail="Invalid bearer token") from exc
        row = _read_profile_row(str(user_id))
        profile = claims.get("profile") or _default_profile()
        if row:
            profile = {
                "diet": row.get("diet_preference") or "veg",
                "allergens": row.get("allergens") or [],
                "city": row.get("city") or "Bengaluru",
                "budget": row.get("budget"),
                "delivery_address": row.get("delivery_address") or {},
                "latitude": row.get("latitude"),
                "longitude": row.get("longitude"),
            }
        return AuthContext(user_id, token, "twiggy", profile)

    try:
        result = get_auth_client().auth.get_user(token)
        user = result.user
        if user is None:
            raise ValueError("No authenticated user")
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired bearer token") from exc
    try:
        user_id = UUID(str(user.id))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Invalid bearer token") from exc
    row = _read_profile_row(str(user_id))
    profile: dict[str, Any] = _default_profile()
    if row:
        profile = {
            "diet": row.get("diet_preference") or "veg",
            "allergens": row.get("allergens") or [],
            "city": row.get("city") or "Bengaluru",
            "budget": row.get("budget"),
            "delivery_address": row.get("delivery_address") or {},
            "latitude": row.get("latitude"),
            "longitude": row.get("longitude"),
        }
    return AuthContext(user_id, token, "supabase", profile)


def create_evaluator_user(profile: dict[str, Any]) -> str:
    settings = get_settings()
    if not settings.supabase_url or not settings.service_key:
        raise RuntimeError("Supabase URL and service-role key are required to provision evaluator users")
    email = f"eval-{secrets.token_hex(16)}@twiggy.invalid"
    password = secrets.token_urlsafe(32)
    response = httpx.post(
        f"{settings.supabase_url.rstrip('/')}/auth/v1/admin/users",
        headers={
            "apikey": settings.service_key,
            "Authorization": f"Bearer {settings.service_key}",
            "Content-Type": "application/json",
        },
        json={
            "email": email,
            "password": password,
            "email_confirm": True,
            "user_metadata": {"twiggy_evaluator": True},
        },
        timeout=15.0,
    )
    if response.is_error:
        raise RuntimeError(f"Supabase could not provision evaluator user ({response.status_code})")
    user_id = response.json().get("id")
    if not user_id:
        raise RuntimeError("Supabase did not return the evaluator user ID")
    profile_row = {
        "id": user_id,
        "diet_preference": profile["diet"],
        "allergens": profile["allergens"],
        "city": profile["city"],
        "budget": profile.get("budget"),
        "delivery_address": profile.get("delivery_address") or {},
        "latitude": profile.get("latitude"),
        "longitude": profile.get("longitude"),
    }
    get_supabase().table("profiles").upsert(profile_row, on_conflict="id").execute()
    return user_id


def sign_up(email: str, password: str) -> Any:
    try:
        return get_auth_client().auth.sign_up({"email": email, "password": password})
    except Exception as exc:
        error_code = getattr(exc, "code", None)
        error_status = getattr(exc, "status", None)
        error_message = str(getattr(exc, "message", exc)).casefold()
        logger.warning("Supabase signup rejected (status=%s, code=%s)", error_status, error_code)
        if error_status == 429 or error_code in {
            "over_request_rate_limit",
            "over_email_send_rate_limit",
            "over_sms_send_rate_limit",
        }:
            raise HTTPException(
                status_code=429,
                detail=(
                    "Account creation is temporarily rate-limited by the authentication provider. "
                    "Wait before trying again; if you already submitted this email, try signing in."
                ),
            ) from exc
        if (
            error_code in {"email_exists", "user_already_exists"}
            or "already registered" in error_message
            or "already exists" in error_message
        ):
            raise HTTPException(
                status_code=409,
                detail="An account with this email already exists. Try signing in instead.",
            ) from exc
        raise HTTPException(
            status_code=400,
            detail=(
                "Supabase rejected account creation. If you already tried this email, "
                "try signing in; otherwise check the Supabase Auth logs for the rejection reason."
            ),
        ) from exc


def sign_in(email: str, password: str) -> Any:
    try:
        return get_auth_client().auth.sign_in_with_password({"email": email, "password": password})
    except Exception as exc:
        error_code = getattr(exc, "code", None)
        error_status = getattr(exc, "status", getattr(exc, "status_code", None))
        error_message = str(getattr(exc, "message", exc)).casefold()
        logger.warning("Supabase sign-in rejected (status=%s, code=%s)", error_status, error_code)

        if error_status == 429 or error_code in {"over_request_rate_limit", "over_email_send_rate_limit"}:
            raise HTTPException(
                status_code=429,
                detail="Sign-in is temporarily rate-limited. Wait a little while, then try again.",
            ) from exc
        if error_code == "email_not_confirmed" or "email not confirmed" in error_message:
            raise HTTPException(
                status_code=401,
                detail="Please verify your email address using the confirmation link before signing in.",
            ) from exc
        if error_code == "invalid_credentials" or "invalid login credentials" in error_message:
            raise HTTPException(status_code=401, detail="Email or password is incorrect") from exc

        raise HTTPException(
            status_code=503,
            detail="Sign-in is temporarily unavailable. Please try again later.",
        ) from exc


def sign_in_guest() -> Any:
    try:
        return get_auth_client().auth.sign_in_anonymously()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Guest sign-in is unavailable") from exc
