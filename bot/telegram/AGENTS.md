# Request limiter for Telegram

- `bot/telegram/rate_limiter.py` — the Telegram request limiter (a session middleware, wired in `create_bot` in `bot/__main__.py`): sends, edits, and deletions wait for a slot — 25/s per bot, 3 per 3 s per chat, 40/min per group; callback answers and other methods run without waiting.
- On a 429 response the chat waits `retry_after` (a 429 in two chats at once — everyone waits); the first 429 in any group rolls all groups' limit back to 20/min, each subsequent one lowers that group's limit by a quarter (never below 5/min), and without 429 it grows by 1 per minute up to 20; after a restart — starting limits again.
- A 429 arriving while the chat is already paused (its own or the shared one) is the same burst: the pause is extended to the latest end, the group limit is not lowered, and nothing is written to the log.
- A 429 error is re-raised; `safe_api` does the retry; the limiter (one record per pause) writes the 429 log entry, not `safe_api`.
- `estimate_wait(chat_id)` — an estimate of how many seconds until the next request goes to the chat, taking into account pauses and everyone waiting on that chat (it reserves nothing; it ignores other chats' queues). The move handler gets the limiter via `dp["limiter"]` and, when the estimate is 3 s or more (`SLOW_HINT_SEC`), answers the callback with the hint "⏳ … ~N s"; we do not send separate overload messages to the chat.
- With `DEBUG_TOOLS=1`, `create_bot(..., trace=True)` installs `RequestTracer` (`bot/telegram/request_tracer.py`) into the session first — outside the limiter: a log line per request (method, outcome, time with slot waiting, queue estimate, start of the text). There is no tracing in prod.

# Duel card

- All duel-card edits go through `refresh_card` / `announce_outcome` (`bot/telegram/duel_cards.py`) under `session.card_lock`, so a late edit cannot overwrite the outcome.
- `refresh_card` is "last state wins": if a card edit is already in progress, the call returns `True` immediately, and the editing coroutine, after its own edit, compares `session.card_revision` and sends one edit with the fresh state; before rendering it waits for a free limiter slot (`wait_ready`) so the state sent is the one at send time.
- The duel outcome (`announce_outcome`, `show_final_notice`) is never merged.
- Round flow (9.9): a choice is frozen — `engine.choose` only records it, and a repeat press (even another zone) returns `ALREADY_CHOSEN` with a toast and **no card edit**. When both have chosen, the session enters `DuelPhase.ROLLING`; `bot/telegram/handlers/battle.py` (`_resolve_after_pause`) holds an adaptive pause and only then calls `engine.resolve_round` and shows the result (or the outcome). The card is not edited during the pause (owner's decision 06.12.2026): the "🎲" edit collapsed the keyboard to one button and made the chat jump, so the roll is reported by the toast on the resolving press. The pause is `roll_pause` = `ROLL_BASE_SEC` + `limiter.estimate_wait`, capped at `ROLL_MAX_SEC` (1.5–5 s); in a bot duel (`id < 0`, debug stand) it is skipped. A timeout/surrender/cancel during the pause finishes the duel first, and `resolve_round` is idempotent.
- The duel card is edited in place with a single attacker marker (the attacking icon plus the Russian word for "attacks", from `bot/telegram/ui/texts.py`). Up to two spaced edits per round: after the first choice and the round result (or the duel outcome).

# Other `bot/telegram/` modules

- `middlewares.py` — chat-member cache and log context (the `chat_id` of the update being handled).
- `duel_timer.py` — duel timeout; `invite_timer.py` — invite timer: after `INVITE_TTL_SEC` with no answer it closes the invite and marks the card "invite expired" (started on `/duel` and when restoring an invite after a restart; if the invite is already closed, it does nothing).
