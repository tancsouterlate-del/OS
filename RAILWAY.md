# TanOS on Railway

Project: https://railway.com/project/9fe3026a-d897-44f5-88ca-44e1444db75f

The TanOS service runs one worker. Postgres stores proposals, applications and votes; Postgres-2yWV stores the separate publication ledger. The TanOS volume is mounted at `/app/data` for the application blacklist. No public bot domain is required.

The Docker image includes the current configuration and logos. `.env`, database backups, blacklist data and local tools are excluded from upload. Railway variables contain the authorized bot keys and references to the two database services. The startup script normalizes Railway's PostgreSQL URLs, runs migrations for both databases, and starts the bot.

Deploy updates from PowerShell in this folder:

```powershell
.\.venv\Scripts\python.exe deploy/upload.py
```

Restart the hosted service through Railway's deployment controls. Do not start the local bot while the Railway bot is running.

Migration backups are kept locally in the ignored `backups/` folder. The final stopped-bot backup is `backups/railway-20261012-154515`. Local databases remain intact. Migration is complete only after both database restores, row-count comparisons, and the Railway gateway connection are confirmed.

Migration completed on October 12, 2026: all 11 primary tables (18 rows) and 3 ledger tables (9 rows) matched the stopped local databases. Railway logged `TanOS connected`. The temporary SSH key was revoked and the local key files were removed. No local blacklist file existed at migration time; future blacklist changes persist in the attached volume.

Railway currently accepts this project's `railway.json` until December 1, 2026. Before that date, migrate it with Railway's `config migrate` workflow to `.railway/railway.ts`, include that file in the allowlisted upload package, and cut over only the TanOS service. Keep database services and variables unmanaged during that configuration migration.
