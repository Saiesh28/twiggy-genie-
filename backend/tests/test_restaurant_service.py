from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.app.services import restaurant_service


RESTAURANT_ROW = {
    "id": "d2b2c37f-2c89-4e20-8de1-985f23165fa8",
    "external_id": "R001",
    "name": "Chaat Hub 1",
    "city": "Bengaluru",
    "cuisine": "South Indian",
    "latitude": 13.04,
    "longitude": 77.61,
    "rating": 4.7,
    "is_open": True,
    "price_band": 2,
}


class FakeQuery:
    def __init__(
        self,
        table: str,
        restaurants: list[dict[str, object]],
        dishes: list[dict[str, object]],
    ) -> None:
        self.table_name = table
        self.restaurants = restaurants
        self.dishes = dishes
        self.filters: dict[str, object] = {}

    def select(self, _columns: str) -> "FakeQuery":
        return self

    def eq(self, field: str, value: object) -> "FakeQuery":
        self.filters[field] = value
        return self

    def limit(self, _count: int) -> "FakeQuery":
        return self

    def order(self, _field: str) -> "FakeQuery":
        return self

    def execute(self) -> SimpleNamespace:
        rows = self.restaurants if self.table_name == "restaurants" else self.dishes
        return SimpleNamespace(data=[
            row for row in rows
            if all(row.get(field) == value for field, value in self.filters.items())
        ])


class FakeDatabase:
    def __init__(
        self,
        restaurants: list[dict[str, object]],
        dishes: list[dict[str, object]] | None = None,
    ) -> None:
        self.restaurants = restaurants
        self.dishes = dishes or []

    def table(self, name: str) -> FakeQuery:
        return FakeQuery(name, self.restaurants, self.dishes)


def test_get_menu_accepts_exact_restaurant_name_and_explains_empty_menu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        restaurant_service,
        "get_supabase",
        lambda: FakeDatabase([RESTAURANT_ROW]),
    )

    menu = restaurant_service.get_menu(
        "Chaat Hub 1",
        {"diet": "veg", "allergens": [], "city": "Bengaluru"},
    )

    assert menu["restaurant"]["id"] == "R001"
    assert menu["restaurant"]["is_open"] is True
    assert menu["items"] == []
    assert "safety checks" in menu["notice"]


def test_get_menu_rejects_ambiguous_exact_restaurant_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    duplicate = {**RESTAURANT_ROW, "id": "another-restaurant-id"}
    monkeypatch.setattr(
        restaurant_service,
        "get_supabase",
        lambda: FakeDatabase([RESTAURANT_ROW, duplicate]),
    )

    with pytest.raises(HTTPException) as error:
        restaurant_service.get_menu(
            "Chaat Hub 1",
            {"diet": "veg", "allergens": [], "city": "Bengaluru"},
        )

    assert error.value.status_code == 422
    assert "ambiguous" in error.value.detail


def test_search_reports_matching_dishes_only_as_unverified_candidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dish = {
        "id": "dish-uuid",
        "external_id": "D0005",
        "restaurant_id": RESTAURANT_ROW["id"],
        "name": "Idli Sambar",
        "diet_type": "veg",
        "diet_type_verified": False,
        "jain_friendly": False,
        "jain_friendly_verified": False,
        "allergens": [],
        "allergen_info_verified": False,
        "price": 100,
        "prep_minutes": 10,
        "is_available": True,
    }
    monkeypatch.setattr(
        restaurant_service,
        "get_supabase",
        lambda: FakeDatabase([RESTAURANT_ROW], [dish]),
    )
    candidates: list[dict[str, object]] = []

    results = restaurant_service.search_restaurants(
        {"diet": "veg", "allergens": [], "city": "Bengaluru"},
        query_text="idli sambar",
        unverified_candidates=candidates,
    )

    assert results == []
    assert candidates == [{
        "id": "D0005",
        "name": "Idli Sambar",
        "restaurant_id": "R001",
        "restaurant_name": "Chaat Hub 1",
        "city": "Bengaluru",
        "cuisine": "South Indian",
        "catalog_is_open": True,
        "unverified_fields": ["allergen information", "dietary classification"],
    }]
