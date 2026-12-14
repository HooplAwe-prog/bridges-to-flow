# Demo video script (5–7 minutes)

About 6½ minutes at about 140 words a minute. **On screen** says what to show; the quoted text is
the narration and doubles as the caption text. Use it to correct auto-captions or as the edited
transcript. Wake the app a minute before recording (Community Cloud apps sleep).

| Time | Segment | Rubric focus |
|---|---|---|
| 0:00–0:45 | Problem | Problem |
| 0:45–1:45 | Pipeline board | User flow |
| 1:45–2:20 | Notices | User flow, safeguards |
| 2:20–3:30 | Review & transfer | User flow, AI step, safeguards |
| 3:30–4:15 | Corrections & appeals | Safeguards |
| 4:15–5:30 | Fairness & validity | Evidence |
| 5:30–6:10 | Manager view, retention | Safeguards (privacy) |
| 6:10–6:40 | Value and recommendation | Practical value |

## 1. The problem (0:00–0:45)
**On screen:** sign-in page, URL visible.

> Hi, I'm Jylene Lubos, and this is Bridges to Flow, my final prototype for IOP 563.
> Large organizations keep applicants in one system, the applicant tracking system, or ATS, and
> employees in another, the HR information system, or HRIS. Between them, records pass through
> recruiters, background checks, hiring managers and finance. Records stall in those handoffs, and HR
> staff end up retyping the same information by hand.
> Bridges to Flow makes those stalls visible and moves approved records into the HRIS without
> retyping. One rule shaped every design choice: the AI assists, people decide. It makes no hiring
> decisions, and it never makes up missing information. Everything you'll see uses synthetic data.

## 2. Pipeline board (0:45–1:45)
**On screen:** choose Recruiter → Pipeline board → tick **Stalled only**.

> I'll sign in as a recruiter. Demo mode lets anyone pick a role without a password, so it can be
> graded. A real deployment turns on PIN sign-in, with a lockout after five wrong tries.
> The pipeline board shows every application's stage, how many days it has waited, and whether it
> has passed that stage's target. The status now sits right beside each ID. In usability testing, two
> of five testers had to scroll to find it, so I moved it.
> I also added separate "Stalled only" and "Incomplete only" filters. One click and the recruiter sees
> exactly which records are stuck, and where.

## 3. Notices (1:45–2:20)
**On screen:** Notices → point to the mobile hint → open one record → **Send completion reminder**.

> Here are notices for applications left incomplete for 14 or more days, and for stalled records.
> Mobile-app applications are missing fields more often, so the reminder points applicants to the full
> web form. The system does not drop anyone. It tells HR, and a person chooses keep or drop.

## 4. Review & transfer (2:20–3:30)
**On screen:** Review & transfer → confidence column → a "Check this one" row → a missing required
field → type it → tick the box → **Approve transfer** → HRIS export.

> This is the AI-assisted part. Each ATS uses different field names, so the matcher suggests which
> HRIS field each one belongs in, with a confidence score.
> Anything under 0.75 is flagged "Check this one." And here, a required value is missing. The system
> will not fill it in or guess. Approval stays blocked until a person types it.
> I review the matches, tick the confirmation box, and approve. The record appears in the HRIS
> export, ready to download.

## 5. Corrections & appeals (3:30–4:15)
**On screen:** Corrections & appeals → pick a record and field → type a value → reason → **Save** →
switch to Admin → Corrections & appeals queue → add a note → **Confirm** → Audit log.

> One peer reviewer said the prototype wasn't ready because there was no way to fix a mistake. So in
> version 1.0, a recruiter can correct any value, but a reason is required, and an applicant's request
> is marked as an appeal. Every correction goes to this queue, where an admin confirms it or reverts it
> with a note. Hiring managers can also report a data problem from their dashboard. The audit log
> records each step by record ID, never by name, and never the values themselves.

## 6. Evidence (4:15–5:30)
**On screen:** Fairness & validity → validity metrics → weekly history table → stop rules table.

> Now the evidence. On the field names its synonyms were written for, the matcher scored 100 percent,
> but that's circular, so I don't count it.
> On a frozen held-out set of 12 new field names, accuracy was 67 percent, with a 95 percent
> confidence interval of about 39 to 86 percent. That's below my 0.80 stop rule, so every mapping stays
> under human review. The key safety result: none of the wrong suggestions was confident enough to skip
> review. A second held-out set, written by a peer, is ready to plug in, and I left the matcher unchanged
> so that test stays fair.
> For fairness, I don't collect demographic data, so I compare operational groups of five or more.
> Mobile applicants had a higher missing-field rate, 22 percent versus 5 to 13 percent, even though their
> on-time ratio looked fine at 0.88. One metric alone would have missed that.
> This week the East branch is at 0.76. One low week can be chance at about 25 records per group, so
> the stop rule only fires on two weekly checks in a row. Last week East was at 0.91, so it's marked
> "watch," and the rule fires if next week is also low.
> In usability testing, five testers completed all 15 tasks with no errors, with a median ease rating
> of 4 out of 5.

## 7. Privacy (5:30–6:10)
**On screen:** Hiring manager → Team dashboard (a "< 5 (hidden)" group if visible) → Admin → Data retention.

> Hiring managers only see totals, never an individual applicant, and any group smaller than five is
> hidden. Closed records older than 60 days can be purged, and any record can be deleted on request,
> along with its corrections. Secrets and PIN hashes live in Streamlit's secrets settings, never in the code.

## 8. Value and recommendation (6:10–6:40)
**On screen:** pipeline board or a closing slide with the app and repository links.

> So what's the practical value? Recruiters see stalls when they happen, approved records move without
> retyping, and every decision stays with a person and is logged.
> My recommendation is a limited pilot with 100 percent human review, and no reduction in oversight
> until the matcher reaches 0.80 on a new held-out set written by someone other than me. Next steps are
> an accessibility audit, stage targets set with a real HR team, and single sign-on. Thank you.
