import csv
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


def _read_dish_safety_csv() -> dict[str, dict[str, Any]]:
    with (DATA_DIR / "dishes.csv").open("r", encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    values = {str(row.get("id", "")).strip(): row for row in rows}
    if "" in values or len(values) != len(rows):
        raise ValueError("dishes.csv contains a missing or duplicate dish ID")
    return values


def _parse_optional_bool(value: object) -> bool | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip().casefold()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise ValueError(f"Invalid boolean value in dishes.csv: {value!r}")


def _parse_csv_allergens(value: object) -> list[str]:
    if not isinstance(value, str):
        return []
    return [item.strip().lower() for item in value.split(";") if item.strip()]


def _chunks(values: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    return [values[index:index + BATCH_SIZE] for index in range(0, len(values), BATCH_SIZE)]


def seed_catalog() -> tuple[int, int]:
    db = get_supabase()
    source_restaurants = _read_json("restaurants.json")
    source_dishes = _read_json("dishes.json")
    csv_safety = _read_dish_safety_csv()
    json_ids = {str(row.get("id", "")) for row in source_dishes}
    if json_ids != csv_safety.keys():
        raise ValueError("dishes.csv and dishes.json must contain the same dish IDs")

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
        source_safety = csv_safety[str(row["id"])]
        raw_diet_type = str(source_safety.get("veg_type", "")).strip().lower()
        diet_type = DIET_MAP.get(raw_diet_type)
        if diet_type is None:
            raise ValueError(f"Unsupported veg_type in dish {row.get('id')!r}")
        jain_friendly = _parse_optional_bool(source_safety.get("jain_friendly"))
        allergens = _parse_csv_allergens(source_safety.get("allergens"))
        diet_verified = (
            _parse_optional_bool(source_safety.get("diet_type_verified"))
            if "diet_type_verified" in source_safety
            else bool(raw_diet_type)
        )
        jain_verified = (
            _parse_optional_bool(source_safety.get("jain_friendly_verified"))
            if "jain_friendly_verified" in source_safety
            else jain_friendly is not None
        )
        allergen_info_verified = (
            _parse_optional_bool(source_safety.get("allergen_info_verified"))
            if "allergen_info_verified" in source_safety
            else bool(allergens)
        )
        dishes.append({
            "external_id": row["id"],
            "restaurant_id": restaurant_ids[row["restaurant_id"]],
            "name": row["name"],
            "diet_type": diet_type,
            # The requested project policy treats present source labels as verified;
            # a blank allergen cell remains unverified rather than meaning "allergen-free".
            "diet_type_verified": diet_verified is True,
            "jain_friendly": jain_friendly is True,
            "jain_friendly_verified": jain_verified is True,
            "spice_level": row.get("spice_level"),
            "allergens": allergens,
            "allergen_info_verified": allergen_info_verified is True,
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
