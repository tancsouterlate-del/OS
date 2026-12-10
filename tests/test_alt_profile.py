from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from test_alt_risk import NOW

from tanos.alt_profile import collectibles, groups
from tanos.alt_risk import alt_risk_card


async def test_group_percentage_uses_actual_lowest_role(monkeypatch):
    fetch = AsyncMock(
        side_effect=[
            {
                "data": [
                    {"group": {"id": 1}, "role": {"id": 9, "rank": 10}},
                    {"group": {"id": 2}, "role": {"id": 8, "rank": 20}},
                ]
            },
            {"roles": [{"id": 9, "rank": 10}, {"id": 10, "rank": 30}]},
            {"roles": [{"id": 7, "rank": 10}, {"id": 8, "rank": 20}]},
        ]
    )
    monkeypatch.setattr("tanos.alt_profile.public_json", fetch)
    assert await groups(None, 123) == {"count": 2, "base_percent": 50.0}


async def test_partial_group_roles_do_not_invent_percentage(monkeypatch):
    monkeypatch.setattr(
        "tanos.alt_profile.public_json",
        AsyncMock(side_effect=[{"data": [{"group": {"id": 1}}]}, None]),
    )
    assert await groups(None, 123) == {"count": 1, "base_percent": None}


async def test_collectibles_pages_and_private_inventory(monkeypatch):
    fetch = AsyncMock(
        side_effect=[
            {"data": [{"recentAveragePrice": 100}], "nextPageCursor": "next"},
            {"data": [{"recentAveragePrice": 200}], "nextPageCursor": None},
            None,
        ]
    )
    monkeypatch.setattr("tanos.alt_profile.public_json", fetch)
    assert await collectibles(None, 123) == 300
    assert await collectibles(None, 123) is None


async def test_unknown_asset_price_does_not_become_zero(monkeypatch):
    monkeypatch.setattr(
        "tanos.alt_profile.public_json",
        AsyncMock(return_value={"data": [{"recentAveragePrice": None}]}),
    )
    assert await collectibles(None, 123) is None


def test_optional_signals_are_small_and_unknowns_neutral():
    member = SimpleNamespace(created_at=NOW - timedelta(days=365), joined_at=NOW)
    outline = {"profile": {"created": (NOW - timedelta(days=20)).isoformat()}}

    def score():
        return alt_risk_card(member, outline, 0, False, now=NOW).fields[0].value

    assert "9/100" in score()
    outline.update(groups={"count": 10, "base_percent": 90}, collectible_rap=1000)
    assert "14/100" in score()
    outline["collectible_rap"] = None
    assert "19/100" in score()
