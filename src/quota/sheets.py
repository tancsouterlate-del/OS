import json
import os
import re
from decimal import Decimal

import gspread
from gspread.utils import rowcol_to_a1

SHEET_ID = "1a8DnWZaU60umWEAnqLoo5LYgaxWTSfynfu-L2HMrHtU"
TIME_TABS = ("MF Roster", "TFD Roster")
NCO_TAB = "NCO Roster"


def number(value):
    if value in ("", None):
        return Decimal(0)
    text = str(value)
    # Some existing roster totals use non-breaking spaces as thousands separators.
    if re.fullmatch(r"\d{1,3}(?:[\u00a0\u202f]\d{3})+(?:\.\d+)?", text):
        text = text.replace("\u00a0", "").replace("\u202f", "")
    n = Decimal(text)
    if not n.is_finite() or n < 0:
        raise ValueError("Roster counts must be nonnegative numbers")
    return n


def calculated_formula(value):
    text = str(value)
    return text.startswith("=") and not re.fullmatch(r"=\s*\+?(?:\d+(?:\.\d*)?|\.\d+)\s*", text)


class Sheets:
    def connect(self):
        scopes = ["https://www.googleapis.com/auth/spreadsheets"]
        if os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON"):
            gc = gspread.service_account_from_dict(
                json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]), scopes=scopes
            )
        else:
            path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
            if not path:
                raise ValueError(
                    "Set GOOGLE_APPLICATION_CREDENTIALS or GOOGLE_SERVICE_ACCOUNT_JSON"
                )
            gc = gspread.service_account(filename=path, scopes=scopes)
        self.book = gc.open_by_key(os.getenv("QUOTA_SHEET_ID", SHEET_ID))

    def read(self):
        layouts = {}
        for title in (*TIME_TABS, NCO_TAB):
            worksheet = self.book.worksheet(title)
            values = worksheet.get_all_values(value_render_option="UNFORMATTED_VALUE")
            formulas = worksheet.get_all_values(value_render_option="FORMULA")
            required = (
                {"username", "minutes", "total time"}
                if title in TIME_TABS
                else {
                    "rank",
                    "username",
                    "exempt",
                    "orientation",
                    "trainings",
                    "on-site events",
                    "attempted events",
                    "total",
                }
            )
            header = None
            for r, cells in enumerate(values):
                cols = {str(v).strip().lower(): c for c, v in enumerate(cells) if v != ""}
                if required <= cols.keys():
                    header = r
                    break
            if header is None:
                raise ValueError(f"Could not find required headers in {title}")
            entries = {}
            for r in range(header + 1, len(values)):
                row = values[r]

                def get(key, cols=cols, row=row):
                    c = cols[key]
                    return row[c] if c < len(row) else ""

                name = str(get("username")).strip()
                if not name:
                    continue
                # Rank banners and repeated column headings are not personnel.
                if all(str(get(k)).strip().casefold() == k for k in required):
                    continue
                activity_cols = (
                    ("minutes", "total time")
                    if title in TIME_TABS
                    else ("orientation", "trainings", "on-site events", "attempted events", "total")
                )
                if name in {"-", "–", "—"}:
                    if all(number(get(k)) == 0 for k in activity_cols):
                        continue
                    raise ValueError(
                        f"Empty username placeholder has activity in {title} row {r + 1}"
                    )
                if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", name):
                    if all(get(k) in ("", None) for k in activity_cols):
                        continue
                    raise ValueError(f"Invalid username in {title} row {r + 1}")
                key = name.casefold()
                if key in entries:
                    raise ValueError(f"Duplicate username in {title}: {name}")
                entries[key] = {
                    "row": r + 1,
                    "name": name,
                    "values": {
                        k: get(k)
                        for k in required | ({"exempt log"} if "exempt log" in cols else set())
                    },
                    "formulas": {
                        k
                        for k in required
                        if r < len(formulas)
                        and cols[k] < len(formulas[r])
                        and calculated_formula(formulas[r][cols[k]])
                    },
                }
            layouts[title] = {"cols": cols, "entries": entries}
        return layouts

    @staticmethod
    def baseline(layouts, roster):
        lookup = {p["username"].casefold(): uid for uid, p in roster.items()}
        balances = {}
        time_seen = {}
        for title, layout in layouts.items():
            for name, row in layout["entries"].items():
                if name not in lookup:
                    continue  # inactive/departed people are left untouched
                uid = lookup[name]
                p = balances.setdefault(
                    uid,
                    {
                        "username": roster[uid]["username"],
                        "weekly": 0,
                        "lifetime": 0,
                        "orientation": 0,
                        "trainings": 0,
                        "onsite": 0,
                        "attempts": 0,
                        "lifetime_half": 0,
                    },
                )
                v = row["values"]
                if title in TIME_TABS:
                    weekly = int(number(v["minutes"]) * 60)
                    lifetime = int(number(v["total time"]) * 60)
                    mode = os.getenv("QUOTA_INITIAL_TOTAL_MODE", "")
                    if weekly and lifetime and mode not in ("completed-weeks", "includes-weekly"):
                        raise ValueError(
                            "Set QUOTA_INITIAL_TOTAL_MODE to completed-weeks or includes-weekly before importing existing balances"
                        )
                    if mode == "includes-weekly":
                        lifetime -= weekly
                        if lifetime < 0:
                            raise ValueError(
                                f"{row['name']}: Total Time is below weekly Minutes; check starting balances"
                            )
                    if uid in time_seen and time_seen[uid] != (weekly, lifetime):
                        raise ValueError(
                            f"{row['name']} has conflicting starting balances across time tabs"
                        )
                    p["weekly"], p["lifetime"] = time_seen[uid] = (weekly, lifetime)
                else:
                    for field, col in [
                        ("orientation", "orientation"),
                        ("trainings", "trainings"),
                        ("onsite", "on-site events"),
                        ("attempts", "attempted events"),
                    ]:
                        val = number(v[col])
                        if val != int(val):
                            raise ValueError(f"{col} must contain event counts, not points")
                        p[field] = int(val)
                    expected = p["orientation"] + p["trainings"] + p["onsite"] + p["attempts"] / 2
                    if number(v["total"]) != Decimal(str(expected)):
                        raise ValueError(f"{row['name']}: NCO Total disagrees with category counts")
        return balances

    def sync(self, layouts, roster, snapshot):
        by_name = {p["username"].casefold(): uid for uid, p in roster.items()}
        updates = []
        missing = []
        for uid, rp in roster.items():
            name = rp["username"].casefold()
            if not any(name in layouts[t]["entries"] for t in TIME_TABS):
                missing.append(rp["username"] + " (time row missing)")
            if (
                rp["rank"] in ("Senior Guard", "Master Guard")
                and name not in layouts[NCO_TAB]["entries"]
            ):
                missing.append(rp["username"] + " (NCO row missing)")
        for title, layout in layouts.items():
            for name, row in layout["entries"].items():
                uid = by_name.get(name)
                p = snapshot.get(uid)
                if not p:
                    continue
                vals = (
                    {"minutes": p.weekly / 60, "total time": p.lifetime / 60}
                    if title in TIME_TABS
                    else {
                        "orientation": p.orientation,
                        "trainings": p.trainings,
                        "on-site events": p.onsite,
                        "attempted events": p.attempts,
                        "total": p.orientation + p.trainings + p.onsite + p.attempts / 2,
                    }
                )
                for field, value in vals.items():
                    if field in row["formulas"]:
                        if field != "total":
                            raise ValueError(
                                f"{title}: {field} contains a formula; refusing to replace it"
                            )
                        continue
                    if number(row["values"][field]) == Decimal(str(value)):
                        continue
                    cell = rowcol_to_a1(row["row"], layout["cols"][field] + 1)
                    updates.append({"range": f"'{title}'!{cell}", "values": [[value]]})
        if updates:
            self.book.values_batch_update({"valueInputOption": "RAW", "data": updates})
        return missing

    @staticmethod
    def discharge_ranges(layouts, username):
        ranges = []
        for title, layout in layouts.items():
            row = layout["entries"].get(username.casefold())
            if row:
                last = rowcol_to_a1(row["row"], max(layout["cols"].values()) + 1)
                ranges.append(f"'{title}'!A{row['row']}:{last}")
        return ranges

    def delete_person_rows(self, username):
        # Resolve current rows on every retry so manual row moves aren't stale targets.
        layouts = self.read()
        ranges = self.discharge_ranges(layouts, username)
        updates = []
        for title, layout in layouts.items():
            entry = layout["entries"].get(username.casefold())
            if entry is not None:
                updates.append(
                    {
                        "deleteDimension": {
                            "range": {
                                "sheetId": self.book.worksheet(title).id,
                                "dimension": "ROWS",
                                "startIndex": entry["row"] - 1,
                                "endIndex": entry["row"],
                            }
                        }
                    }
                )
        if updates:
            self.book.batch_update({"requests": updates})
        return ranges

    def exempt_log_targets(self, username):
        targets = {}
        for title, layout in self.read().items():
            if title not in TIME_TABS:
                continue
            entry = layout["entries"].get(username.casefold())
            if entry is None or "exempt until" not in layout["cols"]:
                continue
            if "exempt log" not in layout["cols"]:
                raise ValueError(f"{title} needs an EXEMPT LOG column")
            current = number(entry["values"]["exempt log"])
            if current != int(current):
                raise ValueError("EXEMPT LOG must contain a whole-number count")
            targets[title] = int(current) + 1
        if not targets:
            raise ValueError("No matching roster row with EXEMPT LOG was found")
        return targets

    def set_exempt_until(self, username, until, log_targets=None):
        from datetime import date

        layouts = self.read()
        serial = (date.fromisoformat(until) - date(1899, 12, 30)).days
        updates = []
        updated_logs = set()
        for title in TIME_TABS:
            layout = layouts[title]
            entry = layout["entries"].get(username.casefold())
            col = layout["cols"].get("exempt until")
            if entry is None or col is None:
                continue
            sheet_id = self.book.worksheet(title).id
            updates.append(
                {
                    "updateCells": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": entry["row"] - 1,
                            "endRowIndex": entry["row"],
                            "startColumnIndex": col,
                            "endColumnIndex": col + 1,
                        },
                        "rows": [
                            {
                                "values": [
                                    {
                                        "userEnteredValue": {"numberValue": serial},
                                        "userEnteredFormat": {
                                            "numberFormat": {"type": "DATE", "pattern": "m/d/yyyy"}
                                        },
                                    }
                                ]
                            }
                        ],
                        "fields": "userEnteredValue,userEnteredFormat.numberFormat",
                    }
                }
            )
            if log_targets is not None and title in log_targets:
                log_col = layout["cols"].get("exempt log")
                if log_col is None:
                    raise ValueError(f"{title} needs an EXEMPT LOG column")
                updates.append(
                    {
                        "updateCells": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": entry["row"] - 1,
                                "endRowIndex": entry["row"],
                                "startColumnIndex": log_col,
                                "endColumnIndex": log_col + 1,
                            },
                            "rows": [
                                {
                                    "values": [
                                        {"userEnteredValue": {"numberValue": log_targets[title]}}
                                    ]
                                }
                            ],
                            "fields": "userEnteredValue",
                        }
                    }
                )
                updated_logs.add(title)
        if log_targets is not None and updated_logs != set(log_targets):
            raise ValueError("A roster row changed; IN approval needs the matching EXEMPT LOG rows")
        if not updates:
            raise ValueError("No matching time-roster row with EXEMPT UNTIL header was found")
        self.book.batch_update({"requests": updates})
