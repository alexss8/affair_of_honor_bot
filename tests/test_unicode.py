"""Любые символы из Telegram (ники игроков, названия турниров) сохраняются в SQLite и читаются без искажений."""

import pytest

from bot.storage.sqlite_repo import SQLiteRepository

CHAT = -1001

# Имена, которые Telegram пропускает: письменности, эмодзи, диакритика, невидимые символы, SQL в тексте.
VALID_NAMES = [
    "Вася Пупкин",
    "👨‍👩‍👧 🔥",
    "Zalgo̷̢͝ é",
    "مرحبا",
    "王小明",
    "O'Brien\"; DROP TABLE stats; --",
    "a\u200bb",
    "<b>&amp;</b>",
]
# Одиночный суррогат: строка Python, которую нельзя закодировать в UTF-8 (может прийти из JSON-экранирования).
BROKEN_NAME = "a\ud800b"
BROKEN_STORED = "a\ufffdb"

CASES = [(name, name) for name in VALID_NAMES] + [(BROKEN_NAME, BROKEN_STORED)]


@pytest.fixture
def repo(tmp_path):
    r = SQLiteRepository(str(tmp_path / "unicode.db"))
    r.init()
    yield r
    r.close()


@pytest.mark.parametrize("name, stored", CASES)
def test_rating_keeps_any_name(repo, name, stored):
    repo.record_duel(CHAT, name, "@bob")

    assert [s.nickname for s in repo.get_top(CHAT, 10)] == [stored, "@bob"]


@pytest.mark.parametrize("name, stored", CASES)
def test_tournament_keeps_any_name(repo, name, stored):
    tournament = repo.start_tournament(CHAT, name)

    assert tournament.title == stored
    repo.record_tournament_duel(CHAT, name, "@bob")
    assert [s.nickname for s in repo.get_tournament_standings(tournament.tournament_id)] == [stored, "@bob"]


def test_broken_name_does_not_break_the_write(repo):
    """Одиночный суррогат заменяется на «�» — запись проходит, а не падает с UnicodeEncodeError."""
    repo.record_duel(CHAT, BROKEN_NAME, "@bob")

    rows = repo._conn.execute("SELECT nickname FROM stats WHERE chat_id = ? ORDER BY nickname", (CHAT,)).fetchall()
    assert sorted(r[0] for r in rows) == sorted([BROKEN_STORED, "@bob"])
