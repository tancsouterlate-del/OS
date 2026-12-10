import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from quota.exile import ExileError, Exiler, ExileUncertain
from tanos.quota_ui import Quotas


class ExileTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_cookie(self):
        with patch.dict("os.environ", {}, clear=True), self.assertRaises(ExileError):
            Exiler(None).cookie()

    async def test_already_absent_no_delete(self):
        http = Mock()
        exiler = Exiler(http)
        exiler.group_rank = AsyncMock(return_value=0)
        await exiler.exile(123)
        http.delete.assert_not_called()

    def cog(self):
        cog = object.__new__(Quotas)
        cog.db = SimpleNamespace(set_exile_state=AsyncMock(), finish_discharge=AsyncMock())
        cog.sheets = SimpleNamespace(delete_person_rows=Mock())
        cog.exiler = SimpleNamespace(
            preflight=AsyncMock(), exile=AsyncMock(), group_rank=AsyncMock(return_value=3)
        )
        return cog

    def record(self, **changes):
        return SimpleNamespace(
            **dict(
                {
                    "finished": 0,
                    "requires_exile": 1,
                    "exile_state": "pending",
                    "username": "Example",
                },
                **changes,
            )
        )

    async def test_exile_before_rows(self):
        cog = self.cog()
        await cog.complete_discharge(123, self.record())
        cog.exiler.exile.assert_awaited_once_with(123)
        cog.sheets.delete_person_rows.assert_called_once_with("Example")
        cog.db.set_exile_state.assert_any_await(123, "confirmed")

    async def test_uncertain_preserves_rows(self):
        cog = self.cog()
        cog.exiler.exile.side_effect = ExileUncertain("uncertain")
        with self.assertRaises(ExileUncertain):
            await cog.complete_discharge(123, self.record())
        cog.sheets.delete_person_rows.assert_not_called()
        cog.db.set_exile_state.assert_any_await(123, "uncertain")

    async def test_restart_checks_without_repeating_exile(self):
        cog = self.cog()
        with self.assertRaises(ExileUncertain):
            await cog.complete_discharge(123, self.record(exile_state="sending"))
        cog.exiler.exile.assert_not_awaited()
        cog.sheets.delete_person_rows.assert_not_called()
        cog.exiler.group_rank.return_value = 0
        await cog.complete_discharge(123, self.record(exile_state="uncertain"))
        cog.sheets.delete_person_rows.assert_called_once()

    async def test_historical_discharge_never_exiles(self):
        cog = self.cog()
        await cog.complete_discharge(123, self.record(requires_exile=0))
        cog.exiler.exile.assert_not_awaited()
        cog.sheets.delete_person_rows.assert_called_once()


class Reply:
    def __init__(self, status, data=None, headers=None):
        self.status, self.data, self.headers = status, data, headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def json(self):
        return self.data


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_csrf_retry_scoped_cookie_and_verified_absence(self):
        http = Mock()
        http.delete.side_effect = [Reply(403, headers={"x-csrf-token": "csrf"}), Reply(200)]
        exiler = Exiler(http)
        exiler.preflight = AsyncMock(return_value=True)
        exiler.group_rank = AsyncMock(return_value=0)
        with patch.dict("os.environ", {"ROBLOX_SESSION_COOKIE": "private-test-value"}):
            await exiler.exile(123)
        self.assertEqual(http.delete.call_count, 2)
        for call in http.delete.call_args_list:
            self.assertEqual(call.args[0], "https://groups.roblox.com/v1/groups/33089530/users/123")
            self.assertFalse(call.kwargs["allow_redirects"])
        self.assertEqual(http.delete.call_args.kwargs["headers"]["x-csrf-token"], "csrf")
        exiler.group_rank.assert_awaited_once_with(123)

    async def test_rejected_exile_does_not_retry_without_csrf(self):
        http = Mock()
        http.delete.return_value = Reply(403)
        exiler = Exiler(http)
        exiler.preflight = AsyncMock(return_value=True)
        exiler.cookie = Mock(return_value="private-test-value")
        with self.assertRaises(ExileError):
            await exiler.exile(123)
        self.assertEqual(http.delete.call_count, 1)

    async def test_self_and_equal_rank_protected(self):
        http = Mock()
        http.get.return_value = Reply(200, {"id": 456})
        exiler = Exiler(http)
        exiler.cookie = Mock(return_value="private-test-value")
        exiler.group_rank = AsyncMock(return_value=3)
        with self.assertRaises(ExileError):
            await exiler.preflight(456)
        with self.assertRaises(ExileError):
            await exiler.preflight(123)
        http.delete.assert_not_called()
