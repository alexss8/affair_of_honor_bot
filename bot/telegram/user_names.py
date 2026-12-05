"""Работа с тегами пользователей (custom_title для админов, tag для обычных участников)."""

import time

from aiogram import Bot
from aiogram.types import ChatMemberAdministrator, ChatMemberMember, ChatMemberOwner, ChatMemberRestricted, User

from bot.storage.base import BaseRepository
from bot.telegram.safe_api import safe_get_chat_member
from bot.telegram.ui.texts import display_name

# Время жизни кэша тегов в секундах
USER_TAG_TTL_SEC = 3600.0


def member_tag(member) -> str | None:
    """Извлекает тег из объекта ChatMember.

    Args:
        member: Объект ChatMemberUnion (ChatMemberOwner, ChatMemberAdministrator,
                ChatMemberMember, ChatMemberRestricted и т.д.)

    Returns:
        Тег пользователя (custom_title для админов/владельца, tag для обычных участников)
        или None, если тег отсутствует.
    """
    if isinstance(member, (ChatMemberOwner, ChatMemberAdministrator)):
        return member.custom_title
    if isinstance(member, (ChatMemberMember, ChatMemberRestricted)):
        return member.tag
    return None


async def resolve_display_name(
    bot: Bot, repo: BaseRepository, chat_id: int, user: User, *, now: float | None = None
) -> str:
    """Разрешает отображаемое имя пользователя с учетом тега.

    Использует кэш тегов с TTL. При необходимости вызывает getChatMember для получения актуального тега.

    Args:
        bot: Бот для вызова getChatMember
        repo: Репозиторий для работы с кэшем тегов
        chat_id: ID чата
        user: Пользователь (обычно from_user сообщения/коллбэка)
        now: Текущее время (для тестов)

    Returns:
        Отображаемое имя пользователя с тегом, если доступно.
    """
    first_name = user.first_name
    cached = repo.get_user_tag(chat_id, user.id)  # (custom_title, tag_checked_at) or None
    tag, checked_at = cached if cached else (None, None)
    now = time.time() if now is None else now

    # Если кэш отсутствует или истек TTL, обновляем его
    if checked_at is None or now - checked_at >= USER_TAG_TTL_SEC:
        member = await safe_get_chat_member(bot, chat_id, user.id)
        fresh = member_tag(member)
        # Только кэшируем успешный запрос (member не None) - в случае ошибки оставляем старый кэш
        if member is not None:
            tag = fresh
            repo.save_user_tag(chat_id, user.id, fresh, now)

    return display_name(first_name, tag)
