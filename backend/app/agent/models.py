from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ExplicitOrderApproval(BaseModel):
    """Out-of-band approval supplied by the user's UI, never by the model."""

    model_config = ConfigDict(extra="forbid")

    approved: Literal[True]
    preview_confirmation_id: str = Field(min_length=1, max_length=128)
    second_confirmation_id: str | None = Field(default=None, max_length=128)
    allow_unverified_allergens: bool = False


class GenieChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=128)
    confirmation: ExplicitOrderApproval | None = None


class GenieError(BaseModel):
    code: str
    message: str
    retryable: bool = False


class ToolTrace(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    ok: bool
    executed: bool = True
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None


class ModelUsage(BaseModel):
    model: str
    response_requests: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0


class PendingApproval(BaseModel):
    preview_confirmation_id: str
    second_confirmation_id: str | None = None
    requires_renewed_confirmation: bool = False
    total: float
    expires_at: str | None = None


class GenieChatResponse(BaseModel):
    conversation_id: str
    message: str
    tool_traces: list[ToolTrace] = Field(default_factory=list)
    cart_preview: dict[str, Any] | None = None
    pending_approval: PendingApproval | None = None
    error: GenieError | None = None
    usage: ModelUsage | None = None
