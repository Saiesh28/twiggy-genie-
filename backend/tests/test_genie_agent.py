import json
from collections import defaultdict, deque
from typing import Any

import pytest

from backend.app.agent.mcp_client import MCPToolClient, REQUIRED_TOOL_NAMES
from backend.app.agent.models import ExplicitOrderApproval, GenieChatRequest
from backend.app.agent.service import GenieAgent
from backend.app.core.config import Settings

PROFILE = {
    "diet": "veg",
    "allergens": ["peanut"],
    "city": "Bengaluru",
    "budget": 1000,
}


def function_call(name: str, arguments: dict[str, Any], call_id: str = "call-1") -> dict[str, Any]:
    return {
        "type": "function_call",
        "call_id": call_id,
        "name": name,
        "arguments": json.dumps(arguments),
    }


def text_response(text: str) -> dict[str, Any]:
    return {
        "status": "completed",
        "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
        "output_text": text,
    }


def call_response(name: str, arguments: dict[str, Any], text: str) -> list[dict[str, Any]]:
    return [
        {
            "status": "completed",
            "output": [function_call(name, arguments)],
            "output_text": "",
        },
        text_response(text),
    ]


class FakeResponses:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = deque(responses)
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> dict[str, Any]:
        self.requests.append(kwargs)
        if not self.responses:
            raise AssertionError("Unexpected OpenAI Responses API request")
        return self.responses.popleft()


class FakeOpenAI:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = FakeResponses(responses)


class FakeMCPClient:
    def __init__(self, calls: list[tuple[str, dict[str, Any]]], results: dict[str, deque[dict[str, Any]]]) -> None:
        self.calls = calls
        self.results = results
        self.tools_for_model = [
            {"type": "function", "name": name, "parameters": {"type": "object", "properties": {}}}
            for name in sorted(REQUIRED_TOOL_NAMES - {"place_order"})
        ]

    async def __aenter__(self) -> "FakeMCPClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def prepare_arguments(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        prepared = dict(arguments)
        if name in {"search_restaurants", "get_menu"}:
            prepared["diet"] = PROFILE["diet"]
        return prepared

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, dict(arguments)))
        if self.results[name]:
            return self.results[name].popleft()
        return {"ok": True, "data": {}}


class FakeMCPFactory:
    def __init__(self, results: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.results = defaultdict(deque)
        for name, values in (results or {}).items():
            self.results[name].extend(values)

    def __call__(self, **_kwargs: Any) -> FakeMCPClient:
        return FakeMCPClient(self.calls, self.results)


def make_agent(
    responses: list[dict[str, Any]],
    *,
    mcp_factory: FakeMCPFactory | None = None,
    max_tool_calls: int = 8,
) -> tuple[GenieAgent, FakeOpenAI, FakeMCPFactory]:
    openai = FakeOpenAI(responses)
    factory = mcp_factory or FakeMCPFactory()
    settings = Settings(
        openai_api_key="test-key",
        genie_mcp_url="http://127.0.0.1:8000/mcp",
        genie_openai_model="test-model",
        genie_max_tool_calls=max_tool_calls,
        genie_request_timeout_seconds=1,
        genie_conversation_ttl_seconds=3600,
    )
    return GenieAgent(settings=settings, openai_client=openai, mcp_client_factory=factory), openai, factory


@pytest.mark.asyncio
async def test_multi_turn_keeps_history_for_cart_edits_and_sets_exact_quantity() -> None:
    responses = (
        call_response("view_cart", {}, "The cart has one dosa.")
        + call_response(
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 2, "mode": "set"},
            "Updated the dosa quantity to two.",
        )
    )
    agent, openai, mcp = make_agent(responses)

    first = await agent.chat(
        user_id="user-1",
        access_token="token",
        profile=PROFILE,
        request=GenieChatRequest(message="Show my cart"),
    )
    second = await agent.chat(
        user_id="user-1",
        access_token="token",
        profile=PROFILE,
        request=GenieChatRequest(conversation_id=first.conversation_id, message="Make it two"),
    )

    assert first.message == "The cart has one dosa."
    assert second.message == "Updated the dosa quantity to two."
    assert [name for name, _ in mcp.calls] == ["view_cart", "add_to_cart"]
    assert mcp.calls[1][1] == {"dish_id": "D0001", "quantity": 2, "mode": "set"}
    second_model_input = openai.responses.requests[2]["input"]
    assert any(item.get("role") == "user" and item.get("content") == "Show my cart" for item in second_model_input)
    assert any(item.get("role") == "user" and item.get("content") == "Make it two" for item in second_model_input)


@pytest.mark.asyncio
async def test_replacement_uses_menu_and_swap_tool_for_less_spicy_item() -> None:
    responses = (
        call_response("get_menu", {"restaurant_id": "R001"}, "I found a milder dish.")
        + call_response(
            "add_to_cart",
            {
                "dish_id": "D0002",
                "replace_dish_id": "D0001",
                "quantity": 2,
                "mode": "swap",
            },
            "Replaced it with a milder option.",
        )
    )
    agent, _, mcp = make_agent(responses)
    first = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(message="Replace paneer with something less spicy"),
    )
    second = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(conversation_id=first.conversation_id, message="Use the milder option"),
    )

    assert second.message == "Replaced it with a milder option."
    assert mcp.calls == [
        ("get_menu", {"restaurant_id": "R001", "diet": "veg"}),
        ("add_to_cart", {
            "dish_id": "D0002", "replace_dish_id": "D0001", "quantity": 2, "mode": "swap",
        }),
    ]


@pytest.mark.asyncio
async def test_asks_for_one_clarification_without_mutating_cart() -> None:
    agent, _, mcp = make_agent([text_response("Which restaurant should I use?")])
    response = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(message="Order food"),
    )

    assert response.message == "Which restaurant should I use?"
    assert response.tool_traces == []
    assert mcp.calls == []


@pytest.mark.asyncio
async def test_unverified_allergen_search_requires_yes_before_cart_add() -> None:
    result = {
        "ok": True,
        "data": {
            "items": [],
            "count": 0,
            "notice": "No matching safety-verified dishes were found.",
            "unverified_candidates": [{
                "id": "D0005",
                "name": "Idli Sambar",
                "restaurant_id": "R001",
                "restaurant_name": "Chaat Hub 1",
                "city": "Bengaluru",
                "cuisine": "South Indian",
                "catalog_is_open": True,
                "unverified_fields": ["allergen information"],
            }],
        },
    }
    factory = FakeMCPFactory({
        "search_restaurants": [result],
        "add_to_cart": [{"ok": True, "data": {"cart_id": "cart-1", "items": []}}],
    })
    call = {"status": "completed", "output": [function_call("search_restaurants", {"query": "idli sambar"})]}
    agent, openai, _ = make_agent([call], mcp_factory=factory)

    response = await agent.chat(
        user_id="user-1",
        access_token="token",
        profile=PROFILE,
        request=GenieChatRequest(message="I like Idli Sambar"),
    )

    assert "Idli Sambar" in response.message
    assert "Chaat Hub 1" in response.message
    assert "may contain allergens" in response.message
    assert "Would you like me to add this exact dish" in response.message
    assert len(openai.responses.requests) == 1

    consented = await agent.chat(
        user_id="user-1",
        access_token="token",
        profile=PROFILE,
        request=GenieChatRequest(conversation_id=response.conversation_id, message="yes"),
    )

    assert "flagged as unverified" in consented.message
    assert factory.calls[-1] == (
        "add_to_cart",
        {"dish_id": "D0005", "quantity": 1, "mode": "add", "allow_unverified_allergens": True},
    )
    assert len(openai.responses.requests) == 1


@pytest.mark.asyncio
async def test_complete_preview_precedes_explicit_order_approval() -> None:
    preview = {
        "confirmation_id": "preview-123",
        "expires_at": "2099-12-26T12:00:00+00:00",
        "restaurant": {"name": "Dosa House"},
        "items": [{"name": "Masala Dosa", "quantity": 1, "unit_price": 150, "line_total": 150}],
        "subtotal": 150,
        "delivery_fee": 0,
        "total": 150,
        "delivery_address": {"city": "Bengaluru"},
        "approval_required": False,
    }
    factory = FakeMCPFactory({"preview_order": [{"ok": True, "data": preview}], "place_order": [{
        "ok": True,
        "data": {"placed": True, "order_id": "order-123", "total_amount": 150},
    }]})
    agent, openai, _ = make_agent(call_response("preview_order", {}, "Preview ready."), mcp_factory=factory)

    preview_response = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(message="Preview my cart"),
    )
    assert preview_response.cart_preview == preview
    assert preview_response.pending_approval is not None
    assert "cart preview" in preview_response.message.lower()
    assert "Masala Dosa" in preview_response.message
    assert "₹150.00" in preview_response.message
    assert "Bengaluru" in preview_response.message
    assert not any(name == "place_order" for name, _ in factory.calls)

    placed = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(
            conversation_id=preview_response.conversation_id,
            message="Confirm this order",
            confirmation=ExplicitOrderApproval(
                approved=True,
                preview_confirmation_id="preview-123",
            ),
        ),
    )

    assert placed.message == "Your order was placed successfully (order order-123)."
    assert [name for name, _ in factory.calls][-1] == "place_order"
    assert factory.calls[-1][1] == {
        "confirmation_id": "preview-123",
        "allow_unverified_allergens": False,
    }
    assert len(openai.responses.requests) == 2


@pytest.mark.asyncio
async def test_unverified_allergen_order_needs_preview_acknowledgement() -> None:
    preview = {
        "confirmation_id": "preview-unverified",
        "expires_at": "2099-12-26T12:00:00+00:00",
        "restaurant": {"name": "Kitchen"},
        "items": [{"dish_id": "D0005", "name": "Idli Sambar", "quantity": 1, "unit_price": 100, "line_total": 100}],
        "unverified_allergen_items": [{"dish_id": "D0005", "name": "Idli Sambar", "quantity": 1}],
        "subtotal": 100,
        "delivery_fee": 0,
        "total": 100,
        "delivery_address": {"city": "Bengaluru"},
        "approval_required": False,
    }
    factory = FakeMCPFactory({
        "preview_order": [{"ok": True, "data": preview}],
        "place_order": [{"ok": True, "data": {"placed": True, "order_id": "order-unverified"}}],
    })
    agent, _, _ = make_agent(call_response("preview_order", {}, "Review your cart."), mcp_factory=factory)
    preview_response = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(message="Preview my cart"),
    )

    rejected = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(
            conversation_id=preview_response.conversation_id,
            message="Confirm",
            confirmation=ExplicitOrderApproval(
                approved=True,
                preview_confirmation_id="preview-unverified",
            ),
        ),
    )
    assert rejected.error is not None
    assert rejected.error.code == "UNVERIFIED_ALLERGENS_CONFIRMATION_REQUIRED"
    assert not any(name == "place_order" for name, _ in factory.calls)

    placed = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(
            conversation_id=preview_response.conversation_id,
            message="Confirm with the warning acknowledged",
            confirmation=ExplicitOrderApproval(
                approved=True,
                preview_confirmation_id="preview-unverified",
                allow_unverified_allergens=True,
            ),
        ),
    )
    assert placed.message.endswith("order-unverified).")
    assert factory.calls[-1][1]["allow_unverified_allergens"] is True


@pytest.mark.asyncio
async def test_model_generated_placement_is_blocked_without_user_approval() -> None:
    agent, _, factory = make_agent(call_response(
        "place_order", {"confirmation_id": "invented"}, "The order is placed."
    ))
    response = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(message="Place my order"),
    )

    assert response.message == "Order placement requires the separate Confirm action for a current cart preview."
    assert response.tool_traces[0].error["code"] == "EXPLICIT_APPROVAL_REQUIRED"
    assert not any(name == "place_order" for name, _ in factory.calls)


@pytest.mark.asyncio
async def test_model_tool_calls_are_capped_per_request() -> None:
    response = {
        "status": "completed",
        "output": [
            function_call("view_cart", {}, "call-1"),
            function_call("track_order", {}, "call-2"),
        ],
        "output_text": "",
    }
    agent, _, factory = make_agent([response], max_tool_calls=1)

    result = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(message="Show my cart and recent order"),
    )

    assert result.error is None
    assert result.message.startswith("I reached the tool-call limit")
    assert len(factory.calls) == 1
    assert result.tool_traces[-1].error["code"] == "TOOL_CALL_LIMIT"


@pytest.mark.asyncio
async def test_orders_over_two_thousand_require_a_second_out_of_band_approval() -> None:
    preview = {
        "confirmation_id": "preview-high",
        "expires_at": "2099-12-26T12:00:00+00:00",
        "items": [{"name": "Feast", "quantity": 1, "unit_price": 2300, "line_total": 2300}],
        "total": 2300,
        "delivery_address": {"city": "Bengaluru"},
        "approval_required": True,
    }
    factory = FakeMCPFactory({
        "preview_order": [{"ok": True, "data": preview}],
        "place_order": [
            {"ok": True, "data": {
                "placed": False,
                "code": "SECOND_CONFIRMATION_REQUIRED",
                "second_confirmation_id": "second-456",
                "total": 2300,
            }},
            {"ok": True, "data": {"placed": True, "order_id": "order-high", "total_amount": 2300}},
        ],
    })
    agent, _, _ = make_agent(call_response("preview_order", {}, "Preview ready."), mcp_factory=factory)
    first_preview = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(message="Preview this order"),
    )
    first_approval = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(
            conversation_id=first_preview.conversation_id,
            message="Confirm",
            confirmation=ExplicitOrderApproval(approved=True, preview_confirmation_id="preview-high"),
        ),
    )

    assert first_approval.pending_approval is not None
    assert first_approval.pending_approval.second_confirmation_id == "second-456"
    assert first_approval.pending_approval.requires_renewed_confirmation is True
    assert "₹2,000" in first_approval.message

    final = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(
            conversation_id=first_preview.conversation_id,
            message="Confirm again",
            confirmation=ExplicitOrderApproval(
                approved=True,
                preview_confirmation_id="preview-high",
                second_confirmation_id="second-456",
            ),
        ),
    )

    assert final.message.endswith("order-high).")
    assert factory.calls[-1] == (
        "place_order",
        {
            "confirmation_id": "preview-high",
            "second_confirmation_id": "second-456",
            "allow_unverified_allergens": False,
        },
    )


@pytest.mark.asyncio
async def test_backend_safety_rejection_is_returned_and_never_retried_as_placement() -> None:
    safety_error = {
        "code": "SAFETY_VALIDATION_FAILED",
        "errors": [{"code": "DIET_RESTRICTION", "message": "Dish is not vegetarian."}],
    }
    factory = FakeMCPFactory({"add_to_cart": [{"ok": False, "error": safety_error}]})
    agent, openai, _ = make_agent(call_response(
        "add_to_cart", {"dish_id": "unsafe-meat", "quantity": 1}, "I attempted the cart change."
    ), mcp_factory=factory)
    response = await agent.chat(
        user_id="user-1", access_token="token", profile=PROFILE,
        request=GenieChatRequest(message="Add this dish"),
    )

    assert response.tool_traces[0].ok is False
    assert response.tool_traces[0].error == safety_error
    assert not any(name == "place_order" for name, _ in factory.calls)
    tool_output = next(
        item for item in openai.responses.requests[1]["input"]
        if item.get("type") == "function_call_output"
    )
    assert json.loads(tool_output["output"])["error"] == safety_error


def test_mcp_search_cannot_override_the_authenticated_diet() -> None:
    client = MCPToolClient(
        server_url="http://127.0.0.1:8000/mcp",
        bearer_token="token",
        profile={"diet": "veg"},
    )
    client._tool_definitions = {
        "search_restaurants": {"name": "search_restaurants"},
        "get_menu": {"name": "get_menu"},
    }

    assert client.prepare_arguments("search_restaurants", {"diet": "nonveg"}) == {"diet": "veg"}
    assert client.prepare_arguments("get_menu", {"restaurant_id": "R001", "diet": "jain"}) == {
        "restaurant_id": "R001", "diet": "veg",
    }


def test_mcp_search_can_preserve_a_narrower_conversational_diet() -> None:
    client = MCPToolClient(
        server_url="http://127.0.0.1:8000/mcp",
        bearer_token="token",
        profile={"diet": "nonveg"},
    )
    client._tool_definitions = {"search_restaurants": {"name": "search_restaurants"}}

    assert client.prepare_arguments("search_restaurants", {"diet": "veg"}) == {"diet": "veg"}
    assert client.prepare_arguments("search_restaurants", {"diet": "nonveg"}) == {"diet": "nonveg"}


@pytest.mark.asyncio
async def test_mcp_retries_reads_but_never_retries_mutating_tools() -> None:
    class SessionStub:
        def __init__(self) -> None:
            self.calls = 0

        async def call_tool(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError("read timeout")
            return {"structuredContent": {"ok": True, "data": {"items": []}}}

    client = MCPToolClient(
        server_url="http://127.0.0.1:8000/mcp",
        bearer_token="token",
        profile=PROFILE,
    )
    client._session = SessionStub()
    client._tool_definitions = {
        "view_cart": {"name": "view_cart"},
        "add_to_cart": {"name": "add_to_cart"},
    }

    read_result = await client.call_tool("view_cart", {})
    assert read_result == {"ok": True, "data": {"items": []}}
    assert client._session.calls == 2

    client._session = SessionStub()
    write_result = await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
    assert write_result["ok"] is False
    assert write_result["error"]["outcome_unknown"] is True
    assert client._session.calls == 1
