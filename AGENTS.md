# AGENTS.md — Project context for AI assistants

Rules binding on any change to the **Affair of Honor** project (a duel Telegram bot). Module-specific
details live in the `AGENTS.md` next to the code (`bot/storage/`, `bot/telegram/`, `bot/telegram/handlers/`,
`bot/services/`, `scripts/`, `tests/`): opencode loads them itself when it opens files in that folder; other
agents should read the relevant file before touching a module. opencode project agents, commands, and skills
live in `.opencode/` (`agent/`, `command/`, `skill/`). The work plan is `ROADMAP.md` at the root.

| Rule (file next to the code) | About |
|---|---|
| `bot/storage/AGENTS.md` | SQLite, migrations, background queue, suspended-duel snapshot |
| `bot/telegram/AGENTS.md` | request limiter and the 429 reaction, duel card, timers |
| `bot/telegram/handlers/AGENTS.md` | handler modules, debug stand, invites and topics, `/status` and alerts |
| `bot/services/AGENTS.md` | services: duel finish, metrics, alert throttling |
| `scripts/AGENTS.md` | `deploy.sh`, `update.sh`, backups |
| `tests/AGENTS.md` | test structure, resetting `router._parent_router` |

---

## 1. Architectural principles (Strict Rules)

- **KISS & Zero-Infrastructure:** Do not add external brokers or databases (Redis, RabbitMQ, PostgreSQL, Docker) without a direct request. The project is meant for a lightweight run on a single VPS with SQLite.
- **Layers** (the code lives in the `bot/` package, run with `python -m bot`):
  - `bot/domain/` (`models`, `engine`, `phrases`) — pure game logic: invites (`DuelInvite`, with a lifetime), sessions with phases (`DuelPhase`: `CHOOSING → ROLLING → FINISHED`), and outcomes (`DuelOutcome`). Do not import `aiogram` or the repository here. All state transitions in `DuelEngine` are synchronous methods without `await`, hence atomic; write new transitions the same way.
  - `bot/storage/` (`base` — the repository Protocol, `sqlite_repo`, `queued_repo`, `migrations`) — all SQLite work.
  - `bot/services/` — logic without Telegram; `duel_service` is the only place a duel finishes.
  - `bot/telegram/ui/` (`texts`, `keyboards`) — only generation of HTML texts and inline keyboards. No access to the DB or the Telegram API.
  - `bot/telegram/handlers/` — only routing of commands/callbacks, validation of player rights, and gluing `engine`, `repo`, and `ui` together.
  - `bot/telegram/callbacks.py` — `CallbackData` button factories; do not assemble `callback_data` strings by hand.
  - `bot/telegram/duel_cards.py` — all duel-card changes go only through `refresh_card` / `announce_outcome`.
  - `bot/telegram/rate_limiter.py` — the Telegram request limiter. Create the bot only via `create_bot` (`bot/__main__.py`), otherwise requests bypass the limiter.
- **Settings:** `bot/config.py` is the only place `.env` is read. A new variable: a field in `Config`, a check in `load_config` (errors accumulate into a list and are printed at once, `ConfigError` → exit code 78), a line in `.env.example`, and a prompt in `scripts/setup_env.py` (a test compares the wizard against `.env.example`).
- **Code style:** ruff (`pyproject.toml`, line length 120).
- **Logs:** lazy format only, `logger.info("... %s", x)` — f-strings in logs are caught by the ruff `G` rule. The chat in a record (`chat=<id>`) is added by the formatter from `bot/logger.py` itself — do not append it to the text; outside update handling (start, stop) you need context — `with log_chat(chat_id):`. `log_chat` turns a private chat into the word `private` (`chat_for_log`): a private `chat.id` is the person's Telegram id. Do not change the `| ERROR |` marker, which `/status` uses to count errors.
- **Telegram API safety:** Never call `message.answer`, `message.reply`, `message.edit_text`, `message.edit_reply_markup`, `bot.edit_message_text`, `bot.get_chat`, or `cb.answer` directly in `bot/telegram/handlers/`. Always use the safe wrappers from `bot/telegram/safe_api.py` (`safe_answer`, `safe_reply`, `safe_edit_text`, `safe_edit_text_by_id`, `safe_edit_markup`, `safe_get_chat`, `safe_answer_callback`), which catch `TelegramBadRequest`, `TelegramRetryAfter`, and network failures.
- **XSS/HTML-injection protection:** nicks (and lines containing them) are stored and passed raw — in models, the DB, logs, and button text (buttons are plain text). They are escaped only in `bot/telegram/ui/texts.py` at the moment of insertion into HTML (`html.escape`, inside `_h()`); headings are cut by `texts.short_name()` to `NAME_MAX`. Do not escape a nick in advance: the button would show `&amp;`, and truncation could cut an entity in half.
- **Anonymity:** the bot stores and shows only self-invented nicks. No Telegram ID, `@username`, first name, group tag (`custom_title`), or chat-member cache is written to the DB or printed in logs; a nick is one word without whitespace (`bot/domain/nick.py`). The invite card names the target with the constant `texts.INVITE_TARGET` («соперник»), never with a Telegram name. Never add a field or a log line that brings personal data back.
- **Do not read the data:** never open `*.db*`, `*.log`, dumps, or backups—not with a file reader, not with `sqlite3`/`grep` in a shell, not into a report. Individual nicks are player-invented personal data and must not enter the assistant's context. Questions about contents are answered only through `scripts/inspect_db.py`, which prints table names, counters, and sums; if it cannot answer, the owner runs the query on the server and reports the aggregate. In reports write "player A"; numbers are fine. Before a commit check the diff for real nicks, IDs, and log excerpts.
- **Database:** SQL queries are parameterized only (`?`); the schema changes only via a new migration at the end of `MIGRATIONS` (`bot/storage/migrations.py`).

---

## 2. Git

- Line endings are controlled via `.gitattributes` (all `.sh` and `.py` strictly `LF`).
- Never commit `.env`, `*.db*`, `*.log`, or local cheat-sheets (`SSH_GUIDE.md`).

---

## 3. Verifying changes

After any code change you must run all checks (all must pass):

```bash
.venv\Scripts\python scripts/check.py
```
The script runs `pytest -q`, `ruff check .`, and `ruff format --check .` in turn; the console gets one line per step and the tail of the output of the failed step, the full output goes to `check.log`. Exit code 0 only if every step passed. Fix formatting with: `.venv\Scripts\python -m ruff format .`.

*(The `.venv` environment on Python 3.12 with dependencies from `requirements-dev.txt` is created by `py -3.12 scripts/setup_dev.py`; re-run it after changing requirements. On Linux/Ubuntu: `.venv/bin/python scripts/check.py`.)*

The same three checks run on every push and pull request via GitHub Actions (`.github/workflows/ci.yml`, Ubuntu, Python 3.12).

opencode runs `scripts/check.py` itself when the session goes idle if `.py` files are changed in the working tree (plugin `.opencode/plugins/check-on-idle.ts`). The layer prohibitions from section 1 (`domain` without `aiogram` and the repository, `ui` without the DB, handlers only via `safe_api`) are checked by `tests/test_architecture.py`.

New features and bug fixes come with tests; a test for a bug must fail on the old code.

### Work plan
The current improvement plan is `ROADMAP.md` (a checklist by stages). Completed items are marked `[x]`.
