import time

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message, User

from bot.config import Config
from bot.domain.engine import DuelEngine
from bot.domain.models import DuelInvite
from bot.services.duel_service import DuelService
from bot.storage.base import BaseRepository
from bot.telegram.callbacks import InviteAction, InviteCb
from bot.telegram.duel_timer import open_battle
from bot.telegram.invite_timer import start_invite_timer
from bot.telegram.safe_api import safe_answer, safe_answer_callback, safe_edit_text, safe_reply
from bot.telegram.ui import keyboards, texts
from bot.telegram.user_names import resolve_display_name

router = Router(name="invite")


async def _resolve_target(message: Message, bot: Bot, repo: BaseRepository) -> tuple[int, str, str, bool] | None:
    """Определяет соперника по Reply, text_mention или @username.

    Возвращает (id, отображаемое имя, имя для вызова, is_bot): в карточке вызова — упоминание,
    в бой/топ попадёт отображаемое имя (без «@»).
    """
    if message.reply_to_message and message.reply_to_message.from_user:
        if not message.reply_to_message.forum_topic_created:
            target = message.reply_to_message.from_user
            display_name = await resolve_display_name(bot, repo, message.chat.id, target)
            return (
                target.id,
                display_name,
                texts.mention_name(target.username, target.first_name),
                target.is_bot,
            )
    if message.entities:
        for ent in message.entities:
            if ent.type == "text_mention" and ent.user:
                display_name = await resolve_display_name(bot, repo, message.chat.id, ent.user)
                return (
                    ent.user.id,
                    display_name,
                    texts.mention_name(ent.user.username, ent.user.first_name),
                    ent.user.is_bot,
                )
            if ent.type == "mention" and message.text:
                mention_text = message.text[ent.offset : ent.offset + ent.length]
                found = repo.get_user_by_username(message.chat.id, mention_text)
                if found:
                    user_id, username, first_name = found
                    # Временный User нужен только для resolve_display_name
                    temp_user = User(id=user_id, first_name=first_name, is_bot=False)
                    display_name = await resolve_display_name(bot, repo, message.chat.id, temp_user)
                    return user_id, display_name, texts.mention_name(username, first_name), False
    return None


@router.message(Command("duel"))
async def cmd_duel(message: Message, engine: DuelEngine, repo: BaseRepository, bot: Bot):
    busy = engine.get_chat_session(message.chat.id)
    if busy is not None:
        return await safe_reply(message, texts.render_chat_busy(busy))
    target_data = await _resolve_target(message, bot, repo)
    if not target_data:
        return await safe_reply(
            message,
            "Укажи соперника! Напиши <code>/duel @ник</code> (выбрав из списка) "
            "или ответь (Reply) командой /duel на его сообщение.\n"
            "<i>(Если вызов по нику не сработал — соперник должен написать хотя бы одно сообщение в группе, "
            "чтобы я его запомнил).</i>",
        )
    p1 = message.from_user
    p1_display = await resolve_display_name(bot, repo, message.chat.id, p1)
    p1_mention = texts.mention_name(p1.username, p1.first_name)
    p2_id, p2_display, p2_mention, p2_is_bot = target_data
    cid = message.chat.id
    if p1.id == p2_id or p2_is_bot:
        return await safe_reply(message, "Нельзя вызвать самого себя или бота.")
    if not engine.reserve_invite(cid, p1.id):
        return await safe_reply(message, "У тебя уже есть открытый вызов — дождись ответа или отзови его.")
    sent = None
    try:
        # В карточке вызова — упоминания (@username), в бой и топ попадёт отображаемое имя без «@».
        sent = await safe_answer(
            message, texts.render_invite(p1_mention, p2_mention), reply_markup=keyboards.invite_keyboard()
        )
    finally:
        if sent is None:  # карточку отправить не удалось — бронь не должна блокировать следующий /duel
            engine.release_invite_reservation(cid, p1.id)
    if sent is not None:
        invite = engine.create_invite(cid, sent.message_id, p1.id, p1_display, p2_id, p2_display)
        start_invite_timer(invite, sent, engine)


@router.callback_query(InviteCb.filter(F.action == InviteAction.REVOKE))
async def handle_revoke(cb: CallbackQuery, engine: DuelEngine):
    invite = await _get_live_invite(cb, engine)
    if invite is None:
        return
    if cb.from_user.id != invite.challenger_id:
        return await safe_answer_callback(cb, "Отозвать вызов может только тот, кто его бросил!", show_alert=True)
    engine.close_invite(invite)
    await safe_answer_callback(cb, "Вызов отозван.")
    await safe_edit_text(cb.message, "🚫 Инициатор отозвал свой вызов на дуэль.")


@router.callback_query(InviteCb.filter(F.action == InviteAction.DECLINE))
async def handle_decline(cb: CallbackQuery, engine: DuelEngine):
    invite = await _get_live_invite(cb, engine)
    if invite is None:
        return
    if cb.from_user.id != invite.target_id:
        return await safe_answer_callback(cb, "Этот вызов адресован не тебе!", show_alert=True)
    engine.close_invite(invite)
    await safe_answer_callback(cb)
    await safe_edit_text(cb.message, "🏳️ Вызов на дуэль был отклонен.")


@router.callback_query(InviteCb.filter(F.action == InviteAction.ACCEPT))
async def handle_accept(cb: CallbackQuery, engine: DuelEngine, service: DuelService, config: Config):
    invite = await _get_live_invite(cb, engine)
    if invite is None:
        return
    if cb.from_user.id != invite.target_id:
        return await safe_answer_callback(cb, "Этот вызов адресован не тебе!", show_alert=True)
    # В чате идёт бой — вызов остаётся открытым: примут, когда бой закончится (если не истечёт срок).
    busy = engine.get_chat_session(invite.chat_id)
    if busy is not None:
        return await safe_answer_callback(cb, texts.render_chat_busy_alert(busy), show_alert=True)
    # accept_invite синхронный: чат свободен и приглашение живо, поэтому бой начинается сразу,
    # а второй клик «Принять» найдёт приглашение уже закрытым.
    session = engine.accept_invite(invite)
    if session is None:  # между проверками нет await — сюда не попасть; страховка на будущее
        return await safe_answer_callback(cb, "Дуэль уже началась!")
    await safe_answer_callback(cb)
    await open_battle(cb.message, session, engine, service, config.duel_timeout_sec)


async def _get_live_invite(cb: CallbackQuery, engine: DuelEngine) -> DuelInvite | None:
    """Находит действующее приглашение по сообщению; отвечает на клик, если его нет или оно истекло."""
    invite = engine.get_invite(cb.message.chat.id, cb.message.message_id)
    if invite is None:
        if engine.get_session(cb.message.chat.id, cb.message.message_id):
            await safe_answer_callback(cb, "Дуэль уже началась!")
        else:
            await safe_answer_callback(cb, "Этот вызов больше не действителен. Брось новый: /duel", show_alert=True)
        return None
    if invite.is_expired(time.time()):
        engine.close_invite(invite)
        await safe_answer_callback(cb, "Вызов истёк.", show_alert=True)
        await safe_edit_text(cb.message, texts.INVITE_EXPIRED)
        return None
    return invite
