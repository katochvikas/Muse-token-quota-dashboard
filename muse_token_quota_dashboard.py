#!/usr/bin/env python3
"""Build a private, offline token and quota usage dashboard.

The generator reads one snapshot JSON file supplied by the user, validates
it against a strict schema, and renders one self contained static HTML
page. It makes no network calls, uses no credentials, and writes only the
output file named on the command line. Only the Python standard library
is used.

Recorded tokens show where work went. They are not quota debit. A missing
split is rendered as not available, never as zero usage.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MAX_SNAPSHOT_BYTES = 5 * 1024 * 1024
MAX_ROWS_PER_LIST = 5000
MAX_DAILY_ROWS = 366
MAX_TEXT = 200
MAX_NOTE = 500
MAX_DEPTH = 12
# Visible page text carries no hyphen or dash character, so snapshot text
# fields must avoid them too. The generator names the offending field
# instead of silently rewriting a real label.
DASH_CHARS = set("-‐‑‒–—―−")

SAMPLE_SNAPSHOT: dict[str, Any] = {
    "schema_version": 1,
    "sample": True,
    "generated_at": "Jan 5, 2026 at 9:00 AM Pacific",
    "refresh_label": "Daily in the morning Pacific time",
    "quota": {
        "percent_used": 42,
        "label": "of the weekly limit used",
        "plan_label": "Sample plan",
        "reset_at": "Jan 11, 2026 at 9:44 AM Pacific",
        "additional_label": "Additional tokens 0 percent used with 1B left as reported",
    },
    "windows": {
        "weekly": {
            "label": "Current weekly window",
            "range_label": "Jan 4, 2026 at 9:44 AM Pacific to Jan 5, 2026 at 9:00 AM Pacific",
            "total": 120000000,
            "input": 119000000,
            "output": 1000000,
            "rows": 900,
        },
        "all": {
            "label": "All recorded",
            "range_label": "Oct 1, 2025 to Jan 5, 2026 at 9:00 AM Pacific",
            "total": 900000000,
            "input": 894000000,
            "output": 6000000,
            "rows": 5200,
        },
    },
    "conversations": [
        {"label": "Main chat", "group": "Main", "weekly": 12000000, "all": 400000000, "rows": 3000, "note": "Main conversation recorded rows."},
        {"label": "Side chat A", "group": "Side chats", "weekly": 30000000, "all": 150000000, "rows": 700, "note": "Side conversation recorded rows."},
        {"label": "Side chat B", "group": "Side chats", "weekly": 18000000, "all": 90000000, "rows": 500, "note": "Side conversation recorded rows."},
        {"label": "Not linked to a chat", "group": "Not linked", "weekly": 60000000, "all": 260000000, "rows": 1000, "note": "Feed, background, voice, mail and other unlinked recorded rows."},
    ],
    "work_types": [
        {"label": "Conversation agents", "weekly": 36000000, "all": 450000000, "rows": 2600, "note": "Root conversation work."},
        {"label": "Delegated agents", "weekly": 48000000, "all": 220000000, "rows": 1400, "note": "Delegated subagent work."},
        {"label": "Feed", "weekly": 12000000, "all": 80000000, "rows": 600, "note": "Feed generation work."},
        {"label": "Browser work", "weekly": 6000000, "all": 60000000, "rows": 300, "note": "Browser task work."},
        {"label": "Space builds", "weekly": 10000000, "all": 50000000, "rows": 200, "note": "Space and artifact build work."},
        {"label": "Background improvement", "weekly": 8000000, "all": 40000000, "rows": 100, "note": "Background improvement work."},
    ],
    "daily": [
        {"label": "Dec 23, 2025", "total": 40000000},
        {"label": "Dec 24, 2025", "total": 38000000},
        {"label": "Dec 25, 2025", "total": 30000000},
        {"label": "Dec 26, 2025", "total": 34000000},
        {"label": "Dec 27, 2025", "total": 36000000},
        {"label": "Dec 28, 2025", "total": 42000000},
        {"label": "Dec 29, 2025", "total": 55000000},
        {"label": "Dec 30, 2025", "total": 58000000},
        {"label": "Dec 31, 2025", "total": 50000000},
        {"label": "Jan 1, 2026", "total": 44000000},
        {"label": "Jan 2, 2026", "total": 52000000},
        {"label": "Jan 3, 2026", "total": 60000000},
        {"label": "Jan 4, 2026", "total": 70000000},
        {"label": "Jan 5, 2026 partial", "total": 50000000},
    ],
    "scheduled": {
        "coverage": {
            "total_runs": 400,
            "worker_runs": 100,
            "weekly_runs": 120,
            "weekly_worker_runs": 30,
            "note": "Direct worker recorded tokens are a floor for scheduled work. Delegated work spawned by a run may not link back.",
        },
        "jobs": [
            {"label": "Scheduled job A", "worker_runs": 40, "rows": 40, "weekly": 900000, "all": 2400000, "note": "Direct worker recorded rows."},
            {"label": "Scheduled job B", "worker_runs": 20, "rows": 20, "weekly": 500000, "all": 1100000, "note": "Direct worker recorded rows."},
            {"label": "Scheduled phone call", "worker_runs": 2, "rows": 2, "weekly": None, "all": 40000, "note": "No recorded rows in the current weekly window."},
        ],
    },
    "phone_voice": {
        "ledger_entries": 3,
        "caller_status": "Not available yet",
        "rows": [
            {"label": "Scheduled phone call", "weekly": None, "all": 40000, "rows": 2, "note": "Direct worker recorded rows only."},
            {"label": "Voice", "weekly": None, "all": 900000, "rows": 4, "note": "Voice work type recorded rows."},
            {"label": "Caller tokens", "weekly": None, "all": None, "rows": None, "note": "Caller token use is not available in records checked."},
        ],
    },
    "splits": {
        "cached_input": {"status": "Not available yet", "rows_checked": 0, "total": None, "note": "No cached input rows in records checked."},
        "reasoning": {"status": "Not available yet", "rows_checked": 0, "total": None, "note": "No reasoning rows in records checked."},
    },
    "activity": {
        "browser_tasks": 120,
        "browser_steps": 3000,
        "feed_succeeded": 300,
        "feed_failed": 4,
    },
    "method_notes": [
        "Conversation view and work type view overlap. Each sums to the same recorded total for the chosen window. Do not add the two views together.",
        "Scheduled direct worker totals overlap the main views. Do not add them to the totals above.",
        "Percent shares use the denominator named beside them and may not sum to 100 after rounding.",
    ],
}


class DashboardError(ValueError):
    """A safe, user facing validation error."""


def _check_depth(value: Any, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise DashboardError("snapshot is nested too deeply")
    if isinstance(value, dict):
        for item in value.values():
            _check_depth(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _check_depth(item, depth + 1)


def _reject_constant(name: str) -> Any:
    raise DashboardError(f"snapshot contains a non finite number: {name}")


def _object_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DashboardError(f"snapshot contains a duplicate key: {key}")
        result[key] = value
    return result


def load_snapshot_bytes(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_SNAPSHOT_BYTES:
        raise DashboardError("snapshot file is too large")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DashboardError("snapshot is not valid UTF 8 text") from exc
    try:
        data = json.loads(
            text,
            object_pairs_hook=_object_no_duplicates,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise DashboardError(f"snapshot is not valid JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise DashboardError("snapshot root must be a JSON object")
    _check_depth(data)
    return data


def _keys(obj: Any, required: set[str], optional: set[str], path: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise DashboardError(f"{path} must be an object")
    present = set(obj)
    missing = required - present
    unknown = present - required - optional
    if missing:
        raise DashboardError(f"{path} is missing field: {sorted(missing)[0]}")
    if unknown:
        raise DashboardError(f"{path} has unknown field: {sorted(unknown)[0]}")
    return obj


def _text(value: Any, path: str, limit: int = MAX_TEXT) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DashboardError(f"{path} must be nonempty text")
    if len(value) > limit:
        raise DashboardError(f"{path} is too long")
    if any(ord(ch) < 32 for ch in value):
        raise DashboardError(f"{path} contains a control character")
    if any(ch in DASH_CHARS for ch in value):
        raise DashboardError(
            f"{path} contains a hyphen or dash character. "
            "Visible page text avoids them. Rephrase the label with words."
        )
    return value


def _count(value: Any, path: str, allow_null: bool = False) -> int | None:
    if value is None and allow_null:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise DashboardError(f"{path} must be a whole number count")
    if value < 0:
        raise DashboardError(f"{path} must not be negative")
    return value


def _percent(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DashboardError(f"{path} must be a number")
    if not 0 <= float(value) <= 100:
        raise DashboardError(f"{path} must be between 0 and 100")
    return float(value)


def _row_list(value: Any, path: str, limit: int = MAX_ROWS_PER_LIST) -> list[Any]:
    if not isinstance(value, list):
        raise DashboardError(f"{path} must be a list")
    if len(value) > limit:
        raise DashboardError(f"{path} has too many rows")
    return value


def _usage_row(row: Any, path: str, extra: set[str]) -> None:
    _keys(row, {"label", "weekly", "all", "rows", "note"} | extra, set(), path)
    _text(row["label"], f"{path}.label")
    _count(row["weekly"], f"{path}.weekly", allow_null=True)
    _count(row["all"], f"{path}.all", allow_null=True)
    _count(row["rows"], f"{path}.rows", allow_null=True)
    _text(row["note"], f"{path}.note", MAX_NOTE)
    for field in extra:
        if field == "worker_runs":
            _count(row[field], f"{path}.{field}")
        else:
            _text(row[field], f"{path}.{field}")


def validate_snapshot(data: dict[str, Any]) -> list[str]:
    """Validate a snapshot and return plain coverage warnings."""
    _keys(
        data,
        {
            "schema_version", "generated_at", "refresh_label", "quota",
            "windows", "conversations", "work_types", "daily", "scheduled",
            "phone_voice", "splits", "activity", "method_notes",
        },
        {"sample"},
        "snapshot",
    )
    if data["schema_version"] != SCHEMA_VERSION or isinstance(
        data["schema_version"], bool
    ):
        raise DashboardError("snapshot schema_version must be 1")
    if "sample" in data and not isinstance(data["sample"], bool):
        raise DashboardError("snapshot.sample must be true or false")
    _text(data["generated_at"], "snapshot.generated_at")
    _text(data["refresh_label"], "snapshot.refresh_label")

    quota = _keys(
        data["quota"],
        {"percent_used", "label", "plan_label", "reset_at", "additional_label"},
        set(),
        "snapshot.quota",
    )
    _percent(quota["percent_used"], "snapshot.quota.percent_used")
    for field in ("label", "plan_label", "reset_at", "additional_label"):
        _text(quota[field], f"snapshot.quota.{field}", MAX_NOTE)

    windows = _keys(data["windows"], {"weekly", "all"}, set(), "snapshot.windows")
    for name in ("weekly", "all"):
        window = _keys(
            windows[name],
            {"label", "range_label", "total", "input", "output", "rows"},
            set(),
            f"snapshot.windows.{name}",
        )
        _text(window["label"], f"snapshot.windows.{name}.label")
        _text(window["range_label"], f"snapshot.windows.{name}.range_label", MAX_NOTE)
        for field in ("total", "input", "output", "rows"):
            _count(window[field], f"snapshot.windows.{name}.{field}")

    for index, row in enumerate(_row_list(data["conversations"], "snapshot.conversations")):
        _usage_row(row, f"snapshot.conversations[{index}]", {"group"})
    for index, row in enumerate(_row_list(data["work_types"], "snapshot.work_types")):
        _usage_row(row, f"snapshot.work_types[{index}]", set())
    for index, row in enumerate(
        _row_list(data["daily"], "snapshot.daily", MAX_DAILY_ROWS)
    ):
        _keys(row, {"label", "total"}, set(), f"snapshot.daily[{index}]")
        _text(row["label"], f"snapshot.daily[{index}].label")
        _count(row["total"], f"snapshot.daily[{index}].total")

    scheduled = _keys(
        data["scheduled"], {"coverage", "jobs"}, set(), "snapshot.scheduled"
    )
    coverage = _keys(
        scheduled["coverage"],
        {"total_runs", "worker_runs", "weekly_runs", "weekly_worker_runs", "note"},
        set(),
        "snapshot.scheduled.coverage",
    )
    for field in ("total_runs", "worker_runs", "weekly_runs", "weekly_worker_runs"):
        _count(coverage[field], f"snapshot.scheduled.coverage.{field}")
    _text(coverage["note"], "snapshot.scheduled.coverage.note", MAX_NOTE)
    for index, row in enumerate(_row_list(scheduled["jobs"], "snapshot.scheduled.jobs")):
        _usage_row(row, f"snapshot.scheduled.jobs[{index}]", {"worker_runs"})

    phone = _keys(
        data["phone_voice"],
        {"ledger_entries", "caller_status", "rows"},
        set(),
        "snapshot.phone_voice",
    )
    _count(phone["ledger_entries"], "snapshot.phone_voice.ledger_entries")
    _text(phone["caller_status"], "snapshot.phone_voice.caller_status")
    for index, row in enumerate(_row_list(phone["rows"], "snapshot.phone_voice.rows")):
        _usage_row(row, f"snapshot.phone_voice.rows[{index}]", set())

    splits = _keys(
        data["splits"], {"cached_input", "reasoning"}, set(), "snapshot.splits"
    )
    for name in ("cached_input", "reasoning"):
        split = _keys(
            splits[name],
            {"status", "rows_checked", "total", "note"},
            set(),
            f"snapshot.splits.{name}",
        )
        _text(split["status"], f"snapshot.splits.{name}.status")
        _count(split["rows_checked"], f"snapshot.splits.{name}.rows_checked")
        _count(split["total"], f"snapshot.splits.{name}.total", allow_null=True)
        _text(split["note"], f"snapshot.splits.{name}.note", MAX_NOTE)

    activity = _keys(
        data["activity"],
        {"browser_tasks", "browser_steps", "feed_succeeded", "feed_failed"},
        set(),
        "snapshot.activity",
    )
    for field in activity:
        _count(activity[field], f"snapshot.activity.{field}")

    notes = _row_list(data["method_notes"], "snapshot.method_notes", 50)
    for index, note in enumerate(notes):
        _text(note, f"snapshot.method_notes[{index}]", MAX_NOTE)

    warnings: list[str] = []
    for name in ("weekly", "all"):
        total = windows[name]["total"]
        for list_name in ("conversations", "work_types"):
            values = [row[name] for row in data[list_name]]
            if all(value is not None for value in values) and sum(values) != total:
                warnings.append(
                    f"{list_name} rows do not sum to the {name} window total."
                )
    missing = 0
    for list_name in ("conversations", "work_types"):
        missing += sum(1 for row in data[list_name] if row["weekly"] is None or row["all"] is None)
    missing += sum(1 for row in phone["rows"] if row["all"] is None)
    missing += sum(1 for name in ("cached_input", "reasoning") if splits[name]["total"] is None)
    if missing:
        warnings.append(f"{missing} split values are not available in this snapshot.")
    return warnings


CSS = """
/* Professional UI design specification tokens. Exceptions: border 1px, focus ring 2px, focus offset 2px, target 44px, pill radius, fluid layout, user chosen compact density. */
:root{color-scheme:light;--space-0:0;--space-1:4px;--space-2:8px;--space-3:12px;--space-4:16px;--space-5:20px;--space-6:24px;--space-8:32px;--space-10:40px;--space-12:48px;--space-16:64px;--space-20:80px;--space-24:96px;--radius-1:4px;--radius-2:8px;--radius-3:12px;--radius-4:16px;--target:44px;--motion-small:150ms;--motion-panel:250ms;--shadow-raised:0 2px 8px rgba(21,33,45,.12);--shadow-overlay:0 8px 32px rgba(21,33,45,.2);--bg:#edf1f4;--card:#ffffff;--surface:#f6f9fb;--text:#15212d;--muted:#526371;--border:#cbd7e1;--border-strong:#5f7486;--accent:#075f86;--accent-soft:#e3f0f7;--good:#177245;--warn:#8a5605;--bad:#b3261e;--chart-1:#075f86;--chart-2:#0e7c7b;--chart-3:#177245;--chart-4:#8a5605;--chart-5:#b3261e;--chart-6:#5b6b7a;--chart-7:#6a4c93;--chart-8:#8a5a2b;--overlay:rgba(10,18,26,.55);--on-accent:#ffffff}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){color-scheme:dark;--bg:#0f161d;--card:#18222c;--surface:#1e2a35;--text:#eef4f8;--muted:#a9bcc9;--border:#33465a;--border-strong:#7d95a8;--accent:#72c5e9;--accent-soft:#1d3547;--good:#6fce9c;--warn:#e8b34b;--bad:#ff9d94;--chart-1:#72c5e9;--chart-2:#5fd0c5;--chart-3:#6fce9c;--chart-4:#e8b34b;--chart-5:#ff9d94;--chart-6:#b8c7d4;--chart-7:#c4a7e8;--chart-8:#e0aa72;--shadow-raised:none;--shadow-overlay:none;--on-accent:#0f161d}}
:root[data-theme="dark"]{color-scheme:dark;--bg:#0f161d;--card:#18222c;--surface:#1e2a35;--text:#eef4f8;--muted:#a9bcc9;--border:#33465a;--border-strong:#7d95a8;--accent:#72c5e9;--accent-soft:#1d3547;--good:#6fce9c;--warn:#e8b34b;--bad:#ff9d94;--chart-1:#72c5e9;--chart-2:#5fd0c5;--chart-3:#6fce9c;--chart-4:#e8b34b;--chart-5:#ff9d94;--chart-6:#b8c7d4;--chart-7:#c4a7e8;--chart-8:#e0aa72;--shadow-raised:none;--shadow-overlay:none;--on-accent:#0f161d}
*{box-sizing:border-box}
strong,b{font-weight:600}
:root[data-theme="light"]{color-scheme:light}
html{scroll-behavior:smooth}
body{margin:var(--space-0);background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;font-size:1rem;line-height:1.5rem;font-weight:400}
main{max-width:1296px;margin:0 auto;padding:var(--space-8) var(--space-4) var(--space-16)}
a{color:var(--accent);text-decoration:underline}
button,input,select,textarea{font:inherit;color:var(--text)}
button{cursor:pointer;transition:background-color var(--motion-small) ease,border-color var(--motion-small) ease}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.skip{position:absolute;left:-9999px;top:0;background:var(--card);padding:var(--space-3) var(--space-4);border-radius:var(--radius-2);z-index:50}
.skip:focus{left:var(--space-3);top:var(--space-3)}
.num{font-variant-numeric:tabular-nums}
.muted{color:var(--muted)}
.bar{display:flex;flex-wrap:wrap;gap:var(--space-2);align-items:center;justify-content:space-between;background:var(--card);border:1px solid var(--border);border-radius:var(--radius-3);padding:var(--space-2) var(--space-3);margin-bottom:var(--space-4)}
.bar nav{display:flex;flex-wrap:wrap;gap:var(--space-2)}
.bar nav a,.btn{min-height:var(--target);display:inline-flex;align-items:center;gap:var(--space-2);padding:var(--space-2) var(--space-4);border-radius:var(--radius-2);border:1px solid transparent;background:transparent;color:var(--text);text-decoration:none;font-size:.875rem;line-height:1.25rem;font-weight:600}
.bar nav a:hover,.btn:hover{background:var(--accent-soft)}
.btn{border-color:var(--border-strong);background:var(--card)}
.btn.primary{background:var(--accent);color:var(--on-accent);border-color:var(--accent)}
.seg{display:inline-flex;flex-wrap:wrap;border:1px solid var(--border-strong);border-radius:var(--radius-2);overflow:hidden}
.seg button{min-height:var(--target);padding:var(--space-2) var(--space-3);border:0;background:var(--card);color:var(--muted);font-size:.875rem;line-height:1.25rem;font-weight:600}
.seg button[aria-pressed="true"]{background:var(--accent-soft);color:var(--text);box-shadow:inset 0 0 0 2px var(--accent)}
kbd{border:1px solid var(--border-strong);border-bottom-width:2px;border-radius:var(--radius-1);padding:0 var(--space-1);background:var(--surface);font-family:inherit;font-size:.75rem;line-height:1rem}
.card{background:var(--card);border:1px solid var(--border);border-radius:var(--radius-3);padding:var(--space-6);margin-bottom:var(--space-4)}
.hero{border-top:var(--space-1) solid var(--accent);padding:var(--space-6);display:grid;grid-template-columns:1.55fr .75fr;gap:var(--space-6)}
.hero h1{font-size:2rem;line-height:2.5rem;font-weight:600;margin:0 0 var(--space-3)}
.hero p{margin:var(--space-2) 0}
.gauge{height:var(--space-4);border-radius:var(--radius-2);background:var(--surface);border:1px solid var(--border-strong);overflow:hidden;margin:var(--space-4) 0 var(--space-2)}
.gauge div{height:100%;background:var(--accent)}
.snapshot{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius-3);padding:var(--space-4)}
.snapshot h2{font-size:1.25rem;line-height:1.75rem;font-weight:600;margin:0 0 var(--space-2)}
.kv{display:flex;justify-content:space-between;gap:var(--space-4);padding:var(--space-2) 0;border-bottom:1px solid var(--border)}
.kv:last-child{border-bottom:0}
.kv span:first-child{color:var(--muted)}
.kv span:last-child{text-align:right;font-weight:600}
.badge{display:inline-block;padding:var(--space-1) var(--space-3);border-radius:999px;background:var(--accent-soft);color:var(--accent);font-weight:600;font-size:.75rem;line-height:1rem}
.sec-head{display:flex;flex-wrap:wrap;justify-content:space-between;gap:var(--space-2);align-items:baseline;margin:var(--space-8) 0 var(--space-4)}
.sec-head h2{font-size:1.5rem;line-height:2rem;font-weight:600;margin:0}
.sec-head p{margin:0;color:var(--muted);font-size:.875rem;line-height:1.25rem;max-width:864px}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:var(--space-4)}
.tile{text-align:left;background:var(--card);border:1px solid var(--border);border-radius:var(--radius-3);padding:var(--space-4);min-height:128px;position:relative;width:100%}
.tile .dot{width:var(--space-3);height:var(--space-3);border-radius:50%;display:inline-block;margin-bottom:var(--space-2)}
.tile .value{font-size:2rem;font-weight:600;line-height:2.5rem;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.tile .label{color:var(--muted);font-size:.875rem;line-height:1.25rem}
.tile[aria-pressed="true"]{background:var(--accent-soft);border-color:var(--accent);box-shadow:inset 0 0 0 2px var(--accent)}
.tile .showing{position:absolute;top:var(--space-3);right:var(--space-3);color:var(--accent);font-weight:600;font-size:.75rem;line-height:1rem}
.panels{display:grid;grid-template-columns:repeat(3,1fr);gap:var(--space-4)}
.panels .card{margin:0;padding:var(--space-4)}
.panels h3,.card h3{margin:0 0 var(--space-3);font-size:1.25rem;line-height:1.75rem;font-weight:600}
.barrow{display:block;width:100%;min-height:var(--target);text-align:left;background:var(--surface);border:1px solid var(--border);border-radius:var(--radius-2);padding:var(--space-3);margin-bottom:var(--space-2)}
.barrow[aria-pressed="true"]{background:var(--accent-soft);box-shadow:inset 0 0 0 2px var(--accent)}
.barrow .top{display:flex;justify-content:space-between;gap:var(--space-3)}
.barrow .pct{color:var(--muted);font-weight:400}
.meter{height:var(--space-2);border-radius:var(--radius-1);background:var(--card);border:1px solid var(--border-strong);overflow:hidden;margin-top:var(--space-2)}
.meter div{height:100%}
details.card summary{cursor:pointer;font-weight:600;min-height:var(--target);display:flex;align-items:center;justify-content:space-between}
.quality{display:grid;grid-template-columns:repeat(4,1fr);gap:var(--space-4)}
.quality .tile{min-height:112px}
.quality .value{font-size:1.5rem;line-height:2rem}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse}
th,td{padding:var(--space-3) var(--space-4);border-bottom:1px solid var(--border);text-align:left;vertical-align:top;font-size:.875rem;line-height:1.25rem}
th{background:var(--surface);font-weight:600}
td.r,th.r{text-align:right;font-variant-numeric:tabular-nums}
.pills{display:flex;flex-wrap:wrap;gap:var(--space-2)}
.pill{min-height:var(--target);padding:var(--space-2) var(--space-4);border-radius:999px;border:1px solid var(--border-strong);background:var(--card);font-size:.875rem;line-height:1.25rem;font-weight:600}
.pill:hover{border-color:var(--accent)}
.pill[aria-pressed="true"]{background:var(--accent-soft);border-color:var(--accent);box-shadow:inset 0 0 0 2px var(--accent)}
.pill .count{color:var(--muted)}
.controls{display:grid;grid-template-columns:repeat(4,1fr);gap:var(--space-4)}
.controls label{display:block;font-weight:600;font-size:.875rem;line-height:1.25rem}
.controls .wide{grid-column:span 2}
.controls input,.controls select{width:100%;min-height:var(--target);margin-top:var(--space-2);padding:var(--space-2) var(--space-3);border:1px solid var(--border-strong);border-radius:var(--radius-2);background:var(--card)}
.hint{color:var(--muted);font-size:.75rem;line-height:1rem;margin-top:var(--space-2)}
.toolbar{position:sticky;top:var(--space-2);z-index:20;display:flex;flex-wrap:wrap;gap:var(--space-2);align-items:center;justify-content:space-between;background:var(--card);border:1px solid var(--border);border-radius:var(--radius-3);padding:var(--space-2) var(--space-3);box-shadow:var(--shadow-raised);margin:var(--space-4) 0}
.toolbar .group{display:flex;flex-wrap:wrap;gap:var(--space-2);align-items:center}
.fields{position:relative}
.fields-panel{position:absolute;right:0;top:var(--space-12);background:var(--card);border:1px solid var(--border);border-radius:var(--radius-3);padding:var(--space-3);box-shadow:var(--shadow-raised);z-index:30;min-width:224px}
.fields-panel label{display:flex;gap:var(--space-2);align-items:center;min-height:var(--target)}
.pager{display:flex;flex-wrap:wrap;gap:var(--space-2);align-items:center;margin:var(--space-4) 0}
.pager button{min-width:var(--target);min-height:var(--target);padding:var(--space-2) var(--space-3);border-radius:var(--radius-2);border:1px solid var(--border-strong);background:var(--card);font-weight:600}
.pager button[aria-current="page"]{background:var(--accent);color:var(--on-accent);border-color:var(--accent)}
.pager button:disabled{opacity:.42;cursor:default}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:var(--space-4)}
.rowcard{background:var(--card);border:1px solid var(--border);border-radius:var(--radius-3);padding:var(--space-4);display:flex;flex-direction:column;gap:var(--space-2)}
.rowcard h3{margin:0;font-size:1.25rem;line-height:1.75rem;font-weight:600;overflow-wrap:anywhere}
.rowcard .head{display:flex;justify-content:space-between;gap:var(--space-3);align-items:start}
.typepill{flex:none;padding:var(--space-1) var(--space-3);border-radius:999px;background:var(--accent-soft);color:var(--accent);font-size:.75rem;line-height:1rem;font-weight:600}
.typepill.missing{background:var(--surface);color:var(--warn);border:1px solid var(--warn)}
.rowkey{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--accent);font-size:.75rem;line-height:1rem}
.big{font-size:1.5rem;line-height:2rem;font-weight:600;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.tags{display:flex;flex-wrap:wrap;gap:var(--space-2)}
.tag{padding:var(--space-1) var(--space-2);border-radius:999px;background:var(--surface);border:1px solid var(--border);font-size:.75rem;line-height:1rem;color:var(--muted)}
.meta{color:var(--muted);font-size:.875rem;line-height:1.25rem}
.actions{display:flex;gap:var(--space-2);margin-top:auto;flex-wrap:wrap}
.grouphead{grid-column:1/-1;background:var(--surface);border:1px solid var(--border);border-radius:var(--radius-2);padding:var(--space-3) var(--space-4);font-weight:600}
.compact-list{display:grid;gap:var(--space-2)}
.compact-list .rowcard{flex-direction:row;justify-content:space-between;align-items:center;min-height:var(--target);padding:var(--space-2) var(--space-4)}
.empty{border:2px dashed var(--border-strong);border-radius:var(--radius-3);background:var(--card);padding:var(--space-8);text-align:center;color:var(--muted)}
dialog{border:1px solid var(--border);border-radius:var(--radius-3);background:var(--card);color:var(--text);max-width:560px;width:calc(100% - 32px);max-height:86vh;overflow:auto;padding:var(--space-6);box-shadow:var(--shadow-overlay)}
dialog.wide{max-width:560px}
dialog::backdrop{background:var(--overlay)}
dialog h2{margin-top:0;font-size:1.25rem;line-height:1.75rem;font-weight:600}
dialog .close-row{display:flex;justify-content:flex-end;gap:var(--space-2);margin-top:var(--space-4)}
.cmd-list{display:grid;gap:var(--space-2);margin-top:var(--space-3)}
.cmd-list button{text-align:left;min-height:var(--target);padding:var(--space-3) var(--space-4);border:1px solid var(--border);border-radius:var(--radius-2);background:var(--surface)}
.cmd-list button:hover{background:var(--accent-soft)}
dialog input[type="search"]{width:100%;min-height:var(--target);padding:var(--space-3);border:1px solid var(--border-strong);border-radius:var(--radius-2);background:var(--card)}
.tray{position:sticky;bottom:var(--space-2);z-index:25;display:flex;flex-wrap:wrap;gap:var(--space-2);align-items:center;background:var(--card);border:1px solid var(--accent);border-radius:var(--radius-3);padding:var(--space-2) var(--space-3);box-shadow:var(--shadow-raised);margin-top:var(--space-4)}
textarea.prompt{width:100%;min-height:160px;padding:var(--space-3);border:1px solid var(--border-strong);border-radius:var(--radius-2);background:var(--surface)}
.print-only{display:none}
@media (min-width:600px){main{padding:var(--space-8) var(--space-6) var(--space-16)}}
@media (min-width:840px){main{padding:var(--space-8) var(--space-6) var(--space-16)}}
@media (min-width:1200px){main{padding:var(--space-10) var(--space-8) var(--space-20)}}
@media (min-width:1600px){main{padding:var(--space-10) var(--space-8) var(--space-20)}}
@media (max-width:1199px){.grid{grid-template-columns:repeat(2,1fr)}.panels{grid-template-columns:repeat(2,1fr)}.quality{grid-template-columns:repeat(2,1fr)}}
@media (max-width:839px){.hero{grid-template-columns:1fr}.controls{grid-template-columns:repeat(2,1fr)}.controls .wide{grid-column:span 2}.compact-list .rowcard{flex-direction:column;align-items:stretch}.tiles{grid-template-columns:repeat(2,1fr)}}
@media (max-width:599px){.panels,.grid,.quality{grid-template-columns:1fr}.tiles{grid-template-columns:repeat(2,1fr)}.bar nav{width:100%}.bar nav a{flex:1;justify-content:center}.controls{grid-template-columns:1fr}.controls .wide{grid-column:span 1}.seg{width:100%}.seg button{flex:1}.toolbar .btn{width:100%;justify-content:center}.card{padding:var(--space-4)}dialog{padding:var(--space-4);width:calc(100% - 32px)}dialog .close-row{flex-direction:column}dialog .close-row .btn{width:100%;justify-content:center}table.stack thead{display:none}table.stack tr{display:block;border-bottom:1px solid var(--border);padding:var(--space-2) 0}table.stack td{display:flex;justify-content:space-between;gap:var(--space-4);border:0;padding:var(--space-2) var(--space-3)}table.stack td::before{content:attr(data-label);color:var(--muted);font-weight:600}table.stack td.r{text-align:right}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
@media (forced-colors:active){.tile,.card,.barrow,.pill,.btn{border:1px solid ButtonText}.tile[aria-pressed="true"],.pill[aria-pressed="true"]{outline:2px solid Highlight;outline-offset:2px}}
@media print{.bar,.toolbar,.pager,.tray,.actions,dialog,.no-print{display:none!important}.print-only{display:block}.card,.tile{box-shadow:none}body{background:var(--card)}main{max-width:none;padding:var(--space-4)}}
"""


JS = r"""
"use strict";
const DATA = JSON.parse(document.getElementById("snapshot-data").textContent);
const state = {win:"weekly",tile:null,bar:null,preset:null,search:"",sort:"largest",perPage:12,type:"all",avail:"all",density:"cards",group:"none",fields:{share:true,rows:true,notes:true},page:1,compare:[]};
const COLORS = ["var(--chart-1)","var(--chart-2)","var(--chart-3)","var(--chart-4)","var(--chart-5)","var(--chart-6)","var(--chart-7)","var(--chart-8)"];
function h(tag, cls, text){const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined&&text!==null)node.textContent=String(text);return node;}
function fmt(value){if(value===null||value===undefined)return "Not available yet";return new Intl.NumberFormat("en-US").format(value);}
function compact(value){if(value===null||value===undefined)return "Not available yet";return new Intl.NumberFormat("en-US",{notation:"compact",maximumFractionDigits:1}).format(value);}
function pct(part,whole){if(part===null||part===undefined||!whole)return null;return part/whole*100;}
function pctText(part,whole){const value=pct(part,whole);return value===null?"Share not available":value.toFixed(1)+" percent";}
function winTotal(){return DATA.windows[state.win].total;}
function scheduledTotal(win){return DATA.scheduled.jobs.reduce((sum,row)=>sum+(row[win]||0),0);}
function rowsAll(){
  const rows=[];
  DATA.conversations.forEach((row,index)=>rows.push({key:"chat"+index,label:row.label,type:"chat",typeLabel:"Chat",group:row.group,weekly:row.weekly,all:row.all,recordedRows:row.rows,note:row.note,denom:"window"}));
  DATA.work_types.forEach((row,index)=>rows.push({key:"work"+index,label:row.label,type:"work",typeLabel:"Work type",group:"Work type",weekly:row.weekly,all:row.all,recordedRows:row.rows,note:row.note,denom:"window"}));
  DATA.scheduled.jobs.forEach((row,index)=>rows.push({key:"job"+index,label:row.label,type:"job",typeLabel:"Scheduled job",group:"Scheduled",weekly:row.weekly,all:row.all,recordedRows:row.rows,note:row.note+" Worker runs "+fmt(row.worker_runs)+".",denom:"scheduled"}));
  DATA.phone_voice.rows.forEach((row,index)=>rows.push({key:"split"+index,label:row.label,type:"split",typeLabel:"Phone and voice",group:"Phone and voice",weekly:row.weekly,all:row.all,recordedRows:row.rows,note:row.note,denom:"none"}));
  [["Cached input",DATA.splits.cached_input],["Reasoning",DATA.splits.reasoning]].forEach((pair,index)=>{
    rows.push({key:"splitx"+index,label:pair[0],type:"split",typeLabel:"Split",group:"Split",weekly:null,all:pair[1].total,recordedRows:pair[1].rows_checked,note:pair[1].note+" Status "+pair[1].status+". Rows checked "+fmt(pair[1].rows_checked)+".",denom:"none"});
  });
  return rows;
}
const ALL_ROWS = rowsAll();
function rowValue(row){return row[state.win];}
function rowDenom(row){if(row.denom==="window")return winTotal();if(row.denom==="scheduled")return scheduledTotal(state.win);return null;}
function rowShare(row){return pct(rowValue(row),rowDenom(row));}
function isMissing(row){return rowValue(row)===null||rowValue(row)===undefined;}
function groupSum(group){return DATA.conversations.filter(row=>row.group===group).reduce((sum,row)=>sum+(row[state.win]||0),0);}
function workValue(label){const row=DATA.work_types.find(item=>item.label===label);return row?row[state.win]:null;}
function clearFilters(keepPageSize){
  state.tile=null;state.bar=null;state.preset=null;state.search="";state.type="all";state.avail="all";state.page=1;
  document.getElementById("search").value="";document.getElementById("type-filter").value="all";document.getElementById("avail-filter").value="all";
  if(!keepPageSize){state.perPage=12;document.getElementById("per-page").value="12";}
}
function applyPreset(name){
  const same=state.preset===name;clearFilters(true);state.preset=same?null:name;
  if(state.preset==="top")state.sort="largest";
  document.getElementById("sort").value=state.sort;renderExplore();renderPresets();renderTiles();
}
function presetMatch(row){
  if(!state.preset||state.preset==="top")return true;
  if(state.preset==="side")return row.type==="chat"&&row.group==="Side chats";
  if(state.preset==="notlinked")return row.type==="chat"&&row.group==="Not linked";
  if(state.preset==="browserfeed")return row.type==="work"&&(row.label==="Browser work"||row.label==="Feed");
  if(state.preset==="scheduled")return row.type==="job";
  if(state.preset==="phone")return row.type==="split";
  if(state.preset==="missing")return isMissing(row);
  return true;
}
function tileMatch(row){
  if(!state.tile)return true;
  if(state.tile==="main")return row.type==="chat"&&row.group==="Main";
  if(state.tile==="side")return row.type==="chat"&&row.group==="Side chats";
  if(state.tile==="notlinked")return row.type==="chat"&&row.group==="Not linked";
  if(state.tile==="feed")return row.type==="work"&&row.label==="Feed";
  if(state.tile==="browser")return row.type==="work"&&row.label==="Browser work";
  if(state.tile==="scheduled")return row.type==="job";
  return true;
}
function searchMatch(row){
  const query=state.search.trim().toLowerCase();if(!query)return true;
  const hay=(row.label+" "+row.typeLabel+" "+row.group+" "+row.note).toLowerCase();
  return query.split(/\s+/).every(token=>{
    if(token.startsWith("type:"))return row.type===token.slice(5);
    if(token==="is:weekly")return row.weekly!==null&&row.weekly!==undefined;
    if(token==="is:all")return row.all!==null&&row.all!==undefined;
    if(token==="is:missing")return isMissing(row);
    return hay.includes(token);
  });
}
function filteredRows(){
  let rows=ALL_ROWS.filter(row=>tileMatch(row)&&presetMatch(row)&&searchMatch(row));
  if(state.bar)rows=rows.filter(row=>row.type===state.bar.type&&row.label===state.bar.label);
  if(state.type!=="all")rows=rows.filter(row=>row.type===state.type);
  if(state.avail==="available")rows=rows.filter(row=>!isMissing(row));
  if(state.avail==="missing")rows=rows.filter(row=>isMissing(row));
  const byValue=(a,b)=>((rowValue(b)===null?-1:rowValue(b))-(rowValue(a)===null?-1:rowValue(a)));
  if(state.sort==="largest")rows.sort(byValue);
  if(state.sort==="smallest")rows.sort((a,b)=>byValue(b,a));
  if(state.sort==="nameaz")rows.sort((a,b)=>a.label.localeCompare(b.label));
  if(state.sort==="nameza")rows.sort((a,b)=>b.label.localeCompare(a.label));
  if(state.sort==="rows")rows.sort((a,b)=>((b.recordedRows||0)-(a.recordedRows||0)));
  if(state.group!=="none"){
    const key=row=>state.group==="type"?row.typeLabel:(isMissing(row)?"Not available":"Available");
    rows.sort((a,b)=>key(a).localeCompare(key(b)));
  }
  return rows;
}
function renderHero(){
  const quota=DATA.quota;const win=DATA.windows[state.win];
  document.getElementById("hero-title").textContent=quota.percent_used+" percent "+quota.label;
  document.getElementById("gauge-fill").style.width=Math.min(100,Math.max(0,quota.percent_used))+"%";
  const lede=document.getElementById("hero-lede");lede.replaceChildren();
  lede.append(h("span",null,compact(win.total)+" recorded tokens in "+win.label.toLowerCase()+". Exact total "+fmt(win.total)+". Input "+fmt(win.input)+". Output "+fmt(win.output)+"."));
  const plan=document.getElementById("hero-plan");plan.replaceChildren();
  plan.append(h("span",null,"Plan "+quota.plan_label+". "+quota.additional_label+"."));
  document.getElementById("sample-badge").hidden=!DATA.sample;
  const snap=document.getElementById("snapshot-rows");snap.replaceChildren();
  const items=[["Generated",DATA.generated_at],["Window",win.range_label],["Reset",quota.reset_at],["Refresh",DATA.refresh_label],["Recorded rows",fmt(win.rows)],["Coverage warnings",fmt((DATA.warnings||[]).length)]];
  items.forEach(pair=>{const row=h("div","kv");row.append(h("span",null,pair[0]),h("span",null,pair[1]));snap.append(row);});
  document.querySelectorAll("[data-window]").forEach(btn=>btn.setAttribute("aria-pressed",String(btn.dataset.window===state.win)));
}
function tileButton(id,value,label,color,onClick){
  const btn=h("button","tile");btn.type="button";btn.setAttribute("aria-pressed",String(state.tile===id));
  if(state.tile===id)btn.append(h("span","showing","✓ Showing"));
  const dot=h("span","dot");dot.style.background=color;btn.append(dot,h("div","value",value),h("div","label",label));
  btn.addEventListener("click",onClick);return btn;
}
function renderTiles(){
  const wrap=document.getElementById("tiles");wrap.replaceChildren();
  const total=winTotal();
  const defs=[
    ["quota",DATA.quota.percent_used+" percent","Quota used",COLORS[0],()=>{clearFilters(true);renderAll();}],
    ["recorded",compact(total),"Recorded total",COLORS[1],()=>{clearFilters(true);renderAll();}],
    ["main",pctText(groupSum("Main"),total),"Main chat share",COLORS[2],()=>toggleTile("main")],
    ["side",pctText(groupSum("Side chats"),total),"Side chats share",COLORS[3],()=>toggleTile("side")],
    ["notlinked",pctText(groupSum("Not linked"),total),"Not linked share",COLORS[4],()=>toggleTile("notlinked")],
    ["feed",pctText(workValue("Feed"),total),"Feed share",COLORS[5],()=>toggleTile("feed")],
    ["browser",pctText(workValue("Browser work"),total),"Browser share",COLORS[6],()=>toggleTile("browser")],
    ["scheduled",compact(scheduledTotal(state.win)),"Scheduled direct worker",COLORS[7],()=>toggleTile("scheduled")]
  ];
  defs.forEach(def=>wrap.append(tileButton(def[0],def[1],def[2],def[3],def[4])));
}
function toggleTile(id){const same=state.tile===id;clearFilters(true);state.tile=same?null:id;renderAll();}
function barRow(label,value,denom,color,type){
  const btn=h("button","barrow");btn.type="button";
  const active=state.bar&&state.bar.type===type&&state.bar.label===label;
  btn.setAttribute("aria-pressed",String(Boolean(active)));
  const top=h("span","top");const left=h("span",null,label);const right=h("span","num",fmt(value)+" ");
  right.append(h("span","pct",pctText(value,denom)));top.append(left,right);
  const meter=h("span","meter");const fill=h("div");const share=pct(value,denom);
  fill.style.width=(share===null?0:Math.min(100,share))+"%";fill.style.background=color;meter.append(fill);
  btn.append(top,meter);
  btn.addEventListener("click",()=>{const same=active;clearFilters(true);state.bar=same?null:{type:type,label:label};renderAll();document.getElementById("explore").scrollIntoView({behavior:"smooth"});});
  return btn;
}
function renderBreakdowns(){
  const conv=document.getElementById("break-conversations");conv.replaceChildren();
  DATA.conversations.forEach((row,index)=>conv.append(barRow(row.label,row[state.win],winTotal(),COLORS[index%COLORS.length],"chat")));
  const work=document.getElementById("break-work");work.replaceChildren();
  DATA.work_types.forEach((row,index)=>work.append(barRow(row.label,row[state.win],winTotal(),COLORS[(index+2)%COLORS.length],"work")));
  const daily=document.getElementById("break-daily");daily.replaceChildren();
  const max=Math.max(1,...DATA.daily.map(row=>row.total));
  DATA.daily.forEach((row,index)=>{
    const div=h("div","barrow");const top=h("span","top");top.append(h("span",null,row.label),h("span","num",fmt(row.total)));
    const meter=h("span","meter");const fill=h("div");fill.style.width=(row.total/max*100)+"%";fill.style.background=COLORS[index%COLORS.length];meter.append(fill);
    div.append(top,meter);daily.append(div);
  });
}
function qualityTile(value,label,note,onClick){
  const node=onClick?h("button","tile"):h("div","tile");
  if(onClick){node.type="button";node.addEventListener("click",onClick);}
  node.append(h("div","value",value),h("div",null,label),h("div","label",note));return node;
}
function renderCoverage(){
  const wrap=document.getElementById("coverage");wrap.replaceChildren();
  const cov=DATA.scheduled.coverage;
  wrap.append(
    qualityTile(fmt(DATA.windows[state.win].rows),"Recorded rows","Rows in the chosen window. No list filter.",null),
    qualityTile(fmt(cov.worker_runs)+" of "+fmt(cov.total_runs),"Scheduled coverage","Runs with a worker agent. Select to list jobs.",()=>{clearFilters(true);state.type="job";document.getElementById("type-filter").value="job";renderAll();}),
    qualityTile(fmt(DATA.phone_voice.ledger_entries),"Phone ledger entries","Ledger count only. Select to list phone rows.",()=>applyPreset("phone")),
    qualityTile(DATA.phone_voice.caller_status,"Caller tokens","Never shown as zero usage.",()=>applyPreset("missing")),
    qualityTile(fmt(DATA.splits.cached_input.rows_checked),"Cached rows checked",DATA.splits.cached_input.status+".",()=>applyPreset("missing")),
    qualityTile(fmt(DATA.splits.reasoning.rows_checked),"Reasoning rows checked",DATA.splits.reasoning.status+".",()=>applyPreset("missing")),
    qualityTile(fmt(DATA.activity.browser_tasks),"Browser tasks",fmt(DATA.activity.browser_steps)+" recorded steps. No list filter.",null),
    qualityTile(fmt(DATA.activity.feed_succeeded),"Feed runs succeeded",fmt(DATA.activity.feed_failed)+" failed. No list filter.",null)
  );
}
function splitTable(title,headers,rows){
  const card=h("section","card");card.append(h("h3",null,title));
  const table=h("table","stack");const thead=h("thead");const headRow=h("tr");
  headers.forEach((head,index)=>headRow.append(h("th",index>0?"r":null,head)));
  thead.append(headRow);table.append(thead);
  const tbody=h("tbody");
  rows.forEach(cells=>{const tr=h("tr");cells.forEach((cell,index)=>{const td=h("td",index>0?"r":null,cell);td.dataset.label=headers[index];tr.append(td);});tbody.append(tr);});
  table.append(tbody);card.append(table);return card;
}
function renderSplit(){
  const wrap=document.getElementById("split-panels");wrap.replaceChildren();
  const cov=DATA.scheduled.coverage;
  const schedRows=DATA.scheduled.jobs.map(row=>[row.label,fmt(row.worker_runs),fmt(row.rows),fmt(row.weekly),fmt(row.all)]);
  schedRows.push(["Panel total",fmt(DATA.scheduled.jobs.reduce((s,r)=>s+r.worker_runs,0)),fmt(DATA.scheduled.jobs.reduce((s,r)=>s+(r.rows||0),0)),fmt(scheduledTotal("weekly")),fmt(scheduledTotal("all"))]);
  const sched=splitTable("Scheduled work direct worker",["Job","Worker runs","Rows","Weekly","All"],schedRows);
  sched.append(h("p","muted","Coverage "+fmt(cov.worker_runs)+" of "+fmt(cov.total_runs)+" runs have a worker agent. Current weekly window "+fmt(cov.weekly_worker_runs)+" of "+fmt(cov.weekly_runs)+". "+cov.note));
  const phone=splitTable("Phone and voice",["Row","Weekly","All","Rows"],DATA.phone_voice.rows.map(row=>[row.label,fmt(row.weekly),fmt(row.all),fmt(row.rows)]));
  phone.append(h("p","muted","Ledger entries "+fmt(DATA.phone_voice.ledger_entries)+". Caller tokens "+DATA.phone_voice.caller_status.toLowerCase()+". Chat coordination work sits inside that chat recorded total."));
  const cached=splitTable("Cached input and reasoning",["Split","Status","Rows checked","Total"],[
    ["Cached input",DATA.splits.cached_input.status,fmt(DATA.splits.cached_input.rows_checked),fmt(DATA.splits.cached_input.total)],
    ["Reasoning",DATA.splits.reasoning.status,fmt(DATA.splits.reasoning.rows_checked),fmt(DATA.splits.reasoning.total)]
  ]);
  cached.append(h("p","muted","Missing splits stay not available. They are never shown as zero usage and never added to totals."));
  wrap.append(sched,phone,cached);
}
const PRESETS=[["top","Top consumers"],["side","Side chats"],["notlinked","Not linked"],["browserfeed","Browser and Feed"],["scheduled","Scheduled jobs"],["phone","Phone and voice"],["missing","Not available splits"]];
function renderPresets(){
  const wrap=document.getElementById("presets");wrap.replaceChildren();
  PRESETS.forEach(pair=>{
    const btn=h("button","pill");btn.type="button";btn.setAttribute("aria-pressed",String(state.preset===pair[0]));
    const saved=state.preset;state.preset=pair[0];const count=ALL_ROWS.filter(row=>presetMatch(row)).length;state.preset=saved;
    btn.append(document.createTextNode(pair[1]+" "),h("span","count",fmt(count)));
    btn.addEventListener("click",()=>applyPreset(pair[0]));wrap.append(btn);
  });
}
function denomLabel(row){
  if(row.denom==="window")return "Share of "+DATA.windows[state.win].label.toLowerCase()+" recorded total.";
  if(row.denom==="scheduled")return "Share of scheduled direct worker panel total for the chosen window.";
  return "No share denominator for this row.";
}
function rowCard(row){
  const card=h("article","rowcard");
  const head=h("div","head");head.append(h("h3",null,row.label));
  const pill=h("span","typepill"+(isMissing(row)?" missing":""),isMissing(row)?"Not available":row.typeLabel);head.append(pill);card.append(head);
  if(state.density!=="minimal")card.append(h("div","rowkey",row.type+" row"));
  card.append(h("div","big",fmt(rowValue(row))));
  if(state.fields.share)card.append(h("div","meta",pctText(rowValue(row),rowDenom(row))+". "+denomLabel(row)));
  const tags=h("div","tags");tags.append(h("span","tag",DATA.windows[state.win].label),h("span","tag",row.group));
  if(state.density==="cards")card.append(tags);
  if(state.fields.rows)card.append(h("div","meta","Recorded rows "+fmt(row.recordedRows)+". Weekly "+fmt(row.weekly)+". All "+fmt(row.all)+"."));
  if(state.fields.notes&&state.density==="cards")card.append(h("p","meta",row.note));
  const actions=h("div","actions");
  const details=h("button","btn","Details");details.type="button";details.addEventListener("click",()=>openDetails(row,details));
  const compare=h("button","btn",state.compare.includes(row.key)?"✓ Selected":"Compare");compare.type="button";
  compare.setAttribute("aria-pressed",String(state.compare.includes(row.key)));
  compare.addEventListener("click",()=>toggleCompare(row));
  actions.append(details,compare);card.append(actions);return card;
}
function groupLabel(row){return state.group==="type"?row.typeLabel:(isMissing(row)?"Not available":"Available");}
function renderTable(rows){
  const table=h("table","stack");
  const caption=h("caption",null,"Matching usage rows");table.append(caption);
  const thead=h("thead");const headRow=h("tr");
  ["Row","Value","Share","Rows","Actions"].forEach((head,index)=>headRow.append(h("th",index===1||index===2||index===3?"r":null,head)));
  thead.append(headRow);table.append(thead);
  const tbody=h("tbody");let lastGroup=null;
  rows.forEach(row=>{
    if(state.group!=="none"&&groupLabel(row)!==lastGroup){
      lastGroup=groupLabel(row);const gr=h("tr");const td=h("td",null,lastGroup);td.colSpan=5;td.className="grouphead";gr.append(td);tbody.append(gr);
    }
    const tr=h("tr");
    const first=h("td");first.dataset.label="Row";first.append(h("strong",null,row.label),h("div","meta",row.typeLabel+" · "+row.group));
    if(state.fields.notes)first.append(h("div","meta",row.note));
    const value=h("td","r",fmt(rowValue(row)));value.dataset.label="Value";
    const share=h("td","r",state.fields.share?pctText(rowValue(row),rowDenom(row)):"Hidden");share.dataset.label="Share";
    const rec=h("td","r",state.fields.rows?fmt(row.recordedRows):"Hidden");rec.dataset.label="Rows";
    const act=h("td");act.dataset.label="Actions";
    const details=h("button","btn","Details");details.type="button";details.addEventListener("click",()=>openDetails(row,details));
    const compare=h("button","btn",state.compare.includes(row.key)?"✓ Selected":"Compare");compare.type="button";
    compare.addEventListener("click",()=>toggleCompare(row));
    act.append(details,document.createTextNode(" "),compare);
    tr.append(first,value,share,rec,act);tbody.append(tr);
  });
  table.append(tbody);return table;
}
function pager(totalPages){
  const wrap=h("nav","pager");wrap.setAttribute("aria-label","Explore pages");
  const mk=(label,page,disabled,current)=>{
    const btn=h("button",null,label);btn.type="button";btn.disabled=Boolean(disabled);
    if(current)btn.setAttribute("aria-current","page");
    btn.addEventListener("click",()=>{state.page=page;renderExplore();});
    return btn;
  };
  wrap.append(mk("First",1,state.page<=1),mk("Previous",state.page-1,state.page<=1));
  const start=Math.max(1,Math.min(state.page-2,totalPages-4));
  for(let page=start;page<=Math.min(totalPages,start+4);page++)wrap.append(mk(String(page),page,false,page===state.page));
  wrap.append(mk("Next",state.page+1,state.page>=totalPages),mk("Last",totalPages,state.page>=totalPages));
  wrap.append(h("span","muted","Page "+state.page+" of "+totalPages));
  return wrap;
}
function renderExplore(){
  const rows=filteredRows();
  const perPage=state.perPage==="all"?Math.max(1,rows.length):state.perPage;
  const totalPages=Math.max(1,Math.ceil(rows.length/perPage));
  if(state.page>totalPages)state.page=totalPages;
  const start=(state.page-1)*perPage;const pageRows=rows.slice(start,start+perPage);
  document.getElementById("showing").textContent=rows.length===0?"Showing 0 of 0 rows":"Showing "+(start+1)+" to "+(start+pageRows.length)+" of "+rows.length+" rows";
  const top=document.getElementById("pager-top");top.replaceChildren(pager(totalPages));
  const bottom=document.getElementById("pager-bottom");bottom.replaceChildren(pager(totalPages));
  const wrap=document.getElementById("explore-list");wrap.replaceChildren();
  if(rows.length===0){
    const empty=h("div","empty");empty.append(h("p",null,"No rows match these filters."));
    const clear=h("button","btn","Clear all");clear.type="button";
    clear.addEventListener("click",()=>{clearFilters(true);renderAll();});
    empty.append(clear);wrap.append(empty);
  }else if(state.density==="table"){
    wrap.append(renderTable(pageRows));
  }else{
    const grid=h("div",state.density==="cards"?"grid":"compact-list");let lastGroup=null;
    pageRows.forEach(row=>{
      if(state.group!=="none"&&groupLabel(row)!==lastGroup){
        lastGroup=groupLabel(row);
        const count=rows.filter(item=>groupLabel(item)===lastGroup).length;
        grid.append(h("div","grouphead",lastGroup+" · "+fmt(count)+" rows"));
      }
      grid.append(rowCard(row));
    });
    wrap.append(grid);
  }
  const printWrap=document.getElementById("print-rows");printWrap.replaceChildren();
  printWrap.append(h("h2",null,"Matching rows for print"));
  const list=h("ul");
  rows.forEach(row=>list.append(h("li",null,row.label+" · "+row.typeLabel+" · "+fmt(rowValue(row))+" · "+pctText(rowValue(row),rowDenom(row))+" · Rows "+fmt(row.recordedRows)+" · "+row.note)));
  printWrap.append(list);
  renderTray();
}
let lastFocus=null;
function openDialog(id,opener){lastFocus=opener||document.activeElement;const dialog=document.getElementById(id);if(!dialog.open)dialog.showModal();}
function closeDialog(dialog){dialog.close();if(lastFocus&&lastFocus.focus)lastFocus.focus();}
function openDetails(row,opener){
  document.getElementById("details-title").textContent=row.label;
  const body=document.getElementById("details-body");body.replaceChildren();
  const items=[["Type",row.typeLabel],["Group",row.group],["Weekly",fmt(row.weekly)],["All recorded",fmt(row.all)],["Chosen window share",pctText(rowValue(row),rowDenom(row))],["Denominator",denomLabel(row)],["Recorded rows",fmt(row.recordedRows)],["Note",row.note]];
  items.forEach(pair=>{const line=h("div","kv");line.append(h("span",null,pair[0]),h("span",null,pair[1]));body.append(line);});
  openDialog("details-dialog",opener);
}
function toggleCompare(row){
  if(state.compare.includes(row.key))state.compare=state.compare.filter(key=>key!==row.key);
  else if(state.compare.length>=2){document.getElementById("compare-note").textContent="Compare holds two rows. Remove one first.";return;}
  else state.compare.push(row.key);
  document.getElementById("compare-note").textContent="";
  renderExplore();
}
function renderTray(){
  const tray=document.getElementById("compare-tray");tray.replaceChildren();
  tray.hidden=state.compare.length===0;
  if(tray.hidden)return;
  tray.append(h("strong",null,"Compare"));
  state.compare.forEach(key=>{
    const row=ALL_ROWS.find(item=>item.key===key);if(!row)return;
    const chip=h("button","pill",row.label+" ✕");chip.type="button";chip.setAttribute("aria-label","Remove "+row.label+" from compare");
    chip.addEventListener("click",()=>toggleCompare(row));tray.append(chip);
  });
  const go=h("button","btn primary","Compare now");go.type="button";go.disabled=state.compare.length!==2;
  go.addEventListener("click",()=>openCompare(go));tray.append(go);
  const clear=h("button","btn","Clear compare");clear.type="button";
  clear.addEventListener("click",()=>{state.compare=[];renderExplore();});tray.append(clear);
}
function openCompare(opener){
  const rows=state.compare.map(key=>ALL_ROWS.find(row=>row.key===key)).filter(Boolean);
  if(rows.length!==2)return;
  const body=document.getElementById("compare-body");body.replaceChildren();
  const table=h("table","stack");const thead=h("thead");const headRow=h("tr");
  headRow.append(h("th",null,"Field"),h("th",null,rows[0].label),h("th",null,rows[1].label));
  thead.append(headRow);table.append(thead);
  const tbody=h("tbody");
  const fields=[["Type",row=>row.typeLabel],["Group",row=>row.group],["Weekly",row=>fmt(row.weekly)],["All recorded",row=>fmt(row.all)],["Chosen window share",row=>pctText(rowValue(row),rowDenom(row))],["Recorded rows",row=>fmt(row.recordedRows)],["Note",row=>row.note]];
  fields.forEach(pair=>{
    const tr=h("tr");const first=h("td",null,pair[0]);first.dataset.label="Field";
    const a=h("td",null,pair[1](rows[0]));a.dataset.label=rows[0].label;
    const b=h("td",null,pair[1](rows[1]));b.dataset.label=rows[1].label;
    tr.append(first,a,b);tbody.append(tr);
  });
  table.append(tbody);body.append(table);openDialog("compare-dialog",opener);
}
function quickActions(){
  const actions=[];
  [["Overview","overview"],["Breakdowns","breakdowns"],["Coverage","coverage"],["Split out","split"],["Explore","explore"],["Install","install"]].forEach(pair=>{
    actions.push({label:"Go to "+pair[0],run:()=>document.getElementById(pair[1]).scrollIntoView({behavior:"smooth"})});
  });
  PRESETS.forEach(pair=>actions.push({label:"Preset "+pair[1],run:()=>{applyPreset(pair[0]);document.getElementById("explore").scrollIntoView({behavior:"smooth"});}}));
  actions.push({label:"Window Current weekly window",run:()=>setWindow("weekly")});
  actions.push({label:"Window All recorded",run:()=>setWindow("all")});
  ["system","light","dark"].forEach(theme=>actions.push({label:"Theme "+theme[0].toUpperCase()+theme.slice(1),run:()=>setTheme(theme)}));
  ALL_ROWS.slice().sort((a,b)=>((b.all||0)-(a.all||0))).slice(0,8).forEach(row=>{
    actions.push({label:"Row "+row.label,run:()=>openDetails(row,null)});
  });
  return actions;
}
function renderQuick(){
  const query=document.getElementById("quick-search").value.trim().toLowerCase();
  const actions=quickActions().filter(action=>!query||action.label.toLowerCase().includes(query));
  document.getElementById("quick-count").textContent=fmt(actions.length)+" actions";
  const list=document.getElementById("quick-list");list.replaceChildren();
  actions.slice(0,24).forEach(action=>{
    const btn=h("button",null,action.label);btn.type="button";
    btn.addEventListener("click",()=>{closeDialog(document.getElementById("quick-dialog"));action.run();});
    list.append(btn);
  });
  if(actions.length===0)list.append(h("p","muted","No actions match."));
}
function setWindow(name){state.win=name;state.page=1;renderAll();}
function setTheme(theme){
  if(theme==="system")document.documentElement.removeAttribute("data-theme");
  else document.documentElement.dataset.theme=theme;
  document.querySelectorAll("[data-theme-choice]").forEach(btn=>btn.setAttribute("aria-pressed",String(btn.dataset.themeChoice===theme)));
}
function renderNotes(){
  const wrap=document.getElementById("method-notes");wrap.replaceChildren();
  DATA.method_notes.forEach(note=>wrap.append(h("li",null,note)));
  (DATA.warnings||[]).forEach(note=>wrap.append(h("li",null,"Warning. "+note)));
}
function renderAll(){renderHero();renderTiles();renderBreakdowns();renderCoverage();renderSplit();renderPresets();renderExplore();}
function bind(){
  document.querySelectorAll("[data-window]").forEach(btn=>btn.addEventListener("click",()=>setWindow(btn.dataset.window)));
  document.querySelectorAll("[data-theme-choice]").forEach(btn=>btn.addEventListener("click",()=>setTheme(btn.dataset.themeChoice)));
  document.getElementById("quick-open").addEventListener("click",event=>{openDialog("quick-dialog",event.currentTarget);renderQuick();document.getElementById("quick-search").focus();});
  document.getElementById("shortcuts-open").addEventListener("click",event=>openDialog("shortcuts-dialog",event.currentTarget));
  document.querySelectorAll("[data-close]").forEach(btn=>btn.addEventListener("click",()=>closeDialog(btn.closest("dialog"))));
  document.getElementById("quick-search").addEventListener("input",renderQuick);
  document.getElementById("search").addEventListener("input",event=>{state.search=event.target.value;state.page=1;renderExplore();});
  document.getElementById("sort").addEventListener("change",event=>{state.sort=event.target.value;state.page=1;renderExplore();});
  document.getElementById("per-page").addEventListener("change",event=>{state.perPage=event.target.value==="all"?"all":Number(event.target.value);state.page=1;renderExplore();});
  document.getElementById("type-filter").addEventListener("change",event=>{state.type=event.target.value;state.page=1;renderExplore();});
  document.getElementById("avail-filter").addEventListener("change",event=>{state.avail=event.target.value;state.page=1;renderExplore();});
  document.querySelectorAll("[data-density]").forEach(btn=>btn.addEventListener("click",()=>{
    state.density=btn.dataset.density;
    document.querySelectorAll("[data-density]").forEach(item=>item.setAttribute("aria-pressed",String(item===btn)));
    renderExplore();
  }));
  document.querySelectorAll("[data-group]").forEach(btn=>btn.addEventListener("click",()=>{
    state.group=btn.dataset.group;
    document.querySelectorAll("[data-group]").forEach(item=>item.setAttribute("aria-pressed",String(item===btn)));
    renderExplore();
  }));
  const fieldsBtn=document.getElementById("fields-open");const fieldsPanel=document.getElementById("fields-panel");
  fieldsBtn.addEventListener("click",()=>{fieldsPanel.hidden=!fieldsPanel.hidden;fieldsBtn.setAttribute("aria-expanded",String(!fieldsPanel.hidden));});
  document.querySelectorAll("[data-field]").forEach(box=>box.addEventListener("change",()=>{state.fields[box.dataset.field]=box.checked;renderExplore();}));
  document.getElementById("clear-all").addEventListener("click",()=>{clearFilters(true);renderAll();});
  document.getElementById("copy-prompt").addEventListener("click",async()=>{
    const text=document.getElementById("install-prompt").value;const status=document.getElementById("copy-status");
    try{await navigator.clipboard.writeText(text);status.textContent="Prompt copied.";}
    catch(error){document.getElementById("install-prompt").select();status.textContent="Prompt selected. Copy it with your keyboard.";}
  });
  document.addEventListener("keydown",event=>{
    const target=event.target;const typing=target&&(target.tagName==="INPUT"||target.tagName==="TEXTAREA"||target.tagName==="SELECT"||target.isContentEditable);
    if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==="k"){event.preventDefault();openDialog("quick-dialog",null);renderQuick();document.getElementById("quick-search").focus();return;}
    if(typing)return;
    if(event.key==="/"){event.preventDefault();document.getElementById("search").focus();}
    else if(event.key==="?"){openDialog("shortcuts-dialog",null);}
    else if(event.key.toLowerCase()==="n"){state.page+=1;renderExplore();}
    else if(event.key.toLowerCase()==="p"){state.page=Math.max(1,state.page-1);renderExplore();}
  });
}
bind();renderNotes();renderAll();setTheme("system");
"""


INSTALL_PROMPT = """Install the Muse Token Quota Dashboard from this repository.
First inspect and vet the repository code and documentation before running anything, then run its tests.
If it is safe, build my private dashboard from my own verified usage snapshot only.
Invent no token counts, quota limits, percentages or category splits.
Label missing splits as not available, never as zero usage.
Recorded tokens show where work went. They are not quota debit.
Keep my snapshot and generated page private and unpublished.
Use no credentials and make no network calls.
Ask me before any external write or publication."""


def _csp_hash(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def render_dashboard(snapshot: dict[str, Any]) -> str:
    warnings = validate_snapshot(snapshot)
    payload = dict(snapshot)
    payload["warnings"] = warnings
    data_json = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )
    csp = (
        "default-src 'none'; "
        f"style-src {_csp_hash(CSS)}; "
        f"script-src {_csp_hash(JS)}; "
        "img-src data:; base-uri 'none'; form-action 'none'"
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<title>Token and Quota Usage</title>
<style>{CSS}</style>
</head>
<body>
<a class="skip" href="#explore">Skip to explore list</a>
<main>
<header class="bar">
<nav aria-label="Sections">
<a href="#overview">Overview</a><a href="#breakdowns">Breakdowns</a><a href="#coverage">Coverage</a><a href="#split">Split out</a><a href="#explore">Explore</a><a href="#install">Install</a>
</nav>
<div>
<button class="btn" id="quick-open" type="button">Quick jump <kbd>Ctrl K</kbd></button>
<span class="seg" role="group" aria-label="Theme">
<button type="button" data-theme-choice="system" aria-pressed="true">System</button><button type="button" data-theme-choice="light" aria-pressed="false">Light</button><button type="button" data-theme-choice="dark" aria-pressed="false">Dark</button>
</span>
<button class="btn" id="shortcuts-open" type="button">Shortcuts <kbd>?</kbd></button>
</div>
</header>

<section class="card hero" id="overview">
<div>
<p><span class="badge" id="sample-badge" hidden>Sample data</span></p>
<h1 id="hero-title">Quota usage</h1>
<div class="gauge" aria-hidden="true"><div id="gauge-fill"></div></div>
<p id="hero-lede"></p>
<p id="hero-plan"></p>
<p><strong>Recorded tokens show where work went. They are not quota debit.</strong></p>
<div class="seg" role="group" aria-label="Window">
<button type="button" data-window="weekly" aria-pressed="true">Current weekly window</button><button type="button" data-window="all" aria-pressed="false">All recorded</button>
</div>
</div>
<aside class="snapshot" aria-label="Snapshot">
<h2>Snapshot</h2>
<div id="snapshot-rows"></div>
<p class="muted">Quota is the official share. Recorded shares use the denominator named beside them.</p>
</aside>
</section>

<div class="sec-head"><h2>At a glance</h2><p>Select a tile to filter the explore list. Select it again to clear. Tiles overlap and must not be added together.</p></div>
<section class="tiles" id="tiles" aria-label="Summary tiles"></section>

<div class="sec-head" id="breakdowns"><h2>Breakdowns</h2><p>Exact value first. Percent second. Conversation and work type views overlap. Do not add the two views together.</p></div>
<section class="panels">
<div class="card"><h3>By conversation</h3><div id="break-conversations"></div></div>
<div class="card"><h3>By work type</h3><div id="break-work"></div></div>
<div class="card"><h3>Recorded by day</h3><div id="break-daily"></div></div>
</section>

<details class="card">
<summary><span>How quota and recorded tokens differ</span><span>Show</span></summary>
<ul>
<li>Recorded tokens show where work went. They are not quota debit.</li>
<li>Quota is the official share of the allowance used. It is the number at the top.</li>
<li>Recorded input is input tokens in the record set. Large context can repeat on many turns.</li>
<li>Recorded output is output tokens in the record set.</li>
<li>Not linked rows have no chat link in records. Feed, background, voice, mail and some delegated work can sit there.</li>
<li>Scheduled direct worker totals are a floor. Delegated work spawned by a run may not link back.</li>
<li>Phone ledger entries count logged calls only. Caller token use stays not available until records expose it.</li>
<li>Cached input and reasoning stay not available until records expose them. They are never shown as zero usage.</li>
<li>Views overlap. Shares may not sum to 100 after rounding.</li>
</ul>
</details>

<div class="sec-head" id="coverage"><h2>Coverage</h2><p>What records support, and what stays not available. Missing splits are never shown as zero usage.</p></div>
<section class="quality" id="coverage"></section>

<div class="sec-head" id="split"><h2>Split out</h2><p>These panels overlap the main views. Do not add them to the totals above.</p></div>
<section class="panels" id="split-panels"></section>

<div class="sec-head"><h2>Presets</h2><p>One select sets the explore list. Counts use the chosen window.</p></div>
<section class="card"><div class="pills" id="presets"></div></section>

<div class="sec-head" id="explore"><h2>Explore rows</h2><p>Search, sort, filter, group, compare and open details. Print includes every matching row.</p></div>
<section class="card controls" aria-label="Explore controls">
<label class="wide">Search<input id="search" type="search" placeholder="Search rows or use type:chat" autocomplete="off"><span class="hint">Qualifiers type:chat type:work type:job is:weekly is:all is:missing. Multiple words narrow results. Slash focuses search.</span></label>
<label>Sort<select id="sort"><option value="largest">Largest first</option><option value="smallest">Smallest first</option><option value="nameaz">Name A to Z</option><option value="nameza">Name Z to A</option><option value="rows">Rows most first</option></select></label>
<label>Rows per page<select id="per-page"><option value="6">6</option><option value="12" selected>12</option><option value="24">24</option><option value="all">All</option></select></label>
<label>Type<select id="type-filter"><option value="all">All types</option><option value="chat">Chat</option><option value="work">Work type</option><option value="job">Scheduled job</option><option value="split">Split</option></select></label>
<label>Availability<select id="avail-filter"><option value="all">All rows</option><option value="available">Available</option><option value="missing">Not available</option></select></label>
</section>

<div class="toolbar">
<strong id="showing">Showing rows</strong>
<div class="group">
<span class="seg" role="group" aria-label="Density">
<button type="button" data-density="cards" aria-pressed="true">Cards</button><button type="button" data-density="compact" aria-pressed="false">Compact</button><button type="button" data-density="minimal" aria-pressed="false">Minimal</button><button type="button" data-density="table" aria-pressed="false">Table</button>
</span>
<span class="seg" role="group" aria-label="Group by">
<button type="button" data-group="none" aria-pressed="true">None</button><button type="button" data-group="type" aria-pressed="false">Type</button><button type="button" data-group="availability" aria-pressed="false">Availability</button>
</span>
<span class="fields">
<button class="btn" id="fields-open" type="button" aria-expanded="false">Fields</button>
<span class="fields-panel" id="fields-panel" hidden>
<label><input type="checkbox" data-field="share" checked> Share</label>
<label><input type="checkbox" data-field="rows" checked> Rows</label>
<label><input type="checkbox" data-field="notes" checked> Notes</label>
</span>
</span>
<button class="btn" id="clear-all" type="button">Clear all</button>
</div>
</div>
<p class="muted" id="compare-note" role="status"></p>
<div id="pager-top"></div>
<section id="explore-list" aria-label="Matching rows"></section>
<div id="pager-bottom"></div>
<div class="tray" id="compare-tray" hidden></div>
<section class="print-only" id="print-rows"></section>

<section class="card">
<h2>Method and limits</h2>
<ul id="method-notes"></ul>
</section>

<section class="card" id="install">
<h2>Install your own copy</h2>
<p>Anyone can install this dashboard with their own snapshot data. Copy this prompt and send it to your Muse.</p>
<textarea class="prompt" id="install-prompt" readonly aria-label="Install prompt">{INSTALL_PROMPT}</textarea>
<p><button class="btn primary" id="copy-prompt" type="button">Copy prompt</button> <span id="copy-status" role="status"></span></p>
</section>
</main>

<dialog id="details-dialog" aria-labelledby="details-title">
<h2 id="details-title">Details</h2>
<div id="details-body"></div>
<div class="close-row"><button class="btn" type="button" data-close>Close</button></div>
</dialog>
<dialog class="wide" id="compare-dialog" aria-labelledby="compare-title">
<h2 id="compare-title">Compare rows</h2>
<div id="compare-body"></div>
<div class="close-row"><button class="btn" type="button" data-close>Close</button></div>
</dialog>
<dialog id="quick-dialog" aria-labelledby="quick-title">
<h2 id="quick-title">Quick jump</h2>
<input id="quick-search" type="search" placeholder="Search actions" aria-label="Search actions">
<p class="muted" id="quick-count"></p>
<div class="cmd-list" id="quick-list"></div>
<div class="close-row"><button class="btn" type="button" data-close>Close</button></div>
</dialog>
<dialog id="shortcuts-dialog" aria-labelledby="shortcuts-title">
<h2 id="shortcuts-title">Shortcuts</h2>
<ul>
<li><kbd>Ctrl K</kbd> or <kbd>Command K</kbd> opens Quick jump.</li>
<li><kbd>/</kbd> focuses explore search.</li>
<li><kbd>?</kbd> opens shortcuts.</li>
<li><kbd>N</kbd> goes to the next page.</li>
<li><kbd>P</kbd> goes to the previous page.</li>
<li><kbd>Escape</kbd> closes a dialog.</li>
</ul>
<div class="close-row"><button class="btn" type="button" data-close>Close</button></div>
</dialog>

<script type="application/json" id="snapshot-data">{data_json}</script>
<script>{JS}</script>
</body>
</html>
"""


def _atomic_write(path: Path, content: str) -> None:
    if path.is_symlink():
        raise DashboardError("output path is a symbolic link. Refusing to follow it.")
    parent = path.parent if str(path.parent) else Path(".")
    parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=str(parent), prefix=".dashboard-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass  # Temp file already gone. Original error still raises.
        raise


def _guard_alias(input_path: Path | None, output_path: Path) -> None:
    if output_path.is_symlink():
        raise DashboardError("output path is a symbolic link. Refusing to follow it.")
    if input_path is None:
        return
    try:
        same = os.path.samefile(input_path, output_path)
    except OSError:
        same = input_path.resolve() == output_path.resolve()
    if same:
        raise DashboardError("output path is the same file as the input snapshot")


def build(input_path: Path | None, output_path: Path, sample: bool) -> None:
    _guard_alias(input_path, output_path)
    if sample:
        snapshot = json.loads(json.dumps(SAMPLE_SNAPSHOT))
    else:
        if input_path is None:
            raise DashboardError("an input snapshot path is required")
        with input_path.open("rb") as handle:
            raw = handle.read(MAX_SNAPSHOT_BYTES + 1)
        snapshot = load_snapshot_bytes(raw)
    html_text = render_dashboard(snapshot)
    _guard_alias(input_path, output_path)
    _atomic_write(output_path, html_text)


def write_sample(path: Path) -> None:
    _atomic_write(path, json.dumps(SAMPLE_SNAPSHOT, indent=2) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build an offline token and quota usage dashboard from a snapshot JSON file."
    )
    parser.add_argument("--input", type=Path, help="snapshot JSON supplied by the user")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("token-quota-dashboard.html"),
        help="HTML file to write",
    )
    parser.add_argument(
        "--sample",
        action="store_true",
        help="render the synthetic sample snapshot instead of an input file",
    )
    parser.add_argument(
        "--write-sample",
        type=Path,
        help="write the synthetic sample snapshot JSON to this path and exit",
    )
    args = parser.parse_args(argv)
    try:
        if args.write_sample is not None:
            write_sample(args.write_sample)
            print(f"Wrote sample snapshot to {args.write_sample}")
            return 0
        if args.sample and args.input is not None:
            raise DashboardError("use either --sample or --input, not both")
        if not args.sample and args.input is None:
            raise DashboardError("use --input with a snapshot path, or --sample")
        build(args.input, args.output, args.sample)
    except DashboardError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(f"Wrote dashboard to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
