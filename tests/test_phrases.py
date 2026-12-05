from bot.domain.phrases import (
    BLOCK_PHRASES,
    HIT_PHRASES,
    KNOCKOUT_PHRASES,
    get_knockout_phrase,
    get_round_phrase,
)

MIN_POOL_SIZE = 100
MIN_KNOCKOUT_POOL_SIZE = 12
MAX_TEXT_LEN = 110  # без ников: карточка боя не должна раздуваться


def _all_templates() -> list[str]:
    return [t for pools in (HIT_PHRASES, BLOCK_PHRASES) for pool in pools.values() for t in pool]


def test_phrases_pools_and_formatting():
    for direction in ("top", "bot"):
        assert len(HIT_PHRASES[direction]) >= MIN_POOL_SIZE
        assert len(BLOCK_PHRASES[direction]) >= MIN_POOL_SIZE

        for template in HIT_PHRASES[direction]:
            assert template.startswith("🩸 ")
            formatted = template.format(att="Алиса", dfn="Боб")
            assert "Алиса" in formatted
            assert "Боб" in formatted

        for template in BLOCK_PHRASES[direction]:
            assert template.startswith("🛡 ")
            formatted = template.format(att="Алиса", dfn="Боб")
            assert "Алиса" in formatted
            assert "Боб" in formatted

    hit_res = get_round_phrase("top", is_blocked=False, att_name="Алиса", dfn_name="Боб")
    block_res = get_round_phrase("bot", is_blocked=True, att_name="Алиса", dfn_name="Боб")
    assert hit_res.startswith("🩸 ") and "Алиса" in hit_res and "Боб" in hit_res
    assert block_res.startswith("🛡 ") and "Алиса" in block_res and "Боб" in block_res


def test_knockout_pool_and_formatting():
    assert len(KNOCKOUT_PHRASES) >= MIN_KNOCKOUT_POOL_SIZE
    for template in KNOCKOUT_PHRASES:
        assert "{winner}" in template and "{loser}" in template
        formatted = template.format(winner="Алиса", loser="Боб")
        assert "Алиса" in formatted and "Боб" in formatted
        assert "{" not in formatted and "}" not in formatted  # все подстановки закрыты

    phrase = get_knockout_phrase("Алиса", "Боб")
    assert phrase in [t.format(winner="Алиса", loser="Боб") for t in KNOCKOUT_PHRASES]


def test_knockout_pool_is_separate_from_round_pools():
    round_templates = set(_all_templates())
    assert set(KNOCKOUT_PHRASES).isdisjoint(round_templates)
    for template in KNOCKOUT_PHRASES:
        assert "{att}" not in template and "{dfn}" not in template


def test_phrases_are_unique():
    templates = _all_templates() + KNOCKOUT_PHRASES
    duplicates = {t for t in templates if templates.count(t) > 1}
    assert not duplicates


def test_phrases_are_short():
    too_long = [
        t.replace("{att}", "").replace("{dfn}", "").replace("{winner}", "").replace("{loser}", "")
        for t in _all_templates() + KNOCKOUT_PHRASES
    ]
    assert all(len(t) <= MAX_TEXT_LEN for t in too_long)


def test_hit_phrases_mention_lost_life():
    for pool in HIT_PHRASES.values():
        for template in pool:
            assert "-1" in template or "1 жизн" in template or "Минус" in template, template
