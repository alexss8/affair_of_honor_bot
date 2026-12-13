"""Вызов на дуэль и ответ на него.

Соперник определяется ответом (Reply) на его сообщение: бот не ищет людей по @username и не
хранит участников. Ник каждый игрок придумывает сам: вызывающий передаёт его в команде, соперник
пишет сообщением после «Принять». Ники и Telegram ID живут только в памяти процесса.
"""

import time

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message, User

from bot.config import Config
from bot.domain.engine import DuelEngine
from bot.domain.models import DuelInvite
from bot.domain.nick import NICK_MAX_LEN, normalize_nick, same_nick
from bot.services.duel_service import DuelService
from bot.storage.base import BaseRepository
from bot.telegram.callbacks import InviteAction, InviteCb
from bot.telegram.duel_cards import card_message
from bot.telegram.duel_timer import open_battle
from bot.telegram.invite_timer import start_invite_timer
from bot.telegram.safe_api import safe_answer, safe_answer_callback, safe_edit_text, safe_reply
from bot.telegram.ui import keyboards, texts

router = Router(name="invite")
router.message.filter(F.chat.type.in_({"group", "supergroup"}))


def _invite_target(message: Message) -> User | None:
    """Соперник — автор сообщения, на которое ответили командой /duel.

    Ответ на служебное сообщение темы форума (forum_topic_created) соперником не считается.
    """
    reply = message.reply_to_message
    if reply is None or reply.from_user is None or reply.forum_topic_created:
        return None
    return reply.from_user


@router.message(Command("duel"))
async def cmd_duel(
    message: Message,
    command: CommandObject,
    engine: DuelEngine,
    repo: BaseRepository,
    bot: Bot,
    service: DuelService,
    config: Config,
):
    busy = engine.get_chat_session(message.chat.id)
    if busy is not None:
        return await safe_reply(message, texts.render_chat_busy(busy))
    target = _invite_target(message)
    if target is None:
        return await safe_reply(message, texts.render_duel_usage())
    challenger = message.from_user
    if challenger.id == target.id or target.is_bot:
        return await safe_reply(message, "Нельзя вызвать самого себя или бота.")
    nick = normalize_nick(command.args) or engine.nick_for(message.chat.id, challenger.id)
    if nick is None:
        return await safe_reply(message, texts.render_nick_needed(NICK_MAX_LEN))
    if engine.nick_for(message.chat.id, target.id) == nick:
        return await safe_reply(message, texts.NICK_TAKEN_BY_OPPONENT)

    chat_id = message.chat.id
    if not engine.reserve_invite(chat_id, challenger.id):
        return await safe_reply(message, "У тебя уже есть открытый вызов — дождись ответа или отзови его.")
    sent = None
    try:
        sent = await safe_answer(
            message, texts.render_invite(nick, texts.INVITE_TARGET), reply_markup=keyboards.invite_keyboard()
        )
    finally:
        if sent is None:  # карточку отправить не удалось — бронь не должна блокировать следующий /duel
            engine.release_invite_reservation(chat_id, challenger.id)
    if sent is not None:
        engine.remember_nick(chat_id, challenger.id, nick)
        invite = engine.create_invite(chat_id, sent.message_id, challenger.id, nick, target.id)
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
    if invite.awaiting_nick:
        return await safe_answer_callback(cb, texts.NICK_ALREADY_ACCEPTED, show_alert=True)
    # В чате идёт бой — вызов остаётся открытым: примут, когда бой закончится (если не истечёт срок).
    busy = engine.get_chat_session(invite.chat_id)
    if busy is not None:
        return await safe_answer_callback(cb, texts.render_chat_busy_alert(busy), show_alert=True)
    if invite.target_name is None:
        remembered = engine.nick_for(invite.chat_id, invite.target_id)
        if remembered is not None and not same_nick(remembered, invite.challenger_name):
            # Ник уже называли в этом чате — второй раз спрашивать не нужно.
            engine.take_nick(invite, remembered)
        else:
            # Ника нет (или он совпадает с ником вызывающего): ждём сообщение с ником.
            invite.awaiting_nick = True
            await safe_answer_callback(cb)
            await safe_edit_text(cb.message, texts.render_invite_waiting_nick(invite), reply_markup=None)
            await safe_reply(cb.message, texts.render_ask_nick())
            return
    await safe_answer_callback(cb)
    session = engine.accept_invite(invite)
    if session is None:
        return await safe_reply(cb.message, texts.NO_OPEN_INVITE)
    await open_battle(cb.message, session, engine, service, config.duel_timeout_sec)


@router.message(F.text, ~F.text.startswith("/"))
async def handle_nick_message(message: Message, engine: DuelEngine, service: DuelService, bot: Bot, config: Config):
    """Сообщение с ником от соперника, принявшего вызов: начинает бой в карточке вызова."""
    chat_id = message.chat.id
    invite = next(
        (
            item
            for item in engine.invites.values()
            if item.chat_id == chat_id and item.awaiting_nick and item.target_id == message.from_user.id
        ),
        None,
    )
    if invite is None:
        return
    if invite.is_expired(time.time()):
        engine.close_invite(invite)
        await safe_edit_text(card_message(bot, chat_id, invite.message_id), texts.INVITE_EXPIRED)
        return await safe_reply(message, texts.NO_OPEN_INVITE)
    nick = normalize_nick(message.text)
    if nick is None:
        return await safe_reply(message, texts.render_nick_rejected(NICK_MAX_LEN))
    if same_nick(nick, invite.challenger_name):
        return await safe_reply(message, texts.NICK_IS_OPPONENT)
    busy = engine.get_chat_session(chat_id)
    if busy is not None:
        return await safe_reply(message, texts.render_chat_busy(busy))

    engine.take_nick(invite, nick)
    engine.remember_nick(chat_id, invite.target_id, nick)
    session = engine.accept_invite(invite)
    if session is None:  # страховка: вызов мог закрыться, пока игрок печатал ник
        return await safe_reply(message, texts.NO_OPEN_INVITE)
    await open_battle(card_message(bot, chat_id, invite.message_id), session, engine, service, config.duel_timeout_sec)


async def _get_live_invite(cb: CallbackQuery, engine: DuelEngine) -> DuelInvite | None:
    """Находит действующее приглашение по сообщению; отвечает на клик, если его нет или оно истекло."""
    invite = engine.get_invite(cb.message.chat.id, cb.message.message_id)
    if invite is None:
        if engine.get_session(cb.message.chat.id, cb.message.message_id):
            await safe_answer_callback(cb, "Дуэль уже началась!")
        else:
            await safe_answer_callback(cb, texts.NO_OPEN_INVITE, show_alert=True)
        return None
    if invite.is_expired(time.time()):
        engine.close_invite(invite)
        await safe_answer_callback(cb, "Вызов истёк.", show_alert=True)
        await safe_edit_text(cb.message, texts.INVITE_EXPIRED)
        return None
    return invite
