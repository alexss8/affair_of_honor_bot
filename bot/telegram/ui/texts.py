import html
import math

from bot.domain.models import (
    DuelInvite,
    DuelPhase,
    DuelSession,
    OutcomeKind,
    Player,
    PlayerStats,
    RatingChange,
    TournamentStanding,
)
from bot.domain.rating import START_RATING
from bot.services.duel_service import FinishedDuel

FALLBACK_NICK = "Дуэлянт"
INVITE_TARGET = "соперник"  # подпись того, кого вызвали: Telegram-имя в карточку не попадает


NAME_MAX = 24  # длиннее имя в подписях карточек и кнопках не показываем (= потолок псевдонима, 7.3)


def short_name(name: str) -> str:
    """Имя, обрезанное до NAME_MAX символов с «…» — чтобы длинный ник не ломал вёрстку карточки (сырое)."""
    if len(name) <= NAME_MAX:
        return name
    return name[: NAME_MAX - 1].rstrip() + "…"


def _h(text: str) -> str:
    """Сырой текст (ник, реплика раунда) для вставки в HTML-сообщение."""
    return html.escape(text)


def _name(name: str) -> str:
    """Имя для подписи в HTML-карточке: обрезанное и экранированное."""
    return _h(short_name(name))


def render_invite(p1_name: str, p2_name: str) -> str:
    return f"🔥 <b>{_name(p1_name)}</b> вызывает <b>{_name(p2_name)}</b> на дуэль! ⚔️"


INVITE_EXPIRED = "⌛ Вызов на дуэль истёк — соперник не ответил вовремя."
INVITE_ACCEPTED = "\n\n✅ Вызов принят: соперник вводит свой ник в чате."
CHAT_BUSY_TAIL = " — подожди, договорись с ребятами."


def render_invite_waiting_nick(invite: DuelInvite) -> str:
    """Карточка вызова, который приняли и ждут ник соперника."""
    return render_invite(invite.challenger_name, INVITE_TARGET) + INVITE_ACCEPTED


def render_ask_nick() -> str:
    """Просьба назвать свой ник после «Принять»: в рейтинг пойдёт только придуманный ник."""
    return "🎭 Ты принял вызов — назови свой ник одним сообщением: он пойдёт в рейтинг. Не пиши настоящее имя."


def render_nick_rejected(nick_max: int) -> str:
    return (
        f"Ник не подошёл: нужно от 1 до {nick_max} символов, одним словом — без пробелов, "
        "без «@» и без «/» в начале. Придумай другой и отправь ещё раз."
    )


def render_duel_usage() -> str:
    """Как вызвать на дуэль: ответ на сообщение соперника плюс ник вызывающего."""
    return (
        "Укажи соперника: ответь (Reply) на его сообщение командой <code>/duel ТвойНик</code>.\n"
        "<i>Ник придумай сам — одним словом, без пробелов. Он пойдёт в рейтинг, настоящее имя писать не нужно.</i>"
    )


def render_nick_needed(nick_max: int) -> str:
    return (
        f"Придумай ник и повтори: <code>/duel ТвойНик</code> — до {nick_max} символов, одним словом, без «@». "
        "Команда должна быть ответом на сообщение соперника."
    )


NICK_TAKEN_BY_OPPONENT = "Этот ник уже у соперника — выбери другой."
NICK_IS_OPPONENT = "Это ник соперника — придумай свой."
NICK_ALREADY_ACCEPTED = "Ты уже принял вызов — напиши свой ник одним сообщением."
NO_OPEN_INVITE = "Этот вызов больше не действителен. Брось новый: /duel"


def render_chat_busy(session: DuelSession) -> str:
    """Отказ начать бой: в чате уже идёт бой (HTML-сообщение)."""
    return f"⚔️ Сейчас сражаются <b>{_name(session.p1.name)}</b> и <b>{_name(session.p2.name)}</b>{CHAT_BUSY_TAIL}"


def render_chat_busy_alert(session: DuelSession) -> str:
    """То же для всплывающего окна кнопки: простой текст без HTML, имена обрезаны."""
    return f"⚔️ Сейчас сражаются {short_name(session.p1.name)} и {short_name(session.p2.name)}{CHAT_BUSY_TAIL}"


_PAUSE_NOTE = "\n\n⏸ <i>Бот перезапускается — {what} продолжится сразу после запуска, время на паузе.</i>"


def render_paused(session: DuelSession) -> str:
    return render_battle(session) + _PAUSE_NOTE.format(what="бой")


def render_invite_paused(invite: DuelInvite) -> str:
    return render_invite(invite.challenger_name, INVITE_TARGET) + _PAUSE_NOTE.format(what="вызов")


def render_cancelled(session: DuelSession, canceler_name: str) -> str:
    return (
        f"🚫 <b>ДУЭЛЬ ОТМЕНЕНА</b>\n\n<i>Бой между {_name(session.p1.name)} и {_name(session.p2.name)} "
        f"аннулирован игроком {_name(canceler_name)} (без изменения рейтинга).</i>"
    )


def render_interrupted(session: DuelSession) -> str:
    return (
        f"⚠️ <b>БОЙ ПРЕРВАН</b>\n\n<i>Бой между {_name(session.p1.name)} и {_name(session.p2.name)} "
        "прерван перезапуском бота, рейтинг не изменён.</i>"
    )


def render_invite_interrupted(invite: DuelInvite) -> str:
    return (
        f"⚠️ Вызов {_name(invite.challenger_name)} → {_name(INVITE_TARGET)} снят: бот перезапускался. "
        "Брось вызов заново: /duel"
    )


ROLLING_TEXT = "🎲 Решается судьба раунда…"


def render_battle(session: DuelSession) -> str:
    def hp_bar(hp: int) -> str:
        return "❤️" * hp + "🖤" * (session.max_hp - hp)

    if session.phase is DuelPhase.ROLLING:
        return (
            f"⚔️ <b>ДУЭЛЬ</b> ⚔️\n\n"
            f"{hp_bar(session.p1.hp)} {_name(session.p1.name)}\n"
            f"{hp_bar(session.p2.hp)} {_name(session.p2.name)}\n\n"
            f"{ROLLING_TEXT}"
        )

    log_block = f"<i>{_h(session.last_log)}</i>\n\n" if session.last_log else ""

    att_icon = "✅" if session.attacker.choice else "🔴"
    def_icon = "✅" if session.defender.choice else "🟢"

    return (
        f"⚔️ <b>ДУЭЛЬ</b> ⚔️\n\n"
        # Жизни перед именем: полоска фиксированной длины не рвётся, если имя не влезет в строку
        f"{hp_bar(session.p1.hp)} {_name(session.p1.name)}\n"
        f"{hp_bar(session.p2.hp)} {_name(session.p2.name)}\n\n"
        f"{log_block}"
        f"{att_icon} Атакует: <b>{_name(session.attacker.name)}</b>\n"
        f"{def_icon} Защищается: <b>{_name(session.defender.name)}</b>"
    )


def render_top(stats: list[PlayerStats], limit: int = 10) -> str:
    if not stats:
        return "🏆 В этом чате еще не было дуэлей. Станьте первыми!"
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"🏆 <b>ТОП-{limit} ДУЭЛЯНТОВ ЧАТА</b> 🏆\n"]
    for i, s in enumerate(stats, 1):
        prefix = medals[i - 1] if i <= 3 else f"<b>{i}.</b>"
        wins = plural(s.wins, "победа", "победы", "побед")
        lines.append(f"{prefix} {_name(s.nickname)} — <b>{s.wins}</b> {wins} / {s.losses} пор. ({s.winrate}%)")
    return "\n".join(lines)


def render_lives(session: DuelSession) -> str:
    """Строка жизней обоих бойцов на момент окончания боя: «имя ❤️N · имя ❤️N»."""
    p1, p2 = session.p1, session.p2
    return f"{_name(p1.name)} ❤️{p1.hp} · {_name(p2.name)} ❤️{p2.hp}"


def render_victory(
    duel_no: int | None,
    session: DuelSession,
    winner: Player,
    reason: str,
    icon: str = "🏆",
    rating_line: str = "",
) -> str:
    title = f"{icon} <b>ДУЭЛЬ ОКОНЧЕНА!</b>" if duel_no is None else f"{icon} <b>ДУЭЛЬ #{duel_no} ОКОНЧЕНА!</b>"
    return (
        f"{title}\n\n"
        f"<i>{_h(reason)}</i>\n\n"
        f"{render_lives(session)}\n\n"
        f"Победитель: <b>{_name(winner.name)}</b> (+1 в рейтинг)\n"
        f"{rating_line}"
    ).rstrip()


def render_rating_change(change: RatingChange, winner: Player, loser: Player) -> str:
    """Строка итога боя о турнирном Elo (с переводом строки в конце)."""
    return (
        f"🏟 Турнир «{_h(change.title)}»: {_name(winner.name)} <b>{change.winner_rating}</b> (+{change.delta}) · "
        f"{_name(loser.name)} <b>{change.loser_rating}</b> (−{change.delta})\n"
    )


def render_draw(session: DuelSession, reason: str, icon: str = "🤝") -> str:
    return (
        f"{icon} <b>ДУЭЛЬ ОКОНЧЕНА ВНИЧЬЮ!</b>\n\n"
        f"<i>{_h(reason)}</i>\n\n"
        f"{render_lives(session)}\n\n"
        "Рейтинг игроков не изменился."
    )


def render_outcome(finished: FinishedDuel) -> str:
    """Итоговая карточка для любого исхода боя (без топа — его смотрят через /top)."""
    outcome = finished.outcome
    winner, loser = outcome.winner, outcome.loser
    if outcome.kind is OutcomeKind.DRAW:
        reason = "⏰ Время дуэли вышло!"
        return render_draw(outcome.session, reason, icon="⏰")
    if outcome.kind is OutcomeKind.SURRENDER:
        reason, icon = f"{short_name(loser.name)} выбросил белый флаг и сдался!", "🏳️"
    elif outcome.kind is OutcomeKind.TIMEOUT:
        reason = f"⏰ Время дуэли вышло! {short_name(winner.name)} оказался сильнее {short_name(loser.name)}."
        icon = "⏰"
    else:
        reason, icon = outcome.session.last_log, "🏆"
    change = finished.rating_change
    rating_line = render_rating_change(change, winner, loser) if change else ""
    return render_victory(finished.duel_no, outcome.session, winner, reason, icon=icon, rating_line=rating_line)


DEBUG_MENU = (
    "🛠 <b>Отладочный стенд</b>\n\n"
    "🤖 <b>Дуэль с ботом</b> — бой против бота: он ходит сам, когда ходишь ты.\n"
    "😈 <b>Дуэль со злым именем</b> — то же, у соперника имя с HTML, эмодзи и длиной под 60 символов.\n"
    "🐌 <b>Имитировать 429</b> — лимитер получает ответ 429: чат на паузе, лимит групп откатывается."
)
DEBUG_CARD_PLACEHOLDER = "⚔️ Готовим бой…"


def render_debug_flood(retry_after: int) -> str:
    return f"Чат на паузе {retry_after} с — сделай ход в бою, увидишь подсказку о притормаживании."


def render_debug_already_paused(wait_sec: float) -> str:
    return f"Чат уже на паузе ещё ~{math.ceil(wait_sec)} с — новая пауза не нужна."


TOP_RESET_DENIED = "🛡 Обнулять топ могут только админы группы."
TOP_RESET_NOT_YOURS = "Эта кнопка не для вас."
TOP_RESET_CONFIRM = (
    "🧹 <b>Обнулить топ этого чата?</b>\n\n<i>Победы и поражения всех игроков будут стёрты, вернуть их нельзя.</i>"
)
TOP_RESET_CANCELLED = "↩️ Сброс топа отменён."


def render_top_reset_done(admin_name: str | None) -> str:
    by = f" админом {_name(admin_name)}" if admin_name else ""
    return f"🧹 <b>Топ обнулён</b>{by}. Ристалище ждёт новых героев! ⚔️"


TOURNAMENT_TITLE_MAX = 40
TOURNAMENT_DENIED = "🛡 Открывать и закрывать турнир могут только админы группы."
NO_TOURNAMENT = "🏟 Сейчас в чате нет открытого турнира."
TOURNAMENT_END_CANCELLED = "↩️ Турнир продолжается."
TOURNAMENT_ALREADY_CLOSED = "🏁 Этот турнир уже закрыт."


def render_tournament_started(title: str, admin_name: str | None) -> str:
    by = f"админ {_name(admin_name)}" if admin_name else "админ группы"
    return (
        f"🏟 <b>Турнир «{_h(title)}» открыт!</b>\n"
        f"Открыл {by}.\n\n"
        "<b>Правила:</b>\n"
        "• Каждая дуэль в чате идёт и в общий топ, и в таблицу турнира.\n"
        f"• У всех на старте {START_RATING} очков.\n"
        "• Победа над сильным даёт много очков, над слабым — мало.\n"
        "• Поражение слабому стоит дорого.\n\n"
        "📊 Таблица турнира: /ttop"
    )


def render_tournament_already_open(title: str) -> str:
    return f"🏟 В чате уже идёт турнир «{_h(title)}». Сначала его нужно закрыть."


def render_tournament_end_confirm(title: str) -> str:
    return (
        f"🏁 <b>Закрыть турнир «{_h(title)}»?</b>\n\n"
        "<i>Таблица будет зафиксирована, новые бои в турнир не пойдут. Вернуть турнир нельзя.</i>"
    )


def render_tournament_table(title: str, standings: list[TournamentStanding], final: bool = False) -> str:
    """Таблица турнира; final=True — итоговая, с победителем."""
    header = f"🏁 <b>ИТОГИ ТУРНИРА «{_h(title)}»</b>" if final else f"🏟 <b>ТУРНИР «{_h(title)}»</b>"
    if not standings:
        return f"{header}\n\nВ турнире не было ни одного боя."
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"{header}\n"]
    for i, s in enumerate(standings, 1):
        prefix = medals[i - 1] if i <= 3 else f"<b>{i}.</b>"
        lines.append(f"{prefix} {_name(s.nickname)} — <b>{s.rating}</b> ({s.wins} поб. / {s.losses} пор.)")
    if final:
        lines.append(f"\n👑 Победитель турнира: <b>{_name(standings[0].nickname)}</b>!")
    return "\n".join(lines)


def render_owner_commands(debug_tools: bool) -> str:
    """Служебные команды — только владельцу бота в личке; в /help и меню групп их нет."""
    debug_line = "/debug — меню тестового стенда (в тестовой группе)\n" if debug_tools else ""
    return (
        "🛠 <b>СЛУЖЕБНЫЕ КОМАНДЫ</b>\n\n"
        "<b>В группе</b> (админы группы и владелец бота):\n"
        "/resettop — обнулить топ чата, с подтверждением\n"
        "/tstart название — открыть турнир (Elo-рейтинг, общий топ не трогает)\n"
        "/tend — закрыть турнир и показать итоги, с подтверждением\n"
        f"{debug_line}\n"
        "<b>Здесь, в личке</b> (только владелец бота):\n"
        "/status — состояние бота: аптайм, память, база, ошибки\n"
        "/admin — этот список"
    )


ERROR_NOTICE = "⚠️ Что-то сломалось на нашей стороне. Попробуй ещё раз; если бой завис — /cancel"


def render_slow_choice(wait_sec: float) -> str:
    """Ответ на ход, когда карточка обновится не сразу: у чата пауза после 429 или длинная очередь."""
    return (
        "⏳ Выбор принят! Telegram притормаживает бота — слишком много боёв сразу, "
        f"карточка обновится через ~{math.ceil(wait_sec)} с"
    )


def plural(n: int, one: str, few: str, many: str) -> str:
    """Русское склонение: plural(1, "жизнь", "жизни", "жизней") -> "жизнь"."""
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def format_duration(seconds: float) -> str:
    """300 -> "5 минут", 90 -> "90 секунд"."""
    total = int(seconds)
    if total >= 60 and total % 60 == 0:
        minutes = total // 60
        return f"{minutes} {plural(minutes, 'минута', 'минуты', 'минут')}"
    return f"{total} {plural(total, 'секунда', 'секунды', 'секунд')}"


def render_help(default_hp: int, top_limit: int, duel_timeout_sec: float, nick_max: int = NAME_MAX) -> str:
    return (
        "⚔️ <b>ДУЭЛЬНЫЙ БОТ — ПРАВИЛА И КОМАНДЫ</b>\n\n"
        "<b>Как начать бой:</b>\n"
        "• Ответьте (Reply) на сообщение соперника командой <code>/duel ТвойНик</code> — "
        "ник придумайте сами, он пойдёт в рейтинг.\n"
        "• Соперник жмёт «Принять» и тоже называет свой ник одним сообщением.\n"
        f"• Ник: до {nick_max} символов, одним словом — без пробелов и без «@». Настоящее имя писать не нужно.\n\n"
        "<b>Правила дуэли:</b>\n"
        f"• У каждого бойца по <b>{default_hp} {plural(default_hp, 'жизни', 'жизни', 'жизней')}</b>.\n"
        "• Игроки ходят по очереди: один атакует (сверху или снизу), второй защищается.\n"
        "• Выбор делается вслепую через кнопки под сообщением.\n"
        "• Если блок совпал с ударом — урон не проходит. Если нет — защитник теряет 1 жизнь.\n"
        f"• На весь бой отводится <b>{format_duration(duel_timeout_sec)}</b>. "
        "Если время выйдет, победит боец с большим запасом жизней.\n\n"
        "<b>Турниры:</b>\n"
        "• Пока в чате идёт турнир, каждая дуэль засчитывается и в общий топ, и в турнир.\n"
        f"• В турнире у всех на старте {START_RATING} очков. Победа над сильным даёт много очков, "
        "над слабым — мало; поражение слабому отнимает много.\n\n"
        "<b>Команды чата:</b>\n"
        "/duel ТвойНик — вызвать на бой (ответом на сообщение соперника)\n"
        "/cancel — отменить свой текущий бой (если соперник пропал)\n"
        f"/top — топ-{top_limit} дуэлянтов чата\n"
        "/ttop — таблица текущего турнира\n"
        "/help — показать эту инструкцию"
    )
