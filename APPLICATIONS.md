# Discord promotion applications

The application game is retired. Intake now uses **/apply** in Discord server
**1084917060125069412**, and Bloxlink's server-specific verified account mapping.
No Roblox Studio scripts, public web backend, HTTP token or place ID are needed.

## Setup

1. Obtain a **Bloxlink guild API key** authorized for community server
   **1084917060125069412**. Installing Bloxlink alone does not provide this key.
   Consult the [Bloxlink developer API/SDK](https://github.com/DaStormer/bloxlink-api-sdk).
2. Obtain a **Roblox Open Cloud key** restricted to group **32586058**, with permission
   to read membership/roles and assign/unassign the configured priority roles.
   The authorized account must be able to manage those roles.
3. Put the keys privately in `.env`:

   ```dotenv
   BLOXLINK_API_KEY=YOUR_GUILD_API_KEY
   ROBLOX_OPEN_CLOUD_KEY=YOUR_GROUP_API_KEY
   ```

   Do not paste keys in chat or commit them. No Roblox cookie is needed.
4. Set `enabled` to `true` in `config/promotions.json` only after keys are configured.
5. Stop the bot, run `refresh_commands.py`, then restart:

   ```powershell
   .\.venv\Scripts\python.exe refresh_commands.py
   .\.venv\Scripts\python.exe -m tanos
   ```

The command refresh keeps the existing Board of Advisors commands and registers `/apply`
in the community server. Revision **0009** is still required for both databases and was
already applied locally when application tracking was added. No additional migration is needed.

The bot needs View Channel, Read Message History, Send Messages and Embed Links in all
application review, storage and feedback channels. Anyone currently able to view a review
channel can review its applications; set channel read permissions to the intended audience.

## Applicant flow

- Run `/apply` in the community server. A private in-server dropdown offers Priority D,
  Priority C and Priority B. Select the Priority you want; the bot then uses Bloxlink
  and a fresh Roblox group lookup to check eligibility.
- Rank **1** can apply for **D / rank 3**, rank **3** for **C / rank 4**, and rank **4** for
  **B / rank 5**. Choosing an ineligible Priority is rejected. No usernames are entered.
- Select an application to receive a DM from the bot. The bot asks each question
  individually and waits for your answer before sending the next. Each answer is
  **1–500 characters**. D has five questions, C has six, and B has four.
- The DM interview expires after ten minutes and is lost if the bot restarts. Answer
  only in the bot DM. After saving the application, the bot confirms submission there.
- If your DMs are closed, allow DMs from the server and run `/apply` again. A user can
  have only one active application; database checks prevent duplicate submissions.
- Before saving, membership, Bloxlink identity and eligible rank are rechecked. Users
  cannot enter a Roblox ID or bypass promotion prerequisites. One persisted active
  application per Roblox user is allowed.
- Feedback appears in channel **1084917351956357230**.

## Review and completion

| Application | Review channel |
|---|---:|
| Priority D | 1120123353865400401 |
| Priority C | 1120123401491726516 |
| Priority B | 1120123428641443850 |

The original review message has Approve and Deny buttons. The reviewer supplies feedback;
their current channel access is checked again before recording the decision. Decisions are
final. The bot checks the Bloxlink account again before promotion and confirms the target rank
before passed storage. Unrelated group roles are retained; a higher/changed rank is not demoted.

Passed applications copy to **1509742955206938734**, failed applications to
**1509743004577955911**. Feedback posts separately; the review original is deleted only after
both destination receipts are confirmed. Ranking errors retain the application for retry.
Missing/changed Bloxlink links pause ranking as `rank_conflict` for manual review.

The publication ledger is separate and unchanged. Applications, applicant Discord/Roblox IDs,
answers, reviewer decisions and delivery receipts are recorded in primary PostgreSQL.
Uncertain Discord sends are not automatically repeated. Manual recovery, appeals, draft
persistence, reviewer overrides and changing finalized decisions are not implemented.
Run one bot worker. Live Bloxlink access and Roblox promotions must be tested with a designated
test account before general use; automated tests use fake provider responses.

## Remove the retired game UI

If you installed the earlier scripts, remove only the `TanOSApplications` folder from
ServerScriptService and `TanOSApplicationsUI` from StarterPlayerScripts (or its GUI location).
Remove the generated `MonarchApplications` GUI if you copied it into StarterGui.
The bot cannot remove scripts from your Roblox place automatically. Old local source remains
in `roblox/promotions` as retired reference; its HTTP endpoints no longer exist in the bot.

Department applications
-----------------------
/apply checks the Bloxlink account's live Monarch rank and public Roblox group memberships on menu open, selection and submission. SC and RI require at least Priority D; MHS requires at least Priority B. A-1 is displayed as The Directive and requires Monarch membership plus Directive group rank 1; approval automatically promotes Directive rank 1 to 2. Other departments never change Roblox ranks. LES remains disabled until application questions are supplied.

Department review and passed/failed storage go to each department server. Feedback remains in the community feedback channel. The bot requires access to all destinations and reviewers require current View Channel access to the exact review message. Existing members are hidden from SC, RI and MHS. Previously approved department applications are also hidden.

Read-only verification: public membership lookup and Directive role read succeeded. All configured department review/storage channels returned Discord Forbidden; the bot must be invited to those servers or granted channel access before delivery can work. No posts or ranks were changed in this check.


Rank terminology now displays Class throughout the active bot: Class D/C/B application names, Class E restrictions and records, Class-X proposal branding, slash descriptions and Roblox rank displays. Legacy Priority application keys and saved snapshot fields remain valid internally so pending applications retain their eligibility, review and promotion behavior. The application question now asks which three Classes can be applied for; ordinary uses of the word priority (importance) are unchanged.
