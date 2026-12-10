from types import SimpleNamespace as S
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.models import PrimaryBase, PromotionApplication
from tanos.promotion_forms import ApplicationDraft, PriorityView
from tanos.promotions import PromotionController


def interaction(user=9, guild=1084917060125069412, channel=99):
    return S(
        user=S(id=user, bot=False, send=AsyncMock()), guild_id=guild, channel_id=channel,
        guild=S(fetch_member=AsyncMock()),
        response=S(send_message=AsyncMock(), defer=AsyncMock()),
        followup=S(send=AsyncMock()),
    )


@pytest.fixture
async def setup():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(PrimaryBase.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    bot = S(databases=S(primary_sessions=sessions), add_view=Mock())
    controller = PromotionController(bot)
    controller.config["applications"] = {
        name: app for name, app in controller.config["applications"].items()
        if not app.get("department")
    }
    controller.config["enabled"] = True
    controller.bloxlink = S(lookup=AsyncMock(return_value=100))
    controller.groups = S(rank=AsyncMock(return_value=3))
    yield controller, sessions
    await controller.close()
    await engine.dispose()


async def test_choice_acknowledges_and_moves_questionnaire_to_dm(setup):
    controller, _ = setup
    source = interaction()
    controller.bot.get_user = Mock(return_value=None)
    controller.bot.fetch_user = AsyncMock(return_value=S(create_dm=AsyncMock()))
    user = await controller.bot.fetch_user()
    controller.bot.fetch_user.return_value = user
    chooser = PriorityView(controller, source, ["Priority C"])
    chooser.children[0]._values = ["Priority C"]
    await chooser.choose(source)
    assert source.response.defer.await_count == 1
    assert source.followup.send.call_args.args[0] == "I sent you a DM to complete your application."
    assert user.create_dm.await_count == 0
    assert controller.drafts[9].task is not None
    task = controller.drafts[9].task
    controller.drafts[9].end()
    await __import__("asyncio").gather(task, return_exceptions=True)


async def test_dm_answers_store_once_and_confirmation(setup):
    controller, sessions = setup
    source = interaction()
    dm = S(send=AsyncMock())
    user = S(dm_channel=dm, create_dm=AsyncMock(return_value=dm))
    guild = S(fetch_member=AsyncMock())
    controller.bot.get_user = Mock(return_value=user)
    controller.bot.get_guild = Mock(return_value=guild)
    controller.bot.wait_for = AsyncMock(side_effect=[S(content=f"answer {i}", author=S(id=9), guild=None) for i in range(6)])
    draft = ApplicationDraft(controller, source, "Priority C")
    draft.roblox_id = 100
    controller.drafts[9] = draft
    await draft.collect()
    async with sessions() as session:
        rows = (await session.scalars(select(PromotionApplication))).all()
    assert len(rows) == 1
    assert len(rows[0].snapshot["answers"]) == 6
    assert rows[0].snapshot["originating_guild_id"] == source.guild_id
    assert rows[0].snapshot["originating_channel_id"] == source.channel_id
    assert "submitted successfully" in dm.send.call_args.args[0]
    assert 9 not in controller.drafts


async def test_selection_dm_failure_clears_draft(setup):
    controller, _ = setup
    source = interaction()
    source.user.send.side_effect = __import__("discord").Forbidden(Mock(status=403, reason="DMs off"), "forbidden")
    chooser = PriorityView(controller, source, ["Priority C"])
    chooser.children[0]._values = ["Priority C"]
    await chooser.choose(source)
    assert not controller.drafts
    assert "couldn't DM" in source.followup.send.call_args.args[0]
