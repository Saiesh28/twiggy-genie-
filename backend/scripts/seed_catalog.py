import json
import sys
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from backend.app.core.supabase import get_supabase  # noqa: E402

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
BATCH_SIZE = 500
DIET_MAP = {"veg": "veg", "nonveg": "nonveg", "egg": "eggetarian"}


def _read_json(filename: str) -> list[dict[str, Any]]:
    with (DATA_DIR / filename).open("r", encoding="utf-8") as source:
        values = json.load(source)
    if not isinstance(values, list):
        raise ValueError(f"{filename} must contain a JSON array")
    return values


def _chunks(values: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    return [values[index:index + BATCH_SIZE] for index in range(0, len(values), BATCH_SIZE)]


def seed_catalog() -> tuple[int, int]:
    db = get_supabase()
    source_restaurants = _read_json("restaurants.json")
    source_dishes = _read_json("dishes.json")

    restaurants = [
        {
            "external_id": row["id"],
            "name": row["name"],
            "city": row["city"],
            "cuisine": row["cuisine"],
            "description": row.get("description"),
            "latitude": row.get("lat"),
            "longitude": row.get("lng"),
            "rating": row.get("rating"),
            "open_hours": row.get("open_hours"),
            "is_open": bool(row.get("is_open", False)),
            "price_band": row.get("price_band"),
        }
        for row in source_restaurants
    ]
    restaurant_ids: dict[str, str] = {}
    for batch in _chunks(restaurants):
        response = db.table("restaurants").upsert(batch, on_conflict="external_id")\
            .select("id,external_id").execute()
        restaurant_ids.update({row["external_id"]: row["id"] for row in (response.data or [])})
    if len(restaurant_ids) != len(source_restaurants):
        existing = db.table("restaurants").select("id,external_id").execute().data or []
        restaurant_ids.update({row["external_id"]: row["id"] for row in existing})
    missing = sorted({row["restaurant_id"] for row in source_dishes} - restaurant_ids.keys())
    if missing:
        raise ValueError(f"Dish rows refer to missing restaurant IDs: {missing[:5]}")

    dishes = []
    for row in source_dishes:
        diet_type = DIET_MAP.get(str(row.get("veg_type", "")).lower())
        if diet_type is None:
            raise ValueError(f"Unsupported veg_type in dish {row.get('id')!r}")
        dishes.append({
            "external_id": row["id"],
            "restaurant_id": restaurant_ids[row["restaurant_id"]],
            "name": row["name"],
            "diet_type": diet_type,
            "diet_type_verified": row.get("diet_type_verified") is True,
            "jain_friendly": bool(row.get("jain_friendly", False)),
            "jain_friendly_verified": row.get("jain_friendly_verified") is True,
            "spice_level": row.get("spice_level"),
            "allergens": row.get("allergens") or [],
            "allergen_info_verified": row.get("allergen_info_verified") is True,
            "price": row["price"],
            "prep_minutes": row.get("prep_minutes"),
            "rating": row.get("rating"),
            "is_available": True,
        })
    for batch in _chunks(dishes):
        db.table("dishes").upsert(batch, on_conflict="external_id").execute()
    return len(restaurants), len(dishes)


if __name__ == "__main__":
    restaurant_count, dish_count = seed_catalog()
    print(f"Upserted {restaurant_count} restaurants and {dish_count} dishes.")
