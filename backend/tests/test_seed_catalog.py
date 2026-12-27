import csv
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.scripts import seed_catalog


class FakeQuery:
    def __init__(self, table_name: str, database: "FakeDatabase") -> None:
        self.table_name = table_name
        self.database = database
        self.rows: list[dict[str, Any]] = []

    def upsert(self, rows: list[dict[str, Any]], **_kwargs: object) -> "FakeQuery":
        self.rows = rows
        return self

    def select(self, _columns: str) -> "FakeQuery":
        return self

    def execute(self) -> SimpleNamespace:
        if self.table_name == "restaurants":
            return SimpleNamespace(data=[
                {"id": "restaurant-uuid", "external_id": row["external_id"]}
                for row in self.rows
            ])
        self.database.seeded_dishes.extend(self.rows)
        return SimpleNamespace(data=[])


class FakeDatabase:
    def __init__(self) -> None:
        self.seeded_dishes: list[dict[str, Any]] = []

    def table(self, name: str) -> FakeQuery:
        return FakeQuery(name, self)


def test_seed_catalog_uses_csv_safety_values_and_presence_rule(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csv_path = tmp_path / "dishes.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=[
            "id", "veg_type", "jain_friendly", "allergens",
            "diet_type_verified", "jain_friendly_verified", "allergen_info_verified",
        ])
        writer.writeheader()
        writer.writerows([
            {
                "id": "D0001", "veg_type": "veg", "jain_friendly": "true", "allergens": "milk;tree_nut",
                "diet_type_verified": "true", "jain_friendly_verified": "true", "allergen_info_verified": "true",
            },
            {
                "id": "D0002", "veg_type": "egg", "jain_friendly": "false", "allergens": "",
                "diet_type_verified": "true", "jain_friendly_verified": "true", "allergen_info_verified": "false",
            },
        ])

    database = FakeDatabase()
    monkeypatch.setattr(seed_catalog, "DATA_DIR", tmp_path)
    monkeypatch.setattr(seed_catalog, "get_supabase", lambda: database)
    monkeypatch.setattr(seed_catalog, "_read_json", lambda filename: (
        [{"id": "R001", "name": "Kitchen", "city": "Bengaluru", "cuisine": "South Indian"}]
        if filename == "restaurants.json"
        else [
            {"id": "D0001", "restaurant_id": "R001", "name": "Dish One", "price": 100},
            {"id": "D0002", "restaurant_id": "R001", "name": "Dish Two", "price": 120},
        ]
    ))

    assert seed_catalog.seed_catalog() == (1, 2)

    by_id = {row["external_id"]: row for row in database.seeded_dishes}
    assert by_id["D0001"]["diet_type_verified"] is True
    assert by_id["D0001"]["jain_friendly"] is True
    assert by_id["D0001"]["jain_friendly_verified"] is True
    assert by_id["D0001"]["allergens"] == ["milk", "tree_nut"]
    assert by_id["D0001"]["allergen_info_verified"] is True
    assert by_id["D0002"]["diet_type"] == "eggetarian"
    assert by_id["D0002"]["diet_type_verified"] is True
    assert by_id["D0002"]["jain_friendly"] is False
    assert by_id["D0002"]["jain_friendly_verified"] is True
    assert by_id["D0002"]["allergens"] == []
    assert by_id["D0002"]["allergen_info_verified"] is False
