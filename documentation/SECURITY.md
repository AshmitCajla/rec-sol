# Security notes and credential rotation

## Credential rotation checklist (do this before any real candidate uses the system)

The Gnani, Groq and OpenRouter API keys were pasted into a chat during development. Treat them as **compromised**.
None of them is in this repository or its git history (checked 2026-12-20: no key-shaped strings in any commit or
tracked file, no tracked `.env`). Rotation can only be done by the account owner; it has **not** been done yet.

| Provider | Where | Steps |
|---|---|---|
| Gnani (STT/TTS) | Gnani developer console / your Gnani contact | Issue a new API key, revoke the old one |
| Groq | console.groq.com → API Keys | Create a key, delete the old one |
| OpenRouter | openrouter.ai → Keys | Create a key (set a credit limit), delete the old one |
| SMTP | your mail provider | Create a new app password, revoke the old one, if it was shared |

For each new value:
1. Render → `rec-sol-api` → Environment: replace `GNANI_API_KEY` / `GROQ_API_KEY` / `OPENROUTER_API_KEY` / `SMTP_PASSWORD`.
   (The worker service reads the same group, so update it too if it has its own copy.)
2. Your local `backend/.env` (gitignored).
3. Save → Render redeploys → check `GET /api/ready` and run one interview.
4. Only then revoke the old key at the provider, and confirm in the provider's console that it shows as revoked.

Do **not** rotate `MEDIA_ENCRYPTION_KEY` this way: see DEPLOYMENT_STORAGE.md. Rotating `JWT_SECRET_KEY` signs everyone out
and invalidates outstanding invitation and playback links; that is safe, but tell recruiters first.

## Audit summary (2026-12-20)

| Area | Status |
|---|---|
| Refresh tokens | HttpOnly, Secure, `SameSite=Lax`, first-party through the `/api/auth/*` proxy; single-use with a 30 s grace for parallel tabs; reuse after that revokes every session; sign-out revokes the token. Never in localStorage. |
| CSRF | Refresh/sign-out require the `X-Requested-With` header, which other sites cannot send without a CORS preflight the API refuses; the cookie is `SameSite=Lax`. |
| Access control | Every recruiter route is org-scoped (IDOR tests in `test_security.py`); candidates' tokens are bound to one candidate; admin-only routes checked. |
| Invitation links | Random tokens, stored hashed, expiring, revoked when reissued or on reminder; withdrawn/declined links cannot restart. |
| Recordings | Encrypted before storage; playback by short-lived signed links checked against the recruiter's account and organisation; each playback audited. |
| Uploads | Size and page limits, magic-byte checks, DOCX decompression limit, CSV/XLSX row and cell limits; resumes treated as untrusted text in prompts. |
| Prompt injection | Candidate text addressing the evaluator is flagged; scores need verified quotes, so injected instructions cannot add evidence (see the regression benchmark). |
| Rate limits | Login (per IP and per account), registration, invitation sends. Behind the Vercel proxy, auth requests are keyed by Vercel's egress IP; the per-account login limit still applies. |
| Forwarded IPs | Only private ranges and Cloudflare's published ranges are trusted for `X-Forwarded-For` (previously `*`, which allowed spoofing). |
| Email | Single-line subjects (control characters folded); recipients only from recruiter input; test runs use the file outbox. |
| XSS | No `dangerouslySetInnerHTML`; React escapes all candidate and resume text. |
| SSRF | The server fetches no user-supplied URLs. |
| Secrets | None in git; logs never print tokens or keys; startup refuses production with default/missing secrets. |

Not done: an external penetration test, dependency CVE triage beyond `npm audit`/`pip` defaults, and a formal
data-protection review. No compliance certification is claimed.
