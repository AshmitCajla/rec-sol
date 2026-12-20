# Data inventory, retention and deletion

This is a technical description, **not** a legal assessment. Rec-sol does not claim DPDP or GDPR compliance. A qualified legal review of the operator's purpose, lawful basis, notices and contracts is still required.

## What is collected

| Data | Why | Where stored | Default retention | Removed by |
|---|---|---|---|---|
| Candidate name, email | Identify the candidate and send the invite | `candidates.name`, `candidates.email` (Postgres) | Until erased | Erasure |
| Resume text, extracted skills and experience | Recruiter review; personalise question wording once HR verifies the profile. Never used in scoring. | `candidates.resume_text`, `resume_skills`, `resume_experience` | **180 days** from upload (`RETENTION_RESUME_DAYS`) | Retention job, erasure |
| Uploaded resume files (PDF, DOCX) | Parsed by the background worker | `resume_uploads.file_bytes`, **only until parsed**. Bytes are deleted as soon as parsing succeeds or the file is a duplicate. Failed files are kept for a retry for at most **7 days**. | Until parsed (max 7 days if failed) | Worker, retention job, erasure |
| Parsed profile with source snippets and confidence | Show recruiters where each extracted value came from | `candidates.resume_profile` | With the resume (180 days) | Retention job, erasure |
| Emails (invitations, reminders, completion notices) | Invite candidates; tell recruiters a candidate finished | `email_messages` (recipient, subject, body without the secret link). The personal link is held only until hand-off to the mail server, then cleared. | Until erased | Erasure (recipient, subject and body replaced with `[erased]`) |
| Interview transcript (questions and answers) | Evaluation evidence and human review | `messages` | **365 days** after completion (`RETENTION_TRANSCRIPT_DAYS`) | Retention job, erasure |
| Evidence quotes and explanations | Show why a score was given | `evaluation_evidence.evidence_quotes`, `explanation`, `evaluations.summary` | Removed with the transcript | Retention job, erasure |
| Scores, recommendation, coverage, decision | Hiring record | `evaluations`, `evaluation_evidence.score`, `recruiter_reviews.decision` | Kept; not identifying once the name is erased | Not deleted (decision record) |
| Recruiter feedback text | Reason for a decision | `recruiter_reviews.feedback` | Kept | Replaced with `[erased]` on erasure |
| Proctoring events (tab hidden, camera off and similar; type and time only) | Integrity **signals** for human review, never proof | `proctoring_violations` | **90 days** (`RETENTION_PROCTORING_DAYS`) | Retention job, erasure |
| Camera video, screen video, microphone audio | Camera and screen are shown **only locally** in the candidate's browser to confirm they're on. Microphone audio is sent to the STT provider for transcription. | **Not stored or recorded** by Rec-sol. Audio is held in memory for the STT request only. | — | — |
| Accommodation flag and notes | Lift camera and screen requirements for accessibility | `candidates.proctoring_accommodation`, `accommodation_notes` | Until erased | Erasure (notes) |
| Recruiter accounts | Authentication | `users` | Account lifetime | — |
| Audit log | Accountability for invites, uploads, profile edits, decisions, erasures | `audit_logs` | Kept; contains IDs, field names and counts, not candidate text | — |

## Third parties that receive candidate data
- **LLM provider (Groq, then OpenRouter as fallback):** receives the transcript and, for verified profiles, a capped excerpt of resume text, for questioning and evaluation. Their own retention terms apply.
- **Gnani:** receives candidate audio for STT and question text for TTS, only when configured.
- **Your SMTP relay:** receives the candidate's name, email and invitation link when invitations are sent.

## Erasure
`DELETE /api/candidates/{id}/personal-data` with body `{"reason": "..."}`. Organisation admins only, org-scoped. The candidates page has an **Erase data** button for it.

Erasure:
- clears name, email, resume and accommodation notes;
- deletes the transcript and proctoring events;
- empties evidence quotes and explanations;
- redacts recruiter feedback;
- invalidates the invite link and every issued session token, and disconnects a live interview.

Scores and the decision are kept so the hiring record and audit trail stay consistent. The audit log records who erased, when, the reason, and row counts.

Tested in `tests/test_p0_security.py::test_candidate_erasure_removes_pii_and_revokes_access`.

## Retention job
```bash
python -m app.workers.retention --dry-run   # report what would be purged
python -m app.workers.retention             # purge and write an audit entry
```
Run it daily (cron or a Render cron job). Setting a category's `RETENTION_*_DAYS` to `0` disables purging for that category. Tested in `test_retention_purges_only_expired_records`.

## Not yet covered
- Backups: purged data stays in database backups until they rotate. Set backup retention to match.
- Data exported or copied by recruiters outside the app.
- A candidate-facing request portal. Requests currently go to the recruiter or organisation admin.
