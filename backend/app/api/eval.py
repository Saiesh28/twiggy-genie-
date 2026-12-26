from fastapi import APIRouter, HTTPException

from backend.app.schemas.auth import EvalTokenRequest, TokenResponse
from backend.app.services.auth_service import create_evaluator_user, issue_app_token

router = APIRouter()
TOKEN_TTL_SECONDS = 24 * 60 * 60


@router.post("/api/eval/token", response_model=TokenResponse)
def evaluator_token(request: EvalTokenRequest) -> TokenResponse:
    """Provision a fresh, isolated auth user and return a 24-hour bearer token."""
    profile = request.model_dump(exclude_none=True)
    try:
        user_id = create_evaluator_user(profile)
        token = issue_app_token(user_id, profile, TOKEN_TTL_SECONDS, token_kind="eval")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Unable to provision evaluator profile") from exc
    return TokenResponse(token=token, expires_in=TOKEN_TTL_SECONDS)
