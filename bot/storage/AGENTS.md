# Database and background queue

## `SQLiteRepository`
- Uses a persistent connection (`self._conn`, `check_same_thread=False`) in `PRAGMA journal_mode=WAL` and `PRAGMA synchronous=NORMAL`. On shutdown, `main()` (`bot/__main__.py`) calls `repo.close()` strictly after `stop_worker()` (otherwise the unfinished queue is lost); after closing, the WAL is merged back into the main file.
- All SQL queries are strictly parameterized (`?`).
- Text from Telegram (names, lines) is written to the DB via `_text()` in `sqlite_repo.py`: any characters are stored as-is; only lone surrogates (which cannot be UTF-8 encoded) are replaced with "�" so the write does not fail. Pass new text fields through `_text()` on write as well.
- The schema changes only via migrations in `bot/storage/migrations.py` (version — `PRAGMA user_version`, applied in `init()` at startup). A new migration is a new function at the end of `MIGRATIONS`; released migrations are never edited. Each migration runs in its own transaction.

## Background queue (`QueuedRepository`)
- Wraps `SQLiteRepository`. Chat-member caching (`save_user`) is written asynchronously via an `asyncio.Queue` in batches (batched up to 200 records).
- Recording duel results (`record_duel`) runs synchronously so it can return the current `duel_id` and an up-to-date `/top` right away.

## Duels survive a restart
- On a clean shutdown, `save_suspended` writes a snapshot of duels and invites into `suspended_duels` / `suspended_invites` (with the remaining time — timers are frozen); at startup, `pop_suspended` takes and clears the snapshot. Duel state is not written to the DB on every turn.
