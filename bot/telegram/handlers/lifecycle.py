"""Остановка бота: бои и вызовы не переживают перезапуск.

Чтобы в базе не оставалось ничего привязанного к игроку, снимок активных боёв не пишется:
при остановке бои и вызовы снимаются, а их карточки помечаются прерванными — рейтинг не меняется.
"""

import asyncio
import logging

from aiogram import Bot, Router

from bot.domain.engine import DuelEngine
from bot.telegram.duel_cards import show_final_notice
from bot.telegram.safe_api import safe_edit_text_by_id
from bot.telegram.ui import texts

router = Router(name="lifecycle")

# Остановка не должна зависнуть из-за лимитов Telegram (429) при множестве активных боёв.
SHUTDOWN_NOTIFY_TIMEOUT_SEC = 10


@router.shutdown()
async def on_shutdown(bot: Bot, engine: DuelEngine, logger: logging.Logger) -> None:
    sessions, invites = engine.interrupt_all()
    if not sessions and not invites:
        return
    edits = [show_final_notice(bot, s, texts.render_interrupted(s)) for s in sessions] + [
        safe_edit_text_by_id(bot, i.chat_id, i.message_id, texts.render_invite_interrupted(i)) for i in invites
    ]
    try:
        await asyncio.wait_for(asyncio.gather(*edits), timeout=SHUTDOWN_NOTIFY_TIMEOUT_SEC)
    except TimeoutError:
        logger.warning("Не все карточки успели обновить до остановки")
