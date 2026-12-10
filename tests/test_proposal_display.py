from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from tanos.config import load_areas
from tanos.proposal_display import proposal_embed, proposal_logo_files


def test_proposal_branding():
    proposal = SimpleNamespace(
        title="Title",
        body="Body",
        author_id=1,
        area="security",
        motion_number=7,
        proposal_type="motion",
        attachment_links=[],
        created_at=datetime(2026, 10, 10, tzinfo=UTC),
    )
    embed = proposal_embed(
        proposal,
        {
            "corporation_logo_url": "https://example.com/monarch.png",
            "department_logo_urls": {"security": "https://example.com/security.png"},
        },
    )
    assert embed.author.name == "MOTION-0007"
    assert embed.author.icon_url == "https://example.com/monarch.png"
    assert embed.footer.icon_url == "https://example.com/security.png"
    assert "Security Corps • Monarch Corporation" in embed.footer.text
    assert "Board of Advisors" not in embed.footer.text


def test_missing_logos_do_not_use_user_or_server_avatar():
    proposal = SimpleNamespace(
        title="T" * 200,
        body="B" * 4000,
        author_id=1,
        area="security",
        motion_number=10000,
        proposal_type="motion",
        attachment_links=[],
        created_at=datetime(2026, 10, 10),
    )
    embed = proposal_embed(proposal, {})
    assert embed.author.name == "MOTION-10000"
    assert not embed.author.icon_url
    assert not embed.footer.icon_url
    assert len(embed) < 6000


def test_local_logos_attach_and_class_x_reuses_monarch():
    branding = load_areas("config/areas.json")["branding"]
    files = proposal_logo_files(branding, "security")
    try:
        assert [f.filename for f in files] == ["monarch.png", "security.png"]
    finally:
        for file in files:
            file.close()
    files = proposal_logo_files(branding, "class_x")
    try:
        assert [f.filename for f in files] == ["monarch.png"]
    finally:
        for file in files:
            file.close()


def test_logo_path_cannot_escape_asset_folder():
    with pytest.raises(ValueError):
        proposal_logo_files({"corporation_logo_file": "../../.env"}, "security")


@pytest.mark.parametrize("status", ["passed", "failed", "vetoed"])
def test_vote_presentation_and_storage_colour(status):
    from tanos.proposal_display import stored_proposal_embed

    proposal = SimpleNamespace(
        title="Title",
        body="Body",
        author_id=1,
        area="security",
        motion_number=1,
        proposal_type="motion",
        attachment_links=[],
        created_at=datetime(2026, 10, 10, tzinfo=UTC),
        status=status,
    )
    active = proposal_embed(proposal, {}, approve_count=17, reject_count=0)
    assert (
        active.fields[0].value
        == "<:yes:1558582282279846039> 17 Approve | <:no:1558582302118903888> 0 Reject"
    )
    published = proposal_embed(proposal, {}, approve_count=17, reject_count=0, published=True)
    assert published.fields[0].value == "17 ✓ | 0 ✗"
    assert published.colour.value == 0xF08080
    assert not any(field.name == "RESULT" for field in published.fields)
    stored = stored_proposal_embed(proposal, {}, approve_count=17, reject_count=0)
    assert stored.fields[0].value == active.fields[0].value
    assert stored.colour.value == (0x57F287 if status == "passed" else 0xED4245)


@pytest.mark.parametrize(
    "origin",
    ["security", "research", "intelligence", "logistics", "human_services", "directive", "class_x"],
)
def test_publication_uses_original_department_colour(origin):
    from tanos.proposal_display import DEPARTMENT_COLOURS

    proposal = SimpleNamespace(
        title="Title",
        body="Body",
        author_id=1,
        area="main_boa",
        origin_area=origin,
        motion_number=1,
        proposal_type="motion",
        attachment_links=[],
        created_at=datetime(2026, 10, 10, tzinfo=UTC),
    )
    assert proposal_embed(proposal, {}, published=True).colour.value == DEPARTMENT_COLOURS[origin]
    assert proposal_embed(proposal, {}).colour.value == 0x57F287
