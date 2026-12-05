# Services `bot/services/`

- `duel_service` — the only place a duel finishes (DB write, log, top for the outcome).
- `system_metrics` — metrics for `/status`.
- `alert_throttle` — rate limiting of admin alerts (instances in `dp["alerts"]` and `dp["error_notices"]`).
