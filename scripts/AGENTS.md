# Deploy

- Deployment on Ubuntu 22.04 is automated via `scripts/deploy.sh` (installs the environment into `/home/botuser/duel_bot` while keeping `.git`, sets up the `duelbot` `systemd` service running `python -m bot`, and a daily DB backup via cron `/etc/cron.d/duelbot-backup` → `scripts/backup_db.py`, 7 copies in `/home/botuser/backups`).
- Updating an installed bot — `scripts/update.sh` (backup → `git pull --ff-only` → `pip` if `requirements.txt` changed → restart → check `systemctl is-active`); the script body is wrapped in `main()` so that a `git pull` rewriting the file mid-run does not break execution.
- On first install, the code is synced via `rsync`; `.env`, the database (`*.db*`), logs, and `venv` are not touched on a re-deploy — do not bring back `rm -rf` of the target folder.
