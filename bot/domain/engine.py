"""Игровая логика: приглашения, сессии и переходы фаз боя. Без aiogram и без БД.

Все переходы состояния — синхронные методы без await, поэтому в asyncio они атомарны:
проверка условия и изменение состояния не могут быть прерваны другим обработчиком.
"""

import asyncio
import logging
import time

from bot.domain.models import (
    ChoiceResult,
    DuelInvite,
    DuelOutcome,
    DuelPhase,
    DuelSession,
    MoveKind,
    OutcomeKind,
    Player,
    Zone,
)
from bot.domain.phrases import get_knockout_phrase, get_round_phrase

START_LOG = "Бой начался! Выбирайте действия."


class DuelEngine:
    def __init__(self, logger: logging.Logger, default_hp: int = 5, invite_ttl_sec: float = 300):
        self.logger = logger
        self.default_hp = default_hp
        self.invite_ttl_sec = invite_ttl_sec
        self.sessions: dict[tuple[int, int], DuelSession] = {}
        self.invites: dict[tuple[int, int], DuelInvite] = {}
        # (chat_id, challenger_id) игроков, чья карточка вызова отправляется: вызов уже считается открытым
        self._reserved_invites: set[tuple[int, int]] = set()
        # Ники, названные игроками: живут только в памяти процесса (до перезапуска).
        self.nicknames: dict[tuple[int, int], str] = {}

    # ---------- Ники ----------

    def remember_nick(self, chat_id: int, user_id: int, nick: str) -> None:
        """Запоминает ник игрока до перезапуска: в следующий раз его не придётся вводить."""
        self.nicknames[(chat_id, user_id)] = nick

    def nick_for(self, chat_id: int, user_id: int) -> str | None:
        return self.nicknames.get((chat_id, user_id))

    # ---------- Приглашения ----------

    def reserve_invite(self, chat_id: int, challenger_id: int, now: float | None = None) -> bool:
        """Бронирует вызов до отправки карточки: у игрока в чате не больше одного открытого вызова.

        Синхронна, поэтому два одновременных /duel не пройдут оба. Бронь снимает create_invite
        или release_invite_reservation, если карточку отправить не удалось.

        Returns:
            False, если у игрока уже есть неистёкший вызов в этом чате или его карточка отправляется.
        """
        now = time.time() if now is None else now
        key = (chat_id, challenger_id)
        if key in self._reserved_invites or any(
            inv.chat_id == chat_id and inv.challenger_id == challenger_id and not inv.is_expired(now)
            for inv in self.invites.values()
        ):
            return False
        self._reserved_invites.add(key)
        return True

    def release_invite_reservation(self, chat_id: int, challenger_id: int) -> None:
        self._reserved_invites.discard((chat_id, challenger_id))

    def create_invite(
        self,
        chat_id: int,
        message_id: int,
        challenger_id: int,
        challenger_name: str,
        target_id: int,
        now: float | None = None,
    ) -> DuelInvite:
        """Создаёт вызов по нику вызывающего; ник соперника появится после «Принять» (take_nick)."""
        now = time.time() if now is None else now
        self.release_invite_reservation(chat_id, challenger_id)
        invite = DuelInvite(
            chat_id=chat_id,
            message_id=message_id,
            challenger_id=challenger_id,
            challenger_name=challenger_name,
            target_id=target_id,
            expires_at=now + self.invite_ttl_sec,
        )
        self.invites[(chat_id, message_id)] = invite
        return invite

    @staticmethod
    def take_nick(invite: DuelInvite, nick: str) -> None:
        """Соперник назвал ник: вызов больше не ждёт ввода и готов к бою (accept_invite)."""
        invite.target_name = nick
        invite.awaiting_nick = False

    def get_invite(self, chat_id: int, message_id: int) -> DuelInvite | None:
        return self.invites.get((chat_id, message_id))

    def close_invite(self, invite: DuelInvite) -> bool:
        """Снимает приглашение (отказ, отзыв, истечение). False, если его уже кто-то закрыл."""
        return self.invites.pop((invite.chat_id, invite.message_id), None) is not None

    def accept_invite(self, invite: DuelInvite) -> DuelSession | None:
        """Начинает бой в сообщении вызова.

        В чате идёт только один бой: если в нём уже сражаются, приглашение не принимается.

        Returns:
            Сессию или None, если вызов уже снят, в чате идёт другой бой или соперник ещё не назвал ник.
        """
        if self.get_invite(invite.chat_id, invite.message_id) is not invite:
            return None
        if self.get_chat_session(invite.chat_id) is not None:
            return None
        if invite.target_name is None:
            return None
        self.close_invite(invite)
        return self.start_duel(
            invite.chat_id,
            invite.message_id,
            invite.challenger_id,
            invite.challenger_name,
            invite.target_id,
            invite.target_name,
        )

    # ---------- Сессии ----------

    def is_user_busy(self, chat_id: int, user_id: int) -> bool:
        return any(s.chat_id == chat_id and s.get_player(user_id) is not None for s in self.sessions.values())

    def get_chat_session(self, chat_id: int) -> DuelSession | None:
        """Активный бой в чате, если он есть: в чате идёт не больше одного боя."""
        return next((s for s in self.sessions.values() if s.chat_id == chat_id), None)

    def get_session(self, chat_id: int, msg_id: int) -> DuelSession | None:
        return self.sessions.get((chat_id, msg_id))

    def start_duel(self, chat_id: int, msg_id: int, p1_id: int, p1_name: str, p2_id: int, p2_name: str) -> DuelSession:
        p1 = Player(id=p1_id, name=p1_name, hp=self.default_hp)
        p2 = Player(id=p2_id, name=p2_name, hp=self.default_hp)
        session = DuelSession(
            chat_id=chat_id,
            message_id=msg_id,
            p1=p1,
            p2=p2,
            attacker_id=p1.id,
            max_hp=self.default_hp,
            last_log=START_LOG,
        )
        self.sessions[(chat_id, msg_id)] = session
        self.logger.info("Начата дуэль: %s vs %s", p1.name, p2.name)
        return session

    def drop_session(self, chat_id: int, msg_id: int) -> DuelSession | None:
        """Удаляет сессию без записи в рейтинг (например, при удалении сообщения)."""
        session = self.sessions.get((chat_id, msg_id))
        if session:
            self._finish(session)
        return session

    def cancel_user_duel(self, chat_id: int, user_id: int) -> DuelSession | None:
        """Находит активную дуэль игрока в чате и аннулирует её без записи в рейтинг."""
        for session in list(self.sessions.values()):
            player = session.get_player(user_id)
            if session.chat_id == chat_id and player is not None:
                self._finish(session)
                self.logger.info("Дуэль отменена игроком %s", player.name)
                return session
        return None

    def interrupt_all(self) -> tuple[list[DuelSession], list[DuelInvite]]:
        """Снимает все бои и приглашения без записи в рейтинг (остановка бота).

        Returns:
            Снятые сессии и приглашения — их карточки помечают прерванными.
        """
        sessions = list(self.sessions.values())
        invites = list(self.invites.values())
        for session in sessions:
            self._finish(session)
        self.invites.clear()
        if sessions or invites:
            self.logger.info("Прервано при остановке: боёв %s, вызовов %s", len(sessions), len(invites))
        return sessions, invites

    def _finish(self, session: DuelSession) -> None:
        session.phase = DuelPhase.FINISHED
        self.sessions.pop((session.chat_id, session.message_id), None)
        task = session.timeout_task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    # ---------- Ходы ----------

    def choose(
        self, session: DuelSession, player: Player, kind: MoveKind, zone: Zone
    ) -> tuple[ChoiceResult, DuelOutcome | None]:
        """Принимает ход игрока и фиксирует его: повторное нажатие ход не меняет (9.9).

        Раунд не рассчитывается здесь: когда оба выбрали, сессия переходит в ROLLING,
        а итог выдаёт resolve_round после паузы «на обдумывание».

        Returns:
            Результат выбора; outcome всегда None (расчёт — отдельным вызовом resolve_round).
        """
        if session.phase is not DuelPhase.CHOOSING:
            raise ValueError(f"choose вызван в фазе {session.phase}")
        is_attacker = player.id == session.attacker_id
        if is_attacker and kind is not MoveKind.ATTACK:
            return ChoiceResult.MUST_ATTACK, None
        if not is_attacker and kind is not MoveKind.DEFEND:
            return ChoiceResult.MUST_DEFEND, None
        if player.choice is not None:
            return ChoiceResult.ALREADY_CHOSEN, None
        player.choice = zone
        session.surrender_confirm_id = None
        if session.p1.choice is not None and session.p2.choice is not None:
            session.phase = DuelPhase.ROLLING
            return ChoiceResult.ROUND_RESOLVED, None
        return ChoiceResult.ACCEPTED, None

    def resolve_round(self, session: DuelSession) -> DuelOutcome | None:
        """Считает раунд, когда оба выбрали (фаза ROLLING). Идемпотентна.

        Returns:
            Итог боя при нокауте, иначе None; None и если бой уже не в фазе броска.
        """
        if self.get_session(session.chat_id, session.message_id) is not session:
            return None
        if session.phase is not DuelPhase.ROLLING:
            return None
        return self._resolve_round(session)

    def _resolve_round(self, session: DuelSession) -> DuelOutcome | None:
        """Рассчитывает раунд, когда оба выбрали. Возвращает итог, если бой окончен нокаутом."""
        att, dfn = session.attacker, session.defender
        is_blocked = att.choice == dfn.choice
        if not is_blocked:
            dfn.hp -= 1
        session.last_log = get_round_phrase(att.choice, is_blocked, att.name, dfn.name)

        if dfn.hp <= 0:
            session.last_log = get_knockout_phrase(att.name, dfn.name)
            self._finish(session)
            return DuelOutcome(OutcomeKind.KNOCKOUT, session, winner=att, loser=dfn)

        session.attacker_id = dfn.id
        session.p1.choice = session.p2.choice = None
        session.phase = DuelPhase.CHOOSING
        return None

    # ---------- Сдача и таймаут ----------

    def request_surrender(self, session: DuelSession, player: Player) -> bool:
        """Первое нажатие «Сдаться» просит подтверждения. True — сдача подтверждена вторым нажатием."""
        if session.surrender_confirm_id == player.id:
            return True
        session.surrender_confirm_id = player.id
        return False

    def surrender(self, session: DuelSession, loser: Player) -> DuelOutcome:
        self._finish(session)
        return DuelOutcome(OutcomeKind.SURRENDER, session, winner=session.get_opponent(loser.id), loser=loser)

    def resolve_timeout(self, session: DuelSession) -> DuelOutcome | None:
        """Завершает бой по времени. None — бой уже был завершён иначе (ничья — это OutcomeKind.DRAW)."""
        if self.get_session(session.chat_id, session.message_id) is not session:
            return None
        self._finish(session)
        p1, p2 = session.p1, session.p2
        if p1.hp == p2.hp:
            return DuelOutcome(OutcomeKind.DRAW, session)
        winner, loser = (p1, p2) if p1.hp > p2.hp else (p2, p1)
        return DuelOutcome(OutcomeKind.TIMEOUT, session, winner=winner, loser=loser)
