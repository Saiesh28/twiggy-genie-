import asyncio
from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from mcp.server.auth.provider import AccessToken
import app.mcp.auth as mcp_auth
import app.mcp.tools as tool_module
from app.mcp.server import mcp_server
from app.mcp.tools import CommerceTools
from backend.app.main import app as fastapi_app
from backend.app.services.auth_service import AuthContext

USER_ID = UUID("d2b2c37f-2c89-4e20-8de1-985f23165fa8")
PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}


@pytest.fixture
def tools(monkeypatch: pytest.MonkeyPatch) -> CommerceTools:
    monkeypatch.setattr(
        tool_module,
        "authenticated_context",
        lambda: AuthContext(USER_ID, "verified-token", "twiggy", PROFILE),
    )
    return CommerceTools()


def test_server_registers_exactly_eight_typed_tools() -> None:
    tools = asyncio.run(mcp_server.list_tools())
    assert {tool.name for tool in tools} == {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
    assert len(tools) == 8
    assert all(tool.input_schema and tool.output_schema for tool in tools)
    assert all("user_id" not in tool.input_schema.get("properties", {}) for tool in tools)


@pytest.mark.asyncio
async def test_search_restaurants_calls_service_with_verified_profile(tools: CommerceTools, monkeypatch: pytest.MonkeyPatch) -> None:
    observed: dict[str, object] = {}

    def search(profile: dict[str, object], **filters: object) -> list[dict[str, object]]:
        observed.update(profile=profile, filters=filters)
        return []

    monkeypatch.setattr(tool_module.restaurant_service, "search_restaurants", search)
    output = await tools.search_restaurants(city="Pune", diet="jain", max_price=250)
    assert output.ok and output.data is not None and output.data.count == 0
    assert output.data.notice == tool_module.restaurant_service.SEARCH_NO_MATCH_NOTICE
    assert observed["profile"]["allergens"] == ["peanut"]
    assert observed["profile"]["diet"] == "jain"
    assert observed["filters"]["city"] == "Pune"


@pytest.mark.asyncio
async def test_tool_errors_are_returned_as_structured_messages(tools: CommerceTools, monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable(*_args: object, **_kwargs: object) -> list[dict[str, object]]:
        raise HTTPException(status_code=409, detail="Restaurant is currently closed")

    monkeypatch.setattr(tool_module.restaurant_service, "search_restaurants", unavailable)
    output = await tools.search_restaurants(city="Pune")
    assert not output.ok
    assert output.error is not None
    assert output.error.code == "conflict"
    assert output.error.message == "Restaurant is currently closed"


@pytest.mark.asyncio
async def test_tool_preserves_structured_safety_errors(tools: CommerceTools, monkeypatch: pytest.MonkeyPatch) -> None:
    detail = {
        "code": "SAFETY_VALIDATION_FAILED",
        "errors": [{"code": "DIET_RESTRICTION", "field": "diet", "message": "Dish is incompatible."}],
    }

    def reject(*_args: object, **_kwargs: object) -> list[dict[str, object]]:
        raise HTTPException(status_code=422, detail=detail)

    monkeypatch.setattr(tool_module.restaurant_service, "search_restaurants", reject)
    output = await tools.search_restaurants(city="Pune")

    assert not output.ok and output.error is not None
    assert output.error.code == "SAFETY_VALIDATION_FAILED"
    assert output.error.details == detail


@pytest.mark.asyncio
async def test_get_menu_calls_service(tools: CommerceTools, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool_module.restaurant_service, "get_menu", lambda restaurant_id, profile: {
        "restaurant": {"id": restaurant_id, "name": "Kitchen", "city": "Bengaluru", "cuisine": "South Indian", "is_open": True},
        "items": [],
    })
    output = await tools.get_menu("R001")
    assert output.ok and output.data is not None
    assert output.data.restaurant["id"] == "R001"


@pytest.mark.asyncio
async def test_add_to_cart_calls_owner_scoped_service(tools: CommerceTools, monkeypatch: pytest.MonkeyPatch) -> None:
    observed: dict[str, object] = {}

    def mutate(user_id: str, profile: dict[str, object], mutation: object) -> dict[str, object]:
        observed.update(user_id=user_id, profile=profile, mutation=mutation)
        return {"cart_id": None, "restaurant": None, "items": [], "subtotal": 0, "total": 0}

    monkeypatch.setattr(tool_module.cart_service, "mutate_cart", mutate)
    output = await tools.add_to_cart("D0001", quantity=2, allow_unverified_allergens=True)
    assert output.ok
    assert observed["user_id"] == str(USER_ID)
    assert observed["mutation"].dish_id == "D0001"
    assert observed["mutation"].quantity == 2
    assert observed["mutation"].allow_unverified_allergens is True


@pytest.mark.asyncio
async def test_view_cart_calls_service_with_authenticated_identity(tools: CommerceTools, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(tool_module.cart_service, "get_cart", lambda user_id, profile: (
        seen.append((user_id, profile)) or {"cart_id": None, "restaurant": None, "items": [], "subtotal": 0, "total": 0}
    ))
    output = await tools.view_cart()
    assert output.ok and seen[0][0] == str(USER_ID)


@pytest.mark.asyncio
async def test_preview_order_calls_service_and_returns_confirmation(tools: CommerceTools, monkeypatch: pytest.MonkeyPatch) -> None:
    observed: dict[str, object] = {}

    def preview(user_id: str, profile: dict[str, object], request: object) -> dict[str, object]:
        observed.update(user_id=user_id, profile=profile, request=request)
        return {
            "confirmation_id": "f8c11794-1c93-4f83-9ba1-5f8b86d7f34a",
            "expires_in": 300,
            "expires_at": "2026-12-26T12:05:00+00:00",
            "delivery_address": {"city": "Bengaluru"},
            "restaurant": {"id": "R001", "name": "Kitchen", "city": "Bengaluru", "is_open": True},
            "items": [], "subtotal": 0, "delivery_fee": 0, "total": 0,
            "eta_minutes": 10, "within_budget": True, "approval_required": False,
        }

    monkeypatch.setattr(tool_module.order_service, "preview_order", preview)
    output = await tools.preview_order(delivery_address={"city": "Bengaluru"})
    assert output.ok and output.data is not None
    assert observed["user_id"] == str(USER_ID)
    assert observed["request"].delivery_address == {"city": "Bengaluru"}


@pytest.mark.asyncio
async def test_place_order_requires_and_forwards_confirmation(tools: CommerceTools, monkeypatch: pytest.MonkeyPatch) -> None:
    observed: dict[str, object] = {}

    def place(user_id: str, profile: dict[str, object], request: object) -> dict[str, object]:
        observed.update(user_id=user_id, request=request)
        return {"placed": False, "code": "SECOND_CONFIRMATION_REQUIRED", "second_confirmation_id": "second", "total": 2200}

    monkeypatch.setattr(tool_module.order_service, "place_order", place)
    output = await tools.place_order("first", "second", allow_unverified_allergens=True)
    assert output.ok and output.data is not None and not output.data.placed
    assert observed["user_id"] == str(USER_ID)
    assert observed["request"].confirmation_id == "first"
    assert observed["request"].second_confirmation_id == "second"
    assert observed["request"].allow_unverified_allergens is True


@pytest.mark.asyncio
async def test_track_order_scopes_latest_and_detail_to_authenticated_user(tools: CommerceTools, monkeypatch: pytest.MonkeyPatch) -> None:
    observed: list[tuple[str, object]] = []
    monkeypatch.setattr(tool_module.order_service, "list_orders", lambda user_id, limit: (
        observed.append(("list", user_id)) or [{"id": "owned-order"}]
    ))
    monkeypatch.setattr(tool_module.order_service, "get_order", lambda user_id, order_id: (
        observed.append(("get", (user_id, order_id))) or {"id": order_id, "status": "PLACED"}
    ))
    monkeypatch.setattr(tool_module.order_service, "order_events", lambda user_id, order_id: [])
    output = await tools.track_order()
    assert output.ok and output.data is not None
    assert observed == [("list", str(USER_ID)), ("get", (str(USER_ID), "owned-order"))]


@pytest.mark.asyncio
async def test_cancel_order_calls_owner_scoped_service(tools: CommerceTools, monkeypatch: pytest.MonkeyPatch) -> None:
    observed: list[tuple[str, str]] = []
    monkeypatch.setattr(tool_module.order_service, "cancel_order", lambda user_id, order_id: (
        observed.append((user_id, order_id)) or {"id": order_id, "status": "CANCELLED"}
    ))
    output = await tools.cancel_order("owned-order")
    assert output.ok
    assert observed == [(str(USER_ID), "owned-order")]


def test_mcp_http_endpoint_requires_bearer_authentication() -> None:
    with TestClient(fastapi_app, base_url="http://127.0.0.1") as client:
        get_response = client.get("/mcp", headers={"Accept": "text/event-stream"})
        post_response = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
    assert get_response.status_code == 401
    assert post_response.status_code == 401


@pytest.mark.asyncio
async def test_token_verifier_derives_subject_from_verified_auth_service(monkeypatch: pytest.MonkeyPatch) -> None:
    verified = AuthContext(USER_ID, "valid", "twiggy", PROFILE)
    monkeypatch.setattr(mcp_auth, "authenticate_bearer", lambda _token: verified)
    result = await mcp_auth.TwiggyTokenVerifier().verify_token("signed-token")
    assert result is not None
    assert result.subject == str(USER_ID)
    assert result.claims == {"profile": PROFILE, "token_kind": "twiggy"}


@pytest.mark.asyncio
async def test_token_verifier_rejects_invalid_bearer(monkeypatch: pytest.MonkeyPatch) -> None:
    def reject(_token: str) -> AuthContext:
        raise HTTPException(status_code=401, detail="bad token")

    monkeypatch.setattr(mcp_auth, "authenticate_bearer", reject)
    assert await mcp_auth.TwiggyTokenVerifier().verify_token("invalid") is None


def test_tool_identity_comes_from_verified_subject_not_claimed_user_id(monkeypatch: pytest.MonkeyPatch) -> None:
    other_user = "5a0a2aec-7cab-47fe-9bc4-8694bd122c9d"
    token = AccessToken(
        token="verified",
        client_id="twiggy-client",
        scopes=["commerce"],
        subject=str(USER_ID),
        claims={"user_id": other_user, "profile": PROFILE},
    )
    monkeypatch.setattr(mcp_auth, "get_access_token", lambda: token)
    assert mcp_auth.authenticated_context().user_id == USER_ID


def test_user_id_is_not_an_llm_tool_argument() -> None:
    import inspect

    for name in (
        "search_restaurants", "get_menu", "add_to_cart", "view_cart",
        "preview_order", "place_order", "track_order", "cancel_order",
    ):
        assert "user_id" not in inspect.signature(getattr(CommerceTools, name)).parameters
