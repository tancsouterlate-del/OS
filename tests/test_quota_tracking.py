import asyncio
import unittest
from unittest.mock import Mock

from quota.parsing import duration_seconds, event, shift
from quota.sheets import Sheets
from quota.store import Archive, Base, Store, points
from tanos.quota_ui import Quotas

HOSTED = "Name of host: Guard123\nEvent type: Training\nName of attendees: Guard456\nLink to event: https://roblox.com/123\nWedge picture:\n"
ATTEMPT = "Name of host: Guard123\nEvent type: On-Site Event\nEvent attempted: Patrol\nLink: https://roblox.com/456\n"


class ParserTests(unittest.TestCase):
    def test_hosted(self):
        self.assertEqual(event(HOSTED, True)["category"], "trainings")
        self.assertEqual(event(HOSTED, True)["points_half"], 2)

    def test_attempt(self):
        self.assertEqual(event(ATTEMPT, False)["category"], "attempts")
        self.assertEqual(event(ATTEMPT, False)["points_half"], 1)

    def test_attempted_without_type(self):
        for label in [
            "Attempted: Training",
            "attempted: On site patrol",
            "Event attempted: Orientation",
            "# Attempted Hosted Event",
            "Attempted",
        ]:
            result = event("Host: Guard123\n" + label, False)
            self.assertEqual(result["category"], "attempts")
            self.assertEqual(result["points_half"], 1)
        with self.assertRaises(ValueError):
            event("Host: Guard123\nNotes: I attempted this yesterday", False)

    def test_host_and_type(self):
        for text in [
            "Host: Guard123",
            "host: Guard123",
            "**Host:** Guard123",
            "Other details\nHost: Guard123\nAnything else",
        ]:
            self.assertEqual(event(text + "\nType: Training", False)["username"], "Guard123")
            self.assertEqual(event(text + "\nType: Training", False)["points_half"], 2)

    def test_missing_optional_fields(self):
        self.assertEqual(event(HOSTED, False)["username"], "Guard123")
        with self.assertRaises(ValueError):
            event(HOSTED.replace("Event type: Training\n", ""), True)
        self.assertEqual(event(HOSTED.replace("Guard456", ""), True)["username"], "Guard123")

    def test_event_label(self):
        result = event("Host: TanCsouterlate\nEvent: On site riot sim", False)
        self.assertEqual(result["category"], "onsite")
        self.assertEqual(result["username"], "TanCsouterlate")
        for label in ["Event", "event", "Type", "Event type"]:
            self.assertEqual(
                event("Host: Guard123\n" + label + ": Training", False)["category"], "trainings"
            )
        with self.assertRaises(ValueError):
            event("Host: Guard123\nEvent: Training\nType: Orientation", False)

    def test_event_types(self):
        for value, category in [
            ("On site patrol", "onsite"),
            ("on site (raid)", "onsite"),
            ("On-Site Event", "onsite"),
            ("On site", "onsite"),
            ("TRAINING", "trainings"),
            ("orientation", "orientation"),
        ]:
            self.assertEqual(event("Host: Guard123\nType: " + value, False)["category"], category)
        for text in [
            "Host: Guard123",
            "Host: Guard123\nType: Unknown",
            "Host: Guard123\nType:",
            "Host: Guard123\nType: Training\nEvent type: Orientation",
        ]:
            with self.assertRaises(ValueError):
                event(text, False)

    def test_invalid_host(self):
        for text in [
            "test",
            "Host: User One",
            "Host: Guard123\nHost: Another",
            "Host: Guard123\nName of host: Another",
        ]:
            with self.assertRaises(ValueError):
                event(text, False)

    def test_duplicate_host(self):
        with self.assertRaises(ValueError):
            event(HOSTED + "Name of host: Another", True)

    def test_duration(self):
        for value, seconds in [
            ("8 minutes", 480),
            ("10 minute(s)", 600),
            ("1 hour(s) 2 minute(s) 3 second(s)", 3723),
            ("1h 2m 3s", 3723),
            ("01:02:03", 3723),
            ("0.5", 30),
        ]:
            self.assertEqual(duration_seconds(value), seconds)
        with self.assertRaises(ValueError):
            duration_seconds("8 minutes nonsense")

    def test_session_profile_in_description(self):
        result = shift(
            [
                {
                    "title": "SESSION END (Bluespirt2000)",
                    "description": "https://www.roblox.com/users/125052506/profile",
                    "fields": [
                        {"name": "Session Time", "value": "10 minute(s)"},
                        {"name": "Total Time", "value": "90 minute(s)"},
                    ],
                }
            ]
        )
        self.assertEqual(result["user_id"], 125052506)
        self.assertEqual(result["seconds"], 600)

    def test_shift_not_lifetime(self):
        parsed = shift(
            [
                {
                    "title": "SESSION END",
                    "fields": [
                        {"name": "User ID", "value": "5660365333"},
                        {"name": "Session Time", "value": "8 minutes"},
                        {"name": "Total Time", "value": "900 minutes"},
                    ],
                }
            ]
        )
        self.assertEqual(parsed["seconds"], 480)
        self.assertEqual(parsed["user_id"], 5660365333)

    def test_other_embed(self):
        self.assertIsNone(shift([{"title": "SESSION START"}]))


class StoreTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Store("sqlite+aiosqlite:///:memory:")
        async with self.db.engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        await self.db.open()
        await self.db.initialize({})

    async def asyncTearDown(self):
        await self.db.engine.dispose()

    async def test_concurrent_duplicate(self):
        results = await asyncio.gather(
            *[self.db.credit(100, 123, "Guard123", "shift", 480) for _ in range(5)]
        )
        self.assertEqual(sum(results), 1)
        self.assertEqual((await self.db.snapshot())[123].weekly, 480)

    async def test_archive_reset_and_duplicate_reset(self):
        await self.db.credit(100, 123, "Guard123", "shift", 1800)
        await self.db.credit(101, 123, "Guard123", "attempts", 1)
        await self.db.credit(102, 123, "Guard123", "attempts", 1)
        self.assertTrue(await self.db.reset(1, 77))
        self.assertFalse(await self.db.reset(1, 88))
        p = (await self.db.snapshot())[123]
        self.assertEqual((p.weekly, p.lifetime, points(p), p.lifetime_half), (0, 1800, 0, 2))
        async with self.db.sessions() as s:
            a = await s.get(Archive, (1, 123))
            self.assertEqual((a.weekly, a.points_half, a.reset_by), (1800, 2, 77))

    async def test_old_message_new_week_and_rename(self):
        await self.db.credit(100, 123, "Guard123", "shift", 600)
        await self.db.reset(1, 77)
        self.assertFalse(await self.db.credit(100, 123, "NewName", "shift", 600))
        await self.db.credit(101, 123, "NewName", "shift", 120)
        p = (await self.db.snapshot())[123]
        self.assertEqual((p.weekly, p.lifetime, p.username), (120, 600, "NewName"))

    async def test_initial_import_not_repeated(self):
        await self.db.credit(100, 123, "Guard123", "shift", 600)
        await self.db.initialize({})
        self.assertEqual((await self.db.snapshot())[123].weekly, 600)


class PermissionTests(unittest.TestCase):
    def test_roles_and_guild(self):
        import discord

        cog = object.__new__(Quotas)
        cog.guild_id = 500
        member = Mock(spec=discord.Member)
        member.roles = [Mock(id=1153602653088129044)]
        self.assertTrue(cog.allowed(Mock(guild_id=500, user=member)))
        self.assertFalse(cog.allowed(Mock(guild_id=999, user=member)))
        member.roles = [Mock(id=42)]
        self.assertFalse(cog.allowed(Mock(guild_id=500, user=member)))


class SheetTests(unittest.TestCase):
    def layout(self, title, values):
        cols = {k: i for i, k in enumerate(values)}
        return {
            "cols": cols,
            "entries": {
                "guard123": {"row": 7, "name": "Guard123", "values": values, "formulas": set()}
            },
        }

    def test_starting_mode_prevents_double_count(self):
        import os
        from unittest.mock import patch

        layout = self.layout("MF Roster", {"username": "Guard123", "minutes": 30, "total time": 90})
        with patch.dict(os.environ, {"QUOTA_INITIAL_TOTAL_MODE": "includes-weekly"}):
            p = Sheets.baseline(
                {"MF Roster": layout}, {123: {"username": "Guard123", "rank": "Senior Guard"}}
            )[123]
        self.assertEqual((p["weekly"], p["lifetime"]), (1800, 3600))

    def test_sync_exact_cells_preserves_total_formula(self):
        from types import SimpleNamespace

        sheet = Sheets()
        sheet.book = Mock()
        layout = {
            "MF Roster": self.layout(
                "MF Roster", {"username": "Guard123", "minutes": 0, "total time": 0}
            ),
            "TFD Roster": {"cols": {}, "entries": {}},
            "NCO Roster": self.layout(
                "NCO Roster",
                {
                    "rank": "Senior Guard",
                    "username": "Guard123",
                    "exempt": True,
                    "orientation": 0,
                    "trainings": 0,
                    "on-site events": 0,
                    "attempted events": 0,
                    "total": 0,
                },
            ),
        }
        layout["NCO Roster"]["entries"]["guard123"]["formulas"] = {"total"}
        person = SimpleNamespace(
            weekly=480, lifetime=3600, orientation=0, trainings=1, onsite=0, attempts=2
        )
        sheet.sync(layout, {123: {"username": "Guard123", "rank": "Senior Guard"}}, {123: person})
        updates = sheet.book.values_batch_update.call_args.args[0]["data"]
        ranges = {x["range"] for x in updates}
        self.assertEqual(
            ranges, {"'MF Roster'!B7", "'MF Roster'!C7", "'NCO Roster'!E7", "'NCO Roster'!G7"}
        )
        self.assertFalse(any("exempt" in str(x) for x in updates))

    def test_sync_failure_keeps_database_snapshot(self):
        from types import SimpleNamespace

        sheet = Sheets()
        sheet.book = Mock()
        sheet.book.values_batch_update.side_effect = RuntimeError("offline")
        layout = {
            "MF Roster": self.layout(
                "MF Roster", {"username": "Guard123", "minutes": 0, "total time": 0}
            ),
            "TFD Roster": {"cols": {}, "entries": {}},
            "NCO Roster": {"cols": {}, "entries": {}},
        }
        p = SimpleNamespace(weekly=480, lifetime=60)
        with self.assertRaises(RuntimeError):
            sheet.sync(layout, {123: {"username": "Guard123", "rank": "Guard"}}, {123: p})
        self.assertEqual((p.weekly, p.lifetime), (480, 60))


class ReportTests(unittest.TestCase):
    def test_zero_time_included_boundary_passes_exempt_skipped(self):
        from types import SimpleNamespace

        from quota.report import shortfalls

        people = {
            1: {"username": "Zero", "rank": "Guard"},
            2: {"username": "Pass", "rank": "Master Guard"},
            3: {"username": "Exempt", "rank": "Senior Guard"},
        }
        snap = {2: SimpleNamespace(weekly=1800, orientation=0, trainings=0, onsite=0, attempts=2)}
        text = shortfalls(people, snap, {"exempt"})
        self.assertIn("Zero: 0/30", text)
        self.assertNotIn("Pass", text)
        self.assertNotIn("Exempt", text)

    def test_one_attempt_half_point(self):
        from types import SimpleNamespace

        from quota.report import shortfalls

        text = shortfalls(
            {1: {"username": "NCO", "rank": "Senior Guard"}},
            {1: SimpleNamespace(weekly=1800, orientation=0, trainings=0, onsite=0, attempts=1)},
            set(),
        )
        self.assertIn("0.5/1 event points", text)
        self.assertNotIn("minutes", text)


class RosterHeadingTests(unittest.TestCase):
    def fake_sheets(self, time_rows):
        sheet = Sheets()
        sheet.book = Mock()
        time_header = ["Username", "Minutes", "Total Time"]
        nco_header = [
            "Rank",
            "Username",
            "Exempt",
            "Orientation",
            "Trainings",
            "On-Site Events",
            "Attempted Events",
            "Total",
        ]

        def worksheet(title):
            ws = Mock()
            ws.get_all_values.return_value = (
                ([time_header] + time_rows) if title != "NCO Roster" else [nco_header]
            )
            return ws

        sheet.book.worksheet.side_effect = worksheet
        return sheet

    def test_section_banners_and_repeated_headers_skipped(self):
        sheet = self.fake_sheets(
            [
                ["High Command"],
                ["Username", "Minutes", "Total Time"],
                ["Guard123", 0, 0],
                ["Non Commissioned Officers"],
                ["Guard456", 30, 60],
            ]
        )
        layout = sheet.read()["MF Roster"]
        self.assertEqual(set(layout["entries"]), {"guard123", "guard456"})
        self.assertEqual(layout["entries"]["guard123"]["row"], 4)
        self.assertEqual(layout["entries"]["guard456"]["row"], 6)

    def test_invalid_person_with_activity_still_fails(self):
        with self.assertRaisesRegex(ValueError, "Invalid username"):
            self.fake_sheets([["Not a username", 30, 60]]).read()

    def test_valid_user_with_blank_counts_is_retained(self):
        layout = self.fake_sheets([["Guard123", "", ""]]).read()["MF Roster"]
        self.assertIn("guard123", layout["entries"])

    def test_dash_placeholder_with_zero_counts_is_skipped(self):
        layout = self.fake_sheets([["-", 0, 0], ["Guard123", 0, 0]]).read()["TFD Roster"]
        self.assertEqual(set(layout["entries"]), {"guard123"})

    def test_dash_placeholder_with_activity_is_flagged(self):
        with self.assertRaisesRegex(ValueError, "placeholder has activity"):
            self.fake_sheets([["-", 30, 0]]).read()


class DischargeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Store("sqlite+aiosqlite:///:memory:")
        async with self.db.engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        await self.db.open()
        await self.db.initialize({})

    async def asyncTearDown(self):
        await self.db.engine.dispose()

    async def test_discharge_keeps_history_and_prevents_credit(self):
        await self.db.credit(100, 123, "Guard123", "shift", 600)
        self.assertTrue(await self.db.discharge(123, "Guard123", 77))
        self.assertFalse(await self.db.discharge(123, "Guard123", 88))
        self.assertFalse(await self.db.credit(101, 123, "NewUsername", "shift", 300))
        self.assertEqual((await self.db.snapshot())[123].weekly, 600)
        d = (await self.db.discharged())[123]
        self.assertEqual(d.actor, 77)
        self.assertFalse(d.finished)
        await self.db.finish_discharge(123)
        self.assertTrue((await self.db.discharged())[123].finished)


class DischargeSheetTests(unittest.TestCase):
    def test_targets_exact_username_all_tabs_without_adjacent_rows(self):
        layouts = {
            title: {
                "cols": {"username": 0, "minutes": 1, "total time": 2},
                "entries": {"guard123": {"row": 7}, "guard1234": {"row": 8}},
            }
            for title in ["MF Roster", "TFD Roster", "NCO Roster"]
        }
        ranges = Sheets.discharge_ranges(layouts, "GUARD123")
        self.assertEqual(ranges, ["'MF Roster'!A7:C7", "'TFD Roster'!A7:C7", "'NCO Roster'!A7:C7"])
        self.assertEqual(Sheets.discharge_ranges(layouts, "Guard12"), [])

    def test_retries_resolve_current_row(self):
        sheet = Sheets()
        sheet.book = Mock()
        sheet.read = Mock(
            side_effect=[
                {"MF Roster": {"cols": {"username": 0}, "entries": {"guard123": {"row": 7}}}},
                {"MF Roster": {"cols": {"username": 0}, "entries": {"guard123": {"row": 9}}}},
            ]
        )
        sheet.book.batch_update.side_effect = [RuntimeError("offline"), None]
        with self.assertRaises(RuntimeError):
            sheet.delete_person_rows("Guard123")
        sheet.delete_person_rows("Guard123")
        self.assertEqual(
            sheet.book.batch_update.call_args.args[0]["requests"][0]["deleteDimension"]["range"][
                "startIndex"
            ],
            8,
        )


class INTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from quota.in_requests import Requests

        self.db = Store("sqlite+aiosqlite:///:memory:")
        async with self.db.engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        await self.db.open()
        await self.db.initialize({})
        self.requests = Requests(self.db)

    async def asyncTearDown(self):
        await self.db.engine.dispose()

    async def test_submission_duplicate_decision_and_expiry(self):
        from datetime import timedelta

        from quota.in_requests import today

        until = (today() + timedelta(days=3)).isoformat()
        r = await self.requests.create(11, 123, "Guard123", until, "Away", 999)
        with self.assertRaises(ValueError):
            await self.requests.create(11, 456, "Guard456", until, "Away", 999)
        with self.assertRaises(ValueError):
            await self.requests.create(22, 123, "Guard123", until, "Away", 999)
        self.assertTrue(await self.requests.decide(r.id, 77, True))
        self.assertFalse(await self.requests.decide(r.id, 88, False))
        self.assertEqual(await self.requests.exempt_ids(), set())
        await self.requests.update(r.id, status="accepted")
        self.assertEqual(await self.requests.exempt_ids(), {123})
        await self.requests.update(r.id, until=(today() - timedelta(days=1)).isoformat())
        self.assertEqual(await self.requests.exempt_ids(), set())

    async def test_declined_not_exempt_and_requester_identity_retained(self):
        from quota.in_requests import today

        r = await self.requests.create(11, 123, "Guard123", today().isoformat(), "Away", 999)
        self.assertTrue(await self.requests.decide(r.id, 77, False))
        saved = (await self.requests.all())[0]
        self.assertEqual((saved.discord_id, saved.reviewer, saved.status), (11, 77, "declined"))
        self.assertEqual(await self.requests.exempt_ids(), set())

    async def test_past_dates_rejected(self):
        from datetime import timedelta

        from quota.in_requests import end_date, today

        with self.assertRaises(ValueError):
            end_date((today() - timedelta(days=1)).isoformat())
        with self.assertRaises(ValueError):
            end_date("10/31/2026")


class INSheetTests(unittest.TestCase):
    def test_writes_date_only_to_exact_exempt_cells(self):
        from datetime import date

        sheet = Sheets()
        sheet.book = Mock()
        sheet.read = Mock(
            return_value={
                t: {"cols": {"username": 0, "exempt until": 8}, "entries": {"guard123": {"row": 7}}}
                for t in ("MF Roster", "TFD Roster")
            }
        )
        sheet.book.worksheet.return_value.id = 55
        sheet.set_exempt_until("GUARD123", "2026-10-31")
        requests = sheet.book.batch_update.call_args.args[0]["requests"]
        self.assertEqual(len(requests), 2)
        for req in requests:
            update = req["updateCells"]
            self.assertEqual(update["range"]["startColumnIndex"], 8)
            self.assertEqual(update["range"]["startRowIndex"], 6)
            self.assertEqual(
                update["rows"][0]["values"][0]["userEnteredValue"]["numberValue"],
                (date(2026, 10, 31) - date(1899, 12, 30)).days,
            )

    def test_missing_header_does_not_write(self):
        sheet = Sheets()
        sheet.book = Mock()
        sheet.read = Mock(
            return_value={
                t: {"cols": {"username": 0}, "entries": {"guard123": {"row": 7}}}
                for t in ("MF Roster", "TFD Roster")
            }
        )
        with self.assertRaises(ValueError):
            sheet.set_exempt_until("Guard123", "2026-10-31")
        sheet.book.batch_update.assert_not_called()


class INDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from quota.in_requests import Requests, today
        from tanos.in_requests_ui import InRequests

        self.db = Store("sqlite+aiosqlite:///:memory:")
        async with self.db.engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        await self.db.open()
        await self.db.initialize({})
        self.requests = Requests(self.db)
        self.r = await self.requests.create(11, 123, "Guard123", today().isoformat(), "Away", 999)
        self.sheet = Mock()
        self.sheet.exempt_log_targets.return_value = {"MF Roster": 1}
        self.user = SimpleNamespace(send=AsyncMock())
        self.message = SimpleNamespace(delete=AsyncMock())
        channel = Mock()
        channel.get_partial_message.return_value = self.message
        bot = Mock()

        async def empty_history(**kwargs):
            for value in []:
                yield value

        channel.history.side_effect = empty_history
        channel.guild.id = 999
        channel.send = AsyncMock(return_value=SimpleNamespace(id=501))
        bot.get_channel.return_value = channel
        bot.user.id = 88
        bot.get_cog.return_value = SimpleNamespace(db=self.db, sheets=self.sheet, guild_id=999)
        bot.get_user.return_value = self.user
        self.cog = InRequests(bot)
        self.cog.review_channel = AsyncMock(return_value=channel)
        await self.requests.update(self.r.id, message_id=101)
        self.r.message_id = 101

    async def asyncTearDown(self):
        await self.db.engine.dispose()

    async def test_sheet_failure_delays_acceptance_dm_and_delete(self):
        self.sheet.set_exempt_until.side_effect = RuntimeError("offline")
        await self.requests.decide(self.r.id, 77, True)
        self.r.status = "accepting"
        with self.assertRaises(RuntimeError):
            await self.cog.finish(self.r)
        self.assertEqual((await self.requests.all())[0].status, "accepting")
        self.user.send.assert_not_awaited()
        self.message.delete.assert_not_awaited()

    async def test_accepted_writes_then_notifies_and_cleans(self):
        await self.requests.decide(self.r.id, 77, True)
        self.r.status = "accepting"
        await self.cog.finish(self.r)
        saved = (await self.requests.all())[0]
        self.assertEqual((saved.status, saved.notified, saved.cleaned), ("accepted", 1, 1))
        self.sheet.set_exempt_until.assert_called_once_with(
            "Guard123", self.r.until, {"MF Roster": 1}
        )
        self.user.send.assert_awaited_once()
        self.message.delete.assert_awaited_once()

    async def test_decline_notifies_without_sheet_change(self):
        await self.requests.decide(self.r.id, 77, False)
        self.r.status = "declined"
        await self.cog.finish(self.r)
        self.sheet.set_exempt_until.assert_not_called()
        self.user.send.assert_awaited_once()
        self.message.delete.assert_awaited_once()

    async def test_failed_or_ambiguous_sheet_write_reuses_persisted_target_after_restart(self):
        self.sheet.exempt_log_targets.return_value = {"MF Roster": 4}
        self.sheet.set_exempt_until.side_effect = RuntimeError("response lost")
        await self.requests.decide(self.r.id, 77, True)
        self.r.status = "accepting"
        with self.assertRaises(RuntimeError):
            await self.cog.finish(self.r)
        saved = (await self.requests.all())[0]
        self.assertEqual(saved.exempt_log_targets, {"MF Roster": 4})
        self.sheet.exempt_log_targets.return_value = {"MF Roster": 5}
        self.sheet.set_exempt_until.side_effect = None
        await self.cog.finish(saved)
        self.sheet.exempt_log_targets.assert_called_once_with("Guard123")
        self.sheet.set_exempt_until.assert_called_with("Guard123", self.r.until, {"MF Roster": 4})
        self.assertEqual((await self.requests.all())[0].status, "accepted")
