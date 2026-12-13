"""Сводка по базе без персональных данных: только имена таблиц, счётчики и суммы.

Правило проекта: в контекст ассистента не попадает ни одно значение из базы. Поэтому
скрипт печатает имена таблиц и колонок из схемы, число строк, суммы, минимум и максимум —
и никогда сами ники. Чтение только на чтение: файл базы не меняется.

    python scripts/inspect_db.py --db duels.db

Белый список — `PRAGMA table_info` и агрегаты. Текстовые колонки в вывод не попадают даже
в виде длины строки: по ней можно вычислить имя.
"""

import argparse
import os
import sqlite3
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Таблицы, у которых считаем строки и суммы. Порядок — как в схеме.
TABLES: tuple[str, ...] = ("stats", "tournaments", "tournament_ratings")

# Числовые колонки, для которых печатаются сумма/минимум/максимум.
NUMERIC_SUMS = {
    "stats": ("wins", "losses"),
    "tournament_ratings": ("rating", "wins", "losses"),
}


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def open_readonly(path: Path) -> sqlite3.Connection:
    """Открывает базу только на чтение: скрипт ничего не меняет и не создаёт."""
    uri = f"file:{path.as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def summarize(conn: sqlite3.Connection) -> list[str]:
    """Строки отчёта: имена из схемы и числа, ни одного значения данных."""
    lines: list[str] = []
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    lines.append(f"Схема: v{version}")
    lines.append("")

    for table in TABLES:
        if not _table_exists(conn, table):
            lines.append(f"{table}: нет в базе")
            continue
        rows = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        columns = ", ".join(_columns(conn, table))
        lines.append(f"{table}: строк {rows}")
        lines.append(f"  колонки: {columns}")
        for column in NUMERIC_SUMS.get(table, ()):
            if column not in _columns(conn, table):
                continue
            total, low, high = conn.execute(
                f"SELECT COALESCE(SUM({column}), 0), MIN({column}), MAX({column}) FROM {table}"
            ).fetchone()
            lines.append(f"  {column}: сумма {total}, минимум {low}, максимум {high}")

    if _table_exists(conn, "stats"):
        unique = conn.execute("SELECT COUNT(DISTINCT nickname) FROM stats").fetchone()[0]
        duels = conn.execute("SELECT COALESCE(SUM(wins), 0) FROM stats").fetchone()[0]
        lines.append("")
        lines.append(f"Игроков (уникальных ников): {unique}")
        lines.append(f"Побед всего (боёв завершено): {duels}")
    if _table_exists(conn, "tournament_ratings"):
        lines.append(
            "Участников турниров (уникальных ников): "
            + str(conn.execute("SELECT COUNT(DISTINCT nickname) FROM tournament_ratings").fetchone()[0])
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Сводка по базе дуэльного бота без персональных данных")
    parser.add_argument("--db", default=os.getenv("DB_PATH", "duels.db"), help="путь к базе (по умолчанию DB_PATH)")
    args = parser.parse_args(argv)

    path = Path(args.db)
    if not path.is_file():
        print(f"❌ База не найдена: {path}")
        return 1
    print(f"База: {path} ({path.stat().st_size // 1024} КБ)")
    try:
        conn = open_readonly(path)
        try:
            lines = summarize(conn)
        finally:
            conn.close()
    except sqlite3.DatabaseError as error:
        print(f"❌ Это не база SQLite: {error}")
        return 1

    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
