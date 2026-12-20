"""Interview integrity policy: one definition used by the server (what pauses the interview), the candidate's
browser (what to watch, whether to block copy/paste in the page) and the consent screen (what is disclosed).

What a browser can and cannot do, stated plainly:
  - It can detect when the interview page is hidden, loses focus or leaves fullscreen, and when the camera or a
    screen share stops. It can block copy, paste and the context menu inside this page only.
  - It cannot block or see Alt+Tab, Cmd+Tab, other applications, other devices, or the operating system, and
    developer tools can only be guessed at from keyboard shortcuts.
Events are signals for a human reviewer, never proof of misconduct, and never part of the score.
"""
from app.config import get_settings
from app.services.media_storage import recording_active


MODES = ("strict", "standard", "off")

EVENT_TYPES = {
    # signal lost
    "tab_hidden", "window_blur", "fullscreen_exit", "camera_off", "camera_interrupted", "screen_share_stopped",
    "screen_surface_unverified",
    # signal restored (so the timeline shows recovery, not only loss)
    "tab_visible", "fullscreen_restored", "camera_restored", "screen_share_restored",
    # in-page actions
    "copy_attempt", "paste_attempt", "right_click", "dev_tools",
}

_MONITORED = {
    "strict": ["fullscreen", "tab_visibility", "window_focus", "camera", "screen_share", "copy_paste", "devtools_shortcuts"],
    "standard": ["fullscreen", "tab_visibility", "window_focus", "camera", "copy_paste", "devtools_shortcuts"],
    "off": [],
}


def required_signals(mode: str, accommodated: bool) -> set[str]:
    """Signals whose loss pauses the interview."""
    if accommodated or mode == "off":
        return set()
    return {"camera", "screen"} if mode == "strict" else {"camera"}


def records_camera(accommodated: bool) -> bool:
    """The session recording includes camera video in every mode, like a video call; an accommodation waives it."""
    return recording_active() and not accommodated


def _recorded(required: list[str], accommodated: bool) -> list[str]:
    if not recording_active():
        return []
    days = get_settings().recording_retention_days
    return [
        "A recording of the whole interview: your microphone and the AI interviewer's voice",
        *(["Your camera video, for the whole interview"] if records_camera(accommodated) else []),
        *(["Your shared screen, for the whole interview"] if "screen" in required else []),
        "Only the hiring team can watch it" + (f"; it is deleted after {days} days" if days > 0 else ""),
    ]


def _not_recorded(required: list[str], accommodated: bool) -> list[str]:
    recording = recording_active()
    return [
        *(["The camera is not used"] if "camera" not in required and not records_camera(accommodated) else
          [] if recording else ["Camera video: shown only to you, never uploaded or recorded"]),
        *(["Screen contents: only whether sharing is active is checked"] if "screen" in required and not recording else []),
        *([] if recording else
          ["Voice recordings: sent to the speech-to-text provider for transcription and not stored by Rec-sol"]),
    ]


def policy(mode: str, accommodated: bool = False) -> dict:
    mode = mode if mode in MODES else "standard"
    required = sorted(required_signals(mode, accommodated))
    return {
        "mode": mode,
        "accommodated": accommodated,
        "required": required,
        "pauses_on_signal_loss": bool(required),
        "monitored": _MONITORED[mode],
        # Blocking copy/paste in the page breaks some assistive tools, so only strict mode blocks, never with an
        # accommodation. Elsewhere attempts are only logged.
        "blocks_copy_paste_in_page": mode == "strict" and not accommodated,
        "transmitted": [
            "Your answers (typed text, or the transcript of what you said)",
            *(["The type and time of integrity events, such as leaving fullscreen or switching tabs"] if mode != "off" else []),
            *(["Whether your camera and screen share are on or off"] if required else []),
        ],
        "records_camera": records_camera(accommodated),
        "recorded": _recorded(required, accommodated),
        "not_recorded": _not_recorded(required, accommodated),
        "cannot_detect": [
            "Switching to other applications (Alt+Tab or Cmd+Tab) beyond this page losing focus",
            "Other devices, people in the room, or what is on another screen",
        ],
    }
