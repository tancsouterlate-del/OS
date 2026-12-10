import asyncio
from decimal import Decimal
from types import SimpleNamespace as S
from unittest.mock import AsyncMock

from quota.sheets import number
from tanos.in_requests_ui import InRequests
from tanos.quota_ui import ROLES, Quotas


def test_roster_thousands_separator_preserves_totals():
    assert number("1\u00a0089") == Decimal(1089)
    assert number("1\u202f665") == Decimal(1665)


async def test_quota_commands_require_fresh_officer_roles():
    cog = object.__new__(Quotas)
    cog.guild_id = 1120366293304999936
    member = S(bot=False, roles=[])
    interaction = S(
        guild_id=cog.guild_id,
        user=S(id=9, bot=False),
        guild=S(fetch_member=AsyncMock(return_value=member)),
    )
    assert not await cog.authorized(interaction)
    member.roles = [S(id=next(iter(ROLES)))]
    assert await cog.authorized(interaction)
    member.bot = True
    assert not await cog.authorized(interaction)


async def test_public_in_channel_ignores_nonofficer_and_bot_reactions():
    quotas = S(ready=True, workflow=asyncio.Lock())
    cog = InRequests(S(get_cog=lambda name: quotas))
    cog.channel_id = 1354229757947936989
    member = S(id=9, bot=False, roles=[])
    channel = S(guild=S(fetch_member=AsyncMock(return_value=member)), fetch_message=AsyncMock())
    cog.review_channel = AsyncMock(return_value=channel)
    cog.review = AsyncMock()
    payload = S(channel_id=cog.channel_id, emoji="\u2705", user_id=9, message_id=10)
    await cog.on_raw_reaction_add(payload)
    cog.review.assert_not_awaited()
    member.roles = [S(id=next(iter(ROLES)))]
    member.bot = True
    await cog.on_raw_reaction_add(payload)
    cog.review.assert_not_awaited()
    member.bot = False
    await cog.on_raw_reaction_add(payload)
    cog.review.assert_awaited_once()


def test_constant_formulas_are_numeric_balances_but_calculations_are_preserved():
    from quota.sheets import calculated_formula

    assert not calculated_formula("=169")
    assert not calculated_formula("=0")
    assert not calculated_formula("= 1.5")
    assert calculated_formula("=SUM(B2:D2)")
    assert calculated_formula("=B2")


def test_in_approval_increments_matching_exempt_logs_in_same_date_batch():
    from unittest.mock import Mock

    from quota.sheets import Sheets

    sheet = Sheets()
    sheet.read = Mock(
        return_value={
            title: {
                "cols": {"username": 0, "exempt until": 8, "exempt log": 9},
                "entries": {"guard123": {"row": 7, "values": {"exempt log": value}}},
            }
            for title, value in [("MF Roster", 3), ("TFD Roster", 8)]
        }
    )
    sheet.book = Mock()
    sheet.book.worksheet.return_value.id = 55
    targets = sheet.exempt_log_targets("Guard123")
    assert targets == {"MF Roster": 4, "TFD Roster": 9}
    sheet.set_exempt_until("Guard123", "2026-12-31", targets)
    updates = sheet.book.batch_update.call_args.args[0]["requests"]
    assert len(updates) == 4
    counts = [
        item["updateCells"]["rows"][0]["values"][0]["userEnteredValue"]["numberValue"]
        for item in updates
        if item["updateCells"]["range"]["startColumnIndex"] == 9
    ]
    assert counts == [4, 9]
    # Reusing a persisted target sends the same absolute numbers after an uncertain response.
    sheet.set_exempt_until("Guard123", "2026-12-31", targets)
    assert sheet.book.batch_update.call_args.args[0]["requests"] == updates


def test_discharge_deletes_only_exact_named_rows_across_rosters():
    from unittest.mock import Mock

    from quota.sheets import Sheets

    sheet = Sheets()
    titles = ["MF Roster", "TFD Roster", "NCO Roster"]
    sheet.read = Mock(
        return_value={
            title: {
                "cols": {"username": 0},
                "entries": {"guard123": {"row": 7}, "guard1234": {"row": 8}},
            }
            for title in titles
        }
    )
    sheet.book = Mock()
    sheet.book.worksheet.side_effect = lambda title: S(id=titles.index(title) + 10)
    sheet.delete_person_rows("GUARD123")
    requests = sheet.book.batch_update.call_args.args[0]["requests"]
    assert len(requests) == 3
    for request in requests:
        assert request["deleteDimension"]["range"]["dimension"] == "ROWS"
        assert request["deleteDimension"]["range"]["startIndex"] == 6
        assert request["deleteDimension"]["range"]["endIndex"] == 7


def test_discharge_retry_after_lost_response_does_not_delete_next_person():
    from unittest.mock import Mock

    from quota.sheets import Sheets

    sheet = Sheets()
    sheet.book = Mock()
    sheet.book.batch_update.side_effect = RuntimeError("response lost after deletion")
    sheet.read = Mock(
        side_effect=[
            {
                "MF Roster": {
                    "cols": {"username": 0},
                    "entries": {"guard123": {"row": 7}, "otheruser": {"row": 8}},
                }
            },
            {"MF Roster": {"cols": {"username": 0}, "entries": {"otheruser": {"row": 7}}}},
        ]
    )
    import pytest

    with pytest.raises(RuntimeError):
        sheet.delete_person_rows("Guard123")
    assert sheet.delete_person_rows("Guard123") == []
    sheet.book.batch_update.assert_called_once()


async def test_named_quota_exclusions_are_case_insensitive():
    from unittest.mock import Mock, patch

    obj = object.__new__(Quotas)
    obj.http = None
    obj.db = S(discharged=AsyncMock(return_value={}))
    obj.sheets = S(read=Mock(return_value={}))
    roster = {
        1: {"username": "SHINY_MATT", "rank": "Guard"},
        2: {"username": "Force8660", "rank": "Guard"},
        3: {"username": "MonarchCorpOS", "rank": "Guard"},
        4: {"username": "NovaCorpSSUH", "rank": "Guard"},
        5: {"username": "Guard1", "rank": "Guard"},
        6: {"username": "Commander1", "rank": "Commander"},
        7: {"username": "Chairman1", "rank": "Corporate Chairman"},
    }
    with patch("tanos.quota_ui.roster", AsyncMock(return_value=roster)):
        await obj.refresh()
    assert set(obj.people) == {5, 6, 7}
    assert set(obj.all_people) == {1, 2, 3, 4, 5, 6, 7}
