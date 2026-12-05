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


def _version(path) -> int:
    with sqlite3.connect(path) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def _tables(path) -> set[str]:
    with sqlite3.connect(path) as conn:
        return {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_new_database_gets_latest_schema(tmp_path):
    db = tmp_path / "new.db"
    SQLiteRepository(str(db)).init()

    assert SCHEMA_VERSION >= 2
    assert _version(db) == SCHEMA_VERSION
    assert {"stats", "duels_history", "chat_users", "suspended_duels", "suspended_invites"} <= _tables(db)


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

    repo = SQLiteRepository(str(db))
    assert repo.init() == 5

    # Check that the new columns exist and can be queried
    with sqlite3.connect(db) as conn:
        cursor = conn.execute("SELECT custom_title, tag_checked_at FROM chat_users WHERE user_id = 10")
        row = cursor.fetchone()
        assert row == (None, None)


def test_legacy_database_is_upgraded_without_data_loss(tmp_path):
    db = tmp_path / "legacy.db"
    with sqlite3.connect(db) as conn:
        for statement in LEGACY_SCHEMA:
            conn.execute(statement)
        conn.execute("INSERT INTO stats VALUES (-1001, 10, '@alice', 7, 2)")
        conn.execute("INSERT INTO duels_history (chat_id, winner_id, loser_id) VALUES (-1001, 10, 20)")
    conn.close()

    repo = SQLiteRepository(str(db))
    repo.init()

    assert _version(db) == SCHEMA_VERSION
    assert [(s.nickname, s.wins, s.losses) for s in repo.get_top(-1001)] == [("@alice", 7, 2)]
    assert repo.get_health_stats()["total_duels"] == 1
    assert "suspended_duels" in _tables(db)


def test_html_escaped_names_are_unescaped(tmp_path):
    """До 7.0 имена хранились экранированными для HTML; миграция возвращает их сырыми."""
    db = tmp_path / "escaped.db"
    with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:2]):
        SQLiteRepository(str(db)).init()
    escaped = "&lt;b&gt;Tom &amp; Jerry&lt;/b&gt; O&#x27;Brien"
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO stats VALUES (-1001, 10, ?, 3, 1)", (escaped,))
        conn.execute("INSERT INTO stats VALUES (-1001, 20, '@alice', 1, 3)")
        conn.execute(
            "INSERT INTO suspended_duels (chat_id, message_id, p1_id, p1_name, p2_id, p2_name, last_log) "
            "VALUES (-1001, 500, 10, ?, 20, '@alice', ?)",
            (escaped, f"🩸 {escaped} бьёт сверху"),
        )
        conn.execute(
            "INSERT INTO suspended_invites "
            "(chat_id, message_id, challenger_id, challenger_name, target_id, target_name) "
            "VALUES (-1001, 501, 20, '@alice', 10, ?)",
            (escaped,),
        )
    conn.close()

    SQLiteRepository(str(db)).init()

    raw = "<b>Tom & Jerry</b> O'Brien"
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT nickname FROM stats ORDER BY user_id").fetchall() == [(raw,), ("@alice",)]
        assert conn.execute("SELECT p1_name, p2_name, last_log FROM suspended_duels").fetchall() == [
            (raw, "@alice", f"🩸 {raw} бьёт сверху")
        ]
        assert conn.execute("SELECT challenger_name, target_name FROM suspended_invites").fetchall() == [
            ("@alice", raw)
        ]
    conn.close()
    assert _version(db) == SCHEMA_VERSION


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
