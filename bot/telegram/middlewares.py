from collections.abc import Awaitable, Callable
from typing import Any

from aiogram.types import Chat, Message, TelegramObject

from bot.logger import log_chat

Handler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]


def event_chat(event: TelegramObject | None) -> Chat | None:
    """Чат события: у Message и ChatMemberUpdated — event.chat, у CallbackQuery — чат его сообщения."""
    if isinstance(event, Message):
        return event.chat
    chat = getattr(event, "chat", None)
    if chat is not None:
        return chat
    return getattr(getattr(event, "message", None), "chat", None)


async def log_context_middleware(handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
    """Записи лога при обработке события получают chat_id (см. bot/logger.py)."""
    chat = event_chat(event)
    with log_chat(chat.id if chat else None):
        return await handler(event, data)
