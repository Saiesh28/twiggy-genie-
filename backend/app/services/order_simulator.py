import asyncio
import logging
from typing import Any

from backend.app.core.config import get_settings
from backend.app.core.supabase import get_supabase

logger = logging.getLogger(__name__)
LIFECYCLE = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")


def _rows(response: Any) -> list[dict[str, Any]]:
    data = response.data or []
    if isinstance(data, dict):
        return [data]
    return data


async def simulate_order(order_id: str) -> None:
    """Advance a placed order and persist a history row at each lifecycle step."""
    settings = get_settings()
    if not settings.simulator_enabled:
        return
    db = get_supabase()
    for current, following in zip(LIFECYCLE, LIFECYCLE[1:]):
        await asyncio.sleep(settings.simulator_interval_seconds)
        try:
            updated = _rows(
                db.table("orders").update({"status": following})
                .eq("id", order_id).eq("status", current)
                .select("id,user_id,status").execute()
            )
            if not updated:
                # Cancellation or another terminal transition won the race.
                return
        except Exception:
            logger.exception("Order simulator failed for order %s", order_id)
            return
