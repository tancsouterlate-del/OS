from types import SimpleNamespace as S
from unittest.mock import AsyncMock

from tanos.in_requests_ui import DUTY_CHANNEL_ID, InRequests, request_embed


def test_clean_request_card():
    embed = request_embed(S(discord_id=123, until="2026-12-23", reason="Away"))
    assert not embed.title and not embed.description and not embed.footer.text
    assert [(x.name, x.value) for x in embed.fields] == [
        ("Requester:", "<@123>"),
        ("Exempt through:", "2026-12-23"),
        ("Reason:", "Away"),
    ]


class History:
    def __init__(self, messages):
        self.messages = messages

    def __aiter__(self):
        async def items():
            for message in self.messages:
                yield message

        return items()


async def test_decisions_send_duty_log_once():
    for status in ["accepted", "declined"]:
        updates = AsyncMock()
        channel = S(
            guild=S(id=9), send=AsyncMock(return_value=S(id=77)), history=lambda **kw: History([])
        )
        quotas = S(guild_id=9, db=None)
        bot = S(
            user=S(id=88),
            get_cog=lambda name, quotas=quotas: quotas,
            get_channel=lambda cid, channel=channel: channel,
        )
        cog = InRequests(bot)
        item = S(
            id="12345678-1234-1234-1234-123456789abc",
            status=status,
            reviewer=42,
            duty_message_id=0,
            notified=1,
            cleaned=1,
            created="2026-10-16T00:00:00+00:00",
        )
        from unittest.mock import patch

        with patch("tanos.in_requests_ui.Requests", return_value=S(update=updates)):
            await cog.finish(item)
            await cog.finish(item)
        channel.send.assert_awaited_once()
        assert channel.send.call_args.args[0] == "<@42> has processed an **Inactivity Request**."
        assert item.duty_message_id == 77
        assert DUTY_CHANNEL_ID == 1560841539473899630
