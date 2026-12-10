# Security Corps quota tracking

The uploaded quota package is integrated into the current bot without replacing its existing proposal, application, suggestion or bug features. Quota and IN tables use the existing primary PostgreSQL database, through migration 0010; the publication ledger remains separate. A second bot or SQLite database is not deployed.

Enabled in the Security Corps server (1120366293304999936):

- `/quota-check`: officers check all current members, including zero activity. The weekly requirement is 30 minutes; Senior Guards and Master Guards additionally need one event point. Manual NCO exemptions and active approved IN notices apply.

The quota report is a private Discord embed with the Security Corps logo, active week, summary counts and individual below-quota entries. Eight members appear per page with time and event progress, remaining requirements and profile links. Previous/Next controls remain restricted to the requesting officer and recheck their officer role. Large reports no longer require opening a text attachment.
- `/reset`: an officer confirms before archiving the period and resetting weekly activity. Periods are closed manually.

Quota reports and reset confirmations show the active tracking week's Monday–Sunday date range in America/Chicago, for example “Week of October 12–18, 2026.” The dates are anchored to the start of the current tracking period so existing totals are not silently relabeled as a new week. `/reset` remains manual; counters are not automatically reset on Monday.
- `/discharge`: an officer confirms before deleting the exact username's entire matching rows from MF, TFD and NCO rosters. Rows below move up, avoiding blank gaps. Retries resolve the current username again instead of reusing old row numbers, so an uncertain successful deletion does not delete the next person. Existing blank rows are not bulk-deleted. This does not remove Discord roles or Roblox membership. Activity history is retained; reinstatement is not implemented.
- `/in-request`: members request an inclusive America/Chicago exemption end date. Requests are reviewed in public channel 1354229757947936989, but only current holders of officer role 1153602653088129044 or 1268665233153458276 can approve/decline. Officers must verify ownership of the claimed Roblox account.

Approved IN requests add one to EXEMPT LOG in each matching MF/TFD roster row. The next absolute counter values are persisted with the request (migration 0011) before Google Sheets is updated. The date and counters are written together; retries reuse the saved values so an uncertain response or restart cannot add another increment. Declines do not change the counters. Existing completed approvals are not backfilled.

Shifts come from webhook SESSION END embeds in channel 1406690194157211778. The ledger credits Session Time, not the webhook's Total Time. Events in 1354202222920991051 need officer approval and a supporting image. Completed events give one point; attempts give half a point. Message IDs prevent duplicate credit across restarts and resets. Approved event credits are not automatically reversed by editing or deleting messages or removing reactions.

Spreadsheet: 1a8DnWZaU60umWEAnqLoo5LYgaxWTSfynfu-L2HMrHtU; MF Roster, TFD Roster, NCO Roster. Initial Total Time means **completed weeks only**. Existing balances are imported once. Older logs from before initialization are not reimported. The database owns numeric activity balances after import; manual edits to those numeric cells will be replaced on sync. Existing personnel rows are updated without inserting rows or changing formatting. Missing rows require manual placement. Nonbreaking-space thousands separators are supported. Constant formulas such as `=169` and `=0` are treated as numeric balances and updated when activity changes; calculated formulas remain protected.

The explicitly authorized Google credential is stored in Railway's GOOGLE_SERVICE_ACCOUNT_JSON variable, never in source. QUOTAS_ENABLED=true, QUOTA_INITIAL_TOTAL_MODE=completed-weeks, and IN_REVIEW_CHANNEL_ID=1354229757947936989 enable the integration. Set QUOTAS_ENABLED=false and redeploy to disable its workers.

Validation: read-only spreadsheet baseline passed (3 tabs, 66 group members, 56 starting balances); read-only sync preview passed (zero writes needed, 10 missing personnel rows); Discord channel access checked; migration passed on local PostgreSQL; 253 automated tests passed. No live reset, discharge or IN submission was issued during development. Final live deployment status is recorded after verification.

Live verification on October 14, 2026: Railway deployment `c9c6e3ca-c73c-44c9-89db-f8ae5612a460` succeeded. Discord confirmed all four Security Corps command registrations. Runtime logs confirmed `TanOS connected`, quota tracker ready with 66 members, and a successful sync that reported only the 10 missing time rows. Initial live sync needed no cell writes, so Google Editor permission has not been exercised by a real cell update yet; write failures are retained/retried by the worker rather than losing ledger activity.


### Security Corps group removal
New officer-confirmed `/discharge` requests exile the exact Roblox account from group 33089530, verify absence, then delete its roster rows. Historical discharges remain roster-only. Configure the bot account session in ROBLOX_SESSION_COOKIE (ROBLOX_COOKIE, ROBLOSECURITY and ROBLOX_SECURITY_COOKIE are also accepted). The account must have exile permission and outrank the target; self-removal is blocked. Session values are never logged or sent to other hosts.

A rejected exile preserves roster rows. An uncertain request is persisted and only membership checks are retried; another removal is not sent automatically. Officers must resolve uncertain cases before roster cleanup can finish. Other quota processing continues while a discharge is blocked. No live member removal is performed during deployment checks.

Event logs now require only one `Host: RobloxUsername` line (case insensitive; `Name of host:` remains supported). Links, attendees, type and images are optional. Completed host-only logs earn one event point; explicit attempted-event logs retain half credit. Optional recognized event types still select the corresponding roster category. Officer approval and host rank checks remain required.

Event logs require `Host: RobloxUsername` and `Type: On site`, `Type: Training`, or `Type: Orientation` (case insensitive). On site accepts trailing details, such as `On site patrol`, and the spelling On-Site. Legacy Event type labels remain accepted. Missing, duplicate or unsupported types are rejected instead of defaulting to Training.

Attempted logs use `Host: RobloxUsername` and `Attempted: details`, without Type. The Attempted marker is case insensitive; legacy Event attempted and Attempted Hosted Event headings remain supported. Approval adds one attempt (half an event point) rather than a completed event.

Event credit is available to hosts at any Security Corps rank. Current group membership, discharge exclusions, and authorized officer approval still apply.

IN review cards show only the requester mention, exemption date and reason. Approved and denied requests post `<@reviewer> has processed an **Inactivity Request**.` in duty logging channel 1560841539473899630. Delivery is persisted and recovered by message nonce; old completed requests are not backfilled. Pending cards are updated to the clean layout automatically.


### Public weekly quota posts
Authorized officers can use `/quota-post` to publish the full current quota period in the channel where the command is used. The heading uses the same Chicago-time week as `/quota-check` and `/reset`. All current tracked members appear, including members who passed and exemptions from accepted inactivity requests or the roster checkbox. No XP, overtime, awards, strikes or rank-role pings are invented.

The report groups ranks 11+ under Directorate, 8–10 under Officer Corps, 5–7 under Non-Commissioned Officers, and lower ranks under Low Rank. Each row shows username, current Roblox rank, weekly minutes and time result. Non-Commissioned Officers and higher additionally show completed events, attempted events and event result. Thirty minutes passes time; one completed event or two attempts passes events. The private quota report uses the same event-requirement rule. Reports split into safe Discord message lengths without pinging members. Posting does not reset or archive totals; `/reset` remains separate.

Always ignored for quota tracking, spreadsheet synchronization and reports (case insensitive): shiny_matt, Force8660, MonarchCorpOS, NovaCorpSSUH. Their existing historical records are retained.

Directorate ranks (Commander/rank 11 and above) have no quota: excluded from tracking, spreadsheet synchronization and both quota reports. Public posts omit the Directorate section. Existing historical records are retained.

Directorate clarification: Commander and above continue to receive session time and roster time updates. Only quota assessment and quota reports exclude them. The four explicitly ignored usernames remain excluded from all quota activity and sheet synchronization.


### Automatic Member of the Month selections
Every `/quota-post` appends Main Force and TFD Member of the Month winners, calculated from the current quota week's logged seconds (not lifetime time or calendar-month totals). Membership comes from the current MF Roster and TFD Roster username entries. Only current tracked members below officer rank 8 are eligible; officers, Directorate, discharged members and the four ignored usernames are excluded. Members on approved inactivity remain eligible if they have logged time. Everyone tied for the highest positive time is named with a Roblox profile link and minutes. If no eligible member has positive time, no winner is selected. Selections are computed on posting and do not grant roles, reset time or send individual pings.

Activity quota reports (`/quota-check` and `/quota-post`) only assess current tracked people whose usernames are listed on MF Roster, with Directorate still excluded. TFD-only and unlisted people are omitted from activity rows and totals. Time tracking, roster updates and both Member of the Month calculations continue independently; the TFD award still uses TFD Roster.

TFD Member of the Month selection has been removed. `/quota-post` calculates only the Main Force award; TFD roster time tracking continues.

Reporting scope: `/quota-check` checks all current tracked Security Corps members, including TFD and people not placed on Main Force Roster. `/quota-post` remains Main Force Roster only. Directorate has no quota and is omitted from both; the four ignored usernames remain excluded.


### Automatic award roles
Successful `/quota-post` publication reconciles Member of the Month role 1353833041474228305 and NCO of the Month role 1353832953322409984. Both award pools use MF Roster only. Lower ranks (below rank 5) compete for Member by weekly logged seconds; NCO ranks 5–7 compete separately. Officers, Directorate, discharged accounts and ignored names remain excluded. All exact positive ties share the award; zero-activity pools have no winner and their previous role holders are cleared.

NCO scoring uses 70% event performance and 30% time, normalized to 1 event point and 30 minutes. Its exact integer equivalent is `weekly_seconds + 2100 * event_half_points`; one completed event is 2 half-points, one attempt is 1. Both activity measures are uncapped, so extra effort contributes. The post shows each NCO winner's minutes and event points. This is an automatic documented score, not a manual assessment.

Before publication, TanOS verifies permissions, hierarchy, and each winner's Bloxlink-selected Roblox account through the existing community guild API key, then checks membership in the Security Corps Discord. Exactly one verified non-bot Discord member per Roblox winner is required. Any unresolved or ambiguous winner prevents posting and role changes. After the full report posts, TanOS fetches current role holders and removes these two award roles from previous winners who are not selected, then assigns them to the new winners. Matching existing holders remain unchanged; unrelated roles are untouched. No calendar timer is used: the next successful `/quota-post` replaces the awards. A role-update failure is reported privately and rerunning the command reconciles the roles.

Award announcements now use verified Discord mentions instead of Roblox profile links. Each public message explicitly allows only the mentioned award winners to be pinged; role and everyone mentions remain disabled.

Every `/quota-post` ends with one notification each for roles 1353832548169683097 (Low Rank), 1124109375179591690 (NCO), and 1153602653088129044 (Main Force Officer). Only these explicitly configured role mentions are enabled; everyone mentions remain disabled. Split reports put the notifications once at the very bottom.
