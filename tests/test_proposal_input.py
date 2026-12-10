import pytest

from tanos.config import AREA_ROLES
from tanos.policy import ADMINISTRATOR, OVERWATCH, REPRESENTATIVE
from tanos.proposal_input import attachment_links, department_choices, normalize_type


def test_department_routing_overwatch_and_single_department():
    assert department_choices({OVERWATCH, AREA_ROLES["security"]}) == ["security"]
    assert department_choices({OVERWATCH}) == ["class_x"]
    assert department_choices({REPRESENTATIVE}) == []
    assert department_choices({AREA_ROLES["security"]}) == []


def test_multiple_departments_and_administrator():
    roles = {REPRESENTATIVE, AREA_ROLES["security"], AREA_ROLES["research"]}
    assert set(department_choices(roles)) == {"security", "research"}
    assert "class_x" in department_choices({ADMINISTRATOR, AREA_ROLES["security"]})
    assert len(department_choices({ADMINISTRATOR})) == 7


@pytest.mark.parametrize("value", ["", "   ", "<@123>", "1Motion", "a" * 33])
def test_invalid_types(value):
    with pytest.raises(ValueError):
        normalize_type(value)


def test_explicit_type_normalized_and_links_deduplicated():
    assert normalize_type("Policy Change") == "policy-change"
    assert attachment_links("https://example.com/a\nhttps://example.com/a") == [
        "https://example.com/a"
    ]


@pytest.mark.parametrize(
    "links",
    [
        "http://example.com",
        "https://u:p@example.com",
        "javascript:alert(1)",
        "https://example.com/a b",
        "\n".join(f"https://example.com/{n}" for n in range(6)),
    ],
)
def test_unsafe_links(links):
    with pytest.raises(ValueError):
        attachment_links(links)
