import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from backend.app.agent.models import GenieChatRequest, GenieChatResponse
from backend.app.agent.service import genie_agent
from backend.app.api.dependencies import require_user
from backend.app.services.auth_service import AuthContext

router = APIRouter()


@router.post("/api/agent/chat", response_model=GenieChatResponse)
async def chat_with_genie(
    request: GenieChatRequest,
    user: AuthContext = Depends(require_user),
) -> GenieChatResponse:
    """Chat with Genie; approval controls are separate from model-generated text."""
    return await genie_agent.chat(
        user_id=str(user.user_id),
        access_token=user.access_token,
        profile=user.profile,
        request=request,
    )


@router.post("/api/agent/chat/stream")
async def stream_chat_with_genie(
    request: GenieChatRequest,
    user: AuthContext = Depends(require_user),
) -> StreamingResponse:
    """Stream an agent turn as SSE because browser EventSource cannot set Bearer headers."""

    async def events() -> AsyncIterator[str]:
        yield _event("start", {"conversation_id": request.conversation_id})
        response = await genie_agent.chat(
            user_id=str(user.user_id),
            access_token=user.access_token,
            profile=user.profile,
            request=request,
        )
        for offset in range(0, len(response.message), 48):
            yield _event("delta", {"text": response.message[offset : offset + 48]})
            await asyncio.sleep(0)
        for trace in response.tool_traces:
            yield _event("tool_trace", trace.model_dump(mode="json"))
        yield _event("done", response.model_dump(mode="json"))

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _event(name: str, payload: object) -> str:
    return f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"
