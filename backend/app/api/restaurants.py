from fastapi import APIRouter, Depends, HTTPException, Query

from backend.app.api.dependencies import require_user
from backend.app.schemas.auth import Diet
from backend.app.schemas.commerce import MenuResponse, RestaurantSearchResponse
from backend.app.services.auth_service import AuthContext
from backend.app.services.restaurant_service import SEARCH_NO_MATCH_NOTICE, get_menu, search_restaurants

router = APIRouter()


@router.get("/api/restaurants", response_model=RestaurantSearchResponse)
def restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    diet: Diet | None = None,
    query: str | None = Query(default=None, max_length=100),
    min_price: float | None = Query(default=None, ge=0),
    max_price: float | None = Query(default=None, ge=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, ge=1, le=360),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthContext = Depends(require_user),
) -> dict[str, object]:
    if min_price is not None and max_price is not None and min_price > max_price:
        raise HTTPException(status_code=422, detail="min_price must not exceed max_price")
    profile = dict(user.profile)
    if diet:
        profile["diet"] = diet
    unverified_candidates: list[dict[str, object]] = []
    try:
        items = search_restaurants(
            profile,
            city=city,
            cuisine=cuisine,
            query_text=query,
            min_price=min_price,
            max_price=max_price,
            min_rating=min_rating,
            max_eta_minutes=max_eta_minutes,
            limit=limit,
            offset=offset,
            unverified_candidates=unverified_candidates,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "items": items,
        "count": len(items),
        "notice": SEARCH_NO_MATCH_NOTICE if not items else None,
        "unverified_candidates": unverified_candidates if not items else [],
    }


@router.get("/api/restaurants/{restaurant_id}/menu", response_model=MenuResponse)
def restaurant_menu(
    restaurant_id: str,
    diet: Diet | None = None,
    user: AuthContext = Depends(require_user),
) -> dict[str, object]:
    profile = dict(user.profile)
    if diet:
        profile["diet"] = diet
    return get_menu(restaurant_id, profile)
