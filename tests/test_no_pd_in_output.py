"""Вывод scripts/inspect_db.py не должен содержать ников и личных значений."""

import importlib.util
import sqlite3
from pathlib import Path

import pytest

from bot.storage import migrations
from bot.storage.migrations import SCHEMA_VERSION

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "inspect_db.py"

# Значения, которые ни при каких условиях не должны попасть в вывод.
SECRET_NICKS = ("Анна Петрова", "@anna_p", "Борис", "Виктория-Мария", "secret-nick-42")


def _load_inspect():
    spec = importlib.util.spec_from_file_location("inspect_db", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def sample_db(tmp_path):
    """База схемы v6 с никами, похожими на настоящие имена и @username."""
    path = tmp_path / "duels.db"
    conn = sqlite3.connect(path)
    for migration in migrations.MIGRATIONS:
        migration(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.executemany(
        "INSERT INTO stats (chat_id, nickname, wins, losses) VALUES (?, ?, ?, ?)",
        [
            (-1001, "Анна Петрова", 3, 1),
            (-1001, "@anna_p", 2, 0),
            (-1001, "Борис", 0, 4),
            (-2002, "Виктория-Мария", 1, 0),
            (-2002, "secret-nick-42", 5, 5),
        ],
    )
    conn.execute("INSERT INTO tournaments (chat_id, title, ended_at) VALUES (-1001, 'Осень', CURRENT_TIMESTAMP)")
    conn.executemany(
        "INSERT INTO tournament_ratings (tournament_id, nickname, rating, wins, losses, rating_seq) "
        "VALUES (1, ?, ?, ?, ?, ?)",
        [("Анна Петрова", 1520, 2, 1, 5), ("@anna_p", 1540, 1, 0, 1), ("secret-nick-42", 1460, 0, 2, 9)],
    )
    conn.commit()
    conn.close()
    return path


def test_output_contains_no_nick_values(sample_db, capsys):
    module = _load_inspect()
    assert module.main(["--db", str(sample_db)]) == 0
    out = capsys.readouterr().out
    for nick in SECRET_NICKS:
        assert nick not in out, f"ник «{nick}» попал в вывод"


def test_output_contains_no_at_sign_or_long_digits(sample_db, capsys):
    module = _load_inspect()
    assert module.main(["--db", str(sample_db)]) == 0
    out = capsys.readouterr().out
    assert "@" not in out
    assert not any(len(chunk) >= 9 and chunk.isdigit() for chunk in out.replace("|", " ").split())


def test_reports_row_counts_per_table(sample_db, capsys):
    module = _load_inspect()
    assert module.main(["--db", str(sample_db)]) == 0
    out = capsys.readouterr().out
    assert "stats" in out
    assert "tournament_ratings" in out
    # 5 строк в stats, 3 в tournament_ratings — числа в выводе есть
    assert "5" in out
    assert "3" in out


def test_missing_database_returns_one(tmp_path, capsys):
    module = _load_inspect()
    assert module.main(["--db", str(tmp_path / "nope.db")]) == 1
    out = capsys.readouterr().out
    assert "не найдена" in out.lower()


def test_not_a_database_returns_one(tmp_path, capsys):
    path = tmp_path / "junk.db"
    path.write_text("это не база", encoding="utf-8")
    module = _load_inspect()
    assert module.main(["--db", str(path)]) == 1


def test_schema_version_is_reported_and_database_is_not_modified(sample_db, capsys):
    before = sample_db.read_bytes()
    module = _load_inspect()
    assert module.main(["--db", str(sample_db)]) == 0
    out = capsys.readouterr().out
    assert str(SCHEMA_VERSION) in out
    assert sample_db.read_bytes() == before, "скрипт не должен менять базу"


def test_summary_lists_counts_of_players_and_duels(sample_db, capsys):
    module = _load_inspect()
    assert module.main(["--db", str(sample_db)]) == 0
    out = capsys.readouterr().out
    assert "уникальных ников" in out.lower()
