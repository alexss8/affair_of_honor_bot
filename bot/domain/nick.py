"""Ник игрока: единственное имя, которое бот знает и хранит. Игрок вводит его сам на время дуэли."""

import unicodedata

NICK_MAX_LEN = 24


def normalize_nick(raw: str | None) -> str | None:
    """Приводит введённый ник к виду для хранения.

    Ник отклоняется, если он пуст, длиннее NICK_MAX_LEN, содержит «@» (так в ник не попадёт
    чужой @username), начинается с «/», содержит пробельные символы (по нику удобнее искать
    в рейтинге и он не выглядит настоящим именем) или содержит управляющие и форматирующие
    символы Unicode (например, переключатели направления текста).

    Returns:
        Ник или None, если он не подходит.
    """
    nick = raw or ""
    if not nick or len(nick) > NICK_MAX_LEN or "@" in nick or nick.startswith("/"):
        return None
    if any(char.isspace() for char in nick):
        return None
    if any(unicodedata.category(char).startswith("C") for char in nick):
        return None
    return nick


def same_nick(first: str, second: str) -> bool:
    """Один и тот же ник с точностью до регистра: двое в одном бою не могут быть одной строкой рейтинга."""
    return first.casefold() == second.casefold()
