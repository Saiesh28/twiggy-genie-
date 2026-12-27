import asyncio
import logging
from collections.abc import Callable
from typing import Annotated, Any, Literal, TypeVar

from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel, Field, ValidationError

from backend.app.mcp.auth import authenticated_context
from backend.app.schemas.auth import Diet
from backend.app.schemas.commerce import CartItemInput, OrderPlacementInput, OrderPreviewInput
from backend.app.schemas.mcp import (
    AddToCartToolOutput,
    CancelOrderToolOutput,
    GetMenuToolOutput,
    PlaceOrderToolOutput,
    PreviewOrderToolOutput,
    SearchRestaurantsToolOutput,
    TrackOrderToolOutput,
    ViewCartToolOutput,
)
from backend.app.services import cart_service, order_service, restaurant_service
from backend.app.services.auth_service import AuthContext
from backend.app.services.order_simulator import simulate_order

logger = logging.getLogger(__name__)
_OutputT = TypeVar("_OutputT", bound=BaseModel)


class CommerceTools:
    """MCP adapter that passes verified identity into the existing commerce services."""

    def __init__(self) -> None:
        self._simulator_tasks: set[asyncio.Task[None]] = set()

    async def _run(
        self,
        output_type: type[_OutputT],
        operation: Callable[[AuthContext], Any],
    ) -> _OutputT:
        try:
            principal = authenticated_context()
            data = await asyncio.to_thread(operation, principal)
            return output_type(ok=True, data=data)
        except HTTPException as exc:
            code = {
                401: "unauthorized",
                404: "not_found",
                409: "conflict",
                422: "validation_error",
            }.get(exc.status_code, "request_failed")
            if isinstance(exc.detail, dict):
                detail_code = exc.detail.get("code")
                detail_message = exc.detail.get("message")
                return output_type(
                    ok=False,
                    error={
                        "code": str(detail_code) if detail_code else code,
                        "message": str(detail_message) if detail_message else "Request validation failed",
                        "details": exc.detail,
                    },
                )
            detail = exc.detail if isinstance(exc.detail, str) else "Request could not be completed"
            return output_type(ok=False, error={"code": code, "message": detail})
        except ValidationError as exc:
            return output_type(ok=False, error={"code": "validation_error", "message": str(exc)})
        except ValueError as exc:
            return output_type(ok=False, error={"code": "validation_error", "message": str(exc)})
        except Exception:
            logger.exception("MCP commerce tool failed")
            return output_type(
                ok=False,
                error={"code": "service_error", "message": "The commerce service could not complete this request"},
            )

    def register(self, server: MCPServer[Any]) -> None:
        server.add_tool(
            self.search_restaurants,
            name="search_restaurants",
            description=(
                "Find open restaurants with compatible available dishes. Filters use the authenticated user's profile. "
                "If no results are returned, report the notice: no matching safety-verified dish was found; "
                "do not claim that no restaurants are open."
            ),
        )
        server.add_tool(
            self.get_menu,
            name="get_menu",
            description=(
                "Get a restaurant's available menu filtered against the authenticated user's diet and allergens. "
                "Use its restaurant ID or exact catalogue name. If the restaurant is returned with no items, "
                "report the notice and do not recommend unverified dishes."
            ),
        )
        server.add_tool(
            self.add_to_cart,
            name="add_to_cart",
            description=(
                "Add, set, remove, or swap a dish in the authenticated user's single-restaurant cart. "
                "For a catalog candidate whose only unknown safety field is allergen information, "
                "set allow_unverified_allergens=true only after the user explicitly agrees to the warning."
            ),
        )
        server.add_tool(
            self.view_cart,
            name="view_cart",
            description="View only the authenticated user's cart, current database prices, totals, and ETA.",
        )
        server.add_tool(
            self.preview_order,
            name="preview_order",
            description="Create an expiring, single-use confirmation bound to an immutable cart and address snapshot.",
        )
        server.add_tool(
            self.place_order,
            name="place_order",
            description="Place an order only with the valid confirmation returned from preview_order.",
        )
        server.add_tool(
            self.track_order,
            name="track_order",
            description="Track an order owned by the authenticated user, or the latest owned order when no ID is given.",
        )
        server.add_tool(
            self.cancel_order,
            name="cancel_order",
            description="Cancel an owned order while it is still PLACED or ACCEPTED.",
        )

    async def search_restaurants(
        self,
        city: str | None = None,
        cuisine: str | None = None,
        diet: Diet | None = None,
        query: str | None = None,
        min_price: Annotated[float | None, Field(ge=0)] = None,
        max_price: Annotated[float | None, Field(ge=0)] = None,
        min_rating: Annotated[float | None, Field(ge=0, le=5)] = None,
        max_eta_minutes: Annotated[int | None, Field(ge=1, le=360)] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> SearchRestaurantsToolOutput:
        def operation(user: AuthContext) -> dict[str, Any]:
            profile = dict(user.profile)
            if diet is not None:
                profile["diet"] = diet
            unverified_candidates: list[dict[str, Any]] = []
            results = restaurant_service.search_restaurants(
                profile,
                city=city,
                cuisine=cuisine,
                query_text=query,
                min_price=min_price,
                max_price=max_price,
                min_rating=min_rating,
                max_eta_minutes=max_eta_minutes,
                limit=limit,
                unverified_candidates=unverified_candidates,
            )
            return {
                "items": results,
                "count": len(results),
                "notice": restaurant_service.SEARCH_NO_MATCH_NOTICE if not results else None,
                "unverified_candidates": unverified_candidates if not results else [],
            }

        return await self._run(SearchRestaurantsToolOutput, operation)

    async def get_menu(self, restaurant_id: str, diet: Diet | None = None) -> GetMenuToolOutput:
        def operation(user: AuthContext) -> dict[str, Any]:
            profile = dict(user.profile)
            if diet is not None:
                profile["diet"] = diet
            return restaurant_service.get_menu(restaurant_id, profile)

        return await self._run(GetMenuToolOutput, operation)

    async def add_to_cart(
        self,
        dish_id: str,
        quantity: Annotated[int, Field(ge=0, le=99)] = 1,
        mode: Literal["add", "set", "swap"] = "add",
        replace_dish_id: str | None = None,
        allow_unverified_allergens: bool = False,
    ) -> AddToCartToolOutput:
        def operation(user: AuthContext) -> dict[str, Any]:
            mutation = CartItemInput(
                dish_id=dish_id,
                quantity=quantity,
                mode=mode,
                replace_dish_id=replace_dish_id,
                allow_unverified_allergens=allow_unverified_allergens,
            )
            return cart_service.mutate_cart(str(user.user_id), user.profile, mutation)

        return await self._run(AddToCartToolOutput, operation)

    async def view_cart(self) -> ViewCartToolOutput:
        return await self._run(
            ViewCartToolOutput,
            lambda user: cart_service.get_cart(str(user.user_id), user.profile),
        )

    async def preview_order(
        self,
        delivery_address: dict[str, object] | None = None,
    ) -> PreviewOrderToolOutput:
        def operation(user: AuthContext) -> dict[str, Any]:
            request = OrderPreviewInput(delivery_address=delivery_address)
            return order_service.preview_order(str(user.user_id), user.profile, request)

        return await self._run(PreviewOrderToolOutput, operation)

    async def place_order(
        self,
        confirmation_id: str,
        second_confirmation_id: str | None = None,
        allow_unverified_allergens: bool = False,
    ) -> PlaceOrderToolOutput:
        result = await self._run(
            PlaceOrderToolOutput,
            lambda user: order_service.place_order(
                str(user.user_id),
                user.profile,
                OrderPlacementInput(
                    confirmation_id=confirmation_id,
                    second_confirmation_id=second_confirmation_id,
                    allow_unverified_allergens=allow_unverified_allergens,
                ),
            ),
        )
        if result.ok and result.data and result.data.placed and result.data.order_id:
            task = asyncio.create_task(simulate_order(result.data.order_id))
            self._simulator_tasks.add(task)
            task.add_done_callback(self._simulator_tasks.discard)
        return result

    async def track_order(self, order_id: str | None = None) -> TrackOrderToolOutput:
        def operation(user: AuthContext) -> dict[str, Any]:
            selected_id = order_id
            if selected_id is None:
                latest = order_service.list_orders(str(user.user_id), limit=1)
                if not latest:
                    raise HTTPException(status_code=404, detail="No orders found for this user")
                selected_id = str(latest[0]["id"])
            order = order_service.get_order(str(user.user_id), selected_id)
            events = order_service.order_events(str(user.user_id), selected_id)
            return {"order": order, "events": events}

        return await self._run(TrackOrderToolOutput, operation)

    async def cancel_order(self, order_id: str) -> CancelOrderToolOutput:
        return await self._run(
            CancelOrderToolOutput,
            lambda user: order_service.cancel_order(str(user.user_id), order_id),
        )
