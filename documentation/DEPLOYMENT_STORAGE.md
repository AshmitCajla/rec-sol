# Recording storage and the media key

## What the live demo uses today

`render.yaml` sets `MEDIA_STORAGE_BACKEND=local` with `MEDIA_EPHEMERAL_OK=true`. Recordings are encrypted and written
to the Render instance's own disk, which is **erased on every deploy and restart**. The app says so: `/api/ready`
reports `"media_storage": "ephemeral"` and Settings → Recordings shows a "demo storage" warning. This is fine for a
demo. It is **not** acceptable for real hiring.

Without `MEDIA_EPHEMERAL_OK=true`, a production server on local disk turns recording **off** rather than silently
keeping recordings on a disk that will be wiped.

## Storage states (`/api/ready` → `media_storage`, Settings → Recordings)

| State | Meaning | Recording |
|---|---|---|
| `durable` | S3-compatible bucket reachable | on |
| `ephemeral` | local disk in production with `MEDIA_EPHEMERAL_OK=true` (demo) | on, labelled demo storage |
| `local_dev` | local disk in development/test | on |
| `disabled` | recording off, or production local disk without the opt-in | off |
| `error` | bucket or disk not reachable/writable | uploads fail and are reported, never dropped |
| `key_mismatch` | `MEDIA_ENCRYPTION_KEY` differs from the key that encrypted existing recordings | off, `/api/ready` 503 |

## Moving to durable storage (Cloudflare R2 shown; AWS S3 is the same with no endpoint)

1. Create a **private** bucket (no public access, no public r2.dev URL), e.g. `recsol-recordings`.
2. Add a lifecycle rule on the prefix `recordings/`: delete objects after **10 days**. The app deletes after the
   configured retention (7 days by default, 10 at most); the bucket rule is a backstop if the sweeper ever stops.
3. Create an API token scoped to that bucket only, with Object Read & Write.
4. In Render → `rec-sol-api` → Environment, set:
   - `MEDIA_STORAGE_BACKEND=s3`
   - `S3_BUCKET=recsol-recordings`
   - `S3_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com` (leave empty for AWS)
   - `S3_REGION=auto` (R2) or the bucket's region (AWS)
   - `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` (from step 3)
   - `S3_SERVER_SIDE_ENCRYPTION=AES256` (AWS); leave empty for R2, which always encrypts at rest
   - **delete** `MEDIA_EPHEMERAL_OK`
   Then change the same values in `render.yaml` (keep secrets as `sync: false`) so a Blueprint sync does not revert them.
5. Deploy and check `GET /api/ready` shows `"media_storage": "durable"`, and Settings → Recordings no longer warns.
6. Optional: run `tests/test_recordings_s3.py` against the bucket with a separate test prefix (see TESTING.md).

Recordings already on the old local disk are not migrated (they are erased on the next deploy anyway).

Chunks are encrypted with AES-GCM by the app **before** upload, so the bucket only ever holds ciphertext. Playback
uses short-lived signed links that are bound to the recruiter's organisation and checked against their account.

## The media key (`MEDIA_ENCRYPTION_KEY`)

Render generated this value once (`generateValue: true`). **Every recording is encrypted with it.**

- **Back it up now**: Render → `rec-sol-api` → Environment → reveal `MEDIA_ENCRYPTION_KEY` → store it in your
  password manager. If it is lost, existing recordings cannot be decrypted.
- **Never change or regenerate it.** The app stores a fingerprint (not the key) in the `app_state` table. If the
  running key does not match, recording stops and `/api/ready` returns 503 instead of writing recordings that mix keys.
- Deleting and re-creating the Render service, or removing the variable, would create a new key: restore the backed-up
  value instead.
- Rotation needs a re-encryption job (decrypt each object with the old key, re-encrypt with the new, then update the
  fingerprint). That job is not built; until it is, do not rotate. With 7–10-day retention an alternative is to stop
  recording, wait for every recording to expire, then change the key and clear the `media_key_fingerprint` row.
