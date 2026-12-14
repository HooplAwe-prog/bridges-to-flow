"""Second held-out set for the validity check (v1.0 slot).

EMPTY on purpose. A peer who has NOT seen the matcher's synonym list
(bridge/mapping.py) should write about 12 ATS-style field names and label
each with the correct HRIS field. Ideally a second person labels them too,
so agreement can be reported.

Rules, so the result means something:
  - The matcher stays unchanged while this set is written and scored.
  - Once added, this set is frozen like holdout.py. Do not tune against it.
  - Record the date, who wrote and labeled it (role, not name), and the
    accuracy in CHANGELOG.md.

Valid labels: legal_first_name, legal_last_name, personal_email, phone,
requisition_id, job_title, department, start_date, work_location,
employment_type.

Example format (do not use these; they are illustrations only):
    "ApplicantGivenName": "legal_first_name",
"""

HOLDOUT_V2: dict[str, str] = {}
