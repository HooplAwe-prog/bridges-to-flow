"""Unit tests for the core logic. Run: pytest -q"""

import os
import tempfile
from pathlib import Path

import pytest

from bridge import data, db, mapping, metrics
from bridge.config import MIN_GROUP_SIZE


@pytest.fixture
def dbpath():
    d = tempfile.mkdtemp()
    p = Path(d) / "t.db"
    db.init(p)
    return p


def test_synthetic_data_is_synthetic():
    rows = data.generate()
    assert len(rows) == 123
    for r in rows:
        emails = [v for v in r["raw_record"].values() if "@" in str(v)]
        assert all(e.endswith("@example.com") for e in emails)
        assert r["applicant_id"].startswith("SYN-")


def test_generation_is_reproducible():
    from datetime import datetime
    now = datetime(2026, 11, 22)
    assert data.generate(now=now) == data.generate(now=now)


def test_mapping_in_sample_and_threshold_routing():
    for src, gold in mapping.gold_mappings().items():
        for f, truth in gold.items():
            assert mapping.suggest(f)[0] == truth, (src, f)


def test_validity_reports_unsafe_misses():
    v = metrics.validity_check()
    assert v["held_out"]["n"] == 12
    # Every wrong held-out suggestion must have been routed to a human.
    assert v["held_out"]["unsafe_misses"] == 0


def test_validate_never_fills_missing():
    rec = {f: "x" for f in mapping.HRIS_FIELDS}
    rec.update(personal_email="a@example.com", start_date="2026-12-01", department="")
    issues = mapping.validate(rec)
    assert any(i["field"] == "department" and i["severity"] == "block" for i in issues)
    assert rec["department"] == ""


def test_validate_flags_duplicates():
    rec = {f: "x" for f in mapping.HRIS_FIELDS}
    rec.update(personal_email="dup@example.com", start_date="2026-12-01")
    issues = mapping.validate(rec, [{"applicant_id": "SYN-9", "email": "DUP@example.com"}], self_id="SYN-1")
    assert any(i["severity"] == "warn" for i in issues)


def test_bad_date_blocks():
    rec = {f: "x" for f in mapping.HRIS_FIELDS}
    rec.update(personal_email="a@example.com", start_date="12/01/2026")
    assert any(i["field"] == "start_date" for i in mapping.validate(rec))


def test_transfer_logs_and_closes(dbpath):
    ready = [r for r in db.applicants(dbpath) if r["stage"] == "Ready for HRIS" and r["status"] == "active"]
    assert ready
    aid = ready[0]["applicant_id"]
    db.transfer(aid, {"legal_first_name": "x"}, "recruiter", path=dbpath)
    assert db.get(aid, dbpath)["status"] == "transferred"
    assert any(a["action"] == "approve_transfer" and a["target"] == aid for a in db.audit(path=dbpath))


def test_audit_log_has_no_names(dbpath):
    r = db.applicants(dbpath)[0]
    db.drop(r["applicant_id"], "recruiter", "test", path=dbpath)
    text = str(db.audit(path=dbpath))
    assert "@example.com" not in text


def test_advance_refuses_to_skip_human_transfer(dbpath):
    ready = [r for r in db.applicants(dbpath) if r["stage"] == "Ready for HRIS"]
    with pytest.raises(ValueError):
        db.advance(ready[0]["applicant_id"], "recruiter", path=dbpath)


def test_delete_and_purge(dbpath):
    aid = db.applicants(dbpath)[0]["applicant_id"]
    assert db.delete([aid], "admin", "test", path=dbpath) == 1
    assert db.get(aid, dbpath) is None
    assert isinstance(db.purge_candidates(path=dbpath), list)


def test_small_groups_suppressed():
    import pandas as pd
    t = pd.DataFrame({"g": ["a", "b"], "records": [MIN_GROUP_SIZE - 1, MIN_GROUP_SIZE + 3], "stalled": [1, 2]})
    s = metrics.suppress_small(t)
    assert "hidden" in str(s.loc[0, "stalled"])
    assert s.loc[1, "stalled"] == 2


def test_fairness_check_finds_planted_pattern():
    df = metrics.enrich(data.generate())
    g, summ = metrics.fairness_check(df, "channel")
    mob = g.set_index("channel").loc["Mobile app"]
    others = g[g["channel"] != "Mobile app"]["incomplete_rate"].max()
    assert mob["incomplete_rate"] > others


# ----------------------------------------------------------------- v1.0 ----
from bridge import auth  # noqa: E402
from bridge.config import STOP_RULE_THRESHOLD  # noqa: E402


def _a_record(dbpath):
    return [r for r in db.applicants(dbpath) if r["status"] == "active"][0]


def test_correction_requires_reason_and_value(dbpath):
    aid = _a_record(dbpath)["applicant_id"]
    with pytest.raises(ValueError):
        db.correct_value(aid, "phone", "555-0100", "  ", "recruiter", path=dbpath)
    with pytest.raises(ValueError):
        db.correct_value(aid, "phone", "", "Typo", "recruiter", path=dbpath)


def test_correction_applies_and_log_has_no_values(dbpath):
    rec = _a_record(dbpath)
    aid = rec["applicant_id"]
    db.correct_value(aid, "job_title", "Benefits Analyst ZZ", "Typo", "recruiter", path=dbpath)
    key = data.SOURCE_SCHEMAS[rec["source_system"]]["job_title"]
    assert db.get(aid, dbpath)["raw_record"][key] == "Benefits Analyst ZZ"
    q = db.corrections("open", path=dbpath)
    assert q[0]["applicant_id"] == aid and q[0]["old_value"] == rec["raw_record"][key]
    text = " ".join(str(v) for e in db.audit(path=dbpath) for v in e.values())
    assert "Benefits Analyst ZZ" not in text and rec["raw_record"][key] not in text


def test_admin_revert_restores_old_value_and_needs_note(dbpath):
    rec = _a_record(dbpath)
    aid = rec["applicant_id"]
    key = data.SOURCE_SCHEMAS[rec["source_system"]]["department"]
    old = rec["raw_record"][key]
    n = db.correct_value(aid, "department", "Wrong Dept", "Applicant asked", "recruiter", kind="appeal", path=dbpath)
    with pytest.raises(ValueError):
        db.resolve_correction(n, "revert", "", "admin", path=dbpath)
    db.resolve_correction(n, "revert", "Checked offer letter", "admin", path=dbpath)
    assert db.get(aid, dbpath)["raw_record"][key] == old
    assert db.corrections("reverted", path=dbpath)[0]["kind"] == "appeal"
    with pytest.raises(ValueError):  # already closed
        db.resolve_correction(n, "confirm", "again", "admin", path=dbpath)


def test_correction_after_transfer_updates_export(dbpath):
    aid = _a_record(dbpath)["applicant_id"]
    db.transfer(aid, {"phone": "555-0101"}, "recruiter", path=dbpath)
    db.correct_value(aid, "phone", "555-0102", "Typo", "recruiter", path=dbpath)
    assert db.hris_export(dbpath)[0]["phone"] == "555-0102"


def test_manager_report_is_queued_and_resolved(dbpath):
    with pytest.raises(ValueError):
        db.report_problem("Stage totals", " ", "manager", path=dbpath)
    n = db.report_problem("Stage totals", "Count looks high", "manager", path=dbpath)
    with pytest.raises(ValueError):
        db.resolve_correction(n, "revert", "note", "admin", path=dbpath)
    db.resolve_correction(n, "resolve", "Duplicate row removed", "admin", path=dbpath)
    assert db.corrections("resolved", path=dbpath)[0]["id"] == n


def test_deleting_a_record_deletes_its_corrections(dbpath):
    aid = _a_record(dbpath)["applicant_id"]
    db.correct_value(aid, "phone", "555-0103", "Typo", "recruiter", path=dbpath)
    db.delete([aid], "admin", "deletion request", path=dbpath)
    assert not [c for c in db.corrections(path=dbpath) if c["applicant_id"] == aid]


def test_pin_hash_round_trip():
    h = auth.hash_pin("482916", iterations=1000)
    assert h.startswith("pbkdf2_sha256$1000$") and "482916" not in h
    assert auth.verify_pin("482916", h)
    assert not auth.verify_pin("482917", h)
    assert not auth.verify_pin("482916", "not-a-hash")
    assert auth.hash_pin("482916", iterations=1000) != h  # salted


def test_lockout_after_max_attempts(dbpath):
    for i in range(4):
        assert db.record_failure("recruiter1", 5, 15, path=dbpath) is False
    assert not db.is_locked("recruiter1", path=dbpath)
    assert db.record_failure("recruiter1", 5, 15, path=dbpath) is True
    assert db.is_locked("recruiter1", path=dbpath)
    db.clear_failures("recruiter1", path=dbpath)
    assert not db.is_locked("recruiter1", path=dbpath)


def test_fairness_stop_rule_needs_two_weeks_in_a_row():
    low, ok = STOP_RULE_THRESHOLD - 0.1, STOP_RULE_THRESHOLD + 0.1
    def h(rows):
        return [{"week": w, "group_by": "branch", "group_name": g, "records": n, "impact_ratio": r,
                 "missing_rate": 0.1} for w, g, n, r in rows]
    one = metrics.consecutive_flags(h([("2026-W49", "East", 25, ok), ("2026-W50", "East", 25, low)]))
    assert not one["fires"].any()
    two = metrics.consecutive_flags(h([("2026-W49", "East", 25, low), ("2026-W50", "East", 25, low)]))
    assert two["fires"].all()
    small = metrics.consecutive_flags(h([("2026-W49", "Tiny", 3, low), ("2026-W50", "Tiny", 3, low)]))
    assert not small["fires"].any()  # groups under the minimum size are never judged
    assert metrics.consecutive_flags([]).empty


def test_seeded_history_has_two_weeks(dbpath):
    weeks = {r["week"] for r in db.check_history(dbpath)}
    assert len(weeks) == 2


def test_second_holdout_is_empty_until_a_peer_writes_it():
    from bridge.holdout_v2 import HOLDOUT_V2
    v = metrics.validity_check()
    assert (v["held_out_v2"] is None) == (not HOLDOUT_V2)
    assert v["held_out"]["accuracy"] < STOP_RULE_THRESHOLD  # matcher unchanged: still 0.67
