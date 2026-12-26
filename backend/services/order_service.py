from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException

from core.supabase import get_supabase
from schemas.commerce import OrderPreviewInput, OrderPlacementInput
from services import cart_service
from services.restaurant_service import get_restaurant_by_uuid, is_dish_compatible

CONFIRMATION_TTL_SECONDS = 300
SECOND_CONFIRMATION_THRESHOLD = 2000.0


def _rows(response: Any) -> list[dict[str, Any]]:
    data = response.data or []
    if isinstance(data, dict):
        return [data]
    return data


def _insert_confirmation(
    user_id: str,
    cart_id: str,
    purpose: str,
    *,
    snapshot: dict[str, Any] | None = None,
    parent_confirmation_id: str | None = None,
) -> tuple[str, str]:
    expires = datetime.now(UTC) + timedelta(seconds=CONFIRMATION_TTL_SECONDS)
    row = get_supabase().table("order_confirmations").insert({
        "user_id": user_id,
        "cart_id": cart_id,
        "purpose": purpose,
        "preview_snapshot": snapshot or {},
        "parent_confirmation_id": parent_confirmation_id,
        "expires_at": expires.isoformat(),
    }).select("id").execute().data[0]
    return str(row["id"]), expires.isoformat()


def preview_order(user_id: str, profile: dict[str, Any], request: OrderPreviewInput) -> dict[str, Any]:
    cart = cart_service.get_cart(user_id, profile)
    if not cart.get("cart_id") or not cart.get("items"):
        raise HTTPException(status_code=400, detail="Cannot preview an empty cart")
    cart_row = cart_service._active_cart(user_id)
    if not cart_row or str(cart_row["id"]) != cart["cart_id"]:
        raise HTTPException(status_code=409, detail="Cart changed; reload and retry")
    restaurant = get_restaurant_by_uuid(str(cart_row["restaurant_id"]))
    if not restaurant.get("is_open"):
        raise HTTPException(status_code=409, detail="Restaurant is currently closed")

    for item in cart_service._items_for(str(cart_row["id"])):
        dish = item["dish"]
        if not dish.get("is_available") or not is_dish_compatible(dish, profile):
            raise HTTPException(status_code=422, detail=f"{dish['name']} conflicts with current availability or profile restrictions")

    address = request.delivery_address or profile.get("delivery_address") or {"city": profile.get("city") or restaurant["city"]}
    if not address or not isinstance(address, dict):
        raise HTTPException(status_code=422, detail="A delivery address object is required")
    existing_confirmations = _rows(
        get_supabase().table("order_confirmations").select("id")
        .eq("user_id", user_id).eq("cart_id", cart_row["id"]).is_("used_at", "null").execute()
    )
    if existing_confirmations:
        ids = [row["id"] for row in existing_confirmations]
        get_supabase().table("order_confirmations").update({"used_at": datetime.now(UTC).isoformat()})\
            .in_("id", ids).execute()

    snapshot = {
        "delivery_address": address,
        "subtotal": cart["subtotal"],
        "total": cart["total"],
        "items": cart["items"],
        "restaurant_id": str(cart_row["restaurant_id"]),
    }
    confirmation_id, expires_at = _insert_confirmation(
        user_id, str(cart_row["id"]), "PREVIEW", snapshot=snapshot
    )
    eta_minutes = max(item["eta_minutes"] for item in cart["items"])
    return {
        "confirmation_id": confirmation_id,
        "expires_in": CONFIRMATION_TTL_SECONDS,
        "expires_at": expires_at,
        "delivery_address": address,
        "restaurant": cart["restaurant"],
        "items": cart["items"],
        "subtotal": cart["subtotal"],
        "delivery_fee": 0.0,
        "total": cart["total"],
        "eta_minutes": eta_minutes,
        "budget": profile.get("budget"),
        "within_budget": cart["within_budget"],
        "approval_required": cart["total"] > SECOND_CONFIRMATION_THRESHOLD,
    }


def place_order(user_id: str, profile: dict[str, Any], request: OrderPlacementInput) -> dict[str, Any]:
    db = get_supabase()
    confirmation_rows = _rows(
        db.table("order_confirmations").select("id,user_id,cart_id,purpose,expires_at,used_at")
        .eq("id", request.confirmation_id).eq("user_id", user_id).eq("purpose", "PREVIEW")
        .is_("used_at", "null").limit(1).execute()
    )
    if not confirmation_rows:
        raise HTTPException(status_code=409, detail="Confirmation is invalid, expired, or already used")
    confirmation = confirmation_rows[0]
    if datetime.fromisoformat(confirmation["expires_at"].replace("Z", "+00:00")) <= datetime.now(UTC):
        raise HTTPException(status_code=409, detail="Confirmation has expired; preview the cart again")

    cart = cart_service.get_cart(user_id, profile)
    if cart.get("cart_id") != str(confirmation["cart_id"]) or not cart.get("items"):
        raise HTTPException(status_code=409, detail="The cart changed after preview; preview it again")
    cart_row = cart_service._active_cart(user_id)
    if not cart_row:
        raise HTTPException(status_code=409, detail="The active cart no longer exists")
    restaurant = get_restaurant_by_uuid(str(cart_row["restaurant_id"]))
    if not restaurant.get("is_open"):
        raise HTTPException(status_code=409, detail="Restaurant is currently closed")
    if not cart["within_budget"]:
        raise HTTPException(status_code=409, detail="The cart total exceeds the profile budget")
    for item in cart_service._items_for(str(cart_row["id"])):
        if not item["dish"].get("is_available") or not is_dish_compatible(item["dish"], profile):
            raise HTTPException(status_code=422, detail="Cart no longer satisfies availability, diet, or allergen restrictions")

    second_id = request.second_confirmation_id
    if cart["total"] > SECOND_CONFIRMATION_THRESHOLD and not second_id:
        pending_second = _rows(db.table("order_confirmations").select("id,expires_at")
            .eq("user_id", user_id).eq("cart_id", str(cart_row["id"]))
            .eq("purpose", "SECONDARY").eq("parent_confirmation_id", request.confirmation_id)
            .is_("used_at", "null").limit(1).execute())
        if pending_second and datetime.fromisoformat(pending_second[0]["expires_at"].replace("Z", "+00:00")) > datetime.now(UTC):
            second_id = str(pending_second[0]["id"])
        else:
            if pending_second:
                db.table("order_confirmations").update({"used_at": datetime.now(UTC).isoformat()})\
                    .eq("id", pending_second[0]["id"]).is_("used_at", "null").execute()
            try:
                second_id, _ = _insert_confirmation(
                    user_id,
                    str(cart_row["id"]),
                    "SECONDARY",
                    parent_confirmation_id=request.confirmation_id,
                )
            except Exception:
                # A concurrent retry may have inserted the unique challenge first.
                pending_second = _rows(db.table("order_confirmations").select("id")
                    .eq("user_id", user_id).eq("cart_id", str(cart_row["id"]))
                    .eq("purpose", "SECONDARY").eq("parent_confirmation_id", request.confirmation_id)
                    .is_("used_at", "null").limit(1).execute())
                if not pending_second:
                    raise
                second_id = str(pending_second[0]["id"])
        return {
            "placed": False,
            "code": "SECOND_CONFIRMATION_REQUIRED",
            "message": "The total exceeds ₹2,000. Review the order and confirm again.",
            "second_confirmation_id": second_id,
            "total": cart["total"],
        }
    if cart["total"] <= SECOND_CONFIRMATION_THRESHOLD and second_id:
        raise HTTPException(status_code=422, detail="A second confirmation is only used above ₹2,000")

    preview_rows = _rows(db.table("order_confirmations").select("preview_snapshot")
        .eq("id", request.confirmation_id).eq("user_id", user_id).limit(1).execute())
    if not preview_rows:
        raise HTTPException(status_code=409, detail="Order preview is no longer available")
    snapshot = preview_rows[0].get("preview_snapshot") or {}
    address = snapshot.get("delivery_address")
    if not isinstance(address, dict) or not address:
        raise HTTPException(status_code=409, detail="Order preview has no valid delivery address")
    try:
        rpc_result = db.rpc("place_order_for_user", {
            "p_user_id": user_id,
            "p_cart_id": str(confirmation["cart_id"]),
            "p_confirmation_id": request.confirmation_id,
            "p_second_confirmation_id": second_id,
            "p_delivery_address": address,
            "p_delivery_fee": 0,
        }).execute()
    except Exception as exc:
        if getattr(exc, "code", None) in {"P0001", "P0002", "22023", "23514"}:
            raise HTTPException(
                status_code=409,
                detail="Checkout validation failed; review the current cart and create a new preview.",
            ) from exc
        raise
    order_id = rpc_result.data
    if isinstance(order_id, list):
        order_id = order_id[0] if order_id else None
    if isinstance(order_id, dict):
        order_id = order_id.get("place_order_for_user")
    if not order_id:
        raise HTTPException(status_code=500, detail="Order placement did not return an order ID")
    rows = _rows(db.table("orders").select("id,status,total_amount,placed_at,restaurant_id,cart_id")
        .eq("id", str(order_id)).eq("user_id", user_id).limit(1).execute())
    if not rows:
        raise HTTPException(status_code=500, detail="Placed order could not be loaded")
    row = rows[0]
    return {
        "placed": True,
        "order_id": str(row["id"]),
        "status": row["status"],
        "total_amount": float(row["total_amount"]),
        "placed_at": row.get("placed_at"),
        "eta_minutes": max(item["eta_minutes"] for item in cart["items"]),
    }


def list_orders(user_id: str, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
    rows = _rows(get_supabase().table("orders").select(
        "id,status,total_amount,placed_at,restaurant_id,order_items(id,dish_name,quantity,unit_price,line_total)"
    ).eq("user_id", user_id).order("placed_at", desc=True).range(offset, offset + limit - 1).execute())
    return rows


def get_order(user_id: str, order_id: str) -> dict[str, Any]:
    rows = _rows(get_supabase().table("orders").select(
        "id,user_id,status,total_amount,subtotal_amount,delivery_fee,delivery_address,placed_at,restaurant_id,order_items(id,dish_name,quantity,unit_price,line_total),order_status_history(status,note,created_at)"
    ).eq("id", order_id).eq("user_id", user_id).limit(1).execute())
    if not rows:
        raise HTTPException(status_code=404, detail="Order not found")
    result = rows[0]
    result.pop("user_id", None)
    return result


def cancel_order(user_id: str, order_id: str) -> dict[str, Any]:
    db = get_supabase()
    updated = _rows(db.table("orders").update({"status": "CANCELLED", "updated_at": datetime.now(UTC).isoformat()})
        .eq("id", order_id).eq("user_id", user_id).in_("status", ["PLACED", "ACCEPTED"])
        .select("id,status,total_amount,placed_at").execute())
    if not updated:
        owned = _rows(db.table("orders").select("id,status").eq("id", order_id).eq("user_id", user_id).limit(1).execute())
        if not owned:
            raise HTTPException(status_code=404, detail="Order not found")
        raise HTTPException(status_code=409, detail=f"Order cannot be cancelled from status {owned[0]['status']}")
    return updated[0]


def order_events(user_id: str, order_id: str) -> list[dict[str, Any]]:
    get_order(user_id, order_id)
    return _rows(get_supabase().table("order_status_history").select("status,note,created_at")
        .eq("order_id", order_id).order("created_at").execute())
