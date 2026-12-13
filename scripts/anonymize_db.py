"""Обезличивание базы: старые ники заменяются новыми по файлу сопоставления.

Запускается только на сервере, над рабочей копией базы: в консоль владельца идут ники
и агрегаты, Telegram ID не печатаются никогда.

    python scripts/anonymize_db.py --db work.db --map nicks.tsv --list
    # владелец заполняет второй столбец в nano
    python scripts/anonymize_db.py --db work.db --map nicks.tsv --apply

`--list` ничего не меняет: пишет файл сопоставления, по строке на ник, и печатает таблицу.
`--apply` приводит схему к текущей версии, заменяет ники, склеивает совпавшие строки
и переписывает файл базы с `secure_delete` + `VACUUM`, чтобы прежние значения не остались
в свободных страницах. Повторный запуск с тем же файлом ничего не меняет.

`--ask` — то же, что `--list`, но ник за ником спрашивает новый в консоли, проверяет ввод
и сам дописывает файл сопоставления; база меняется только после подтверждения.

Формат файла: `<старый ник>\\t<новый ник>\\t# <сколько записей>`. Пустой второй столбец
означает «оставить как есть». Строки, начинающиеся с `#`, — комментарии.
"""

import argparse
import os
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Запуск как `python scripts/anonymize_db.py` кладёт в sys.path только scripts/: пакет bot иначе не виден.
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from bot.domain.nick import NICK_MAX_LEN, normalize_nick  # noqa: E402
from bot.storage.migrations import migrate  # noqa: E402

MAX_LISTED_NICKS = 200


@dataclass(frozen=True)
class TableSpec:
    """Как склеивать строки одной таблицы, когда два старых ника становятся одним новым."""

    table: str
    keys: tuple[str, ...]  # колонки, которые вместе с ником задают строку
    sums: tuple[str, ...] = ()
    maxes: tuple[str, ...] = ()
    mins: tuple[str, ...] = ()


TABLES: tuple[TableSpec, ...] = (
    TableSpec("stats", keys=("chat_id",), sums=("wins", "losses")),
    TableSpec(
        "tournament_ratings", keys=("tournament_id",), sums=("wins", "losses"), maxes=("rating",), mins=("rating_seq",)
    ),
)


def nickname_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Сколько строк базы приходится на каждый ник (по обеим таблицам рейтинга)."""
    counts: dict[str, int] = {}
    for spec in TABLES:
        if not _table_exists(conn, spec.table):
            continue
        for (nick,) in conn.execute(f"SELECT nickname FROM {spec.table} WHERE nickname IS NOT NULL"):
            counts[nick] = counts.get(nick, 0) + 1
    return counts


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None
    )


def write_mapping(path: Path, counts: dict[str, int], mapping: dict[str, str] | None = None) -> None:
    """Файл для правки: старый ник, новый ник, число записей комментарием."""
    mapping = mapping or {}
    lines = [
        "# Обезличивание базы: впишите новый ник во второй столбец (Tab между столбцами).",
        "# Пустое поле — оставить ник как есть. Одинаковый новый ник = один игрок.",
        "",
    ]
    lines.extend(f"{nick}\t{mapping.get(nick, '')}\t# {rows}" for nick, rows in sorted(counts.items()))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_mapping(path: Path) -> dict[str, str]:
    """Файл сопоставления: старый ник → новый (пустая строка — оставить прежний).

    Raises:
        ValueError: одинаковый старый ник встречается дважды.
    """
    mapping: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split("\t")
        old = fields[0].strip()
        new = fields[1].strip() if len(fields) > 1 else ""
        if not old:
            continue
        if old in mapping:
            raise ValueError(f"строка {number}: ник «{old}» уже встречался в файле")
        mapping[old] = new
    return mapping


def plan_mapping(counts: dict[str, int], mapping: dict[str, str]) -> dict[str, str]:
    """Проверяет, что каждый ник базы известен файлу, а новые ники допустимы.

    Ник считается известным, если он есть в первом столбце (старый) или во втором
    (новый): второй столбец узнаёт ники, переименованные прошлым запуском.

    Returns:
        Ник в базе → ник, который будет записан.

    Raises:
        ValueError: ники базы не покрыты файлом или новый ник не проходит проверку.
    """
    targets = {new for new in mapping.values() if new}
    missing = sorted(set(counts) - set(mapping) - targets)
    if missing:
        raise ValueError(f"в файле нет {len(missing)} ников из базы — добавьте их: --list перезапишет файл")
    resolved = {old: (mapping.get(old) or old) for old in counts}
    bad = sorted(nick for nick in resolved.values() if normalize_nick(nick) is None)
    if bad:
        listed = ", ".join(bad[:MAX_LISTED_NICKS])
        raise ValueError(
            "ник не подходит как итоговый (пусто, длиннее 24 символов, с «@» или «/»), задайте новый: " + listed
        )
    return resolved


def needs_rename(nick: str) -> bool:
    """Ник нельзя оставить как есть: `@username`, имя-фамилия с пробелом или недопустимый ник."""
    return normalize_nick(nick) is None


def ask_mapping(db_path: Path, map_path: Path, ask=input, tell=print) -> int:
    """Спрашивает новый ник для каждого, что нельзя оставить, и пишет файл сопоставления.

    Ничего не меняет в базе: только готовит файл для `--apply`. Пустой ввод оставляет ник
    как есть (тогда `--apply` откажется—такой ник нельзя хранить), `!` — выйти без записи файла.
    """
    if not db_path.is_file():
        tell(f"❌ База не найдена: {db_path}")
        return 1
    conn = sqlite3.connect(db_path)
    try:
        counts = nickname_counts(conn)
    finally:
        conn.close()
    if not counts:
        tell("Имён в базе нет — обезличивать нечего.")
        return 0

    mapping = dict.fromkeys(counts, "")
    taken: dict[str, str] = {}  # новый ник в нижнем регистре → старый ник, чтобы не склеить случайно
    pending = [nick for nick, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0])) if needs_rename(nick)]
    tell(f"Ников в базе: {len(counts)}. Переименовать нужно: {len(pending)} (с «@» или с пробелом).")
    tell("Введите новый ник и нажмите Enter. Пусто — оставить как есть. «!» — выйти ничего не меняя.\n")

    for number, nick in enumerate(pending, 1):
        rows = counts[nick]
        while True:
            new = ask(f"[{number}/{len(pending)}] «{nick}» ({rows} зап.): новый ник > ").strip()
            if new == "!":
                tell("Выход без записи файла.")
                return 1
            if not new:
                tell("  ⏭ оставлен как есть. Пробелы в нике запрещены, «@» — тоже: такой ник не пройдёт --apply.")
                break
            if normalize_nick(new) is None:
                tell(
                    f"  ❌ нельзя: пусто, длиннее {NICK_MAX_LEN}, с пробелом, с «@» или «/», либо управляющие символы."
                )
                continue
            clash = taken.get(new.casefold())
            if clash is not None and clash != nick:
                tell(f"  ⚠️ «{new}» уже занят ником «{clash}» — строки склеятся в одного игрока.")
                if ask("  Точно тот же человек? [y/N] > ").strip().lower() != "y":
                    continue
            taken[new.casefold()] = nick
            mapping[nick] = new
            break

    write_mapping(map_path, counts, mapping)
    renamed = sum(1 for new in mapping.values() if new)
    targets: dict[str, int] = {}
    for old, new in mapping.items():
        key = (new or old).casefold()
        targets[key] = targets.get(key, 0) + 1
    merged = sum(count - 1 for count in targets.values())
    tell(f"\n✅ Файл готов: {map_path} — переименовано {renamed}, склеек {merged}.")
    if ask("Применить сейчас к базе? [y/N] > ").strip().lower() == "y":
        return apply_mapping(db_path, map_path, tell=tell)
    tell(f"База не тронута. Применить позже: --apply --map {map_path}")
    return 0


def anonymize(conn: sqlite3.Connection, mapping: dict[str, str]) -> dict[str, int]:
    """Заменяет ники в таблицах рейтинга и склеивает строки, ставшие одной.

    Returns:
        Таблица → сколько строк было.
    """
    before: dict[str, int] = {}
    for spec in TABLES:
        if not _table_exists(conn, spec.table):
            continue
        columns = [row[1] for row in conn.execute(f"PRAGMA table_info({spec.table})")]
        rows = [dict(zip(columns, row, strict=True)) for row in conn.execute(f"SELECT * FROM {spec.table}")]
        before[spec.table] = len(rows)
        merged = _merge(rows, mapping, spec)
        placeholders = ", ".join("?" for _ in columns)
        conn.execute(f"DELETE FROM {spec.table}")
        conn.executemany(
            f"INSERT INTO {spec.table} ({', '.join(columns)}) VALUES ({placeholders})",
            [tuple(row[column] for column in columns) for row in merged.values()],
        )
    return before


def _merge(rows: list[dict], mapping: dict[str, str], spec: TableSpec) -> dict[tuple, dict]:
    """Склеивает строки по (ключи, новый ник): суммы складываются, рейтинг — максимум, порядок — минимум."""
    merged: dict[tuple, dict] = {}
    for row in rows:
        nick = mapping.get(row["nickname"], row["nickname"])
        result = dict(row, nickname=nick)
        key = tuple(row[column] for column in spec.keys) + (nick,)
        current = merged.get(key)
        if current is None:
            merged[key] = result
            continue
        for column in spec.sums:
            current[column] = (current[column] or 0) + (result[column] or 0)
        for column in spec.maxes:
            current[column] = max(current[column], result[column])
        for column in spec.mins:
            current[column] = min(current[column], result[column])
    return merged


def totals(conn: sqlite3.Connection) -> dict[str, int]:
    """Агрегаты для отчёта: строки, победы, поражения, ники с «@» — без значений ников."""
    result: dict[str, int] = {}
    for spec in TABLES:
        if not _table_exists(conn, spec.table):
            continue
        rows, wins, losses = conn.execute(
            f"SELECT COUNT(*), COALESCE(SUM(wins), 0), COALESCE(SUM(losses), 0) FROM {spec.table}"
        ).fetchone()
        result[f"{spec.table}_rows"] = rows
        result[f"{spec.table}_wins"] = wins
        result[f"{spec.table}_losses"] = losses
    at_signs = sum(
        conn.execute(f"SELECT COUNT(*) FROM {spec.table} WHERE nickname LIKE '%@%'").fetchone()[0]
        for spec in TABLES
        if _table_exists(conn, spec.table)
    )
    result["nicknames_with_at"] = at_signs
    return result


def list_nicks(db_path: Path, map_path: Path) -> int:
    if not db_path.is_file():
        print(f"❌ База не найдена: {db_path}")
        return 1
    conn = sqlite3.connect(db_path)
    try:
        counts = nickname_counts(conn)
    finally:
        conn.close()
    write_mapping(map_path, counts)
    print(f"Ников в базе: {len(counts)}, записей: {sum(counts.values())}")
    for nick, rows in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:MAX_LISTED_NICKS]:
        print(f"  {nick} — {rows}")
    print(f"Файл для правки: {map_path}")
    return 0


def apply_mapping(db_path: Path, map_path: Path, tell=print) -> int:
    if not db_path.is_file():
        tell(f"❌ База не найдена: {db_path}")
        return 1
    try:
        mapping = read_mapping(map_path)
    except (OSError, ValueError) as error:
        tell(f"❌ Файл сопоставления: {error}")
        return 1

    conn = sqlite3.connect(db_path)
    try:
        tell(f"Схема обновлена до версии {migrate(conn)}")
        counts = nickname_counts(conn)
        if not counts:
            tell("Имён в базе нет — обезличивать нечего.")
            return 0
        try:
            resolved = plan_mapping(counts, mapping)
        except ValueError as error:
            tell(f"❌ {error}")
            return 1
        if all(old == new for old, new in resolved.items()):
            tell("Все ники уже в нужном виде — менять нечего.")
            return 0

        before = totals(conn)
        with conn:
            anonymize(conn, resolved)
        conn.execute("PRAGMA secure_delete=ON")
        conn.execute("VACUUM")
        after = totals(conn)
    finally:
        conn.close()

    for spec in TABLES:
        if f"{spec.table}_rows" in before:
            tell(
                f"{spec.table}: строк {before[f'{spec.table}_rows']} → {after[f'{spec.table}_rows']}, "
                f"побед {before[f'{spec.table}_wins']} → {after[f'{spec.table}_wins']}, "
                f"поражений {before[f'{spec.table}_losses']} → {after[f'{spec.table}_losses']}"
            )
    tell(f"Ников с «@» после замены: {after['nicknames_with_at']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Обезличивание базы дуэльного бота")
    parser.add_argument("--db", default=os.getenv("DB_PATH", "duels.db"), help="путь к базе (по умолчанию DB_PATH)")
    parser.add_argument("--map", default="nicks.tsv", help="файл сопоставления ников")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true", help="записать файл сопоставления и напечатать ники")
    mode.add_argument("--ask", action="store_true", help="спросить новый ник для каждого и записать файл")
    mode.add_argument("--apply", action="store_true", help="применить файл сопоставления")
    args = parser.parse_args(argv)

    db_path, map_path = Path(args.db), Path(args.map)
    if not db_path.is_file():
        print(f"❌ База не найдена: {db_path}")
        return 1
    print(f"База: {db_path} ({db_path.stat().st_size // 1024} КБ)")
    if args.list:
        return list_nicks(db_path, map_path)
    if args.ask:
        return ask_mapping(db_path, map_path)
    return apply_mapping(db_path, map_path)


if __name__ == "__main__":
    sys.exit(main())
