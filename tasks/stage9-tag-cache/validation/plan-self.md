# Self-validation of plan for item 9.2

## Goal
Implement lazy tag cache per ROADMAP item 9.2: "Кэш tag: миграция v5 — колонка custom_title в chat_users; заполнение через getChatMember (в лимитер не входит), фолбэк на кэш/имя при отсутствии тега; без новых переменных конфига"

## Plan breakdown
1. Migration v5: add `custom_title TEXT` and `tag_checked_at REAL` to `chat_users` table
2. Storage layer: add `get_user_tag`, `save_user_tag` methods to repo protocols
3. Telegram layer: create `bot/telegram/user_names.py` with:
   - `member_tag(member: ChatMemberUnion) -> str | None` — extract tag/custom_title
   - `resolve_display_name(bot, repo, chat_id, user, *, now=None) -> str` — lazy getChatMember + TTL + fallback
4. Handler integrations: use resolver in display-only contexts:
   - battle.py cmd_cancel (cancelled card)
   - admin.py on_top_reset (top reset card)  
   - tournament.py cmd_tournament_start (tournament start card)
   - debug.py handle_bot_duel (debug card)
5. Tests: migration test, resolver unit tests, updated scenario tests

## Acceptance criteria
- Migration v5 adds columns correctly
- Resolver respects TTL and falls back appropriately
- Display-only contexts show tag when available
- No new config variables added
- All existing tests pass + new tests added
- scripts/check.py passes (pytest + ruff)

## Implementation boundaries
- 9.2: only display-only contexts; invite.py/_resolve_target/cmd_duel unchanged (9.3 territory)
- Tag source: both `custom_title` (admins/owner) and `tag` (members/restricted) 
- Column name: `custom_title` per ROADMAP (internal storage detail)
- Cache mechanism: DB-based TTL via `tag_checked_at` column
- Fallback chain: fresh tag → cached tag → first_name

## Risk mitigations
- getChatMember not rate-limited: confirmed, safe to call
- Test isolation: member_tag returns None for MagicMock (not ChatMemberUnion)
- Handler signatures: add repo param where needed for resolver access
- DB writes: direct repo.save_user_tag (like get_user_by_username)