# TanOS Security Corps quota testing package

This package adds security shift and approved NCO event tracking to the saved original TanOS starter bot. It includes the original applications, suggestions, events and admin cogs. It is a local testing package, not a deployed update. If your currently running bot contains newer features (such as a relay cog), merge `quota/`, `cogs/quotas.py`, `migrations/`, dependencies and the new extension into that version rather than replacing its files with this starter version. Existing saved source files have not been overwritten.

## Configured behavior

- Security Corps group: `33089530`; all current members are evaluated, including members with zero logs.
- Shift channel: `1406690194157211778`; webhook `SESSION END` messages add Session Time, never reported Total Time, to weekly minutes. Roblox user IDs are the ledger identity. Both configured channels must belong to the same SC server.
- Google spreadsheet: `1a8DnWZaU60umWEAnqLoo5LYgaxWTSfynfu-L2HMrHtU`.
- MF Roster / TFD Roster: existing username rows receive weekly Minutes and accumulated Total Time. Headers are located dynamically; formatting and separator rows are preserved.
- NCO Roster: only event counts/points are written; its Time column is untouched. Orientation, Trainings, On-Site Events and Attempted Events store counts. Total = completed counts + 0.5 × attempted counts. Existing Total formulas are preserved.
- Event channel: `1354202222920991051`; a current officer holding either role `1153602653088129044` or `1268665233153458276` approves with ✅.
- NCO event eligibility: current Senior Guard and Master Guard ranks.
- `/quota-check`: 30 minutes for all ranks; NCOs additionally need 1 event point. Checked NCO Exempt boxes exclude that username from both checks, while still recording activity.
- `/discharge username:ExactRobloxUsername`: restricted to the same two officer roles in the SC server. A requester-only confirmation names the affected tabs. It clears the entire matched personnel row across each tab's header-defined columns, including roster notes and formulas in that row, without deleting rows or changing formatting/dropdowns. It matches whole usernames case-insensitively and resolves the Roblox ID. This is a roster discharge only: it does not kick the user from Roblox or Discord or remove Discord roles. Historical ledger/archive data is retained, and the ID is excluded from future quota checks and activity credit so syncing does not re-add it. Sheet cleanup is recorded as pending until successful and automatically retried. A duplicate discharge does not clear another person's row. Reinstatement is not implemented in this package; manually re-adding a discharged user's sheet row will not restore tracking.
- `/reset`: restricted to the same two roles in the SC server. A requester-only confirmation button archives the current period, adds weekly seconds to accumulated time, archives event counts/points, and clears weekly counters. Confirmation is bound to a period to prevent duplicate resets of that period.
- Event credits are permanent after approval. Removing ✅ or editing/deleting an already credited message does not revoke or change its credit. Officers should review before approving; correction/reversal tooling is not included.
- Report/message IDs prevent duplicate credit across reactions, restarts and resets. Offline shift messages and current-period approvals are recovered when the bot reconnects, subject to Discord history access.
- Periods are manually closed, not automatically closed on a calendar schedule.

## Before the first import

Current spreadsheet figures become the starting balances. The bot never reimports them after initialization. Do not run two tracker instances at once, or switch to a fresh database on deployment: that would lose the message deduplication ledger.

You must choose what existing Total Time means before importing rows that have both weekly and lifetime minutes:

```powershell
# If Total Time excludes this week's Minutes:
$env:QUOTA_INITIAL_TOTAL_MODE = 'completed-weeks'

# OR, if Total Time already includes this week's Minutes:
$env:QUOTA_INITIAL_TOTAL_MODE = 'includes-weekly'
```

Choose only one. `includes-weekly` subtracts the initial weekly amount from the stored accumulated balance; the first reset adds it back once. This avoids double counting.

The first tracking period starts when the initialized database is first opened by the bot. Older Discord logs are not imported because existing sheet balances may already include them. Approved logs from before the active period are not retroactively credited.

Only existing named rows are updated; the bot does not guess where to insert users among the sheet's rank sections. Missing rows are reported in bot logs and those users are still included in quota checks. New roster rows can be placed manually, after which syncing fills their database balances. Conflicting starting balances for a username in both time tabs stop the import for review.

After initialization the database owns the numeric activity balances. Editing those cells manually will be overwritten by syncing. Exempt, rank sections, usernames and other non-activity columns remain manually managed.

## Windows local test

1. Extract this ZIP into a separate test folder. Use Python 3.11 or newer. Open the PowerShell window with your configured credential path and change into the extracted folder containing `bot.py`.
2. Share the Google Sheet with the service account's `client_email` as an Editor. Enable Google Sheets API. Keep the JSON outside this code folder.
3. Create a virtual environment and install dependencies:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

4. Your previously verified path is:

```powershell
$env:GOOGLE_APPLICATION_CREDENTIALS = 'C:\Users\colin\.codex\.chatgpt-projects\g-p-6ac926b00f8c819189990cbe70055605\tanos-secrets\google-service.account.json.json'
Test-Path $env:GOOGLE_APPLICATION_CREDENTIALS
```

5. Set `QUOTA_INITIAL_TOTAL_MODE` as described above, then run the read-only check:

```powershell
python check_quota_setup.py
```

This authenticates, reads all three tabs and the complete Roblox roster, and validates starting figures. It writes neither sheet cells nor database records. It cannot establish edit permission without an actual write, so Editor sharing still matters.

6. Create the isolated quota database tables:

```powershell
python -m alembic upgrade head
python -m unittest discover -s tests -v
```

Without `DATABASE_URL`, local tests use `quota-local.db` in this directory. Keep this database with the bot; do not delete it to resolve setup errors. When you use PostgreSQL, set the actual private `DATABASE_URL` in your environment and run the migration against that database. This migration adds only quota tables. If your real repository already has an Alembic migration chain, merge this revision into that chain instead of installing a second root revision.

7. Enable Message Content Intent and Server Members Intent for the bot in Discord Developer Portal. Grant View Channel, Read Message History and Add Reactions in both log channels. The bot must be present in the SC server.
8. Stop only the Railway bot service before starting a local copy with the same token; keep databases running. Make your existing `DISCORD_TOKEN` available privately in this PowerShell environment, then run:

```powershell
python bot.py
```

9. Exercise a new SESSION END message and confirm one weekly increment. Approve a new completed event and two attempts; verify the matching NCO columns and point calculation. Verify an unauthorized reaction gives no credit, and removing/readding an approval does not count twice. Check a member with zero activity, an exempt member, and a member at exactly 30 minutes. Test `/reset` on test data only: it changes the real configured spreadsheet balances. No live tests were performed while building this package.

The first read-only check can be performed while Railway is running.

## Railway configuration after local validation

Use PostgreSQL `DATABASE_URL`, `DISCORD_TOKEN` and private `GOOGLE_SERVICE_ACCOUNT_JSON` (the full JSON object). Do not put credentials in source or send them in chat. Retain `QUOTA_INITIAL_TOTAL_MODE` for the initial import. Run the Alembic migration before starting the bot. The code rejects Railway operation without `DATABASE_URL` to avoid an ephemeral SQLite ledger.

Optional `SHIFT_WEBHOOK_ID` restricts intake to one known webhook within the configured channel. Without it, every webhook in that channel with a valid SESSION END payload is eligible. Optional `QUOTA_SHEET_ID` changes the spreadsheet for a separate test sheet with the same tab names and headers.

The database transaction commits before Google Sheets writes. Sheet updates use absolute database values and retry every minute, so temporary sheet failures do not lose credit or add reset totals twice. The period archive and per-message ledger are database records, not new Google Sheet tabs. Existing R2 backup integration and independent database replication are not implemented by this quota package.

## Verification completed

35 automated tests passed (including section banners, repeated headings and blank personnel rows): formats, image requirement, half-point attempts, durations, ignoring webhook lifetime time, exact roles/server, zero activity, exemption behavior, 30-minute boundary, duplicate/concurrent credit, stable Roblox ID across name changes, reset archive and duplicate-reset protection, initial import idempotence, initial-inclusive balance conversion, precise sheet cell updates, formula preservation, and sheet failure behavior.

All six extensions loaded and all four tracker slash commands registered without connecting to Discord. Alembic upgraded a local SQLite database and reported no model/schema changes. Python compilation passed. Live Google Sheets, Roblox roster retrieval, Discord permissions, actual webhook embed compatibility and PostgreSQL deployment still need validation in your environment.

## Updating an existing local test folder for discharge

Copy the updated `quota` and `cogs` folders and `migrations/versions/0002_discharge.py` from the latest ZIP into your existing test folder, replacing matching code files. Keep your existing `.venv`, credential environment variables and database. Do not replace or delete your database. Run:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe check_quota_setup.py
```

The migration adds only the discharge audit/pending-cleanup table. It does not clear any roster rows. Start only one copy of the bot after the read-only check passes. The command becomes available after the bot synchronizes slash commands on login. Discharge affects the real configured sheet upon confirmation; use a test sheet for a disposable test.

## IN requests

Set `IN_REVIEW_CHANNEL_ID` to the officer review text channel in the Security Corps server before starting the bot. No channel is assumed. Example in PowerShell (replace the placeholder with the actual ID):

```powershell
$env:IN_REVIEW_CHANNEL_ID = 'YOUR_REVIEW_CHANNEL_ID'
```

On Railway this belongs in Variables. Install updated dependencies and migrate before starting:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
```

`/in-request` is open to everyone in the SC server. It displays a modal for exact Roblox username, exemption end date in YYYY-MM-DD, and reason. A matching MF/TFD roster row with EXEMPT UNTIL is required. The date is inclusive in America/Chicago time. Duplicate pending requests for the same Discord applicant or Roblox account are rejected.

The bot creates/reuses a bot-owned incoming webhook named TanOS IN Requests in the review channel. Grant Manage Webhooks, Manage Messages, View Channel, Read Message History, and Add Reactions there. The webhook embed displays the Discord applicant and the claimed Roblox account separately: there is no automated Discord-to-Roblox identity verification, so officers must verify ownership before approving.

Either existing authorized officer role can ✅ accept or ❌ decline. Acceptance writes a proper Sheets date to EXEMPT UNTIL on each matching MF/TFD row where that header exists. NCO event cells and manually controlled NCO Exempt checkboxes are unchanged. Accepted notices exclude the Roblox ID from both time and NCO event quota checks through the selected date; activity is still recorded. After that date, the automatic IN exemption expires. The past date stays in the sheet as a record; independent manual exemptions still apply.

After the sheet write succeeds, the applicant receives an acceptance DM and the review webhook message is deleted. Declines do not alter the sheet; they send a decline DM and delete the message. The webhook endpoint itself is retained for future submissions. If the sheet fails, acceptance stays pending and retries before sending a success DM or deleting the review message. If user DMs are blocked, the failure is recorded in the bot logs and the reviewed message is still deleted. DM delivery is best effort; a crash between sending a DM and marking it delivered could cause a repeat notification.

Offline officer reactions are recovered. If conflicting acceptance and decline reactions accumulate while offline, officers must remove one side before automatic review proceeds. An expired request cannot be accepted; an officer can decline it so the member can submit a new request. Manually deleted pending review messages require staff investigation rather than silently reposting them.

These flows were tested with mocked Discord and Sheets services; no webhook was posted and no user was DMed during development. Tests also cover acceptance retry ordering, decline leaving the sheet unchanged, date-only cell updates and exemption expiration.

For this update, replace `bot.py`, `requirements.txt`, and the `quota`, `cogs`, `migrations` folders from the new ZIP in your existing local test folder. Keep `.venv`, private environment variables, and the existing database. Reinstall dependencies and run migrations as above. The latest sheet reader also handles vacant rows with a dash username and zero activity.

## Database load reduction

The quota store now keeps tracker state, personnel balances, credited message IDs, discharges and IN requests in memory. It loads them once at startup and updates them after each committed write. PostgreSQL is still the durable record. Reads served from memory include repeated minute-by-minute checks, quota checks and sheet syncs. Only real changes go to the database (new credits, resets, discharges, IN decisions, shift cursor moves). The worker skips event messages that were already credited, and the shift cursor is saved once per batch instead of once per message. Shift messages no longer trigger a full event-channel rescan; the 60-second worker still recovers offline approvals. This requires the existing rule that only one bot instance runs against the database.
