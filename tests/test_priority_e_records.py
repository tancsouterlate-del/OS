from tanos.priority_e_records import date_text, record_lines


def board(status="Approved"):
    return {
        "lists": [{"id": n, "name": n} for n in ["Approved", "Permanent", "Completed", "Appealed"]],
        "cards": [
            {
                "id": "c",
                "idList": status,
                "name": "Player | Class - D",
                "shortLink": "abcd1234",
                "desc": "**User Profile:** https://www.roblox.com/users/123/profile",
            }
        ],
        "actions": [
            {
                "type": "createCard",
                "date": "2026-01-01T12:00:00Z",
                "data": {"card": {"id": "c"}, "list": {"name": "Approved"}},
            }
        ],
    }


def test_status_dates_and_completion():
    b = board("Completed")
    b["actions"].append(
        {
            "type": "updateCard",
            "date": "2026-02-01T12:00:00Z",
            "data": {"card": {"id": "c"}, "listAfter": {"name": "Completed"}},
        }
    )
    text = record_lines(b, 123, "Player")[0]
    assert "January 01, 2026, completed February 01, 2026" in text
    assert "https://trello.com/c/abcd1234" in text
    assert "Appealed" not in text


def test_appeal_and_unknown_dates():
    b = board("Appealed")
    b["actions"] = []
    assert "Appealed date unavailable" in record_lines(b, 123, "player")[0]
    assert date_text(None) == "date unavailable"


def test_no_match_and_bad_board():
    assert record_lines(board(), 456, "Other") == []
    assert record_lines(None, 123, "Player") is None


def test_copy_profile_does_not_attach_wrong_record():
    b = board()
    b["cards"][0]["name"] = "SomebodyElse | Class - D"
    assert record_lines(b, 123, "Player") == []
    b["cards"][0]["desc"] += "\n**Broken Laws:** Player"
    assert record_lines(b, 123, "Player") == []
