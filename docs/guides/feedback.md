# Match feedback and human approval (Phase 5)

Real users can rate each match with a thumbs up or down (and, for a thumbs down, a reason and a short note). The feedback tells us **what to fix next**
(which reasons and which rank positions are rated badly). It is not training or evaluation data.

## What is stored (`match_feedback`, migration `007_feedback.sql`)
`resume_id` (FK to `resumes`, `ON DELETE CASCADE`), `job_uid`, `request_id` (the HTTP request of the match, if the UI sent it), `rank` and `similarity` (looked up server-side from the
resume's latest match trace, not trusted from the client), `rating` (-1 / 1), `reason` (one of `wrong_role`, `wrong_seniority`, `wrong_location`, `missing_key_skills`,
`company_repeat`, `posting_stale`, `other`), `note` (<= 280 characters), `review_status` (`pending` / `accepted` / `rejected`), `reviewed_at`, `reviewer`.
One row per (resume, job): voting again updates the row, replaces reason and note and puts it back to `pending`. A thumbs up carries no reason or note.

## What is never stored
- No resume text, name, email, phone or links. The row links to a resume only through the opaque `resume_id`, and the review queue does not return it.
- The note is run through `services/resume/redact.py` with the resume's own contact details (emails, phones, URLs, name tokens, street lines) **before** it is stored; only the redacted
  text exists in the database, the API responses and the UI. It is never logged (the API logs only exception type names). Redaction is rule-based and cannot catch everything
  (an employer or school name in the note stays), so the UI asks users not to include personal details and a human reviews every note.
- Deleting a resume (`DELETE /api/resume/{id}`) deletes its feedback (cascade; tested).

## API
| Endpoint | Purpose |
|---|---|
| `POST /api/feedback` `{resume_id, job_uid, rating, reason?, note?, request_id?}` | create / change a vote; 400 on a bad enum, rating, UUID or note over 280 characters (or reason/note with a thumbs up); 404 on an unknown resume or job |
| `GET /api/feedback/summary?days=30` | counts by rating and reason, thumbs-down rate by rank position, the same restricted to accepted feedback, counts by review status |
| `GET /api/feedback/queue?limit=50` | pending items: job title, company, rank, similarity, rating, reason, redacted note |
| `POST /api/feedback/{id}/review` `{decision: accept|reject, reviewer?}` | review decision; 404 on an unknown id |

`POST /api/resume/match` returns `resume_id` and `request_id` (the same value as the `X-Request-ID` header) so the UI can submit feedback for the right resume.

## UI
Each match card has a thumbs up / down control. A thumbs down opens a reason select and an optional note ("Please don't include personal details."). Each click saves
immediately; the card then shows "Thanks" and the vote can be changed. The **Feedback review** tab shows the summary tables (all and accepted-only) and the pending queue with
Accept / Reject.

## How feedback is used, and why it never enters eval data
- Accepted feedback is the cleaner signal for prioritising work: if "company_repeat" or "wrong_seniority" dominates the accepted thumbs-downs, that is the next retrieval experiment, which is then
  measured on the **synthetic-persona eval set** under the usual pre-registered rules. Rejected feedback is ignored.
- The eval set uses synthetic personas only (`docs/guides/evaluation.md`). Real-resume feedback must never be copied into `eval_queries` / `eval_labels`, committed files or any LLM prompt:
  it is tied to a real person's resume, it is sparse and self-selected (people vote on the top 5 only), and the labels would not be comparable to the audited LLM labels.
  Nothing in the code copies feedback into the eval tables, and no LLM call reads it.
- The summary is the only thing that leaves the table, as counts. Do not paste notes into docs or commits.

## Review flow
1. Open **Feedback review**; read the summary (window 7 / 30 / 90 days).
2. For each pending item decide: Accept (a real, useful signal), Reject (spam, personal data that slipped through, not actionable). Rejected items stay in the table but are excluded from the accepted-only view.
3. Use the accepted-only reasons and rank table to choose the next experiment. With a small number of votes treat the rates as anecdotes (the summary shows counts next to every rate).

Separate from this loop, the **Label review** tab (queue of synthetic LLM-labelled pairs) is for eval labels; see `docs/guides/evaluation.md` (Phase 5).
