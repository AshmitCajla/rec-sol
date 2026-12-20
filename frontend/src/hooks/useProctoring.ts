"use client";

/*
 * Browser proctoring — only what browsers actually support.
 * Detected (not prevented): tab switches, window focus loss, fullscreen exit, devtools shortcuts.
 * Prevented in-page only: copy/paste/context menu inside this page.
 * Cannot be done from JavaScript: blocking Alt+Tab/Cmd+Tab, locking the OS, guaranteeing that a
 * full monitor is shared (Firefox/Safari do not report the shared surface), detecting second devices.
 * Losing a REQUIRED signal pauses the interview server-side until it is restored.
 */
import { useState, useRef, useCallback, useEffect } from "react";
import { api } from "@/lib/api";

export type ProctoringMode = "strict" | "standard" | "off";

interface Options {
  candidateId: string;
  token: string | null;
  mode: ProctoringMode;
  accommodated: boolean;
  onSignals?: (signals: { camera: boolean; screen: boolean; fullscreen: boolean }) => void;
}

const CLIENT_DEDUPE_MS = 3000;

export function useProctoring({ candidateId, token, mode, accommodated, onSignals }: Options) {
  const needsCamera = !accommodated && mode !== "off";
  const needsScreen = !accommodated && mode === "strict";

  const [camera, setCamera] = useState<MediaStream | null>(null);
  const [screen, setScreen] = useState<MediaStream | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const [screenUnverified, setScreenUnverified] = useState(false);
  const [setupError, setSetupError] = useState<string | null>(null);
  const [eventCount, setEventCount] = useState(0);
  const [lastEvent, setLastEvent] = useState<string | null>(null);

  const lastSent = useRef<Record<string, number>>({});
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
    });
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
      setSetupError(e instanceof Error && e.message ? e.message : "Permission was denied.");
    }
  }, [needsCamera, needsScreen, enableCamera, enableScreen]);

  const restore = useCallback(async () => {
    try {
      if (needsCamera && !streams.current.camera) await enableCamera();
      if (needsScreen && !streams.current.screen) await enableScreen();
      if (!document.fullscreenElement) await document.documentElement.requestFullscreen().catch(() => {});
    } catch (e) {
      setSetupError(e instanceof Error ? e.message : "Permission was denied.");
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
    if (mode === "off") return () => {};
    let blurTimer: ReturnType<typeof setTimeout> | null = null;
    const onVisibility = () => document.hidden && record("tab_hidden", "Switched away from the interview tab");
    const onBlur = () => {
      blurTimer = setTimeout(() => {
        if (!document.hidden && !document.hasFocus()) record("window_blur", "Interview window lost focus");
      }, 500);
    };
    const onFocus = () => blurTimer && clearTimeout(blurTimer);
    const onFullscreen = () => {
      const active = !!document.fullscreenElement;
      setFullscreen(active);
      if (!active) record("fullscreen_exit", "Exited fullscreen");
    };
    const block = (type: string, details: string) => (e: Event) => {
      e.preventDefault();
      record(type, details);
    };
    const onCopy = block("copy_attempt", "Copy attempted");
    const onPaste = block("paste_attempt", "Paste attempted");
    const onContext = block("right_click", "Context menu attempted");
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
  }, [mode, record]);

  useEffect(() => () => stop(), [stop]);

  return {
    needsCamera, needsScreen, camera, screen, fullscreen, screenUnverified, ready, setupError,
    eventCount, lastEvent, setup, restore, stop, monitor,
  };
}
