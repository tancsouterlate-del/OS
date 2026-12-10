# TanOS Discord bot — foundation

Editable Python 3.12+ source using discord.py, SQLAlchemy 2.x asyncpg and Alembic.
Start in this directory. Synced project reference files outside this directory are untouched.

## Windows setup

Install Python 3.12+ and Docker Desktop with Linux containers. In PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

Edit `.env`: add your bot token, replace both password placeholders and matching URL passwords.
URL-encode special characters in passwords. The server ID is already set to 1151280194020184174.
Never commit `.env`, share tokens, or log database URLs. Local credentials are examples only.

For the exact dependency versions tested on Windows Python 3.12, install
`requirements-dev.lock` before the editable project (`pip install -r requirements-dev.lock`,
then `pip install --no-deps -e .`). The lock includes development tools.
See `TEST_RESULTS.md` for completed checks and verification limitations.

```powershell
docker compose up -d --wait
.\.venv\Scripts\alembic.exe -x database=primary upgrade head
.\.venv\Scripts\alembic.exe -x database=ledger upgrade head
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m tanos
```

Invite the bot with `bot` and `applications.commands` scopes. Do not grant Administrator.
Set `SYNC_COMMANDS=true` after command changes to register the three guild commands, then return it
to false. `/tanos_status` reports foundation status; `/tanos_permissions area:security`
checks your current roles through Discord's member endpoint. Replies are private. Enable
**Server Members Intent** on the Bot page in the Discord Developer Portal before starting.
It is required for the complete dynamic voting roster and role-change events. Message-content
and presence intents remain disabled. Neither status/permissions command writes proposals or publishes.
Database startup checks require both migrations. No schema is created automatically.

Stop local databases with `docker compose stop`. `docker compose down` preserves volumes;
adding `-v` permanently destroys local database data. Never use it for routine restarts.

## Roles and channel configuration

Eight areas: Main BoA, Class-X, Intelligence Operations Bureau, Security Corps, The Directive,
Monarch Human Services, Research Institute, Logistics and Engineering Services.
Known role IDs live in `src/tanos/policy.py` and `src/tanos/config.py`.
All 32 channel IDs are preserved in chronological group order in `config/areas.json`, each
ordered proposals/discussion/passed/failed. Area assignments were confirmed by the user on
October 10, 2026: groups 1–8 are LES, RI, IOB, SC, TD, MHS, Main BoA and Class-X.
Proposal submission uses each area's proposals channel. Startup validates group uniqueness
and positive, unique channel IDs.

Department proposal eligibility requires department membership plus Represenative or
Class-X Overwatch. Department voting requires only the department role, following the user's
updated rule. The Administrator may propose in any department and has full Class-X authority.
Class-X proposal/vote eligibility accepts Overwatch or The Administrator. Main BoA voting
accepts Represenative, Overwatch or The Administrator; multiple qualifying roles still grant
one vote. Overwatch and The Administrator both have global veto and community publication
approval authority, including for Class-X proposals.
Direct Main BoA submission remains disabled; passed departmental proposals enter it automatically.

## Architecture and implemented boundary

Primary database contains proposals, votes and audit events. Publication ledger runs on a
different PostgreSQL instance with its own credentials, volume, engine, sessions and migrations.
Ledger snapshots have proposal UUID/version references with no cross-database foreign keys.
An internal draft service writes a draft and its audit event in one transaction; a failure
rolls both back. It is not exposed as a slash command. Vote uniqueness is enforced in the
database. Vote casting, final ballot outcomes and Class-X publication approval are implemented.

`/propose` has no area parameter. It reads fresh server roles and sends a DM with
six type buttons: Rank, Motion, Law, Secret, Private and Recommendation. One eligible department is assigned automatically; multiple
eligible departments prompt a choice in DM. Department membership takes precedence over
Class-X for Overwatch. Overwatch without a department routes to Class-X; The Administrator
can always choose any of the six departments or Class-X. Department membership still requires
Represenative or Overwatch for ordinary users. No eligible roles means no form.

After a type-button selection, send the title and then body as ordinary DM messages.
The bot then presents Add links (a popup), Submit proposal and Cancel. Nothing is posted
until Submit proposal is pressed. Type has no default. Secret, Private and Recommendation
automatically prefix titles with [S], [P] and [R], respectively, without doubling prefixes.
Title: 1–200 characters including the prefix. Body: 1–4,000 characters in a single DM;
the user's Discord client message-length limit also applies. Links: up to five HTTPS URLs, one per
line, totaling at most 1,000 characters. Links are not downloaded or fetched by the bot.
Sessions expire after 10 minutes and do not survive bot restarts; start the command again.
Type `cancel` to discard the unsubmitted draft. Only one DM session per user is active;
starting the command again cancels the previous unsubmitted session. Draft content is
kept in memory until submission, and discarded on cancellation/expiry.
The bot checks the DM actor/channel, original server and fresh server roles on submission,
and saves the verified role IDs with the proposal. Stored role snapshots are historical
evidence only and never grant later voting or publication rights. If DMs are blocked,
enable direct messages in server privacy settings; proposal content never falls back to
the public command channel. The destination text channel requires View Channel, Send
Messages, Embed Links and Attach Files for logos.
Submission saves the proposal, audit event and durable posting receipt atomically before
posting an embed. Mentions are disabled. This is an internal proposal post, not community
publication; the independent publication ledger is untouched.
New posts use a type/number heading such as MOTION-0001, title and details, stacked VOTE COUNT,
AUTHOR sections, and a department/Monarch Corporation/UTC date footer. Proposal-channel
posts omit the voting notice and RESULT section. The separate stored-result renderer includes
RESULT only for finalized proposals in their stage's Passed/Failed storage channel.
Proposal UUIDs remain in the private confirmation
and database receipt rather than the visible proposal footer. Existing posts are unchanged.
User-supplied Monarch, Class-X, SC, RI, LES, IOB, MHS and Directive logos are saved in
`assets/logos` and attached to new posts, avoiding expired source URLs. Configure filenames
under `branding.corporation_logo_file` and `branding.department_logo_files` in
`config/areas.json`. Main BoA's logo is not supplied. Missing logos omit the icon;
the bot never substitutes the submitter's avatar or server icon. Optional URL configuration
is also supported. The AUTHOR section still credits the submitter with a mention.
Each type has its own four-digit counter across departments (MOTION-0001, LAW-0001).
Rank covers promotions/demotions (typically Priority A/O); Motion changes existing laws/actions;
Law adds legislation/proceedings; Recommendation expresses interest without forcing change.
Rank automation and type-specific approval/voting workflows are not implemented.
Private follows normal department processing within this Board of Advisors server, which
the user defines as all members of the configured server. It is not routed to community
publication. Secret is restricted to the originating department plus The Administrator,
Class-X Overwatch and the bot. Channel permissions are inspected before saving and again
before sending a Secret post; public or unrelated-role/member access blocks delivery.
All proposal channels must grant the two oversight roles view access. The bot does not
edit channel permissions. Discord Administrator permission inherently bypasses channel
restrictions, and later manual permission changes can expose existing messages.
`community_publishable` excludes Secret and Private from the community publisher.
Revision 0003 assigns durable motion numbers to existing proposals in creation order and
maintains a transactional counter for new submissions. Replayed submissions do not consume
a new number. Numbers span all areas for each type and continue past four digits when needed.
Revision 0004 adds type, role snapshot and link fields; historical types are Motion and
historical role snapshots remain empty because they cannot be reconstructed reliably.

Posting receipts use pending → sending → posted, with uncertain on send exceptions.
A conditional database update lets only one attempt claim a receipt. A repeated interaction
ID reuses the same proposal. No automatic replay occurs after a crash or ambiguous send;
pending/sending/uncertain receipts require operator inspection. Automated reconciliation and
management UI are not implemented. Reopening the form in the same DM session reuses the
original command interaction ID. Starting a new command creates a new ID, so do not
resubmit an uncertain proposal. Inspect its UUID in the proposal channel and database first.

### Updating an existing installation

Stop the bot with Ctrl+C. Run each command separately:

```powershell
.\.venv\Scripts\alembic.exe -x database=primary upgrade head
.\.venv\Scripts\alembic.exe -x database=ledger upgrade head
$env:SYNC_COMMANDS="true"
.\.venv\Scripts\python.exe -m tanos
```

Revision 0004 adds the primary DM submission fields; the ledger advances its revision with
no schema changes. Test `/propose` with a clearly marked test proposal in the DM form.
Verify the inferred department, six type buttons, title/body DM prompts, links popup,
posted type/ID and private confirmation.
Revision 0007 adds the primary publication outbox and independent ledger delivery receipts.
Apply both migrations and enable Server Members
Intent before starting. Revision 0004 primary downgrade is blocked pending an explicit
data conversion plan because different proposal types can share numeric IDs.

## Approve / Reject voting

Temporary testing: set `TEST_SINGLE_APPROVAL=true` in `.env` and restart. One eligible
Approve vote then immediately passes each stage, including Main BoA. Role checks remain
active; Reject alone does not bypass normal completion rules. This also affects existing
open ballots with an approval on the next refresh. Set it to false and restart to restore
normal rules. Already-finalized results are not undone. Default is false.

New proposals have persistent Approve and Reject buttons. Existing confirmed proposal posts
receive buttons on the first successful refresh after startup. Button IDs and message bindings
are restored from the database; voting survives restarts. Run **one bot worker** and keep the
old Railway bot stopped. Multiple bot workers are not supported for display synchronization.

The current required voter list consists of human members with the department role; Main BoA
uses Represenative, Class-X Overwatch or The Administrator; Class-X uses Overwatch or
The Administrator. Multiple qualifying roles give one vote. Department votes still require
department membership. The Main BoA rule is
used for the fresh ballot opened after a departmental pass.

Every required voter must approve or reject. There is no time limit. Once all required votes
are present, a simple majority passes and a tie fails. An empty electorate keeps the proposal
open. A member may change their vote before closure; it updates the same row and creates an
audit event. Repeated clicks do not add extra votes. Finalized ballots cannot be changed or
automatically reopened when membership later changes.

The bot fetches the full server member list for votes and refreshes approximately every 30
seconds, with role-change/join/leave events triggering earlier refresh. Failed/incomplete
censuses and detected membership changes during the check block the transaction. Added
eligible members become required; departed/ineligible members' votes stop counting but are
retained as history. A member who regains eligibility before closure has their prior vote
count again. Final counts and required voter IDs are retained in the ballot row at closure.
Discord role changes and database commits cannot be one atomic operation; decisions use the
last verified census and reject membership changes observed during evaluation.

Proposal-row locks serialize votes and closure in PostgreSQL. Vote, tally and audit changes
commit together. Discord count/button edits occur afterward and use durable display versions
for retry; a failed edit does not erase a saved vote. This is distinct from community
publication and the independent publication ledger. Closed posts disable the buttons and
retain counts, with no RESULT section in the proposal channel while transfer is pending.
Veto remains unimplemented.

## Result storage and progression

A passed departmental proposal is copied to that department's Passed channel, forwarded to
Main BoA proposals with the same type/ID and a fresh ballot, then removed from the department
proposal channel. A failed departmental proposal is copied to Failed storage, deleted from
proposals, and stops. Class-X skips Main BoA. Secret proposals remain in their restricted
department audience and do not forward into the broader Main BoA channel. Private stays
within this server and follows normal department/Main BoA processing.

Main BoA completion creates its own Passed/Failed storage copy and removes the Main BoA
proposal message. Community publication requires a separate Class-X Publish-button approval,
not an automatic consequence of passing. Storage copies include RESULT and final counts; original department
logos, author, content, links and proposal identity remain intact.

Revision 0006 gives each voting stage separate vote rows. Department votes do not count in
Main BoA, even for voters eligible in both. An immutable-by-application transition snapshot
retains the completed stage's electorate, counts, result and content before resetting the
current ballot. Copies are separate from the independent community publication ledger.

The transfer worker runs after votes and on periodic refresh, and picks up already-completed
ballots after migration/restart. It records each destination message ID before deleting the
original. Permission/preflight failures preserve the original and retry later. A send marked
sending/uncertain never automatically resends: inspect Discord and its transition receipt
before manual recovery. Management recovery controls are not implemented. Confirmed copies
are never reposted on retries; deletion by fixed message ID treats NotFound as successful.
The bot deletes only its recorded proposal message, never its result copy. Keep one bot worker.

## Community publication

Configured destination: server `1084917060125069412`, channel `1208813263295610881`.
These are `COMMUNITY_GUILD_ID` and `COMMUNITY_CHANNEL_ID` in `.env`. Invite the same bot to
the community server with bot/applications.commands scopes and grant View Channel, Send
Messages, Embed Links and Attach Files in this channel. Administrator is not needed.
Publication controls remain in the original Board of Advisors server.

Publish appears only on final passed Main BoA or Class-X storage copies, including existing
copies after restart. Current Class-X Overwatch or The Administrator membership is fetched
at the button click. Either named role can publish. Intermediate departmental results, failed ballots,
Private and Secret types cannot publish. The community copy has the approved result,
counts, department branding and content, with no voting buttons. Board storage remains intact.

Approval and primary audit commit atomically to `publication_requests`. An independent ledger
record stores approver, version, canonical approved snapshot and SHA-256 hash before sending.
Ledger insertions are idempotent per proposal/version and verify existing record identity,
content and destination. The ledger has its own delivery receipt with community message ID.
It claims sending before external IO; duplicate clicks and primary-mirror recovery never
repost a confirmed message. Published buttons are disabled; ambiguous sends show Needs review.

An approved pending request can retry missing-permission or database failures without a new
approval. Sending/uncertain receipts never automatically resend. A crash after public send
but before receipt confirmation requires manual reconciliation; management recovery controls
are not implemented. Keep the original recorded destination fixed for an approved request.
No transaction spans both databases and Discord; exactly-once publication is not guaranteed.
Ledger approval content is immutable by application convention, not tamper-proof against a
database owner. Production writer/reader/migrator privileges and append-only enforcement remain
to be implemented. Local Compose owners have broad rights.

## Not implemented

- Veto processing. There are no automatic voting deadlines.
- Operator recovery controls for uncertain transfers/publication and ledger immutability enforcement.
- Encrypted Cloudflare R2 backups, restore verification, incidents, reminders and recovery.
  Recovery must have separate exclusive locks for primary and ledger, retain locks after
  interruption/timeout and require verified OS Manager intervention. No automatic unlock.
- Railway deployment, production permissions, TLS configuration and backup operations.

Railway is a later phase after local verification. Use two independent database services,
secret environment variables, explicit migration release steps and a persistent bot worker.
Do not use local Compose passwords or localhost URLs in production.

## Tests and migrations

Unit/transaction tests use in-memory SQLite as a fast harness; this does not prove PostgreSQL
locking, asyncpg integration or Discord connectivity. Validate both PostgreSQL migrations
and startup locally using the commands above. Each database has its own `alembic_version`.
Revisions branch on `-x database=primary|ledger`. Always migrate each database separately.
Revisions contain frozen definitions rather than importing changing application models.
Downgrades remove data; do not run them against important data without verified backups.

Documentation references: [discord.py](https://discordpy.readthedocs.io/en/stable/),
[SQLAlchemy async sessions](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html).


When you click **Publish**, enter an exact community role name, a role/person ID or mention,
`@everyone`, or `none`. Separate multiple choices with commas (up to ten).
The bot needs Mention Everyone permission for `@everyone` or roles that are not mentionable.
The choice is recorded with the publication approval; repeated attempts reuse the original approval.
Community copies show a plain vote tally and omit the internal RESULT field.

Voting and internal storage retain emoji tallies. Only community publications use plain tallies. Failed and vetoed storage embeds use a red border.


Class-X Overwatch or The Administrator can react with veto emoji ID `1503761664175112302` only while a proposal is submitted and voting is open. There is no Veto button.
A single eligible Class-X veto closes the ballot atomically, records the actor, preserves votes,
and archives a red VETOED copy in that area's failed storage before deleting the original.
A veto cannot follow a pass/fail result or publication.
Every newly posted voting stage sends a separate Representative role ping, deleted after two seconds.
The role must be mentionable or the bot must have Mention Everyone permission for the ping to notify members.
These are opening notifications, not repeated reminders; publication pings are configured separately.

After a successful reaction veto, the bot mentions the vetoer in Class-X discussion and requests an explanation. The bot needs Add Reactions and access to that custom emoji, plus Send Messages in Class-X discussion. Explanation notification failures are logged; automatic recovery of that notification is not implemented.


## Community suggestions

Configuration lives in `config/suggestions.json`. New human messages in community suggestion
channel 1084917356419096647 receive the custom yes/no reactions. Ten distinct human yes voters
(the bot's seeded reaction does not count) forward a snapshot to developer review channel
1089548190577086577 in server 1085698406439202877. No votes do not subtract from the yes threshold.
Once forwarded, removing reactions does not retract a review.

Only current holders of developer role 1086787085131845722 can use **Developer Feedback**. Choose Approved or Denied, then submit a response. Roles and the
original review message are checked again on modal submission. The response is required,
up to 4000 characters. Its submission publishes the original suggestion summary and developer
response to community Featured Suggestions channel 1370158487312662529. Long suggestions
are summarized to their first 900 characters there, with a link to the complete original.
Proposal publication and suggestion responses use separate database records; the publication
ledger is not modified by this workflow. Suggestion content cannot trigger pings.

Stop the bot and apply revision 0008 to **both** databases before restarting:

```powershell
.\.venv\Scripts\alembic.exe -x database=primary upgrade head
.\.venv\Scripts\alembic.exe -x database=ledger upgrade head
.\.venv\Scripts\python.exe -m tanos
```

Enable **Message Content Intent** in the Discord Developer Portal Bot settings (Server Members
Intent must also stay enabled). Invite the same bot to the developer server. Give it View Channel,
Read Message History, and Add Reactions in Suggestions, plus permission/access to the custom
emojis (Use External Emojis where needed). Give it View Channel, Read Message History,
Send Messages, Embed Links and Attach Files in developer review and Featured Suggestions.
No new slash command or command sync is needed.

New suggestions are tracked only while the bot is running; existing or downtime messages are
not automatically imported. Collecting suggestions and pending confirmed responses retry every
30 seconds. Review buttons persist across restart. Each external send is claimed in the database
first. An ambiguous send or a crash after the claim freezes that delivery without an automatic
resend; manual reconciliation of uncertain receipts is not implemented. Access errors before
claim remain retryable. Run one bot worker. Live Discord permissions, reactions and review flow
must be tested after setup; automated tests do not send real suggestions.


Suggestion presentation uses the attached Monarch logo for header, thumbnail and footer.
Pending review is blue. Submitted developer feedback updates the developer copy and sends the
same single-embed layout to Featured Suggestions: green Approved or red Denied, developer
mention/role and response, result, original suggestion link and any image attachment preview.
Suggestion text is displayed as posted, with no default game or inserted field labels. Long content is shortened only when needed to fit Discord embed
limits; the original link preserves access to the complete suggestion. Reviewer results and
role labels are recorded in the suggestion snapshot; no additional migration is required.


## Bug reports

`config/bugs.json` configures community Bug Reports (1084917359426412664), developer
Bug Review (1408840563679039548, developer server 1085698406439202877), and community
Fixed Bugs (1084917360642773153). Developer role 1086787085131845722 can respond.
New player reports get a 🐛 acknowledgement and forward immediately, without a vote threshold.
Reports preserve player text and attachment links, and use the Monarch-branded BUG REPORT layout.

Authorized developers use **Respond to bug report** and submit their response. That submission
marks the workflow as Fixed and sends the report/response to Fixed Bugs, then updates the developer
copy. The server role and exact review message are rechecked before saving. Response submissions
are final; duplicates cannot publish another copy. Bug reports and suggestions share delivery
infrastructure but use distinct channel-scoped records and workers. Suggestion votes still need ten.

Restart the bot to enable this; no new migration beyond the already-required revision 0008 and
no command sync are needed. Grant View Channel, Read Message History and Add Reactions in
Bug Reports, and View Channel, Read Message History, Send Messages, Embed Links and Attach Files
in both Bug Review and Fixed Bugs. Message Content Intent must stay enabled.
Only new reports received while online are tracked. Pending deliveries retry; ambiguous sends
freeze for manual review instead of being resent. Receipt reconciliation and response editing are
not yet implemented. No live reports are sent by automated tests.


## Roblox promotion applications

Editable game scripts, installer and setup instructions are in `roblox/promotions/README.md`.
The HTTP intake and Discord promotion workflow are disabled by default in `config/promotions.json`.
Revision 0009 adds primary application tracking; both databases must be on 0009.


## Discord promotion applications

The Roblox game intake is retired. `/apply` in the community server uses Bloxlink, collects
eligible application answers in private server popup forms, and retains the approval/ranking/storage workflow.
See `APPLICATIONS.md`. No Studio installation, application API token, public HTTP endpoint,
or HTTPS hosting is required. Applications stay disabled until both API keys are configured.


The Administrator role (1151280432038555751) has full Class-X authority, alongside Class-X Overwatch: Class-X proposals and voting, Main BoA voting, proposal vetoes (including the veto reaction), and community publication approval. Its existing access to submit department proposals remains. Proposal intake offers Administrators all department destinations plus Class-X. Checks use freshly fetched role membership; generic Discord Administrator permission alone does not grant this authority.


### Checking missing votes
Use `/missing-votes proposal:MOTION-0001` in the Board of Advisors server, or supply the current voting message's Discord link. The response privately lists current eligible voters who have not approved or rejected, with counts and a link to the proposal. It never pings listed members, casts votes, closes ballots or changes proposal state. Main BoA and initial votes are checked separately. Role removals, new eligible members, Administrator/Class-X access and department membership use the same current roster rules as actual voting. The caller must be permitted by proposal roles and be able to view and read history in the current proposal channel. Closed proposals report that voting is closed instead of requesting more votes. Board of Advisors slash commands synchronize on startup; other server sync behavior is unchanged.


### IOB background checks
`/bgc user:<Discord user ID or @mention>` is registered only in the Intelligence Operations Bureau server (1277992767313674394). Every current non-bot member of that server can use it, regardless of role; responses are private and do not ping the subject. Targets are fetched from community server 1084917060125069412, not from the IOB roster. The report shows the target's most recent community join date and tenure, recorded message count and tracking start date, and current Monarch Corporation group rank (32586058) from the community-selected Bloxlink account. Unverified accounts and temporarily unavailable Roblox results are explicitly distinguished from non-membership.

Message tracking starts when this feature is first deployed and survives restarts. It deduplicates message IDs and counts normal human community messages/replies observed by TanOS; bots, webhooks, system messages and other servers are excluded. Earlier history, channels TanOS cannot see and offline gaps are not represented as a lifetime total. Already recorded deleted messages remain counted as sent activity. Only message IDs, guild IDs, author IDs and creation timestamps are stored; message content is never copied. Configuration is in config/background_checks.json. Migration 0014 adds the two primary tables; the publication ledger only advances revision. Rayward and Trello are not queried by this initial report.

`/bgc user:` also accepts a current Roblox username. TanOS resolves its Roblox ID, finds Bloxlink-linked current community members, and verifies their selected Roblox account. Missing or ambiguous matches require a Discord ID rather than guessing. Discord IDs and mentions continue to work. Use `roblox:USERNAME` to force Roblox lookup for an all-numeric username that could be mistaken for a Discord ID.


The IOB background check now returns separate outline cards for the Roblox profile, community membership/activity, Discord account information, and TanOS application-blacklist records. Public Roblox lookups provide account age in days, username, friends, followers, following and the current public isBanned status. Each failed or restricted field stays Unavailable rather than becoming zero or False. Badge enumeration is bounded and marked partial if capped; it does not use the bot's session cookie. DevForum and security clearance stay Not verified until a reliable mapping/source is configured. Community join dates remain Discord-server dates, not assumed Roblox-group joining dates. Discord data includes username, community display name, ID, creation date, mention and avatar. Application blacklist checks name TanOS as the source and are not presented as broader misconduct or security-clearance records. No external blacklist, appeal, Trello or Rayward records are fabricated or queried by these cards.

Security Clearance in BGC means the Rayward flag result, not a Discord role or Roblox rank. Until approved Rayward API access is connected, the field explicitly says Rayward: Not checked (API access pending). It must never default to cleared, safe or unflagged without a successful lookup.


BGC General Information now shows Time in Monarch Corporation Server, Messages Sent, Current Rank, Warnings, Bans and Miscellaneous Punishments. A resumable background scan includes older accessible community messages and trusted Dyno logs from channel 1150131652731879484. Timeouts/mutes appear under Miscellaneous Punishments; unbans and other reversals are not new punishments. Counts remain marked incomplete during scanning or unavailable history, and moderation values are historical entries found in the supplied logs rather than claims about Dyno's complete internal database. See BACKGROUND_CHECKS.md for scope and source details. Migration 0015 preserves existing message counts and tracking dates.
