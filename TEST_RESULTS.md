# Validation — October 11, 2026

## In-server Priority application forms

- **174 tests passed** (6.08 seconds); no live applications, account lookups or ranking calls sent.
- Verified D/C/B selection, Bloxlink eligibility, five-input modal pages, full question presentation,
  Priority C page two, final Submit/Cancel, and clearing cancelled drafts.
- Verified applicant/server/channel binding, expiration and replay protection.
- Existing ranking, review, storage and feedback protections remain covered.
- Application flow no longer uses DMs. No schema migration or new slash-command name is needed.
- Bloxlink/Roblox keys and live Discord rendering still require setup and testing.

# Validation — October 10, 2026

## Discord /apply with Bloxlink

- **169 tests passed** (3.49 seconds).
- Verified guild-bound Bloxlink lookup, missing/authentication failure behavior, owner-only DM
  answers, account recheck before submission, and promotion blocked after account-link changes.
- Applications register in the community server; no game HTTP server is started.
- Existing reviewer access, rank-confirmation, storage and duplicate-send protections remain covered.
- Studio source is retired; API keys and live Bloxlink/group access still require configuration.
- No real Roblox promotions or application messages were sent by these tests.


## Roblox promotion application game

- **164 tests passed** (3.78 seconds); Ruff passed. Migration SQL generated through 0009.
- Verified exact 1→3→4→5 eligibility, question counts, authenticated intake and place allowlist,
  immutable request replay, one active application, decision/message binding and fresh reviewer access.
- Verified promotion confirmation gates passed storage, denials never rank, failed storage retains
  originals, uncertain Discord sends do not duplicate, and unrelated Roblox roles are retained.
- Confirmed application embeds fit Discord limits with maximal bounded answers/feedback.
- Both local databases upgraded successfully to 0009; ledger schema/content unchanged.
- Applications remain disabled. No real Roblox ranking or application Discord sends were performed.
- Studio scripts/installer are editable source; Studio execution, HTTPS hosting, secrets and live
  group/API permissions still require setup and validation.


## Bug-report review and Fixed Bugs delivery

- **149 tests passed** (3.29 seconds); Ruff passed.
- Verified immediate forwarding with zero votes, one 🐛 acknowledgement, raw player text,
  configured developer role checks, Fixed result presentation and single response delivery.
- Verified suggestion/bug source isolation and no duplicated forwarding on repeated events.
- Persistent views and receipt states reuse the tested review infrastructure; no migration beyond 0008.
- Live bug channel permissions and Discord rendering remain to be verified after restart.


## Branded suggestion feedback

- **145 tests passed** (3.43 seconds); Ruff passed.
- Verified Monarch branding, single-embed feedback layout, original link, image preview,
  Approved/Denied border and result, denial persistence, and Discord embed size limits.
- New review and response messages use the layout; existing featured posts are not rewritten.
- Live Discord rendering remains to be checked after restart.


## Community suggestion review

- **142 tests passed** (3.26 seconds); Ruff and compile checks passed.
- Migration SQL generated through 0008 for both primary and ledger (no new ledger table).
- Verified distinct human yes voters, approved destination configuration, persistent review buttons,
  fresh developer role/message binding, single response, embed limits, and independent delivery receipts.
- Verified preflight errors stay pending and ambiguous sends freeze without a duplicate retry.
- No live suggestions or developer responses were posted. Online migrations and live Discord setup remain pending.


## Reaction-based Class-X veto

- Full suite **133 passed** (2.66 seconds), followed by voting suite **21 passed** with two new reaction regressions.
- Exact custom emoji and active message are required; fresh Class-X membership is checked.
- Successful veto prompts the actor in configured Class-X discussion; duplicate reactions do not prompt twice.
- Administrator alone cannot veto. Existing closure tests confirm a pass cannot be vetoed afterward.
- Live custom-emoji access and explanation delivery remain to be tested in Discord.

## Class-X veto and Representative notifications

- Full suite: **132 passed** (2.63 seconds); Ruff passed.
- Additional veto-routing regression: transition suite **13 passed** (1.11 seconds).
- Verified current Class-X role is required, closed ballots reject veto, and veto creates no ordinary vote.
- Veto records an audit event, preserves tallies, and routes to failed storage without forwarding.
- Opening notifications mention only Representative and request deletion after two seconds.
- Live Discord notification permissions and delayed deletion still need user verification.

## Voting and publication presentation

- **122 tests passed** (2.63 seconds); Ruff passed.
- Voting and storage keep emoji tallies; only published community copies use plain check/cross counts.
- Failed and vetoed storage embeds use red; passed storage remains green.
- Existing archived or published messages are not automatically reformatted.

## Publication ping prompt and plain tally

- **119 tests passed** (2.65 seconds).
- Publish asks for an explicit community ping choice before approval; current Class-X roles are checked again on submission.
- Ping choices are frozen in the approval snapshot and ledger. Only selected mentions are allowed in message content; proposal text cannot trigger unrelated pings.
- Community copies omit RESULT and show plain vote counts; internal storage retains final results.
- Already-published messages are not resent or edited automatically.

## Class-X Publish button and community delivery

- **117 tests passed** (2.67 seconds); Ruff passed.
- Verified current Overwatch-only approval, exact storage message binding, final stage gates,
  failed/Private/Secret rejection, Class-X publication, separate durable ledger before send,
  idempotent approval/delivery, uncertain-send freeze and primary-mirror crash recovery.
- Verified destination preflight can fail without external send, and a proposal invalidated
  after approval cannot begin delivery.
- Verified ledger failure prevents delivery, fresh approval roles are checked before destination
  access, and a destination channel in the wrong community server is rejected.
- Community destination IDs are saved in configuration. No community message was sent by
  automated tests; live bot invite, permissions and publish-button behavior need user testing.
- Revision 0007 creates primary publication requests and independent ledger delivery receipts.

## Archived-message refresh fix

- Read-only local PostgreSQL diagnostic confirmed one deleted original still had a dirty
  display marker, causing attempts to edit a message that no longer existed.
- Refresh and restart restoration now exclude deleted source messages by their exact recorded
  channel/message IDs. Active Main BoA messages remain eligible for refresh.
- Confirmed deletion clears the old display marker without clearing a fresh next-stage marker.
- **98 tests passed** (1.90 seconds), including legacy dirty-marker and live-next-stage regressions.
- Genuine refresh warnings now identify proposal UUID and error type/code without logging content.

## Storage, Main BoA progression and original-message removal

- **94 tests passed** (1.90 seconds), including storage-before-forward/delete ordering,
  failed-department termination, Class-X/Secret routing, fresh Main BoA votes with preserved
  department vote history, stable copy receipts and no duplicate sends on retries.
- Verified storage/forward failures keep originals, uncertain sends freeze, deletion failure
  retries without reposting, and preflight failure sends nothing.
- Revision 0006 backfills originating department and vote stage and adds transfer receipts.
- Already-completed ballots are processed after restart. Live Discord posting/deletion and
  online PostgreSQL migration still require user verification.
- Community publication, veto and management recovery of uncertain creates remain pending.

## Dynamic Approve / Reject voting update

- **84 tests passed** (1.38 seconds); upstream audioop warning only.
- Verified current-role voter rules for departments, Main BoA and Class-X; all-required
  completion; simple majority; tie failure; no closure for an empty electorate.
- Verified vote replay/change keeps one row, dynamic joins/role losses change participation
  and totals, closed ballots reject changes, wrong-message/role votes make no writes.
- Verified audit failures and stale census checks roll back votes and finalization, incomplete
  member enumeration is rejected, persistent button IDs survive reconstruction.
- PostgreSQL row locks are used in the service; SQLite tests do not prove live concurrent
  asyncpg behavior. Discord role changes cannot be atomically committed with database state.
- Revision 0005, complete live member enumeration, message editing and restart restoration
  still require local user verification. Enable Server Members Intent first.
- Outcome counts are durable in the primary database. Final-result storage posting,
  Main BoA progression, veto and community publication remain unimplemented.

## Proposal type buttons and DM messages update

- **70 tests passed** (1.02 seconds); upstream audioop warning only.
- Verified six named type buttons without a default; title/body collected from owner DMs;
  separate optional links popup; cancellation and session ownership/expiry checks.
- Verified [S], [P], [R] prefixes and Secret audience restrictions, including oversight
  visibility and unrelated explicit member access rejection.
- Checked the bot receives DM messages without enabling guild message or privileged
  message-content intents. Existing schema revision 0004 supports this update.
- Private remains within the configured Board of Advisors server. Secret and Private are
  excluded by the guard supplied for future community publishing.
- Live DM flow and actual Discord channel permissions still require user verification.
  Voting, final-result storage routing and community publication remain unimplemented.

## DM proposal flow update

- **57 tests passed** (1.09 seconds); Ruff passed.
- Verified department-first role routing, multiple-department choices, Administrator fallback,
  and Overwatch-only Class-X routing.
- Verified private-session owner/channel/server checks, expiry, blocked DMs, refreshed roles,
  required type without a default, per-type numbering, stored role IDs and link validation.
- Verified the registered proposal command has no area parameter.
- Generated PostgreSQL migration SQL through revision 0004 for both databases.
- Historical proposals retain Motion type/numbers; historical roles are not fabricated.
- Live revision 0004 application and the new DM form require local user verification.
  Tests use SQLite and mocked Discord interactions; production concurrency and recovery
  remain unverified. Voting, publication and storage routing are still disabled.

## Motion identity and corporation branding update

- **36 tests passed** (0.94 seconds); Ruff passed.
- Verified numbered IDs remain stable on replay and increment across new submissions.
- Verified Monarch header, department-specific footer, local logo attachment selection,
  Class-X logo reuse, and rejection of logo paths outside the asset directory.
- Downloaded six user-supplied PNGs into assets/logos. MHS/Main BoA assets remain missing.
- Offline PostgreSQL SQL generation passed through revision 0003 for both databases.
- Revision 0003 backfill and new attachment rendering still require live local verification.
- Existing Discord posts are not edited by this update.

## Proposal submission update

- Final suite: **31 passed** (0.80 seconds); one upstream discord.py audioop deprecation warning.
- Ruff: **All checks passed**.
- Alembic PostgreSQL offline SQL generation passed through revision 0002 for both databases.
- Locally constructed bot exposes tanos_status, tanos_permissions and tanos_propose.
- Added verification of submission/receipt/audit rollback, replayed interaction deduplication,
  single delivery, uncertain delivery without retry, interrupted sending without retry,
  invalid or unauthorized submissions, Class-X submission, current-role revocation and
  wrong-server denial.
- User confirmed local database containers healthy and existing bot commands responding
  in Discord before this update. Revision 0002 and real proposal posting still need local
  user verification. Automated transaction tests remain SQLite; PostgreSQL concurrency
  testing and automated receipt reconciliation remain outstanding.

## Initial foundation validation

Environment: Windows, Python 3.12, isolated project virtual environment.

- `python -m pytest -q`: **19 passed** (0.45 seconds).
- `ruff check .`: **All checks passed**.
- `python -m compileall -q src migrations`: passed.
- Bot construction/import: passed; commands registered locally as `tanos_status`
  and `tanos_permissions` without connecting to Discord.
- Alembic offline PostgreSQL generation: passed for primary and ledger revision 0001.
  Generated reviewable SQL is in `primary-migration.sql` and `ledger-migration.sql`.
- Dependency installation: passed; exact tested versions in `requirements-dev.lock`.

Tests verify six department role policies, Class-X restrictions, Main BoA either-role
voting, publication/veto authority, configuration shape, database separation, secret
redaction, atomic draft/audit commit, rollback on audit failure, permission denial with
no writes, one-vote uniqueness and independent ledger metadata.

Not run: live PostgreSQL/asyncpg integration, Compose startup (Docker executable unavailable),
Discord login/member retrieval/command sync (no token), Railway deployment.
Transaction tests use SQLite and do not establish PostgreSQL concurrency behavior.
Complex workflows remain disabled as documented in README.md.
