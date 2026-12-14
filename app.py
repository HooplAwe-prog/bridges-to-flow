"""Bridges to Flow: ATS -> HRIS handoff prototype (Milestone 4, v1.0).

Run locally:  streamlit run app.py
All data is synthetic. See README.md.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from bridge import __version__, auth, db, mapping, metrics
from bridge.config import (CORRECTION_REASONS, INCOMPLETE_NOTICE_DAYS, MAPPING_CONFIDENCE_THRESHOLD,
                           MIN_GROUP_SIZE, PIN_LOCK_MINUTES, PIN_MAX_ATTEMPTS, RETENTION_DAYS, ROLES,
                           STAGES, STOP_RULE_THRESHOLD, STOP_RULES)
from bridge.data import REQUIRED_FIELDS, SOURCE_SCHEMAS

st.set_page_config(page_title="Bridges to Flow", page_icon="🌉", layout="wide")
db.init()


# --------------------------------------------------------------------------- #
# Access gate
# --------------------------------------------------------------------------- #
def _secret(key, default=None):
    try:
        return st.secrets.get(key, default)
    except Exception:  # no secrets file: local dev or public demo
        return default


DEMO_MODE = str(_secret("DEMO_MODE", "true")).lower() != "false"


ROLE_LABELS = {v: k for k, v in ROLES.items()}


def sign_in() -> None:
    st.title("🌉 Bridges to Flow")
    st.write("A prototype that helps HR move approved applicants from the applicant tracking "
             "system (ATS) into the HR information system (HRIS) without retyping, while a person "
             "approves every transfer.")
    if DEMO_MODE:
        st.info("**Demo mode.** All records are synthetic (invented people, example.com emails). "
                "No passcode is needed: choose a role to see what that role can see.")
        role_label = st.radio("Sign in as", list(ROLES), index=0)
        if st.button("Continue", type="primary"):
            st.session_state.role = ROLES[role_label]
            st.session_state.role_label = role_label
            db.log(ROLES[role_label], "sign_in", detail="demo")
            st.rerun()
        return

    # PIN mode: each person has a user name and a PIN; the role comes from secrets.
    st.caption(f"Sign in with your user name and PIN. After {PIN_MAX_ATTEMPTS} wrong tries a user name "
               f"is locked for {PIN_LOCK_MINUTES} minutes.")
    user = st.text_input("User name").strip().lower()
    pin = st.text_input("PIN", type="password")
    if st.button("Sign in", type="primary"):
        users = _secret("USERS", {}) or {}
        if not user or not pin:
            st.error("Enter your user name and PIN.")
        elif db.is_locked(user):
            st.error(f"Too many wrong tries. This user name is locked for up to {PIN_LOCK_MINUTES} minutes. "
                     "Ask your administrator if you need access sooner.")
        else:
            entry = users.get(user)
            ok = bool(entry) and entry.get("role") in ROLE_LABELS and auth.verify_pin(pin, entry.get("pin_hash", ""))
            if ok:
                db.clear_failures(user)
                st.session_state.role = entry["role"]
                st.session_state.role_label = ROLE_LABELS[entry["role"]]
                db.log(entry["role"], "sign_in", detail=f"pin; user={user}")
                st.rerun()
            else:
                locked = db.record_failure(user, PIN_MAX_ATTEMPTS, PIN_LOCK_MINUTES)
                # Same message whether the user name or the PIN was wrong.
                st.error("Locked after too many wrong tries." if locked else
                         "That user name and PIN didn't match. Ask your administrator for access.")


if "role" not in st.session_state:
    sign_in()
    st.stop()

ROLE = st.session_state.role


def log_view(page: str) -> None:
    seen = st.session_state.setdefault("_viewed", set())
    if page not in seen:
        seen.add(page)
        db.log(ROLE, "view", detail=page)


def status_text(row) -> str:
    """Status in words (not color alone) for accessibility."""
    if row["status"] == "dropped":
        return "Dropped"
    if row["status"] == "transferred":
        return "Transferred"
    flags = []
    if row.get("incomplete_notice"):
        flags.append(f"Incomplete {row['days_since_applied']} days")
    if row["stalled"]:
        flags.append(f"Stalled: {row['days_in_stage']} d (target {int(row['sla_days'])} d)")
    return "⚠ " + " · ".join(flags) if flags else "On track"


def load() -> tuple[list[dict], pd.DataFrame, dict]:
    rows = db.applicants()
    df = metrics.enrich(rows)
    names = {r["applicant_id"]: r["raw_record"] for r in rows}
    return rows, df, names


def person_fields(raw: dict, source: str) -> dict:
    """Pull name/job from a raw record regardless of its source schema."""
    m = SOURCE_SCHEMAS[source]
    return {k: raw.get(m[k], "") for k in ("legal_first_name", "legal_last_name", "personal_email", "job_title")}


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #
def page_pipeline():
    log_view("Pipeline board")
    st.header("Pipeline board")
    st.caption("Every active application, its stage, and whether it has waited longer than the target "
               "for that stage. Moving a record forward is always a human action.")
    rows, df, raw = load()
    src = {r["applicant_id"]: r["source_system"] for r in rows}
    p = pd.DataFrame([person_fields(raw[a], src[a]) for a in df["applicant_id"]])
    view = pd.concat([df.reset_index(drop=True), p], axis=1)
    view["name"] = view["legal_first_name"] + " " + view["legal_last_name"]
    view["status_label"] = view.apply(status_text, axis=1)

    c1, c2 = st.columns(2)
    stage_f = c1.multiselect("Stage", STAGES[:-1])
    branch_f = c2.multiselect("Branch", sorted(view["branch"].unique()))
    c3, c4, c5 = st.columns(3)
    only_stalled = c3.checkbox("Stalled only", help="Waiting longer than the target for its stage")
    only_incomplete = c4.checkbox("Incomplete only", help=f"Application incomplete for {INCOMPLETE_NOTICE_DAYS}+ days")
    show_closed = c5.checkbox("Include dropped / transferred")
    v = view if show_closed else view[view["status"] == "active"]
    if stage_f:
        v = v[v["stage"].isin(stage_f)]
    if branch_f:
        v = v[v["branch"].isin(branch_f)]
    if only_stalled or only_incomplete:
        keep = pd.Series(False, index=v.index)
        if only_stalled:
            keep |= v["stalled"].astype(bool)
        if only_incomplete:
            keep |= v["incomplete_notice"].astype(bool)
        v = v[keep]

    st.write(f"Showing **{len(v)}** records.")
    st.dataframe(
        v[["applicant_id", "status_label", "name", "stage", "days_in_stage", "job_title", "branch", "channel"]]
        .rename(columns={"applicant_id": "ID", "status_label": "Status", "name": "Name", "job_title": "Job",
                         "branch": "Branch", "channel": "Channel", "stage": "Stage",
                         "days_in_stage": "Days in stage"}),
        hide_index=True, width="stretch")

    st.subheader("Move a record to the next stage")
    movable = v[(v["status"] == "active") & (v["stage"] != "Ready for HRIS") & (v["application_complete"] == 1)]
    if movable.empty:
        st.write("No records in this view can be moved forward. Incomplete applications must be "
                 "completed first; 'Ready for HRIS' records go to **Review & transfer**.")
        return
    pick = st.selectbox("Record", movable["applicant_id"],
                        format_func=lambda a: f"{a} · {movable.set_index('applicant_id').loc[a, 'name']} · "
                                              f"{movable.set_index('applicant_id').loc[a, 'stage']}")
    cur = movable.set_index("applicant_id").loc[pick, "stage"]
    nxt = STAGES[STAGES.index(cur) + 1]
    if st.button(f"Move {pick} from '{cur}' to '{nxt}'"):
        db.advance(pick, ROLE)
        st.success(f"{pick} moved to {nxt}. This action was logged.")
        st.rerun()


def page_notices():
    log_view("Notices")
    st.header("Notices")
    st.caption("The system flags records; a person decides what happens. Nothing is dropped automatically.")
    rows, df, raw = load()
    src = {r["applicant_id"]: r["source_system"] for r in rows}

    inc = df[df["incomplete_notice"]]
    st.subheader(f"Incomplete applications ({len(inc)})")
    st.write(f"These applications have been incomplete for {INCOMPLETE_NOTICE_DAYS}+ days.")
    act = df[df["status"] == "active"]
    miss = (1 - act.groupby("channel")["application_complete"].mean()).sort_values(ascending=False)
    if "Mobile app" in miss.index:
        others = miss.drop("Mobile app")
        st.info(f"**Mobile hint.** Mobile-app applications are missing fields more often "
                f"({miss['Mobile app']:.0%} vs {others.min():.0%}–{others.max():.0%} for other channels). "
                "A completion reminder links the applicant to the full web form, where every field shows.")
    for _, r in inc.iterrows():
        pf = person_fields(raw[r["applicant_id"]], src[r["applicant_id"]])
        schema = SOURCE_SCHEMAS[src[r["applicant_id"]]]
        missing = [f for f in REQUIRED_FIELDS if not raw[r["applicant_id"]].get(schema[f])]
        with st.expander(f"{r['applicant_id']} · {pf['legal_first_name']} {pf['legal_last_name']} · "
                         f"incomplete for {r['days_since_applied']} days"):
            st.write(f"This application has not been completed since it was started "
                     f"{r['days_since_applied']} days ago.")
            st.write("Missing: " + ", ".join(f.replace("_", " ") for f in missing))
            if r["channel"] == "Mobile app":
                st.caption("Started in the mobile app: the reminder suggests finishing on the web form.")
            c1, c2 = st.columns(2)
            if c1.button("Send completion reminder", key=f"remind_{r['applicant_id']}"):
                db.send_reminder(r["applicant_id"], ROLE)
                st.success("Reminder recorded (simulated: no message leaves this prototype).")
            if c1.button("Keep open and remind later", key=f"keep_{r['applicant_id']}"):
                db.keep_open(r["applicant_id"], ROLE)
                st.rerun()
            reason = c2.selectbox("Reason to drop", ["Applicant did not respond", "Applicant withdrew",
                                                     "Position filled", "Other"], key=f"rsn_{r['applicant_id']}")
            if c2.button("Drop application", key=f"drop_{r['applicant_id']}"):
                db.drop(r["applicant_id"], ROLE, reason)
                st.rerun()

    st.subheader(f"Stalled at a stage ({int(df['stalled'].sum())})")
    stalled = df[df["stalled"] & ~df["incomplete_notice"]].sort_values("days_in_stage", ascending=False)
    st.dataframe(stalled[["applicant_id", "stage", "branch", "days_in_stage", "sla_days"]]
                 .rename(columns={"applicant_id": "ID", "stage": "Stage", "branch": "Branch",
                                  "days_in_stage": "Days in stage", "sla_days": "Target days"}),
                 hide_index=True, width="stretch")


def page_transfer():
    log_view("Review & transfer")
    st.header("Review & transfer to HRIS")
    st.caption("The system suggests how each ATS field maps to the HRIS. You confirm or change every "
               "mapping, supply anything missing, and approve. The system never invents a value.")
    rows, df, raw = load()
    ready = [r for r in rows if r["stage"] == "Ready for HRIS" and r["status"] == "active"]
    if not ready:
        st.success("No records are waiting for transfer.")
        return
    by_id = {r["applicant_id"]: r for r in ready}
    pick = st.selectbox("Record ready for HRIS", list(by_id),
                        format_func=lambda a: f"{a} · {by_id[a]['source_system']}")
    rec = by_id[pick]

    st.markdown(f"**Step 1. Check the field mapping** (source: {rec['source_system']})")
    sugg = pd.DataFrame(mapping.suggest_mapping(list(rec["raw_record"])))
    sugg["value"] = sugg["source_field"].map(rec["raw_record"])
    sugg["review"] = sugg["needs_review"].map({True: "⚠ Check this one", False: "Looks right"})
    edited = st.data_editor(
        sugg[["source_field", "value", "suggested_hris_field", "confidence", "review"]],
        column_config={
            "source_field": st.column_config.TextColumn("ATS field", disabled=True),
            "value": st.column_config.TextColumn("Value", disabled=True),
            "suggested_hris_field": st.column_config.SelectboxColumn(
                "HRIS field (you can change it)", options=list(mapping.HRIS_FIELDS), required=True),
            "confidence": st.column_config.NumberColumn("Confidence", format="%.2f", disabled=True),
            "review": st.column_config.TextColumn("Review", disabled=True),
        },
        hide_index=True, width="stretch", key=f"map_{pick}")
    st.caption(f"Suggestions under {MAPPING_CONFIDENCE_THRESHOLD:.2f} confidence are marked for review.")

    confirmed = dict(zip(edited["source_field"], edited["suggested_hris_field"]))
    dupes = [t for t in set(confirmed.values()) if list(confirmed.values()).count(t) > 1]
    if dupes:
        st.error("Two ATS fields point to the same HRIS field: " + ", ".join(dupes) + ". Fix the mapping above.")
        return

    hris = mapping.apply_mapping(rec["raw_record"], confirmed)

    st.markdown("**Step 2. Fix anything flagged**")
    others = [{"applicant_id": r["applicant_id"],
               "email": mapping.apply_mapping(r["raw_record"],
                                              {k: mapping.suggest(k)[0] for k in r["raw_record"]})["personal_email"]}
              for r in rows if r["status"] != "dropped"]
    issues = mapping.validate(hris, others, self_id=pick)
    for f in [i["field"] for i in issues if i["severity"] == "block" and "Missing" in i["message"]]:
        val = st.text_input(f"Enter {f.replace('_', ' ')} (from the applicant or hiring file)", key=f"fix_{pick}_{f}")
        if val.strip():
            hris[f] = val.strip()
    issues = mapping.validate(hris, others, self_id=pick)
    blocks = [i for i in issues if i["severity"] == "block"]
    warns = [i for i in issues if i["severity"] == "warn"]
    if not issues:
        st.success("No problems found.")
    for i in blocks:
        st.error(f"**{i['field'].replace('_', ' ')}:** {i['message']}")
    for i in warns:
        st.warning(f"**{i['field'].replace('_', ' ')}:** {i['message']}")

    st.markdown("**Step 3. Approve**")
    with st.expander("Preview the HRIS record"):
        st.json(hris)
    ok = st.checkbox("I checked each mapping and value, and this applicant is approved to move to the HRIS.",
                     key=f"ok_{pick}")
    if st.button("Approve transfer", type="primary", disabled=bool(blocks) or not ok):
        db.transfer(pick, hris, ROLE)
        st.success(f"{pick} was transferred to the HRIS export. The approval was logged.")
        st.balloons()
    if blocks:
        st.caption("Approve is turned off until every red item is fixed.")


def page_export():
    log_view("HRIS export")
    st.header("HRIS export")
    st.caption("Records a person approved. In a real deployment this would feed the HRIS; here it's a CSV.")
    ex = pd.DataFrame(db.hris_export())
    if ex.empty:
        st.write("Nothing has been transferred in this session yet.")
        return
    st.dataframe(ex, hide_index=True, width="stretch")
    st.download_button("Download CSV", ex.to_csv(index=False), "hris_export_synthetic.csv", "text/csv")
    db.log(ROLE, "view_export", detail=f"{len(ex)} rows")


def page_dashboard():
    log_view("Team dashboard")
    st.header("Team dashboard")
    st.caption(f"Totals only. No individual applicants appear here. Groups with fewer than "
               f"{MIN_GROUP_SIZE} records are hidden.")
    _, df, _ = load()
    k = metrics.kpis(df)
    c = st.columns(5)
    c[0].metric("Active applications", k["active"])
    c[1].metric("Stalled", k["stalled"])
    c[2].metric("Incomplete notices", k["incomplete_notices"])
    c[3].metric("Transferred to HRIS", k["transferred"])
    c[4].metric("Median days in stage", f"{k['median_days_in_stage']:.0f}")

    st.subheader("Where records are waiting")
    s = metrics.stage_summary(df)
    import altair as alt
    long = pd.concat([
        pd.DataFrame({"Stage": s["stage"], "Status": "On track", "Records": s["records"] - s["stalled"]}),
        pd.DataFrame({"Stage": s["stage"], "Status": "Stalled", "Records": s["stalled"]}),
    ])
    chart = (alt.Chart(long).mark_bar()
             .encode(y=alt.Y("Stage:N", sort=STAGES[:-1], title=None),
                     x=alt.X("Records:Q", title="Active records"),
                     color=alt.Color("Status:N", scale=alt.Scale(domain=["On track", "Stalled"],
                                                                 range=["#2b6cb0", "#dd6b20"])),
                     tooltip=["Stage", "Status", "Records"])
             .properties(height=260))
    st.altair_chart(chart, width="stretch")
    st.dataframe(metrics.suppress_small(s.rename(columns={"stage": "Stage"}), "records")
                 .rename(columns={"records": "Records", "stalled": "Stalled",
                                  "median_days_in_stage": "Median days", "sla_days": "Target days"}),
                 hide_index=True, width="stretch")
    st.caption("Chart and table show the same numbers; the table is the accessible version.")

    st.subheader("By branch")
    b, _ = metrics.fairness_check(df, "branch")
    st.dataframe(metrics.suppress_small(b[["branch", "records", "stalled", "median_days_in_stage"]], "records")
                 .rename(columns={"branch": "Branch", "records": "Records", "stalled": "Stalled",
                                  "median_days_in_stage": "Median days"}),
                 hide_index=True, width="stretch")

    if ROLE == "manager":
        st.subheader("Report a data problem")
        st.caption("Something here looks wrong? Tell HR. Describe the stage, branch, or number, "
                   "not a person: managers don't see individual applicants.")
        area = st.selectbox("Where", ["Stage totals", "Branch totals", "Stalled counts", "Other"])
        desc = st.text_area("What looks wrong", max_chars=500, key="problem_desc")
        if st.button("Send report"):
            if desc.strip():
                n = db.report_problem(area, desc, ROLE)
                st.success(f"Report #{n} sent to the Corrections & appeals queue. An admin will review it.")
            else:
                st.error("Describe the problem first.")


def page_checks():
    log_view("Fairness & validity")
    st.header("Fairness & validity checks")
    _, df, _ = load()

    st.subheader("1. Fairness spot check: do some groups wait longer?")
    st.write("The tool makes no hiring decisions, so this checks **process delay**: the share of active "
             "records that are on time, by group. Each group's rate is divided by the best group's rate "
             f"(the four-fifths arithmetic). Under {STOP_RULE_THRESHOLD:.2f} is flagged.")
    by = st.radio("Compare by", ["channel", "branch"], horizontal=True,
                  format_func={"channel": "Application channel", "branch": "Branch"}.get)
    g, summ = metrics.fairness_check(df, by)
    st.dataframe(g.rename(columns={by: by.title(), "records": "Records", "stalled": "Stalled",
                                   "median_days_in_stage": "Median days", "on_time_rate": "On-time rate",
                                   "impact_ratio": "Ratio to best", "flag": "Result",
                                   "incomplete_rate": "Missing-field rate"}),
                 hide_index=True, width="stretch")
    if summ["flagged_groups"]:
        st.warning(f"Flagged: {', '.join(summ['flagged_groups'])}. Check whether the missing-field rate "
                   "explains it before changing anything.")
    else:
        st.success("No eligible group is below the threshold.")
    st.caption("Limits: synthetic data with a planted pattern (mobile applications lose fields more often); "
               "operational groups only, because no demographic data is collected; small groups are noisy.")

    st.markdown("**Weekly check history.** One low week can be chance at about 25 records per group, so the "
                f"fairness stop rule fires only when a group is under {STOP_RULE_THRESHOLD:.2f} on two weekly "
                "checks in a row.")
    hist = db.check_history()
    flags = metrics.consecutive_flags(hist)
    if not flags.empty:
        fires = flags[flags["fires"]]
        latest = pd.DataFrame(hist)
        latest = latest[latest["week"] == latest["week"].max()]
        once = latest[(latest["records"] >= MIN_GROUP_SIZE) & (latest["impact_ratio"] < STOP_RULE_THRESHOLD)]
        once = once[~once["group_name"].isin(fires["group_name"])]
        if not fires.empty:
            st.error("Stop rule fired (two weeks in a row): " +
                     ", ".join(f"{r.group_name} ({r.ratios})" for r in fires.itertuples()) +
                     ". Admin and HR lead review the missing-field rate before expanding the pilot.")
        if not once.empty:
            st.warning("Watch (below the threshold this week only): " +
                       ", ".join(f"{r.group_name} {r.impact_ratio:.2f}" for r in once.itertuples()) +
                       ". The stop rule fires if next week's check is also below it.")
        if fires.empty and once.empty:
            st.success("No group is below the threshold in the latest check.")
    h = pd.DataFrame(hist)
    if not h.empty:
        wide = h.pivot_table(index=["group_by", "group_name"], columns="week", values="impact_ratio").reset_index()
        wide["group_by"] = wide["group_by"].map({"channel": "Channel", "branch": "Branch"})
        st.dataframe(wide.rename(columns={"group_by": "Compared by", "group_name": "Group"}),
                     hide_index=True, width="stretch")
        st.caption("Ratio to the best group, by ISO week. The first demo week is the same synthetic data "
                   "measured as of 7 days earlier.")
    this_week = metrics.week_label(pd.Timestamp.now().to_pydatetime())
    if st.button(f"Record this week's check ({this_week})"):
        db.record_checks(this_week, {b2: metrics.fairness_check(df, b2)[0] for b2 in ("channel", "branch")}, ROLE)
        st.success("Recorded. Re-recording in the same week replaces that week's numbers.")
        st.rerun()

    st.subheader("2. Validity check: is the field matcher right?")
    v = metrics.validity_check()
    c = st.columns(4)
    c[0].metric("Held-out accuracy", f"{v['held_out']['accuracy']:.0%}", help="Field names the matcher was not tuned on")
    c[1].metric("In-sample accuracy", f"{v['in_sample']['accuracy']:.0%}", help="Not evidence: the synonyms were written for these")
    c[2].metric("Wrong and NOT sent to review", v["held_out"]["unsafe_misses"])
    c[3].metric("Sent to human review", f"{v['held_out']['review_rate']:.0%}")
    if v["stop_rule_triggered"]:
        st.error(f"Stop rule: held-out accuracy is below {v['threshold']:.2f}. Keep every mapping under human "
                 "review and do not reduce oversight until accuracy improves on a new held-out set.")
    t = v["held_out"]["table"].copy()
    t["right"] = t["right"].map({True: "Right", False: "Wrong"})
    t["routed_to_review"] = t["routed_to_review"].map({True: "Yes", False: "No"})
    st.dataframe(t.rename(columns={"source_field": "Field name", "correct": "Correct HRIS field",
                                   "suggested": "Suggested", "confidence": "Confidence",
                                   "right": "Result", "routed_to_review": "Sent to review"}),
                 hide_index=True, width="stretch")
    st.caption("Limits: 12 held-out names, labeled by one person; synthetic field names.")
    if v["held_out_v2"] is None:
        st.info("**Second held-out set: waiting for a peer.** A peer who hasn't seen the matcher will write "
                "and label about 12 new field names (bridge/holdout_v2.py). The matcher is intentionally "
                "unchanged so that result stays fair.")
    else:
        v2 = v["held_out_v2"]
        st.metric("Second held-out set accuracy", f"{v2['accuracy']:.0%}",
                  help=f"n = {v2['n']}; wrong and not sent to review: {v2['unsafe_misses']}")

    st.subheader("3. Stop rules")
    st.write("Each rule names the measure, the threshold that pauses the pilot, who reviews it, and what happens next.")
    st.dataframe(pd.DataFrame(STOP_RULES).rename(columns={
        "measure": "Measure", "pauses_when": "Pauses the pilot when", "reviewed_by": "Reviewed by", "then": "Then"}),
        hide_index=True, width="stretch")


def page_corrections():
    log_view("Corrections & appeals")
    st.header("Corrections & appeals")
    st.caption("Fix a wrong value. A reason is required, the change is logged, and an admin confirms or "
               "reverts it. The system never changes a value on its own.")
    rows, df, raw = load()
    src = {r["applicant_id"]: r["source_system"] for r in rows}
    ids = [r["applicant_id"] for r in rows if r["status"] != "dropped"]
    pick = st.selectbox("Record", ids, format_func=lambda a: f"{a} · {person_fields(raw[a], src[a])['legal_first_name']} "
                                                            f"{person_fields(raw[a], src[a])['legal_last_name']}")
    schema = SOURCE_SCHEMAS[src[pick]]
    field = st.selectbox("Field", list(schema), format_func=lambda f: f.replace("_", " "))
    current = raw[pick].get(schema[field], "")
    st.write(f"Current value: **{current or '(missing)'}**")
    new = st.text_input("Corrected value", key=f"newval_{pick}_{field}")
    reason = st.selectbox("Reason", CORRECTION_REASONS)
    note = st.text_input("Note (required if the reason is Other)", max_chars=200)
    appeal = reason.startswith("Applicant asked")
    if st.button("Save correction", type="primary"):
        full_reason = f"{reason}: {note.strip()}" if note.strip() else reason
        if reason == "Other" and not note.strip():
            st.error("Add a note explaining the reason.")
        elif not new.strip():
            st.error("Enter the corrected value. The system never fills in a value itself.")
        elif new.strip() == str(current):
            st.error("That's the same as the current value.")
        else:
            n = db.correct_value(pick, field, new, full_reason, ROLE, kind="appeal" if appeal else "correction")
            st.success(f"Saved and sent to the queue as item #{n}. An admin will confirm or revert it.")

    st.subheader("Your recent items")
    q = pd.DataFrame(db.corrections())
    if q.empty:
        st.write("None yet.")
    else:
        q = q[q["kind"] != "data_problem"]
        st.dataframe(q[["id", "kind", "applicant_id", "field", "reason", "status", "resolution_note"]]
                     .rename(columns={"id": "#", "kind": "Type", "applicant_id": "ID", "field": "Field",
                                      "reason": "Reason", "status": "Status", "resolution_note": "Admin note"}),
                     hide_index=True, width="stretch")


def page_queue():
    log_view("Corrections & appeals queue")
    st.header("Corrections & appeals queue")
    st.caption("Every correction, applicant appeal, and manager data-problem report. Confirm or revert each "
               "correction; resolve each report. A note is required, and every decision is logged.")
    items = db.corrections()
    open_items = [i for i in items if i["status"] == "open"]
    st.subheader(f"Open ({len(open_items)})")
    if not open_items:
        st.write("Nothing waiting.")
    for it in open_items:
        label = {"correction": "Correction", "appeal": "Applicant appeal", "data_problem": "Data problem"}[it["kind"]]
        title = f"#{it['id']} · {label} · " + (f"{it['applicant_id']} · {it['field'].replace('_', ' ')}"
                                                if it["applicant_id"] else f"{it['field']} (from {it['raised_by_role']})")
        with st.expander(title):
            if it["kind"] == "data_problem":
                st.write(f"**Report:** {it['reason']}")
            else:
                st.write(f"**Changed from** {it['old_value'] or '(missing)'} **to** {it['new_value']}")
                st.write(f"**Reason:** {it['reason']} · raised by {it['raised_by_role']} at {it['raised_at']}")
            note = st.text_input("Resolution note (required)", key=f"note_{it['id']}")
            cols = st.columns(2)
            actions = [("resolve", "Mark resolved")] if it["kind"] == "data_problem" else \
                      [("confirm", "Confirm correction"), ("revert", "Revert to old value")]
            for col, (act, lab) in zip(cols, actions):
                if col.button(lab, key=f"{act}_{it['id']}"):
                    if not note.strip():
                        st.error("Add a resolution note first.")
                    else:
                        db.resolve_correction(it["id"], act, note, ROLE)
                        st.rerun()
    closed = [i for i in items if i["status"] != "open"]
    st.subheader(f"Closed ({len(closed)})")
    if closed:
        st.dataframe(pd.DataFrame(closed)[["id", "kind", "applicant_id", "field", "status", "resolved_at",
                                           "resolution_note"]]
                     .rename(columns={"id": "#", "kind": "Type", "applicant_id": "ID", "field": "Field / area",
                                      "status": "Decision", "resolved_at": "When", "resolution_note": "Admin note"}),
                     hide_index=True, width="stretch")


def page_audit():
    log_view("Audit log")
    st.header("Audit log")
    st.caption("Who did what, and when. Stores record IDs only, never names or emails.")
    a = pd.DataFrame(db.audit())
    act = st.multiselect("Action", sorted(a["action"].unique()) if not a.empty else [])
    if act:
        a = a[a["action"].isin(act)]
    st.dataframe(a, hide_index=True, width="stretch")
    st.download_button("Download log (CSV)", a.to_csv(index=False), "audit_log.csv", "text/csv")


def page_retention():
    log_view("Data retention")
    st.header("Data retention & deletion")
    cands = db.purge_candidates()
    st.subheader(f"Closed records older than {RETENTION_DAYS} days ({len(cands)})")
    st.write(", ".join(cands) if cands else "None right now.")
    if cands:
        sure = st.checkbox(f"Permanently delete these {len(cands)} records. This cannot be undone.")
        if st.button("Purge", disabled=not sure):
            n = db.delete(cands, ROLE, f"retention > {RETENTION_DAYS} days")
            st.success(f"Deleted {n} records. Logged.")
            st.rerun()

    st.subheader("Delete one record (deletion request)")
    aid = st.text_input("Applicant ID, e.g. SYN-0042")
    if aid:
        if db.get(aid.strip()):
            sure1 = st.checkbox(f"Permanently delete {aid.strip()}. This cannot be undone.")
            if st.button("Delete record", disabled=not sure1):
                db.delete([aid.strip()], ROLE, "deletion request")
                st.success("Deleted. Logged.")
        else:
            st.write("No record with that ID.")

    st.subheader("Reset demo")
    if st.button("Reload synthetic demo data"):
        db.init(reseed=True)
        db.log(ROLE, "reset_demo")
        st.success("Demo data reloaded.")


def page_about():
    log_view("About & privacy")
    st.header("About this prototype & your privacy")
    st.markdown(f"""
**What it does.** Tracks applications from the ATS through approvals, flags anything waiting too long,
suggests how ATS fields map to the HRIS, and lets HR approve the transfer so no one retypes data.

**What it doesn't do.** It makes **no** hiring decisions. It doesn't rank, score or recommend applicants.
It never fills in missing information or drops an application on its own.

**Data.** Every record here is synthetic. The prototype stores only the application details needed
for the handoff (name, contact, job, dates, location) and an audit log of actions with record IDs only.
No health, disability, demographic, or salary information is collected.

**Who sees what.**
- *Recruiter:* individual records, notices, mapping and transfer.
- *Hiring manager:* totals only; groups under {MIN_GROUP_SIZE} are hidden.
- *Admin:* checks, audit log, retention and deletion.

**Retention.** Closed records are purged after {RETENTION_DAYS} days. Any record can be deleted on request.

**Corrections and appeals.** If information about an applicant is wrong, HR corrects it with a stated
reason, and an admin confirms or reverts every correction. Applicants ask HR for a correction (an appeal);
hiring managers can report a data problem from their dashboard. Every step is logged.

Version {__version__}
""")


PAGES = {
    "recruiter": {"Pipeline board": page_pipeline, "Notices": page_notices,
                  "Review & transfer": page_transfer, "HRIS export": page_export,
                  "Corrections & appeals": page_corrections, "About & privacy": page_about},
    "manager": {"Team dashboard": page_dashboard, "About & privacy": page_about},
    "admin": {"Team dashboard": page_dashboard, "Fairness & validity": page_checks,
              "Corrections & appeals queue": page_queue, "Audit log": page_audit, "Data retention": page_retention, "About & privacy": page_about},
}

with st.sidebar:
    st.markdown("### 🌉 Bridges to Flow")
    st.write(f"Signed in as **{st.session_state.role_label}**")
    st.caption(("Demo mode · " if DEMO_MODE else "") + f"synthetic data · v{__version__}")
    choice = st.radio("Go to", list(PAGES[ROLE]), label_visibility="visible")
    if st.button("Switch role / sign out"):
        db.log(ROLE, "sign_out")
        for k in ("role", "role_label", "_viewed"):
            st.session_state.pop(k, None)
        st.rerun()

PAGES[ROLE][choice]()
