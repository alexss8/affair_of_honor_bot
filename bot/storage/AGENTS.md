# Database

## `SQLiteRepository`
- Uses a persistent connection (`self._conn`, `check_same_thread=False`) in `PRAGMA journal_mode=WAL` and `PRAGMA synchronous=NORMAL`. `main()` (`bot/__main__.py`) works with `SQLiteRepository` directly and calls `repo.close()` in `finally`; after closing, the WAL is merged back into the main file.
- All SQL queries are strictly parameterized (`?`).
- Text (nicks, lines) is written to the DB via `_text()` in `sqlite_repo.py`: any characters are stored as-is; only lone surrogates (which cannot be UTF-8 encoded) are replaced with "�" so the write does not fail. Pass new text fields through `_text()` on write as well.
- The schema changes only via migrations in `bot/storage/migrations.py` (version — `PRAGMA user_version`, applied in `init()` at startup). A new migration is a new function at the end of `MIGRATIONS`; released migrations are never edited. Each migration runs in its own transaction.
- When a base older than `NICKNAMES_ONLY_VERSION` (6) is upgraded, the repository turns on `PRAGMA secure_delete` and runs `VACUUM` so the removed personal-data columns do not linger in free pages.

## Only nicks, no personal data
- The rating tables key on the nick: `stats(chat_id, nickname, wins, losses)` and `tournament_ratings(tournament_id, nickname, rating, wins, losses, rating_seq)`. `chat_id` stays (it is a chat, not a person).
- There is no `user_id`, `@username`, first name, group tag, chat-member cache, or duel history in the schema, and none may be added — `tests/test_migrations.py` fails if such a column appears.
- `record_duel` and `record_tournament_duel` run synchronously so `/top` is up to date right away.

## Nothing survives a restart
- Battles and invites live only in `DuelEngine` memory. On shutdown `interrupt_all` closes them without touching the rating; `lifecycle` marks their cards as interrupted. There is no snapshot table and no restore path — do not bring one back (it would need Telegram IDs on disk).
- `scripts/anonymize_db.py` (`--list`, `--ask`, `--apply`) rewrites an existing base to nicks only and is the only way to up-convert historical rows.
