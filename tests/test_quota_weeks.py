import pytest

from quota.weeks import week_label


@pytest.mark.parametrize(
    "started,expected",
    [
        ("2026-10-14T12:00:00+00:00", "Week of October 12\u201318, 2026"),
        ("2026-10-19T03:00:00+00:00", "Week of October 12\u201318, 2026"),
        ("2026-10-19T06:00:00+00:00", "Week of October 19\u201325, 2026"),
        ("2026-11-01T12:00:00+00:00", "Week of October 26\u2013November 1, 2026"),
        ("2027-01-01T12:00:00+00:00", "Week of December 28, 2026\u2013January 3, 2027"),
        ("2026-03-08T09:00:00+00:00", "Week of March 2\u20138, 2026"),
    ],
)
def test_chicago_calendar_week_labels(started, expected):
    assert week_label(started) == expected
