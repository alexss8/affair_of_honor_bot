"""Тесты для работы с тегами пользователей."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import ChatMemberAdministrator, ChatMemberMember, ChatMemberOwner, ChatMemberRestricted, User

from bot.storage.sqlite_repo import SQLiteRepository
from bot.telegram.user_names import USER_TAG_TTL_SEC, member_tag, resolve_display_name


@pytest.fixture
def repo(tmp_path):
    repository = SQLiteRepository(str(tmp_path / "test_duels.db"))
    repository.init()
    return repository


@pytest.fixture
def bot():
    return AsyncMock(spec=Bot)


def test_member_tag_for_different_member_types():
    """Функция member_tag правильно извлекает тег из разных типов ChatMember."""
    # Admin with custom_title
    admin = ChatMemberAdministrator.model_construct(
        status="administrator",
        user=User(id=1, is_bot=False, first_name="Admin"),
        can_manage_tags=True,
        custom_title="Сэр Ланселот",
        can_be_edited=True,
        is_anonymous=False,
        can_manage_chat=True,
        can_delete_messages=True,
        can_manage_video_chats=True,
        can_restrict_members=True,
        can_promote_members=True,
        can_change_info=True,
        can_invite_users=True,
        can_post_stories=True,
        can_edit_stories=True,
        can_delete_stories=True,
        can_send_welcome_messages=True,
    )
    assert member_tag(admin) == "Сэр Ланселот"

    # Owner with custom_title
    owner = ChatMemberOwner.model_construct(
        status="creator",
        user=User(id=2, is_bot=False, first_name="Owner"),
        custom_title="Владелец",
    )
    assert member_tag(owner) == "Владелец"

    # Regular member with tag
    member = ChatMemberMember.model_construct(
        status="member",
        user=User(id=3, is_bot=False, first_name="Member"),
        tag="Мембер",
    )
    assert member_tag(member) == "Мембер"

    # Restricted member with tag
    restricted = ChatMemberRestricted.model_construct(
        status="restricted",
        user=User(id=4, is_bot=False, first_name="Restricted"),
        tag="Ограниченный",
        can_edit_tag=True,
        is_member=True,
        can_send_messages=True,
        can_send_media_messages=True,
        can_send_polls=True,
        can_send_other_messages=True,
        can_add_web_page_previews=True,
        can_change_info=True,
        can_invite_users=True,
        can_pin_messages=True,
        can_manage_topics=True,
        until_date=0,
    )
    assert member_tag(restricted) == "Ограниченный"

    # Member without tag
    member_no_tag = ChatMemberMember.model_construct(
        status="member",
        user=User(id=5, is_bot=False, first_name="NoTag"),
    )
    assert member_tag(member_no_tag) is None

    # Unknown member type
    unknown = MagicMock()
    assert member_tag(unknown) is None


@pytest.mark.asyncio
async def test_resolve_display_name_with_cached_tag(repo, bot):
    """resolve_display_name использует кэшированный тег, если он свежий."""
    chat_id, user_id = 1, 10
    user = User(id=user_id, is_bot=False, first_name="Alice")

    # First save the user to ensure the row exists
    repo.save_user(chat_id, user_id, "alice", "Alice")

    # Сохраняем свежий тег в кэш
    now = 1000.0
    repo.save_user_tag(chat_id, user_id, "Сэр Ланселот", now)

    # Настраиваем mock для getChatMember, чтобы проверить, что он не вызывается
    bot.get_chat_member = AsyncMock()

    # Вызываем resolve_display_name с тем же временем (не истек TTL)
    display_name = await resolve_display_name(bot, repo, chat_id, user, now=now)

    # Должен использовать кэшированный тег
    assert display_name == "Сэр Ланселот"
    # Не должен вызывать getChatMember
    bot.get_chat_member.assert_not_called()


@pytest.mark.asyncio
async def test_resolve_display_name_fetches_fresh_tag_when_cache_expired(repo, bot):
    """resolve_display_name получает новый тег через getChatMember, если кэш истек."""
    chat_id, user_id = 1, 10
    user = User(id=user_id, is_bot=False, first_name="Alice")

    # First save the user to ensure the row exists
    repo.save_user(chat_id, user_id, "alice", "Alice")

    # Сохраняем устаревший тег в кэш
    old_time = 1000.0
    repo.save_user_tag(chat_id, user_id, "Старый тег", old_time)

    # Настраиваем mock для getChatMember
    new_member = ChatMemberAdministrator.model_construct(
        status="administrator",
        user=user,
        can_manage_tags=True,
        custom_title="Новый тег",
        can_be_edited=True,
        is_anonymous=False,
        can_manage_chat=True,
        can_delete_messages=True,
        can_manage_video_chats=True,
        can_restrict_members=True,
        can_promote_members=True,
        can_change_info=True,
        can_invite_users=True,
        can_post_stories=True,
        can_edit_stories=True,
        can_delete_stories=True,
        can_send_welcome_messages=True,
    )
    bot.get_chat_member = AsyncMock(return_value=new_member)

    # Вызываем resolve_display_name через TTL
    new_time = old_time + USER_TAG_TTL_SEC + 1
    display_name = await resolve_display_name(bot, repo, chat_id, user, now=new_time)

    # Должен получить новый тег через getChatMember
    assert display_name == "Новый тег"
    bot.get_chat_member.assert_called_once_with(chat_id=chat_id, user_id=user_id)


@pytest.mark.asyncio
async def test_resolve_display_name_falls_back_to_first_name_when_no_tag(repo, bot):
    """resolve_display_name использует first_name, если тег отсутствует."""
    chat_id, user_id = 1, 10
    user = User(id=user_id, is_bot=False, first_name="Alice")

    # Настраиваем mock для getChatMember, который возвращает пользователя без тега
    member_no_tag = ChatMemberMember.model_construct(
        status="member",
        user=user,
    )
    bot.get_chat_member = AsyncMock(return_value=member_no_tag)

    # Вызываем resolve_display_name
    display_name = await resolve_display_name(bot, repo, chat_id, user)

    # Должен использовать first_name
    assert display_name == "Alice"


@pytest.mark.asyncio
async def test_resolve_display_name_saves_fresh_tag_to_cache(repo, bot):
    """resolve_display_name сохраняет новый тег в кэш."""
    chat_id, user_id = 1, 10
    user = User(id=user_id, is_bot=False, first_name="Alice")

    # First save the user to ensure the row exists
    repo.save_user(chat_id, user_id, "alice", "Alice")

    # Настраиваем mock для getChatMember
    new_member = ChatMemberAdministrator.model_construct(
        status="administrator",
        user=user,
        can_manage_tags=True,
        custom_title="Новый тег",
        can_be_edited=True,
        is_anonymous=False,
        can_manage_chat=True,
        can_delete_messages=True,
        can_manage_video_chats=True,
        can_restrict_members=True,
        can_promote_members=True,
        can_change_info=True,
        can_invite_users=True,
        can_post_stories=True,
        can_edit_stories=True,
        can_delete_stories=True,
        can_send_welcome_messages=True,
    )
    bot.get_chat_member = AsyncMock(return_value=new_member)

    # Вызываем resolve_display_name
    now = 1000.0
    display_name = await resolve_display_name(bot, repo, chat_id, user, now=now)

    # Проверяем, что тег был сохранен в кэш
    cached = repo.get_user_tag(chat_id, user_id)
    assert cached is not None
    tag, checked_at = cached
    assert tag == "Новый тег"
    assert checked_at == now

    # И что он был использован
    assert display_name == "Новый тег"


@pytest.mark.asyncio
async def test_resolve_display_name_keeps_cached_tag_when_get_chat_member_fails(repo, bot):
    """При ошибке getChatMember старый тег остаётся и в имени, и в кэше (время проверки не обновляется)."""
    chat_id, user_id = 1, 10
    user = User(id=user_id, is_bot=False, first_name="Alice")
    repo.save_user(chat_id, user_id, "alice", "Alice")
    old_time = 1000.0
    repo.save_user_tag(chat_id, user_id, "Старый тег", old_time)
    bot.get_chat_member = AsyncMock(side_effect=TelegramBadRequest(method=AsyncMock(), message="Bad Request"))

    display_name = await resolve_display_name(bot, repo, chat_id, user, now=old_time + USER_TAG_TTL_SEC + 1)

    assert display_name == "Старый тег"
    assert repo.get_user_tag(chat_id, user_id) == ("Старый тег", old_time)


@pytest.mark.asyncio
async def test_resolve_display_name_uses_first_name_when_get_chat_member_fails_without_cache(repo, bot):
    chat_id, user_id = 1, 10
    user = User(id=user_id, is_bot=False, first_name="Alice")
    repo.save_user(chat_id, user_id, "alice", "Alice")
    bot.get_chat_member = AsyncMock(side_effect=TelegramBadRequest(method=AsyncMock(), message="Bad Request"))

    display_name = await resolve_display_name(bot, repo, chat_id, user, now=5000.0)

    assert display_name == "Alice"
    assert repo.get_user_tag(chat_id, user_id) == (None, None)
