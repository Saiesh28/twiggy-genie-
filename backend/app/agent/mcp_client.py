import asyncio
import json
from contextlib import AsyncExitStack
from typing import Any

import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Implementation

REQUIRED_TOOL_NAMES = frozenset({
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
})
MODEL_TOOL_NAMES = REQUIRED_TOOL_NAMES - {"place_order"}
DIET_RESTRICTIVENESS = {"jain": 0, "veg": 1, "eggetarian": 2, "nonveg": 3}
READ_ONLY_TOOL_NAMES = frozenset({
    "search_restaurants",
    "get_menu",
    "view_cart",
    "track_order",
})


class MCPClientError(RuntimeError):
    """The configured Twiggy MCP endpoint is unavailable or incompatible."""


class MCPToolClient:
    """Reusable authenticated client for the existing Twiggy Streamable HTTP MCP server."""

    def __init__(
        self,
        *,
        server_url: str,
        bearer_token: str,
        profile: dict[str, Any],
        timeout_seconds: float = 30.0,
    ) -> None:
        self.server_url = server_url
        self.bearer_token = bearer_token
        self.profile = profile
        self.timeout_seconds = timeout_seconds
        self._stack = AsyncExitStack()
        self._session: ClientSession | None = None
        self._tool_definitions: dict[str, dict[str, Any]] = {}

    async def __aenter__(self) -> "MCPToolClient":
        await self._stack.__aenter__()
        try:
            http_client = httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {self.bearer_token}"},
                timeout=self.timeout_seconds,
            )
            await self._stack.enter_async_context(http_client)
            read_stream, write_stream = await self._stack.enter_async_context(
                streamable_http_client(
                    self.server_url,
                    http_client=http_client,
                    keep_open_on_network_error=True,
                )
            )
            session = ClientSession(
                read_stream,
                write_stream,
                read_timeout_seconds=self.timeout_seconds,
                client_info=Implementation(name="twiggy-genie-agent", version="1.0.0"),
            )
            self._session = await self._stack.enter_async_context(session)
            await self._session.initialize()
            listing = await self._session.list_tools()
            for tool in listing.tools:
                values = tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                name = values.get("name")
                input_schema = values.get("inputSchema") or values.get("input_schema")
                if isinstance(name, str) and isinstance(input_schema, dict):
                    self._tool_definitions[name] = {
                        "type": "function",
                        "name": name,
                        "description": values.get("description") or "Call the Twiggy commerce tool.",
                        "parameters": input_schema,
                        "strict": False,
                    }
            missing = REQUIRED_TOOL_NAMES - self._tool_definitions.keys()
            if missing:
                raise MCPClientError(f"Twiggy MCP server is missing required tools: {', '.join(sorted(missing))}")
            return self
        except MCPClientError:
            await self._stack.aclose()
            raise
        except Exception as exc:
            await self._stack.aclose()
            raise MCPClientError("Could not connect to Twiggy's authenticated MCP server") from exc

    async def __aexit__(self, *_: object) -> None:
        await self._stack.aclose()
        self._session = None

    @property
    def tools_for_model(self) -> list[dict[str, Any]]:
        """Return server-discovered tools except the separately gated order action."""
        return [
            self._tool_definitions[name]
            for name in sorted(MODEL_TOOL_NAMES)
            if name in self._tool_definitions
        ]

    def prepare_arguments(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in REQUIRED_TOOL_NAMES or name not in self._tool_definitions:
            raise MCPClientError(f"Unknown Twiggy MCP tool: {name}")
        prepared = dict(arguments)
        if name in {"search_restaurants", "get_menu"}:
            verified_diet = self.profile.get("diet") or self.profile.get("diet_preference")
            requested_diet = prepared.get("diet")
            if isinstance(verified_diet, str) and verified_diet in DIET_RESTRICTIVENESS:
                # Honor a user-requested narrower filter, but never widen the
                # authenticated profile's dietary permissions.
                if (
                    not isinstance(requested_diet, str)
                    or requested_diet not in DIET_RESTRICTIVENESS
                    or DIET_RESTRICTIVENESS[requested_diet] > DIET_RESTRICTIVENESS[verified_diet]
                ):
                    prepared["diet"] = verified_diet
            else:
                prepared.pop("diet", None)
        return prepared

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if self._session is None:
            raise MCPClientError("MCP client is not connected")
        prepared = self.prepare_arguments(name, arguments)
        retry_count = 1 if name in READ_ONLY_TOOL_NAMES else 0
        for attempt in range(retry_count + 1):
            try:
                result = await self._session.call_tool(
                    name,
                    prepared,
                    read_timeout_seconds=self.timeout_seconds,
                )
                return self._normalize_result(result)
            except (TimeoutError, asyncio.TimeoutError) as exc:
                if attempt < retry_count:
                    continue
                return {
                    "ok": False,
                    "error": {
                        "code": "MCP_TIMEOUT",
                        "message": "The Twiggy tool timed out.",
                        "retryable": name in READ_ONLY_TOOL_NAMES,
                        "outcome_unknown": name not in READ_ONLY_TOOL_NAMES,
                    },
                }
            except Exception as exc:
                if attempt < retry_count:
                    continue
                return {
                    "ok": False,
                    "error": {
                        "code": "MCP_CALL_FAILED",
                        "message": "The Twiggy tool could not complete the request.",
                        "retryable": name in READ_ONLY_TOOL_NAMES,
                        "outcome_unknown": name not in READ_ONLY_TOOL_NAMES,
                        "reason": str(exc)[:300],
                    },
                }
        raise MCPClientError("MCP tool retry loop ended unexpectedly")

    @staticmethod
    def _normalize_result(result: Any) -> dict[str, Any]:
        if hasattr(result, "model_dump"):
            raw = result.model_dump(mode="json", by_alias=True, exclude_none=True)
        elif isinstance(result, dict):
            raw = result
        else:
            raw = {}

        structured = raw.get("structuredContent", raw.get("structured_content"))
        is_error = raw.get("isError", raw.get("is_error", False)) is True
        if isinstance(structured, dict) and isinstance(structured.get("ok"), bool):
            return {
                "ok": structured["ok"] and not is_error,
                "data": structured.get("data"),
                "error": structured.get("error"),
            }
        if is_error:
            return {
                "ok": False,
                "error": {
                    "code": "MCP_TOOL_ERROR",
                    "message": MCPToolClient._text_content(raw.get("content")) or "Twiggy rejected the tool call.",
                },
            }
        if structured is not None:
            return {"ok": True, "data": structured}
        text = MCPToolClient._text_content(raw.get("content"))
        if text:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = text
            return {"ok": True, "data": parsed}
        return {"ok": True, "data": {}}

    @staticmethod
    def _text_content(content: Any) -> str:
        if not isinstance(content, list):
            return ""
        pieces: list[str] = []
        for block in content:
            if hasattr(block, "model_dump"):
                block = block.model_dump(mode="json", by_alias=True)
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                pieces.append(block["text"])
        return "\n".join(pieces)
