from typing import Any
from uuid import UUID

from fastapi import HTTPException

from backend.app.core.supabase import get_supabase
from backend.app.schemas.common import canonical_city
from backend.app.services.eta_service import estimate_delivery_eta
from backend.app.services.safety_service import enforce_safety, validate_dish, validate_restaurant

SWEET_QUERY_WORDS = {"sweet", "sweets", "dessert", "desserts", "mithai", "mithais"}
INDIAN_SWEET_DISH_TERMS = (
    "gulab jamun", "rasmalai", "rasgulla", "jalebi", "kheer", "payasam",
    "laddu", "ladoo", "laddoo", "halwa", "barfi", "burfi", "peda", "mishti",
)
GENERAL_DESSERT_DISH_TERMS = (*INDIAN_SWEET_DISH_TERMS, "brownie", "cake", "pastry", "ice cream", "kulfi")


def _identifier_query(query: Any, value: str) -> Any:
    try:
        UUID(value)
    except (TypeError, ValueError):
        return query.eq("external_id", value)
    return query.eq("id", value)


def _rows(response: Any) -> list[dict[str, Any]]:
    return response.data or []


def is_diet_compatible(dish: dict[str, Any], diet: str) -> bool:
    kind = (dish.get("diet_type") or "").lower()
    jain = bool(dish.get("jain_friendly")) or kind == "jain"
    if diet == "jain":
        return jain and kind not in {"nonveg", "eggetarian"}
    if diet == "veg":
        return kind == "veg" or (kind == "jain" and jain)
    if diet == "eggetarian":
        return kind in {"veg", "jain", "eggetarian"}
    return diet == "nonveg" or kind in {"veg", "jain", "eggetarian"}


def is_dish_compatible(dish: dict[str, Any], profile: dict[str, Any]) -> bool:
    return not validate_dish(dish, profile)


def _matches_search_query(
    query_text: str,
    *,
    dish_name: str,
    restaurant_name: str,
    cuisine: str,
) -> bool:
    query = query_text.strip().casefold()
    dish = dish_name.casefold()
    restaurant = restaurant_name.casefold()
    cuisine_name = cuisine.casefold()
    if not query:
        return True
    if any(query in value for value in (dish, restaurant, cuisine_name)):
        return True

    query_words = set(query.split())
    if query_words.intersection(SWEET_QUERY_WORDS):
        dessert_terms = (
            INDIAN_SWEET_DISH_TERMS
            if "indian" in query_words or query_words.intersection({"mithai", "mithais"})
            else GENERAL_DESSERT_DISH_TERMS
        )
        return any(term in dish for term in dessert_terms)
    return False


def _eta_for(restaurant: dict[str, Any], dish: dict[str, Any], profile: dict[str, Any]) -> tuple[int, float]:
    return estimate_delivery_eta(
        dish.get("prep_minutes"),
        restaurant.get("latitude"),
        restaurant.get("longitude"),
        profile.get("latitude"),
        profile.get("longitude"),
        profile.get("city") or "Bengaluru",
    )


def search_restaurants(
    profile: dict[str, Any],
    *,
    city: str | None = None,
    cuisine: str | None = None,
    query_text: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    db = get_supabase()
    restaurants = _rows(db.table("restaurants").select(
        "id,external_id,name,city,cuisine,latitude,longitude,rating,is_open,price_band"
    ).eq("is_open", True).order("name").execute())
    dishes = _rows(db.table("dishes").select(
        "id,external_id,restaurant_id,name,diet_type,diet_type_verified,jain_friendly,jain_friendly_verified,allergens,allergen_info_verified,price,prep_minutes,rating,spice_level,is_available"
    ).eq("is_available", True).execute())
    dishes_by_restaurant: dict[str, list[dict[str, Any]]] = {}
    for dish in dishes:
        dishes_by_restaurant.setdefault(str(dish["restaurant_id"]), []).append(dish)

    requested_city = canonical_city(city) if city else None
    profile_city = str(profile.get("city") or "").casefold()
    cuisine_match = cuisine.strip().casefold() if cuisine else None
    results: list[dict[str, Any]] = []
    for restaurant in restaurants:
        if requested_city and restaurant["city"] != requested_city:
            continue
        if not requested_city and profile_city and restaurant["city"].casefold() != profile_city:
            continue
        if cuisine_match and cuisine_match not in restaurant.get("cuisine", "").casefold():
            continue
        rating = restaurant.get("rating")
        if min_rating is not None and (rating is None or float(rating) < min_rating):
            continue
        matches: list[dict[str, Any]] = []
        etas: list[int] = []
        for dish in dishes_by_restaurant.get(str(restaurant["id"]), []):
            if not is_dish_compatible(dish, profile):
                continue
            price = float(dish["price"])
            if min_price is not None and price < min_price:
                continue
            if max_price is not None and price > max_price:
                continue
            if query_text and not _matches_search_query(
                query_text,
                dish_name=str(dish.get("name") or ""),
                restaurant_name=str(restaurant.get("name") or ""),
                cuisine=str(restaurant.get("cuisine") or ""),
            ):
                continue
            eta, distance = _eta_for(restaurant, dish, profile)
            if max_eta_minutes is not None and eta > max_eta_minutes:
                continue
            etas.append(eta)
            matches.append({
                "id": dish.get("external_id") or str(dish["id"]),
                "name": dish["name"],
                "price": price,
                "diet_type": dish["diet_type"],
                "spice_level": dish.get("spice_level"),
                "rating": dish.get("rating"),
                "eta_minutes": eta,
                "distance_km": round(distance, 2),
            })
        if not matches:
            continue
        results.append({
            "id": restaurant.get("external_id") or str(restaurant["id"]),
            "name": restaurant["name"],
            "city": restaurant["city"],
            "cuisine": restaurant["cuisine"],
            "is_open": True,
            "rating": rating,
            "price_band": restaurant.get("price_band"),
            "eta_minutes": min(etas),
            "distance_km": min(item["distance_km"] for item in matches),
            "matching_dishes": sorted(matches, key=lambda item: (item["price"], item["name"]))[:5],
        })
    results.sort(key=lambda item: (item["eta_minutes"], -(item.get("rating") or 0), item["name"]))
    return results[offset: offset + limit]


def get_menu(restaurant_id: str, profile: dict[str, Any]) -> dict[str, Any]:
    db = get_supabase()
    restaurant_query = db.table("restaurants").select(
        "id,external_id,name,city,cuisine,latitude,longitude,rating,is_open,price_band"
    )
    restaurant = _rows(_identifier_query(restaurant_query, restaurant_id).limit(1).execute())
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    restaurant_row = restaurant[0]
    enforce_safety(validate_restaurant(restaurant_row))
    dishes = _rows(
        db.table("dishes").select(
            "id,external_id,restaurant_id,name,diet_type,diet_type_verified,jain_friendly,jain_friendly_verified,allergens,allergen_info_verified,price,prep_minutes,rating,spice_level,is_available"
        ).eq("restaurant_id", restaurant_row["id"]).eq("is_available", True).order("name").execute()
    )
    menu: list[dict[str, Any]] = []
    for dish in dishes:
        if not is_dish_compatible(dish, profile):
            continue
        eta, distance = _eta_for(restaurant_row, dish, profile)
        menu.append({
            "id": dish.get("external_id") or str(dish["id"]),
            "restaurant_id": restaurant_row.get("external_id") or str(restaurant_row["id"]),
            "name": dish["name"],
            "diet_type": dish["diet_type"],
            "jain_friendly": bool(dish.get("jain_friendly")),
            "spice_level": dish.get("spice_level"),
            "allergens": dish.get("allergens") or [],
            "price": float(dish["price"]),
            "prep_minutes": dish.get("prep_minutes"),
            "rating": dish.get("rating"),
            "eta_minutes": eta,
            "distance_km": round(distance, 2),
            "is_available": bool(dish.get("is_available")),
        })
    return {
        "restaurant": {
            "id": restaurant_row.get("external_id") or str(restaurant_row["id"]),
            "name": restaurant_row["name"],
            "city": restaurant_row["city"],
            "cuisine": restaurant_row["cuisine"],
            "is_open": bool(restaurant_row["is_open"]),
            "rating": restaurant_row.get("rating"),
        },
        "items": menu,
    }


def get_dish(dish_id: str) -> dict[str, Any]:
    query = get_supabase().table("dishes").select(
        "id,external_id,restaurant_id,name,diet_type,diet_type_verified,jain_friendly,jain_friendly_verified,allergens,allergen_info_verified,price,prep_minutes,rating,spice_level,is_available"
    )
    rows = _rows(_identifier_query(query, dish_id).limit(1).execute())
    if not rows:
        raise HTTPException(status_code=404, detail="Dish not found")
    return rows[0]


def get_restaurant_by_uuid(restaurant_uuid: str) -> dict[str, Any]:
    rows = _rows(get_supabase().table("restaurants").select("*").eq("id", restaurant_uuid).limit(1).execute())
    if not rows:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    return rows[0]
