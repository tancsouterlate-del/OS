from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from tanos.alt_risk import alt_risk_card, assess_alt

NOW = datetime(2026, 11, 1, tzinfo=UTC)


def assess(roblox=824, discord=2231, tenure=104, messages=1, complete=True, **extra):
    member = SimpleNamespace(
        created_at=NOW - timedelta(days=discord), joined_at=NOW - timedelta(days=tenure)
    )
    outline = {
        "profile": {"created": (NOW - timedelta(days=roblox)).isoformat()},
        "friends": 61,
        "followers": 69,
        "following": 6,
        "groups": {"count": 61, "base_percent": 52},
        "collectible_rap": 716,
        "badges": "50",
    }
    outline.update(extra)
    return assess_alt(member, outline, messages, complete, now=NOW)


def test_old_quiet_account_regression():
    result = assess()
    assert result["score"] == 35
    assert result["level"] == "Moderate"
    assert any("104 days" in s and "+35" in s for s in result["signals"])


def test_incomplete_history_does_not_invent_inactivity():
    assert assess(complete=False)["score"] == 0
    assert "Reliable server activity" in assess(complete=False)["missing"]


def test_sparse_groups_and_social_apply_to_old_accounts():
    assert (
        assess(
            messages=500,
            friends=0,
            followers=0,
            following=0,
            groups={"count": 1, "base_percent": None},
        )["score"]
        == 25
    )


def test_base_rank_large_sample_and_small_sample():
    assert assess(messages=500, groups={"count": 10, "base_percent": 95})["score"] == 10
    assert assess(messages=500, groups={"count": 1, "base_percent": 100})["score"] == 10


def test_unavailable_evidence_does_not_add_points():
    result = assess(
        messages=500, friends=None, followers=None, groups=None, collectible_rap=None, badges=None
    )
    assert result["score"] == 0
    assert result["level"] == "Inconclusive"


def test_spending_and_badges_cannot_erase_inactivity():
    assert assess(collectible_rap=100000, badges="1000")["score"] == 25


def test_established_active_member_has_low_observed_signals():
    assert assess(messages=500)["score"] == 0
    assert assess(messages=500)["level"] == "Low observed signals"


def test_young_correlated_accounts_and_score_bounds():
    result = assess(
        roblox=3,
        discord=4,
        tenure=1,
        friends=0,
        followers=0,
        following=0,
        groups={"count": 1, "base_percent": None},
    )
    assert result["score"] == 55
    assert 0 <= result["score"] <= 100


def test_missing_or_future_age_gives_inconclusive_and_renders():
    member = SimpleNamespace(created_at=NOW, joined_at=NOW)
    result = assess_alt(member, {}, 0, False, now=NOW)
    assert result["level"] == "Inconclusive"
    assert assess(roblox=-1)["level"] == "Inconclusive"
    card = alt_risk_card(member, {}, 0, False, now=NOW)
    assert "Inconclusive" in card.fields[0].value
    assert all(len(field.value) <= 1024 for field in card.fields)
    assert "not a probability" in card.fields[-1].value
