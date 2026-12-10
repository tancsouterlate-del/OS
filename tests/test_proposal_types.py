import pytest

from tanos.proposal_types import TYPES, community_publishable, typed_title


@pytest.mark.parametrize(
    "type_key,prefix", [("secret", "[S]"), ("private", "[P]"), ("recommendation", "[R]")]
)
def test_prefix_added_once(type_key, prefix):
    assert typed_title("Title", type_key) == f"{prefix} Title"
    assert typed_title(f"{prefix} Title", type_key) == f"{prefix} Title"


def test_restricted_types_cannot_be_community_published():
    assert not community_publishable("private")
    assert not community_publishable("secret")
    assert not community_publishable("unknown")
    assert all(community_publishable(key) for key in TYPES if key not in {"private", "secret"})


def test_prefix_length_and_mismatch():
    with pytest.raises(ValueError):
        typed_title("x" * 197, "secret")
    with pytest.raises(ValueError):
        typed_title("[S] Secret", "motion")
