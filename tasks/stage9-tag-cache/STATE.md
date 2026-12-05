# Stage 9 item 9.2 — lazy tag cache

Plan (approved by owner "делаем как советуешь"): C:\Users\alexfrostss8\Desktop\PROJECTS\duel_bot\tasks\stage9-tag-cache\validation\plan-self.md

Owner decisions: 
- Design as lazy getChatMember + TTL (option 1 from plan)
- Column name `custom_title` per ROADMAP (v5 reserved), though it stores tag from both `custom_title` (admins) and `tag` (regular members)
- No new config variables — TTL is module constant

## Progress (2026-12-06)
- [x] Code: migration v5, repo methods, resolver, handler integrations
- [x] Tests: migration, resolver unit tests, updated scenario tests
- [x] Check: scripts/check.py green
- [ ] Commit: by owner's approval