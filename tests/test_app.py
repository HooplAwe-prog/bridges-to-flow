"""Click-through tests of the Streamlit UI using streamlit.testing.AppTest."""

import os
import tempfile
from pathlib import Path

import pytest

os.environ["BRIDGES_DB"] = str(Path(tempfile.mkdtemp()) / "ui.db")

from streamlit.testing.v1 import AppTest  # noqa: E402

APP = str(Path(__file__).resolve().parent.parent / "app.py")


def signed_in(role_label):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.radio[0].set_value(role_label).run()
    at.button[0].click().run()
    assert not at.exception, at.exception
    return at


def go(at, page):
    at.sidebar.radio[0].set_value(page).run()
    assert not at.exception, at.exception
    return at


def test_sign_in_page_loads():
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert "Demo mode" in at.info[0].value


@pytest.mark.parametrize("role,pages", [
    ("Recruiter (HR / Talent Acquisition)", ["Pipeline board", "Notices", "Review & transfer", "HRIS export",
                                              "Corrections & appeals", "About & privacy"]),
    ("Hiring manager", ["Team dashboard", "About & privacy"]),
    ("Admin", ["Team dashboard", "Fairness & validity", "Corrections & appeals queue", "Audit log",
               "Data retention", "About & privacy"]),
])
def test_every_page_renders(role, pages):
    at = signed_in(role)
    assert list(at.sidebar.radio[0].options) == pages
    for p in pages:
        go(at, p)


def test_manager_sees_no_names():
    at = go(signed_in("Hiring manager"), "Team dashboard")
    text = " ".join(str(df.value) for df in at.dataframe)
    assert "@example.com" not in text and "Name" not in text


def test_end_to_end_transfer():
    at = go(signed_in("Recruiter (HR / Talent Acquisition)"), "Review & transfer")
    approve = [b for b in at.button if b.label == "Approve transfer"][0]
    assert approve.disabled  # needs the confirmation checkbox first
    # Fill any missing required fields the record has.
    for ti in at.text_input:
        ti.set_value("Supplied by HR")
    at.run()
    at.checkbox[0].check().run()
    approve = [b for b in at.button if b.label == "Approve transfer"][0]
    if not approve.disabled:
        approve.click().run()
        assert not at.exception
        assert any("transferred to the HRIS export" in s.value for s in at.success)


# ----------------------------------------------------------------- v1.0 ----
def test_status_is_beside_id_and_stalled_filter_works():
    at = go(signed_in("Recruiter (HR / Talent Acquisition)"), "Pipeline board")
    cols = list(at.dataframe[0].value.columns)
    assert cols[:2] == ["ID", "Status"]
    [c for c in at.checkbox if c.label == "Stalled only"][0].check().run()
    statuses = at.dataframe[0].value["Status"].tolist()
    assert statuses and all("Stalled" in s for s in statuses)


def test_incomplete_only_filter_works():
    at = go(signed_in("Recruiter (HR / Talent Acquisition)"), "Pipeline board")
    [c for c in at.checkbox if c.label == "Incomplete only"][0].check().run()
    statuses = at.dataframe[0].value["Status"].tolist()
    assert statuses and all("Incomplete" in s for s in statuses)


def test_notices_show_mobile_hint_and_reminder():
    at = go(signed_in("Recruiter (HR / Talent Acquisition)"), "Notices")
    assert any("Mobile hint" in i.value for i in at.info)
    [b for b in at.button if b.label == "Send completion reminder"][0].click().run()
    assert not at.exception
    assert any("Reminder recorded" in s.value for s in at.success)


def test_correction_needs_reason_note_and_reaches_admin_queue():
    at = go(signed_in("Recruiter (HR / Talent Acquisition)"), "Corrections & appeals")
    [t for t in at.text_input if t.label == "Corrected value"][0].set_value("555-0199").run()
    [s for s in at.selectbox if s.label == "Reason"][0].set_value("Other").run()
    [b for b in at.button if b.label == "Save correction"][0].click().run()
    assert any("Add a note" in e.value for e in at.error)  # Other needs a note
    [s for s in at.selectbox if s.label == "Reason"][0].set_value("Typo or entry error").run()
    [b for b in at.button if b.label == "Save correction"][0].click().run()
    assert not at.exception
    assert any("sent to the queue" in s.value for s in at.success)

    admin = go(signed_in("Admin"), "Corrections & appeals queue")
    assert any("Correction" in e.label for e in admin.expander)


def test_manager_can_report_a_data_problem():
    at = go(signed_in("Hiring manager"), "Team dashboard")
    at.text_area(key="problem_desc").set_value("Finance approval count looks too high for East.").run()
    [b for b in at.button if b.label == "Send report"][0].click().run()
    assert not at.exception
    assert any("Corrections & appeals queue" in s.value for s in at.success)


def test_admin_checks_show_weekly_history_and_holdout_slot():
    at = go(signed_in("Admin"), "Fairness & validity")
    assert any("Second held-out set" in i.value for i in at.info)
    labels = [b.label for b in at.button]
    assert any(l.startswith("Record this week's check") for l in labels)


def _pin_app(users):
    at = AppTest.from_file(APP, default_timeout=30)
    at.secrets["DEMO_MODE"] = "false"
    at.secrets["USERS"] = users
    return at.run()


def test_pin_mode_signs_in_with_hashed_pin():
    from bridge.auth import hash_pin
    at = _pin_app({"recruiter9": {"role": "recruiter", "pin_hash": hash_pin("246810", iterations=1000)}})
    assert not at.info  # no demo banner
    at.text_input[0].set_value("recruiter9")
    at.text_input[1].set_value("246810")
    at.button[0].click().run()
    assert not at.exception
    assert "Pipeline board" in at.sidebar.radio[0].options


def test_pin_mode_locks_after_five_wrong_tries():
    from bridge.auth import hash_pin
    at = _pin_app({"admin9": {"role": "admin", "pin_hash": hash_pin("135791", iterations=1000)}})
    for _ in range(5):
        at.text_input[0].set_value("admin9")
        at.text_input[1].set_value("000000")
        at.button[0].click().run()
    # Even the right PIN is refused while locked.
    at.text_input[1].set_value("135791")
    at.button[0].click().run()
    assert any("locked" in e.value for e in at.error)
    assert "role" not in at.session_state
