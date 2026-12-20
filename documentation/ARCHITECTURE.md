# Architecture

## Components

| Part | What it does |
|---|---|
| `frontend/` (Next.js 16, React 19) | Recruiter app and candidate interview room. |
| `backend/app/main.py` (FastAPI) | REST API, interview WebSocket, signed media streaming, health and metrics. |
| Postgres | Source of truth: interviews, candidates, conversations, consent records, recording segments, evaluations, audit log. |
| Redis | Rate limits, provider concurrency slots, job queues, evaluation queue, cleanup lock. |
| `app.workers.evaluation_worker` | Generates AI evaluations off the request path. |
| `app.workers.jobs_worker` | Resume parsing, email, and the scheduled retention cleanup (every `CLEANUP_INTERVAL_MINUTES`). |
| Media storage (`app/services/media_storage.py`) | Recording chunks, AES-256-GCM sealed on local disk, or a private S3 bucket with SSE. |
| Providers | Groq/OpenRouter (language model), Gnani Vachana (speech-to-text and text-to-speech). All optional in development. |

## Interview lifecycle (server-enforced)

Stored in `conversations.state`, mapped to public phases by `conversation_state.public_phase()`:

```
created → consent_pending → consented → proctoring_setup → ready → interviewing ⇄ paused
                                                                       ↓
                                       completed | candidate_withdrawn | consent_declined | failed
```

* Every transition is checked against `ALLOWED` in `app/services/conversation_state.py`. Terminal states have no exits,
  so a reconnect after a withdrawal never restarts the interview (`/session` answers 410).
* The interview cannot start before a consent record exists. Recording uploads are refused before consent.

## A turn

1. The browser's voice activity detector (`frontend/src/lib/vad.ts`) hears speech and sends `utterance_start`, then
   16 kHz PCM16 binary frames, then `utterance_end` after ~1.4 s of silence. There is no record button.
2. If the interviewer was talking, playback stops at once (barge-in) and the server is told (`tts_interrupted`).
3. The server transcribes (Gnani REST, or the realtime stream when `GNANI_STT_MODE=stream`). Empty or failed
   transcripts are never turned into an answer; the candidate is asked to repeat or type.
4. `intent.classify()` runs first, deterministically: withdrawal, consent withdrawal, repeat, clarify, explain a term,
   break, thinking time, questions about the process, corrections, prompt injection, "I don't know".
   For soft cues an LLM second opinion may run, but it can only *ask for confirmation*, never end the interview.
5. Withdrawal overrides everything (question count, time, blueprint, model output): pending generation and speech are
   cancelled, the microphone and recorder stop, the reason is stored, the recruiter is emailed.
6. Otherwise the interviewer decides (follow up, probe a resume claim, next competency, close) and tailors the next
   blueprint question to the role, resume and previous answers. If tailoring fails or looks unsafe, the approved
   question is asked verbatim. `question_mode=standardized` always asks it verbatim.
7. The reply text is sent first; audio follows from a separate task (REST WAV, SSE PCM chunks, or the browser voice).

Turns are idempotent (`turn_id`), processed one at a time per candidate, and run in a background task so a spoken
or button withdrawal is handled even while a reply is being prepared or spoken.

## Recording

* `useSessionRecorder` records camera + a mix of microphone and interviewer audio, and the shared screen when required,
  with `MediaRecorder` in 5 s chunks. Each chunk is uploaded in order with retries; the segment start is sent in the
  server's clock so the review player lines up with transcript timestamps.
* The server validates consent, interview state, MIME and WebM/MP4 magic bytes, quota and rate, stores the chunk
  encrypted, and tracks it in `recording_segments`. `/complete` marks the segment complete or partial (gap detection).
* Recruiters get a signed, 5-minute, org-scoped URL (`/api/media/{token}`) that streams with HTTP Range. Every issue is audited.
* Retention: `retention_days(org)` is the org setting capped by `RECORDING_RETENTION_DAYS` and by 10. The jobs worker
  closes abandoned segments, deletes expired ones (objects, then rows marked deleted), and sweeps orphaned objects.

## Evaluation

Separate prompts for interviewer and evaluator. The evaluator sees only answers (requests, meta remarks and the
withdrawal itself are excluded), and every quote it cites must be found in the transcript. Missing evidence gives no
score, and for interviews that ended early unreached competencies say "Not reached", not a low score. AI evaluations are
immutable versions; recruiter overrides and decisions are stored separately and labelled as human.

## Auth

* Recruiters: short-lived access token in memory only; refresh token in an httpOnly `rs_refresh` cookie on `/api/auth`
  (refresh needs `X-Requested-With: rec-sol`). `token_version` revokes every session (logout everywhere, role change, deactivation).
* Candidates: per-attempt session token bound to the candidate and `session_epoch`; every candidate endpoint checks the
  path's candidate id against the token.
* Team: admins invite by one-time link (`/join/{token}`), change roles, deactivate members. Last-admin guard.
