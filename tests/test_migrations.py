"""Миграции схемы SQLite через PRAGMA user_version."""

import sqlite3
from unittest.mock import patch

import pytest

from bot.storage import migrations
from bot.storage.migrations import SCHEMA_VERSION
from bot.storage.sqlite_repo import SQLiteRepository

# Схема базы на сервере до появления миграций (user_version = 0).
LEGACY_SCHEMA = (
    "CREATE TABLE stats (chat_id INTEGER, user_id INTEGER, nickname TEXT, "
    "wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0, PRIMARY KEY (chat_id, user_id))",
    "CREATE TABLE duels_history (duel_id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, "
    "winner_id INTEGER, loser_id INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
    "CREATE TABLE chat_users (chat_id INTEGER, user_id INTEGER, username TEXT, first_name TEXT, "
    "PRIMARY KEY (chat_id, user_id))",
)
# Таблицы с персональными данными, которые больше не нужны (миграция 6 удаляет их).
GONE_TABLES = {"duels_history", "chat_users", "suspended_duels", "suspended_invites"}
# Колонки, которых не должно остаться ни в одной таблице: ID, @username и настоящие имена.
PD_COLUMNS = {"user_id", "winner_id", "loser_id", "username", "first_name", "custom_title"}


def _version(path) -> int:
    with sqlite3.connect(path) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def _tables(path) -> set[str]:
    with sqlite3.connect(path) as conn:
        return {
            name
            for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            if not name.startswith("sqlite_")
        }


def _columns(path) -> set[str]:
    with sqlite3.connect(path) as conn:
        tables = [name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {row[1] for table in tables for row in conn.execute(f"PRAGMA table_info({table})")}


def test_new_database_gets_latest_schema(tmp_path):
    db = tmp_path / "new.db"
    SQLiteRepository(str(db)).init()

    assert SCHEMA_VERSION == 6
    assert _version(db) == SCHEMA_VERSION
    assert _tables(db) == {"stats", "tournaments", "tournament_ratings"}


def test_new_database_has_no_personal_data_columns(tmp_path):
    """9.10: в схеме нет ни Telegram ID, ни @username, ни имён — только ники игроков."""
    db = tmp_path / "new.db"
    SQLiteRepository(str(db)).init()

    assert _columns(db) & PD_COLUMNS == set()


def test_v5_user_tags_migration(tmp_path):
    """Миграция v5 добавляет колонки custom_title и tag_checked_at в chat_users."""
    db = tmp_path / "v4.db"
    conn = sqlite3.connect(db)
    for migration in migrations.MIGRATIONS[:4]:
        migration(conn)
    conn.execute("PRAGMA user_version = 4")
    conn.execute("INSERT INTO chat_users VALUES (-1001, 10, '@alice', 'Alice')")
    conn.commit()
    conn.close()

    with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:5]):
        assert SQLiteRepository(str(db)).init() == 5

    with sqlite3.connect(db) as conn:
        row = conn.execute("SELECT custom_title, tag_checked_at FROM chat_users WHERE user_id = 10").fetchone()
        assert row == (None, None)


def test_legacy_database_is_upgraded_without_data_loss(tmp_path):
    db = tmp_path / "legacy.db"
    with sqlite3.connect(db) as conn:
        for statement in LEGACY_SCHEMA:
            conn.execute(statement)
        conn.execute("INSERT INTO stats VALUES (-1001, 10, 'Лучник', 7, 2)")
        conn.execute("INSERT INTO stats VALUES (-1001, 20, 'Мечник', 2, 7)")
        conn.execute("INSERT INTO duels_history (chat_id, winner_id, loser_id) VALUES (-1001, 10, 20)")
    conn.close()

    repo = SQLiteRepository(str(db))
    repo.init()

    assert _version(db) == SCHEMA_VERSION
    assert [(s.nickname, s.wins, s.losses) for s in repo.get_top(-1001)] == [("Лучник", 7, 2), ("Мечник", 2, 7)]
    assert repo.get_health_stats()["duels"] == 9
    assert _tables(db).isdisjoint(GONE_TABLES)
    assert _columns(db) & PD_COLUMNS == set()


def test_same_nick_rows_are_merged(tmp_path):
    """Два набора цифр на один ник складываются: на сервере таких пар две (регистр буквы)."""
    db = tmp_path / "dup.db"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE stats (chat_id INTEGER, user_id INTEGER, nickname TEXT, "
            "wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0, PRIMARY KEY (chat_id, user_id))"
        )
        conn.execute("INSERT INTO stats VALUES (-1001, 10, 'Вася', 3, 1)")
        conn.execute("INSERT INTO stats VALUES (-1001, 20, 'Вася', 4, 2)")
        conn.execute("INSERT INTO stats VALUES (-1001, 30, NULL, 9, 9)")  # без ника — отбрасывается
    conn.close()

    repo = SQLiteRepository(str(db))
    repo.init()

    assert [(s.nickname, s.wins, s.losses) for s in repo.get_top(-1001)] == [("Вася", 7, 3)]
    stats = repo.get_health_stats()
    assert (stats["players"], stats["duels"]) == (1, 7)


def test_html_escaped_names_are_unescaped(tmp_path):
    """До 7.0 имена хранились экранированными для HTML; миграция v3 возвращает их сырыми."""
    db = tmp_path / "escaped.db"
    with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:2]):
        SQLiteRepository(str(db)).init()
    escaped = "&lt;b&gt;Tom &amp; Jerry&lt;/b&gt; O&#x27;Brien"
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO stats VALUES (-1001, 10, ?, 3, 1)", (escaped,))
        conn.execute("INSERT INTO stats VALUES (-1001, 20, '@alice', 1, 3)")
    conn.close()

    with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:3]):
        assert SQLiteRepository(str(db)).init() == 3

    raw = "<b>Tom & Jerry</b> O'Brien"
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT nickname FROM stats ORDER BY user_id").fetchall() == [(raw,), ("@alice",)]


def test_init_is_idempotent(tmp_path):
    db = tmp_path / "twice.db"
    SQLiteRepository(str(db)).init()
    repo = SQLiteRepository(str(db))
    repo.init()
    assert _version(db) == SCHEMA_VERSION


def test_failed_migration_is_rolled_back(tmp_path):
    db = tmp_path / "broken.db"

    def broken(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE half_done (x INTEGER)")
        raise sqlite3.OperationalError("boom")

    with patch.object(migrations, "MIGRATIONS", (*migrations.MIGRATIONS, broken)):
        with pytest.raises(sqlite3.OperationalError):
            SQLiteRepository(str(db)).init()

    assert _version(db) == SCHEMA_VERSION  # успешные миграции до сломанной остались
    assert "half_done" not in _tables(db)


def test_database_newer_than_code_is_refused(tmp_path):
    db = tmp_path / "future.db"
    with sqlite3.connect(db) as conn:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.close()

    with pytest.raises(RuntimeError, match="новее"):
        SQLiteRepository(str(db)).init()
