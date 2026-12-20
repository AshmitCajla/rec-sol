"use client";

/*
 * Browser proctoring — only what browsers actually support.
 * Detected (not prevented): tab switches, window focus loss, fullscreen exit, devtools shortcuts, camera or screen
 * share stopping or being interrupted, and their recovery.
 * Copy/paste/context menu inside this page: blocked only when the server policy says so (strict mode without an
 * accommodation); otherwise only logged, because blocking breaks some assistive tools.
 * Cannot be done from JavaScript: blocking Alt+Tab/Cmd+Tab, locking the OS, guaranteeing that a
 * full monitor is shared (Firefox/Safari do not report the shared surface), detecting second devices.
 * Losing a REQUIRED signal pauses the interview server-side until it is restored.
 */
import { useState, useRef, useCallback, useEffect } from "react";
import { api, type ProctoringPolicy } from "@/lib/api";

export type ProctoringMode = "strict" | "standard" | "off";

interface Options {
  candidateId: string;
  token: string | null;
  mode: ProctoringMode;
  accommodated: boolean;
  policy?: ProctoringPolicy;
  onSignals?: (signals: { camera: boolean; screen: boolean; fullscreen: boolean }) => void;
}

const CLIENT_DEDUPE_MS = 3000;

/** What the candidate should do, instead of the browser's raw error text. */
function deviceError(e: unknown): string {
  const name = e instanceof DOMException ? e.name : "";
  if (name === "NotAllowedError" || name === "SecurityError")
    return "Camera or screen access was blocked. Click the camera icon in the address bar (or your browser's site settings), allow access for this site, then try again.";
  if (name === "NotFoundError" || name === "OverconstrainedError")
    return "No camera was found. Connect a camera, then try again. If you need an adjustment, ask the recruiter.";
  if (name === "NotReadableError" || name === "AbortError")
    return "The camera is in use by another app (for example a video call). Close that app, then try again.";
  if (name === "NotSupportedError" || name === "TypeError" || !navigator.mediaDevices)
    return "This browser can't share a camera or screen here. Open the link in the latest Chrome, Edge, Safari or Firefox on a computer, then try again.";
  return "The camera or screen could not be started. Check that this site is allowed to use them in your browser's site settings, then try again.";
}

export function useProctoring({ candidateId, token, mode, accommodated, policy, onSignals }: Options) {
  // The server policy is authoritative; the fallback mirrors it for older servers.
  // The camera is also needed when the session recording includes video (every mode, unless accommodated).
  const needsCamera = policy ? policy.required.includes("camera") || !!policy.records_camera : !accommodated && mode !== "off";
  const needsScreen = policy ? policy.required.includes("screen") : !accommodated && mode === "strict";
  const blocksInPage = policy ? policy.blocks_copy_paste_in_page : false;
  const monitoring = policy ? policy.monitored.length > 0 : mode !== "off";

  const [camera, setCamera] = useState<MediaStream | null>(null);
  const [screen, setScreen] = useState<MediaStream | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const [screenUnverified, setScreenUnverified] = useState(false);
  const [setupError, setSetupError] = useState<string | null>(null);
  const [eventCount, setEventCount] = useState(0);
  const [lastEvent, setLastEvent] = useState<string | null>(null);

  const lastSent = useRef<Record<string, number>>({});
  // Set after the first successful start, so a later start is logged as a recovery.
  const cameraLostRef = useRef(false);
  const screenLostRef = useRef(false);
  const streams = useRef<{ camera: MediaStream | null; screen: MediaStream | null }>({ camera: null, screen: null });

  const record = useCallback((type: string, details: string) => {
    const now = Date.now();
    if (now - (lastSent.current[type] || 0) < CLIENT_DEDUPE_MS) return;
    lastSent.current[type] = now;
    setEventCount((n) => n + 1);
    setLastEvent(details);
    setTimeout(() => setLastEvent((cur) => (cur === details ? null : cur)), 5000);
    if (candidateId && token) api.logViolation(candidateId, token, type, details).catch(() => {});
  }, [candidateId, token]);

  const ready = (!needsCamera || !!camera) && (!needsScreen || !!screen);

  useEffect(() => {
    onSignals?.({ camera: !!camera, screen: !!screen, fullscreen });
  }, [camera, screen, fullscreen, onSignals]);

  const enableCamera = useCallback(async () => {
    const stream = await navigator.mediaDevices.getUserMedia({ video: { width: 320, height: 240, facingMode: "user" } });
    stream.getVideoTracks().forEach((t) => {
      t.onended = () => {
        record("camera_off", "Camera stopped");
        streams.current.camera = null;
        setCamera(null);
      };
      // Muted: the camera is still "on" but sends no frames (another app took it, or the OS paused it).
      t.onmute = () => record("camera_interrupted", "Camera stopped sending video");
      t.onunmute = () => record("camera_restored", "Camera video resumed");
    });
    if (streams.current.camera === null && cameraLostRef.current) record("camera_restored", "Camera turned back on");
    cameraLostRef.current = true;
    streams.current.camera = stream;
    setCamera(stream);
  }, [record]);

  const enableScreen = useCallback(async () => {
    const stream = await navigator.mediaDevices.getDisplayMedia({ video: { displaySurface: "monitor" } as MediaTrackConstraints });
    const track = stream.getVideoTracks()[0];
    const surface = (track.getSettings() as MediaTrackSettings & { displaySurface?: string }).displaySurface;
    if (surface && surface !== "monitor") {
      stream.getTracks().forEach((t) => t.stop());
      throw new Error("Please share your entire screen, not a window or tab.");
    }
    if (!surface) {
      setScreenUnverified(true);
      record("screen_surface_unverified", "Browser did not report which surface was shared");
    }
    if (screenLostRef.current) record("screen_share_restored", "Screen sharing turned back on");
    screenLostRef.current = true;
    track.onended = () => {
      record("screen_share_stopped", "Screen sharing stopped");
      streams.current.screen = null;
      setScreen(null);
    };
    streams.current.screen = stream;
    setScreen(stream);
  }, [record]);

  // Must run directly from a click: fullscreen needs the user-gesture context, which the
  // camera/screen permission prompts would otherwise consume.
  const setup = useCallback(async () => {
    setSetupError(null);
    try {
      await document.documentElement.requestFullscreen();
    } catch {
      /* optional; exits are logged, never required */
    }
    try {
      if (needsCamera && !streams.current.camera) await enableCamera();
      if (needsScreen && !streams.current.screen) await enableScreen();
    } catch (e) {
      setSetupError(deviceError(e));
    }
  }, [needsCamera, needsScreen, enableCamera, enableScreen]);

  const restore = useCallback(async () => {
    try {
      if (needsCamera && !streams.current.camera) await enableCamera();
      if (needsScreen && !streams.current.screen) await enableScreen();
      if (!document.fullscreenElement) await document.documentElement.requestFullscreen().catch(() => {});
    } catch (e) {
      setSetupError(deviceError(e));
    }
  }, [needsCamera, needsScreen, enableCamera, enableScreen]);

  const stop = useCallback(() => {
    streams.current.camera?.getTracks().forEach((t) => t.stop());
    streams.current.screen?.getTracks().forEach((t) => t.stop());
    streams.current = { camera: null, screen: null };
    setCamera(null);
    setScreen(null);
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  }, []);

  const monitor = useCallback(() => {
    if (!monitoring) return () => {};
    let blurTimer: ReturnType<typeof setTimeout> | null = null;
    let wasHidden = false;
    const onVisibility = () => {
      if (document.hidden) {
        wasHidden = true;
        record("tab_hidden", "Switched away from the interview tab");
      } else if (wasHidden) {
        wasHidden = false;
        record("tab_visible", "Returned to the interview tab");
      }
    };
    const onBlur = () => {
      blurTimer = setTimeout(() => {
        if (!document.hidden && !document.hasFocus()) record("window_blur", "Interview window lost focus");
      }, 500);
    };
    const onFocus = () => blurTimer && clearTimeout(blurTimer);
    let leftFullscreen = false;
    const onFullscreen = () => {
      const active = !!document.fullscreenElement;
      setFullscreen(active);
      if (!active) {
        leftFullscreen = true;
        record("fullscreen_exit", "Exited fullscreen");
      } else if (leftFullscreen) {
        leftFullscreen = false;
        record("fullscreen_restored", "Returned to fullscreen");
      }
    };
    const watch = (type: string, details: string) => (e: Event) => {
      if (blocksInPage) e.preventDefault();
      record(type, blocksInPage ? `${details} (blocked in this page)` : details);
    };
    const onCopy = watch("copy_attempt", "Copy used");
    const onPaste = watch("paste_attempt", "Paste used");
    const onContext = watch("right_click", "Context menu opened");
    const onKey = (e: KeyboardEvent) => {
      const k = e.key.toUpperCase();
      if (k === "F12" || ((e.ctrlKey || e.metaKey) && (e.shiftKey || e.altKey) && ["I", "J", "C"].includes(k))) {
        record("dev_tools", "Developer tools shortcut pressed");
      }
    };
    setFullscreen(!!document.fullscreenElement);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("blur", onBlur);
    window.addEventListener("focus", onFocus);
    document.addEventListener("fullscreenchange", onFullscreen);
    document.addEventListener("copy", onCopy);
    document.addEventListener("paste", onPaste);
    document.addEventListener("contextmenu", onContext);
    document.addEventListener("keydown", onKey);
    return () => {
      if (blurTimer) clearTimeout(blurTimer);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("blur", onBlur);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("fullscreenchange", onFullscreen);
      document.removeEventListener("copy", onCopy);
      document.removeEventListener("paste", onPaste);
      document.removeEventListener("contextmenu", onContext);
      document.removeEventListener("keydown", onKey);
    };
  }, [monitoring, blocksInPage, record]);

  useEffect(() => () => stop(), [stop]);

  return {
    needsCamera, needsScreen, camera, screen, fullscreen, screenUnverified, ready, setupError,
    eventCount, lastEvent, setup, restore, stop, monitor,
  };
}
