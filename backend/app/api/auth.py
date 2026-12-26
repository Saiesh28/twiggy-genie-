import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from backend.app.api.dependencies import require_user
from backend.app.core.supabase import get_supabase
from backend.app.schemas.auth import (
    LoginRequest,
    ProfileInput,
    ProfileResponse,
    SignupRequest,
    TokenResponse,
)
from backend.app.services.auth_service import (
    AuthContext,
    _token_hash,
    issue_app_token,
    sign_in,
    sign_in_guest,
    sign_up,
)

router = APIRouter()
logger = logging.getLogger(__name__)
PERSONAL_TOKEN_TTL = 60 * 60


def _profile_row(user_id: str, profile: ProfileInput) -> dict[str, Any]:
    values = profile.model_dump()
    return {
        "id": user_id,
        "diet_preference": values["diet"],
        "allergens": values["allergens"],
        "city": values["city"],
        "budget": values["budget"],
        "delivery_address": values["delivery_address"] or {},
        "latitude": values["latitude"],
        "longitude": values["longitude"],
    }


def _save_profile(user_id: str, profile: ProfileInput) -> dict[str, Any]:
    response = get_supabase().table("profiles").upsert(
        _profile_row(user_id, profile), on_conflict="id"
    ).execute()
    data = response.data or []
    return data[0] if isinstance(data, list) and data else _profile_row(user_id, profile)


def _session_payload(result: Any) -> dict[str, Any]:
    session = getattr(result, "session", None)
    user = getattr(result, "user", None)
    if user is None and session is not None:
        user = getattr(session, "user", None)
    return {
        "user_id": str(user.id) if user is not None else None,
        "access_token": getattr(session, "access_token", None),
        "token_type": "bearer",
        "expires_in": getattr(session, "expires_in", None),
        "requires_email_confirmation": session is None,
    }


@router.post("/api/auth/signup", status_code=status.HTTP_201_CREATED)
def signup(request: SignupRequest) -> dict[str, Any]:
    result = sign_up(request.email, request.password)
    user = getattr(result, "user", None)
    if user is None:
        raise HTTPException(status_code=400, detail="Supabase did not return a user")
    try:
        _save_profile(str(user.id), request.profile)
    except Exception as exc:
        logger.exception("Auth user was created but signup profile persistence failed")
        raise HTTPException(
            status_code=503,
            detail=(
                "Your account may already exist, but its profile could not be saved. "
                "Please try signing in after the database permissions are corrected."
            ),
        ) from exc
    return _session_payload(result)


@router.post("/api/auth/login")
def login(request: LoginRequest) -> dict[str, Any]:
    result = sign_in(request.email, request.password)
    payload = _session_payload(result)
    if not payload["access_token"]:
        raise HTTPException(status_code=401, detail="Login did not create an active session")
    return payload


@router.post("/api/auth/guest")
def guest() -> dict[str, Any]:
    result = sign_in_guest()
    payload = _session_payload(result)
    if not payload["access_token"] or not payload["user_id"]:
        raise HTTPException(status_code=503, detail="Guest session was not created")
    _save_profile(payload["user_id"], ProfileInput())
    return payload


@router.post("/api/auth/logout")
def logout(user: AuthContext = Depends(require_user)) -> dict[str, str]:
    if user.token_kind == "twiggy":
        get_supabase().table("api_tokens").update({"revoked_at": datetime.now(UTC).isoformat()})\
            .eq("token_hash", _token_hash(user.access_token)).is_("revoked_at", "null").execute()
    else:
        try:
            get_supabase().auth.admin.sign_out(user.access_token, scope="global")
        except Exception:
            # Client-side logout is still successful; Supabase access JWTs also expire naturally.
            pass
    return {"message": "Logged out"}


@router.post("/api/auth/token", response_model=TokenResponse)
def create_personal_token(user: AuthContext = Depends(require_user)) -> TokenResponse:
    db = get_supabase()
    db.table("api_tokens").update({"revoked_at": datetime.now(UTC).isoformat()})\
        .eq("user_id", str(user.user_id)).eq("token_kind", "personal").is_("revoked_at", "null").execute()
    token = issue_app_token(
        str(user.user_id), user.profile, PERSONAL_TOKEN_TTL, token_kind="personal"
    )
    return TokenResponse(token=token, expires_in=PERSONAL_TOKEN_TTL)


@router.delete("/api/auth/token")
def revoke_personal_token(user: AuthContext = Depends(require_user)) -> dict[str, str]:
    get_supabase().table("api_tokens").update({"revoked_at": datetime.now(UTC).isoformat()})\
        .eq("user_id", str(user.user_id)).eq("token_kind", "personal").is_("revoked_at", "null").execute()
    return {"message": "Personal tokens revoked"}


@router.get("/api/profile", response_model=ProfileResponse)
def get_profile(user: AuthContext = Depends(require_user)) -> dict[str, Any]:
    response = get_supabase().table("profiles").select(
        "id,diet_preference,allergens,city,budget,delivery_address,latitude,longitude"
    ).eq("id", str(user.user_id)).maybe_single().execute()
    row = response.data if response is not None else None
    if not row:
        row = _save_profile(str(user.user_id), ProfileInput())
    return {
        "user_id": str(row["id"]),
        "diet": row.get("diet_preference") or "veg",
        "allergens": row.get("allergens") or [],
        "city": row.get("city") or "Bengaluru",
        "budget": row.get("budget"),
        "delivery_address": row.get("delivery_address") or {},
        "latitude": row.get("latitude"),
        "longitude": row.get("longitude"),
    }


@router.put("/api/profile", response_model=ProfileResponse)
def update_profile(
    request: ProfileInput,
    user: AuthContext = Depends(require_user),
) -> dict[str, Any]:
    row = _save_profile(str(user.user_id), request)
    get_supabase().table("order_confirmations").update({"used_at": datetime.now(UTC).isoformat()})\
        .eq("user_id", str(user.user_id)).is_("used_at", "null").execute()
    return {
        "user_id": str(row["id"]),
        "diet": row.get("diet_preference", request.diet),
        "allergens": row.get("allergens", request.allergens),
        "city": row.get("city", request.city),
        "budget": row.get("budget", request.budget),
        "delivery_address": row.get("delivery_address", request.delivery_address or {}),
        "latitude": row.get("latitude", request.latitude),
        "longitude": row.get("longitude", request.longitude),
    }


