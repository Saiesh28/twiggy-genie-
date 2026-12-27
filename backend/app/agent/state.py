import asyncio
import secrets
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PendingOrderState:
    preview_confirmation_id: str
    preview: dict[str, Any]
    requires_renewed_confirmation: bool
    expires_at: str | None = None
    second_confirmation_id: str | None = None
    placement_uncertain: bool = False


@dataclass
class AgentConversation:
    conversation_id: str
    user_id: str
    history: list[dict[str, Any]] = field(default_factory=list)
    pending_order: PendingOrderState | None = None
    pending_unverified_dish: dict[str, Any] | None = None
    updated_at: float = field(default_factory=time.monotonic)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class ConversationNotFound(ValueError):
    """The requested conversation is missing, expired, or owned by another user."""


class ConversationStore:
    """Bounded in-memory conversation history and pending order state."""

    def __init__(self, *, ttl_seconds: int = 3600, max_conversations: int = 10_000) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_conversations = max_conversations
        self._items: dict[str, AgentConversation] = {}
        self._lock = asyncio.Lock()

    async def get_or_create(
        self,
        user_id: str,
        conversation_id: str | None = None,
    ) -> AgentConversation:
        async with self._lock:
            self._remove_expired()
            if conversation_id:
                conversation = self._items.get(conversation_id)
                if conversation is None or conversation.user_id != user_id:
                    raise ConversationNotFound("Conversation was not found or has expired")
                conversation.updated_at = time.monotonic()
                return conversation

            if len(self._items) >= self.max_conversations:
                oldest_id = min(self._items, key=lambda key: self._items[key].updated_at)
                self._items.pop(oldest_id, None)
            new_id = secrets.token_urlsafe(24)
            conversation = AgentConversation(conversation_id=new_id, user_id=user_id)
            self._items[new_id] = conversation
            return conversation

    def _remove_expired(self) -> None:
        now = time.monotonic()
        expired = [
            conversation_id
            for conversation_id, conversation in self._items.items()
            if now - conversation.updated_at > self.ttl_seconds
        ]
        for conversation_id in expired:
            self._items.pop(conversation_id, None)
