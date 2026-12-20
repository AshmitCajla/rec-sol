# Proctoring: what the browser can and cannot do

## Detected (not prevented)

Tab hidden/visible, window focus loss, fullscreen exit and return, camera stopped or interrupted and restored, screen
share stopped and restored, the shared surface when the browser reports it, copy/paste/context menu, developer-tools
shortcuts, disconnects. Events are de-duplicated, time-stamped and shown on the recruiter's integrity timeline and as
markers on the recording. Losing a required device pauses the interview server-side and stops the clock.

These signals are never proof of cheating and are never an input to the AI score.

## Not possible from a normal web page

* Blocking Alt+Tab, Cmd+Tab or switching to other applications.
* Detecting a second device, a phone, or another person helping off camera.
* Blocking or reliably detecting developer tools in every browser.
* Forcing a full-monitor share: `displaySurface: "monitor"` is only a hint. Chrome reports the chosen surface and the
  page asks again if a window or tab was shared; Firefox and Safari do not report it, so it is logged as "unverified".

## Stronger lockdown (design, not built)

For assessments that need it, run the interview inside Safe Exam Browser (SEB) or a managed kiosk:

1. Recruiter enables "lockdown required" on the job. The invite link becomes an `.seb` config URL with a config key.
2. SEB opens the interview URL with its Config Key and Browser Exam Key headers; the API verifies the hash of
   URL + key on `POST /session` and on the WebSocket auth, and refuses ordinary browsers.
3. SEB blocks application switching, other URLs and screen capture tools at OS level. Camera and microphone still go
   through the same recorder and voice pipeline.
4. Candidates without SEB (or who need assistive software SEB blocks) are offered the normal path with an accommodation.

## Accommodations

Recruiters can set `proctoring_accommodation` with notes per candidate. With it on, no device is required, nothing
pauses for a missing camera or screen, copy/paste are not blocked, and the camera is neither required nor recorded
(the recording holds the conversation audio). The consent disclosure reflects this, and the recruiter's timeline shows
that the candidate was accommodated, so focus or fullscreen events are read in that light.
