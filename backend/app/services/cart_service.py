from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException

from backend.app.core.supabase import get_supabase
from backend.app.schemas.commerce import CartItemInput
from backend.app.services.eta_service import estimate_delivery_eta
from backend.app.services.restaurant_service import get_dish, get_restaurant_by_uuid
from backend.app.services.safety_service import (
    OVERRIDABLE_UNVERIFIED_ALLERGEN_CODES,
    SafetyError,
    enforce_safety,
    validate_dish,
    validate_restaurant,
)


def _rows(response: Any) -> list[dict[str, Any]]:
    data = response.data or []
    if isinstance(data, dict):
        return [data]
    return data


def _active_cart(user_id: str) -> dict[str, Any] | None:
    rows = _rows(
        get_supabase().table("carts").select("*")
        .eq("user_id", user_id).eq("status", "ACTIVE").limit(1).execute()
    )
    return rows[0] if rows else None


def _items_for(cart_id: str) -> list[dict[str, Any]]:
    db = get_supabase()
    items = _rows(db.table("cart_items").select(
        "id,cart_id,dish_id,quantity,unverified_allergen_acknowledged"
    ).eq("cart_id", cart_id).execute())
    if not items:
        return []
    dish_ids = [str(item["dish_id"]) for item in items]
    dishes = _rows(db.table("dishes").select(
        "id,external_id,restaurant_id,name,diet_type,diet_type_verified,jain_friendly,jain_friendly_verified,allergens,allergen_info_verified,price,prep_minutes,rating,spice_level,is_available"
    ).in_("id", dish_ids).execute())
    by_id = {str(dish["id"]): dish for dish in dishes}
    result = []
    for item in items:
        dish = by_id.get(str(item["dish_id"]))
        result.append({
            "cart_item_id": item["id"],
            "dish_id": item["dish_id"],
            "quantity": int(item["quantity"]),
            "unverified_allergen_acknowledged": bool(item.get("unverified_allergen_acknowledged")),
            "dish": dish,
        })
    return result


def _invalidate_confirmations(cart_id: str) -> None:
    get_supabase().table("order_confirmations").update({"used_at": datetime.now(UTC).isoformat()})\
        .eq("cart_id", cart_id).is_("used_at", "null").execute()


def get_cart(user_id: str, profile: dict[str, Any]) -> dict[str, Any]:
    cart = _active_cart(user_id)
    if not cart:
        return {"cart_id": None, "restaurant": None, "items": [], "subtotal": 0.0, "total": 0.0, "eta_minutes": None}
    restaurant = get_restaurant_by_uuid(str(cart["restaurant_id"]))
    lines: list[dict[str, Any]] = []
    subtotal = 0.0
    etas: list[int] = []
    cart_items = _items_for(str(cart["id"]))
    missing_dishes = [row for row in cart_items if not isinstance(row.get("dish"), dict)]
    if missing_dishes:
        enforce_safety([
            SafetyError(
                "DISH_METADATA_INVALID",
                "A cart item refers to a dish whose safety metadata is unavailable.",
                "items",
                str(row.get("dish_id")) if row.get("dish_id") is not None else None,
            )
            for row in missing_dishes
        ])
    for row in cart_items:
        dish = row["dish"]
        price = float(dish["price"])
        quantity = row["quantity"]
        eta, distance = estimate_delivery_eta(
            dish.get("prep_minutes"), restaurant.get("latitude"), restaurant.get("longitude"),
            profile.get("latitude"), profile.get("longitude"), profile.get("city") or restaurant.get("city"),
        )
        subtotal += price * quantity
        etas.append(eta)
        lines.append({
            "id": row["cart_item_id"],
            "dish_id": dish.get("external_id") or str(dish["id"]),
            "name": dish["name"],
            "quantity": quantity,
            "unit_price": price,
            "line_total": round(price * quantity, 2),
            "allergens": dish.get("allergens") or [],
            "allergen_info_verified": dish.get("allergen_info_verified") is True,
            "unverified_allergen_acknowledged": row["unverified_allergen_acknowledged"],
            "eta_minutes": eta,
            "distance_km": round(distance, 2),
        })
    return {
        "cart_id": str(cart["id"]),
        "restaurant": {
            "id": restaurant.get("external_id") or str(restaurant["id"]),
            "name": restaurant["name"],
            "city": restaurant["city"],
            "is_open": bool(restaurant["is_open"]),
        },
        "items": lines,
        "subtotal": round(subtotal, 2),
        "total": round(subtotal, 2),
        "eta_minutes": max(etas) if etas else None,
        "budget": profile.get("budget"),
        "within_budget": profile.get("budget") is None or subtotal <= float(profile["budget"]),
    }


def mutate_cart(user_id: str, profile: dict[str, Any], mutation: CartItemInput) -> dict[str, Any]:
    db = get_supabase()
    dish = get_dish(mutation.dish_id)
    if not dish.get("is_available"):
        raise HTTPException(status_code=409, detail="Dish is unavailable")
    restaurant = get_restaurant_by_uuid(str(dish["restaurant_id"]))
    safety_errors = validate_dish(dish, profile)
    unverified_allergen_consent = (
        mutation.allow_unverified_allergens
        and any(error.code in OVERRIDABLE_UNVERIFIED_ALLERGEN_CODES for error in safety_errors)
    )
    if unverified_allergen_consent:
        safety_errors = [
            error for error in safety_errors
            if error.code not in OVERRIDABLE_UNVERIFIED_ALLERGEN_CODES
        ]
    if mutation.quantity > 0 or mutation.mode == "swap":
        enforce_safety(safety_errors + validate_restaurant(restaurant))

    cart = _active_cart(user_id)
    if cart and str(cart["restaurant_id"]) != str(dish["restaurant_id"]):
        raise HTTPException(status_code=409, detail="A cart can contain dishes from only one restaurant; clear it first")
    if not cart and mutation.quantity == 0:
        return get_cart(user_id, profile)
    if not cart and mutation.mode == "swap":
        raise HTTPException(status_code=404, detail="There is no active cart item to replace")
    if not cart:
        cart = db.table("carts").insert({
            "user_id": user_id,
            "restaurant_id": dish["restaurant_id"],
            "status": "ACTIVE",
        }).execute().data[0]

    cart_id = str(cart["id"])
    current = _items_for(cart_id)
    existing_by_dish = {str(row["dish"]["id"]): row for row in current}
    if mutation.mode == "swap":
        old_dish = get_dish(mutation.replace_dish_id or "")
        old_key = str(old_dish["id"])
        if old_key not in existing_by_dish:
            raise HTTPException(status_code=404, detail="Dish to replace is not in this cart")
        if old_key == str(dish["id"]):
            raise HTTPException(status_code=422, detail="Replacement dish must be different")
        db.table("cart_items").delete().eq("id", existing_by_dish[old_key]["cart_item_id"]).execute()
        quantity = mutation.quantity or existing_by_dish[old_key]["quantity"]
        if quantity < 1:
            quantity = 1
        db.table("cart_items").upsert(
            {
                "cart_id": cart_id,
                "dish_id": dish["id"],
                "quantity": quantity,
                "unverified_allergen_acknowledged": unverified_allergen_consent,
            },
            on_conflict="cart_id,dish_id",
        ).execute()
    elif mutation.quantity == 0:
        existing = existing_by_dish.get(str(dish["id"]))
        if existing:
            db.table("cart_items").delete().eq("id", existing["cart_item_id"]).execute()
    else:
        existing = existing_by_dish.get(str(dish["id"]))
        desired_quantity = mutation.quantity
        if mutation.mode == "add" and existing:
            desired_quantity += existing["quantity"]
        if desired_quantity > 99:
            raise HTTPException(status_code=422, detail="Cart quantity cannot exceed 99")
        db.table("cart_items").upsert(
            {
                "cart_id": cart_id,
                "dish_id": dish["id"],
                "quantity": desired_quantity,
                "unverified_allergen_acknowledged": unverified_allergen_consent,
            },
            on_conflict="cart_id,dish_id",
        ).execute()
    _invalidate_confirmations(cart_id)
    return get_cart(user_id, profile)


def clear_cart(user_id: str) -> dict[str, Any]:
    cart = _active_cart(user_id)
    if cart:
        _invalidate_confirmations(str(cart["id"]))
        get_supabase().table("carts").delete().eq("id", cart["id"]).eq("user_id", user_id).eq("status", "ACTIVE").execute()
    return {"cart_id": None, "items": [], "subtotal": 0.0, "total": 0.0, "eta_minutes": None}
