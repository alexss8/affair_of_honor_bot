# Tests

**Important when writing new tests:** in `aiogram 3`, the global `router` object holds a `_parent_router` reference. In test fixtures, after `yield`, always reset the binding (`router._parent_router = None`). If `debug_tools` is enabled in `Config`, reset `debug.router._parent_router` as well (`bot/telegram/handlers/debug.py`).

Shared helpers (`build_dispatcher`, `make_invite`, updates, ready-made `callback_data`, the limiter's substituted clock `FakeClock` and `max_in_window`, what the substituted bot sent — `callback_answers` and `sent_messages`) live in `tests/helpers.py`; put new helpers there too. The layer prohibitions from `AGENTS.md` are checked by `tests/test_architecture.py`: add a new prohibition there, not only in the text.
