from pydantic import BaseModel, ConfigDict

from backend.app.schemas.commerce import (
    CartResponse,
    MenuResponse,
    OrderPlacementResponse,
    OrderPreviewResponse,
    RestaurantSearchResponse,
)


class ToolError(BaseModel):
    code: str
    message: str
    details: dict[str, object] | None = None


class SearchRestaurantsToolOutput(BaseModel):
    ok: bool
    data: RestaurantSearchResponse | None = None
    error: ToolError | None = None


class GetMenuToolOutput(BaseModel):
    ok: bool
    data: MenuResponse | None = None
    error: ToolError | None = None


class AddToCartToolOutput(BaseModel):
    ok: bool
    data: CartResponse | None = None
    error: ToolError | None = None


class ViewCartToolOutput(BaseModel):
    ok: bool
    data: CartResponse | None = None
    error: ToolError | None = None


class PreviewOrderToolOutput(BaseModel):
    ok: bool
    data: OrderPreviewResponse | None = None
    error: ToolError | None = None


class PlaceOrderToolOutput(BaseModel):
    ok: bool
    data: OrderPlacementResponse | None = None
    error: ToolError | None = None


class TrackOrderData(BaseModel):
    model_config = ConfigDict(extra="allow")

    order: dict[str, object]
    events: list[dict[str, object]]


class TrackOrderToolOutput(BaseModel):
    ok: bool
    data: TrackOrderData | None = None
    error: ToolError | None = None


class CancelOrderToolOutput(BaseModel):
    ok: bool
    data: dict[str, object] | None = None
    error: ToolError | None = None
