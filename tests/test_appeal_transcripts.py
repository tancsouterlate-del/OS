import io
import json
import os
import uuid
import zipfile
from datetime import UTC, datetime
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.appeal_transcripts import archives_for, capture_ticket
from tanos.appeals import AppealStore
from tanos.appeals_ui import Appeals, TicketReviewView
from tanos.models import PrimaryBase


@pytest.fixture
async def store():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(PrimaryBase.metadata.create_all)
    yield AppealStore(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


def sample_row():
    return S(
        id=uuid.uuid4(), kind="game", state="approved", reviewer_id=2, decision_reason="Approved"
    )


def test_zip_transcript_escapes_html_and_preserves_text_and_attachments():
    record = {
        "id": "1",
        "content": "<script>alert(1)</script>",
        "display_name": "<b>name</b>",
        "created_at": "2026-11-02",
        "embeds": [],
        "attachments": [{"filename": "photo.png", "file": "assets/photo.png"}],
    }
    result = archives_for(
        sample_row(), "ticket", [record], [("assets/photo.png", b"image bytes")], 100000
    )
    with zipfile.ZipFile(io.BytesIO(result[0][1])) as archive:
        rendered = archive.read("transcript.html").decode()
        assert "<script>" not in rendered and "&lt;script&gt;" in rendered
        assert archive.read("assets/photo.png") == b"image bytes"
        assert (
            json.loads(archive.read("transcript.json"))["messages"][0]["content"]
            == record["content"]
        )


def test_exports_split_to_upload_limit_and_oversize_blocks_cleanup():
    row = sample_row()
    assets = [(f"assets/{i}.bin", os.urandom(700)) for i in range(3)]
    files = archives_for(row, "ticket", [], assets, 1800)
    assert len(files) > 1 and all(len(body) <= 1800 for _, body in files)
    with pytest.raises(ValueError, match="retained"):
        archives_for(row, "ticket", [], [("huge.bin", os.urandom(5000))], 1800)


async def test_capture_includes_chat_and_downloaded_attachment():
    attachment = S(id=4, filename="../../photo.png", size=3, read=AsyncMock(return_value=b"abc"))
    message = S(
        id=10,
        author=S(id=1, display_name="User"),
        created_at=datetime(2026, 11, 2, tzinfo=UTC),
        edited_at=None,
        content="Hello",
        embeds=[],
        attachments=[attachment],
        reference=None,
    )

    async def history(**kwargs):
        yield message

    cutoff, files = await capture_ticket(S(name="ticket", history=history), sample_row(), 100000)
    assert cutoff == 10
    with zipfile.ZipFile(io.BytesIO(files[0][1])) as archive:
        assert all(not n.startswith("../") for n in archive.namelist())
        data = json.loads(archive.read("transcript.json"))
        path = data["messages"][0]["attachments"][0]["file"]
        assert archive.read(path) == b"abc"
    attachment.read.assert_awaited_once()


async def test_ticket_review_requires_matching_review_channel_access(store):
    row = await store.submit(1, "game", {}, 100)
    await store.patch(
        row.id, receipts={"ticket_channel_id": 200, "ticket_controls_message_id": 201}
    )
    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.config = {"enabled": True, "guild_id": 10}
    staff = S(id=2, bot=False)
    source = S(
        guild_id=10,
        guild=S(fetch_member=AsyncMock(return_value=staff)),
        user=staff,
        channel_id=200,
        message=S(id=201),
    )
    review = S(id=100, permissions_for=lambda _: S(view_channel=True))
    controller.channel = AsyncMock(return_value=review)
    assert (await controller.authorize(source, row.id, ticket=True)).id == row.id
    review.permissions_for = lambda _: S(view_channel=False)
    with pytest.raises(ValueError, match="access"):
        await controller.authorize(source, row.id, ticket=True)
    view = TicketReviewView(controller, row.id)
    assert view.is_persistent() and [b.label for b in view.children] == ["Approve", "Deny"]


async def test_failed_transcript_leaves_ticket_and_review_untouched(store):
    row = await store.submit(1, "game", {}, 100)
    await store.patch(row.id, review_message_id=101, receipts={"ticket_channel_id": 200})
    await store.decide(row.id, 2, True, "Approved")
    review = S(fetch_message=AsyncMock())
    storage = S(send=AsyncMock())
    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.channel = AsyncMock(side_effect=[review, storage])
    controller.save_transcript = AsyncMock(side_effect=RuntimeError("upload failed"))
    with pytest.raises(RuntimeError):
        await controller.reconcile(row.id)
    review.fetch_message.assert_not_awaited()
    storage.send.assert_not_awaited()
    assert not (await store.get(row.id)).delivered


async def test_confirmed_transcript_precedes_ticket_and_review_deletion(store):
    row = await store.submit(1, "game", {}, 100)
    await store.patch(
        row.id,
        review_message_id=101,
        receipts={
            "ticket_channel_id": 200,
            "transcript_cutoff": 10,
            "stored_message_id": 600,
            "notification": "sent",
        },
    )
    await store.decide(row.id, 2, True, "Approved")
    events = []

    async def history(**kwargs):
        yield S(id=10)

    async def delete_ticket(**kwargs):
        events.append("ticket deleted")

    async def delete_review():
        events.append("review deleted")

    ticket = S(history=history, delete=AsyncMock(side_effect=delete_ticket))
    review = S(fetch_message=AsyncMock(return_value=S(delete=AsyncMock(side_effect=delete_review))))
    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.channel = AsyncMock(side_effect=[review, S()])

    async def archive(*args):
        events.append("transcript confirmed")
        return ticket

    controller.save_transcript = AsyncMock(side_effect=archive)
    await controller.reconcile(row.id)
    assert events == ["transcript confirmed", "ticket deleted", "review deleted"]
    assert (await store.get(row.id)).delivered


async def test_new_message_after_archive_blocks_deletion(store):
    row = await store.submit(1, "game", {}, 100)
    await store.patch(
        row.id,
        review_message_id=101,
        receipts={"ticket_channel_id": 200, "transcript_cutoff": 10, "stored_message_id": 600},
    )
    await store.decide(row.id, 2, True, "Approved")

    async def history(**kwargs):
        yield S(id=11)

    ticket = S(history=history, delete=AsyncMock())
    review = S(fetch_message=AsyncMock())
    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.channel = AsyncMock(side_effect=[review, S()])
    controller.save_transcript = AsyncMock(return_value=ticket)
    with pytest.raises(ValueError, match="New ticket messages"):
        await controller.reconcile(row.id)
    ticket.delete.assert_not_awaited()
    review.fetch_message.assert_not_awaited()


async def test_existing_ticket_gets_persistent_controls(store):
    row = await store.submit(1, "game", {}, 100)
    await store.patch(row.id, receipts={"ticket_channel_id": 200})
    row = await store.get(row.id)
    message = S(id=201, edit=AsyncMock())
    ticket = S(topic=f"TanOS appeal {row.id}")
    controller = Appeals(S(databases=S(primary_sessions=store.sessions), add_view=Mock()))
    controller.channel = AsyncMock(return_value=ticket)
    controller.existing_message = AsyncMock(return_value=message)
    await controller.ensure_ticket_controls(row)
    assert isinstance(message.edit.call_args.kwargs["view"], TicketReviewView)
    assert (await store.get(row.id)).receipts["ticket_controls_message_id"] == 201


async def test_stored_archive_is_verified_and_reused_on_retry(store, monkeypatch):
    row = await store.submit(1, "game", {}, 100)
    await store.patch(
        row.id,
        receipts={
            "ticket_channel_id": 200,
            "transcript_complete": True,
            "transcript_cutoff": 10,
            "transcript_parts": {"1": 900},
        },
    )
    row = await store.get(row.id)

    async def history(**kwargs):
        yield S(id=10)

    ticket = S(topic=f"TanOS appeal {row.id}", overwrites={}, edit=AsyncMock(), history=history)
    storage = S(fetch_message=AsyncMock(return_value=S(author=S(id=9), attachments=[S()])))
    controller = Appeals(S(databases=S(primary_sessions=store.sessions), user=S(id=9)))
    controller.channel = AsyncMock(return_value=ticket)
    capture = AsyncMock(side_effect=AssertionError("Must not export twice"))
    monkeypatch.setattr("tanos.appeals_ui.capture_ticket", capture)
    assert await controller.save_transcript(row, storage) is ticket
    capture.assert_not_awaited()


async def test_upload_records_all_transcript_receipts_and_freezes_chat(store, monkeypatch):
    import discord

    row = await store.submit(1, "game", {}, 100)
    await store.patch(row.id, receipts={"ticket_channel_id": 200})
    await store.decide(row.id, 2, True, "Approved")
    row = await store.get(row.id)
    role = Mock()
    role.id = 1

    async def history(**kwargs):
        yield S(id=10)

    ticket = S(
        topic=f"TanOS appeal {row.id}",
        overwrites={role: discord.PermissionOverwrite(send_messages=True)},
        edit=AsyncMock(),
        history=history,
    )
    upload = S(id=900, author=S(id=9), attachments=[S(filename="transcript.zip")])
    storage = S(id=300, guild=S(id=10, filesize_limit=100000), send=AsyncMock(return_value=upload))
    controller = Appeals(S(databases=S(primary_sessions=store.sessions), user=S(id=9)))
    controller.channel = AsyncMock(return_value=ticket)
    controller.transcript_part = AsyncMock(return_value=None)
    monkeypatch.setattr(
        "tanos.appeals_ui.capture_ticket",
        AsyncMock(return_value=(10, [("transcript.zip", b"archive")])),
    )
    assert await controller.save_transcript(row, storage) is ticket
    receipt = (await store.get(row.id)).receipts
    assert receipt["transcript_complete"] and receipt["transcript_parts"] == {"1": 900}
    assert receipt["transcript_storage_channel_id"] == 300
    assert ticket.edit.call_args.kwargs["overwrites"][role].send_messages is False
    assert storage.send.call_args.kwargs["file"].filename == "transcript.zip"
    storage.send.call_args.kwargs["file"].close()


async def test_already_decided_legacy_tickets_are_queued_for_transcript_cleanup(store):
    row = await store.submit(1, "game", {}, 100)
    await store.decide(row.id, 2, False, "Denied")
    await store.patch(row.id, receipts={"ticket_channel_id": 200}, delivered=True)
    assert [r.id for r in await store.work()] == [row.id]
    await store.patch(row.id, receipts={"ticket_deleted": True})
    assert await store.work() == []


async def test_missing_ticket_is_only_accepted_with_verified_archive(store):
    import discord

    row = await store.submit(1, "game", {}, 100)
    await store.patch(row.id, receipts={"ticket_channel_id": 200})
    row = await store.get(row.id)
    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.channel = AsyncMock(
        side_effect=discord.NotFound(S(status=404, reason="Not Found"), "Gone")
    )
    controller.verify_archives = AsyncMock(return_value=False)
    with pytest.raises(ValueError, match="before transcript confirmation"):
        await controller.save_transcript(row, S())
    controller.verify_archives.return_value = True
    assert await controller.save_transcript(row, S()) is None
    assert (await store.get(row.id)).receipts["ticket_deleted"] is True


async def test_cleanup_query_does_not_cast_discord_snowflakes_to_32_bit_integer():
    from sqlalchemy.dialects import postgresql

    session = S(scalars=AsyncMock(return_value=S(all=list)))

    class Sessions:
        def __call__(self):
            return self

        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            pass

    await AppealStore(Sessions()).work()
    statement = session.scalars.call_args.args[0]
    assert "AS INTEGER" not in str(statement.compile(dialect=postgresql.dialect()))


def test_game_and_discord_use_separate_logs_and_resume_in_original_channel():
    controller = Appeals(S(databases=S(primary_sessions=None)))
    assert controller.storage_id(S(kind="game", receipts={})) == 1513871860725579926
    assert controller.storage_id(S(kind="discord", receipts={})) == 1513864922768080988
    assert (
        controller.storage_id(S(kind="game", receipts={"stored_message_id": 999}))
        == 1513864922768080988
    )
    assert (
        controller.storage_id(S(kind="game", receipts={"decision_storage_channel_id": 123})) == 123
    )
