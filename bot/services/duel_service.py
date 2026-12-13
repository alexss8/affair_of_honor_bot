"""Единое место завершения дуэли: запись результата в БД и лог."""

import logging
from dataclasses import dataclass

from bot.domain.models import DuelOutcome, RatingChange
from bot.storage.base import BaseRepository


@dataclass(frozen=True)
class FinishedDuel:
    outcome: DuelOutcome
    duel_no: int | None  # номер боя в чате (в памяти, до перезапуска) — только для карточки итога
    rating_change: RatingChange | None = None  # None — в чате нет открытого турнира или ничья


class DuelService:
    def __init__(self, repo: BaseRepository, logger: logging.Logger):
        self.repo = repo
        self.logger = logger
        self._duel_counts: dict[int, int] = {}

    def finish(self, outcome: DuelOutcome) -> FinishedDuel:
        session = outcome.session
        duel_no = None
        rating_change = None
        if outcome.is_rated:
            winner, loser = outcome.winner, outcome.loser
            duel_no = self._duel_counts.get(session.chat_id, 0) + 1
            self._duel_counts[session.chat_id] = duel_no
            self.repo.record_duel(session.chat_id, winner.name, loser.name)
            self.logger.info(
                "Дуэль завершена (%s). Победитель: %s (%s HP), проигравший: %s (%s HP)",
                outcome.kind,
                winner.name,
                winner.hp,
                loser.name,
                loser.hp,
            )
            rating_change = self.repo.record_tournament_duel(session.chat_id, winner.name, loser.name)
            if rating_change is not None:
                self.logger.info(
                    "Турнир «%s»: %s %s (+%s), %s %s (-%s)",
                    rating_change.title,
                    winner.name,
                    rating_change.winner_rating,
                    rating_change.delta,
                    loser.name,
                    rating_change.loser_rating,
                    rating_change.delta,
                )
        else:
            self.logger.info("Дуэль завершилась ничьей.")
        return FinishedDuel(outcome=outcome, duel_no=duel_no, rating_change=rating_change)
