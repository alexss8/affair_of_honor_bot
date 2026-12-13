"""Обезличивание базы: scripts/anonymize_db.py."""

import importlib.util
import sqlite3
from pathlib import Path

import pytest

from bot.storage import migrations
from bot.storage.migrations import SCHEMA_VERSION

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "anonymize_db.py"


def _load_anonymize():
    spec = importlib.util.spec_from_file_location("anonymize_db", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def legacy_db(tmp_path):
    """База схемы v6, в которой ники ещё содержат @username и настоящие имена."""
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
            (-2002, "Анна Петрова", 1, 0),
        ],
    )
    conn.execute("INSERT INTO tournaments (chat_id, title, ended_at) VALUES (-1001, 'Осень', CURRENT_TIMESTAMP)")
    conn.executemany(
        "INSERT INTO tournament_ratings (tournament_id, nickname, rating, wins, losses, rating_seq) "
        "VALUES (1, ?, ?, ?, ?, ?)",
        [("Анна Петрова", 1520, 2, 1, 5), ("@anna_p", 1540, 1, 0, 1), ("Борис", 1460, 0, 2, 9)],
    )
    conn.commit()
    yield path
    conn.close()


def _nicks(path: Path) -> set[str]:
    conn = sqlite3.connect(path)
    try:
        found = {row[0] for row in conn.execute("SELECT nickname FROM stats")}
        found |= {row[0] for row in conn.execute("SELECT nickname FROM tournament_ratings")}
    finally:
        conn.close()
    return found


def test_list_writes_one_line_per_nick_and_changes_nothing(legacy_db, tmp_path, capsys):
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    before = legacy_db.read_bytes()

    assert anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--list"]) == 0

    assert legacy_db.read_bytes() == before
    lines = [line for line in map_path.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
    assert [line.split("\t")[0] for line in lines] == ["@anna_p", "Анна Петрова", "Борис"]
    assert all(line.split("\t")[1] == "" for line in lines)
    output = capsys.readouterr().out
    assert "Ников в базе: 3" in output
    assert "записей: 7" in output


def test_list_shows_rows_per_nick(legacy_db, tmp_path, capsys):
    anonymize = _load_anonymize()

    anonymize.main(["--db", str(legacy_db), "--map", str(tmp_path / "n.tsv"), "--list"])

    output = capsys.readouterr().out
    assert "Анна Петрова — 3" in output  # две строки stats и одна турнирная
    assert "@anna_p — 2" in output


def test_apply_replaces_nicks_and_merges_rows(legacy_db, tmp_path, capsys):
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    map_path.write_text(
        "# правка владельца\n"
        "Анна Петрова\tАнна\n"
        "@anna_p\tАнна\n"  # тот же человек — строки сливаются
        "Борис\tБорис\n",
        encoding="utf-8",
    )

    assert anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"]) == 0

    assert _nicks(legacy_db) == {"Анна", "Борис"}
    conn = sqlite3.connect(legacy_db)
    try:
        assert conn.execute(
            "SELECT wins, losses FROM stats WHERE chat_id = -1001 AND nickname = 'Анна'"
        ).fetchone() == (5, 1)
        assert conn.execute(
            "SELECT wins, losses FROM stats WHERE chat_id = -2002 AND nickname = 'Анна'"
        ).fetchone() == (1, 0)
        assert conn.execute(
            "SELECT rating, wins, losses, rating_seq FROM tournament_ratings WHERE nickname = 'Анна'"
        ).fetchone() == (1540, 3, 1, 1)  # рейтинг — максимум, порядок — минимум
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    finally:
        conn.close()
    output = capsys.readouterr().out
    assert "stats: строк 4 → 3" in output
    assert "tournament_ratings: строк 3 → 2" in output
    assert "Ников с «@» после замены: 0" in output


def test_apply_twice_changes_nothing(legacy_db, tmp_path, capsys):
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    map_path.write_text("Анна Петрова\tАнна\n@anna_p\tАнна\nБорис\t \n", encoding="utf-8")

    assert anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"]) == 0
    capsys.readouterr()
    second = anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"])

    assert second == 0
    assert "менять нечего" in capsys.readouterr().out
    assert _nicks(legacy_db) == {"Анна", "Борис"}


def test_empty_new_nick_keeps_a_valid_old_nick(legacy_db, tmp_path):
    """Пустой второй столбец — «оставить как есть», если старый ник допустим без замены."""
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    map_path.write_text("Анна Петрова\tАннаПетрова\n@anna_p\tАнна\nБорис\t\n", encoding="utf-8")

    assert anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"]) == 0

    assert _nicks(legacy_db) == {"АннаПетрова", "Анна", "Борис"}


def test_apply_refuses_to_keep_a_nick_with_a_space(legacy_db, tmp_path, capsys):
    """Ник с пробелом нельзя оставить: новый формат — одно слово, иначе такой ник нельзя ввести в боте."""
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    map_path.write_text("Анна Петрова\t\n@anna_p\tАнна\nБорис\t\n", encoding="utf-8")
    before = legacy_db.read_bytes()

    assert anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"]) == 1

    assert "не подходит как итоговый" in capsys.readouterr().out
    assert legacy_db.read_bytes() == before


def test_apply_refuses_to_keep_a_nick_with_at_sign(legacy_db, tmp_path, capsys):
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    map_path.write_text("Анна Петрова\t\n@anna_p\t\nБорис\t\n", encoding="utf-8")
    before = legacy_db.read_bytes()

    assert anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"]) == 1

    assert "@anna_p" in capsys.readouterr().out
    assert legacy_db.read_bytes() == before


def test_apply_refuses_nick_missing_from_the_file(legacy_db, tmp_path, capsys):
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    map_path.write_text("Анна Петрова\tАнна\n", encoding="utf-8")
    before = legacy_db.read_bytes()

    assert anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"]) == 1

    assert "в файле нет 2 ников из базы" in capsys.readouterr().out
    assert legacy_db.read_bytes() == before


@pytest.mark.parametrize("bad", ["@чужой_ник", "Я" * 25, "/команда"])
def test_apply_refuses_invalid_new_nick(legacy_db, tmp_path, capsys, bad):
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    map_path.write_text(f"Анна Петрова\t{bad}\n@anna_p\tАнна\nБорис\tБорис\n", encoding="utf-8")
    before = legacy_db.read_bytes()

    assert anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"]) == 1

    assert "не подходит" in capsys.readouterr().out
    assert legacy_db.read_bytes() == before


def test_duplicate_old_nick_in_the_file_is_refused(legacy_db, tmp_path, capsys):
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    map_path.write_text("Анна Петрова\tАнна\nАнна Петрова\tАня\n@anna_p\tАнна\nБорис\tБорис\n", encoding="utf-8")

    assert anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"]) == 1

    assert "уже встречался" in capsys.readouterr().out


def test_nick_with_a_space_cannot_be_applied(legacy_db, tmp_path, capsys):
    """Пробел в нике запрещён валидатором: скрипт отказывает, а не пишет такой ник в базу."""
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    map_path.write_text("Анна Петрова\tАннаПетрова\n@anna_p\tЛейтенант Харин\nБорис\tБорис\n", encoding="utf-8")
    before = legacy_db.read_bytes()

    assert anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"]) == 1

    assert "не подходит как итоговый" in capsys.readouterr().out
    assert legacy_db.read_bytes() == before


def test_missing_database_is_reported(tmp_path, capsys):
    anonymize = _load_anonymize()

    assert anonymize.main(["--db", str(tmp_path / "nope.db"), "--map", str(tmp_path / "m.tsv"), "--list"]) == 1
    assert "База не найдена" in capsys.readouterr().out


def test_old_nick_values_are_gone_from_the_file(legacy_db, tmp_path):
    """После VACUUM прежних значений нет не только в таблицах, но и в свободных страницах файла."""
    anonymize = _load_anonymize()
    map_path = tmp_path / "nicks.tsv"
    map_path.write_text("Анна Петрова\tАнна\n@anna_p\tАнна\nБорис\tБорис\n", encoding="utf-8")

    anonymize.main(["--db", str(legacy_db), "--map", str(map_path), "--apply"])

    raw = legacy_db.read_bytes()
    assert "Анна Петрова".encode() not in raw
    assert b"@anna_p" not in raw
