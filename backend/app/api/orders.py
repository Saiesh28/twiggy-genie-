import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from fastapi.responses import StreamingResponse

from backend.app.api.dependencies import require_user
from backend.app.schemas.commerce import (
    OrderListResponse,
    OrderPlacementInput,
    OrderPlacementResponse,
    OrderPreviewInput,
    OrderPreviewResponse,
)
from backend.app.services import order_service
from backend.app.services.auth_service import AuthContext
from backend.app.services.order_simulator import simulate_order

router = APIRouter()


@router.post("/api/orders/preview", response_model=OrderPreviewResponse)
def preview(
    request: OrderPreviewInput,
    user: AuthContext = Depends(require_user),
) -> dict[str, object]:
    return order_service.preview_order(str(user.user_id), user.profile, request)


@router.post("/api/orders", response_model=OrderPlacementResponse)
def place(
    request: OrderPlacementInput,
    background_tasks: BackgroundTasks,
    user: AuthContext = Depends(require_user),
) -> dict[str, object]:
    result = order_service.place_order(str(user.user_id), user.profile, request)
    if result.get("placed"):
        background_tasks.add_task(simulate_order, str(result["order_id"]))
    return result


@router.get("/api/orders", response_model=OrderListResponse)
def list_mine(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthContext = Depends(require_user),
) -> dict[str, object]:
    items = order_service.list_orders(str(user.user_id), limit, offset)
    return {"items": items, "count": len(items)}


@router.get("/api/orders/{order_id}/events")
async def order_event_stream(
    order_id: str,
    user: AuthContext = Depends(require_user),
) -> StreamingResponse:
    # Ownership is checked before opening the stream and again on every poll.
    order_service.get_order(str(user.user_id), order_id)

    async def events() -> AsyncIterator[str]:
        seen: set[tuple[str, str]] = set()
        deadline = asyncio.get_running_loop().time() + 75
        while asyncio.get_running_loop().time() < deadline:
            order = order_service.get_order(str(user.user_id), order_id)
            for event in order_service.order_events(str(user.user_id), order_id):
                key = (str(event.get("status")), str(event.get("created_at")))
                if key in seen:
                    continue
                seen.add(key)
                yield f"event: status\ndata: {json.dumps(event, separators=(',', ':'))}\n\n"
            if order.get("status") in {"DELIVERED", "CANCELLED"}:
                break
            yield ": keep-alive\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/api/orders/{order_id}")
def get_one(order_id: str, user: AuthContext = Depends(require_user)) -> dict[str, object]:
    return order_service.get_order(str(user.user_id), order_id)


@router.post("/api/orders/{order_id}/cancel")
def cancel(order_id: str, user: AuthContext = Depends(require_user)) -> dict[str, object]:
    return order_service.cancel_order(str(user.user_id), order_id)
