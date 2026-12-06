import asyncio
import random

from aiogram import Bot, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from bot.domain.engine import DuelEngine
from bot.domain.models import ChoiceResult, DuelPhase, DuelSession, Player
from bot.services.duel_service import DuelService
from bot.storage.base import BaseRepository
from bot.telegram.callbacks import MoveCb, RollCb, SurrenderCb
from bot.telegram.duel_cards import announce_outcome, refresh_card, show_final_notice
from bot.telegram.rate_limiter import RateLimiter
from bot.telegram.safe_api import safe_answer_callback, safe_reply
from bot.telegram.ui import texts
from bot.telegram.user_names import resolve_display_name

router = Router(name="battle")

# Обычное окно чата (3 правки за 3 с) задерживает карточку до ~2 с — это ещё не притормаживание
SLOW_HINT_SEC = 3.0

# Пауза «на обдумывание» перед расчётом раунда (9.9): база в простое, растёт вслед за ожиданием слота лимитера
ROLL_BASE_SEC = 1.5
ROLL_MAX_SEC = 5.0
ROLL_JITTER_SEC = 0.7
# Ответ на нажатие кнопки-заглушки, пока раунд рассчитывается
ROLLING_HINT = "🎲 Раунд уже рассчитывается…"

# Ответ игроку на нажатие кнопки хода: (текст, показать как alert)
_CHOICE_REPLIES: dict[ChoiceResult, tuple[str, bool]] = {
    ChoiceResult.ACCEPTED: ("Выбор принят! Ждем соперника.", False),
    ChoiceResult.ROUND_RESOLVED: ("Выбор принят! 🎲 Решается судьба раунда…", False),
    ChoiceResult.MUST_ATTACK: ("Сейчас твой ход АТАКОВАТЬ! Выбери один из ударов.", True),
    ChoiceResult.MUST_DEFEND: ("Сейчас твой ход ЗАЩИЩАТЬСЯ! Выбери один из блоков.", True),
    ChoiceResult.ALREADY_CHOSEN: ("Ты уже сделал ход! Ждем соперника.", False),
}


def roll_pause(limiter: RateLimiter, chat_id: int) -> float:
    """Пауза «на обдумывание» перед расчётом раунда: база + ожидание слота лимитера, не больше потолка.

    Разносит правки карточки по окну лимитера: под нагрузкой пауза длиннее, чтобы итог не встал в очередь.
    """
    wait = limiter.estimate_wait(chat_id)
    return min(ROLL_MAX_SEC, ROLL_BASE_SEC + wait + random.uniform(0, ROLL_JITTER_SEC))


async def _sleep(seconds: float) -> None:
    """Отдельная обёртка над asyncio.sleep — в тестах подменяется, чтобы не ждать паузу."""
    await asyncio.sleep(seconds)


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, bot: Bot, engine: DuelEngine, repo: BaseRepository):
    session = engine.cancel_user_duel(message.chat.id, message.from_user.id)
    if not session:
        return await safe_reply(message, "У тебя сейчас нет активных дуэлей.")
    display_name = await resolve_display_name(bot, repo, message.chat.id, message.from_user)
    await show_final_notice(bot, session, texts.render_cancelled(session, display_name))
    await safe_reply(message, "🚫 Твоя дуэль с соперником успешно отменена. Вы оба снова свободны!")


async def _get_player_session(cb: CallbackQuery, engine: DuelEngine) -> tuple[DuelSession, Player] | None:
    """Сессия и игрок по нажатой кнопке; отвечает на клик, если дуэли нет или нажал посторонний."""
    session = engine.get_session(cb.message.chat.id, cb.message.message_id)
    if not session:
        await safe_answer_callback(cb, "Эта дуэль уже завершена.", show_alert=True)
        return None
    player = session.get_player(cb.from_user.id)
    if not player:
        await safe_answer_callback(cb, "Это не ваша дуэль!", show_alert=True)
        return None
    return session, player


@router.callback_query(SurrenderCb.filter())
async def handle_surrender(cb: CallbackQuery, engine: DuelEngine, service: DuelService):
    found = await _get_player_session(cb, engine)
    if found is None:
        return
    session, player = found
    if not engine.request_surrender(session, player):
        await safe_answer_callback(cb, "Нажми на кнопку еще раз, чтобы подтвердить сдачу!", show_alert=True)
        if not await refresh_card(cb.message, session, markup_only=True):
            engine.drop_session(session.chat_id, session.message_id)
        return
    outcome = engine.surrender(session, player)
    await safe_answer_callback(cb, "Ты сдался!")
    await announce_outcome(cb.message, outcome, service)


@router.callback_query(RollCb.filter())
async def handle_roll_click(cb: CallbackQuery):
    """Кнопка-заглушка карточки броска: подсказка без правки карточки (9.9)."""
    await safe_answer_callback(cb, ROLLING_HINT)


@router.callback_query(MoveCb.filter())
async def handle_move(
    cb: CallbackQuery, callback_data: MoveCb, engine: DuelEngine, service: DuelService, limiter: RateLimiter
):
    found = await _get_player_session(cb, engine)
    if found is None:
        return
    session, player = found
    if session.phase is DuelPhase.ROLLING:
        return await safe_answer_callback(cb, ROLLING_HINT)

    result, _ = engine.choose(session, player, callback_data.kind, callback_data.zone)
    reply, show_alert = _CHOICE_REPLIES[result]
    card_changes = result in (ChoiceResult.ACCEPTED, ChoiceResult.ROUND_RESOLVED)
    if card_changes:
        wait_sec = limiter.estimate_wait(cb.message.chat.id)
        if wait_sec >= SLOW_HINT_SEC:
            reply = texts.render_slow_choice(wait_sec)
    await safe_answer_callback(cb, reply, show_alert=show_alert)
    if not card_changes:
        return

    if result is ChoiceResult.ROUND_RESOLVED:
        return await _resolve_after_pause(cb.message, session, engine, service, limiter)

    if not await refresh_card(cb.message, session):
        engine.drop_session(session.chat_id, session.message_id)


async def _resolve_after_pause(
    message: Message, session: DuelSession, engine: DuelEngine, service: DuelService, limiter: RateLimiter
) -> None:
    """Держит паузу «на обдумывание» и только затем считает раунд одной правкой (9.9).

    Карточку до итога не правим: отдельная правка «🎲» схлопывала клавиатуру и заставляла чат прыгать.
    """
    # Бот-соперник на стенде ходит мгновенно — искусственная пауза там не нужна
    is_bot_duel = any(p.id < 0 for p in (session.p1, session.p2))
    pause = 0.0 if is_bot_duel else roll_pause(limiter, message.chat.id)
    if pause > 0:
        await _sleep(pause)
    # За время паузы бой мог закончиться (таймаут, сдача, отмена) — тогда итог уже показан
    if engine.get_session(session.chat_id, session.message_id) is not session:
        return
    if session.phase is not DuelPhase.ROLLING:
        return
    outcome = engine.resolve_round(session)
    if outcome is not None:
        return await announce_outcome(message, outcome, service)
    if not await refresh_card(message, session):
        engine.drop_session(session.chat_id, session.message_id)
