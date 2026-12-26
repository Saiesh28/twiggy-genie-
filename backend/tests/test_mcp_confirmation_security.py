from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException

import services.order_service as order_service
from schemas.commerce import OrderPlacementInput, OrderPreviewInput

USER_ID = "d2b2c37f-2c89-4e20-8de1-985f23165fa8"
OTHER_USER_ID = "5a0a2aec-7cab-47fe-9bc4-8694bd122c9d"
CART_ID = "47da27aa-6c2e-45da-bb4a-9edcae40e96e"
CONFIRMATION_ID = "7352973e-08d7-474e-bc05-cfe52f7ecc46"


class Response:
    def __init__(self, data: list[dict[str, object]] | None = None) -> None:
        self.data = data or []


class ConfirmationQuery:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.filters: list[tuple[str, str, object]] = []

    def select(self, _columns: str) -> "ConfirmationQuery":
        return self

    def eq(self, column: str, value: object) -> "ConfirmationQuery":
        self.filters.append(("eq", column, value))
        return self

    def is_(self, column: str, value: str) -> "ConfirmationQuery":
        self.filters.append(("is", column, value))
        return self

    def limit(self, _count: int) -> "ConfirmationQuery":
        return self

    def execute(self) -> Response:
        result = self.rows
        for kind, column, value in self.filters:
            if kind == "eq":
                result = [row for row in result if row.get(column) == value]
            elif value == "null":
                result = [row for row in result if row.get(column) is None]
        return Response(result)


class FakeDatabase:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def table(self, name: str) -> ConfirmationQuery:
        assert name == "order_confirmations"
        return ConfirmationQuery(self.rows)


def _row(*, owner: str = USER_ID, expiry: datetime | None = None, used_at: str | None = None) -> dict[str, object]:
    return {
        "id": CONFIRMATION_ID,
        "user_id": owner,
        "cart_id": CART_ID,
        "purpose": "PREVIEW",
        "expires_at": (expiry or datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
        "used_at": used_at,
    }


@pytest.mark.parametrize(
    "confirmation,expected_message",
    [
        (_row(owner=OTHER_USER_ID), "invalid, expired, or already used"),
        (_row(expiry=datetime.now(UTC) - timedelta(seconds=1)), "expired"),
        (_row(used_at=datetime.now(UTC).isoformat()), "invalid, expired, or already used"),
    ],
)
def test_place_order_rejects_other_user_expired_and_reused_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    confirmation: dict[str, object],
    expected_message: str,
) -> None:
    monkeypatch.setattr(order_service, "get_supabase", lambda: FakeDatabase([confirmation]))
    with pytest.raises(HTTPException, match=expected_message) as error:
        order_service.place_order(USER_ID, {"diet": "veg", "allergens": []}, OrderPlacementInput(confirmation_id=CONFIRMATION_ID))
    assert error.value.status_code == 409


def test_place_order_rejects_modified_cart_before_rpc(monkeypatch: pytest.MonkeyPatch) -> None:
    database = FakeDatabase([_row()])
    monkeypatch.setattr(order_service, "get_supabase", lambda: database)
    monkeypatch.setattr(order_service.cart_service, "get_cart", lambda _user, _profile: {
        "cart_id": "changed-cart", "items": [{"dish_id": "D0001", "quantity": 1}],
    })
    with pytest.raises(HTTPException, match="cart changed") as error:
        order_service.place_order(USER_ID, {"diet": "veg", "allergens": []}, OrderPlacementInput(confirmation_id=CONFIRMATION_ID))
    assert error.value.status_code == 409


def test_preview_creates_user_cart_scoped_expiring_confirmation_and_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    class PreviewDatabase:
        def __init__(self) -> None:
            self.inserted: list[dict[str, object]] = []
            self.expired_ids: list[object] = []

        def table(self, _name: str) -> "PreviewQuery":
            return PreviewQuery(self)

    class PreviewQuery:
        def __init__(self, db: PreviewDatabase) -> None:
            self.db = db
            self.action = "select"
            self.payload: dict[str, object] = {}
            self.ids: list[object] = []

        def select(self, _columns: str) -> "PreviewQuery":
            return self

        def eq(self, _column: str, _value: object) -> "PreviewQuery":
            return self

        def is_(self, _column: str, _value: str) -> "PreviewQuery":
            return self

        def update(self, values: dict[str, object]) -> "PreviewQuery":
            self.action = "update"
            self.payload = values
            return self

        def in_(self, _column: str, values: list[object]) -> "PreviewQuery":
            self.ids = values
            return self

        def insert(self, values: dict[str, object]) -> "PreviewQuery":
            self.action = "insert"
            self.payload = values
            return self

        def execute(self) -> Response:
            if self.action == "insert":
                self.db.inserted.append(self.payload)
                return Response([{"id": str(uuid4())}])
            if self.action == "update":
                self.db.expired_ids.extend(self.ids)
                return Response()
            return Response([{"id": "previous-confirmation"}])

    database = PreviewDatabase()
    monkeypatch.setattr(order_service, "get_supabase", lambda: database)
    monkeypatch.setattr(order_service.cart_service, "get_cart", lambda _user, _profile: {
        "cart_id": CART_ID,
        "restaurant": {"id": "R001", "name": "Kitchen", "city": "Bengaluru", "is_open": True},
        "items": [{"id": "cart-line", "dish_id": "D0001", "name": "Dosa", "quantity": 1, "unit_price": 150.0, "line_total": 150.0, "allergens": [], "eta_minutes": 20, "distance_km": 2.0}],
        "subtotal": 150.0, "total": 150.0, "eta_minutes": 20, "within_budget": True,
    })
    monkeypatch.setattr(order_service.cart_service, "_active_cart", lambda _user: {"id": CART_ID, "restaurant_id": "restaurant-uuid"})
    monkeypatch.setattr(order_service.cart_service, "_items_for", lambda _cart: [{
        "dish": {
            "name": "Dosa", "is_available": True, "diet_type": "veg",
            "diet_type_verified": True, "jain_friendly_verified": True,
            "allergens": [], "allergen_info_verified": True,
        }
    }])
    monkeypatch.setattr(order_service, "get_restaurant_by_uuid", lambda _restaurant: {"is_open": True, "city": "Bengaluru"})

    result = order_service.preview_order(
        USER_ID,
        {"diet": "veg", "allergens": [], "city": "Bengaluru"},
        OrderPreviewInput(delivery_address={"city": "Bengaluru", "street": "Test Road"}),
    )

    assert result["confirmation_id"]
    assert result["expires_in"] == 300
    assert result["expires_at"] > datetime.now(UTC).isoformat()
    assert database.expired_ids == ["previous-confirmation"]
    stored = database.inserted[0]
    assert stored["user_id"] == USER_ID
    assert stored["cart_id"] == CART_ID
    assert stored["purpose"] == "PREVIEW"
    assert stored["preview_snapshot"]["delivery_address"] == result["delivery_address"]
    assert stored["preview_snapshot"]["items"] == result["items"]
