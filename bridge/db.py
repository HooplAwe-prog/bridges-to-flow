"""SQLite storage and audit log.

Tables
  applicants  one row per synthetic application (raw ATS record kept as JSON)
  hris_export records a human approved for transfer, in HRIS field names
  audit_log   timestamped events: who (role), what, which record
  corrections value corrections, applicant appeals, and manager data-problem
              reports, with who raised them and how an admin resolved them
  check_history weekly fairness-check results, so a stop rule can require
              two weekly checks in a row
  sign_in_attempts failed PIN attempts per user name, for the lockout

The audit log stores applicant IDs only, never names or emails, so the log
can be kept longer than the records themselves.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from . import data
from .config import RETENTION_DAYS, STAGES

DEFAULT_PATH = Path(os.environ.get("BRIDGES_DB", Path(__file__).resolve().parent.parent / "data" / "bridges.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS applicants (
    applicant_id TEXT PRIMARY KEY,
    source_system TEXT NOT NULL,
    branch TEXT NOT NULL,
    channel TEXT NOT NULL,
    stage TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active','dropped','transferred')),
    application_complete INTEGER NOT NULL,
    applied_at TEXT NOT NULL,
    stage_entered_at TEXT NOT NULL,
    closed_at TEXT,
    raw_record TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hris_export (
    applicant_id TEXT PRIMARY KEY,
    approved_by_role TEXT NOT NULL,
    approved_at TEXT NOT NULL,
    record TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    role TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('correction','appeal','data_problem')),
    applicant_id TEXT,
    field TEXT,
    old_value TEXT,
    new_value TEXT,
    reason TEXT NOT NULL,
    raised_by_role TEXT NOT NULL,
    raised_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open','confirmed','reverted','resolved')),
    resolved_by_role TEXT,
    resolved_at TEXT,
    resolution_note TEXT
);
CREATE TABLE IF NOT EXISTS check_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week TEXT NOT NULL,
    group_by TEXT NOT NULL,
    group_name TEXT NOT NULL,
    records INTEGER NOT NULL,
    impact_ratio REAL,
    missing_rate REAL,
    recorded_at TEXT NOT NULL,
    UNIQUE (week, group_by, group_name)
);
CREATE TABLE IF NOT EXISTS sign_in_attempts (
    username TEXT PRIMARY KEY,
    failures INTEGER NOT NULL,
    locked_until TEXT
);
"""


@contextmanager
def connect(path: Path | str = DEFAULT_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init(path: Path | str = DEFAULT_PATH, reseed: bool = False) -> None:
    """Create tables; seed synthetic data if empty (or if reseed=True)."""
    with connect(path) as c:
        c.executescript(SCHEMA)
        if reseed:
            c.executescript("DELETE FROM applicants; DELETE FROM hris_export; DELETE FROM audit_log; "
                            "DELETE FROM corrections; DELETE FROM check_history; DELETE FROM sign_in_attempts;")
        if c.execute("SELECT COUNT(*) FROM applicants").fetchone()[0] == 0:
            for r in data.generate():
                c.execute(
                    "INSERT INTO applicants VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (r["applicant_id"], r["source_system"], r["branch"], r["channel"],
                     r["stage"], r["status"], r["application_complete"], r["applied_at"],
                     r["stage_entered_at"], r["closed_at"], json.dumps(r["raw_record"])),
                )
            _log(c, "system", "seed", None, "Loaded synthetic demo data")
            seeded = True
        else:
            seeded = False
    if seeded:
        _seed_check_history(path)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _log(c: sqlite3.Connection, role: str, action: str, target: str | None, detail: str = "") -> None:
    c.execute("INSERT INTO audit_log (ts, role, action, target, detail) VALUES (?,?,?,?,?)",
              (_now(), role, action, target, detail))


def log(role: str, action: str, target: str | None = None, detail: str = "", path=DEFAULT_PATH) -> None:
    with connect(path) as c:
        _log(c, role, action, target, detail)


def applicants(path=DEFAULT_PATH) -> list[dict]:
    with connect(path) as c:
        rows = c.execute("SELECT * FROM applicants ORDER BY applicant_id").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["raw_record"] = json.loads(d["raw_record"])
        out.append(d)
    return out


def get(applicant_id: str, path=DEFAULT_PATH) -> dict | None:
    with connect(path) as c:
        r = c.execute("SELECT * FROM applicants WHERE applicant_id=?", (applicant_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["raw_record"] = json.loads(d["raw_record"])
    return d


def advance(applicant_id: str, role: str, path=DEFAULT_PATH) -> str:
    """Move a record one stage forward (a human action). Returns the new stage."""
    with connect(path) as c:
        stage = c.execute("SELECT stage FROM applicants WHERE applicant_id=?", (applicant_id,)).fetchone()[0]
        i = STAGES.index(stage)
        if i >= STAGES.index("Ready for HRIS"):
            raise ValueError("Use the HRIS transfer step to move past 'Ready for HRIS'.")
        new = STAGES[i + 1]
        c.execute("UPDATE applicants SET stage=?, stage_entered_at=? WHERE applicant_id=?",
                  (new, _now(), applicant_id))
        _log(c, role, "advance_stage", applicant_id, f"{stage} -> {new}")
    return new


def drop(applicant_id: str, role: str, reason: str, path=DEFAULT_PATH) -> None:
    with connect(path) as c:
        c.execute("UPDATE applicants SET status='dropped', closed_at=? WHERE applicant_id=?",
                  (_now(), applicant_id))
        _log(c, role, "drop_application", applicant_id, reason)


def keep_open(applicant_id: str, role: str, path=DEFAULT_PATH) -> None:
    """HR reviewed a stall notice and chose to keep the application open."""
    with connect(path) as c:
        c.execute("UPDATE applicants SET stage_entered_at=? WHERE applicant_id=?", (_now(), applicant_id))
        _log(c, role, "keep_open", applicant_id, "Reviewed notice; timer reset")


def transfer(applicant_id: str, hris_record: dict, role: str, path=DEFAULT_PATH) -> None:
    """Write a human-approved record to the HRIS export and close it."""
    with connect(path) as c:
        c.execute("INSERT OR REPLACE INTO hris_export VALUES (?,?,?,?)",
                  (applicant_id, role, _now(), json.dumps(hris_record)))
        c.execute("UPDATE applicants SET stage='Transferred', status='transferred', "
                  "stage_entered_at=?, closed_at=? WHERE applicant_id=?",
                  (_now(), _now(), applicant_id))
        _log(c, role, "approve_transfer", applicant_id, "Human-approved ATS -> HRIS transfer")


def hris_export(path=DEFAULT_PATH) -> list[dict]:
    with connect(path) as c:
        rows = c.execute("SELECT * FROM hris_export ORDER BY approved_at DESC").fetchall()
    return [{**json.loads(r["record"]), "applicant_id": r["applicant_id"],
             "approved_by_role": r["approved_by_role"], "approved_at": r["approved_at"]} for r in rows]


def audit(limit: int = 500, path=DEFAULT_PATH) -> list[dict]:
    with connect(path) as c:
        return [dict(r) for r in c.execute(
            "SELECT ts, role, action, target, detail FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))]


def purge_candidates(now: datetime | None = None, path=DEFAULT_PATH) -> list[str]:
    now = now or datetime.now()
    cutoff = (now - timedelta(days=RETENTION_DAYS)).isoformat(timespec="seconds")
    with connect(path) as c:
        return [r[0] for r in c.execute(
            "SELECT applicant_id FROM applicants WHERE status != 'active' AND closed_at IS NOT NULL "
            "AND closed_at < ?", (cutoff,))]


def delete(applicant_ids: list[str], role: str, reason: str, path=DEFAULT_PATH) -> int:
    """Hard-delete records (retention purge or a deletion request)."""
    with connect(path) as c:
        n = 0
        for aid in applicant_ids:
            n += c.execute("DELETE FROM applicants WHERE applicant_id=?", (aid,)).rowcount
            c.execute("DELETE FROM hris_export WHERE applicant_id=?", (aid,))
            # Corrections hold old/new values, so they go with the record.
            c.execute("DELETE FROM corrections WHERE applicant_id=?", (aid,))
        _log(c, role, "delete_records", ",".join(applicant_ids)[:500], f"{n} deleted; {reason}")
    return n


# --------------------------------------------------------------------------- #
# Corrections & appeals (v1.0)
# --------------------------------------------------------------------------- #
def _field_key(record: dict, field: str) -> str:
    """Name of the canonical HRIS field in this record's source schema."""
    return data.SOURCE_SCHEMAS[record["source_system"]][field]


def correct_value(applicant_id: str, field: str, new_value: str, reason: str, role: str,
                  kind: str = "correction", path=DEFAULT_PATH) -> int:
    """A recruiter corrects one value. A reason is required.

    The change applies at once (the recruiter is allowed to edit records) and
    goes into the Corrections & appeals queue, where an admin confirms it or
    reverts it. kind='appeal' marks a correction the applicant asked for.
    The audit log records the field and the reason category, never the values.
    """
    reason = (reason or "").strip()
    new_value = (new_value or "").strip()
    if not reason:
        raise ValueError("A reason is required for every correction.")
    if not new_value:
        raise ValueError("Enter the corrected value. The system never fills in a value itself.")
    if kind not in ("correction", "appeal"):
        raise ValueError("kind must be 'correction' or 'appeal'")
    rec = get(applicant_id, path)
    if rec is None:
        raise ValueError(f"No record {applicant_id}")
    key = _field_key(rec, field)
    old = rec["raw_record"].get(key, "")
    rec["raw_record"][key] = new_value
    with connect(path) as c:
        c.execute("UPDATE applicants SET raw_record=? WHERE applicant_id=?",
                  (json.dumps(rec["raw_record"]), applicant_id))
        ex = c.execute("SELECT record FROM hris_export WHERE applicant_id=?", (applicant_id,)).fetchone()
        if ex:  # already transferred: keep the export in step
            r = json.loads(ex["record"])
            r[field] = new_value
            c.execute("UPDATE hris_export SET record=? WHERE applicant_id=?", (json.dumps(r), applicant_id))
        cur = c.execute(
            "INSERT INTO corrections (kind, applicant_id, field, old_value, new_value, reason, raised_by_role, "
            "raised_at, status) VALUES (?,?,?,?,?,?,?,?, 'open')",
            (kind, applicant_id, field, str(old), new_value, reason, role, _now()))
        _log(c, role, "correct_value" if kind == "correction" else "appeal_correction", applicant_id,
             f"field={field}; queue #{cur.lastrowid}")
        return cur.lastrowid


def report_problem(area: str, description: str, role: str, path=DEFAULT_PATH) -> int:
    """A hiring manager reports a data problem about a stage, branch, or the dashboard.

    Managers never see individual applicants, so the report names an area, not a person.
    """
    description = (description or "").strip()
    if not description:
        raise ValueError("Describe the problem.")
    with connect(path) as c:
        cur = c.execute(
            "INSERT INTO corrections (kind, field, reason, raised_by_role, raised_at, status) "
            "VALUES ('data_problem',?,?,?,?, 'open')", (area, description, role, _now()))
        _log(c, role, "report_data_problem", None, f"area={area}; queue #{cur.lastrowid}")
        return cur.lastrowid


def corrections(status: str | None = None, path=DEFAULT_PATH) -> list[dict]:
    q = "SELECT * FROM corrections"
    args: tuple = ()
    if status:
        q += " WHERE status=?"
        args = (status,)
    with connect(path) as c:
        return [dict(r) for r in c.execute(q + " ORDER BY id DESC", args)]


def resolve_correction(item_id: int, action: str, note: str, role: str, path=DEFAULT_PATH) -> None:
    """Admin closes a queue item: 'confirm' or 'revert' a correction, or 'resolve' a report.

    A note is required so every decision has a recorded reason.
    """
    note = (note or "").strip()
    if not note:
        raise ValueError("A resolution note is required.")
    with connect(path) as c:
        it = c.execute("SELECT * FROM corrections WHERE id=?", (item_id,)).fetchone()
        if it is None or it["status"] != "open":
            raise ValueError("That item is not open.")
        if it["kind"] == "data_problem":
            if action != "resolve":
                raise ValueError("Data-problem reports can only be resolved.")
            status = "resolved"
        elif action == "confirm":
            status = "confirmed"
        elif action == "revert":
            status = "reverted"
            row = c.execute("SELECT source_system, raw_record FROM applicants WHERE applicant_id=?",
                            (it["applicant_id"],)).fetchone()
            if row:
                raw = json.loads(row["raw_record"])
                raw[data.SOURCE_SCHEMAS[row["source_system"]][it["field"]]] = it["old_value"]
                c.execute("UPDATE applicants SET raw_record=? WHERE applicant_id=?",
                          (json.dumps(raw), it["applicant_id"]))
            ex = c.execute("SELECT record FROM hris_export WHERE applicant_id=?", (it["applicant_id"],)).fetchone()
            if ex:
                r = json.loads(ex["record"])
                r[it["field"]] = it["old_value"]
                c.execute("UPDATE hris_export SET record=? WHERE applicant_id=?", (json.dumps(r), it["applicant_id"]))
        else:
            raise ValueError("action must be confirm, revert, or resolve")
        c.execute("UPDATE corrections SET status=?, resolved_by_role=?, resolved_at=?, resolution_note=? "
                  "WHERE id=?", (status, role, _now(), note, item_id))
        _log(c, role, f"queue_{status}", it["applicant_id"], f"queue #{item_id}")


def send_reminder(applicant_id: str, role: str, path=DEFAULT_PATH) -> None:
    """Record that HR sent a completion reminder (simulated; no message leaves the app)."""
    with connect(path) as c:
        _log(c, role, "send_reminder", applicant_id, "Completion reminder (simulated)")


# --------------------------------------------------------------------------- #
# Weekly fairness-check history (v1.0)
# --------------------------------------------------------------------------- #
def record_checks(week: str, results: dict[str, "object"], role: str = "system", path=DEFAULT_PATH) -> int:
    """Store one week's fairness check. results maps group_by -> DataFrame from metrics.fairness_check."""
    n = 0
    with connect(path) as c:
        for by, g in results.items():
            for _, r in g.iterrows():
                c.execute(
                    "INSERT OR REPLACE INTO check_history (week, group_by, group_name, records, impact_ratio, "
                    "missing_rate, recorded_at) VALUES (?,?,?,?,?,?,?)",
                    (week, by, str(r[by]), int(r["records"]),
                     None if r["impact_ratio"] is None else float(r["impact_ratio"]),
                     float(r["incomplete_rate"]), _now()))
                n += 1
        _log(c, role, "record_weekly_check", None, f"week {week}")
    return n


def check_history(path=DEFAULT_PATH) -> list[dict]:
    with connect(path) as c:
        return [dict(r) for r in c.execute(
            "SELECT week, group_by, group_name, records, impact_ratio, missing_rate FROM check_history "
            "ORDER BY week, group_by, group_name")]


def _seed_check_history(path) -> None:
    """Give the demo a previous week, computed from the same synthetic data as of 7 days ago."""
    from . import metrics  # local import: metrics imports nothing from db
    now = datetime.now()
    rows = applicants(path)
    for when in (now - timedelta(days=7), now):
        df = metrics.enrich(rows, now=when)
        week = metrics.week_label(when)
        record_checks(week, {by: metrics.fairness_check(df, by)[0] for by in ("channel", "branch")},
                      role="system", path=path)


# --------------------------------------------------------------------------- #
# Sign-in lockout (v1.0, PIN mode only)
# --------------------------------------------------------------------------- #
def lock_status(username: str, path=DEFAULT_PATH) -> tuple[int, str | None]:
    with connect(path) as c:
        r = c.execute("SELECT failures, locked_until FROM sign_in_attempts WHERE username=?",
                      (username,)).fetchone()
    return (r["failures"], r["locked_until"]) if r else (0, None)


def is_locked(username: str, now: datetime | None = None, path=DEFAULT_PATH) -> bool:
    _, until = lock_status(username, path)
    return bool(until) and datetime.fromisoformat(until) > (now or datetime.now())


def record_failure(username: str, max_attempts: int, lock_minutes: int, path=DEFAULT_PATH) -> bool:
    """Count a failed PIN. Returns True if this failure locks the account."""
    failures, _ = lock_status(username, path)
    failures += 1
    locked = failures >= max_attempts
    until = (datetime.now() + timedelta(minutes=lock_minutes)).isoformat(timespec="seconds") if locked else None
    with connect(path) as c:
        c.execute("INSERT OR REPLACE INTO sign_in_attempts VALUES (?,?,?)",
                  (username, 0 if locked else failures, until))
        _log(c, "unknown", "sign_in_locked" if locked else "sign_in_failed", None, f"user={username}")
    return locked


def clear_failures(username: str, path=DEFAULT_PATH) -> None:
    with connect(path) as c:
        c.execute("DELETE FROM sign_in_attempts WHERE username=?", (username,))
