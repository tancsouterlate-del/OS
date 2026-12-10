from types import SimpleNamespace as S
from unittest.mock import AsyncMock

from tanos.quota_report_ui import QuotaReportView, quota_report_pages


def test_large_report_keeps_every_member_within_discord_embed_limits():
    people = {uid: {"username": f"Guard{uid:03d}", "rank": "Guard"} for uid in range(1, 81)}
    pages = quota_report_pages(people, {}, set(), "Week of October 12–18, 2026")
    assert len(pages) == 10
    names = [field.name for page in pages for field in page.fields if field.name != "Summary"]
    assert len(names) == len(set(names)) == 80
    assert all(len(page) < 6000 and len(page.fields) <= 25 for page in pages)
    assert pages[0].author.icon_url == "attachment://security.png"


def test_summary_exemptions_and_event_shortfalls_are_preserved():
    people = {
        1: {"username": "BelowNco", "rank": "Senior Guard"},
        2: {"username": "MetGuard", "rank": "Guard"},
        3: {"username": "ExemptGuard", "rank": "Guard"},
    }
    snapshot = {
        1: S(weekly=1860, orientation=0, trainings=0, onsite=0, attempts=1),
        2: S(weekly=1800, orientation=0, trainings=0, onsite=0, attempts=0),
    }
    page = quota_report_pages(people, snapshot, {"exemptguard"}, "Week")[0]
    assert "**1** below quota" in page.fields[0].value
    assert "**1** met quota" in page.fields[0].value
    assert "**1** exempt" in page.fields[0].value
    assert len(page.fields) == 2
    assert "31 / 30 minutes" in page.fields[1].value
    assert "**Event:** 0.5/1" in page.fields[1].value
    assert "0.5 remaining" in page.fields[1].value


async def test_report_pages_are_owner_bound_and_keep_attachment_on_edit():
    pages = quota_report_pages(
        {i: {"username": f"Guard{i}", "rank": "Guard"} for i in range(10)}, {}, set(), "Week"
    )
    cog = S(authorized=AsyncMock(return_value=True))
    view = QuotaReportView(cog, 9, pages)
    source = S(user=S(id=8), response=S(send_message=AsyncMock(), edit_message=AsyncMock()))
    assert not await view.interaction_check(source)
    source.user.id = 9
    assert await view.interaction_check(source)
    assert view.previous.disabled and not view.next.disabled
    await view.next.callback(source)
    assert view.page == 1 and view.next.disabled and not view.previous.disabled
    assert "attachments" not in source.response.edit_message.call_args.kwargs
    view.stop()


def test_event_progress_shown_for_all_reported_ranks():
    people = {
        1: {"username": "Guard1", "rank": "Guard"},
        2: {"username": "Nco1", "rank": "Senior Guard"},
    }
    snapshot = {2: S(weekly=0, orientation=1, trainings=0, onsite=0, attempts=0)}
    page = quota_report_pages(people, snapshot, set(), "Week")[0]
    assert "**Time:**" in page.fields[1].value
    assert "**Event:** 0/1" in page.fields[1].value
    assert "Not required for this rank" in page.fields[1].value
    assert "**Event:** 1/1" in page.fields[2].value


def test_directorate_is_tracked_but_not_assessed_in_report():
    page = quota_report_pages(
        {
            1: {"username": "Commander1", "rank": "Commander"},
            2: {"username": "Guard1", "rank": "Guard"},
        },
        {},
        set(),
        "Week",
    )[0]
    text = str(page.to_dict())
    assert "Commander1" not in text
    assert "Guard1" in text
    assert "**1** current members" in text
