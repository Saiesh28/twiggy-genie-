from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.schemas.auth import Diet


class RestaurantSummary(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    is_open: bool
    rating: float | None = None
    price_band: int | None = None
    distance_km: float | None = None
    eta_minutes: int | None = None
    matching_dishes: list[dict[str, object]] = Field(default_factory=list)


class DishResponse(BaseModel):
    id: str
    restaurant_id: str
    name: str
    diet_type: Diet
    jain_friendly: bool
    spice_level: int | None = None
    allergens: list[str] = Field(default_factory=list)
    price: float
    prep_minutes: int | None = None
    rating: float | None = None
    eta_minutes: int | None = None
    distance_km: float | None = None


class RestaurantSearchResponse(BaseModel):
    items: list[RestaurantSummary]
    count: int
    notice: str | None = None
    unverified_candidates: list[dict[str, object]] = Field(default_factory=list)


class MenuResponse(BaseModel):
    restaurant: dict[str, object]
    items: list[DishResponse]
    notice: str | None = None


class CartLineResponse(BaseModel):
    id: str
    dish_id: str
    name: str
    quantity: int
    unit_price: float
    line_total: float
    allergens: list[str] = Field(default_factory=list)
    allergen_info_verified: bool = False
    unverified_allergen_acknowledged: bool = False
    eta_minutes: int
    distance_km: float


class CartResponse(BaseModel):
    cart_id: str | None
    restaurant: dict[str, object] | None = None
    items: list[CartLineResponse] = Field(default_factory=list)
    subtotal: float
    total: float
    eta_minutes: int | None = None
    budget: int | None = None
    within_budget: bool | None = None


class OrderPreviewResponse(BaseModel):
    confirmation_id: str
    expires_in: int
    expires_at: str
    delivery_address: dict[str, object]
    restaurant: dict[str, object]
    items: list[CartLineResponse]
    subtotal: float
    delivery_fee: float
    total: float
    eta_minutes: int
    budget: int | None = None
    within_budget: bool
    approval_required: bool
    unverified_allergen_items: list[dict[str, object]] = Field(default_factory=list)


class OrderPlacementResponse(BaseModel):
    placed: bool
    code: str | None = None
    message: str | None = None
    second_confirmation_id: str | None = None
    order_id: str | None = None
    status: str | None = None
    total: float | None = None
    total_amount: float | None = None
    placed_at: str | None = None
    eta_minutes: int | None = None


class OrderListResponse(BaseModel):
    items: list[dict[str, object]]
    count: int


class CartItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str
    quantity: int = Field(default=1, ge=0, le=99)
    mode: Literal["add", "set", "swap"] = "add"
    replace_dish_id: str | None = None
    allow_unverified_allergens: bool = False

    @model_validator(mode="after")
    def validate_mutation(self) -> "CartItemInput":
        if self.mode == "swap" and not self.replace_dish_id:
            raise ValueError("replace_dish_id is required for swap")
        if self.mode == "add" and self.quantity < 1:
            raise ValueError("add quantity must be at least 1")
        return self


class OrderPreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delivery_address: dict[str, object] | None = None


class OrderPlacementInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str
    second_confirmation_id: str | None = None
    allow_unverified_allergens: bool = False


class OrderSummary(BaseModel):
    order_id: str
    status: str
    total_amount: float
    placed_at: str | None = None
