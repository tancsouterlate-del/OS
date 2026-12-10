> **Retired:** Applications now use Discord `/apply` and Bloxlink. These Studio files are kept as reference only. Do not install or use this game workflow. See `APPLICATIONS.md` at the project root. The bot no longer starts an HTTP application API.

# Monarch promotion applications

Editable Studio source for existing place **99135049788585**, Roblox group **32586058**.

| Application | Required current rank | Promoted rank | Discord review |
|---|---:|---:|---:|
| Priority D | 1 | 3 | 1120123353865400401 |
| Priority C | 3 | 4 | 1120123401491726516 |
| Priority B | 4 | 5 | 1120123428641443850 |

Passed: **1509742955206938734**. Failed: **1509743004577955911**.
Feedback: **1084917351956357230**. All in Discord server **1084917060125069412**.
Anyone who can currently view the corresponding review channel can approve or deny.

## What is implemented

- In-game Applications button, eligible question form, submission and feedback history.
- Player identity is supplied by the Roblox server, never accepted from the client.
- Authenticated HTTP intake, allowed place IDs, bounded answers, persistent request IDs,
  and one active application per Roblox user. PostgreSQL advisory locks serialize intake.
- Backend verifies current membership/rank independently using Roblox Open Cloud.
- Persistent Discord Approve/Deny buttons and mandatory reviewer feedback.
- Current channel access is checked on button press and feedback submission.
- Approval assigns the target role and removes only the prior priority role, retaining
  unrelated roles. Rank changes outside the approved path pause for manual review.
- Passed storage waits for confirmed target rank. Denials never change rank.
- Separate storage/feedback delivery receipts; review originals delete only after both
  destination sends have confirmed receipts. In-game feedback is fetched for the current player.
- Reviewer decisions, answers, configuration snapshots and receipts remain in primary
  PostgreSQL. The proposal publication ledger is independent and is not modified.

## 1. Install in Roblox Studio

Open place **99135049788585**. While editing (not playing), open Studio's Command Bar and
paste the contents of **InstallInStudio.luau**. This adds a `TanOSApplications` folder
under ServerScriptService and `TanOSApplicationsUI` under StarterPlayerScripts.
It does not publish, overwrite existing TanOS scripts, or change your map.

Alternatively install manually:

1. Create a folder named `TanOSApplications` inside ServerScriptService.
2. Add a ModuleScript named `PromotionConfig` using `PromotionConfig.luau`.
3. Add a Script named `ApplicationServer` using `Server.server.luau`.
4. Add a LocalScript under StarterPlayerScripts using `Client.client.luau`.

Set `PromotionConfig.BackendUrl` to the HTTPS address of your application backend,
without a trailing slash. Enable **Allow HTTP Requests** in experience settings.
The shared token must be stored as a Roblox secret named **TANOS_APPLICATION_TOKEN**.
Configure its permitted domain for the backend. Do not put tokens in LocalScripts,
ReplicatedStorage, client attributes, HTTP query strings, or this source folder.

See Roblox's [secrets-store instructions](https://create.roblox.com/docs/cloud-services/secrets).
Published secrets are not automatically available in local Studio sessions; configure
Studio Local Secrets for testing. Luau syntax and the live UI still require Studio validation.

## 2. Configure the backend

Create a Roblox Open Cloud API key restricted to group **32586058**, with the read/write
scopes required for reading roles/membership and assigning/unassigning roles. The authorized
account must be allowed to manage the target roles. Use Roblox's supported
[group APIs](https://create.roblox.com/docs/cloud/reference/features/groups).
Do not use or share a `.ROBLOSECURITY` cookie.

Create a long random application token locally. Keep both values private in `.env`:

```dotenv
APPLICATION_API_TOKEN=YOUR_RANDOM_TOKEN_AT_LEAST_32_CHARACTERS
ROBLOX_OPEN_CLOUD_KEY=YOUR_GROUP_SCOPED_API_KEY
APPLICATION_BIND_HOST=127.0.0.1
APPLICATION_PORT=8080
```

The Roblox secret must have exactly the same value as `APPLICATION_API_TOKEN`.
Applications remain **disabled** in `config/promotions.json` until these are configured.
Do not change `enabled` to true before the token, key, place allowlist and backend are ready.

The backend runs with the Discord bot. Roblox cannot reach `localhost` on your Windows PC.
Use an HTTPS reverse proxy/tunnel for controlled local testing or a hosted service for
regular use. Configure TLS, request-size/rate limits and secret-free access logs there.
If hosted in a container, set bind host to `0.0.0.0` and use the host-assigned port.
Run **one** bot worker; multi-worker coordination of external side effects is not implemented.

Give the bot View Channel, Read Message History, Send Messages and Embed Links in every
application channel. Grant deletion access to its own review messages. The review channel's
read permissions determine who can review; configure them carefully.

Stop the bot, then migrate both databases:

```powershell
.\.venv\Scripts\alembic.exe -x database=primary upgrade head
.\.venv\Scripts\alembic.exe -x database=ledger upgrade head
```

Both advance to **0009**, but only primary receives the application table. Other bot features
continue to work with applications disabled. Once setup is complete, set `enabled` to true
and restart the bot. No new Discord slash-command sync is required.

## 3. Test before publishing

Use a designated test group member holding rank 1. Submit Priority D, verify the five
answers reach its review channel, approve with feedback, then verify rank 3 and both
storage/feedback copies. Check feedback in-game. Test a denial separately and verify that
the player's rank is unchanged. Studio/Roblox text filtering may replace feedback text
with filtered text; failure must not expose unfiltered external user-generated text.

## Limits and recovery

The game is not installed or published by creating these files. No real API key has been
configured and no ranks have been changed. HTTPS hosting is not provisioned here.

Discord sends are claimed before sending. A timeout or a crash between sending and recording
the receipt leaves the step `uncertain`/`sending`; it is never resent automatically. Manual
reconciliation of those receipts is not implemented. Roblox role assignment/removal uses
idempotent endpoints and fresh membership checks; a `rank_conflict` needs manual review.
API permission failures remain queued rather than being falsely archived as passed.

An accepted application does not become passed until rank confirmation succeeds. Feedback
can show a saved approval while ranking or delivery is still pending. One active application
blocks new submissions until completion, including applications requiring manual recovery.
No automatic deadline, appeal workflow, answer editing, Discord/Roblox account linking,
reviewer override, or administrator recovery command is implemented.

The server retains a failed submission's request ID/payload for retry during the current
session. Rejoining after an uncertain intake may create a new request ID; the one-active
application guard prevents a second application, and feedback history shows the stored one.
Avoid including private information in answers: reviewers and configured feedback/storage
channels can read the application/feedback. Apply production backup/retention policies
before opening the service to players.
