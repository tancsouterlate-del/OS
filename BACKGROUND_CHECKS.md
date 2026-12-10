# Intelligence Operations Bureau background checks

Use `/bgc user:<Roblox username, Discord user ID, or @mention>` in IOB server 1277992767313674394. Any current human IOB member may run it. Results are private and do not ping the subject. Discord targets must currently be in community server 1084917060125069412. Roblox username input is matched through Bloxlink; ambiguous or missing links require a Discord ID.

The second card is General Information: Time in Monarch Corporation Server, Messages Sent, Current Rank, Warnings, Bans, and Miscellaneous Punishments. Timeouts and mutes are listed under Miscellaneous Punishments. The join date is the most recent Discord-server join; rank is the current Monarch Corporation Roblox group rank.

## Message history

Live human chat and replies are counted alongside available older messages. A paced background worker scans accessible channels and active/public/private archived threads where the bot has access. Durable per-channel cursors allow restarts and new-message catch-up. Message-ID uniqueness prevents duplicate credit from live events, history scans, and retries. Data and checkpoint commits are atomic. Bots, webhooks, system messages, and other servers are excluded from message counts. Only IDs and timestamps are stored, never message content.

Counts are marked incomplete while the inventory/history scan is unfinished or a scanned channel is unavailable. Deleted messages that were never recorded, inaccessible channels/threads and absent history cannot be recovered. Already recorded deleted messages remain counted as activity sent. Initial history scans may take a long time; normal bot features remain available throughout.

## Moderation records

The source is Dyno server logs channel 1150131652731879484. Webhook 1150132716482875496 was verified as owned by Dyno bot 155149108183695360. Only configured trusted Dyno sources in that channel are parsed. The index stores punishment kind, target user ID, source message/case identity and timestamp; it does not copy message content or moderation reasons.

Recognised warnings and bans appear in their respective fields; timeouts and mutes appear under Miscellaneous Punishments. Unbans, un-mutes, joins/leaves and unrelated role changes do not count as new punishments. Repeated case logs are deduplicated when a case ID is available. These are historical logged entries, not Dyno's live internal warning database, and unbans do not erase past bans. Counts are not a claim of lifetime completeness. Unavailable sources remain Unavailable, and incomplete scans say found so far. A fresh native Discord timeout is also shown if currently active.

Roblox/Discord outline cards and TanOS's application-blacklist status remain separate. Rayward is Unchecked until API access is connected. DevForum is Not verified. No external appeals or blacklist records are invented.

Migration 0015 adds scan cursors and moderation metadata tables, plus an inventory flag on the existing tracking scope. Existing message counts and the tracking start date are preserved. The publication ledger only advances its revision.


### Priority: E Records
The fourth /bgc card reads the public Priority E Trello board (I2f9H0Pt). It matches the verified Roblox username against card subject headers, ignoring Tags and Application Bans. Approved/Permanent records show receipt dates; Completed and Appealed records add the corresponding transition dates. Dates come from createCard/list-change actions, never due dates or last activity. Missing dates display date unavailable. Inaccessible/malformed boards or unavailable verified usernames display Unavailable, not a clean record. This replaces the application-blacklist display without changing application blacklist enforcement.


### Alt Account Assessment
The fifth card is a hand-designed 0–100 screening score, not a calibrated probability or identity linkage. Both account creation dates must be available and nonfuture. Roblox age contributes up to 40 points; Discord age up to 30. Age buckets: under 7 days = 100% of weight; under 30 = 75%; under 90 = 37.5%; under 180 = 12.5%; older = zero (rounded). Both accounts under 90 days and created within seven days adds 10. If either account is under 90 days, at most five friends and two followers adds 10; fewer than five recorded messages after 7–29 days in the server adds 10 only when history coverage is complete. Missing optional values add no points and the maximum remains fixed. Low <30, Moderate 30–59, Elevated >=60. The card lists contributions and warns that genuine new users can score high and established alts low. It uses existing public Roblox profile/count requests and Discord membership/message metadata; no extra credentials, message content, private device/network data, moderation action, or persistent score storage. Punishments, group rank, Trello and Rayward status are not treated as alt evidence.


Additional public signals: group count and base-rank percentage (actual isBase role, or lowest positive rank for legacy groups; multi-role users must hold only base roles). Group-role lookups are bounded to 100 groups, five concurrent requests and 12 seconds; missing definitions suppress the percentage. Public collectible RAP is summed across at most 10 pages with a 15-second overall budget, requiring every price and page; private/partial/unpriced inventories are Unavailable. RAP covers collectibles only, not full account value, Robux balances, spending or gamepasses. Young accounts with <=2 groups add 5; young accounts with >=5 groups and >=80% base memberships add 5. Visible RAP >=1000 subtracts 5; zero/unknown adds nothing. Final score capped 0–100. New evidence is displayed in the assessment card, never inferred from privacy settings.


### Assessment revision: independent evidence domains
This supersedes the original age-gated formula. Fixed 100-point budget: account ages 12 Roblox + 8 Discord using existing age buckets; both under 90 days with creation dates within seven days +10. Social: friends <=5 and followers <=2 +12, else <=15 and <=5 +6; zero following adds 3 only alongside that sparse footprint. Reliable activity applies at any account age: <=1 messages after >=90 days +35; <5 after >=30 days +28; messages/day <0.1 after >=30 days +20; <5 after >=7 days +12; rate <0.5 after >=30 days +8; otherwise 0. Requires completed accessible-history coverage and valid tenure/count. Groups <=2 +10, <=5 +5. At least five groups: >=90% base ranks +10, >=75% +6. RAP >=1000 subtracts 5; >=100 public badges subtracts 5. Unknown/partial values add no points and do not rescale the score. Clamp 0–100. Evidence domains: age, social, activity, groups, investment, experience. Fewer than four domains or missing either account age yields Inconclusive; otherwise >=60 with two positive domains Elevated, >=25 Moderate, lower Low observed signals. Every available metric and point contribution is displayed. The weights are judgment-based, not trained or calibrated; this is not ownership detection or a probability. Moderation records, Rayward/Trello status, group rank, nationality and username choices are not alt evidence. No automatic punishment or owner-linked records added. Regression: account ages 824/2231 days, tenure104 days, one message with complete coverage now yields +35 activity, not zero; other observed evidence can change the total.


### Report visibility
Successful /bgc reports now post all five embeds as a regular bot message in the invocation channel inside IOB. Existing channel permissions determine the audience. Mentions remain disabled. The interaction defers privately, then confirms Report posted after the public channel send; validation/errors remain private. IOB guild and current human membership checks still apply immediately before posting.
