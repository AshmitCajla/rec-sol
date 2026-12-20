# Privacy and data handling

This describes what the software does. It is not legal advice, and nothing here claims compliance with GDPR, DPDP,
BIPA or any other law. Have a qualified lawyer review the consent text, retention periods and provider contracts
before using this with real candidates.

## Consent

* Before anything is recorded, the AI interviewer reads a disclosure (also shown as text): that it is an AI; what is
  captured (camera, screen, microphone, interviewer audio, transcription); who can see it and why; how long it is kept;
  which outside providers process data; how to decline or stop; and that monitoring signals are not proof of anything.
* The disclosure is generated from the live configuration (`app/services/consent.py`), versioned
  (`CONSENT_POLICY_VERSION`) and hashed; each decision is stored in `consent_records` with timestamp, method
  (verbal, typed, button), policy version and hash.
* Spoken "yes" grants, "no" declines, questions are answered, "repeat" re-reads. Silence or unclear replies never count
  as consent. After a refusal the interviewer does not ask again.
* The candidate's spoken reply to the consent question is transcribed to note the decision; nothing is recorded as
  audio or video before consent.

## Withdrawal

| What the candidate does | Result |
|---|---|
| Declines consent | Interview never starts. `consent_declined`. Nothing recorded. Recruiter notified. |
| Ends the interview ("I want to stop", Leave button) | `candidate_requested_exit`. Recording deleted at once with `RECORDING_ON_WITHDRAWAL=delete` (default), otherwise kept until it expires. Answers given so far may be evaluated, with unreached competencies marked "Not reached". |
| Withdraws consent ("I withdraw my consent", or the Leave dialog option) | `consent_withdrawn`. Recording deleted, no evaluation queued, consent record added. |

## Retention

| Data | Default | Limit |
|---|---|---|
| Recordings (all chunks, partial and failed uploads, temp files) | 7 days | 10 days, enforced in code; orgs can choose 1 to the deployment value |
| Transcripts | `RETENTION_TRANSCRIPT_DAYS` (365) | configurable |
| Resumes | `RETENTION_RESUME_DAYS` (180) | configurable |
| Proctoring events | `RETENTION_PROCTORING_DAYS` (90) | configurable |
| Uploaded candidate spreadsheets and resume bundles | `IMPORT_FILE_RETENTION_HOURS` (48 h), deleted at once after a successful import | configurable |
| Per-row import results (preview, error report) | `IMPORT_ROWS_RETENTION_DAYS` (30) | configurable |

Closing a campaign offers "delete all recordings now". It deletes every live recording for the campaign's candidates
immediately (reason `role_closed`, audited). Retention can be shortened this way but never extended.

Deletion is permanent: objects are removed from storage, rows are marked deleted with reason and time, and an audit
entry is written. Cleanup runs every hour in the jobs worker and can be run by hand: `python -m app.workers.retention`.
Abandoned uploads are closed after 30 minutes and expire on schedule; orphaned objects are swept after 11 days.

## Storage and access

* Local storage is encrypted with AES-256-GCM (`MEDIA_ENCRYPTION_KEY`, required outside development). S3 uses a private
  bucket with server-side encryption. No public URLs: playback uses signed tokens that last 5 minutes, are bound to the
  recruiter's organisation, and are checked against the user's active status.
* Every playback link and deletion is in the audit log (Settings → Audit log).
* Erasure (`DELETE /api/candidates/{id}/personal-data`) also deletes all recording media, import rows, notes and
  decision reasons for that candidate.
* Summary report emails contain names, stages and scores only (no email addresses, phone numbers or recordings) and
  link to the dashboard. Exports are audited and served with `Cache-Control: no-store`.

## Providers

Groq/OpenRouter receive transcript text and the job description when configured; Gnani receives spoken audio and
interviewer text when configured. Without keys, nothing leaves the server. The disclosure lists exactly what is configured.
