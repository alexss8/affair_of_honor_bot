import os
import re
import sqlite3

from bot.domain.models import PlayerStats, RatingChange, Tournament, TournamentStanding
from bot.domain.rating import START_RATING, elo_delta
from bot.storage.migrations import migrate

# Схема без персональных данных (миграция 6): версия, с которой файл базы нуждается в VACUUM.
NICKNAMES_ONLY_VERSION = 6

_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def _text(value: str | None) -> str | None:
    """Текст, который можно записать в базу: одиночные суррогаты (их нельзя закодировать в UTF-8) → «�».

    Любые нормальные символы (кириллица, эмодзи, RTL и т.д.) не меняются.
    """
    return None if value is None else _LONE_SURROGATE.sub("\ufffd", value)


class SQLiteRepository:
    def __init__(self, db_path: str = "duels.db"):
        self.db_path = db_path
        self._conn: sqlite3.Connection | None = None

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path, timeout=10.0, check_same_thread=False)
        return self._conn

    def close(self) -> None:
        """Закрывает соединение (повторный вызов безопасен).

        При закрытии последнего соединения SQLite переносит WAL в основной файл и удаляет -wal.
        """
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def init(self) -> int:
        """Настраивает соединение и применяет миграции схемы. Возвращает версию схемы."""
        conn = self._get_conn()
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        was_version = conn.execute("PRAGMA user_version").fetchone()[0]
        version = migrate(conn)
        if was_version < NICKNAMES_ONLY_VERSION:
            # Удалённые таблицы оставили бы прежние значения в свободных страницах файла: VACUUM
            # переписывает базу целиком, secure_delete затирает освобождённое место.
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute("VACUUM")
        if os.path.exists(self.db_path):
            os.chmod(self.db_path, 0o600)
        return version

    def record_duel(self, chat_id: int, winner_name: str, loser_name: str) -> None:
        """Записывает итог боя в рейтинг чата по никам: у каждого ника одна строка."""
        conn = self._get_conn()
        with conn:
            for nick, w_inc, l_inc in ((winner_name, 1, 0), (loser_name, 0, 1)):
                nick = _text(nick)
                conn.execute(
                    "INSERT INTO stats (chat_id, nickname, wins, losses) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(chat_id, nickname) DO UPDATE SET "
                    "wins = wins + ?, losses = losses + ?",
                    (chat_id, nick, w_inc, l_inc, w_inc, l_inc),
                )

    def get_top(self, chat_id: int, limit: int = 10) -> list[PlayerStats]:
        cur = self._get_conn().cursor()
        cur.execute(
            "SELECT nickname, wins, losses FROM stats WHERE chat_id = ? ORDER BY wins DESC, losses ASC LIMIT ?",
            (chat_id, limit),
        )
        return [PlayerStats(nick, wins, losses) for nick, wins, losses in cur.fetchall()]

    def reset_top(self, chat_id: int) -> int:
        """Стирает рейтинг чата (таблица stats).

        Returns:
            Сколько игроков убрано из топа.
        """
        conn = self._get_conn()
        with conn:
            return conn.execute("DELETE FROM stats WHERE chat_id = ?", (chat_id,)).rowcount

    def start_tournament(self, chat_id: int, title: str) -> Tournament | None:
        """Открывает турнир в чате. Returns: турнир или None, если в чате уже открыт другой."""
        conn = self._get_conn()
        try:
            with conn:
                cur = conn.execute("INSERT INTO tournaments (chat_id, title) VALUES (?, ?)", (chat_id, _text(title)))
        except sqlite3.IntegrityError:  # unique index: one open tournament per chat
            return None
        return Tournament(cur.lastrowid, chat_id, _text(title))

    def get_active_tournament(self, chat_id: int) -> Tournament | None:
        row = (
            self._get_conn()
            .execute("SELECT tournament_id, title FROM tournaments WHERE chat_id = ? AND ended_at IS NULL", (chat_id,))
            .fetchone()
        )
        return Tournament(row[0], chat_id, row[1]) if row else None

    def end_tournament(self, chat_id: int) -> Tournament | None:
        """Закрывает открытый турнир чата; таблица остаётся в базе. Returns: закрытый турнир или None."""
        tournament = self.get_active_tournament(chat_id)
        if tournament is None:
            return None
        conn = self._get_conn()
        with conn:
            conn.execute(
                "UPDATE tournaments SET ended_at = CURRENT_TIMESTAMP WHERE tournament_id = ?",
                (tournament.tournament_id,),
            )
        return tournament

    def record_tournament_duel(self, chat_id: int, winner_name: str, loser_name: str) -> RatingChange | None:
        """Пересчитывает Elo участников открытого турнира чата. Без турнира ничего не пишет и возвращает None."""
        tournament = self.get_active_tournament(chat_id)
        if tournament is None:
            return None
        winner_name, loser_name = _text(winner_name), _text(loser_name)
        conn = self._get_conn()
        with conn:
            winner_before = self._tournament_rating(conn, tournament.tournament_id, winner_name)
            loser_before = self._tournament_rating(conn, tournament.tournament_id, loser_name)
            delta = elo_delta(winner_before, loser_before)
            # Every duel changes both ratings, so each player gets a fresh "reached at" number.
            last_seq = conn.execute(
                "SELECT COALESCE(MAX(rating_seq), 0) FROM tournament_ratings WHERE tournament_id = ?",
                (tournament.tournament_id,),
            ).fetchone()[0]
            for nick, rating, w_inc, l_inc, seq in (
                (winner_name, winner_before + delta, 1, 0, last_seq + 1),
                (loser_name, loser_before - delta, 0, 1, last_seq + 2),
            ):
                conn.execute(
                    "INSERT INTO tournament_ratings (tournament_id, nickname, rating, wins, losses, rating_seq) "
                    "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(tournament_id, nickname) DO UPDATE SET "
                    "rating = excluded.rating, rating_seq = excluded.rating_seq, "
                    "wins = wins + excluded.wins, losses = losses + excluded.losses",
                    (tournament.tournament_id, _text(nick), rating, w_inc, l_inc, seq),
                )
        return RatingChange(tournament.title, winner_before + delta, loser_before - delta, delta)

    @staticmethod
    def _tournament_rating(conn: sqlite3.Connection, tournament_id: int, nickname: str) -> int:
        row = conn.execute(
            "SELECT rating FROM tournament_ratings WHERE tournament_id = ? AND nickname = ?",
            (tournament_id, nickname),
        ).fetchone()
        return row[0] if row else START_RATING

    def get_tournament_standings(self, tournament_id: int, limit: int = 10) -> list[TournamentStanding]:
        """Таблица турнира: Elo → победы минус поражения → победы → кто раньше достиг своего рейтинга."""
        rows = (
            self._get_conn()
            .execute(
                "SELECT nickname, rating, wins, losses FROM tournament_ratings WHERE tournament_id = ? "
                "ORDER BY rating DESC, wins - losses DESC, wins DESC, rating_seq ASC LIMIT ?",
                (tournament_id, limit),
            )
            .fetchall()
        )
        return [TournamentStanding(*row) for row in rows]

    def get_health_stats(self) -> dict:
        """Сводка для /status: только агрегаты, без имён и идентификаторов игроков."""
        cur = self._get_conn().cursor()
        # У каждого боя ровно один победитель, поэтому сумма побед равна числу учтённых боёв.
        cur.execute("SELECT COUNT(*), COALESCE(SUM(wins), 0) FROM stats")
        players, duels = cur.fetchone()
        db_size_kb = round(os.path.getsize(self.db_path) / 1024, 1) if os.path.exists(self.db_path) else 0.0
        return {"players": players, "duels": duels, "db_size_kb": db_size_kb}
