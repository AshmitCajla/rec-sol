"use client";

import { useState, useRef, useCallback, useEffect } from "react";

export type ViolationType =
  | "tab_hidden"
  | "window_blur"
  | "camera_off"
  | "screen_share_stopped"
  | "copy_attempt"
  | "paste_attempt"
  | "right_click"
  | "dev_tools"
  | "fullscreen_exit"
  | "multiple_screens";

interface Violation {
  type: ViolationType;
  timestamp: string;
  details?: string;
}

interface ProctoringState {
  cameraReady: boolean;
  screenShareReady: boolean;
  fullscreenActive: boolean;
  cameraStream: MediaStream | null;
  screenStream: MediaStream | null;
  violations: Violation[];
  violationCount: number;
  setupComplete: boolean;
  setupError: string | null;
  warningMessage: string | null;
}

export function useProctoring(candidateId: string, apiUrl: string) {
  const [state, setState] = useState<ProctoringState>({
    cameraReady: false,
    screenShareReady: false,
    fullscreenActive: false,
    cameraStream: null,
    screenStream: null,
    violations: [],
    violationCount: 0,
    setupComplete: false,
    setupError: null,
    warningMessage: null,
  });

  const cameraStreamRef = useRef<MediaStream | null>(null);
  const screenStreamRef = useRef<MediaStream | null>(null);
  const violationCountRef = useRef(0);
  const activeRef = useRef(false);
  const blurDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastViolationRef = useRef<string>("");

  const logViolation = useCallback(
    (type: ViolationType, details?: string) => {
      const key = `${type}-${Math.floor(Date.now() / 2000)}`;
      if (lastViolationRef.current === key) return;
      lastViolationRef.current = key;

      const violation: Violation = {
        type,
        timestamp: new Date().toISOString(),
        details,
      };
      violationCountRef.current += 1;
      setState((prev) => ({
        ...prev,
        violations: [...prev.violations, violation],
        violationCount: violationCountRef.current,
        warningMessage: details || type.replace(/_/g, " "),
      }));

      if (candidateId) {
        fetch(`${apiUrl}/api/candidates/${candidateId}/violations`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(violation),
        }).catch(() => {});
      }

      setTimeout(() => {
        setState((prev) => ({ ...prev, warningMessage: null }));
      }, 5000);
    },
    [candidateId, apiUrl]
  );

  const enterFullscreen = useCallback(async () => {
    try {
      await document.documentElement.requestFullscreen();
      setState((prev) => ({ ...prev, fullscreenActive: true }));
    } catch {
      setState((prev) => ({ ...prev, fullscreenActive: false }));
    }
  }, []);

  const startCamera = useCallback(async (): Promise<MediaStream> => {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 320 }, height: { ideal: 240 }, facingMode: "user" },
      audio: false,
    });
    cameraStreamRef.current = stream;
    setState((prev) => ({ ...prev, cameraReady: true, cameraStream: stream }));

    stream.getVideoTracks().forEach((track) => {
      track.onended = () => {
        if (activeRef.current) {
          logViolation("camera_off", "Camera was turned off during interview");
          setState((prev) => ({ ...prev, cameraReady: false, cameraStream: null }));
        }
      };
      track.onmute = () => {
        if (activeRef.current) {
          logViolation("camera_off", "Camera was muted during interview");
        }
      };
    });

    return stream;
  }, [logViolation]);

  const startScreenShare = useCallback(async (): Promise<MediaStream> => {
    const stream = await navigator.mediaDevices.getDisplayMedia({
      video: {
        displaySurface: "monitor",
      } as MediaTrackConstraints,
      audio: false,
    });

    const videoTrack = stream.getVideoTracks()[0];
    const settings = videoTrack.getSettings() as MediaTrackSettings & { displaySurface?: string };
    if (settings.displaySurface && settings.displaySurface !== "monitor") {
      stream.getTracks().forEach((t) => t.stop());
      throw new Error("ENTIRE_SCREEN_REQUIRED");
    }

    screenStreamRef.current = stream;
    setState((prev) => ({ ...prev, screenShareReady: true, screenStream: stream }));

    stream.getVideoTracks().forEach((track) => {
      track.onended = () => {
        if (activeRef.current) {
          logViolation("screen_share_stopped", "Screen sharing was stopped");
          setState((prev) => ({ ...prev, screenShareReady: false, screenStream: null }));
        }
      };
    });

    return stream;
  }, [logViolation]);

  const setup = useCallback(async () => {
    try {
      setState((prev) => ({ ...prev, setupError: null }));
      // Fullscreen MUST be called first — it requires user gesture context,
      // which is lost after the async camera/screen permission dialogs.
      try {
        await document.documentElement.requestFullscreen();
        setState((prev) => ({ ...prev, fullscreenActive: true }));
      } catch {
        // Some browsers block fullscreen; continue with camera/screen
      }
      await startCamera();
      await startScreenShare();
      activeRef.current = true;
      setState((prev) => ({ ...prev, setupComplete: true }));
    } catch (err) {
      const msg =
        err instanceof Error && err.message === "ENTIRE_SCREEN_REQUIRED"
          ? "You must share your ENTIRE SCREEN (not a window or tab). Please try again."
          : err instanceof Error
            ? err.message
            : "Failed to set up proctoring. Camera and screen sharing are required.";
      setState((prev) => ({ ...prev, setupError: msg }));
      throw err;
    }
  }, [startCamera, startScreenShare]);

  const cleanup = useCallback(() => {
    activeRef.current = false;
    cameraStreamRef.current?.getTracks().forEach((t) => t.stop());
    screenStreamRef.current?.getTracks().forEach((t) => t.stop());
    cameraStreamRef.current = null;
    screenStreamRef.current = null;
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    }
    setState((prev) => ({
      ...prev,
      cameraReady: false,
      screenShareReady: false,
      fullscreenActive: false,
      cameraStream: null,
      screenStream: null,
    }));
  }, []);

  useEffect(() => {
    if (!activeRef.current) return;

    const handleVisibility = () => {
      if (document.hidden) {
        logViolation("tab_hidden", "Candidate switched to another tab");
        const refocus = () => {
          if (!document.hidden && activeRef.current) {
            enterFullscreen();
          }
        };
        document.addEventListener("visibilitychange", refocus, { once: true });
      }
    };

    const handleBlur = () => {
      if (blurDebounceRef.current) clearTimeout(blurDebounceRef.current);
      blurDebounceRef.current = setTimeout(() => {
        if (!document.hasFocus() && activeRef.current) {
          logViolation("window_blur", "Interview window lost focus");
        }
      }, 300);
    };

    const handleFullscreenChange = () => {
      const isFullscreen = !!document.fullscreenElement;
      setState((prev) => ({ ...prev, fullscreenActive: isFullscreen }));
      if (!isFullscreen && activeRef.current) {
        logViolation("fullscreen_exit", "Exited fullscreen mode");
        setTimeout(() => {
          if (activeRef.current && !document.fullscreenElement) {
            enterFullscreen();
          }
        }, 1000);
      }
    };

    const handleCopy = (e: ClipboardEvent) => {
      e.preventDefault();
      logViolation("copy_attempt", "Attempted to copy content");
    };

    const handlePaste = (e: ClipboardEvent) => {
      e.preventDefault();
      logViolation("paste_attempt", "Attempted to paste content");
    };

    const handleContextMenu = (e: MouseEvent) => {
      e.preventDefault();
      logViolation("right_click", "Right-click attempted");
    };

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
      }

      if (
        (e.key === "F12") ||
        (e.ctrlKey && e.shiftKey && (e.key === "I" || e.key === "J" || e.key === "C")) ||
        (e.metaKey && e.altKey && (e.key === "I" || e.key === "J" || e.key === "C"))
      ) {
        e.preventDefault();
        logViolation("dev_tools", "Attempted to open developer tools");
      }

      if ((e.ctrlKey || e.metaKey) && (e.key === "c" || e.key === "v" || e.key === "a")) {
        e.preventDefault();
        if (e.key === "c") logViolation("copy_attempt", "Ctrl+C blocked");
        if (e.key === "v") logViolation("paste_attempt", "Ctrl+V blocked");
      }

      if (e.altKey && e.key === "Tab") {
        e.preventDefault();
        logViolation("tab_hidden", "Alt+Tab attempted");
      }
    };

    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      if (activeRef.current) {
        e.preventDefault();
        logViolation("tab_hidden", "Attempted to leave the page");
      }
    };

    document.addEventListener("visibilitychange", handleVisibility);
    window.addEventListener("blur", handleBlur);
    document.addEventListener("fullscreenchange", handleFullscreenChange);
    document.addEventListener("copy", handleCopy);
    document.addEventListener("paste", handlePaste);
    document.addEventListener("contextmenu", handleContextMenu);
    document.addEventListener("keydown", handleKeyDown, true);
    window.addEventListener("beforeunload", handleBeforeUnload);

    return () => {
      document.removeEventListener("visibilitychange", handleVisibility);
      window.removeEventListener("blur", handleBlur);
      document.removeEventListener("fullscreenchange", handleFullscreenChange);
      document.removeEventListener("copy", handleCopy);
      document.removeEventListener("paste", handlePaste);
      document.removeEventListener("contextmenu", handleContextMenu);
      document.removeEventListener("keydown", handleKeyDown, true);
      window.removeEventListener("beforeunload", handleBeforeUnload);
      if (blurDebounceRef.current) clearTimeout(blurDebounceRef.current);
    };
  }, [logViolation, state.setupComplete, enterFullscreen]);

  useEffect(() => {
    return () => {
      cleanup();
    };
  }, [cleanup]);

  return {
    ...state,
    setup,
    cleanup,
    enterFullscreen,
    logViolation,
  };
}
