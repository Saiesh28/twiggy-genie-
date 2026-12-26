from fastapi import APIRouter, Depends, status

from backend.app.api.dependencies import require_user
from backend.app.schemas.commerce import CartItemInput, CartResponse
from backend.app.services import cart_service
from backend.app.services.auth_service import AuthContext

router = APIRouter()


@router.get("/api/cart", response_model=CartResponse)
def view_cart(user: AuthContext = Depends(require_user)) -> dict[str, object]:
    return cart_service.get_cart(str(user.user_id), user.profile)


@router.post("/api/cart", status_code=status.HTTP_200_OK, response_model=CartResponse)
def change_cart(
    request: CartItemInput,
    user: AuthContext = Depends(require_user),
) -> dict[str, object]:
    return cart_service.mutate_cart(str(user.user_id), user.profile, request)


@router.delete("/api/cart", response_model=CartResponse)
def empty_cart(user: AuthContext = Depends(require_user)) -> dict[str, object]:
    return cart_service.clear_cart(str(user.user_id))
