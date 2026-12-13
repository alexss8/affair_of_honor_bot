# Handlers, timers, and monitoring

## `bot/telegram/handlers/` modules
One module per topic: `common` (help/top/greeting), `invite` (invite and response), `battle` (moves, surrender, `/cancel`), `admin` (`/status`, `/resettop`), `tournament` (`/tstart`, `/tend`, `/ttop`; a duel in an open tournament is recorded by `duel_service`, admin rights — `bot/telegram/permissions.py`), `errors`, `lifecycle` (on shutdown saves active duels and invites to the DB and pauses the cards; on startup restores them; if the snapshot was not saved, marks the cards as interrupted), `fallback` (stale buttons, wired in last). The root `router` in `handlers/__init__.py` wires the middleware and all routers; `include_handlers(dp, config)` attaches the handlers to the dispatcher — both in `bot/__main__.py` and in `tests/helpers.py`.
- `battle.handle_move` (9.9): a choice is frozen; when both have chosen the round is not computed at once — `_resolve_after_pause` sleeps `roll_pause` (adaptive, see `bot/telegram/AGENTS.md`), then `engine.resolve_round`. The card is **not** edited before the result: the "🎲" placeholder used to collapse the keyboard and make the chat jump (owner's decision 06.12.2026); the second player's press is answered with the toast "Выбор принят! 🎲 Решается судьба раунда…". Presses while `DuelPhase.ROLLING` are refused with a toast and no card edit.

## Debug stand (`debug`, `TEST_STAND.md`)
- The `debug` router (`/debug`: a duel with a bot opponent, a duel with an "evil" name, a 429 simulation) is wired only when `DEBUG_TOOLS=1` and strictly before the root router: otherwise `battle` and `fallback` would intercept the presses. Access is `ADMIN_ID` only (a router-level filter).
- The bot opponent chooses its move before the player and passes the press on via `SkipHandler`; the duel runs through the regular `handle_move`. Do not duplicate duel logic in `debug.py`.
- Each bot opponent has its own negative ID (`BOT_OPPONENT_ID = -1`, `EVIL_OPPONENT_ID = -2`): stats are counted by ID, and a shared one would merge them into a single top row.
- The `debug` router's outer middleware writes a log line on every incoming press and message (the action and the `user.id`, in Russian in the code), including someone else's — it shows exactly what the player pressed.
- The "429" button answers the press before hitting the limiter; if the chat is already throttled (`estimate_wait` at or above `SLOW_HINT_SEC`), it does not impose a new pause.
- Battle start (card + timer) is the shared `open_battle` in `duel_timer.py`, used by both "Accept" and the stand.

## Invites and supergroups with topics (Forums/Topics)
- In `_invite_target` (`bot/telegram/handlers/invite.py`), replies to the system topic-creation messages (`forum_topic_created`) are ignored.
- The only way to name the opponent is a **Reply** to their message: the bot never resolves people by `@username`, mentions, or a member cache. The invite card shows the challenger's nick and the constant `texts.INVITE_TARGET` («соперник») — no Telegram name reaches the card. Revoking an invite by the initiator (`revoke_`) and `/cancel` remain.
- A player has at most one open invite per chat: `engine.reserve_invite` reserves the invite synchronously before sending the card (two simultaneous `/duel` produce one card), `create_invite` removes the reservation, and `release_invite_reservation` removes it on a failed send.
- One battle per chat (9.4): `engine.get_chat_session(chat_id)` is a synchronous check. `/duel` and "Accept" refuse with `texts.render_chat_busy`/`render_chat_busy_alert` while a battle runs (the invite stays open); the debug stand re-checks right before `start_duel`, after its awaited sends. `start_duel` stays low-level, so tests may start several battles per chat. A restart restores nothing: `lifecycle` interrupts live battles and invites and marks their cards interrupted.

## Monitoring (`/status`)
- The hidden `/status` command works strictly in private messages for `ADMIN_ID`.
- Critical errors from `global_error_handler` are duplicated to the admin in DMs: the same error (type + file:line, without the text) — no more often than once per 10 minutes (`ALERT_COOLDOWN_SEC`), and the next alert reports the number of suppressed repeats; every error is written to the log. The `AlertThrottle` instance is passed via `dp["alerts"]`.
- The player learns about a failure: on an unexpected error `global_error_handler` answers a button press with the `ERROR_NOTICE` window, and a failed command (text starting with `/`) with the same text in the chat, no more often than once per 5 minutes per chat (`ERROR_NOTICE_COOLDOWN_SEC`, a second `AlertThrottle` in `dp["error_notices"]`); on network failures, `Forbidden`, and 429 it stays silent; the exception text is never shown to players.
